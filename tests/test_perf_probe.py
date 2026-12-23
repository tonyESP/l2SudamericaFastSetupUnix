#!/usr/bin/env python3
"""
Tests for scripts/perf_probe.py: what limits the frame rate in each second of a real session (T1/T2).

Why: MangoHud 32-bit logs gpu_load = 0 on this hybrid laptop and its cpu_load is a 16-thread average (11 %), so the
2026-12-21 sessions (median 42..53 FPS, 0.1 % min ~1 FPS) cannot tell a saturated UE2.5 main thread from a busy
GPU or a disk stall. The probe samples nvidia-smi and the per-thread CPU time of L2.exe from /proc (passive, from
outside Wine: no game input, nothing injected), and `analyze` joins it with the MangoHud CSV by wall-clock time.
"""

import os
import sys
import tempfile
import unittest

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(PROJECT_ROOT, "scripts"))

import perf_probe as m  # noqa: E402

MH_HEADER = (
    "os,cpu,gpu,ram,kernel,driver,cpuscheduler\n"
    "Linux Mint 22.3,11th Gen Intel Core i7-11850H @ 2.50GHz,NVIDIA T1200 Laptop GPU,65548808,7.0.0-44-generic,,performance\n"
    "fps,frametime,cpu_load,cpu_power,gpu_load,cpu_temp,gpu_temp,gpu_core_clock,gpu_mem_clock,gpu_vram_used,"
    "gpu_power,ram_used,swap_used,process_rss,cpu_mhz,elapsed\n"
)


def mh_row(frametime_ms: float, elapsed_ns: int) -> str:
    return f"{1000 / frametime_ms:.3f},{frametime_ms},12,0,0,75,0,0,0,0,0,10.5,0,0,4400,{elapsed_ns}\n"


class TestProcParsing(unittest.TestCase):
    def test_stat_with_spaces_and_parens_in_comm(self):
        # field 14/15 = utime/stime, field 39 = last CPU; comm may hold spaces and ')'
        rest = " ".join(["S"] + ["0"] * 10 + ["150", "50"] + ["0"] * 23 + ["7"] + ["0"] * 10)
        comm, ticks, cpu = m.parse_stat(f"4242 (wine) (x) {rest}")
        self.assertEqual((comm, ticks, cpu), ("wine) (x", 200, 7))

    def test_stat_garbage(self):
        self.assertIsNone(m.parse_stat(""))
        self.assertIsNone(m.parse_stat("12 (x) S 1 2"))

    def test_smi_line(self):
        self.assertEqual(m.parse_smi("39, 1695, 14.98, P0"), (39.0, 1695.0, 14.98, "P0"))
        self.assertEqual(m.parse_smi("39, 1695, [N/A], P8"), (39.0, 1695.0, None, "P8"))
        for bad in ("", "[N/A], 1695, 1, P0", "39, 1695"):
            self.assertIsNone(m.parse_smi(bad), bad)


class TestFocus(unittest.TestCase):
    # Why: unfocused, L2 throttles itself to 1 FPS (1000 ms frames): 2026-12-23 every "stutter" after the user
    # switched to the terminal was this, so unfocused seconds must not count as stutters or FPS drops.
    def test_xprop_parsing(self):
        self.assertEqual(m.parse_xprop_window("_NET_ACTIVE_WINDOW(WINDOW): window id # 0x5000008\n"), "0x5000008")
        self.assertIsNone(m.parse_xprop_window("_NET_ACTIVE_WINDOW(WINDOW): window id # 0x0\n"))
        self.assertIsNone(m.parse_xprop_window(""))
        self.assertEqual(m.parse_xprop_pid("_NET_WM_PID(CARDINAL) = 1384241\n"), 1384241)
        self.assertIsNone(m.parse_xprop_pid("_NET_WM_PID:  not found.\n"))

    def test_unfocused_window_is_not_a_stutter(self):
        self.assertEqual(m.classify(fps=1, max_ft=1003, gpu=5, main=40, focused=False), "sin-foco")
        self.assertEqual(m.classify(fps=1, max_ft=1003, gpu=5, main=40, focused=None), "tiron")
        rows = m.join({100: {"fps": 1.0, "max_ft": 1001.0}, 101: {"fps": 1.0, "max_ft": 1001.0}}, [
            {"t": 100.2, "gpu": 5.0, "threads": [[1, "L2.exe", 40.0]], "focused": True},
            {"t": 100.7, "gpu": 5.0, "threads": [[1, "L2.exe", 40.0]], "focused": False},
            {"t": 101.2, "gpu": 5.0, "threads": [[1, "L2.exe", 40.0]], "focused": True},
        ])
        self.assertEqual([r["class"] for r in rows], ["sin-foco", "tiron"])
        s = m.summarize(rows)
        self.assertEqual(s["seconds"], 1)  # unfocused seconds are excluded like menus
        self.assertEqual(s["unfocused_seconds"], 1)


