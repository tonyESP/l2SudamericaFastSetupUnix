#!/usr/bin/env python3
"""Quick loop for agents and people: the static checks and only the tests that the changed files touch.

  scripts/dev/check.py            changes against origin/main (commits, staged, unstaged and untracked)
  scripts/dev/check.py --list     print the plan without running it
  scripts/dev/check.py --files F  check these paths instead of the git changes

Tests are picked from their own source, so the map cannot drift: a test runs when it is the changed file, imports
the changed module, names the changed file, or (for launcher changes) loads the launcher through its harness.
It is a fast filter, not the verdict: before a push the full suite and scripts/dev/ci_replay.sh still run.
"""
import argparse
import os
import re
import subprocess
import sys
from typing import Dict, Iterable, List, Optional, Sequence

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import precommit  # noqa: E402

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
DOCS_GUARD = "test_architecture_index"
_LAUNCHER = re.compile(r"\b(LauncherTree|launcher_tree|launcher_source|l2_ctl\.sh)\b")


def _is_launcher(path: str) -> bool:
    return path == "scripts/l2_ctl.sh" or (path.startswith("scripts/lib/") and path.endswith(".sh"))


def _patterns(path: str) -> List["re.Pattern[str]"]:
    base = os.path.basename(path)
    pats = [re.compile(r"(?<![\w/.-])" + re.escape(base) + r"(?![\w-])"),
            re.compile(r"(?<![\w.-])" + re.escape(path) + r"(?![\w-])")]
    if base.endswith(".py"):
        pats.append(re.compile(r"\b(?:import|from)\s+" + re.escape(base[:-3]) + r"\b"))
    return pats


def select_tests(changed: Sequence[str], tests: Dict[str, str]) -> List[str]:
    """Names of the test modules (keys of `tests`, name -> source) that the changed paths call for, sorted."""
    picked = set()
    for path in changed:
        stem = os.path.splitext(os.path.basename(path))[0]
        if path.startswith("tests/") and stem.startswith("test_"):
            picked.add(stem)
        if path.startswith(precommit._DOCS_GUARD_PREFIXES) or path in precommit._DOCS_GUARD_FILES:
            picked.add(DOCS_GUARD)
        pats = _patterns(path)
        for name, source in tests.items():
            if name == stem:
                continue
            if any(p.search(source) for p in pats) or (_is_launcher(path) and _LAUNCHER.search(source)):
                picked.add(name)
    return sorted(picked)


def load_tests(root: str = ROOT) -> Dict[str, str]:
    out = {}
    tests_dir = os.path.join(root, "tests")
    for name in sorted(os.listdir(tests_dir)):
        if name.startswith("test_") and name.endswith(".py"):
            with open(os.path.join(tests_dir, name), encoding="utf-8", errors="replace") as f:
                out[name[:-3]] = f.read()
    return out


def _git_lines(*args: str) -> List[str]:
    res = subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True)
    return [ln for ln in res.stdout.splitlines() if ln] if res.returncode == 0 else []


def changed_files(base: str) -> List[str]:
    files = _git_lines("diff", "--name-only", f"{base}...HEAD") + _git_lines("diff", "--name-only", "HEAD") \
        + _git_lines("ls-files", "--others", "--exclude-standard")
    return sorted(set(files))


def plan(changed: Sequence[str], have=precommit._have, tests: Optional[Dict[str, str]] = None) -> List[List[str]]:
    existing = [p for p in changed if os.path.isfile(os.path.join(ROOT, p))]
    cmds = [c for c in precommit.plan_checks(existing, have, precommit.mypy_python(ROOT)) if "unittest" not in c]
    selected = select_tests(changed, load_tests() if tests is None else tests)
    if selected:
        cmds.append([sys.executable, "-m", "unittest", "-q", *(f"tests.{n}" for n in selected)])
    return cmds


def _orphans(changed: Iterable[str], cmds: Sequence[Sequence[str]]) -> List[str]:
    """Changed code that no selected test names: the suite is the only net for it."""
    ran = " ".join(" ".join(c) for c in cmds)
    tests = load_tests()
    return [p for p in changed if p.startswith(("scripts/", "tests/")) and p.endswith((".py", ".sh"))
            and not os.path.basename(p).startswith("test_")
            and not any(n in ran for n in select_tests([p], tests) if n != DOCS_GUARD)]


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--list", action="store_true", help="print the plan, run nothing")
    ap.add_argument("--files", nargs="+", help="paths relative to the repo root, instead of the git changes")
    ap.add_argument("--base", default="origin/main", help="branch the commits are compared with (origin/main)")
    args = ap.parse_args(argv)
    changed = args.files or changed_files(args.base)
    if not changed:
        print("[check] sin cambios.")
        return 0
    wanted = plan(changed, have=lambda tool: True)
    cmds = plan(changed)
    skipped = [t for t in ("shellcheck", "mypy") if any(t in " ".join(c) for c in wanted) and not precommit._have(t)]
    print(f"[check] {len(changed)} archivo(s) cambiado(s).", flush=True)
    for tool in skipped:
        print(f"[check] {tool} no está instalado: se salta (scripts/dev/setup_venv.sh / el CI lo ejecuta).")
    for path in _orphans(changed, cmds):
        print(f"[check] ningún test nombra {path}: cúbrelo o corre la suite completa.")
    sys.stdout.flush()
    if args.list:
        for cmd in cmds:
            print("  " + " ".join(cmd))
        return 0
    failed = [" ".join(cmd) for cmd in cmds if subprocess.run(cmd, cwd=ROOT).returncode != 0]
    if failed:
        print("[check] fallaron:", *failed, sep="\n  ", file=sys.stderr)
        return 1
    print("[check] OK. Antes de un push: suite completa y scripts/dev/ci_replay.sh.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
