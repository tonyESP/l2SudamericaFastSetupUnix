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
    PROJECT_ROOT,
    "tools",
    "lsfg_vk",
    "xdg",
    "vulkan",
    "implicit_layer.d",
    "VkLayer_LS_frame_generation.json",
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
            "XDG_DATA_DIRS",
            "lsfg_vk/xdg",
            "LSFG_LEGACY=1",
            "LSFG_DLL_PATH",
            "LSFG_MULTIPLIER",
            "LSFG_FLOW_SCALE",
            "LSFG_PERFORMANCE_MODE",
            "LSFG_EXPERIMENTAL_PRESENT_MODE:-fifo",
            "LSFG_PROCESS",
            "--lsfg-present",
            "mangohud/xdg",
        ):
            self.assertIn(token, content, f"Missing '{token}' in scripts/l2_ctl.sh")

        with open(SETUP_LSFG_SH, "r", encoding="utf-8") as f:
            setup_src = f.read()
        self.assertIn("json.dump", setup_src)
        self.assertNotIn('"library_path": "${LSFG_LIB}"', setup_src)

        # Must NOT force lsfg-vk via VK_INSTANCE_LAYERS (breaks DISABLE_LSFG=1 recursion guard)
        self.assertNotIn('VK_INSTANCE_LAYERS="VK_LAYER_LS_frame_generation', content)

        # mangohud/xdg MUST be prepended before lsfg_vk/xdg so final XDG_DATA_DIRS starts with
        # lsfg_vk/xdg:mangohud/xdg:... (enforcing DXVK -> lsfg-vk -> MangoHud v0.8.4 -> ICD)
        self.assertLess(
            content.index('export XDG_DATA_DIRS="${L2_TOOLS_DIR}/mangohud/xdg'),
            content.index('export XDG_DATA_DIRS="${L2_TOOLS_DIR}/lsfg_vk/xdg'),
            "mangohud/xdg must be prepended before lsfg_vk/xdg in scripts/l2_ctl.sh",
        )

        usage = subprocess.run([L2_CTL], capture_output=True, text=True)
        self.assertIn("run <server_id> [--lsfg]", usage.stdout)

    def test_lsfg_layer_json_valid_when_installed(self):
        if not os.path.isfile(LSFG_LAYER_JSON):
            self.skipTest("lsfg-vk layer JSON not installed yet")

        with open(LSFG_LAYER_JSON, "r", encoding="utf-8") as f:
            data = json.load(f)

        layer = data["layer"]
        self.assertEqual(layer["name"], "VK_LAYER_LS_frame_generation")
        self.assertEqual(layer["disable_environment"], {"DISABLE_LSFG": "1"})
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

    def test_setup_lsfg_declares_wow64_runner(self):
        with open(SETUP_LSFG_SH, "r", encoding="utf-8") as f:
            content = f.read()
        self.assertIn("wine-11.22-staging-amd64-wow64", content)
        res = subprocess.run([SETUP_LSFG_SH, "--check"], capture_output=True, text=True)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("WoW64", res.stdout)

    def test_provision_prefix_supports_wow64_flag(self):
        prov_sh = os.path.join(PROJECT_ROOT, "scripts", "provision_prefix.sh")
        chk = subprocess.run(["bash", "-n", prov_sh], capture_output=True, text=True)
        self.assertEqual(chk.returncode, 0, f"Syntax error in provision_prefix.sh: {chk.stderr}")
        with open(prov_sh, "r", encoding="utf-8") as f:
            content = f.read()
        self.assertIn("--wow64", content)
        self.assertIn('WINEARCH="win64"', content)
        self.assertIn("-wow64", content)

    def test_l2_ctl_uses_wow64_runner_and_prefix_for_lsfg(self):
        with open(L2_CTL, "r", encoding="utf-8") as f:
            content = f.read()
        self.assertIn("wine-11.22-staging-amd64-wow64", content)
        self.assertIn("${s_id}-wow64", content)
        self.assertIn("vkBasalt 64-bit activo", content)

    def test_wow64_runner_has_no_i386_unix_loader_when_installed(self):
        runner_dir = os.path.join(
            PROJECT_ROOT, "tools", "runners", "wine-11.22-staging-amd64-wow64"
        )
        wine_bin = os.path.join(runner_dir, "bin", "wine")
        if not os.path.isfile(wine_bin):
            self.skipTest("WoW64 runner not installed yet")
        file_res = subprocess.run(["file", wine_bin], capture_output=True, text=True)
        self.assertEqual(file_res.returncode, 0)
        self.assertIn("ELF 64-bit", file_res.stdout)
        i386_loader = os.path.join(runner_dir, "lib", "wine", "i386-unix", "wine")
        self.assertFalse(os.path.exists(i386_loader), "Pure WoW64 runner must not ship i386-unix/wine")

    def test_modern_stack_reproducibility_docs_exist(self):
        guide_path = os.path.join(PROJECT_ROOT, "docs", "MODERN_STACK_GUIDE.md")
        self.assertTrue(os.path.isfile(guide_path), "docs/MODERN_STACK_GUIDE.md missing")
        with open(guide_path, "r", encoding="utf-8") as f:
            guide = f.read()

        for token in (
            "DXVK",
            "3.2.1",
            "enable_ntsync_hwe.sh",
            "/dev/ntsync",
            "setup_lsfg.sh",
            "wine-11.22-staging-amd64-wow64",
            "XDG_DATA_DIRS",
            "DISABLE_LSFG",
            "LSFG_EXPERIMENTAL_PRESENT_MODE",
            "fifo",
        ):
            self.assertIn(token, guide, f"Missing '{token}' in docs/MODERN_STACK_GUIDE.md")

        for doc_name in ("README.md", "AGENTS.md", "CLAUDE.md"):
            doc_path = os.path.join(PROJECT_ROOT, doc_name)
            with open(doc_path, "r", encoding="utf-8") as f:
                content = f.read()
            self.assertIn("--lsfg", content, f"Missing '--lsfg' in {doc_name}")
            self.assertIn(
                "MODERN_STACK_GUIDE.md",
                content,
                f"Missing 'MODERN_STACK_GUIDE.md' reference in {doc_name}",
            )

    def test_setup_lsfg_supports_dual_version_v1_and_v2(self):
        with open(SETUP_LSFG_SH, "r", encoding="utf-8") as f:
            content = f.read()

        for token in (
            "--v2",
            "--v1",
            "builds.lsfg-vk.dev",
            'LSFG_V2_VERSION="2.0.0"',
            "tar.xz",
            "tarfile",
            "VERSION",
            "lsfg-vk-cli",
            "DISABLE_LSFGVK",
        ):
            self.assertIn(token, content, f"Missing '{token}' in scripts/setup_lsfg.sh")

        help_res = subprocess.run([SETUP_LSFG_SH, "--help"], capture_output=True, text=True)
        self.assertEqual(help_res.returncode, 0, help_res.stderr)
        self.assertIn("--v2", help_res.stdout)
        self.assertIn("--v1", help_res.stdout)

    def test_l2_ctl_supports_lsfg_v2_conf_toml_and_preserves_v1(self):
        with open(L2_CTL, "r", encoding="utf-8") as f:
            content = f.read()

        for token in (
            "LSFGVK_CONFIG",
            "LSFGVK_PROFILE",
            "L2_LSFG_FP16",
            "conf.toml",
            "lsfg_vk/VERSION",
            "LSFG_LEGACY=1",
            "LSFG_EXPERIMENTAL_PRESENT_MODE:-fifo",
        ):
            self.assertIn(token, content, f"Missing '{token}' in scripts/l2_ctl.sh")

        # Keep exact 3-layer prepend order intact
        idx_mh = content.index('export XDG_DATA_DIRS="${L2_TOOLS_DIR}/mangohud/xdg')
        idx_ls = content.index('export XDG_DATA_DIRS="${L2_TOOLS_DIR}/lsfg_vk/xdg')
        idx_vb = content.index('export XDG_DATA_DIRS="${L2_TOOLS_DIR}/vkbasalt/xdg64')
        self.assertLess(idx_mh, idx_ls)
        self.assertLess(idx_ls, idx_vb)


if __name__ == "__main__":
    unittest.main()
