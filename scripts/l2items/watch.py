"""Watched items, recipe goals and drop detection: what the player wants to hear about when it comes in.

The list lives in data/l2items/watch.json ({"items": [ids], "goals": [...]}, 0600, never in git), edited from the
terminal (`l2_ctl.sh items watch`) or from the web (POST /api/watch, the web's only write). A goal is "N attempts (or
successes) of a recipe for a character": its base materials count as watched and each alert says what is still
missing. DropWatcher reads the l2items database read-only and reports gains since it started; the MSN bridge turns
them into AlarmWnd toasts (contact "Botín").
"""
import json
import os
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass, replace

from typing import Any

from l2items import craft, views
from l2items.catalog import Catalog, Recipe
from l2items.store import Store, StoreMissing
from l2paths import atomic_write_bytes


class WatchError(ValueError):
    """Unreadable watch file, or a name that matches no item or several."""


MODES = ("attempts", "successes")
MAX_N = 100_000


@dataclass(frozen=True)
class Goal:
    character: str
    recipe_id: int
    n: int
    mode: str = "attempts"
    expand: bool = True
    since: float = 0.0  # crafts are counted from here (the goal's creation); 0 in files older than the counter
    adj_tried: int = 0  # corrections by hand (web), added to what the capture detected
    adj_made: int = 0

    def check(self) -> "Goal":
        if not self.character or not 0 < len(self.character) <= 32:
            raise WatchError("objetivo sin personaje")
        if not 0 < self.n <= MAX_N or self.mode not in MODES or self.recipe_id <= 0:
            raise WatchError(f"objetivo no válido: {self}")
        return self


@dataclass(frozen=True)
class Watchlist:
    items: frozenset[int]
    goals: tuple[Goal, ...]


def load(path: str) -> Watchlist:
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except FileNotFoundError:
        return Watchlist(frozenset(), ())
    except (OSError, ValueError) as exc:
        raise WatchError(f"{path}: {exc}") from None
    items = data.get("items") if isinstance(data, dict) else None
    if not isinstance(items, list) or not all(isinstance(i, int) and i > 0 for i in items):
        raise WatchError(f"{path}: se esperaba {{\"items\": [ids], \"goals\": [...]}}")
    try:
        goals = tuple(Goal(str(g["character"]), int(g["recipe"]), int(g["n"]), str(g.get("mode", "attempts")),
                           bool(g.get("expand", True)), float(g.get("since", 0.0)), int(g.get("adj_tried", 0)),
                           int(g.get("adj_made", 0))).check()
                      for g in data.get("goals", []))
    except (KeyError, TypeError, ValueError, AttributeError) as exc:
        raise WatchError(f"{path}: objetivo mal formado ({exc})") from None
    return Watchlist(frozenset(items), goals)


def _save(path: str, items: Iterable[int], goals: Iterable[Goal]) -> None:
    data = {"items": sorted(set(items)),
            "goals": [{"character": g.character, "recipe": g.recipe_id, "n": g.n, "mode": g.mode, "expand": g.expand,
                       "since": g.since, "adj_tried": g.adj_tried, "adj_made": g.adj_made} for g in goals]}
    atomic_write_bytes(path, (json.dumps(data, ensure_ascii=False) + "\n").encode(), mode=0o600)


def resolve(cat: Catalog | None, query: str) -> int:
    """An item id from an id or a name (exact, case ignored; else the only one containing it)."""
    q = query.strip()
    if q.isdigit() and int(q) > 0:
        return int(q)
    if cat is None:
        raise WatchError(f"sin catálogo: usa el id del objeto en lugar de «{q}»")
    low = q.lower()
    exact = [i.id for i in cat.items.values() if i.name.lower() == low]
    found = exact or [i.id for i in cat.items.values() if low in i.name.lower()]
    if len(found) == 1:
        return found[0]
    if not found:
        raise WatchError(f"ningún objeto se llama «{q}»")
    names = "; ".join(f"{cat.name(i)} ({i})" for i in sorted(found)[:8])
    raise WatchError(f"«{q}» es ambiguo: {names}{' …' if len(found) > 8 else ''}")


def add(path: str, cat: Catalog | None, queries: list[str]) -> list[int]:
    ids = [resolve(cat, q) for q in queries]  # all resolved before anything is written
    cur = load(path)
    _save(path, cur.items | set(ids), cur.goals)
    return ids


