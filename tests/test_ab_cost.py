#!/usr/bin/env python3
"""
Tests for scripts/ab_cost.py: GPU cost of the vkBasalt A/B variants measured in-game with nvidia-smi.

Why: MangoHud's GPU% swings 19..41 % between captures of the same mode (2026-12-22), so the cost of l2bloom/l2gi
was never measured. The tool alternates modes (same spare XF86 keys as ab_capture.py: no game input) in
interleaved, rotated cycles (cancels thermal/clock drift and order effects), samples nvidia-smi continuously,
drops the first seconds after each switch, normalises utilisation by SM clock and reports GPU ms per frame with
a confidence interval from paired per-cycle differences.
"""

import os
import sys
import unittest

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(PROJECT_ROOT, "scripts"))

import ab_cost as m  # noqa: E402


class TestParsing(unittest.TestCase):
    def test_smi_line(self):
        self.assertEqual(m.parse_smi("39, 1695"), (39.0, 1695.0))
        self.assertEqual(m.parse_smi(" 7 , 300 \n"), (7.0, 300.0))
        for bad in ("", "[N/A], 1695", "39", "abc, def"):
            self.assertIsNone(m.parse_smi(bad), bad)


class TestPlan(unittest.TestCase):
    def test_cycles_are_interleaved_and_rotated(self):
        plan = m.build_cycles(["off", "1", "2"], 3)
        self.assertEqual(plan, [["off", "1", "2"], ["1", "2", "off"], ["2", "off", "1"]])

    def test_every_mode_once_per_cycle(self):
        for cyc in m.build_cycles(["off", "1", "2"], 5):
            self.assertEqual(sorted(cyc), ["1", "2", "off"])


class TestMaths(unittest.TestCase):
    def test_busy_ms_normalised_to_max_clock(self):
        # 60 % busy at half clock == 30 % of a frame's worth of work at full clock
        self.assertAlmostEqual(m.busy_ms(60.0, 1000.0, 2000.0, 60.0), 0.3 * 1000.0 / 60.0)
        self.assertAlmostEqual(m.busy_ms(100.0, 2000.0, 2000.0, 60.0), 1000.0 / 60.0)

    def test_window_mean_drops_the_settle_time(self):
        samples = [(0.5, 90.0), (1.0, 90.0), (2.5, 10.0), (3.0, 20.0)]  # (seconds since switch, value)
        self.assertAlmostEqual(m.window_mean(samples, settle=2.0), 15.0)
        self.assertIsNone(m.window_mean(samples[:2], settle=2.0))

    def test_paired_delta_with_interval(self):
        a = [5.0, 5.2, 4.8, 5.1]
        b = [3.0, 3.1, 2.9, 3.0]
        mean, half = m.paired_delta(a, b)
        self.assertAlmostEqual(mean, 2.025)
        self.assertGreater(half, 0.0)
        self.assertLess(half, 0.3)
        self.assertEqual(m.paired_delta([1.0], [0.5]), (0.5, float("inf")))

    def test_summary_per_mode_and_deltas(self):
        # cycles of per-mode window means (ms): chain costs 2 ms over off, l2gi 0.4 ms
        cycles = [{"off": 3.0, "1": 5.0, "2": 4.6}, {"off": 3.2, "1": 5.2, "2": 4.8},
                  {"off": 2.9, "1": 4.9, "2": 4.5}]
        s = m.summarize(cycles, pairs=[("1", "off"), ("1", "2")])
        self.assertAlmostEqual(s["modes"]["1"], (5.0 + 5.2 + 4.9) / 3)
        self.assertAlmostEqual(s["deltas"]["1-off"][0], 2.0)
        self.assertAlmostEqual(s["deltas"]["1-2"][0], 0.4)


class FakeLayer:
    """Mirrors basalt.cpp: selecting the active variant with effects on logs nothing; selecting any variant while
    off turns effects on and logs it; the toggle logs effects on/off."""

    def __init__(self):
        self.active, self.on, self.lines = 1, True, []

    def press(self, key):
        if key == "T":
            self.on = not self.on
            self.lines.append("effects on" if self.on else "effects off")
            return
        v = int(key[1:])
        if v != self.active or not self.on:
            self.lines.append(f"effect variant {v}")
        self.active, self.on = v, True

    def wait_for(self, needle, timeout=0.0):
        if needle in self.lines:
            self.lines.remove(needle)
            return True
        return False


class TestSwitcher(unittest.TestCase):
    def test_every_rotated_cycle_switches_with_a_logged_confirmation(self):
        layer = FakeLayer()
        keys = {"toggle": "T", "variants": {1: "V1", 2: "V2", 3: "V3"}}
        sw = m.Switcher(layer, layer, keys)
        sw.reset()
        for cyc in m.build_cycles(["off", "1", "2"], 4):
            for mode in cyc:
                sw.to(mode)  # raises if a switch is not confirmed
                self.assertEqual(layer.on, mode != "off")
                if mode != "off":
                    self.assertEqual(layer.active, int(mode))
        sw.reset()
        self.assertEqual((layer.active, layer.on), (1, True))


class TestSafety(unittest.TestCase):
    def test_only_spare_keys_are_pressed(self):
        src = open(os.path.join(PROJECT_ROOT, "scripts", "ab_cost.py"), encoding="utf-8").read()
        for arrow in ('"Up"', '"Down"', '"Left"', '"Right"'):
            self.assertNotIn(arrow, src)
        self.assertIn("spare_keys", src)


if __name__ == "__main__":
    unittest.main()
