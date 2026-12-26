#!/usr/bin/env python3
"""
Local MSNP8 Bridge daemon for Lineage 2 Interlude native MSN window.

Implements the three MSNP8 planes (Dispatch, Notification, Switchboard) using
only Python's standard library, exposing modular contact plugins externally
without touching any client binary or asset (100% Ban-Safe).

PRIVACY (mandatory): nwindow.dll mirrors every ChatWnd message, sent or
received, to the GameServer (:7777) via Opcode 0xCE RequestSendMsnChatLog.
The Switchboard plane is therefore closed: no contact joins a chat, no RNG
opens a chat window and no plugin text is ever sent as a chat MSG. Bridge
content may only use zero-0xCE surfaces (MsnTree presence, AlarmWnd toasts).
"""

from __future__ import annotations

import argparse
from abc import ABC, abstractmethod
from collections import deque
from dataclasses import dataclass, field
import glob
import hashlib
import json
import os
import re
import secrets
import signal
import socket
import ssl
import struct
import subprocess
import sys
import threading
import time
from types import FrameType
from typing import Any, Mapping, Optional, Protocol
import unicodedata
import urllib.error
from urllib.parse import quote
import urllib.request

# also when imported as a module from elsewhere (scripts/ is not on sys.path then)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from listen_port import bind_listener, write_port_file  # noqa: E402

_MAX_LINE_BYTES = 8192
_MAX_MSG_PAYLOAD_BYTES = 65536
# MsnTree renders ~28-30 ASCII chars of friendly_name before clipping (218 px).
DASHBOARD_MAX_CHARS = 28
# AlarmWnd shows the single From-Addr line; keep it short and readable.
TOAST_MAX_CHARS = 64
# Alert thresholds (override: L2_MSN_GPU_HOT_C / L2_MSN_RTT_LAG_MS in env or .env).
# 300 ms tolerates high-latency baselines (~233 ms measured to L2 Sudamerica from EU).
DEFAULT_GPU_HOT_C = 85
DEFAULT_RTT_LAG_MS = 300.0
_SB_TICKET_TTL_SECONDS = 60.0
_DEFAULT_MAX_CONNECTIONS = 32
_DEFAULT_CHUNK_BYTES = 1200
_MAX_HTTP_HEADER_BYTES = 16384
_PASSPORT_CHALLENGE = (
    "lc=1033,id=507,tw=40,fs=1,ru=http%3A%2F%2Fmessenger%2Emsn%2Ecom,"
    "ct=1062764229,kpp=1,kv=5,ver=2.1.0173.1,tpf=43f8a4c8ed940c04e3740be46c4d1619"
)
_DEFAULT_GEMINI_MODEL = "gemini-3.5-flash-lite"
_DEFAULT_AI_TIMEOUT = 25.0
_GEMINI_API_BASE = "https://generativelanguage.googleapis.com/v1beta/models"
_MODEL_NAME_RE = re.compile(r"^[a-zA-Z0-9._-]{3,64}$")
_L2_INTERLUDE_SYSTEM_PROMPT = (
    "Eres una wiki ultraconcisa de Lineage 2 Interlude (Crónica 6, C6) dentro de un chat muy pequeño (L2ChatWnd). "
    "Reglas obligatorias:\n"
    "1. Por defecto responde SIEMPRE en UNA SOLA FRASE directa con el meollo del asunto (máximo ~180 caracteres), "
    "SIN saludos ni introducciones ('Buenas', 'Claro', etc.).\n"
    "2. SOLO desarrolla más (máximo 4-5 líneas cortas) si el usuario pide explícitamente que desarrolles, detalles o expliques más.\n"
    "3. Solo ASCII puro (sin tildes, ene, signos de apertura ni Markdown), sin lineas en blanco y usando '-' si haces lista.\n"
    "4. Estricto Interlude C6: da directamente el dato clave (mejor mob/spoil/drop + nivel + zona, o materiales clave), "
    "sin mezclar crónicas posteriores."
)


@dataclass(frozen=True)
class MsnGroup:
    """Represents a group returned via MSNP8 LSG."""

    group_id: int
    name: str
    guid: str = "0"


@dataclass(frozen=True)
class MsnContact:
    """Represents a contact returned via MSNP8 LST/ILN."""

    email: str
    friendly_name: str
    group_id: int = 0
    status: str = "NLN"
    lists_mask: int = 11  # FL(1) | AL(2) | RL(8)


@dataclass
class _PendingSbSession:
    session_id: int
    cookie: str
    expected_account: str
    created_at: float


@dataclass
class _SurfaceState:
    """Per-NS-connection state for zero-0xCE output surfaces."""

    labels: dict[str, str] = field(default_factory=dict)
    toasts: deque[tuple[str, str]] = field(default_factory=lambda: deque(maxlen=16))  # (email, text)
    last_dashboard: float = float("-inf")
    last_toast: float = float("-inf")
    flush_gen: int = 0
    hidden: set[str] = field(default_factory=set)


def encode_friendly(name: str) -> str:
    """Percent-encode a friendly name for MSNP8 tokens (spaces -> %20)."""
    return quote(name, safe="")


def split_utf8_chunks(text: str, max_bytes: int = _DEFAULT_CHUNK_BYTES) -> list[str]:
    """Split text into UTF-8 chunks <= max_bytes without splitting multibyte codepoints."""
    if max_bytes < 4:
        raise ValueError("max_bytes must be >= 4")
    if not text:
        return [""]

    chunks: list[str] = []
    current: list[str] = []
    current_bytes = 0

    for ch in text:
        ch_bytes = len(ch.encode("utf-8"))
        if current and current_bytes + ch_bytes > max_bytes:
            chunks.append("".join(current))
            current = [ch]
            current_bytes = ch_bytes
        else:
            current.append(ch)
            current_bytes += ch_bytes

    if current:
        chunks.append("".join(current))
    return chunks


def parse_msnp_command(raw_line: bytes) -> tuple[str, list[str]]:
    """Decode one MSNP8 command line (without CRLF) into (verb, args)."""
    text = raw_line.decode("utf-8", errors="replace").strip()
    if not text:
        return "", []
    parts = text.split(" ")
    return parts[0].upper(), parts[1:]


def parse_mime_message(payload: bytes) -> tuple[dict[str, str], str]:
    """Parse MSNP8 MIME headers and UTF-8 body from a raw MSG payload."""
    sep = payload.find(b"\r\n\r\n")
    sep_len = 4
    if sep == -1:
        sep = payload.find(b"\n\n")
        sep_len = 2

    if sep == -1:
        header_bytes = payload
        body_bytes = b""
    else:
        header_bytes = payload[:sep]
        body_bytes = payload[sep + sep_len :]

    headers: dict[str, str] = {}
    for line in header_bytes.decode("utf-8", errors="replace").splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            headers[k.strip().lower()] = v.strip()

    body = body_bytes.decode("utf-8", errors="replace")
    return headers, body


def sanitize_surface_text(text: str, max_chars: int) -> str:
    """Single-line, pure-ASCII, length-capped text for MsnTree/AlarmWnd."""
    flat = " ".join(to_l2_ascii(text).split())
    return flat[:max_chars]


def format_email_toast(text: str) -> bytes:
    """Format a zero-0xCE AlarmWnd toast (NS ``text/x-msmsgsemailnotification``).

    nwindow.dll (0x100bf07b) shows only the ``From-Addr`` value up to CRLF.
    ``Inbox-Unread`` must never be emitted: it branches to a no-op
    (0x10143b80) and suppresses the toast.
    """
    value = sanitize_surface_text(text, TOAST_MAX_CHARS)
    payload = (
        "MIME-Version: 1.0\r\n"
        "Content-Type: text/x-msmsgsemailnotification; charset=UTF-8\r\n"
        "\r\n"
        f"From-Addr: {value}\r\n"
        "\r\n"
    ).encode("ascii")
    return f"MSG Hotmail Hotmail {len(payload)}\r\n".encode("ascii") + payload


TOAST_MODES = ("online", "email")


def toast_mode_from_env() -> str:
    """L2_MSN_TOAST_MODE: ``online`` (default) or ``email``.

    ``email`` is the AlarmWnd e-mail notice; live on 2026-12-25 the client drew none (with
    EmailEnabled 0 or 1). ``online`` takes the contact offline and back online with the toast
    text as its name: the native "contact signed in" alert, also zero-0xCE.
    """
    mode = os.environ.get("L2_MSN_TOAST_MODE", "online")
    return mode if mode in TOAST_MODES else "online"


def email_enabled_from_env() -> bool:
    """L2_MSN_EMAIL_ENABLED=1: announce e-mail as enabled in the profile (AlarmWnd toasts are e-mail notices)."""
    return os.environ.get("L2_MSN_EMAIL_ENABLED", "0") == "1"


