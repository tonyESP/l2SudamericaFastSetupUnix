#!/usr/bin/env python3
"""Mutation testing with cosmic-ray: do the tests notice when the logic changes?

  scripts/dev/mutation.py                      the default pure-logic modules (DEFAULT_MODULES)
  scripts/dev/mutation.py scripts/l2config.py  these modules
  scripts/dev/mutation.py --list               print the plan (module -> tests), run nothing
  scripts/dev/mutation.py -j 4 --diffs         4 modules at a time; show the diff of each surviving mutant

Each module runs in its own throwaway copy of the repo's files in git (cosmic-ray edits the source in place; never the
game, data or private files), so the working tree is never touched and the game can keep running. The slowest modules
start first, and a module whose tests fail without any mutant is reported without losing the others. The tests of a module are the ones that import or name
it (scripts/dev/check.py). A surviving mutant is a change to the logic that no test caught: a missing assertion, or an
equivalent mutant (same behaviour) to leave alone. On demand, not in CI: a module costs minutes. Needs the venv from
scripts/dev/setup_venv.sh (cosmic-ray pinned in requirements-mutation.txt).
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Callable, Dict, Iterable, List, Optional, Sequence, Tuple

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import check  # noqa: E402

ROOT = check.ROOT
# pure logic with direct unit tests: where a weak assertion hides a real bug
DEFAULT_MODULES = [
    "scripts/l2items/protocol.py",
    "scripts/l2items/tracker.py",
    "scripts/l2items/craft.py",
    "scripts/l2items/watch.py",
    "scripts/l2items/views.py",
    "scripts/l2items/store.py",
    "scripts/l2items/catalog.py",
    "scripts/l2items/tcpflow.py",
    "scripts/l2config.py",
]
NEVER_COPIED = ("data/", "clients/", "prefixes/", "downloads/", "tools/", "logs/", "captures/")
NEVER_COPIED_FILES = (".env",)


class MutationError(Exception):
    pass


@dataclass(frozen=True)
class Survivor:
    line: int
    operator: str
    diff: str


@dataclass
class Summary:
    module: str
    killed: int = 0
    survived: int = 0
    incompetent: int = 0  # the mutant does not even import: says nothing about the tests
    timeouts: int = 0
    pending: int = 0
    survivors: List[Survivor] = field(default_factory=list)

    @property
    def survival(self) -> float:
        judged = self.killed + self.timeouts + self.survived
        return self.survived / judged if judged else 0.0


def tests_for(module: str, tests: Dict[str, str]) -> List[str]:
    picked = [t for t in check.select_tests([module], tests) if t != check.DOCS_GUARD]
    if not picked:
        raise MutationError(f"{module}: ningún test lo importa ni lo nombra; todos sus mutantes sobrevivirían")
    return picked


def config_text(module: str, tests: Sequence[str], python: str, timeout: float) -> str:
    command = " ".join([python, "-m", "unittest", "-q", *(f"tests.{t}" for t in tests)])
    return (
        "[cosmic-ray]\n"
        f'module-path = "{module}"\n'
        f"timeout = {timeout}\n"
        "excluded-modules = []\n"
        f'test-command = "{command}"\n'
        "\n"
        "[cosmic-ray.distributor]\n"
        'name = "local"\n'
    )


def copy_list(files: Iterable[str]) -> List[str]:
    return [f for f in files if not f.startswith(NEVER_COPIED) and os.path.basename(f) not in NEVER_COPIED_FILES]


def tracked(root: str = ROOT) -> List[str]:
    out = subprocess.run(["git", "ls-files", "-co", "--exclude-standard"],
                         cwd=root, capture_output=True, text=True, check=True)
    return copy_list(p for p in out.stdout.splitlines() if p and os.path.isfile(os.path.join(root, p)))


def by_cost(plan: Sequence[Tuple[str, List[str]]], tests: Dict[str, str]) -> List[Tuple[str, List[str]]]:
    """Slowest first (by the size of their tests), so no long module is left running alone at the end."""
    return sorted(plan, key=lambda mt: -sum(len(tests.get(t, "")) for t in mt[1]))


def run_all(plan: Sequence[Tuple[str, List[str]]], run: Callable[[str, List[str]], "Summary"],
            jobs: int) -> Tuple[List["Summary"], List[str]]:
    """Run every module; a failing one becomes an error line and the others still report."""
    summaries: List[Summary] = []
    errors: List[str] = []
    with ThreadPoolExecutor(max_workers=max(1, jobs)) as pool:
        futures = [(m, pool.submit(run, m, t)) for m, t in plan]
        for module, fut in futures:
            try:
                summaries.append(fut.result())
            except (MutationError, subprocess.CalledProcessError) as exc:
                errors.append(f"{module}: {exc}")
    return summaries, errors


def copy_tree(root: str, files: Iterable[str], dest: str) -> None:
    for rel in files:
        target = os.path.join(dest, rel)
        os.makedirs(os.path.dirname(target), exist_ok=True)
        shutil.copy2(os.path.join(root, rel), target)


def summarise(module: str, dump_lines: Iterable[str]) -> Summary:
    s = Summary(module)
    for line in dump_lines:
        if not line.strip():
            continue
        item, result = json.loads(line)
        if result is None:
            s.pending += 1
            continue
        mutation = item["mutations"][0]
        if result.get("worker_outcome") == "timeout":
            s.timeouts += 1
        elif result.get("test_outcome") == "killed":
            s.killed += 1
        elif result.get("test_outcome") == "incompetent":
            s.incompetent += 1
        elif result.get("test_outcome") == "survived":
            s.survived += 1
            s.survivors.append(Survivor(mutation["start_pos"][0], mutation["operator_name"].split("/")[-1],
                                        result.get("diff") or ""))
    s.survivors.sort(key=lambda m: (m.line, m.operator))
    return s


def report(summaries: Sequence[Summary], diffs: bool) -> str:
    out = ["mutantes  muertos  vivos  inútiles  pendientes  supervivencia  módulo"]
    for s in summaries:
        total = s.killed + s.timeouts + s.survived + s.incompetent + s.pending
        out.append(f"{total:8}  {s.killed + s.timeouts:7}  {s.survived:5}  {s.incompetent:8}  {s.pending:10}"
                   f"  {round(s.survival * 100):11} %  {s.module}")
    for s in summaries:
        for m in s.survivors:
            out.append(f"{s.module}:{m.line} {m.operator}")
            if diffs:
                out.append(m.diff.rstrip())
    return "\n".join(out) + "\n"


def over_threshold(summaries: Sequence[Summary], max_survival: Optional[float]) -> List[str]:
    if max_survival is None:
        return []
    return [s.module for s in summaries if s.survival * 100 > max_survival]


def run_module(module: str, tests: Sequence[str], python: str, timeout: float, keep: bool) -> Summary:
    work = tempfile.mkdtemp(prefix="l2-mutation-")
    try:
        copy_tree(ROOT, tracked(), work)
        with open(os.path.join(work, "cr.toml"), "w", encoding="utf-8") as f:
            f.write(config_text(module, tests, python, timeout))
        cr = [python, "-m", "cosmic_ray.cli"]
        env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
        subprocess.run([*cr, "init", "cr.toml", "s.sqlite"], cwd=work, env=env, check=True, capture_output=True)
        base = subprocess.run([*cr, "baseline", "cr.toml"], cwd=work, env=env, capture_output=True, text=True)
        if base.returncode != 0:
            raise MutationError(f"{module}: los tests fallan sin mutar nada; arréglalos antes\n{base.stdout}{base.stderr}")
        subprocess.run([*cr, "exec", "cr.toml", "s.sqlite"], cwd=work, env=env, check=True, capture_output=True)
        dump = subprocess.run([*cr, "dump", "s.sqlite"], cwd=work, env=env, check=True, capture_output=True, text=True)
        return summarise(module, dump.stdout.splitlines())
    finally:
        if keep:
            print(f"[mutation] copia conservada: {work}", file=sys.stderr)
        else:
            shutil.rmtree(work, ignore_errors=True)


def _has_cosmic_ray(python: str) -> bool:
    return subprocess.run([python, "-c", "import cosmic_ray.cli"], capture_output=True).returncode == 0


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("modules", nargs="*", help="paths relative to the repo root (default: DEFAULT_MODULES)")
    ap.add_argument("--list", action="store_true", help="print module -> tests and run nothing")
    ap.add_argument("-j", "--jobs", type=int, default=max(1, min(4, (os.cpu_count() or 2) // 2)))
    ap.add_argument("--timeout", type=float, default=60.0, help="seconds per mutant before it counts as killed")
    ap.add_argument("--diffs", action="store_true", help="print the diff of every surviving mutant")
    ap.add_argument("--max-survival", type=float, default=None, help="fail when a module's survival %% is above this")
    ap.add_argument("--keep", action="store_true", help="keep the throwaway copies (to inspect cosmic-ray's session)")
    ap.add_argument("--python", default=os.path.join(ROOT, ".venv", "bin", "python"))
    args = ap.parse_args(argv)

    modules = args.modules or DEFAULT_MODULES
    all_tests = check.load_tests()
    try:
        plan = [(m, tests_for(m, all_tests)) for m in modules]
    except MutationError as exc:
        print(f"[mutation] {exc}", file=sys.stderr)
        return 2
    if args.list:
        for m, tests in plan:
            print(f"{m}: {' '.join(tests)}")
        return 0
    if not _has_cosmic_ray(args.python):
        print(f"[mutation] {args.python} no tiene cosmic-ray: scripts/dev/setup_venv.sh", file=sys.stderr)
        return 2

    def run(module: str, tests: List[str]) -> Summary:
        return run_module(module, tests, args.python, args.timeout, args.keep)

    summaries, errors = run_all(by_cost(plan, all_tests), run, args.jobs)
    sys.stdout.write(report(summaries, args.diffs))
    for err in errors:
        print(f"[mutation] {err}", file=sys.stderr)
    if errors:
        return 2
    failed = over_threshold(summaries, args.max_survival)
    if failed:
        print(f"[mutation] supervivencia por encima de {args.max_survival} %: {' '.join(failed)}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
