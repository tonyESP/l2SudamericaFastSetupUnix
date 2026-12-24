#!/usr/bin/env python3
"""
Tests for the HUD-masked bloom (config/l2fx/l2_bloom.fx, effect "l2bloom") and its Python reference model
(scripts/bloom_model.py), used for offline previews on real captures before any in-game A/B.

Why (docs/SHADER_ROADMAP.md §5, §6.2): after the gamut map, the next large-area, low-frequency cue is glare:
bright sources (sky behind silhouettes, lamps, spells) bleed light onto their surroundings like a lens or the
eye does. Done naively in an LDR game it washes the whole frame and halos the UI, which is why MMO presets
avoid it. The L2-specific advantage: the HUD clears depth to exactly 0, so it can neither emit nor receive.

Invariants locked here:
  * Pseudo-HDR: per-channel inverse Reinhard c / (1 - c), input capped at L2B_MAX_IN (0.97); only the energy
    above a soft-knee threshold emits, and the emission keeps the source's chroma.
  * Emission is decided per 4x4 block (mean linear colour), not per pixel: thin bright strokes (nameplates,
    shop signs, on-screen messages write depth, so the HUD mask misses them) average out with their dark
    background and never glow; lights >= 4 px still do. Threshold near clipping (pseudo-HDR 6 ~ sRGB 240): a
    white cloth at 230 is not a light source. Sky (depth == 1) emits only L2B_SKY of it (a sunset sky veiled
    the whole frame in the first preview).
  * Threshold is RELATIVE to the neighbourhood (32x18 grid of mean linear luma): a lamp on a dark wall glows,
    a large white wall or an evenly bright sky glows much less (L2B_RELATIVE).
  * HUD (depth <= 1e-6) neither emits nor receives: bit-exact. A frame with nothing above threshold is
    bit-exact too (the composite only adds what the pyramid carries).
  * Composite in pseudo-HDR with forward Reinhard: brightening rolls off toward white, never clips.
  * Shader defaults == model defaults; one technique; L2B_ prefix on every config key; 6-level pyramid from
    1/4 to 1/128 of the buffer.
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

import bloom_model as bm  # noqa: E402
import hlsl_expr  # noqa: E402
from PIL import Image  # noqa: E402

SHADER = os.path.join(PROJECT_ROOT, "config", "l2fx", "l2_bloom.fx")
PROD_TMPL = os.path.join(PROJECT_ROOT, "config", "vkBasalt.conf.template")
AB_TMPL = os.path.join(PROJECT_ROOT, "config", "vkBasalt.ab.conf.template")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from fxc_support import FXC, RESHADE_INCLUDE, needs_fxc  # noqa: E402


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
    """Number of differing pixels (assertEqual on 230k-pixel lists makes unittest diff them for minutes)."""
    return sum(1 for x, y in zip(a.getdata(), b.getdata()) if x != y)


def _scene(w, h, bg, lights=(), hud=()):
    """Image + depth: background colour bg, square lights (x, y, r, colour), HUD rects (x0, y0, x1, y1)."""
    img = Image.new("RGB", (w, h), bg)
    depth = [[0.999 for _ in range(w)] for _ in range(h)]
    px = img.load()
    for x, y, r, col in lights:
        for yy in range(y - r, y + r + 1):
            for xx in range(x - r, x + r + 1):
                px[xx, yy] = col
    for x0, y0, x1, y1 in hud:
        for yy in range(y0, y1):
            for xx in range(x0, x1):
                depth[yy][xx] = 0.0
    return img, depth


class TestEmission(unittest.TestCase):
    def test_pseudo_hdr_roundtrip_and_cap(self):
        for c in (0.0, 0.2, 0.5, 0.9, 0.97):
            self.assertAlmostEqual(bm.reinhard(bm.inv_reinhard(c)), c, places=9)
        self.assertAlmostEqual(bm.inv_reinhard(1.0), bm.inv_reinhard(bm.MAX_IN))

    def test_nothing_below_soft_knee(self):
        thr = bm.DEFAULTS["L2B_THRESHOLD"]
        knee = bm.DEFAULTS["L2B_KNEE"] * thr
        lum_lin = bm.reinhard(thr - knee - 0.01)  # linear grey whose pseudo-HDR luma is just under the knee
        self.assertEqual(bm.emission((lum_lin,) * 3, 0.0), (0.0, 0.0, 0.0))

    def test_monotonic(self):
        prev = -1.0
        for i in range(1, 98):
            e = bm.emission((i / 100,) * 3, 0.0)[0]
            self.assertGreaterEqual(e, prev)
            prev = e

    def test_continuous_across_the_knee(self):
        # greys stepped by 0.01 in pseudo-HDR luma through the whole knee: no jump (soft start, not a cut)
        prev = 0.0
        for i in range(50, 1000):
            e = bm.emission((bm.reinhard(i / 100),) * 3, 0.0)[0]
            self.assertLess(abs(e - prev), 0.02, i)
            prev = e

    def test_glow_has_the_visible_colour_of_the_source(self):
        # Energy comes from pseudo-HDR luma, colour from the visible (linear) source: per-channel pseudo-HDR
        # inflates a clipped channel (R 32x vs G 6.8x) and turned a warm-white lamp's halo orange.
        lin = (0.95, 0.60, 0.20)
        e = bm.emission(lin, 0.0)
        self.assertGreater(e[0], 0.0)
        self.assertAlmostEqual(e[1] / e[0], lin[1] / lin[0], places=6)
        self.assertAlmostEqual(e[2] / e[0], lin[2] / lin[0], places=6)
        near_white = tuple((v / 255) ** 2.2 for v in (255, 250, 240))
        e = bm.emission(near_white, 0.0)
        self.assertLess(e[0] / e[2], near_white[0] / near_white[2] + 1e-9)

    def test_neutral_whites_emit_a_fraction_coloured_lights_fully(self):
        # City/Giran previews 2026-12-22: white cloth and a white beard glowed like lamps. In LDR a clipped white
        # surface and a light have the same luma; in L2 light sources (fire, lanterns, magic, festive lights)
        # are coloured, white surfaces are neutral.
        grey = (0.95, 0.95, 0.95)
        full = {"L2B_NEUTRAL": 1.0}
        self.assertAlmostEqual(bm.emission(grey, 0.0)[0],
                               bm.DEFAULTS["L2B_NEUTRAL"] * bm.emission(grey, 0.0, full)[0], places=9)
        for srgb in ((255, 255, 218), (255, 224, 190)):  # clipped dwarf skin measured in the city capture
            lin = tuple((v / 255) ** 2.2 for v in srgb)
            self.assertAlmostEqual(bm.emission(lin, 0.0)[0],
                                   bm.DEFAULTS["L2B_NEUTRAL"] * bm.emission(lin, 0.0, full)[0], places=9)
        fire = (1.0, 0.36, 0.02)  # sRGB ~(255, 160, 40)
        self.assertAlmostEqual(bm.emission(fire, 0.0)[0], bm.emission(fire, 0.0, full)[0], places=9)
        self.assertLess(bm.DEFAULTS["L2B_NEUTRAL"], 0.5)

    def test_relative_threshold(self):
        lamp = (0.95, 0.90, 0.80)
        dark = bm.emission(lamp, 0.05)
        bright = bm.emission(lamp, 0.85)
        self.assertGreater(dark[0], 0.0)
        self.assertLess(bright[0], dark[0] * 0.5)


class TestApply(unittest.TestCase):
    # 640x360: a grid cell is 20x20 px, so a few-pixel lamp is small against its neighbourhood (as in 1920x1008)
    W, H = 640, 360

    def test_dark_frame_is_bit_exact(self):
        img, depth = _scene(self.W, self.H, (60, 70, 80))
        self.assertEqual(_changed(bm.apply(img, depth), img), 0)

    def test_lamp_glows_with_falloff_and_never_clips(self):
        img, depth = _scene(self.W, self.H, (25, 25, 30), lights=[(320, 180, 4, (255, 240, 200))])
        out = bm.apply(img, depth, {"L2B_INTENSITY": 0.5}).load()
        near, mid, far = out[327, 180], out[337, 180], out[600, 180]
        self.assertGreater(near[0], mid[0])
        self.assertGreater(mid[0], 25)
        self.assertLessEqual(far[0], mid[0])
        self.assertGreater(near[0] - 25, near[2] - 30)  # warm lamp, warm glow
        for y in range(self.H):
            for x in range(self.W):
                self.assertTrue(all(0 <= v <= 255 for v in out[x, y]))

    def test_hud_receives_nothing(self):
        img, depth = _scene(self.W, self.H, (25, 25, 30), lights=[(320, 180, 4, (255, 250, 240))],
                            hud=[(326, 170, 380, 190)])
        out = bm.apply(img, depth, {"L2B_INTENSITY": 0.5})
        src, res = img.load(), out.load()
        changed = 0
        for y in range(self.H):
            for x in range(self.W):
                if depth[y][x] <= bm.HUD_DEPTH:
                    self.assertEqual(res[x, y], src[x, y], (x, y))
                elif res[x, y] != src[x, y]:
                    changed += 1
        self.assertGreater(changed, 0)

    def test_hud_emits_nothing(self):
        img, depth = _scene(self.W, self.H, (25, 25, 30), lights=[(320, 180, 6, (255, 255, 255))],
                            hud=[(312, 172, 329, 189)])
        out = bm.apply(img, depth, {"L2B_INTENSITY": 0.5})
        self.assertEqual(_changed(out, img), 0)

    def test_thin_bright_text_does_not_glow(self):
        # nameplates / shop signs / on-screen messages write depth: 1-2 px strokes of saturated light colours on
        # dark backgrounds. City preview 2026-12-22: per-pixel emission put neon halos on every name.
        img, depth = _scene(self.W, self.H, (20, 22, 28))
        px = img.load()
        for row in range(150, 172, 3):          # 1-px lines every 3 px
            for x in range(250, 390):
                px[x, row] = (90, 230, 240)     # cyan names
        for x in range(250, 390, 3):            # plus 2-px vertical strokes (bold letters)
            for y in range(180, 192):
                px[x, y] = px[x + 1, y] = (255, 255, 255)
        self.assertEqual(_changed(bm.apply(img, depth, {"L2B_INTENSITY": 0.5}), img), 0)

    def test_white_cloth_is_not_a_light(self):
        img, depth = _scene(self.W, self.H, (25, 25, 30), lights=[(320, 180, 20, (230, 228, 222))])
        self.assertEqual(_changed(bm.apply(img, depth), img), 0)

    def test_sky_emits_only_a_fraction(self):
        # Sunset preview 2026-12-22: a bright sky (depth == 1, more than half the frame) veiled the whole scene.
        # The sky is not a light source (bar the sun): it emits L2B_SKY of what a world surface would.
        img, depth = _scene(self.W, self.H, (25, 25, 30), lights=[(320, 180, 4, (250, 250, 250))])
        sky_depth = [[1.0 if (abs(x - 320) <= 4 and abs(y - 180) <= 4) else v for x, v in enumerate(row)]
                     for y, row in enumerate(depth)]
        world = bm.apply(img, depth).load()[320, 191][0] - 25
        sky = bm.apply(img, sky_depth).load()[320, 191][0] - 25
        self.assertGreater(world, 0)
        self.assertLess(sky, world * 0.5)
        self.assertGreaterEqual(sky, 0)

    def test_relative_threshold_mutes_big_areas_not_lamps(self):
        # a large bright area still glares at its border (physical), but its interior stops emitting: the
        # relative threshold must cut the wall's glow clearly and leave a small lamp's glow almost intact
        absolute = {"L2B_RELATIVE": 0.0}
        lamp_img, d1 = _scene(self.W, self.H, (25, 25, 30), lights=[(320, 180, 4, (250, 250, 250))])
        wall_img, d2 = _scene(self.W, self.H, (25, 25, 30), lights=[(160, 180, 40, (250, 250, 250))])
        lamp_rel = bm.apply(lamp_img, d1).load()[320, 188][0] - 25  # 4 px below the lamp
        lamp_abs = bm.apply(lamp_img, d1, absolute).load()[320, 188][0] - 25
        wall_rel = bm.apply(wall_img, d2).load()[160, 240][0] - 25  # 20 px below the wall (wide halo)
        wall_abs = bm.apply(wall_img, d2, absolute).load()[160, 240][0] - 25
        self.assertGreater(lamp_rel, 0)
        self.assertGreaterEqual(lamp_rel, lamp_abs * 0.9)
        self.assertLess(wall_rel, wall_abs * 0.75)


class TestShaderAgreesWithModel(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.src = _read(SHADER)
        cls.uni = _uniforms(cls.src)

    def test_defaults_match_model(self):
        for k, v in bm.DEFAULTS.items():
            self.assertIn(k, self.uni, k)
            self.assertAlmostEqual(float(self.uni[k]), v, places=9, msg=k)
        self.assertEqual(set(self.uni) - {"L2B_DEBUG"}, set(bm.DEFAULTS))

    def test_prefix_and_single_technique(self):
        for name in re.findall(r"(?m)^uniform\s+\w+\s+(\w+)", self.src):
            self.assertTrue(name.startswith("L2B_"), name)
        self.assertEqual(len(re.findall(r"technique\s+\w+", self.src)), 1)

    def test_constants_match_model(self):
        self.assertIn("#define L2B_HUD_DEPTH 1e-6", self.src)
        self.assertIn("#define L2B_MAX_IN %.2f" % bm.MAX_IN, self.src)
        self.assertIn("#define L2B_LEVELS %d" % bm.LEVELS, self.src)
        self.assertIn("#define L2B_CHROMA_LO %.2f" % bm.CHROMA_LO, self.src)
        self.assertIn("#define L2B_CHROMA_HI %.2f" % bm.CHROMA_HI, self.src)
        self.assertEqual(bm.BLOCK, 4)
        self.assertIn("float2 base = floor(pos.xy) * 4.0;", self.src)
        self.assertEqual((bm.GRID_W, bm.GRID_H), (32, 18))
        self.assertRegex(self.src, r"texture\s+L2B_GridTex\s*\{\s*Width\s*=\s*32;\s*Height\s*=\s*18;")
        self.assertRegex(self.src, r"texture\s+\w+\s*:\s*DEPTH;")

    def test_pyramid_quarter_to_one_128th(self):
        for i, div in enumerate((4, 8, 16, 32, 64, 128)):
            self.assertRegex(self.src, r"texture\s+L2B_Down%dTex\s*\{\s*Width\s*=\s*BUFFER_WIDTH\s*/\s*%d;\s*"
                                       r"Height\s*=\s*BUFFER_HEIGHT\s*/\s*%d;\s*Format\s*=\s*RGBA16F;" % (i, div, div))

    def test_pyramid_texel_is_the_real_level_size(self):
        # Levels are BUFFER / div with integer division: at 1008 px high 1/128 is 7 texels, not 7.875, so a texel
        # of div x one pixel put Down5 taps ~12 % off. Every down13/tent9 tap must use 1 / int(BUFFER / div) of
        # the level it actually samples, on both axes.
        divs = {"Down%d" % i: d for i, d in enumerate((4, 8, 16, 32, 64, 128))}
        divs.update({"Up%d" % i: d for i, d in enumerate((4, 8, 16, 32, 64))})
        calls = re.findall(r"(?:down13|tent9)\(L2B_(\w+),\s*uv,\s*L2B_TEXEL\(([^)]*)\)\)", self.src)
        self.assertEqual(len(calls), 11)  # 5 down + 5 up + composite
        for w, h in ((1920, 1008), (1366, 768), (1280, 720), (2560, 1440), (1919, 1007)):
            px = hlsl_expr.V(1.0 / w, 1.0 / h)
            for tex, arg in calls:
                got = hlsl_expr.call(self.src, "L2B_TEXEL", (arg,), (w, h), {"L2B_PX": px})
                div = divs[tex]
                want = (1.0 / (w // div), 1.0 / (h // div))
                self.assertAlmostEqual(got[0], want[0], places=12, msg="%s x at %dx%d" % (tex, w, h))
                self.assertAlmostEqual(got[1], want[1], places=12, msg="%s y at %dx%d" % (tex, w, h))

    def test_box_resize_keeps_a_lone_light(self):
        # PIL resize(BOX) on float images returned all zeros for 80x45 -> 40x22 with one bright texel
        im = Image.new("F", (80, 45), 0.0)
        im.putpixel((40, 22), 45.0)
        out = bm.box_resize(im, (40, 22))
        self.assertAlmostEqual(sum(out.getdata()) * (80 * 45) / (40 * 22), 45.0, places=6)
        flat = Image.new("F", (63, 45), 0.7)
        self.assertTrue(all(abs(v - 0.7) < 1e-6 for v in bm.box_resize(flat, (31, 22)).getdata()))

    def test_model_pyramid_has_the_shader_level_sizes(self):
        # The shader's levels are BUFFER_* / div truncated; PIL reduce rounds up (40x22.5 -> 40x23), which
        # put the model's halo on a different grid than the shader's at non-power-of-two heights.
        w, h = 520, 264  # 1/16 = 32.5 x 16.5
        qw, qh = w // bm.BLOCK, h // bm.BLOCK
        levels = bm.pyramid([[(0.0, 0.0, 0.0)] * qw for _ in range(qh)])
        self.assertEqual(len(levels), bm.LEVELS)
        for i, div in enumerate((4, 8, 16, 32, 64, 128)):
            self.assertEqual(levels[i][0].size, (w // div, h // div), div)

    @needs_fxc
    def test_compiles(self):
        with tempfile.TemporaryDirectory() as tmp:
            res = subprocess.run([FXC, SHADER, RESHADE_INCLUDE, os.path.join(tmp, "o.spv")],
                                 capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, res.stderr + res.stdout)
            self.assertIn("techniques=1", res.stdout)


class TestAbConfig(unittest.TestCase):
    def test_in_production_after_smaa_with_model_defaults(self):
        # Won the in-game A/B (2026-12-22, Goddard temple: +6..7 levels of warm glare around torches, 0 on
        # floor, HUD and names, reproduced in two rounds).
        prod_kv = _kv(_read(PROD_TMPL))
        prod = prod_kv["effects"].split(":")
        self.assertEqual(prod[prod.index("smaa") + 1:prod.index("smaa") + 3], ["l2gi", "l2bloom"])
        self.assertEqual(prod_kv["l2bloom"], "/mnt/disk4u/L2/config/l2fx/l2_bloom.fx")
        for k, v in bm.DEFAULTS.items():
            self.assertAlmostEqual(float(prod_kv[k]), v, places=9, msg=k)
        self.assertEqual(prod_kv["L2B_DEBUG"], "0")
        self.assertEqual(_kv(_read(AB_TMPL))["effects"].split(":"), prod)


if __name__ == "__main__":
    unittest.main()