def format_profile_msg(email: str, email_enabled: bool = False) -> bytes:
    """Format the initial MSNP8 Hotmail profile MSG required by some clients."""
    payload = (
        "MIME-Version: 1.0\r\n"
        "Content-Type: text/x-msmsgsprofile; charset=UTF-8\r\n"
        f"LoginTime: {int(time.time())}\r\n"
        f"EmailEnabled: {1 if email_enabled else 0}\r\n"
        "MemberIdHigh: 1\r\n"
        "MemberIdLow: 1\r\n"
        "lang_preference: 1033\r\n"
        "preferredEmail: "
        f"{email}\r\n"
        "country: ES\r\n"
        "MSPAuth: Disabled\r\n"
        "\r\n"
    ).encode("utf-8")
    return f"MSG Hotmail Hotmail {len(payload)}\r\n".encode("ascii") + payload


def build_root_cert_reg(der_bytes: bytes) -> tuple[str, str]:
    """Build a Wine/Windows .reg snippet trusting a DER certificate in HKLM Root."""
    sha1_bytes = hashlib.sha1(der_bytes).digest()
    sha1_hex = sha1_bytes.hex().upper()
    blob = (
        struct.pack("<III", 3, 1, 20)
        + sha1_bytes
        + struct.pack("<III", 0x20, 1, len(der_bytes))
        + der_bytes
    )
    hex_bytes = [f"{b:02x}" for b in blob]
    prefix = '"Blob"=hex:'
    lines: list[str] = []
    # Wrap cleanly for regedit / Wine `reg import`
    first_chunk = 20
    lines.append(prefix + ",".join(hex_bytes[:first_chunk]) + ("," + "\\" if len(hex_bytes) > first_chunk else ""))
    for idx in range(first_chunk, len(hex_bytes), 25):
        chunk = hex_bytes[idx : idx + 25]
        is_last = idx + 25 >= len(hex_bytes)
        lines.append("  " + ",".join(chunk) + ("" if is_last else ",\\"))
    reg_text = (
        "Windows Registry Editor Version 5.00\r\n"
        "\r\n"
        f"[HKEY_LOCAL_MACHINE\\Software\\Microsoft\\SystemCertificates\\Root\\Certificates\\{sha1_hex}]\r\n"
        + "\r\n".join(lines)
        + "\r\n"
    )
    return sha1_hex, reg_text


def ensure_passport_ca_and_reg(ca_dir: str) -> tuple[str, str, str, str]:
    """Create (or reuse) a prefix-isolated CA/server cert for nexus.passport.com."""
    os.makedirs(ca_dir, mode=0o700, exist_ok=True)
    os.chmod(ca_dir, 0o700)  # makedirs(mode=) does not tighten a pre-existing dir
    cert_path = os.path.join(ca_dir, "passport.crt")
    key_path = os.path.join(ca_dir, "passport.key")
    reg_path = os.path.join(ca_dir, "passport_root.reg")

    if not (os.path.isfile(cert_path) and os.path.isfile(key_path)):
        subprocess.run(
            [
                "openssl",
                "req",
                "-x509",
                "-newkey",
                "rsa:2048",
                "-nodes",
                "-keyout",
                key_path,
                "-out",
                cert_path,
                "-days",
                "3650",
                "-subj",
                "/CN=nexus.passport.com/O=L2 Linux Core Local Bridge",
                "-addext",
                "basicConstraints=critical,CA:TRUE",
                "-addext",
                "subjectAltName=DNS:nexus.passport.com",
                "-addext",
                "keyUsage=critical,digitalSignature,keyEncipherment,keyCertSign",
            ],
            check=True,
            capture_output=True,
            text=True,
        )
    os.chmod(key_path, 0o600)

    with open(cert_path, "r", encoding="ascii") as f:
        pem_text = f.read()
    der_bytes = ssl.PEM_cert_to_DER_cert(pem_text)
    sha1_hex, reg_text = build_root_cert_reg(der_bytes)

    existing = None
    if os.path.isfile(reg_path):
        with open(reg_path, "r", encoding="utf-8", errors="replace", newline="") as f:
            existing = f.read()
    if existing != reg_text:
        tmp_reg = f"{reg_path}.tmp.{os.getpid()}"
        with open(tmp_reg, "w", encoding="utf-8", newline="") as f:
            f.write(reg_text)
        os.replace(tmp_reg, reg_path)

    return cert_path, key_path, reg_path, sha1_hex


class BufferedLineReader:
    """Exact byte-preserving buffered reader for mixed CRLF commands and binary payloads."""

    def __init__(self, sock: socket.socket) -> None:
        self._sock = sock
        self._buf = bytearray()

    def read_line(self, max_len: int = _MAX_LINE_BYTES) -> Optional[bytes]:
        """Read one CRLF-terminated line (returns None on EOF; raises socket.timeout)."""
        while True:
            idx = self._buf.find(b"\r\n")
            if idx != -1:
                if idx > max_len:
                    raise ValueError(f"Line exceeds max_len ({idx} > {max_len})")
                line = bytes(self._buf[:idx])
                del self._buf[: idx + 2]
                return line
            if len(self._buf) > max_len:
                raise ValueError(f"Buffer exceeds max_len ({len(self._buf)} > {max_len})")
            chunk = self._sock.recv(4096)
            if not chunk:
                if self._buf:
                    line = bytes(self._buf).rstrip(b"\r\n")
                    self._buf.clear()
                    return line
                return None
            self._buf.extend(chunk)

    def read_exact(self, length: int) -> Optional[bytes]:
        """Read exactly `length` bytes (returns None on premature EOF)."""
        if length == 0:
            return b""
        while len(self._buf) < length:
            remaining = length - len(self._buf)
            chunk = self._sock.recv(min(4096, remaining))
            if not chunk:
                return None
            self._buf.extend(chunk)
        data = bytes(self._buf[:length])
        del self._buf[:length]
        return data


class TelemetryProvider(ABC):
    """Abstract provider for host telemetry metrics."""

    @abstractmethod
    def read_gpu(self) -> str:
        ...

    @abstractmethod
    def read_cpu(self) -> str:
        ...

    @abstractmethod
    def read_temps(self) -> str:
        ...

    @abstractmethod
    def read_ping(self) -> str:
        ...

    @abstractmethod
    def read_scx(self) -> str:
        ...


