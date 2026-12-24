#!/usr/bin/env python3
"""Idempotent, atomic, EOL-preserving patcher for Lineage 2 Option.ini.

Always enforces the Unreal 2.5 crash-guards under [Video]. Optionally enforces a
per-profile declarative baseline (``option_overrides`` in config/servers.json), which
undoes the client's own in-world rewrites of Option.ini (e.g. the Options window
snapping [ClippingRange] back to slider-representable values).
"""

import argparse
import os
import re
import sys
import tempfile
from typing import Dict, List, Mapping, Optional, Sequence, Tuple

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import l2config  # noqa: E402

CRASH_GUARDS: List[Tuple[str, str]] = [
    ("UseAGP", "False"),
    ("GPUAnimation", "False"),
    ("PostProc", "0"),
    ("StartupFullScreen", "False"),
]

Overrides = Mapping[str, Mapping[str, str]]

_KEY_RE = re.compile(r"^(\s*)([A-Za-z0-9_]+)(\s*=\s*)(.*)$")
_SECTION_RE = re.compile(r"^\s*\[([^\]]+)\]\s*$")
_GUARD_KEYS = {k.lower() for k, _ in CRASH_GUARDS}


def _build_plan(overrides: Optional[Overrides]) -> Dict[str, Dict[str, Tuple[str, str, str]]]:
    """Return {section_lower: {key_lower: (SectionName, KeyName, value)}}; guards always win."""
    plan: Dict[str, Dict[str, Tuple[str, str, str]]] = {}
    for sec, keys in (overrides or {}).items():
        for k, v in keys.items():
            if sec.lower() == "video" and k.lower() in _GUARD_KEYS:
                raise ValueError(f"option_overrides cannot modify crash-guard [{sec}] {k}")
            plan.setdefault(sec.lower(), {})[k.lower()] = (sec, k, str(v))
    video = plan.setdefault("video", {})
    for k, v in CRASH_GUARDS:
        video[k.lower()] = ("Video", k, v)
    return plan


def adjust_overrides(overrides: Optional[Overrides], skip_sections: Sequence[str] = (),
                     sets: Sequence[str] = ()) -> Dict[str, Dict[str, str]]:
    """One-variable A/B on top of a profile baseline (input not mutated).

    ``skip_sections``: sections left to the client (case-insensitive). ``sets``: ``Section.Key=Value`` items that
    replace (case-insensitive) or add a key. Crash-guards can't be set: ValueError, like in option_overrides."""
    skip = {x.lower() for x in skip_sections}
    out: Dict[str, Dict[str, str]] = {sec: dict(keys) for sec, keys in (overrides or {}).items()
                                      if sec.lower() not in skip}
    for item in sets:
        mt = re.fullmatch(r"\s*([A-Za-z0-9_]+)\.([A-Za-z0-9_]+)\s*=(.*)", item)
        if not mt:
            raise ValueError(f"--set espera Seccion.Clave=Valor: {item!r}")
        sec, key, val = mt.group(1), mt.group(2), mt.group(3).strip()
        if sec.lower() == "video" and key.lower() in _GUARD_KEYS:
            raise ValueError(f"cannot modify crash-guard [{sec}] {key}")
        sec_name = next((x for x in out if x.lower() == sec.lower()), sec)
        keys = out.setdefault(sec_name, {})
        keys[next((k for k in keys if k.lower() == key.lower()), key)] = val
    return out


