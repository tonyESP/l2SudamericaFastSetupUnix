#!/usr/bin/env python3
"""
Tests for scripts/ab_capture.py: automatic A/B capture loop over the vkBasalt variants.

Why: comparing modes from manual screenshots (ImprPant + clipboard) was slow and error-prone (order had to be
inferred from colour fingerprints, one shot per mode mixed idle animation into the result). The loop switches
modes itself and grabs the L2 window straight from X11 (XGetImage), several shots per mode.

Invariants locked here:
  * Only the SPARE key of each binding (XF86Launch*) is ever pressed: never the arrows, which L2 also receives.
  * Plan: select 1 -> toggle off (capture OFF) -> 1 -> 2 -> 3 ..., each switch confirmed in the layer log,
    and the loop always ends back on variant 1 (production) so the player is not left in a test mode.
  * Labels come from the chain difference against production (prod, l2ws, sin-dls...).
  * Captures go to captures/ (git-ignored, never committed).
"""

import importlib.util
import os
import sys
import tempfile
import unittest

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
SCRIPT = os.path.join(PROJECT_ROOT, "scripts", "ab_capture.py")
AB_TMPL = os.path.join(PROJECT_ROOT, "config", "vkBasalt.ab.conf.template")


def _load():
    spec = importlib.util.spec_from_file_location("ab_capture", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["ab_capture"] = mod  # dataclasses resolve the defining module through sys.modules
    spec.loader.exec_module(mod)
    return mod


class TestConfigParsing(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.m = _load()
        with open(AB_TMPL, encoding="utf-8") as f:
            cls.conf = cls.m.parse_conf(f.read())

    def test_loaded_chains_come_from_the_client_log(self):
        # 2026-12-22: l2gi was promoted while the client ran with the old A/B config; labels read from the disk
        # config swapped "prod" and "sin-l2gi" (GI measured as -0.83 ms). The layer logs what it loaded at start;
        # the last block wins (the layer re-reads the config when the swapchain is recreated).
        log = ("vkBasalt info:  effects = a:b\nvkBasalt info:  effects2 = a:c\nvkBasalt info:  effects off\n"
               "vkBasalt info:  effects = a:b:g\nvkBasalt info:  effects2 = a:b\nvkBasalt info:  effect variant 2\n")
        self.assertEqual(self.m.chains_from_log(log), {"effects": "a:b:g", "effects2": "a:b"})
        self.assertEqual(self.m.chains_from_log("nothing here\n"), {})
        conf = self.m.parse_conf("effects = a:x\neffects2 = a:y\neffects3 = z\nvariantKey1 = Up:XF86Launch5\n")
        merged, stale = self.m.with_loaded_chains(conf, log)
        self.assertEqual((merged["effects"], merged["effects2"]), ("a:b:g", "a:b"))
        self.assertNotIn("effects3", merged)  # the running client has no third variant
        self.assertEqual(merged["variantKey1"], "Up:XF86Launch5")
        self.assertTrue(stale)
        self.assertFalse(self.m.with_loaded_chains(merged, log)[1])

    def test_spare_keys_never_arrows(self):
        keys = self.m.spare_keys(self.conf)
        self.assertEqual(keys["toggle"], "XF86Launch8")
        self.assertEqual(keys["variants"], {1: "XF86Launch5", 2: "XF86Launch6", 3: "XF86Launch7"})
        for k in [keys["toggle"], *keys["variants"].values()]:
            self.assertNotIn(k, ("Up", "Down", "Left", "Right", "Home"))

    def test_missing_spare_key_is_an_error(self):
        conf = self.m.parse_conf("effects = a:b\neffects2 = a:c\nvariantKey1 = Up\nvariantKey2 = Down\ntoggleKey = Right\n")
        with self.assertRaises(ValueError):
            self.m.spare_keys(conf)

    def test_chains_and_labels(self):
        chains = self.m.variant_chains(self.conf)
        self.assertEqual(sorted(chains), [1, 2, 3])
        labels = {v: self.m.variant_label(chains[1], c) for v, c in chains.items()}
        self.assertEqual(labels, {1: "prod", 2: "mxaoab", 3: "l2dp"})

    def test_parse_conf_strips_comments_and_quotes(self):
        conf = self.m.parse_conf('# c\nlutFile = "/x/y.cube"  # tail\neffects = a:b\n')
        self.assertEqual(conf, {"lutFile": "/x/y.cube", "effects": "a:b"})


class TestPlan(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.m = _load()

    def test_plan_order_and_log_expectations(self):
        labels = {1: "prod", 2: "l2ws", 3: "sin-dls"}
        plan = self.m.build_plan(labels)
        got = [(s.action, s.variant, s.expect, s.label) for s in plan]
        self.assertEqual(got, [
            ("reset", 1, "effect variant 1", None),       # select 2 then 1: always logs, whatever the start state
            ("toggle", None, "effects off", "0_off"),
            ("select", 1, "effect variant 1", "1_prod"),
            ("select", 2, "effect variant 2", "2_l2ws"),
            ("select", 3, "effect variant 3", "3_sin-dls"),
            ("select", 1, "effect variant 1", None),      # always back to production
        ])


class _FakeLayer:
    """Key semantics of tools/patches/vkbasalt-ab-variants.patch: toggle flips on/off and logs; selecting a variant
    turns effects on and logs only if the variant or the on/off state changes. `lose` = presses that never arrive."""

    def __init__(self, active=1, on=True, lose=()):
        self.active, self.on, self.lose, self.n, self.lines = active, on, set(lose), 0, []

    def press(self, key):
        self.n += 1
        if self.n in self.lose:
            return
        if key == "T":
            self.on = not self.on
            self.lines.append("effects on" if self.on else "effects off")
        else:
            v = int(key[1:])
            if v != self.active or not self.on:
                self.lines.append(f"effect variant {v}")
            self.active, self.on = v, True


class _FakeLog:
    def __init__(self, layer):
        self.layer, self.seen = layer, 0

    def wait_for(self, needle, timeout=0.0):
        new = self.layer.lines[self.seen:]
        self.seen = len(self.layer.lines)
        return any(needle in line for line in new)


class TestPerformStep(unittest.TestCase):
    KEYS = {"toggle": "T", "variants": {1: "V1", 2: "V2", 3: "V3"}}

    @classmethod
    def setUpClass(cls):
        cls.m = _load()

    def _run_plan(self, layer):
        log = _FakeLog(layer)
        for step in self.m.build_plan({1: "prod", 2: "x", 3: "y"}):
            self.assertTrue(self.m.perform(step, layer, log, self.KEYS), step)
        return layer

    def test_any_start_state_reaches_the_same_plan(self):
        # 2026-12-22: the player had left effects OFF on variant 3; the old plan toggled them ON and aborted
        for active in (1, 2, 3):
            for on in (True, False):
                layer = self._run_plan(_FakeLayer(active, on))
                self.assertEqual((layer.active, layer.on), (1, True), (active, on))

    def test_lost_press_is_retried(self):
        for lost in range(1, 8):
            layer = self._run_plan(_FakeLayer(1, True, lose={lost}))
            self.assertEqual((layer.active, layer.on), (1, True), lost)

    def test_gives_up_when_layer_is_deaf(self):
        layer = _FakeLayer(lose=set(range(1, 100)))
        step = self.m.build_plan({1: "prod", 2: "x"})[0]
        self.assertFalse(self.m.perform(step, layer, _FakeLog(layer), self.KEYS))


class TestLogWatcher(unittest.TestCase):
    def test_only_new_lines_count(self):
        m = _load()
        with tempfile.NamedTemporaryFile("w+", suffix=".log", delete=False) as f:
            f.write("vkBasalt info:  effects off\n")
            path = f.name
        try:
            w = m.LogWatcher(path)
            self.assertFalse(w.wait_for("effects off", timeout=0.2))
            with open(path, "a", encoding="utf-8") as f:
                f.write("vkBasalt info:  effects off\n")
            self.assertTrue(w.wait_for("effects off", timeout=0.5))
            # consumed: the same line does not match twice
            self.assertFalse(w.wait_for("effects off", timeout=0.2))
        finally:
            os.unlink(path)


class TestHygiene(unittest.TestCase):
    def test_captures_dir_is_git_ignored(self):
        with open(os.path.join(PROJECT_ROOT, ".gitignore"), encoding="utf-8") as f:
            self.assertIn("captures/", f.read().split())

    def test_default_output_under_captures(self):
        m = _load()
        self.assertTrue(m.DEFAULT_OUT.endswith(os.path.join("captures", "ab")))


class TestProfileDetection(unittest.TestCase):
    """Why (2026-12-23): the A/B tools defaulted to the -plus profile log while l2suda-optimizado was running, so
    every switch timed out ("variant 1 not in the log") and ab_cost aborted twice. The profile now comes from the
    running client's path (clients/<id>/system/L2.exe); --profile still wins."""

    @classmethod
    def setUpClass(cls):
        cls.m = _load()

    def test_profile_from_cmdline(self):
        f = self.m.profile_from_cmdline
        self.assertEqual(f("/mnt/disk4u/L2/clients/l2suda-optimizado/system/L2.exe"), "l2suda-optimizado")
        self.assertEqual(f("C:\\x\\clients\\l2suda-optimizado-plus\\system\\L2.exe -x"), "l2suda-optimizado-plus")
        self.assertEqual(f("/a/clients/l2suda-optimizado-plus/system/l2.exe"), "l2suda-optimizado-plus")
        self.assertIsNone(f("/fake/L2.exe"))
        self.assertIsNone(f("python3 something"))

    def test_resolve_profile(self):
        r = self.m.resolve_profile
        self.assertEqual(r("explicit", ["/x/clients/other/system/L2.exe"]), "explicit")
        self.assertEqual(r(None, ["/bin/bash", "/x/clients/l2suda-optimizado/system/L2.exe"]), "l2suda-optimizado")
        self.assertEqual(r(None, []), self.m.DEFAULT_PROFILE)
        # two different clients running (dual box): ambiguous -> the default, never a guess
        self.assertEqual(r(None, ["/x/clients/a/system/L2.exe", "/x/clients/b/system/L2.exe"]), self.m.DEFAULT_PROFILE)


if __name__ == "__main__":
    unittest.main()