class HostTelemetryProvider(TelemetryProvider):
    """Reads live Linux host metrics with safe timeouts and graceful fallbacks."""

    def __init__(self, project_root: str) -> None:
        self._project_root = project_root

    def _run_cmd(self, args: list[str], timeout: float = 2.0) -> Optional[str]:
        try:
            proc = subprocess.run(
                args,
                capture_output=True,
                text=True,
                timeout=timeout,
                check=False,
            )
        except (OSError, subprocess.SubprocessError):
            return None
        if proc.returncode != 0:
            return None
        out = proc.stdout.strip()
        return out if out else None

    def _read_text(self, path: str) -> Optional[str]:
        try:
            with open(path, "r", encoding="utf-8", errors="replace") as f:
                return f.read().strip()
        except OSError:
            return None

    def read_gpu(self) -> str:
        out = self._run_cmd(
            [
                "nvidia-smi",
                "--query-gpu=name,temperature.gpu,utilization.gpu,memory.used,memory.total,power.draw,clocks.gr",
                "--format=csv,noheader,nounits",
            ]
        )
        if not out:
            return "GPU: N/A (nvidia-smi no disponible)"
        first = out.splitlines()[0]
        parts = [p.strip() for p in first.split(",")]
        if len(parts) < 7:
            return f"GPU: {first}"
        name, temp, util, mem_used, mem_total, power, clock = parts[:7]
        return f"{name} | {temp}°C | GPU {util}% | VRAM {mem_used}/{mem_total} MiB | {power} W | {clock} MHz"

    def read_cpu(self) -> str:
        load_raw = self._read_text("/proc/loadavg") or "N/A"
        load_parts = load_raw.split()
        load_str = "/".join(load_parts[:3]) if len(load_parts) >= 3 else load_raw
        threads = os.cpu_count() or 0

        mem_str = "RAM N/A"
        meminfo = self._read_text("/proc/meminfo")
        if meminfo:
            kv: dict[str, int] = {}
            for line in meminfo.splitlines():
                m = re.match(r"^(\w+):\s+(\d+)\s+kB", line)
                if m:
                    kv[m.group(1)] = int(m.group(2))
            total_kb = kv.get("MemTotal", 0)
            avail_kb = kv.get("MemAvailable", 0)
            if total_kb > 0:
                used_gib = (total_kb - avail_kb) / (1024 * 1024)
                total_gib = total_kb / (1024 * 1024)
                mem_str = f"RAM {used_gib:.1f}/{total_gib:.1f} GiB"

        freq_str = ""
        freq_khz = self._read_text("/sys/devices/system/cpu/cpu0/cpufreq/scaling_cur_freq")
        if freq_khz and freq_khz.isdigit():
            freq_str = f" | {int(freq_khz) // 1000} MHz"

        return f"Load {load_str} ({threads} threads) | {mem_str}{freq_str}"

    def read_temps(self) -> str:
        entries: list[str] = []
        gpu_temp = self._run_cmd(
            ["nvidia-smi", "--query-gpu=temperature.gpu", "--format=csv,noheader,nounits"]
        )
        if gpu_temp:
            entries.append(f"GPU: {gpu_temp.splitlines()[0].strip()}°C")

        for hwmon_dir in sorted(glob.glob("/sys/class/hwmon/hwmon*")):
            name = self._read_text(os.path.join(hwmon_dir, "name")) or ""
            if name not in ("coretemp", "k10temp", "zenpower", "nvme", "acpitz"):
                continue
            inputs = sorted(glob.glob(os.path.join(hwmon_dir, "temp*_input")))
            vals: list[float] = []
            for inp in inputs:
                raw = self._read_text(inp)
                if raw and raw.lstrip("-").isdigit():
                    vals.append(int(raw) / 1000.0)
            if vals:
                entries.append(f"{name}: {max(vals):.0f}°C")

        return " | ".join(entries) if entries else "Temps: N/A"

    def _parse_ss_rtt(self, text: str) -> Optional[str]:
        rtt_m = re.search(r"\brtt:([0-9.]+)/([0-9.]+)", text)
        if not rtt_m:
            return None
        min_m = re.search(r"\bminrtt:([0-9.]+)", text)
        retrans_m = re.search(r"\bretrans:(\d+/\d+)", text)
        cc_m = re.search(r"\b(bbr|cubic|reno|vegas)\b", text)
        parts = [f"RTT {float(rtt_m.group(1)):.1f} ms"]
        if min_m:
            parts[0] += f" (min {float(min_m.group(1)):.1f} ms)"
        if retrans_m:
            parts.append(f"retrans {retrans_m.group(1)}")
        if cc_m:
            parts.append(f"cc {cc_m.group(1)}")
        return " | ".join(parts)

    def read_ping(self) -> str:
        live = self._run_cmd(["ss", "-tin", "state", "established", "( dport = :7777 )"])
        if live:
            parsed = self._parse_ss_rtt(live)
            if parsed:
                return f"Live :7777 — {parsed}"

        log_path = os.path.join(self._project_root, "net_telemetry.log")
        try:
            with open(log_path, "r", encoding="utf-8", errors="replace") as f:
                tail = "".join(deque(f, maxlen=30))
        except OSError:
            return "Ping/RTT: sin conexión activa :7777 ni net_telemetry.log"

        parsed = self._parse_ss_rtt(tail)
        if parsed:
            return f"Último log :7777 — {parsed}"
        return "Ping/RTT: sin datos recientes :7777"

    def read_scx(self) -> str:
        state = self._read_text("/sys/kernel/sched_ext/state") or "no soportado"
        ops = self._read_text("/sys/kernel/sched_ext/root/ops")
        ntsync = "activo" if os.access("/dev/ntsync", os.R_OK | os.W_OK) else "inactivo"
        scx_str = f"{state} ({ops})" if state == "enabled" and ops else state
        return f"sched_ext: {scx_str} | NTSYNC: {ntsync}"


class MsnContactPlugin(ABC):
    """Base contract for MSNP8 bridge contacts (Open-Closed plugin interface).

    Output only travels through zero-0xCE surfaces:
    - ``presence_label``: live text shown as the contact name in MsnTree
      (silent ``NLN`` rename, no sound, no toast).
    - ``poll_toasts``: short alerts shown by AlarmWnd (email notification).
    ``handle_message`` is NOT wired: the Switchboard is privacy-closed.
    """

    @property
    @abstractmethod
    def contact(self) -> MsnContact:
        ...

    @abstractmethod
    def handle_message(self, sender: str, text: str) -> Optional[str]:
        ...

    def presence_label(self) -> Optional[str]:
        return None

    def poll_toasts(self) -> list[str]:
        return []

    def presence_visible(self) -> bool:
        """False takes the contact offline (silent ``FLN``); back to True brings it online with its label."""
        return True


class SystemLinuxPlugin(MsnContactPlugin):
    """Built-in Contacto #4: live Linux host telemetry and utilities."""

    def __init__(
        self,
        telemetry: TelemetryProvider,
        gpu_hot_c: int = DEFAULT_GPU_HOT_C,
        rtt_lag_ms: float = DEFAULT_RTT_LAG_MS,
    ) -> None:
        self._telemetry = telemetry
        self._gpu_hot_c = gpu_hot_c
        self._rtt_lag_ms = rtt_lag_ms
        self._gpu_hot = False
        self._lagging = False
        self._toasts: list[str] = []
        self._contact = MsnContact(
            email="sistema@l2.local",
            friendly_name="Sistema Linux",
            group_id=0,
            status="NLN",
            lists_mask=11,
        )

    @property
    def contact(self) -> MsnContact:
        return self._contact

    def presence_label(self) -> Optional[str]:
        gpu_m = re.search(r"\|\s*(\d+)\s*°C\s*\|\s*GPU\s+(\d+)%", self._telemetry.read_gpu())
        ping = self._telemetry.read_ping()
        rtt_m = re.search(r"\bRTT\s+([0-9.]+)\s*ms", ping)
        live = ping.startswith("Live")
        gpu_part = "GPU --"
        if gpu_m:
            temp = int(gpu_m.group(1))
            gpu_part = f"GPU {temp}C {gpu_m.group(2)}%"
            hot = temp >= self._gpu_hot_c
            if hot and not self._gpu_hot:
                self._toasts.append(f"GPU caliente: {temp}C")
            self._gpu_hot = hot
        rtt_part = "RTT --"
        if rtt_m:
            rtt = float(rtt_m.group(1))
            # '*' marks a stale value read from net_telemetry.log (no live :7777).
            rtt_part = f"RTT {rtt:.0f}ms" + ("" if live else "*")
            lag = live and rtt >= self._rtt_lag_ms
            if lag and not self._lagging:
                self._toasts.append(f"Lag :7777 RTT {rtt:.0f}ms")
            self._lagging = lag
        return f"{gpu_part} {rtt_part}"

    def poll_toasts(self) -> list[str]:
        items, self._toasts = self._toasts, []
        return items

    def handle_message(self, sender: str, text: str) -> Optional[str]:
        del sender
        cleaned = text.strip()
        if not cleaned:
            return None
        cmd = cleaned.split()[0].lstrip("/!").lower()
        if cmd in ("help", "ayuda", "?"):
            reply = (
                "Comandos Sistema Linux:\n"
                "- status - resumen completo (GPU/CPU/RTT/SCX)\n"
                "- gpu - modelo, temp, uso, VRAM, potencia y reloj\n"
                "- cpu - carga media, hilos, RAM y frecuencia\n"
                "- temp - temperaturas GPU/CPU/NVMe\n"
                "- ping - RTT/retrans de :7777 (live o log)\n"
                "- scx - estado de sched_ext y NTSYNC\n"
                "- help - esta ayuda"
            )
        elif cmd == "status":
            reply = (
                f"GPU: {self._telemetry.read_gpu()}\n"
                f"CPU: {self._telemetry.read_cpu()}\n"
                f"NET: {self._telemetry.read_ping()}\n"
                f"SYS: {self._telemetry.read_scx()}"
            )
        elif cmd in ("temp", "temps"):
            reply = self._telemetry.read_temps()
        elif cmd == "gpu":
            reply = self._telemetry.read_gpu()
        elif cmd == "cpu":
            reply = self._telemetry.read_cpu()
        elif cmd in ("ping", "rtt", "net"):
            reply = self._telemetry.read_ping()
        elif cmd in ("scx", "ntsync"):
            reply = self._telemetry.read_scx()
        else:
            reply = f"Comando desconocido: '{cmd}'. Escribe 'help' para ver comandos disponibles."
        return to_l2_ascii(reply)


def load_dotenv_file(env_path: str) -> dict[str, str]:
    """Parse a simple .env file into a dict without external dependencies."""
    if not os.path.isfile(env_path):
        return {}
    values: dict[str, str] = {}
    try:
        with open(env_path, "r", encoding="utf-8", errors="replace") as f:
            for raw_line in f:
                line = raw_line.strip()
                if not line or line.startswith("#"):
                    continue
                if line.startswith("export "):
                    line = line[7:].strip()
                if "=" not in line:
                    continue
                key, val = line.split("=", 1)
                key = key.strip()
                val = val.strip()
                if not key:
                    continue
                if len(val) >= 2 and val[0] == val[-1] and val[0] in ('"', "'"):
                    val = val[1:-1]
                values[key] = val
    except OSError:
        return {}
    return values


