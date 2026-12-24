#!/usr/bin/env python3
"""scripts/l2_stats.py, phase 1 of docs/L2_TELEMETRY_STATS_SPEC.md: sessions, network samples and crash traces in
data/l2_stats.db, ingested by the launcher's cleanup before it trims net_telemetry.log to 200 lines."""
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
sys.path.insert(0, os.path.dirname(__file__))
import l2_stats  # noqa: E402

SCRIPT = os.path.join(ROOT, "scripts", "l2_stats.py")


def ss_block(ts, profile, rtt, rttvar, minrtt, recv_q=0, send_q=0, sent=1000, recv=5000, retrans=None):
    extra = f" retrans:0/{retrans}" if retrans is not None else ""
    return (f"[{ts}] [{profile}]\n"
            f"{recv_q}      {send_q}      10.0.0.2:41072 172.233.14.135:7777\n"
            f"\t bbr wscale:7,9 rto:436 rtt:{rtt}/{rttvar} ato:199 mss:1440 cwnd:60 bytes_sent:{sent} "
            f"bytes_acked:{sent} bytes_received:{recv} segs_out:5642{extra} minrtt:{minrtt} snd_wnd:64896\n")


NETLOG = (
    # the trim leaves a sample cut in half at the top: its lines have no header and are skipped
    "\t bbr rtt:999/1 bytes_sent:1 minrtt:999\n"
    + ss_block("2026-12-24 11:59:30", "l2suda-optimizado", 500, 1, 500)          # before the session
    + ss_block("2026-12-24 12:10:30", "l2suda-optimizado", 235.836, 9.425, 230.19, recv_q=0, send_q=23)
    + ss_block("2026-12-24 12:10:30", "l2suda-optimizado-plus", 180, 2, 170)     # the other client
    + ss_block("2026-12-24 12:11:00", "l2suda-optimizado", 246.337, 19.213, 230.269, recv_q=31, retrans=2)
    + ss_block("2026-12-24 12:11:30", "l2suda-optimizado", 234.92, 7.51, 230.0, retrans=3)
    + ss_block("2026-12-24 12:20:00", "l2suda-optimizado", 600, 1, 600)          # after the session
)

RUN_LOG_137 = """=== L2 Launch [2026-12-24 12:10:00] ===
Profile: l2suda-optimizado | Slot: 1 | Runner: /x/wine | ulimit -n: 131072
DXVK_LOG_LEVEL=error | WINEDEBUG=-all
0024:trace:seh:dispatch_exception code=e06d7363
0024:err:seh:setup_exception stack overflow 1234 bytes in thread 0024
=== L2 Exit [2026-12-24 12:12:00] rc=137 ===
010c:trace:seh:NtGetContextThread after the exit line
"""

RUN_LOG_CLEAN = """=== L2 Launch [2026-12-24 13:00:00] ===
Profile: l2suda-optimizado-plus | Slot: 1 | Runner: /x/wine | ulimit -n: 131072
=== L2 Exit [2026-12-24 13:30:05] rc=0 ===
"""


class TestParsers(unittest.TestCase):
    def test_netlog_samples_by_profile(self):
        samples = l2_stats.parse_netlog(NETLOG)
        mine = [s for s in samples if s.profile == "l2suda-optimizado"]
        self.assertEqual(len(mine), 5)
        self.assertEqual(len(samples), 6, "the half sample at the top is skipped")
        s = mine[1]
        self.assertEqual((s.ts, s.rtt, s.rttvar, s.min_rtt, s.recv_q, s.send_q, s.bytes_sent, s.bytes_recv),
                         ("2026-12-24 12:10:30", 235.836, 9.425, 230.19, 0, 23, 1000, 5000))
        self.assertEqual(mine[2].retrans, 2)
        self.assertEqual(mine[1].retrans, 0)

    def test_run_log(self):
        run = l2_stats.parse_run_log(RUN_LOG_137)
        self.assertEqual((run.profile, run.started_at, run.ended_at, run.exit_code, run.duration_sec),
                         ("l2suda-optimizado", "2026-12-24 12:10:00", "2026-12-24 12:12:00", 137, 120))
        self.assertEqual(run.signature, "SIGKILL")
        self.assertIn("stack overflow", run.excerpt)
        self.assertNotIn("trace:", run.excerpt, "trace channels are noise for a crash excerpt")
        self.assertEqual(l2_stats.parse_run_log(RUN_LOG_CLEAN).signature, "")

    def test_run_log_without_exit_is_not_a_session(self):
        # the launcher aborted before the game, or the game is still running
        self.assertIsNone(l2_stats.parse_run_log(RUN_LOG_137.split("=== L2 Exit")[0]))
        self.assertIsNone(l2_stats.parse_run_log(""))

    def test_signatures(self):
        self.assertEqual(l2_stats.signature(139, []), "SIGSEGV")
        self.assertEqual(l2_stats.signature(1, ["0024:err:seh:x boom", "err:y"]), "0024:err:seh:x boom")
        self.assertEqual(l2_stats.signature(3, []), "rc=3")


