#!/usr/bin/env python3
"""scripts/render_template.py: config templates carry @L2_ROOT@, rendered to the project's real path on deploy."""
import glob
import os
import stat
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import render_template  # noqa: E402

SCRIPT = os.path.join(ROOT, "scripts", "render_template.py")
OLD_ROOT = "/mnt/disk4u/" + "L2"  # the author's checkout, once hard-coded in templates


class TestRender(unittest.TestCase):
    def test_replaces_every_placeholder(self):
        self.assertEqual(render_template.render("a=@L2_ROOT@/x\nb=@L2_ROOT@/y\n", "/opt/l2"), "a=/opt/l2/x\nb=/opt/l2/y\n")

    def test_root_must_be_absolute_and_plain(self):
        for bad in ("rel/path", "/opt/l2/", "/opt/l2\nx", "/opt/@L2_ROOT@"):
            with self.subTest(root=bad), self.assertRaises(ValueError):
                render_template.render("@L2_ROOT@", bad)

    def test_unknown_placeholder_is_an_error(self):
        with self.assertRaises(ValueError):
            render_template.render("x=@L2_TOOLS@\n", "/opt/l2")

    def test_shipped_templates_use_the_placeholder(self):
        names = glob.glob(os.path.join(ROOT, "config", "*.template")) + glob.glob(os.path.join(ROOT, "config", "*.desktop"))
        self.assertTrue(names)
        for path in names:
            with open(path, encoding="utf-8") as f:
                text = f.read()
            with self.subTest(template=os.path.basename(path)):
                self.assertNotIn(OLD_ROOT, text)
                render_template.render(text, "/opt/l2")  # no unknown placeholders

    def test_no_renderer_left_inline(self):
        for rel in ("scripts/apply_tuning.sh", "scripts/setup_vkbasalt.sh", "quick_setup.sh", "scripts/visual_guard.py"):
            with open(os.path.join(ROOT, rel), encoding="utf-8") as f:
                self.assertNotIn(OLD_ROOT, f.read(), rel)


class TestCli(unittest.TestCase):
    def test_writes_atomically_with_mode(self):
        with tempfile.TemporaryDirectory() as d:
            src, dst = os.path.join(d, "t.template"), os.path.join(d, "out", "t.desktop")
            with open(src, "w") as f:
                f.write("Exec=@L2_ROOT@/scripts/l2_ctl.sh\n")
            res = subprocess.run([sys.executable, SCRIPT, src, dst, "--root", "/opt/l2", "--mode", "755"],
                                 capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, res.stderr)
            with open(dst) as f:
                self.assertEqual(f.read(), "Exec=/opt/l2/scripts/l2_ctl.sh\n")
            self.assertEqual(stat.S_IMODE(os.stat(dst).st_mode), 0o755)
            self.assertEqual(os.listdir(os.path.dirname(dst)), ["t.desktop"], "no temp file left")

    def test_default_root_is_the_project(self):
        with tempfile.TemporaryDirectory() as d:
            src, dst = os.path.join(d, "t"), os.path.join(d, "o")
            with open(src, "w") as f:
                f.write("@L2_ROOT@")
            subprocess.run([sys.executable, SCRIPT, src, dst], check=True)
            with open(dst) as f:
                self.assertEqual(f.read(), ROOT)

    def test_bad_template_leaves_destination_untouched(self):
        with tempfile.TemporaryDirectory() as d:
            src, dst = os.path.join(d, "t"), os.path.join(d, "o")
            with open(src, "w") as f:
                f.write("@L2_NOPE@")
            with open(dst, "w") as f:
                f.write("old")
            res = subprocess.run([sys.executable, SCRIPT, src, dst], capture_output=True, text=True)
            self.assertEqual(res.returncode, 1)
            with open(dst) as f:
                self.assertEqual(f.read(), "old")


if __name__ == "__main__":
    unittest.main()
