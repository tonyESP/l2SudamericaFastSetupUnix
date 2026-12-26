#!/usr/bin/env python3
"""scripts/l2items/store.py: SQLite (WAL) snapshots per character with bounded history, read-only for the web."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # tests/: l2items_fixtures, launcher_tree
import sqlite3  # noqa: E402
import tempfile  # noqa: E402
import unittest  # noqa: E402

import l2items_fixtures  # noqa: F401  (puts scripts/ on sys.path)
from l2items import store  # noqa: E402
from l2items.protocol import Item  # noqa: E402
from l2items.tracker import Delta, RecipeBook, SessionStart, Snapshot  # noqa: E402


def snap(char, kind, items, at):
    return Snapshot(char, kind, tuple(Item(i, c, e, q, o) for i, c, e, q, o in items), at)


class TestStore(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "sub", "l2items.db")

    def tearDown(self):
        self.tmp.cleanup()

    def test_rows_are_aggregated_and_read_back(self):
        with store.Store(self.path) as st:
            self.assertTrue(st.save(snap("Inventado", "inventory",
                                         [(57, 100, 0, False, 1), (2378, 1, 4, True, 2),
                                          (1864, 3, 0, False, 3), (1864, 2, 0, False, 4)], 10.0)))
        with store.Store(self.path, readonly=True) as st:
            latest = st.latest("Inventado", "inventory")
            self.assertEqual(latest.items, ((57, 0, False, 100), (1864, 0, False, 5), (2378, 4, True, 1)))
            self.assertEqual((latest.started_at, latest.updated_at, latest.stale), (10.0, 10.0, False))
            self.assertIsNone(st.latest("Inventado", "warehouse"))
            self.assertEqual([c.name for c in st.characters()], ["Inventado"])

    def test_same_content_only_touches_the_time(self):
        with store.Store(self.path) as st:
            st.save(snap("A", "inventory", [(57, 1, 0, False, 1)], 10.0))
            rev = st.revision()
            self.assertFalse(st.save(snap("A", "inventory", [(57, 1, 0, False, 9)], 20.0)))
            self.assertEqual(st.latest("A", "inventory").updated_at, 20.0)
            self.assertEqual(st.revision(), rev)
            self.assertEqual(len(st.history("A", "inventory")), 1)

    def test_changes_within_the_merge_window_update_in_place(self):
        with store.Store(self.path, merge_window=600) as st:
            st.save(snap("A", "inventory", [(57, 1, 0, False, 1)], 0.0))
            st.save(snap("A", "inventory", [(57, 2, 0, False, 1)], 300.0))
            self.assertEqual(len(st.history("A", "inventory")), 1)
            st.save(snap("A", "inventory", [(57, 3, 0, False, 1)], 700.0))
            hist = st.history("A", "inventory")
            self.assertEqual([h.total for h in hist], [3, 2])  # newest first
            self.assertEqual(st.latest("A", "inventory").items, ((57, 0, False, 3),))

    def test_history_is_bounded(self):
        with store.Store(self.path, merge_window=0, keep=3) as st:
            for n in range(6):
                st.save(snap("A", "warehouse", [(57, n + 1, 0, False, 1)], float(n)))
            self.assertEqual([h.total for h in st.history("A", "warehouse")], [6, 5, 4])
            rows = st._db.execute("SELECT COUNT(*) FROM snapshot_items").fetchone()[0]
            self.assertEqual(rows, 3)

    def test_stale_flag_until_the_next_fresh_snapshot(self):
        with store.Store(self.path) as st:
            st.save(snap("A", "inventory", [(57, 1, 0, False, 1)], 0.0))
            st.save(snap("A", "warehouse", [(57, 1, 0, False, 1)], 0.0))
            st.mark_stale("A")
            self.assertTrue(st.latest("A", "inventory").stale)
            self.assertTrue(st.characters()[0].stale)
            st.save(snap("A", "inventory", [(57, 1, 0, False, 1)], 5.0))
            self.assertFalse(st.latest("A", "inventory").stale)
            self.assertTrue(st.latest("A", "warehouse").stale)

    def test_recipe_books_per_character_and_book(self):
        with store.Store(self.path) as st:
            self.assertEqual(st.learned("Inventado"), store.LearnedRecipes(frozenset(), None, None))
            r0 = st.revision()
            self.assertTrue(st.save_recipe_book(RecipeBook("Inventado", True, (3, 17), 10.0)))
            self.assertFalse(st.save_recipe_book(RecipeBook("Inventado", True, (17, 3), 20.0)))  # same set
            self.assertTrue(st.save_recipe_book(RecipeBook("Inventado", False, (9,), 30.0)))
            self.assertGreater(st.revision(), r0)
        with store.Store(self.path, readonly=True) as st:
            self.assertEqual(st.learned("Inventado"), store.LearnedRecipes(frozenset({3, 17, 9}), 20.0, 30.0))
            self.assertEqual(st.learned("Otro"), store.LearnedRecipes(frozenset(), None, None))
            self.assertEqual(st.characters()[0].recipes_at, 30.0)

    def test_a_database_from_before_the_recipe_book_still_opens(self):
        db = sqlite3.connect(self.path if os.makedirs(os.path.dirname(self.path)) is None else self.path)
        db.executescript(store._SCHEMA.split("CREATE TABLE IF NOT EXISTS recipe_books")[0])
        db.close()
        with store.Store(self.path) as st:
            self.assertTrue(st.save_recipe_book(RecipeBook("Inventado", True, (3,), 1.0)))

    def test_gains_are_summed_per_item_over_any_time_range(self):
        with store.Store(self.path) as st:
            st.start_session(SessionStart("Inventado", 1000.0))
            r0 = st.revision()
            st.record_delta(Delta("Inventado", 1010.0, ((57, 500), (1835, -40))))
            st.record_delta(Delta("Inventado", 1030.0, ((57, -100), (1835, -10), (1869, 3))))  # same minute
            st.record_delta(Delta("Inventado", 4000.0, ((57, 1000),)))
            self.assertGreater(st.revision(), r0)
        with store.Store(self.path, readonly=True) as st:
            # (item, gained, spent): buying and spending in one minute are both kept
            self.assertEqual(st.gains("Inventado", 0, 2000), [(57, 500, 100), (1835, 0, 50), (1869, 3, 0)])
            self.assertEqual(st.gains("Inventado", 3990, 5000), [(57, 1000, 0)])
            self.assertEqual(st.gains("Otro", 0, 9999), [])
            self.assertEqual([(x.started_at, x.last_at) for x in st.sessions("Inventado")], [(1000.0, 4000.0)])

    def test_sessions_newest_first_and_a_delta_without_session_opens_one(self):
        with store.Store(self.path) as st:
            st.record_delta(Delta("Inventado", 50.0, ((57, 1),)))  # service started mid-session: still counted
            st.start_session(SessionStart("Inventado", 100.0))
            st.record_delta(Delta("Inventado", 160.0, ((57, 1),)))
            self.assertEqual([(x.started_at, x.last_at) for x in st.sessions("Inventado")],
                             [(100.0, 160.0), (50.0, 50.0)])

    def test_change_windows_are_kept_whole_for_the_craft_counter(self):
        # crafting is read from whole inventory changes (each 5 s write), not from the per-minute ledger
        with store.Store(self.path) as st:
            st.record_delta(Delta("Inventado", 1010.0, ((2, -2), (3, -1), (1, 1))))
            st.record_delta(Delta("Inventado", 1015.0, ((2, -2), (3, -1))))  # same minute: still its own window
            st.record_delta(Delta("Otro", 1020.0, ((2, -9),)))
        with store.Store(self.path, readonly=True) as st:
            self.assertEqual(st.windows("Inventado", 0.0), [(1010.0, {2: -2, 3: -1, 1: 1}), (1015.0, {2: -2, 3: -1})])
            self.assertEqual(st.windows("Inventado", 1012.0), [(1015.0, {2: -2, 3: -1})])
            self.assertEqual(st.windows("Nadie", 0.0), [])

    def test_change_windows_older_than_a_week_are_dropped_when_a_session_starts(self):
        week = store.WINDOWS_KEEP
        with store.Store(self.path) as st:
            st.record_delta(Delta("Inventado", 1000.0, ((2, -1),)))
            st.record_delta(Delta("Inventado", 1000.0 + week - 10, ((2, -1),)))
            st.start_session(SessionStart("Inventado", 1000.0 + week + 5))
            self.assertEqual([at for at, _ in st.windows("Inventado", 0.0)], [1000.0 + week - 10])
            self.assertEqual(st.gains("Inventado", 0, 2000)[0][2], 1)  # the ledger keeps its history

    def test_capture_status_roundtrip(self):
        with store.Store(self.path) as st:
            self.assertEqual(st.capture_status(), {})
            st.set_capture_status({"capturing": True, "flows": 2})
            self.assertEqual(st.capture_status(), {"capturing": True, "flows": 2})

    def test_readonly_cannot_write_nor_create(self):
        with self.assertRaises(store.StoreMissing):
            store.Store(self.path, readonly=True)
        with store.Store(self.path):
            pass
        with store.Store(self.path, readonly=True) as st:
            with self.assertRaises(sqlite3.OperationalError):
                st.save(snap("A", "inventory", [(57, 1, 0, False, 1)], 0.0))

    def test_files_are_private(self):
        with store.Store(self.path):
            pass
        self.assertEqual(os.stat(self.path).st_mode & 0o077, 0)
        self.assertEqual(os.stat(os.path.dirname(self.path)).st_mode & 0o077, 0)


if __name__ == "__main__":
    unittest.main()
