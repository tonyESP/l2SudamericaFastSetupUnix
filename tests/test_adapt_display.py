#!/usr/bin/env python3
"""
scripts/adapt_display.py beyond the quick_setup path (tests/test_portability.py).

Review 2026-12-23: the siege mode's own Option.ini/dxvk.conf come from templates fixed at 1920x1008@60, so --asedio
ignored the display adaptation (a 1280x800 Deck window, a 60 FPS cap on a 144 Hz panel). The mode files now take the
display settings of the daily ones. Also: bytes that are not UTF-8 must survive, and keys match case-insensitively.
"""
import os
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
SCRIPT = os.path.join(ROOT, "scripts", "adapt_display.py")


class TestInherit(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def write(self, name, data):
        path = os.path.join(self.tmp.name, name)
        with open(path, "wb") as f:
            f.write(data)
        return path

    def read(self, path):
        with open(path, "rb") as f:
            return f.read()

    def run_cli(self, *args):
        return subprocess.run([sys.executable, SCRIPT, *args], capture_output=True, text=True)

    def test_mode_option_ini_takes_the_daily_display(self):
        daily = self.write("Option.diario.ini", b"[Video]\r\nGamePlayViewportX=1280\r\nGamePlayViewportY=800\r\n"
                                                b"StartupResolutionX=1280\r\nStartupResolutionY=800\r\nRefreshRate=90\r\n")
        siege = self.write("Option.ini", b"[Video]\r\ngameplayviewportx=1920\r\nGamePlayViewportY=1008\r\n"
                                         b"SkipAnim=1\r\n[Game]\r\nName=Ni\xf1o\r\n")
        res = self.run_cli("--option-ini", siege, "--like-option-ini", daily)
        self.assertEqual(res.returncode, 0, res.stderr)
        out = self.read(siege)
        self.assertIn(b"gameplayviewportx=1280\r\n", out, "existing key updated in place, whatever its case")
        self.assertNotIn(b"GamePlayViewportX=", out, "no duplicate key appended")
        self.assertIn(b"GamePlayViewportY=800\r\n", out)
        self.assertIn(b"RefreshRate=90\r\n", out)
        self.assertIn(b"SkipAnim=1\r\n", out)
        self.assertIn(b"Name=Ni\xf1o\r\n", out, "Latin-1 bytes survive untouched")

    def test_mode_dxvk_conf_takes_the_daily_frame_cap(self):
        daily = self.write("dxvk.conf", b"d3d9.maxFrameRate = 144\n")
        siege = self.write("dxvk.asedio.conf", b"# siege\nd3d9.maxFrameRate = 60\nd3d9.samplerAnisotropy = 0\n")
        res = self.run_cli("--dxvk-conf", siege, "--like-dxvk-conf", daily)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(self.read(siege), b"# siege\nd3d9.maxFrameRate = 144\nd3d9.samplerAnisotropy = 0\n")

    def test_source_without_the_keys_changes_nothing(self):
        daily = self.write("dxvk.conf", b"# nothing\n")
        siege = self.write("dxvk.asedio.conf", b"d3d9.maxFrameRate = 60\n")
        self.assertEqual(self.run_cli("--dxvk-conf", siege, "--like-dxvk-conf", daily).returncode, 0)
        self.assertEqual(self.read(siege), b"d3d9.maxFrameRate = 60\n")

    def test_no_temp_file_left_on_failure(self):
        siege = self.write("Option.ini", b"[Video]\n")
        os.chmod(self.tmp.name, 0o500)
        self.addCleanup(os.chmod, self.tmp.name, 0o700)
        self.run_cli("--option-ini", siege, "--width", "800", "--height", "600", "--hz", "60")
        self.assertEqual(sorted(os.listdir(self.tmp.name)), ["Option.ini"])


if __name__ == "__main__":
    unittest.main()
