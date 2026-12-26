"""Server side of the Interlude game protocol, reduced to the player's own items (AGENTS.md 4.1, third exception).

The game crypt is the standard, public Interlude one: the 8-byte key of the plaintext KeyPacket plus a known fixed
half; the key state rolls with every packet's size. Of every decrypted packet only the opcode is kept, except the
closed whitelist PARSED_OPCODES (docs/research/GS_NET_CAPTURE.md, rule 4), whose bodies become events. Pure: no I/O.
"""
import enum
import struct
from dataclasses import dataclass

STATIC_KEY = bytes((0xC8, 0x27, 0x93, 0x01, 0xA1, 0x6C, 0x31, 0x97))  # second half of the Interlude game key

OP_CHAR_SELECT_INFO = 0x13  # first packet after the key: validates the decryption (only its opcode is read)
OP_CHAR_SELECTED = 0x15  # own character chosen: only its name is read (user's decision, 2026-12-25)
OP_ITEM_LIST = 0x1B
OP_INVENTORY_UPDATE = 0x27  # own inventory changes (user's decision, 2026-12-25)
OP_WAREHOUSE = 0x42
OP_RECIPE_BOOK = 0xD6  # own learned recipes, sent when the book is opened (user's decision, 2026-12-25)
WAREHOUSE_PRIVATE = 1  # whType: 1 private, 2 clan, 3 castle; only the player's own is read
# The ONLY packets whose bodies are interpreted: the player's own items and own character name.
# Other players, the world and chat are never parsed. Widening this set is the user's decision, never an agent's.
PARSED_OPCODES = frozenset({OP_ITEM_LIST, OP_WAREHOUSE, OP_INVENTORY_UPDATE, OP_CHAR_SELECTED, OP_RECIPE_BOOK})

FULL_ITEM = 36  # Interlude ItemList entry: type1 obj id count type2 ctype1 equipped bodypart enchant ctype2 aug mana
WAREHOUSE_ITEM = 40  # this server's warehouse entry (measured 2026-12-25): enchant at 22, two trailing int32
MAX_NAME = 16  # Interlude character names
KEY_PACKET_SIZES = (12, 64)  # the KeyPacket frame is small (20 minimal Interlude, 28 on this server)
UPDATE_ADD, UPDATE_MODIFY, UPDATE_REMOVE = 1, 2, 3


@dataclass(frozen=True)
class Item:
    item_id: int
    count: int
    enchant: int = 0
    equipped: bool = False
    object_id: int = 0


@dataclass(frozen=True)
class CharacterSelectedEvent:
    name: str


@dataclass(frozen=True)
class ItemListEvent:
    items: tuple[Item, ...]
    entry_size: int = FULL_ITEM  # bytes per entry, deduced from the length (format diagnostics)


@dataclass(frozen=True)
class InventoryUpdateEvent:
    changes: tuple[tuple[int, Item], ...]  # (UPDATE_ADD | UPDATE_MODIFY | UPDATE_REMOVE, item)


@dataclass(frozen=True)
class WarehouseEvent:
    items: tuple[Item, ...]
    entry_size: int = WAREHOUSE_ITEM


@dataclass(frozen=True)
class RecipeBookEvent:
    dwarven: bool  # dwarven book (Create Item) or common book (Create Common Item)
    recipe_ids: tuple[int, ...]  # recipe list ids (catalog Recipe.id), in book order


Event = CharacterSelectedEvent | ItemListEvent | InventoryUpdateEvent | WarehouseEvent | RecipeBookEvent
Packet = tuple[int, Event | None]  # (opcode, event for whitelisted packets)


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


class GameCrypt:
    def __init__(self, key8: bytes) -> None:
        self._state = initial_key(key8)

    def decrypt(self, body: bytes) -> bytes:
        return decrypt(self._state, body)


def _entries(body: bytes, header: int, count_at: int) -> tuple[list[bytes], int]:
    """The fixed-size entries after a header; their size comes from the length (servers add fields)."""
    if len(body) < count_at + 2:
        return [], 0
    n = struct.unpack("<h", body[count_at:count_at + 2])[0]
    rest = len(body) - header
    if n <= 0 or rest <= 0 or rest % n or rest // n < 14:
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


