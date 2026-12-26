#!/usr/bin/env python3
"""scripts/dev/browser_check.py: the steps an agent runs on a local page (with a fake browser, no Firefox)."""
import io
import json
import os
import socket
import struct
import sys
import tempfile
import threading
import unittest
from contextlib import redirect_stderr
from unittest import mock

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(ROOT, "scripts", "dev"))
import browser_check  # noqa: E402


class FakeBrowser:
    def __init__(self, truths=None):
        self.calls: list = []
        self.errors: list = []
        self.truths = truths or {}

    def eval(self, js):
        self.calls.append(("eval", js))
        return self.truths.get(js, True)

    def wait(self, js):
        self.calls.append(("wait", js))

    def go(self, url):
        self.calls.append(("go", url))

    def shot(self, path):
        self.calls.append(("shot", path))


class TestSteps(unittest.TestCase):
    def test_wait_js_waits_for_any_condition(self):
        # a click re-renders asynchronously: wait for the new text, not for an element that already exists
        b = FakeBrowser()
        browser_check.run_steps(b, "http://127.0.0.1:1/", [{"wait_js": "document.title === 'x'"}], io.StringIO())
        self.assertEqual(b.calls, [("wait", "!!(document.title === 'x')")])

    def test_assert_fails_on_a_falsy_expression(self):
        b = FakeBrowser({"!!(1 === 2)": False})
        with self.assertRaises(browser_check.BrowserError):
            browser_check.run_steps(b, "http://127.0.0.1:1/", [{"assert": "1 === 2"}], io.StringIO())

    def test_click_waits_for_the_element_first(self):
        b = FakeBrowser()
        browser_check.run_steps(b, "http://127.0.0.1:1/", [{"click": "#ok"}], io.StringIO())
        self.assertEqual([c[0] for c in b.calls], ["wait", "eval"])

    def test_unknown_steps_and_js_errors_fail(self):
        with self.assertRaises(browser_check.BrowserError):
            browser_check.run_steps(FakeBrowser(), "http://127.0.0.1:1/", [{"volar": 1}], io.StringIO())
        b = FakeBrowser()
        b.errors.append("TypeError: x")
        with self.assertRaises(browser_check.BrowserError):
            browser_check.run_steps(b, "http://127.0.0.1:1/", [{"eval": "1"}], io.StringIO())



class TestLoopbackOnly(unittest.TestCase):
    def test_only_local_pages(self):
        for url in ("http://127.0.0.1:7781/", "http://localhost:1/x", "http://[::1]:8/"):
            browser_check.check_loopback(url)
        for url in ("http://example.com/", "http://192.168.1.2/", "file:///etc/passwd", "http://10.0.0.1:7781/"):
            with self.assertRaises(browser_check.BrowserError, msg=url):
                browser_check.check_loopback(url)

    def test_main_refuses_a_remote_url_before_starting_firefox(self):
        with mock.patch.object(browser_check, "Browser") as browser, redirect_stderr(io.StringIO()) as err:
            self.assertEqual(browser_check.main(["browser_check.py", "http://example.com/"]), 1)
        browser.assert_not_called()
        self.assertIn("solo URLs locales", err.getvalue())


def frame(payload: bytes, op: int = 0x1, fin: bool = True) -> bytes:
    """A server frame (unmasked), with the three length encodings."""
    n = len(payload)
    size = bytes([n]) if n < 126 else bytes([126]) + struct.pack("!H", n) if n < 65536 else bytes([127]) + struct.pack("!Q", n)
    return bytes([(0x80 if fin else 0) | op]) + size + payload


def unmask(data: bytes) -> tuple[int, bytes]:
    """op and payload of one masked client frame."""
    n, i = data[1] & 0x7F, 2
    if n == 126:
        n, i = struct.unpack("!H", data[2:4])[0], 4
    elif n == 127:
        n, i = struct.unpack("!Q", data[2:10])[0], 10
    mask, body = data[i:i + 4], data[i + 4:i + 4 + n]
    return data[0] & 0x0F, bytes(b ^ mask[k & 3] for k, b in enumerate(body))


class FakeServer:
    """One local connection: answers the handshake with `status`, then sends `frames` and keeps what it gets."""

    def __init__(self, frames=b"", status=b"101 Switching Protocols"):
        self.listener = socket.create_server(("127.0.0.1", 0))
        self.port = self.listener.getsockname()[1]
        self.got = b""
        self.thread = threading.Thread(target=self._serve, args=(frames, status), daemon=True)
        self.thread.start()

    def _serve(self, frames, status):
        conn, _ = self.listener.accept()
        with conn:
            head = b""
            while b"\r\n\r\n" not in head:
                head += conn.recv(4096)
            conn.sendall(b"HTTP/1.1 " + status + b"\r\n\r\n" + frames)
            conn.settimeout(1)
            try:
                while chunk := conn.recv(1 << 20):
                    self.got += chunk
            except OSError:
                pass

    def close(self):
        self.listener.close()
        self.thread.join(3)