class TestThreadUsage(unittest.TestCase):
    def test_percent_of_one_core_sorted(self):
        prev = {1: ("L2.exe", 100), 2: ("dxvk-cs", 10), 3: ("gone", 5)}
        cur = {1: ("L2.exe", 195), 2: ("dxvk-cs", 30), 4: ("new", 4)}
        out = m.thread_usage(prev, cur, dt=1.0, hz=100)
        self.assertEqual(out[0], (1, "L2.exe", 95.0))
        self.assertEqual(out[1], (2, "dxvk-cs", 20.0))
        # a thread born between samples counts from zero, a dead one is dropped
        self.assertEqual(out[2], (4, "new", 4.0))
        self.assertEqual(len(out), 3)

    def test_zero_interval(self):
        self.assertEqual(m.thread_usage({}, {1: ("a", 5)}, dt=0.0, hz=100), [])


class TestMangoHud(unittest.TestCase):
    def test_start_from_filename_local_time(self):
        import time
        t = m.mangohud_start("/x/logs/L2_2026-12-22_17-29-59.csv")
        self.assertEqual(time.localtime(t)[:6], (2026, 12, 22, 17, 29, 59))
        with self.assertRaises(ValueError):
            m.mangohud_start("/x/logs/other.csv")

    def test_read_frames_wall_clock(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "L2_2026-12-22_17-29-59.csv")
            with open(p, "w") as f:
                f.write(MH_HEADER + mh_row(16.6, 500_000_000) + mh_row(33.3, 1_500_000_000) + "garbage\n")
            frames = m.read_mangohud(p)
        t0 = m.mangohud_start(p)
        self.assertEqual(len(frames), 2)
        self.assertAlmostEqual(frames[0][0] - t0, 0.5)
        self.assertAlmostEqual(frames[1][1], 33.3)


class TestWindows(unittest.TestCase):
    def test_bin_frames(self):
        frames = [(10.0 + i * 0.02, 20.0) for i in range(50)] + [(11.2, 400.0)]
        w = m.bin_frames(frames)
        self.assertAlmostEqual(w[10]["fps"], 50.0)
        self.assertEqual(w[10]["max_ft"], 20.0)
        self.assertEqual(w[11]["max_ft"], 400.0)

    def test_classify(self):
        c = m.classify
        self.assertEqual(c(fps=12, max_ft=900, gpu=30, main=40), "tiron")
        self.assertEqual(c(fps=200, max_ft=5, gpu=10, main=99), "menu")
        self.assertEqual(c(fps=59.5, max_ft=18, gpu=40, main=60), "tope")
        self.assertEqual(c(fps=40, max_ft=30, gpu=95, main=99), "gpu")
        self.assertEqual(c(fps=40, max_ft=30, gpu=40, main=97), "cpu-hilo")
        self.assertEqual(c(fps=40, max_ft=30, gpu=40, main=60), "otro")
        self.assertEqual(c(fps=40, max_ft=30, gpu=None, main=None), "sin-datos")
        # without nvidia-smi the thread data still classifies (GPU never reads as the limit)
        self.assertEqual(c(fps=40, max_ft=30, gpu=None, main=97), "cpu-hilo")
        self.assertEqual(c(fps=40, max_ft=30, gpu=None, main=50), "otro")

    def test_join_and_summary(self):
        windows = {100: {"fps": 40.0, "max_ft": 30.0}, 101: {"fps": 60.0, "max_ft": 17.0},
                   102: {"fps": 38.0, "max_ft": 31.0}, 103: {"fps": 41.0, "max_ft": 26.0}}
        probe = [
            {"t": 100.2, "gpu": 30.0, "threads": [[1, "L2.exe", 98.0], [2, "dxvk-cs", 20.0]], "io_read": 0},
            {"t": 100.7, "gpu": 34.0, "threads": [[1, "L2.exe", 96.0]], "io_read": 4096},
            {"t": 101.5, "gpu": 30.0, "threads": [[1, "L2.exe", 70.0]], "io_read": 0},
            {"t": 102.5, "gpu": 31.0, "threads": [[1, "L2.exe", 99.0]], "io_read": 0},
        ]
        rows = m.join(windows, probe)
        self.assertEqual([r["class"] for r in rows], ["cpu-hilo", "tope", "cpu-hilo", "sin-datos"])
        self.assertAlmostEqual(rows[0]["gpu"], 32.0)
        self.assertEqual(rows[0]["top"], "L2.exe")
        self.assertEqual(rows[0]["io_read"], 4096)
        s = m.summarize(rows)
        self.assertEqual(s["seconds"], 4)
        self.assertAlmostEqual(s["classes"]["cpu-hilo"]["share"], 0.5)
        self.assertAlmostEqual(s["classes"]["cpu-hilo"]["fps_median"], 39.0)
        self.assertEqual(s["top_threads"][0][0], "L2.exe")


if __name__ == "__main__":
    unittest.main()
