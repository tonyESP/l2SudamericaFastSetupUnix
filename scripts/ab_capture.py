#!/usr/bin/env python3
"""
Automatic A/B capture loop over the vkBasalt effect variants (tools/patches/vkbasalt-ab-variants.patch).

The player parks the character (no movement needed) and runs:
  ./scripts/ab_capture.py --scene giran-plaza [--shots 4]
The loop switches OFF -> variant 1 (production) -> 2 -> 3 ... and grabs the L2 window from X11 several times
per mode into captures/ab/<timestamp>_<scene>/<label>_<n>.png plus manifest.json, then returns to variant 1.

Ban-safety: it never sends game input. It only presses the SPARE key of each binding in the A/B config
(XF86Launch5..8, which L2 ignores; vkBasalt reads the global key state with XQueryKeymap) and reads pixels
with XGetImage. The arrows (which L2 also receives) are never pressed. Every switch is confirmed in the
vkBasalt log ("effect variant N" / "effects off"); a switch that does not show up aborts the run.

Requires the client to have been launched with ``./scripts/l2_ctl.sh run <id> --ab``.
"""

from __future__ import annotations

import argparse
import ctypes
import glob
import json
import os
import re
import sys
import time
from dataclasses import dataclass
from typing import Dict, List, Optional, Sequence, TypedDict

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
DEFAULT_CONF = os.path.join(PROJECT_ROOT, "tools", "vkbasalt", "vkBasalt.ab.conf")
DEFAULT_OUT = os.path.join(PROJECT_ROOT, "captures", "ab")
DEFAULT_PROFILE = "l2suda-optimizado-plus"
WINDOW_NAME = "Lineage II"
MAX_VARIANTS = 9


# --------------------------------------------------------------------------- config / plan (pure, tested)

def parse_conf(text: str) -> Dict[str, str]:
    out: Dict[str, str] = {}
    for raw in text.splitlines():
        line = raw.split("#", 1)[0].strip()
        if line and "=" in line:
            k, v = line.split("=", 1)
            out[k.strip()] = v.strip().strip('"')
    return out


def variant_chains(conf: Dict[str, str]) -> Dict[int, List[str]]:
    chains = {1: conf.get("effects", "").split(":")}
    for v in range(2, MAX_VARIANTS + 1):
        if f"effects{v}" not in conf:
            break
        chains[v] = conf[f"effects{v}"].split(":")
    return chains


_LOADED_PREFIX = "vkBasalt info:  "


def chains_from_log(text: str) -> Dict[str, str]:
    """Effect chains the running layer actually loaded (it logs its config at start); the last block wins.

    The disk config can be newer than the client (2026-12-22: a promotion deployed mid-session swapped labels)."""
    blocks: List[Dict[str, str]] = []
    for line in text.splitlines():
        if not line.startswith(_LOADED_PREFIX):
            continue
        body = line[len(_LOADED_PREFIX):]
        if "=" not in body:
            continue
        key, val = (x.strip() for x in body.split("=", 1))
        if key == "effects":
            blocks.append({})
        if blocks and (key == "effects" or (key.startswith("effects") and key[7:].isdigit())):
            blocks[-1][key] = val
    return blocks[-1] if blocks else {}


def with_loaded_chains(conf: Dict[str, str], log_text: str):
    """(conf with the chains the client loaded, True if the disk config differed); unchanged without a log."""
    loaded = chains_from_log(log_text)
    if not loaded:
        return conf, False
    disk = {k: v for k, v in conf.items() if k == "effects" or (k.startswith("effects") and k[7:].isdigit())}
    merged = {k: v for k, v in conf.items() if k not in disk}
    merged.update(loaded)
    return merged, disk != loaded


def _spare(binding: str, what: str) -> str:
    for key in binding.split(":"):
        if key.startswith("XF86"):
            return key
    raise ValueError(f"{what} = '{binding}' no tiene tecla de reserva XF86* (la config A/B debe declararla)")


class SpareKeys(TypedDict):
    toggle: str                # key that turns the whole chain off (XF86Launch*)
    variants: Dict[int, str]   # variant number -> its spare key


def spare_keys(conf: Dict[str, str]) -> SpareKeys:
    chains = variant_chains(conf)
    if len(chains) < 2:
        raise ValueError("la config no declara effects2: no hay variantes que comparar (¿lanzado sin --ab?)")
    return {
        "toggle": _spare(conf.get("toggleKey", ""), "toggleKey"),
        "variants": {v: _spare(conf.get(f"variantKey{v}", ""), f"variantKey{v}") for v in chains},
    }


def variant_label(prod: List[str], chain: List[str]) -> str:
    added = [e for e in chain if e not in prod]
    removed = [e for e in prod if e not in chain]
    if added:
        return "+".join(added)
    if removed:
        return "sin-" + "-".join(removed)
    return "prod"


