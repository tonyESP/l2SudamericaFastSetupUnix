#!/usr/bin/env python3
"""
Tests for the in-game A/B of colour-grade candidates (config/l2fx/l2_lut*.fx + PNG LUT strips).

Why (2026-12-22 audit of 7 in-game scenes, OFF vs production): production clips colour channels (blue sky,
yellow sunset: 12 % of world pixels on average, up to 29 %) and over-saturates (foliage HSV S 0.71 vs 0.51
OFF). At sunset it erased 30 % of the cloud detail (local luma stddev 0.58 vs 0.83 OFF). The hue/luma-
preserving gamut map (gen_color_lut.py "gamut_map") recovers it (0.80). Candidates:
  * gamut won (2026-12-22, user: likes both, HUD red shift not noticeable) -> PRODUCTION now has gamut_map.
  * prev  (Left):  the previous production grade (no gamut_map), kept to A/B the change in place
  * photo (Down):  production + vibrance 0.22 / saturation 0.04  -> also less neon
vkBasalt's built-in "lut" takes ONE lutFile for every variant, so the candidates use our own LUT shader that
reads a 64^3 cube from a PNG strip (64 slices of 64x64 side by side, slice = blue, x = red, y = green).

Invariants locked here:
  * PNG strip + shader sampling (python mirror) == the .cube trilinear lookup within 1/255.
  * Candidate grades differ from production ONLY in the documented keys (no silent drift).
  * vkBasalt crashes on a missing texture (fopen NULL is read anyway) and silently rescales a wrong size:
    the launcher ensures the PNGs before --ab, and the declared texture size equals lut_size^2 x lut_size.
  * Both wrappers compile with vkBasalt's reshadefx; A/B chains = production with lut -> l2lut_<name>.
"""

import copy
import json
import os
import random
import shutil
import subprocess
import sys
import tempfile
import unittest

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(PROJECT_ROOT, "scripts"))

import gen_color_lut as g  # noqa: E402
from PIL import Image  # noqa: E402

GRADE = os.path.join(PROJECT_ROOT, "config", "color_grade.json")
CANDIDATES = {
    "prev": os.path.join(PROJECT_ROOT, "config", "color_grade.prev.json"),
    "photo": os.path.join(PROJECT_ROOT, "config", "color_grade.photo.json"),
}
CORE = os.path.join(PROJECT_ROOT, "config", "l2fx", "l2_lut.fxh")
WRAPPERS = {k: os.path.join(PROJECT_ROOT, "config", "l2fx", f"l2_lut_{k}.fx") for k in CANDIDATES}
PROD_TMPL = os.path.join(PROJECT_ROOT, "config", "vkBasalt.conf.template")
AB_TMPL = os.path.join(PROJECT_ROOT, "config", "vkBasalt.ab.conf.template")
L2CTL = os.path.join(PROJECT_ROOT, "scripts", "l2_ctl.sh")
FXC = os.path.join(PROJECT_ROOT, "tools", "vkbasalt", "fxc", "fxc")
RESHADE_INCLUDE = os.path.join(PROJECT_ROOT, "tools", "vkbasalt", "reshade-shaders", "Shaders")


