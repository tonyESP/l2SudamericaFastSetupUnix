#!/usr/bin/env python3
"""scripts/l2config.py: the one reader of config/servers.json (schema, defaults, profile + mode resolution)."""
import copy
import json
import os
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import l2config  # noqa: E402

SERVERS_JSON = os.path.join(ROOT, "config", "servers.json")


def real():
    with open(SERVERS_JSON, encoding="utf-8") as f:
        return json.load(f)


class TestSchema(unittest.TestCase):
    def check(self, data):
        l2config.validate(data, os.path.join(ROOT, "config"))

    def assertRejects(self, data, fragment):
        with self.assertRaises(l2config.ConfigError) as cm:
            self.check(data)
        self.assertIn(fragment, str(cm.exception))

    def test_repo_config_is_valid(self):
        self.check(real())

    def test_unknown_profile_key_is_a_typo(self):
        d = real()
        d["servers"]["l2suda-optimizado"]["vkbsalt"] = True
        self.assertRejects(d, "vkbsalt")

    def test_unknown_mode_key(self):
        d = real()
        d["modes"]["asedio"]["runner"] = "x"
        self.assertRejects(d, "runner")

    def test_unknown_top_level_key(self):
        d = real()
        d["server"] = {}
        self.assertRejects(d, "server")

    def test_wrong_types(self):
        for path, value, fragment in ((("servers", "l2suda-optimizado", "dxvk"), "true", "dxvk"),
                                      (("servers", "l2suda-optimizado", "auth_proxy"), {"host": "h", "port": "2106"},
                                       "port"),
                                      (("servers", "l2suda-optimizado", "winetricks"), "corefonts", "winetricks"),
                                      (("modes", "wined3d", "option_overrides"), {"Video": {"A": ["1"]}}, "Video"),
                                      (("modes", "asedio", "vkbasalt"), 0, "vkbasalt")):
            with self.subTest(path=path):
                d = real()
                node = d
                for k in path[:-1]:
                    node = node[k]
                node[path[-1]] = value
                self.assertRejects(d, fragment)

    def test_id_must_match_key(self):
        d = real()
        d["servers"]["l2suda-optimizado"]["id"] = "otro"
        self.assertRejects(d, "id")

    def test_templates_must_exist_and_be_bare_names(self):
        for key, value in (("option_template", "nope.template"), ("dxvk_template", "../dxvk.conf.template")):
            with self.subTest(key=key):
                d = real()
                d["servers"]["l2suda-optimizado"][key] = value
                self.assertRejects(d, key)
        d = real()
        d["modes"]["asedio"]["dxvk_template"] = "missing.conf.template"
        self.assertRejects(d, "dxvk_template")

    def test_paths_stay_in_their_folders(self):
        d = real()
        d["servers"]["l2suda-optimizado"]["client_dir"] = "/tmp/x"
        self.assertRejects(d, "client_dir")


class TestResolve(unittest.TestCase):
    def setUp(self):
        self.d = real()

    def test_defaults_fill_missing_keys(self):
        d = copy.deepcopy(self.d)
        srv = d["servers"]["l2suda-optimizado"]
        for k in ("executable", "runner", "mangohud", "auth_proxy", "dxvk_template"):
            srv.pop(k, None)
        cfg = l2config.resolve(d, "l2suda-optimizado")
        self.assertEqual(cfg["executable"], "system/l2.exe")
        self.assertEqual(cfg["runner"], d["default_runner"])
        self.assertIs(cfg["mangohud"], False)
        self.assertEqual(cfg["auth_proxy"], {"host": "", "port": 2106})
        self.assertEqual(cfg["dxvk_template"], "dxvk.conf.template")

    def test_mode_overlays_profile(self):
        cfg = l2config.resolve(self.d, "l2suda-optimizado", "asedio")
        self.assertIs(cfg["vkbasalt"], False)
        self.assertEqual(cfg["option_template"], "Option.siege.ini.template")
        self.assertEqual(cfg["dxvk_template"], "dxvk.siege.conf.template")
        self.assertEqual(cfg["option_slot"], "asedio")
        self.assertEqual(cfg["mode_dxvk_template"], "dxvk.siege.conf.template")
        self.assertIs(cfg["dxvk"], True)  # not in the mode: the profile's
        self.assertEqual(cfg["option_overrides"], {}, "a mode's overrides replace the profile's, not merge")

    def test_mode_without_option_template_shares_the_daily_slot(self):
        cfg = l2config.resolve(self.d, "l2suda-optimizado", "wined3d")
        self.assertEqual(cfg["option_slot"], "diario")
        self.assertEqual(cfg["mode_dxvk_template"], "")
        self.assertEqual(cfg["option_overrides"]["Video"]["RenderActorLimited"], "4")

    def test_no_mode(self):
        cfg = l2config.resolve(self.d, "l2suda-optimizado")
        self.assertEqual(cfg["option_slot"], "diario")
        self.assertEqual(cfg["mode_dxvk_template"], "")
        self.assertEqual(cfg["option_overrides"], self.d["servers"]["l2suda-optimizado"]["option_overrides"])

    def test_resolve_does_not_alias_the_input(self):
        cfg = l2config.resolve(self.d, "l2suda-optimizado", "wined3d")
        cfg["option_overrides"]["Video"]["RenderActorLimited"] = "1"
        cfg["auth_proxy"]["port"] = 1
        self.assertEqual(self.d["modes"]["wined3d"]["option_overrides"]["Video"]["RenderActorLimited"], "4")
        self.assertEqual(self.d["servers"]["l2suda-optimizado"]["auth_proxy"]["port"], 2106)

    def test_unknown_profile_and_mode(self):
        with self.assertRaises(l2config.UnknownProfile):
            l2config.resolve(self.d, "nope")
        with self.assertRaises(l2config.UnknownMode) as cm:
            l2config.resolve(self.d, "l2suda-optimizado", "nope")
        self.assertIn("asedio", str(cm.exception))  # lists the available modes


