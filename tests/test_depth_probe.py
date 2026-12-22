#!/usr/bin/env python3
"""
Tests for the depth probe (config/l2fx/l2_depth_probe.fx, effect "l2dp") and its decoder (scripts/depth_probe.py).

Why: the aerial-perspective shader (l2_atmos.fx, docs/SHADER_ROADMAP.md §4/§6.1) expresses fog as a fraction of
the terrain cut-off distance, z / z_edge ~= (1 - d_edge) / (1 - d), so we need the raw (1 - d) at the pop-in edge.
Reading it by eye from a false-colour image is imprecise; instead the probe writes the value losslessly into the
8-bit swapchain and scripts/depth_probe.py decodes the A/B captures (scripts/ab_capture.py, variant 3 = Left).

Encoding (locked here, shader and decoder must agree):
  t = -log10(max(1 - d, 1e-8)) in [0, 8];  v = round(t / 8 * 65535);  R = v >> 8, G = v & 255
  B = class: 0 HUD (d <= 1e-6), 85 world, 170 "near-sky" band 0.9999 <= d < 1 (where l2ws treats terrain as sky),
      255 sky (d >= 1, exact clear value)
Invariants:
  * The probe runs alone in effects3 (no LUT/deband/sharpen after it), outputs via UNORM views: bytes are exact.
  * No uniforms (nothing to collide with other effects' spec constants).
"""

import os
import shutil
import subprocess
import sys
import tempfile
import unittest

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(PROJECT_ROOT, "scripts"))

import depth_probe as dp  # noqa: E402
from PIL import Image  # noqa: E402

SHADER = os.path.join(PROJECT_ROOT, "config", "l2fx", "l2_depth_probe.fx")
AB_TMPL = os.path.join(PROJECT_ROOT, "config", "vkBasalt.ab.conf.template")
FXC = os.path.join(PROJECT_ROOT, "tools", "vkbasalt", "fxc", "fxc")
RESHADE_INCLUDE = os.path.join(PROJECT_ROOT, "tools", "vkbasalt", "reshade-shaders", "Shaders")


def _read(path: str) -> str:
    with open(path, encoding="utf-8") as f:
        return f.read()


class TestCodec(unittest.TestCase):
    def test_roundtrip_precision(self):
        # 16-bit over 8 decades: 1.2e-4 decade per step -> < 0.03 % error on (1 - d)
        for omd in (0.999, 0.5, 1e-2, 3.3e-4, 1e-5, 2e-7):
            r, g, b = dp.encode(1.0 - omd)
            cls, got = dp.decode(r, g, b)
            self.assertIn(cls, ("world", "nearsky"))
            self.assertAlmostEqual(got / omd, 1.0, delta=3e-4, msg=omd)

    def test_classes(self):
        self.assertEqual(dp.decode(*dp.encode(0.0))[0], "hud")
        self.assertEqual(dp.decode(*dp.encode(1.0))[0], "sky")
        self.assertEqual(dp.decode(*dp.encode(0.99995))[0], "nearsky")
        self.assertEqual(dp.decode(*dp.encode(0.5))[0], "world")

    def test_hud_and_sky_carry_no_depth(self):
        self.assertIsNone(dp.decode(*dp.encode(0.0))[1])
        self.assertIsNone(dp.decode(*dp.encode(1.0))[1])

    def test_unknown_class_rejected(self):
        # any other blue = not a probe frame (e.g. a capture taken in another mode)
        self.assertEqual(dp.decode(10, 20, 30)[0], "invalid")


class TestAnalyze(unittest.TestCase):
    def _frame(self, rows):
        img = Image.new("RGB", (len(rows[0]), len(rows)))
        img.putdata([dp.encode(d) for row in rows for d in row])
        return img

    def test_edge_is_farthest_world_depth(self):
        near, far = 0.9, 0.9995  # 1-d: 0.1 and 5e-4
        img = self._frame([[1.0] * 10, [far] * 10, [near] * 10, [0.0] * 10])
        res = dp.analyze(img)
        self.assertAlmostEqual(res["edge_1md"] / 5e-4, 1.0, delta=1e-3)
        self.assertAlmostEqual(res["fractions"]["sky"], 0.25)
        self.assertAlmostEqual(res["fractions"]["hud"], 0.25)
        self.assertEqual(res["fractions"]["nearsky"], 0.0)
        self.assertEqual(res["invalid"], 0)

    def test_nearsky_band_reported(self):
        img = self._frame([[0.99995] * 4, [0.5] * 4])
        res = dp.analyze(img)
        self.assertAlmostEqual(res["fractions"]["nearsky"], 0.5)
        self.assertAlmostEqual(res["nearsky_min_1md"] / 5e-5, 1.0, delta=1e-3)

    def test_not_a_probe_frame(self):
        img = Image.new("RGB", (8, 8), (120, 130, 140))
        with self.assertRaises(ValueError):
            dp.analyze(img)

    def test_false_colour_preview(self):
        img = self._frame([[1.0, 0.0, 0.5, 0.99995]])
        prev = dp.preview(img)
        self.assertEqual(prev.size, img.size)
        px = list(prev.getdata())
        self.assertEqual(px[0], dp.SKY_RGB)
        self.assertEqual(px[1], dp.HUD_RGB)
        self.assertEqual(px[3], dp.NEARSKY_RGB)


class TestShader(unittest.TestCase):
    def test_constants_match_decoder(self):
        src = _read(SHADER)
        self.assertIn("#define L2DP_HUD_DEPTH 1e-6", src)
        self.assertIn("#define L2DP_NEARSKY_DEPTH 0.9999", src)
        self.assertIn("#define L2DP_DECADES 8.0", src)
        self.assertEqual(dp.DECADES, 8.0)
        self.assertNotRegex(src, r"(?m)^uniform\s")

    def test_ab_config_declares_probe(self):
        conf = _read(AB_TMPL)
        self.assertIn('l2dp = "/mnt/disk4u/L2/config/l2fx/l2_depth_probe.fx"', conf)


@unittest.skipUnless(os.path.exists(FXC) and os.path.isdir(RESHADE_INCLUDE),
                     "harness not built (./scripts/build_fxc.sh)")
class TestCompiles(unittest.TestCase):
    def test_compiles_with_vkbasalt_reshadefx(self):
        with tempfile.TemporaryDirectory() as tmp:
            spv = os.path.join(tmp, "out.spv")
            res = subprocess.run([FXC, SHADER, RESHADE_INCLUDE, spv], capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, res.stderr + res.stdout)
            self.assertIn("techniques=1", res.stdout)
            if shutil.which("spirv-val"):
                val = subprocess.run(["spirv-val", "--target-env", "vulkan1.1", spv], capture_output=True, text=True)
                self.assertEqual(val.returncode, 0, val.stderr)


if __name__ == "__main__":
    unittest.main()
