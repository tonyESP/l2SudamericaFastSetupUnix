#!/usr/bin/env python3
"""Git hooks shared by every agent and person working on this repo (git config core.hooksPath scripts/dev/git-hooks).

  pre-commit   refuses client/prefix/data files, archives, logs and keys; then runs the cheap checks the staged
               files call for: bash -n and ShellCheck on shell scripts, mypy on scripts/*.py, the docs guard
               (tests.test_architecture_index) when docs, scripts or tests change, l2config validate on servers.json.
               A tool that is not installed is skipped with a note (CI runs everything).
  commit-msg   short direct subjects: no feat:/fix: prefixes and no Co-Authored-By trailer (AGENTS.md §4.4).

The full verification stays in scripts/dev/ci_verify.sh; this only catches the common slips seconds before a commit.
"""
import importlib.util
import os
import re
import shutil
import subprocess
import sys
from typing import Callable, List, Optional, Sequence

FORBIDDEN_DIRS = ("clients/", "prefixes/", "downloads/", "data/", "tools/lsfg_vk/")
FORBIDDEN_EXTS = (".zip", ".7z", ".rar", ".tar.gz", ".tar.xz", ".tgz", ".iso", ".log", ".so", ".key", ".pem")
_CONVENTIONAL = re.compile(r"^(feat|fix|chore|docs|refactor|tests?|style|perf|ci|build|revert)(\([^)]*\))?!?:\s",
                           re.I)
_DOCS_GUARD_PREFIXES = ("scripts/", "tests/", "docs/", ".agents/")
_DOCS_GUARD_FILES = ("AGENTS.md", "CLAUDE.md", ".cursorrules", "README.md")


def forbidden(paths: Sequence[str]) -> List[str]:
    """Paths that must never be committed (AGENTS.md §4.4), in the order given."""
    out = []
    for p in paths:
        base = os.path.basename(p)
        if base == ".gitkeep":
            continue
        if p.startswith(FORBIDDEN_DIRS) or base == ".env" or p.lower().endswith(FORBIDDEN_EXTS):
            out.append(p)
    return out


def message_problems(message: str) -> List[str]:
    lines = [ln for ln in message.splitlines() if not ln.startswith("#")]
    subject = next((ln.strip() for ln in lines if ln.strip()), "")
    problems = []
    if not subject:
        problems.append("mensaje vacío")
    elif _CONVENTIONAL.match(subject):
        problems.append(f"asunto sin prefijos tipo feat:/fix: — «{subject}»")
    if any(ln.lower().startswith("co-authored-by:") for ln in lines):
        problems.append("sin líneas Co-Authored-By")
    return problems


def plan_checks(existing: Sequence[str], have: Callable[[str], bool],
                mypy_python: Optional[str] = None) -> List[List[str]]:
    """Commands for the staged files that still exist, in a fixed order; tools that `have` denies are left out.
    mypy runs with `mypy_python` (the project .venv when there is one, see mypy_python())."""
    shell = [p for p in existing if p.endswith(".sh") or p == "quick_setup.sh"]
    plan: List[List[str]] = [["bash", "-n", p] for p in shell]
    if shell and have("shellcheck"):
        plan.append(["shellcheck", "--severity=error", *shell])
    if any(p.startswith("scripts/") and p.endswith(".py") for p in existing) and have("mypy"):
        plan.append([mypy_python or sys.executable, "-m", "mypy"])
    if any(p.startswith(_DOCS_GUARD_PREFIXES) or p in _DOCS_GUARD_FILES for p in existing):
        plan.append([sys.executable, "-m", "unittest", "-q", "tests.test_architecture_index"])
    if "config/servers.json" in existing:
        plan.append([sys.executable, "scripts/l2config.py", "validate"])
    return plan


def mypy_python(root: str) -> Optional[str]:
    """The interpreter that has mypy: the project venv (scripts/dev/setup_venv.sh) first, then this python."""
    venv = os.path.join(root, ".venv", "bin")
    if os.access(os.path.join(venv, "mypy"), os.X_OK) and os.access(os.path.join(venv, "python"), os.X_OK):
        return os.path.join(venv, "python")
    return sys.executable if importlib.util.find_spec("mypy") is not None else None


def _have(tool: str) -> bool:
    if tool == "mypy":
        return mypy_python(os.getcwd()) is not None
    return shutil.which(tool) is not None


def _staged() -> List[str]:
    out = subprocess.run(["git", "diff", "--cached", "--name-only", "--diff-filter=ACMR", "-z"],
                         capture_output=True, text=True, check=True).stdout
    return [p for p in out.split("\0") if p]


def pre_commit() -> int:
    staged = _staged()
    bad = forbidden(staged)
    if bad:
        print("[pre-commit] archivos que nunca se commitean (AGENTS.md §4.4):", *bad, sep="\n  ", file=sys.stderr)
        return 1
    existing = [p for p in staged if os.path.isfile(p)]
    wanted = " ".join(" ".join(cmd) for cmd in plan_checks(existing, lambda tool: True))
    for tool in ("shellcheck", "mypy"):
        if tool in wanted and not _have(tool):
            print(f"[pre-commit] {tool} no está instalado: se salta (el CI lo ejecuta).", file=sys.stderr)
    failed = []
    for cmd in plan_checks(existing, _have, mypy_python(os.getcwd())):
        if subprocess.run(cmd).returncode != 0:
            failed.append(" ".join(cmd))
    if failed:
        print("[pre-commit] fallaron:", *failed, sep="\n  ", file=sys.stderr)
        return 1
    return 0


def commit_msg(path: str) -> int:
    with open(path, encoding="utf-8", errors="replace") as f:
        problems = message_problems(f.read())
    if problems:
        print("[commit-msg] estilo de commits (AGENTS.md §4.4):", *problems, sep="\n  ", file=sys.stderr)
        return 1
    return 0


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if args[:1] == ["pre-commit"]:
        return pre_commit()
    if args[:1] == ["commit-msg"] and len(args) == 2:
        return commit_msg(args[1])
    print("uso: precommit.py pre-commit | commit-msg <archivo>", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
