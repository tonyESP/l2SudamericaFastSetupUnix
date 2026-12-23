#!/usr/bin/env python3
"""
End-to-end: `l2_ctl.sh run <profile> [--asedio|--wined3d]` in a throwaway project tree.

The tree holds copies of scripts/ and config/, a fake client and a fake wine that only records its environment, so
the real launcher runs from argument parsing to the wine call without starting the game. Found on 2026-12-23:
without a mode the launcher died silently (`read` hit EOF on the empty trailing template fields under set -e).
"""
import os
import shutil
import subprocess
import tempfile
import time
import unittest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
PROFILE = "l2suda-optimizado"

FAKE_WINE = """#!/bin/bash
out="$(dirname "$0")/../../../../wine_env.txt"
env | grep -E '^(DXVK_CONFIG_FILE|WINEDLLOVERRIDES)=' | sort > "$out"
exit 0
"""


class LauncherTree:
    def __init__(self):
        self.root = tempfile.mkdtemp(prefix="l2run_")
        for d in ("scripts", "config"):
            shutil.copytree(os.path.join(ROOT, d), os.path.join(self.root, d))
        self.client = os.path.join(self.root, "clients", PROFILE)
        self.sys = os.path.join(self.client, "system")
        os.makedirs(self.sys)
        os.makedirs(os.path.join(self.root, "prefixes", PROFILE, "drive_c"))
        open(os.path.join(self.root, "prefixes", PROFILE, "system.reg"), "w").close()
        with open(os.path.join(self.sys, "L2.exe"), "wb") as f:
            f.write(b"MZ")
        shutil.copy(os.path.join(ROOT, "config", "Option.optimized.ini.template"), os.path.join(self.sys, "Option.ini"))
        shims = os.path.join(self.root, "tools", "shims")
        os.makedirs(shims)
        open(os.path.join(shims, "l2_auth_redir.so"), "w").close()  # presence check only; fake wine ignores it
        dxvk = os.path.join(self.root, "tools", "dxvk_32")
        os.makedirs(dxvk)
        for dll in ("d3d9.dll", "dxgi.dll"):
            with open(os.path.join(dxvk, dll), "w") as f:
                f.write(dll)
        wine_dir = os.path.join(self.root, "tools", "runners", "wine-11.22-staging-amd64", "bin")
        os.makedirs(wine_dir)
        wine = os.path.join(wine_dir, "wine")
        with open(wine, "w") as f:
            f.write(FAKE_WINE)
        os.chmod(wine, 0o755)

    def run(self, *args):
        env = {k: v for k, v in os.environ.items() if not k.startswith(("L2_", "WINE", "DXVK_"))}
        env["L2_VKBASALT"] = "0"
        res = subprocess.run([os.path.join(self.root, "scripts", "l2_ctl.sh"), "run", PROFILE, *args],
                             capture_output=True, text=True, timeout=120, env=env, cwd=self.root)
        return res

    def wine_env(self):
        path = os.path.join(self.root, "wine_env.txt")
        if not os.path.exists(path):
            return {}
        with open(path) as f:
            return dict(line.rstrip("\n").split("=", 1) for line in f if "=" in line)

    def read(self, name):
        p = os.path.join(self.sys, name)
        return open(p, encoding="latin-1").read() if os.path.exists(p) else None

    def cleanup(self):
        shutil.rmtree(self.root, ignore_errors=True)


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

    def test_wined3d_uses_wine_dlls_and_daily_option_ini(self):
        res = self.ok("--wined3d")
        self.assertIn("WineD3D", res.stdout)
        self.assertTrue(self.t.wine_env()["WINEDLLOVERRIDES"].startswith("d3d9=b;dxgi=b"))
        self.assertIsNone(self.t.read(".l2_option_mode"))

    def test_unknown_mode_fails(self):
        res = self.t.run("--mode", "turbo")
        self.assertEqual(res.returncode, 1)
        self.assertIn("Modo de arranque no válido", res.stdout + res.stderr)

    def test_switch_refused_while_this_client_runs(self):
        exe = os.path.join(self.t.sys, "L2.exe")
        holder = subprocess.Popen(["bash", "-c", "sleep 60; :", exe])  # cmdline carries this client's L2.exe path
        self.addCleanup(holder.kill)
        time.sleep(0.2)
        res = self.t.run("--asedio")
        self.assertEqual(res.returncode, 1, res.stdout + res.stderr)
        self.assertIn("ciérrala antes", res.stdout + res.stderr)
        self.assertIsNone(self.t.read(".l2_option_mode"), "nothing switched")

    def test_other_clients_do_not_block_a_switch(self):
        other = os.path.join(tempfile.gettempdir(), "elsewhere", "clients", PROFILE, "system", "L2.exe")
        holder = subprocess.Popen(["bash", "-c", "sleep 60; :", other])
        self.addCleanup(holder.kill)
        time.sleep(0.2)
        self.ok("--asedio")


if __name__ == "__main__":
    unittest.main()