@dataclass(frozen=True)
class Step:
    action: str               # "select" | "toggle"
    variant: Optional[int]
    expect: Optional[str]     # log line that confirms the switch (None: may legitimately be silent)
    label: Optional[str]      # capture label (None: no capture)


def build_plan(labels: Dict[int, str]) -> List[Step]:
    # "reset" = select 2 then 1 and wait for "effect variant 1": it always logs, whatever state the player left
    # (2026-12-22: effects left OFF on variant 3 made the old blind "select 1" + toggle turn them ON instead).
    plan = [Step("reset", 1, "effect variant 1", None), Step("toggle", None, "effects off", "0_off")]
    for v in sorted(labels):
        plan.append(Step("select", v, f"effect variant {v}", f"{v}_{labels[v]}"))
    plan.append(Step("select", 1, "effect variant 1", None))
    return plan


RESET_ATTEMPTS = 3
STEP_ATTEMPTS = 2


def perform(step: Step, xs, log, keys: SpareKeys, timeout: float = 2.0) -> bool:
    """Press the key(s) of one plan step until the layer log confirms it. A lost press is retried; a toggle is
    retried only after a full timeout without its log line (a late line would otherwise toggle twice)."""
    variants = keys["variants"]
    if step.action == "reset":
        for _ in range(RESET_ATTEMPTS):
            xs.press(variants[2])
            log.wait_for("effect variant 2", timeout=timeout / 2)
            xs.press(variants[1])
            if log.wait_for(step.expect, timeout=timeout):
                return True
        return False
    if step.action == "toggle":
        key = keys["toggle"]
    else:
        assert step.variant is not None, step
        key = variants[step.variant]
    for _ in range(STEP_ATTEMPTS):
        xs.press(key)
        if step.expect is None or log.wait_for(step.expect, timeout=timeout):
            return True
    return False


class LogWatcher:
    """Follows a log file from its current end; each matching line is consumed once."""

    def __init__(self, path: str) -> None:
        self.path = path
        self.pos = os.path.getsize(path)
        self.pending = ""

    def wait_for(self, needle: str, timeout: float = 2.0) -> bool:
        deadline = time.monotonic() + timeout
        while True:
            with open(self.path, encoding="utf-8", errors="replace") as f:
                f.seek(self.pos)
                self.pending += f.read()
                self.pos = f.tell()
            lines = self.pending.split("\n")
            for i, line in enumerate(lines[:-1]):
                if needle in line:
                    self.pending = "\n".join(lines[i + 1:])
                    return True
            if time.monotonic() >= deadline:
                return False
            time.sleep(0.05)


# --------------------------------------------------------------------------- X11 (integration only)

class _XWindowAttributes(ctypes.Structure):
    _fields_ = [("x", ctypes.c_int), ("y", ctypes.c_int), ("width", ctypes.c_int), ("height", ctypes.c_int),
                ("border_width", ctypes.c_int), ("depth", ctypes.c_int), ("visual", ctypes.c_void_p),
                ("root", ctypes.c_ulong), ("class_", ctypes.c_int), ("bit_gravity", ctypes.c_int),
                ("win_gravity", ctypes.c_int), ("backing_store", ctypes.c_int), ("backing_planes", ctypes.c_ulong),
                ("backing_pixel", ctypes.c_ulong), ("save_under", ctypes.c_int), ("colormap", ctypes.c_ulong),
                ("map_installed", ctypes.c_int), ("map_state", ctypes.c_int), ("all_event_masks", ctypes.c_long),
                ("your_event_mask", ctypes.c_long), ("do_not_propagate_mask", ctypes.c_long),
                ("override_redirect", ctypes.c_int), ("screen", ctypes.c_void_p)]


class _XImage(ctypes.Structure):
    _fields_ = [("width", ctypes.c_int), ("height", ctypes.c_int), ("xoffset", ctypes.c_int),
                ("format", ctypes.c_int), ("data", ctypes.c_void_p), ("byte_order", ctypes.c_int),
                ("bitmap_unit", ctypes.c_int), ("bitmap_bit_order", ctypes.c_int), ("bitmap_pad", ctypes.c_int),
                ("depth", ctypes.c_int), ("bytes_per_line", ctypes.c_int), ("bits_per_pixel", ctypes.c_int)]


