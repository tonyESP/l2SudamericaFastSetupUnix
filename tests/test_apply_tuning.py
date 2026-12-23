#!/usr/bin/env python3
"""
apply_tuning.sh (run by `l2_ctl.sh setup` and quick_setup.sh) on a throwaway tree.

Found in the review of 2026-12-23: it ignored the Option.ini slot, so after an --asedio session it wrote the daily
quality locks (or, with --force, the daily template) into the siege file; and every --force overwrote the single
backup, so a second run lost the user's settings for good.
"""
import glob
import os
import sys
import time
import unittest

sys.path.insert(0, os.path.dirname(__file__))
from launcher_tree import LauncherTree, stop_process  # noqa: E402


class TestApplyTuningOptionIni(unittest.TestCase):
    def setUp(self):
        self.t = LauncherTree()
        self.addCleanup(self.t.cleanup)

    def apply(self, *args):
        return self.t.script("apply_tuning.sh", self.t.profile, *args)

    def after_asedio_session(self):
        self.t.write("Option.diario.ini", "[Video]\nGamma=0.7\nUserDaily=1\n")
        self.t.write("Option.ini", "[Video]\nSkipAnim=1\nUserSiege=1\n")
        self.t.write(".l2_option_mode", "asedio\n")

    def test_brings_back_the_daily_file_and_leaves_siege_alone(self):
        self.after_asedio_session()
        res = self.apply()
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertIn("UserDaily=1", self.t.read("Option.ini"))
        self.assertIn("RenderActorLimited=6", self.t.read("Option.ini"), "daily overrides applied to the daily file")
        self.assertEqual(self.t.read("Option.asedio.ini"), "[Video]\nSkipAnim=1\nUserSiege=1\n")
        self.assertEqual(self.t.read(".l2_option_mode"), "diario\n")

    def test_keeps_user_settings_without_force(self):
        self.t.write("Option.ini", "[Video]\nGamma=0.7\nUserDaily=1\n")
        res = self.apply()
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertIn("UserDaily=1", self.t.read("Option.ini"))
        self.assertIn("PostProc=0", self.t.read("Option.ini"), "crash-guards always")

    def test_force_keeps_one_dated_backup_per_run(self):
        self.t.write("Option.ini", "[Video]\nUserDaily=1\n")
        self.assertEqual(self.apply("--force").returncode, 0)
        time.sleep(1.1)
        self.assertEqual(self.apply("--force").returncode, 0)
        backups = sorted(glob.glob(self.t.path("Option.ini.bak-*")))
        self.assertEqual(len(backups), 2, backups)
        with open(backups[0], encoding="latin-1") as f:
            self.assertIn("UserDaily=1", f.read(), "the user's own file survives a second --force")
        self.assertNotIn("UserDaily", self.t.read("Option.ini"))

    def test_missing_option_ini_is_seeded_from_the_profile_template(self):
        os.remove(self.t.path("Option.ini"))
        res = self.apply()
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertIn("StartupFullScreen=False", self.t.read("Option.ini"))

    def test_refuses_while_the_client_runs(self):
        self.t.write("Option.ini", "[Video]\nUserDaily=1\n")
        game = self.t.hold_game()
        self.addCleanup(stop_process, game)
        time.sleep(0.2)
        res = self.apply("--force")
        self.assertEqual(res.returncode, 1, res.stdout + res.stderr)
        self.assertIn("ciérralo", res.stdout + res.stderr)
        self.assertEqual(self.t.read("Option.ini"), "[Video]\nUserDaily=1\n")


if __name__ == "__main__":
    unittest.main()
