#!/usr/bin/env python3
"""Diagnostic: is the game server handshake the standard Interlude one? (AGENTS.md 4.1, third exception)

Reads a pcap of the opening of a game-server session and says whether its handshake is the standard Interlude
one: the client's first packet is a plaintext ProtocolVersion (opcode 0x00 + int32 protocol) and the server's is a
plaintext KeyPacket (opcode 0x00 + flag + 8-byte key). If CliExt.dll adds its own encryption both look like noise
and the research stops there. Only the first packet of each direction is parsed; nothing is decrypted and the key
is never printed.

  gs_handshake_probe.py capture.pcap [--port 7777]
"""
import argparse
import os
import struct
import sys
from dataclasses import dataclass
from typing import Dict, Iterator, List, Optional, Tuple

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))  # scripts/: the l2items package
from l2items.pcap import read_segments  # noqa: E402

STANDARD = "estándar"
NOT_STANDARD = "no estándar"
NO_TRAFFIC = "sin tráfico"
PROTOCOL_RANGE = range(600, 1000)  # Interlude is 746; anything far off means the bytes are not plaintext

Endpoint = Tuple[str, int]


@dataclass
class Result:
    verdict: str
    protocol: Optional[int] = None
    client_len: Optional[int] = None
    server_len: Optional[int] = None
    detail: str = ""


def _segments(path: str) -> Iterator[Tuple[Endpoint, Endpoint, int, bytes]]:
    """(src, dst, seq, payload) of every IPv4 TCP segment with data (the reader is shared with l2items)."""
    with open(path, "rb") as f:
        for seg in read_segments(f):
            yield seg.src, seg.dst, seg.seq, seg.payload


def reassemble(parts: List[Tuple[int, bytes]]) -> Tuple[bytes, bool]:
    """The in-order byte stream from its first segment, dropping retransmits, and whether it stopped at a gap.

    Sequence numbers wrap at 2**32: they are made relative to the first captured segment (signed, so a segment
    captured out of order before it still sorts first)."""
    base = parts[0][0]
    rel = [(((seq - base + 2 ** 31) & 0xFFFFFFFF) - 2 ** 31, payload) for seq, payload in parts]
    rel.sort(key=lambda p: p[0])
    out = bytearray()
    cursor = rel[0][0]
    for seq, payload in rel:
        if seq > cursor:
            return bytes(out), True
        if seq + len(payload) > cursor:
            out += payload[cursor - seq:]
            cursor = seq + len(payload)
    return bytes(out), False


def _first_packet(stream: bytes) -> Optional[bytes]:
    if len(stream) < 3:
        return None
    size = struct.unpack("<H", stream[:2])[0]
    return stream[2:size] if 3 <= size <= len(stream) else stream[2:]


def analyse(path: str, port: int = 7777) -> Result:
    flows: Dict[str, List[Tuple[int, bytes]]] = {"c2s": [], "s2c": []}
    client: Optional[Endpoint] = None
    for src, dst, seq, payload in _segments(path):
        if dst[1] == port and client in (None, src):
            client = src  # the first connection only (a relog opens another)
            flows["c2s"].append((seq, payload))
        elif src[1] == port and dst == client:
            flows["s2c"].append((seq, payload))
    if not flows["c2s"] or not flows["s2c"]:
        return Result(NO_TRAFFIC, detail=f"no hay una conexión completa al puerto {port} en la captura")
    c = _first_packet(reassemble(flows["c2s"])[0])
    s = _first_packet(reassemble(flows["s2c"])[0])
    res = Result(NOT_STANDARD, client_len=len(c) + 2 if c else None, server_len=len(s) + 2 if s else None)
    client_ok = c is not None and len(c) >= 5 and c[0] == 0x00
    if client_ok and c is not None:
        res.protocol = struct.unpack("<i", c[1:5])[0]
        client_ok = res.protocol in PROTOCOL_RANGE
    server_ok = s is not None and len(s) >= 10 and s[0] == 0x00 and s[1] in (0, 1)
    if client_ok and server_ok:
        res.verdict = STANDARD
    else:
        res.detail = (f"cliente {'ok' if client_ok else 'no parece ProtocolVersion en claro'}, "
                      f"servidor {'ok' if server_ok else 'no parece KeyPacket en claro'}")
    return res


def report(res: Result) -> str:
    lines = [f"Handshake del GameServer: {res.verdict}"]
    if res.protocol is not None:
        lines.append(f"  protocolo del cliente: {res.protocol}")
    if res.client_len is not None:
        lines.append(f"  primer paquete cliente: {res.client_len} bytes; servidor: {res.server_len} bytes")
    if res.detail:
        lines.append(f"  {res.detail}")
    return "\n".join(lines)


def main(argv: List[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("pcap")
    parser.add_argument("--port", type=int, default=7777)
    args = parser.parse_args(argv[1:])
    try:
        res = analyse(args.pcap, args.port)
    except (OSError, ValueError, struct.error) as exc:
        print(f"[probe] {exc}", file=sys.stderr)
        return 2
    print(report(res))
    return 0 if res.verdict == STANDARD else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