class X11:
    IS_VIEWABLE = 2
    Z_PIXMAP = 2

    def __init__(self) -> None:
        x = ctypes.CDLL("libX11.so.6")
        t = ctypes.CDLL("libXtst.so.6")
        P, UL = ctypes.c_void_p, ctypes.c_ulong
        x.XOpenDisplay.restype = P
        x.XDefaultRootWindow.restype, x.XDefaultRootWindow.argtypes = UL, [P]
        x.XQueryTree.argtypes = [P, UL, ctypes.POINTER(UL), ctypes.POINTER(UL),
                                 ctypes.POINTER(ctypes.POINTER(UL)), ctypes.POINTER(ctypes.c_uint)]
        x.XFetchName.argtypes = [P, UL, ctypes.POINTER(ctypes.c_char_p)]
        x.XFree.argtypes = [P]
        x.XGetWindowAttributes.argtypes = [P, UL, ctypes.POINTER(_XWindowAttributes)]
        x.XGetImage.restype = ctypes.POINTER(_XImage)
        x.XGetImage.argtypes = [P, UL, ctypes.c_int, ctypes.c_int, ctypes.c_uint, ctypes.c_uint, UL, ctypes.c_int]
        x.XDestroyImage.argtypes = [ctypes.POINTER(_XImage)]
        x.XStringToKeysym.restype, x.XStringToKeysym.argtypes = UL, [ctypes.c_char_p]
        x.XKeysymToKeycode.restype, x.XKeysymToKeycode.argtypes = ctypes.c_ubyte, [P, UL]
        x.XFlush.argtypes = [P]
        t.XTestFakeKeyEvent.argtypes = [P, ctypes.c_uint, ctypes.c_int, UL]
        self.x, self.t = x, t
        self.d = x.XOpenDisplay(None)
        if not self.d:
            raise RuntimeError("no se pudo abrir el display X11 (¿DISPLAY?)")

    def find_window(self, name: str = WINDOW_NAME) -> int:
        found: List[tuple] = []

        def walk(w: int) -> None:
            nm = ctypes.c_char_p()
            if self.x.XFetchName(self.d, w, ctypes.byref(nm)) and nm.value:
                if nm.value.decode(errors="replace") == name:
                    a = _XWindowAttributes()
                    self.x.XGetWindowAttributes(self.d, w, ctypes.byref(a))
                    if a.map_state == self.IS_VIEWABLE:
                        found.append((a.width * a.height, w))
                self.x.XFree(nm)
            root, parent = ctypes.c_ulong(), ctypes.c_ulong()
            kids, n = ctypes.POINTER(ctypes.c_ulong)(), ctypes.c_uint()
            if self.x.XQueryTree(self.d, w, ctypes.byref(root), ctypes.byref(parent), ctypes.byref(kids), ctypes.byref(n)):
                children = [kids[i] for i in range(n.value)]
                if n.value:
                    self.x.XFree(kids)
                for c in children:
                    walk(c)

        walk(self.x.XDefaultRootWindow(self.d))
        if not found:
            raise RuntimeError(f"no hay ninguna ventana visible '{name}' (¿cliente abierto y no minimizado?)")
        return max(found)[1]

    def capture(self, window: int):
        from PIL import Image  # local import: the pure helpers above must not need PIL
        a = _XWindowAttributes()
        self.x.XGetWindowAttributes(self.d, window, ctypes.byref(a))
        img = self.x.XGetImage(self.d, window, 0, 0, a.width, a.height, 0xFFFFFFFF, self.Z_PIXMAP)
        if not img:
            raise RuntimeError("XGetImage falló (¿ventana minimizada?)")
        try:
            xi = img.contents
            if xi.bits_per_pixel != 32:
                raise RuntimeError(f"formato de ventana no soportado ({xi.bits_per_pixel} bpp)")
            buf = ctypes.string_at(xi.data, xi.bytes_per_line * xi.height)
            return Image.frombuffer("RGB", (xi.width, xi.height), buf, "raw", "BGRX", xi.bytes_per_line, 1).copy()
        finally:
            self.x.XDestroyImage(img)

    def press(self, key_name: str, hold: float = 0.15) -> None:
        keycode = self.x.XKeysymToKeycode(self.d, self.x.XStringToKeysym(key_name.encode()))
        if not keycode:
            raise RuntimeError(f"la tecla {key_name} no tiene keycode en este teclado")
        self.t.XTestFakeKeyEvent(self.d, keycode, 1, 0)
        self.x.XFlush(self.d)
        time.sleep(hold)  # vkBasalt polls the key state once per frame
        self.t.XTestFakeKeyEvent(self.d, keycode, 0, 0)
        self.x.XFlush(self.d)


# --------------------------------------------------------------------------- main

_PROFILE_RE = re.compile(r"[/\\]clients[/\\]([^/\\]+)[/\\]system[/\\]L2\.exe(\s|$)", re.IGNORECASE)


def profile_from_cmdline(cmd: str) -> Optional[str]:
    """Profile id of a running client from its command line (clients/<id>/system/L2.exe), None otherwise."""
    mt = _PROFILE_RE.search(cmd)
    return mt.group(1) if mt else None


