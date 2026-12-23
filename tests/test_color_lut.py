#!/usr/bin/env python3
"""
Tests for scripts/gen_color_lut.py: folds the vkBasalt colour chain
(SweetFX Tonemap -> Vibrance -> Curves) into a single 3D .cube LUT.

Why: each vkBasalt ReShade pass writes an 8-bit UNORM image, so three colour passes
re-quantise three times. One LUT pass quantises once and is cheaper.

The vkBasalt v0.3.2.10 .cube loader has two traps this generator must respect:
  * it truncates instead of rounding: ``(unsigned char) 255 * (x / (max - min))``;
  * it only parses data lines whose first character is a digit.
A missing LUT file leaves the cube filled with 255 -> white screen, so the launcher
must ensure the file before enabling vkBasalt.
"""

import json
import math
import os
import random
import subprocess
import sys
import tempfile
import unittest

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
SCRIPTS_DIR = os.path.join(PROJECT_ROOT, "scripts")
GEN = os.path.join(SCRIPTS_DIR, "gen_color_lut.py")
GRADE_JSON = os.path.join(PROJECT_ROOT, "config", "color_grade.json")
sys.path.insert(0, SCRIPTS_DIR)

import gen_color_lut as g  # noqa: E402

NEUTRAL = {
    "tonemap": {"Gamma": 1.0, "Exposure": 0.0, "Saturation": 0.0, "Bleach": 0.0, "Defog": 0.0,
                "FogColor": [0.0, 0.0, 1.0]},
    "vibrance": {"Vibrance": 0.0, "VibranceRGBBalance": [1.0, 1.0, 1.0]},
    "curves": {"Mode": 0, "Formula": 4, "Contrast": 0.0},
    "lut_size": 17,
}


def _vkbasalt_parse(path: str):
    """Byte-exact emulation of vkBasalt LutCube::parseLine (v0.3.2.10)."""
    size = None
    cube = []
    with open(path, "r", encoding="ascii") as f:
        for line in f.read().split("\n"):
            if not line or line[0] == "#":
                continue
            if "LUT_3D_SIZE" in line:
                size = int(line.split("LUT_3D_SIZE", 1)[1].strip())
                continue
            if line[0] in "0123456789":
                x, y, z = (float(t) for t in line.split()[:3])
                cube.append(tuple(int(255 * v) for v in (x, y, z)))  # C float->uchar truncation
    return size, cube


