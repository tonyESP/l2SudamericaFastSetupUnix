"""Item names and recipes of Interlude: a compact catalog generated locally from a pinned public source.

Source: cuteshaun/lineage2-api (MIT), whose Interlude items and recipes come from the aCis datapack. Downloaded at
a fixed commit, SHA-256 checked before anything is written (docs/architecture/STANDARDS.md §4), reduced to what
the app needs and written to data/l2items/catalog.json (never in git). Server-specific recipes go in an optional
overrides file with the same compact format, merged by id.
"""
import hashlib
import json
import os
import urllib.request
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from l2paths import atomic_write_bytes

FORMAT = 1
SOURCE: dict[str, Any] = {
    "repo": "cuteshaun/lineage2-api",
    "commit": "43ca46ceb8bc468260c7cb6fb63d53ee1187d6a4",
    "license": "MIT",
    "files": {
        "items": ("data/generated/interlude/items.json",
                  "f952588ff18e06a8728605d4ff5d30a0a876a77414ee1ac4160f47a7bf1fa14c"),
        "recipes": ("data/generated/interlude/recipes.json",
                    "9d66660e23a42b715d5048ae6133bdca11eea5435e975edef101f13f06b080e2"),
    },
}
MAX_DOWNLOAD = 64 * 1024 * 1024


class CatalogError(ValueError):
    """The catalog or its source is not what was expected."""


class CatalogMissing(FileNotFoundError):
    """No catalog yet: `l2_ctl.sh items catalog` builds it."""


@dataclass(frozen=True)
class ItemInfo:
    id: int
    name: str
    type: str = "etcitem"
    grade: str = "none"
    etc: str | None = None
    stack: bool = False


@dataclass(frozen=True)
class Recipe:
    id: int
    recipe_item_id: int
    product_id: int
    product_count: int
    ingredients: tuple[tuple[int, int], ...]
    success_rate: int
    level: int
    mp: int
    dwarven: bool


@dataclass(frozen=True)
class Catalog:
    items: Mapping[int, ItemInfo]
    recipes: Mapping[int, Recipe]
    source: Mapping[str, Any]

    def name(self, item_id: int) -> str:
        info = self.items.get(item_id)
        return info.name if info else f"#{item_id}"

    def recipe_by_item(self, recipe_item_id: int) -> Recipe | None:
        return next((r for r in self.recipes.values() if r.recipe_item_id == recipe_item_id), None)

    def recipes_for_product(self, item_id: int) -> list[Recipe]:
        return sorted((r for r in self.recipes.values() if r.product_id == item_id), key=lambda r: r.id)

    def search_recipes(self, query: str) -> list[Recipe]:
        """Recipes whose product or recipe name holds every word of the query, case ignored."""
        words = query.lower().split()
        out = []
        for r in self.recipes.values():
            text = f"{self.name(r.product_id)} {self.name(r.recipe_item_id)}".lower()
            if all(w in text for w in words):
                out.append(r)
        return sorted(out, key=lambda r: (self.name(r.product_id), r.success_rate, r.id))


def _int(value: Any, what: str, minimum: int = 0) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or value < minimum:
        raise CatalogError(f"{what}: {value!r}")
    return value


def _recipe(d: Mapping[str, Any]) -> Recipe:
    rid = _int(d.get("id"), "receta")
    scroll = _int(d.get("recipe"), f"receta {rid}: objeto")
    # upstream lists the recipe scroll as an ingredient in half its recipes; crafting never uses it up
    ingredients = tuple((_int(i, f"receta {rid}: ingrediente"), _int(c, f"receta {rid}: cantidad", 1))
                        for i, c in d.get("ingredients", []) if i != scroll)
    if not ingredients:
        raise CatalogError(f"receta {rid}: sin ingredientes")
    rate = _int(d.get("rate"), f"receta {rid}: éxito", 1)
    if rate > 100:
        raise CatalogError(f"receta {rid}: éxito {rate}")
    return Recipe(rid, _int(d.get("recipe"), f"receta {rid}: objeto"), _int(d.get("product"), f"receta {rid}: producto"),
                  _int(d.get("product_count"), f"receta {rid}: cantidad", 1), ingredients, rate,
                  _int(d.get("level", 0), f"receta {rid}: nivel"), _int(d.get("mp", 0), f"receta {rid}: MP"),
                  bool(d.get("dwarven", True)))


