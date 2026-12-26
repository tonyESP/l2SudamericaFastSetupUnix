#!/usr/bin/env python3
"""scripts/l2items/watch.py: watched items (data/l2items/watch.json) and the drop detector behind the MSN toasts."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # tests/: l2items_fixtures, launcher_tree
import json  # noqa: E402
import tempfile  # noqa: E402
import unittest  # noqa: E402

import l2items_fixtures  # noqa: F401  (puts scripts/ on sys.path)
from l2items import demo, watch  # noqa: E402
from l2items.catalog import from_dict  # noqa: E402
from l2items.store import Store  # noqa: E402
from l2items.protocol import Item  # noqa: E402
from l2items.tracker import Delta, RecipeBook, SessionStart, Snapshot  # noqa: E402


def snap(char, kind, items, at):
    return Snapshot(char, kind, tuple(Item(i, c, 0, False, k) for k, (i, c) in enumerate(items)), at)


class TestWatchlist(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "l2items", "watch.json")
        self.cat = from_dict(demo.catalog_dict())

    def tearDown(self):
        self.tmp.cleanup()

    def test_missing_file_is_an_empty_list(self):
        self.assertEqual(watch.load(self.path).items, frozenset())

    def test_add_by_name_or_id_and_remove(self):
        self.assertEqual(watch.add(self.path, self.cat, ["gema de prueba", "5001"]), [5005, 5001])
        self.assertEqual(watch.load(self.path).items, frozenset({5001, 5005}))
        self.assertEqual(oct(os.stat(self.path).st_mode & 0o777), "0o600")
        with open(self.path, encoding="utf-8") as f:
            self.assertEqual(json.load(f), {"items": [5001, 5005], "goals": []})
        self.assertEqual(watch.remove(self.path, self.cat, ["Mineral de prueba"]), [5001])
        self.assertEqual(watch.load(self.path).items, frozenset({5005}))

    def test_an_id_outside_the_catalog_is_accepted(self):  # server-only items have no public name
        self.assertEqual(watch.add(self.path, self.cat, ["10510"]), [10510])

    def test_ambiguous_or_unknown_names_are_refused(self):
        with self.assertRaises(watch.WatchError) as ctx:
            watch.add(self.path, self.cat, ["de prueba"])
        self.assertIn("Mineral de prueba", str(ctx.exception))  # lists the candidates
        with self.assertRaises(watch.WatchError):
            watch.add(self.path, self.cat, ["no existe"])
        self.assertEqual(watch.load(self.path).items, frozenset())  # nothing written on error

    def test_recipe_goals_per_character_replace_and_remove(self):
        watch.set_goal(self.path, watch.Goal("Inventado", 1, 3), now=lambda: 10.0)
        watch.set_goal(self.path, watch.Goal("Inventado", 1, 5, "successes", False), now=lambda: 20.0)  # replaced
        watch.set_goal(self.path, watch.Goal("Otro", 1, 2), now=lambda: 30.0)
        self.assertEqual(watch.load(self.path).goals,
                         (watch.Goal("Inventado", 1, 5, "successes", False, 10.0), watch.Goal("Otro", 1, 2, since=30.0)))
        self.assertTrue(watch.remove_goal(self.path, "Inventado", 1))
        self.assertFalse(watch.remove_goal(self.path, "Inventado", 1))
        self.assertEqual(watch.load(self.path).goals, (watch.Goal("Otro", 1, 2, since=30.0),))

    def test_goals_keep_since_when_and_old_files_without_it_load(self):
        watch.set_goal(self.path, watch.Goal("Inventado", 1, 3), now=lambda: 1234.5)
        with open(self.path, encoding="utf-8") as f:
            self.assertEqual(json.load(f)["goals"][0]["since"], 1234.5)
        with open(self.path, "w", encoding="utf-8") as f:
            json.dump({"items": [], "goals": [{"character": "Inventado", "recipe": 1, "n": 3}]}, f)
        self.assertEqual(watch.load(self.path).goals[0].since, 0.0)

    def test_an_old_file_without_goals_still_loads(self):
        os.makedirs(os.path.dirname(self.path))
        with open(self.path, "w") as f:
            f.write('{"items": [5005]}')
        self.assertEqual(watch.load(self.path), watch.Watchlist(frozenset({5005}), ()))

    def test_bad_goals_are_refused(self):
        for bad in (watch.Goal("", 1, 1), watch.Goal("X", 1, 0), watch.Goal("X", 1, 1, "otra")):
            with self.assertRaises(watch.WatchError):
                watch.set_goal(self.path, bad)

    def test_a_broken_file_is_an_error_not_a_crash(self):
        os.makedirs(os.path.dirname(self.path))
        with open(self.path, "w") as f:
            f.write("{nope")
        with self.assertRaises(watch.WatchError):
            watch.load(self.path)


class TestDropWatcher(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = os.path.join(self.tmp.name, "l2items.db")
        self.watch = os.path.join(self.tmp.name, "watch.json")
        self.cat = from_dict(demo.catalog_dict())
        watch.add(self.watch, self.cat, ["5005"])
        self.now = 10_000.0
        with Store(self.db) as st:
            st.start_session(SessionStart("Inventado", 9_000.0))
            st.record_delta(Delta("Inventado", 9_500.0, ((5005, 4),)))  # before the watcher started: no alert

    def tearDown(self):
        self.tmp.cleanup()

    def watcher(self):
        return watch.DropWatcher(self.db, self.watch, catalog=lambda: self.cat, clock=lambda: self.now)

    def test_only_new_gains_of_watched_items_alert(self):
        w = self.watcher()
        self.assertEqual(w.poll(), [])
        with Store(self.db) as st:
            st.record_delta(Delta("Inventado", 10_010.0, ((5005, 2), (5001, 50))))  # 5001 is not watched
            st.record_delta(Delta("Inventado", 10_020.0, ((5005, -1),)))  # spending never alerts
        self.now = 10_030.0
        self.assertEqual(w.poll(), [watch.Drop("Inventado", 5005, "Gema de prueba", 2)])
        self.assertEqual(w.poll(), [])  # reported once
        with Store(self.db) as st:
            st.record_delta(Delta("Inventado", 10_040.0, ((5005, 1),)))  # same minute as the first one
        self.now = 10_050.0
        self.assertEqual(w.poll(), [watch.Drop("Inventado", 5005, "Gema de prueba", 1)])

    def test_watchlist_changes_apply_without_restart(self):
        w = self.watcher()
        w.poll()
        watch.add(self.watch, self.cat, ["5002"])
        with Store(self.db) as st:
            st.record_delta(Delta("Inventado", 10_010.0, ((5002, 3),)))
        self.now = 10_020.0
        self.assertEqual([d.item_id for d in w.poll()], [5002])

    def test_no_database_or_no_watchlist_is_quiet(self):
        os.remove(self.watch)
        self.assertEqual(self.watcher().poll(), [])
        w = watch.DropWatcher(os.path.join(self.tmp.name, "nada.db"), self.watch, catalog=lambda: None,
                              clock=lambda: self.now)
        self.assertEqual(w.poll(), [])

    def test_a_recipe_goal_watches_its_materials_and_says_what_is_missing(self):
        # demo recipe 3: Lingote de prueba = 4 Mineral (5001) + 2 Hilo (5003); 5 attempts need 20 + 10
        os.remove(self.watch)
        watch.set_goal(self.watch, watch.Goal("Inventado", 3, 5))
        with Store(self.db) as st:
            st.save(snap("Inventado", "inventory", [(5001, 12), (5003, 10)], 9_900.0))
        w = self.watcher()
        self.assertEqual(w.poll(), [])
        with Store(self.db) as st:
            st.save(snap("Inventado", "inventory", [(5001, 16), (5003, 10)], 10_010.0))
            st.record_delta(Delta("Inventado", 10_010.0, ((5001, 4),)))
        self.now = 10_020.0
        self.assertEqual([t.toast() for t in w.poll()], ["Mineral de prueba x4: faltan 4"])
        with Store(self.db) as st:
            st.save(snap("Inventado", "inventory", [(5001, 21), (5003, 10)], 10_030.0))
            st.record_delta(Delta("Inventado", 10_030.0, ((5001, 5),)))
        self.now = 10_040.0
        self.assertEqual([t.toast() for t in w.poll()], ["Mineral de prueba x5: ya tienes todo",
                                                       "Listo: Lingote de prueba (5 intentos)"])

    def test_goal_drops_of_another_character_do_not_count(self):
        os.remove(self.watch)
        watch.set_goal(self.watch, watch.Goal("Otro", 3, 5))
        w = self.watcher()
        w.poll()
        with Store(self.db) as st:
            st.record_delta(Delta("Inventado", 10_010.0, ((5001, 4),)))
        self.now = 10_020.0
        self.assertEqual(w.poll(), [])

    def test_goal_progress_for_the_web(self):
        with Store(self.db) as st:
            st.save(snap("Inventado", "inventory", [(5001, 12), (5003, 10)], 9_900.0))
        with Store(self.db, readonly=True) as st:
            p = watch.progress(self.cat, st, watch.Goal("Inventado", 3, 5))
        self.assertEqual((p["name"], p["complete"], p["attempts"]), ("Lingote de prueba", False, 5))
        self.assertEqual([(m["name"], m["need"], m["have"], m["missing"]) for m in p["materials"]],
                         [("Mineral de prueba", 20, 12, 8), ("Hilo de prueba", 10, 10, 0)])
        self.assertAlmostEqual(p["covered"], 22 / 30)

    def test_label_counts_items_and_goals(self):
        self.assertEqual(self.watcher().label(), "Botin: 1 objeto")
        watch.set_goal(self.watch, watch.Goal("Inventado", 3, 5))
        watch.add(self.watch, self.cat, ["5001"])
        self.assertEqual(self.watcher().label(), "Botin: 2 objetos, 1 receta")
        os.remove(self.watch)
        self.assertEqual(self.watcher().label(), "Botin: nada vigilado")

    def test_checklist_while_gathering_shows_only_what_is_missing(self):
        # demo recipe 3: Lingote = 4 Mineral (5001) + 2 Hilo (5003); 5 attempts need 20 + 10
        watch.set_goal(self.watch, watch.Goal("Inventado", 3, 5), now=lambda: 9_000.0)
        watch.set_goal(self.watch, watch.Goal("Otro", 3, 5), now=lambda: 9_000.0)  # not playing now: hidden
        with Store(self.db) as st:
            st.save(snap("Otro", "inventory", [(5001, 1)], 9_800.0))
            st.save(snap("Inventado", "inventory", [(5001, 12), (5003, 10)], 9_900.0))
        self.assertEqual(self.watcher().lines(), ["Lingote de prueba", "0 creados, 0/5 gastados",
                                                  "[ ] 8 Mineral de prueba", "Gema de prueba +0"])

    def test_crafting_counts_attempts_and_successes_and_plans_what_is_left(self):
        os.remove(self.watch)
        watch.set_goal(self.watch, watch.Goal("Inventado", 3, 5), now=lambda: 9_000.0)
        with Store(self.db) as st:
            st.record_delta(Delta("Inventado", 8_000.0, ((5001, -4), (5003, -2))))  # before the goal: not counted
            st.record_delta(Delta("Inventado", 9_100.0, ((5001, -4), (5003, -2))))  # a failure
            st.record_delta(Delta("Inventado", 9_110.0, ((5001, -9), (5003, -4))))  # two more failures
            st.save(snap("Inventado", "inventory", [(5001, 4), (5003, 2)], 9_120.0))
        w = self.watcher()
        # 3 of 5 attempts gone, nothing made: the 2 left need 8 + 4, there are 4 + 2
        self.assertEqual(w.lines(), ["Lingote de prueba", "0 creados, 3/5 gastados", "[ ] 2 Hilo de prueba",
                                     "[ ] 4 Mineral de prueba"])
        with Store(self.db) as st:
            st.record_delta(Delta("Inventado", 9_130.0, ((5001, -4), (5003, -2), (5004, 1))))  # success
            st.save(snap("Inventado", "inventory", [(5004, 1)], 9_130.0))
        self.now += 5
        self.assertEqual(w.lines(), ["Lingote de prueba", "[X] 1 creado, 4/5 gastados"])  # one made: done

    def test_only_a_character_that_knows_the_recipe_can_have_crafted_it(self):
        # giving the whole kit away by trade looks like an attempt; without the recipe in the book it cannot be one
        os.remove(self.watch)
        watch.set_goal(self.watch, watch.Goal("Inventado", 3, 5), now=lambda: 9_000.0)
        kit = ((5001, -4), (5003, -2))
        with Store(self.db) as st:
            st.save(snap("Inventado", "inventory", [], 9_000.0))
            st.record_delta(Delta("Inventado", 9_100.0, kit))
        with Store(self.db, readonly=True) as st:
            self.assertEqual(watch.crafted(self.cat, st, watch.load(self.watch).goals)[("Inventado", 3)], (1, 0))
        with Store(self.db) as st:  # the dwarven book is seen, without recipe 3
            st.save_recipe_book(RecipeBook("Inventado", True, (1, 2), 9_200.0))
        with Store(self.db, readonly=True) as st:
            self.assertEqual(watch.crafted(self.cat, st, watch.load(self.watch).goals)[("Inventado", 3)], (0, 0))
        with Store(self.db) as st:  # learned now
            st.save_recipe_book(RecipeBook("Inventado", True, (1, 2, 3), 9_300.0))
        with Store(self.db, readonly=True) as st:
            self.assertEqual(watch.crafted(self.cat, st, watch.load(self.watch).goals)[("Inventado", 3)], (1, 0))

    def test_a_goal_of_successes_needs_its_count_made(self):
        os.remove(self.watch)
        watch.set_goal(self.watch, watch.Goal("Inventado", 3, 2, "successes"), now=lambda: 9_000.0)
        with Store(self.db) as st:
            st.record_delta(Delta("Inventado", 9_100.0, ((5001, -4), (5003, -2), (5004, 1))))
            st.save(snap("Inventado", "inventory", [(5001, 4), (5003, 2), (5004, 1)], 9_100.0))
        self.assertEqual(self.watcher().lines(), ["Lingote de prueba", "1/2 creados, 1 gastados"])  # all here
        with Store(self.db) as st:
            st.record_delta(Delta("Inventado", 9_200.0, ((5001, -4), (5003, -2), (5004, 1))))
        self.now += 5
        with Store(self.db, readonly=True) as st:
            p = watch.progress_all(self.cat, st, watch.load(self.watch).goals)[0]
        self.assertEqual((p["tried"], p["made"], p["finished"], p["materials"]), (2, 2, True, []))

    def test_all_attempts_spent_without_luck_is_finished_too(self):
        os.remove(self.watch)
        watch.set_goal(self.watch, watch.Goal("Inventado", 3, 2), now=lambda: 9_000.0)
        with Store(self.db) as st:
            st.save(snap("Inventado", "inventory", [], 9_000.0))
            st.record_delta(Delta("Inventado", 9_100.0, ((5001, -8), (5003, -4))))
        self.assertEqual(self.watcher().lines(), ["Lingote de prueba", "[X] 0 creados, 2/2 gastados"])

    def test_manual_corrections_add_to_what_was_detected(self):
        os.remove(self.watch)
        watch.set_goal(self.watch, watch.Goal("Inventado", 3, 5), now=lambda: 9_000.0)
        with Store(self.db) as st:
            st.save(snap("Inventado", "inventory", [], 9_000.0))
            st.record_delta(Delta("Inventado", 9_100.0, ((5001, -4), (5003, -2))))  # one failure seen
        self.adjust("Inventado", 3, 1, 1)  # a success the capture missed
        self.adjust("Inventado", 3, 1, 0)  # and a failure
        with Store(self.db, readonly=True) as st:
            p = watch.progress_all(self.cat, st, watch.load(self.watch).goals)[0]
        self.assertEqual((p["tried"], p["made"]), (3, 1))
        for _ in range(5):
            self.adjust("Inventado", 3, -1, 0)  # undo more than there is
        with Store(self.db, readonly=True) as st:
            p = watch.progress_all(self.cat, st, watch.load(self.watch).goals)[0]
        self.assertEqual((p["tried"], p["made"]), (0, 0))  # never below 0, never more made than tried
        with Store(self.db) as st:  # and the undo did not hide what comes next
            st.record_delta(Delta("Inventado", 9_200.0, ((5001, -4), (5003, -2))))
        with Store(self.db, readonly=True) as st:
            p = watch.progress_all(self.cat, st, watch.load(self.watch).goals)[0]
        self.assertEqual((p["tried"], p["made"]), (1, 0))
        with self.assertRaises(watch.WatchError):
            self.adjust("Inventado", 3, 5, 0)  # one step at a time
        self.assertFalse(self.adjust("Nadie", 3, 1, 0))

    def adjust(self, character, recipe, tried, made):
        with Store(self.db, readonly=True) as st:
            return watch.adjust_goal(self.watch, self.cat, st, character, recipe, tried, made)

    def test_changing_n_keeps_the_count_and_a_new_goal_starts_again(self):
        watch.set_goal(self.watch, watch.Goal("Inventado", 3, 5), now=lambda: 100.0)
        watch.set_goal(self.watch, watch.Goal("Inventado", 3, 8), now=lambda: 200.0)  # same goal, more attempts
        self.assertEqual(watch.load(self.watch).goals[0].since, 100.0)
        watch.remove_goal(self.watch, "Inventado", 3)
        watch.set_goal(self.watch, watch.Goal("Inventado", 3, 8), now=lambda: 300.0)
        self.assertEqual(watch.load(self.watch).goals[0].since, 300.0)

    def test_a_goal_set_again_after_it_finished_starts_from_zero(self):
        os.remove(self.watch)
        watch.set_goal(self.watch, watch.Goal("Inventado", 3, 2), now=lambda: 9_000.0)
        with Store(self.db) as st:
            st.save(snap("Inventado", "inventory", [], 9_000.0))
            st.record_delta(Delta("Inventado", 9_100.0, ((5001, -4), (5003, -2), (5004, 1))))  # done: a success
        with Store(self.db, readonly=True) as st:
            watch.set_goal(self.watch, watch.Goal("Inventado", 3, 2), now=lambda: 9_500.0, cat=self.cat, st=st)
            p = watch.progress_all(self.cat, st, watch.load(self.watch).goals)[0]
        self.assertEqual((p["since"], p["tried"], p["finished"]), (9_500.0, 0, False))

    def test_finished_goals_leave_the_list_when_the_service_starts(self):
        watch.set_goal(self.watch, watch.Goal("Inventado", 3, 2), now=lambda: 9_000.0)
        watch.set_goal(self.watch, watch.Goal("Inventado", 5, 2), now=lambda: 9_000.0)
        with Store(self.db) as st:
            st.save(snap("Inventado", "inventory", [], 9_000.0))
            st.record_delta(Delta("Inventado", 9_100.0, ((5001, -4), (5003, -2), (5004, 1))))
        with Store(self.db, readonly=True) as st:
            removed = watch.prune_finished(self.watch, self.cat, st)
        self.assertEqual([g.recipe_id for g in removed], [3])
        self.assertEqual([g.recipe_id for g in watch.load(self.watch).goals], [5])
        self.assertEqual(watch.load(self.watch).items, frozenset({5005}))

    def test_countdown_lines_are_cached_briefly(self):
        w = self.watcher()
        self.assertEqual(w.lines(), ["Gema de prueba +0"])
        os.remove(self.watch)
        self.assertEqual(w.lines(), ["Gema de prueba +0"])  # many contacts ask in the same tick: one read
        self.now += 3
        self.assertEqual(w.lines(), [])

    def test_toast_text(self):
        self.assertEqual(watch.Drop("Inventado", 5005, "Gema de prueba", 2).toast(), "Botin: Gema de prueba x2")
        self.assertEqual(watch.Drop("Inventado", 5005, "Gema de prueba", 1).toast(), "Botin: Gema de prueba")


if __name__ == "__main__":
    unittest.main()
