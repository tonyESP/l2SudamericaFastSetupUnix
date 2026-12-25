#!/usr/bin/env python3
"""The one reader of config/servers.json: schema check, defaults, and profile + launch-mode resolution.

Every consumer (the launcher through run_modes.py, patch_option_ini.py, apply_tuning.sh, provision_prefix.sh,
qol_overlay.py, l2_updater.py, visual_guard.py) goes through load() + resolve(), so a typo such as "vkbsalt" is an
error instead of a silently ignored key, and the profile/mode merge exists once. setup_windows.ps1 cannot run
Python: tests/test_windows_setup.py checks its own merge against this one.

  l2config.py [--servers-json F] validate                       rc 1 and one line per error
  l2config.py [--servers-json F] check <profile>                rc 2 if the profile is unknown
  l2config.py [--servers-json F] get <profile> <field> [--mode M]   lists print one item per line
  l2config.py [--servers-json F] rows <field>...                one line per profile: id + fields, US-separated
"""
import argparse
import copy
import json
import os
import sys
from typing import Any, Dict, List, Mapping, Optional, Tuple, Union

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_SERVERS_JSON = os.path.join(HERE, "..", "config", "servers.json")
DEFAULT_SLOT = "diario"

Scalar = Union[str, int, float, bool]

# type name -> checker; "overrides" is {section: {key: scalar}}
_CHECKS = {
    "str": lambda v: isinstance(v, str),
    "bool": lambda v: isinstance(v, bool),
    "dict": lambda v: isinstance(v, dict),
    "strlist": lambda v: isinstance(v, list) and all(isinstance(x, str) for x in v),
    "proxy": lambda v: (isinstance(v, dict) and set(v) <= {"host", "port"} and isinstance(v.get("host", ""), str)
                        and isinstance(v.get("port", 0), int) and not isinstance(v.get("port", 0), bool)),
    "overrides": lambda v: isinstance(v, dict) and all(
        isinstance(keys, dict) and all(isinstance(x, (str, int, float, bool)) for x in keys.values())
        for keys in v.values()),
}

FLAGS = ("dxvk", "mangohud", "wine_esync", "wine_fsync", "nvidia_shader_cache", "gamemode", "cpu_pinning",
         "tcp_nodelay", "ram_prewarm", "vkbasalt", "lsfg")
TOP_SCHEMA = {"version": "str", "default_runner": "str", "servers": "dict", "modes": "dict"}
PROFILE_SCHEMA: Dict[str, str] = {
    "id": "str", "name": "str", "chronicle": "str", "rates": "dict", "style": "str", "website": "str",
    "anticheat": "str", "linux_status": "str", "client_dir": "str", "prefix_dir": "str", "executable": "str",
    "runner": "str", "option_template": "str", "dxvk_template": "str", "auth_proxy": "proxy", "updater": "dict",
    "qol_overlay": "dict", "winetricks": "strlist", "option_overrides": "overrides",
    **{flag: "bool" for flag in FLAGS},
}
MODE_SCHEMA: Dict[str, str] = {
    "description": "str", "dxvk": "bool", "vkbasalt": "bool", "mangohud": "bool", "lsfg": "bool",
    "option_template": "str", "dxvk_template": "str", "option_overrides": "overrides",
}
MODE_KEYS = tuple(MODE_SCHEMA)
# Mandatory fields of the shipped servers.json are tests/test_config.py's job; here only what is wrong is an error
REQUIRED_PROFILE_KEYS: Tuple[str, ...] = ()
TEMPLATE_KEYS = ("option_template", "dxvk_template")
DEFAULTS: Dict[str, Any] = {
    "executable": "system/l2.exe", "dxvk_template": "dxvk.conf.template", "option_template": "",
    "auth_proxy": {"host": "", "port": 2106}, "winetricks": [], "option_overrides": {},
    **{flag: False for flag in FLAGS},
}


class ConfigError(ValueError):
    """servers.json breaks the schema; .errors holds every problem found."""

    def __init__(self, errors: List[str]):
        super().__init__("; ".join(errors))
        self.errors = errors


