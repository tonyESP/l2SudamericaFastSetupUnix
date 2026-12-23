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
import re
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
        self.assertNotIn("instancia adicional silenciada", res.stdout)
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

    def fake_lscpu(self):
        # 2 cores with SMT: CPUs 0,1 are the first thread of each core, 2,3 the second
        path = os.path.join(self.t.root, "tools", "bin", "lscpu")
        with open(path, "w") as f:
            f.write('#!/bin/bash\nprintf "# CPU,Core\\n0,0\\n1,1\\n2,0\\n3,1\\n"\n')
        os.chmod(path, 0o755)

    def logged_slot(self):
        with open(os.path.join(self.t.root, "logs", f"last_run_{self.t.profile}.log")) as f:
            return re.search(r"Slot: (\d+)", f.read()).group(1)

    def test_third_launcher_takes_a_free_slot(self):
        # with slots 1 and 2 taken, a third launcher overwrote slot_2.pid: the second one became invisible to `stop`
        # and to the shared relay
        self.fake_lscpu()
        for n in (1, 2):
            launcher = self.t.hold_launcher()
            self.addCleanup(stop_process, launcher)
            self.slot(n, f"{launcher.pid} {self.t.profile} diario\n")
        before = {n: open(os.path.join(self.t.dualbox, n)).read() for n in self.slot_files()}
        res = self.t.run()
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertEqual(self.logged_slot(), "3")
        self.assertEqual({n: open(os.path.join(self.t.dualbox, n)).read() for n in self.slot_files()}, before)
        self.assertIn("winepulse.drv=d", self.t.wine_env()["WINEDLLOVERRIDES"])
        self.assertEqual(self.t.wine_env()["WINE_CPU_TOPOLOGY"], "2:0,1", "odd slot: first SMT thread of each core")

    def test_a_freed_slot_is_reused_and_pinning_follows_the_slot(self):
        self.fake_lscpu()
        launcher = self.t.hold_launcher()
        self.addCleanup(stop_process, launcher)
        self.slot(1, f"{launcher.pid} {self.t.profile} diario\n")
        res = self.t.run()
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertEqual(self.logged_slot(), "2")
        self.assertEqual(self.t.wine_env()["WINE_CPU_TOPOLOGY"], "2:2,3", "even slot: second SMT thread")
        os.remove(os.path.join(self.t.dualbox, "slot_1.pid"))
        self.slot(2, f"{launcher.pid} {self.t.profile} diario\n")
        res = self.t.run()
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertEqual(self.logged_slot(), "1")
        self.assertEqual(self.t.wine_env()["WINE_CPU_TOPOLOGY"], "2:0,1", "slot 1 is not pinned on top of slot 2")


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


class TestRelayPort(Base):
    def test_relay_port_taken_after_the_check_does_not_abort_the_launch(self):
        # the port was chosen with `ss -tln` and the relay started on it: a port taken in between (here `ss` does not
        # see it at all) killed the relay with EADDRINUSE and aborted the launch
        import socket
        ss = os.path.join(self.t.root, "tools", "bin", "ss")
        with open(ss, "w") as f:
            f.write("#!/bin/bash\nexit 0\n")
        os.chmod(ss, 0o755)
        busy = socket.socket()
        self.addCleanup(busy.close)
        try:
            busy.bind(("127.0.0.1", 21060))
            busy.listen(1)
        except OSError:
            pass  # already in use: just as good
        res = self.t.run()
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        port = int(self.t.wine_env()["L2_AUTH_PROXY_PORT"])
        self.assertNotEqual(port, 21060)
        self.assertFalse([n for n in os.listdir(self.t.dualbox) if n.endswith(".port")], "port file left behind")


