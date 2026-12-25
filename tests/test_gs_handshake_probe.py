#!/usr/bin/env python3
"""scripts/research/gs_handshake_probe.py: is the game server's opening handshake the standard Interlude one?"""
import io
import os
import struct
import sys
import tempfile
import unittest
from contextlib import redirect_stdout

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "scripts", "research"))
import gs_handshake_probe as probe  # noqa: E402

CLIENT = ("192.168.1.10", 50000)
SERVER = ("172.233.14.135", 7777)
KEY = bytes(range(0xA0, 0xA8))


def l2_packet(body):
    return struct.pack("<H", len(body) + 2) + body


def protocol_version(proto=746):
    return l2_packet(b"\x00" + struct.pack("<i", proto))


def key_packet():
    return l2_packet(b"\x00\x01" + KEY + struct.pack("<ii", 1, 1))


def ipv4_tcp(src, dst, seq, payload):
    tcp = struct.pack("!HHIIBBHHH", src[1], dst[1], seq, 0, 5 << 4, 0x18, 65535, 0, 0)
    total = 20 + len(tcp) + len(payload)
    ip = struct.pack("!BBHHHBBH4s4s", 0x45, 0, total, 0, 0, 64, 6, 0,
                     bytes(map(int, src[0].split("."))), bytes(map(int, dst[0].split("."))))
    return ip + tcp + payload


def frame(linktype, ip_packet):
    if linktype == 1:  # Ethernet
        return b"\x00" * 12 + b"\x08\x00" + ip_packet
    if linktype == 276:  # Linux cooked v2 (tcpdump -i any)
        return struct.pack("!HHIHBB8s", 0x0800, 0, 2, 1, 0, 6, b"\x00" * 8) + ip_packet
    raise ValueError(linktype)


def write_pcap(path, linktype, segments):
    with open(path, "wb") as f:
        f.write(struct.pack("<IHHiIII", 0xA1B2C3D4, 2, 4, 0, 0, 65535, linktype))
        for i, (src, dst, seq, payload) in enumerate(segments):
            data = frame(linktype, ipv4_tcp(src, dst, seq, payload))
            f.write(struct.pack("<IIII", i, 0, len(data), len(data)) + data)


class TestProbe(unittest.TestCase):
    def run_probe(self, linktype, segments):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "gs.pcap")
            write_pcap(path, linktype, segments)
            return probe.analyse(path, 7777)

    def test_standard_handshake(self):
        for linktype in (1, 276):
            res = self.run_probe(linktype, [(CLIENT, SERVER, 1, protocol_version()),
                                            (SERVER, CLIENT, 1, key_packet())])
            self.assertEqual(res.verdict, probe.STANDARD, (linktype, res))
            self.assertEqual(res.protocol, 746)

    def test_segments_are_reassembled_in_order_and_retransmits_ignored(self):
        pv = protocol_version()
        res = self.run_probe(1, [(CLIENT, SERVER, 4, pv[3:]), (CLIENT, SERVER, 1, pv[:3]),
                                 (CLIENT, SERVER, 1, pv[:3]), (SERVER, CLIENT, 1, key_packet())])
        self.assertEqual(res.verdict, probe.STANDARD, res)

    def test_extra_encryption_is_not_standard(self):
        noise = bytes((i * 37 + 11) % 256 for i in range(64))
        res = self.run_probe(1, [(CLIENT, SERVER, 1, noise), (SERVER, CLIENT, 1, noise[::-1])])
        self.assertEqual(res.verdict, probe.NOT_STANDARD, res)

    def test_no_game_traffic(self):
        res = self.run_probe(1, [(CLIENT, ("45.235.99.29", 2106), 1, protocol_version())])
        self.assertEqual(res.verdict, probe.NO_TRAFFIC, res)

    def test_a_truncated_last_record_is_the_end_of_the_capture(self):
        # analysed while tcpdump still writes, or tcpdump killed: the last record is cut short
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "gs.pcap")
            write_pcap(path, 1, [(CLIENT, SERVER, 1, protocol_version()), (SERVER, CLIENT, 1, key_packet()),
                                 (SERVER, CLIENT, 27, b"\x05" * 30)])
            with open(path, "r+b") as f:
                f.truncate(os.path.getsize(path) - 50)  # inside the last frame's TCP header
            res = probe.analyse(path, 7777)
            self.assertEqual(res.verdict, probe.STANDARD, res)
            with redirect_stdout(io.StringIO()):
                self.assertEqual(probe.main(["probe", path]), 0)

    def test_sequence_numbers_that_wrap_around_2_32(self):
        pv, kp = protocol_version(), key_packet()
        top = 2 ** 32 - 4  # the server's stream crosses the wrap inside its first packet
        res = self.run_probe(1, [(CLIENT, SERVER, 2 ** 32 - 2, pv[:2]), (CLIENT, SERVER, 0, pv[2:]),
                                 (SERVER, CLIENT, 6, kp[10:]), (SERVER, CLIENT, top, kp[:10])])
        self.assertEqual(res.verdict, probe.STANDARD, res)

    def test_reassemble_reports_a_gap(self):
        stream, gap = probe.reassemble([(10, b"abc"), (13, b"def"), (20, b"ghi")])
        self.assertEqual((stream, gap), (b"abcdef", True))
        self.assertEqual(probe.reassemble([(13, b"def"), (10, b"abc"), (10, b"ab")]), (b"abcdef", False))

    def test_the_report_never_shows_the_key(self):
        res = self.run_probe(1, [(CLIENT, SERVER, 1, protocol_version()), (SERVER, CLIENT, 1, key_packet())])
        report = probe.report(res)
        self.assertNotIn(KEY.hex(), report.replace(" ", "").lower())
        self.assertIn("estándar", report)


if __name__ == "__main__":
    unittest.main()
