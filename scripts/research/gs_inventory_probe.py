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
import os
import struct
import sys
from collections import Counter
from dataclasses import dataclass, field
from typing import Counter as CounterT, Dict, List, Optional, Tuple

from gs_handshake_probe import _segments, reassemble

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))  # scripts/: the l2items package
# The crypt, the framing and the closed whitelist live in one place, shared with the live capture
# (docs/architecture/specs/l2items.md); this probe is only the diagnostic CLI over a saved capture.
from l2items import protocol  # noqa: E402
from l2items.protocol import (PARSED_OPCODES, Item, advance, decrypt, initial_key)  # noqa: E402,F401
from l2items.pcap import read_segments  # noqa: E402
from l2items.tracker import apply_update  # noqa: E402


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
    decoder = protocol.Decoder()
    for op, event in decoder.feed(stream):
        res.opcodes[op] += 1
        if len(res.first_opcodes) < 8:
            res.first_opcodes.append(op)
        if isinstance(event, protocol.ItemListEvent):
            res.inventory, res.item_sizes["inventario"], res.updates = list(event.items), event.entry_size, 0
        elif isinstance(event, protocol.InventoryUpdateEvent):
            res.inventory = apply_update(res.inventory, event.changes)
            res.updates += len(event.changes)
        elif isinstance(event, protocol.WarehouseEvent):
            res.warehouse, res.item_sizes["almacén"] = list(event.items), event.entry_size
    res.decrypted = decoder.state is protocol.State.OK
    if decoder.state is protocol.State.WAITING_KEY:
        res.detail = "la captura no empieza en el KeyPacket: arranca tcpdump antes de entrar al servidor"
    elif not res.decrypted:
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


@dataclass
class Timeline:
    decrypted: bool = False
    rows: List[Tuple[float, int, int]] = field(default_factory=list)  # capture time, opcode, framed size


def timeline(path: str, port: int = 7777) -> Timeline:
    """When each server packet came, with its opcode and size: never its contents (rule 4).

    Works on a server-side-only capture (`tcp src port 7777`): the first client the server talks to is followed.
    Segments are taken in capture order; one that comes out of order makes the decoder give up (INVALID)."""
    res = Timeline()
    client: Optional[Tuple[str, int]] = None
    decoder = protocol.Decoder()
    with open(path, "rb") as f:
        for seg in read_segments(f):
            if seg.src[1] != port:
                continue
            if client is None:
                client = seg.dst
            if seg.dst != client:
                continue
            packets = decoder.feed(seg.payload)
            res.rows += [(seg.ts, op, size) for (op, _event), size in zip(packets, decoder.last_sizes)]
    res.decrypted = decoder.state is protocol.State.OK
    if not res.decrypted:
        res.rows = []
    return res


def timeline_report(res: Timeline) -> str:
    if not res.decrypted:
        return "[probe] no descifrado: arranca la captura antes de entrar con el personaje"
    start = res.rows[0][0] if res.rows else 0.0
    return "\n".join(f"  +{t - start:9.3f} s  0x{op:02x}  {size:5} B" for t, op, size in res.rows)


def main(argv: List[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("pcap")
    parser.add_argument("--port", type=int, default=7777)
    parser.add_argument("--timeline", action="store_true",
                        help="hora, opcode y tamaño de cada paquete del servidor, sin contenido (para hallar el de una acción)")
    args = parser.parse_args(argv[1:])
    if args.timeline:
        try:
            tl = timeline(args.pcap, args.port)
        except (OSError, ValueError, struct.error) as exc:
            print(f"[probe] {exc}", file=sys.stderr)
            return 2
        print(timeline_report(tl))
        return 0 if tl.decrypted else 1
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