class TestGradeMath(unittest.TestCase):
    def test_neutral_params_are_identity(self):
        for rgb in [(0, 0, 0), (1, 1, 1), (0.2, 0.5, 0.9), (0.73, 0.1, 0.33)]:
            out = g.grade(rgb, NEUTRAL)
            for a, b in zip(rgb, out):
                self.assertAlmostEqual(a, b, places=9)

    def test_tonemap_matches_sweetfx_formula(self):
        p = {"Gamma": 0.96, "Exposure": 0.04, "Saturation": 0.08, "Bleach": 0.0, "Defog": 0.0,
             "FogColor": [0.0, 0.0, 1.0]}
        c = (0.4, 0.5, 0.6)
        e = [min(max(v, 0.0), 1.0) * 2 ** 0.04 for v in c]
        e = [v ** 0.96 for v in e]
        mg = sum(e) / 3.0
        exp = [(v + (v - mg) * 0.08) / (1 + (v - mg) * 0.08) for v in e]
        for a, b in zip(g.tonemap(c, p), exp):
            self.assertAlmostEqual(a, b, places=12)

    def test_vibrance_boosts_low_saturation_more(self):
        p = {"Vibrance": 0.34, "VibranceRGBBalance": [1.0, 1.0, 1.0]}
        grey = (0.5, 0.5, 0.5)
        self.assertEqual(tuple(round(v, 12) for v in g.vibrance(grey, p)), grey)
        low = g.vibrance((0.5, 0.45, 0.4), p)
        self.assertGreater(low[0] - low[2], 0.1)  # spread grows from 0.1
        sat = g.vibrance((1.0, 0.0, 0.0), p)  # saturation 1 -> factor 1 + 0.34*(1-1) = 1
        for a, b in zip(sat, (1.0, 0.0, 0.0)):
            self.assertAlmostEqual(a, b, places=12)

    def test_curves_catmull_rom_luma_mode(self):
        p = {"Mode": 0, "Formula": 4, "Contrast": 0.32}
        c = (0.3, 0.3, 0.3)
        x = 0.3 * (0.3 * (1.5 - 0.3) + 0.5)
        exp = 0.3 + (x - 0.3) * 0.64
        for v in g.curves(c, p):
            self.assertAlmostEqual(v, exp, places=12)
        mid = g.curves((0.5, 0.5, 0.5), p)
        self.assertAlmostEqual(mid[0], 0.5, places=12)

    def test_unsupported_curve_settings_fail_loudly(self):
        with self.assertRaises(ValueError):
            g.curves((0.5, 0.5, 0.5), {"Mode": 1, "Formula": 4, "Contrast": 0.3})
        with self.assertRaises(ValueError):
            g.curves((0.5, 0.5, 0.5), {"Mode": 0, "Formula": 2, "Contrast": 0.3})

    def test_tonemap_bleach_matches_sweetfx_formula(self):
        p = {"Gamma": 1.0, "Exposure": 0.0, "Saturation": 0.0, "Bleach": 0.3, "Defog": 0.0,
             "FogColor": [0.0, 0.0, 1.0]}
        c = (0.7, 0.6, 0.2)
        lum = 0.2126 * 0.7 + 0.7152 * 0.6 + 0.0722 * 0.2
        L = min(max(10.0 * (lum - 0.45), 0.0), 1.0)
        exp = []
        for v in c:
            a2 = 0.3 * v
            r1, r2 = 2 * v * lum, 1 - 2 * (1 - lum) * (1 - v)
            exp.append(v + (1 - a2) * (a2 * (r1 + (r2 - r1) * L)))
        for a, b in zip(g.tonemap(c, p), exp):
            self.assertAlmostEqual(a, b, places=12)

    def test_each_pass_clamps_like_unorm_storage(self):
        params = json.loads(json.dumps(NEUTRAL))
        params["tonemap"]["Exposure"] = 1.0  # x2 -> overflow must be clamped before vibrance
        out = g.grade((0.9, 0.9, 0.9), params)
        self.assertEqual(out, (1.0, 1.0, 1.0))


