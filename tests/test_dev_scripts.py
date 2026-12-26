#!/usr/bin/env python3
"""scripts/dev/: verification helpers (skill l2-dev-verification)."""
import os
import shutil
import subprocess
import tempfile
import unittest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
DEV = os.path.join(ROOT, "scripts", "dev")


class TestDevScripts(unittest.TestCase):
    def test_present_executable_strict_and_parseable(self):
        for name in ("ci_replay.sh", "ci_verify.sh", "get_pwsh.sh"):
            path = os.path.join(DEV, name)
            with self.subTest(script=name):
                self.assertTrue(os.access(path, os.X_OK), "not executable")
                with open(path, encoding="utf-8") as f:
                    self.assertIn("set -euo pipefail", f.read())
                self.assertEqual(subprocess.run(["bash", "-n", path]).returncode, 0)

    def test_ci_replay_is_not_tied_to_one_machine(self):
        with open(os.path.join(DEV, "ci_replay.sh"), encoding="utf-8") as f:
            src = f.read()
        self.assertNotIn("/mnt/disk4u", src)
        self.assertIn("rev-parse --show-toplevel", src)

    def test_ci_and_replay_run_the_same_job(self):
        # ci_replay.sh ran only the unit tests, not the ShellCheck and shim build of the CI job: one script now
        # holds the job and both call it
        with open(os.path.join(ROOT, ".github", "workflows", "ci.yml"), encoding="utf-8") as f:
            ci = f.read()
        with open(os.path.join(DEV, "ci_replay.sh"), encoding="utf-8") as f:
            replay = f.read()
        with open(os.path.join(DEV, "ci_verify.sh"), encoding="utf-8") as f:
            verify = f.read()
        self.assertIn("scripts/dev/ci_verify.sh", ci)
        self.assertIn("scripts/dev/ci_verify.sh", replay)
        for step in ("bash -n", "shellcheck --severity=error", "l2_auth_redir.c", "scripts/dev/coverage.sh"):
            self.assertIn(step, verify)
            self.assertNotIn(step, ci, "the job steps live in ci_verify.sh only")

    def test_get_pwsh_rejects_a_tarball_with_another_hash(self):
        work = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, work, True)
        fake = os.path.join(work, "bin")
        os.makedirs(fake)
        with open(os.path.join(fake, "curl"), "w") as f:
            # serves a valid tarball holding a "pwsh", just not the pinned one
            f.write('#!/bin/bash\nwhile [[ $# -gt 0 ]]; do [[ "$1" == -o ]] && out="$2"; shift; done\n'
                    'd=$(mktemp -d); printf "#!/bin/sh\\necho 7.7.1\\n" > "$d/pwsh"; tar -czf "$out" -C "$d" pwsh\n')
        os.chmod(os.path.join(fake, "curl"), 0o755)
        dest = os.path.join(work, "pwsh")
        res = subprocess.run([os.path.join(DEV, "get_pwsh.sh"), dest], capture_output=True, text=True,
                             env={**os.environ, "PATH": fake + os.pathsep + os.environ["PATH"]}, timeout=60)
        self.assertNotEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertIn("SHA-256", res.stderr)
        self.assertFalse(os.path.exists(os.path.join(dest, "pwsh")), "nothing unpacked from an unverified tarball")


if __name__ == "__main__":
    unittest.main()
