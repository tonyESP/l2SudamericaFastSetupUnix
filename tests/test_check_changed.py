#!/usr/bin/env python3
"""scripts/dev/check.py: the quick loop — static checks and only the tests that the changed files touch."""
import os
import subprocess
import sys
import unittest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(ROOT, "scripts", "dev"))
import check  # noqa: E402

TESTS = {
    "test_stats_core": "import l2_stats\nfrom launcher_tree import LauncherTree\n",
    "test_l2config": "import l2config\n",
    "test_lsfg": "open('docs/MODERN_STACK_GUIDE.md')\nlauncher_source()\n",
    "test_launcher_layers": "from launcher_tree import LauncherTree\n",
    "test_architecture_index": "INDEX.md\n",
    "test_render_template": "import render_template\n",
}


class TestSelection(unittest.TestCase):
    def sel(self, *changed):
        return check.select_tests(list(changed), TESTS)

    def test_a_changed_test_runs_itself(self):
        self.assertEqual(self.sel("tests/test_l2config.py"), ["test_architecture_index", "test_l2config"])

    def test_a_module_runs_the_tests_that_name_it(self):
        self.assertIn("test_stats_core", self.sel("scripts/l2_stats.py"))
        self.assertNotIn("test_l2config", self.sel("scripts/l2_stats.py"))
        self.assertNotIn("test_render_template", self.sel("scripts/l2config.py"), "whole words only")

    def test_launcher_changes_run_the_harness_tests(self):
        got = self.sel("scripts/lib/run_net.sh")
        for name in ("test_stats_core", "test_lsfg", "test_launcher_layers"):
            self.assertIn(name, got)

    def test_a_helper_runs_its_users(self):
        self.assertEqual(self.sel("tests/launcher_tree.py"),
                         ["test_architecture_index", "test_launcher_layers", "test_stats_core"])

    def test_docs_run_the_docs_guard_and_their_readers(self):
        self.assertEqual(self.sel("docs/MODERN_STACK_GUIDE.md"), ["test_architecture_index", "test_lsfg"])

    def test_nothing_changed(self):
        self.assertEqual(self.sel(), [])


class TestCli(unittest.TestCase):
    def test_list_mode_prints_a_plan(self):
        res = subprocess.run([sys.executable, os.path.join(ROOT, "scripts", "dev", "check.py"), "--list",
                              "--files", "scripts/l2_stats.py"], cwd=ROOT, capture_output=True, text=True)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("test_stats_core", res.stdout)
        self.assertIn("mypy", res.stdout)


if __name__ == "__main__":
    unittest.main()
