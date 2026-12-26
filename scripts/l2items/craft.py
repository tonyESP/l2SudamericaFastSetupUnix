"""Craft calculator: what N attempts of a recipe need, what the stock covers and what is missing.

In Interlude a failed attempt still consumes the materials, so needs scale with attempts; N successes need
ceil(N * 100 / rate) attempts on average. With `expand`, a missing ingredient that some recipe produces is planned
as an intermediate craft (the player's own recipe first, then the highest success rate, then the lowest id),
recursively, sharing one stock pool so the same material is never counted twice. Pure: catalog + numbers in.
"""
import math
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass

from l2items.catalog import Catalog, Recipe

MAX_ATTEMPTS = 1_000_000


@dataclass(frozen=True)
class CraftStep:
    recipe_id: int
    attempts: int
    owned: bool
    children: tuple["Need", ...]


@dataclass(frozen=True)
class Need:
    item_id: int
    need: int
    have: int  # covered by the stock
    missing: int  # neither in stock nor planned as a craft
    craft: CraftStep | None = None


@dataclass(frozen=True)
class Total:
    item_id: int
    need: int
    have: int
    missing: int


@dataclass(frozen=True)
class Plan:
    recipe_id: int
    attempts: int
    expected_products: float
    mp: int
    root: tuple[Need, ...]
    base: tuple[Total, ...]  # leaves: materials taken from stock or still to get
    intermediates: tuple[Total, ...]  # crafted items: `missing` is the amount to craft
    crafts: tuple[CraftStep, ...]  # every intermediate craft, depth first

    @property
    def complete(self) -> bool:
        return all(t.missing == 0 for t in self.base)


def attempts_for(successes: int, rate: int) -> int:
    """Attempts that give `successes` on average at `rate` percent."""
    return math.ceil(successes * 100 / rate)


def owned_recipes(catalog: Catalog, holdings: Mapping[int, int]) -> frozenset[int]:
    """Recipe ids whose recipe item is in the stock (learned recipes are not visible: spec §8)."""
    return frozenset(r.id for r in catalog.recipes.values() if holdings.get(r.recipe_item_id, 0) > 0)


def _best(catalog: Catalog, item_id: int, owned: frozenset[int], via: frozenset[int] | None) -> Recipe | None:
    options = [r for r in catalog.recipes_for_product(item_id) if via is None or r.id in via]
    if not options:
        return None
    return min(options, key=lambda r: (r.id not in owned, -r.success_rate, r.id))


class _Planner:
    def __init__(self, catalog: Catalog, holdings: Mapping[int, int], expand: bool, owned: frozenset[int],
                 via: frozenset[int] | None) -> None:
        self.catalog = catalog
        self.pool = {k: v for k, v in holdings.items() if v > 0}
        self.expand = expand
        self.owned = owned
        self.via = via
        self.mp = 0
        self.crafts: list[CraftStep] = []

    def ingredients(self, recipe: Recipe, attempts: int, stack: frozenset[int]) -> tuple[Need, ...]:
        self.mp += recipe.mp * attempts
        return tuple(self.need(item, count * attempts, stack) for item, count in recipe.ingredients)

    def need(self, item: int, amount: int, stack: frozenset[int]) -> Need:
        have = min(self.pool.get(item, 0), amount)
        self.pool[item] = self.pool.get(item, 0) - have
        missing = amount - have
        if missing and self.expand and item not in stack:
            recipe = _best(self.catalog, item, self.owned, self.via)
            if recipe is not None:
                attempts = math.ceil(missing * 100 / (recipe.product_count * recipe.success_rate))
                step_index = len(self.crafts)
                self.crafts.append(CraftStep(recipe.id, attempts, recipe.id in self.owned, ()))
                children = self.ingredients(recipe, attempts, stack | {item})
                step = CraftStep(recipe.id, attempts, recipe.id in self.owned, children)
                self.crafts[step_index] = step
                surplus = attempts * recipe.product_count * recipe.success_rate // 100 - missing
                if surplus > 0:
                    self.pool[item] = self.pool.get(item, 0) + surplus  # expected leftovers serve later branches
                return Need(item, amount, have, 0, step)
        return Need(item, amount, have, missing)


