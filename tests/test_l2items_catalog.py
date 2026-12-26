#!/usr/bin/env python3
"""scripts/l2items/catalog.py: compact item/recipe catalog built from a pinned public source (never in git)."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # tests/: l2items_fixtures, launcher_tree
import hashlib  # noqa: E402
import json  # noqa: E402
import re  # noqa: E402
import tempfile  # noqa: E402
import unittest  # noqa: E402

import l2items_fixtures  # noqa: F401
from l2items import catalog, demo  # noqa: E402
from l2items.catalog import from_dict  # noqa: E402

UP_ITEMS = [
    {"id": 1864, "name": "Stem", "type": "etcitem", "grade": "none", "etcItemType": "material", "isStackable": True,
     "weight": 2, "price": 10, "iconName": "etc_branch_i00"},
    {"id": 1869, "name": "Iron Ore", "type": "etcitem", "grade": "none", "etcItemType": "material",
     "isStackable": True},
    {"id": 17, "name": "Wooden Arrow", "type": "etcitem", "grade": "none", "etcItemType": "arrow",
     "isStackable": True},
    {"id": 1666, "name": "Recipe: Wooden Arrow", "type": "etcitem", "grade": "none", "etcItemType": "recipe"},
    {"id": 1, "name": "Short Sword", "type": "weapon", "grade": "none", "etcItemType": None, "isStackable": None},
]
UP_RECIPES = [{"id": 1, "recipeItemId": 1666, "productItemId": 17, "productCount": 500,
               "ingredients": [{"itemId": 1864, "count": 4}, {"itemId": 1869, "count": 2}],
               "successRate": 100, "level": 1, "mpConsume": 30, "isDwarven": True}]


def raw(obj):
    return json.dumps(obj).encode()


class TestBuild(unittest.TestCase):
    def test_compact_has_what_the_app_needs(self):
        data = catalog.build_compact(UP_ITEMS, UP_RECIPES, {"repo": "x"})
        cat = catalog.from_dict(data)
        self.assertEqual(cat.name(1864), "Stem")
        self.assertEqual(cat.name(99999), "#99999")
        self.assertEqual(cat.items[1].type, "weapon")
        self.assertEqual(cat.items[1666].etc, "recipe")
        r = cat.recipes[1]
        self.assertEqual((r.recipe_item_id, r.product_id, r.product_count, r.success_rate, r.mp, r.dwarven),
                         (1666, 17, 500, 100, 30, True))
        self.assertEqual(r.ingredients, ((1864, 4), (1869, 2)))
        self.assertEqual(cat.recipe_by_item(1666).id, 1)
        self.assertEqual([x.id for x in cat.recipes_for_product(17)], [1])
        self.assertEqual(data["source"], {"repo": "x"})

    def test_invalid_entries_are_refused(self):
        bad = dict(UP_RECIPES[0], successRate=0)
        with self.assertRaises(catalog.CatalogError):
            catalog.build_compact(UP_ITEMS, [bad], {})
        with self.assertRaises(catalog.CatalogError):
            catalog.from_dict({"format": 99, "items": [], "recipes": []})

    def test_a_recipe_never_consumes_its_own_scroll(self):
        # half the upstream recipes list their recipe item as an ingredient; crafting does not use it up
        data = demo.catalog_dict()
        r = data["recipes"][0]
        r["ingredients"] = [[r["recipe"], 1]] + r["ingredients"]
        rec = from_dict(data).recipes[r["id"]]
        self.assertNotIn(r["recipe"], [i for i, _ in rec.ingredients])
        self.assertEqual(len(rec.ingredients), len(r["ingredients"]) - 1)

    def test_search(self):
        cat = catalog.from_dict(catalog.build_compact(UP_ITEMS, UP_RECIPES, {}))
        self.assertEqual([r.id for r in cat.search_recipes("wooden")], [1])
        self.assertEqual([r.id for r in cat.search_recipes("arrow WOOD")], [1])
        self.assertEqual(cat.search_recipes("sword"), [])


class TestFetch(unittest.TestCase):
    def test_pin_is_a_commit_and_hashes(self):
        self.assertRegex(catalog.SOURCE["commit"], r"^[0-9a-f]{40}$")
        for path, sha in catalog.SOURCE["files"].values():
            self.assertTrue(re.fullmatch(r"[0-9a-f]{64}", sha), path)
            self.assertIn(catalog.SOURCE["commit"], catalog.url(path))

    def fake(self, items_bytes, recipes_bytes):
        files = {catalog.url(catalog.SOURCE["files"]["items"][0]): items_bytes,
                 catalog.url(catalog.SOURCE["files"]["recipes"][0]): recipes_bytes}
        return lambda u: files[u]

    def test_fetch_verifies_sha256_before_writing(self):
        source = dict(catalog.SOURCE, files={"items": ("i.json", hashlib.sha256(raw(UP_ITEMS)).hexdigest()),
                                            "recipes": ("r.json", "0" * 64)})
        with tempfile.TemporaryDirectory() as tmp:
            dest = os.path.join(tmp, "catalog.json")
            files = {catalog.url("i.json", source): raw(UP_ITEMS), catalog.url("r.json", source): raw(UP_RECIPES)}
            with self.assertRaises(catalog.CatalogError):
                catalog.fetch(dest, files.__getitem__, source)
            self.assertFalse(os.path.exists(dest))

    def test_fetch_writes_a_loadable_catalog(self):
        source = dict(catalog.SOURCE, files={"items": ("i.json", hashlib.sha256(raw(UP_ITEMS)).hexdigest()),
                                            "recipes": ("r.json", hashlib.sha256(raw(UP_RECIPES)).hexdigest())})
        with tempfile.TemporaryDirectory() as tmp:
            dest = os.path.join(tmp, "l2items", "catalog.json")
            files = {catalog.url("i.json", source): raw(UP_ITEMS), catalog.url("r.json", source): raw(UP_RECIPES)}
            catalog.fetch(dest, files.__getitem__, source)
            cat = catalog.load(dest)
            self.assertEqual(cat.name(17), "Wooden Arrow")
            self.assertEqual(cat.source["commit"], source["commit"])


class TestOverrides(unittest.TestCase):
    def test_server_specific_recipes_replace_or_add(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = os.path.join(tmp, "catalog.json")
            over = os.path.join(tmp, "overrides.json")
            with open(base, "w") as f:
                json.dump(catalog.build_compact(UP_ITEMS, UP_RECIPES, {}), f)
            with open(over, "w") as f:
                json.dump({"items": [{"id": 90001, "name": "Custom Gem", "type": "etcitem"}],
                           "recipes": [{"id": 1, "recipe": 1666, "product": 17, "product_count": 1000, "rate": 100,
                                        "level": 1, "mp": 30, "dwarven": True, "ingredients": [[1864, 4]]},
                                       {"id": 900, "recipe": 1666, "product": 90001, "product_count": 1,
                                        "rate": 70, "level": 5, "mp": 100, "dwarven": True,
                                        "ingredients": [[1869, 10]]}]}, f)
            cat = catalog.load(base, over)
        self.assertEqual(cat.recipes[1].product_count, 1000)
        self.assertEqual(cat.recipes[1].ingredients, ((1864, 4),))
        self.assertEqual(cat.name(90001), "Custom Gem")
        self.assertEqual(cat.recipes[900].success_rate, 70)

    def test_missing_catalog_is_a_clear_error(self):
        with self.assertRaises(catalog.CatalogMissing):
            catalog.load("/nonexistent/catalog.json")


if __name__ == "__main__":
    unittest.main()
