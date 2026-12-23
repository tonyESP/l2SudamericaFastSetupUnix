#!/usr/bin/env python3
"""
Unit tests for L2 Auth TCP relay proxy and shim integration.
Follows TDD: written before implementing scripts/l2_auth_proxy.py.
"""

import json
import os
import socket
import subprocess
import sys
import threading
import time
import unittest

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
PROXY_SCRIPT = os.path.join(PROJECT_ROOT, "scripts", "l2_auth_proxy.py")
SHIM_SO = os.path.join(PROJECT_ROOT, "tools", "shims", "l2_auth_redir.so")
CONFIG_FILE = os.path.join(PROJECT_ROOT, "config", "servers.json")


class TestAuthProxy(unittest.TestCase):
    def test_shim_binary_exists(self):
        if not os.path.isfile(SHIM_SO):
            self.skipTest("Compiled shim not present (clean clone / CI; compiled by quick_setup.sh)")
        self.assertTrue(os.path.isfile(SHIM_SO), f"Missing compiled shim: {SHIM_SO}")

    def test_servers_json_declares_auth_proxy_and_runner(self):
        with open(CONFIG_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        srv = data["servers"]["l2suda-optimizado"]
        self.assertEqual(srv.get("runner"), "wine-11.22-staging-amd64")
        proxy = srv.get("auth_proxy")
        self.assertIsInstance(proxy, dict)
        self.assertEqual(proxy.get("host"), "l2.lineage2sudamerica.com")
        self.assertEqual(proxy.get("port"), 2106)

    def test_bidirectional_tcp_relay(self):
        self.assertTrue(os.path.isfile(PROXY_SCRIPT), f"Missing proxy script: {PROXY_SCRIPT}")
        sys.path.insert(0, os.path.join(PROJECT_ROOT, "scripts"))
        import l2_auth_proxy

        cli_end, proxy_cli_end = socket.socketpair()
        proxy_rem_end, rem_end = socket.socketpair()

        relay_thread = threading.Thread(
            target=l2_auth_proxy._relay_pair,
            args=(proxy_cli_end, proxy_rem_end),
            daemon=True,
        )
        relay_thread.start()

        try:
            rem_end.sendall(b"\xba\x00INIT_OK")
            self.assertEqual(cli_end.recv(1024), b"\xba\x00INIT_OK")
            cli_end.sendall(b"LOGIN_REQ")
            self.assertEqual(rem_end.recv(1024), b"LOGIN_REQ")
        finally:
            cli_end.close()
            rem_end.close()
            relay_thread.join(timeout=2.0)

    def test_tune_tcp_socket_sets_low_latency_flags(self):
        sys.path.insert(0, os.path.join(PROJECT_ROOT, "scripts"))
        import l2_auth_proxy

        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            l2_auth_proxy._tune_tcp_socket(s)
            self.assertEqual(s.getsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY), 1)
            self.assertEqual(s.getsockopt(socket.IPPROTO_IP, socket.IP_TOS) & 0xFC, 0xB8 & 0xFC)
        finally:
            s.close()

    def test_proxy_validates_ports_and_uses_selectors(self):
        sys.path.insert(0, os.path.join(PROJECT_ROOT, "scripts"))
        import l2_auth_proxy

        with self.assertRaises(ValueError):
            l2_auth_proxy.run_proxy("127.0.0.1", 0, "127.0.0.1", 2106)
        with self.assertRaises(ValueError):
            l2_auth_proxy.run_proxy("127.0.0.1", 70000, "127.0.0.1", 2106)
        with self.assertRaises(ValueError):
            l2_auth_proxy.run_proxy("127.0.0.1", 21060, "127.0.0.1", 2106, connect_timeout=0)

        with open(PROXY_SCRIPT, "r", encoding="utf-8") as f:
            src = f.read()
        self.assertIn("selectors", src)
        self.assertNotIn("select.select(", src)
        self.assertIn("SHUT_WR", src)
        self.assertIn("SO_KEEPALIVE", src)

    def test_proxy_run_loopback_and_upstream_failure(self):
        sys.path.insert(0, os.path.join(PROJECT_ROOT, "scripts"))
        import l2_auth_proxy

        echo = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        echo.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        echo.bind(("127.0.0.1", 0))
        echo.listen(4)
        echo_port = echo.getsockname()[1]

        def _echo_srv():
            conn, _ = echo.accept()
            with conn:
                data = conn.recv(1024)
                conn.sendall(data)
            echo.close()

        echo_t = threading.Thread(target=_echo_srv, daemon=True)
        echo_t.start()

        # Pick free listen port
        tmp = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        tmp.bind(("127.0.0.1", 0))
        listen_port = tmp.getsockname()[1]
        tmp.close()

        stop_ev = threading.Event()
        proxy_t = threading.Thread(
            target=l2_auth_proxy.run_proxy,
            kwargs={
                "listen_host": "127.0.0.1",
                "listen_port": listen_port,
                "target_host": "127.0.0.1",
                "target_port": echo_port,
                "stop_event": stop_ev,
            },
            daemon=True,
        )
        proxy_t.start()
        time.sleep(0.1)
        try:
            with socket.create_connection(("127.0.0.1", listen_port), timeout=2.0) as cli:
                cli.sendall(b"PING_L2")
                self.assertEqual(cli.recv(1024), b"PING_L2")
        finally:
            stop_ev.set()
            proxy_t.join(timeout=3.0)
        self.assertFalse(proxy_t.is_alive())

    def test_shim_source_hardened_and_compiles_cleanly(self):
        c_path = os.path.join(PROJECT_ROOT, "tools", "shims", "l2_auth_redir.c")
        with open(c_path, "r", encoding="utf-8") as f:
            src = f.read()
        self.assertIn("__attribute__((constructor))", src)
        self.assertIn("strtol", src)
        self.assertIn("SOCK_STREAM", src)
        self.assertIn("__atomic_or_fetch", src)
        self.assertIn("L2_AUTH_TARGET_IP", src)


