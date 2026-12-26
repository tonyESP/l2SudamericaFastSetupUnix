"""Invented game-server traffic for the l2items tests (rule 3b: no real character data, ever).

Builds server-side Interlude streams (KeyPacket + encrypted packets) and pcaps around them, reusing the pcap writer
of the research probe tests so both suites describe the same wire format.
"""
import os
import struct
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from l2items import protocol  # noqa: E402
from test_gs_handshake_probe import CLIENT, SERVER, KEY, l2_packet, protocol_version, write_pcap  # noqa: E402,F401

CLIENT2 = ("192.168.1.10", 50001)


def encrypt(state, body):
    """The server side of the cipher (L2J GameCrypt.encrypt), to build test streams."""
    out = bytearray(body)
    temp = 0
    for i in range(len(out)):
        temp = out[i] ^ state[i & 15] ^ temp
        out[i] = temp
    protocol.advance(state, len(out))
    return bytes(out)


def key_packet28(key=KEY):
    # 28 bytes like the real server: 8 more than the minimal Interlude KeyPacket after the key
    return l2_packet(b"\x00\x01" + key + struct.pack("<ii", 1, 1) + b"\x00" * 8)


def item(item_id, count, enchant=0, equipped=0, object_id=1000):
    return struct.pack("<hiiihhhihhii", 0, object_id, item_id, count, 0, 0, equipped, 0, enchant, 0, 0, 0)


def item_list(items):
    return b"\x1b" + struct.pack("<hh", 0, len(items)) + b"".join(items)


def inventory_update(changes):
    """changes: (change type 1 add / 2 modify / 3 remove, item id, count, object id)."""
    return b"\x27" + struct.pack("<h", len(changes)) + b"".join(
        struct.pack("<h", ch) + item(i, c, object_id=o) for ch, i, c, o in changes)


def wh_item(item_id, count, enchant=0, object_id=7):
    return struct.pack("<hiiihhihhhiii", 0, object_id, item_id, count, 0, 0, 0, enchant, 0, 0, object_id, 0, 0)


def warehouse(wh_type, items):
    return b"\x42" + struct.pack("<hih", wh_type, 999, len(items)) + b"".join(items)


def char_selected(name, title="Titulo"):
    """CharSelected (0x15): name, object id, title, session id, clan id, ... (only the name is ever read)."""
    def s(text):
        return text.encode("utf-16-le") + b"\x00\x00"
    return b"\x15" + s(name) + struct.pack("<i", 268_000_001) + s(title) + struct.pack("<iiiiii", 1, 0, 0, 0, 1, 0)


def recipe_book(recipe_ids, dwarven=True, max_mp=500):
    """RecipeBookItemList (0xD6): book type (0 dwarven, 1 common), max MP, count, then (recipe list id, position)."""
    body = b"\xd6" + struct.pack("<iii", 0 if dwarven else 1, max_mp, len(recipe_ids))
    return body + b"".join(struct.pack("<ii", r, k + 1) for k, r in enumerate(recipe_ids))


CHAR_SELECT_INFO = b"\x13" + b"\x00" * 40


def server_stream(bodies, key=KEY):
    state = protocol.initial_key(key)
    return key_packet28(key) + b"".join(l2_packet(encrypt(state, b)) for b in bodies)


def chunks(data, size=40):
    return [data[i:i + size] for i in range(0, len(data), size)]


def s2c_segments(stream, client=CLIENT, seq=1, size=40, drop=None):
    """(src, dst, seq, payload) of a server->client stream split by TCP at arbitrary points."""
    out = []
    for k, part in enumerate(chunks(stream, size)):
        if k != drop:
            out.append((SERVER, client, seq, part))
        seq += len(part)
    return out
