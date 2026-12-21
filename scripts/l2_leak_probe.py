#!/usr/bin/env python3
"""
L2 Leak Probe: metadata-only verifier for the MSN bridge privacy invariant.

Answers one question: "does a bridge surface event (MsnTree rename, AlarmWnd
toast) make L2.exe send anything to the GameServer (:7777)?"

It ONLY reads the kernel's per-socket TCP counters for the user's own
connections (`ss -tin`: bytes_sent, data_segs_out). It never captures packets,
never reads payloads, never decrypts, never touches L2.exe memory and never
sends anything to :7777 (100% Ban-Safe, read-only metadata).

Modes:
  correlate  Sends SIGUSR1 to the bridge (started with L2_MSN_PROBE=1) N times
             and compares :7777 data segments right after each event against
             control windows halfway between events.
  count      Counts :7777 data segments/bytes over a fixed window (manual
             tests, e.g. typing into a ChatWnd with an empty roster).

Exit codes: 0 CLEAN, 1 LEAK, 2 INCONCLUSIVE / precondition failure.
"""

from __future__ import annotations

import argparse
import bisect
import json
import math
import os
import re
import signal
import subprocess
import sys
import time
from typing import Optional

_HEADER_RE = re.compile(r"^(?:[A-Za-z-]+\s+)?\d+\s+\d+\s+(\S+)\s+(\S+)")
_SIGUSR1_BIT = 1 << (signal.SIGUSR1 - 1)

Counters = tuple[int, int]  # (bytes_sent, data_segs_out)


def parse_ss(text: str) -> dict[str, Counters]:
    """Parse `ss -tinH` output into {"local->peer": (bytes_sent, data_segs_out)}."""
    conns: dict[str, Counters] = {}
    current: Optional[str] = None
    for line in text.splitlines():
        if not line.strip():
            continue
        if not line[0].isspace():
            m = _HEADER_RE.match(line)
            current = f"{m.group(1)}->{m.group(2)}" if m else None
            if current:
                conns[current] = (0, 0)
            continue
        if current is None:
            continue
        b = re.search(r"\bbytes_sent:(\d+)", line)
        d = re.search(r"\bdata_segs_out:(\d+)", line)
        conns[current] = (int(b.group(1)) if b else 0, int(d.group(1)) if d else 0)
    return conns


def total(conns: dict[str, Counters]) -> Counters:
    return (sum(c[0] for c in conns.values()), sum(c[1] for c in conns.values()))


def read_counters(port: int) -> dict[str, Counters]:
    """Kernel TCP counters of established connections to remote :port."""
    proc = subprocess.run(
        ["ss", "-tinH", "state", "established", f"( dport = :{port} )"],
        capture_output=True,
        text=True,
        timeout=3,
        check=False,
    )
    return parse_ss(proc.stdout) if proc.returncode == 0 else {}


def _value_at(samples: list[tuple[float, int]], times: list[float], t: float) -> int:
    idx = bisect.bisect_right(times, t) - 1
    return samples[max(idx, 0)][1]


def analyze(
    samples: list[tuple[float, int]],
    events: list[float],
    window: float,
    period: float,
) -> dict:
    """Compare data-segment growth right after events vs. control windows."""
    n = len(events)
    result: dict = {"events": n, "window_s": window, "period_s": period}
    if not samples or n == 0:
        result.update(verdict="INCONCLUSIVE", reason="sin muestras o sin eventos")
        return result
    times = [t for t, _ in samples]

    def growth(start: float) -> int:
        return _value_at(samples, times, start + window) - _value_at(samples, times, start)

    ev = [growth(t) for t in events]
    ctl = [growth(t + period / 2) for t in events]
    event_hits = sum(1 for g in ev if g > 0)
    control_hits = sum(1 for g in ctl if g > 0)
    result.update(
        event_hits=event_hits,
        control_hits=control_hits,
        event_segs=sum(ev),
        control_segs=sum(ctl),
    )
    if event_hits - control_hits >= max(2, math.ceil(n / 2)):
        result.update(verdict="LEAK", reason="trafico :7777 correlacionado con eventos del puente")
    elif control_hits > n / 2:
        result.update(verdict="INCONCLUSIVE", reason="trafico de fondo demasiado alto: quedate quieto y repite")
    else:
        result.update(verdict="CLEAN", reason="sin trafico :7777 correlacionado con eventos del puente")
    return result


