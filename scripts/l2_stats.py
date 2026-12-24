#!/usr/bin/env python3
"""Phase 1 of docs/L2_TELEMETRY_STATS_SPEC.md: one row per game session in data/l2_stats.db (SQLite, WAL), with
its network samples and, when it did not exit cleanly, a crash trace.

The launcher's cleanup calls `ingest` with the session's logs/last_run_<id>.log and net_telemetry.log, before it
trims the latter to 200 lines (inside the same flock the sampler writes under). Only reads the launcher's own logs:
nothing of the client is opened.

  l2_stats.py [--db F] ingest --run-log F --netlog F   prints ingested | already | no-run
  l2_stats.py [--db F] summary [--limit N]             totals and the last sessions, human readable
"""
import argparse
import math
import os
import re
import sqlite3
import sys
from dataclasses import dataclass
from datetime import datetime
from typing import List, NamedTuple, Optional, Sequence

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
DEFAULT_DB = os.path.join(ROOT, "data", "l2_stats.db")
TS_FMT = "%Y-%m-%d %H:%M:%S"
EXCERPT_LINES = 20
EXCERPT_CHARS = 4000

SCHEMA = """
CREATE TABLE IF NOT EXISTS sessions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    profile TEXT NOT NULL,
    started_at TEXT NOT NULL,
    ended_at TEXT NOT NULL,
    duration_sec INTEGER NOT NULL,
    exit_code INTEGER NOT NULL,
    clean_exit INTEGER NOT NULL,
    mode_tag TEXT DEFAULT 'auto',
    avg_rtt REAL,
    p95_rtt REAL,
    min_rtt REAL,
    retransmits INTEGER DEFAULT 0,
    max_recv_q INTEGER DEFAULT 0,
    avg_fps REAL,
    fps_1_low REAL,
    fps_01_low REAL,
    gpu_temp_max REAL
);
CREATE UNIQUE INDEX IF NOT EXISTS sessions_once ON sessions(profile, started_at);
CREATE TABLE IF NOT EXISTS net_samples (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id INTEGER NOT NULL REFERENCES sessions(id),
    ts TEXT NOT NULL,
    rtt REAL,
    rttvar REAL,
    min_rtt REAL,
    retrans INTEGER DEFAULT 0,
    recv_q INTEGER DEFAULT 0,
    send_q INTEGER DEFAULT 0,
    bytes_sent INTEGER DEFAULT 0,
    bytes_recv INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS crash_traces (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id INTEGER NOT NULL REFERENCES sessions(id),
    ts TEXT NOT NULL,
    source TEXT NOT NULL,
    exit_code INTEGER,
    signature TEXT,
    excerpt TEXT
);
"""

SIGNALS = {6: "SIGABRT", 9: "SIGKILL", 11: "SIGSEGV", 15: "SIGTERM"}

_HEADER = re.compile(r"^\[(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)\] \[([^\]]+)\]$")
_QUEUES = re.compile(r"^(\d+)\s+(\d+)\s+\S+\s+\S+")
_LAUNCH = re.compile(r"^=== L2 Launch \[([^\]]+)\] ===$", re.M)
_EXIT = re.compile(r"^=== L2 Exit \[([^\]]+)\] rc=(-?\d+) ===$", re.M)
_PROFILE = re.compile(r"^Profile: (\S+)", re.M)
_INTERESTING = re.compile(r":err:|Critical|Assertion|General protection|stack overflow|Unhandled", re.I)


class NetSample(NamedTuple):
    ts: str
    profile: str
    rtt: Optional[float]
    rttvar: Optional[float]
    min_rtt: Optional[float]
    retrans: int
    recv_q: int
    send_q: int
    bytes_sent: int
    bytes_recv: int


@dataclass(frozen=True)
class Run:
    profile: str
    started_at: str
    ended_at: str
    exit_code: int
    duration_sec: int
    signature: str
    excerpt: str


def _field(info: str, name: str) -> Optional[str]:
    m = re.search(r"(?:^|\s)" + re.escape(name) + r":(\S+)", info)
    return m.group(1) if m else None


