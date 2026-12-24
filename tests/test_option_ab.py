#!/usr/bin/env python3
"""
Tests for one-variable Option.ini A/B in scripts/patch_option_ini.py (--skip-section / --set).

Why: the only A/B switch was L2_OPTION_OVERRIDES=0, which drops EVERY override. For the pop-in A/B (does the
engine use [ClippingRange] 8 or the 8/6/4/6 preset the client saves?) that also drops IsKeepMinFrameRate=False,
whose True value pulls the fog closer, and RenderActorLimited=6: two variables would change at once (2026-12-23).
--skip-section leaves one section to the client; --set changes one key (e.g. RenderActorLimited=5 for T1 in
Giran) without editing servers.json. Crash-guards stay untouchable either way.
"""

import os
import subprocess
import sys
import tempfile
import unittest

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(PROJECT_ROOT, "scripts"))

import patch_option_ini as m  # noqa: E402

HELPER = os.path.join(PROJECT_ROOT, "scripts", "patch_option_ini.py")
BASE = {"Video": {"RenderActorLimited": "6", "IsKeepMinFrameRate": "False"},
        "ClippingRange": {"Terrain": "8.000000", "Actor": "8.000000"}}


sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from launcher_source import launcher_source, open_launcher  # noqa: E402,F401

class TestAdjust(unittest.TestCase):
    def test_skip_section_case_insensitive(self):
        out = m.adjust_overrides(BASE, skip_sections=["clippingrange"])
        self.assertNotIn("ClippingRange", out)
        self.assertEqual(out["Video"], BASE["Video"])

    def test_set_replaces_or_adds(self):
        out = m.adjust_overrides(BASE, sets=["video.renderactorlimited=5", "Video.SkipAnim=0"])
        self.assertEqual(out["Video"]["RenderActorLimited"], "5")
        self.assertNotIn("renderactorlimited", out["Video"])
        self.assertEqual(out["Video"]["SkipAnim"], "0")
        self.assertEqual(BASE["Video"]["RenderActorLimited"], "6", "input must not be mutated")

    def test_set_rejects_malformed_and_crash_guards(self):
        for bad in ("Video", "Video.=1", ".Key=1", "VideoKey=1"):
            with self.assertRaises(ValueError, msg=bad):
                m.adjust_overrides(BASE, sets=[bad])
        with self.assertRaises(ValueError):
            m.adjust_overrides(BASE, sets=["Video.PostProc=1"])


class TestCli(unittest.TestCase):
    def _run(self, *args):
        with tempfile.TemporaryDirectory() as d:
            ini = os.path.join(d, "Option.ini")
            with open(ini, "w") as f:
                f.write("[Video]\nRenderActorLimited=2\n[ClippingRange]\nTerrain=8.000000\nActor=6.000000\n")
            cfg = os.path.join(PROJECT_ROOT, "config", "servers.json")
            r = subprocess.run([sys.executable, HELPER, ini, "--servers-json", cfg, "--server", "l2suda-optimizado",
                                *args], capture_output=True, text=True)
            with open(ini) as f:
                return r.returncode, f.read(), r.stdout + r.stderr

    def test_skip_clipping_keeps_client_values_and_other_locks(self):
        rc, text, _ = self._run("--skip-section", "ClippingRange")
        self.assertEqual(rc, 0)
        self.assertIn("Actor=6.000000", text)
        self.assertIn("RenderActorLimited=6", text)
        self.assertIn("IsKeepMinFrameRate=False", text)
        self.assertIn("PostProc=0", text)

    def test_set_actor_limit(self):
        rc, text, out = self._run("--set", "Video.RenderActorLimited=5")
        self.assertEqual(rc, 0)
        self.assertIn("RenderActorLimited=5", text)
        self.assertIn("Actor=8.000000", text)
        self.assertIn("A/B", out)

    def test_asedio_mode_enforces_only_crash_guards(self):
        rc, text, _ = self._run("--mode", "asedio")
        self.assertEqual(rc, 0)
        self.assertIn("RenderActorLimited=2", text, "siege keeps its own Option.ini values")
        self.assertIn("Actor=6.000000", text)
        self.assertIn("PostProc=0", text)

    def test_wined3d_mode_uses_its_lighter_overrides(self):
        # the slowest backend should not get the heaviest load (review 2026-12-23)
        rc, text, _ = self._run("--mode", "wined3d")
        self.assertEqual(rc, 0)
        self.assertIn("RenderActorLimited=4", text)
        self.assertIn("IsKeepMinFrameRate=False", text)

    def test_empty_mode_is_daily(self):
        self.assertIn("RenderActorLimited=6", self._run("--mode", "")[1])

    def test_unknown_mode(self):
        self.assertEqual(self._run("--mode", "turbo")[0], 2)

    def test_set_crash_guard_refused(self):
        rc, _, _ = self._run("--set", "Video.UseAGP=True")
        self.assertEqual(rc, 3)


class TestLauncherWiring(unittest.TestCase):
    """l2_ctl.sh run forwards L2_OPTION_SKIP / L2_OPTION_SET (whitespace-separated) to the patcher."""

    def test_env_vars_forwarded(self):
        with open_launcher() as f:
            text = f.read()
        self.assertIn('for _sec in ${L2_OPTION_SKIP:-}; do _opt_ab+=(--skip-section "${_sec}"); done', text)
        self.assertIn('for _kv in ${L2_OPTION_SET:-}; do _opt_ab+=(--set "${_kv}"); done', text)
        self.assertIn('--servers-json "${L2_CONFIG_DIR}/servers.json" --server "${s_id}" --mode "${cli_mode}" "${_opt_ab[@]}"',
                      text)


if __name__ == "__main__":
    unittest.main()
