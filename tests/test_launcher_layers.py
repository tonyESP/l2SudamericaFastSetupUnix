#!/usr/bin/env python3
"""
The Vulkan layer environment `l2_ctl.sh run` hands to wine, checked on the environment the fake wine records
(tests/launcher_tree.py) instead of grepping the launcher's source. Invariants from AGENTS.md:

- lsfg-vk is an implicit layer found through XDG_DATA_DIRS, never VK_INSTANCE_LAYERS (the loader ignores
  DISABLE_LSFG=1 for explicit layers: fatal recursion in vkQueuePresentKHR);
- the implicit layers are in the order vkbasalt/xdg64:lsfg_vk/xdg:mangohud/xdg (DXVK -> vkBasalt -> lsfg-vk ->
  MangoHud -> ICD), and --lsfg runs on the pure WoW64 runner with its own -wow64 prefix;
- DXVK loses unified image layouts and memory defrag only when vkBasalt captures depth;
- MangoHud is opt-in (--mangohud or L2_MANGOHUD=1): with it loaded 4 of 6 exits ended in SIGKILL (rc=137) and
  none without it (2026-12-24), and its NVML thread burns ~20-25 % of a core without reading this laptop's GPU.
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(__file__))
from launcher_tree import LauncherTree  # noqa: E402

DEPTH_FLAGS = "dxvk.enableUnifiedImageLayouts=False;dxvk.enableMemoryDefrag=False"


class TestLauncherLayers(unittest.TestCase):
    def setUp(self):
        self.t = LauncherTree()
        self.addCleanup(self.t.cleanup)

    def run_ok(self, *args, **extra):
        res = self.t.run(*args, **extra)
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        return self.t.wine_env()

    def xdg_head(self, env, n):
        return env["XDG_DATA_DIRS"].split(":")[:n]

    def test_lsfg_chain_order_runner_and_prefix(self):
        tools = self.t.install_layers()
        env = self.run_ok("--lsfg", "--mangohud", L2_VKBASALT="1")
        self.assertEqual(self.xdg_head(env, 3), [os.path.join(tools, "vkbasalt/xdg64"),
                                                 os.path.join(tools, "lsfg_vk/xdg"),
                                                 os.path.join(tools, "mangohud/xdg")])
        self.assertNotIn("LS_frame_generation", env.get("VK_INSTANCE_LAYERS", ""))
        self.assertEqual(env["WINE_RUNNER"], "wine-11.22-staging-amd64-wow64")
        self.assertEqual(env["WINEPREFIX"], self.t.prefix + "-wow64")
        self.assertEqual(env["LSFG_PROCESS"], "L2.exe")

    def test_lsfg_without_vkbasalt_keeps_lsfg_above_mangohud(self):
        tools = self.t.install_layers()
        env = self.run_ok("--lsfg", "--no-vkbasalt", "--mangohud", L2_VKBASALT="1")
        self.assertEqual(self.xdg_head(env, 2), [os.path.join(tools, "lsfg_vk/xdg"),
                                                 os.path.join(tools, "mangohud/xdg")])
        self.assertNotIn("vkbasalt", env["XDG_DATA_DIRS"])
        self.assertNotIn("ENABLE_VKBASALT", env)

    def test_daily_run_uses_32bit_vkbasalt_over_mangohud_without_lsfg(self):
        tools = self.t.install_layers()
        env = self.run_ok(L2_VKBASALT="1", L2_MANGOHUD="1")
        self.assertEqual(self.xdg_head(env, 2), [os.path.join(tools, "vkbasalt/xdg32"),
                                                 os.path.join(tools, "mangohud/xdg")])
        self.assertNotIn("lsfg_vk", env["XDG_DATA_DIRS"])
        self.assertEqual(env["WINE_RUNNER"], "wine-11.22-staging-amd64")
        self.assertEqual(env["WINEPREFIX"], self.t.prefix)
        self.assertEqual(env.get("ENABLE_VKBASALT"), "1")

    def test_mangohud_is_off_by_default(self):
        for args in ((), ("--lsfg",)):
            with self.subTest(args=args):
                self.t.install_layers()
                env = self.run_ok(*args, L2_VKBASALT="1")
                self.assertNotIn("mangohud", env["XDG_DATA_DIRS"])
                self.assertNotEqual(env.get("MANGOHUD"), "1")
                self.assertNotIn("DXVK_HUD", env)

    def test_mangohud_flag_and_env_turn_it_on(self):
        tools = self.t.install_layers()
        for args, extra in ((("--mangohud",), {}), ((), {"L2_MANGOHUD": "1"})):
            with self.subTest(args=args, extra=extra):
                env = self.run_ok(*args, **extra)
                self.assertIn(os.path.join(tools, "mangohud/xdg"), env["XDG_DATA_DIRS"].split(":"))
                self.assertEqual(env.get("MANGOHUD"), "1")

    def test_depth_capture_turns_off_dxvk_layout_features(self):
        fx = os.path.join(self.t.root, "tools", "vkbasalt", "l2fx", "probe.fx")
        os.makedirs(os.path.dirname(fx))
        open(fx, "w").close()
        self.t.install_layers(vkbasalt_conf=f"effects = probe:smaa\nprobe = {fx}\ndepthCapture = on\n")
        self.assertIn(DEPTH_FLAGS, self.run_ok(L2_VKBASALT="1").get("DXVK_CONFIG", ""))

    def test_no_depth_capture_keeps_dxvk_defaults(self):
        self.t.install_layers()
        self.assertNotIn(DEPTH_FLAGS, self.run_ok(L2_VKBASALT="1").get("DXVK_CONFIG", ""))


if __name__ == "__main__":
    unittest.main()