class UnknownProfile(KeyError):
    pass


class UnknownMode(KeyError):
    pass


def _check_keys(where: str, obj: Mapping[str, Any], schema: Mapping[str, str], errors: List[str]) -> None:
    for key, value in obj.items():
        kind = schema.get(key)
        if kind is None:
            errors.append(f"{where}: clave desconocida '{key}' (válidas: {', '.join(sorted(schema))})")
        elif not _CHECKS[kind](value):
            errors.append(f"{where}: '{key}' no es de tipo {kind}: {value!r}")


def _check_template(where: str, key: str, name: Any, config_dir: str, errors: List[str]) -> None:
    if not isinstance(name, str) or not name:
        return
    if "/" in name or "\\" in name or name in (".", ".."):
        errors.append(f"{where}: '{key}' debe ser un nombre de archivo de config/, no una ruta: {name}")
    elif not os.path.isfile(os.path.join(config_dir, name)):
        errors.append(f"{where}: '{key}' no existe en config/: {name}")


def validate(data: Any, config_dir: str) -> None:
    """Raise ConfigError listing every schema problem of a parsed servers.json."""
    errors: List[str] = []
    if not isinstance(data, dict):
        raise ConfigError(["servers.json: la raíz no es un objeto"])
    _check_keys("servers.json", data, TOP_SCHEMA, errors)
    servers = data.get("servers")
    if not isinstance(servers, dict) or not servers:
        errors.append("servers.json: 'servers' falta o está vacío")
        servers = {}
    for sid, srv in servers.items():
        where = f"servers.{sid}"
        if not isinstance(srv, dict):
            errors.append(f"{where}: no es un objeto")
            continue
        _check_keys(where, srv, PROFILE_SCHEMA, errors)
        errors += [f"{where}: falta '{k}'" for k in REQUIRED_PROFILE_KEYS if k not in srv]
        if "id" in srv and srv["id"] != sid:
            errors.append(f"{where}: 'id' ({srv['id']!r}) no coincide con la clave")
        for key, folder in (("client_dir", "clients/"), ("prefix_dir", "prefixes/")):
            value = srv.get(key)
            if isinstance(value, str) and (not value.startswith(folder) or ".." in value.split("/")
                                           or value.endswith("/")):
                errors.append(f"{where}: '{key}' debe ser {folder}<nombre>: {value}")
        for key in TEMPLATE_KEYS:
            _check_template(where, key, srv.get(key), config_dir, errors)
    modes = data.get("modes", {})
    if isinstance(modes, dict):
        for name, mode in modes.items():
            where = f"modes.{name}"
            if not isinstance(mode, dict):
                errors.append(f"{where}: no es un objeto")
                continue
            _check_keys(where, mode, MODE_SCHEMA, errors)
            for key in TEMPLATE_KEYS:
                _check_template(where, key, mode.get(key), config_dir, errors)
    if errors:
        raise ConfigError(errors)


def load(path: Optional[str] = None) -> Dict[str, Any]:
    """Parse and validate servers.json (ConfigError on any schema problem, also invalid JSON)."""
    path = path or DEFAULT_SERVERS_JSON
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except json.JSONDecodeError as exc:
        raise ConfigError([f"{path}: JSON inválido: {exc}"]) from exc
    validate(data, os.path.dirname(os.path.abspath(path)))
    return data


