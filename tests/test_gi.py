#!/usr/bin/env python3
"""
Tests for the screen-space fake GI (config/l2fx/l2_gi.fx, effect "l2gi") and its Python reference model
(scripts/gi_model.py), used for offline previews on real captures before any in-game A/B.

Why (docs/SHADER_ROADMAP.md §6.3): after colour, AO and glare, the missing photographic cue is indirect light:
shadows that take the colour of what surrounds them (an olive shadow on grass, not a black hole) and surfaces
that pick up the colour of nearby surfaces. Glamarye's Fake GI does it with a plain screen blur; the offline
preview on real captures (2026-12-22) showed why that is wrong here: the tree behind a dwarf tinted his red
leather olive and its "fill" washed dark armour grey. Rules locked here:
  * Environment = depth-aware (joint bilateral) gather of a 1/16, 1/32, 1/64 pyramid of linear colour and log
    depth: light only bounces between surfaces at a similar distance (Gaussian in log z, L2G_SIGMA).
  * HUD (depth == 0) and sky (depth == 1) are never modified and never feed the pyramid.
  * Bleeding multiplies the pixel by the environment's chroma (bounce light x albedo, clamped +-CAP) keeping its
    luma, only on surfaces darker than their environment (lit surfaces are dominated by direct light); the chroma
    never exceeds the larger of the pixel's and the environment's (green on green does not over-saturate). A
    tint relative to the scene mean was tried first: it turned a big grey object on grass magenta.
  * Fill adds a fraction of the environment light only to deep shadows (luma < ~0.45x the environment) and keeps
    the pixel's own hue (indirect light x albedo): dark materials stay their colour, pure black takes the
    environment's.
  * A flat frame is bit-exact; shader defaults == model defaults; one technique; L2G_ prefix.
"""

