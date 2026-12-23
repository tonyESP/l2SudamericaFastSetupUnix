#!/usr/bin/env python3
"""scripts/listen_port.py: the relays bind their own port and report the one they got.

Review 2026-12-23: the launcher picked a port with `ss -tln` and started the relay on it, so another process could
take it in between (the relay died with EADDRINUSE and the launch aborted), and a relay that was alive but not yet
listening after 2 s was used anyway.
"""
import os
import socket
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import listen_port  # noqa: E402


def occupied():
    """A listening socket on a free loopback port, and its port."""
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    s.listen(1)
    return s, s.getsockname()[1]


class TestBindListener(unittest.TestCase):
    def test_skips_a_port_in_use(self):
        busy, port = occupied()
        self.addCleanup(busy.close)
        sock = listen_port.bind_listener("127.0.0.1", port, tries=16)
        self.addCleanup(sock.close)
        self.assertGreater(sock.getsockname()[1], port)
        self.assertLess(sock.getsockname()[1], port + 16)

    def test_a_single_try_reports_the_port_in_use(self):
        busy, port = occupied()
        self.addCleanup(busy.close)
        with self.assertRaises(OSError):
            listen_port.bind_listener("127.0.0.1", port, tries=1)

    def test_excluded_ports_are_skipped(self):
        busy, port = occupied()
        busy.close()  # free again, but excluded
        sock = listen_port.bind_listener("127.0.0.1", port, tries=16, exclude={port})
        self.addCleanup(sock.close)
        self.assertNotEqual(sock.getsockname()[1], port)

    def test_port_file_is_written_whole(self):
        d = tempfile.mkdtemp()
        path = os.path.join(d, "relay.port")
        listen_port.write_port_file(path, 21061, 18643)
        with open(path) as f:
            self.assertEqual(f.read(), "21061 18643\n")
        self.assertEqual(os.listdir(d), ["relay.port"], "no temporary file left")


class TestAuthProxyPortFile(unittest.TestCase):
    def test_proxy_moves_past_a_port_in_use_and_reports_it(self):
        busy, port = occupied()
        self.addCleanup(busy.close)
        port_file = os.path.join(tempfile.mkdtemp(), "relay.port")
        proc = subprocess.Popen([sys.executable, os.path.join(ROOT, "scripts", "l2_auth_proxy.py"),
                                 "--listen-port", str(port), "--port-tries", "16", "--port-file", port_file,
                                 "--target-host", "127.0.0.1", "--target-port", "9"])
        self.addCleanup(proc.wait)
        self.addCleanup(proc.terminate)
        end = time.monotonic() + 10
        while not os.path.exists(port_file) and time.monotonic() < end:
            self.assertIsNone(proc.poll(), "relay exited")
            time.sleep(0.05)
        with open(port_file) as f:
            got = int(f.read().split()[0])
        self.assertNotEqual(got, port)
        socket.create_connection(("127.0.0.1", got), timeout=2).close()  # already listening when reported

    def test_proxy_with_a_fixed_port_in_use_fails(self):
        busy, port = occupied()
        self.addCleanup(busy.close)
        res = subprocess.run([sys.executable, os.path.join(ROOT, "scripts", "l2_auth_proxy.py"),
                              "--listen-port", str(port), "--target-host", "127.0.0.1"],
                             capture_output=True, text=True, timeout=10)
        self.assertNotEqual(res.returncode, 0)
        self.assertIn(str(port), res.stderr)


class TestMsnBridgePorts(unittest.TestCase):
    def test_bridge_moves_past_ports_in_use(self):
        import l2_msn_bridge
        busy, port = occupied()
        self.addCleanup(busy.close)
        srv = l2_msn_bridge.MsnBridgeServer(dispatch_port=port, port_tries=16)
        srv.start()
        self.addCleanup(srv.stop)
        self.assertNotEqual(srv.dispatch_port, port)
        self.assertLess(srv.dispatch_port, port + 16)


class TestImportAsModule(unittest.TestCase):
    def test_relays_import_from_the_repo_root(self):
        # `from listen_port import ...` relied on scripts/ being sys.path[0], true only when run as a script
        res = subprocess.run([sys.executable, "-I", "-c",
                              "import sys; sys.path.insert(0, %r); import scripts.l2_auth_proxy, scripts.l2_msn_bridge"
                              % ROOT], capture_output=True, text=True, cwd=tempfile.gettempdir(), timeout=30)
        self.assertEqual(res.returncode, 0, res.stderr)


if __name__ == "__main__":
    unittest.main()
