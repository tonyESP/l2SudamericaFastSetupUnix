"""Per-connection state of the game-server traffic: own character, inventory, warehouse and recipe book -> events.

Pure: segments in, events out. One Connection per client endpoint (dual-box clients are separate connections); a
relog to the character screen switches the character on the same connection. Inventory snapshots are throttled
(`write_interval` seconds of capture time) because InventoryUpdate arrives many times a minute; the first one, the
warehouse and character switches are emitted at once. A hole in the capture (tcpflow gap) loses the cipher state:
the flow emits FlowLost so the stored data can be flagged stale.
"""
from dataclasses import dataclass, field
from typing import Literal

from l2items import protocol, tcpflow
from l2items.pcap import Endpoint, Segment
from l2items.protocol import Item

Kind = Literal["inventory", "warehouse"]
WRITE_INTERVAL = 5.0
GAME_PORT = 7777


@dataclass(frozen=True)
class Snapshot:
    character: str
    kind: Kind
    items: tuple[Item, ...]
    at: float


@dataclass(frozen=True)
class FlowLost:
    character: str | None
    at: float


@dataclass(frozen=True)
class RecipeBook:
    character: str
    dwarven: bool
    recipe_ids: tuple[int, ...]
    at: float


@dataclass(frozen=True)
class SessionStart:
    """A character entered the world on a connection: its gains are counted from here."""
    character: str
    at: float


@dataclass(frozen=True)
class Delta:
    """Inventory change of a character since the previous write: (item id, +gained / -spent) per item."""
    character: str
    at: float
    changes: tuple[tuple[int, int], ...]


TrackerEvent = Snapshot | FlowLost | RecipeBook | SessionStart | Delta


def counts(items: list[Item] | tuple[Item, ...]) -> dict[int, int]:
    """Total count per item id (enchant and equipped do not change how many there are)."""
    out: dict[int, int] = {}
    for it in items:
        out[it.item_id] = out.get(it.item_id, 0) + it.count
    return out


def diff(before: dict[int, int], after: dict[int, int]) -> tuple[tuple[int, int], ...]:
    return tuple(sorted((i, after.get(i, 0) - before.get(i, 0)) for i in before.keys() | after.keys()
                        if after.get(i, 0) != before.get(i, 0)))


def apply_update(inventory: list[Item], changes: tuple[tuple[int, Item], ...]) -> list[Item]:
    """InventoryUpdate on top of an inventory, matched by object id (add, modify, remove)."""
    out = list(inventory)
    for change, it in changes:
        k = next((n for n, cur in enumerate(out) if cur.object_id == it.object_id), None)
        if change == protocol.UPDATE_REMOVE:
            if k is not None:
                del out[k]
        elif k is None:
            out.append(it)
        else:
            out[k] = it
    return out


@dataclass
class Connection:
    reassembler: tcpflow.Reassembler
    decoder: protocol.Decoder = field(default_factory=protocol.Decoder)
    character: str | None = None
    inventory: list[Item] = field(default_factory=list)
    dirty: bool = False
    last_write: float | None = None
    lost: bool = False
    baseline: dict[int, int] | None = None  # counts at the last write; None until the login list


class Tracker:
    def __init__(self, server_port: int = GAME_PORT, write_interval: float = WRITE_INTERVAL,
                 max_pending: int = tcpflow.MAX_PENDING) -> None:
        self._port = server_port
        self._interval = write_interval
        self._max_pending = max_pending
        self._conns: dict[Endpoint, Connection] = {}
        self._now = 0.0

    def feed(self, seg: Segment) -> list[TrackerEvent]:
        if seg.src[1] != self._port:
            return []
        self._now = seg.ts
        conn = self._conns.get(seg.dst)
        if conn is None:
            conn = self._conns[seg.dst] = Connection(tcpflow.Reassembler(self._max_pending))
        if conn.lost:
            return []
        data = conn.reassembler.push(seg.seq, seg.payload)
        if conn.reassembler.gap:
            conn.lost = True
            return [FlowLost(conn.character, seg.ts)]
        out: list[TrackerEvent] = []
        for _op, event in conn.decoder.feed(data):
            out += self._apply(conn, event, seg.ts)
        if conn.dirty and conn.last_write is not None and seg.ts - conn.last_write >= self._interval:
            out += self._write_inventory(conn, seg.ts)
        return out

    def _apply(self, conn: Connection, event: protocol.Event | None, ts: float) -> list[TrackerEvent]:
        out: list[TrackerEvent] = []
        if isinstance(event, protocol.CharacterSelectedEvent):
            if conn.dirty:
                out += self._write_inventory(conn, ts)
            conn.character, conn.inventory, conn.dirty, conn.last_write = event.name, [], False, None
            conn.baseline = None
            out.append(SessionStart(event.name, ts))
        elif isinstance(event, protocol.ItemListEvent):
            conn.inventory, conn.dirty = list(event.items), True
            if conn.last_write is None:
                out += self._write_inventory(conn, ts)
        elif isinstance(event, protocol.InventoryUpdateEvent):
            conn.inventory, conn.dirty = apply_update(conn.inventory, event.changes), True
        elif isinstance(event, protocol.WarehouseEvent) and conn.character:
            out.append(Snapshot(conn.character, "warehouse", event.items, ts))
        elif isinstance(event, protocol.RecipeBookEvent) and conn.character:
            out.append(RecipeBook(conn.character, event.dwarven, event.recipe_ids, ts))
        return out

    def _write_inventory(self, conn: Connection, ts: float) -> list[TrackerEvent]:
        conn.dirty = False
        if not conn.character:
            return []  # never stored without knowing whose items they are
        conn.last_write = ts
        out: list[TrackerEvent] = [Snapshot(conn.character, "inventory", tuple(conn.inventory), ts)]
        now = counts(conn.inventory)
        if conn.baseline is not None:
            changes = diff(conn.baseline, now)
            if changes:
                out.append(Delta(conn.character, ts, changes))
        conn.baseline = now
        return out

    def flush(self) -> list[TrackerEvent]:
        """Every pending inventory change, now (service stop, end of capture)."""
        out: list[TrackerEvent] = []
        for conn in self._conns.values():
            if conn.dirty and not conn.lost:
                out += self._write_inventory(conn, self._now)
        return out

    def status(self) -> dict[str, int]:
        states = [c.decoder.state for c in self._conns.values()]
        return {"flows": len(self._conns), "ok": states.count(protocol.State.OK),
                "waiting": states.count(protocol.State.WAITING_KEY),
                "validating": states.count(protocol.State.VALIDATING),
                "invalid": states.count(protocol.State.INVALID),
                "lost": sum(1 for c in self._conns.values() if c.lost),
                "packets": sum(c.decoder.packets for c in self._conns.values())}

    def characters(self) -> list[str]:
        """Characters of the connections still readable (the ones being captured live)."""
        return sorted({c.character for c in self._conns.values() if c.character and not c.lost
                       and c.decoder.state is protocol.State.OK})
