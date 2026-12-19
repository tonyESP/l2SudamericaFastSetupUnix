#!/usr/bin/env python3
"""Idempotent, atomic, EOL-preserving crash-guard patcher for Lineage 2 Option.ini."""

import os
import re
import sys
import tempfile
from typing import List, Tuple

CRASH_GUARDS: List[Tuple[str, str]] = [
    ("UseAGP", "False"),
    ("GPUAnimation", "False"),
    ("PostProc", "0"),
    ("StartupFullScreen", "False"),
]

_KEY_RE = re.compile(r"^(\s*)([A-Za-z0-9_]+)(\s*=\s*)(.*)$")
_SECTION_RE = re.compile(r"^\s*\[([^\]]+)\]\s*$")


def patch_option_ini(path: str) -> bool:
    """Upsert Unreal 2.5 crash-guard keys under [Video], preserving CRLF or LF line endings."""
    with open(path, "rb") as f:
        raw = f.read()

    eol = "\r\n" if b"\r\n" in raw else "\n"
    text = raw.decode("utf-8", errors="surrogateescape")
    lines = text.splitlines()

    guard_map = {k.lower(): (k, v) for k, v in CRASH_GUARDS}
    found: set[str] = set()
    video_idx = -1
    next_section_idx = len(lines)
    in_video = False

    new_lines: List[str] = []
    for line in lines:
        sec_m = _SECTION_RE.match(line)
        if sec_m:
            sec_name = sec_m.group(1).strip().lower()
            if in_video and next_section_idx == len(lines):
                next_section_idx = len(new_lines)
            in_video = sec_name == "video"
            if in_video and video_idx == -1:
                video_idx = len(new_lines)
            new_lines.append(line)
            continue

        if in_video:
            key_m = _KEY_RE.match(line)
            if key_m:
                k_low = key_m.group(2).lower()
                if k_low in guard_map:
                    canon_k, target_v = guard_map[k_low]
                    new_lines.append(f"{canon_k}={target_v}")
                    found.add(k_low)
                    continue
        new_lines.append(line)

    missing = [f"{k}={v}" for k, v in CRASH_GUARDS if k.lower() not in found]
    if missing:
        if video_idx == -1:
            if new_lines and new_lines[-1] != "":
                new_lines.append("")
            new_lines.append("[Video]")
            new_lines.extend(missing)
        else:
            insert_at = next_section_idx if next_section_idx > video_idx else len(new_lines)
            new_lines[insert_at:insert_at] = missing

    trailing = eol if (text.endswith("\r\n") or text.endswith("\n")) else ""
    out_bytes = (eol.join(new_lines) + trailing).encode("utf-8", errors="surrogateescape")
    if out_bytes == raw:
        return False

    parent = os.path.dirname(os.path.abspath(path))
    fd, tmp_path = tempfile.mkstemp(prefix=".optini_", dir=parent)
    try:
        with os.fdopen(fd, "wb") as out:
            out.write(out_bytes)
        os.chmod(tmp_path, 0o644)
        os.replace(tmp_path, path)
    except Exception:
        if os.path.exists(tmp_path):
            os.unlink(tmp_path)
        raise
    return True


def main(argv: List[str]) -> int:
    if len(argv) < 2:
        print(f"Usage: {argv[0]} <Option.ini>", file=sys.stderr)
        return 1
    patch_option_ini(argv[1])
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