def _num(text: Optional[str]) -> Optional[float]:
    try:
        return float(text) if text is not None else None
    except ValueError:
        return None


def parse_netlog(text: str) -> List[NetSample]:
    """`ss -tin` samples, each `[ts] [profile]` + queue line + info line. Lines without a header before them (the
    half sample the 200-line trim leaves on top) are skipped."""
    out: List[NetSample] = []
    ts = profile = None
    queues = None
    for line in text.splitlines():
        h = _HEADER.match(line)
        if h:
            ts, profile, queues = h.group(1), h.group(2), None
            continue
        if ts is None or profile is None:
            continue
        q = _QUEUES.match(line)
        if q and queues is None:
            queues = (int(q.group(1)), int(q.group(2)))
            continue
        if line.startswith(("\t", " ")) and "rtt:" in line:
            rtt_pair = (_field(line, "rtt") or "").split("/")
            retrans = (_field(line, "retrans") or "0/0").split("/")
            recv_q, send_q = queues or (0, 0)
            out.append(NetSample(
                ts, profile, _num(rtt_pair[0] or None), _num(rtt_pair[1]) if len(rtt_pair) > 1 else None,
                _num(_field(line, "minrtt")), int(_num(retrans[-1]) or 0), recv_q, send_q,
                int(_num(_field(line, "bytes_sent")) or 0), int(_num(_field(line, "bytes_received")) or 0)))
            ts = profile = None  # one connection line per sample: the next one needs its own header
    return out


def signature(exit_code: int, interesting: Sequence[str]) -> str:
    if exit_code > 128:
        return SIGNALS.get(exit_code - 128, f"SIG{exit_code - 128}")
    if interesting:
        return interesting[0][:200]
    return f"rc={exit_code}" if exit_code else ""


def parse_run_log(text: str) -> Optional[Run]:
    """logs/last_run_<id>.log of a finished session; None while it has no exit line (still running or aborted)."""
    launch = _LAUNCH.search(text)
    if not launch:
        return None
    end = _EXIT.search(text, launch.end())
    prof = _PROFILE.search(text, launch.end())
    if not end or not prof:
        return None
    body = text[launch.end():end.start()].splitlines()
    interesting = [ln for ln in body if _INTERESTING.search(ln) and ":trace:" not in ln]
    excerpt = "\n".join(interesting[-EXCERPT_LINES:])[-EXCERPT_CHARS:]
    started, ended, rc = launch.group(1), end.group(1), int(end.group(2))
    try:
        duration = int((datetime.strptime(ended, TS_FMT) - datetime.strptime(started, TS_FMT)).total_seconds())
    except ValueError:
        duration = 0
    return Run(prof.group(1), started, ended, rc, max(duration, 0), signature(rc, interesting), excerpt)


def _p95(values: Sequence[float]) -> Optional[float]:
    if not values:
        return None
    s = sorted(values)
    return s[max(0, math.ceil(0.95 * len(s)) - 1)]


def connect(db: str) -> sqlite3.Connection:
    os.makedirs(os.path.dirname(os.path.abspath(db)), exist_ok=True)
    con = sqlite3.connect(db, timeout=10)
    con.execute("PRAGMA journal_mode = WAL")
    con.execute("PRAGMA synchronous = NORMAL")
    con.executescript(SCHEMA)
    return con


def _read(path: str) -> Optional[str]:
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read()
    except FileNotFoundError:
        return None


