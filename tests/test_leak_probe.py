#!/usr/bin/env python3
"""
TDD tests for scripts/l2_leak_probe.py: a metadata-only (kernel TCP counters
via `ss -ti`) verifier that MSN bridge surfaces never trigger client->server
traffic on the GameServer socket (:7777). Never reads payloads.
"""

import os
import signal
import socket
import subprocess
import sys
import textwrap
import time
import unittest

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
SCRIPTS_DIR = os.path.join(PROJECT_ROOT, "scripts")
TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
PROBE_SCRIPT = os.path.join(SCRIPTS_DIR, "l2_leak_probe.py")
for _p in (SCRIPTS_DIR, TESTS_DIR):
    if _p not in sys.path:
        sys.path.insert(0, _p)

SS_SAMPLE = (
    "0      0      10.0.0.2:50000 1.2.3.4:7777\n"
    "\t cubic wscale:7,7 rto:204 rtt:28.4/2 bytes_sent:1200 bytes_acked:1201 "
    "segs_out:40 segs_in:50 data_segs_out:12 lastsnd:10\n"
    "0      0      10.0.0.2:50001 1.2.3.4:7777\n"
    "\t cubic rtt:30/2 bytes_sent:300 segs_out:9 data_segs_out:3\n"
)


def _fake_client_script(port: int, leak: bool) -> str:
    """A stand-in for L2.exe: holds a TCP conn to :port; leaks on SIGUSR1 if asked."""
    return textwrap.dedent(
        f"""
        import signal, socket, time
        c = socket.create_connection(("127.0.0.1", {port}))
        c.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        def on_usr1(*_):
            if {leak!r}:
                c.sendall(b"0xCE")
        signal.signal(signal.SIGUSR1, on_usr1)
        print("ready", flush=True)
        while True:
            time.sleep(0.05)
        """
    )


class TestLeakProbe(unittest.TestCase):
    def _mod(self):
        import l2_leak_probe  # type: ignore[import-not-found]
        return l2_leak_probe

    def test_parse_ss_sums_counters_per_connection(self):
        mod = self._mod()
        conns = mod.parse_ss(SS_SAMPLE)
        self.assertEqual(len(conns), 2)
        self.assertEqual(conns["10.0.0.2:50000->1.2.3.4:7777"], (1200, 12))
        self.assertEqual(mod.total(conns), (1500, 15))
        self.assertEqual(mod.parse_ss(""), {})

    def test_analyze_flags_event_correlated_traffic_as_leak(self):
        mod = self._mod()
        events = [1.0, 3.0, 5.0, 7.0]
        # one data segment right after every event, nothing in control windows
        samples = [(0.0, 10), (0.9, 10), (1.2, 11), (2.0, 11), (3.1, 12), (4.0, 12),
                   (5.2, 13), (6.0, 13), (7.1, 14), (8.0, 14), (9.0, 14)]
        res = mod.analyze(samples, events, window=0.5, period=2.0)
        self.assertEqual(res["verdict"], "LEAK")
        self.assertEqual(res["event_hits"], 4)
        self.assertEqual(res["control_hits"], 0)

    def test_analyze_clean_when_traffic_is_uncorrelated(self):
        mod = self._mod()
        events = [1.0, 3.0, 5.0, 7.0]
        samples = [(0.0, 10), (2.2, 11), (4.2, 11), (6.3, 11), (8.0, 11), (9.0, 11)]
        res = mod.analyze(samples, events, window=0.5, period=2.0)
        self.assertEqual(res["verdict"], "CLEAN")
        self.assertEqual(res["event_hits"], 0)

    def test_analyze_inconclusive_when_baseline_is_noisy_or_empty(self):
        mod = self._mod()
        events = [1.0, 3.0, 5.0, 7.0]
        noisy = [(t / 10, t) for t in range(0, 95)]  # a segment every 100 ms
        self.assertEqual(mod.analyze(noisy, events, 0.5, 2.0)["verdict"], "INCONCLUSIVE")
        self.assertEqual(mod.analyze([], events, 0.5, 2.0)["verdict"], "INCONCLUSIVE")

    def test_source_never_reads_payloads_or_captures_packets(self):
        with open(PROBE_SCRIPT, encoding="utf-8") as fh:
            src = fh.read()
        for forbidden in ("tcpdump", "AF_PACKET", "SOCK_RAW", "pcap", "/proc/self/mem", "ptrace"):
            self.assertNotIn(forbidden, src)
        self.assertIn('"ss"', src)

    def _run_correlate(self, leak: bool) -> tuple[int, str]:
        srv = socket.socket()
        srv.bind(("127.0.0.1", 0))
        srv.listen()
        port = srv.getsockname()[1]
        child = subprocess.Popen(
            [sys.executable, "-I", "-c", _fake_client_script(port, leak)],
            stdout=subprocess.PIPE,
            text=True,
        )
        try:
            conn, _ = srv.accept()
            self.assertEqual(child.stdout.readline().strip(), "ready")
            proc = subprocess.run(
                [sys.executable, PROBE_SCRIPT, "correlate", "--port", str(port),
                 "--bridge-pid", str(child.pid), "--events", "4",
                 "--period", "0.6", "--window", "0.2"],
                capture_output=True, text=True, timeout=30,
            )
            conn.close()
            return proc.returncode, proc.stdout
        finally:
            child.send_signal(signal.SIGTERM)
            child.wait(timeout=5)
            srv.close()

    def test_correlate_end_to_end_detects_simulated_leak(self):
        code, out = self._run_correlate(leak=True)
        self.assertEqual(code, 1, out)
        self.assertIn('"verdict": "LEAK"', out)

    def test_correlate_end_to_end_reports_clean_without_leak(self):
        code, out = self._run_correlate(leak=False)
        self.assertEqual(code, 0, out)
        self.assertIn('"verdict": "CLEAN"', out)

    def test_correlate_fails_closed_without_game_socket(self):
        proc = subprocess.run(
            [sys.executable, PROBE_SCRIPT, "correlate", "--port", "1",
             "--bridge-pid", str(os.getpid()), "--events", "1", "--period", "0.2"],
            capture_output=True, text=True, timeout=30,
        )
        self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
        self.assertIn("INCONCLUSIVE", proc.stdout)

    def test_count_mode_measures_segments_over_a_window(self):
        srv = socket.socket()
        srv.bind(("127.0.0.1", 0))
        srv.listen()
        port = srv.getsockname()[1]
        c = socket.create_connection(("127.0.0.1", port))
        c.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        a, _ = srv.accept()
        try:
            proc = subprocess.Popen(
                [sys.executable, PROBE_SCRIPT, "count", "--port", str(port), "--seconds", "1.0"],
                stdout=subprocess.PIPE, text=True,
            )
            time.sleep(0.4)
            for _ in range(3):
                c.sendall(b"x")
                time.sleep(0.05)
            out, _ = proc.communicate(timeout=10)
            self.assertEqual(proc.returncode, 0, out)
            self.assertIn('"data_segs": 3', out)
        finally:
            c.close(); a.close(); srv.close()


