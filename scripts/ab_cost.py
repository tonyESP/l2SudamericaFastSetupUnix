#!/usr/bin/env python3
"""
GPU cost of the vkBasalt A/B variants, measured in-game with nvidia-smi (no game input).

MangoHud's GPU% swings 19..41 % between captures of the same mode, so effect costs were never measured. This
tool alternates OFF / variant 1 / variant 2 (by default) in interleaved cycles whose order rotates each cycle
(cancels thermal and clock drift and order effects), samples `nvidia-smi` continuously, drops the first seconds
after every switch, normalises utilisation by the SM clock and reports GPU milliseconds per frame (at max clock,
for the capped frame rate) per mode, plus paired per-cycle differences with a 95 % interval:
  1-off = whole production chain, 1-2 = what variant 2 removes (in the current A/B: l2gi).

Usage (client launched with ./scripts/l2_ctl.sh run <id> --ab, character parked, camera still):
  ./scripts/ab_cost.py [--cycles 4] [--dwell 8] [--settle 2] [--variants 1,2]
Ban-safety: same as ab_capture.py: only the SPARE key of each binding (XF86Launch5..8) is pressed, every
switch is confirmed in the vkBasalt log, and the player is left on variant 1 with effects on.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import shutil
import subprocess
import sys
import threading
import time
from typing import Dict, List, Optional, Sequence, Tuple, TypedDict

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ab_capture as abc  # noqa: E402

DEFAULT_OUT = os.path.join(abc.PROJECT_ROOT, "captures", "cost")
SMI_PERIOD_MS = 200
# two-sided 95 % Student t for n - 1 degrees of freedom (n = cycles)
_T95 = {1: 12.706, 2: 4.303, 3: 3.182, 4: 2.776, 5: 2.571, 6: 2.447, 7: 2.365, 8: 2.306, 9: 2.262, 10: 2.228}


# --------------------------------------------------------------------------- pure (tested)

def parse_smi(line: str) -> Optional[Tuple[float, float]]:
    """'util, clock' (csv, noheader, nounits) -> (util %, SM MHz); None if a field is missing or N/A."""
    parts = [p.strip() for p in line.strip().split(",")]
    if len(parts) != 2:
        return None
    try:
        return float(parts[0]), float(parts[1])
    except ValueError:
        return None


def build_cycles(modes: Sequence[str], cycles: int) -> List[List[str]]:
    """Each cycle visits every mode once; the starting mode rotates every cycle."""
    n = len(modes)
    return [[modes[(c + i) % n] for i in range(n)] for c in range(cycles)]


def busy_ms(util: float, clock: float, clock_max: float, fps: float) -> float:
    """GPU busy time per frame expressed at max clock: utilisation x frame time x clock / max clock."""
    return util / 100.0 * 1000.0 / fps * clock / clock_max


def window_mean(samples: Sequence[Tuple[float, float]], settle: float) -> Optional[float]:
    """Mean of the values sampled at least `settle` seconds after the switch, None if there are none."""
    vals = [v for t, v in samples if t >= settle]
    return sum(vals) / len(vals) if vals else None


def paired_delta(a: Sequence[float], b: Sequence[float]) -> Tuple[float, float]:
    """Mean of per-cycle differences a - b and its 95 % half-interval (inf with a single cycle)."""
    d = [x - y for x, y in zip(a, b)]
    n = len(d)
    mean = sum(d) / n
    if n < 2:
        return mean, float("inf")
    sd = math.sqrt(sum((x - mean) ** 2 for x in d) / (n - 1))
    return mean, _T95.get(n - 1, 2.0) * sd / math.sqrt(n)


class Summary(TypedDict):
    cycles: int                              # cycles that measured every mode of every pair
    modes: Dict[str, float]                  # mode -> mean GPU ms per frame
    deltas: Dict[str, Tuple[float, float]]   # "a-b" -> (mean difference, 95 % half-width)


def summarize(cycles: List[Dict[str, float]], pairs: Sequence[Tuple[str, str]]) -> Summary:
    full = [c for c in cycles if all(k in c for p in pairs for k in p)]
    modes = sorted({k for c in cycles for k in c})
    return {
        "cycles": len(full),
        "modes": {k: sum(c[k] for c in cycles if k in c) / max(1, sum(1 for c in cycles if k in c)) for k in modes},
        "deltas": {f"{a}-{b}": paired_delta([c[a] for c in full], [c[b] for c in full]) for a, b in pairs},
    }


# --------------------------------------------------------------------------- in-game run

class SmiSampler:
    """Background `nvidia-smi -lms` reader: (monotonic time, util %, SM MHz) tuples."""

    def __init__(self, period_ms: int = SMI_PERIOD_MS) -> None:
        self.samples: List[Tuple[float, float, float]] = []
        self.proc = subprocess.Popen(
            ["nvidia-smi", "--query-gpu=utilization.gpu,clocks.sm", "--format=csv,noheader,nounits",
             f"-lms={period_ms}"], stdout=subprocess.PIPE, text=True)
        self.thread = threading.Thread(target=self._read, daemon=True)
        self.thread.start()

    def _read(self) -> None:
        assert self.proc.stdout is not None
        for line in self.proc.stdout:
            v = parse_smi(line)
            if v:
                self.samples.append((time.monotonic(), v[0], v[1]))

    def between(self, t0: float, t1: float) -> List[Tuple[float, float, float]]:
        return [(t - t0, u, c) for t, u, c in list(self.samples) if t0 <= t <= t1]

    def stop(self) -> None:
        self.proc.terminate()
        try:
            self.proc.wait(timeout=3)
        except subprocess.TimeoutExpired:
            self.proc.kill()


def _max_clock() -> float:
    out = subprocess.run(["nvidia-smi", "--query-gpu=clocks.max.sm", "--format=csv,noheader,nounits"],
                         capture_output=True, text=True, check=True).stdout
    return float(out.strip().splitlines()[0])


class Switcher:
    """Puts the layer in a mode ("off" or a variant number) through the spare keys, confirmed in the log.

    Mirrors basalt.cpp: selecting the ACTIVE variant with effects on logs nothing (so it is skipped), selecting
    any variant while effects are off turns them on and logs "effect variant N"."""

    def __init__(self, xs, log, keys: abc.SpareKeys) -> None:
        self.xs, self.log, self.keys = xs, log, keys
        self.on, self.active = True, 1

    def _do(self, step) -> None:
        if not abc.perform(step, self.xs, self.log, self.keys):
            raise RuntimeError(f"el cambio '{step.expect}' no apareció en el log (¿ventana sin foco o sin --ab?)")

    def reset(self) -> None:
        self._do(abc.Step("reset", 1, "effect variant 1", None))
        self.on, self.active = True, 1

    def to(self, mode: str) -> None:
        if mode == "off":
            if self.on:
                self._do(abc.Step("toggle", None, "effects off", None))
                self.on = False
            return
        v = int(mode)
        if self.on and v == self.active:
            return
        self._do(abc.Step("select", v, f"effect variant {v}", None))
        self.on, self.active = True, v


def run(args: argparse.Namespace) -> int:
    if not shutil.which("nvidia-smi"):
        print("ERROR: nvidia-smi no está disponible", file=sys.stderr)
        return 2
    with open(args.conf, encoding="utf-8") as f:
        conf = abc.parse_conf(f.read())
    conf = abc.loaded_conf(conf, args.log)  # what the running client loaded, not a newer disk config
    chains = abc.variant_chains(conf)
    keys = abc.spare_keys(conf)
    variants = [v.strip() for v in args.variants.split(",") if v.strip()]
    for v in variants:
        if int(v) not in chains:
            print(f"ERROR: la config no tiene la variante {v}", file=sys.stderr)
            return 2
    labels = {"off": "off", **{v: abc.variant_label(chains[1], chains[int(v)]) for v in variants}}
    xs = abc.X11()
    win = xs.find_window(args.window)
    if shutil.which("wmctrl"):  # an unfocused L2 drops to 1 FPS: the layer would not see the keys
        subprocess.run(["wmctrl", "-i", "-a", hex(win)], check=False)
        time.sleep(2.0)
    log = abc.LogWatcher(args.log)
    sw = Switcher(xs, log, keys)
    clock_max = _max_clock()
    smi = SmiSampler()
    plan = build_cycles(["off"] + variants, args.cycles)
    cycles: List[Dict[str, float]] = []
    raw: List[Dict[str, object]] = []
    try:
        sw.reset()
        for ci, cyc in enumerate(plan):
            means: Dict[str, float] = {}
            for mode in cyc:
                sw.to(mode)
                t0 = time.monotonic()
                wall0 = time.time()  # to cross with MangoHud CSV logs
                time.sleep(args.dwell)
                win_s = smi.between(t0, time.monotonic())
                vals = [(t, busy_ms(u, c, clock_max, args.fps)) for t, u, c in win_s]
                mean = window_mean(vals, args.settle)
                raw.append({"cycle": ci, "mode": mode, "wall_start": wall0, "wall_end": time.time(), "samples": win_s})
                if mean is not None:
                    means[mode] = mean
                print(f"[COST] ciclo {ci + 1}/{len(plan)} {labels[mode]:>12s}: "
                      f"{mean if mean is not None else float('nan'):.2f} ms", flush=True)
            cycles.append(means)
    finally:
        smi.stop()
        try:
            sw.reset()  # never leave the player in a test mode
        except Exception as exc:  # noqa: BLE001
            print(f"AVISO: no se pudo volver a la variante 1: {exc}", file=sys.stderr)

    pairs = [("1", "off")] + [("1", v) for v in variants if v != "1"]
    s = summarize(cycles, pairs)
    print(f"\nCoste GPU por frame (ms a reloj máximo {clock_max:.0f} MHz, {args.fps:.0f} FPS, "
          f"{s['cycles']} ciclos):")
    for k, v in s["modes"].items():
        print(f"  {labels[k]:>14s}: {v:.2f} ms")
    for k, (mean, half) in s["deltas"].items():
        a, b = k.split("-")
        print(f"  {labels[a]} - {labels[b]}: {mean:+.2f} ± {half:.2f} ms")
    os.makedirs(args.out, exist_ok=True)
    path = os.path.join(args.out, time.strftime("%Y-%m-%d_%H%M%S") + (f"_{args.scene}" if args.scene else "") + ".json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump({"labels": labels, "chains": {str(k): v for k, v in chains.items()}, "clock_max": clock_max,
                   "fps": args.fps, "dwell": args.dwell, "settle": args.settle, "cycles": cycles,
                   "summary": s, "raw": raw}, f, indent=1, default=str)
    print(f"[COST] datos: {path}")
    return 0


def main(argv: Optional[List[str]] = None) -> int:
    p = argparse.ArgumentParser(description="Coste GPU de las variantes A/B de vkBasalt (nvidia-smi, sin input al juego)")
    p.add_argument("--cycles", type=int, default=4)
    p.add_argument("--dwell", type=float, default=8.0, help="segundos por modo y ciclo")
    p.add_argument("--settle", type=float, default=2.0, help="segundos descartados tras cada cambio")
    p.add_argument("--variants", default="1,2", help="variantes a medir además de OFF (p.ej. 1,2)")
    p.add_argument("--fps", type=float, default=60.0, help="tope de FPS del perfil (d3d9.maxFrameRate)")
    p.add_argument("--scene", default="", help="etiqueta opcional para el archivo de resultados")
    p.add_argument("--conf", default=abc.DEFAULT_CONF)
    p.add_argument("--profile", default=None, help="perfil (default: el del L2.exe en marcha)")
    p.add_argument("--log", default=None)
    p.add_argument("--out", default=DEFAULT_OUT)
    p.add_argument("--window", default=abc.WINDOW_NAME)
    args = p.parse_args(argv)
    if args.log is None:
        args.profile = abc.resolve_profile(args.profile, abc.running_cmdlines())
        args.log = os.path.join(abc.PROJECT_ROOT, "logs", f"last_run_{args.profile}.log")
    return run(args)


if __name__ == "__main__":
    sys.exit(main())