def ingest(db: str, run_log: str, netlog: str) -> str:
    text = _read(run_log)
    run = parse_run_log(text) if text is not None else None
    if run is None:
        return "no-run"
    samples = [s for s in parse_netlog(_read(netlog) or "")
               if s.profile == run.profile and run.started_at <= s.ts <= run.ended_at]
    rtts = [s.rtt for s in samples if s.rtt is not None]
    mins = [s.min_rtt for s in samples if s.min_rtt is not None]
    con = connect(db)
    try:
        with con:
            cur = con.execute(
                "INSERT OR IGNORE INTO sessions (profile, started_at, ended_at, duration_sec, exit_code, clean_exit, "
                "avg_rtt, p95_rtt, min_rtt, retransmits, max_recv_q) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (run.profile, run.started_at, run.ended_at, run.duration_sec, run.exit_code,
                 int(run.exit_code == 0), sum(rtts) / len(rtts) if rtts else None, _p95(rtts),
                 min(mins) if mins else None, max((s.retrans for s in samples), default=0),
                 max((s.recv_q for s in samples), default=0)))
            if cur.rowcount == 0:
                return "already"
            sid = cur.lastrowid
            con.executemany(
                "INSERT INTO net_samples (session_id, ts, rtt, rttvar, min_rtt, retrans, recv_q, send_q, bytes_sent, "
                "bytes_recv) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                [(sid, s.ts, s.rtt, s.rttvar, s.min_rtt, s.retrans, s.recv_q, s.send_q, s.bytes_sent, s.bytes_recv)
                 for s in samples])
            if run.exit_code != 0:
                con.execute("INSERT INTO crash_traces (session_id, ts, source, exit_code, signature, excerpt) "
                            "VALUES (?, ?, 'wine_log', ?, ?, ?)",
                            (sid, run.ended_at, run.exit_code, run.signature, run.excerpt))
        return "ingested"
    finally:
        con.close()


def _fmt_ms(v: Optional[float]) -> str:
    return f"{v:.0f}" if v is not None else "-"


def summary(db: str, limit: int) -> str:
    if not os.path.isfile(db):
        return "Estadísticas: sin sesiones registradas todavía (se graban al cerrar el juego).\n"
    con = connect(db)
    try:
        total, clean = con.execute("SELECT COUNT(*), COALESCE(SUM(clean_exit), 0) FROM sessions").fetchone()
        if not total:
            return "Estadísticas: sin sesiones registradas todavía (se graban al cerrar el juego).\n"
        lines = [f"Sesiones: {total} (limpias {clean}, con fallo {total - clean})"]
        for prof, n, secs, avg in con.execute(
                "SELECT profile, COUNT(*), SUM(duration_sec), AVG(avg_rtt) FROM sessions GROUP BY profile "
                "ORDER BY profile"):
            lines.append(f"  {prof}: {n} sesiones, {secs / 3600:.1f} h, RTT medio {_fmt_ms(avg)} ms")
        lines.append("")
        lines.append(f"Últimas {limit}:")
        lines.append(f"  {'inicio':19}  {'perfil':24} {'dur.':>7}  {'RTT med/p95/min':>15}  {'retx':>4}  salida")
        rows = con.execute(
            "SELECT s.started_at, s.profile, s.duration_sec, s.avg_rtt, s.p95_rtt, s.min_rtt, s.retransmits, "
            "s.exit_code, COALESCE(c.signature, '') FROM sessions s LEFT JOIN crash_traces c ON c.session_id = s.id "
            "ORDER BY s.started_at DESC LIMIT ?", (limit,)).fetchall()
        for start, prof, dur, avg, p95, mn, retx, rc, sig in rows:
            rtt = f"{_fmt_ms(avg)}/{_fmt_ms(p95)}/{_fmt_ms(mn)}"
            exit_txt = "ok" if rc == 0 else f"rc={rc} {sig}".strip()
            lines.append(f"  {start:19}  {prof:24} {dur // 60:>4} min  {rtt:>15}  {retx:>4}  {exit_txt}")
        return "\n".join(lines) + "\n"
    finally:
        con.close()


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    ap.add_argument("--db", default=os.environ.get("L2_STATS_DB", DEFAULT_DB))
    sub = ap.add_subparsers(dest="cmd", required=True)
    ing = sub.add_parser("ingest")
    ing.add_argument("--run-log", required=True)
    ing.add_argument("--netlog", required=True)
    summ = sub.add_parser("summary")
    summ.add_argument("--limit", type=int, default=10)
    args = ap.parse_args(argv)
    if args.cmd == "ingest":
        print(ingest(args.db, args.run_log, args.netlog))
    else:
        sys.stdout.write(summary(args.db, args.limit))
    return 0


if __name__ == "__main__":
    sys.exit(main())