def resolve_env_value(
    key: str,
    dotenv: Mapping[str, str],
    environ: Optional[Mapping[str, str]] = None,
    default: str = "",
) -> str:
    """Resolve config key preferring non-empty process env over .env over default."""
    env_map = os.environ if environ is None else environ
    env_val = env_map.get(key)
    if env_val is not None and env_val.strip() != "":
        return env_val.strip()
    file_val = dotenv.get(key)
    if file_val is not None and file_val.strip() != "":
        return file_val.strip()
    return default


_L2_ASCII_MAP = str.maketrans(
    {
        "°": "",
        "•": "-",
        "—": "-",
        "–": "-",
        "¡": "",
        "¿": "",
        "“": '"',
        "”": '"',
        "«": '"',
        "»": '"',
        "‘": "'",
        "’": "'",
        "…": "...",
    }
)


def to_l2_ascii(text: str) -> str:
    """Transliterate Spanish accents and punctuation to clean ASCII for L2Font-e.utx."""
    mapped = text.translate(_L2_ASCII_MAP)
    decomposed = unicodedata.normalize("NFKD", mapped)
    stripped = "".join(ch for ch in decomposed if unicodedata.category(ch) != "Mn")
    return stripped.encode("ascii", errors="ignore").decode("ascii")


def clean_markdown_for_l2(text: str) -> str:
    """Strip Markdown and non-ASCII glyphs that render poorly inside L2ChatWnd."""
    cleaned = text.replace("\r\n", "\n")
    cleaned = re.sub(r"```[a-zA-Z0-9_-]*\n?", "", cleaned)
    cleaned = re.sub(r"`([^`]+)`", r"\1", cleaned)
    cleaned = re.sub(r"\*\*([^*]+)\*\*", r"\1", cleaned)
    cleaned = re.sub(r"__([^_]+)__", r"\1", cleaned)
    cleaned = re.sub(r"(?m)^#{1,6}\s+", "", cleaned)
    cleaned = re.sub(r"(?m)^\s*[\*\-•]\s+", "- ", cleaned)
    cleaned = re.sub(r"(?<!\*)\*([^*\n]+)\*(?!\*)", r"\1", cleaned)
    cleaned = re.sub(r"\s*[—–]\s*", " - ", cleaned)
    cleaned = re.sub(r"\n{2,}", "\n", cleaned)
    compact = "\n".join(line.strip() for line in cleaned.splitlines() if line.strip())
    return to_l2_ascii(compact)


class AiClientError(Exception):
    """Safe, user-facing error raised by AI chat clients (never contains secrets)."""


class AiChatClient(ABC):
    """Abstract chat completion backend for AiWikiPlugin."""

    @property
    @abstractmethod
    def model_name(self) -> str:
        ...

    @property
    @abstractmethod
    def is_configured(self) -> bool:
        ...

    @abstractmethod
    def generate(self, messages: list[dict[str, str]], system_prompt: str) -> str:
        ...

    def set_model(self, model: str) -> None:
        del model
        raise AiClientError("Este backend no permite cambiar de modelo en caliente.")


class GeminiAiClient(AiChatClient):
    """Pure-stdlib Google Gemini API client using header auth (no key in URL)."""

    def __init__(
        self,
        api_key: str,
        model: str = _DEFAULT_GEMINI_MODEL,
        timeout: float = _DEFAULT_AI_TIMEOUT,
    ) -> None:
        self._api_key = api_key.strip()
        self._model = model.strip() or _DEFAULT_GEMINI_MODEL
        self._timeout = timeout if timeout > 0 else _DEFAULT_AI_TIMEOUT

    @classmethod
    def from_env(
        cls,
        project_root: str,
        environ: Optional[Mapping[str, str]] = None,
    ) -> "GeminiAiClient":
        dotenv = load_dotenv_file(os.path.join(project_root, ".env"))
        api_key = resolve_env_value("GEMINI_API_KEY", dotenv, environ=environ)
        model = resolve_env_value(
            "L2_MSN_AI_MODEL",
            dotenv,
            environ=environ,
            default=_DEFAULT_GEMINI_MODEL,
        )
        timeout_raw = resolve_env_value(
            "L2_MSN_AI_TIMEOUT",
            dotenv,
            environ=environ,
            default=str(_DEFAULT_AI_TIMEOUT),
        )
        try:
            timeout = float(timeout_raw)
        except ValueError:
            timeout = _DEFAULT_AI_TIMEOUT
        return cls(api_key=api_key, model=model, timeout=timeout)

    @property
    def model_name(self) -> str:
        return self._model

    @property
    def is_configured(self) -> bool:
        return bool(self._api_key and not self._api_key.lower().startswith("tu_"))

    def set_model(self, model: str) -> None:
        candidate = model.strip()
        if not _MODEL_NAME_RE.fullmatch(candidate):
            raise AiClientError(f"Nombre de modelo inválido: '{candidate}'.")
        self._model = candidate

    def _post_generate(self, model: str, payload: bytes) -> bytes:
        url = f"{_GEMINI_API_BASE}/{model}:generateContent"
        req = urllib.request.Request(
            url,
            data=payload,
            headers={
                "Content-Type": "application/json",
                "x-goog-api-key": self._api_key,
            },
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=self._timeout) as resp:
            return resp.read()

    def _extract_fallback_model(self, err_body: bytes, failed_model: str) -> Optional[str]:
        text = err_body.decode("utf-8", errors="replace")
        for match in re.finditer(r"models/([a-zA-Z0-9._-]+)", text):
            suggested = match.group(1).rstrip("._-")
            if suggested != failed_model and _MODEL_NAME_RE.fullmatch(suggested):
                return suggested
        if failed_model != _DEFAULT_GEMINI_MODEL:
            return _DEFAULT_GEMINI_MODEL
        return None

    def generate(self, messages: list[dict[str, str]], system_prompt: str) -> str:
        if not self.is_configured:
            raise AiClientError(
                "Falta configurar GEMINI_API_KEY en .env (ejemplo en .env.example)."
            )
        contents = [
            {
                "role": "model" if m.get("role") == "model" else "user",
                "parts": [{"text": m.get("text", "")}],
            }
            for m in messages
        ]
        payload = json.dumps(
            {
                "system_instruction": {"parts": [{"text": system_prompt}]},
                "contents": contents,
                "generationConfig": {
                    "temperature": 0.3,
                    "maxOutputTokens": 320,
                },
            }
        ).encode("utf-8")

        raw: Optional[bytes] = None
        attempted_model = self._model
        try:
            raw = self._post_generate(attempted_model, payload)
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                try:
                    err_body = exc.read()
                except OSError:
                    err_body = b""
                fallback = self._extract_fallback_model(err_body, attempted_model)
                if fallback:
                    try:
                        raw = self._post_generate(fallback, payload)
                        self._model = fallback
                    except urllib.error.HTTPError as retry_exc:
                        raise AiClientError(
                            f"Gemini API devolvió error HTTP {retry_exc.code} (modelo: {fallback})."
                        ) from None
                    except (urllib.error.URLError, TimeoutError, OSError):
                        raise AiClientError(
                            "No se pudo conectar con Gemini API (revisa red o timeout)."
                        ) from None
                else:
                    raise AiClientError(
                        f"Gemini API devolvió error HTTP 404 (modelo: {attempted_model})."
                    ) from None
            elif exc.code in (401, 403):
                raise AiClientError(
                    "Error de autenticación con Gemini API (revisa GEMINI_API_KEY en .env)."
                ) from None
            elif exc.code == 429:
                raise AiClientError(
                    "Cuota de Gemini API agotada temporalmente (429). Espera unos segundos."
                ) from None
            else:
                raise AiClientError(f"Gemini API devolvió error HTTP {exc.code}.") from None
        except (urllib.error.URLError, TimeoutError, OSError):
            raise AiClientError(
                "No se pudo conectar con Gemini API (revisa red o timeout)."
            ) from None

        try:
            data = json.loads(raw.decode("utf-8", errors="replace"))
        except json.JSONDecodeError:
            raise AiClientError("Respuesta inválida de Gemini API.") from None

        candidates = data.get("candidates") or []
        if not candidates:
            raise AiClientError("Gemini no devolvió respuesta para esa consulta.")
        parts = ((candidates[0] or {}).get("content") or {}).get("parts") or []
        text = "".join(str(p.get("text", "")) for p in parts if isinstance(p, dict)).strip()
        if not text:
            raise AiClientError("Gemini devolvió una respuesta vacía.")
        return text