def _name(body: bytes) -> str | None:
    """The first UTF-16LE string of the body, if it looks like a character name."""
    for end in range(1, min(len(body) - 1, 2 + 2 * (MAX_NAME + 1)), 2):
        if body[end:end + 2] == b"\x00\x00":
            raw = body[1:end]
            if not raw:
                return None
            try:
                name = raw.decode("utf-16-le")
            except UnicodeDecodeError:
                return None
            return name if name.isprintable() and len(name) <= MAX_NAME else None
    return None


def _recipe_book(body: bytes) -> RecipeBookEvent | None:
    """Book type (0 dwarven, 1 common), max MP (not read), count, then count x (recipe id, position)."""
    if len(body) < 13:
        return None
    book, _max_mp, n = struct.unpack("<iii", body[1:13])
    if book not in (0, 1) or n < 0 or len(body) != 13 + 8 * n:
        return None
    return RecipeBookEvent(book == 0, tuple(struct.unpack("<i", body[13 + 8 * k:17 + 8 * k])[0] for k in range(n)))


def parse(body: bytes) -> Event | None:
    """The event of a whitelisted packet, or None: other opcodes are never interpreted, malformed ones are dropped."""
    if not body or body[0] not in PARSED_OPCODES:
        return None
    op = body[0]
    if op == OP_CHAR_SELECTED:
        name = _name(body)
        return CharacterSelectedEvent(name) if name else None
    if op == OP_ITEM_LIST:
        entries, size = _entries(body, 5, 3)
        return ItemListEvent(tuple(_item(e, size) for e in entries), size) if entries else None
    if op == OP_INVENTORY_UPDATE:
        entries, size = _entries(body, 3, 1)
        if not entries or size - 2 < 14:
            return None
        return InventoryUpdateEvent(tuple((struct.unpack("<h", e[0:2])[0], _item(e[2:], size - 2))
                                          for e in entries))
    if op == OP_RECIPE_BOOK:
        return _recipe_book(body)
    if len(body) >= 3 and struct.unpack("<h", body[1:3])[0] == WAREHOUSE_PRIVATE:
        entries, size = _entries(body, 9, 7)
        return WarehouseEvent(tuple(_item(e, size) for e in entries), size) if entries else None
    return None


class State(enum.Enum):
    WAITING_KEY = "waiting_key"
    VALIDATING = "validating"
    OK = "ok"
    INVALID = "invalid"


class Decoder:
    """Framing + decryption of one server->client stream. The stream must start at the KeyPacket and the first
    decrypted packet must be CharSelectInfo; otherwise (late start, wrong key, broken framing) it turns INVALID
    and yields nothing more, so a desync can never produce made-up items."""

    def __init__(self) -> None:
        self.state = State.WAITING_KEY
        self._buf = bytearray()
        self._crypt: GameCrypt | None = None
        self.packets = 0
        self.last_sizes: list[int] = []  # framed size of each packet the last feed() returned, same order

    def feed(self, data: bytes) -> list[Packet]:
        if self.state is State.INVALID:
            return []
        self._buf += data
        out: list[Packet] = []
        self.last_sizes = []
        while len(self._buf) >= 2:
            size = struct.unpack("<H", self._buf[:2])[0]
            if size < 3 or (self._crypt is None and not KEY_PACKET_SIZES[0] <= size <= KEY_PACKET_SIZES[1]):
                self._invalidate()
                return out
            if len(self._buf) < size:
                break
            body = bytes(self._buf[2:size])
            del self._buf[:size]
            if self._crypt is None:
                if body[0] != 0x00 or len(body) < 10:
                    self._invalidate()
                    return out
                self._crypt = GameCrypt(body[2:10])
                self.state = State.VALIDATING
                continue
            plain = self._crypt.decrypt(body)
            if self.state is State.VALIDATING:
                if plain[0] != OP_CHAR_SELECT_INFO:
                    self._invalidate()
                    return out
                self.state = State.OK
            self.packets += 1
            out.append((plain[0], parse(plain)))
            self.last_sizes.append(size)
        return out

    def _invalidate(self) -> None:
        self.state = State.INVALID
        self._buf.clear()
        self._crypt = None
