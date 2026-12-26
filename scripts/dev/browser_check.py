#!/usr/bin/env python3
"""Eyes and hands for agents on local web pages: headless Firefox driven through WebDriver BiDi (stdlib only).

Loopback URLs only, a throw-away profile, no network beyond the page's own origin. Steps (JSON list) run in order:
  {"go": "#hash" | "http://127.0.0.1:PORT/..."}   navigate (a bare #hash stays on the same page)
  {"wait": "css selector"}                       wait until it exists (timeout 10 s)
  {"wait_ready": "prefix"}                       wait until <body data-ready> starts with prefix
  {"wait_js": "js expression"}                   wait until it is truthy (e.g. new text after a click)
  {"click": "css selector"}
  {"type": ["css selector", "text"]}             set the value and fire input/change
  {"eval": "js expression"}                      print its JSON value
  {"assert": "js expression"}                    fail unless truthy
  {"shot": "/abs/path.png"}                      screenshot of the viewport
JS errors and console.error messages fail the run.

  browser_check.py http://127.0.0.1:7781/ --steps steps.json [--width 1400 --height 900]
  browser_check.py http://127.0.0.1:7781/ --shot /tmp/x.png
"""
import argparse
import base64
import ipaddress
import json
import os
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import time
import urllib.parse
from types import TracebackType
from typing import Any

PREFS = """
user_pref("browser.shell.checkDefaultBrowser", false);
user_pref("browser.startup.homepage_override.mstone", "ignore");
user_pref("datareporting.policy.dataSubmissionEnabled", false);
user_pref("toolkit.telemetry.reportingpolicy.firstRun", false);
user_pref("app.update.enabled", false);
user_pref("network.proxy.type", 0);
user_pref("browser.safebrowsing.malware.enabled", false);
user_pref("browser.safebrowsing.phishing.enabled", false);
user_pref("network.captive-portal-service.enabled", false);
user_pref("network.connectivity-service.enabled", false);
user_pref("extensions.update.enabled", false);
"""


class BrowserError(RuntimeError):
    pass


def check_loopback(url: str) -> None:
    host = urllib.parse.urlsplit(url).hostname or ""
    if host != "localhost":
        try:
            if not ipaddress.ip_address(host).is_loopback:
                raise BrowserError(f"solo URLs locales: {url}")
        except ValueError:
            raise BrowserError(f"solo URLs locales: {url}") from None


class WebSocket:
    """Just enough RFC 6455 for a local BiDi session: masked text frames out, (fragmented) frames in."""

    def __init__(self, host: str, port: int, path: str) -> None:
        self.sock = socket.create_connection((host, port), timeout=30)
        key = base64.b64encode(os.urandom(16)).decode()
        self.sock.sendall((f"GET {path} HTTP/1.1\r\nHost: {host}:{port}\r\nUpgrade: websocket\r\n"
                           f"Connection: Upgrade\r\nSec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n").encode())
        head = b""
        while b"\r\n\r\n" not in head:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise BrowserError("BiDi: conexión cerrada en el handshake")
            head += chunk
        if b" 101 " not in head.split(b"\r\n", 1)[0]:
            raise BrowserError(f"BiDi: handshake rechazado: {head[:200]!r}")
        self._buf = head.split(b"\r\n\r\n", 1)[1]

    def _read(self, n: int) -> bytes:
        while len(self._buf) < n:
            chunk = self.sock.recv(1 << 20)
            if not chunk:
                raise BrowserError("BiDi: conexión cerrada")
            self._buf += chunk
        out, self._buf = self._buf[:n], self._buf[n:]
        return out

    def send(self, text: str) -> None:
        data = text.encode()
        head = bytes([0x81])
        n = len(data)
        head += bytes([0x80 | n]) if n < 126 else bytes([0x80 | 126]) + struct.pack("!H", n) if n < 65536 \
            else bytes([0x80 | 127]) + struct.pack("!Q", n)
        mask = os.urandom(4)
        self.sock.sendall(head + mask + bytes(b ^ mask[i & 3] for i, b in enumerate(data)))

    def recv(self) -> str:
        message = b""
        while True:
            b0, b1 = self._read(2)
            n = b1 & 0x7F
            if n == 126:
                n = struct.unpack("!H", self._read(2))[0]
            elif n == 127:
                n = struct.unpack("!Q", self._read(8))[0]
            payload = self._read(n)
            op = b0 & 0x0F
            if op == 0x9:  # ping
                self.sock.sendall(bytes([0x8A, 0x80 | len(payload)]) + b"\x00" * 4 + payload)
                continue
            if op == 0x8:
                raise BrowserError("BiDi: cerrado por el navegador")
            message += payload
            if b0 & 0x80:
                return message.decode()

    def close(self) -> None:
        self.sock.close()


