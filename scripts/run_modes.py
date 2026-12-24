#!/usr/bin/env python3
"""Launch modes on top of one client: resolve a profile + mode, and keep one Option.ini per mode.

A mode lives in config/servers.json "modes" and overlays the profile's keys (e.g. asedio turns vkBasalt off and
uses the siege templates; wined3d drops DXVK). A mode with option_template has its own Option.ini "slot": when the
slot changes, the active Option.ini is stored as Option.<old>.ini and Option.<new>.ini (or the template) takes its
place, so in-game changes in one mode never leak into the other. Profiles without a mode use slot "diario".

  run_modes.py config <servers.json> <profile> <mode|"">   KEY=VALUE lines, every CONFIG_FIELDS name in order
  run_modes.py option <system_dir> <slot> [--template F]    prints switched | unchanged | recovered | seeded
  run_modes.py get <servers.json> <profile> <mode|""> <field>  one value, by CONFIG_FIELDS name
  run_modes.py profiles <servers.json>                     one profile id per line
  run_modes.py active <system_dir>                         prints the slot Option.ini belongs to
"""
import argparse
import os
import re
import shutil
import sys
from typing import Any, List, Mapping, Optional, Tuple

import l2config
from l2config import DEFAULT_SLOT, FLAGS, MODE_KEYS  # noqa: F401  (re-exported for the tests)

MARKER = ".l2_option_mode"
CONFIG_FIELDS = ("executable", "runner", "proxy_host", "proxy_port") + FLAGS + (
    "option_slot", "option_template", "dxvk_template")
_SLOT_RE = re.compile(r"^[a-z0-9_-]+$")


def config_pairs(data: Mapping[str, Any], profile: str, mode: str) -> List[Tuple[str, str]]:
    """The launcher's fields as (CONFIG_FIELDS name, value); ValueError if a value would break KEY=VALUE lines."""
    cfg = l2config.resolve(data, profile, mode)
    values = [cfg["executable"], cfg["runner"], cfg["auth_proxy"]["host"], str(cfg["auth_proxy"]["port"])]
    values += ["1" if cfg[k] else "0" for k in FLAGS]
    values += [cfg["option_slot"], cfg["option_template"], cfg["mode_dxvk_template"]]
    pairs = list(zip(CONFIG_FIELDS, (str(v) for v in values)))
    for key, value in pairs:
        if "\n" in value or "\r" in value:
            raise ValueError(f"{profile}: '{key}' contiene un salto de línea")
    return pairs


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

    if args.cmd in ("profiles", "config", "get"):
        try:
            data = l2config.load(args.servers_json)
        except l2config.ConfigError as exc:
            for err in exc.errors:
                print(f"[servers.json] {err}", file=sys.stderr)
            return 1
    if args.cmd == "profiles":
        print("\n".join(l2config.profiles(data)))
        return 0

    if args.cmd == "active":
        print(active_slot(args.system_dir))
        return 0

    if args.cmd in ("config", "get"):
        try:
            pairs = config_pairs(data, args.profile, args.mode)
        except l2config.UnknownProfile as exc:
            print(exc.args[0], file=sys.stderr)
            return 2
        except l2config.UnknownMode as exc:
            print(exc.args[0], file=sys.stderr)
            return 3
        except ValueError as exc:
            print(f"[servers.json] {exc}", file=sys.stderr)
            return 1
        if args.cmd == "get":
            print(dict(pairs)[args.field])
        else:
            print("\n".join(f"{k}={v}" for k, v in pairs))
        return 0

    try:
        print(select_option_ini(args.system_dir, args.slot, args.template))
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 3
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
