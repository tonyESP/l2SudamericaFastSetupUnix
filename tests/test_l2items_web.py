#!/usr/bin/env python3
"""scripts/l2items/web.py + views.py: the local read-only web (security headers, DNS-rebinding guard) and its API,
over the invented demo data (scripts/l2items/demo.py)."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # tests/: l2items_fixtures, launcher_tree
import http.client  # noqa: E402
import json  # noqa: E402
import re  # noqa: E402
import tempfile  # noqa: E402
import threading  # noqa: E402
import time  # noqa: E402
import unittest  # noqa: E402
import urllib.parse  # noqa: E402
from datetime import datetime, timezone  # noqa: E402

import l2items_fixtures  # noqa: F401
from l2items import demo, views, web  # noqa: E402


class WebCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.db, cls.cat = demo.seed(cls.tmp.name, now=time.time())
        cls.server = web.make_server(web.App(cls.db, cls.cat), "127.0.0.1", 0)
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.tmp.cleanup()

    def request(self, path, method="GET", headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        hdrs = {"Host": f"127.0.0.1:{self.port}"}
        hdrs.update(headers or {})
        conn.request(method, path, headers=hdrs)
        resp = conn.getresponse()
        body = resp.read()
        conn.close()
        return resp, body

    def api(self, path, **params):
        query = urllib.parse.urlencode(params)
        resp, body = self.request(f"{path}?{query}" if query else path)
        return resp.status, json.loads(body)


class TestSecurity(WebCase):
    def test_foreign_host_is_refused(self):  # DNS rebinding
        for host in ("evil.example", f"evil.example:{self.port}", "127.0.0.1:1", ""):
            resp, _ = self.request("/api/status", headers={"Host": host})
            self.assertEqual(resp.status, 403, host)
        resp, _ = self.request("/api/status", headers={"Host": f"localhost:{self.port}"})
        self.assertEqual(resp.status, 200)

    def test_cross_site_requests_are_refused(self):
        resp, _ = self.request("/api/status", headers={"Sec-Fetch-Site": "cross-site"})
        self.assertEqual(resp.status, 403)
        resp, _ = self.request("/api/status", headers={"Sec-Fetch-Site": "same-origin"})
        self.assertEqual(resp.status, 200)

    def test_only_get_and_head_except_the_watch_list(self):
        for method in ("POST", "PUT", "DELETE", "PATCH", "OPTIONS"):
            resp, _ = self.request("/api/status", method=method)
            self.assertEqual(resp.status, 405, method)
        for method in ("PUT", "DELETE", "PATCH", "OPTIONS"):  # no CORS preflight is ever answered
            resp, _ = self.request("/api/watch", method=method)
            self.assertEqual(resp.status, 405, method)
        resp, body = self.request("/", method="HEAD")
        self.assertEqual((resp.status, body), (200, b""))

    def test_no_path_outside_the_fixed_static_list(self):
        for path in ("/../catalog.json", "/static/../../etc/passwd", "/l2items.db", "/%2e%2e/catalog.json",
                     "/app.js/..", "/web.py"):
            resp, _ = self.request(path)
            self.assertEqual(resp.status, 404, path)

    def test_security_headers_everywhere(self):
        for path in ("/", "/app.js", "/api/status", "/nope"):
            resp, _ = self.request(path)
            csp = resp.getheader("Content-Security-Policy") or ""
            self.assertIn("default-src 'none'", csp, path)
            self.assertIn("frame-ancestors 'none'", csp, path)
            self.assertNotIn("unsafe-inline", csp)
            self.assertEqual(resp.getheader("X-Content-Type-Options"), "nosniff")
            self.assertEqual(resp.getheader("Referrer-Policy"), "no-referrer")
            self.assertEqual(resp.getheader("Cross-Origin-Resource-Policy"), "same-origin")
            self.assertIsNone(resp.getheader("Access-Control-Allow-Origin"))
        resp, _ = self.request("/api/status")
        self.assertEqual(resp.getheader("Cache-Control"), "no-store")
        self.assertTrue(resp.getheader("Content-Type").startswith("application/json"))

    def test_only_loopback_binds(self):
        with self.assertRaises(ValueError):
            web.make_server(web.App(self.db, self.cat), "0.0.0.0", 0)

    def test_the_page_uses_no_inline_code(self):
        _, body = self.request("/")
        html = body.decode()
        self.assertNotIn("<script>", html)
        self.assertIsNone(re.search(r"\son[a-z]+\s*=", html, re.I))
        self.assertIn('<script type="module" src="/app.js"></script>', html)
        self.assertNotIn("style=", html)


class TestApi(WebCase):
    def test_status(self):
        status, data = self.api("/api/status")
        self.assertEqual(status, 200)
        self.assertEqual([c["name"] for c in data["characters"]], ["Demoenano", "Demoelfa"])
        self.assertTrue(data["characters"][1]["stale"])
        self.assertTrue(data["catalog"]["ok"])
        self.assertGreater(data["revision"], 0)
        self.assertTrue(data["capture"]["demo"])

    def test_items_merge_inventory_and_warehouse(self):
        status, data = self.api("/api/items", character="Demoenano")
        self.assertEqual(status, 200)
        by_id = {(r["id"], r["equipped"]): r for r in data["items"]}
        ore = by_id[(5001, False)]
        self.assertEqual((ore["name"], ore["inventory"], ore["warehouse"], ore["total"]), ("Mineral de prueba", 52, 200, 252))
        self.assertEqual(by_id[(6001, True)]["inventory"], 1)
        self.assertIsNotNone(data["inventory"]["updated_at"])

    def test_unknown_character_is_404(self):
        status, data = self.api("/api/items", character="Nadie")
        self.assertEqual(status, 404)
        self.assertIn("error", data)

    def test_my_recipes(self):
        status, data = self.api("/api/recipes", character="Demoenano")
        self.assertEqual(status, 200)
        mine = {r["id"]: r for r in data["recipes"]}
        self.assertEqual(sorted(mine), [1, 2, 3, 4, 5, 6])  # recipe items held (1, 3-6) or learned (2)
        self.assertEqual(mine[4]["where"], "warehouse")
        self.assertEqual((mine[2]["where"], mine[2]["learned"]), ("learned", True))
        self.assertFalse(mine[1]["learned"])
        self.assertEqual(mine[3]["max_direct"], 32)  # ore (52 + 200) / 4 = 63, thread (25 + 40) / 2 = 32
        self.assertGreaterEqual(mine[1]["max_expand"], mine[1]["max_direct"])

    def test_status_tells_when_the_recipe_book_was_seen(self):
        _, data = self.api("/api/status")
        chars = {c["name"]: c for c in data["characters"]}
        self.assertIsNotNone(chars["Demoenano"]["recipes_at"])
        self.assertIsNone(chars["Demoelfa"]["recipes_at"])

    def test_status_lists_the_watched_items(self):
        _, data = self.api("/api/status")
        self.assertEqual(data["watched"], [5005])  # demo watch.json

    def test_search_any_recipe(self):
        status, data = self.api("/api/recipes", character="Demoenano", q="espada", scope="all")
        self.assertEqual([r["id"] for r in data["recipes"]], [1, 2])
        self.assertTrue(next(r for r in data["recipes"] if r["id"] == 2)["owned"])  # learned
        status, data = self.api("/api/recipes", character="Demoelfa", q="espada", scope="all")
        self.assertFalse(any(r["owned"] for r in data["recipes"]))
        status, data = self.api("/api/recipes", q="escudo", scope="all")  # no character: catalog only
        self.assertEqual(status, 200)
        self.assertEqual([r["id"] for r in data["recipes"]], [6])

    def test_craft_plan(self):
        status, data = self.api("/api/craft", character="Demoenano", recipe=1, n=3, mode="successes", expand=1)
        self.assertEqual(status, 200)
        self.assertEqual(data["attempts"], 5)  # 3 successes at 60 %
        self.assertIn("base", data)
        names = {b["name"] for b in data["base"]}
        self.assertIn("Gema de prueba", names)
        gem = next(b for b in data["base"] if b["id"] == 5005)
        self.assertEqual((gem["need"], gem["stock_inventory"], gem["stock_warehouse"]), (5, 1, 3))
        self.assertEqual(gem["missing"], 1)
        self.assertTrue(data["tree"])
        self.assertIn("crafts", data)

    def test_craft_bad_input(self):
        for params in ({"recipe": "x", "n": 1}, {"recipe": 1, "n": 0}, {"recipe": 1, "n": 1, "mode": "raro"},
                       {"n": 1}):
            status, data = self.api("/api/craft", **params)
            self.assertEqual(status, 400, params)
        status, _ = self.api("/api/craft", recipe=999, n=1)
        self.assertEqual(status, 404)

    def test_missing_catalog_is_reported_not_crashed(self):
        app = web.App(self.db, os.path.join(self.tmp.name, "nope.json"))
        status, data = app.handle("/api/status", {})
        self.assertEqual(status, 200)
        self.assertFalse(data["catalog"]["ok"])
        status, data = app.handle("/api/recipes", {"q": ["x"]})
        self.assertEqual(status, 503)


if __name__ == "__main__":
    unittest.main()


class TestGains(WebCase):
    def test_sessions_newest_first_with_their_adena(self):
        status, data = self.api("/api/periods", character="Demoenano", kind="session")
        self.assertEqual(status, 200)
        sessions = data["periods"]
        self.assertEqual(len(sessions), 2)
        self.assertGreater(sessions[0]["start"], sessions[1]["start"])
        self.assertEqual((sessions[0]["adena"], sessions[1]["adena"]), (230_000, 120_000))
        self.assertAlmostEqual(sessions[0]["active"], 5400, delta=1)

    def test_detail_of_a_session(self):
        _, data = self.api("/api/periods", character="Demoenano", kind="session")
        s = data["periods"][0]
        status, g = self.api("/api/gains", character="Demoenano", **{"from": s["start"], "to": s["end"]})
        self.assertEqual(status, 200)
        rows = {r["name"]: r for r in g["items"]}
        self.assertEqual((rows["Adena"]["gained"], rows["Adena"]["spent"], rows["Adena"]["net"]), (250_000, 20_000, 230_000))
        self.assertEqual(rows["Mineral de prueba"]["net"], 30)
        self.assertAlmostEqual(rows["Mineral de prueba"]["per_hour"], 20, delta=0.1)  # 30 in 1.5 h
        self.assertEqual(g["adena"]["net"], 230_000)
        self.assertEqual(g["items"][0]["name"], "Adena")  # adena first, then by what came in

    def test_calendar_periods_add_up_to_the_sessions(self):
        for kind in ("day", "week", "month"):
            status, data = self.api("/api/periods", character="Demoenano", kind=kind)
            self.assertEqual(status, 200, kind)
            self.assertEqual(sum(p["adena"] for p in data["periods"]), 350_000, kind)
            self.assertTrue(all(p["start"] < p["end"] for p in data["periods"]))

    def test_bad_gains_input(self):
        self.assertEqual(self.api("/api/periods", character="Demoenano", kind="year")[0], 400)
        self.assertEqual(self.api("/api/gains", character="Demoenano", **{"from": 10, "to": 5})[0], 400)
        self.assertEqual(self.api("/api/periods", kind="day")[0], 400)  # no character


class TestCalendar(unittest.TestCase):
    NOW = datetime(2026, 3, 15, 10, 0, tzinfo=timezone.utc).timestamp()  # a Sunday

    def starts(self, kind, count=2):
        return [(datetime.fromtimestamp(a, timezone.utc).date().isoformat(),
                 datetime.fromtimestamp(b, timezone.utc).date().isoformat())
                for a, b in views.calendar_periods(kind, self.NOW, count, timezone.utc)]

    def test_days_weeks_from_monday_and_months(self):
        self.assertEqual(self.starts("day"), [("2026-03-15", "2026-03-16"), ("2026-03-14", "2026-03-15")])
        self.assertEqual(self.starts("week"), [("2026-03-09", "2026-03-16"), ("2026-03-02", "2026-03-09")])
        self.assertEqual(self.starts("month", 3), [("2026-03-01", "2026-04-01"), ("2026-02-01", "2026-03-01"),
                                                   ("2026-01-01", "2026-02-01")])


class TestWatchWrite(WebCase):
    """POST /api/watch, the web's only write (data/l2items/watch.json): same-origin JSON with a custom header."""

    def post(self, body, **headers):
        raw = body if isinstance(body, bytes) else json.dumps(body).encode()
        hdrs = {"Host": f"127.0.0.1:{self.port}", "Origin": f"http://127.0.0.1:{self.port}",
                "Sec-Fetch-Site": "same-origin", "Content-Type": "application/json", "X-L2items": "1"}
        hdrs.update(headers)
        hdrs = {k: v for k, v in hdrs.items() if v is not None}
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        conn.request("POST", "/api/watch", body=raw, headers=hdrs)
        resp = conn.getresponse()
        data = json.loads(resp.read() or b"{}")
        conn.close()
        return resp.status, data

    def test_add_and_remove_an_item(self):
        status, data = self.post({"op": "add_item", "item": 5001})
        self.assertEqual(status, 200, data)
        self.assertEqual([i["id"] for i in data["items"]], [5001, 5005])
        self.assertEqual(self.post({"op": "remove_item", "item": 5001})[1]["items"], [{"id": 5005, "name": "Gema de prueba"}])

    def test_set_and_remove_a_recipe_goal(self):
        status, data = self.post({"op": "set_goal", "character": "Demoenano", "recipe": 3, "n": 5})
        self.assertEqual(status, 200, data)
        goal = data["goals"][0]
        self.assertEqual((goal["name"], goal["attempts"], goal["character"]), ("Lingote de prueba", 5, "Demoenano"))
        self.assertTrue(goal["materials"])
        self.assertEqual((goal["tally"], goal["finished"]), ("0 creados, 0/5 gastados", False))  # nothing crafted yet
        _, view = self.api("/api/watch", character="Demoenano")
        self.assertEqual(len(view["goals"]), 1)
        _, view = self.api("/api/watch", character="Demoelfa")
        self.assertEqual(view["goals"], [])  # goals are per character
        self.assertEqual(self.post({"op": "remove_goal", "character": "Demoenano", "recipe": 3})[1]["goals"], [])

    def test_correct_a_goal_count_by_hand(self):
        self.post({"op": "set_goal", "character": "Demoenano", "recipe": 3, "n": 5})
        status, data = self.post({"op": "adjust_goal", "character": "Demoenano", "recipe": 3, "tried": 1, "made": 1})
        self.assertEqual(status, 200, data)
        self.assertEqual(data["goals"][0]["tally"], "[X] 1 creado, 1/5 gastados")
        self.assertEqual(self.post({"op": "adjust_goal", "character": "Demoenano", "recipe": 3, "tried": 9,
                                    "made": 0})[0], 400)
        self.assertEqual(self.post({"op": "adjust_goal", "character": "Demoenano", "recipe": 99, "tried": 1,
                                    "made": 0})[0], 404)

    def test_bad_writes(self):
        self.assertEqual(self.post({"op": "set_goal", "character": "Nadie", "recipe": 3, "n": 5})[0], 404)
        self.assertEqual(self.post({"op": "set_goal", "character": "Demoenano", "recipe": 999, "n": 5})[0], 404)
        self.assertEqual(self.post({"op": "set_goal", "character": "Demoenano", "recipe": 3, "n": 0})[0], 400)
        self.assertEqual(self.post({"op": "add_item", "item": "5001"})[0], 400)
        self.assertEqual(self.post({"op": "borrar_todo"})[0], 400)
        self.assertEqual(self.post(b"{nope")[0], 400)
        self.assertEqual(self.post(b"x" * 5000)[0], 413)

    def test_cross_site_writes_are_refused(self):
        evil = {"op": "add_item", "item": 5001}
        self.assertEqual(self.post(evil, **{"Sec-Fetch-Site": "cross-site"})[0], 403)
        self.assertEqual(self.post(evil, **{"Sec-Fetch-Site": None})[0], 403)  # writes demand same-origin
        self.assertEqual(self.post(evil, Origin="http://evil.example")[0], 403)
        self.assertEqual(self.post(evil, Origin=None)[0], 403)
        self.assertEqual(self.post(evil, **{"X-L2items": None})[0], 403)  # a plain form can not set it
        self.assertEqual(self.post(evil, **{"Content-Type": "text/plain"})[0], 415)
        self.assertEqual(self.post(evil, Host="evil.example")[0], 403)
        _, view = self.api("/api/watch")
        self.assertEqual([i["id"] for i in view["items"]], [5005])  # nothing was written
