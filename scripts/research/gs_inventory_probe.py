#!/usr/bin/env python3
"""Diagnostic: own inventory and warehouse from a game-server capture (AGENTS.md 4.1, third exception).

See docs/research/GS_NET_CAPTURE.md. Decrypt the server side of a captured game-server session with the
standard, public Interlude game crypt and read ONLY the player's own inventory (ItemList, 0x1B, kept current with InventoryUpdate,
0x27) and warehouse (WareHouseWithdrawalList, 0x42). Every other packet is reduced to its opcode, counted to validate the decryption
and dropped. The capture must start before the connection (the key is in the server's first packet and the
cipher state rolls with every byte). Nothing is sent, nothing touches L2.exe, the key is never printed.
Exit: 0 decrypted, 1 not decrypted, 2 unreadable capture, 3 decrypted but the capture has a gap (stale counts).

  gs_inventory_probe.py capture.pcap [--port 7777]
"""
import argparse
import struct
import sys
from collections import Counter
from dataclasses import dataclass, field
from typing import Counter as CounterT, Dict, List, Optional, Tuple

from gs_handshake_probe import _first_packet, _segments, reassemble

STATIC_KEY = bytes((0xC8, 0x27, 0x93, 0x01, 0xA1, 0x6C, 0x31, 0x97))  # second half of the Interlude game key
OP_CHAR_SELECT_INFO = 0x13
OP_ITEM_LIST = 0x1B
OP_WAREHOUSE = 0x42
WAREHOUSE_PRIVATE = 1  # whType: 1 private, 2 clan, 3 castle; only the player's own is read (rule 4)
OP_INVENTORY_UPDATE = 0x27  # added 2026-12-25 by the user's decision: own inventory changes during the session
# The ONLY packets this tool interprets: the player's own items (docs/research/GS_NET_CAPTURE.md, rule 4).
# Other players, the world and chat are never parsed. Widening this set is the user's decision, never an agent's.
PARSED_OPCODES = frozenset({OP_ITEM_LIST, OP_WAREHOUSE, OP_INVENTORY_UPDATE})
FULL_ITEM = 36  # Interlude ItemList entry: type1 obj id count type2 ctype1 equipped bodypart enchant ctype2 aug mana
# Warehouse entry of this server (measured 2026-12-25): type1 obj id count type2 ctype1 bodypart enchant ctype2 0
# obj aug aug2; the header's int32 is the player's carried Adena, not the warehouse's
WAREHOUSE_ITEM = 40


@dataclass
class Item:
    item_id: int
    count: int
    enchant: int = 0
    equipped: bool = False
    object_id: int = 0


@dataclass
class Result:
    decrypted: bool = False
    detail: str = ""
    opcodes: CounterT[int] = field(default_factory=Counter)
    first_opcodes: List[int] = field(default_factory=list)
    inventory: List[Item] = field(default_factory=list)
    warehouse: List[Item] = field(default_factory=list)
    item_sizes: Dict[str, int] = field(default_factory=dict)
    updates: int = 0  # InventoryUpdate entries applied on top of the last ItemList
    gap: bool = False  # the capture lost segments: everything after the gap is missing


def initial_key(key8: bytes) -> bytearray:
    return bytearray(key8[:8] + STATIC_KEY)


def advance(state: bytearray, size: int) -> None:
    """After each packet bytes 8..11 of the key, as a little-endian int, grow by the packet's size."""
    old = struct.unpack("<I", state[8:12])[0]
    state[8:12] = struct.pack("<I", (old + size) & 0xFFFFFFFF)


def decrypt(state: bytearray, body: bytes) -> bytes:
    out = bytearray(body)
    temp = 0
    for i in range(len(out)):
        cipher = out[i]
        out[i] = cipher ^ state[i & 15] ^ temp
        temp = cipher
    advance(state, len(out))
    return bytes(out)


def _packets(stream: bytes) -> List[bytes]:
    out = []
    pos = 0
    while pos + 2 <= len(stream):
        size = struct.unpack("<H", stream[pos:pos + 2])[0]
        if size < 3 or pos + size > len(stream):
            break
        out.append(stream[pos + 2:pos + size])
        pos += size
    return out


def _entries(body: bytes, header: int, count_at: int) -> Tuple[List[bytes], int]:
    """The fixed-size entries after a header; their size comes from the length (servers add fields)."""
    if len(body) < count_at + 2:
        return [], 0
    n = struct.unpack("<h", body[count_at:count_at + 2])[0]
    rest = len(body) - header
    if n <= 0 or rest % n or rest // n < 14:
        return [], 0
    size = rest // n
    return [body[header + k * size:header + (k + 1) * size] for k in range(n)], size