def remove(path: str, cat: Catalog | None, queries: list[str]) -> list[int]:
    ids = [resolve(cat, q) for q in queries]
    cur = load(path)
    _save(path, cur.items - set(ids), cur.goals)
    return ids


def set_goal(path: str, goal: Goal, now: Callable[[], float] = time.time, cat: Catalog | None = None,
             st: Store | None = None) -> None:
    """Add a goal, replacing the one for the same character and recipe.

    A replaced goal (another N or mode) keeps its count (start and corrections), so what was crafted still counts;
    a new goal, or one set again after it finished (known with `cat` and `st`), starts now from zero.
    """
    goal.check()
    cur = load(path)
    old = next((g for g in cur.goals if (g.character, g.recipe_id) == (goal.character, goal.recipe_id)), None)
    if old is not None and cat is not None and st is not None and old.recipe_id in cat.recipes:
        if finished(old, *_corrected(old, crafted(cat, st, [old])[(old.character, old.recipe_id)])):
            old = None
    goal = replace(goal, since=old.since, adj_tried=old.adj_tried, adj_made=old.adj_made) if old is not None \
        else replace(goal, since=now(), adj_tried=0, adj_made=0)
    keep = [g for g in cur.goals if (g.character, g.recipe_id) != (goal.character, goal.recipe_id)]
    _save(path, cur.items, keep + [goal])


def adjust_goal(path: str, cat: Catalog, st: Store, character: str, recipe_id: int, tried: int, made: int) -> bool:
    """Correct a goal's count by one step (web: "+ fallo" = (1, 0), "+ éxito" = (1, 1), "- intento" = (-1, 0)).

    The correction is kept against what the capture detected now, so the totals never go below 0, never show more
    made than tried, and an undo never hides attempts detected later. False when there is no such goal."""
    if tried not in (-1, 0, 1) or made not in (-1, 0, 1):
        raise WatchError("se corrige de uno en uno")
    cur = load(path)
    goal = next((g for g in cur.goals if (g.character, g.recipe_id) == (character, recipe_id)), None)
    if goal is None:
        return False
    det_t, det_m = crafted(cat, st, [goal])[(character, recipe_id)] if recipe_id in cat.recipes else (0, 0)
    total_t = max(det_t + goal.adj_tried + tried, 0)
    total_m = min(max(det_m + goal.adj_made + made, 0), total_t)
    fixed = replace(goal, adj_tried=total_t - det_t, adj_made=total_m - det_m)
    _save(path, cur.items, [fixed if g is goal else g for g in cur.goals])
    return True


def remove_goal(path: str, character: str, recipe_id: int) -> bool:
    cur = load(path)
    keep = [g for g in cur.goals if (g.character, g.recipe_id) != (character, recipe_id)]
    if len(keep) == len(cur.goals):
        return False
    _save(path, cur.items, keep)
    return True


def crafted(cat: Catalog, st: Store, goals: Iterable[Goal]) -> dict[tuple[str, int], tuple[int, int]]:
    """(attempts, successes) of each goal since it was set, from the character's whole inventory changes.

    The goals of one character are counted together (craft.count_crafts), each over the changes after its start,
    so an attempt of one goal's recipe never counts for another made of some of the same materials.
    """
    out: dict[tuple[str, int], tuple[int, int]] = {}
    by_char: dict[str, list[Goal]] = {}
    for g in goals:
        out[(g.character, g.recipe_id)] = (0, 0)
        if g.recipe_id in cat.recipes and _can_craft(st, g.character, cat.recipes[g.recipe_id]):
            by_char.setdefault(g.character, []).append(g)
    for ch, mine in by_char.items():
        for at, window in st.windows(ch, min(g.since for g in mine)):
            live = [g for g in mine if g.since <= at]
            counts = craft.count_crafts([cat.recipes[g.recipe_id] for g in live], [window])
            for g in live:
                a, s = out[(ch, g.recipe_id)]
                da, ds = counts[g.recipe_id]
                out[(ch, g.recipe_id)] = (a + da, s + ds)
    return out


def _can_craft(st: Store, character: str, recipe: Recipe) -> bool:
    """False only when the character's book for this recipe was seen without it: then a kit that went out (a trade,
    the warehouse) was no attempt. A book never opened while captured gives the benefit of the doubt."""
    learned = st.learned(character)
    seen = learned.dwarven_at if recipe.dwarven else learned.common_at
    return seen is None or recipe.id in learned.recipe_ids