class AiWikiPlugin(MsnContactPlugin):
    """Contacto #1/#2: Lineage 2 Interlude C6 AI assistant backed by AiChatClient."""

    def __init__(
        self,
        client: AiChatClient,
        max_history_turns: int = 6,
    ) -> None:
        self._client = client
        self._max_history_turns = max(1, max_history_turns)
        self._lock = threading.Lock()
        self._histories: dict[str, deque[dict[str, str]]] = {}
        self._contact = MsnContact(
            email="wiki@l2.local",
            friendly_name="IA / L2 Wiki",
            group_id=0,
            status="NLN",
            lists_mask=11,
        )

    @property
    def contact(self) -> MsnContact:
        return self._contact

    def _get_history(self, sender: str) -> deque[dict[str, str]]:
        key = sender.lower()
        hist = self._histories.get(key)
        if hist is None:
            hist = deque(maxlen=self._max_history_turns * 2)
            self._histories[key] = hist
        return hist

    def handle_message(self, sender: str, text: str) -> Optional[str]:
        cleaned = text.strip()
        if not cleaned:
            return None
        lower = cleaned.lower()
        if lower in ("help", "/help", "ayuda", "/ayuda", "?"):
            return to_l2_ascii(
                "IA / L2 Wiki (Interlude C6):\n"
                "Pregunta libremente sobre drops, spoil, recipes, quests o subclases.\n"
                "Ejemplos: drop doom helmet, spoil sop, recipe draconic bow\n"
                "- /reset - reinicia la memoria de la conversacion\n"
                "- /model [nombre] - muestra o cambia el modelo y estado de GEMINI_API_KEY\n"
                "- /help - esta ayuda"
            )
        if lower in ("/reset", "reset", "/clear"):
            with self._lock:
                self._histories.pop(sender.lower(), None)
            return "Memoria de conversacion reiniciada."
        if lower in ("/model", "model"):
            status = "configurada" if self._client.is_configured else "no configurada"
            return to_l2_ascii(f"Modelo: {self._client.model_name} | GEMINI_API_KEY: {status}")
        if lower.startswith("/model ") or lower.startswith("model "):
            target_model = cleaned.split(None, 1)[1].strip()
            if not _MODEL_NAME_RE.fullmatch(target_model):
                return to_l2_ascii(f"Nombre de modelo invalido: '{target_model}'.")
            try:
                self._client.set_model(target_model)
            except AiClientError as exc:
                return to_l2_ascii(str(exc))
            return to_l2_ascii(f"Modelo actualizado a: {self._client.model_name}")

        if not self._client.is_configured:
            return "Falta configurar GEMINI_API_KEY en .env (ejemplo en .env.example) y reiniciar con --msn."

        with self._lock:
            history_snapshot = list(self._get_history(sender))
        history_snapshot.append({"role": "user", "text": cleaned})

        try:
            raw_reply = self._client.generate(history_snapshot, _L2_INTERLUDE_SYSTEM_PROMPT)
        except AiClientError as exc:
            return to_l2_ascii(str(exc))

        reply = clean_markdown_for_l2(raw_reply)
        with self._lock:
            hist = self._get_history(sender)
            hist.append({"role": "user", "text": cleaned})
            hist.append({"role": "model", "text": reply})
        return reply


class _ProtocolLogger:
    """Thread-safe optional protocol trace logger (redacts credentials)."""

    def __init__(self, log_path: Optional[str]) -> None:
        self._path = log_path
        self._lock = threading.Lock()
        if self._path:
            parent = os.path.dirname(os.path.abspath(self._path))
            os.makedirs(parent, exist_ok=True)

    def log(self, plane: str, direction: str, line: str) -> None:
        if not self._path:
            return
        safe_line = line
        if safe_line.upper().startswith("USR ") and " TWN S " in safe_line.upper():
            parts = safe_line.split(" ", 4)
            if len(parts) == 5:
                safe_line = " ".join(parts[:4] + ["<REDACTED>"])
        ts = time.strftime("%Y-%m-%d %H:%M:%S")
        entry = f"[{ts}] [{plane}] {direction} {safe_line}\n"
        with self._lock:
            try:
                with open(self._path, "a", encoding="utf-8") as f:
                    f.write(entry)
            except OSError:
                pass


