#!/usr/bin/env python3
"""
Tests for the world-only sharpening effect (config/l2fx/l2_world_sharpen.fx) and its A/B vkBasalt config.

Why: the built-in DLS sharpens the whole frame, so its strength is capped (0.30) by the L2 HUD text.
L2 HUD windows clear depth to exactly 0 (verified in-game 2026-12-21), so a depth-aware pass can push
sharpening further on distant textures (blurred by mips/AF) while the HUD keeps production behaviour.

v1 (own unsharp mask clamped to the 3x3 range) measured weaker than production DLS on the same frame
(x1.13-1.22 vs x1.45-1.71 detail), so v2 runs NVIDIA's DLS kernel itself with a per-pixel strength.

Invariants locked here:
  * HUD (raw depth 0), any pixel whose 3x3 kernel reaches the HUD, and sky (raw depth 1) get exactly the
    production strength (L2WS_BASE_STRENGTH == dlsSharpness): never worse than production anywhere.
  * World strength ramps from the base up to L2WS_FAR_STRENGTH with distance, never below the base.
  * Same DLS kernel as vkBasalt (BSD licence notice kept), luma-only delta (no colour fringes).
  * Uniform names carry the L2WS_ prefix: vkBasalt maps every config key to spec constants by bare name
    across all effects of a config, so a generic name could collide with MXAO/SMAA keys.
  * The A/B config is the production config with dls -> l2ws and nothing else changed (no silent drift).
  * The shader compiles with vkBasalt's own reshadefx (when the offline harness has been built).
"""

import os
import re
import shutil
import subprocess
import tempfile
import unittest

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
SHADER = os.path.join(PROJECT_ROOT, "config", "l2fx", "l2_world_sharpen.fx")
PROD_TMPL = os.path.join(PROJECT_ROOT, "config", "vkBasalt.conf.template")
AB_TMPL = os.path.join(PROJECT_ROOT, "config", "vkBasalt.worldsharp.conf.template")
APPLY_TUNING = os.path.join(PROJECT_ROOT, "scripts", "apply_tuning.sh")
BUILD_FXC = os.path.join(PROJECT_ROOT, "scripts", "build_fxc.sh")
FXC = os.path.join(PROJECT_ROOT, "tools", "vkbasalt", "fxc", "fxc")
RESHADE_INCLUDE = os.path.join(PROJECT_ROOT, "tools", "vkbasalt", "reshade-shaders", "Shaders")

AB_ONLY_KEYS = ("l2ws",)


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
    return {m.group(2): m.group(3) for m in re.finditer(
        r"^uniform\s+(float|int|bool)\s+(\w+)\s*(?:<[^>]*>)?\s*=\s*([^;]+);", src, re.M)}


