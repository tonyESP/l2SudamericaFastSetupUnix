#!/usr/bin/env python3
"""
End-to-end lifecycle of `l2_ctl.sh run` / `stop` in a throwaway tree (tests/launcher_tree.py).

Found in the review of 2026-12-23:
- `stop` SIGKILLed every launcher 0.5 s after SIGTERM (bash defers a trapped signal while wine runs in the
  foreground), so the auth relay, telemetry loop and prewarm were orphaned; and it did so for every profile;
- a signal during the launch phase ran the cleanup and then launched the game anyway, with the relay stopped;
- a stale slot file whose PID had been reused made the next launch think it was the second instance;
- two launchers of one client in different modes could swap Option.ini under each other.
"""
import os
import signal
import subprocess
import sys
import time
import unittest

sys.path.insert(0, os.path.dirname(__file__))
from launcher_tree import LauncherTree, stop_process  # noqa: E402


class Base(unittest.TestCase):
    def setUp(self):
        self.t = LauncherTree()
        self.addCleanup(self.t.cleanup)
        os.makedirs(self.t.dualbox)

    def slot(self, n, text):
        with open(os.path.join(self.t.dualbox, f"slot_{n}.pid"), "w") as f:
            f.write(text)

    def slot_files(self):
        return sorted(n for n in os.listdir(self.t.dualbox) if n.startswith("slot_"))

    def start_run(self, *args, **extra):
        # output to a file, not a pipe: helpers that outlive the launcher (a relay shared with another client)
        # inherit it, and a pipe would never reach EOF
        env = self.t.env(**extra)
        out = open(os.path.join(self.t.root, f"run_{len(os.listdir(self.t.root))}.log"), "w+")
        self.addCleanup(out.close)
        proc = subprocess.Popen([os.path.join(self.t.root, "scripts", "l2_ctl.sh"), "run", self.t.profile, *args],
                                stdout=out, stderr=subprocess.STDOUT, env=env, cwd=self.t.root,
                                start_new_session=True)
        proc.output = out
        self.addCleanup(self._reap, proc)
        return proc

    def finish(self, proc, timeout=30):
        """Wait for a launcher started with start_run; returns its output."""
        proc.wait(timeout=timeout)
        proc.output.seek(0)
        return proc.output.read()

    def _reap(self, proc):
        if proc.poll() is None:
            os.killpg(proc.pid, signal.SIGKILL)
            proc.wait()

    def wait_for(self, cond, timeout=30.0):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if cond():
                return True
            time.sleep(0.1)
        return False

    def helpers_left(self):
        return self.t.tree_processes("l2_auth_proxy.py") + self.t.tree_processes("find .*/clients/")


class TestDualBoxSlots(Base):
    def test_slot_file_names_profile_and_mode(self):
        res = self.t.run()
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        seen = self.t.slots_seen_by_wine()
        self.assertEqual(seen[1:], [self.t.profile, "diario", self.t.profile], seen)
        self.assertEqual(self.slot_files(), [], "slot released at exit")

    def test_launch_lock_is_free_while_the_game_runs(self):
        # helpers started inside the locked launch phase (auth relay, MSN bridge) inherited the lock fd and kept the
        # lock taken for the whole session: a second launcher waited 5 s and then went on without it
        import fcntl
        self.start_run(FAKE_WINE_SLEEP="60")
        self.assertTrue(self.wait_for(lambda: self.t.wine_env() != {}), "game never started")
        with open(os.path.join(self.t.dualbox, "launch.lock")) as f:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)  # raises BlockingIOError if still held

    def test_stale_slot_with_reused_pid_is_ignored(self):
        holder = self.t.hold(os.path.join(self.t.root, "not-a-launcher"))
        self.addCleanup(stop_process, holder)
        self.slot(1, f"{holder.pid} {self.t.profile} diario\n")
        res = self.t.run()
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertNotIn("2.ª instancia silenciada", res.stdout)
        self.assertNotIn("winepulse.drv=d", self.t.wine_env().get("WINEDLLOVERRIDES", ""))

    def test_second_launcher_of_another_mode_is_refused(self):
        launcher = self.t.hold_launcher()
        self.addCleanup(stop_process, launcher)
        self.slot(1, f"{launcher.pid} {self.t.profile} asedio\n")
        res = self.t.run()
        self.assertEqual(res.returncode, 1, res.stdout + res.stderr)
        self.assertIn("modo 'asedio'", res.stdout + res.stderr)
        self.assertEqual(self.t.wine_env(), {}, "game not launched")
        self.assertIsNone(self.t.read(".l2_option_mode"), "Option.ini untouched")

    def test_second_launcher_of_the_same_mode_is_a_dual_box(self):
        launcher = self.t.hold_launcher()
        self.addCleanup(stop_process, launcher)
        self.slot(1, f"{launcher.pid} {self.t.profile} diario\n")
        res = self.t.run()
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertIn("winepulse.drv=d", self.t.wine_env()["WINEDLLOVERRIDES"])
        self.assertEqual(self.slot_files(), ["slot_1.pid"], "the other launcher's slot is left alone")