class MsnBridgeServer:
    """Three-plane local MSNP8 server (Dispatch, Notification, Switchboard)."""

    def __init__(
        self,
        listen_host: str = "127.0.0.1",
        dispatch_port: int = 18630,
        ns_port: int = 0,
        sb_port: int = 0,
        passport_port: Optional[int] = None,
        tls_cert: Optional[str] = None,
        tls_key: Optional[str] = None,
        require_twn: Optional[bool] = None,
        plugins: Optional[list[MsnContactPlugin]] = None,
        groups: Optional[list[MsnGroup]] = None,
        max_connections: int = _DEFAULT_MAX_CONNECTIONS,
        log_file: Optional[str] = None,
        poll_interval: float = 0.25,
        dashboard_interval: float = 5.0,
        toast_min_interval: float = 4.0,
        toast_mode: str = "email",
        port_tries: int = 1,
    ) -> None:
        if max_connections < 1:
            raise ValueError("max_connections must be >= 1")
        self._listen_host = listen_host
        self._req_dispatch_port = dispatch_port
        self._req_ns_port = ns_port
        self._req_sb_port = sb_port
        self._req_passport_port = passport_port
        self._port_tries = port_tries  # dispatch and passport move past ports in use (they are reported, not fixed)
        self._tls_cert = tls_cert
        self._tls_key = tls_key
        self._require_twn = (
            (tls_cert is not None and tls_key is not None)
            if require_twn is None
            else require_twn
        )
        self._poll_interval = poll_interval
        self._dashboard_interval = dashboard_interval
        self._toast_min_interval = toast_min_interval
        self._toast_mode = toast_mode
        self._flush_gen = 0
        self._groups = groups if groups is not None else [MsnGroup(group_id=0, name="L2 Linux Core")]
        self._plugins: dict[str, MsnContactPlugin] = {}
        for plugin in plugins or []:
            self._plugins[plugin.contact.email.lower()] = plugin

        self._logger = _ProtocolLogger(log_file)
        self._stop_event = threading.Event()
        self._sem = threading.BoundedSemaphore(max_connections)
        self._lock = threading.Lock()
        self._next_sid = 1000
        self._pending_sb: dict[str, _PendingSbSession] = {}

        self._ds_sock: Optional[socket.socket] = None
        self._ns_sock: Optional[socket.socket] = None
        self._sb_sock: Optional[socket.socket] = None
        self._pp_sock: Optional[socket.socket] = None
        self._ssl_ctx: Optional[ssl.SSLContext] = None
        self._accept_threads: list[threading.Thread] = []

        self.dispatch_port: int = 0
        self.ns_port: int = 0
        self.sb_port: int = 0
        self.passport_port: int = 0

    def _bind_listener(self, port: int, tries: int = 1, exclude: tuple[int, ...] = ()) -> socket.socket:
        sock = bind_listener(self._listen_host, port, tries=tries, exclude=exclude)
        sock.settimeout(0.25)
        return sock

    def start(self) -> None:
        """Bind DS/NS/SB listeners and start background accept threads."""
        self._stop_event.clear()
        self._ds_sock = self._bind_listener(self._req_dispatch_port, self._port_tries)
        self._ns_sock = self._bind_listener(self._req_ns_port)
        self._sb_sock = self._bind_listener(self._req_sb_port)

        self.dispatch_port = int(self._ds_sock.getsockname()[1])
        self.ns_port = int(self._ns_sock.getsockname()[1])
        self.sb_port = int(self._sb_sock.getsockname()[1])

        planes = [
            ("DS", self._ds_sock, self._handle_dispatch),
            ("NS", self._ns_sock, self._handle_notification),
            ("SB", self._sb_sock, self._handle_switchboard),
        ]

        if self._tls_cert and self._tls_key:
            self._ssl_ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            self._ssl_ctx.load_cert_chain(self._tls_cert, self._tls_key)
            self._pp_sock = self._bind_listener(self._req_passport_port or 0, self._port_tries,
                                                exclude=(self.dispatch_port,))
            self.passport_port = int(self._pp_sock.getsockname()[1])
            planes.append(("PP", self._pp_sock, self._handle_passport_https))

        self._logger.log(
            "SYS",
            "*",
            f"MSNP8 bridge listening DS={self._listen_host}:{self.dispatch_port} "
            f"NS={self._listen_host}:{self.ns_port} SB={self._listen_host}:{self.sb_port}"
            + (f" PP={self._listen_host}:{self.passport_port}" if self.passport_port else ""),
        )

        for label, listener, handler in planes:
            t = threading.Thread(
                target=self._accept_loop,
                args=(label, listener, handler),
                name=f"msn-accept-{label}",
                daemon=True,
            )
            t.start()
            self._accept_threads.append(t)

    def stop(self) -> None:
        """Stop all listeners and wait briefly for accept threads to exit."""
        self._stop_event.set()
        for sock in (self._ds_sock, self._ns_sock, self._sb_sock, self._pp_sock):
            if sock is not None:
                try:
                    sock.close()
                except OSError:
                    pass
        for t in self._accept_threads:
            t.join(timeout=2.0)
        self._accept_threads.clear()

    def _accept_loop(
        self,
        plane: str,
        listener: socket.socket,
        handler,
    ) -> None:
        while not self._stop_event.is_set():
            try:
                client, _ = listener.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            if not self._sem.acquire(blocking=False):
                self._logger.log(plane, "!", "max_connections reached; closing client")
                client.close()
                continue
            worker = threading.Thread(
                target=self._run_worker,
                args=(plane, client, handler),
                daemon=True,
            )
            worker.start()

    def _run_worker(self, plane: str, client: socket.socket, handler) -> None:
        try:
            client.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        except OSError:
            pass
        try:
            handler(client)
        except (OSError, ValueError) as exc:
            self._logger.log(plane, "!", f"session error: {exc}")
        finally:
            try:
                client.close()
            except OSError:
                pass
            self._sem.release()

    def _send_line(self, sock: socket.socket, plane: str, line: str) -> None:
        self._logger.log(plane, ">>", line)
        sock.sendall(f"{line}\r\n".encode("utf-8"))

    def _send_raw(self, sock: socket.socket, plane: str, data: bytes, summary: str) -> None:
        self._logger.log(plane, ">>", summary)
        sock.sendall(data)

    def _account_friendly(self, email: str) -> str:
        local = email.split("@", 1)[0] if "@" in email else email
        return local or "player"

    def _allocate_sb_ticket(self, account: str) -> _PendingSbSession:
        now = time.monotonic()
        with self._lock:
            expired = [
                k for k, v in self._pending_sb.items() if now - v.created_at > _SB_TICKET_TTL_SECONDS
            ]
            for k in expired:
                del self._pending_sb[k]
            self._next_sid += 1
            sid = self._next_sid
            cookie = secrets.token_hex(12)
            ticket = _PendingSbSession(
                session_id=sid,
                cookie=cookie,
                expected_account=account,
                created_at=now,
            )
            self._pending_sb[cookie] = ticket
            return ticket

    def _consume_sb_ticket(self, cookie: str) -> Optional[_PendingSbSession]:
        now = time.monotonic()
        with self._lock:
            ticket = self._pending_sb.get(cookie)
            if ticket is None:
                return None
            if now - ticket.created_at > _SB_TICKET_TTL_SECONDS:
                del self._pending_sb[cookie]
                return None
            del self._pending_sb[cookie]
            return ticket

    def _handle_cvr(self, sock: socket.socket, plane: str, trid: str) -> None:
        self._send_line(
            sock,
            plane,
            f"CVR {trid} 6.2.0205 6.2.0205 6.2.0205 http://127.0.0.1/ http://127.0.0.1/",
        )

    def _handle_passport_https(self, sock: socket.socket) -> None:
        if self._ssl_ctx is None:
            return
        sock.settimeout(10.0)
        try:
            tls_sock = self._ssl_ctx.wrap_socket(sock, server_side=True)
        except (OSError, ssl.SSLError) as exc:
            self._logger.log("PP", "!", f"TLS handshake failed: {exc}")
            return

        with tls_sock:
            tls_sock.settimeout(10.0)
            req = bytearray()
            while b"\r\n\r\n" not in req and len(req) < _MAX_HTTP_HEADER_BYTES:
                chunk = tls_sock.recv(4096)
                if not chunk:
                    return
                req.extend(chunk)
            first_line = req.split(b"\r\n", 1)[0].decode("utf-8", errors="replace")
            parts = first_line.split(" ")
            method = parts[0] if len(parts) >= 1 else "GET"
            path = parts[1] if len(parts) >= 2 else "/"
            # Log ONLY method and path — never log Authorization headers (contain user pwd)
            self._logger.log("PP", "<<", f"{method} {path}")

            if "pprdr" in path.lower():
                passport_urls = (
                    "DARealm=Passport.Net,"
                    "DALogin=nexus.passport.com/login2.srf,"
                    "DAReg=https://nexus.passport.com/reg,"
                    "Properties=https://nexus.passport.com/prop"
                )
                resp = (
                    "HTTP/1.1 200 OK\r\n"
                    f"PassportURLs: {passport_urls}\r\n"
                    "Content-Length: 0\r\n"
                    "Connection: close\r\n"
                    "\r\n"
                )
                self._logger.log("PP", ">>", "200 OK (PassportURLs DALogin)")
            else:
                auth_info = (
                    "Passport1.4 da-status=success,"
                    "tname=MSPAuth,tname=MSPProf,tname=MSPSec,"
                    "from-PP='t=L2LocalBridgeToken&p=L2LocalBridgeProf',"
                    "ru=http://messenger.msn.com"
                )
                resp = (
                    "HTTP/1.1 200 OK\r\n"
                    f"Authentication-Info: {auth_info}\r\n"
                    "Content-Length: 0\r\n"
                    "Connection: close\r\n"
                    "\r\n"
                )
                self._logger.log("PP", ">>", "200 OK (Authentication-Info from-PP)")
            tls_sock.sendall(resp.encode("ascii"))

    def _handle_dispatch(self, sock: socket.socket) -> None:
        sock.settimeout(30.0)
        reader = BufferedLineReader(sock)
        while not self._stop_event.is_set():
            try:
                raw = reader.read_line()
            except socket.timeout:
                continue
            if raw is None:
                return
            cmd, args = parse_msnp_command(raw)
            if not cmd:
                continue
            self._logger.log("DS", "<<", raw.decode("utf-8", errors="replace"))
            trid = args[0] if args else "0"

            if cmd == "VER":
                self._send_line(sock, "DS", f"VER {trid} MSNP8 CVR0")
            elif cmd == "CVR":
                self._handle_cvr(sock, "DS", trid)
            elif cmd == "USR":
                # Keep socket open after XFR until client closes/OUT to avoid Winsock RST
                self._send_line(
                    sock,
                    "DS",
                    f"XFR {trid} NS {self._listen_host}:{self.ns_port} 0 "
                    f"{self._listen_host}:{self.dispatch_port}",
                )
            elif cmd == "OUT":
                return

    def _handle_notification(self, sock: socket.socket) -> None:
        sock.settimeout(self._poll_interval)
        reader = BufferedLineReader(sock)
        account = "hero@l2.local"
        friendly = "hero"
        presence_ready = False
        surface = _SurfaceState()

        while not self._stop_event.is_set():
            try:
                raw = reader.read_line()
            except socket.timeout:
                if presence_ready:
                    self._tick_surfaces(sock, surface)
                continue
            if raw is None:
                return
            cmd, args = parse_msnp_command(raw)
            if not cmd:
                continue
            line_text = raw.decode("utf-8", errors="replace")
            if cmd == "USR" and len(args) >= 3 and args[2].upper() == "S":
                self._logger.log("NS", "<<", f"USR {args[0]} TWN S <REDACTED>")
            else:
                self._logger.log("NS", "<<", line_text)
            trid = args[0] if args else "0"

            if cmd == "VER":
                self._send_line(sock, "NS", f"VER {trid} MSNP8 CVR0")
            elif cmd == "CVR":
                self._handle_cvr(sock, "NS", trid)
            elif cmd == "USR":
                stage = args[2].upper() if len(args) >= 3 else ""
                if stage == "I":
                    if len(args) >= 4:
                        account = args[3]
                        friendly = self._account_friendly(account)
                    if self._require_twn:
                        self._send_line(sock, "NS", f"USR {trid} TWN S {_PASSPORT_CHALLENGE}")
                    else:
                        self._send_line(
                            sock,
                            "NS",
                            f"USR {trid} OK {account} {encode_friendly(friendly)} 1 0",
                        )
                        profile_frame = format_profile_msg(account, email_enabled_from_env())
                        self._send_raw(sock, "NS", profile_frame, "MSG Hotmail Hotmail (profile)")
                else:
                    self._send_line(
                        sock,
                        "NS",
                        f"USR {trid} OK {account} {encode_friendly(friendly)} 1 0",
                    )
                    profile_frame = format_profile_msg(account, email_enabled_from_env())
                    self._send_raw(sock, "NS", profile_frame, "MSG Hotmail Hotmail (profile)")
            elif cmd == "SYN":
                num_contacts = len(self._plugins)
                num_groups = len(self._groups)
                self._send_line(sock, "NS", f"SYN {trid} 1 {num_contacts} {num_groups}")
                self._send_line(sock, "NS", "GTC A")
                self._send_line(sock, "NS", "BLP AL")
                for grp in self._groups:
                    self._send_line(
                        sock,
                        "NS",
                        f"LSG {grp.group_id} {encode_friendly(grp.name)} {grp.guid}",
                    )
                for plugin in self._plugins.values():
                    c = plugin.contact
                    self._send_line(
                        sock,
                        "NS",
                        f"LST {c.email} {encode_friendly(c.friendly_name)} {c.lists_mask} {c.group_id}",
                    )
            elif cmd == "CHG":
                status = args[1] if len(args) >= 2 else "NLN"
                caps = args[2] if len(args) >= 3 else "0"
                self._send_line(sock, "NS", f"CHG {trid} {status} {caps}")
                if not presence_ready:
                    presence_ready = True
                    for plugin in self._plugins.values():
                        c = plugin.contact
                        if c.status != "FLN":
                            self._send_line(
                                sock,
                                "NS",
                                f"ILN {trid} {c.status} {c.email} {encode_friendly(c.friendly_name)} 0",
                            )
            elif cmd == "XFR" and len(args) >= 2 and args[1].upper() == "SB":
                ticket = self._allocate_sb_ticket(account=account)
                self._send_line(
                    sock,
                    "NS",
                    f"XFR {trid} SB {self._listen_host}:{self.sb_port} CKI {ticket.cookie}",
                )
            elif cmd == "PNG":
                self._send_line(sock, "NS", "QNG 60")
            elif cmd == "QRY":
                q_len = int(args[2]) if len(args) >= 3 and args[2].isdigit() else 0
                if q_len > 0:
                    payload = reader.read_exact(min(q_len, _MAX_MSG_PAYLOAD_BYTES))
                    if payload is None:
                        return
                self._send_line(sock, "NS", f"QRY {trid}")
            elif cmd == "REA":
                if len(args) >= 3:
                    self._send_line(sock, "NS", f"REA {trid} 1 {args[1]} {args[2]}")
            elif cmd == "OUT":
                return

    def request_surface_flush(self) -> None:
        """Ask every NS connection to refresh labels/toasts on its next poll tick."""
        with self._lock:
            self._flush_gen += 1

    def _tick_surfaces(self, ns_sock: socket.socket, state: "_SurfaceState") -> None:
        """Push zero-0xCE output: MsnTree labels and rate-limited AlarmWnd toasts."""
        now = time.monotonic()
        flush_gen = self._flush_gen
        if flush_gen != state.flush_gen or now - state.last_dashboard >= self._dashboard_interval:
            state.flush_gen = flush_gen
            state.last_dashboard = now
            for plugin in list(self._plugins.values()):
                c = plugin.contact
                try:
                    visible = plugin.presence_visible()
                    label = plugin.presence_label()
                    toasts = plugin.poll_toasts()
                except Exception as exc:  # pragma: no cover - defensive isolation
                    self._logger.log("NS", "!", f"plugin surface error ({c.email}): {exc}")
                    continue
                if not visible:
                    if c.email not in state.hidden:
                        state.hidden.add(c.email)
                        state.labels.pop(c.email, None)
                        # an offline contact keeps its last name in the client: put the neutral one back first
                        # (a silent rename while still online), then take it offline
                        self._send_line(
                            ns_sock, "NS", f"NLN {c.status} {c.email} {encode_friendly(c.friendly_name)} 0"
                        )
                        self._send_line(ns_sock, "NS", f"FLN {c.email}")
                    continue
                state.hidden.discard(c.email)
                if label:
                    clean = sanitize_surface_text(label, DASHBOARD_MAX_CHARS)
                    if clean and clean != state.labels.get(c.email):
                        state.labels[c.email] = clean
                        self._send_line(
                            ns_sock, "NS", f"NLN {c.status} {c.email} {encode_friendly(clean)} 0"
                        )
                for toast in toasts:
                    if len(state.toasts) == state.toasts.maxlen:
                        self._logger.log("NS", "!", "toast queue full: dropping oldest")
                    state.toasts.append((c.email, toast))
        if state.toasts and now - state.last_toast >= self._toast_min_interval:
            state.last_toast = now
            email, text = state.toasts.popleft()
            self._send_toast(ns_sock, state, email, text)

    def _send_toast(self, ns_sock: socket.socket, state: "_SurfaceState", email: str, text: str) -> None:
        plugin = self._plugins.get(email.lower())
        if self._toast_mode != "online" or plugin is None or plugin.contact.status == "FLN":
            self._send_raw(ns_sock, "NS", format_email_toast(text), "MSG Hotmail (toast)")
            return
        clean = sanitize_surface_text(text, TOAST_MAX_CHARS)
        self._send_line(ns_sock, "NS", f"FLN {email}")
        self._send_line(ns_sock, "NS", f"NLN {plugin.contact.status} {email} {encode_friendly(clean)} 0")
        state.labels.pop(email, None)  # the next dashboard tick puts the live label back, silently

    def _handle_switchboard(self, sock: socket.socket) -> None:
        """Privacy-closed Switchboard plane.

        nwindow.dll mirrors EVERY ChatWnd message (sent and received) to the
        GameServer (:7777) via Opcode 0xCE ``RequestSendMsnChatLog``. Therefore
        no contact ever joins a chat session (``CAL`` -> ``217``), invitations
        are never answered (``ANS`` -> ``911``) and any text that still arrives
        is drained and discarded: never dispatched to plugins, never logged,
        never answered.
        """
        sock.settimeout(60.0)
        reader = BufferedLineReader(sock)
        authenticated = False

        while not self._stop_event.is_set():
            try:
                raw = reader.read_line()
            except socket.timeout:
                continue
            if raw is None:
                return
            cmd, args = parse_msnp_command(raw)
            if not cmd:
                continue
            self._logger.log("SB", "<<", raw.decode("utf-8", errors="replace"))
            trid = args[0] if args else "0"

            if cmd == "USR":
                if len(args) < 3 or self._consume_sb_ticket(args[2]) is None:
                    self._send_line(sock, "SB", f"911 {trid}")
                    return
                authenticated = True
                user_email = args[1]
                self._send_line(
                    sock,
                    "SB",
                    f"USR {trid} OK {user_email} {encode_friendly(self._account_friendly(user_email))}",
                )
            elif cmd == "ANS":
                self._send_line(sock, "SB", f"911 {trid}")
                return
            elif cmd == "CAL":
                if not authenticated:
                    self._send_line(sock, "SB", f"911 {trid}")
                    return
                self._send_line(sock, "SB", f"217 {trid}")
            elif cmd == "MSG":
                if not authenticated or len(args) < 3 or not args[2].isdigit():
                    self._send_line(sock, "SB", f"911 {trid}")
                    return
                msg_len = int(args[2])
                if msg_len > _MAX_MSG_PAYLOAD_BYTES:
                    self._send_line(sock, "SB", f"500 {trid}")
                    return
                if reader.read_exact(msg_len) is None:
                    return
                if args[1].upper() in ("A", "D"):
                    self._send_line(sock, "SB", f"ACK {trid}")
            elif cmd == "OUT":
                return