def _totals(nodes: tuple[Need, ...]) -> tuple[tuple[Total, ...], tuple[Total, ...]]:
    base: dict[int, list[int]] = {}
    mids: dict[int, list[int]] = {}

    def walk(ns: tuple[Need, ...]) -> None:
        for n in ns:
            if n.craft is None:
                acc = base.setdefault(n.item_id, [0, 0, 0])
                acc[0], acc[1], acc[2] = acc[0] + n.need, acc[1] + n.have, acc[2] + n.missing
            else:
                acc = mids.setdefault(n.item_id, [0, 0, 0])
                acc[0], acc[1], acc[2] = acc[0] + n.need, acc[1] + n.have, acc[2] + n.need - n.have
                walk(n.craft.children)

    walk(nodes)

    def pack(d: dict[int, list[int]]) -> tuple[Total, ...]:
        return tuple(Total(k, *v) for k, v in d.items())
    return pack(base), pack(mids)


def plan(catalog: Catalog, recipe_id: int, attempts: int, holdings: Mapping[int, int], expand: bool = True,
         owned: frozenset[int] = frozenset(), via: frozenset[int] | None = None) -> Plan:
    """The plan for `attempts` attempts of a recipe. `owned`: the player's recipe ids (preferred for intermediates);
    `via`: the only recipe ids allowed for intermediates (None: any recipe of the catalog)."""
    recipe = catalog.recipes[recipe_id]
    if not 1 <= attempts <= MAX_ATTEMPTS:
        raise ValueError(f"intentos fuera de rango: {attempts}")
    planner = _Planner(catalog, holdings, expand, owned, via)
    root = planner.ingredients(recipe, attempts, frozenset({recipe.product_id}))
    base, mids = _totals(root)
    return Plan(recipe_id, attempts, attempts * recipe.product_count * recipe.success_rate / 100, planner.mp, root,
                base, mids, tuple(planner.crafts))


def max_attempts(catalog: Catalog, recipe_id: int, holdings: Mapping[int, int], expand: bool = False,
                 owned: frozenset[int] = frozenset(), via: frozenset[int] | None = None) -> int:
    """The most attempts the stock covers with nothing missing (0 if not even one)."""
    def ok(n: int) -> bool:
        return plan(catalog, recipe_id, n, holdings, expand, owned, via).complete
    if not ok(1):
        return 0
    lo, hi = 1, 2
    while hi <= MAX_ATTEMPTS and ok(hi):
        lo, hi = hi, hi * 2
    hi = min(hi, MAX_ATTEMPTS + 1)
    while hi - lo > 1:
        mid = (lo + hi) // 2
        if ok(mid):
            lo = mid
        else:
            hi = mid
    return lo


def count_crafts(recipes: Sequence[Recipe], windows: Iterable[Mapping[int, int]]) -> dict[int, tuple[int, int]]:
    """(attempts, successes) per recipe id, read from inventory changes (item id -> +gained / -spent per window).

    Every attempt, failed or not, spends all the ingredients at once and in proportion, so a window holds k attempts
    of a recipe when each ingredient went down by at least k times its amount; spending that breaks the proportion
    (selling one material) is no attempt. Successes are the product that came in, in product_count units, never more
    than k. Recipes with more ingredients explain a window first and what they spent is taken out, so an attempt of a
    big recipe never also counts for a smaller one made of some of its ingredients.
    """
    order = sorted(recipes, key=lambda r: (-len(r.ingredients), r.id))
    needs = {r.id: _amounts(r) for r in order}
    out = {r.id: (0, 0) for r in order}
    for window in windows:
        spent = {i: -c for i, c in window.items() if c < 0}
        gained = {i: c for i, c in window.items() if c > 0}
        for r in order:
            k = min(spent.get(i, 0) // amount for i, amount in needs[r.id].items())
            if k <= 0:
                continue
            ok = min(k, gained.get(r.product_id, 0) // r.product_count)
            for i, amount in needs[r.id].items():
                spent[i] -= k * amount
            gained[r.product_id] = gained.get(r.product_id, 0) - ok * r.product_count
            attempts, successes = out[r.id]
            out[r.id] = (attempts + k, successes + ok)
    return out


def _amounts(recipe: Recipe) -> dict[int, int]:
    amounts: dict[int, int] = {}
    for item_id, count in recipe.ingredients:
        amounts[item_id] = amounts.get(item_id, 0) + count
    return amounts
