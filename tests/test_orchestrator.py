#!/usr/bin/env python3
"""
Integration and CLI behavior tests for l2_ctl orchestrator.
"""

import os
import shutil
import subprocess
import unittest

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
L2_CTL = os.path.join(PROJECT_ROOT, "scripts", "l2_ctl.sh")


def _live_l2_client_running() -> bool:
    """True if a real Lineage 2 client is running (tests must never stop a live game session)."""
    res = subprocess.run(["pgrep", "-f", "-i", r"l2\.exe"], capture_output=True, text=True)
    return res.returncode == 0


class TestL2CtlOrchestrator(unittest.TestCase):
    def test_l2_ctl_executable(self):
        self.assertTrue(os.path.isfile(L2_CTL))
        self.assertTrue(os.access(L2_CTL, os.X_OK), "scripts/l2_ctl.sh must be executable")

    def test_doctor_command_success(self):
        res = subprocess.run([L2_CTL, "doctor"], capture_output=True, text=True)
        self.assertEqual(res.returncode, 0, f"Doctor failed: {res.stderr}")
        self.assertIn("DIAGNÓSTICO DE INGENIERÍA DEL SISTEMA", res.stdout)
        self.assertIn("GPU:", res.stdout)
        self.assertIn("Soporte Vulkan:", res.stdout)
        # CI runners have no GPU or vulkaninfo: there doctor must report it, not crash. With a GPU, require 1.3.
        if shutil.which("vulkaninfo"):
            self.assertIn("Vulkan 1.3", res.stdout)
        else:
            self.assertIn("vulkaninfo no encontrado", res.stdout)

    def test_list_command_success(self):
        res = subprocess.run([L2_CTL, "list"], capture_output=True, text=True)
        self.assertEqual(res.returncode, 0, f"List failed: {res.stderr}")
        self.assertIn("l2suda-optimizado", res.stdout)
        self.assertIn("l2suda-optimizado-plus", res.stdout)
        self.assertNotIn("l2suda-asedio", res.stdout)
        self.assertNotIn("l2frenzy-interlude", res.stdout)

    def test_download_command_delegation(self):
        res = subprocess.run([L2_CTL, "download", "list"], capture_output=True, text=True)
        self.assertEqual(res.returncode, 0, f"Download delegation failed: {res.stderr}")
        self.assertIn("CATÁLOGO DE ADQUISICIÓN Y STAGING DE CLIENTES L2", res.stdout)

    def test_invalid_command_shows_usage(self):
        res = subprocess.run([L2_CTL, "invalid_cmd"], capture_output=True, text=True)
        self.assertIn("Uso:", res.stdout)

    def test_usage_lists_stop_and_kill_commands(self):
        res = subprocess.run([L2_CTL], capture_output=True, text=True)
        self.assertIn("stop [server_id|all]", res.stdout)

    @unittest.skipIf(_live_l2_client_running(),
                     "a live L2 client is running: 'l2_ctl.sh stop' would kill the player's session")
    def test_stop_command_safe_when_no_game_running(self):
        res = subprocess.run([L2_CTL, "stop"], capture_output=True, text=True)
        self.assertEqual(res.returncode, 0, f"Stop failed: {res.stderr}")
        self.assertTrue(
            "No hay instancias activas" in res.stdout or "No se encontraron procesos" in res.stdout,
            f"Unexpected output: {res.stdout}"
        )

    def test_l2_ctl_runtime_hardening_and_global_cleanup_state(self):
        with open(L2_CTL, "r", encoding="utf-8") as f:
            content = f.read()

        # State used by EXIT trap must NOT be local to cmd_run()
        self.assertNotIn("local _netlog_file=", content)
        self.assertNotIn("local _slot_pid_file=", content)
        self.assertIn("_L2_NETLOG_FILE=", content)
        self.assertIn("_L2_SLOT_PID_FILE=", content)

        # Runtime hardening: file descriptor limit, crash log, hardlink break
        self.assertIn("ulimit -Sn", content)
        self.assertIn("_break_runtime_hardlinks", content)
        self.assertIn("last_run_", content)
        self.assertIn("DXVK_LOG_LEVEL", content)

    def test_gitignore_excludes_logs_directory(self):
        gitignore = os.path.join(PROJECT_ROOT, ".gitignore")
        with open(gitignore, "r", encoding="utf-8") as f:
            lines = [line.strip() for line in f]
        self.assertIn("logs/", lines)

    def test_doctor_reports_ntsync_dxvk_and_lsfg(self):
        res = subprocess.run([L2_CTL, "doctor"], capture_output=True, text=True)
        self.assertEqual(res.returncode, 0, f"Doctor failed: {res.stderr}")
        self.assertIn("NTSYNC", res.stdout)
        self.assertIn("DXVK", res.stdout)
        self.assertIn("lsfg-vk", res.stdout)

    def test_l2_ctl_detects_ntsync_before_legacy_sync(self):
        with open(L2_CTL, "r", encoding="utf-8") as f:
            content = f.read()
        self.assertIn("/dev/ntsync", content)

    def test_enable_ntsync_hwe_script_exists_and_dry_run(self):
        script_path = os.path.join(PROJECT_ROOT, "scripts", "enable_ntsync_hwe.sh")
        self.assertTrue(os.path.isfile(script_path), "scripts/enable_ntsync_hwe.sh missing")
        self.assertTrue(os.access(script_path, os.X_OK), "scripts/enable_ntsync_hwe.sh not executable")

        chk = subprocess.run(["bash", "-n", script_path], capture_output=True, text=True)
        self.assertEqual(chk.returncode, 0, f"Syntax error in {script_path}: {chk.stderr}")

        res = subprocess.run([script_path, "--dry-run"], capture_output=True, text=True)
        self.assertEqual(res.returncode, 0, f"enable_ntsync_hwe.sh --dry-run failed: {res.stderr}")
        self.assertIn("linux-generic-hwe-24.04", res.stdout)
        self.assertIn("dkms status", res.stdout)

        with open(script_path, "r", encoding="utf-8") as f:
            script_content = f.read()
        self.assertIn("if ! sudo apt-get update; then", script_content)
        self.assertIn("s/^linux-image-(unsigned-)?//", script_content)

    def test_cmd_stop_is_prefix_scoped_and_dll_copy_atomic(self):
        with open(L2_CTL, "r", encoding="utf-8") as f:
            content = f.read()
        self.assertNotIn('pkill -15 -f "wineserver"', content)
        self.assertNotIn('pgrep -f "${target}"', content)
        self.assertIn("wineserver", content)
        self.assertIn("WINEPREFIX=", content)
        self.assertIn(".tmp.$$", content)


if __name__ == "__main__":
    unittest.main()
