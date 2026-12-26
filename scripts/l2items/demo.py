"""Invented data to see and test the app without the game: a small catalog and two made-up characters.

Never real character data (rule 3b). `python3 -m l2items demo --dir DIR` writes DIR/l2items.db and
DIR/catalog.json; `serve --dir DIR` then shows them. Used by the web tests and by scripts/dev/browser_check.py.
"""
import json
import os
from typing import Any

from l2items import catalog
from l2items.protocol import Item
from l2items.store import Store
from l2items import watch
from l2items.tracker import Delta, RecipeBook, SessionStart, Snapshot

_ITEMS = [
    (57, "Adena", "etcitem", None), (5001, "Mineral de prueba", "etcitem", "material"),
    (5002, "Tallo de prueba", "etcitem", "material"), (5003, "Hilo de prueba", "etcitem", "material"),
    (5004, "Lingote de prueba", "etcitem", "material"), (5005, "Gema de prueba", "etcitem", "material"),
    (5006, "Hoja de prueba", "etcitem", "material"), (5007, "Empuñadura de prueba", "etcitem", "material"),
    (6001, "Espada de prueba", "weapon", None), (6002, "Escudo de prueba", "armor", None),
    (7001, "Receta: Espada de prueba (60%)", "etcitem", "recipe"),
    (7002, "Receta: Espada de prueba (100%)", "etcitem", "recipe"),
    (7003, "Receta: Lingote de prueba", "etcitem", "recipe"),
    (7004, "Receta: Hoja de prueba", "etcitem", "recipe"),
    (7005, "Receta: Empuñadura de prueba", "etcitem", "recipe"),
    (7006, "Receta: Escudo de prueba", "etcitem", "recipe"),
]
_RECIPES = [
    # id, recipe item, product, count, rate, mp, ingredients
    (1, 7001, 6001, 1, 60, 150, [(5006, 2), (5007, 1), (5005, 1)]),
    (2, 7002, 6001, 1, 100, 200, [(5006, 3), (5007, 1), (5005, 2)]),
    (3, 7003, 5004, 1, 100, 30, [(5001, 4), (5003, 2)]),
    (4, 7004, 5006, 2, 100, 60, [(5004, 3), (5002, 5)]),
    (5, 7005, 5007, 1, 100, 40, [(5002, 10), (5003, 5)]),
    (6, 7006, 6002, 1, 70, 120, [(5004, 8), (5005, 1), (5003, 20)]),
]
CHARACTERS = ("Demoenano", "Demoelfa")


def catalog_dict() -> dict[str, Any]:
    return {"format": catalog.FORMAT, "source": {"repo": "demo", "commit": "0" * 40, "license": "-"},
            "items": [{"id": i, "name": n, "type": t, "grade": "none", "etc": e, "stack": t == "etcitem"}
                      for i, n, t, e in _ITEMS],
            "recipes": [{"id": r, "recipe": ri, "product": p, "product_count": c, "rate": rate, "level": 1,
                         "mp": mp, "dwarven": True, "ingredients": [list(x) for x in ing]}
                        for r, ri, p, c, rate, mp, ing in _RECIPES]}


def _items(rows: list[tuple[int, int]], start: int, equipped: tuple[int, ...] = ()) -> tuple[Item, ...]:
    return tuple(Item(i, c, 0, i in equipped, start + k) for k, (i, c) in enumerate(rows))


def seed(directory: str, now: float) -> tuple[str, str]:
    """Write the demo database and catalog; returns their paths."""
    os.makedirs(directory, mode=0o700, exist_ok=True)
    cat_path = os.path.join(directory, "catalog.json")
    with open(cat_path, "w", encoding="utf-8") as f:
        json.dump(catalog_dict(), f, ensure_ascii=False)
    db_path = os.path.join(directory, "l2items.db")
    watch.add(os.path.join(directory, "watch.json"), None, ["5005"])  # demo: the gem is watched
    with Store(db_path) as st:
        st.save(Snapshot(CHARACTERS[0], "inventory", _items(
            [(57, 1_250_000), (5001, 37), (5002, 64), (5003, 18), (5004, 2), (5005, 1), (6001, 1), (7001, 1),
             (7003, 1), (7005, 1)], 1, equipped=(6001,)), now - 7200))
        st.save(Snapshot(CHARACTERS[0], "inventory", _items(
            [(57, 1_312_500), (5001, 52), (5002, 70), (5003, 25), (5004, 2), (5005, 1), (6001, 1), (7001, 1),
             (7003, 1), (7005, 1)], 1, equipped=(6001,)), now - 60))
        st.save(Snapshot(CHARACTERS[0], "warehouse", _items(
            [(57, 5_000_000), (5001, 200), (5003, 40), (5005, 3), (7004, 1), (7006, 1)], 100), now - 3600))
        st.save(Snapshot(CHARACTERS[1], "inventory", _items(
            [(57, 80_000), (5002, 12), (6002, 1)], 200, equipped=(6002,)), now - 86400))
        st.mark_stale(CHARACTERS[1])
        st.save_recipe_book(RecipeBook(CHARACTERS[0], True, (2,), now - 1800))  # learned: its item is gone
        h = 3600.0
        st.start_session(SessionStart(CHARACTERS[0], now - 26 * h))  # yesterday: 2 h
        st.record_delta(Delta(CHARACTERS[0], now - 25.5 * h, ((57, 120_000), (5001, 12))))
        st.record_delta(Delta(CHARACTERS[0], now - 24 * h, ((5002, 2),)))
        st.start_session(SessionStart(CHARACTERS[0], now - 2 * h))  # today: 1.5 h
        st.record_delta(Delta(CHARACTERS[0], now - 1.5 * h, ((57, 250_000), (5001, 30))))
        st.record_delta(Delta(CHARACTERS[0], now - 1 * h, ((57, -20_000), (5002, 6))))
        st.record_delta(Delta(CHARACTERS[0], now - 0.5 * h, ((5005, 1),)))
        st.set_capture_status({"capturing": False, "demo": True, "updated_at": now})
    return db_path, cat_path