class Browser:
    def __init__(self, width: int = 1400, height: int = 900) -> None:
        exe = shutil.which("firefox")
        if not exe:
            raise BrowserError("falta firefox")
        self.profile = tempfile.mkdtemp(prefix="l2-browser-")
        with open(os.path.join(self.profile, "user.js"), "w") as f:
            f.write(PREFS)
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            self.port = s.getsockname()[1]
        self.proc = subprocess.Popen([exe, "--headless", "--no-remote", "--profile", self.profile,
                                      f"--remote-debugging-port={self.port}", f"--width={width}",
                                      f"--height={height}", "about:blank"],
                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.ws = self._connect()
        self._id = 0
        self.errors: list[str] = []
        self.call("session.new", {"capabilities": {}})
        self.call("session.subscribe", {"events": ["log.entryAdded"]})
        self.context = self.call("browsingContext.getTree", {})["contexts"][0]["context"]
        self.call("browsingContext.setViewport", {"context": self.context,
                                                  "viewport": {"width": width, "height": height}})

    def _connect(self) -> WebSocket:
        deadline = time.monotonic() + 30
        while True:
            try:
                return WebSocket("127.0.0.1", self.port, "/session")
            except (OSError, BrowserError):
                if time.monotonic() > deadline or self.proc.poll() is not None:
                    raise BrowserError("firefox no abrió el puerto BiDi") from None
                time.sleep(0.3)

    def __enter__(self) -> "Browser":
        return self

    def __exit__(self, t: type[BaseException] | None, e: BaseException | None, tb: TracebackType | None) -> None:
        try:
            self.ws.close()
        finally:
            self.proc.terminate()
            try:
                self.proc.wait(10)
            except subprocess.TimeoutExpired:
                self.proc.kill()
            shutil.rmtree(self.profile, ignore_errors=True)

    def call(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        self._id += 1
        my_id = self._id
        self.ws.send(json.dumps({"id": my_id, "method": method, "params": params}))
        while True:
            msg = json.loads(self.ws.recv())
            if msg.get("method") == "log.entryAdded":
                entry = msg["params"]
                if entry.get("level") == "error":
                    self.errors.append(entry.get("text", ""))
                continue
            if msg.get("id") == my_id:
                if msg.get("type") == "error":
                    raise BrowserError(f"{method}: {msg.get('error')}: {msg.get('message')}")
                return dict(msg.get("result", {}))

    def go(self, url: str) -> None:
        check_loopback(url)
        self.call("browsingContext.navigate", {"context": self.context, "url": url, "wait": "complete"})

    def eval(self, expression: str) -> Any:
        res = self.call("script.evaluate", {"expression": f"(async () => JSON.stringify(await ({expression})))()",
                                            "target": {"context": self.context}, "awaitPromise": True})
        if res.get("type") == "exception":
            raise BrowserError(f"JS: {res['exceptionDetails'].get('text')}")
        raw = res["result"].get("value")
        return json.loads(raw) if isinstance(raw, str) else None

    def wait(self, expression: str, timeout: float = 10) -> None:
        deadline = time.monotonic() + timeout
        while not self.eval(f"!!({expression})"):
            if time.monotonic() > deadline:
                raise BrowserError(f"tiempo agotado esperando: {expression}")
            time.sleep(0.1)

    def shot(self, path: str) -> None:
        data = self.call("browsingContext.captureScreenshot", {"context": self.context})["data"]
        with open(path, "wb") as f:
            f.write(base64.b64decode(data))


def run_steps(b: Browser, base: str, steps: list[dict[str, Any]], out: Any = sys.stdout) -> None:
    for step in steps:
        (action, arg), = step.items()
        if action == "go":
            if str(arg).startswith("#"):
                # the page's ready marker is cleared first, so a following wait_ready sees the new render only
                b.eval(f"(delete document.body.dataset.ready, location.hash = {json.dumps(arg)}, true)")
            else:
                b.go(urllib.parse.urljoin(base, arg))
        elif action == "wait":
            b.wait(f"document.querySelector({json.dumps(arg)})")
        elif action == "wait_js":
            b.wait(f"!!({arg})")
        elif action == "wait_ready":
            b.wait(f"(document.body.dataset.ready || '').startsWith({json.dumps(arg)})")
        elif action == "click":
            b.wait(f"document.querySelector({json.dumps(arg)})")
            b.eval(f"(document.querySelector({json.dumps(arg)}).click(), true)")
        elif action == "type":
            sel, text = arg
            b.wait(f"document.querySelector({json.dumps(sel)})")
            b.eval(f"(() => {{ const e = document.querySelector({json.dumps(sel)}); e.focus(); e.value = {json.dumps(text)};"
                   f" e.dispatchEvent(new Event('input', {{bubbles: true}})); e.dispatchEvent(new Event('change', {{bubbles: true}}));"
                   f" return true; }})()")
        elif action == "eval":
            print(json.dumps(b.eval(arg), ensure_ascii=False), file=out)
        elif action == "assert":
            if not b.eval(f"!!({arg})"):
                raise BrowserError(f"falla: {arg}")
        elif action == "shot":
            b.shot(arg)
        else:
            raise BrowserError(f"paso desconocido: {action}")
        if b.errors:
            raise BrowserError("errores de JS: " + " | ".join(b.errors))


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("url")
    parser.add_argument("--steps", help="fichero JSON con la lista de pasos")
    parser.add_argument("--shot", help="captura tras cargar")
    parser.add_argument("--width", type=int, default=1400)
    parser.add_argument("--height", type=int, default=900)
    args = parser.parse_args(argv[1:])
    try:
        check_loopback(args.url)
        steps: list[dict[str, Any]] = [{"go": args.url}]
        if args.steps:
            with open(args.steps, encoding="utf-8") as f:
                steps += json.load(f)
        if args.shot:
            steps.append({"shot": args.shot})
        with Browser(args.width, args.height) as b:
            run_steps(b, args.url, steps)
    except BrowserError as exc:
        print(f"[browser] {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
