#!/usr/bin/env python3
"""Visual regression guard: detect drift between the declared visual baseline and deployed files.

Checks, per installed client declared in config/servers.json:
  * dxvk      -> clients/<id>/system/dxvk.conf == config/<dxvk_template> (default dxvk.conf.template)
  * option_ini-> the daily Option.ini (Option.diario.ini while another mode is active) satisfies option_overrides
  * qol       -> the declared qol_overlay files (catacomb map) match their MD5
and globally:
  * vkbasalt  -> tools/vkbasalt/vkBasalt.conf == config/vkBasalt.conf.template (root-relocated)

Exit code: 0 = no drift, 1 = drift found. Read-only: never modifies any file.
"""

import argparse
import json
import os
import re
import sys
from typing import Dict, List, Optional

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import l2config  # noqa: E402
import render_template  # noqa: E402

DEFAULT_DXVK_TEMPLATE = "dxvk.conf.template"
Finding = Dict[str, str]

_SECTION_RE = re.compile(r"^\s*\[([^\]]+)\]\s*$")
_KEY_RE = re.compile(r"^\s*([A-Za-z0-9_]+)\s*=\s*(.*?)\s*$")


def _read(path: str) -> Optional[str]:
    try:
        with open(path, "r", encoding="utf-8", errors="surrogateescape") as f:
            return f.read()
    except FileNotFoundError:
        return None


# Keys legitimately rewritten per-machine by scripts/adapt_display.py (panel Hz); not visual drift.
DISPLAY_OWNED_DXVK_KEYS = frozenset({"d3d9.maxframerate"})


def _norm(text: str) -> str:
    return "\n".join(line.rstrip() for line in text.replace("\r\n", "\n").strip().split("\n"))


def _dxvk_active(text: str) -> Dict[str, str]:
    """Active (non-comment) dxvk.conf directives, minus display-owned keys."""
    active: Dict[str, str] = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        k = k.strip()
        if k.lower() not in DISPLAY_OWNED_DXVK_KEYS:
            active[k] = v.strip()
    return active


def _parse_ini(text: str) -> Dict[str, Dict[str, str]]:
    data: Dict[str, Dict[str, str]] = {}
    current = ""
    for line in text.splitlines():
        sec = _SECTION_RE.match(line)
        if sec:
            current = sec.group(1).strip().lower()
            data.setdefault(current, {})
            continue
        kv = _KEY_RE.match(line)
        if kv:
            data.setdefault(current, {})[kv.group(1).lower()] = kv.group(2)
    return data


def _values_equal(a: str, b: str) -> bool:
    try:
        return float(a) == float(b)
    except ValueError:
        return a.strip().lower() == b.strip().lower()


def _active_option_slot(sysdir: str) -> str:
    """Mode whose Option.ini is active (system/.l2_option_mode, written by run_modes.py); 'diario' by default."""
    marker = _read(os.path.join(sysdir, ".l2_option_mode"))
    slot = (marker or "").strip()
    return slot if re.fullmatch(r"[a-z0-9_-]+", slot) else "diario"


def _qol_findings(root: str, sid: str, srv: dict) -> List[Finding]:
    """The declared QoL overlay (catacomb map) must be in place: an update or a repair may have reverted it."""
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import qol_overlay  # noqa: E402

    try:
        overlay = qol_overlay.parse({"client_dir": os.path.join("clients", sid), **srv})
    except ValueError as exc:
        return [{"server": sid, "kind": "config", "detail": f"qol_overlay inválido: {exc}"}]
    report = qol_overlay.apply(overlay, root, dry_run=True)
    if not report.missing:
        return []
    return [{"server": sid, "kind": "qol",
             "detail": "archivos QoL ausentes o distintos del MD5 declarado: " + ", ".join(report.missing)
                       + f" (./scripts/qol_overlay.py apply {sid}; se reaplica en cada 'l2_ctl.sh run')"}]


def _error_profile(err: str) -> str:
    """Profile an l2config error is about ("servers.<id>: ..."), or "-" for the rest of servers.json."""
    where = err.split(":", 1)[0]
    return where.split(".", 1)[1] if where.startswith("servers.") else "-"


