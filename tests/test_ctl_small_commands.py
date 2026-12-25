#!/usr/bin/env python3
"""Small l2_ctl.sh commands run in a throwaway tree (tests/launcher_tree.py), from the 2026-12-23 review."""
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from launcher_tree import LauncherTree, _write_exe  # noqa: E402


class Base(unittest.TestCase):
    def setUp(self):
        self.t = LauncherTree()
        self.addCleanup(self.t.cleanup)


class TestPrewarm(Base):
    def test_dot_ids_are_refused(self):
        # "." and ".." passed the id regex: `prewarm ..` read every asset under the project's parent
        for bad in (".", ".."):
            r = self.t.script("l2_ctl.sh", "prewarm", bad, timeout=30)
            self.assertEqual(r.returncode, 1, (bad, r.stdout, r.stderr))
            self.assertIn("inválido", r.stdout + r.stderr)


class TestList(Base):
    def test_lists_every_profile_with_its_state(self):
        r = self.t.script("l2_ctl.sh", "list", timeout=30)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        rows = {ln.split()[0]: ln for ln in r.stdout.splitlines() if ln.startswith("l2suda-")}
        self.assertIn("OK", rows[self.t.profile])
        self.assertIn("Listo", rows[self.t.profile])
        # the tree only has the daily client and prefix
        self.assertIn("Falta", rows["l2suda-optimizado-plus"])
        self.assertIn("No inic.", rows["l2suda-optimizado-plus"])

    def test_an_invalid_servers_json_is_reported(self):
        # list read servers.json with json.load: a typo'd key was listed as if it were fine
        path = os.path.join(self.t.root, "config", "servers.json")
        with open(path, encoding="utf-8") as f:
            cfg = json.load(f)
        cfg["servers"][self.t.profile]["vkbsalt"] = True
        with open(path, "w", encoding="utf-8") as f:
            json.dump(cfg, f)
        r = self.t.script("l2_ctl.sh", "list", timeout=30)
        self.assertNotEqual(r.returncode, 0, r.stdout)
        self.assertIn("vkbsalt", r.stdout + r.stderr)


class TestOneReader(unittest.TestCase):
    def test_l2_ctl_reads_servers_json_only_through_l2config(self):
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "scripts", "l2_ctl.sh"),
                  encoding="utf-8") as f:
            self.assertNotIn("json.load", f.read())


class TestDoctorVulkan(Base):
    def vulkan_line(self, version_line):
        _write_exe(os.path.join(self.t.root, "tools", "bin", "vulkaninfo"),
                   f"#!/bin/sh\nprintf '%s\\n' '{version_line}'\n")
        r = self.t.script("l2_ctl.sh", "doctor", timeout=120)
        lines = [ln for ln in (r.stdout + r.stderr).splitlines() if "Soporte Vulkan" in ln]
        self.assertEqual(len(lines), 1, r.stdout)
        return lines[0]

    def test_reports_the_real_version(self):
        self.assertRegex(self.vulkan_line("Vulkan Instance Version: 1.4.309"), r"Disponible \(Vulkan 1\.4\.309\)")

    def test_old_version_is_an_error(self):
        line = self.vulkan_line("Vulkan Instance Version: 1.2.198")
        self.assertIn("exige 1.3", line)
        self.assertNotIn("Disponible", line)

    def test_unknown_version_is_not_invented(self):
        line = self.vulkan_line("nothing useful")
        self.assertNotRegex(line, r"Vulkan 1\.[3-9]")
        self.assertIn("no informa", line)


if __name__ == "__main__":
    unittest.main()
