#!/usr/bin/env python3
"""scripts/l2items/pcap.py and tcpflow.py: streaming pcap reading and one-direction TCP reassembly."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # tests/: l2items_fixtures, launcher_tree
import io  # noqa: E402
import struct  # noqa: E402
import tempfile  # noqa: E402
import unittest  # noqa: E402

from l2items_fixtures import CLIENT, SERVER, write_pcap  # noqa: E402
from l2items import pcap, tcpflow  # noqa: E402


class TestPcap(unittest.TestCase):
    def read(self, linktype, segs, cut=0):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "x.pcap")
            write_pcap(path, linktype, segs)
            with open(path, "rb") as f:
                data = f.read()
        return list(pcap.read_segments(io.BytesIO(data[:len(data) - cut] if cut else data)))

    def test_segments_from_ethernet_and_cooked_v2(self):
        segs = [(CLIENT, SERVER, 10, b"hola"), (SERVER, CLIENT, 99, b"adios")]
        for linktype in (1, 276):
            out = self.read(linktype, segs)
            self.assertEqual([(s.src, s.dst, s.seq, s.payload) for s in out], segs)
            self.assertEqual(out[1].ts, 1.0)

    def test_truncated_last_record_ends_the_stream(self):
        out = self.read(1, [(SERVER, CLIENT, 1, b"a" * 30), (SERVER, CLIENT, 31, b"b" * 30)], cut=5)
        self.assertEqual([s.payload for s in out], [b"a" * 30])

    def test_pcapng_is_refused(self):
        with self.assertRaises(ValueError):
            list(pcap.read_segments(io.BytesIO(b"\x0a\x0d\x0d\x0a" + b"\x00" * 40)))

    def test_reads_a_pipe_in_small_pieces(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "x.pcap")
            write_pcap(path, 276, [(SERVER, CLIENT, 1, b"x" * 100)])
            with open(path, "rb") as f:
                data = f.read()
        r, w = os.pipe()
        with os.fdopen(r, "rb") as reader:
            with os.fdopen(w, "wb", buffering=0) as writer:
                for k in range(0, len(data), 3):
                    writer.write(data[k:k + 3])
            self.assertEqual([s.payload for s in pcap.read_segments(reader)], [b"x" * 100])


class TestReassembler(unittest.TestCase):
    def test_in_order_and_split(self):
        r = tcpflow.Reassembler()
        self.assertEqual(r.push(1000, b"abc") + r.push(1003, b"def"), b"abcdef")
        self.assertFalse(r.gap)

    def test_retransmits_and_overlaps_are_dropped(self):
        r = tcpflow.Reassembler()
        out = r.push(1, b"abcd") + r.push(1, b"abcd") + r.push(3, b"cdef") + r.push(5, b"ef")
        self.assertEqual(out, b"abcdef")

    def test_out_of_order_is_held_until_the_hole_fills(self):
        r = tcpflow.Reassembler()
        self.assertEqual(r.push(1, b"ab"), b"ab")
        self.assertEqual(r.push(5, b"ef"), b"")
        self.assertEqual(r.push(3, b"cd"), b"cdef")
        self.assertFalse(r.gap)

    def test_a_hole_that_never_fills_is_a_gap(self):
        r = tcpflow.Reassembler(max_pending=4)
        r.push(1, b"ab")
        for k in range(5):
            self.assertEqual(r.push(10 + 2 * k, b"zz"), b"")
        self.assertTrue(r.gap)
        self.assertEqual(r.push(3, b"cd"), b"")  # a lost flow stays lost: the cipher state is gone

    def test_sequence_numbers_wrap(self):
        r = tcpflow.Reassembler()
        start = 2 ** 32 - 2
        self.assertEqual(r.push(start, b"ab") + r.push(0, b"cd"), b"abcd")

    def test_bytes_before_the_first_segment_are_ignored(self):
        r = tcpflow.Reassembler()
        self.assertEqual(r.push(100, b"xy") + r.push(90, b"0123456789"), b"xy")


if __name__ == "__main__":
    unittest.main()
