#!/usr/bin/env python3
"""
Adapts Lineage 2 Option.ini and dxvk.conf to the target display resolution and refresh rate.
Preserves CRLF/LF line endings, personal [Game] keybinds, and UE2.5 crash-guards.
Pure Python stdlib (no external dependencies).
"""

import argparse
import os
import re
import subprocess
import sys
from typing import Dict, List, Optional, Tuple

TASKBAR_MARGIN_PX = 72


def detect_display_xrandr() -> Tuple[int, int, int, bool]:
    """Detects primary display (width, height, hz, auto_borderless) via xrandr."""
    width, height, hz = 1920, 1080, 60
    try:
        out = subprocess.check_output(
            ["xrandr", "--current"], stderr=subprocess.DEVNULL, text=True, timeout=3
        )
        in_primary = False
        fallback: Optional[Tuple[int, int, int]] = None
        for line in out.splitlines():
            if " connected" in line:
                in_primary = " primary" in line
                continue
            m = re.match(r"^\s+(\d+)x(\d+)\s+(.+)$", line)
            if m and "*" in m.group(3):
                w, h = int(m.group(1)), int(m.group(2))
                rate_m = re.search(r"(\d+(?:\.\d+)?)\*", m.group(3))
                r = int(round(float(rate_m.group(1)))) if rate_m else 60
                if in_primary:
                    width, height, hz = w, h, r
                    break
                if fallback is None:
                    fallback = (w, h, r)
        else:
            if fallback is not None:
                width, height, hz = fallback
    except Exception:
        pass

    borderless = (width == 1280 and height == 800)
    return width, height, hz, borderless


DISPLAY_KEYS = ("GamePlayViewportX", "GamePlayViewportY", "StartupResolutionX", "StartupResolutionY", "RefreshRate")
FRAME_CAP_KEY = "d3d9.maxFrameRate"


def _atomic_write_bytes(path: str, data: bytes) -> None:
    tmp = f"{path}.tmp.{os.getpid()}"
    try:
        with open(tmp, "wb") as f:
            f.write(data)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


def _read_lines(path: str) -> Tuple[List[str], str]:
    # surrogateescape: bytes that are not UTF-8 (Latin-1 text the client writes) round-trip untouched
    with open(path, "rb") as f:
        raw = f.read()
    eol = "\r\n" if b"\r\n" in raw else "\n"
    return raw.decode("utf-8", errors="surrogateescape").splitlines(), eol


def _write_lines(path: str, lines: List[str], eol: str) -> None:
    _atomic_write_bytes(path, (eol.join(lines) + eol).encode("utf-8", errors="surrogateescape"))


def read_ini_section(path: str, section: str, keys: Tuple[str, ...]) -> Dict[str, str]:
    """Values of ``keys`` in [section] (case-insensitive), as written."""
    wanted = {k.lower(): k for k in keys}
    found: Dict[str, str] = {}
    lines, _ = _read_lines(path)
    in_section = False
    for ln in lines:
        s = ln.strip()
        if s.startswith("[") and s.endswith("]"):
            in_section = s[1:-1].strip().lower() == section.lower()
        elif in_section and "=" in s:
            k, v = s.split("=", 1)
            if k.strip().lower() in wanted:
                found[wanted[k.strip().lower()]] = v.strip()
    return found


def set_ini_section(path: str, section: str, updates: Dict[str, str]) -> None:
    """Set keys in [section]: existing ones in place (keeping their case), missing ones at the section's end."""
    lines, eol = _read_lines(path)
    pending = {k.lower(): (k, v) for k, v in updates.items()}
    out: List[str] = []
    in_section = section_found = False

    def flush() -> None:
        for k, v in pending.values():
            out.append(f"{k}={v}")
        pending.clear()

    for ln in lines:
        s = ln.strip()
        if s.startswith("[") and s.endswith("]"):
            if in_section:
                flush()
            in_section = s[1:-1].strip().lower() == section.lower()
            section_found = section_found or in_section
            out.append(ln)
            continue
        if in_section and "=" in ln:
            key = ln.split("=", 1)[0].strip()
            if key.lower() in pending:
                out.append(f"{key}={pending.pop(key.lower())[1]}")
                continue
        out.append(ln)
    if in_section:
        flush()
    elif pending:
        if not section_found:
            out.append(f"[{section}]")
        flush()
    _write_lines(path, out, eol)