class TestSharedRelay(Base):
    """Two clients of one Wine prefix share a wineserver, which connects with the FIRST client's environment: the
    auth relay belongs to the prefix and must outlive the first client while the second one still plays."""

    def game_pids(self):
        return sorted(self.t.tree_processes(r"bin/wine .*L2\.exe"))

    def test_second_client_reuses_the_relay_and_it_outlives_the_first(self):
        first = self.start_run(FAKE_WINE_SLEEP="60")
        self.assertTrue(self.wait_for(lambda: len(self.game_pids()) == 1), "first game never started")
        port = self.t.wine_env()["L2_AUTH_PROXY_PORT"]
        second = self.start_run(FAKE_WINE_SLEEP="60")
        self.assertTrue(self.wait_for(lambda: len(self.game_pids()) == 2), "second game never started")
        self.assertEqual(self.t.wine_env()["L2_AUTH_PROXY_PORT"], port, "second client uses the same relay")
        self.assertEqual(len(self.t.tree_processes("l2_auth_proxy.py")), 1)

        os.kill(self.game_pids()[0], signal.SIGTERM)  # the first player quits
        self.finish(first)
        time.sleep(0.3)
        self.assertEqual(len(self.t.tree_processes("l2_auth_proxy.py")), 1, "relay still serves the second client")

        os.kill(self.game_pids()[0], signal.SIGTERM)
        self.finish(second)
        self.assertTrue(self.wait_for(lambda: self.t.tree_processes("l2_auth_proxy.py") == [], 5))
        self.assertFalse([n for n in os.listdir(self.t.dualbox) if n.startswith("relay_")])


class TestSignals(Base):
    def test_term_during_launch_phase_does_not_launch(self):
        # A slow `ss` (port probing for the auth relay) holds the launcher inside its launch phase.
        ss = os.path.join(self.t.root, "tools", "bin", "ss")
        with open(ss, "w") as f:
            f.write('#!/bin/bash\nsleep 2\nexit 1\n')
        os.chmod(ss, 0o755)
        proc = self.start_run()
        self.assertTrue(self.wait_for(lambda: self.slot_files() != [], 20), "launcher never claimed a slot")
        proc.send_signal(signal.SIGTERM)
        out = self.finish(proc)
        self.assertEqual(proc.returncode, 143, out)
        self.assertEqual(self.t.wine_env(), {}, "the game must not start after a SIGTERM:\n" + out)
        self.assertEqual(self.slot_files(), [])
        left = self.helpers_left()
        self.assertEqual(left, [], [open(f"/proc/{p}/cmdline").read() for p in left])


class TestStop(Base):
    def test_stop_lets_the_launcher_clean_up(self):
        proc = self.start_run(FAKE_WINE_SLEEP="60")
        self.assertTrue(self.wait_for(lambda: self.t.wine_env() != {}), "game never started")
        res = self.t.script("l2_ctl.sh", "stop", self.t.profile)
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        out = self.finish(proc)
        with open(os.path.join(self.t.root, "logs", f"last_run_{self.t.profile}.log")) as f:
            self.assertIn("=== L2 Exit", f.read())
        self.assertNotEqual(proc.returncode, -signal.SIGKILL, out)
        self.assertEqual(self.slot_files(), [])
        self.assertTrue(self.wait_for(lambda: self.helpers_left() == [], 5), self.helpers_left())
        self.assertTrue(any("-k" in c and self.t.prefix in c for c in self.t.wineserver_calls()),
                        self.t.wineserver_calls())
        self.assertTrue(os.path.exists(os.path.join(self.t.dualbox, "launch.lock")), "lock file is never deleted")

    def test_stop_of_another_profile_leaves_this_one_running(self):
        proc = self.start_run(FAKE_WINE_SLEEP="60")
        self.assertTrue(self.wait_for(lambda: self.t.wine_env() != {}), "game never started")
        res = self.t.script("l2_ctl.sh", "stop", "l2suda-optimizado-plus")
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        time.sleep(0.5)
        self.assertIsNone(proc.poll(), "launcher of another profile was stopped")
        self.assertEqual(self.slot_files(), ["slot_1.pid"])

    def test_stop_with_nothing_running(self):
        res = self.t.script("l2_ctl.sh", "stop")
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertIn("No hay instancias activas", res.stdout)


if __name__ == "__main__":
    unittest.main()
