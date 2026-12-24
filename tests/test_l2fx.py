#!/usr/bin/env python3
"""
Tests for scripts/build_l2fx.py: builds the depth-based vkBasalt effects (MXAO) locally.

Why: qUINT (Marty McFly / Pascal Gilcher) is "All rights reserved", so it is never committed.
setup_vkbasalt.sh downloads it at a pinned commit and build_l2fx.py derives tools/vkbasalt/l2fx/
on the user's machine, applying the L2 HUD mask: L2 HUD windows clear depth to exactly 0
(verified in-game 2026-12-21), so raw depth 0 is treated as sky -> no AO halos around the HUD.

The launcher must never hand vkBasalt a ReShade effect whose .fx is missing (vkBasalt aborts),
so ``sanitize`` drops such effects (and depthCapture when no depth effect remains).
"""

import os
import subprocess
import sys
import tempfile
import unittest

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
SCRIPTS_DIR = os.path.join(PROJECT_ROOT, "scripts")
BUILD = os.path.join(SCRIPTS_DIR, "build_l2fx.py")
sys.path.insert(0, SCRIPTS_DIR)

import build_l2fx as b  # noqa: E402

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from fxc_support import FXC, RESHADE_INCLUDE, require_fxc  # noqa: E402

UPSTREAM_GET_DEPTH = (
    "\tfloat get_depth(float2 uv)\n"
    "\t{\n"
    "        float depth = tex2Dlod(sDepthBufferTex, float4(depthtex_uv(uv), 0, 0)).x;\n"
    "        return depth;\n"
    "\t}\n"
)


def _fake_quint(root: str) -> str:
    q = os.path.join(root, "qUINT", "Shaders")
    os.makedirs(q)
    with open(os.path.join(q, "qUINT_common.fxh"), "w", encoding="utf-8") as f:
        f.write("namespace qUINT {\n" + UPSTREAM_GET_DEPTH + "}\n")
    with open(os.path.join(q, "qUINT_mxao.fx"), "w", encoding="utf-8") as f:
        f.write('#include "qUINT_common.fxh"\ntechnique MXAO { pass {} }\n')
    return os.path.join(root, "qUINT")


class TestHudMaskPatch(unittest.TestCase):
    def test_patch_treats_zero_depth_as_sky(self):
        out = b.patch_common(UPSTREAM_GET_DEPTH)
        self.assertIn("return depth <= 1e-6 ? 1.0 : depth;", out)
        self.assertNotIn("        return depth;\n", out)

    def test_patch_fails_loudly_when_upstream_changes(self):
        with self.assertRaises(ValueError):
            b.patch_common("float get_depth(float2 uv) { return 0; }")

    def test_patch_is_not_applied_twice(self):
        with self.assertRaises(ValueError):
            b.patch_common(b.patch_common(UPSTREAM_GET_DEPTH))