class TestIngest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        d = self.tmp.name
        self.db = os.path.join(d, "data", "l2_stats.db")
        self.netlog = os.path.join(d, "net_telemetry.log")
        self.run_log = os.path.join(d, "last_run.log")
        with open(self.netlog, "w") as f:
            f.write(NETLOG)
        with open(self.run_log, "w") as f:
            f.write(RUN_LOG_137)

    def rows(self, sql):
        with sqlite3.connect(self.db) as con:
            return con.execute(sql).fetchall()

    def test_session_with_its_samples_and_crash(self):
        self.assertEqual(l2_stats.ingest(self.db, self.run_log, self.netlog), "ingested")
        (sid, profile, dur, rc, clean, avg, p95, mn, retr, maxq), = self.rows(
            "SELECT id, profile, duration_sec, exit_code, clean_exit, avg_rtt, p95_rtt, min_rtt, retransmits, "
            "max_recv_q FROM sessions")
        self.assertEqual((profile, dur, rc, clean, retr, maxq), ("l2suda-optimizado", 120, 137, 0, 3, 31))
        self.assertAlmostEqual(avg, (235.836 + 246.337 + 234.92) / 3, places=3)
        self.assertAlmostEqual(p95, 246.337, places=3)
        self.assertAlmostEqual(mn, 230.0, places=3)
        self.assertEqual(self.rows("SELECT COUNT(*) FROM net_samples WHERE session_id = %d" % sid), [(3,)])
        (src, rc2, sig, excerpt), = self.rows("SELECT source, exit_code, signature, excerpt FROM crash_traces")
        self.assertEqual((src, rc2, sig), ("wine_log", 137, "SIGKILL"))
        self.assertIn("stack overflow", excerpt)
        self.assertEqual(self.rows("PRAGMA journal_mode"), [("wal",)])

    def test_second_ingest_is_a_no_op(self):
        l2_stats.ingest(self.db, self.run_log, self.netlog)
        self.assertEqual(l2_stats.ingest(self.db, self.run_log, self.netlog), "already")
        self.assertEqual(self.rows("SELECT COUNT(*) FROM sessions"), [(1,)])
        self.assertEqual(self.rows("SELECT COUNT(*) FROM net_samples"), [(3,)])

    def test_clean_session_has_no_crash_trace(self):
        with open(self.run_log, "w") as f:
            f.write(RUN_LOG_CLEAN)
        l2_stats.ingest(self.db, self.run_log, self.netlog)
        self.assertEqual(self.rows("SELECT clean_exit, avg_rtt FROM sessions"), [(1, None)])
        self.assertEqual(self.rows("SELECT COUNT(*) FROM crash_traces"), [(0,)])

    def test_missing_inputs(self):
        os.remove(self.netlog)
        self.assertEqual(l2_stats.ingest(self.db, self.run_log, self.netlog), "ingested")
        self.assertEqual(l2_stats.ingest(self.db, os.path.join(self.tmp.name, "nope.log"), self.netlog), "no-run")

    def test_cli_ingest_and_summary(self):
        res = subprocess.run([sys.executable, SCRIPT, "--db", self.db, "ingest", "--run-log", self.run_log,
                              "--netlog", self.netlog], capture_output=True, text=True)
        self.assertEqual(res.returncode, 0, res.stderr)
        res = subprocess.run([sys.executable, SCRIPT, "--db", self.db, "summary"], capture_output=True, text=True)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("l2suda-optimizado", res.stdout)
        self.assertIn("SIGKILL", res.stdout)
        self.assertIn("Sesiones: 1", res.stdout)

    def test_summary_without_db(self):
        res = subprocess.run([sys.executable, SCRIPT, "--db", self.db, "summary"], capture_output=True, text=True)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("sin sesiones", res.stdout)


class TestLauncherHook(unittest.TestCase):
    def test_exit_records_the_session(self):
        from launcher_tree import LauncherTree
        t = LauncherTree()
        self.addCleanup(t.cleanup)
        res = t.run()
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        db = os.path.join(t.root, "data", "l2_stats.db")
        self.assertTrue(os.path.isfile(db), res.stdout + res.stderr)
        with sqlite3.connect(db) as con:
            self.assertEqual(con.execute("SELECT profile, exit_code FROM sessions").fetchall(), [(t.profile, 0)])
        res = t.script("l2_ctl.sh", "stats")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn(t.profile, res.stdout)

    def test_gitignore_keeps_the_database_out(self):
        res = subprocess.run(["git", "-C", ROOT, "check-ignore", "-q", "data/l2_stats.db"])
        self.assertEqual(res.returncode, 0)


if __name__ == "__main__":
    unittest.main()