def resolve(data: Mapping[str, Any], profile: str, mode: str = "") -> Dict[str, Any]:
    """Defaults, then the profile, then the launch mode's keys; a deep copy, plus derived keys:

    option_slot         the Option.ini slot (the mode's own if it declares option_template, else "diario")
    mode_dxvk_template  the dxvk.conf the mode deploys next to the daily one ("" without a mode)
    """
    servers = data.get("servers", {})
    if profile not in servers:
        raise UnknownProfile(f"perfil desconocido: {profile} (disponibles: {', '.join(sorted(servers))})")
    modes = data.get("modes", {})
    if mode and mode not in modes:
        raise UnknownMode(f"modo desconocido: {mode} (disponibles: {', '.join(sorted(modes))})")
    srv = servers[profile]
    cfg: Dict[str, Any] = copy.deepcopy(DEFAULTS)
    cfg["runner"] = data.get("default_runner", "")
    cfg.update(copy.deepcopy(srv))
    cfg["runner"] = cfg["runner"] or data.get("default_runner", "")
    cfg["auth_proxy"] = {**DEFAULTS["auth_proxy"], **cfg["auth_proxy"]}
    overlay = modes[mode] if mode else {}
    cfg.update(copy.deepcopy(overlay))
    cfg["option_slot"] = mode if mode and overlay.get("option_template") else DEFAULT_SLOT
    cfg["mode_dxvk_template"] = overlay.get("dxvk_template", srv.get("dxvk_template", "")) if mode else ""
    return cfg


def profiles(data: Mapping[str, Any]) -> List[str]:
    return list(data.get("servers", {}))


FIELD_SEP = "\x1f"  # US, not TAB: bash's read collapses consecutive whitespace separators and loses empty fields


def field(cfg: Mapping[str, Any], name: str) -> Any:
    """A resolved field; "a.b" reads key b of dict a. A schema key the profile leaves out (chronicle, rates.exp,
    prefix_dir...) is ""; a name outside the schema is a typo: KeyError."""
    top = name.split(".")[0]
    if top not in PROFILE_SCHEMA and top not in cfg:
        raise KeyError(name)
    value: Any = cfg
    for part in name.split("."):
        if not isinstance(value, Mapping) or part not in value:
            return ""
        value = value[part]
    return value


def _scalar(value: Any) -> str:
    if isinstance(value, bool):
        return "1" if value else "0"
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False)
    return str(value)


def rows(data: Mapping[str, Any], fields: List[str]) -> List[str]:
    """One line per profile: its id and the resolved fields, joined by FIELD_SEP (KeyError on an unknown field)."""
    out = []
    for sid in profiles(data):
        cfg = resolve(data, sid)
        out.append(FIELD_SEP.join([sid] + [_scalar(field(cfg, name)) for name in fields]))
    return out


def _load_or_exit(path: str) -> Tuple[Optional[Dict[str, Any]], int]:
    try:
        return load(path), 0
    except ConfigError as exc:
        for err in exc.errors:
            print(f"[l2config] {err}", file=sys.stderr)
        return None, 1
    except OSError as exc:
        print(f"[l2config] {exc}", file=sys.stderr)
        return None, 1


def main(argv: List[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--servers-json", default=DEFAULT_SERVERS_JSON)
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("validate")
    c = sub.add_parser("check")
    c.add_argument("profile")
    g = sub.add_parser("get")
    g.add_argument("profile")
    g.add_argument("field")
    g.add_argument("--mode", default="")
    r = sub.add_parser("rows")
    r.add_argument("fields", nargs="+")
    args = parser.parse_args(argv[1:])

    data, rc = _load_or_exit(args.servers_json)
    if data is None:
        return rc
    if args.cmd == "validate":
        return 0
    if args.cmd == "rows":
        try:
            lines = rows(data, args.fields)
        except KeyError as exc:
            print(f"[l2config] campo desconocido: {exc.args[0]}", file=sys.stderr)
            return 4
        if lines:
            print("\n".join(lines))
        return 0
    try:
        cfg = resolve(data, args.profile, getattr(args, "mode", ""))
    except UnknownProfile as exc:
        print(f"[l2config] {exc.args[0]}", file=sys.stderr)
        return 2
    except UnknownMode as exc:
        print(f"[l2config] {exc.args[0]}", file=sys.stderr)
        return 3
    if args.cmd == "check":
        return 0
    if args.field not in cfg:
        print(f"[l2config] campo desconocido: {args.field}", file=sys.stderr)
        return 4
    value = cfg[args.field]
    print("\n".join(value) if isinstance(value, list) else _scalar(value))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