class CountdownSource(Protocol):
    """What the countdown contacts need from l2items.watch.DropWatcher."""

    def lines(self) -> list[str]: ...


class LootSlotPlugin(MsnContactPlugin):
    """Contact "Botin N": line N of the countdown ("8 Mineral") as its name; offline when there is no line N.

    The client draws no AlarmWnd toast in the user's setup (live, 2026-12-25), but contact names are seen,
    so what a recipe goal still lacks is shown as one contact per missing material, counting down.
    """

    def __init__(self, source: CountdownSource, index: int, total: int) -> None:
        self._source, self._index, self._total = source, index, total
        self._contact = MsnContact(email=f"botin{index + 1}@l2.local", friendly_name=f"Botin {index + 1}",
                                   group_id=0, status="NLN", lists_mask=11)

    @property
    def contact(self) -> MsnContact:
        return self._contact

    def handle_message(self, sender: str, text: str) -> Optional[str]:
        return None

    def presence_label(self) -> Optional[str]:
        lines = self._source.lines()
        if self._index >= len(lines):
            return None
        if self._index == self._total - 1 and len(lines) > self._total:
            return f"+{len(lines) - self._index} mas"
        return lines[self._index]

    def presence_visible(self) -> bool:
        return self._index < len(self._source.lines())


def loot_slots(source: CountdownSource, count: int) -> list[MsnContactPlugin]:
    return [LootSlotPlugin(source, i, count) for i in range(count)]