class TestWebSocket(unittest.TestCase):
    def test_reads_fragmented_and_long_messages_and_answers_pings(self):
        long = b"x" * 70_000
        srv = FakeServer(frame(b"hola ", fin=False) + frame(b"", op=0x9) + frame(b"mundo", op=0x0)
                         + frame(b"y" * 300) + frame(long))
        ws = browser_check.WebSocket("127.0.0.1", srv.port, "/session")
        self.assertEqual(ws.recv(), "hola mundo")
        self.assertEqual(ws.recv(), "y" * 300)
        self.assertEqual(ws.recv(), long.decode())
        ws.close()
        srv.close()
        self.assertEqual(srv.got[:2], bytes([0x8A, 0x80]))  # the pong, masked

    def test_sends_masked_text_frames_of_every_size(self):
        srv = FakeServer()
        ws = browser_check.WebSocket("127.0.0.1", srv.port, "/session")
        sizes = (5, 300, 70_000)
        for n in sizes:
            ws.send("a" * n)
        ws.close()
        srv.close()
        data, got = srv.got, []
        while data:
            n = data[1] & 0x7F
            head = 2 + (2 if n == 126 else 8 if n == 127 else 0)
            n = n if n < 126 else struct.unpack("!H", data[2:4])[0] if n == 126 else struct.unpack("!Q", data[2:10])[0]
            got.append(unmask(data[:head + 4 + n]))
            data = data[head + 4 + n:]
        self.assertEqual(got, [(0x1, b"a" * n) for n in sizes])

    def test_a_refused_handshake_or_a_close_fails(self):
        srv = FakeServer(status=b"404 Not Found")
        with self.assertRaises(browser_check.BrowserError):
            browser_check.WebSocket("127.0.0.1", srv.port, "/session")
        srv.close()
        srv = FakeServer(frame(b"", op=0x8))
        ws = browser_check.WebSocket("127.0.0.1", srv.port, "/session")
        with self.assertRaises(browser_check.BrowserError):
            ws.recv()
        ws.close()
        srv.close()


class FakeSocket:
    """Replies queued per call; records what was sent."""

    def __init__(self, replies):
        self.replies, self.sent = list(replies), []

    def send(self, text):
        self.sent.append(json.loads(text))

    def recv(self):
        return json.dumps(self.replies.pop(0))


def browser(replies):
    b = browser_check.Browser.__new__(browser_check.Browser)  # no Firefox: only the protocol on top of the socket
    b.ws, b._id, b.errors, b.context = FakeSocket(replies), 0, [], "ctx"
    return b


class TestBidi(unittest.TestCase):
    def test_call_skips_events_and_keeps_console_errors(self):
        b = browser([{"method": "log.entryAdded", "params": {"level": "error", "text": "boom"}},
                     {"method": "log.entryAdded", "params": {"level": "info", "text": "ok"}},
                     {"id": 1, "result": {"v": 2}}])
        self.assertEqual(b.call("x.y", {}), {"v": 2})
        self.assertEqual(b.errors, ["boom"])
        b = browser([{"id": 1, "type": "error", "error": "no such frame", "message": "m"}])
        with self.assertRaises(browser_check.BrowserError):
            b.call("x.y", {})

    def test_eval_returns_the_json_value_and_raises_on_exceptions(self):
        b = browser([{"id": 1, "result": {"type": "success", "result": {"value": json.dumps({"a": [1]})}}},
                     {"id": 2, "result": {"type": "success", "result": {"type": "undefined"}}},
                     {"id": 3, "result": {"type": "exception", "exceptionDetails": {"text": "ReferenceError"}}}])
        self.assertEqual(b.eval("x"), {"a": [1]})
        self.assertIsNone(b.eval("y"))
        with self.assertRaises(browser_check.BrowserError):
            b.eval("z")

    def test_wait_polls_until_true_or_times_out(self):
        no = {"type": "success", "result": {"value": "false"}}
        yes = {"type": "success", "result": {"value": "true"}}
        b = browser([{"id": 1, "result": no}, {"id": 2, "result": yes}])
        with mock.patch.object(browser_check.time, "sleep"):
            b.wait("ready")
        b = browser([{"id": k, "result": no} for k in range(1, 5)])
        with mock.patch.object(browser_check.time, "sleep"), \
                mock.patch.object(browser_check.time, "monotonic", side_effect=[0, 1, 20]):
            with self.assertRaises(browser_check.BrowserError):
                b.wait("never")

    def test_go_refuses_remote_pages_and_shot_writes_the_png(self):
        b = browser([{"id": 1, "result": {"data": "aGk="}}])
        with self.assertRaises(browser_check.BrowserError):
            b.go("http://example.com/")
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "s.png")
            b.shot(path)
            with open(path, "rb") as f:
                self.assertEqual(f.read(), b"hi")


class TestStepsMore(unittest.TestCase):
    def test_go_type_eval_and_shot(self):
        b, out = FakeBrowser(), io.StringIO()
        browser_check.run_steps(b, "http://127.0.0.1:1/app/", [{"go": "#x"}, {"go": "api"}, {"type": ["#q", "hi"]},
                                                              {"eval": "1"}, {"shot": "/tmp/a.png"}], out)
        self.assertIn(("go", "http://127.0.0.1:1/app/api"), b.calls)
        self.assertIn(("shot", "/tmp/a.png"), b.calls)
        self.assertIn("location.hash", b.calls[0][1])
        self.assertEqual(out.getvalue(), "true\n")


if __name__ == "__main__":
    unittest.main()