class TestCli(unittest.TestCase):
    def cli(self, *args, servers=SERVERS_JSON):
        return subprocess.run([sys.executable, os.path.join(ROOT, "scripts", "l2config.py"), "--servers-json",
                               servers, *args], capture_output=True, text=True)

    @staticmethod
    def write_config(tmp, data):
        """servers.json in tmp/config, next to links to the repo's templates (validate checks they exist)."""
        os.mkdir(os.path.join(tmp, "config"))
        for name in os.listdir(os.path.join(ROOT, "config")):
            if name.endswith(".template"):
                os.symlink(os.path.join(ROOT, "config", name), os.path.join(tmp, "config", name))
        path = os.path.join(tmp, "config", "servers.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f)
        return path

    def test_validate_ok(self):
        res = self.cli("validate")
        self.assertEqual(res.returncode, 0, res.stderr)

    def test_validate_reports_every_error(self):
        d = real()
        d["servers"]["l2suda-optimizado"]["vkbsalt"] = True
        d["modes"]["asedio"]["runner"] = "x"
        with tempfile.TemporaryDirectory() as tmp:
            res = self.cli("validate", servers=self.write_config(tmp, d))
        self.assertEqual(res.returncode, 1)
        self.assertIn("vkbsalt", res.stderr)
        self.assertIn("runner", res.stderr)

    def test_get(self):
        self.assertEqual(self.cli("get", "l2suda-optimizado", "dxvk_template").stdout, "dxvk.conf.template\n")
        self.assertEqual(self.cli("get", "l2suda-optimizado", "runner", "--mode", "asedio").stdout,
                         real()["servers"]["l2suda-optimizado"]["runner"] + "\n")
        self.assertEqual(self.cli("get", "l2suda-optimizado", "winetricks").stdout.split(),
                         real()["servers"]["l2suda-optimizado"]["winetricks"])

    def test_rows(self):
        # one line per profile, resolved (defaults + default_runner), fields joined by US (\x1f) so empty ones survive
        d = real()
        del d["servers"]["l2suda-optimizado"]["runner"]
        del d["servers"]["l2suda-optimizado"]["chronicle"]  # optional schema keys come out empty
        with tempfile.TemporaryDirectory() as tmp:
            res = self.cli("rows", "chronicle", "runner", "rates.exp", "dxvk", servers=self.write_config(tmp, d))
        self.assertEqual(res.returncode, 0, res.stderr)
        lines = res.stdout.splitlines()
        self.assertEqual([ln.split("\x1f")[0] for ln in lines], list(d["servers"]))
        self.assertEqual(lines[0].split("\x1f"), ["l2suda-optimizado", "", d["default_runner"],
                                                   d["servers"]["l2suda-optimizado"]["rates"]["exp"], "1"])

    def test_rows_unknown_field(self):
        res = self.cli("rows", "runner", "nope")
        self.assertEqual(res.returncode, 4)
        self.assertIn("nope", res.stderr)
        self.assertEqual(res.stdout, "")

    def test_errors_exit_codes(self):
        self.assertEqual(self.cli("get", "nope", "runner").returncode, 2)
        self.assertEqual(self.cli("get", "l2suda-optimizado", "runner", "--mode", "nope").returncode, 3)
        self.assertEqual(self.cli("check", "l2suda-optimizado").returncode, 0)
        self.assertEqual(self.cli("check", "nope").returncode, 2)


if __name__ == "__main__":
    unittest.main()
