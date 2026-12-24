#!/usr/bin/env python3
"""
End-to-end: `l2_ctl.sh run <profile> [--asedio|--wined3d]` in a throwaway project tree.

The tree holds copies of scripts/ and config/, a fake client and a fake wine that only records its environment, so
the real launcher runs from argument parsing to the wine call without starting the game. Found on 2026-12-23:
without a mode the launcher died silently (`read` hit EOF on the empty trailing template fields under set -e).
"""
import os
import sys
import time
import unittest

sys.path.insert(0, os.path.dirname(__file__))
from launcher_tree import ROOT, LauncherTree, stop_process  # noqa: E402


class TestLauncherModes(unittest.TestCase):
    def setUp(self):
        self.t = LauncherTree()
        self.addCleanup(self.t.cleanup)

    def ok(self, *args):
        res = self.t.run(*args)
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        return res

    def test_daily_run_reaches_wine_with_dxvk(self):
        self.ok()
        env = self.t.wine_env()
        self.assertEqual(env["DXVK_CONFIG_FILE"], os.path.join(self.t.sys, "dxvk.conf"))
        self.assertTrue(env["WINEDLLOVERRIDES"].startswith("d3d9=n,b;dxgi=n,b"), env)
        self.assertIsNone(self.t.read(".l2_option_mode"))

    def test_asedio_round_trip_keeps_each_mode_settings(self):
        daily = self.t.read("Option.ini")
        res = self.ok("--asedio")
        self.assertIn("Modo de arranque: asedio", res.stdout)
        env = self.t.wine_env()
        self.assertEqual(env["DXVK_CONFIG_FILE"], os.path.join(self.t.sys, "dxvk.asedio.conf"))
        with open(os.path.join(ROOT, "config", "dxvk.siege.conf.template")) as f:
            self.assertEqual(self.t.read("dxvk.asedio.conf"), f.read())
        self.assertIn("SkipAnim=1", self.t.read("Option.ini"), "siege template active")
        self.assertIn("PostProc=0", self.t.read("Option.ini"))
        self.assertEqual(self.t.read("Option.diario.ini"), daily)

        with open(os.path.join(self.t.sys, "Option.ini"), "a") as f:
            f.write("SiegeTweak=1\n")
        self.ok()
        self.assertNotIn("SiegeTweak", self.t.read("Option.ini"))
        self.assertIn("RenderActorLimited=6", self.t.read("Option.ini"), "daily overrides back")
        self.assertIn("SiegeTweak=1", self.t.read("Option.asedio.ini"))
        self.ok("--asedio")
        self.assertIn("SiegeTweak=1", self.t.read("Option.ini"))

    def test_asedio_follows_the_daily_display(self):
        # quick_setup adapts the daily files to the screen; the siege templates are fixed at 1920x1008@60
        self.t.write("dxvk.conf", "d3d9.maxFrameRate = 144\n")
        daily = self.t.read("Option.ini").replace("GamePlayViewportX=1920", "GamePlayViewportX=1280")
        daily = daily.replace("GamePlayViewportY=1008", "GamePlayViewportY=800")
        self.t.write("Option.ini", daily)
        self.ok("--asedio")
        self.assertIn("GamePlayViewportX=1280", self.t.read("Option.ini"))
        self.assertIn("GamePlayViewportY=800", self.t.read("Option.ini"))
        self.assertIn("SkipAnim=1", self.t.read("Option.ini"), "still the siege file")
        self.assertIn("d3d9.maxFrameRate = 144", self.t.read("dxvk.asedio.conf"))
        self.assertIn("d3d9.samplerAnisotropy", self.t.read("dxvk.asedio.conf"), "rest of the siege template kept")

    def test_wined3d_uses_wine_dlls_and_daily_option_ini(self):
        res = self.ok("--wined3d")
        self.assertIn("WineD3D", res.stdout)
        self.assertTrue(self.t.wine_env()["WINEDLLOVERRIDES"].startswith("d3d9=b;dxgi=b"))
        self.assertIsNone(self.t.read(".l2_option_mode"))

    def test_unknown_mode_fails(self):
        res = self.t.run("--mode", "turbo")
        self.assertEqual(res.returncode, 1)
        self.assertIn("Modo de arranque no válido", res.stdout + res.stderr)

    def fake_config(self, body):
        # run_modes.py config replaced in the tree by a script printing `body`: the launcher must not start wine
        path = os.path.join(self.t.root, "scripts", "run_modes.py")
        with open(path, "w") as f:
            f.write("import sys\nif sys.argv[1] == 'config':\n    sys.stdout.write(%r)\n" % body)
        res = self.t.run()
        self.assertEqual(res.returncode, 1, res.stdout + res.stderr)
        self.assertFalse(os.path.exists(os.path.join(self.t.root, "wine_env.txt")), "wine must not run")
        return res.stdout + res.stderr

    def test_unknown_config_field_aborts(self):
        self.assertIn("campo desconocido: 'turbo'", self.fake_config("executable=system/L2.exe\nturbo=1\n"))

    def test_missing_config_field_aborts(self):
        # the old positional read shifted every later value instead (a missing runner became the proxy host)
        self.assertIn("desincronizados", self.fake_config("executable=system/L2.exe\noption_slot=diario\n"))

    def test_switch_refused_while_this_client_runs(self):
        holder = self.t.hold_game()  # an L2.exe of this client started outside the launcher
        self.addCleanup(stop_process, holder)
        time.sleep(0.2)
        res = self.t.run("--asedio")
        self.assertEqual(res.returncode, 1, res.stdout + res.stderr)
        self.assertIn("ciérrala antes", res.stdout + res.stderr)
        self.assertIsNone(self.t.read(".l2_option_mode"), "nothing switched")

    def test_other_clients_do_not_block_a_switch(self):
        other = os.path.join(self.t.root, "elsewhere", "clients", self.t.profile, "system", "L2.exe")
        holder = self.t.hold(other)
        self.addCleanup(stop_process, holder)
        time.sleep(0.2)
        self.ok("--asedio")


if __name__ == "__main__":
    unittest.main()
