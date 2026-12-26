"""JSON-ready views shared by the web and the CLI: store rows + catalog + calculator -> plain dicts. Pure."""
from collections.abc import Callable, Iterable
from datetime import date, datetime, time, timedelta, tzinfo
from typing import Any

from l2items import craft
from l2items.catalog import Catalog, Recipe
from l2items.store import CharacterRow, Gain, SessionRow, SnapshotRow

ADENA = 57
PERIOD_KINDS = ("session", "day", "week", "month")
PERIOD_COUNT = {"session": 50, "day": 60, "week": 26, "month": 24}

RECIPE_LIMIT = 60

Stock = dict[int, tuple[int, int]]  # item id -> (inventory, warehouse), materials only


def stock(inventory: SnapshotRow | None, warehouse: SnapshotRow | None) -> Stock:
    """Usable materials: not equipped and not enchanted (those are gear, not ingredients)."""
    out: dict[int, list[int]] = {}
    for k, snap in enumerate((inventory, warehouse)):
        for item_id, enchant, equipped, count in snap.items if snap else ():
            if not equipped and enchant == 0:
                out.setdefault(item_id, [0, 0])[k] += count
    return {i: (v[0], v[1]) for i, v in out.items()}


def holdings(st: Stock) -> dict[int, int]:
    return {i: a + b for i, (a, b) in st.items()}


def owned(cat: Catalog, st: Stock, learned: frozenset[int]) -> frozenset[int]:
    """Recipes the character can use: learned (recipe book) or whose recipe item it holds."""
    return craft.owned_recipes(cat, holdings(st)) | learned


def _snap_meta(snap: SnapshotRow | None) -> dict[str, Any] | None:
    return {"updated_at": snap.updated_at, "started_at": snap.started_at, "stale": snap.stale} if snap else None


def character(row: CharacterRow) -> dict[str, Any]:
    return {"name": row.name, "last_seen": row.last_seen, "inventory_at": row.inventory_at,
            "warehouse_at": row.warehouse_at, "stale": row.stale, "recipes_at": row.recipes_at}


def items(cat: Catalog | None, name: str, inventory: SnapshotRow | None,
          warehouse: SnapshotRow | None) -> dict[str, Any]:
    rows: dict[tuple[int, int, bool], dict[str, Any]] = {}
    for where, snap in (("inventory", inventory), ("warehouse", warehouse)):
        for item_id, enchant, equipped, count in snap.items if snap else ():
            info = cat.items.get(item_id) if cat else None
            row = rows.setdefault((item_id, enchant, equipped), {
                "id": item_id, "name": cat.name(item_id) if cat else f"#{item_id}",
                "type": info.type if info else None, "grade": info.grade if info else None,
                "etc": info.etc if info else None, "enchant": enchant, "equipped": equipped,
                "inventory": 0, "warehouse": 0})
            row[where] += count
    out = sorted(rows.values(), key=lambda r: (r["name"].lower(), r["enchant"]))
    for r in out:
        r["total"] = r["inventory"] + r["warehouse"]
    return {"character": name, "inventory": _snap_meta(inventory), "warehouse": _snap_meta(warehouse), "items": out}


def _recipe_summary(cat: Catalog, r: Recipe) -> dict[str, Any]:
    return {"id": r.id, "name": cat.name(r.product_id), "product_id": r.product_id, "product_count": r.product_count,
            "recipe_item": r.recipe_item_id, "recipe_name": cat.name(r.recipe_item_id), "rate": r.success_rate,
            "level": r.level, "mp": r.mp, "dwarven": r.dwarven,
            "ingredients": [{"id": i, "name": cat.name(i), "count": c} for i, c in r.ingredients]}


def recipes(cat: Catalog, st: Stock, query: str = "", scope: str = "mine",
            limit: int = RECIPE_LIMIT, learned: frozenset[int] = frozenset()) -> dict[str, Any]:
    """Recipes owned (scope 'mine') or the whole catalog ('all'), filtered by name, with what the stock allows."""
    hold = holdings(st)
    mine = owned(cat, st, learned)
    found: Iterable[Recipe] = cat.search_recipes(query)
    if scope == "mine":
        found = [r for r in found if r.id in mine]
    found = list(found)
    out = []
    for r in found[:limit]:
        row = _recipe_summary(cat, r)
        inv, wh = st.get(r.recipe_item_id, (0, 0))
        row["owned"] = r.id in mine
        row["learned"] = r.id in learned
        row["where"] = "learned" if r.id in learned else "inventory" if inv else "warehouse" if wh else None
        row["max_direct"] = craft.max_attempts(cat, r.id, hold, expand=False)
        row["max_expand"] = craft.max_attempts(cat, r.id, hold, expand=True, owned=mine, via=mine)
        out.append(row)
    return {"recipes": out, "total": len(found), "limit": limit}