def finished(goal: Goal, tried: int, made: int) -> bool:
    """N attempts: done at the first success or with every attempt spent. N successes: done with N made."""
    if goal.mode == "successes":
        return made >= goal.n
    return made >= 1 or tried >= goal.n


def progress(cat: Catalog, st: Store, goal: Goal, made: tuple[int, int] = (0, 0)) -> dict[str, Any]:
    """A goal for its character now: what was crafted (tried / made) and the base materials of what is left."""
    tried, ok = made
    done = finished(goal, tried, ok)
    left = max(goal.n - (ok if goal.mode == "successes" else tried), 0)
    head = {"character": goal.character, "recipe": goal.recipe_id, "n": goal.n, "mode": goal.mode,
            "expand": goal.expand, "since": goal.since, "tried": tried, "made": ok, "finished": done, "left": left}
    if done or left == 0:
        recipe = cat.recipes[goal.recipe_id]
        return {**head, "name": cat.name(recipe.product_id), "attempts": 0, "complete": True, "covered": 1.0,
                "materials": []}
    stock = views.stock(st.latest(goal.character, "inventory"), st.latest(goal.character, "warehouse"))
    p = views.plan(cat, stock, goal.recipe_id, left, goal.mode, goal.expand, st.learned(goal.character).recipe_ids)
    need = sum(m["need"] for m in p["base"])
    covered = sum(min(m["have"], m["need"]) for m in p["base"])
    return {**head, "name": p["recipe"]["name"], "attempts": p["attempts"], "complete": p["complete"],
            "covered": covered / need if need else 1.0,
            "materials": [{k: m[k] for k in ("id", "name", "need", "have", "missing")} for m in p["base"]]}


def progress_all(cat: Catalog, st: Store, goals: Iterable[Goal]) -> list[dict[str, Any]]:
    """progress() of each goal (with a recipe in the catalog and an inventory of its character), crafts counted once."""
    goals = [g for g in goals if g.recipe_id in cat.recipes]
    counts = crafted(cat, st, goals)
    return [progress(cat, st, g, _corrected(g, counts[(g.character, g.recipe_id)])) for g in goals]


def _corrected(goal: Goal, detected: tuple[int, int]) -> tuple[int, int]:
    tried = max(detected[0] + goal.adj_tried, 0)
    return tried, min(max(detected[1] + goal.adj_made, 0), tried)


def tally(p: dict[str, Any]) -> str:
    """What a goal crafted so far, for a 28-character contact name."""
    if p["mode"] == "successes":
        text = f"{p['made']}/{p['n']} creados, {p['tried']} gastados"
    else:
        text = f"{p['made']} creado{'' if p['made'] == 1 else 's'}, {p['tried']}/{p['n']} gastados"
    return ("[X] " if p["finished"] else "") + text


def prune_finished(path: str, cat: Catalog, st: Store) -> list[Goal]:
    """Take the finished goals out of the list (at service start: they stay visible until the next session)."""
    cur = load(path)
    counts = crafted(cat, st, cur.goals)
    gone = [g for g in cur.goals
            if g.recipe_id in cat.recipes and finished(g, *_corrected(g, counts[(g.character, g.recipe_id)]))]
    if gone:
        _save(path, cur.items, [g for g in cur.goals if g not in gone])
    return gone


@dataclass(frozen=True)
class Drop:
    character: str
    item_id: int
    name: str
    count: int

    def toast(self) -> str:
        return f"Botin: {self.name}" + (f" x{self.count}" if self.count > 1 else "")


@dataclass(frozen=True)
class GoalDrop:
    character: str
    item_id: int
    name: str
    count: int
    missing: int

    def toast(self) -> str:
        return f"{self.name} x{self.count}: " + (f"faltan {self.missing}" if self.missing else "ya tienes todo")


@dataclass(frozen=True)
class GoalReady:
    character: str
    product: str
    n: int
    mode: str

    def toast(self) -> str:
        return f"Listo: {self.product} ({self.n} {'exitos' if self.mode == 'successes' else 'intentos'})"


Alert = Drop | GoalDrop | GoalReady