class TestSignals(Base):
    def test_term_during_launch_phase_does_not_launch(self):
        # A relay that never reports its port holds the launcher inside its launch phase (waiting for the port file).
        # The wait used to run in $(...): bash deferred the trap until it timed out (10 s), and the exit then skipped
        # removing the port file.
        with open(os.path.join(self.t.root, "scripts", "l2_auth_proxy.py"), "w") as f:
            f.write("import time\ntime.sleep(60)\n")
        proc = self.start_run()
        self.assertTrue(self.wait_for(lambda: self.slot_files() != [], 20), "launcher never claimed a slot")
        self.assertTrue(self.wait_for(lambda: self.t.tree_processes("l2_auth_proxy.py") != [], 20), "relay not started")
        start = time.monotonic()
        proc.send_signal(signal.SIGTERM)
        out = self.finish(proc)
        self.assertLess(time.monotonic() - start, 3, "the signal waited for the port-file timeout")
        self.assertFalse([n for n in os.listdir(self.t.dualbox) if n.endswith(".port")], "port file left behind")
        self.assertEqual(proc.returncode, 143, out)
        self.assertEqual(self.t.wine_env(), {}, "the game must not start after a SIGTERM:\n" + out)
        self.assertEqual(self.slot_files(), [])
        # the relay ends on its SIGTERM handler within one accept timeout (0.5 s)
        self.assertTrue(self.wait_for(lambda: self.helpers_left() == [], 5), self.helpers_left())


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

    def test_stop_with_a_busy_launch_lock_still_releases_the_relay(self):
        # `command -v flock && flock -w 5 8` was the last command of an && list under set -e: on timeout the
        # subshell aborted before releasing the relay, and its status aborted the whole `stop`
        import fcntl
        relay = self.t.hold(os.path.join(self.t.root, "scripts", "l2_auth_proxy.py"))
        self.addCleanup(stop_process, relay)
        with open(os.path.join(self.t.dualbox, f"relay_{self.t.profile}.pid"), "w") as f:
            f.write(f"{relay.pid} 21060\n")
        lock = open(os.path.join(self.t.dualbox, "launch.lock"), "w")
        self.addCleanup(lock.close)
        fcntl.flock(lock, fcntl.LOCK_EX)
        res = self.t.script("l2_ctl.sh", "stop", "all")
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertIn("launch.lock", res.stdout + res.stderr)  # the timeout is reported
        self.assertTrue(self.wait_for(lambda: relay.poll() is not None, 5), "relay not stopped")
        self.assertFalse(os.path.exists(os.path.join(self.t.dualbox, f"relay_{self.t.profile}.pid")))

    def test_stop_uses_the_wineserver_of_each_prefix_runner(self):
        # stop used the first wineserver of a fixed list for every prefix: `-k` from another Wine version fails
        # (protocol mismatch) and the error was silenced
        import json
        cfg_path = os.path.join(self.t.root, "config", "servers.json")
        with open(cfg_path) as f:
            cfg = json.load(f)
        cfg["servers"][self.t.profile]["runner"] = "wine-ge-test"
        with open(cfg_path, "w") as f:
            json.dump(cfg, f)
        self.t.add_runner("wine-ge-test")
        self.t.add_runner("wine-11.22-staging-amd64-wow64")
        wow64 = self.t.prefix + "-wow64"
        os.makedirs(wow64)
        open(os.path.join(wow64, "system.reg"), "w").close()
        res = self.t.script("l2_ctl.sh", "stop", "all")
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        calls = [c for c in self.t.wineserver_calls() if c.endswith(" -k")]
        self.assertIn(f"RUNNER=wine-ge-test WINEPREFIX={self.t.prefix} -k", calls)
        self.assertIn(f"RUNNER=wine-11.22-staging-amd64-wow64 WINEPREFIX={wow64} -k", calls)
        self.assertEqual(len(calls), 2, calls)

    def test_stop_with_nothing_running(self):
        res = self.t.script("l2_ctl.sh", "stop")
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertIn("No hay instancias activas", res.stdout)


if __name__ == "__main__":
    unittest.main()