import os
import re
import subprocess
import sys
import tempfile
import unittest

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(PROJECT_ROOT, "scripts"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import gi_model as gm  # noqa: E402
import hlsl_expr  # noqa: E402
from PIL import Image  # noqa: E402

SHADER = os.path.join(PROJECT_ROOT, "config", "l2fx", "l2_gi.fx")
PROD_TMPL = os.path.join(PROJECT_ROOT, "config", "vkBasalt.conf.template")
AB_TMPL = os.path.join(PROJECT_ROOT, "config", "vkBasalt.ab.conf.template")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from fxc_support import FXC, RESHADE_INCLUDE, needs_fxc  # noqa: E402

W, H = 320, 192
NEAR, FAR = 0.999, 0.9999999   # log z differs by ~9: "far background" for any sane sigma


def _read(path: str) -> str:
    with open(path, encoding="utf-8") as f:
        return f.read()


def _kv(text: str) -> dict:
    out = {}
    for raw in text.splitlines():
        line = raw.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            out[k.strip()] = v.strip().strip('"')
    return out


def _uniforms(src: str) -> dict:
    return {m.group(2): m.group(3).strip() for m in re.finditer(
        r"^uniform\s+(float|int|bool)\s+(\w+)\s*(?:<[^>]*>)?\s*=\s*([^;]+);", src, re.M)}


def _changed(a, b) -> int:
    return sum(1 for x, y in zip(a.getdata(), b.getdata()) if x != y)


def _scene(bg, bg_depth=NEAR, patches=()):
    """Image + depth: background colour/depth, rect patches (x0, y0, x1, y1, colour, depth)."""
    img = Image.new("RGB", (W, H), bg)
    depth = [[bg_depth] * W for _ in range(H)]
    px = img.load()
    for x0, y0, x1, y1, col, d in patches:
        for y in range(y0, y1):
            for x in range(x0, x1):
                px[x, y] = col
                depth[y][x] = d
    return img, depth


def _lin(c):
    return tuple((v / 255.0) ** gm.GAMMA for v in c)


def _luma(c):
    return gm.luma(_lin(c))


# a grey surface in shadow (darker than its environment) inside a lit coloured surround at the same depth
SHADOW = (60, 60, 60)
RED_LIT = (200, 70, 60)
GREEN_LIT = (90, 170, 70)


def _shadow_scene(surround, surround_depth=NEAR, rest=(120, 120, 120)):
    # left half: coloured lit surround with a grey shadow in it; right half: neutral rest of the scene
    return _scene(rest, NEAR, [(0, 0, W // 2, H, surround, surround_depth), (60, 76, 100, 116, SHADOW, NEAR)])


class TestApply(unittest.TestCase):
    def test_flat_frame_is_bit_exact(self):
        img, depth = _scene((90, 110, 70))
        self.assertEqual(_changed(gm.apply(img, depth), img), 0)

    def test_bleeding_takes_the_local_colour_and_keeps_luma(self):
        img, depth = _shadow_scene(RED_LIT)
        out = gm.apply(img, depth, {"L2G_FILL": 0.0}).load()[80, 96]
        self.assertGreater(out[0], out[1] + 3)                      # grey shadow turns reddish
        self.assertAlmostEqual(_luma(out), _luma(SHADOW), delta=0.004)  # hue shift only (8-bit rounding)

    def test_no_extra_saturation_from_a_same_coloured_environment(self):
        # green in shadow inside green: the bounce is green, but it must not push the chroma past the colours
        # involved (a multiplicative tint alone over-saturated every shadow of a uniformly green field)
        dark_green = (45, 85, 35)
        img, depth = _scene(GREEN_LIT, NEAR, [(60, 76, 100, 116, dark_green, NEAR)])
        out = gm.apply(img, depth, {"L2G_FILL": 0.0}).load()[80, 96]
        for a, b in zip(out, dark_green):
            self.assertLessEqual(abs(a - b), 2, out)

    def test_big_grey_object_on_grass_turns_green_never_magenta(self):
        # first model (tint relative to the scene mean) gave a 40x40 grey patch on a green field (62, 58, 68)
        img, depth = _scene(GREEN_LIT, NEAR, [(60, 76, 100, 116, SHADOW, NEAR)])
        out = gm.apply(img, depth, {"L2G_FILL": 0.0})
        for x in (62, 70, 80, 90, 98):
            r, g, b = out.load()[x, 96]
            self.assertGreaterEqual(g, r, (x, r, g, b))
            self.assertGreaterEqual(g, b, (x, r, g, b))

    def test_bounce_ignores_surfaces_at_another_depth(self):
        # Giran preview 2026-12-22: a plain screen blur let the tree far behind a dwarf tint his leather olive
        near_img, near_d = _shadow_scene(RED_LIT, NEAR)
        far_img, far_d = _shadow_scene(RED_LIT, FAR)
        p = {"L2G_FILL": 0.0}
        near = gm.apply(near_img, near_d, p).load()[80, 96]
        far = gm.apply(far_img, far_d, p).load()[80, 96]
        self.assertGreater(near[0] - near[1], 6)
        self.assertLess(far[0] - far[1], (near[0] - near[1]) * 0.25)

    def test_lit_surfaces_are_left_alone(self):
        # a surface brighter than its environment is dominated by direct light: no bleed, no fill
        img, depth = _scene((40, 50, 40), NEAR, [(60, 76, 100, 116, (200, 200, 200), NEAR)])
        out = gm.apply(img, depth).load()
        self.assertEqual(out[80, 96], (200, 200, 200))

    def test_deep_shadow_takes_the_environment_colour_but_stays_dark(self):
        # Field preview 2026-12-22: the blob shadow under a monster was a black hole on green grass
        img, depth = _scene((120, 120, 120), NEAR, [(0, 0, W // 2, H, GREEN_LIT, NEAR),
                                                     (60, 76, 100, 116, (0, 0, 0), NEAR)])
        out = gm.apply(img, depth).load()[80, 96]
        self.assertGreater(out[1], 10)
        self.assertGreater(out[1], out[0])
        self.assertLess(_luma(out), _luma(GREEN_LIT) * 0.25)

    def test_fill_keeps_the_hue_of_dark_materials(self):
        # Giran preview 2026-12-22: an env-coloured fill washed dark blue sleeves and black armour gaps grey
        img, depth = _scene((120, 120, 120), NEAR, [(0, 0, W // 2, H, (190, 140, 90), NEAR),
                                                     (60, 76, 100, 116, (20, 25, 60), NEAR)])
        src = (20, 25, 60)
        out = gm.apply(img, depth).load()[80, 96]
        self.assertGreater(_luma(out), _luma(src))               # it does receive light
        self.assertGreater(out[2], out[0] + 25)                  # and stays clearly blue
        self.assertGreater(out[2] - out[0], (src[2] - src[0]) * 0.75)

    def test_hud_is_bit_exact_and_does_not_bounce(self):
        hud = (0, 0, W // 2, H, None, 0.0)
        red = _scene((120, 120, 120), NEAR, [(*hud[:4], RED_LIT, 0.0), (60, 76, 100, 116, SHADOW, NEAR)])
        green = _scene((120, 120, 120), NEAR, [(*hud[:4], GREEN_LIT, 0.0), (60, 76, 100, 116, SHADOW, NEAR)])
        out_r, out_g = gm.apply(*red), gm.apply(*green)
        src = red[0].load()
        res = out_r.load()
        for y in range(H):
            for x in range(W // 2):
                if red[1][y][x] <= gm.HUD_DEPTH:
                    self.assertEqual(res[x, y], src[x, y])
        self.assertEqual(_changed(out_r.crop((W // 2, 0, W, H)), out_g.crop((W // 2, 0, W, H))), 0)
        self.assertEqual(out_r.load()[80, 96], out_g.load()[80, 96])

    def test_sky_is_untouched_and_does_not_bounce(self):
        blue = _scene((120, 120, 120), NEAR, [(0, 0, W, 60, (90, 140, 230), 1.0), (60, 76, 100, 116, SHADOW, NEAR)])
        orange = _scene((120, 120, 120), NEAR, [(0, 0, W, 60, (240, 150, 60), 1.0), (60, 76, 100, 116, SHADOW, NEAR)])
        ob, oo = gm.apply(*blue), gm.apply(*orange)
        self.assertEqual(_changed(ob.crop((0, 0, W, 60)), blue[0].crop((0, 0, W, 60))), 0)
        self.assertEqual(_changed(ob.crop((0, 60, W, H)), oo.crop((0, 60, W, H))), 0)

    def test_output_in_range(self):
        img, depth = _scene((250, 250, 250), NEAR, [(0, 0, W // 2, H, (255, 30, 0), NEAR),
                                                     (40, 40, 140, 150, (0, 0, 0), NEAR)])
        for c in gm.apply(img, depth, {"L2G_FILL": 1.0, "L2G_BLEED": 1.0}).getdata():
            self.assertTrue(all(0 <= v <= 255 for v in c))


class TestShaderAgreesWithModel(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.src = _read(SHADER)
        cls.uni = _uniforms(cls.src)

    def test_defaults_match_model(self):
        for k, v in gm.DEFAULTS.items():
            self.assertIn(k, self.uni, k)
            self.assertAlmostEqual(float(self.uni[k]), v, places=9, msg=k)
        self.assertEqual(set(self.uni) - {"L2G_DEBUG"}, set(gm.DEFAULTS))

    def test_prefix_and_single_technique(self):
        for name in re.findall(r"(?m)^uniform\s+\w+\s+(\w+)", self.src):
            self.assertTrue(name.startswith("L2G_"), name)
        self.assertEqual(len(re.findall(r"technique\s+\w+", self.src)), 1)

    def test_constants_match_model(self):
        self.assertIn("#define L2G_HUD_DEPTH 1e-6", self.src)
        self.assertIn("#define L2G_CAP %.2f" % gm.CAP, self.src)
        self.assertIn("#define L2G_DEEP_LO %.2f" % gm.DEEP_LO, self.src)
        self.assertIn("#define L2G_DEEP_HI %.2f" % gm.DEEP_HI, self.src)
        self.assertIn("#define L2G_HUE_FLOOR %.2f" % gm.HUE_FLOOR, self.src)
        self.assertRegex(self.src, r"texture\s+\w+\s*:\s*DEPTH;")

    def test_pyramid_levels_and_gather(self):
        self.assertEqual(gm.DIVS, (16, 32, 64))
        for i, div in enumerate((4, 8, 16, 32, 64)):
            self.assertRegex(self.src, r"texture\s+L2G_C%dTex\s*\{\s*Width\s*=\s*BUFFER_WIDTH\s*/\s*%d;\s*"
                                       r"Height\s*=\s*BUFFER_HEIGHT\s*/\s*%d;\s*Format\s*=\s*RGBA16F;" % (i, div, div))
            self.assertRegex(self.src, r"texture\s+L2G_Z%dTex\s*\{\s*Width\s*=\s*BUFFER_WIDTH\s*/\s*%d;\s*"
                                       r"Height\s*=\s*BUFFER_HEIGHT\s*/\s*%d;\s*Format\s*=\s*R16F;" % (i, div, div))
        for lvl in (2, 3, 4):  # 1/16, 1/32, 1/64 feed the gather
            self.assertIn("gather(L2G_C%d, L2G_Z%d" % (lvl, lvl), self.src)

    def test_gather_uses_the_real_level_size_in_shader_and_model(self):
        # Levels are BUFFER_* / div truncated (1008 px: 1/32 = 31, 1/64 = 15). The gather maps uv to texels with
        # that size; the model must build its levels at the same size (PIL reduce rounds up: 31.5 -> 32).
        tsize = re.findall(r"gather\(L2G_C(\d), L2G_Z\1, L2G_TSIZE\((\w+)\)", self.src)
        self.assertEqual([(int(l), int(d)) for l, d in tsize], [(2, 16), (3, 32), (4, 64)])
        for w, h in ((1920, 1008), (1366, 768), (200, 120)):
            for _, arg in tsize:
                got = hlsl_expr.call(self.src, "L2G_TSIZE", (arg,), (w, h))
                self.assertEqual(got, (w // int(arg), h // int(arg)), (arg, w, h))
        w, h = 200, 120
        pyr = gm.Pyramid([(0.0, 0.0, 0.0)] * (w * h), [0.5] * (w * h), (w, h))
        self.assertEqual([lv[0] for lv in pyr.levels],
                         [hlsl_expr.call(self.src, "L2G_TSIZE", (arg,), (w, h)) for _, arg in tsize])

    @needs_fxc
    def test_compiles(self):
        with tempfile.TemporaryDirectory() as tmp:
            res = subprocess.run([FXC, SHADER, RESHADE_INCLUDE, os.path.join(tmp, "o.spv")],
                                 capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, res.stderr + res.stdout)
            self.assertIn("techniques=1", res.stdout)


class TestAbConfig(unittest.TestCase):
    def test_in_production_after_smaa_before_bloom_with_model_defaults(self):
        # Won the in-game A/B (2026-12-22): field (dwarf shadow on grass +5/+3 levels, olive and translucent; lit
        # grass unchanged), lake (water intact) and Einhasad temple (no harm); ~+2 points of GPU at 60 FPS.
        # A/B Down keeps production WITHOUT it for comparison.
        prod_kv = _kv(_read(PROD_TMPL))
        prod = prod_kv["effects"].split(":")
        self.assertEqual(prod[prod.index("smaa") + 1:prod.index("smaa") + 3], ["l2gi", "l2bloom"])
        self.assertEqual(prod_kv["l2gi"], "/mnt/disk4u/L2/config/l2fx/l2_gi.fx")
        for k, v in gm.DEFAULTS.items():
            self.assertAlmostEqual(float(prod_kv[k]), v, places=9, msg=k)
        self.assertEqual(prod_kv["L2G_DEBUG"], "0")
        ab = _kv(_read(AB_TMPL))
        self.assertEqual(ab["effects"].split(":"), prod)
        self.assertIn("l2gi", ab["effects2"].split(":"))  # l2gi won its A/B; Down is now the MXAO quality A/B
        self.assertEqual(ab["effects3"].split(":"), ["l2dp"])


if __name__ == "__main__":
    unittest.main()
