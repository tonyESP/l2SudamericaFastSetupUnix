#!/usr/bin/env python3
"""scripts/dev/: verification helpers (skill l2-dev-verification)."""
import os
import subprocess
import unittest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
DEV = os.path.join(ROOT, "scripts", "dev")


class TestDevScripts(unittest.TestCase):
    def test_present_executable_strict_and_parseable(self):
        for name in ("ci_replay.sh", "get_pwsh.sh"):
            path = os.path.join(DEV, name)
            with self.subTest(script=name):
                self.assertTrue(os.access(path, os.X_OK), "not executable")
                with open(path, encoding="utf-8") as f:
                    self.assertIn("set -euo pipefail", f.read())
                self.assertEqual(subprocess.run(["bash", "-n", path]).returncode, 0)

    def test_ci_replay_is_not_tied_to_one_machine(self):
        with open(os.path.join(DEV, "ci_replay.sh"), encoding="utf-8") as f:
            src = f.read()
        self.assertNotIn("/mnt/disk4u", src)
        self.assertIn("rev-parse --show-toplevel", src)


if __name__ == "__main__":
    unittest.main()
