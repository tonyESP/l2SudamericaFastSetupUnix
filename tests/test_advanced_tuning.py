#!/usr/bin/env python3
"""
Unit tests for advanced host tuning helpers (sched_ext, sysctl) and opt-in --reflex flag.
"""

import os
import sys
import subprocess
import unittest

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
SETUP_SCX = os.path.join(PROJECT_ROOT, "scripts", "setup_scx.sh")
SETUP_SYS = os.path.join(PROJECT_ROOT, "scripts", "setup_sys_tuning.sh")
L2_CTL = os.path.join(PROJECT_ROOT, "scripts", "l2_ctl.sh")


sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from launcher_source import launcher_source, open_launcher  # noqa: E402,F401

class TestAdvancedTuning(unittest.TestCase):
    def test_setup_scx_script_exists_and_dry_run_works(self):
        self.assertTrue(os.path.isfile(SETUP_SCX), "scripts/setup_scx.sh missing")
        self.assertTrue(os.access(SETUP_SCX, os.X_OK), "scripts/setup_scx.sh not executable")

        chk = subprocess.run(["bash", "-n", SETUP_SCX], capture_output=True, text=True)
        self.assertEqual(chk.returncode, 0, f"bash -n failed: {chk.stderr}")

        help_res = subprocess.run([SETUP_SCX, "--help"], capture_output=True, text=True)
        self.assertEqual(help_res.returncode, 0, help_res.stderr)
        for flag in ("--dry-run", "--install", "--start", "--stop"):
            self.assertIn(flag, help_res.stdout, f"Missing '{flag}' in setup_scx.sh --help")

        dry = subprocess.run([SETUP_SCX, "--dry-run"], capture_output=True, text=True)
        self.assertEqual(dry.returncode, 0, f"setup_scx.sh --dry-run failed: {dry.stderr}")
        self.assertIn("sched_ext", dry.stdout)

        with open(SETUP_SCX, "r", encoding="utf-8") as f:
            src = f.read()
        for token in (
            "1, 91, 0",
            "sh.rustup.rs",
            "rustup",
            "zlib1g-dev",
            "clang-20",
            "clang-19",
            "BPF_CLANG",
            "https://github.com/sched-ext/scx.git",
            "cargo build --release -p scx_lavd -p scx_bpfland",
            'systemctl restart "${SERVICE_NAME}"',
            'scx_ops}" == *"${SCHED_CHOICE}"*',
        ):
            self.assertIn(token, src, f"Missing '{token}' in scripts/setup_scx.sh")

    def test_setup_sys_tuning_script_exists_and_dry_run_prints_keys(self):
        self.assertTrue(os.path.isfile(SETUP_SYS), "scripts/setup_sys_tuning.sh missing")
        self.assertTrue(os.access(SETUP_SYS, os.X_OK), "scripts/setup_sys_tuning.sh not executable")

        chk = subprocess.run(["bash", "-n", SETUP_SYS], capture_output=True, text=True)
        self.assertEqual(chk.returncode, 0, f"bash -n failed: {chk.stderr}")

        help_res = subprocess.run([SETUP_SYS, "--help"], capture_output=True, text=True)
        self.assertEqual(help_res.returncode, 0, help_res.stderr)
        for flag in ("--dry-run", "--apply", "--revert"):
            self.assertIn(flag, help_res.stdout, f"Missing '{flag}' in setup_sys_tuning.sh --help")

        dry = subprocess.run([SETUP_SYS, "--dry-run"], capture_output=True, text=True)
        self.assertEqual(dry.returncode, 0, f"setup_sys_tuning.sh --dry-run failed: {dry.stderr}")
        for key in (
            "net.core.default_qdisc = fq",
            "net.ipv4.tcp_congestion_control = bbr",
            "net.ipv4.tcp_slow_start_after_idle = 0",
            "net.ipv4.tcp_mtu_probing = 1",
            "net.ipv4.tcp_fastopen = 3",
            "vm.max_map_count = 1048576",
        ):
            self.assertIn(key, dry.stdout, f"Missing '{key}' in setup_sys_tuning.sh --dry-run")

        with open(SETUP_SYS, "r", encoding="utf-8") as f:
            sys_src = f.read()
        self.assertIn("kernel.split_lock_mitigate = 0", sys_src)
        self.assertIn("/proc/sys/kernel/split_lock_mitigate", sys_src)
        if os.path.exists("/proc/sys/kernel/split_lock_mitigate"):
            self.assertIn("kernel.split_lock_mitigate = 0", dry.stdout)

    def test_l2_ctl_reports_scx_sysctl_and_supports_opt_in_reflex(self):
        with open_launcher() as f:
            content = f.read()

        for token in (
            "sched_ext",
            "Sysctl",
            "--reflex",
            "L2_NV_REFLEX",
            "dxvk.enableNvLowLatency2=True",
            "GameMode (permisos):",
            "usermod -aG gamemode",
            "cmd_prewarm",
            "prewarm)",
            "L2_PREWARM_DELAY",
            "toggle_logging=Shift_L+F2",
            "output_folder=",
            "lsfg_conf.py",  # quoting of the process name: tests/test_lsfg_conf.py
        ):
            self.assertIn(token, content, f"Missing '{token}' in scripts/l2_ctl.sh")

        usage = subprocess.run([L2_CTL], capture_output=True, text=True)
        self.assertIn("--reflex", usage.stdout)
        self.assertIn("prewarm", usage.stdout)

    def test_l2_ctl_prewarm_rejects_path_traversal(self):
        res = subprocess.run([L2_CTL, "prewarm", "../etc"], capture_output=True, text=True)
        self.assertNotEqual(res.returncode, 0, "prewarm must reject path traversal server_id")

    def test_setup_scx_rejects_invalid_scheduler(self):
        res = subprocess.run([SETUP_SCX, "--start", "invalid_sched"], capture_output=True, text=True)
        self.assertNotEqual(res.returncode, 0, "setup_scx.sh --start must reject invalid scheduler")


if __name__ == "__main__":
    unittest.main()
