"""SQLite store of the characters' inventory and warehouse snapshots (data/l2items.db, never in git).

WAL mode: the capture writes while the web reads (read-only connection). Rows are aggregated by
(item id, enchant, equipped). A snapshot whose content did not change only moves its time; a change within
`merge_window` seconds of the latest snapshot's start rewrites it in place, otherwise a new one starts, so the
history keeps one snapshot per window of changes and at most `keep` per character and kind.
"""
import hashlib
import json
import os
import sqlite3
from dataclasses import dataclass
from types import TracebackType
from typing import Any

from l2items.tracker import Delta, Kind, RecipeBook, SessionStart, Snapshot

SCHEMA_VERSION = 1
MERGE_WINDOW = 600.0
KEEP = 500
WINDOWS_KEEP = 7 * 24 * 3600.0  # whole inventory changes, for the craft counter of recipe goals

Row = tuple[int, int, bool, int]  # item id, enchant, equipped, count

_SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS characters (
    id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE, first_seen REAL NOT NULL, last_seen REAL NOT NULL);
CREATE TABLE IF NOT EXISTS snapshots (
    id INTEGER PRIMARY KEY, character_id INTEGER NOT NULL REFERENCES characters(id),
    kind TEXT NOT NULL CHECK (kind IN ('inventory', 'warehouse')),
    started_at REAL NOT NULL, updated_at REAL NOT NULL, digest TEXT NOT NULL, stale INTEGER NOT NULL DEFAULT 0);
