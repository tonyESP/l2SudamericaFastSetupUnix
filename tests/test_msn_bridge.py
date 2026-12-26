#!/usr/bin/env python3
"""
Unit and integration tests for L2 Native MSNP8 Bridge (Fase 1).
Follows strict TDD: written before implementing l2_auth_redir.c MSN hooks,
scripts/l2_msn_bridge.py, and scripts/l2_ctl.sh --msn integration.
"""

import io
import json
import os
import re
import socket
import ssl
import subprocess
import sys
import tempfile
import textwrap
import threading
import time
import unittest
from typing import Optional
from unittest import mock
import urllib.error
from urllib.parse import unquote

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
SCRIPTS_DIR = os.path.join(PROJECT_ROOT, "scripts")
BRIDGE_SCRIPT = os.path.join(SCRIPTS_DIR, "l2_msn_bridge.py")
L2_CTL = os.path.join(SCRIPTS_DIR, "l2_ctl.sh")
SHIM_C = os.path.join(PROJECT_ROOT, "tools", "shims", "l2_auth_redir.c")
SHIM_64 = os.path.join(PROJECT_ROOT, "tools", "shims", "lib", "x86_64-linux-gnu", "l2_auth_redir.so")

if SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, SCRIPTS_DIR)


sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from launcher_source import launcher_source, open_launcher  # noqa: E402,F401

class _WireReader:
    """Minimal MSNP8 wire reader for strict byte-framed test assertions."""

    def __init__(self, sock: socket.socket) -> None:
        self._sock = sock
        self._buf = bytearray()

    def read_line(self) -> str:
        while True:
            idx = self._buf.find(b"\r\n")
            if idx != -1:
                line = bytes(self._buf[:idx])
                del self._buf[: idx + 2]
                return line.decode("utf-8")
            chunk = self._sock.recv(4096)
            if not chunk:
                raise EOFError("Unexpected EOF while reading MSNP8 line")
            self._buf.extend(chunk)

    def read_exact(self, length: int) -> bytes:
        while len(self._buf) < length:
            chunk = self._sock.recv(4096)
            if not chunk:
                raise EOFError(f"Unexpected EOF while reading {length} payload bytes")
            self._buf.extend(chunk)
        payload = bytes(self._buf[:length])
        del self._buf[:length]
        return payload

    def read_msg(self) -> tuple[str, str, bytes]:
        header = self.read_line()
        parts = header.split(" ")
        if parts[0] != "MSG" or len(parts) != 4:
            raise AssertionError(f"Expected MSG header, got: {header!r}")
        length = int(parts[3])
        return parts[1], parts[2], self.read_exact(length)


class FakeTelemetryProvider:
    """Deterministic telemetry stub (never touches real hardware)."""

    def read_gpu(self) -> str:
        return "FakeRTX 4090 | 55°C | GPU 22% | VRAM 1024/24564 MiB | 35.0 W | 1800 MHz"

    def read_cpu(self) -> str:
        return "Load 0.42/0.38/0.30 (16 threads) | RAM 6.2/31.2 GiB | 4200 MHz"

    def read_temps(self) -> str:
        return "GPU: 55°C | CPU (coretemp): 48°C | NVMe: 37°C"

    def read_ping(self) -> str:
        return "RTT 28.4 ms (min 24.1 ms) | retrans 0/0 | cc bbr"

    def read_scx(self) -> str:
        return "sched_ext: enabled (scx_lavd) | NTSYNC: activo"


