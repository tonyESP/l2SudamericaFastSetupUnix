#!/usr/bin/env python3
"""scripts/research/gs_inventory_probe.py: standard Interlude game crypt + own ItemList only."""
import os
import struct
import sys
import io
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "scripts", "research"))
import gs_inventory_probe as inv  # noqa: E402
import gs_handshake_probe as hp  # noqa: E402
from test_gs_handshake_probe import CLIENT, SERVER, KEY, l2_packet, protocol_version, write_pcap  # noqa: E402


def encrypt(state, body):
    """The server side of the cipher (L2J GameCrypt.encrypt), to build test streams."""
    out = bytearray(body)
    temp = 0
    for i in range(len(out)):
        temp = out[i] ^ state[i & 15] ^ temp
        out[i] = temp
    inv.advance(state, len(out))
    return bytes(out)


def key_packet28():
    # 28 bytes like the real server: 8 more than the minimal Interlude KeyPacket after the key
    return l2_packet(b"\x00\x01" + KEY + struct.pack("<ii", 1, 1) + b"\x00" * 8)


def item(item_id, count, enchant=0, equipped=0, object_id=1000):
    return struct.pack("<hiiihhhihhii", 0, object_id, item_id, count, 0, 0, equipped, 0, enchant, 0, 0, 0)


def item_list(items):
    return b"\x1b" + struct.pack("<hh", 0, len(items)) + b"".join(items)


def server_stream(bodies):
    state = inv.initial_key(KEY)
    return key_packet28() + b"".join(l2_packet(encrypt(state, b)) for b in bodies)


def wh_item(item_id, count, enchant=0):
    return struct.pack("<hiiihhihhhiii", 0, 7, item_id, count, 0, 0, 0, enchant, 0, 0, 7, 0, 0)


def warehouse(wh_type, items):
    return b"\x42" + struct.pack("<hih", wh_type, 999, len(items)) + b"".join(items)


def chunks(data, size=40):
    return [data[i:i + size] for i in range(0, len(data), size)]


class TestCrypt(unittest.TestCase):
    def test_decrypt_undoes_encrypt_across_packets(self):
        bodies = [b"\x13" + bytes(range(50)), b"\x04" + b"\xaa" * 300, b"\x1b\x00\x00\x00\x00"]
        enc = inv.initial_key(KEY)
        dec = inv.initial_key(KEY)
        for body in bodies:
            self.assertEqual(inv.decrypt(dec, encrypt(enc, body)), body)