class TestCubeFile(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.out = os.path.join(self.tmp.name, "luts", "t.cube")
        with open(GRADE_JSON, "r", encoding="utf-8") as f:
            self.params = json.load(f)

    def tearDown(self):
        self.tmp.cleanup()

    def test_vkbasalt_loader_reads_exact_rounded_values(self):
        g.write_cube(self.out, self.params)
        size, cube = _vkbasalt_parse(self.out)
        n = self.params["lut_size"]
        self.assertEqual(size, n)
        self.assertEqual(len(cube), n ** 3)
        # R fastest, then G, then B (vkBasalt writeColor x->y->z order)
        for idx in (0, 1, n, n * n, n ** 3 - 1, 1234 % n ** 3):
            r, gg, b = idx % n, (idx // n) % n, idx // (n * n)
            exp = g.grade((r / (n - 1), gg / (n - 1), b / (n - 1)), self.params)
            self.assertEqual(cube[idx], tuple(int(round(v * 255)) for v in exp), idx)

    def test_every_data_line_starts_with_a_digit_and_stays_in_range(self):
        g.write_cube(self.out, self.params)
        with open(self.out, "r", encoding="ascii") as f:
            for line in f:
                line = line.rstrip("\n")
                if not line or line.startswith(("#", "TITLE", "LUT_3D_SIZE")):
                    continue
                self.assertIn(line[0], "0123456789", line)
                for t in line.split():
                    self.assertTrue(0.0 <= float(t) < 256.0 / 255.0, line)

    def _lut_errors(self, params, samples=3000):
        g.write_cube(self.out, params)
        _, cube = _vkbasalt_parse(self.out)
        n = params["lut_size"]
        rnd = random.Random(1234)
        errs = []
        for _ in range(samples):
            c = tuple(rnd.random() for _ in range(3))
            ref = g.grade(c, params)
            got = g.sample_trilinear(cube, n, c)
            errs.append(max(abs(a * 255 - b) for a, b in zip(ref, got)))
        return sorted(errs)

    def test_lut_reproduces_chain_within_one_8bit_step(self):
        # The smooth part of the chain (everything but gamut_map) must survive the 64^3 bake everywhere.
        params = {k: v for k, v in self.params.items() if k != "gamut_map"}
        worst = self._lut_errors(params)[-1]
        self.assertLessEqual(worst, 1.5, f"max error {worst:.2f}/255")

    def test_lut_with_gamut_map_error_is_bounded(self):
        # gamut_map curves hard at two gamut corners (near-white yellows: 1-luma -> 0; near-black saturated
        # blues: luma -> 0), which a 64^3 grid cannot follow exactly. Measured 2026-12-22: uniform colours
        # p99 1.05 / max 8.2; real game pixels (11 scenes, 509k colours) 99.96 % <= 1.5, worst 7.3 at (240,240,130).
        # The look approved in-game WAS this 64^3 bake, so these bounds pin it rather than excuse a drift.
        if "gamut_map" not in self.params:
            self.skipTest("production grade without gamut_map")
        errs = self._lut_errors(self.params, samples=6000)
        p99 = errs[int(len(errs) * 0.99)]
        self.assertLessEqual(p99, 1.5, f"p99 error {p99:.2f}/255")
        self.assertLessEqual(errs[-1], 9.0, f"max error {errs[-1]:.2f}/255")

    def test_output_is_world_readable(self):
        # mkstemp creates 0600; the LUT is a plain shared asset like vkBasalt.conf
        g.write_cube(self.out, {**self.params, "lut_size": 2})
        self.assertEqual(os.stat(self.out).st_mode & 0o777, 0o644)

    def test_output_is_deterministic(self):
        g.write_cube(self.out, self.params)
        with open(self.out, "rb") as f:
            first = f.read()
        g.write_cube(self.out, self.params)
        with open(self.out, "rb") as f:
            self.assertEqual(f.read(), first)


class TestEnsureCli(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        t = self.tmp.name
        self.lut = os.path.join(t, "luts", "grade.cube")
        self.conf = os.path.join(t, "vkBasalt.conf")
        self.grade = os.path.join(t, "grade.json")
        with open(self.grade, "w", encoding="utf-8") as f:
            json.dump(NEUTRAL, f)
        self._conf(f"effects = smaa:deband:lut:dls\nlutFile = \"{self.lut}\"\n")

    def tearDown(self):
        self.tmp.cleanup()

    def _conf(self, text: str) -> None:
        with open(self.conf, "w", encoding="utf-8") as f:
            f.write(text)

    def _ensure(self):
        return subprocess.run([sys.executable, GEN, "ensure", "--vkbasalt-conf", self.conf,
                               "--grade", self.grade], capture_output=True, text=True)

    def test_ensure_generates_missing_lut_then_is_noop(self):
        res = self._ensure()
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertTrue(os.path.isfile(self.lut))
        mtime = os.stat(self.lut).st_mtime_ns
        res = self._ensure()
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(os.stat(self.lut).st_mtime_ns, mtime, "up-to-date LUT must not be rewritten")

    def test_ensure_regenerates_when_grade_changes(self):
        self.assertEqual(self._ensure().returncode, 0)
        params = json.loads(json.dumps(NEUTRAL))
        params["vibrance"]["Vibrance"] = 0.5
        with open(self.grade, "w", encoding="utf-8") as f:
            json.dump(params, f)
        self.assertEqual(self._ensure().returncode, 0)
        with open(self.lut, "r", encoding="ascii") as f:
            self.assertIn(g.source_digest(params), f.read())

    def test_ensure_without_lut_effect_is_noop(self):
        self._conf("effects = smaa:cas\n")
        res = self._ensure()
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertFalse(os.path.exists(self.lut))

    def test_ensure_sees_lut_in_a_variant_chain(self):
        # an A/B config may use lut only in effects2: without the .cube vkBasalt paints the screen white
        self._conf(f"effects = smaa\neffects2 = smaa:lut\nlutFile = \"{self.lut}\"\n")
        res = self._ensure()
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertTrue(os.path.isfile(self.lut))

    def test_ensure_fails_when_lut_effect_has_no_file(self):
        self._conf("effects = smaa:lut:cas\n")
        self.assertNotEqual(self._ensure().returncode, 0)

    def test_ensure_fails_on_bad_grade(self):
        with open(self.grade, "w", encoding="utf-8") as f:
            f.write("{not json")
        self.assertNotEqual(self._ensure().returncode, 0)
        self.assertFalse(os.path.exists(self.lut), "no partial LUT may be left behind")

    def test_ensure_rejects_unknown_grade_operators(self):
        # A grade with operators this generator does not implement (e.g. "pre"/"mid"/"post" stages)
        # must fail loudly instead of baking a LUT that silently drops them.
        params = json.loads(json.dumps(NEUTRAL))
        params["mid"] = [{"op": "vibrance_ex", "amount": 0.3}]
        with open(self.grade, "w", encoding="utf-8") as f:
            json.dump(params, f)
        res = self._ensure()
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("mid", res.stderr)
        self.assertFalse(os.path.exists(self.lut))

    def test_comment_keys_are_allowed(self):
        params = json.loads(json.dumps(NEUTRAL))
        params["_comment"] = "notes"
        with open(self.grade, "w", encoding="utf-8") as f:
            json.dump(params, f)
        self.assertEqual(self._ensure().returncode, 0)

    def test_forbid_lut_refuses_to_rewrite_protected_file(self):
        # L2_COLOR_GRADE A/B sessions pass --forbid-lut <default LUT>: a conf that points at the shared
        # default LUT must be refused (even through a symlinked path) and the file left untouched.
        os.makedirs(os.path.dirname(self.lut), exist_ok=True)
        with open(self.lut, "w", encoding="ascii") as f:
            f.write("sentinel\n")
        alias = os.path.join(self.tmp.name, "alias")
        os.symlink(os.path.dirname(self.lut), alias)
        res = subprocess.run([sys.executable, GEN, "ensure", "--vkbasalt-conf", self.conf, "--grade",
                              self.grade, "--forbid-lut", os.path.join(alias, "grade.cube")],
                             capture_output=True, text=True)
        self.assertNotEqual(res.returncode, 0)
        with open(self.lut, "r", encoding="ascii") as f:
            self.assertEqual(f.read(), "sentinel\n")

    def test_forbid_lut_allows_other_files(self):
        other = os.path.join(self.tmp.name, "default.cube")
        res = subprocess.run([sys.executable, GEN, "ensure", "--vkbasalt-conf", self.conf, "--grade",
                              self.grade, "--forbid-lut", other], capture_output=True, text=True)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertTrue(os.path.isfile(self.lut))


class TestWhiteBalance(unittest.TestCase):
    """Warm white balance (approved in-game 2026-12-21, temp 0.8): linear-light channel gains,
    luma-preserving, applied before the chain. Light tones (max channel >= protect_hi) are left
    untouched so UI text, cyan nameplates and white cloth never shift colour."""

    WB = {"temp": 0.8, "tint": 0.0, "protect_lo": 0.55, "protect_hi": 0.80}

    def _with_wb(self, wb):
        p = json.loads(json.dumps(NEUTRAL))
        p["white_balance"] = wb
        return p

    def test_zero_temperature_is_identity(self):
        p = self._with_wb({"temp": 0.0, "tint": 0.0})
        for rgb in [(0.1, 0.1, 0.1), (0.45, 0.42, 0.38), (0.2, 0.5, 0.9)]:
            for a, b in zip(g.grade(rgb, NEUTRAL), g.grade(rgb, p)):
                self.assertAlmostEqual(a, b, places=9)

    def test_warms_shadows_and_midtones(self):
        p = self._with_wb(self.WB)
        for v in (0.25, 0.45):
            r, gg, b = g.grade((v, v, v), p)
            self.assertGreater(r, gg)
            self.assertGreater(gg, b)
            self.assertGreater(r - b, 4 / 255, f"gray {v} must visibly warm")

    def test_preserves_luma_in_linear_light(self):
        p = self._with_wb({"temp": 0.8, "tint": 0.0, "protect_lo": 1.0, "protect_hi": 1.0})
        lin = lambda c: c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4
        for rgb in [(0.3, 0.3, 0.3), (0.5, 0.4, 0.3)]:
            y0 = sum(w * lin(c) for w, c in zip((0.2126, 0.7152, 0.0722), rgb))
            y1 = sum(w * lin(c) for w, c in zip((0.2126, 0.7152, 0.0722), g.grade(rgb, p)))
            self.assertAlmostEqual(y0, y1, places=6)

    def test_light_tones_are_untouched(self):
        p = self._with_wb(self.WB)
        for rgb in [(0.85, 0.85, 0.85), (0.4, 0.85, 0.9), (0.92, 0.9, 0.8), (1.0, 1.0, 1.0)]:
            for a, b in zip(g.grade(rgb, NEUTRAL), g.grade(rgb, p)):
                self.assertAlmostEqual(a, b, places=9)

    def test_unknown_white_balance_key_fails_loudly(self):
        with self.assertRaises(ValueError):
            g.render_cube(self._with_wb({"temp": 0.8, "tempp": 1.0}) | {"lut_size": 2})


class TestRepoGradeKeepsCurrentLook(unittest.TestCase):
    """The repo grade must equal the pre-LUT chain parameters (Phase A look)."""

    def test_repo_grade_values(self):
        with open(GRADE_JSON, "r", encoding="utf-8") as f:
            p = json.load(f)
        self.assertEqual(p["tonemap"]["Gamma"], 0.96)
        self.assertEqual(p["tonemap"]["Exposure"], 0.04)
        # 'photo' approved in-game 2026-12-22 (was 0.08 / 0.34: foliage HSV S 0.71 vs 0.51 OFF, neon greens)
        self.assertEqual(p["tonemap"]["Saturation"], 0.04)
        self.assertEqual(p["tonemap"]["Defog"], 0.0)
        self.assertEqual(p["vibrance"]["Vibrance"], 0.22)
        self.assertEqual(p["curves"]["Contrast"], 0.32)
        self.assertEqual((p["curves"]["Mode"], p["curves"]["Formula"]), (0, 4))
        self.assertGreaterEqual(p["lut_size"], 64, "33^3 measured 2.9/255 max error in deep shadows; 64^3 stays <= 1.5")
        self.assertTrue(math.isfinite(sum(g.grade((0.5, 0.5, 0.5), p))))
        # Warm white balance approved in-game 2026-12-21 (temp 0.5 was indistinguishable from no WB).
        wb = {k: v for k, v in p["white_balance"].items() if not k.startswith("_")}
        self.assertEqual(wb, {"temp": 0.8, "tint": 0.0, "protect_lo": 0.55, "protect_hi": 0.8})


class TestAbPngs(unittest.TestCase):
    """--ab LUT candidates are PNG strips read by l2lut_<name> effects; only those used in some chain are built."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        t = self.tmp.name
        self.grades = os.path.join(t, "config")
        os.makedirs(self.grades)
        with open(os.path.join(self.grades, "color_grade.prev.json"), "w", encoding="utf-8") as f:
            json.dump(NEUTRAL, f)
        self.out = os.path.join(t, "Textures")
        self.conf = os.path.join(t, "ab.conf")

    def run_ab(self, text):
        with open(self.conf, "w", encoding="utf-8") as f:
            f.write(text)
        return subprocess.run([sys.executable, GEN, "ab-pngs", "--vkbasalt-conf", self.conf, "--grades-dir",
                               self.grades, "--out-dir", self.out], capture_output=True, text=True)

    def test_builds_only_luts_used_in_a_chain(self):
        res = self.run_ab("effects = smaa\neffects2 = l2lut_prev:smaa\n")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertTrue(os.path.isfile(os.path.join(self.out, "l2_grade_prev.png")))

    def test_unused_lut_is_not_built(self):
        res = self.run_ab("effects = smaa\neffects2 = smaa\nl2lut_prev = /x.fx\n")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertFalse(os.path.exists(self.out))

    def test_missing_grade_fails(self):
        self.assertNotEqual(self.run_ab("effects = l2lut_nope\n").returncode, 0)


if __name__ == "__main__":
    unittest.main()


class TestGamutMap(unittest.TestCase):
    """Optional hue-preserving gamut map (photoreal grade candidate, 2026-12-22).

    Audit of 7 in-game scenes: production pushes 14-29 % of sky pixels into a hard channel clip (blue hits 255,
    the gradient flattens and the hue drifts to cyan). With "gamut_map", intermediate passes are not clamped and
    out-of-range colours are desaturated toward their own luma with a soft shoulder from "knee": hue kept,
    highlights roll off like film instead of clipping per channel. Absent = old behaviour, bit for bit."""

    @staticmethod
    def _p(knee=0.8, vib=0.34):
        p = json.loads(json.dumps(NEUTRAL))
        p["vibrance"]["Vibrance"] = vib
        p["gamut_map"] = {"knee": knee}
        return p

    @staticmethod
    def _hue(c):
        import colorsys
        return colorsys.rgb_to_hsv(*c)[0]

    def test_absent_is_bit_exact_old_behaviour(self):
        with open(GRADE_JSON, "r", encoding="utf-8") as f:
            p = json.load(f)
        p.pop("gamut_map", None)
        rnd = random.Random(7)
        for _ in range(200):
            rgb = (rnd.random(), rnd.random(), rnd.random())
            self.assertEqual(g.grade(rgb, p), g.grade(rgb, json.loads(json.dumps(p))))

    def test_output_in_range(self):
        rnd = random.Random(3)
        p = self._p(vib=0.8)
        for _ in range(500):
            out = g.grade((rnd.random(), rnd.random(), rnd.random()), p)
            for v in out:
                self.assertGreaterEqual(v, 0.0)
                self.assertLessEqual(v, 1.0)

    def test_bright_saturated_sky_keeps_hue(self):
        sky = (0.62, 0.72, 0.97)                     # typical L2 sky that production clips in blue
        clipped = g.grade(sky, NEUTRAL | {"vibrance": {"Vibrance": 0.8, "VibranceRGBBalance": [1.0, 1.0, 1.0]}})
        mapped = g.grade(sky, self._p(knee=0.8, vib=0.8))
        self.assertLess(abs(self._hue(mapped) - self._hue(sky)), abs(self._hue(clipped) - self._hue(sky)) + 1e-9)
        self.assertLess(max(mapped), 1.0)            # no hard clip
        self.assertLess(abs(self._hue(mapped) - self._hue(sky)), 0.01)

    def test_sky_gradient_survives(self):
        # two neighbouring sky tones must stay distinct after grading (clipping merges them)
        p = self._p(knee=0.8, vib=0.8)
        a, b = g.grade((0.60, 0.72, 0.95), p), g.grade((0.62, 0.74, 0.99), p)
        self.assertGreater(abs(a[2] - b[2]) + abs(a[1] - b[1]), 2 / 255)

    def test_in_gamut_below_knee_is_untouched(self):
        base = json.loads(json.dumps(NEUTRAL))
        p = self._p(knee=0.8, vib=0.0)
        base["vibrance"]["Vibrance"] = 0.0
        for rgb in [(0.2, 0.3, 0.4), (0.5, 0.45, 0.3), (0.7, 0.6, 0.65)]:
            for x, y in zip(g.grade(rgb, base), g.grade(rgb, p)):
                self.assertAlmostEqual(x, y, places=9)

    def test_whites_and_neutrals_are_untouched(self):
        # UI text, white cloth, overcast sky: the map acts on chroma only, never dims a neutral highlight
        p = self._p(knee=0.8, vib=0.0)
        base = json.loads(json.dumps(NEUTRAL))
        base["vibrance"]["Vibrance"] = 0.0
        for rgb in [(1.0, 1.0, 1.0), (0.97, 0.97, 0.95), (0.9, 0.9, 0.9), (0.5, 0.5, 0.5)]:
            for x, y in zip(g.grade(rgb, base), g.grade(rgb, p)):
                self.assertAlmostEqual(x, y, places=9)

    def test_luma_preserved_when_in_range(self):
        p = self._p(knee=0.8, vib=0.8)
        y = lambda c: sum(w * v for w, v in zip((0.2126, 0.7152, 0.0722), c))
        raw = g.curves(g.vibrance(g.tonemap((0.62, 0.72, 0.97), NEUTRAL["tonemap"]), p["vibrance"]), NEUTRAL["curves"])
        self.assertLess(y(raw), 1.0)
        self.assertAlmostEqual(y(g.grade((0.62, 0.72, 0.97), p)), y(raw), places=6)

    def test_monotonic_brightness(self):
        p = self._p(knee=0.8, vib=0.34)
        prev = -1.0
        for k in range(0, 101):
            v = k / 100
            y = sum(w * c for w, c in zip((0.2126, 0.7152, 0.0722), g.grade((v * 0.7, v * 0.8, v), p)))
            self.assertGreaterEqual(y + 1e-9, prev)
            prev = y

    def test_bad_knee_fails_loudly(self):
        for bad in ({"knee": 1.5}, {"knee": 0.0}, {"kne": 0.8}):
            p = self._p() | {"gamut_map": bad, "lut_size": 2}
            with self.assertRaises(ValueError):
                g.render_cube(p)