class TestBuild(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.quint = _fake_quint(self.tmp.name)
        self.out = os.path.join(self.tmp.name, "l2fx")

    def tearDown(self):
        self.tmp.cleanup()

    def _ensure(self):
        return subprocess.run([sys.executable, BUILD, "ensure", "--quint-dir", self.quint, "--out", self.out],
                              capture_output=True, text=True)

    def test_ensure_builds_wrapper_and_patched_copies(self):
        res = self._ensure()
        self.assertEqual(res.returncode, 0, res.stderr)
        for name in ("l2_mxao.fx", "qUINT_mxao.fx", "qUINT_common.fxh"):
            self.assertTrue(os.path.isfile(os.path.join(self.out, name)), name)
        with open(os.path.join(self.out, "qUINT_common.fxh"), encoding="utf-8") as f:
            self.assertIn("depth <= 1e-6 ? 1.0 : depth", f.read())
        with open(os.path.join(self.out, "l2_mxao.fx"), encoding="utf-8") as f:
            wrapper = f.read()
        # D3D9/UE2.5 uses standard (not reversed) Z; qUINT defaults to reversed.
        self.assertIn("#define RESHADE_DEPTH_INPUT_IS_REVERSED 0", wrapper)
        self.assertIn("#define RESHADE_DEPTH_INPUT_IS_UPSIDE_DOWN 0", wrapper)
        self.assertIn('#include "qUINT_mxao.fx"', wrapper)
        self.assertNotIn("MXAOAB", wrapper, "production wrapper must keep qUINT's own uniform names")

    def test_ensure_builds_ab_wrapper_with_its_own_quality_uniform(self):
        # Why (2026-12-23): vkBasalt sets uniforms by NAME for every effect, so two A/B variants cannot run MXAO
        # with different sample counts. The A/B wrapper renames the quality uniform with a macro; everything else
        # (radius, amount, fade, HUD mask, standard Z) is shared with production.
        self.assertEqual(self._ensure().returncode, 0)
        with open(os.path.join(self.out, "l2_mxao_ab.fx"), encoding="utf-8") as f:
            hq = f.read()
        with open(os.path.join(self.out, "l2_mxao.fx"), encoding="utf-8") as f:
            prod = f.read()
        rename = "#define MXAO_GLOBAL_SAMPLE_QUALITY_PRESET MXAOAB_SAMPLE_QUALITY"
        self.assertIn(rename, hq)
        self.assertLess(hq.index(rename), hq.index('#include "qUINT_mxao.fx"'))
        for line in prod.splitlines():
            if line.startswith("#define") or line.startswith("#include"):
                self.assertIn(line, hq)

    def test_missing_ab_wrapper_is_rebuilt(self):
        self.assertEqual(self._ensure().returncode, 0)
        os.unlink(os.path.join(self.out, "l2_mxao_ab.fx"))
        res = self._ensure()
        self.assertIn("generado", res.stdout)
        self.assertTrue(os.path.isfile(os.path.join(self.out, "l2_mxao_ab.fx")))

    def test_ensure_is_idempotent(self):
        self.assertEqual(self._ensure().returncode, 0)
        p = os.path.join(self.out, "qUINT_common.fxh")
        mtime = os.stat(p).st_mtime_ns
        res = self._ensure()
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(os.stat(p).st_mtime_ns, mtime, "up-to-date build must not be rewritten")

    def test_ensure_rebuilds_when_upstream_changes(self):
        self.assertEqual(self._ensure().returncode, 0)
        with open(os.path.join(self.quint, "Shaders", "qUINT_mxao.fx"), "a", encoding="utf-8") as f:
            f.write("// upstream change\n")
        self.assertEqual(self._ensure().returncode, 0)
        with open(os.path.join(self.out, "qUINT_mxao.fx"), encoding="utf-8") as f:
            self.assertIn("upstream change", f.read())

    def test_ensure_fails_without_quint_and_leaves_nothing(self):
        res = subprocess.run([sys.executable, BUILD, "ensure", "--quint-dir",
                              os.path.join(self.tmp.name, "missing"), "--out", self.out],
                             capture_output=True, text=True)
        self.assertNotEqual(res.returncode, 0)
        self.assertFalse(os.path.exists(os.path.join(self.out, "l2_mxao.fx")))


class TestSanitize(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        t = self.tmp.name
        self.fx = os.path.join(t, "l2_mxao.fx")
        self.conf = os.path.join(t, "vkBasalt.conf")
        self.out = os.path.join(t, "session.conf")
        with open(self.conf, "w", encoding="utf-8") as f:
            f.write("effects = mxao:smaa:deband:lut:dls\n"
                    f'mxao = "{self.fx}"\n'
                    "depthCapture = on\n"
                    "MXAO_SSAO_AMOUNT = 1.2\n"
                    "toggleKey = Right\n")

    def tearDown(self):
        self.tmp.cleanup()

    def _sanitize(self):
        res = subprocess.run([sys.executable, BUILD, "sanitize", "--vkbasalt-conf", self.conf, "--out", self.out],
                             capture_output=True, text=True)
        self.assertEqual(res.returncode, 0, res.stderr)
        return res.stdout.strip()

    def test_conf_with_all_files_present_is_used_as_is(self):
        open(self.fx, "w").close()
        self.assertEqual(self._sanitize(), self.conf)
        self.assertFalse(os.path.exists(self.out))

    def test_missing_effect_is_dropped_together_with_depth_capture(self):
        path = self._sanitize()
        self.assertEqual(path, self.out)
        with open(self.out, encoding="utf-8") as f:
            text = f.read()
        self.assertIn("effects = smaa:deband:lut:dls\n", text)
        self.assertIn("depthCapture = off\n", text)
        self.assertIn("toggleKey = Right\n", text, "unrelated settings are kept")

    def test_every_variant_chain_is_sanitized(self):
        # --ab configs carry effects2/effects3 (vkbasalt-ab-variants.patch); vkBasalt aborts on any missing .fx
        mxao_ab = os.path.join(self.tmp.name, "l2_mxao_ab.fx")
        with open(self.conf, "a", encoding="utf-8") as f:
            f.write(f"effects2 = mxaoab:smaa:lut\nmxaoab = \"{mxao_ab}\"\neffects3 = smaa\n")
        open(self.fx, "w").close()  # production chain complete; only the variant misses its file
        path = self._sanitize()
        self.assertEqual(path, self.out)
        with open(self.out, encoding="utf-8") as f:
            text = f.read()
        self.assertIn("effects = mxao:smaa:deband:lut:dls\n", text)
        self.assertIn("effects2 = smaa:lut\n", text)
        self.assertIn("depthCapture = on\n", text, "mxao in the first chain still needs depth")

    def test_depth_stays_on_while_any_chain_needs_it(self):
        gi = os.path.join(self.tmp.name, "l2_gi.fx")
        open(gi, "w").close()
        with open(self.conf, "a", encoding="utf-8") as f:
            f.write(f"effects2 = l2gi:smaa\nl2gi = \"{gi}\"\n")
        with open(self._sanitize(), encoding="utf-8") as f:
            text = f.read()
        self.assertIn("effects = smaa:deband:lut:dls\n", text)
        self.assertIn("depthCapture = on\n", text, "effects2 still has a depth effect")

    def test_conf_uses_depth(self):
        self.assertTrue(b.uses_depth(self.conf))
        with open(self.conf, "w", encoding="utf-8") as f:
            f.write("effects = smaa\ndepthCapture = off\n")
        self.assertFalse(b.uses_depth(self.conf))


class TestRealCompile(unittest.TestCase):
    """The generated A/B wrapper compiles with vkBasalt's own reshadefx (tools/vkbasalt/fxc, ./scripts/build_fxc.sh)."""

    def test_ab_wrapper_compiles_with_renamed_uniform(self):
        require_fxc(self)
        hq = os.path.join(PROJECT_ROOT, "tools", "vkbasalt", "l2fx", "l2_mxao_ab.fx")
        if not os.path.isfile(hq):
            # generated from qUINT ("All rights reserved"): never committed nor fetched in CI, so this one may skip
            self.skipTest("generated l2fx (qUINT) not present on this machine")
        with tempfile.TemporaryDirectory() as d:
            res = subprocess.run([FXC, hq, RESHADE_INCLUDE, os.path.join(d, "hq.spv")], capture_output=True, text=True)
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertIn("MXAOAB_SAMPLE_QUALITY", res.stdout)
        self.assertNotIn("MXAO_GLOBAL_SAMPLE_QUALITY_PRESET", res.stdout)


if __name__ == "__main__":
    unittest.main()