def patch_option_ini(path: str, overrides: Optional[Overrides] = None) -> bool:
    """Upsert crash-guards and optional overrides, preserving CRLF/LF. Returns True if changed."""
    plan = _build_plan(overrides)

    with open(path, "rb") as f:
        raw = f.read()

    eol = "\r\n" if b"\r\n" in raw else "\n"
    text = raw.decode("utf-8", errors="surrogateescape")
    lines = text.splitlines()

    found: Dict[str, set] = {s: set() for s in plan}
    section_end: Dict[str, int] = {}  # section_lower -> index in new_lines after its last line
    current: Optional[str] = None

    new_lines: List[str] = []
    for line in lines:
        sec_m = _SECTION_RE.match(line)
        if sec_m:
            current = sec_m.group(1).strip().lower()
            new_lines.append(line)
            if current in plan and current not in section_end:
                section_end[current] = len(new_lines)
            continue

        if current in plan:
            key_m = _KEY_RE.match(line)
            if key_m:
                k_low = key_m.group(2).lower()
                if k_low in plan[current]:
                    _, canon_k, target_v = plan[current][k_low]
                    new_lines.append(f"{canon_k}={target_v}")
                    found[current].add(k_low)
                    section_end[current] = len(new_lines)
                    continue
            new_lines.append(line)
            if line.strip():
                section_end[current] = len(new_lines)
            continue
        new_lines.append(line)

    # Insert missing keys at the end of existing sections (bottom-up keeps indices valid).
    inserts: List[Tuple[int, List[str]]] = []
    appended: List[str] = []
    for sec_low, keys in plan.items():
        missing = [f"{canon_k}={v}" for k_low, (_, canon_k, v) in keys.items() if k_low not in found[sec_low]]
        if not missing:
            continue
        if sec_low in section_end:
            inserts.append((section_end[sec_low], missing))
        else:
            sec_name = next(iter(keys.values()))[0]
            appended.append(f"[{sec_name}]")
            appended.extend(missing)
    for idx, block in sorted(inserts, key=lambda t: t[0], reverse=True):
        new_lines[idx:idx] = block
    if appended:
        if new_lines and new_lines[-1] != "":
            new_lines.append("")
        new_lines.extend(appended)

    trailing = eol if (text.endswith("\r\n") or text.endswith("\n") or appended) else ""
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


def load_server_overrides(servers_json: str, server_id: str, mode: str = "") -> Overrides:
    """``option_overrides`` of a profile, or of its launch mode when the mode declares them (servers.json "modes").

    Raises KeyError if the profile or the mode is unknown."""
    return l2config.resolve(l2config.load(servers_json), server_id, mode)["option_overrides"]


def main(argv: List[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("ini", help="Path to Option.ini")
    parser.add_argument("--servers-json", help="config/servers.json with per-profile option_overrides")
    parser.add_argument("--server", help="Server/profile id whose option_overrides are enforced")
    parser.add_argument("--mode", default="", help="Launch mode (servers.json modes) whose option_overrides win")
    parser.add_argument("--skip-section", action="append", default=[],
                        help="A/B: leave this override section to the client (repeatable)")
    parser.add_argument("--set", action="append", default=[], metavar="SECTION.KEY=VALUE",
                        help="A/B: replace or add one override key (repeatable; crash-guards refused)")
    args = parser.parse_args(argv[1:])

    overrides: Overrides = {}
    if args.server:
        if not args.servers_json:
            parser.error("--server requires --servers-json")
        try:
            overrides = load_server_overrides(args.servers_json, args.server, args.mode)
        except KeyError:
            print(f"[patch_option_ini] unknown server id or mode: {args.server} {args.mode}".rstrip(), file=sys.stderr)
            return 2
        except l2config.ConfigError as exc:
            print(f"[patch_option_ini] config/servers.json no válido: {exc}", file=sys.stderr)
            return 2
    try:
        if args.skip_section or args.set:
            overrides = adjust_overrides(overrides, args.skip_section, args.set)
            print(f"[patch_option_ini] A/B: sin {args.skip_section or '—'}, cambios {args.set or '—'}")
        changed = patch_option_ini(args.ini, overrides)
    except ValueError as exc:
        print(f"[patch_option_ini] {exc}", file=sys.stderr)
        return 3
    if changed and overrides:
        applied = ", ".join(f"[{s}] {', '.join(k)}" for s, k in overrides.items())
        print(f"[patch_option_ini] baseline visual restaurado: {applied}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
