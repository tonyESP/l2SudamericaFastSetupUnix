#!/usr/bin/env python3
"""
Every third-party Python import in scripts/ and tests/ is declared in requirements-dev.txt, and CI installs it.

Why (2026-12-23): the public GitHub CI failed on all 5 runs since it was added (2026-12-19): the runner has a bare
Python 3.12 and five test modules import Pillow, which only this machine had (system package). Nothing checked
that the CI environment matched the imports, so it failed silently on every push. This test fails locally as soon
as a new third-party import appears without being declared.
"""

import ast
import os
import re
import subprocess
import sys
import unittest

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
REQS = os.path.join(PROJECT_ROOT, "requirements-dev.txt")
CI = os.path.join(PROJECT_ROOT, ".github", "workflows", "ci.yml")
# import name -> distribution name on PyPI (only where they differ)
DIST_OF = {"PIL": "pillow"}


def _python_files():
    """Tracked .py files only: exactly what the CI checkout sees (tools/ also holds untracked vendored trees)."""
    out = subprocess.run(["git", "ls-files", "*.py"], cwd=PROJECT_ROOT, capture_output=True, text=True, check=True)
    return [os.path.join(PROJECT_ROOT, p) for p in out.stdout.splitlines() if p]


def third_party_imports():
    files = _python_files()
    local = {os.path.splitext(os.path.basename(p))[0] for p in files}
    local |= {os.path.basename(os.path.dirname(p)) for p in files if os.path.basename(p) == "__init__.py"}  # packages
    found = {}
    for path in _python_files():
        with open(path, encoding="utf-8") as f:
            tree = ast.parse(f.read(), path)
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                names = [node.module]
            else:
                continue
            for name in names:
                top = name.split(".")[0]
                if top not in sys.stdlib_module_names and top not in local:
                    found.setdefault(top, set()).add(os.path.relpath(path, PROJECT_ROOT))
    return found


def declared():
    with open(REQS, encoding="utf-8") as f:
        lines = [ln.split("#")[0].strip() for ln in f]
    return {re.split(r"[=<>!~\[ ;]", ln, 1)[0].lower(): ln for ln in lines if ln}


class TestDeclaredDependencies(unittest.TestCase):
    def test_every_third_party_import_is_declared(self):
        reqs = declared()
        missing = {mod: sorted(paths) for mod, paths in third_party_imports().items()
                   if DIST_OF.get(mod, mod).lower() not in reqs}
        self.assertEqual(missing, {}, "add these to requirements-dev.txt (CI installs only what is declared)")

    def test_ci_type_checks_the_tools(self):
        # mypy.ini sets the files (scripts/) and the strictness; CI fails on any type error before the unit tests
        with open(os.path.join(PROJECT_ROOT, "scripts", "dev", "ci_verify.sh"), encoding="utf-8") as f:
            job = f.read()
        self.assertIn("python3 -m mypy\n", job)
        self.assertLess(job.index("python3 -m mypy"), job.index("scripts/dev/coverage.sh"))  # the suite runs inside it
        with open(REQS, encoding="utf-8") as f:
            self.assertRegex(f.read(), r"(?m)^mypy==\d")
        self.assertTrue(os.path.isfile(os.path.join(PROJECT_ROOT, "mypy.ini")))

    def test_ci_pins_exact_versions(self):
        for name, line in declared().items():
            self.assertRegex(line, r"==\d", f"{name}: pin an exact version so CI is reproducible")

    def test_ci_installs_requirements_and_uses_same_python(self):
        with open(CI, encoding="utf-8") as f:
            ci = f.read()
        self.assertIn("pip install -r requirements-dev.txt", ci)
        # the unit tests run inside scripts/dev/ci_verify.sh
        self.assertLess(ci.index("pip install -r requirements-dev.txt"), ci.index("scripts/dev/ci_verify.sh"))
        self.assertRegex(ci, r'python-version:\s*"3\.12"')


if __name__ == "__main__":
    unittest.main()
