#!/usr/bin/env python3
"""
Unit tests for universal portability & interactive onboarding:
- scripts/setup_mangohud.sh (official MangoHud v0.8.4 local implicit installer)
- scripts/setup_vkbasalt.sh (automatic shader clones + immutable/SteamOS hint)
- scripts/adapt_display.py (auto-adapt Option.ini + dxvk.conf preserving CRLF & crash-guards)
- scripts/env.sh (NVIDIA offload guarded for AMD/Intel/SteamOS safety)
- quick_setup.sh (interactive wizard + opt-in paid lsfg-vk + Deck flags)
- scripts/l2_ctl.sh (universal GPU + MangoHud doctor detection)
"""

import os
import subprocess
import tempfile
import unittest

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
SETUP_MANGOHUD_SH = os.path.join(PROJECT_ROOT, "scripts", "setup_mangohud.sh")
SETUP_VKBASALT_SH = os.path.join(PROJECT_ROOT, "scripts", "setup_vkbasalt.sh")
ADAPT_DISPLAY_PY = os.path.join(PROJECT_ROOT, "scripts", "adapt_display.py")
ENV_SH = os.path.join(PROJECT_ROOT, "scripts", "env.sh")
QUICK_SETUP_SH = os.path.join(PROJECT_ROOT, "quick_setup.sh")
L2_CTL_SH = os.path.join(PROJECT_ROOT, "scripts", "l2_ctl.sh")