def _load(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def _kv(path):
    out = {}
    with open(path, encoding="utf-8") as f:
        for raw in f:
            line = raw.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                out[k.strip()] = v.strip().strip('"')
    return out


def _strip_comments(d):
    if isinstance(d, dict):
        return {k: _strip_comments(v) for k, v in d.items() if not k.startswith("_")}
    return d


def _shader_sample(img, n, c):
    """Python mirror of PS_L2Lut: bilinear inside the red/green tile of two blue slices, lerp between them."""
    px = img.load()
    pos = [min(max(v, 0.0), 1.0) * (n - 1) for v in c]
    b0 = min(int(pos[2]), n - 1)
    b1 = min(b0 + 1, n - 1)
    fb = pos[2] - b0

    def bilinear(slice_):
        x, y = pos[0], pos[1]
        x0, y0 = min(int(x), n - 2), min(int(y), n - 2)
        fx, fy = x - x0, y - y0
        acc = [0.0, 0.0, 0.0]
        for dy in (0, 1):
            for dx in (0, 1):
                w = (fx if dx else 1 - fx) * (fy if dy else 1 - fy)
                p = px[slice_ * n + x0 + dx, y0 + dy]
                for ch in range(3):
                    acc[ch] += w * p[ch]
        return acc

    a, b = bilinear(b0), bilinear(b1)
    return [a[i] + (b[i] - a[i]) * fb for i in range(3)]


class TestPngStrip(unittest.TestCase):
    def test_layout_matches_cube_lookup(self):
        p = copy.deepcopy(_load(CANDIDATES["photo"]))
        p["lut_size"] = 16
        img = g.render_png(p)
        self.assertEqual(img.size, (16 * 16, 16))
        cube = []
        inv = 1.0 / 15
        for b in range(16):
            for gg in range(16):
                for r in range(16):
                    cube.append(tuple(int(round(v * 255)) for v in g.grade((r * inv, gg * inv, b * inv), p)))
        rnd = random.Random(5)
        for _ in range(300):
            c = (rnd.random(), rnd.random(), rnd.random())
            want = g.sample_trilinear(cube, 16, c)
            got = _shader_sample(img, 16, c)
            for x, y in zip(want, got):
                self.assertAlmostEqual(x, y, delta=1.0)

    def test_png_ensure_writes_then_is_noop_then_regenerates(self):
        with tempfile.TemporaryDirectory() as tmp:
            grade = os.path.join(tmp, "g.json")
            out = os.path.join(tmp, "l.png")
            p = _load(CANDIDATES["prev"])
            p["lut_size"] = 8
            with open(grade, "w", encoding="utf-8") as f:
                json.dump(p, f)
            self.assertEqual(g.ensure_png(grade, out), "generado")
            self.assertEqual(Image.open(out).size, (64, 8))
            self.assertEqual(g.ensure_png(grade, out), "al día")
            p["vibrance"]["Vibrance"] = 0.1
            with open(grade, "w", encoding="utf-8") as f:
                json.dump(p, f)
            self.assertEqual(g.ensure_png(grade, out), "generado")


class TestCandidates(unittest.TestCase):
    def setUp(self):
        self.prod = _strip_comments(_load(GRADE))

    def test_prev_is_production_without_gamut_map(self):
        c = _strip_comments(_load(CANDIDATES["prev"]))
        self.assertNotIn("gamut_map", c)
        self.assertEqual(c, {k: v for k, v in self.prod.items() if k != "gamut_map"})

    def test_photo_differs_only_in_saturation(self):
        gam = self.prod
        c = _strip_comments(_load(CANDIDATES["photo"]))
        self.assertEqual(c["vibrance"]["Vibrance"], 0.22)
        self.assertEqual(c["tonemap"]["Saturation"], 0.04)
        c["vibrance"]["Vibrance"] = gam["vibrance"]["Vibrance"]
        c["tonemap"]["Saturation"] = gam["tonemap"]["Saturation"]
        self.assertEqual(c, gam)

    def test_production_has_gamut_map(self):
        self.assertEqual(self.prod["gamut_map"], {"knee": 0.8})


class TestShader(unittest.TestCase):
    def test_wrappers_pick_their_png_and_size(self):
        core = open(CORE, encoding="utf-8").read()
        n = _load(CANDIDATES["photo"])["lut_size"]
        self.assertIn("Width = L2LUT_SIZE * L2LUT_SIZE; Height = L2LUT_SIZE;", core)
        self.assertIn("source = L2LUT_SOURCE;", core)
        self.assertNotRegex(core, r"(?m)^uniform\s")
        for name, path in WRAPPERS.items():
            src = open(path, encoding="utf-8").read()
            self.assertIn(f'#define L2LUT_SOURCE "l2_grade_{name}.png"', src)
            self.assertIn(f"#define L2LUT_SIZE {n}", src)
            self.assertIn('#include "l2_lut.fxh"', src)

    @unittest.skipUnless(os.path.exists(FXC) and os.path.isdir(RESHADE_INCLUDE), "fxc not built")
    def test_wrappers_compile(self):
        for path in WRAPPERS.values():
            with tempfile.TemporaryDirectory() as tmp:
                res = subprocess.run([FXC, path, RESHADE_INCLUDE, os.path.join(tmp, "o.spv")],
                                     capture_output=True, text=True)
                self.assertEqual(res.returncode, 0, res.stderr + res.stdout)
                self.assertIn("techniques=1", res.stdout)


class TestAbWiring(unittest.TestCase):
    def test_chains(self):
        prod = _kv(PROD_TMPL)["effects"].split(":")
        ab = _kv(AB_TMPL)
        self.assertEqual(ab["effects2"].split(":"), ["l2lut_photo" if e == "lut" else e for e in prod])
        self.assertEqual(ab["effects3"].split(":"), ["l2lut_prev" if e == "lut" else e for e in prod])
        for name in CANDIDATES:
            self.assertEqual(ab[f"l2lut_{name}"], f"/mnt/disk4u/L2/config/l2fx/l2_lut_{name}.fx")

    def test_launcher_ensures_pngs_before_ab(self):
        src = open(L2CTL, encoding="utf-8").read()
        self.assertIn('gen_color_lut.py" png --grade "${L2_CONFIG_DIR}/color_grade.${ab_grade}.json"', src)
        self.assertIn("for ab_grade in prev photo; do", src)


if __name__ == "__main__":
    unittest.main()
