#!/usr/bin/env python3
"""
scripts/qol_overlay.py: the catacomb/necropolis map (QoL pack) declared per profile in config/servers.json.

Decided 2026-12-23: the map goes in the daily client too. It is one of the two deliberate exceptions to "never touch
client files" (the other is the D3DDrv.dll no-AGP patch), so it is declared, pinned by MD5, reversible (the official
file is kept as <name>.official) and protected from the official updater only for the files it declares.
"""
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import qol_overlay  # noqa: E402

SCRIPT = os.path.join(ROOT, "scripts", "qol_overlay.py")
SERVERS = os.path.join(ROOT, "config", "servers.json")


def md5(data):
    return hashlib.md5(data).hexdigest().upper()


class Tree:
    """Project root with a QoL pack, a client holding the official files and a servers.json declaring the overlay."""

    MAP = b"modded map texture"
    ZONES = b"modded zone names"
    OFFICIAL = b"official font texture"

    def __init__(self):
        self.root = tempfile.mkdtemp(prefix="l2qol_")
        self.pack = os.path.join(self.root, "downloads", "pack")
        self.client = os.path.join(self.root, "clients", "daily")
        for d in ("systextures", "system"):
            os.makedirs(os.path.join(self.pack, d))
            os.makedirs(os.path.join(self.client, d))
        self.put(self.pack, "systextures/L2Font-e.utx", self.MAP)
        self.put(self.pack, "system/zonename-e.dat", self.ZONES)
        self.put(self.client, "systextures/L2Font-e.utx", self.OFFICIAL)
        self.servers = os.path.join(self.root, "servers.json")
        self.declare()

    def declare(self, **over):
        overlay = {"source": "downloads/pack",
                   "files": {"systextures\\L2Font-e.utx": md5(self.MAP), "system\\zonename-e.dat": md5(self.ZONES)}}
        overlay.update(over)
        data = {"servers": {"daily": {"id": "daily", "client_dir": "clients/daily", "qol_overlay": overlay},
                            "plain": {"id": "plain", "client_dir": "clients/plain"}}}
        with open(self.servers, "w") as f:
            json.dump(data, f)

    @staticmethod
    def put(base, rel, data):
        with open(os.path.join(base, rel), "wb") as f:
            f.write(data)

    def get(self, rel):
        p = os.path.join(self.client, rel)
        if not os.path.exists(p):
            return None
        with open(p, "rb") as f:
            return f.read()

    def cleanup(self):
        shutil.rmtree(self.root, ignore_errors=True)


class TestApply(unittest.TestCase):
    def setUp(self):
        self.t = Tree()
        self.addCleanup(self.t.cleanup)

    def apply(self, profile="daily"):
        return qol_overlay.apply(qol_overlay.load(self.t.servers, profile), self.t.root)

    def test_installs_declared_files_and_keeps_the_official_one(self):
        report = self.apply()
        self.assertEqual(sorted(report.installed), ["system\\zonename-e.dat", "systextures\\L2Font-e.utx"])
        self.assertEqual(self.t.get("systextures/L2Font-e.utx"), Tree.MAP)
        self.assertEqual(self.t.get("system/zonename-e.dat"), Tree.ZONES)
        self.assertEqual(self.t.get("systextures/L2Font-e.utx.official"), Tree.OFFICIAL)

    def test_second_run_is_a_no_op(self):
        self.apply()
        report = self.apply()
        self.assertEqual(report.installed, [])
        self.assertEqual(sorted(report.ok), ["system\\zonename-e.dat", "systextures\\L2Font-e.utx"])

    def test_refuses_a_source_with_the_wrong_hash(self):
        Tree.put(self.t.pack, "systextures/L2Font-e.utx", b"tampered")
        report = self.apply()
        self.assertIn("systextures\\L2Font-e.utx", report.missing)
        self.assertEqual(self.t.get("systextures/L2Font-e.utx"), Tree.OFFICIAL, "client untouched")

    def test_falls_back_to_another_client_holding_the_file(self):
        shutil.rmtree(self.t.pack)
        other = os.path.join(self.t.root, "clients", "plus", "systextures")
        os.makedirs(other)
        Tree.put(other, "L2Font-e.utx", Tree.MAP)
        report = self.apply()
        self.assertIn("systextures\\L2Font-e.utx", report.installed)
        self.assertIn("system\\zonename-e.dat", report.missing)

    def test_profile_without_overlay(self):
        report = self.apply("plain")
        self.assertEqual((report.installed, report.ok, report.missing), ([], [], []))

    def test_rejects_unsafe_paths_and_bad_hashes(self):
        for files in ({"..\\l2.ini": md5(b"x")}, {"system\\L2.exe": md5(b"x")}, {"system\\a.dat": "nothex"}):
            with self.subTest(files=files):
                self.t.declare(files=files)
                with self.assertRaises(ValueError):
                    qol_overlay.load(self.t.servers, "daily")

    def test_preserved_paths_are_exactly_the_declared_files(self):
        self.assertEqual(qol_overlay.load(self.t.servers, "daily").preserved(),
                         {"systextures\\l2font-e.utx", "system\\zonename-e.dat"})


class TestCli(unittest.TestCase):
    def setUp(self):
        self.t = Tree()
        self.addCleanup(self.t.cleanup)

    def cli(self, *args):
        return subprocess.run([sys.executable, SCRIPT, *args, "--servers-json", self.t.servers,
                               "--project-root", self.t.root], capture_output=True, text=True)

    def test_check_reports_drift_then_apply_fixes_it(self):
        self.assertEqual(self.cli("check", "daily").returncode, 1)
        res = self.cli("apply", "daily")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("instalado", res.stdout)
        self.assertEqual(self.cli("check", "daily").returncode, 0)

    def test_apply_fails_when_a_file_cannot_be_installed(self):
        shutil.rmtree(self.t.pack)
        self.assertEqual(self.cli("apply", "daily").returncode, 1)


class TestDeclaration(unittest.TestCase):
    def test_both_clients_carry_the_catacomb_map(self):
        with open(SERVERS, encoding="utf-8") as f:
            servers = json.load(f)["servers"]
        for sid in ("l2suda-optimizado", "l2suda-optimizado-plus"):
            files = servers[sid]["qol_overlay"]["files"]
            self.assertEqual(files["systextures\\L2Font-e.utx"], "6E8F63F884EA2A322F848738AC2CE32E", sid)
            self.assertEqual(files["system\\zonename-e.dat"], "BB28A47D3B0B974E3073EE3E132EA322", sid)

    def test_updater_preserves_the_overlay(self):
        import l2_updater
        _, preserve, _ = l2_updater.load_update_plan(SERVERS, ROOT, "l2suda-optimizado")
        self.assertIn("systextures\\l2font-e.utx", preserve)


if __name__ == "__main__":
    unittest.main()
