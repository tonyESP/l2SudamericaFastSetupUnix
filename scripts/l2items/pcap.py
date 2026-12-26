"""Streaming reader of classic pcap (dumpcap -P / tcpdump -w): the IPv4 TCP segments that carry data.

Works on a file or a pipe: records are read one at a time, so a capture still being written is read as it grows.
"""
import struct
from dataclasses import dataclass
from typing import IO, Iterator

Endpoint = tuple[str, int]

_LE_MAGICS = (b"\xd4\xc3\xb2\xa1", b"\x4d\x3c\xb2\xa1")
_BE_MAGICS = (b"\xa1\xb2\xc3\xd4", b"\xa1\xb2\x3c\x4d")
_NANO_MAGICS = (b"\x4d\x3c\xb2\xa1", b"\xa1\xb2\x3c\x4d")


@dataclass(frozen=True)
class Segment:
    src: Endpoint
    dst: Endpoint
    seq: int
    payload: bytes
    ts: float


def _ip_offset(linktype: int, data: bytes) -> int | None:
    if linktype == 1:  # Ethernet
        return 14 if data[12:14] == b"\x08\x00" else None
    if linktype == 113:  # Linux cooked v1
        return 16 if data[14:16] == b"\x08\x00" else None
    if linktype == 276:  # Linux cooked v2 (dumpcap/tcpdump -i any)
        return 20 if data[0:2] == b"\x08\x00" else None
    if linktype in (101, 228):  # raw IPv4
        return 0
    return None


def _read_exact(f: IO[bytes], n: int) -> bytes:
    """n bytes, or fewer only at the end of the stream (a pipe may hand them over in pieces)."""
    buf = b""
    while len(buf) < n:
        chunk = f.read(n - len(buf))
        if not chunk:
            break
        buf += chunk
    return buf


def tcp_segment(linktype: int, data: bytes, ts: float) -> Segment | None:
    """The TCP segment of one captured frame, or None if it is not IPv4 TCP with data."""
    off = _ip_offset(linktype, data)
    if off is None or len(data) < off + 20 or data[off] >> 4 != 4 or data[off + 9] != 6:
        return None
    ihl = (data[off] & 0x0F) * 4
    total = struct.unpack("!H", data[off + 2:off + 4])[0]
    t = off + ihl
    end = min(off + total, len(data))
    if ihl < 20 or end < t + 20:
        return None
    doff = (data[t + 12] >> 4) * 4
    if doff < 20 or t + doff > end:
        return None
    payload = data[t + doff:end]
    if not payload:
        return None
    sport, dport, seq = struct.unpack("!HHI", data[t:t + 8])
    src_ip = ".".join(map(str, data[off + 12:off + 16]))
    dst_ip = ".".join(map(str, data[off + 16:off + 20]))
    return Segment((src_ip, sport), (dst_ip, dport), seq, payload, ts)


def read_segments(f: IO[bytes]) -> Iterator[Segment]:
    """Every IPv4 TCP segment with data, in capture order. Raises ValueError if the stream is not classic pcap."""
    head = _read_exact(f, 24)
    if not head:
        return  # nothing captured (the capture tool failed before writing its header)
    magic = head[:4]
    if magic in _LE_MAGICS:
        endian = "<"
    elif magic in _BE_MAGICS:
        endian = ">"
    else:
        raise ValueError("no es un pcap clásico (dumpcap necesita -P; tcpdump -w ya lo es)")
    if len(head) < 24:
        return
    frac = 1e-9 if magic in _NANO_MAGICS else 1e-6
    linktype = struct.unpack(endian + "I", head[20:24])[0] & 0x0FFFFFFF
    while True:
        rec = _read_exact(f, 16)
        if len(rec) < 16:
            return
        sec, sub, caplen, _ = struct.unpack(endian + "IIII", rec)
        data = _read_exact(f, caplen)
        if len(data) < caplen:
            return  # last record cut short: capture still being written or killed
        seg = tcp_segment(linktype, data, sec + sub * frac)
        if seg is not None:
            yield seg
