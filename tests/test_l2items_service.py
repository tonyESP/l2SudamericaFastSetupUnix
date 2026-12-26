#!/usr/bin/env python3
"""scripts/l2items/service.py and __main__.py: capture -> store pipeline, lifetime, single instance and CLI."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # tests/: l2items_fixtures, launcher_tree
import io  # noqa: E402
import json  # noqa: E402
import subprocess  # noqa: E402
import tempfile  # noqa: E402
import threading  # noqa: E402
import time  # noqa: E402
import unittest  # noqa: E402
from contextlib import redirect_stderr, redirect_stdout  # noqa: E402

from l2items_fixtures import (CHAR_SELECT_INFO, ROOT, char_selected, inventory_update, item, item_list, recipe_book, server_stream,  # noqa: E402
                              s2c_segments, warehouse, wh_item, write_pcap)
from l2items import service  # noqa: E402
from l2items import __main__ as cli  # noqa: E402
from l2items.store import Store  # noqa: E402
from l2items.tracker import Delta, RecipeBook  # noqa: E402


def session_pcap(path, name="Inventado"):
    stream = server_stream([CHAR_SELECT_INFO, char_selected(name), item_list([item(57, 10, object_id=1)]),
                            inventory_update([(2, 57, 15, 1)]), warehouse(1, [wh_item(1868, 40)]),
                            recipe_book([3, 17])])
    write_pcap(path, 276, s2c_segments(stream))


class TestPipeline(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = os.path.join(self.tmp.name, "l2items.db")
        self.pcap = os.path.join(self.tmp.name, "s.pcap")
        session_pcap(self.pcap)

    def tearDown(self):
        self.tmp.cleanup()

    def test_replay_stores_the_final_state(self):
        with open(self.pcap, "rb") as f:
            svc = service.Service(self.db)
            svc.consume(f)
            svc.finish()
        with Store(self.db, readonly=True) as st:
            self.assertEqual(st.latest("Inventado", "inventory").items, ((57, 0, False, 15),))
            self.assertEqual(st.latest("Inventado", "warehouse").items, ((1868, 0, False, 40),))
            self.assertEqual(st.learned("Inventado").recipe_ids, frozenset({3, 17}))
            self.assertFalse(st.characters()[0].stale)  # a recipe book is not a lost flow
            self.assertEqual(len(st.sessions("Inventado")), 1)
            self.assertEqual(st.gains("Inventado", 0, 2 ** 40), [(57, 5, 0)])  # 10 at login -> 15
            cap = st.capture_status()
        self.assertFalse(cap["capturing"])
        self.assertEqual(cap["ok"], 1)

    def test_capture_process_feeds_the_store(self):
        svc = service.Service(self.db)
        rc = svc.capture(["cat", self.pcap], threading.Event())
        svc.finish()
        self.assertEqual(rc, 0)
        with Store(self.db, readonly=True) as st:
            self.assertEqual([c.name for c in st.characters()], ["Inventado"])

    def test_missing_capture_tool_is_a_status_not_a_crash(self):
        svc = service.Service(self.db)
        rc = svc.capture(["/nonexistent/dumpcap"], threading.Event())
        self.assertNotEqual(rc, 0)
        with Store(self.db, readonly=True) as st:
            self.assertIn("items setup", st.capture_status()["error"])

    def test_capture_tool_failing_reports_its_message(self):
        svc = service.Service(self.db)
        rc = svc.capture([sys.executable, "-c", "import sys; sys.stderr.write('You do not have permission\\n'); sys.exit(1)"],
                         threading.Event())
        self.assertNotEqual(rc, 0)
        with Store(self.db, readonly=True) as st:
            self.assertIn("permission", st.capture_status()["error"])

    def test_a_storage_error_is_reported_and_the_capture_goes_on(self):
        import sqlite3
        svc = service.Service(self.db)
        real_save = svc.store.save
        calls = []

        def flaky(snapshot):
            calls.append(snapshot.kind)
            if len(calls) == 1:
                raise sqlite3.OperationalError("database or disk is full")
            return real_save(snapshot)
        svc.store.save = flaky
        with open(self.pcap, "rb") as f:
            svc.consume(f)
        self.assertIn("disk is full", svc.error)
        svc.finish()
        with Store(self.db, readonly=True) as st:
            self.assertIsNotNone(st.latest("Inventado", "warehouse"))  # later snapshots still stored

    def test_capture_goes_through_sg_while_the_group_is_not_active_yet(self):
        # just added to "wireshark" but the session predates it: sg switches to the group without relogin
        argv = service.capture_argv(7777, via_group="wireshark")
        self.assertEqual(argv[:3], ["sg", "wireshark", "-c"])
        self.assertIn("dumpcap -i any -f 'tcp src port 7777' -P -w - -q", argv[3])
        self.assertEqual(service.capture_argv(7777)[0], "dumpcap")

    def test_group_switch_needed_only_for_a_member_without_the_active_group(self):
        def need(executable, member):
            return service.group_switch("/usr/bin/dumpcap", access=lambda p, m: executable,
                                        group_of=lambda p: "wireshark", members=lambda g: ["floky"] if member else [],
                                        user="floky", has_sg=True)
        self.assertIsNone(need(executable=True, member=True))
        self.assertEqual(need(executable=False, member=True), "wireshark")
        self.assertIsNone(need(executable=False, member=False))  # not a member: sg would ask for a password

    def test_the_binary_is_found_even_when_not_executable_yet(self):
        # dumpcap is root:wireshark 0750: shutil.which skips it for a session without the group
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "dumpcap")
            with open(path, "w") as f:
                f.write("#!/bin/sh\n")
            os.chmod(path, 0o640)
            self.assertEqual(service.find_binary("dumpcap", d), path)
            self.assertIsNone(service.find_binary("nada", d))

    def test_stop_also_ends_a_capture_behind_a_wrapper(self):
        # sg -> sh -> dumpcap: killing only the wrapper left dumpcap holding the pipe and the service hung
        with tempfile.TemporaryDirectory() as d:
            svc = service.Service(os.path.join(d, "x.db"))
            stop = threading.Event()
            argv = ["sh", "-c", "sh -c 'sleep 30' & wait"]
            t = threading.Thread(target=svc.capture, args=(argv, stop), daemon=True)
            t.start()
            time.sleep(0.5)
            started = time.monotonic()
            stop.set()
            t.join(10)
            self.assertFalse(t.is_alive(), "capture did not return after stop")
            self.assertLess(time.monotonic() - started, 5)
            svc.finish()

    def test_capture_argv_reads_only_the_server_side(self):
        argv = service.capture_argv(7777)
        self.assertEqual(argv[0], "dumpcap")
        self.assertIn("tcp src port 7777", argv)
        self.assertIn("-P", argv)  # classic pcap, never pcapng
        self.assertEqual(argv[argv.index("-w") + 1], "-")  # to the pipe: no traffic on disk


class TestLifetime(unittest.TestCase):
    def test_watchdog_stops_after_the_game_is_gone(self):
        stop = threading.Event()
        seen = iter([False, True, True, False, False, False, False])
        dog = service.Watchdog(lambda: next(seen, False), stop, grace=0.02, startup_grace=10, interval=0.01)
        t = threading.Thread(target=dog.run)
        t.start()
        t.join(2)
        self.assertTrue(stop.is_set())
        self.assertFalse(t.is_alive())

    def test_watchdog_gives_up_if_the_game_never_starts(self):
        stop = threading.Event()
        dog = service.Watchdog(lambda: False, stop, grace=10, startup_grace=0.03, interval=0.01)
        dog.run()
        self.assertTrue(stop.is_set())

    def test_l2_running_reads_proc(self):
        with tempfile.TemporaryDirectory() as proc:
            os.makedirs(os.path.join(proc, "42"))
            with open(os.path.join(proc, "42", "cmdline"), "wb") as f:
                f.write(b"Z:\\games\\l2\\system\\L2.exe\x00")
            os.makedirs(os.path.join(proc, "43"))
            with open(os.path.join(proc, "43", "cmdline"), "wb") as f:
                f.write(b"python3\x00l2items\x00")
            self.assertTrue(service.l2_running(proc))
            os.remove(os.path.join(proc, "42", "cmdline"))
            self.assertFalse(service.l2_running(proc))

    def test_single_instance(self):
        with tempfile.TemporaryDirectory() as run:
            first = service.acquire_instance(run)
            self.assertIsNotNone(first)
            self.assertIsNone(service.acquire_instance(run))
            self.assertEqual(os.stat(run).st_mode & 0o077, 0)
            first.close()
            again = service.acquire_instance(run)
            self.assertIsNotNone(again)
            again.close()


class TestStop(unittest.TestCase):
    def test_stop_signals_only_the_instance_holding_the_lock(self):
        with tempfile.TemporaryDirectory() as run:
            self.assertIsNone(service.stop_running(run))  # nothing running
            env = dict(os.environ, PYTHONPATH=os.path.join(ROOT, "scripts"))
            child = subprocess.Popen([sys.executable, "-c",
                                      "import sys, time; from l2items import service; "
                                      "l = service.acquire_instance(sys.argv[1]); print('ok', flush=True); "
                                      "time.sleep(60)", run, "l2items"],
                                     stdout=subprocess.PIPE, text=True, env=env)
            try:
                self.assertEqual(child.stdout.readline().strip(), "ok")
                self.assertEqual(service.stop_running(run), child.pid)
                self.assertEqual(child.wait(10), -15)
            finally:
                child.kill()
                child.stdout.close()
                child.wait()

    def test_a_stale_pid_file_is_ignored(self):
        with tempfile.TemporaryDirectory() as run:
            with open(os.path.join(run, "service.lock"), "w") as f:
                f.write(f"{os.getpid()}\n")  # not locked: no instance, and this process must survive
            self.assertIsNone(service.stop_running(run))


class TestCli(unittest.TestCase):
    def test_demo_then_inventory_and_craft_in_the_terminal(self):
        with tempfile.TemporaryDirectory() as tmp:
            with redirect_stdout(io.StringIO()):
                self.assertEqual(cli.main(["demo", "--dir", tmp]), 0)
            with redirect_stdout(io.StringIO()) as out:
                self.assertEqual(cli.main(["inv", "Demoenano", "--dir", tmp]), 0)
            self.assertIn("Mineral de prueba", out.getvalue())
            self.assertIn("252", out.getvalue())
            with redirect_stdout(io.StringIO()) as out:
                self.assertEqual(cli.main(["craft", "espada", "-n", "3", "--exitos", "--character", "Demoenano",
                                           "--dir", tmp]), 0)
            text = out.getvalue()
            self.assertIn("Espada de prueba", text)
            self.assertIn("Falta", text)
            self.assertIn("100 %, receta aprendida", text)  # the learned 100 % recipe wins over the held 60 % one
            with redirect_stdout(io.StringIO()) as out:
                self.assertEqual(cli.main(["inv", "Nadie", "--dir", tmp]), 1)

    def test_watch_add_list_remove_in_the_terminal(self):
        with tempfile.TemporaryDirectory() as tmp:
            with redirect_stdout(io.StringIO()):
                cli.main(["demo", "--dir", tmp])
            with redirect_stdout(io.StringIO()) as out:
                self.assertEqual(cli.main(["watch", "add", "gema de prueba", "10510", "--dir", tmp]), 0)
            self.assertIn("Gema de prueba", out.getvalue())
            with redirect_stdout(io.StringIO()) as out:
                self.assertEqual(cli.main(["watch", "--dir", tmp]), 0)  # list by default
            self.assertIn("Gema de prueba (5005)", out.getvalue())
            self.assertIn("#10510 (10510)", out.getvalue())
            with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()) as err:
                self.assertEqual(cli.main(["watch", "add", "de prueba", "--dir", tmp]), 1)
            self.assertIn("ambiguo", err.getvalue())
            with redirect_stdout(io.StringIO()):
                self.assertEqual(cli.main(["watch", "rm", "5005", "--dir", tmp]), 0)
            with open(os.path.join(tmp, "watch.json"), encoding="utf-8") as f:
                self.assertIn("10510", f.read())

    def test_watch_a_recipe_goal_in_the_terminal(self):
        with tempfile.TemporaryDirectory() as tmp:
            with redirect_stdout(io.StringIO()):
                cli.main(["demo", "--dir", tmp])
            with redirect_stdout(io.StringIO()) as out:
                self.assertEqual(cli.main(["watch", "goal", "lingote", "-n", "5", "--character", "Demoenano",
                                           "--dir", tmp]), 0)
            self.assertIn("Lingote de prueba", out.getvalue())
            with redirect_stdout(io.StringIO()) as out:
                self.assertEqual(cli.main(["watch", "--dir", tmp]), 0)
            text = out.getvalue()
            self.assertIn("Demoenano: Lingote de prueba, 5 intentos", text)
            self.assertIn("Mineral de prueba", text)  # what it needs / has / misses
            with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()) as err:
                self.assertEqual(cli.main(["watch", "goal", "lingote", "-n", "5", "--dir", tmp]), 1)
            self.assertIn("--character", err.getvalue())  # two characters captured: say which
            with redirect_stdout(io.StringIO()):
                self.assertEqual(cli.main(["watch", "rm-goal", "lingote", "--character", "Demoenano", "--dir", tmp]), 0)
            with open(os.path.join(tmp, "watch.json"), encoding="utf-8") as f:
                self.assertEqual(json.load(f)["goals"], [])

    def test_the_service_start_takes_finished_goals_out(self):
        # a finished goal stays visible for the session it finished in and leaves the list at the next start
        with tempfile.TemporaryDirectory() as tmp:
            with redirect_stdout(io.StringIO()):
                cli.main(["demo", "--dir", tmp])
                cli.main(["watch", "goal", "lingote", "-n", "2", "--character", "Demoenano", "--dir", tmp])
            with Store(os.path.join(tmp, "l2items.db")) as st:
                st.save_recipe_book(RecipeBook("Demoenano", True, (2, 3), time.time()))  # the demo book lacks 3
                st.record_delta(Delta("Demoenano", time.time() + 5, ((5001, -4), (5003, -2), (5004, 1))))
            with redirect_stdout(io.StringIO()) as out:
                self.assertEqual(cli.main(["watch", "--dir", tmp]), 0)
            self.assertIn("1 creado, 1/2 gastados", out.getvalue())
            messages: list = []
            cli.prune_finished_goals(cli.Paths(cli.argparse.Namespace(dir=tmp, db=None, catalog=None)), messages.append)
            with open(os.path.join(tmp, "watch.json"), encoding="utf-8") as f:
                self.assertEqual(json.load(f)["goals"], [])
            self.assertIn("Lingote de prueba", messages[0])

    def test_pruning_never_fails_the_service_start(self):
        with tempfile.TemporaryDirectory() as tmp:  # nothing captured, no catalog, no list
            messages: list = []
            cli.prune_finished_goals(cli.Paths(cli.argparse.Namespace(dir=tmp, db=None, catalog=None)), messages.append)
            self.assertEqual(messages, [])

    def test_replay_command(self):
        with tempfile.TemporaryDirectory() as tmp:
            pcap = os.path.join(tmp, "s.pcap")
            session_pcap(pcap)
            with redirect_stdout(io.StringIO()) as out:
                self.assertEqual(cli.main(["replay", pcap, "--db", os.path.join(tmp, "x.db")]), 0)
            self.assertIn("Inventado", out.getvalue())

    def test_runs_as_a_module(self):
        env = dict(os.environ, PYTHONPATH=os.path.join(ROOT, "scripts"))
        res = subprocess.run([sys.executable, "-m", "l2items", "--help"], capture_output=True, text=True, env=env,
                             timeout=30)
        self.assertEqual(res.returncode, 0, res.stderr)
        for cmd in ("service", "serve", "open", "stop", "demo", "replay", "catalog", "inv", "craft", "status", "watch"):
            self.assertIn(cmd, res.stdout)


if __name__ == "__main__":
    unittest.main()
