#!/usr/bin/env python3
"""
Unit tests for 64-bit vkBasalt integration, lsfg-vk compatibility patch,
and the 3-layer implicit Vulkan chain (vkBasalt -> lsfg-vk -> MangoHud v0.8.4).
"""

import json
import os
import subprocess
import unittest

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
SETUP_VKBASALT_SH = os.path.join(PROJECT_ROOT, "scripts", "setup_vkbasalt.sh")
COMPAT_PATCH = os.path.join(PROJECT_ROOT, "tools", "patches", "vkbasalt-lsfg-compat.patch")
L2_CTL = os.path.join(PROJECT_ROOT, "scripts", "l2_ctl.sh")
SERVERS_JSON = os.path.join(PROJECT_ROOT, "config", "servers.json")
VKBASALT_XDG64_JSON = os.path.join(
    PROJECT_ROOT,
    "tools",
    "vkbasalt",
    "xdg64",
    "vulkan",
    "implicit_layer.d",
    "vkBasalt.x86_64.json",
)


class TestVkBasalt64AndLayerChain(unittest.TestCase):
    def test_setup_vkbasalt_script_exists_and_valid(self):
        self.assertTrue(os.path.isfile(SETUP_VKBASALT_SH), "scripts/setup_vkbasalt.sh missing")
        self.assertTrue(os.access(SETUP_VKBASALT_SH, os.X_OK), "scripts/setup_vkbasalt.sh not executable")

        res = subprocess.run(["bash", "-n", SETUP_VKBASALT_SH], capture_output=True, text=True)
        self.assertEqual(res.returncode, 0, f"bash -n failed: {res.stderr}")

        help_res = subprocess.run([SETUP_VKBASALT_SH, "--help"], capture_output=True, text=True)
        self.assertEqual(help_res.returncode, 0, f"--help failed: {help_res.stderr}")
        self.assertIn("--check", help_res.stdout)

        chk_res = subprocess.run([SETUP_VKBASALT_SH, "--check"], capture_output=True, text=True)
        self.assertEqual(chk_res.returncode, 0, f"--check failed: {chk_res.stderr}")

    def test_vkbasalt_lsfg_compat_patch_exists_and_guards_compute_devices(self):
        self.assertTrue(os.path.isfile(COMPAT_PATCH), "tools/patches/vkbasalt-lsfg-compat.patch missing")
        with open(COMPAT_PATCH, "r", encoding="utf-8") as f:
            patch_txt = f.read()

        self.assertIn("VK_KHR_swapchain", patch_txt)
        self.assertIn("VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_FEATURES_2", patch_txt)
        self.assertIn("modifiedCreateInfo.imageUsage |=", patch_txt)
        self.assertIn("std::recursive_mutex", patch_txt)
        self.assertIn("lock.unlock()", patch_txt)
        self.assertIn("*new std::recursive_mutex()", patch_txt)

    def test_l2_ctl_supports_no_vkbasalt_and_three_layer_implicit_order(self):
        with open(L2_CTL, "r", encoding="utf-8") as f:
            content = f.read()

        for token in ("--no-vkbasalt", "L2_VKBASALT", "vkbasalt/xdg64", "vkbasalt/xdg32"):
            self.assertIn(token, content, f"Missing '{token}' in scripts/l2_ctl.sh")

        # XDG_DATA_DIRS prepend order MUST be: mangohud -> lsfg_vk -> vkbasalt/xdg64
        # so final XDG_DATA_DIRS starts with vkbasalt/xdg64:lsfg_vk/xdg:mangohud/xdg:...
        idx_mh = content.index('export XDG_DATA_DIRS="${L2_TOOLS_DIR}/mangohud/xdg')
        idx_ls = content.index('export XDG_DATA_DIRS="${L2_TOOLS_DIR}/lsfg_vk/xdg')
        idx_vb = content.index('export XDG_DATA_DIRS="${L2_TOOLS_DIR}/vkbasalt/xdg64')
        self.assertLess(idx_mh, idx_ls, "mangohud/xdg must be prepended before lsfg_vk/xdg")
        self.assertLess(idx_ls, idx_vb, "lsfg_vk/xdg must be prepended before vkbasalt/xdg64")

        usage = subprocess.run([L2_CTL], capture_output=True, text=True)
        self.assertIn("--no-vkbasalt", usage.stdout)

    def test_servers_json_enables_vkbasalt_on_plus_not_asedio(self):
        with open(SERVERS_JSON, "r", encoding="utf-8") as f:
            servers = json.load(f)["servers"]

        self.assertTrue(servers["l2suda-optimizado-plus"].get("vkbasalt"), "l2suda-optimizado-plus must enable vkbasalt")
        self.assertFalse(servers["l2suda-asedio"].get("vkbasalt"), "l2suda-asedio must keep vkbasalt disabled")

    def test_vkbasalt_xdg64_manifest_valid_when_installed(self):
        if not os.path.isfile(VKBASALT_XDG64_JSON):
            self.skipTest("vkBasalt 64-bit implicit manifest not built yet")

        with open(VKBASALT_XDG64_JSON, "r", encoding="utf-8") as f:
            data = json.load(f)

        layer = data["layer"]
        self.assertEqual(layer["name"], "VK_LAYER_VKBASALT_post_processing")
        self.assertIn("lib64/libvkbasalt.so", layer["library_path"])
        self.assertEqual(layer["enable_environment"], {"ENABLE_VKBASALT": "1"})
        self.assertEqual(layer["disable_environment"], {"DISABLE_VKBASALT": "1"})


if __name__ == "__main__":
    unittest.main()