CREATE INDEX IF NOT EXISTS snapshots_by_character ON snapshots (character_id, kind, id);
CREATE TABLE IF NOT EXISTS snapshot_items (
    snapshot_id INTEGER NOT NULL REFERENCES snapshots(id) ON DELETE CASCADE,
    item_id INTEGER NOT NULL, enchant INTEGER NOT NULL, equipped INTEGER NOT NULL, count INTEGER NOT NULL,
    PRIMARY KEY (snapshot_id, item_id, enchant, equipped)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS recipe_books (
    character_id INTEGER NOT NULL REFERENCES characters(id), dwarven INTEGER NOT NULL,
    recipe_ids TEXT NOT NULL, updated_at REAL NOT NULL, PRIMARY KEY (character_id, dwarven)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS sessions (
    id INTEGER PRIMARY KEY, character_id INTEGER NOT NULL REFERENCES characters(id),
    started_at REAL NOT NULL, last_at REAL NOT NULL);
CREATE INDEX IF NOT EXISTS sessions_by_character ON sessions (character_id, started_at);
CREATE TABLE IF NOT EXISTS ledger (
    character_id INTEGER NOT NULL REFERENCES characters(id), minute INTEGER NOT NULL, item_id INTEGER NOT NULL,
    gained INTEGER NOT NULL DEFAULT 0, spent INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (character_id, minute, item_id)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS windows (
    character_id INTEGER NOT NULL REFERENCES characters(id), at REAL NOT NULL, item_id INTEGER NOT NULL,
    change INTEGER NOT NULL);
CREATE INDEX IF NOT EXISTS windows_by_character ON windows (character_id, at);
"""


class StoreMissing(FileNotFoundError):
    """The database does not exist yet (nothing captured)."""


@dataclass(frozen=True)
class SnapshotRow:
    id: int
    started_at: float
    updated_at: float
    stale: bool
    items: tuple[Row, ...]

    @property
    def total(self) -> int:
        return sum(r[3] for r in self.items)


@dataclass(frozen=True)
class CharacterRow:
    name: str
    first_seen: float
    last_seen: float
    inventory_at: float | None
    warehouse_at: float | None
    stale: bool
    recipes_at: float | None = None


@dataclass(frozen=True)
class SessionRow:
    id: int
    started_at: float
    last_at: float  # last inventory change seen (a session has no explicit end: crashes and relogs just stop it)


Gain = tuple[int, int, int]  # item id, gained, spent (both >= 0)


@dataclass(frozen=True)
class LearnedRecipes:
    recipe_ids: frozenset[int]  # both books
    dwarven_at: float | None  # when each book was last seen (None: never opened while captured)
    common_at: float | None


def aggregate(snapshot: Snapshot) -> tuple[Row, ...]:
    acc: dict[tuple[int, int, bool], int] = {}
    for it in snapshot.items:
        key = (it.item_id, it.enchant, it.equipped)
        acc[key] = acc.get(key, 0) + it.count
    return tuple(sorted((k[0], k[1], k[2], v) for k, v in acc.items()))


def _digest(rows: tuple[Row, ...]) -> str:
    return hashlib.sha256(json.dumps(rows).encode()).hexdigest()


class Store:
    def __init__(self, path: str, readonly: bool = False, merge_window: float = MERGE_WINDOW,
                 keep: int = KEEP) -> None:
        self._merge_window = merge_window
        self._keep = keep
        if readonly:
            if not os.path.exists(path):
                raise StoreMissing(path)
            self._db = sqlite3.connect(f"file:{path}?mode=ro", uri=True, check_same_thread=False)
        else:
            parent = os.path.dirname(os.path.abspath(path))
            if not os.path.isdir(parent):
                os.makedirs(parent, mode=0o700)
            fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)  # private before SQLite writes anything
            os.close(fd)
            self._db = sqlite3.connect(path, timeout=10)
            self._db.execute("PRAGMA journal_mode=WAL")
            self._db.execute("PRAGMA foreign_keys=ON")
            with self._db:
                self._db.executescript(_SCHEMA)
                self._db.execute("INSERT OR IGNORE INTO meta VALUES ('schema_version', ?)", (str(SCHEMA_VERSION),))
                self._db.execute("INSERT OR IGNORE INTO meta VALUES ('revision', '0')")

    def __enter__(self) -> "Store":
        return self

    def __exit__(self, exc_type: type[BaseException] | None, exc: BaseException | None,
                 tb: TracebackType | None) -> None:
        self.close()

    def close(self) -> None:
        self._db.close()

    def _meta(self, key: str) -> str | None:
        row = self._db.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        return row[0] if row else None

    def _bump(self) -> None:
        self._db.execute("UPDATE meta SET value = CAST(value AS INTEGER) + 1 WHERE key = 'revision'")

    def revision(self) -> int:
        """Grows with every change of content or staleness: the web refetches when it moves."""
        return int(self._meta("revision") or 0)

    def _character_id(self, name: str, at: float) -> int:
        self._db.execute("INSERT INTO characters (name, first_seen, last_seen) VALUES (?, ?, ?) "
                         "ON CONFLICT(name) DO UPDATE SET last_seen = max(last_seen, excluded.last_seen)",
                         (name, at, at))
        return int(self._db.execute("SELECT id FROM characters WHERE name = ?", (name,)).fetchone()[0])

    def save(self, snapshot: Snapshot) -> bool:
        """Store a snapshot; True if the content changed."""
        rows = aggregate(snapshot)
        digest = _digest(rows)
        with self._db:
            cid = self._character_id(snapshot.character, snapshot.at)
            last = self._db.execute("SELECT id, started_at, digest, stale FROM snapshots WHERE character_id = ? "
                                    "AND kind = ? ORDER BY id DESC LIMIT 1", (cid, snapshot.kind)).fetchone()
            if last and last[2] == digest:
                self._db.execute("UPDATE snapshots SET updated_at = ?, stale = 0 WHERE id = ?", (snapshot.at, last[0]))
                if last[3]:
                    self._bump()
                return False
            if last and snapshot.at - last[1] < self._merge_window:
                sid = last[0]
                self._db.execute("UPDATE snapshots SET updated_at = ?, digest = ?, stale = 0 WHERE id = ?",
                                 (snapshot.at, digest, sid))
                self._db.execute("DELETE FROM snapshot_items WHERE snapshot_id = ?", (sid,))
            else:
                cur = self._db.execute("INSERT INTO snapshots (character_id, kind, started_at, updated_at, digest) "
                                       "VALUES (?, ?, ?, ?, ?)", (cid, snapshot.kind, snapshot.at, snapshot.at, digest))
                sid = int(cur.lastrowid or 0)
            self._db.executemany("INSERT INTO snapshot_items VALUES (?, ?, ?, ?, ?)",
                                 [(sid, r[0], r[1], int(r[2]), r[3]) for r in rows])
            self._db.execute("DELETE FROM snapshots WHERE character_id = ? AND kind = ? AND id NOT IN "
                             "(SELECT id FROM snapshots WHERE character_id = ? AND kind = ? ORDER BY id DESC LIMIT ?)",
                             (cid, snapshot.kind, cid, snapshot.kind, self._keep))
            self._bump()
        return True

    def save_recipe_book(self, book: RecipeBook) -> bool:
        """Store the learned recipes of one book; True if the set changed (the time always moves)."""
        ids = json.dumps(sorted(set(book.recipe_ids)))
        with self._db:
            cid = self._character_id(book.character, book.at)
            old = self._db.execute("SELECT recipe_ids FROM recipe_books WHERE character_id = ? AND dwarven = ?",
                                   (cid, int(book.dwarven))).fetchone()
            self._db.execute("INSERT INTO recipe_books VALUES (?, ?, ?, ?) ON CONFLICT(character_id, dwarven) "
                             "DO UPDATE SET recipe_ids = excluded.recipe_ids, updated_at = excluded.updated_at",
                             (cid, int(book.dwarven), ids, book.at))
            changed = old is None or old[0] != ids
            if changed:
                self._bump()
        return changed

    def start_session(self, event: SessionStart) -> None:
        with self._db:
            cid = self._character_id(event.character, event.at)
            self._db.execute("INSERT INTO sessions (character_id, started_at, last_at) VALUES (?, ?, ?)",
                             (cid, event.at, event.at))
            self._db.execute("DELETE FROM windows WHERE at < ?", (event.at - WINDOWS_KEEP,))
            self._bump()

    def record_delta(self, delta: Delta) -> None:
        """Add an inventory change to the per-minute ledger and to the change windows (kept a week), and stretch
        the character's latest session to it."""
        with self._db:
            cid = self._character_id(delta.character, delta.at)
            self._db.executemany("INSERT INTO windows VALUES (?, ?, ?, ?)",
                                 [(cid, delta.at, item_id, change) for item_id, change in delta.changes])
            minute = int(delta.at // 60)
            self._db.executemany(
                "INSERT INTO ledger VALUES (?, ?, ?, ?, ?) ON CONFLICT(character_id, minute, item_id) DO UPDATE SET "
                "gained = gained + excluded.gained, spent = spent + excluded.spent",
                [(cid, minute, item_id, max(change, 0), max(-change, 0)) for item_id, change in delta.changes])
            cur = self._db.execute("UPDATE sessions SET last_at = max(last_at, ?) WHERE id = (SELECT id FROM sessions "
                                   "WHERE character_id = ? AND started_at <= ? ORDER BY started_at DESC LIMIT 1)",
                                   (delta.at, cid, delta.at))
            if cur.rowcount == 0:
                self._db.execute("INSERT INTO sessions (character_id, started_at, last_at) VALUES (?, ?, ?)",
                                 (cid, delta.at, delta.at))
            self._bump()

    def sessions(self, character: str, limit: int = 100) -> list[SessionRow]:
        """Newest first."""
        try:
            rows = self._db.execute("SELECT s.id, s.started_at, s.last_at FROM sessions s JOIN characters c ON "
                                    "c.id = s.character_id WHERE c.name = ? ORDER BY s.started_at DESC LIMIT ?",
                                    (character, limit)).fetchall()
        except sqlite3.OperationalError:
            return []  # read-only open of a database the service has not upgraded yet
        return [SessionRow(*r) for r in rows]

    def gains(self, character: str, start: float, end: float) -> list[Gain]:
        """Gained and spent per item in [start, end), at minute resolution (the minute of `start` counts)."""
        try:
            rows = self._db.execute(
                "SELECT l.item_id, sum(l.gained), sum(l.spent) FROM ledger l JOIN characters c ON c.id = l.character_id "
                "WHERE c.name = ? AND l.minute >= ? AND l.minute <= ? GROUP BY l.item_id ORDER BY l.item_id",
                (character, int(start // 60), int((end - 1) // 60))).fetchall()
        except sqlite3.OperationalError:
            return []
        return [(int(i), int(g), int(sp)) for i, g, sp in rows]

    def windows(self, character: str, since: float) -> list[tuple[float, dict[int, int]]]:
        """Whole inventory changes (item id -> +gained / -spent) at or after `since`, oldest first."""
        try:
            rows = self._db.execute(
                "SELECT w.at, w.item_id, w.change FROM windows w JOIN characters c ON c.id = w.character_id "
                "WHERE c.name = ? AND w.at >= ? ORDER BY w.at, w.rowid", (character, since)).fetchall()
        except sqlite3.OperationalError:
            return []  # read-only open of a database the service has not upgraded yet
        out: list[tuple[float, dict[int, int]]] = []
        for at, item_id, change in rows:
            if not out or out[-1][0] != at:
                out.append((float(at), {}))
            out[-1][1][int(item_id)] = out[-1][1].get(int(item_id), 0) + int(change)
        return out

    def learned(self, character: str) -> LearnedRecipes:
        try:
            rows = self._db.execute("SELECT b.dwarven, b.recipe_ids, b.updated_at FROM recipe_books b JOIN characters c "
                                    "ON c.id = b.character_id WHERE c.name = ?", (character,)).fetchall()
        except sqlite3.OperationalError:
            rows = []  # read-only open of a database the service has not upgraded yet
        ids: set[int] = set()
        at: dict[bool, float] = {}
        for dwarven, raw, updated in rows:
            ids.update(json.loads(raw))
            at[bool(dwarven)] = updated
        return LearnedRecipes(frozenset(ids), at.get(True), at.get(False))

    def mark_stale(self, character: str) -> None:
        """The capture of this character lost packets: its latest snapshots may be old."""
        with self._db:
            self._db.execute("UPDATE snapshots SET stale = 1 WHERE id IN (SELECT max(s.id) FROM snapshots s "
                             "JOIN characters c ON c.id = s.character_id WHERE c.name = ? GROUP BY s.kind)",
                             (character,))
            self._bump()

    def set_capture_status(self, status: dict[str, Any]) -> None:
        with self._db:
            self._db.execute("INSERT INTO meta VALUES ('capture', ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                             (json.dumps(status),))

    def capture_status(self) -> dict[str, Any]:
        raw = self._meta("capture")
        return dict(json.loads(raw)) if raw else {}

    def _rows(self, sid: int) -> tuple[Row, ...]:
        return tuple((r[0], r[1], bool(r[2]), r[3]) for r in self._db.execute(
            "SELECT item_id, enchant, equipped, count FROM snapshot_items WHERE snapshot_id = ? "
            "ORDER BY item_id, enchant, equipped", (sid,)))

    def history(self, character: str, kind: Kind, limit: int = 50) -> list[SnapshotRow]:
        """Newest first."""
        found = self._db.execute(
            "SELECT s.id, s.started_at, s.updated_at, s.stale FROM snapshots s JOIN characters c "
            "ON c.id = s.character_id WHERE c.name = ? AND s.kind = ? ORDER BY s.id DESC LIMIT ?",
            (character, kind, limit)).fetchall()
        return [SnapshotRow(r[0], r[1], r[2], bool(r[3]), self._rows(r[0])) for r in found]

    def latest(self, character: str, kind: Kind) -> SnapshotRow | None:
        rows = self.history(character, kind, 1)
        return rows[0] if rows else None

    def characters(self) -> list[CharacterRow]:
        out = []
        for name, first, last in self._db.execute(
                "SELECT name, first_seen, last_seen FROM characters ORDER BY last_seen DESC, name").fetchall():
            inv, wh = self.latest(name, "inventory"), self.latest(name, "warehouse")
            book = self.learned(name)
            seen = [t for t in (book.dwarven_at, book.common_at) if t is not None]
            out.append(CharacterRow(name, first, last, inv.updated_at if inv else None,
                                    wh.updated_at if wh else None, any(s and s.stale for s in (inv, wh)),
                                    max(seen) if seen else None))
        return out
