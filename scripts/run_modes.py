#!/usr/bin/env python3
"""Launch modes on top of one client: resolve a profile + mode, and keep one Option.ini per mode.

A mode lives in config/servers.json "modes" and overlays the profile's keys (e.g. asedio turns vkBasalt off and
uses the siege templates; wined3d drops DXVK). A mode with option_template has its own Option.ini "slot": when the
slot changes, the active Option.ini is stored as Option.<old>.ini and Option.<new>.ini (or the template) takes its
place, so in-game changes in one mode never leak into the other. Profiles without a mode use slot "diario".

  run_modes.py config <servers.json> <profile> <mode|"">   one value per line, in CONFIG_FIELDS order
  run_modes.py option <system_dir> <slot> [--template F]    prints switched | unchanged | recovered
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
    values += [option_slot(modes, mode), cfg.get("option_template", "") if mode else "",
               cfg.get("dxvk_template", "") if mode else ""]
    return [str(v) for v in values]


def _write_atomic(path: str, data: bytes) -> None:
    tmp = f"{path}.tmp.{os.getpid()}"
    with open(tmp, "wb") as f:
        f.write(data)
    os.replace(tmp, path)


def select_option_ini(system_dir: str, slot: str, template: Optional[str] = None) -> str:
    """Make Option.ini the one of ``slot``. Never deletes a settings file."""
    if not _SLOT_RE.match(slot or ""):
        raise ValueError(f"invalid Option.ini slot: {slot!r}")
    ini = os.path.join(system_dir, "Option.ini")
    marker = os.path.join(system_dir, MARKER)
    active = DEFAULT_SLOT
    if os.path.isfile(marker):
        with open(marker, encoding="utf-8") as f:
            active = f.read().strip() or DEFAULT_SLOT
    if not _SLOT_RE.match(active):
        active = DEFAULT_SLOT

    result = "unchanged"
    stored_active = os.path.join(system_dir, f"Option.{active}.ini")
    if not os.path.exists(ini) and os.path.isfile(stored_active):
        os.replace(stored_active, ini)  # a previous switch stopped half-way
        result = "recovered"
    if active == slot:
        return result

    target = os.path.join(system_dir, f"Option.{slot}.ini")
    has_target = os.path.isfile(target) or bool(template and os.path.isfile(template))
    if os.path.exists(ini):
        if has_target:
            os.replace(ini, stored_active)
        else:
            shutil.copy2(ini, stored_active)  # nothing to bring in: keep playing with the current settings
    if os.path.isfile(target):
        os.replace(target, ini)
    elif template and os.path.isfile(template):
        with open(template, "rb") as f:
            _write_atomic(ini, f.read())
    _write_atomic(marker, (slot + "\n").encode())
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
    args = parser.parse_args(argv[1:])

    if args.cmd == "config":
        with open(args.servers_json, encoding="utf-8") as f:
            data = json.load(f)
        if args.profile not in data.get("servers", {}):
            print(f"perfil desconocido: {args.profile}", file=sys.stderr)
            return 2
        if args.mode and args.mode not in data.get("modes", {}):
            print(f"modo desconocido: {args.mode} (disponibles: {', '.join(sorted(data.get('modes', {})))})",
                  file=sys.stderr)
            return 3
        print("\n".join(config_lines(data, args.profile, args.mode)))
        return 0

    try:
        print(select_option_ini(args.system_dir, args.slot, args.template))
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 3
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
