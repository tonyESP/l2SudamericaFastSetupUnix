#!/usr/bin/env python3
"""
Tests for scripts/run_modes.py: launch modes (--asedio, --wined3d) on top of one client.

A mode is declared in config/servers.json "modes" and overlays the profile's settings. A mode with its own
option_template keeps its own Option.ini: switching moves the active file aside (Option.<mode>.ini) and brings
the other one back, so in-game changes made in one mode never leak into the other.
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import run_modes  # noqa: E402

SERVERS = os.path.join(ROOT, "config", "servers.json")
SCRIPT = os.path.join(ROOT, "scripts", "run_modes.py")


def load():
    with open(SERVERS, encoding="utf-8") as f:
        return json.load(f)


class TestDeclaration(unittest.TestCase):
    def test_two_clients_and_two_modes(self):
        data = load()
        self.assertEqual(sorted(data["servers"]), ["l2suda-optimizado", "l2suda-optimizado-plus"])
        self.assertEqual(sorted(data["modes"]), ["asedio", "wined3d"])

    def test_asedio_mode_is_the_old_siege_profile(self):
        m = load()["modes"]["asedio"]
        self.assertEqual(m["option_template"], "Option.siege.ini.template")
        self.assertEqual(m["dxvk_template"], "dxvk.siege.conf.template")
        self.assertIs(m["vkbasalt"], False)
        self.assertEqual(m["option_overrides"], {}, "siege keeps its own Option.ini: no daily overrides")
        for name in (m["option_template"], m["dxvk_template"]):
            self.assertTrue(os.path.isfile(os.path.join(ROOT, "config", name)), name)

    def test_wined3d_mode_turns_off_vulkan_layers(self):
        m = load()["modes"]["wined3d"]
        self.assertIs(m["dxvk"], False)
        self.assertIs(m["vkbasalt"], False)
        self.assertNotIn("option_template", m, "wined3d shares the daily Option.ini")

    def test_wined3d_mode_lightens_the_heaviest_overrides(self):
        data = load()
        daily = data["servers"]["l2suda-optimizado"]["option_overrides"]
        w = data["modes"]["wined3d"]["option_overrides"]
        self.assertLess(int(w["Video"]["RenderActorLimited"]), int(daily["Video"]["RenderActorLimited"]))
        self.assertLess(int(w["Video"]["WeatherEffect"]), int(daily["Video"]["WeatherEffect"]))
        self.assertLess(int(w["L2WaterEffect"]["EffectType"]), int(daily["L2WaterEffect"]["EffectType"]))
        self.assertEqual(w["ClippingRange"], daily["ClippingRange"], "same view distance")
        self.assertEqual(w["Video"]["IsKeepMinFrameRate"], "False", "not the engine's global low-quality mode")

    def test_mode_keys_are_known(self):
        allowed = set(run_modes.MODE_KEYS)
        for name, m in load()["modes"].items():
            self.assertLessEqual(set(m), allowed, name)


class TestResolve(unittest.TestCase):
    def test_overlay(self):
        srv = {"dxvk": True, "vkbasalt": True, "option_overrides": {"Video": {"A": "1"}}}
        modes = {"asedio": {"vkbasalt": False, "option_overrides": {}, "description": "x"}}
        out = run_modes.resolve(srv, modes, "asedio")
        self.assertEqual(out["vkbasalt"], False)
        self.assertEqual(out["dxvk"], True)
        self.assertEqual(out["option_overrides"], {})
        self.assertEqual(srv["vkbasalt"], True, "input not mutated")

    def test_no_mode_is_identity(self):
        srv = {"dxvk": True}
        self.assertEqual(run_modes.resolve(srv, {}, ""), srv)

    def test_unknown_mode(self):
        with self.assertRaises(KeyError):
            run_modes.resolve({}, {"asedio": {}}, "turbo")

    def test_option_slot(self):
        modes = load()["modes"]
        self.assertEqual(run_modes.option_slot(modes, ""), "diario")
        self.assertEqual(run_modes.option_slot(modes, "wined3d"), "diario")
        self.assertEqual(run_modes.option_slot(modes, "asedio"), "asedio")


class TestOptionSwap(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.sys = self.tmp.name
        self.tpl = os.path.join(self.sys, "siege.tpl")
        with open(self.tpl, "w") as f:
            f.write("[Video]\nsiege=1\n")

    def tearDown(self):
        self.tmp.cleanup()

    def put(self, name, text):
        with open(os.path.join(self.sys, name), "w") as f:
            f.write(text)

    def get(self, name):
        p = os.path.join(self.sys, name)
        return open(p).read() if os.path.exists(p) else None

    def swap(self, slot, template=None):
        return run_modes.select_option_ini(self.sys, slot, template)

    def test_first_switch_saves_daily_and_seeds_from_template(self):
        self.put("Option.ini", "daily\n")
        self.assertEqual(self.swap("asedio", self.tpl), "switched")
        self.assertEqual(self.get("Option.ini"), "[Video]\nsiege=1\n")
        self.assertEqual(self.get("Option.diario.ini"), "daily\n")
        self.assertEqual(self.get(run_modes.MARKER), "asedio\n")

    def test_round_trip_keeps_each_mode_changes(self):
        self.put("Option.ini", "daily\n")
        self.swap("asedio", self.tpl)
        self.put("Option.ini", "siege tweaked\n")
        self.assertEqual(self.swap("diario"), "switched")
        self.assertEqual(self.get("Option.ini"), "daily\n")
        self.swap("asedio", self.tpl)
        self.assertEqual(self.get("Option.ini"), "siege tweaked\n")

    def test_same_mode_is_a_no_op(self):
        self.put("Option.ini", "daily\n")
        self.assertEqual(self.swap("diario"), "unchanged")
        self.assertEqual(self.get("Option.ini"), "daily\n")
        self.assertIsNone(self.get(run_modes.MARKER))

    def test_recovers_from_interrupted_switch(self):
        # crash after moving the active file aside but before bringing the other one in
        self.put("Option.diario.ini", "daily\n")
        self.assertEqual(self.swap("diario"), "recovered")
        self.assertEqual(self.get("Option.ini"), "daily\n")
        self.assertIsNone(self.get("Option.diario.ini"))

    def test_missing_slot_without_template_keeps_current(self):
        self.put("Option.ini", "siege\n")
        self.put(run_modes.MARKER, "asedio\n")
        self.assertEqual(self.swap("diario"), "switched")
        self.assertEqual(self.get("Option.ini"), "siege\n", "no daily file and no template: copy, never lose data")
        self.assertEqual(self.get("Option.asedio.ini"), "siege\n")

    def test_crash_at_any_step_never_loses_a_mode(self):
        # Kill the switch after each filesystem step, then launch again (same mode or the other one first):
        # both modes must still hold their own settings.
        real_replace, real_copy = os.replace, run_modes.shutil.copy2
        for template in (None, self.tpl):
            for crash_at in range(1, 6):
                for retry_first in ("asedio", "diario"):
                    with self.subTest(template=bool(template), crash_at=crash_at, retry_first=retry_first):
                        for name in os.listdir(self.sys):
                            if name != "siege.tpl":
                                os.remove(os.path.join(self.sys, name))
                        self.put("Option.ini", "D\n")
                        self.put("Option.asedio.ini", "S\n")
                        steps = [0]

                        def step(real):
                            def wrapped(*a, **k):
                                steps[0] += 1
                                if steps[0] == crash_at:
                                    raise KeyboardInterrupt
                                return real(*a, **k)
                            return wrapped

                        with mock.patch("os.replace", step(real_replace)), \
                                mock.patch.object(run_modes.shutil, "copy2", step(real_copy)):
                            try:
                                self.swap("asedio", template)
                            except KeyboardInterrupt:
                                pass
                        other = "diario" if retry_first == "asedio" else "asedio"
                        want = {"asedio": "S\n", "diario": "D\n"}
                        for slot in (retry_first, other, retry_first):
                            self.swap(slot, template if slot == "asedio" else None)
                            self.assertEqual(self.get("Option.ini"), want[slot], slot)

    def test_unreadable_marker_falls_back_to_daily(self):
        self.put("Option.ini", "daily\n")
        with open(os.path.join(self.sys, run_modes.MARKER), "wb") as f:
            f.write(b"\xff\xfe\n")
        self.assertEqual(self.swap("diario"), "unchanged")
        self.assertEqual(self.get("Option.ini"), "daily\n")

    def test_missing_option_ini_is_seeded_from_template(self):
        self.assertEqual(self.swap("asedio", self.tpl), "switched")
        self.assertEqual(self.get("Option.ini"), "[Video]\nsiege=1\n")

    def test_rejects_bad_slot_names(self):
        for bad in ("../x", "a b", ""):
            with self.assertRaises(ValueError):
                self.swap(bad)


class TestCli(unittest.TestCase):
    def run_cli(self, *args):
        return subprocess.run([sys.executable, SCRIPT, *args], capture_output=True, text=True)

    def test_config_prints_launcher_fields(self):
        res = self.run_cli("config", SERVERS, "l2suda-optimizado", "asedio")
        self.assertEqual(res.returncode, 0, res.stderr)
        lines = res.stdout.splitlines()
        self.assertEqual(len(lines), len(run_modes.CONFIG_FIELDS))
        f = dict(zip(run_modes.CONFIG_FIELDS, lines))
        self.assertEqual(f["vkbasalt"], "0")
        self.assertEqual(f["dxvk"], "1")
        self.assertEqual(f["option_slot"], "asedio")
        self.assertEqual(f["dxvk_template"], "dxvk.siege.conf.template")

    def test_config_daily(self):
        res = self.run_cli("config", SERVERS, "l2suda-optimizado", "")
        f = dict(zip(run_modes.CONFIG_FIELDS, res.stdout.splitlines()))
        self.assertEqual((f["vkbasalt"], f["option_slot"], f["dxvk_template"]), ("1", "diario", ""))
        self.assertEqual(f["option_template"], "Option.optimized.ini.template", "a missing Option.ini is seeded")

    def test_get_one_field_by_name(self):
        res = self.run_cli("get", SERVERS, "l2suda-optimizado", "asedio", "option_template")
        self.assertEqual(res.stdout.strip(), "Option.siege.ini.template", res.stderr)
        self.assertNotEqual(self.run_cli("get", SERVERS, "l2suda-optimizado", "", "nope").returncode, 0)

    def test_profiles(self):
        self.assertEqual(self.run_cli("profiles", SERVERS).stdout.split(), sorted(load()["servers"]))

    def test_active_slot(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(self.run_cli("active", d).stdout.strip(), "diario")
            with open(os.path.join(d, run_modes.MARKER), "w") as f:
                f.write("asedio\n")
            self.assertEqual(self.run_cli("active", d).stdout.strip(), "asedio")

    def test_config_errors(self):
        self.assertEqual(self.run_cli("config", SERVERS, "l2suda-asedio", "").returncode, 2)
        res = self.run_cli("config", SERVERS, "l2suda-optimizado", "turbo")
        self.assertEqual(res.returncode, 3)
        self.assertIn("asedio", res.stderr)


if __name__ == "__main__":
    unittest.main()