class TestUniversalPortability(unittest.TestCase):
    def test_setup_mangohud_script_exists_valid_and_pinned(self):
        self.assertTrue(os.path.isfile(SETUP_MANGOHUD_SH), "scripts/setup_mangohud.sh missing")
        self.assertTrue(os.access(SETUP_MANGOHUD_SH, os.X_OK), "scripts/setup_mangohud.sh not executable")

        res = subprocess.run(["bash", "-n", SETUP_MANGOHUD_SH], capture_output=True, text=True)
        self.assertEqual(res.returncode, 0, f"bash -n failed: {res.stderr}")

        help_res = subprocess.run([SETUP_MANGOHUD_SH, "--help"], capture_output=True, text=True)
        self.assertEqual(help_res.returncode, 0, help_res.stderr)
        self.assertIn("--check", help_res.stdout)

        chk_res = subprocess.run([SETUP_MANGOHUD_SH, "--check"], capture_output=True, text=True)
        self.assertEqual(chk_res.returncode, 0, chk_res.stderr)

        with open(SETUP_MANGOHUD_SH, "r", encoding="utf-8") as f:
            src = f.read()
        self.assertIn("MangoHud-0.8.4.r0.g992103e.tar.gz", src)
        self.assertIn("json.dump", src)

    def test_setup_vkbasalt_clones_shaders_and_handles_immutable_distros(self):
        with open(SETUP_VKBASALT_SH, "r", encoding="utf-8") as f:
            src = f.read()
        self.assertIn("https://github.com/crosire/reshade-shaders.git", src)
        self.assertIn("slim", src)
        self.assertIn("https://github.com/CeeJayDK/SweetFX.git", src)
        self.assertIn("master", src)
        self.assertIn("distrobox", src.lower())
        self.assertIn("--no-vkbasalt", src)

    def test_adapt_display_deck_borderless_and_desktop_windowed(self):
        self.assertTrue(os.path.isfile(ADAPT_DISPLAY_PY), "scripts/adapt_display.py missing")
        self.assertTrue(os.access(ADAPT_DISPLAY_PY, os.X_OK), "scripts/adapt_display.py not executable")

        base_ini = (
            "[Video]\r\n"
            "UseAGP=False\r\n"
            "GamePlayViewportX=1920\r\n"
            "GamePlayViewportY=1008\r\n"
            "StartupResolutionX=1920\r\n"
            "StartupResolutionY=1008\r\n"
            "StartupFullScreen=False\r\n"
            "GPUAnimation=False\r\n"
            "PostProc=0\r\n"
            "RefreshRate=60\r\n"
            "\r\n"
            "[Game]\r\n"
            "EnterChatting=True\r\n"
        )
        base_dxvk = "d3d9.maxFrameRate = 60\nd3d9.presentInterval = 0\n"

        with tempfile.TemporaryDirectory() as tmpdir:
            deck_ini = os.path.join(tmpdir, "Option_deck.ini")
            deck_dxvk = os.path.join(tmpdir, "dxvk_deck.conf")
            with open(deck_ini, "wb") as f:
                f.write(base_ini.encode("utf-8"))
            with open(deck_dxvk, "w", encoding="utf-8") as f:
                f.write(base_dxvk)

            res = subprocess.run(
                [
                    ADAPT_DISPLAY_PY,
                    "--option-ini", deck_ini,
                    "--dxvk-conf", deck_dxvk,
                    "--width", "1280",
                    "--height", "800",
                    "--hz", "90",
                    "--borderless",
                ],
                capture_output=True,
                text=True,
            )
            self.assertEqual(res.returncode, 0, res.stderr)

            raw = open(deck_ini, "rb").read()
            self.assertIn(b"\r\n", raw, "CRLF must be preserved")
            txt = raw.decode("utf-8")
            for expected in (
                "GamePlayViewportX=1280\r\n",
                "GamePlayViewportY=800\r\n",
                "StartupResolutionX=1280\r\n",
                "StartupResolutionY=800\r\n",
                "RefreshRate=90\r\n",
                "UseAGP=False\r\n",
                "GPUAnimation=False\r\n",
                "PostProc=0\r\n",
                "StartupFullScreen=False\r\n",
                "EnterChatting=True\r\n",
            ):
                self.assertIn(expected, txt)
            with open(deck_dxvk, "r", encoding="utf-8") as f:
                self.assertIn("d3d9.maxFrameRate = 90", f.read())

            desk_ini = os.path.join(tmpdir, "Option_desk.ini")
            desk_dxvk = os.path.join(tmpdir, "dxvk_desk.conf")
            with open(desk_ini, "wb") as f:
                f.write(base_ini.encode("utf-8"))
            with open(desk_dxvk, "w", encoding="utf-8") as f:
                f.write(base_dxvk)

            res2 = subprocess.run(
                [
                    ADAPT_DISPLAY_PY,
                    "--option-ini", desk_ini,
                    "--dxvk-conf", desk_dxvk,
                    "--width", "2560",
                    "--height", "1440",
                    "--hz", "144",
                ],
                capture_output=True,
                text=True,
            )
            self.assertEqual(res2.returncode, 0, res2.stderr)
            with open(desk_ini, "r", encoding="utf-8", newline="") as f:
                txt2 = f.read()
            self.assertIn("GamePlayViewportX=2560\r\n", txt2)
            self.assertIn("GamePlayViewportY=1368\r\n", txt2)
            self.assertIn("StartupResolutionX=2560\r\n", txt2)
            self.assertIn("StartupResolutionY=1440\r\n", txt2)
            self.assertIn("RefreshRate=144\r\n", txt2)
            with open(desk_dxvk, "r", encoding="utf-8") as f:
                self.assertIn("d3d9.maxFrameRate = 144", f.read())

    def test_env_sh_guards_nvidia_prime_offload(self):
        with open(ENV_SH, "r", encoding="utf-8") as f:
            src = f.read()
        self.assertIn("L2_FORCE_NVIDIA", src)
        self.assertIn("/dev/nvidia0", src)
        self.assertIn("/proc/driver/nvidia", src)
        lines = src.splitlines()
        nv_line = next(i for i, ln in enumerate(lines) if "export __NV_PRIME_RENDER_OFFLOAD=1" in ln)
        self.assertTrue(lines[nv_line].startswith("    "), "PRIME offload must be inside an if guard")

    def test_quick_setup_interactive_flags_and_paid_lsfg_notice(self):
        help_res = subprocess.run([QUICK_SETUP_SH, "--help"], capture_output=True, text=True)
        self.assertEqual(help_res.returncode, 0, help_res.stderr)
        for flag in ("--with-lsfg", "--no-lsfg", "--no-vkbasalt", "--no-mangohud", "--adapt-display", "--deck"):
            self.assertIn(flag, help_res.stdout, f"Missing {flag} in quick_setup.sh --help")

        dry_res = subprocess.run([QUICK_SETUP_SH, "--dry-run"], capture_output=True, text=True)
        self.assertEqual(dry_res.returncode, 0, dry_res.stderr)

        with open(QUICK_SETUP_SH, "r", encoding="utf-8") as f:
            src = f.read()
        self.assertIn("Lossless Scaling", src)
        self.assertIn("patito", src.lower())

    def test_l2_ctl_doctor_universal_gpu_and_mangohud(self):
        with open(L2_CTL_SH, "r", encoding="utf-8") as f:
            src = f.read()
        self.assertIn('echo -n "GPU: "', src)
        self.assertIn('echo -n "MangoHud: "', src)
        self.assertIn("setup_mangohud.sh", src)
        self.assertIn("steamos", src.lower())


if __name__ == "__main__":
    unittest.main()