def resolve_profile(explicit: Optional[str], cmdlines: Sequence[str]) -> str:
    """--profile if given; else the one running client's profile; else (none or ambiguous) DEFAULT_PROFILE."""
    if explicit:
        return explicit
    found = {p for p in (profile_from_cmdline(c) for c in cmdlines) if p}
    return found.pop() if len(found) == 1 else DEFAULT_PROFILE


def running_cmdlines() -> List[str]:
    out = []
    for d in glob.glob("/proc/[0-9]*/cmdline"):
        try:
            with open(d, "rb") as f:
                out.append(f.read().replace(b"\0", b" ").decode(errors="replace"))
        except OSError:
            continue
    return out


def loaded_conf(conf: Dict[str, str], log_path: str) -> Dict[str, str]:
    try:
        with open(log_path, encoding="utf-8", errors="replace") as f:
            merged, stale = with_loaded_chains(conf, f.read())
    except OSError:
        return conf
    if stale:
        print("AVISO: el cliente cargó otras cadenas que la config del disco (relanzar para usar la nueva); "
              "se usan las del log", file=sys.stderr)
    return merged


def run(args: argparse.Namespace) -> int:
    with open(args.conf, encoding="utf-8") as f:
        conf = parse_conf(f.read())
    conf = loaded_conf(conf, args.log)
    chains = variant_chains(conf)
    keys = spare_keys(conf)
    labels = {v: variant_label(chains[1], c) for v, c in chains.items()}
    log = LogWatcher(args.log)
    xs = X11()
    win = int(args.window_id, 0) if args.window_id else xs.find_window(args.window)

    out_dir = os.path.join(args.out, time.strftime("%Y-%m-%d_%H%M%S") + "_" + args.scene)
    os.makedirs(out_dir, exist_ok=True)
    manifest = {"scene": args.scene, "conf": args.conf, "chains": {str(v): c for v, c in chains.items()},
                "labels": {str(v): l for v, l in labels.items()}, "shots": args.shots,
                "interval_s": args.interval, "settle_s": args.settle, "captures": {}}

    try:
        for step in build_plan(labels):
            if not perform(step, xs, log, keys):
                raise RuntimeError(f"el cambio '{step.expect}' no apareció en {args.log} tras reintentar "
                                   "(¿cliente sin --ab, minimizado o cargando zona?)")
            if step.label is None:
                continue
            time.sleep(args.settle)
            files = []
            for i in range(args.shots):
                path = os.path.join(out_dir, f"{step.label}_{i}.png")
                xs.capture(win).save(path)
                files.append(os.path.basename(path))
                time.sleep(args.interval)
            manifest["captures"][step.label] = files
            print(f"[AB] {step.label}: {len(files)} capturas", flush=True)
    except BaseException:
        # never leave the player in a test mode, Ctrl+C included
        try:
            xs.press(keys["variants"][1])
        except Exception:
            pass
        raise
    finally:
        with open(os.path.join(out_dir, "manifest.json"), "w", encoding="utf-8") as f:
            json.dump(manifest, f, indent=2, ensure_ascii=False)
    print(f"[AB] listo: {out_dir}", flush=True)
    return 0


def main(argv: Optional[List[str]] = None) -> int:
    p = argparse.ArgumentParser(description="Bucle A/B automático de capturas vkBasalt (sin input al juego)")
    p.add_argument("--scene", required=True, help="nombre corto de la escena (p.ej. giran-plaza)")
    p.add_argument("--shots", type=int, default=3, help="capturas por modo (default 3)")
    p.add_argument("--interval", type=float, default=0.4, help="segundos entre capturas del mismo modo")
    p.add_argument("--settle", type=float, default=0.5, help="espera tras cambiar de modo antes de capturar")
    p.add_argument("--conf", default=DEFAULT_CONF, help="config vkBasalt A/B desplegada")
    p.add_argument("--profile", default=None, help="perfil (default: el del L2.exe en marcha)")
    p.add_argument("--log", default=None, help="log del cliente (default logs/last_run_<profile>.log)")
    p.add_argument("--out", default=DEFAULT_OUT)
    p.add_argument("--window", default=WINDOW_NAME, help="título de la ventana a capturar")
    p.add_argument("--window-id", default=None, help="id X11 de la ventana (pruebas con ventanas sin título, p.ej. vkcube)")
    args = p.parse_args(argv)
    args.profile = resolve_profile(args.profile, running_cmdlines())
    if args.log is None:
        args.log = os.path.join(PROJECT_ROOT, "logs", f"last_run_{args.profile}.log")
    try:
        return run(args)
    except (RuntimeError, ValueError, OSError) as e:
        print(f"[AB][ERROR] {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
