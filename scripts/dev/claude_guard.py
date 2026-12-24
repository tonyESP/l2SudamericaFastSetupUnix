#!/usr/bin/env python3
"""Claude Code PreToolUse guard (.claude/settings.json), turning two costly rules into hard stops:

  ban-safe   no Edit/Write/NotebookEdit into clients/ or prefixes/, and no shell write there (sed -i, perl -i,
             redirects, tee, rm, mv, touch, cp/rsync/install/ln as destination...). Reading them stays allowed. The
             two declared exceptions (catacomb map, D3DDrv.dll no-AGP) are applied by their own scripts.
  playing    while L2.exe runs, no in-place edit of scripts/l2_ctl.sh or scripts/lib/*: bash reads the script it is
             executing as it goes. Write a temp copy and `mv` it over (new inode) instead.

stdin: the hook JSON; stdout: a deny decision, or nothing to allow. A best-effort seatbelt for the common commands,
not a sandbox (a Python one-liner that writes a file is not parsed).
"""
import json
import os
import re
import shlex
import sys
from typing import Callable, Iterable, List, Optional, Union

BAN_SAFE = ("Ban-safe: no se escribe en clients/ ni prefixes/ (AGENTS.md §4.1). Las dos excepciones declaradas "
            "las aplican sus scripts (qol_overlay.py, l2_updater.py); leer sí está permitido.")
PLAYING = ("Partida abierta (L2.exe): bash está ejecutando {path} y editarlo en sitio puede romper la sesión. "
           "Escribe una copia temporal y sustitúyela con mv (nuevo inode).")

_HEREDOC = re.compile(r"<<(-?)\s*(['\"]?)([A-Za-z_][A-Za-z0-9_]*)\2[^\n]*\n")
_SEGMENT = re.compile(r"&&|\|\||[;|\n]")
_REDIRECT = re.compile(r"(?<![0-9&])>>?\s*(['\"]?)([^\s;&|'\"]+)\1")
_ANY_ARG = {"rm", "tee", "touch", "truncate", "chmod", "chown", "mv"}
_LAST_ARG = {"cp", "install", "rsync", "ln"}
_IN_PLACE = {"tee", "truncate", "cp", "install", "rsync"}  # rewrite the file's own inode (mv does not)
GameRunning = Union[bool, Callable[[], bool]]


def game_running(proc_root: str = "/proc") -> bool:
    """True if a process whose argv[0] is L2.exe exists (a command that only mentions L2.exe does not count)."""
    try:
        pids = [p for p in os.listdir(proc_root) if p.isdigit()]
    except OSError:
        return False
    for pid in pids:
        try:
            with open(os.path.join(proc_root, pid, "cmdline"), "rb") as f:
                argv0 = f.read().split(b"\0", 1)[0].decode("utf-8", "replace")
        except OSError:
            continue
        if os.path.basename(argv0.replace("\\", "/")).lower() == "l2.exe":
            return True
    return False


def _rel(path: str, root: str) -> str:
    path = path.strip().strip("'\"")
    if os.path.isabs(path):
        path = os.path.relpath(os.path.normpath(path), root)
    path = os.path.normpath(path)
    return path.replace(os.sep, "/")


def _protected(rel: str) -> bool:
    return rel.startswith(("clients/", "prefixes/")) or rel in ("clients", "prefixes")


def _launcher(rel: str) -> bool:
    return rel == "scripts/l2_ctl.sh" or rel.startswith("scripts/lib/")


def _words(segment: str) -> List[str]:
    try:
        return shlex.split(segment, comments=False)
    except ValueError:
        return segment.split()


def _write_targets(words: List[str]) -> Iterable[tuple]:
    """(path, in_place) for the files a simple command writes."""
    while words and (re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", words[0]) or words[0] in ("sudo", "env", "command")):
        words = words[1:]
    if not words:
        return []
    cmd, args = os.path.basename(words[0]), words[1:]
    plain = [a for a in args if not a.startswith("-")]
    if cmd == "sed" and any(a == "-i" or a.startswith(("-i", "--in-place")) for a in args):
        return [(a, True) for a in plain[1:]]
    if cmd == "perl" and any(a.startswith("-") and not a.startswith("--") and "i" in a for a in args):
        return [(a, True) for a in plain[1:]]
    if cmd == "dd":
        return [(a[3:], True) for a in args if a.startswith("of=")]
    if cmd in _ANY_ARG:
        return [(a, cmd in _IN_PLACE) for a in plain]
    if cmd in _LAST_ARG and plain:
        return [(plain[-1], cmd in _IN_PLACE)]
    return []


def strip_heredocs(command: str) -> str:
    """Drop heredoc bodies (text fed to a command, not commands); the line that opens one is kept."""
    out, pos = [], 0
    while True:
        m = _HEREDOC.search(command, pos)
        if not m:
            out.append(command[pos:])
            return "".join(out)
        out.append(command[pos:m.end()])
        end = re.compile(r"^" + ("\t*" if m.group(1) else "") + re.escape(m.group(3)) + r"$", re.M).search(command, m.end())
        pos = end.end() if end else len(command)


def _check(rel: str, in_place: bool, running: Callable[[], bool]) -> Optional[str]:
    if _protected(rel):
        return BAN_SAFE
    if in_place and _launcher(rel) and running():
        return PLAYING.format(path=rel)
    return None


def decide(call: dict, root: str, game_running: GameRunning) -> Optional[str]:
    """The reason to deny this tool call, or None to let it through."""
    running: Callable[[], bool] = game_running if callable(game_running) else (lambda: bool(game_running))
    tool = call.get("tool_name", "")
    tin = call.get("tool_input") or {}
    if tool in ("Edit", "Write", "MultiEdit", "NotebookEdit"):
        path = tin.get("file_path") or tin.get("notebook_path") or ""
        return _check(_rel(path, root), True, running) if path else None
    if tool == "Bash":
        for segment in _SEGMENT.split(strip_heredocs(tin.get("command", ""))):
            targets = [(m.group(2), True) for m in _REDIRECT.finditer(segment)]
            targets += list(_write_targets(_words(segment)))
            for path, in_place in targets:
                reason = _check(_rel(path, root), in_place, running)
                if reason:
                    return reason
    return None


def main() -> int:
    try:
        call = json.load(sys.stdin)
    except ValueError:
        return 0
    root = os.environ.get("CLAUDE_PROJECT_DIR") or os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
    reason = decide(call, root, lambda: game_running())
    if reason:
        print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                                 "permissionDecisionReason": reason}}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
