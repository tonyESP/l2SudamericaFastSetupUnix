#!/usr/bin/env python3
"""scripts/l2items/protocol.py: Interlude game crypt, packet framing and the closed whitelist of own-item packets."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # tests/: l2items_fixtures, launcher_tree
import struct  # noqa: E402
import unittest  # noqa: E402

from l2items_fixtures import (CHAR_SELECT_INFO, KEY, char_selected, encrypt, inventory_update, item, item_list,  # noqa: E402
                              key_packet28, l2_packet, recipe_book, server_stream, warehouse, wh_item, chunks)
from l2items import protocol  # noqa: E402


class TestCrypt(unittest.TestCase):
    def test_decrypt_undoes_encrypt_across_packets(self):
        bodies = [b"\x13" + bytes(range(50)), b"\x04" + b"\xaa" * 300, b"\x1b\x00\x00\x00\x00"]
        enc = protocol.initial_key(KEY)
        crypt = protocol.GameCrypt(KEY)
        for body in bodies:
            self.assertEqual(crypt.decrypt(encrypt(enc, body)), body)


class TestWhitelist(unittest.TestCase):
    """Rule 4 of docs/research/GS_NET_CAPTURE.md: own items only. Widening the set is the user's decision."""

    def test_only_own_item_packets_and_own_character_name_are_interpreted(self):
        # 0x1B ItemList, 0x42 WareHouseWithdrawalList, 0x27 InventoryUpdate (user, 2026-12-25),
        # 0x15 CharSelected, own character name only; 0xD6 own learned recipe book (user, 2026-12-25)
        self.assertEqual(protocol.PARSED_OPCODES, frozenset({0x1B, 0x42, 0x27, 0x15, 0xD6}))

    def test_every_other_opcode_yields_nothing_but_its_number(self):
        shapes = (struct.pack("<hh", 0, 2) + item(57, 5) + item(728, 3),
                  struct.pack("<hih", 1, 999, 2) + wh_item(1868, 10) + wh_item(2378, 1),
                  char_selected("Nadie")[1:])
        for op in range(256):
            if op in protocol.PARSED_OPCODES:
                continue
            for shape in shapes:
                self.assertIsNone(protocol.parse(bytes([op]) + shape), hex(op))


class TestParse(unittest.TestCase):
    def test_item_list(self):
        ev = protocol.parse(item_list([item(57, 1234567, object_id=1), item(2378, 1, enchant=4, equipped=1)]))
        self.assertIsInstance(ev, protocol.ItemListEvent)
        self.assertEqual([(i.item_id, i.count, i.enchant, i.equipped, i.object_id) for i in ev.items],
                         [(57, 1234567, 0, False, 1), (2378, 1, 4, True, 1000)])

    def test_private_warehouse_only(self):
        ev = protocol.parse(warehouse(1, [wh_item(1868, 15000), wh_item(2378, 1, enchant=4)]))
        self.assertEqual([(i.item_id, i.count, i.enchant) for i in ev.items], [(1868, 15000, 0), (2378, 1, 4)])
        self.assertIsNone(protocol.parse(warehouse(2, [wh_item(9999, 1)])))  # clan: not the player's own

    def test_inventory_update(self):
        ev = protocol.parse(inventory_update([(2, 1864, 25, 1), (3, 1061, 0, 3)]))
        self.assertEqual([(ch, it.item_id, it.count, it.object_id) for ch, it in ev.changes],
                         [(2, 1864, 25, 1), (3, 1061, 0, 3)])

    def test_character_name_and_nothing_else(self):
        ev = protocol.parse(char_selected("Inventado", title="NoSeLee"))
        self.assertEqual(ev, protocol.CharacterSelectedEvent("Inventado"))

    def test_recipe_book_keeps_the_book_and_the_recipe_ids_only(self):
        self.assertEqual(protocol.parse(recipe_book([3, 17, 140])), protocol.RecipeBookEvent(True, (3, 17, 140)))
        self.assertEqual(protocol.parse(recipe_book([5], dwarven=False)), protocol.RecipeBookEvent(False, (5,)))
        self.assertEqual(protocol.parse(recipe_book([])), protocol.RecipeBookEvent(True, ()))  # nothing learned

    def test_a_recipe_book_whose_size_does_not_add_up_is_dropped(self):
        body = recipe_book([3, 17])
        self.assertIsNone(protocol.parse(body[:-3]))
        self.assertIsNone(protocol.parse(body[:-8] + b"\x00" * 3))
        self.assertIsNone(protocol.parse(b"\xd6" + body[1:5]))
        bad_type = b"\xd6" + (7).to_bytes(4, "little") + body[5:]
        self.assertIsNone(protocol.parse(bad_type))

    def test_malformed_packets_are_ignored(self):
        for body in (b"\x1b", b"\x1b\x00\x00\x05\x00" + b"\x00" * 7, b"\x42\x01\x00", b"\x15\x41\x00",
                     b"\x15" + "x".encode("utf-16-le") * 40 + b"\x00\x00", b"\x15\x00\x00",
                     b"\x27\x01\x00\x09"):
            self.assertIsNone(protocol.parse(body), body)


class TestDecoder(unittest.TestCase):
    def test_stream_split_anywhere_is_decoded_and_validated(self):
        stream = server_stream([CHAR_SELECT_INFO, char_selected("Inventado"), b"\x04" + b"\x11" * 200,
                                item_list([item(57, 5)])])
        dec = protocol.Decoder()
        packets = []
        for part in chunks(stream, 7):
            packets += dec.feed(part)
        self.assertEqual(dec.state, protocol.State.OK)
        self.assertEqual([op for op, _ in packets], [0x13, 0x15, 0x04, 0x1B])
        self.assertIsNone(packets[2][1])
        self.assertEqual(packets[1][1], protocol.CharacterSelectedEvent("Inventado"))

    def test_wrong_key_is_rejected_and_nothing_is_parsed(self):
        state = protocol.initial_key(KEY)
        stream = key_packet28(bytes(8)) + b"".join(
            l2_packet(encrypt(state, b)) for b in (CHAR_SELECT_INFO, item_list([item(57, 5)])))
        dec = protocol.Decoder()
        self.assertEqual(dec.feed(stream), [])
        self.assertEqual(dec.state, protocol.State.INVALID)

    def test_joining_mid_stream_is_rejected(self):
        stream = server_stream([CHAR_SELECT_INFO, item_list([item(57, 5)]), item_list([item(57, 6)])])
        dec = protocol.Decoder()
        self.assertEqual(dec.feed(stream[40:]), [])
        self.assertEqual(dec.state, protocol.State.INVALID)

    def test_garbage_frame_size_invalidates(self):
        dec = protocol.Decoder()
        dec.feed(server_stream([CHAR_SELECT_INFO]))
        self.assertEqual(dec.feed(b"\x01\x00\xff"), [])
        self.assertEqual(dec.state, protocol.State.INVALID)


if __name__ == "__main__":
    unittest.main()
