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
from typing import Optional, Tuple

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


def _atomic_write_bytes(path: str, data: bytes) -> None:
    tmp = f"{path}.tmp.{os.getpid()}"
    with open(tmp, "wb") as f:
        f.write(data)
    os.replace(tmp, path)


def patch_option_ini(
    path: str, width: int, height: int, hz: int, borderless: bool
) -> None:
    with open(path, "rb") as f:
        raw = f.read()
    eol = "\r\n" if b"\r\n" in raw else "\n"
    text = raw.decode("utf-8", errors="replace")
    lines = text.splitlines()

    vp_height = height if borderless else max(480, height - TASKBAR_MARGIN_PX)
    updates = {
        "GamePlayViewportX": str(width),
        "GamePlayViewportY": str(vp_height),
        "StartupResolutionX": str(width),
        "StartupResolutionY": str(height),
        "RefreshRate": str(hz),
    }

    out = []
    seen = set()
    in_video = False
    video_found = False

    def flush_missing() -> None:
        for k, v in updates.items():
            if k not in seen:
                out.append(f"{k}={v}")
                seen.add(k)

    for ln in lines:
        s = ln.strip()
        if s.startswith("[") and s.endswith("]"):
            if in_video:
                flush_missing()
            in_video = s.lower() == "[video]"
            if in_video:
                video_found = True
            out.append(ln)
            continue

        if in_video and "=" in ln:
            key = ln.split("=", 1)[0].strip()
            if key in updates:
                out.append(f"{key}={updates[key]}")
                seen.add(key)
                continue
        out.append(ln)

    if in_video:
        flush_missing()
    elif not video_found:
        out.append("[Video]")
        flush_missing()

    _atomic_write_bytes(path, (eol.join(out) + eol).encode("utf-8"))


def patch_dxvk_conf(path: str, max_fps: int) -> None:
    with open(path, "rb") as f:
        raw = f.read()
    eol = "\r\n" if b"\r\n" in raw else "\n"
    lines = raw.decode("utf-8", errors="replace").splitlines()

    found = False
    out = []
    for ln in lines:
        stripped = ln.strip()
        if not stripped.startswith("#") and "=" in stripped:
            key = stripped.split("=", 1)[0].strip()
            if key == "d3d9.maxFrameRate":
                out.append(f"d3d9.maxFrameRate = {max_fps}")
                found = True
                continue
        out.append(ln)

    if not found:
        out.append(f"d3d9.maxFrameRate = {max_fps}")

    _atomic_write_bytes(path, (eol.join(out) + eol).encode("utf-8"))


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
    parser.add_argument(
        "--detect-only",
        action="store_true",
        help="Solo muestra la resolución/Hz detectada y sale",
    )
    args = parser.parse_args()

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