def loot_slot_count_from_env(default: int = 8) -> int:
    """L2_MSN_LOOT_SLOTS: how many countdown contacts (0-20, default 8)."""
    raw = os.environ.get("L2_MSN_LOOT_SLOTS", "")
    return int(raw) if raw.isdigit() and int(raw) <= 20 else default


class DropSource(Protocol):
    """What LootAlertPlugin needs from l2items.watch.DropWatcher (kept as a protocol: no import at load time)."""

    def label(self) -> str: ...

    def poll(self) -> list[Any]: ...  # items with .toast() -> str

    def lines(self) -> list[str]: ...


class LootAlertPlugin(MsnContactPlugin):
    """Contact "Botin": an AlarmWnd toast when a watched item comes into the inventory (l2items, T7).

    Reads only the local l2items database (own inventory gains); the watch list is edited with
    `l2_ctl.sh items watch`. Zero-0xCE surfaces only, like every contact.
    """

    def __init__(self, watcher: DropSource) -> None:
        self._watcher = watcher
        self.countdown: CountdownSource = watcher
        self._contact = MsnContact(email="botin@l2.local", friendly_name="Botin", group_id=0, status="NLN",
                                   lists_mask=11)

    @property
    def contact(self) -> MsnContact:
        return self._contact

    def handle_message(self, sender: str, text: str) -> Optional[str]:
        return None

    def presence_label(self) -> Optional[str]:
        return self._watcher.label()

    def poll_toasts(self) -> list[str]:
        return [d.toast() for d in self._watcher.poll()]


def loot_alert_from_project(project_root: str) -> LootAlertPlugin:
    """LootAlertPlugin over data/l2items.db and data/l2items/watch.json (catalog loaded once, for names)."""
    from l2items import catalog, watch  # noqa: PLC0415  (scripts/ is on sys.path; only needed for this contact)

    base = os.path.join(project_root, "data", "l2items")
    cache: list[Any] = []

    def load_catalog() -> Any:
        if not cache:
            try:
                cache.append(catalog.load(os.path.join(base, "catalog.json"), os.path.join(base, "overrides.json")))
            except (catalog.CatalogError, catalog.CatalogMissing):
                return None  # names fall back to #id; retried on the next poll
        return cache[0]

    return LootAlertPlugin(watch.DropWatcher(os.path.join(project_root, "data", "l2items.db"),
                                             os.path.join(base, "watch.json"), catalog=load_catalog))


class ProbePlugin(MsnContactPlugin):
    """Diagnostic contact for scripts/l2_leak_probe.py (opt-in: L2_MSN_PROBE=1).

    Each ``bump()`` (driven by SIGUSR1) changes its MsnTree label and queues
    one AlarmWnd toast, so the probe can correlate surface events with
    :7777 kernel TCP counters.
    """

    def __init__(self) -> None:
        self._contact = MsnContact(email="probe@l2.local", friendly_name="Probe privacidad")
        self._count = 0
        self._pending = 0
        self._lock = threading.Lock()

    @property
    def contact(self) -> MsnContact:
        return self._contact

    def bump(self) -> None:
        with self._lock:
            self._count += 1
            self._pending += 1

    def presence_label(self) -> Optional[str]:
        with self._lock:
            return f"Probe {self._count}"

    def poll_toasts(self) -> list[str]:
        with self._lock:
            if not self._pending:
                return []
            self._pending = 0
            return [f"Probe {self._count}"]

    def handle_message(self, sender: str, text: str) -> Optional[str]:
        return None


def _positive_number(raw: str, default: float) -> float:
    try:
        value = float(raw)
    except ValueError:
        return default
    return value if value > 0 else default


def system_linux_from_env(
    telemetry: TelemetryProvider,
    project_root: str,
    environ: Optional[Mapping[str, str]] = None,
) -> SystemLinuxPlugin:
    """Build SystemLinuxPlugin with alert thresholds from env > .env > defaults."""
    dotenv = load_dotenv_file(os.path.join(project_root, ".env"))
    gpu = resolve_env_value("L2_MSN_GPU_HOT_C", dotenv, environ, str(DEFAULT_GPU_HOT_C))
    rtt = resolve_env_value("L2_MSN_RTT_LAG_MS", dotenv, environ, str(DEFAULT_RTT_LAG_MS))
    return SystemLinuxPlugin(
        telemetry=telemetry,
        gpu_hot_c=int(_positive_number(gpu, DEFAULT_GPU_HOT_C)),
        rtt_lag_ms=_positive_number(rtt, DEFAULT_RTT_LAG_MS),
    )


def build_default_plugins(project_root: str, probe: bool = False) -> list[MsnContactPlugin]:
    """Instantiate the default MSNP8 plugin list (Sistema Linux + IA / L2 Wiki + Botin [+ Probe])."""
    loot = loot_alert_from_project(project_root)
    plugins: list[MsnContactPlugin] = [
        system_linux_from_env(HostTelemetryProvider(project_root), project_root),
        AiWikiPlugin(client=GeminiAiClient.from_env(project_root)),
        loot,
        *loot_slots(loot.countdown, loot_slot_count_from_env()),
    ]
    if probe:
        plugins.append(ProbePlugin())
    return plugins


def main(argv: Optional[list[str]] = None) -> int:
    """CLI entrypoint."""
    parser = argparse.ArgumentParser(description="Local MSNP8 Bridge for Lineage 2 Interlude")
    parser.add_argument("--listen-host", default="127.0.0.1")
    parser.add_argument("--listen-port", type=int, default=18630)
    parser.add_argument(
        "--project-root",
        default=os.path.abspath(os.path.join(os.path.dirname(__file__), "..")),
    )
    parser.add_argument("--log-file", default=None)
    parser.add_argument("--prepare-ca-dir", default=None)
    parser.add_argument("--passport-port", type=int, default=None)
    parser.add_argument("--tls-cert", default=None)
    parser.add_argument("--tls-key", default=None)
    parser.add_argument("--require-twn", action="store_true")
    parser.add_argument("--port-tries", type=int, default=1,
                        help="ports tried from --listen-port / --passport-port on when one is in use")
    parser.add_argument("--port-file", default=None,
                        help="write 'DISPATCH PASSPORT' here once listening (PASSPORT 0 without TLS)")
    args = parser.parse_args(argv)

    if args.prepare_ca_dir:
        cert_path, key_path, reg_path, sha1_hex = ensure_passport_ca_and_reg(args.prepare_ca_dir)
        print(f"{cert_path}\n{key_path}\n{reg_path}\n{sha1_hex}")
        return 0

    if not (1 <= args.listen_port <= 65535):
        print(f"[l2_msn_bridge] ERROR: Invalid listen-port {args.listen_port}", file=sys.stderr)
        return 2
    if args.passport_port is not None and not (1 <= args.passport_port <= 65535):
        print(f"[l2_msn_bridge] ERROR: Invalid passport-port {args.passport_port}", file=sys.stderr)
        return 2

    probe_enabled = os.environ.get("L2_MSN_PROBE", "0") == "1"
    plugins = build_default_plugins(args.project_root, probe=probe_enabled)
    server = MsnBridgeServer(
        listen_host=args.listen_host,
        dispatch_port=args.listen_port,
        passport_port=args.passport_port,
        tls_cert=args.tls_cert,
        tls_key=args.tls_key,
        require_twn=True if args.require_twn else None,
        plugins=plugins,
        log_file=args.log_file,
        port_tries=args.port_tries,
        toast_mode=toast_mode_from_env(),
    )
    stop_event = threading.Event()

    def _on_signal(_signum: int, _frame: Optional[FrameType]) -> None:
        stop_event.set()

    signal.signal(signal.SIGINT, _on_signal)
    signal.signal(signal.SIGTERM, _on_signal)
    if probe_enabled:
        probe = next(p for p in plugins if isinstance(p, ProbePlugin))

        def _on_probe(_signum: int, _frame: Optional[FrameType]) -> None:
            probe.bump()
            server.request_surface_flush()

        signal.signal(signal.SIGUSR1, _on_probe)

    try:
        server.start()
    except OSError as exc:
        print(f"[l2_msn_bridge] ERROR: cannot listen from {args.listen_host}:{args.listen_port}: {exc}",
              file=sys.stderr)
        return 1
    if args.port_file:
        write_port_file(args.port_file, server.dispatch_port, server.passport_port)
    pp_info = f" PP={server.passport_port}" if server.passport_port else ""
    print(
        f"[l2_msn_bridge] Listening DS={args.listen_host}:{server.dispatch_port} "
        f"NS={server.ns_port} SB={server.sb_port}{pp_info}",
        flush=True,
    )
    try:
        while not stop_event.is_set():
            stop_event.wait(0.5)
    finally:
        server.stop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
