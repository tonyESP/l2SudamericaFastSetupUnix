#!/usr/bin/env python3
"""
Tests for the aerial-perspective effect (config/l2fx/l2_atmos.fx, effect "l2atmos") and its Python reference
model (scripts/atmos_model.py), used for offline previews on real captures before any in-game A/B.

Why (docs/SHADER_ROADMAP.md §2, §6.1): sharpening detail was measured but not perceived; low-frequency, large-area
effects are. Aerial perspective (Hoffman-Preetham, simplified) adds depth cues AND hides the terrain pop-in by
fading the band just before the cut-off into the horizon colour. The cut-off was measured with the l2dp probe:
1 - d ~ 4.8e-4 (2026-12-22, open field), and z / z_edge ~= (1 - d_edge) / (1 - d) for standard D3D9 Z.

Invariants locked here:
  * HUD (depth <= 1e-6) and sky (depth >= 1, exact clear value) are never touched.
  * No haze before L2A_START of the edge distance (the player and nearby mobs stay crisp); haze grows
    monotonically with distance, blue extinguishes first (distance turns cool), capped at L2A_MAX; the final
    band [L2A_FADE_START, 1] blends to L2A_EDGE_MAX (< 1: distant ridges keep a faint silhouette).
  * Fog colour comes from the sky in the same frame (weighted toward the horizon), smoothed over time (EMA,
    L2A_TAU seconds) in persistent 1x1 textures; without visible sky it falls back to L2A_DEFAULT_*.
  * Shader defaults == model defaults == A/B config values (no silent drift between preview and game).
  * One technique, compiles with vkBasalt's reshadefx; L2A_ prefix on every config key (vkBasalt maps config
    keys to spec constants by bare name across all effects); time sources have no initializer (an initializer
    turns a uniform into a spec constant and freezes it).
  * Lost the in-game A/B (2026-12-22): declared in the A/B config as a tool, in no chain.
"""

import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(PROJECT_ROOT, "scripts"))

import atmos_model as am  # noqa: E402
from PIL import Image  # noqa: E402

SHADER = os.path.join(PROJECT_ROOT, "config", "l2fx", "l2_atmos.fx")
PROD_TMPL = os.path.join(PROJECT_ROOT, "config", "vkBasalt.conf.template")
AB_TMPL = os.path.join(PROJECT_ROOT, "config", "vkBasalt.ab.conf.template")
FXC = os.path.join(PROJECT_ROOT, "tools", "vkbasalt", "fxc", "fxc")
RESHADE_INCLUDE = os.path.join(PROJECT_ROOT, "tools", "vkbasalt", "reshade-shaders", "Shaders")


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


def _d(rel: float, edge: float = am.DEFAULTS["L2A_EDGE_1MD"]) -> float:
    """Raw depth of a point at `rel` times the edge distance."""
    return 1.0 - edge / rel


class TestFogCurve(unittest.TestCase):
    def test_no_haze_near(self):
        for rel in (0.001, 0.0145, 0.1, am.DEFAULTS["L2A_START"]):
            self.assertEqual(am.fog_factors(_d(rel)), (0.0, 0.0, 0.0), rel)

    def test_monotonic_and_capped(self):
        prev = (0.0, 0.0, 0.0)
        for i in range(1, 200):
            rel = am.DEFAULTS["L2A_START"] + i * (1.0 - am.DEFAULTS["L2A_START"]) / 200
            f = am.fog_factors(_d(rel))
            for c in range(3):
                self.assertGreaterEqual(f[c] + 1e-12, prev[c], (rel, c))
                self.assertLessEqual(f[c], max(am.DEFAULTS["L2A_MAX"], am.DEFAULTS["L2A_EDGE_MAX"]) + 1e-12)
            if rel < am.DEFAULTS["L2A_FADE_START"]:
                self.assertLessEqual(max(f), am.DEFAULTS["L2A_MAX"] + 1e-12)
            prev = f

    def test_blue_goes_first(self):
        r, g, b = am.fog_factors(_d(0.7))
        self.assertGreater(b, g)
        self.assertGreater(g, r)
        self.assertGreater(r, 0.0)

    def test_edge_band_hides_cutoff(self):
        f = am.fog_factors(_d(1.0))
        for c in f:
            self.assertAlmostEqual(c, am.DEFAULTS["L2A_EDGE_MAX"], places=6)
        self.assertLess(am.DEFAULTS["L2A_EDGE_MAX"], 1.0)
        self.assertGreater(am.DEFAULTS["L2A_EDGE_MAX"], am.DEFAULTS["L2A_MAX"])

    def test_hud_and_sky_untouched(self):
        self.assertEqual(am.fog_factors(0.0), (0.0, 0.0, 0.0))
        self.assertEqual(am.fog_factors(1.0), (0.0, 0.0, 0.0))


