#!/usr/bin/env python3
"""l2_ctl.sh and l2items (docs/architecture/specs/l2items.md §5): the service starts with the game, detached and
without the network shim, unless --no-items / L2_ITEMS=0; `items <command>` and `stop all` reach its CLI."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # tests/: l2items_fixtures, launcher_tree
import time  # noqa: E402
import unittest  # noqa: E402

from launcher_tree import LauncherTree  # noqa: E402

# Stands in for `python3 -m l2items`: records its arguments and what the launcher passed it.
STUB = """import os, sys
root = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
with open(os.path.join(root, "items_calls.txt"), "a") as f:
    f.write(" ".join(sys.argv[1:]) + "|LD_PRELOAD=" + os.environ.get("LD_PRELOAD", "") +
            "|sid=" + str(os.getsid(0) == os.getpid()) + "\\n")
"""


class TestLauncherItems(unittest.TestCase):
    def setUp(self):
        self.tree = LauncherTree()
        with open(os.path.join(self.tree.root, "scripts", "l2items", "__main__.py"), "w") as f:
            f.write(STUB)
        self.calls_path = os.path.join(self.tree.root, "items_calls.txt")

    def tearDown(self):
        self.tree.cleanup()

    def calls(self, wait=5.0):
        deadline = time.monotonic() + wait
        while time.monotonic() < deadline:
            if os.path.exists(self.calls_path):
                with open(self.calls_path) as f:
                    lines = f.read().splitlines()
                if lines:
                    return lines
            time.sleep(0.05)
        return []

    def test_service_starts_with_the_game_detached_and_without_the_shim(self):
        res = self.tree.run(L2_ITEMS="1")
        self.assertEqual(res.returncode, 0, res.stderr)
        calls = self.calls()
        self.assertEqual(len(calls), 1, calls)
        argv, preload, sid = calls[0].split("|")
        self.assertTrue(argv.startswith("service"), argv)
        self.assertEqual(preload, "LD_PRELOAD=")
        self.assertEqual(sid, "sid=True")  # own session: Ctrl+C on the launcher and its exit do not reach it
        self.assertIn("127.0.0.1:7781", res.stdout + res.stderr)

    def test_opt_out(self):
        for args, env in ((("--no-items",), {"L2_ITEMS": "1"}), ((), {"L2_ITEMS": "0"})):
            res = self.tree.run(*args, **env)
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertEqual(self.calls(wait=0.5), [], (args, env))

    def test_items_command_reaches_the_cli(self):
        res = self.tree.script("l2_ctl.sh", "items", "inv", "Inventado")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertTrue(self.calls()[0].startswith("inv Inventado|"))

    def test_items_without_command_opens_the_web(self):
        self.tree.script("l2_ctl.sh", "items")
        self.assertTrue(self.calls()[0].startswith("open|"))

    def test_the_tree_never_reaches_the_user_s_live_service(self):
        # `stop all` in a tree once SIGTERMed the real l2items service through the real XDG_RUNTIME_DIR
        run = self.tree.env()["XDG_RUNTIME_DIR"]
        self.assertTrue(os.path.realpath(run).startswith(os.path.realpath(self.tree.root) + os.sep), run)
        self.assertNotEqual(run, os.environ.get("XDG_RUNTIME_DIR"))

    def test_stop_all_stops_the_service(self):
        res = self.tree.script("l2_ctl.sh", "stop", "all")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("stop|", "\n".join(self.calls()))


class TestSetupCapture(unittest.TestCase):
    """scripts/setup_items_capture.sh: sudo only with --apply, nothing to do once dumpcap can capture."""

    def setUp(self):
        self.tree = LauncherTree()
        self.bin = os.path.join(self.tree.root, "tools", "bin")  # first in PATH (env.sh)
        self.sudo_log = os.path.join(self.tree.root, "sudo_calls.txt")
        self.exe("sudo", f'#!/bin/bash\necho "$*" >> {self.sudo_log}\n')
        self.exe("apt-get", "#!/bin/bash\nexit 0\n")
        self.exe("dpkg-reconfigure", "#!/bin/bash\nexit 0\n")
        # the host's own groups and dumpcap must not leak in: id and getcap answer from the test
        self.exe("id", '#!/bin/bash\nif [[ "$1" == "-un" ]]; then echo tester; else echo "${FAKE_GROUPS:-tester users}"; fi\n')
        self.exe("getcap", "#!/bin/bash\nexit 0\n")

    def tearDown(self):
        self.tree.cleanup()

    def exe(self, name, text):
        path = os.path.join(self.bin, name)
        with open(path, "w") as f:
            f.write(text)
        os.chmod(path, 0o755)

    def sudo_calls(self):
        if not os.path.exists(self.sudo_log):
            return []
        with open(self.sudo_log) as f:
            return f.read().splitlines()

    def test_dry_run_lists_steps_and_runs_nothing(self):
        res = self.tree.script("setup_items_capture.sh", L2_DUMPCAP="")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("usermod -aG wireshark", res.stdout)
        self.assertEqual(self.sudo_calls(), [])

    def test_apply_with_capability_only_adds_the_group(self):
        self.exe("dumpcap", "#!/bin/bash\nexit 0\n")
        self.exe("getcap", '#!/bin/bash\necho "$1 cap_net_admin,cap_net_raw=eip"\n')
        dumpcap = os.path.join(self.bin, "dumpcap")
        res = self.tree.script("setup_items_capture.sh", "--apply", L2_DUMPCAP=dumpcap)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual([c.split()[0] for c in self.sudo_calls()], ["usermod"])
        res = self.tree.script("setup_items_capture.sh", "--check", L2_DUMPCAP=dumpcap, FAKE_GROUPS="tester wireshark")
        self.assertEqual(res.returncode, 0, res.stdout)

    def test_check_fails_without_permission(self):
        res = self.tree.script("setup_items_capture.sh", "--check", L2_DUMPCAP="")
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("cap_net_raw", res.stdout)


if __name__ == "__main__":
    unittest.main()
