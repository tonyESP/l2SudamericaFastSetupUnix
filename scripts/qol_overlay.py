#!/usr/bin/env python3
"""QoL overlay: client files a profile deliberately replaces (the catacomb/necropolis map), declared in servers.json.

    "qol_overlay": {"source": "downloads/<pack>", "files": {"systextures\\L2Font-e.utx": "<MD5>", ...}}

Each file is pinned by MD5 and taken from the pack (or, if the pack is gone, from any client that holds the exact
file). The official file is kept once as <name>.official, so the overlay can be undone. The official updater skips
exactly these paths (preserved()). Executables, DLLs and the protected files can never be declared.

  qol_overlay.py apply <profile> [--servers-json F] [--project-root D]   install what is missing; rc 1 if impossible
  qol_overlay.py check <profile> [...]                                   rc 1 if any declared file differs
"""
import argparse
import glob
import json
import os
import re
import sys
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Set

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from l2paths import atomic_mirror_file, file_md5, norm_rel, resolve_case_insensitive  # noqa: E402

PROTECTED = {"system\\l2.exe", "system\\l2.ini", "system\\cliext.dll"}
FORBIDDEN_EXT = (".exe", ".dll")
_MD5_RE = re.compile(r"^[0-9A-F]{32}$")


@dataclass(frozen=True)
class Overlay:
    client_dir: str  # relative to the project root
    source: str  # relative to the project root
    files: Dict[str, str] = field(default_factory=dict)  # Windows-style relative path -> MD5 (upper case)

    def preserved(self) -> Set[str]:
        return {norm_rel(p) for p in self.files}


@dataclass
class Report:
    ok: List[str] = field(default_factory=list)
    installed: List[str] = field(default_factory=list)
    missing: List[str] = field(default_factory=list)


def parse(srv: dict) -> Optional[Overlay]:
    """The profile's overlay, validated; None when it declares none."""
    spec = srv.get("qol_overlay")
    if not spec:
        return None
    files: Dict[str, str] = {}
    for rel, digest in spec.get("files", {}).items():
        norm = norm_rel(rel)  # raises on traversal / absolute paths
        if norm in PROTECTED or norm.endswith(FORBIDDEN_EXT):
            raise ValueError(f"qol_overlay no puede reemplazar {rel}")
        if not _MD5_RE.match(str(digest).upper()):
            raise ValueError(f"MD5 inválido para {rel}: {digest!r}")
        files[rel] = str(digest).upper()
    return Overlay(client_dir=srv["client_dir"], source=spec.get("source", ""), files=files)


def load(servers_json: str, profile: str) -> Optional[Overlay]:
    with open(servers_json, encoding="utf-8") as f:
        servers = json.load(f).get("servers", {})
    if profile not in servers:
        raise KeyError(profile)
    return parse(servers[profile])


def _find_source(project_root: str, overlay: Overlay, rel: str, digest: str) -> Optional[str]:
    candidates = []
    if overlay.source:
        candidates.append(resolve_case_insensitive(os.path.join(project_root, overlay.source), rel))
    for client in sorted(glob.glob(os.path.join(project_root, "clients", "*"))):
        candidates.append(resolve_case_insensitive(client, rel))
    for path in candidates:
        if os.path.isfile(path) and file_md5(path) == digest:
            return path
    return None


def apply(overlay: Optional[Overlay], project_root: str, dry_run: bool = False) -> Report:
    report = Report()
    if overlay is None:
        return report
    client = os.path.join(project_root, overlay.client_dir)
    for rel, digest in sorted(overlay.files.items()):
        target = resolve_case_insensitive(client, rel)
        if os.path.isfile(target) and file_md5(target) == digest:
            report.ok.append(rel)
            continue
        src = None if dry_run else _find_source(project_root, overlay, rel, digest)
        if src is None:
            report.missing.append(rel)
            continue
        if os.path.isfile(target) and not os.path.exists(target + ".official"):
            atomic_mirror_file(target, target + ".official", allow_hardlink=False)
        atomic_mirror_file(src, target, allow_hardlink=False)
        report.installed.append(rel)
    return report


def main(argv: Optional[List[str]] = None) -> int:
    here = os.path.dirname(os.path.abspath(__file__))
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("cmd", choices=("apply", "check"))
    parser.add_argument("profile")
    parser.add_argument("--servers-json", default=os.path.join(here, "..", "config", "servers.json"))
    parser.add_argument("--project-root", default=os.path.join(here, ".."))
    args = parser.parse_args(argv)
    try:
        overlay = load(args.servers_json, args.profile)
    except KeyError:
        print(f"perfil desconocido: {args.profile}", file=sys.stderr)
        return 2
    except ValueError as exc:
        print(f"qol_overlay inválido: {exc}", file=sys.stderr)
        return 2
    report = apply(overlay, args.project_root, dry_run=args.cmd == "check")
    for rel in report.installed:
        print(f"QoL instalado: {rel}")
    for rel in report.missing:
        verb = "distinto del declarado" if args.cmd == "check" else "sin fuente con el MD5 declarado"
        print(f"QoL {verb}: {rel}", file=sys.stderr)
    return 1 if report.missing else 0


if __name__ == "__main__":
    sys.exit(main())