def audit(root: str) -> List[Finding]:
    findings: List[Finding] = []
    cfg = os.path.join(root, "config")
    if not os.path.isfile(os.path.join(cfg, "servers.json")):
        return [{"server": "-", "kind": "config", "detail": "config/servers.json no encontrado"}]
    try:
        servers = l2config.load(os.path.join(cfg, "servers.json"))["servers"]
    except l2config.ConfigError as exc:
        return [{"server": _error_profile(err), "kind": "config", "detail": err} for err in exc.errors]

    for sid, srv in servers.items():
        sysdir = os.path.join(root, "clients", sid, "system")
        if not os.path.isdir(sysdir):
            continue

        if srv.get("dxvk"):
            tmpl_name = str(srv.get("dxvk_template", DEFAULT_DXVK_TEMPLATE))
            tmpl = None if ("/" in tmpl_name or "\\" in tmpl_name) else _read(os.path.join(cfg, tmpl_name))
            if tmpl is None:
                findings.append({
                    "server": sid, "kind": "config",
                    "detail": f"dxvk_template inválido o inexistente: {tmpl_name}",
                })
            live = _read(os.path.join(sysdir, "dxvk.conf"))
            if tmpl is not None and (live is None or _dxvk_active(live) != _dxvk_active(tmpl)):
                findings.append({
                    "server": sid, "kind": "dxvk",
                    "detail": f"dxvk.conf difiere de {tmpl_name} (./scripts/apply_tuning.sh {sid})",
                })

        # The overrides belong to the daily Option.ini: while another mode's file is active it is Option.diario.ini
        overrides = srv.get("option_overrides") or {}
        opt_name = "Option.ini" if _active_option_slot(sysdir) == "diario" else "Option.diario.ini"
        opt = _read(os.path.join(sysdir, opt_name))
        if overrides and opt is not None:
            ini = _parse_ini(opt)
            drift = []
            for sec, keys in overrides.items():
                for k, want in keys.items():
                    have = ini.get(sec.lower(), {}).get(k.lower())
                    if have is None or not _values_equal(have, str(want)):
                        drift.append(f"[{sec}] {k}={have} (esperado {want})")
            if drift:
                findings.append({
                    "server": sid, "kind": "option_ini",
                    "detail": f"{opt_name}: " + "; ".join(drift) + " — se restaura en el próximo 'l2_ctl.sh run'",
                })

        findings.extend(_qol_findings(root, sid, srv))

    vk_dir = os.path.join(root, "tools", "vkbasalt")
    if any(s.get("vkbasalt") for s in servers.values()) and os.path.isdir(vk_dir):
        tmpl = _read(os.path.join(cfg, "vkBasalt.conf.template"))
        live = _read(os.path.join(vk_dir, "vkBasalt.conf"))
        if tmpl is not None and live is None:
            findings.append({
                "server": "*", "kind": "vkbasalt",
                "detail": "tools/vkbasalt/vkBasalt.conf no existe (SMAA/Deband/CAS inactivos; ./scripts/apply_tuning.sh <id>)",
            })
        elif tmpl is not None and live is not None:
            try:
                expected = render_template.render(tmpl, os.path.abspath(root))
            except ValueError as exc:
                expected = None
                findings.append({"server": "*", "kind": "config", "detail": f"vkBasalt.conf.template: {exc}"})
            if expected is not None and _norm(live) != _norm(expected):
                findings.append({
                    "server": "*", "kind": "vkbasalt",
                    "detail": "tools/vkbasalt/vkBasalt.conf difiere de config/vkBasalt.conf.template",
                })
        if live is not None:
            lut_issue = _lut_issue(live, os.path.join(cfg, "color_grade.json"))
            if lut_issue:
                findings.append({"server": "*", "kind": "vkbasalt", "detail": lut_issue})
    return findings


def _lut_issue(vkbasalt_conf: str, grade_json: str) -> Optional[str]:
    """LUT used by the live vkBasalt chain must exist and match config/color_grade.json."""
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import gen_color_lut  # noqa: E402

    conf = {}
    for raw in vkbasalt_conf.splitlines():
        line = raw.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            conf[k.strip()] = v.strip().strip('"')
    if "lut" not in [e.strip() for e in conf.get("effects", "").split(":")]:
        return None
    lut = conf.get("lutFile", "")
    fix = "(se regenera en el próximo 'l2_ctl.sh run' o ./scripts/apply_tuning.sh <id>)"
    if not lut or not os.path.isfile(lut):
        return f"LUT de color ausente: {lut or '(sin lutFile)'} — vkBasalt mostraría pantalla blanca {fix}"
    try:
        with open(grade_json, "r", encoding="utf-8") as f:
            want = gen_color_lut.source_digest(json.load(f))
    except (OSError, ValueError) as exc:
        return f"config/color_grade.json ilegible: {exc}"
    if gen_color_lut.current_digest(lut) != want:
        return f"LUT de color desactualizada respecto a config/color_grade.json {fix}"
    return None


def main(argv: List[str]) -> int:
    default_root = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
    parser = argparse.ArgumentParser(description="Detecta regresiones visuales (deriva de configuración).")
    parser.add_argument("--root", default=default_root)
    parser.add_argument("--json", action="store_true", help="salida JSON")
    args = parser.parse_args(argv[1:])

    findings = audit(args.root)
    if args.json:
        print(json.dumps(findings, ensure_ascii=False))
    elif not findings:
        print("OK: baseline visual intacto (dxvk.conf, vkBasalt.conf, Option.ini overrides).")
    else:
        for f in findings:
            print(f"DRIFT [{f['kind']}] {f['server']}: {f['detail']}")
    return 1 if findings else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