class TestProbe(unittest.TestCase):
    def analyse(self, bodies, client_proto=None, drop=None):
        s2c = server_stream(bodies)
        segs = [(CLIENT, SERVER, 1, client_proto or protocol_version())]
        seq = 1
        for k, part in enumerate(chunks(s2c)):  # TCP splits the stream anywhere, also inside a packet
            if k != drop:
                segs.append((SERVER, CLIENT, seq, part))
            seq += len(part)
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "gs.pcap")
            write_pcap(path, 1, segs)
            return inv.analyse(path, 7777)

    def test_inventory_is_read(self):
        res = self.analyse([b"\x13" + b"\x00" * 40, b"\x04" + b"\x11" * 200,
                            item_list([item(57, 1234567), item(1463, 15000), item(2378, 1, enchant=4, equipped=1)])])
        self.assertTrue(res.decrypted, res)
        self.assertEqual([(i.item_id, i.count, i.enchant, i.equipped) for i in res.inventory],
                         [(57, 1234567, 0, False), (1463, 15000, 0, False), (2378, 1, 4, True)])
        self.assertEqual(res.opcodes[0x13], 1)

    def test_warehouse_is_read(self):
        res = self.analyse([b"\x13", warehouse(1, [wh_item(1868, 15000), wh_item(2378, 1, enchant=4)])])
        self.assertEqual([(i.item_id, i.count, i.enchant) for i in res.warehouse], [(1868, 15000, 0), (2378, 1, 4)])
        self.assertEqual(res.item_sizes["almacén"], 40)

    def test_inventory_updates_keep_counts_current(self):
        def upd(changes):
            return b"\x27" + struct.pack("<h", len(changes)) + b"".join(
                struct.pack("<h", ch) + item(i, c, object_id=o) for ch, i, c, o in changes)
        res = self.analyse([b"\x13", item_list([item(1864, 10, object_id=1), item(728, 30, object_id=2),
                                                 item(1061, 5, object_id=3)]),
                            upd([(2, 1864, 25, 1)]),              # invented items and counts (rule 3b)
                            upd([(3, 1061, 0, 3), (1, 1868, 50, 9)]),  # potions used up, Thread looted
                            upd([(2, 728, 29, 2)])])
        self.assertEqual(sorted((i.item_id, i.count) for i in res.inventory), [(728, 29), (1864, 25), (1868, 50)])
        self.assertEqual(res.updates, 4)
        self.assertIn("4 cambios", inv.report(res))

    def test_only_the_private_warehouse_is_kept(self):
        # whType 1 private, 2 clan, 3 castle: the clan's items are not the player's own (rule 4)
        res = self.analyse([b"\x13", warehouse(1, [wh_item(1868, 10), wh_item(2378, 1)]),
                            warehouse(2, [wh_item(9999, 1)])])
        self.assertEqual([i.item_id for i in res.warehouse], [1868, 2378])

    def test_a_gap_in_the_capture_is_reported(self):
        # packets dropped by the kernel: what follows the gap is lost, the counts may be stale
        bodies = [b"\x13", item_list([item(57, 1)])] + [item_list([item(57, n)]) for n in range(2, 12)]
        res = self.analyse(bodies, drop=3)
        self.assertTrue(res.decrypted, res)
        self.assertTrue(res.gap, res)
        self.assertIn("hueco", inv.report(res))
        complete = self.analyse(bodies)
        self.assertFalse(complete.gap)
        self.assertEqual(complete.inventory[0].count, 11)

    def test_last_item_list_wins(self):
        res = self.analyse([b"\x13", item_list([item(57, 1)]), item_list([item(57, 2), item(728, 30)])])
        self.assertEqual([(i.item_id, i.count) for i in res.inventory], [(57, 2), (728, 30)])

    def test_wrong_key_is_noise(self):
        bodies = [b"\x13" + b"\x00" * 40, item_list([item(57, 5)])]
        s2c = key_packet28()[:4] + bytes(8) + key_packet28()[12:]  # a key that is not the one used
        state = inv.initial_key(KEY)
        s2c += b"".join(l2_packet(encrypt(state, b)) for b in bodies)
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "gs.pcap")
            write_pcap(path, 1, [(CLIENT, SERVER, 1, protocol_version()), (SERVER, CLIENT, 1, s2c)])
            res = inv.analyse(path, 7777)
        self.assertFalse(res.decrypted, res)
        self.assertEqual(res.inventory, [])

    def test_report_lists_items_and_nothing_else(self):
        res = self.analyse([b"\x13" + "Secreto".encode("utf-16-le"), item_list([item(57, 42)])])
        text = inv.report(res)
        self.assertIn("57", text)
        self.assertIn("42", text)
        self.assertNotIn("Secreto", text)
        self.assertNotIn(KEY.hex(), text.replace(" ", "").lower())


