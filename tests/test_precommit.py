#!/usr/bin/env python3
"""scripts/dev/precommit.py: the git hooks every agent goes through (git config core.hooksPath scripts/dev/git-hooks).
Pure rules are tested directly; the hooks themselves in a throwaway git repo."""
import os
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(ROOT, "scripts", "dev"))
import precommit  # noqa: E402

HOOKS = os.path.join(ROOT, "scripts", "dev", "git-hooks")


class TestRules(unittest.TestCase):
    def test_forbidden_paths(self):
        bad = ["clients/l2suda-optimizado/system/L2.exe", "prefixes/x/system.reg", "downloads/c.rar", "data/l2_stats.db",
               "tools/lsfg_vk/lib.so", ".env", "logs/last_run.log", "a/b.zip", "tools/shims/x.so", "k.pem"]
        ok = ["clients/.gitkeep", "scripts/l2_ctl.sh", "docs/DECISIONS.md", "config/servers.json", "tests/fixtures.env.txt"]
        self.assertEqual(precommit.forbidden(bad + ok), bad)

    def test_message_rules(self):
        self.assertEqual(precommit.message_problems("Record every session before the trim\n"), [])
        self.assertEqual(precommit.message_problems("# comment\nFix the relay\n\nbody\n"), [])
        self.assertTrue(precommit.message_problems("feat: add stats\n"))
        self.assertTrue(precommit.message_problems("fix(launcher): x\n"))
        self.assertTrue(precommit.message_problems("Add x\n\nCo-Authored-By: Someone <a@b>\n"))
        self.assertTrue(precommit.message_problems("\n# only comments\n"))

    def test_checks_follow_the_changed_files(self):
        plan = precommit.plan_checks(["scripts/l2_ctl.sh", "scripts/l2_stats.py", "AGENTS.md"], have=lambda tool: True)
        cmds = [" ".join(c) for c in plan]
        self.assertIn("bash -n scripts/l2_ctl.sh", cmds)
        self.assertTrue(any(c.startswith("shellcheck") and "scripts/l2_ctl.sh" in c for c in cmds))
        self.assertTrue(any("mypy" in c for c in cmds))
        self.assertTrue(any("tests.test_architecture_index" in c for c in cmds))
        self.assertEqual(precommit.plan_checks(["config/servers.json"], have=lambda tool: True),
                         [[sys.executable, "scripts/l2config.py", "validate"]])

    def test_missing_tools_are_skipped_not_failed(self):
        plan = precommit.plan_checks(["scripts/l2_ctl.sh", "scripts/x.py"], have=lambda tool: False)
        cmds = [" ".join(c) for c in plan]
        self.assertIn("bash -n scripts/l2_ctl.sh", cmds)
        self.assertFalse(any(c.startswith("shellcheck") or "mypy" in c for c in cmds))

    def test_mypy_runs_with_the_given_interpreter(self):
        plan = precommit.plan_checks(["scripts/x.py"], have=lambda tool: True, mypy_python="/r/.venv/bin/python")
        self.assertIn(["/r/.venv/bin/python", "-m", "mypy"], plan)

    def test_project_venv_is_preferred_for_mypy(self):
        with tempfile.TemporaryDirectory() as root:
            self.assertNotEqual(precommit.mypy_python(root), os.path.join(root, ".venv", "bin", "python"))
            bin_dir = os.path.join(root, ".venv", "bin")
            os.makedirs(bin_dir)
            for name in ("python", "mypy"):
                with open(os.path.join(bin_dir, name), "w") as f:
                    f.write("#!/bin/sh\n")
                os.chmod(os.path.join(bin_dir, name), 0o755)
            self.assertEqual(precommit.mypy_python(root), os.path.join(bin_dir, "python"))

    def test_deleted_files_are_not_checked(self):
        # plan_checks gets only files that exist in the working tree
        self.assertEqual(precommit.plan_checks([], have=lambda tool: True), [])


class TestHooks(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.repo = self.tmp.name
        for args in (["init", "-q"], ["config", "user.email", "t@example.invalid"], ["config", "user.name", "t"],
                     ["config", "core.hooksPath", HOOKS]):
            subprocess.run(["git", *args], cwd=self.repo, check=True)

    def commit(self, path, msg):
        full = os.path.join(self.repo, path)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "w") as f:
            f.write("x\n")
        subprocess.run(["git", "add", "-f", path], cwd=self.repo, check=True)
        return subprocess.run(["git", "commit", "-q", "-m", msg], cwd=self.repo, capture_output=True, text=True)

    def test_clean_commit_passes(self):
        res = self.commit("notes.txt", "Add notes")
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)

    def test_client_file_is_refused(self):
        res = self.commit("clients/l2/system/l2.ini", "Tune the client")
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("clients/l2/system/l2.ini", res.stderr)

    def test_conventional_prefix_is_refused(self):
        res = self.commit("notes.txt", "feat: add notes")
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("feat:", res.stderr)


class TestWiring(unittest.TestCase):
    def test_hooks_are_executable_and_documented(self):
        for name in ("pre-commit", "commit-msg"):
            path = os.path.join(HOOKS, name)
            self.assertTrue(os.access(path, os.X_OK), path)
        with open(os.path.join(ROOT, "AGENTS.md"), encoding="utf-8") as f:
            self.assertIn("core.hooksPath scripts/dev/git-hooks", f.read())


if __name__ == "__main__":
    unittest.main()
