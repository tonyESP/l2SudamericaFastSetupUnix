#!/usr/bin/env python3
"""Launch modes on top of one client: resolve a profile + mode, and keep one Option.ini per mode.

A mode lives in config/servers.json "modes" and overlays the profile's keys (e.g. asedio turns vkBasalt off and
uses the siege templates; wined3d drops DXVK). A mode with option_template has its own Option.ini "slot": when the
slot changes, the active Option.ini is stored as Option.<old>.ini and Option.<new>.ini (or the template) takes its
place, so in-game changes in one mode never leak into the other. Profiles without a mode use slot "diario".

  run_modes.py config <servers.json> <profile> <mode|"">   one value per line, in CONFIG_FIELDS order
  run_modes.py option <system_dir> <slot> [--template F]    prints switched | unchanged | recovered | seeded
  run_modes.py get <servers.json> <profile> <mode|""> <field>  one value, by CONFIG_FIELDS name
  run_modes.py profiles <servers.json>                     one profile id per line
  run_modes.py active <system_dir>                         prints the slot Option.ini belongs to
"""
import argparse
import json
import os
import re
import shutil
import sys
from typing import Any, Dict, List, Mapping, Optional

MARKER = ".l2_option_mode"
DEFAULT_SLOT = "diario"
MODE_KEYS = ("description", "dxvk", "vkbasalt", "mangohud", "lsfg", "option_template", "dxvk_template",
             "option_overrides")
FLAGS = ("dxvk", "mangohud", "wine_esync", "wine_fsync", "nvidia_af_16x", "gamemode", "cpu_pinning",
         "tcp_nodelay", "ram_prewarm", "vkbasalt", "lsfg")
CONFIG_FIELDS = ("executable", "runner", "proxy_host", "proxy_port") + FLAGS + (
    "option_slot", "option_template", "dxvk_template")
_SLOT_RE = re.compile(r"^[a-z0-9_-]+$")


def resolve(srv: Mapping[str, Any], modes: Mapping[str, Mapping[str, Any]], mode: str) -> Dict[str, Any]:
    """Profile settings with the mode's keys on top; KeyError for an unknown mode."""
    out = dict(srv)
    if mode:
        out.update(modes[mode])
    return out


def option_slot(modes: Mapping[str, Mapping[str, Any]], mode: str) -> str:
    return mode if mode and modes.get(mode, {}).get("option_template") else DEFAULT_SLOT


def config_lines(data: Mapping[str, Any], profile: str, mode: str) -> List[str]:
    modes = data.get("modes", {})
    cfg = resolve(data["servers"][profile], modes, mode)
    proxy = cfg.get("auth_proxy") or {}
    values = [cfg.get("executable", "system/l2.exe"), cfg.get("runner", ""), proxy.get("host", ""),
              str(proxy.get("port", 2106))]
    values += ["1" if cfg.get(k) else "0" for k in FLAGS]
    values += [option_slot(modes, mode), cfg.get("option_template", ""),
               cfg.get("dxvk_template", "") if mode else ""]
    return [str(v) for v in values]


def _write_atomic(path: str, data: bytes) -> None:
    tmp = f"{path}.tmp.{os.getpid()}"
    try:
        with open(tmp, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


def active_slot(system_dir: str) -> str:
    """Slot whose settings Option.ini holds (marker file); anything unreadable means the daily slot."""
    try:
        with open(os.path.join(system_dir, MARKER), "rb") as f:
            name = f.read(64).decode("ascii", errors="replace").strip()
    except FileNotFoundError:
        return DEFAULT_SLOT
    return name if _SLOT_RE.match(name) else DEFAULT_SLOT


def select_option_ini(system_dir: str, slot: str, template: Optional[str] = None) -> str:
    """Make Option.ini the one of ``slot``; prints switched | unchanged | recovered | seeded.

    Never deletes a settings file, and a crash at any step leaves a state the next call repairs. The order is
    what makes that true: (1) the active Option.ini goes to Option.<active>.ini, (2) the marker names the new
    slot, (3) Option.<slot>.ini (or the template) becomes Option.ini. Whatever step was lost, Option.ini is
    missing and Option.<marker>.ini holds the file to bring back.
    """
    if not _SLOT_RE.match(slot or ""):
        raise ValueError(f"invalid Option.ini slot: {slot!r}")
    ini = os.path.join(system_dir, "Option.ini")
    active = active_slot(system_dir)
    stored_active = os.path.join(system_dir, f"Option.{active}.ini")
    has_template = bool(template and os.path.isfile(template))

    result = "unchanged"
    if not os.path.exists(ini) and os.path.isfile(stored_active):
        os.replace(stored_active, ini)  # a previous switch stopped half-way
        result = "recovered"
    if active == slot:
        if not os.path.exists(ini) and has_template:
            with open(template, "rb") as f:  # type: ignore[arg-type]
                _write_atomic(ini, f.read())
            result = "seeded"
        return result

    target = os.path.join(system_dir, f"Option.{slot}.ini")
    if os.path.exists(ini):
        if os.path.isfile(target) or has_template:
            os.replace(ini, stored_active)
        else:
            shutil.copy2(ini, stored_active)  # nothing to bring in: keep playing with the current settings
    _write_atomic(os.path.join(system_dir, MARKER), (slot + "\n").encode())
    if os.path.isfile(target):
        os.replace(target, ini)
    elif not os.path.exists(ini) and has_template:
        with open(template, "rb") as f:  # type: ignore[arg-type]
            _write_atomic(ini, f.read())
    return "switched"


def main(argv: List[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("config")
    c.add_argument("servers_json")
    c.add_argument("profile")
    c.add_argument("mode")
    o = sub.add_parser("option")
    o.add_argument("system_dir")
    o.add_argument("slot")
    o.add_argument("--template")
    g = sub.add_parser("get")
    g.add_argument("servers_json")
    g.add_argument("profile")
    g.add_argument("mode")
    g.add_argument("field", choices=CONFIG_FIELDS)
    ls = sub.add_parser("profiles")
    ls.add_argument("servers_json")
    a = sub.add_parser("active")
    a.add_argument("system_dir")
    args = parser.parse_args(argv[1:])

    if args.cmd == "profiles":
        with open(args.servers_json, encoding="utf-8") as f:
            print("\n".join(json.load(f).get("servers", {})))
        return 0

    if args.cmd == "active":
        print(active_slot(args.system_dir))
        return 0

    if args.cmd in ("config", "get"):
        with open(args.servers_json, encoding="utf-8") as f:
            data = json.load(f)
        if args.profile not in data.get("servers", {}):
            print(f"perfil desconocido: {args.profile}", file=sys.stderr)
            return 2
        if args.mode and args.mode not in data.get("modes", {}):
            print(f"modo desconocido: {args.mode} (disponibles: {', '.join(sorted(data.get('modes', {})))})",
                  file=sys.stderr)
            return 3
        lines = config_lines(data, args.profile, args.mode)
        if args.cmd == "get":
            print(dict(zip(CONFIG_FIELDS, lines))[args.field])
        else:
            print("\n".join(lines))
        return 0

    try:
        print(select_option_ini(args.system_dir, args.slot, args.template))
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 3
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
