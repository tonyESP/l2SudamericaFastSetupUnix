#!/usr/bin/env python3
"""scripts/dev/claude_guard.py: Claude Code PreToolUse guard (.claude/settings.json). Ban-safe: no writes into
clients/ or prefixes/. While L2.exe runs: no in-place edit of the launcher bash is executing (temp file + mv instead)."""
import json
import os
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(ROOT, "scripts", "dev"))
import claude_guard as g  # noqa: E402

SCRIPT = os.path.join(ROOT, "scripts", "dev", "claude_guard.py")


def file_call(tool, path):
    return {"tool_name": tool, "tool_input": {"file_path": path}}


def bash(cmd):
    return {"tool_name": "Bash", "tool_input": {"command": cmd}}


class TestFileTools(unittest.TestCase):
    def check(self, call, running=False):
        return g.decide(call, ROOT, game_running=running)

    def test_client_and_prefix_files_are_refused(self):
        for tool in ("Edit", "Write", "MultiEdit"):
            self.assertIsNotNone(self.check(file_call(tool, f"{ROOT}/clients/l2suda-optimizado/system/l2.ini")))
            self.assertIsNotNone(self.check(file_call(tool, "prefixes/l2suda-optimizado/user.reg")))
        self.assertIsNotNone(self.check({"tool_name": "NotebookEdit",
                                         "tool_input": {"notebook_path": f"{ROOT}/clients/x.ipynb"}}))

    def test_other_files_pass(self):
        self.assertIsNone(self.check(file_call("Edit", f"{ROOT}/scripts/l2_stats.py")))
        self.assertIsNone(self.check(file_call("Write", f"{ROOT}/docs/clients/notes.md")))  # not the top folder

    def test_launcher_in_place_only_while_playing(self):
        for path in (f"{ROOT}/scripts/l2_ctl.sh", f"{ROOT}/scripts/lib/run_net.sh"):
            self.assertIsNone(self.check(file_call("Edit", path), running=False))
            reason = self.check(file_call("Edit", path), running=True)
            self.assertIsNotNone(reason)
            self.assertIn("mv", reason)


class TestBash(unittest.TestCase):
    def check(self, cmd, running=False):
        return g.decide(bash(cmd), ROOT, game_running=running)

    def test_reads_of_clients_pass(self):
        for cmd in ("ls clients/l2suda-optimizado/system | head", "md5sum clients/a/system/L2.exe",
                    "grep -c x clients/a/system/Option.ini", "cp clients/a/system/Option.ini /tmp/o.ini",
                    "pgrep -af 'L2.exe'", "./scripts/l2_ctl.sh update --check"):
            self.assertIsNone(self.check(cmd), cmd)

    def test_writes_into_clients_are_refused(self):
        for cmd in ("sed -i 's/a/b/' clients/a/system/l2.ini", "echo x > clients/a/system/Option.ini",
                    "cat f >> prefixes/a/user.reg", "rm -f clients/a/system/d3d9.dll",
                    "cp /tmp/x.dll clients/a/system/D3DDrv.dll", "mv clients/a/system/L2.exe /tmp/",
                    "printf x | tee clients/a/system/l2.ini", "ls && touch 'clients/a/system/new.ini'",
                    "perl -pi -e 's/a/b/' clients/a/system/l2.ini"):
            self.assertIsNotNone(self.check(cmd), cmd)

    def test_heredoc_bodies_are_text_not_commands(self):
        cmd = "cat > /tmp/t.sh <<'EOF'\necho x > clients/a/system/l2.ini\nrm clients/a\nEOF\nbash -n /tmp/t.sh"
        self.assertIsNone(self.check(cmd))
        self.assertIsNotNone(self.check("cat > clients/a/l2.ini <<EOF\nx\nEOF"))  # the target itself still counts
        self.assertIsNotNone(self.check("cat <<-'X'\nbody\n\tX\nrm -f clients/a/system/l2.ini"))

    def test_launcher_while_playing(self):
        self.assertIsNotNone(self.check("sed -i 's/a/b/' scripts/l2_ctl.sh", running=True))
        self.assertIsNotNone(self.check("cp /tmp/new scripts/lib/run_net.sh", running=True))  # cp keeps the inode
        self.assertIsNone(self.check("cp scripts/l2_ctl.sh /tmp/new && mv -f /tmp/new scripts/l2_ctl.sh", running=True))
        self.assertIsNone(self.check("sed -i 's/a/b/' scripts/l2_ctl.sh", running=False))


class TestGameDetection(unittest.TestCase):
    def test_argv0_not_mentions(self):
        with tempfile.TemporaryDirectory() as proc:
            def add(pid, *argv):
                os.makedirs(os.path.join(proc, str(pid)))
                with open(os.path.join(proc, str(pid), "cmdline"), "wb") as f:
                    f.write(b"\0".join(a.encode() for a in argv) + b"\0")
            add(10, "bash", "-c", "pgrep -af L2.exe")
            self.assertFalse(g.game_running(proc))
            add(11, "/mnt/x/clients/a/system/L2.exe")
            self.assertTrue(g.game_running(proc))
            add(12, "C:\\L2\\system\\l2.exe")
            self.assertTrue(g.game_running(proc))


class TestHookProtocol(unittest.TestCase):
    def run_hook(self, call):
        return subprocess.run([sys.executable, SCRIPT], input=json.dumps(call), capture_output=True, text=True,
                              env={**os.environ, "CLAUDE_PROJECT_DIR": ROOT})

    def test_deny_json(self):
        res = self.run_hook(file_call("Edit", f"{ROOT}/clients/a/system/l2.ini"))
        self.assertEqual(res.returncode, 0, res.stderr)
        out = json.loads(res.stdout)["hookSpecificOutput"]
        self.assertEqual((out["hookEventName"], out["permissionDecision"]), ("PreToolUse", "deny"))
        self.assertIn("ban-safe", out["permissionDecisionReason"].lower())

    def test_allow_is_silent(self):
        res = self.run_hook(file_call("Edit", f"{ROOT}/docs/DECISIONS.md"))
        self.assertEqual((res.returncode, res.stdout), (0, ""))

    def test_settings_wire_the_guard(self):
        with open(os.path.join(ROOT, ".claude", "settings.json"), encoding="utf-8") as f:
            pre = json.load(f)["hooks"]["PreToolUse"]
        matchers = {m["matcher"] for m in pre if any("claude_guard.py" in h["command"] for h in m["hooks"])}
        self.assertIn("Bash", matchers)
        self.assertTrue(any("Edit" in m and "Write" in m for m in matchers), matchers)


if __name__ == "__main__":
    unittest.main()