class TestFogColour(unittest.TestCase):
    def test_sky_weighted_to_horizon(self):
        # top half deep blue, bottom sky row pale: the estimate must lean pale
        w, h = 4, 4
        sky = [[True] * w for _ in range(h)]
        lin = [[(0.05, 0.10, 0.60)] * w if y < 2 else [(0.50, 0.55, 0.60)] * w for y in range(h)]
        c = am.fog_colour(lin, sky)
        self.assertGreater(c[0], (0.05 + 0.50) / 2)

    def test_no_sky_falls_back_to_default(self):
        lin = [[(0.9, 0.1, 0.1)] * 4 for _ in range(4)]
        sky = [[False] * 4 for _ in range(4)]
        self.assertEqual(am.fog_colour(lin, sky), am.default_fog())

    def test_ema_time_constant(self):
        a = am.ema_alpha(16.7)
        self.assertAlmostEqual(a, 1.0 - math.exp(-0.0167 / am.DEFAULTS["L2A_TAU"]), places=9)
        self.assertEqual(am.ema_alpha(1e6), 1.0)


class TestLocalFog(unittest.TestCase):
    """Fog colour follows the sky around each screen region (a far object fades into ITS background)."""

    @staticmethod
    def _scene(h, w, top, bottom, sky_rows):
        lin = [[top if y < h // 2 else bottom for _ in range(w)] for y in range(h)]
        sky = [[y < sky_rows for _ in range(w)] for y in range(h)]
        return lin, sky

    def test_uniform_sky_gives_its_colour(self):
        c = (0.30, 0.40, 0.60)
        lin = [[c] * 64 for _ in range(36)]
        sky = [[True] * 64 for _ in range(36)]
        grid = am.local_fog_grid(lin, sky, {"L2A_FOG_DESAT": 0.0})
        for row in grid:
            for g in row:
                for i in range(3):
                    self.assertAlmostEqual(g[i], c[i], places=6)

    def test_follows_local_sky(self):
        yellow, lavender = (0.80, 0.70, 0.20), (0.50, 0.50, 0.70)
        lin, sky = self._scene(36, 64, yellow, lavender, 36)
        grid = am.local_fog_grid(lin, sky, {"L2A_FOG_DESAT": 0.0})
        top, bottom = grid[0][16], grid[-1][16]
        self.assertGreater(top[0] - top[2], 0.4)         # yellow up there
        self.assertGreater(bottom[2] - bottom[0], 0.15)  # lavender down here

    def test_no_sky_nearby_uses_global(self):
        # sky only in the top rows; bottom cells are farther than the window from any sky
        lin, sky = self._scene(36, 64, (0.8, 0.7, 0.2), (0.1, 0.6, 0.1), 2)
        glob = am.fog_colour(lin, sky)
        bottom = am.local_fog_grid(lin, sky)[-1][16]
        for i in range(3):
            self.assertAlmostEqual(bottom[i], glob[i], places=6)

    def test_bilinear_sample_is_continuous(self):
        grid = [[(float(x), 0.0, 0.0) for x in range(am.GRID_W)] for _ in range(am.GRID_H)]
        a = am.sample_grid(grid, 0.50, 0.5)[0]
        b = am.sample_grid(grid, 0.50 + 1.0 / (am.GRID_W * 8), 0.5)[0]
        self.assertAlmostEqual(b - a, 1.0 / 8, places=6)
        self.assertEqual(am.sample_grid(grid, 0.0, 0.0)[0], 0.0)          # clamp to edge


class TestApply(unittest.TestCase):
    def test_hud_sky_pixels_bit_exact(self):
        img = Image.new("RGB", (3, 1))
        img.putdata([(10, 200, 30), (123, 45, 67), (90, 90, 90)])
        depth = [[0.0, 1.0, _d(0.8)]]
        out = list(am.apply(img, depth, fog=(0.5, 0.5, 0.5)).getdata())
        self.assertEqual(out[0], (10, 200, 30))
        self.assertEqual(out[1], (123, 45, 67))
        self.assertNotEqual(out[2], (90, 90, 90))

    def test_far_pixel_moves_toward_fog(self):
        img = Image.new("RGB", (2, 1))
        img.putdata([(20, 120, 20), (20, 120, 20)])
        depth = [[_d(0.05), _d(0.95)]]
        near, far = list(am.apply(img, depth, fog=(0.6, 0.6, 0.6)).getdata())
        self.assertEqual(near, (20, 120, 20))
        fog8 = round(255 * 0.6 ** (1 / am.GAMMA))
        for c, orig in zip(far, (20, 120, 20)):
            self.assertLess(abs(c - fog8), abs(orig - fog8))   # every channel closer to the fog colour
        self.assertLess(far[1] - far[0], 100)                  # and less saturated than the source


class TestShaderAgreesWithModel(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.src = _read(SHADER)
        cls.uni = _uniforms(cls.src)

    def test_defaults_match_model(self):
        for k, v in am.DEFAULTS.items():
            self.assertIn(k, self.uni, k)
            self.assertAlmostEqual(float(self.uni[k]), v, places=9, msg=k)
        self.assertEqual(set(self.uni) - {"L2A_DEBUG"}, set(am.DEFAULTS))

    def test_prefix(self):
        for name in re.findall(r"(?m)^uniform\s+\w+\s+(\w+)", self.src):
            self.assertTrue(name.startswith("L2A_"), name)

    def test_time_sources_are_not_spec_constants(self):
        self.assertRegex(self.src, r'uniform\s+float\s+L2A_FrameTime\s*<\s*source\s*=\s*"frametime";\s*>\s*;')
        self.assertRegex(self.src, r'uniform\s+int\s+L2A_FrameCount\s*<\s*source\s*=\s*"framecount";\s*>\s*;')

    def test_masks_and_extinction(self):
        self.assertIn("#define L2A_HUD_DEPTH 1e-6", self.src)
        self.assertRegex(self.src, r"d\s*>=\s*1\.0")
        sig = re.search(r"#define L2A_SIGMA float3\(([^)]*)\)", self.src).group(1)
        self.assertEqual(tuple(float(x) for x in sig.split(",")), am.SIGMA)

    def test_fog_colour_estimate_matches_model(self):
        self.assertIn("float w = 0.02 + yn * yn * yn * yn;", self.src)
        self.assertAlmostEqual(am.horizon_weight(1.0), 1.02)
        self.assertAlmostEqual(am.horizon_weight(0.5), 0.02 + 0.5 ** 4)
        self.assertIn("lerp(sky, dot(sky, float3(0.2126, 0.7152, 0.0722)), L2A_FOG_DESAT)", self.src)
        self.assertEqual(am.LUMA, (0.2126, 0.7152, 0.0722))

    def test_persistent_ema_ping_pong(self):
        # per-cell EMA of the local fog colour (32x18), read back with bilinear filtering in the composite
        for tex in ("L2A_FogTex", "L2A_FogPrevTex", "L2A_LocalTex", "L2A_GridTex"):
            self.assertRegex(self.src, r"texture\s+%s\s*\{\s*Width\s*=\s*32;\s*Height\s*=\s*18;[^}]*RGBA16F" % tex)
        self.assertRegex(self.src, r"texture\s+L2A_FogCurTex\s*\{\s*Width\s*=\s*1;")

    def test_local_window_matches_model(self):
        self.assertIn("#define L2A_LOCAL_RADIUS %d" % am.LOCAL_RADIUS, self.src)
        self.assertIn("#define L2A_LOCAL_SIGMA %.1f" % am.LOCAL_SIGMA, self.src)
        self.assertIn("#define L2A_LOCAL_MIN %.1f" % am.LOCAL_MIN, self.src)
        self.assertEqual((am.GRID_W, am.GRID_H), (32, 18))
        self.assertEqual(len(re.findall(r"technique\s+\w+", self.src)), 1)


class TestAbConfig(unittest.TestCase):
    def test_declared_as_tool_not_in_any_chain(self):
        # Lost the in-game A/B on 2026-12-22 (player preferred production; it doubled native fog and washed
        # landmarks drawn up to the terrain limit). Kept declared so it can be swapped back into a variant.
        ab = _kv(_read(AB_TMPL))
        self.assertEqual(ab["l2atmos"], "/mnt/disk4u/L2/config/l2fx/l2_atmos.fx")
        for k in ("effects", "effects2", "effects3"):
            self.assertNotIn("l2atmos", ab[k].split(":"))
        self.assertNotIn("l2atmos", _kv(_read(PROD_TMPL))["effects"].split(":"))

    def test_config_values_match_model(self):
        ab = _kv(_read(AB_TMPL))
        for k, v in am.DEFAULTS.items():
            self.assertIn(k, ab, k)
            self.assertAlmostEqual(float(ab[k]), v, places=9, msg=k)
        self.assertEqual(ab.get("L2A_DEBUG"), "0")


@unittest.skipUnless(os.path.exists(FXC) and os.path.isdir(RESHADE_INCLUDE),
                     "harness not built (./scripts/build_fxc.sh)")
class TestCompiles(unittest.TestCase):
    def test_compiles_with_vkbasalt_reshadefx(self):
        with tempfile.TemporaryDirectory() as tmp:
            spv = os.path.join(tmp, "out.spv")
            res = subprocess.run([FXC, SHADER, RESHADE_INCLUDE, spv], capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, res.stderr + res.stdout)
            self.assertIn("techniques=1", res.stdout)
            spec = res.stdout.split("spec_constants:")[1].split()
            for name in list(am.DEFAULTS) + ["L2A_DEBUG"]:
                self.assertIn(name, spec, name)
            self.assertNotIn("L2A_FrameTime", spec)
            if shutil.which("spirv-val"):
                val = subprocess.run(["spirv-val", "--target-env", "vulkan1.1", spv], capture_output=True, text=True)
                self.assertEqual(val.returncode, 0, val.stderr)


if __name__ == "__main__":
    unittest.main()
