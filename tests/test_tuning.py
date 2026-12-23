#!/usr/bin/env python3
"""
Unit tests for L2 tuning configuration templates (dxvk.conf.template, Option.ini.template).
"""

import os
import unittest

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
DXVK_TEMPLATE = os.path.join(PROJECT_ROOT, "config", "dxvk.conf.template")
OPTION_TEMPLATE = os.path.join(PROJECT_ROOT, "config", "Option.ini.template")


class TestTuningTemplates(unittest.TestCase):
    @staticmethod
    def _parse_active_dxvk_keys(content: str) -> dict[str, str]:
        active: dict[str, str] = {}
        for raw_line in content.splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            active[k.strip()] = v.strip()
        return active

    def test_dxvk_template_exists_and_valid(self):
        self.assertTrue(os.path.isfile(DXVK_TEMPLATE))
        with open(DXVK_TEMPLATE, "r", encoding="utf-8") as f:
            content = f.read()

        # Check active (non-comment) DXVK v3.2.1 directives
        active = self._parse_active_dxvk_keys(content)
        self.assertIn("d3d9.maxFrameRate", active)
        self.assertIn("d3d9.samplerAnisotropy", active)
        self.assertIn("d3d9.deferSurfaceCreation", active)
        self.assertEqual(active.get("dxvk.enableGraphicsPipelineLibrary"), "Auto")
        self.assertNotIn("d3d9.cachedWriteOnlyBuffers", active)
        self.assertNotIn("dxvk.enableAsync", active)
        self.assertNotIn("dxvk.latencySleep", active)
        self.assertNotIn("d3d9.cachedDynamicBuffers", active)

    def test_option_ini_template_exists_and_valid(self):
        self.assertTrue(os.path.isfile(OPTION_TEMPLATE))
        with open(OPTION_TEMPLATE, "r", encoding="utf-8") as f:
            content = f.read()

        # Check critical video sections
        self.assertIn("[Video]", content)
        self.assertIn("StartupResolutionX=1920", content)
        self.assertIn("StartupResolutionY=1080", content)
        self.assertIn("ColorBits=32", content)

    def test_desktop_launchers_and_icon_exist(self):
        icon_path = os.path.join(PROJECT_ROOT, "config", "l2-icon.png")
        self.assertTrue(os.path.isfile(icon_path), f"Missing L2 icon: {icon_path}")
        self.assertGreater(os.path.getsize(icon_path), 500, "L2 icon appears empty")

        launchers = {"l2suda-optimizado": "run l2suda-optimizado\n", "l2suda-asedio": "run l2suda-optimizado --asedio\n"}
        for name, run in launchers.items():
            desktop_path = os.path.join(PROJECT_ROOT, "config", f"{name}.desktop")
            self.assertTrue(os.path.isfile(desktop_path), f"Missing desktop entry: {desktop_path}")
            with open(desktop_path, "r", encoding="utf-8") as f:
                d_content = f.read()
            self.assertIn(f"Name={name}\n", d_content)
            self.assertIn(f"Exec=/mnt/disk4u/L2/scripts/l2_ctl.sh {run}", d_content)
            # The repo .desktop files are templates with the canonical /mnt/disk4u/L2 prefix (like Exec above):
            # quick_setup.sh render_desktop rewrites it to the real checkout. Comparing with PROJECT_ROOT broke CI.
            self.assertIn("Icon=/mnt/disk4u/L2/config/l2-icon.png", d_content)

    def test_reproducible_profile_templates_exist(self):
        checks = {
            "vkBasalt.conf.template": [
                "effects = mxao:smaa:l2gi:l2bloom:deband:lut:dls",
                "debandAvgdiff = 1.2",
                "lutFile = ",
            ],
            "dxvk.siege.conf.template": [
                "d3d9.samplerAnisotropy = 4",
            ],
            "Option.optimized.ini.template": [
                "Pawn=6.000000",
                "PostProc=0",
            ],
            "Option.siege.ini.template": [
                "PawnShadow=False",
                "SkipAnim=1",
            ],
        }
        for filename, snippets in checks.items():
            path = os.path.join(PROJECT_ROOT, "config", filename)
            self.assertTrue(os.path.isfile(path), f"Missing template: {path}")
            with open(path, "r", encoding="utf-8", errors="ignore") as f:
                content = f.read()
            for s in snippets:
                self.assertIn(s, content, f"Missing '{s}' in {filename}")

    def test_portability_and_active_dxvk_directives(self):
        env_path = os.path.join(PROJECT_ROOT, "scripts", "env.sh")
        with open(env_path, "r", encoding="utf-8") as f:
            env_content = f.read()
        self.assertNotIn('L2_PROJECT_ROOT="/mnt/disk4u/L2"', env_content)
        self.assertNotIn("/home/floky", env_content)
        self.assertIn('PULSE_LATENCY_MSEC="${PULSE_LATENCY_MSEC:-60}"', env_content)
        self.assertNotIn("export WINEESYNC=1", env_content)
        self.assertNotIn("export WINEFSYNC=1", env_content)

        apply_path = os.path.join(PROJECT_ROOT, "scripts", "apply_tuning.sh")
        with open(apply_path, "r", encoding="utf-8") as f:
            apply_content = f.read()
        self.assertIn("--force", apply_content)
        # every profile gets the daily template; the siege one belongs to the --asedio mode (run_modes.py)
        self.assertIn("Option.optimized.ini.template", apply_content)
        self.assertNotIn("case \"${SERVER_ID}\" in", apply_content)

        for tmpl in ("dxvk.conf.template", "dxvk.siege.conf.template"):
            with open(os.path.join(PROJECT_ROOT, "config", tmpl), "r", encoding="utf-8") as f:
                active = self._parse_active_dxvk_keys(f.read())
            self.assertEqual(active.get("dxvk.enableGraphicsPipelineLibrary"), "Auto")
            self.assertEqual(active.get("dxvk.numCompilerThreads"), "4")
            self.assertEqual(active.get("d3d9.deviceLossOnFocusLoss"), "False")
            self.assertNotIn("d3d9.cachedWriteOnlyBuffers", active)
            self.assertNotIn("d3d9.cachedDynamicBuffers", active)
            self.assertNotIn("dxvk.latencySleep", active)
            self.assertNotIn("dxvk.enableAsync", active)

    def test_patch_option_ini_helper_preserves_eol_and_upserts_crash_guards(self):
        import subprocess
        import tempfile

        helper = os.path.join(PROJECT_ROOT, "scripts", "patch_option_ini.py")
        self.assertTrue(os.path.isfile(helper), "scripts/patch_option_ini.py missing")

        with tempfile.TemporaryDirectory() as tmpdir:
            lf_ini = os.path.join(tmpdir, "Option_lf.ini")
            with open(lf_ini, "wb") as f:
                f.write(b"[Video]\nStartupResolutionX=1920\nUseAGP=True\n")
            res = subprocess.run(["python3", helper, lf_ini], capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, res.stderr)
            with open(lf_ini, "rb") as f:
                raw_lf = f.read()
            self.assertNotIn(b"\r\n", raw_lf)
            txt_lf = raw_lf.decode("utf-8")
            for k in ("UseAGP=False", "GPUAnimation=False", "PostProc=0", "StartupFullScreen=False"):
                self.assertIn(k, txt_lf)

            crlf_ini = os.path.join(tmpdir, "Option_crlf.ini")
            with open(crlf_ini, "wb") as f:
                f.write(b"[Video]\r\nPostProc=3\r\n[Audio]\r\nSound=True\r\n")
            res2 = subprocess.run(["python3", helper, crlf_ini], capture_output=True, text=True)
            self.assertEqual(res2.returncode, 0, res2.stderr)
            with open(crlf_ini, "rb") as f:
                raw_crlf = f.read()
            self.assertNotIn(b"\n", raw_crlf.replace(b"\r\n", b""))
            txt_crlf = raw_crlf.decode("utf-8")
            self.assertIn("PostProc=0\r\n", txt_crlf)
            self.assertIn("UseAGP=False\r\n", txt_crlf)
            self.assertIn("GPUAnimation=False\r\n", txt_crlf)
            self.assertIn("StartupFullScreen=False\r\n", txt_crlf)
            # Idempotency check
            subprocess.run(["python3", helper, crlf_ini], check=True)
            with open(crlf_ini, "rb") as f:
                self.assertEqual(f.read(), raw_crlf)


if __name__ == "__main__":
    unittest.main()
