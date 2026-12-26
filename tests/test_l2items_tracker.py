#!/usr/bin/env python3
"""scripts/l2items/tracker.py: per-connection state (own character, current inventory, warehouse) -> snapshots."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # tests/: l2items_fixtures, launcher_tree
import unittest  # noqa: E402

from l2items_fixtures import (CHAR_SELECT_INFO, CLIENT, CLIENT2, char_selected, inventory_update, item, item_list,  # noqa: E402
                              recipe_book, server_stream, s2c_segments, warehouse, wh_item)
from l2items import pcap, tracker  # noqa: E402


def feed(tr, segs, t0=100.0, step=1.0):
    events = []
    for k, (src, dst, seq, payload) in enumerate(segs):
        events += tr.feed(pcap.Segment(src, dst, seq, payload, t0 + k * step))
    return events


def summary(events):
    return [(e.character, e.kind, sorted((i.item_id, i.count) for i in e.items)) for e in events
            if isinstance(e, tracker.Snapshot)]


class TestTracker(unittest.TestCase):
    def test_character_inventory_and_warehouse(self):
        stream = server_stream([CHAR_SELECT_INFO, char_selected("Inventado"),
                                item_list([item(57, 100, object_id=1), item(1864, 10, object_id=2)]),
                                warehouse(1, [wh_item(1868, 500)])])
        tr = tracker.Tracker(write_interval=0)
        self.assertEqual(summary(feed(tr, s2c_segments(stream))),
                         [("Inventado", "inventory", [(57, 100), (1864, 10)]),
                          ("Inventado", "warehouse", [(1868, 500)])])

    def test_updates_apply_and_writes_are_throttled(self):
        stream = server_stream([CHAR_SELECT_INFO, char_selected("Inventado"),
                                item_list([item(1864, 10, object_id=1), item(1061, 5, object_id=3)]),
                                inventory_update([(2, 1864, 25, 1)]),
                                inventory_update([(3, 1061, 0, 3), (1, 1868, 50, 9)])])
        tr = tracker.Tracker(write_interval=60)
        events = feed(tr, s2c_segments(stream, size=4000))  # one segment: all within the interval
        self.assertEqual(summary(events), [("Inventado", "inventory", [(1061, 5), (1864, 10)])])
        self.assertEqual(summary(tr.flush()), [("Inventado", "inventory", [(1864, 25), (1868, 50)])])
        self.assertEqual(tr.flush(), [])  # nothing dirty any more

    def test_items_before_a_character_name_are_never_stored(self):
        stream = server_stream([CHAR_SELECT_INFO, item_list([item(57, 1)])])
        tr = tracker.Tracker(write_interval=0)
        self.assertEqual(summary(feed(tr, s2c_segments(stream)) + tr.flush()), [])

    def test_dual_box_keeps_connections_apart(self):
        a = server_stream([CHAR_SELECT_INFO, char_selected("Uno"), item_list([item(57, 1)])])
        b = server_stream([CHAR_SELECT_INFO, char_selected("Dos"), item_list([item(57, 2)])])
        sa, sb = s2c_segments(a, CLIENT), s2c_segments(b, CLIENT2, seq=5000)
        mixed = [s for pair in zip(sa, sb) for s in pair] + sa[len(sb):] + sb[len(sa):]
        tr = tracker.Tracker(write_interval=0)
        self.assertEqual(sorted(summary(feed(tr, mixed))),
                         [("Dos", "inventory", [(57, 2)]), ("Uno", "inventory", [(57, 1)])])

    def test_relog_to_another_character_flushes_the_first(self):
        stream = server_stream([CHAR_SELECT_INFO, char_selected("Uno"), item_list([item(57, 1)]),
                                inventory_update([(2, 57, 9, 1000)]),
                                CHAR_SELECT_INFO, char_selected("Dos"), item_list([item(57, 2)])])
        tr = tracker.Tracker(write_interval=60)
        events = feed(tr, s2c_segments(stream, size=4000)) + tr.flush()
        self.assertEqual(summary(events), [("Uno", "inventory", [(57, 1)]), ("Uno", "inventory", [(57, 9)]),
                                           ("Dos", "inventory", [(57, 2)])])

    def test_a_gap_marks_the_character_stale_and_stops_the_flow(self):
        bodies = [CHAR_SELECT_INFO, char_selected("Inventado"), item_list([item(57, 1)])] + \
                 [item_list([item(57, n)]) for n in range(2, 40)]
        tr = tracker.Tracker(write_interval=0, max_pending=2)
        events = feed(tr, s2c_segments(server_stream(bodies), drop=4))
        lost = [e for e in events if isinstance(e, tracker.FlowLost)]
        self.assertEqual([e.character for e in lost], ["Inventado"])
        self.assertEqual(tr.status()["lost"], 1)

    def test_a_flow_joined_late_is_ignored_and_counted(self):
        stream = server_stream([CHAR_SELECT_INFO, char_selected("Inventado"), item_list([item(57, 1)])])
        tr = tracker.Tracker(write_interval=0)
        self.assertEqual(summary(feed(tr, s2c_segments(stream)[2:])), [])
        self.assertEqual(tr.status()["invalid"], 1)

    def test_status_tells_which_step_each_flow_is_waiting_for(self):
        stream = server_stream([CHAR_SELECT_INFO, char_selected("Inventado")])
        segs = s2c_segments(stream)
        tr = tracker.Tracker(write_interval=0)
        self.assertEqual(tr.status()["waiting"], 0)
        feed(tr, segs[:1])  # only the KeyPacket so far
        self.assertEqual((tr.status()["waiting"], tr.status()["validating"]), (0, 1))
        feed(tr, segs[1:])
        self.assertEqual((tr.status()["validating"], tr.status()["ok"]), (0, 1))

    def test_the_recipe_book_belongs_to_the_selected_character(self):
        bodies = [CHAR_SELECT_INFO, recipe_book([1]), char_selected("Inventado"), recipe_book([3, 17]),
                  recipe_book([9], dwarven=False)]
        tr = tracker.Tracker(write_interval=0)
        books = [e for e in feed(tr, s2c_segments(server_stream(bodies))) if isinstance(e, tracker.RecipeBook)]
        # the one before CharSelected has no owner and is never stored
        self.assertEqual([(b.character, b.dwarven, b.recipe_ids) for b in books],
                         [("Inventado", True, (3, 17)), ("Inventado", False, (9,))])

    def test_inventory_changes_become_deltas_after_the_login_baseline(self):
        bodies = [CHAR_SELECT_INFO, char_selected("Inventado"),
                  item_list([item(57, 100, object_id=1), item(1864, 5, object_id=2), item(1835, 900, object_id=3)]),
                  inventory_update([(2, 57, 160, 1), (2, 1835, 850, 3), (1, 1869, 2, 4)]),  # +60 adena, -50 shots, new
                  inventory_update([(3, 1864, 0, 2)])]  # removed
        tr = tracker.Tracker(write_interval=0)
        events = feed(tr, s2c_segments(server_stream(bodies)))
        starts = [e for e in events if isinstance(e, tracker.SessionStart)]
        self.assertEqual([s.character for s in starts], ["Inventado"])
        net: dict[int, int] = {}
        for d in (e for e in events if isinstance(e, tracker.Delta)):
            self.assertEqual(d.character, "Inventado")
            for item_id, change in d.changes:
                net[item_id] = net.get(item_id, 0) + change
        self.assertEqual(net, {57: 60, 1835: -50, 1869: 2, 1864: -5})  # the login list itself is no gain

    def test_a_relog_starts_a_new_session_and_a_new_baseline(self):
        bodies = [CHAR_SELECT_INFO, char_selected("Inventado"), item_list([item(57, 100)]),
                  char_selected("Otro"), item_list([item(57, 5000)])]
        tr = tracker.Tracker(write_interval=0)
        events = feed(tr, s2c_segments(server_stream(bodies)))
        self.assertEqual([e.character for e in events if isinstance(e, tracker.SessionStart)], ["Inventado", "Otro"])
        self.assertEqual([e for e in events if isinstance(e, tracker.Delta)], [])

    def test_client_to_server_segments_are_ignored(self):
        tr = tracker.Tracker()
        self.assertEqual(feed(tr, [(CLIENT, ("172.233.14.135", 7777), 1, b"\x05\x00\x00\x01\x02")]), [])
        self.assertEqual(tr.status()["flows"], 0)


class TestApplyUpdate(unittest.TestCase):
    def test_add_modify_remove_by_object_id(self):
        from l2items.protocol import Item
        inv = [Item(1864, 10, object_id=1), Item(1061, 5, object_id=3)]
        out = tracker.apply_update(inv, ((2, Item(1864, 25, object_id=1)), (3, Item(1061, 0, object_id=3)),
                                         (1, Item(1868, 50, object_id=9)), (2, Item(728, 1, object_id=4))))
        self.assertEqual([(i.item_id, i.count) for i in out], [(1864, 25), (1868, 50), (728, 1)])


if __name__ == "__main__":
    unittest.main()