def plan(cat: Catalog, st: Stock, recipe_id: int, n: int, mode: str, expand: bool,
         learned: frozenset[int] = frozenset()) -> dict[str, Any]:
    recipe = cat.recipes[recipe_id]
    attempts = craft.attempts_for(n, recipe.success_rate) if mode == "successes" else n
    hold = holdings(st)
    owned_ = owned(cat, st, learned)
    p = craft.plan(cat, recipe_id, attempts, hold, expand=expand, owned=owned_)

    def total(t: craft.Total) -> dict[str, Any]:
        inv, wh = st.get(t.item_id, (0, 0))
        return {"id": t.item_id, "name": cat.name(t.item_id), "need": t.need, "have": t.have, "missing": t.missing,
                "stock_inventory": inv, "stock_warehouse": wh}

    def node(n_: craft.Need) -> dict[str, Any]:
        out: dict[str, Any] = {"id": n_.item_id, "name": cat.name(n_.item_id), "need": n_.need, "have": n_.have,
                               "missing": n_.missing, "craft": None}
        if n_.craft:
            out["craft"] = {"recipe_id": n_.craft.recipe_id, "attempts": n_.craft.attempts, "owned": n_.craft.owned,
                            "children": [node(c) for c in n_.craft.children]}
        return out

    return {"recipe": dict(_recipe_summary(cat, recipe), owned=recipe.id in owned_, learned=recipe.id in learned),
            "mode": mode, "n": n,
            "attempts": attempts, "expected_products": p.expected_products, "mp": p.mp, "complete": p.complete,
            "expand": expand, "base": sorted((total(t) for t in p.base), key=lambda x: (-x["missing"], x["name"])),
            "intermediates": [total(t) for t in p.intermediates],
            "crafts": [{"recipe_id": c.recipe_id, "name": cat.name(cat.recipes[c.recipe_id].product_id),
                        "attempts": c.attempts, "owned": c.owned} for c in p.crafts],
            "tree": [node(x) for x in p.root]}


def _midnight(d: date, tz: tzinfo | None) -> float:
    """Start of a calendar day: local time (DST-aware) unless a zone is given."""
    return datetime.combine(d, time(), tz).timestamp()


def calendar_periods(kind: str, now: float, count: int, tz: tzinfo | None = None) -> list[tuple[float, float]]:
    """The last `count` days, weeks (from Monday) or months up to the one holding `now`, newest first."""
    today = datetime.fromtimestamp(now, tz).date()
    out: list[tuple[date, date]] = []
    if kind == "day":
        out = [(today - timedelta(k), today - timedelta(k - 1)) for k in range(count)]
    elif kind == "week":
        monday = today - timedelta(today.weekday())
        out = [(monday - timedelta(7 * k), monday - timedelta(7 * (k - 1))) for k in range(count)]
    elif kind == "month":
        y, m = today.year, today.month
        for _ in range(count):
            ny, nm = (y + 1, 1) if m == 12 else (y, m + 1)
            out.append((date(y, m, 1), date(ny, nm, 1)))
            y, m = (y - 1, 12) if m == 1 else (y, m - 1)
    else:
        raise ValueError(kind)
    return [(_midnight(a, tz), _midnight(b, tz)) for a, b in out]


def active_time(sessions: list[SessionRow], start: float, end: float) -> float:
    """Seconds of play inside [start, end): sessions run from their start to their last inventory change."""
    return sum(max(0.0, min(end, s.last_at) - max(start, s.started_at)) for s in sessions)


def _summary(cat: Catalog | None, rows: list[Gain]) -> dict[str, Any]:
    adena = next(((g, sp) for i, g, sp in rows if i == ADENA), (0, 0))
    top = sorted((r for r in rows if r[0] != ADENA and r[1] > 0), key=lambda r: -r[1])[:3]
    return {"adena": adena[0] - adena[1], "gained": sum(1 for r in rows if r[1] > 0),
            "spent": sum(1 for r in rows if r[2] > 0),
            "top": [{"name": cat.name(i) if cat else f"#{i}", "count": g} for i, g, _ in top]}


def periods(cat: Catalog | None, kind: str, sessions: list[SessionRow], gains: Callable[[float, float], list[Gain]],
            now: float, tz: tzinfo | None = None) -> dict[str, Any]:
    """Sessions or calendar periods with activity, newest first, each with its adena and what came in."""
    spans: list[tuple[float, float, float]] = []
    if kind == "session":
        spans = [(s.started_at, s.last_at + 1, s.last_at - s.started_at) for s in sessions[:PERIOD_COUNT[kind]]]
    elif sessions:
        first = min(s.started_at for s in sessions)
        for a, b in calendar_periods(kind, now, PERIOD_COUNT[kind], tz):
            if b <= first:
                break
            spans.append((a, b, active_time(sessions, a, b)))
    out = []
    for a, b, active in spans:
        rows = gains(a, b)
        if rows or active > 0:
            out.append(dict(_summary(cat, rows), start=a, end=b, active=active))
    return {"kind": kind, "periods": out}


def gains(cat: Catalog | None, rows: list[Gain], start: float, end: float, active: float) -> dict[str, Any]:
    """What came in and went out per item in a range, adena first, then by amount gained; rates per hour played."""
    hours = active / 3600 if active >= 60 else None
    ordered = sorted(rows, key=lambda r: (r[0] != ADENA, -r[1], cat.name(r[0]).lower() if cat else ""))
    items = []
    for item_id, gained, spent in ordered:
        info = cat.items.get(item_id) if cat else None
        net = gained - spent
        items.append({"id": item_id, "name": cat.name(item_id) if cat else f"#{item_id}",
                      "type": info.type if info else None, "etc": info.etc if info else None,
                      "gained": gained, "spent": spent, "net": net,
                      "per_hour": round(net / hours, 2) if hours else None})
    adena = next((r for r in items if r["id"] == ADENA), None)
    return {"start": start, "end": end, "active": active, "items": items,
            "adena": {k: adena[k] if adena else 0 for k in ("gained", "spent", "net")} |
                     {"per_hour": adena["per_hour"] if adena else None}}
