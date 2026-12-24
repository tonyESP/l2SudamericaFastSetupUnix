#!/usr/bin/env python3
"""
What limits the frame rate, second by second, in a real L2 session (T1 FPS drops, T2 stutters).

MangoHud 32-bit logs gpu_load = 0 on this hybrid laptop and its cpu_load is an average over 16 threads, so it
cannot tell a saturated UE2.5 main thread from a busy GPU or a disk stall. This tool has two parts:

  record   samples, every --period seconds, nvidia-smi (GPU util, SM clock, power, pstate) and the CPU time of
           every thread of L2.exe from /proc (percent of ONE core), plus the bytes the process read from disk.
           Passive and from outside Wine: no game input, nothing injected, nothing written to the client.
           Waits for L2.exe and stops when it exits. Output: logs/perf_<date>.jsonl
  analyze  joins a probe file with a MangoHud CSV (wall clock: CSV start from its file name + `elapsed`) in
           1-second windows and classifies each one:
             tope      >= 57 FPS (the 60 FPS cap is the limit)
             tiron     a frame >= 250 ms in the window (stutter)
             gpu       GPU utilisation >= 90 %
             cpu-hilo  the busiest thread >= 90 % of one core (single-thread bound: game or dxvk-cs)
             otro      none of the above (waits, sync, throttling...)
             menu      >= 150 FPS (menus, loading screens; excluded)
             sin-foco  the game window was not focused (L2 throttles itself to 1 FPS; excluded)
Usage:
  ./scripts/perf_probe.py record [--period 0.5]        # start before or after the game, Ctrl+C to stop
  (the MangoHud CSV needs the client launched with `l2_ctl.sh run <id> --mangohud`, then Shift_L+F2)
  ./scripts/perf_probe.py analyze [--mangohud CSV] [--probe JSONL] [--json]   # default: latest of each in logs/
Caveat: a Wine thread that spins while waiting also reads ~100 %, so "cpu-hilo" means "one thread is the
bottleneck or spins"; the thread name (L2.exe main thread vs dxvk-cs / dxvk-submit) says which.
"""

from __future__ import annotations

import argparse
import glob
import json
import os
import re
import statistics
import subprocess
import sys
import threading
import time
from collections import Counter, defaultdict
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
LOGS_DIR = os.environ.get("L2_LOGS_DIR", os.path.join(PROJECT_ROOT, "logs"))
L2_PATTERN = re.compile(r"[/\\]L2\.exe(\s|$)", re.IGNORECASE)

STALL_MS = 250.0
CAP_FPS = 57.0
MENU_FPS = 150.0
BUSY_PCT = 90.0
TOP_N = 6

Threads = Dict[int, Tuple[str, int]]


# --------------------------------------------------------------------------- pure (tested)

def parse_stat(text: str) -> Optional[Tuple[str, int, int]]:
    """/proc/.../stat -> (comm, utime + stime ticks, last CPU); None if malformed. comm may contain ') '."""
    lo, hi = text.find("("), text.rfind(")")
    if lo < 0 or hi < lo:
        return None
    rest = text[hi + 1:].split()
    try:
        return text[lo + 1:hi], int(rest[11]) + int(rest[12]), int(rest[36])
    except (IndexError, ValueError):
        return None


def parse_smi(line: str) -> Optional[Tuple[float, float, Optional[float], str]]:
    """'util, sm MHz, power W, pstate' -> tuple; power may be N/A (None), util/clock may not."""
    parts = [p.strip() for p in line.strip().split(",")]
    if len(parts) != 4:
        return None
    try:
        util, clock = float(parts[0]), float(parts[1])
    except ValueError:
        return None
    try:
        power: Optional[float] = float(parts[2])
    except ValueError:
        power = None
    return util, clock, power, parts[3]


def parse_xprop_window(text: str) -> Optional[str]:
    """`xprop -root _NET_ACTIVE_WINDOW` -> window id, None when no window is active."""
    mt = re.search(r"window id # (0x[0-9a-fA-F]+)", text)
    return mt.group(1) if mt and int(mt.group(1), 16) else None


def parse_xprop_pid(text: str) -> Optional[int]:
    mt = re.search(r"_NET_WM_PID\(CARDINAL\) = (\d+)", text)
    return int(mt.group(1)) if mt else None


def thread_usage(prev: Threads, cur: Threads, dt: float, hz: int) -> List[Tuple[int, str, float]]:
    """Percent of one core per thread between two samples, busiest first. New threads count from zero."""
    if dt <= 0:
        return []
    out = []
    for tid, (comm, ticks) in cur.items():
        before = prev.get(tid, (comm, 0))[1]
        out.append((tid, comm, round(100.0 * (ticks - before) / hz / dt, 1)))
    out.sort(key=lambda x: -x[2])
    return out


