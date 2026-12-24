#!/usr/bin/env python3
"""scripts/lsfg_conf.py: the lsfg-vk v2 conf.toml the launcher writes for --lsfg (was inline Python in l2_ctl.sh)."""
import os
import subprocess
import sys
import tempfile
import tomllib
import unittest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import lsfg_conf  # noqa: E402

SCRIPT = os.path.join(ROOT, "scripts", "lsfg_conf.py")


class TestConf(unittest.TestCase):
    def test_v2_profile(self):
        text = lsfg_conf.render(process="L2.exe", multiplier="3", flow_scale="0.85", performance="1", fp16="0",
                                pacing="vsync")
        conf = tomllib.loads(text)
        self.assertEqual(conf["version"], 2)
        self.assertIs(conf["global"]["allow_fp16"], False)
        p = conf["profile"][0]
        self.assertEqual((p["name"], p["active_in"], p["multiplier"], p["flow_scale"], p["performance_mode"],
                          p["pacing_mode"]), ("L2", ["L2.exe"], 3, 0.85, True, "vsync"))

    def test_process_name_is_quoted(self):
        conf = tomllib.loads(lsfg_conf.render('a"b\\c.exe', "2", "1", "0", "1", "none"))
        self.assertEqual(conf["profile"][0]["active_in"], ['a"b\\c.exe'])

    def test_rejects_bad_values(self):
        for kw in ({"multiplier": "5"}, {"multiplier": "x"}, {"flow_scale": "2"}, {"flow_scale": "nan"},
                   {"pacing": "fast"}, {"performance": "maybe"}):
            args = {"process": "L2.exe", "multiplier": "2", "flow_scale": "0.85", "performance": "1", "fp16": "1",
                    "pacing": "vsync", **kw}
            with self.subTest(**kw), self.assertRaises(ValueError):
                lsfg_conf.render(**args)

    def test_cli_writes_atomically(self):
        with tempfile.TemporaryDirectory() as d:
            out = os.path.join(d, "conf.toml")
            res = subprocess.run([sys.executable, SCRIPT, out, "L2.exe", "2", "0.85", "1", "1", "vsync"],
                                 capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertEqual(os.listdir(d), ["conf.toml"])
            with open(out, "rb") as f:
                self.assertEqual(tomllib.load(f)["profile"][0]["multiplier"], 2)
            self.assertEqual(subprocess.run([sys.executable, SCRIPT, out, "L2.exe", "9", "0.85", "1", "1", "vsync"],
                                            capture_output=True).returncode, 1)


if __name__ == "__main__":
    unittest.main()