class TestShaderSource(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.src = _read(SHADER)
        cls.code = re.sub(r"//[^\n]*", "", cls.src)

    def test_uses_depth_and_color_inputs(self):
        self.assertRegex(self.code, r"texture\s+\w+\s*:\s*DEPTH\s*;")
        self.assertRegex(self.code, r"texture\s+\w+\s*:\s*COLOR\s*;")

    def test_hud_and_sky_are_masked(self):
        self.assertRegex(self.code, r"#define\s+L2WS_HUD_DEPTH\s+1e-6")
        self.assertRegex(self.code, r"#define\s+L2WS_SKY_DEPTH\s+0\.9999")
        # masked pixels fall back to the production strength, not to zero
        self.assertRegex(self.code, r"world\s*\?[^:;]+:\s*L2WS_BASE_STRENGTH")

    def test_mask_takes_the_whole_kernel_footprint(self):
        # the mask uses the minimum depth of the 3x3 footprint, not only the centre
        self.assertIn("min(", self.code)
        self.assertGreaterEqual(self.code.count("sample_depth("), 9 + 1)  # 9 taps + definition

    def test_dls_kernel_and_luma_only(self):
        # constants of vkBasalt's dls.frag.glsl (NVIDIA): same halo/noise guards as production
        for const in ("0.65", "1.0 / 256.0", "-1.0 / 14.0", "-1.0 / 6.5", "0.001", "-0.1"):
            self.assertIn(const, self.code, const)
        self.assertIn("Provided by NVIDIA Corporation", self.src, "BSD licence notice must be kept")
        self.assertRegex(self.code, r"c\s*\+\s*delta", "luma delta added to all channels")

    def test_uniforms_are_prefixed_and_have_sane_defaults(self):
        u = _uniforms(self.src)
        self.assertTrue(u, "no uniforms found")
        for name in u:
            self.assertTrue(name.startswith("L2WS_"), f"{name}: vkBasalt spec constants share one namespace")
        base, far = float(u["L2WS_BASE_STRENGTH"]), float(u["L2WS_FAR_STRENGTH"])
        self.assertLessEqual(base, far, "distant textures are the blurry ones: far >= base")
        self.assertLessEqual(far, 1.0, "DLS clamps sharpen to 0..1")
        self.assertEqual(u["L2WS_DEBUG"].strip(), "0")

    def test_single_technique(self):
        # vkBasalt runs techniques[0] only
        self.assertEqual(len(re.findall(r"^\s*technique\s+\w+", self.code, re.M)), 1)

    def test_no_unsupported_intrinsics(self):
        for bad in ("tex2Dgather", "tex2Dfetch", "BUFFER_COLOR_BIT_DEPTH", "ComputeShader"):
            self.assertNotIn(bad, self.code, f"{bad} is not supported by vkBasalt's reshadefx")


class TestAbConfig(unittest.TestCase):
    def test_ab_equals_production_except_sharpener(self):
        prod, ab = _kv(_read(PROD_TMPL)), _kv(_read(AB_TMPL))
        self.assertIn("dls", prod["effects"].split(":"))
        self.assertEqual(ab["effects"], prod["effects"].replace("dls", "l2ws"))
        self.assertEqual(ab.get("depthCapture"), "on", "the mask needs the depth buffer")
        self.assertTrue(ab["l2ws"].endswith("/config/l2fx/l2_world_sharpen.fx"))
        self.assertTrue(ab["l2ws"].startswith("/mnt/disk4u/L2/"), "root placeholder is rewritten on deploy")
        shared = {k: v for k, v in ab.items() if k != "effects" and k not in AB_ONLY_KEYS
                  and not k.startswith("L2WS_")}
        prod_rest = {k: v for k, v in prod.items() if k != "effects"}
        self.assertEqual(shared, prod_rest, "A/B config drifted from production (only the sharpener may differ)")

    def test_base_strength_matches_production(self):
        prod, ab = _kv(_read(PROD_TMPL)), _kv(_read(AB_TMPL))
        u = _uniforms(_read(SHADER))
        self.assertEqual(float(ab["L2WS_BASE_STRENGTH"]), float(prod["dlsSharpness"]))
        self.assertEqual(float(ab["L2WS_DENOISE"]), float(prod["dlsDenoise"]))
        self.assertEqual(float(u["L2WS_BASE_STRENGTH"]), float(prod["dlsSharpness"]))
        self.assertEqual(float(u["L2WS_DENOISE"]), float(prod["dlsDenoise"]))

    def test_ab_keys_are_known_shader_uniforms(self):
        ab = _kv(_read(AB_TMPL))
        u = _uniforms(_read(SHADER))
        for k in ab:
            if k.startswith("L2WS_"):
                self.assertIn(k, u, f"{k} is not a uniform of the shader")

    def test_apply_tuning_deploys_ab_config(self):
        text = _read(APPLY_TUNING)
        m = re.search(r"^\s*for ab_name in ([^;\n]+)", text, re.M)
        self.assertIsNotNone(m, "apply_tuning.sh no despliega las configs A/B")
        self.assertIn("worldsharp", m.group(1).split())
        self.assertIn('vkBasalt.${ab_name}.conf.template', text)


@unittest.skipUnless(os.access(FXC, os.X_OK) and os.path.isdir(RESHADE_INCLUDE),
                     "harness not built (./scripts/build_fxc.sh)")
class TestCompiles(unittest.TestCase):
    def test_compiles_with_vkbasalt_reshadefx(self):
        with tempfile.TemporaryDirectory() as tmp:
            spv = os.path.join(tmp, "out.spv")
            res = subprocess.run([FXC, SHADER, RESHADE_INCLUDE, spv], capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, res.stderr + res.stdout)
            self.assertNotIn("PARSE", res.stderr)
            self.assertIn("techniques=1", res.stdout)
            for name in _uniforms(_read(SHADER)):
                self.assertIn(name, res.stdout.split("spec_constants:")[1].split(), name)
            if shutil.which("spirv-val"):
                val = subprocess.run(["spirv-val", "--target-env", "vulkan1.1", spv], capture_output=True, text=True)
                self.assertEqual(val.returncode, 0, val.stderr)


class TestBuildFxcScript(unittest.TestCase):
    def test_script_is_valid_bash(self):
        self.assertTrue(os.access(BUILD_FXC, os.X_OK))
        res = subprocess.run(["bash", "-n", BUILD_FXC], capture_output=True, text=True)
        self.assertEqual(res.returncode, 0, res.stderr)


if __name__ == "__main__":
    unittest.main()