class DropWatcher:
    """Gains of watched items (and of recipe-goal materials) since it was created; each one reported once."""

    def __init__(self, db_path: str, watch_path: str, catalog: Callable[[], Catalog | None],
                 clock: Callable[[], float] = time.time) -> None:
        self._db, self._watch, self._catalog, self._clock = db_path, watch_path, catalog, clock
        self._since = clock()
        self._seen: dict[tuple[str, int], int] = {}
        self._complete: dict[tuple[str, int], bool] = {}
        self._lines: tuple[float, list[str]] | None = None

    def _list(self) -> Watchlist:
        try:
            return load(self._watch)
        except WatchError:
            return Watchlist(frozenset(), ())

    def label(self) -> str:
        """Short ASCII summary for the MSN contact name."""
        wl = self._list()
        parts = [f"{len(wl.items)} objeto{'' if len(wl.items) == 1 else 's'}"] if wl.items else []
        parts += [f"{len(wl.goals)} receta{'' if len(wl.goals) == 1 else 's'}"] if wl.goals else []
        return "Botin: " + (", ".join(parts) if parts else "nada vigilado")

    def lines(self, max_age: float = 2.0) -> list[str]:
        """Lines for the Messenger contacts, for the character playing now.

        Per goal: its product, then the tally ("0 creados, 3/5 gastados"; "[X] ..." once finished), then one
        "[ ] 8 Mineral" per material still missing for what is left, by name (a covered material drops out). Then
        each watched item with what it gained since the watcher started ("Mineral +3"). Cached for max_age seconds,
        because every contact asks in the same tick.
        """
        now = self._clock()
        if self._lines is not None and now - self._lines[0] < max_age:
            return self._lines[1]
        self._lines = (now, self._read_lines(now))
        return self._lines[1]

    def _read_lines(self, now: float) -> list[str]:
        wl = self._list()
        if not (wl.items or wl.goals) or not os.path.exists(self._db):
            return []
        try:
            st = Store(self._db, readonly=True)
        except StoreMissing:
            return []
        cat = self._catalog()
        out: list[str] = []
        with st:
            chars = st.characters()
            if not chars:
                return []
            ch = max(chars, key=lambda c: c.last_seen).name
            mine = [g for g in wl.goals if g.character == ch]
            if cat is not None and mine and st.latest(ch, "inventory"):
                for p in progress_all(cat, st, mine):
                    out += [p["name"], tally(p)]
                    out += [f"[ ] {m['missing']} {m['name']}"  # only what is missing, by name: nothing jumps around
                            for m in sorted(p["materials"], key=lambda m: m["name"].lower()) if m["missing"] > 0]
            gained = {i: g for i, g, _s in st.gains(ch, self._since, now + 60)}
            for item_id in sorted(wl.items):
                name = cat.name(item_id) if cat else f"#{item_id}"
                out.append(f"{name} +{gained.get(item_id, 0)}")
        return out

    def poll(self) -> list[Alert]:
        wl = self._list()
        if not (wl.items or wl.goals) or not os.path.exists(self._db):
            return []
        try:
            st = Store(self._db, readonly=True)
        except StoreMissing:
            return []
        cat = self._catalog()
        out: list[Alert] = []
        with st:
            live = [g for g in wl.goals if cat is not None and st.latest(g.character, "inventory")]
            goals = list(zip([g for g in live if cat is not None and g.recipe_id in cat.recipes],
                             progress_all(cat, st, live) if cat is not None else []))
            for ch in st.characters():
                if ch.last_seen < self._since:
                    continue
                mine = [(g, p) for g, p in goals if g.character == ch.name]
                for item_id, gained, _spent in st.gains(ch.name, self._since, self._clock() + 60):
                    before = self._seen.get((ch.name, item_id), 0)
                    self._seen[(ch.name, item_id)] = gained
                    if gained <= before:
                        continue
                    name = cat.name(item_id) if cat else f"#{item_id}"
                    material = next((m for _g, p in mine for m in p["materials"] if m["id"] == item_id), None)
                    if material is not None:
                        out.append(GoalDrop(ch.name, item_id, name, gained - before, material["missing"]))
                    elif item_id in wl.items:
                        out.append(Drop(ch.name, item_id, name, gained - before))
            for g, p in goals:
                key = (g.character, g.recipe_id)
                ready = p["complete"] and not p["finished"]  # materials in for what is left: time to craft
                if ready and self._complete.get(key) is False:
                    out.append(GoalReady(g.character, p["name"], g.n, g.mode))
                self._complete[key] = ready
        return out
