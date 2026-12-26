#!/usr/bin/env python3
"""scripts/l2items/craft.py: what N attempts (or N successes) of a recipe need, have and miss."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # tests/: l2items_fixtures, launcher_tree
import unittest  # noqa: E402

import l2items_fixtures  # noqa: F401
from l2items import catalog, craft  # noqa: E402

# Invented catalog: a sword from blades and a handle; blades from ore (two recipes, 60 % and 100 %), the handle
# from stems. Item ids are made up (rule 3b).
ITEMS = [{"id": i, "name": n, "type": "etcitem"} for i, n in
         ((1, "Sword"), (2, "Blade"), (3, "Handle"), (4, "Ore"), (5, "Stem"), (6, "Gem"),
          (101, "Recipe: Sword"), (102, "Recipe: Blade 60"), (103, "Recipe: Blade 100"), (104, "Recipe: Handle"),
          (105, "Recipe: Loop A"), (106, "Recipe: Loop B"), (7, "Loop A"), (8, "Loop B"))]


def recipe(rid, item, product, ingredients, rate=100, count=1, mp=10):
    return {"id": rid, "recipe": item, "product": product, "product_count": count, "rate": rate, "level": 1,
            "mp": mp, "dwarven": True, "ingredients": [list(x) for x in ingredients]}


RECIPES = [recipe(1, 101, 1, [(2, 2), (3, 1), (6, 1)], rate=50, mp=100),
           recipe(2, 102, 2, [(4, 5)], rate=60),
           recipe(3, 103, 2, [(4, 10)], rate=100),
           recipe(4, 104, 3, [(5, 3)], count=2),
           recipe(5, 105, 7, [(8, 1)]), recipe(6, 106, 8, [(7, 1)])]
CAT = catalog.from_dict({"format": catalog.FORMAT, "source": {}, "items": ITEMS, "recipes": RECIPES})


def base(plan):
    return {t.item_id: (t.need, t.have, t.missing) for t in plan.base}


class TestAttempts(unittest.TestCase):
    def test_attempts_for_successes(self):
        self.assertEqual(craft.attempts_for(1, 100), 1)
        self.assertEqual(craft.attempts_for(3, 50), 6)
        self.assertEqual(craft.attempts_for(10, 60), 17)  # ceil(16.67)


class TestPlan(unittest.TestCase):
    def test_direct_needs_without_expansion(self):
        plan = craft.plan(CAT, 1, attempts=3, holdings={2: 4, 6: 10}, expand=False)
        self.assertEqual(base(plan), {2: (6, 4, 2), 3: (3, 0, 3), 6: (3, 3, 0)})
        self.assertEqual(plan.mp, 300)
        self.assertFalse(plan.complete)
        self.assertEqual(plan.crafts, ())
        self.assertAlmostEqual(plan.expected_products, 1.5)

    def test_expansion_uses_the_best_recipe_and_stock_first(self):
        # 2 attempts: 4 blades (have 1 -> craft 3 with the 100 % recipe: 30 ore), 2 handles (have 0 -> one
        # craft gives 2: 3 stems), 2 gems
        plan = craft.plan(CAT, 1, attempts=2, holdings={2: 1, 4: 12, 5: 3, 6: 2}, expand=True)
        self.assertEqual(base(plan), {4: (30, 12, 18), 5: (3, 3, 0), 6: (2, 2, 0)})
        self.assertEqual([(c.recipe_id, c.attempts) for c in plan.crafts], [(3, 3), (4, 1)])
        blade = plan.root[0]
        self.assertEqual((blade.item_id, blade.need, blade.have, blade.missing), (2, 4, 1, 0))
        self.assertEqual(blade.craft.recipe_id, 3)
        self.assertEqual(plan.mp, 2 * 100 + 3 * 10 + 1 * 10)

    def test_owned_recipe_is_preferred_for_intermediates(self):
        plan = craft.plan(CAT, 1, attempts=1, holdings={}, expand=True, owned=frozenset({2}))
        self.assertEqual(plan.root[0].craft.recipe_id, 2)
        self.assertEqual(plan.root[0].craft.attempts, 4)  # 2 blades at 60 %: ceil(2 / 0.6)
        self.assertTrue(plan.root[0].craft.owned)

    def test_shared_stock_is_not_counted_twice(self):
        cat = catalog.from_dict({"format": catalog.FORMAT, "source": {}, "items": ITEMS, "recipes": [
            recipe(10, 101, 1, [(2, 1), (4, 5)]), recipe(3, 103, 2, [(4, 10)])]})
        plan = craft.plan(cat, 10, attempts=1, holdings={4: 12}, expand=True)
        self.assertEqual(base(plan), {4: (15, 12, 3)})

    def test_leftovers_of_one_craft_serve_a_later_branch(self):
        # a blade craft gives 2: the sword takes 1, the spare one covers the blade the handle needs (no 2nd craft)
        cat = catalog.from_dict({"format": catalog.FORMAT, "source": {}, "items": ITEMS, "recipes": [
            recipe(20, 101, 1, [(2, 1), (3, 1)]), recipe(21, 103, 2, [(4, 10)], count=2),
            recipe(22, 104, 3, [(2, 1)])]})
        plan = craft.plan(cat, 20, attempts=1, holdings={4: 10}, expand=True)
        self.assertEqual([(c.recipe_id, c.attempts) for c in plan.crafts], [(21, 1), (22, 1)])
        self.assertEqual(base(plan), {4: (10, 10, 0), 2: (1, 1, 0)})
        self.assertEqual({t.item_id: (t.need, t.have, t.missing) for t in plan.intermediates},
                         {2: (1, 0, 1), 3: (1, 0, 1)})
        self.assertTrue(plan.complete)

    def test_an_intermediate_crafted_in_two_branches_adds_up(self):
        cat = catalog.from_dict({"format": catalog.FORMAT, "source": {}, "items": ITEMS, "recipes": [
            recipe(20, 101, 1, [(2, 1), (3, 1)]), recipe(21, 103, 2, [(4, 10)]), recipe(22, 104, 3, [(2, 3)])]})
        plan = craft.plan(cat, 20, attempts=1, holdings={2: 1, 4: 15}, expand=True)
        # the sword's blade comes from stock; the handle needs 3 more and gets none: 3 crafts, 30 ore
        self.assertEqual({t.item_id: (t.need, t.have, t.missing) for t in plan.intermediates},
                         {2: (3, 0, 3), 3: (1, 0, 1)})
        self.assertEqual(base(plan), {2: (1, 1, 0), 4: (30, 15, 15)})

    def test_expected_products_count_the_product_amount(self):
        self.assertAlmostEqual(craft.plan(CAT, 4, attempts=3, holdings={}).expected_products, 6.0)
        self.assertAlmostEqual(craft.plan(CAT, 2, attempts=5, holdings={}).expected_products, 3.0)

    def test_attempts_are_bounded(self):
        craft.plan(CAT, 4, attempts=craft.MAX_ATTEMPTS, holdings={})
        with self.assertRaises(ValueError):
            craft.plan(CAT, 4, attempts=craft.MAX_ATTEMPTS + 1, holdings={})

    def test_plans_are_immutable(self):
        plan = craft.plan(CAT, 4, attempts=1, holdings={})
        for obj in (plan, plan.root[0], plan.base[0]):
            with self.assertRaises(AttributeError):
                obj.item_id = 0  # type: ignore[misc]

    def test_via_limits_expansion(self):
        plan = craft.plan(CAT, 1, attempts=1, holdings={}, expand=True, via=frozenset({4}))
        self.assertEqual(plan.root[0].craft, None)  # no blade recipe allowed
        self.assertEqual(plan.root[1].craft.recipe_id, 4)

    def test_cycles_stop(self):
        plan = craft.plan(CAT, 5, attempts=1, holdings={}, expand=True)
        self.assertEqual(base(plan), {7: (1, 0, 1)})

    def test_complete_when_nothing_is_missing(self):
        plan = craft.plan(CAT, 4, attempts=2, holdings={5: 6}, expand=True)
        self.assertTrue(plan.complete)

    def test_unknown_recipe(self):
        with self.assertRaises(KeyError):
            craft.plan(CAT, 999, attempts=1, holdings={})
        with self.assertRaises(ValueError):
            craft.plan(CAT, 1, attempts=0, holdings={})


class TestMax(unittest.TestCase):
    def test_max_attempts_direct_and_expanded(self):
        hold = {2: 4, 3: 3, 6: 10, 4: 20}
        self.assertEqual(craft.max_attempts(CAT, 1, hold, expand=False), 2)
        self.assertEqual(craft.max_attempts(CAT, 1, hold, expand=True), 3)  # 2 more blades from 20 ore
        self.assertEqual(craft.max_attempts(CAT, 1, {}, expand=True), 0)

    def test_max_attempts_edges(self):
        self.assertEqual(craft.max_attempts(CAT, 1, {2: 2, 3: 1, 6: 1}, expand=False), 1)  # exactly one
        self.assertEqual(craft.max_attempts(CAT, 1, {2: 7, 3: 9, 6: 9}, expand=False), 3)  # not a power of two
        self.assertEqual(craft.max_attempts(CAT, 4, {5: 3 * craft.MAX_ATTEMPTS + 100}, expand=False),
                         craft.MAX_ATTEMPTS)  # capped
        self.assertEqual(craft.max_attempts(CAT, 4, {5: 3 * craft.MAX_ATTEMPTS - 1}, expand=False),
                         craft.MAX_ATTEMPTS - 1)

    def test_owned_recipes_from_holdings(self):
        self.assertEqual(craft.owned_recipes(CAT, {101: 1, 103: 2, 4: 50}), frozenset({1, 3}))


class TestCountCrafts(unittest.TestCase):
    # recipe 1: Sword = 2 Blade + 1 Handle + 1 Gem at 50 %; recipe 4: 2 Handles from 3 Stems
    def count(self, windows, recipes=(1, 4)):
        return craft.count_crafts([CAT.recipes[r] for r in recipes], windows)

    def test_one_window_per_attempt_success_and_failure(self):
        windows = [{2: -2, 3: -1, 6: -1, 1: 1},  # success: the sword comes in
                   {2: -2, 3: -1, 6: -1}]  # failure: materials gone, nothing in
        self.assertEqual(self.count(windows)[1], (2, 1))

    def test_several_attempts_in_one_window(self):
        self.assertEqual(self.count([{2: -6, 3: -3, 6: -3, 1: 1}])[1], (3, 1))

    def test_unrelated_spending_of_one_ingredient_is_not_an_attempt(self):
        self.assertEqual(self.count([{2: -5}, {6: -10, 4: -3}])[1], (0, 0))  # selling blades, gems
        # extra spending on top of an attempt is ignored: still one attempt
        self.assertEqual(self.count([{2: -3, 3: -1, 6: -4}])[1], (1, 0))

    def test_gains_and_hunting_never_count(self):
        self.assertEqual(self.count([{2: 4, 6: 1}, {57: -300}, {1: 1}])[1], (0, 0))  # a bought sword is no craft

    def test_successes_are_capped_by_attempts_and_use_the_product_amount(self):
        self.assertEqual(self.count([{2: -2, 3: -1, 6: -1, 1: 3}])[1], (1, 1))  # 2 more swords bought meanwhile
        self.assertEqual(self.count([{5: -6, 3: 4}])[4], (2, 2))  # 2 handles per success
        self.assertEqual(self.count([{5: -6, 3: 2}])[4], (2, 1))

    def test_a_bigger_recipe_is_explained_first(self):
        # recipe 9 needs only gems; an attempt of the sword spends a gem too and must not count as recipe 9
        cat = catalog.from_dict({"format": catalog.FORMAT, "source": {}, "items": ITEMS, "recipes": RECIPES + [
            recipe(9, 105, 7, [(6, 1)])]})
        got = craft.count_crafts([cat.recipes[9], cat.recipes[1]], [{2: -2, 3: -1, 6: -1}])
        self.assertEqual((got[1], got[9]), ((1, 0), (0, 0)))
        got = craft.count_crafts([cat.recipes[9], cat.recipes[1]], [{2: -2, 3: -1, 6: -2, 7: 1}])
        self.assertEqual((got[1], got[9]), ((1, 0), (1, 1)))  # one gem left over: one attempt of 9, a success

    def test_no_windows_no_recipes(self):
        self.assertEqual(self.count([]), {1: (0, 0), 4: (0, 0)})
        self.assertEqual(craft.count_crafts([], [{2: -2}]), {})


if __name__ == "__main__":
    unittest.main()