class TestTimeline(unittest.TestCase):
    """--timeline: when each server packet came and its opcode and size, never its contents, to find the
    packet of an action (crafting, a trade) by doing it in the game."""

    def timeline(self, bodies, with_client=False):
        s2c = server_stream(bodies)
        segs = [(CLIENT, SERVER, 1, protocol_version())] if with_client else []  # server-side captures too
        seq = 1
        for part in [s2c[:28]] + [l2 for l2 in _packets(s2c[28:])]:
            segs.append((SERVER, CLIENT, seq, part))
            seq += len(part)
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "gs.pcap")
            write_pcap(path, 1, segs)
            return inv.timeline(path, 7777)

    def test_each_packet_with_its_time_opcode_and_size(self):
        res = self.timeline([b"\x13" + b"\x00" * 40, item_list([item(1463, 15000)]), b"\xd7" + b"\x01" * 20])
        self.assertTrue(res.decrypted)
        # one segment per packet, one second apart; the KeyPacket is not a game packet
        self.assertEqual(res.rows, [(1.0, 0x13, 43), (2.0, 0x1B, 2 + 5 + 36), (3.0, 0xD7, 23)])

    def test_the_report_never_shows_contents(self):
        res = self.timeline([b"\x13" + b"\x00" * 40, item_list([item(1463, 15000)])], with_client=True)
        out = inv.timeline_report(res)
        self.assertIn("0x1b", out)
        for secret in ("1463", "15000"):
            self.assertNotIn(secret, out)

    def test_a_capture_started_late_says_so(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "gs.pcap")
            write_pcap(path, 1, [(SERVER, CLIENT, 1, b"\x05\x00\x99\x99\x99")])
            res = inv.timeline(path, 7777)
        self.assertFalse(res.decrypted)
        self.assertEqual(res.rows, [])


def _packets(stream):
    """Split an L2 stream into its packets (2-byte little-endian length first)."""
    out, i = [], 0
    while i < len(stream):
        size = struct.unpack("<H", stream[i:i + 2])[0]
        out.append(stream[i:i + size])
        i += size
    return out


class TestOwnItemsOnly(unittest.TestCase):
    """Rule 4 of docs/research/GS_NET_CAPTURE.md: own inventory and warehouse only, nothing is ever sent."""

    def test_only_own_item_packets_are_interpreted(self):
        # 0x1B ItemList, 0x42 WareHouseWithdrawalList. Widening this set is the user's decision, not an agent's.
        # 0x27 InventoryUpdate added by the user on 2026-12-25 (own inventory changes); 0xD6 own recipe book; 0x15 CharSelected, own
        # character name only, added by the user on 2026-12-25 (l2items keys its data per character)
        self.assertEqual(inv.PARSED_OPCODES, frozenset({0x1B, 0x42, 0x27, 0x15, 0xD6}))

    def test_no_other_opcode_is_interpreted_at_run_time(self):
        items = struct.pack("<hh", 0, 2) + item(57, 5) + item(728, 3)
        wh = struct.pack("<hih", 1, 999, 2) + wh_item(1868, 10) + wh_item(2378, 1)
        upd = struct.pack("<h", 1) + struct.pack("<h", 1) + item(57, 5)
        bodies = [b"\x13"] + [bytes([op]) + shape for op in range(256) if op not in inv.PARSED_OPCODES
                               for shape in (items, wh, upd)]
        res = TestProbe.analyse(self, bodies)
        self.assertTrue(res.decrypted, res)
        self.assertEqual((res.inventory, res.warehouse, res.updates, res.item_sizes), ([], [], 0, {}))

    def test_the_tools_never_touch_the_network_nor_write_files(self):
        segs = [(CLIENT, SERVER, 1, protocol_version()),
                (SERVER, CLIENT, 1, server_stream([b"\x13", item_list([item(57, 5)])]))]
        real_open = open

        def read_only_open(file, mode="r", *args, **kwargs):
            if any(c in mode for c in "wax+"):
                raise AssertionError(f"write: {file} {mode}")
            return real_open(file, mode, *args, **kwargs)

        def forbidden(*_args, **_kwargs):
            raise AssertionError("network or process")

        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "gs.pcap")
            write_pcap(path, 1, segs)
            with mock.patch("socket.socket", forbidden), mock.patch("socket.create_connection", forbidden), \
                    mock.patch("subprocess.Popen", forbidden), mock.patch("os.system", forbidden), \
                    mock.patch("builtins.open", read_only_open), redirect_stdout(io.StringIO()) as out:
                self.assertEqual(inv.main(["inv", path]), 0)
                self.assertEqual(hp.main(["hp", path]), 0)
        self.assertIn("57", out.getvalue())


if __name__ == "__main__":
    unittest.main()