def read_conf_value(path: str, key: str) -> Optional[str]:
    lines, _ = _read_lines(path)
    for ln in lines:
        s = ln.strip()
        if not s.startswith("#") and "=" in s and s.split("=", 1)[0].strip() == key:
            return s.split("=", 1)[1].strip()
    return None


def set_conf_value(path: str, key: str, value: str) -> None:
    lines, eol = _read_lines(path)
    out, found = [], False
    for ln in lines:
        s = ln.strip()
        if not s.startswith("#") and "=" in s and s.split("=", 1)[0].strip() == key:
            out.append(f"{key} = {value}")
            found = True
        else:
            out.append(ln)
    if not found:
        out.append(f"{key} = {value}")
    _write_lines(path, out, eol)


def patch_option_ini(path: str, width: int, height: int, hz: int, borderless: bool) -> None:
    vp_height = height if borderless else max(480, height - TASKBAR_MARGIN_PX)
    set_ini_section(path, "Video", dict(zip(DISPLAY_KEYS, map(str, (width, vp_height, width, height, hz)))))


def patch_dxvk_conf(path: str, max_fps: int) -> None:
    set_conf_value(path, FRAME_CAP_KEY, str(max_fps))


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Adapta Option.ini y dxvk.conf a la resolución y Hz del monitor."
    )
    parser.add_argument("--option-ini", help="Ruta a system/Option.ini")
    parser.add_argument("--dxvk-conf", help="Ruta a system/dxvk.conf")
    parser.add_argument("--width", type=int, help="Ancho de pantalla en píxeles")
    parser.add_argument("--height", type=int, help="Alto de pantalla en píxeles")
    parser.add_argument("--hz", type=int, help="Tasa de refresco en Hz")
    parser.add_argument("--max-fps", type=int, help="Límite explícito d3d9.maxFrameRate")
    parser.add_argument(
        "--borderless",
        action="store_true",
        help="No descontar margen de barra de tareas (ideal para Steam Deck 1280x800)",
    )
    parser.add_argument("--like-option-ini", metavar="SRC",
                        help="Copiar la pantalla (viewport, resolución, Hz) de otro Option.ini (p. ej. el del diario)")
    parser.add_argument("--like-dxvk-conf", metavar="SRC",
                        help="Copiar d3d9.maxFrameRate de otro dxvk.conf (p. ej. el del diario)")
    parser.add_argument(
        "--detect-only",
        action="store_true",
        help="Solo muestra la resolución/Hz detectada y sale",
    )
    args = parser.parse_args()

    if args.like_option_ini or args.like_dxvk_conf:
        if args.like_option_ini:
            if not args.option_ini:
                parser.error("--like-option-ini requiere --option-ini")
            values = read_ini_section(args.like_option_ini, "Video", DISPLAY_KEYS)
            if values:
                set_ini_section(args.option_ini, "Video", values)
        if args.like_dxvk_conf:
            if not args.dxvk_conf:
                parser.error("--like-dxvk-conf requiere --dxvk-conf")
            cap = read_conf_value(args.like_dxvk_conf, FRAME_CAP_KEY)
            if cap is not None:
                set_conf_value(args.dxvk_conf, FRAME_CAP_KEY, cap)
        return 0

    det_w, det_h, det_hz, det_borderless = detect_display_xrandr()
    width = args.width or det_w
    height = args.height or det_h
    hz = args.hz or det_hz
    borderless = args.borderless or (args.width is None and det_borderless)
    max_fps = args.max_fps if args.max_fps is not None else max(60, min(144, hz))

    if args.detect_only:
        print(f"DISPLAY={width}x{height}@{hz}Hz borderless={int(borderless)} max_fps={max_fps}")
        return 0

    if not args.option_ini and not args.dxvk_conf:
        parser.error("Debes especificar --option-ini, --dxvk-conf o --detect-only.")

    if args.option_ini:
        if not os.path.isfile(args.option_ini):
            print(f"[ERROR] No existe: {args.option_ini}", file=sys.stderr)
            return 1
        patch_option_ini(args.option_ini, width, height, hz, borderless)

    if args.dxvk_conf:
        if not os.path.isfile(args.dxvk_conf):
            print(f"[ERROR] No existe: {args.dxvk_conf}", file=sys.stderr)
            return 1
        patch_dxvk_conf(args.dxvk_conf, max_fps)

    print(
        f"[OK] Pantalla adaptada: {width}x{height} @ {hz}Hz "
        f"(borderless={int(borderless)}, maxFrameRate={max_fps})"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