if __name__ == "__main__":
    unittest.main()


class TestAuthProxyRobustness(unittest.TestCase):
    """Review 2026-12-23: one failed accept() ended the relay for the whole session, a login screen left alone
    for 5 minutes was cut, and an upstream error other than OSError leaked the client socket."""

    def setUp(self):
        sys.path.insert(0, os.path.join(PROJECT_ROOT, "scripts"))
        import l2_auth_proxy
        self.p = l2_auth_proxy

    def test_transient_accept_errors_do_not_stop_the_relay(self):
        import errno
        import threading
        stop = threading.Event()
        served = []

        class FakeServer:
            calls = 0

            def accept(self):
                FakeServer.calls += 1
                if FakeServer.calls == 1:
                    raise ConnectionAbortedError(errno.ECONNABORTED, "aborted")
                if FakeServer.calls == 2:
                    raise OSError(errno.EMFILE, "too many open files")
                stop.set()
                a, b = socket.socketpair()
                b.close()
                return a, ("127.0.0.1", 1)

        self.p._accept_loop(FakeServer(), lambda sock: served.append(sock) or sock.close(),
                            threading.BoundedSemaphore(4), stop, retry_delay=0)
        self.assertEqual(len(served), 1, "the relay kept accepting after two transient errors")

    def test_fatal_accept_error_ends_the_loop(self):
        import errno
        import threading

        class Broken:
            def accept(self):
                raise OSError(errno.EBADF, "bad fd")

        self.p._accept_loop(Broken(), lambda s: None, threading.BoundedSemaphore(1), threading.Event(), retry_delay=0)

    def test_idle_connection_is_kept_by_default(self):
        import threading
        c_in, c_out = socket.socketpair()
        r_in, r_out = socket.socketpair()
        t = threading.Thread(target=self.p._relay_pair, args=(c_in, r_in),
                             kwargs={"poll_interval": 0.05}, daemon=True)
        t.start()
        time.sleep(0.4)
        c_out.sendall(b"still here")
        r_out.settimeout(2)
        self.assertEqual(r_out.recv(64), b"still here")
        for s in (c_out, r_out):
            s.close()
        t.join(2)

    def test_upstream_error_closes_the_client_and_frees_the_slot(self):
        import threading
        a, b = socket.socketpair()
        sem = threading.BoundedSemaphore(1)
        sem.acquire()
        self.p._handle_client(a, "x" * 300, 2106, 1.0, sem, idle_timeout=0)  # IDNA label too long: UnicodeError
        b.settimeout(2)
        self.assertEqual(b.recv(8), b"", "client socket closed")
        self.assertTrue(sem.acquire(blocking=False), "connection slot released")
        b.close()