def _handles_sigusr1(pid: int) -> bool:
    try:
        with open(f"/proc/{pid}/status", encoding="ascii") as fh:
            for line in fh:
                if line.startswith("SigCgt:"):
                    return bool(int(line.split()[1], 16) & _SIGUSR1_BIT)
    except OSError:
        return False
    return False


def _find_bridge_pid() -> Optional[int]:
    proc = subprocess.run(["pgrep", "-f", "l2_msn_bridge.py"], capture_output=True, text=True, check=False)
    pids = [int(p) for p in proc.stdout.split() if p.isdigit() and int(p) != os.getpid()]
    return pids[0] if len(pids) == 1 else None


def _emit(result: dict) -> int:
    print(json.dumps(result, ensure_ascii=False))
    return {"CLEAN": 0, "LEAK": 1}.get(result.get("verdict", ""), 2)


def run_correlate(port: int, bridge_pid: Optional[int], events: int, period: float, window: float) -> int:
    # Fail closed BEFORE signalling anything.
    if not read_counters(port):
        return _emit({"verdict": "INCONCLUSIVE", "reason": f"no hay conexion establecida a :{port} (entra al juego)"})
    pid = bridge_pid if bridge_pid is not None else _find_bridge_pid()
    if pid is None:
        return _emit({"verdict": "INCONCLUSIVE", "reason": "no encuentro un unico proceso l2_msn_bridge.py"})
    if not _handles_sigusr1(pid):
        return _emit({"verdict": "INCONCLUSIVE", "reason": f"pid {pid} no atiende SIGUSR1 (lanza con L2_MSN_PROBE=1)"})

    samples: list[tuple[float, int]] = []
    event_times: list[float] = []
    t0 = time.monotonic()
    next_event = t0 + period / 2
    end = t0 + period / 2 + events * period
    while True:
        now = time.monotonic()
        if now >= end:
            break
        samples.append((now - t0, total(read_counters(port))[1]))
        if len(event_times) < events and now >= next_event:
            os.kill(pid, signal.SIGUSR1)
            event_times.append(now - t0)
            next_event += period
        time.sleep(0.02)
    samples.append((time.monotonic() - t0, total(read_counters(port))[1]))
    result = analyze(samples, event_times, window=window, period=period)
    result.update(port=port, bridge_pid=pid)
    return _emit(result)


def run_count(port: int, seconds: float) -> int:
    start = read_counters(port)
    if not start:
        return _emit({"verdict": "INCONCLUSIVE", "reason": f"no hay conexion establecida a :{port}"})
    time.sleep(seconds)
    end = read_counters(port)
    b0, d0 = total({k: v for k, v in start.items() if k in end})
    b1, d1 = total({k: v for k, v in end.items() if k in start})
    print(json.dumps({
        "mode": "count",
        "port": port,
        "seconds": seconds,
        "data_segs": d1 - d0,
        "bytes": b1 - b0,
        "connections": len(end),
    }))
    return 0


def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Metadata-only :7777 leak probe for the MSN bridge")
    sub = ap.add_subparsers(dest="mode", required=True)
    c = sub.add_parser("correlate")
    c.add_argument("--port", type=int, default=7777)
    c.add_argument("--bridge-pid", type=int, default=None)
    c.add_argument("--events", type=int, default=20)
    c.add_argument("--period", type=float, default=6.0)
    c.add_argument("--window", type=float, default=None, help="default: min(1.5, period/4)")
    k = sub.add_parser("count")
    k.add_argument("--port", type=int, default=7777)
    k.add_argument("--seconds", type=float, default=60.0)
    args = ap.parse_args(argv)
    if args.mode == "correlate":
        if args.window is None:
            args.window = min(1.5, args.period / 4)
        if args.window >= args.period / 2:
            ap.error("--window debe ser menor que --period/2")
        return run_correlate(args.port, args.bridge_pid, args.events, args.period, args.window)
    return run_count(args.port, args.seconds)


if __name__ == "__main__":
    sys.exit(main())