def mangohud_start(path: str) -> float:
    """Epoch of a MangoHud log from its name L2_YYYY-MM-DD_HH-MM-SS.csv (local time)."""
    mt = re.search(r"(\d{4}-\d{2}-\d{2}_\d{2}-\d{2}-\d{2})\.csv$", os.path.basename(path))
    if not mt:
        raise ValueError(f"nombre de log MangoHud inesperado: {path}")
    return time.mktime(time.strptime(mt.group(1), "%Y-%m-%d_%H-%M-%S"))


def read_mangohud(path: str) -> List[Tuple[float, float]]:
    """(wall-clock time, frametime ms) per logged frame."""
    t0 = mangohud_start(path)
    frames: List[Tuple[float, float]] = []
    with open(path, encoding="utf-8", errors="replace") as f:
        cols: Optional[List[str]] = None
        for line in f:
            parts = line.strip().split(",")
            if cols is None:
                if parts and parts[0] == "fps":
                    cols = parts
                continue
            if len(parts) != len(cols):
                continue
            try:
                ft = float(parts[cols.index("frametime")])
                el = float(parts[cols.index("elapsed")])
            except ValueError:
                continue
            frames.append((t0 + el / 1e9, ft))
    return frames


def bin_frames(frames: Iterable[Tuple[float, float]], width: float = 1.0) -> Dict[int, Dict[str, float]]:
    """1-second windows keyed by int(epoch): fps = frames / summed frame time, max frametime."""
    acc: Dict[int, List[float]] = defaultdict(list)
    for t, ft in frames:
        acc[int(t // width)].append(ft)
    return {k: {"fps": 1000.0 * len(v) / sum(v), "max_ft": max(v)} for k, v in acc.items() if sum(v) > 0}


def classify(fps: float, max_ft: float, gpu: Optional[float], main: Optional[float],
             focused: Optional[bool] = None) -> str:
    if focused is False:
        return "sin-foco"
    if fps >= MENU_FPS:
        return "menu"
    if max_ft >= STALL_MS:
        return "tiron"
    if fps >= CAP_FPS:
        return "tope"
    if main is None:
        return "sin-datos"
    if gpu is not None and gpu >= BUSY_PCT:
        return "gpu"
    if main >= BUSY_PCT:
        return "cpu-hilo"
    return "otro"


def join(windows: Dict[int, Dict[str, float]], probe: Sequence[Dict]) -> List[Dict]:
    """One row per MangoHud window with the probe samples taken inside it."""
    by_sec: Dict[int, List[Dict]] = defaultdict(list)
    for s in probe:
        by_sec[int(s["t"])].append(s)
    rows = []
    for sec in sorted(windows):
        w, ss = windows[sec], by_sec.get(sec, [])
        gpus = [s["gpu"] for s in ss if s.get("gpu") is not None]
        tops = [s["threads"][0] for s in ss if s.get("threads")]
        gpu = statistics.mean(gpus) if gpus else None
        main = statistics.mean(t[2] for t in tops) if tops else None
        top = Counter(t[1] for t in tops).most_common(1)[0][0] if tops else None
        foc = [s["focused"] for s in ss if s.get("focused") is not None]
        focused = all(foc) if foc else None
        rows.append({
            "t": sec, "fps": w["fps"], "max_ft": w["max_ft"], "gpu": gpu, "main": main, "top": top,
            "io_read": sum(s.get("io_read") or 0 for s in ss),
            "mhz": statistics.mean(s["top_mhz"] for s in ss if s.get("top_mhz")) if any(
                s.get("top_mhz") for s in ss) else None,
            "focused": focused,
            "class": classify(w["fps"], w["max_ft"], gpu, main, focused),
        })
    return rows


def summarize(rows: Sequence[Dict]) -> Dict:
    played = [r for r in rows if r["class"] not in ("menu", "sin-foco")]
    n = len(played)
    classes = {}
    for cls in sorted({r["class"] for r in played}):
        rs = [r for r in played if r["class"] == cls]
        gpus = [r["gpu"] for r in rs if r["gpu"] is not None]
        mains = [r["main"] for r in rs if r["main"] is not None]
        classes[cls] = {
            "seconds": len(rs), "share": len(rs) / n,
            "fps_median": statistics.median(r["fps"] for r in rs),
            "gpu_mean": statistics.mean(gpus) if gpus else None,
            "main_mean": statistics.mean(mains) if mains else None,
        }
    tops = Counter(r["top"] for r in played if r["top"])
    top_threads = [(name, cnt / n) for name, cnt in tops.most_common(5)]
    stalls = sorted((r for r in played if r["class"] == "tiron"), key=lambda r: -r["max_ft"])[:10]
    return {"seconds": n, "unfocused_seconds": sum(1 for r in rows if r["class"] == "sin-foco"), "fps_median": statistics.median(r["fps"] for r in played) if played else None,
            "classes": classes, "top_threads": top_threads, "worst_stalls": stalls}


# --------------------------------------------------------------------------- record (in-game)

def find_l2_pid() -> Optional[int]:
    """The L2.exe process with the most threads (Wine may show a preloader stub with the same cmdline)."""
    best: Optional[Tuple[int, int]] = None
    for d in glob.glob("/proc/[0-9]*"):
        try:
            with open(os.path.join(d, "cmdline"), "rb") as f:
                cmd = f.read().replace(b"\0", b" ").decode(errors="replace")
            if not L2_PATTERN.search(cmd):
                continue
            n = len(os.listdir(os.path.join(d, "task")))
        except OSError:
            continue
        pid = int(os.path.basename(d))
        if best is None or n > best[1]:
            best = (pid, n)
    return best[0] if best else None


def read_threads(pid: int) -> Tuple[Threads, Dict[int, int]]:
    threads: Threads = {}
    cpus: Dict[int, int] = {}
    for d in glob.glob(f"/proc/{pid}/task/[0-9]*"):
        try:
            with open(os.path.join(d, "stat")) as f:
                st = parse_stat(f.read())
        except OSError:
            continue
        if st:
            tid = int(os.path.basename(d))
            threads[tid] = (st[0], st[1])
            cpus[tid] = st[2]
    return threads, cpus


def read_io(pid: int) -> Optional[int]:
    try:
        with open(f"/proc/{pid}/io") as f:
            for line in f:
                if line.startswith("read_bytes:"):
                    return int(line.split()[1])
    except (OSError, ValueError):
        pass
    return None


def game_focused(pid: int) -> Optional[bool]:
    """True if the focused X11 window belongs to `pid` (Wine sets _NET_WM_PID); None without X/xprop."""
    try:
        act = subprocess.run(["xprop", "-root", "_NET_ACTIVE_WINDOW"], capture_output=True, text=True, timeout=1)
        win = parse_xprop_window(act.stdout)
        if win is None:
            return False
        own = subprocess.run(["xprop", "-id", win, "_NET_WM_PID"], capture_output=True, text=True, timeout=1)
    except (OSError, subprocess.TimeoutExpired):
        return None
    wpid = parse_xprop_pid(own.stdout)
    return None if wpid is None and act.returncode else wpid == pid


def cpu_mhz(cpu: int) -> Optional[float]:
    try:
        with open(f"/sys/devices/system/cpu/cpu{cpu}/cpufreq/scaling_cur_freq") as f:
            return int(f.read()) / 1000.0
    except (OSError, ValueError):
        return None


class SmiReader:
    """Latest nvidia-smi sample from a background `-lms` stream (no-op without nvidia-smi)."""

    def __init__(self, period_ms: int) -> None:
        self.last: Optional[Tuple[float, float, Optional[float], str]] = None
        try:
            self.proc: Optional[subprocess.Popen] = subprocess.Popen(
                ["nvidia-smi", "--query-gpu=utilization.gpu,clocks.sm,power.draw,pstate",
                 "--format=csv,noheader,nounits", f"-lms={period_ms}"],
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
        except OSError:
            self.proc = None
            return
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self) -> None:
        assert self.proc is not None and self.proc.stdout is not None
        for line in self.proc.stdout:
            v = parse_smi(line)
            if v:
                self.last = v

    def stop(self) -> None:
        if self.proc:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                self.proc.kill()


def record(args: argparse.Namespace) -> int:
    hz = os.sysconf("SC_CLK_TCK")
    print("[perf_probe] esperando a L2.exe…", flush=True)
    pid = None
    while pid is None:
        pid = find_l2_pid()
        if pid is None:
            time.sleep(1.0)
    os.makedirs(LOGS_DIR, exist_ok=True)
    out = args.out or os.path.join(LOGS_DIR, time.strftime("perf_%Y-%m-%d_%H-%M-%S.jsonl"))
    smi = SmiReader(int(args.period * 1000))
    print(f"[perf_probe] L2.exe pid {pid} → {out} (Ctrl+C para parar)", flush=True)
    prev, _ = read_threads(pid)
    prev_io, prev_t = read_io(pid), time.monotonic()
    n = 0
    try:
        with open(out, "w") as f:
            while os.path.exists(f"/proc/{pid}"):
                time.sleep(args.period)
                cur, cpus = read_threads(pid)
                io, now = read_io(pid), time.monotonic()
                if not cur:
                    break
                usage = thread_usage(prev, cur, now - prev_t, hz)
                g = smi.last
                top_cpu = cpus.get(usage[0][0]) if usage else None
                f.write(json.dumps({
                    "t": round(time.time(), 3),
                    "gpu": g[0] if g else None, "sm_mhz": g[1] if g else None,
                    "gpu_w": g[2] if g else None, "pstate": g[3] if g else None,
                    "proc_pct": round(sum(u[2] for u in usage), 1),
                    "threads": [list(u) for u in usage[:TOP_N]],
                    "top_cpu": top_cpu, "top_mhz": cpu_mhz(top_cpu) if top_cpu is not None else None,
                    "focused": game_focused(pid),
                    "io_read": (io - prev_io) if io is not None and prev_io is not None else None,
                }) + "\n")
                f.flush()
                prev, prev_io, prev_t = cur, io, now
                n += 1
    except KeyboardInterrupt:
        pass
    finally:
        smi.stop()
    print(f"[perf_probe] {n} muestras en {out}")
    return 0


# --------------------------------------------------------------------------- analyze

def _latest(pattern: str) -> Optional[str]:
    files = sorted(glob.glob(os.path.join(LOGS_DIR, pattern)), key=os.path.getmtime)
    return files[-1] if files else None


def _fmt(v: Optional[float], spec: str = ".0f") -> str:
    return "—" if v is None else format(v, spec)


def analyze(args: argparse.Namespace) -> int:
    mh = args.mangohud or _latest("L2_????-??-??_??-??-??.csv")
    pr = args.probe or _latest("perf_*.jsonl")
    if not mh or not pr:
        print("[perf_probe] falta el CSV de MangoHud o el .jsonl del probe en logs/", file=sys.stderr)
        return 2
    with open(pr) as f:
        probe = [json.loads(line) for line in f if line.strip()]
    rows = join(bin_frames(read_mangohud(mh)), probe)
    overlap = [r for r in rows if r["class"] not in ("sin-datos", "menu")]
    if not overlap:
        print(f"[perf_probe] {os.path.basename(mh)} y {os.path.basename(pr)} no se solapan en el tiempo",
              file=sys.stderr)
        return 3
    s = summarize(rows)
    if args.json:
        print(json.dumps(s, indent=2))
        return 0
    print(f"MangoHud: {os.path.basename(mh)}   probe: {os.path.basename(pr)}")
    print(f"{s['seconds']} s jugados con foco (+{s['unfocused_seconds']} s sin foco, excluidos), "
          f"FPS mediana {_fmt(s['fps_median'])}\n")
    print(f"{'clase':<10}{'s':>6}{'%':>7}{'FPS med':>9}{'GPU %':>8}{'hilo %':>8}")
    for cls, c in sorted(s["classes"].items(), key=lambda kv: -kv[1]["seconds"]):
        print(f"{cls:<10}{c['seconds']:>6}{100 * c['share']:>6.0f}%{c['fps_median']:>9.0f}"
              f"{_fmt(c['gpu_mean']):>8}{_fmt(c['main_mean']):>8}")
    print("\nhilo más ocupado (% del tiempo): " + ", ".join(f"{n} {100 * v:.0f} %" for n, v in s["top_threads"]))
    if s["worst_stalls"]:
        print("\npeores tirones:")
        for r in s["worst_stalls"]:
            print(f"  {time.strftime('%H:%M:%S', time.localtime(r['t']))}  {r['max_ft']:>6.0f} ms  "
                  f"GPU {_fmt(r['gpu'])} %  hilo {_fmt(r['main'])} % ({r['top'] or '—'})  "
                  f"disco {r['io_read'] / 1e6:.1f} MB")
    return 0


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("record", help="muestrear GPU e hilos de L2.exe")
    r.add_argument("--period", type=float, default=0.5)
    r.add_argument("--out")
    a = sub.add_parser("analyze", help="cruzar con el CSV de MangoHud")
    a.add_argument("--mangohud")
    a.add_argument("--probe")
    a.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    try:
        return record(args) if args.cmd == "record" else analyze(args)
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    sys.exit(main())