class TestBridgeProbeHooks(unittest.TestCase):
    def test_probe_plugin_bumps_label_and_toast(self):
        import l2_msn_bridge as mod  # type: ignore[import-not-found]
        p = mod.ProbePlugin()
        self.assertEqual(p.presence_label(), "Probe 0")
        self.assertEqual(p.poll_toasts(), [])
        p.bump()
        self.assertEqual(p.presence_label(), "Probe 1")
        self.assertEqual(p.poll_toasts(), ["Probe 1"])
        self.assertEqual(p.poll_toasts(), [])

    def test_default_plugins_include_probe_only_when_requested(self):
        import l2_msn_bridge as mod  # type: ignore[import-not-found]
        emails = [p.contact.email for p in mod.build_default_plugins(PROJECT_ROOT)]
        self.assertNotIn("probe@l2.local", emails)
        emails = [p.contact.email for p in mod.build_default_plugins(PROJECT_ROOT, probe=True)]
        self.assertEqual(emails[-1], "probe@l2.local")

    def test_request_surface_flush_bypasses_dashboard_interval(self):
        import l2_msn_bridge as mod  # type: ignore[import-not-found]
        from test_msn_bridge import _WireReader  # type: ignore[import-not-found]

        probe = mod.ProbePlugin()
        srv = mod.MsnBridgeServer(
            listen_host="127.0.0.1", dispatch_port=0, ns_port=0, sb_port=0,
            plugins=[probe], poll_interval=0.05, dashboard_interval=3600.0,
            toast_min_interval=0.0,
        )
        srv.start()
        try:
            ns = socket.create_connection(("127.0.0.1", srv.ns_port), timeout=3.0)
            r = _WireReader(ns)
            with ns:
                for line in (b"VER 1 MSNP8 CVR0", b"CVR 2 0x0409 winnt 5.1 i386 MSNMSGR 6.2.0.205 MSMSGS h@l2.local",
                             b"USR 3 TWN I h@l2.local"):
                    ns.sendall(line + b"\r\n")
                    r.read_line()
                r.read_msg()  # profile
                ns.sendall(b"SYN 4 0\r\n")
                for _ in range(5):
                    r.read_line()
                ns.sendall(b"CHG 5 NLN 0\r\n")
                r.read_line(); r.read_line()
                self.assertEqual(r.read_line(), "NLN NLN probe@l2.local Probe%200 0")  # first tick
                probe.bump()
                srv.request_surface_flush()
                self.assertEqual(r.read_line(), "NLN NLN probe@l2.local Probe%201 0")
                sender, _, body = r.read_msg()
                self.assertEqual(sender, "Hotmail")
                self.assertIn(b"From-Addr: Probe 1\r\n", body)
        finally:
            srv.stop()


if __name__ == "__main__":
    unittest.main()
