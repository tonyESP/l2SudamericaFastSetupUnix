#!/usr/bin/env python3
"""
Unit and integration tests for opt-in lsfg-vk Frame Generation support.
"""

import json
import os
import subprocess
import tempfile
import unittest

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
SETUP_LSFG_SH = os.path.join(PROJECT_ROOT, "scripts", "setup_lsfg.sh")
L2_CTL = os.path.join(PROJECT_ROOT, "scripts", "l2_ctl.sh")
LSFG_LAYER_JSON = os.path.join(
    PROJECT_ROOT, "tools", "lsfg_vk", "layer.d", "VkLayer_LS_frame_generation.json"
)


class TestLsfgVkSupport(unittest.TestCase):
    def test_setup_lsfg_script_exists_and_syntax_valid(self):
        self.assertTrue(os.path.isfile(SETUP_LSFG_SH), "scripts/setup_lsfg.sh missing")
        self.assertTrue(os.access(SETUP_LSFG_SH, os.X_OK), "scripts/setup_lsfg.sh not executable")
        res = subprocess.run(["bash", "-n", SETUP_LSFG_SH], capture_output=True, text=True)
        self.assertEqual(res.returncode, 0, f"Syntax error in setup_lsfg.sh: {res.stderr}")

    def test_setup_lsfg_check_mode(self):
        res = subprocess.run([SETUP_LSFG_SH, "--check"], capture_output=True, text=True)
        self.assertEqual(res.returncode, 0, f"setup_lsfg.sh --check failed: {res.stderr}")
        self.assertIn("liblsfg-vk.so", res.stdout)
        self.assertIn("Lossless.dll", res.stdout)

    def test_l2_ctl_supports_lsfg_cli_and_env_directives(self):
        with open(L2_CTL, "r", encoding="utf-8") as f:
            content = f.read()

        for token in (
            "--lsfg",
            "L2_LSFG",
            "VK_LAYER_LS_frame_generation",
            "LSFG_LEGACY=1",
            "LSFG_DLL_PATH",
            "LSFG_MULTIPLIER",
            "LSFG_FLOW_SCALE",
            "LSFG_PERFORMANCE_MODE",
        ):
            self.assertIn(token, content, f"Missing '{token}' in scripts/l2_ctl.sh")

        usage = subprocess.run([L2_CTL], capture_output=True, text=True)
        self.assertIn("run <server_id> [--lsfg]", usage.stdout)

    def test_lsfg_layer_json_valid_when_installed(self):
        if not os.path.isfile(LSFG_LAYER_JSON):
            self.skipTest("lsfg-vk layer JSON not installed yet")

        with open(LSFG_LAYER_JSON, "r", encoding="utf-8") as f:
            data = json.load(f)

        layer = data["layer"]
        self.assertEqual(layer["name"], "VK_LAYER_LS_frame_generation")
        lib_path = layer["library_path"]
        self.assertTrue(os.path.isfile(lib_path), f"Missing library_path: {lib_path}")

        file_res = subprocess.run(["file", lib_path], capture_output=True, text=True)
        self.assertEqual(file_res.returncode, 0)
        self.assertIn("ELF 64-bit", file_res.stdout)

    def test_setup_lsfg_discovers_dll_from_steam_libraryfolders_vdf(self):
        with tempfile.TemporaryDirectory() as tmp:
            fake_home = os.path.join(tmp, "home")
            steamapps = os.path.join(fake_home, ".local", "share", "Steam", "steamapps")
            ext_lib = os.path.join(tmp, "Custom SteamLib")
            dll_dir = os.path.join(ext_lib, "steamapps", "common", "Lossless Scaling")
            dll_path = os.path.join(dll_dir, "Lossless.dll")
            os.makedirs(steamapps, exist_ok=True)
            os.makedirs(dll_dir, exist_ok=True)
            with open(dll_path, "wb") as f:
                f.write(b"MZ")
            with open(os.path.join(steamapps, "libraryfolders.vdf"), "w", encoding="utf-8") as f:
                f.write(f'"libraryfolders"\n{{\n\t"0"\n\t{{\n\t\t"path"\t\t"{ext_lib}"\n\t}}\n}}\n')

            env = os.environ.copy()
            env["HOME"] = fake_home
            env["LSFG_DLL_PATH"] = ""
            res = subprocess.run([SETUP_LSFG_SH, "--check"], env=env, capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertIn(f"Lossless.dll detectada: {dll_path}", res.stdout)


if __name__ == "__main__":
    unittest.main()
