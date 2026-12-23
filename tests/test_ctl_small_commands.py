#!/usr/bin/env python3
"""Small l2_ctl.sh commands run in a throwaway tree (tests/launcher_tree.py), from the 2026-12-23 review."""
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