def _item(d: Mapping[str, Any]) -> ItemInfo:
    iid = _int(d.get("id"), "objeto")
    name = d.get("name")
    if not isinstance(name, str) or not name:
        raise CatalogError(f"objeto {iid}: sin nombre")
    return ItemInfo(iid, name, str(d.get("type") or "etcitem"), str(d.get("grade") or "none"),
                    d.get("etc") if isinstance(d.get("etc"), str) else None, bool(d.get("stack")))


def build_compact(items: list[dict[str, Any]], recipes: list[dict[str, Any]],
                  source: Mapping[str, Any]) -> dict[str, Any]:
    """Upstream JSON (lineage2-api format) -> compact catalog dict, validated."""
    out_items = [{"id": d["id"], "name": d["name"], "type": d.get("type"), "grade": d.get("grade"),
                  "etc": d.get("etcItemType"), "stack": bool(d.get("isStackable"))} for d in items]
    out_recipes = [{"id": d["id"], "recipe": d["recipeItemId"], "product": d["productItemId"],
                    "product_count": d["productCount"], "rate": d["successRate"], "level": d.get("level", 0),
                    "mp": d.get("mpConsume", 0), "dwarven": bool(d.get("isDwarven")),
                    "ingredients": [[i["itemId"], i["count"]] for i in d["ingredients"]]} for d in recipes]
    data = {"format": FORMAT, "source": dict(source), "items": out_items, "recipes": out_recipes}
    from_dict(data)  # validate before anything is written
    return data


def from_dict(data: Mapping[str, Any], overrides: Mapping[str, Any] | None = None) -> Catalog:
    if data.get("format") != FORMAT:
        raise CatalogError(f"formato de catálogo {data.get('format')!r}, se esperaba {FORMAT}")
    items = {i.id: i for i in map(_item, data.get("items", []))}
    recipes = {r.id: r for r in map(_recipe, data.get("recipes", []))}
    if overrides:
        items.update({i.id: i for i in map(_item, overrides.get("items", []))})
        recipes.update({r.id: r for r in map(_recipe, overrides.get("recipes", []))})
    return Catalog(items, recipes, dict(data.get("source", {})))


def load(path: str, overrides_path: str | None = None) -> Catalog:
    if not os.path.isfile(path):
        raise CatalogMissing(path)
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    overrides = None
    if overrides_path and os.path.isfile(overrides_path):
        with open(overrides_path, encoding="utf-8") as f:
            overrides = json.load(f)
    return from_dict(data, overrides)


def url(path: str, source: Mapping[str, Any] = SOURCE) -> str:
    return f"https://raw.githubusercontent.com/{source['repo']}/{source['commit']}/{path}"


def http_get(address: str) -> bytes:
    if not address.startswith("https://"):
        raise CatalogError(f"solo https: {address}")
    with urllib.request.urlopen(address, timeout=60) as resp:  # noqa: S310 (https only, pinned commit + SHA-256)
        data = resp.read(MAX_DOWNLOAD + 1)
    if len(data) > MAX_DOWNLOAD:
        raise CatalogError(f"descarga demasiado grande: {address}")
    return bytes(data)


def fetch(dest: str, get: Callable[[str], bytes] = http_get, source: Mapping[str, Any] = SOURCE) -> Catalog:
    """Download the pinned source, check every SHA-256, build and atomically write the compact catalog."""
    raw: dict[str, Any] = {}
    for key, (path, sha) in source["files"].items():
        data = get(url(path, source))
        got = hashlib.sha256(data).hexdigest()
        if got != sha:
            raise CatalogError(f"SHA-256 de {path}: {got}, se esperaba {sha}")
        raw[key] = json.loads(data)
    meta = {"repo": source["repo"], "commit": source["commit"], "license": source["license"]}
    compact = build_compact(raw["items"], raw["recipes"], meta)
    os.makedirs(os.path.dirname(os.path.abspath(dest)), exist_ok=True)
    atomic_write_bytes(dest, json.dumps(compact, ensure_ascii=False, separators=(",", ":")).encode(), 0o644)
    return from_dict(compact)