def _item(e: bytes, size: int) -> Item:
    """One ItemList/warehouse entry: type1 h, object id, item id, count, then layout-specific fields."""
    object_id, item_id, count = struct.unpack("<iii", e[2:14])
    enchant, equipped = 0, False
    if size == FULL_ITEM:
        equipped = struct.unpack("<h", e[18:20])[0] == 1
        enchant = struct.unpack("<h", e[24:26])[0]
    elif size == WAREHOUSE_ITEM:
        enchant = struct.unpack("<h", e[22:24])[0]
    return Item(item_id, count, enchant, equipped, object_id)


def _items(body: bytes, header: int, count_at: int) -> Tuple[List[Item], int]:
    entries, size = _entries(body, header, count_at)
    return [_item(e, size) for e in entries], size


UPDATE_ADD, UPDATE_MODIFY, UPDATE_REMOVE = 1, 2, 3


def _apply_update(inventory: List[Item], body: bytes) -> int:
    """InventoryUpdate: entries are a change type (h) followed by an ItemList entry, matched by object id."""
    entries, size = _entries(body, 3, 1)
    if not entries or size - 2 < 14:
        return 0
    by_object = {it.object_id: k for k, it in enumerate(inventory)}
    removed = set()
    for e in entries:
        change = struct.unpack("<h", e[0:2])[0]
        it = _item(e[2:], size - 2)
        k = by_object.get(it.object_id)
        if change == UPDATE_REMOVE:
            if k is not None:
                removed.add(k)
        elif k is None:
            by_object[it.object_id] = len(inventory)
            inventory.append(it)
        else:
            inventory[k] = it
    inventory[:] = [it for k, it in enumerate(inventory) if k not in removed]
    return len(entries)


def analyse(path: str, port: int = 7777) -> Result:
    res = Result()
    flows: Dict[str, List[Tuple[int, bytes]]] = {"s2c": []}
    client: Optional[Tuple[str, int]] = None
    for src, dst, seq, payload in _segments(path):
        if dst[1] == port and client is None:
            client = src
        elif src[1] == port and dst == client:
            flows["s2c"].append((seq, payload))
    if not flows["s2c"]:
        res.detail = f"no hay tráfico del servidor en el puerto {port}"
        return res
    stream, res.gap = reassemble(flows["s2c"])
    key_packet = _first_packet(stream)
    if key_packet is None or len(key_packet) < 10 or key_packet[0] != 0x00:
        res.detail = "la captura no empieza en el KeyPacket: arranca tcpdump antes de entrar al servidor"
        return res
    state = initial_key(key_packet[2:10])
    for enc in _packets(stream)[1:]:
        body = decrypt(state, enc)
        op = body[0]
        res.opcodes[op] += 1
        if len(res.first_opcodes) < 8:
            res.first_opcodes.append(op)
        if op not in PARSED_OPCODES:
            continue  # only its opcode is kept, to validate the decryption
        if op == OP_ITEM_LIST:
            items, size = _items(body, 5, 3)
            if items:
                res.inventory, res.item_sizes["inventario"] = items, size
                res.updates = 0
        elif op == OP_INVENTORY_UPDATE:
            res.updates += _apply_update(res.inventory, body)
        elif op == OP_WAREHOUSE and len(body) >= 3 and struct.unpack("<h", body[1:3])[0] == WAREHOUSE_PRIVATE:
            items, size = _items(body, 9, 7)
            if items:
                res.warehouse, res.item_sizes["almacén"] = items, size
    res.decrypted = bool(res.first_opcodes) and res.first_opcodes[0] == OP_CHAR_SELECT_INFO
    if not res.decrypted:
        res.detail = "el primer paquete descifrado no es la lista de personajes: cifrado no estándar o clave distinta"
    return res


def _table(title: str, items: List[Item]) -> List[str]:
    lines = [f"{title}: {len(items)} objetos"]
    for it in items:
        extra = (f" +{it.enchant}" if it.enchant else "") + (" (equipado)" if it.equipped else "")
        lines.append(f"  {it.item_id:>6}  x{it.count}{extra}")
    return lines


def report(res: Result) -> str:
    lines = [f"Descifrado estándar: {'sí' if res.decrypted else 'no'}"]
    if res.detail:
        lines.append(f"  {res.detail}")
    if res.gap:
        lines.append("  AVISO: hueco en la captura (paquetes perdidos); lo posterior falta y las cantidades pueden ser viejas")
    if res.first_opcodes:
        lines.append("  primeros paquetes del servidor: " + " ".join(f"0x{op:02x}" for op in res.first_opcodes))
        lines.append(f"  paquetes descifrados: {sum(res.opcodes.values())}, tipos distintos: {len(res.opcodes)}")
    if res.item_sizes:
        lines.append("  tamaño de entrada: " + ", ".join(f"{k} {v} bytes" for k, v in res.item_sizes.items()))
    if res.updates:
        lines.append(f"  inventario al día: {res.updates} cambios aplicados tras la lista inicial")
    if res.inventory:
        lines += _table("Inventario", res.inventory)
    if res.warehouse:
        lines += _table("Almacén", res.warehouse)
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
    if not res.decrypted:
        return 1
    return 3 if res.gap else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