class TestMsnBridge(unittest.TestCase):
    def _import_bridge(self):
        import l2_msn_bridge  # type: ignore[import-not-found]
        return l2_msn_bridge

    def _start_server(self, extra_plugins: Optional[list] = None):
        mod = self._import_bridge()
        plugins = [mod.SystemLinuxPlugin(telemetry=FakeTelemetryProvider())]
        if extra_plugins:
            plugins.extend(extra_plugins)
        srv = mod.MsnBridgeServer(
            listen_host="127.0.0.1",
            dispatch_port=0,
            ns_port=0,
            sb_port=0,
            plugins=plugins,
        )
        srv.start()
        return mod, srv

    def _ns_login(self, ns_port: int, email: str = "hero@l2.local"):
        sock = socket.create_connection(("127.0.0.1", ns_port), timeout=3.0)
        sock.settimeout(3.0)
        r = _WireReader(sock)
        sock.sendall(b"VER 1 MSNP8 CVR0\r\n")
        ver = r.read_line()
        self.assertEqual(ver, "VER 1 MSNP8 CVR0")

        sock.sendall(
            f"CVR 2 0x0409 winnt 5.1 i386 MSNMSGR 6.2.0.205 MSMSGS {email}\r\n".encode("utf-8")
        )
        cvr = r.read_line()
        self.assertTrue(cvr.startswith("CVR 2 "), cvr)

        sock.sendall(f"USR 3 TWN I {email}\r\n".encode("utf-8"))
        usr = r.read_line()
        self.assertEqual(usr, f"USR 3 OK {email} hero 1 0")

        # Profile message right after USR OK
        sender, friendly, body = r.read_msg()
        self.assertEqual(sender, "Hotmail")
        self.assertEqual(friendly, "Hotmail")
        self.assertIn(b"Content-Type: text/x-msmsgsprofile; charset=UTF-8", body)
        return sock, r

    def test_msnp8_full_handshake_dispatch_to_notification(self):
        _, srv = self._start_server()
        try:
            # Dispatch phase
            with socket.create_connection(("127.0.0.1", srv.dispatch_port), timeout=3.0) as ds:
                ds.settimeout(3.0)
                dr = _WireReader(ds)
                ds.sendall(b"VER 1 MSNP8 CVR0\r\n")
                self.assertEqual(dr.read_line(), "VER 1 MSNP8 CVR0")

                ds.sendall(
                    b"CVR 2 0x0409 winnt 5.1 i386 MSNMSGR 6.2.0.205 MSMSGS hero@l2.local\r\n"
                )
                self.assertTrue(dr.read_line().startswith("CVR 2 "))

                ds.sendall(b"USR 3 TWN I hero@l2.local\r\n")
                xfr = dr.read_line()
                self.assertEqual(
                    xfr,
                    f"XFR 3 NS 127.0.0.1:{srv.ns_port} 0 127.0.0.1:{srv.dispatch_port}",
                )

            # Notification phase
            ns, nr = self._ns_login(srv.ns_port)
            with ns:
                ns.sendall(b"SYN 4 0\r\n")
                self.assertEqual(nr.read_line(), "SYN 4 1 1 1")
                self.assertEqual(nr.read_line(), "GTC A")
                self.assertEqual(nr.read_line(), "BLP AL")
                self.assertEqual(nr.read_line(), "LSG 0 L2%20Linux%20Core 0")
                self.assertEqual(nr.read_line(), "LST sistema@l2.local Sistema%20Linux 11 0")

                ns.sendall(b"CHG 5 NLN 0\r\n")
                self.assertEqual(nr.read_line(), "CHG 5 NLN 0")
                self.assertEqual(nr.read_line(), "ILN 5 NLN sistema@l2.local Sistema%20Linux 0")

                ns.sendall(b"PNG\r\n")
                self.assertEqual(nr.read_line(), "QNG 60")

                ns.sendall(b"QRY 6 PROD0038W!61ZTF9 4\r\nabcd")
                self.assertEqual(nr.read_line(), "QRY 6")

                ns.sendall(b"OUT\r\n")
        finally:
            srv.stop()

    # ------------------------------------------------------------------
    # PRIVACY HOTFIX: nwindow.dll mirrors EVERY ChatWnd message (sent and
    # received) to the GameServer :7777 via Opcode 0xCE
    # (RequestSendMsnChatLog). No bridge content may ever travel through a
    # Switchboard text session, and no proactive chat window may be opened.
    # ------------------------------------------------------------------

    def _open_sb(self, srv, nr, ns):
        ns.sendall(b"XFR 6 SB\r\n")
        m = re.fullmatch(rf"XFR 6 SB 127\.0\.0\.1:{srv.sb_port} CKI (\S+)", nr.read_line())
        self.assertIsNotNone(m)
        sb = socket.create_connection(("127.0.0.1", srv.sb_port), timeout=3.0)
        sb.settimeout(3.0)
        sr = _WireReader(sb)
        sb.sendall(f"USR 1 hero@l2.local {m.group(1)}\r\n".encode("utf-8"))
        self.assertEqual(sr.read_line(), "USR 1 OK hero@l2.local hero")
        return sb, sr

    def _assert_silent(self, sock: socket.socket, wait: float = 0.6) -> None:
        sock.settimeout(wait)
        try:
            data = sock.recv(4096)
        except socket.timeout:
            return
        finally:
            sock.settimeout(3.0)
        self.assertEqual(data, b"", f"Bridge leaked data into a chat session: {data!r}")

    def _spy_plugin(self, mod, email: str = "spy@l2.local", toasts: Optional[list] = None, labels: Optional[list] = None):
        class _SpyPlugin(mod.MsnContactPlugin):
            def __init__(self) -> None:
                self._contact = mod.MsnContact(email=email, friendly_name="Spy", status="NLN")
                self.calls: list = []
                self._toasts = list(toasts or [])
                self._labels = list(labels or [])

            @property
            def contact(self):
                return self._contact

            def handle_message(self, sender: str, text: str) -> Optional[str]:
                self.calls.append(text)
                return "SECRET reply that must never reach ChatWnd"

            def poll_toasts(self) -> list:
                items, self._toasts = self._toasts, []
                return items

            def presence_label(self) -> Optional[str]:
                if len(self._labels) > 1:
                    return self._labels.pop(0)
                return self._labels[0] if self._labels else None

        return _SpyPlugin()

    def test_privacy_switchboard_refuses_cal_to_every_contact(self):
        _, srv = self._start_server()
        try:
            ns, nr = self._ns_login(srv.ns_port)
            with ns:
                sb, sr = self._open_sb(srv, nr, ns)
                with sb:
                    sb.sendall(b"CAL 2 sistema@l2.local\r\n")
                    # 217 = contact not online: ChatWnd roster stays empty, no JOI.
                    self.assertEqual(sr.read_line(), "217 2")
                    sb.sendall(b"CAL 3 nobody@l2.local\r\n")
                    self.assertEqual(sr.read_line(), "217 3")
                    self._assert_silent(sb)
        finally:
            srv.stop()

    def test_privacy_switchboard_never_forwards_nor_replies_text(self):
        mod = self._import_bridge()
        spy = self._spy_plugin(mod)
        _, srv = self._start_server(extra_plugins=[spy])
        try:
            ns, nr = self._ns_login(srv.ns_port)
            with ns:
                sb, sr = self._open_sb(srv, nr, ns)
                with sb:
                    sb.sendall(b"CAL 2 spy@l2.local\r\n")
                    self.assertEqual(sr.read_line(), "217 2")
                    text_payload = (
                        "MIME-Version: 1.0\r\n"
                        "Content-Type: text/plain; charset=UTF-8\r\n\r\n"
                        "status mi-password-secreta"
                    ).encode("utf-8")
                    sb.sendall(f"MSG 3 A {len(text_payload)}\r\n".encode("ascii") + text_payload)
                    # Protocol ACK is allowed (no content); a reply MSG is not.
                    self.assertEqual(sr.read_line(), "ACK 3")
                    self._assert_silent(sb)
            self.assertEqual(spy.calls, [], "Chat text must never be dispatched to plugins")
        finally:
            srv.stop()

    def test_privacy_switchboard_rejects_ans_join(self):
        _, srv = self._start_server()
        try:
            with socket.create_connection(("127.0.0.1", srv.sb_port), timeout=3.0) as sb:
                sb.settimeout(3.0)
                sr = _WireReader(sb)
                sb.sendall(b"ANS 1 hero@l2.local anycookie 1001\r\n")
                self.assertEqual(sr.read_line(), "911 1")
        finally:
            srv.stop()

    def _read_ns_until(self, nr, terminator: str) -> list:
        """Collect NS lines (MSG payloads inlined as bytes) until ``terminator``."""
        out: list = []
        while True:
            line = nr.read_line()
            if line == terminator:
                return out
            parts = line.split(" ")
            if parts[0] == "MSG" and len(parts) == 4 and parts[3].isdigit():
                out.append((line, nr.read_exact(int(parts[3]))))
            else:
                out.append((line, b""))

    def _start_dash_server(self, plugins: list, **kw):
        mod = self._import_bridge()
        srv = mod.MsnBridgeServer(
            listen_host="127.0.0.1",
            dispatch_port=0,
            ns_port=0,
            sb_port=0,
            plugins=plugins,
            poll_interval=0.05,
            **kw,
        )
        srv.start()
        return srv

    def _ns_online(self, srv, n_contacts: int):
        ns, nr = self._ns_login(srv.ns_port)
        ns.sendall(b"SYN 4 0\r\n")
        for _ in range(4 + n_contacts):
            nr.read_line()
        ns.sendall(b"CHG 5 NLN 0\r\n")
        self.assertEqual(nr.read_line(), "CHG 5 NLN 0")
        for _ in range(n_contacts):
            self.assertTrue(nr.read_line().startswith("ILN 5 NLN "))
        return ns, nr

    def test_privacy_never_rings_proactive_chat_windows(self):
        mod = self._import_bridge()
        spy = self._spy_plugin(mod, toasts=["Alerta privada"])
        srv = self._start_dash_server([spy], toast_min_interval=0.0, dashboard_interval=0.05)
        try:
            ns, nr = self._ns_online(srv, 1)
            with ns:
                time.sleep(0.4)
                ns.sendall(b"PNG\r\n")
                lines = self._read_ns_until(nr, "QNG 60")
                self.assertFalse(any(l.startswith("RNG ") for l, _ in lines), lines)
                self.assertTrue(any(l.startswith("MSG Hotmail Hotmail ") for l, _ in lines), lines)
        finally:
            srv.stop()

    def test_online_toast_mode_reconnects_the_contact_with_the_text_as_its_name(self):
        # the client draws no e-mail toast in the user's setup; a contact coming online is the visible native alert
        mod = self._import_bridge()
        spy = self._spy_plugin(mod, toasts=["Mineral x19: faltan 2"])
        srv = self._start_dash_server(
            [spy], toast_min_interval=0.0, dashboard_interval=0.05, toast_mode="online"
        )
        try:
            ns, nr = self._ns_online(srv, 1)
            with ns:
                time.sleep(0.4)
                ns.sendall(b"PNG\r\n")
                lines = [l for l, _ in self._read_ns_until(nr, "QNG 60")]
                email = spy.contact.email
                off = lines.index(f"FLN {email}")
                self.assertEqual(lines[off + 1], f"NLN NLN {email} Mineral%20x19%3A%20faltan%202 0")
                self.assertFalse(any(l.startswith("MSG Hotmail") for l in lines), lines)
                self.assertFalse(any(l.startswith("RNG ") for l in lines), lines)
        finally:
            srv.stop()

    def test_toast_mode_comes_from_the_environment(self):
        mod = self._import_bridge()
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertEqual(mod.toast_mode_from_env(), "online")
        with mock.patch.dict(os.environ, {"L2_MSN_TOAST_MODE": "email"}):
            self.assertEqual(mod.toast_mode_from_env(), "email")
        with mock.patch.dict(os.environ, {"L2_MSN_TOAST_MODE": "bogus"}):
            self.assertEqual(mod.toast_mode_from_env(), "online")

    def test_format_email_toast_is_zero_0xce_alarmwnd_frame(self):
        mod = self._import_bridge()
        frame = mod.format_email_toast("Ñandú\r\nInbox-Unread: 9\r\n" + "x" * 200)
        header, _, payload = frame.partition(b"\r\n")
        self.assertEqual(header, f"MSG Hotmail Hotmail {len(payload)}".encode("ascii"))
        text = payload.decode("ascii")
        self.assertIn("Content-Type: text/x-msmsgsemailnotification; charset=UTF-8\r\n", text)
        # nwindow.dll 0x100bf07b: only From-Addr (up to CRLF) feeds AlarmWnd;
        # a real Inbox-Unread header jumps to a no-op (0x10143b80) -> no toast.
        self.assertNotIn("\r\nInbox-Unread:", text)
        m = re.search(r"\r\nFrom-Addr: ([^\r\n]*)\r\n", text)
        self.assertIsNotNone(m, text)
        value = m.group(1)
        self.assertTrue(value.startswith("Nandu Inbox-Unread: 9 x"), value)
        self.assertLessEqual(len(value), mod.TOAST_MAX_CHARS)

    def test_dashboard_label_silently_renames_online_contact(self):
        mod = self._import_bridge()
        spy = self._spy_plugin(mod, labels=["GPU 55°C 22%", "GPU 61°C 90%"])
        srv = self._start_dash_server([spy], dashboard_interval=0.05)
        try:
            ns, nr = self._ns_online(srv, 1)
            with ns:
                self.assertEqual(nr.read_line(), "NLN NLN spy@l2.local GPU%2055C%2022%25 0")
                self.assertEqual(nr.read_line(), "NLN NLN spy@l2.local GPU%2061C%2090%25 0")
                # Unchanged label -> no further frames.
                time.sleep(0.3)
                ns.sendall(b"PNG\r\n")
                self.assertEqual(nr.read_line(), "QNG 60")
        finally:
            srv.stop()

    def test_dashboard_label_is_ascii_and_capped(self):
        mod = self._import_bridge()
        spy = self._spy_plugin(mod, labels=["á" * 5 + "Z" * 80])
        srv = self._start_dash_server([spy], dashboard_interval=0.05)
        try:
            ns, nr = self._ns_online(srv, 1)
            with ns:
                parts = nr.read_line().split(" ")
                self.assertEqual(parts[:3], ["NLN", "NLN", "spy@l2.local"])
                label = unquote(parts[3])
                self.assertTrue(label.isascii())
                self.assertEqual(len(label), mod.DASHBOARD_MAX_CHARS)
                self.assertTrue(label.startswith("aaaaaZ"))
        finally:
            srv.stop()

    def test_toasts_are_rate_limited_and_never_dropped_silently(self):
        mod = self._import_bridge()
        spy = self._spy_plugin(mod, toasts=["uno", "dos"])
        srv = self._start_dash_server([spy], toast_min_interval=0.5, dashboard_interval=0.05)
        try:
            ns, nr = self._ns_online(srv, 1)
            with ns:
                t0 = time.monotonic()
                _, first = self._read_ns_until_msg(nr)
                _, second = self._read_ns_until_msg(nr)
                elapsed = time.monotonic() - t0
                self.assertIn(b"From-Addr: uno\r\n", first)
                self.assertIn(b"From-Addr: dos\r\n", second)
                self.assertGreaterEqual(elapsed, 0.45)
        finally:
            srv.stop()

    def _read_ns_until_msg(self, nr):
        while True:
            line = nr.read_line()
            parts = line.split(" ")
            if parts[0] == "MSG":
                return line, nr.read_exact(int(parts[3]))

    def test_system_linux_dashboard_label_and_threshold_toasts(self):
        mod = self._import_bridge()

        class _Tele(FakeTelemetryProvider):
            gpu_temp = 55
            rtt = 28.4

            def read_gpu(self) -> str:
                return f"FakeRTX 4090 | {self.gpu_temp}°C | GPU 22% | VRAM 1024/24564 MiB | 35.0 W | 1800 MHz"

            def read_ping(self) -> str:
                return f"{self.src} — RTT {self.rtt} ms (min 24.1 ms) | retrans 0/0 | cc bbr"

            src = "Live :7777"

        tele = _Tele()
        plugin = mod.SystemLinuxPlugin(telemetry=tele, rtt_lag_ms=150.0)
        label = plugin.presence_label()
        self.assertEqual(label, "GPU 55C 22% RTT 28ms")
        self.assertLessEqual(len(label), mod.DASHBOARD_MAX_CHARS)
        self.assertEqual(plugin.poll_toasts(), [])

        tele.gpu_temp = 90
        plugin.presence_label()
        self.assertEqual(plugin.poll_toasts(), ["GPU caliente: 90C"])
        plugin.presence_label()  # still hot: edge-triggered, no repeat
        self.assertEqual(plugin.poll_toasts(), [])
        tele.gpu_temp = 60
        tele.rtt = 220.0
        plugin.presence_label()
        self.assertEqual(plugin.poll_toasts(), ["Lag :7777 RTT 220ms"])

        # Stale RTT from net_telemetry.log (no live :7777) never raises a toast.
        stale = mod.SystemLinuxPlugin(telemetry=tele, rtt_lag_ms=150.0)
        tele.src = "Último log :7777"
        self.assertEqual(stale.presence_label(), "GPU 60C 22% RTT 220ms*")
        self.assertEqual(stale.poll_toasts(), [])

    def test_system_linux_label_degrades_gracefully_without_metrics(self):
        mod = self._import_bridge()

        class _Empty(FakeTelemetryProvider):
            def read_gpu(self) -> str:
                return "GPU: N/A (nvidia-smi no disponible)"

            def read_ping(self) -> str:
                return "Ping/RTT: sin datos recientes :7777"

        plugin = mod.SystemLinuxPlugin(telemetry=_Empty())
        self.assertEqual(plugin.presence_label(), "GPU -- RTT --")
        self.assertEqual(plugin.poll_toasts(), [])

    def test_privacy_bridge_source_has_no_chat_text_emitters(self):
        with open(BRIDGE_SCRIPT, encoding="utf-8") as fh:
            src = fh.read()
        self.assertNotIn("_send_plugin_text", src)
        self.assertNotIn('f"RNG ', src)
        self.assertNotIn("JOI {", src)

    def test_switchboard_rejects_invalid_cookie_and_unknown_contact(self):
        _, srv = self._start_server()
        try:
            with socket.create_connection(("127.0.0.1", srv.sb_port), timeout=3.0) as sb:
                sb.settimeout(3.0)
                sr = _WireReader(sb)
                sb.sendall(b"USR 1 hero@l2.local bogus_cookie\r\n")
                self.assertEqual(sr.read_line(), "911 1")

            ns, nr = self._ns_login(srv.ns_port)
            with ns:
                ns.sendall(b"XFR 6 SB\r\n")
                cookie = nr.read_line().split(" ")[5]
                with socket.create_connection(("127.0.0.1", srv.sb_port), timeout=3.0) as sb:
                    sb.settimeout(3.0)
                    sr = _WireReader(sb)
                    sb.sendall(f"USR 1 hero@l2.local {cookie}\r\n".encode("utf-8"))
                    self.assertEqual(sr.read_line(), "USR 1 OK hero@l2.local hero")
                    sb.sendall(b"CAL 2 nobody@l2.local\r\n")
                    self.assertEqual(sr.read_line(), "217 2")
        finally:
            srv.stop()

    def test_system_linux_plugin_commands_with_stubs(self):
        mod = self._import_bridge()
        plugin = mod.SystemLinuxPlugin(telemetry=FakeTelemetryProvider())

        self.assertEqual(plugin.contact.email, "sistema@l2.local")
        help_out = plugin.handle_message("hero@l2.local", "help")
        self.assertIn("status", help_out)
        self.assertTrue(help_out.isascii(), help_out)
        status = plugin.handle_message("hero@l2.local", "status")
        for expected in ("FakeRTX 4090", "Load 0.42", "28.4 ms", "scx_lavd", "55C"):
            self.assertIn(expected, status)
        self.assertTrue(status.isascii(), status)
        self.assertEqual(
            plugin.handle_message("hero@l2.local", "/status"),
            status,
        )
        for cmd in ("temp", "gpu", "cpu", "ping", "scx", "foobar_unknown"):
            out = plugin.handle_message("hero@l2.local", cmd)
            self.assertTrue(out.isascii(), f"{cmd!r} returned non-ASCII: {out!r}")
        self.assertIn("coretemp", plugin.handle_message("hero@l2.local", "temp"))
        self.assertIn("FakeRTX 4090", plugin.handle_message("hero@l2.local", "gpu"))
        self.assertIn("RAM 6.2/31.2 GiB", plugin.handle_message("hero@l2.local", "cpu"))
        self.assertIn("cc bbr", plugin.handle_message("hero@l2.local", "ping"))
        self.assertIn("NTSYNC", plugin.handle_message("hero@l2.local", "scx"))
        unknown = plugin.handle_message("hero@l2.local", "foobar_unknown")
        self.assertIn("help", unknown.lower())

    def test_utf8_chunk_splitter_never_breaks_multibyte_chars(self):
        mod = self._import_bridge()
        original = "áéíóúñ🚀\n" * 100
        chunks = mod.split_utf8_chunks(original, max_bytes=120)
        self.assertGreater(len(chunks), 1)
        for chunk in chunks:
            self.assertLessEqual(len(chunk.encode("utf-8")), 120)
        self.assertEqual("".join(chunks), original)

    def test_shim_msn_gating_source_and_runtime_preload(self):
        with open(SHIM_C, "r", encoding="utf-8") as f:
            src = f.read()
        for token in ("L2_MSN_BRIDGE", "L2_MSN_PORT", "L2_MSN_TARGET_PORT", "messenger.hotmail.com"):
            self.assertIn(token, src, f"Missing {token!r} in {SHIM_C}")

        if not os.path.isfile(SHIM_64):
            self.skipTest("Compiled 64-bit shim not present")

        hits = []
        stop_ev = threading.Event()
        listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        listener.bind(("127.0.0.1", 0))
        listener.listen(4)
        listener.settimeout(0.1)
        msn_port = listener.getsockname()[1]

        def _accept_loop():
            while not stop_ev.is_set():
                try:
                    conn, _ = listener.accept()
                except socket.timeout:
                    continue
                except OSError:
                    break
                with conn:
                    hits.append(1)
                    conn.sendall(b"MSN_SHIM_OK")

        t = threading.Thread(target=_accept_loop, daemon=True)
        t.start()
        try:
            env_off = os.environ.copy()
            env_off["LD_PRELOAD"] = SHIM_64
            env_off["L2_MSN_BRIDGE"] = "0"
            env_off["L2_MSN_TARGET_PORT"] = "1863"
            env_off["L2_MSN_PORT"] = str(msn_port)
            res_off = subprocess.run(
                [
                    sys.executable,
                    "-c",
                    (
                        "import socket\n"
                        "s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)\n"
                        "s.settimeout(0.2)\n"
                        "try:\n"
                        "    s.connect(('198.18.0.1', 1863))\n"
                        "    print('CONNECTED')\n"
                        "except OSError:\n"
                        "    print('BLOCKED_OK')\n"
                        "finally:\n"
                        "    s.close()\n"
                    ),
                ],
                env=env_off,
                capture_output=True,
                text=True,
                timeout=5.0,
            )
            self.assertEqual(res_off.returncode, 0, res_off.stderr)
            self.assertEqual(len(hits), 0, "Shim must NOT redirect port 1863 when L2_MSN_BRIDGE=0")

            env_on = os.environ.copy()
            env_on["LD_PRELOAD"] = SHIM_64
            env_on["L2_MSN_BRIDGE"] = "1"
            env_on["L2_MSN_TARGET_PORT"] = "1863"
            env_on["L2_MSN_PORT"] = str(msn_port)
            res_on = subprocess.run(
                [
                    sys.executable,
                    "-c",
                    (
                        "import socket\n"
                        "infos = socket.getaddrinfo('messenger.hotmail.com', 1863, socket.AF_INET, socket.SOCK_STREAM)\n"
                        "assert infos[0][4][0] == '198.18.0.1', infos\n"
                        "with socket.create_connection(('messenger.hotmail.com', 1863), timeout=2.0) as s:\n"
                        "    print(s.recv(64).decode('ascii'))\n"
                    ),
                ],
                env=env_on,
                capture_output=True,
                text=True,
                timeout=5.0,
            )
            self.assertEqual(res_on.returncode, 0, f"stdout={res_on.stdout} stderr={res_on.stderr}")
            self.assertEqual(res_on.stdout.strip(), "MSN_SHIM_OK")
            self.assertEqual(len(hits), 1)
        finally:
            stop_ev.set()
            listener.close()
            t.join(timeout=2.0)

    def _build_fresh_shim(self, outdir: str) -> str:
        import shutil
        if shutil.which("gcc") is None:
            self.skipTest("gcc not available")
        so = os.path.join(outdir, "l2_auth_redir.so")
        cc = subprocess.run(["gcc", "-shared", "-fPIC", "-O2", SHIM_C, "-o", so, "-ldl"],
                            capture_output=True, text=True)
        self.assertEqual(cc.returncode, 0, cc.stderr)
        return so

    def test_shim_msn_hosts_never_resolve_to_real_addresses(self):
        """Regression (review): AF_INET6 / gethostbyname2(_r) lookups bypassed the
        rewrite, so the Passport login (credentials) could reach the real host."""
        probe = textwrap.dedent(
            """
            import ctypes, socket, sys
            libc = ctypes.CDLL(None)
            out = []
            for host in ("nexus.passport.com", "messenger.hotmail.com"):
                try:
                    v6 = socket.getaddrinfo(host, 443, socket.AF_INET6, socket.SOCK_STREAM)
                    out.append(f"{host} v6 LEAK {v6[0][4][0]}")
                except socket.gaierror:
                    out.append(f"{host} v6 blocked")
                anyfam = {i[4][0] for i in socket.getaddrinfo(host, 443, 0, socket.SOCK_STREAM)}
                out.append(f"{host} any {sorted(anyfam)}")

            class HostEnt(ctypes.Structure):
                _fields_ = [("h_name", ctypes.c_char_p), ("h_aliases", ctypes.c_void_p),
                            ("h_addrtype", ctypes.c_int), ("h_length", ctypes.c_int),
                            ("h_addr_list", ctypes.POINTER(ctypes.POINTER(ctypes.c_ubyte)))]
            libc.gethostbyname2.restype = ctypes.POINTER(HostEnt)
            libc.gethostbyname2.argtypes = [ctypes.c_char_p, ctypes.c_int]
            def first_addr(he):
                if not he:
                    return None
                h = he.contents
                if not h.h_addr_list or not h.h_addr_list[0]:
                    return None
                return ".".join(str(h.h_addr_list[0][i]) for i in range(4)) if h.h_length == 4 else "v6"
            for af, name in ((socket.AF_INET, "v4"), (socket.AF_INET6, "v6")):
                out.append(f"ghbn2 {name} {first_addr(libc.gethostbyname2(b'nexus.passport.com', af))}")
                ret = HostEnt(); buf = ctypes.create_string_buffer(4096)
                res = ctypes.POINTER(HostEnt)(); herr = ctypes.c_int()
                libc.gethostbyname2_r(b"nexus.passport.com", af, ctypes.byref(ret), buf,
                                      ctypes.c_size_t(4096), ctypes.byref(res), ctypes.byref(herr))
                out.append(f"ghbn2_r {name} {first_addr(res)}")
            print("\\n".join(out))
            """
        )
        with tempfile.TemporaryDirectory() as tmp:
            so = self._build_fresh_shim(tmp)
            env = os.environ.copy()
            env.update(LD_PRELOAD=so, L2_MSN_BRIDGE="1", L2_MSN_PORT="18630",
                       L2_MSN_TARGET_PORT="1863", L2_MSN_PASSPORT_PORT="18643")
            res = subprocess.run([sys.executable, "-I", "-c", probe], env=env,
                                 capture_output=True, text=True, timeout=30)
        self.assertEqual(res.returncode, 0, res.stderr)
        lines = res.stdout.splitlines()
        self.assertIn("nexus.passport.com v6 blocked", lines)
        self.assertIn("messenger.hotmail.com v6 blocked", lines)
        self.assertIn("nexus.passport.com any ['198.18.0.2']", lines)
        self.assertIn("messenger.hotmail.com any ['198.18.0.1']", lines)
        self.assertIn("ghbn2 v4 198.18.0.2", lines)
        self.assertIn("ghbn2 v6 None", lines)
        self.assertIn("ghbn2_r v4 198.18.0.2", lines)
        self.assertIn("ghbn2_r v6 None", lines)

    def test_shim_abi_marker_survives_hardened_build_and_is_enforced(self):
        """Regression (review): a stale pre-MSN shim was accepted by --msn while the
        launcher claimed the private bridge was active (fail open)."""
        with open(SHIM_C, "r", encoding="utf-8") as f:
            csrc = f.read()
        m = re.search(r'"(L2_SHIM_ABI=\d+)"', csrc)
        self.assertIsNotNone(m, "shim must embed an ABI marker string")
        marker = m.group(1)
        import shutil
        if shutil.which("gcc") is None:
            self.skipTest("gcc not available")
        with tempfile.TemporaryDirectory() as tmp:
            so = os.path.join(tmp, "s.so")
            flags = ["-Wall", "-Wextra", "-Werror", "-fstack-protector-strong", "-D_FORTIFY_SOURCE=2",
                     "-Wl,-z,relro,-z,now", "-Wl,--strip-all"]
            cc = subprocess.run(["gcc", "-shared", "-fPIC", "-O2", *flags, SHIM_C, "-o", so, "-ldl"],
                                capture_output=True, text=True)
            self.assertEqual(cc.returncode, 0, cc.stderr)
            with open(so, "rb") as fh:
                self.assertIn(marker.encode("ascii"), fh.read(), "marker must survive --strip-all")
        with open_launcher() as f:
            src = f.read()
        block = src[src.index('if [[ "${use_msn}" == "1" ]]; then'):]
        idx_marker = block.index(marker)
        self.assertLess(idx_marker, block.index("export L2_MSN_BRIDGE=1"))
        self.assertIn("grep -aq", block[max(0, idx_marker - 600): idx_marker + 600])

    def test_l2_ctl_refuses_msn_in_dualbox_shared_wineserver(self):
        """Regression (review): a 2nd instance shares the 1st wineserver (which does
        connect()), so its own bridge/port is never used and gets killed by the 1st."""
        with open_launcher() as f:
            src = f.read()
        idx_block = src.index('if [[ "${use_msn}" == "1" ]]; then')
        head = src[:idx_block]
        guard = head.rindex('"${has_active_l2}" != "0"')
        self.assertIn("use_msn=0", head[guard:])
        self.assertIn("log_warn", head[guard:])

    def test_l2_ctl_ca_import_does_not_require_existing_system_reg(self):
        with open_launcher() as f:
            src = f.read()
        block = src[src.index('if [[ "${use_msn}" == "1" ]]; then'):]
        self.assertNotIn('-f "${prefix_path}/system.reg" ]] && ! grep -qi "${msn_ca_sha1}"', block)
        self.assertIn('! grep -qi "${msn_ca_sha1}"', block)
        self.assertIn("if ! msn_ca_info=$(", block, "CA preparation failure must be handled, not crash set -e")

    def test_ensure_ca_dir_is_private_even_if_preexisting(self):
        mod = self._import_bridge()
        import shutil
        if shutil.which("openssl") is None:
            self.skipTest("openssl not available")
        with tempfile.TemporaryDirectory() as tmp:
            ca_dir = os.path.join(tmp, "ca")
            os.makedirs(ca_dir, mode=0o755)
            os.chmod(ca_dir, 0o755)
            mod.ensure_passport_ca_and_reg(ca_dir)
            self.assertEqual(os.stat(ca_dir).st_mode & 0o777, 0o700)
            self.assertEqual(os.stat(os.path.join(ca_dir, "passport.key")).st_mode & 0o777, 0o600)

    def test_l2_ctl_msn_flag_opt_in_and_cleanup(self):
        chk = subprocess.run(["bash", "-n", L2_CTL], capture_output=True, text=True)
        self.assertEqual(chk.returncode, 0, chk.stderr)

        with open_launcher() as f:
            src = f.read()
        for token in (
            "--msn",
            "L2_MSN_BRIDGE",
            "L2_MSN_PORT",
            "_L2_MSN_BRIDGE_PID",
            "l2_msn_bridge.py",
        ):
            self.assertIn(token, src, f"Missing {token!r} in scripts/l2_ctl.sh")

        self.assertNotIn("local _L2_MSN_BRIDGE_PID=", src)
        usage = subprocess.run([L2_CTL], capture_output=True, text=True)
        self.assertIn("--msn", usage.stdout)

    def test_secret_hygiene_no_tracked_env_or_hardcoded_tokens(self):
        gitignore = os.path.join(PROJECT_ROOT, ".gitignore")
        with open(gitignore, "r", encoding="utf-8") as f:
            lines = [line.strip() for line in f]
        self.assertIn(".env", lines)

        tracked = subprocess.run(
            ["git", "ls-files", ".env"],
            cwd=PROJECT_ROOT,
            capture_output=True,
            text=True,
        )
        self.assertEqual(tracked.stdout.strip(), "")

        self.assertTrue(os.path.isfile(BRIDGE_SCRIPT), f"Missing {BRIDGE_SCRIPT}")
        with open(BRIDGE_SCRIPT, "r", encoding="utf-8") as f:
            src = f.read()
        for pat in (r"AIza[0-9A-Za-z\-_]{20,}", r"sk-[0-9A-Za-z]{20,}", r"bot[0-9]{8,}:[A-Za-z0-9_-]{20,}"):
            self.assertIsNone(re.search(pat, src), f"Suspicious hardcoded token pattern {pat} in {BRIDGE_SCRIPT}")

    def test_passport_twn_two_step_https_handshake(self):
        mod = self._import_bridge()
        with tempfile.TemporaryDirectory() as tmpdir:
            cert_path, key_path, reg_path, sha1 = mod.ensure_passport_ca_and_reg(tmpdir)
            for p in (cert_path, key_path, reg_path):
                self.assertTrue(os.path.isfile(p), f"Missing {p}")
            self.assertEqual(os.stat(key_path).st_mode & 0o777, 0o600)
            self.assertRegex(sha1, r"^[0-9A-F]{40}$")
            with open(reg_path, "r", encoding="utf-8") as f:
                reg_txt = f.read()
            self.assertIn(
                f"[HKEY_LOCAL_MACHINE\\Software\\Microsoft\\SystemCertificates\\Root\\Certificates\\{sha1}]",
                reg_txt,
            )
            self.assertIn('"Blob"=hex:03,00,00,00,01,00,00,00,14,00,00,00,', reg_txt)

            log_path = os.path.join(tmpdir, "msn_trace.log")
            srv = mod.MsnBridgeServer(
                listen_host="127.0.0.1",
                dispatch_port=0,
                ns_port=0,
                sb_port=0,
                passport_port=0,
                tls_cert=cert_path,
                tls_key=key_path,
                log_file=log_path,
                plugins=[mod.SystemLinuxPlugin(telemetry=FakeTelemetryProvider())],
            )
            srv.start()
            try:
                self.assertGreater(srv.passport_port, 0)
                with socket.create_connection(("127.0.0.1", srv.ns_port), timeout=3.0) as ns:
                    ns.settimeout(3.0)
                    nr = _WireReader(ns)
                    ns.sendall(b"VER 1 MSNP8 CVR0\r\n")
                    self.assertEqual(nr.read_line(), "VER 1 MSNP8 CVR0")
                    ns.sendall(
                        b"CVR 2 0x0c0a winnt 6.2 i386 ncsoft 1.0.0 l2chronicle3-kr hero@l2.local\r\n"
                    )
                    self.assertTrue(nr.read_line().startswith("CVR 2 "))

                    ns.sendall(b"USR 3 TWN I hero@l2.local\r\n")
                    challenge = nr.read_line()
                    self.assertTrue(
                        challenge.startswith("USR 3 TWN S lc=1033,"),
                        f"Expected TWN S challenge, got: {challenge!r}",
                    )

                    ctx = ssl.create_default_context(cafile=cert_path)
                    # Step 1: pprdr.asp
                    with socket.create_connection(("127.0.0.1", srv.passport_port), timeout=3.0) as raw1:
                        with ctx.wrap_socket(raw1, server_hostname="nexus.passport.com") as tls1:
                            tls1.sendall(
                                b"GET /rdr/pprdr.asp HTTP/1.1\r\nHost: nexus.passport.com\r\n\r\n"
                            )
                            resp1 = b""
                            while b"\r\n\r\n" not in resp1:
                                chunk = tls1.recv(4096)
                                if not chunk:
                                    break
                                resp1 += chunk
                    resp1_txt = resp1.decode("utf-8")
                    self.assertIn("HTTP/1.1 200 OK", resp1_txt)
                    self.assertIn("DALogin=nexus.passport.com/login2.srf,", resp1_txt)

                    # Step 2: login2.srf with Authorization header
                    with socket.create_connection(("127.0.0.1", srv.passport_port), timeout=3.0) as raw2:
                        with ctx.wrap_socket(raw2, server_hostname="nexus.passport.com") as tls2:
                            tls2.sendall(
                                b"GET /login2.srf HTTP/1.1\r\n"
                                b"Host: nexus.passport.com\r\n"
                                b"Authorization: Passport1.4 OrgVerb=GET,sign-in=hero%40l2.local,pwd=SUPER_SECRET_PW\r\n"
                                b"\r\n"
                            )
                            resp2 = b""
                            while b"\r\n\r\n" not in resp2:
                                chunk = tls2.recv(4096)
                                if not chunk:
                                    break
                                resp2 += chunk
                    resp2_txt = resp2.decode("utf-8")
                    self.assertIn("HTTP/1.1 200 OK", resp2_txt)
                    m_pp = re.search(r"from-PP='([^']+)'", resp2_txt)
                    self.assertIsNotNone(m_pp, f"Missing from-PP in: {resp2_txt!r}")
                    ticket = m_pp.group(1)

                    ns.sendall(f"USR 4 TWN S {ticket}\r\n".encode("utf-8"))
                    self.assertEqual(nr.read_line(), "USR 4 OK hero@l2.local hero 1 0")
                    sender, friendly, profile_body = nr.read_msg()
                    self.assertEqual(sender, "Hotmail")
                    self.assertEqual(friendly, "Hotmail")
                    self.assertIn(b"Content-Type: text/x-msmsgsprofile; charset=UTF-8", profile_body)

                    ns.sendall(b"SYN 5 0\r\n")
                    self.assertEqual(nr.read_line(), "SYN 5 1 1 1")
                    self.assertEqual(nr.read_line(), "GTC A")
                    self.assertEqual(nr.read_line(), "BLP AL")
                    self.assertEqual(nr.read_line(), "LSG 0 L2%20Linux%20Core 0")
                    self.assertEqual(nr.read_line(), "LST sistema@l2.local Sistema%20Linux 11 0")

                    ns.sendall(b"CHG 6 NLN 0\r\n")
                    self.assertEqual(nr.read_line(), "CHG 6 NLN 0")
                    self.assertEqual(nr.read_line(), "ILN 6 NLN sistema@l2.local Sistema%20Linux 0")

                with open(log_path, "r", encoding="utf-8") as f:
                    log_txt = f.read()
                self.assertNotIn("SUPER_SECRET_PW", log_txt, "Passport password leaked into log!")
            finally:
                srv.stop()

    def test_shim_passport_443_surgical_redirect(self):
        with open(SHIM_C, "r", encoding="utf-8") as f:
            src = f.read()
        for token in ("L2_MSN_PASSPORT_PORT", "nexus.passport.com"):
            self.assertIn(token, src, f"Missing {token!r} in {SHIM_C}")

        if not os.path.isfile(SHIM_64):
            self.skipTest("Compiled 64-bit shim not present")

        hits = []
        stop_ev = threading.Event()
        listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        listener.bind(("127.0.0.1", 0))
        listener.listen(4)
        listener.settimeout(0.1)
        pp_port = listener.getsockname()[1]

        def _accept_loop():
            while not stop_ev.is_set():
                try:
                    conn, _ = listener.accept()
                except socket.timeout:
                    continue
                except OSError:
                    break
                with conn:
                    hits.append(1)
                    conn.sendall(b"PASSPORT_SHIM_OK")

        t = threading.Thread(target=_accept_loop, daemon=True)
        t.start()
        try:
            env_on = os.environ.copy()
            env_on["LD_PRELOAD"] = SHIM_64
            env_on["L2_MSN_BRIDGE"] = "1"
            env_on["L2_MSN_PASSPORT_PORT"] = str(pp_port)
            res_on = subprocess.run(
                [
                    sys.executable,
                    "-c",
                    (
                        "import socket\n"
                        "infos = socket.getaddrinfo('nexus.passport.com', 443, socket.AF_INET, socket.SOCK_STREAM)\n"
                        "assert infos[0][4][0] == '198.18.0.2', infos\n"
                        "with socket.create_connection(('nexus.passport.com', 443), timeout=2.0) as s:\n"
                        "    banner = s.recv(64).decode('ascii')\n"
                        "    assert banner == 'PASSPORT_SHIM_OK', banner\n"
                        "other = socket.socket(socket.AF_INET, socket.SOCK_STREAM)\n"
                        "other.settimeout(0.2)\n"
                        "try:\n"
                        "    other.connect(('198.18.0.99', 443))\n"
                        "except OSError:\n"
                        "    pass\n"
                        "finally:\n"
                        "    other.close()\n"
                        "print('OK')\n"
                    ),
                ],
                env=env_on,
                capture_output=True,
                text=True,
                timeout=5.0,
            )
            self.assertEqual(res_on.returncode, 0, f"stdout={res_on.stdout} stderr={res_on.stderr}")
            self.assertEqual(res_on.stdout.strip(), "OK")
            self.assertEqual(len(hits), 1, "Only nexus.passport.com (198.18.0.2:443) may be redirected")

            env_off = os.environ.copy()
            env_off["LD_PRELOAD"] = SHIM_64
            env_off["L2_MSN_BRIDGE"] = "0"
            env_off["L2_MSN_PASSPORT_PORT"] = str(pp_port)
            res_off = subprocess.run(
                [
                    sys.executable,
                    "-c",
                    (
                        "import socket\n"
                        "s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)\n"
                        "s.settimeout(0.2)\n"
                        "try:\n"
                        "    s.connect(('198.18.0.2', 443))\n"
                        "except OSError:\n"
                        "    pass\n"
                        "finally:\n"
                        "    s.close()\n"
                    ),
                ],
                env=env_off,
                capture_output=True,
                text=True,
                timeout=5.0,
            )
            self.assertEqual(res_off.returncode, 0, res_off.stderr)
            self.assertEqual(len(hits), 1, "Port 443 must NOT redirect when L2_MSN_BRIDGE=0")
        finally:
            stop_ev.set()
            listener.close()
            t.join(timeout=2.0)

    def test_l2_ctl_msn_prepares_prefix_ca_and_passport_port(self):
        with open_launcher() as f:
            src = f.read()
        for token in (
            "--prepare-ca-dir",
            "L2_MSN_PASSPORT_PORT",
            "--passport-port",
            "--tls-cert",
            "--tls-key",
            "reg import",
        ):
            self.assertIn(token, src, f"Missing {token!r} in scripts/l2_ctl.sh")

    def test_l2_ctl_exports_msn_env_before_reg_import(self):
        with open_launcher() as f:
            src = f.read()

        idx_block = src.index('if [[ "${use_msn}" == "1" ]]; then')
        msn_block = src[idx_block:]
        idx_reg_import = msn_block.index('reg import "${msn_ca_reg}"')
        idx_export_bridge = msn_block.index("export L2_MSN_BRIDGE=1")
        idx_export_port = msn_block.index("export L2_MSN_PORT=")
        idx_export_passport = msn_block.index("export L2_MSN_PASSPORT_PORT=")
        idx_ld_preload = msn_block.index("run_shim_preload")  # exports LD_PRELOAD (scripts/lib/run_net.sh)

        self.assertLess(idx_export_bridge, idx_reg_import, "L2_MSN_BRIDGE must be exported before reg import")
        self.assertLess(idx_export_port, idx_reg_import, "L2_MSN_PORT must be exported before reg import")
        self.assertLess(idx_export_passport, idx_reg_import, "L2_MSN_PASSPORT_PORT must be exported before reg import")
        self.assertLess(idx_ld_preload, idx_reg_import, "LD_PRELOAD must be set before reg import")
        self.assertIn('"${has_active_l2}" == "0"', msn_block)
        self.assertIn("env -u LD_PRELOAD", msn_block)

    def test_l2_ctl_waits_for_wineserver_and_verifies_ca_import(self):
        """Regression: `wineserver -k` without `-w` raced `reg import` in a fresh
        win32 prefix; the CA was silently lost and MSN hung on 'Signing in'."""
        with open_launcher() as f:
            src = f.read()
        block = src[src.index('if [[ "${use_msn}" == "1" ]]; then'):]
        idx_kill = block.index('"${msn_ws}" -k')
        idx_wait = block.index('"${msn_ws}" -w')
        idx_import = block.index('reg import "${msn_ca_reg}"')
        self.assertLess(idx_kill, idx_wait)
        self.assertLess(idx_wait, idx_import, "must wait for the old wineserver before reg import")
        verify = block[idx_import:]
        key_def = verify[verify.index("msn_ca_key_path="):]
        self.assertIn("SystemCertificates", key_def[:200])
        self.assertIn("${msn_ca_sha1}", key_def[:200])
        idx_query = verify.index('reg query "${msn_ca_key_path}"')
        self.assertIn("log_error", verify[idx_query:idx_query + 1200])

    def test_l2_ctl_stop_terminates_orphaned_msn_bridges(self):
        """Regression: `stop all` left l2_msn_bridge.py running when its launcher was gone."""
        with open_launcher() as f:
            src = f.read()
        stop = src[src.index("cmd_stop() {"):src.index("usage() {")]
        # bash double-quoted "\\." == regex "\." (literal dot)
        self.assertIn('l2_msn_bridge\\\\.py', stop)
        self.assertIn("${SCRIPT_DIR}", stop, "bridge match must be scoped to this project")
        self.assertIn("msn_bridge_${target}", stop, "per-profile stop must only hit that profile's bridge")

    def test_system_linux_thresholds_configurable_from_env(self):
        mod = self._import_bridge()

        class _Tele(FakeTelemetryProvider):
            gpu = 60
            rtt = 233.0

            def read_gpu(self) -> str:
                return f"X | {self.gpu}°C | GPU 1% | VRAM 1/2 MiB | 1 W | 1 MHz"

            def read_ping(self) -> str:
                return f"Live :7777 — RTT {self.rtt} ms"

        with tempfile.TemporaryDirectory() as root:
            # Default lag threshold tolerates a ~233 ms baseline (real user RTT).
            t = _Tele()
            p = mod.system_linux_from_env(t, root, environ={})
            p.presence_label()
            self.assertEqual(p.poll_toasts(), [])
            t.rtt = 320.0
            p.presence_label()
            self.assertEqual(p.poll_toasts(), ["Lag :7777 RTT 320ms"])

            t2 = _Tele()
            t2.gpu, t2.rtt = 75, 400.0
            env = {"L2_MSN_GPU_HOT_C": "70", "L2_MSN_RTT_LAG_MS": "500"}
            p2 = mod.system_linux_from_env(t2, root, environ=env)
            p2.presence_label()
            self.assertEqual(p2.poll_toasts(), ["GPU caliente: 75C"])

            with open(os.path.join(root, ".env"), "w", encoding="utf-8") as fh:
                fh.write('L2_MSN_RTT_LAG_MS="150"\nL2_MSN_GPU_HOT_C="abc"\n')
            t3 = _Tele()
            t3.gpu = 84
            p3 = mod.system_linux_from_env(t3, root, environ={})
            p3.presence_label()
            # .env value applies; invalid value falls back to the safe default (85).
            self.assertEqual(p3.poll_toasts(), ["Lag :7777 RTT 233ms"])

    def test_load_dotenv_parses_values_without_overriding_env(self):
        mod = self._import_bridge()
        with tempfile.TemporaryDirectory() as tmpdir:
            env_path = os.path.join(tmpdir, ".env")
            with open(env_path, "w", encoding="utf-8") as f:
                f.write(
                    "# comment line\n"
                    "\n"
                    'GEMINI_API_KEY="test-key-123"\n'
                    "L2_MSN_AI_MODEL='gemini-2.5-flash'\n"
                    "export L2_MSN_AI_TIMEOUT=15\n"
                    "PLAIN_VAL=hello_world\n"
                )
            parsed = mod.load_dotenv_file(env_path)
            self.assertEqual(parsed["GEMINI_API_KEY"], "test-key-123")
            self.assertEqual(parsed["L2_MSN_AI_MODEL"], "gemini-2.5-flash")
            self.assertEqual(parsed["L2_MSN_AI_TIMEOUT"], "15")
            self.assertEqual(parsed["PLAIN_VAL"], "hello_world")

            self.assertEqual(
                mod.resolve_env_value(
                    "L2_MSN_AI_MODEL",
                    parsed,
                    environ={"L2_MSN_AI_MODEL": "custom-model"},
                ),
                "custom-model",
            )
            self.assertEqual(
                mod.resolve_env_value("GEMINI_API_KEY", parsed, environ={}),
                "test-key-123",
            )
            self.assertEqual(
                mod.resolve_env_value("MISSING_KEY", parsed, environ={}, default="fallback"),
                "fallback",
            )
            self.assertEqual(mod.load_dotenv_file(os.path.join(tmpdir, "missing.env")), {})

    def test_to_l2_ascii_transliterates_spanish_and_symbols(self):
        mod = self._import_bridge()
        out = mod.to_l2_ascii("¿Más daño en Catacumbas? ¡53°C — • «Sí»… ñÑüÜ")
        self.assertEqual(out, 'Mas dano en Catacumbas? 53C - - "Si"... nNuU')
        self.assertTrue(out.isascii())
        self.assertEqual(mod.to_l2_ascii("a\nb\n"), "a\nb\n")

    def test_ai_wiki_plugin_commands_history_and_markdown_cleanup(self):
        mod = self._import_bridge()

        class _FakeAiClient(mod.AiChatClient):
            def __init__(self) -> None:
                self.calls: list[tuple[str, list[dict[str, str]]]] = []
                self._model = "gemini-3.5-flash-lite"

            @property
            def model_name(self) -> str:
                return self._model

            @property
            def is_configured(self) -> bool:
                return True

            def set_model(self, model: str) -> None:
                self._model = model

            def generate(self, messages: list[dict[str, str]], system_prompt: str) -> str:
                self.calls.append((system_prompt, [dict(m) for m in messages]))
                return (
                    "**Doom Helmet**\n\n"
                    "• Drop: `Malruk Knight` — (*Lair of Antharas*) ¿Más daño? ¡Sí!\n"
                    "* Otro item ñ"
                )

        fake = _FakeAiClient()
        plugin = mod.AiWikiPlugin(client=fake, max_history_turns=3)
        self.assertEqual(plugin.contact.email, "wiki@l2.local")
        self.assertEqual(plugin.contact.friendly_name, "IA / L2 Wiki")

        help_out = plugin.handle_message("hero@l2.local", "/help")
        self.assertIn("drop", help_out.lower())
        self.assertIn("/reset", help_out)
        self.assertIn("/model [nombre]", help_out)
        self.assertTrue(help_out.isascii(), help_out)
        self.assertEqual(len(fake.calls), 0)

        model_out = plugin.handle_message("hero@l2.local", "/model")
        self.assertIn("gemini-3.5-flash-lite", model_out)
        self.assertIn("configurada", model_out.lower())
        self.assertTrue(model_out.isascii(), model_out)
        self.assertEqual(len(fake.calls), 0)

        switch_out = plugin.handle_message("hero@l2.local", "/model gemini-3.5-flash")
        self.assertIn("gemini-3.5-flash", switch_out)
        self.assertEqual(fake.model_name, "gemini-3.5-flash")
        bad_switch = plugin.handle_message("hero@l2.local", "/model ../evil?x=1")
        self.assertNotIn("actualizado", bad_switch.lower())
        self.assertEqual(fake.model_name, "gemini-3.5-flash")
        self.assertEqual(len(fake.calls), 0)

        r1 = plugin.handle_message("hero@l2.local", "donde cae doom helmet?")
        self.assertTrue(r1.isascii(), r1)
        self.assertIn("Doom Helmet", r1)
        self.assertIn("Malruk Knight", r1)
        self.assertIn("Lair of Antharas", r1)
        self.assertIn("- Drop: Malruk Knight - (Lair of Antharas) Mas dano? Si!", r1)
        self.assertIn("- Otro item n", r1)
        self.assertNotIn("\n\n", r1)
        self.assertNotIn("•", r1)
        self.assertNotIn("—", r1)
        self.assertNotIn("**", r1)
        self.assertNotIn("*Lair", r1)
        self.assertNotIn("`", r1)
        self.assertEqual(len(fake.calls), 1)
        sys_prompt = fake.calls[0][0]
        self.assertIn("Interlude", sys_prompt)
        self.assertIn("UNA SOLA FRASE", sys_prompt)
        self.assertIn("meollo", sys_prompt.lower())
        self.assertIn("desarrolles", sys_prompt.lower())
        self.assertIn("SIN saludos", sys_prompt)
        self.assertIn("sin lineas en blanco", sys_prompt.lower())
        self.assertIn("ascii", sys_prompt.lower())
        self.assertEqual(len(fake.calls[0][1]), 1)

        plugin.handle_message("hero@l2.local", "y el recipe?")
        self.assertEqual(len(fake.calls), 2)
        self.assertEqual(len(fake.calls[1][1]), 3)
        self.assertEqual([m["role"] for m in fake.calls[1][1]], ["user", "model", "user"])

        reset_out = plugin.handle_message("hero@l2.local", "/reset")
        self.assertIn("reinici", reset_out.lower())
        self.assertTrue(reset_out.isascii(), reset_out)
        plugin.handle_message("hero@l2.local", "nueva pregunta")
        self.assertEqual(len(fake.calls[2][1]), 1)

        # Rolling history cap: max_history_turns=3 -> max 6 stored + 1 current = 7
        for i in range(10):
            plugin.handle_message("hero@l2.local", f"q{i}")
        self.assertLessEqual(len(fake.calls[-1][1]), 7)

    def test_ai_wiki_plugin_unconfigured_and_error_handling(self):
        mod = self._import_bridge()

        class _UnconfiguredAi(mod.AiChatClient):
            @property
            def model_name(self) -> str:
                return "gemini-2.5-flash"

            @property
            def is_configured(self) -> bool:
                return False

            def generate(self, messages: list[dict[str, str]], system_prompt: str) -> str:
                raise AssertionError("Must not call generate when unconfigured")

        p_unconf = mod.AiWikiPlugin(client=_UnconfiguredAi())
        msg = p_unconf.handle_message("hero@l2.local", "spoil sop?")
        self.assertIn("GEMINI_API_KEY", msg)
        self.assertIn(".env", msg)

        class _FailingAi(mod.AiChatClient):
            @property
            def model_name(self) -> str:
                return "gemini-2.5-flash"

            @property
            def is_configured(self) -> bool:
                return True

            def generate(self, messages: list[dict[str, str]], system_prompt: str) -> str:
                raise mod.AiClientError("Límite de cuota temporal (429).")

        p_fail = mod.AiWikiPlugin(client=_FailingAi())
        err_msg = p_fail.handle_message("hero@l2.local", "spoil sop?")
        self.assertIn("429", err_msg)

    def test_gemini_ai_client_uses_header_auth_and_parses_response(self):
        mod = self._import_bridge()
        self.assertEqual(mod._DEFAULT_GEMINI_MODEL, "gemini-3.5-flash-lite")
        fake_secret = "unit-test-secret-key-xyz"
        client = mod.GeminiAiClient(api_key=fake_secret, model="gemini-3.5-flash-lite", timeout=10.0)
        self.assertTrue(client.is_configured)

        captured: dict[str, object] = {}

        class _FakeResp:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def read(self) -> bytes:
                return json.dumps(
                    {
                        "candidates": [
                            {
                                "content": {
                                    "parts": [
                                        {"text": "Drop: Malruk Knight\n"},
                                        {"text": "Zona: Lair of Antharas"},
                                    ]
                                }
                            }
                        ]
                    }
                ).encode("utf-8")

        def _fake_urlopen(req, timeout=0):
            captured["url"] = req.full_url
            captured["key_hdr"] = req.get_header("X-goog-api-key")
            captured["ctype"] = req.get_header("Content-type")
            captured["body"] = json.loads(req.data.decode("utf-8"))
            captured["timeout"] = timeout
            return _FakeResp()

        with mock.patch("urllib.request.urlopen", side_effect=_fake_urlopen):
            text = client.generate(
                messages=[{"role": "user", "text": "drop doom helmet"}],
                system_prompt="Eres experto en Interlude C6",
            )

        self.assertEqual(text, "Drop: Malruk Knight\nZona: Lair of Antharas")
        self.assertEqual(
            captured["url"],
            "https://generativelanguage.googleapis.com/v1beta/models/gemini-3.5-flash-lite:generateContent",
        )
        self.assertNotIn("key=", str(captured["url"]))
        self.assertEqual(captured["key_hdr"], fake_secret)
        self.assertEqual(captured["ctype"], "application/json")
        body = captured["body"]
        assert isinstance(body, dict)
        self.assertEqual(
            body["system_instruction"]["parts"][0]["text"],
            "Eres experto en Interlude C6",
        )
        self.assertEqual(
            body["contents"],
            [{"role": "user", "parts": [{"text": "drop doom helmet"}]}],
        )
        self.assertIn("generationConfig", body)

        for code in (401, 403, 429):
            http_err = urllib.error.HTTPError(
                url="https://generativelanguage.googleapis.com/v1beta/models/gemini-3.5-flash-lite:generateContent",
                code=code,
                msg="Error",
                hdrs=None,  # type: ignore[arg-type]
                fp=io.BytesIO(b"{}"),
            )
            with mock.patch("urllib.request.urlopen", side_effect=http_err):
                with self.assertRaises(mod.AiClientError) as ctx:
                    client.generate([{"role": "user", "text": "hola"}], "sys")
                self.assertNotIn(fake_secret, str(ctx.exception))

    def test_gemini_ai_client_auto_fallbacks_on_404_retired_model(self):
        mod = self._import_bridge()
        client = mod.GeminiAiClient(api_key="unit-test-secret", model="gemini-2.5-flash")
        called_urls: list[str] = []

        class _OkResp:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def read(self) -> bytes:
                return json.dumps(
                    {"candidates": [{"content": {"parts": [{"text": "Spoil: Stone Golem"}]}}]}
                ).encode("utf-8")

        def _fake_with_hint(req, timeout=0):
            called_urls.append(req.full_url)
            if len(called_urls) == 1:
                body = json.dumps(
                    {
                        "error": {
                            "code": 404,
                            "message": (
                                "This model models/gemini-2.5-flash is no longer available to new users. "
                                "Please update your code to use models/gemini-3.5-flash-lite."
                            ),
                        }
                    }
                ).encode("utf-8")
                raise urllib.error.HTTPError(req.full_url, 404, "Not Found", None, io.BytesIO(body))  # type: ignore[arg-type]
            return _OkResp()

        with mock.patch("urllib.request.urlopen", side_effect=_fake_with_hint):
            out = client.generate([{"role": "user", "text": "spoil sop"}], "sys")
        self.assertEqual(out, "Spoil: Stone Golem")
        self.assertEqual(len(called_urls), 2)
        self.assertTrue(called_urls[1].endswith("/models/gemini-3.5-flash-lite:generateContent"))
        self.assertEqual(client.model_name, "gemini-3.5-flash-lite")

        # Also test fallback to _DEFAULT_GEMINI_MODEL when 404 body has no model suggestion
        client2 = mod.GeminiAiClient(api_key="unit-test-secret", model="gemini-old-retired")
        called_urls2: list[str] = []

        def _fake_no_hint(req, timeout=0):
            called_urls2.append(req.full_url)
            if len(called_urls2) == 1:
                raise urllib.error.HTTPError(req.full_url, 404, "Not Found", None, io.BytesIO(b"{}"))  # type: ignore[arg-type]
            return _OkResp()

        with mock.patch("urllib.request.urlopen", side_effect=_fake_no_hint):
            out2 = client2.generate([{"role": "user", "text": "spoil sop"}], "sys")
        self.assertEqual(out2, "Spoil: Stone Golem")
        self.assertEqual(client2.model_name, "gemini-3.5-flash-lite")
        self.assertTrue(called_urls2[1].endswith("/models/gemini-3.5-flash-lite:generateContent"))

    def test_profile_email_flag_is_off_unless_asked(self):
        # AlarmWnd toasts travel as e-mail notifications; whether the client shows them with e-mail disabled
        # is unverified, so L2_MSN_EMAIL_ENABLED=1 turns it on for a live check
        mod = self._import_bridge()
        self.assertIn(b"EmailEnabled: 0\r\n", mod.format_profile_msg("a@b"))
        self.assertIn(b"EmailEnabled: 1\r\n", mod.format_profile_msg("a@b", email_enabled=True))
        with mock.patch.dict(os.environ, {"L2_MSN_EMAIL_ENABLED": "1"}):
            self.assertTrue(mod.email_enabled_from_env())
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertFalse(mod.email_enabled_from_env())

    def test_loot_contact_toasts_each_watched_drop_once(self):
        mod = self._import_bridge()

        class _Watcher:
            def __init__(self):
                self.drops = []

            def label(self):
                return "Botin: 2 objetos"

            def poll(self):
                out, self.drops = self.drops, []
                return out

        class _Drop:
            def __init__(self, text):
                self.text = text

            def toast(self):
                return self.text

        w = _Watcher()
        plugin = mod.LootAlertPlugin(w)
        self.assertEqual(plugin.contact.email, "botin@l2.local")
        self.assertEqual(plugin.presence_label(), "Botin: 2 objetos")
        self.assertEqual(plugin.poll_toasts(), [])
        w.drops = [_Drop("Botin: Gema de prueba x2"), _Drop("Botin: Mineral de prueba")]
        self.assertEqual(plugin.poll_toasts(), ["Botin: Gema de prueba x2", "Botin: Mineral de prueba"])
        self.assertEqual(plugin.poll_toasts(), [])
        self.assertIsNone(plugin.handle_message("x@y", "hola"))  # Switchboard closed: never answers

    def test_loot_slots_show_one_countdown_line_each_and_hide_when_empty(self):
        mod = self._import_bridge()

        class _Lines:
            def __init__(self):
                self.value = ["8 Mineral", "1 Gemstone B"]

            def lines(self):
                return self.value

        src = _Lines()
        slots = mod.loot_slots(src, 3)
        self.assertEqual([p.contact.email for p in slots], ["botin1@l2.local", "botin2@l2.local", "botin3@l2.local"])
        self.assertEqual([p.presence_label() for p in slots], ["8 Mineral", "1 Gemstone B", None])
        self.assertEqual([p.presence_visible() for p in slots], [True, True, False])
        src.value = ["a", "b", "c", "d", "e"]
        self.assertEqual([p.presence_label() for p in slots], ["a", "b", "+3 mas"])  # last slot sums the rest
        self.assertIsNone(slots[0].handle_message("x@y", "hola"))

    def test_hidden_contacts_go_offline_and_come_back_with_their_label(self):
        mod = self._import_bridge()
        spy = self._spy_plugin(mod, labels=["8 Mineral"] * 50)
        visible = [False]
        spy.presence_visible = lambda: visible[0]
        srv = self._start_dash_server([spy], toast_min_interval=0.0, dashboard_interval=0.05)
        try:
            ns, nr = self._ns_online(srv, 1)
            with ns:
                time.sleep(0.3)
                visible[0] = True
                time.sleep(0.3)
                ns.sendall(b"PNG\r\n")
                lines = [l for l, _ in self._read_ns_until(nr, "QNG 60")]
                email = spy.contact.email
                self.assertEqual(lines.count(f"FLN {email}"), 1, lines)  # hidden once, not every tick
                # an offline contact keeps its last name in the client: it gets its neutral name back first
                self.assertEqual(lines[lines.index(f"FLN {email}") - 1], f"NLN NLN {email} Spy 0")
                back = lines.index(f"FLN {email}") + 1
                self.assertEqual(lines[back], f"NLN NLN {email} 8%20Mineral 0")
                self.assertEqual(len([l for l in lines if l.startswith(f"NLN NLN {email} 8%20Mineral")]), 1, lines)
        finally:
            srv.stop()

    def test_loot_slot_count_comes_from_the_environment(self):
        mod = self._import_bridge()
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertEqual(mod.loot_slot_count_from_env(), 8)
        with mock.patch.dict(os.environ, {"L2_MSN_LOOT_SLOTS": "3"}):
            self.assertEqual(mod.loot_slot_count_from_env(), 3)
        for bad in ("-1", "99", "x"):
            with mock.patch.dict(os.environ, {"L2_MSN_LOOT_SLOTS": bad}):
                self.assertEqual(mod.loot_slot_count_from_env(), 8)

    def test_loot_contact_reads_the_real_l2items_paths(self):
        mod = self._import_bridge()
        plugin = mod.loot_alert_from_project(PROJECT_ROOT)
        w = plugin._watcher
        self.assertEqual(w._db, os.path.join(PROJECT_ROOT, "data", "l2items.db"))
        self.assertEqual(w._watch, os.path.join(PROJECT_ROOT, "data", "l2items", "watch.json"))

    def test_default_plugins_register_both_contacts_but_switchboard_stays_closed(self):
        mod = self._import_bridge()
        defaults = mod.build_default_plugins(PROJECT_ROOT)
        self.assertEqual([p.contact.email for p in defaults][:3], ["sistema@l2.local", "wiki@l2.local", "botin@l2.local"])
        self.assertEqual([p.contact.email for p in defaults][3:], [f"botin{i}@l2.local" for i in range(1, 9)])
        self.assertTrue(all(p.contact.group_id == 0 for p in defaults))

        class _StubWiki(mod.AiChatClient):
            @property
            def model_name(self) -> str:
                return "gemini-2.5-flash"

            @property
            def is_configured(self) -> bool:
                return True

            def generate(self, messages: list[dict[str, str]], system_prompt: str) -> str:
                return "• Spoil: Stone Golem / Cruma Tower (SOP ñ)"

        srv = mod.MsnBridgeServer(
            listen_host="127.0.0.1",
            dispatch_port=0,
            ns_port=0,
            sb_port=0,
            plugins=[
                mod.SystemLinuxPlugin(telemetry=FakeTelemetryProvider()),
                mod.AiWikiPlugin(client=_StubWiki()),
            ],
        )
        srv.start()
        try:
            ns, nr = self._ns_login(srv.ns_port)
            with ns:
                ns.sendall(b"SYN 4 0\r\n")
                self.assertEqual(nr.read_line(), "SYN 4 1 2 1")
                self.assertEqual(nr.read_line(), "GTC A")
                self.assertEqual(nr.read_line(), "BLP AL")
                self.assertEqual(nr.read_line(), "LSG 0 L2%20Linux%20Core 0")
                self.assertEqual(nr.read_line(), "LST sistema@l2.local Sistema%20Linux 11 0")
                self.assertEqual(nr.read_line(), "LST wiki@l2.local IA%20%2F%20L2%20Wiki 11 0")

                ns.sendall(b"XFR 6 SB\r\n")
                cookie = nr.read_line().split(" ")[5]

            with socket.create_connection(("127.0.0.1", srv.sb_port), timeout=3.0) as sb:
                sb.settimeout(3.0)
                sr = _WireReader(sb)
                sb.sendall(f"USR 1 hero@l2.local {cookie}\r\n".encode("utf-8"))
                self.assertEqual(sr.read_line(), "USR 1 OK hero@l2.local hero")
                sb.sendall(b"CAL 2 wiki@l2.local\r\n")
                self.assertEqual(sr.read_line(), "217 2")
        finally:
            srv.stop()


if __name__ == "__main__":
    unittest.main()
