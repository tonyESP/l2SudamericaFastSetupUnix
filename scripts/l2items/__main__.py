"""CLI of l2items (imperative edge): `PYTHONPATH=scripts python3 -m l2items <command>`; the launcher wraps it as
`./scripts/l2_ctl.sh items ...`. Exit codes: 0 ok, 1 not found / nothing to show, 2 usage or data error.
"""
import argparse
import os
import socket
import sqlite3
import sys
import threading
import time
import webbrowser
from collections.abc import Callable

from l2items import catalog, demo, service, views, watch, web
from l2items.store import Store, StoreMissing

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
DATA = os.path.join(ROOT, "data")
DEFAULT_PORT = 7781


class Paths:
    def __init__(self, args: argparse.Namespace) -> None:
        base = getattr(args, "dir", None)
        self.db = args.db or (os.path.join(base, "l2items.db") if base else os.path.join(DATA, "l2items.db"))
        cat_dir = base or os.path.join(DATA, "l2items")
        self.catalog = getattr(args, "catalog", None) or os.path.join(cat_dir, "catalog.json")
        self.overrides = os.path.join(cat_dir, "overrides.json")
        self.watch = os.path.join(cat_dir, "watch.json")


def _common(p: argparse.ArgumentParser) -> None:
    p.add_argument("--dir", help="carpeta con l2items.db y catalog.json (p. ej. la de `demo`)")
    p.add_argument("--db", help="base de datos (por defecto data/l2items.db)")
    p.add_argument("--catalog", help="catálogo (por defecto data/l2items/catalog.json)")


def _start_web(paths: Paths, port: int, report: Callable[[str], None]) -> Callable[[], None] | None:
    try:
        server = web.make_server(web.App(paths.db, paths.catalog, paths.overrides), "127.0.0.1", port)
    except OSError as exc:
        report(f"[l2items] web no disponible en 127.0.0.1:{port}: {exc}")
        return None
    threading.Thread(target=server.serve_forever, daemon=True).start()
    report(f"[l2items] web en http://127.0.0.1:{server.server_address[1]}/")

    def stop() -> None:
        server.shutdown()
        server.server_close()
    return stop


def cmd_service(args: argparse.Namespace) -> int:
    paths = Paths(args)
    lock = service.acquire_instance(args.runtime_dir or service.runtime_dir())
    if lock is None:
        print("[l2items] ya está en marcha", file=sys.stderr)
        return 0
    with lock:
        prune_finished_goals(paths, lambda m: print(m, file=sys.stderr))
        return service.run(paths.db, lambda: _start_web(paths, args.port, lambda m: print(m, file=sys.stderr)),
                           service.capture_argv(args.game_port, service.group_switch(service.find_binary("dumpcap"))))


def prune_finished_goals(paths: Paths, report: Callable[[str], None]) -> None:
    """Goals finished in an earlier session leave the watch list; never stops the service from starting."""
    try:
        cat = catalog.load(paths.catalog, paths.overrides)
        with Store(paths.db, readonly=True) as st:
            gone = watch.prune_finished(paths.watch, cat, st)
    except (catalog.CatalogMissing, catalog.CatalogError, StoreMissing, watch.WatchError, sqlite3.Error, OSError):
        return
    for g in gone:
        report(f"[l2items] objetivo terminado, fuera de la lista: {cat.name(cat.recipes[g.recipe_id].product_id)}")


def cmd_serve(args: argparse.Namespace) -> int:
    paths = Paths(args)
    stop = _start_web(paths, args.port, print)
    if stop is None:
        return 2
    if args.open:
        webbrowser.open(f"http://127.0.0.1:{args.port}/")
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        stop()
    return 0


def cmd_open(args: argparse.Namespace) -> int:
    """The browser on the running service, or a server of what is stored when none runs."""
    url = f"http://127.0.0.1:{args.port}/"
    try:
        socket.create_connection(("127.0.0.1", args.port), timeout=1).close()
    except OSError:
        args.open = True
        return cmd_serve(args)
    print(url)
    webbrowser.open(url)
    return 0


def cmd_stop(args: argparse.Namespace) -> int:
    pid = service.stop_running(args.runtime_dir or service.runtime_dir())
    print(f"[l2items] detenido (PID {pid})" if pid else "[l2items] no estaba en marcha")
    return 0


def cmd_demo(args: argparse.Namespace) -> int:
    db, cat = demo.seed(args.dir, time.time())
    print(f"demo: {db}\n      {cat}\nver:  PYTHONPATH=scripts python3 -m l2items serve --dir {args.dir} --port {DEFAULT_PORT}")
    return 0


def cmd_replay(args: argparse.Namespace) -> int:
    """A saved capture through the same pipeline as the live one (debugging; the capture must be yours)."""
    db = args.db or os.path.join(DATA, "l2items.db")
    svc = service.Service(db)
    with open(args.pcap, "rb") as f:
        svc.consume(f)
    status = svc.status()
    svc.finish()
    print(f"conexiones {status['flows']} (descifradas {status['ok']}, ignoradas {status['invalid']}, "
          f"con hueco {status['lost']}), paquetes {status['packets']}")
    print("personajes: " + (", ".join(status["characters"]) or "ninguno"))
    if svc.error:
        print(f"error: {svc.error}", file=sys.stderr)
        return 2
    return 0


def cmd_catalog(args: argparse.Namespace) -> int:
    paths = Paths(args)
    try:
        cat = catalog.fetch(paths.catalog)
    except (OSError, ValueError) as exc:
        print(f"[l2items] catálogo: {exc}", file=sys.stderr)
        return 2
    print(f"catálogo: {len(cat.items)} objetos, {len(cat.recipes)} recetas -> {paths.catalog}")
    return 0


def _load(paths: Paths) -> catalog.Catalog | None:
    try:
        return catalog.load(paths.catalog, paths.overrides)
    except catalog.CatalogMissing:
        print("[l2items] falta el catálogo: ./scripts/l2_ctl.sh items catalog", file=sys.stderr)
        return None


def _stock(paths: Paths, name: str | None) -> tuple[views.Stock, frozenset[int]] | None:
    """Usable materials and learned recipes of a character (none without one); None after printing why not."""
    if not name:
        return {}, frozenset()
    try:
        with Store(paths.db, readonly=True) as st:
            if name not in {c.name for c in st.characters()}:
                print(f"personaje desconocido: {name}", file=sys.stderr)
                return None
            return (views.stock(st.latest(name, "inventory"), st.latest(name, "warehouse")),
                    st.learned(name).recipe_ids)
    except StoreMissing:
        print("todavía no hay nada capturado", file=sys.stderr)
        return None


def cmd_status(args: argparse.Namespace) -> int:
    paths = Paths(args)
    try:
        with Store(paths.db, readonly=True) as st:
            cap, chars = st.capture_status(), st.characters()
    except StoreMissing:
        print("todavía no hay nada capturado")
        return 1
    print(f"captura: {'en marcha' if cap.get('capturing') else 'parada'}"
          + (f" — {cap['error']}" if cap.get("error") else ""))
    for c in chars:
        print(f"  {c.name:<16} inventario {_when(c.inventory_at)}, almacén {_when(c.warehouse_at)}"
              + ("  (posiblemente viejo)" if c.stale else ""))
    return 0


def _when(ts: float | None) -> str:
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(ts)) if ts else "—"


def cmd_inv(args: argparse.Namespace) -> int:
    paths = Paths(args)
    try:
        with Store(paths.db, readonly=True) as st:
            names = [c.name for c in st.characters()]
            name = args.character or (names[0] if names else None)
            if name not in names:
                print(f"personaje desconocido: {name}" if name else "todavía no hay nada capturado", file=sys.stderr)
                return 1
            assert name is not None
            inv, wh = st.latest(name, "inventory"), st.latest(name, "warehouse")
    except StoreMissing:
        print("todavía no hay nada capturado", file=sys.stderr)
        return 1
    data = views.items(_load(paths), name, inv, wh)
    rows = [r for r in data["items"] if not args.query or args.query.lower() in r["name"].lower()]
    print(f"{name}: {len(rows)} objetos")
    print(f"  {'Objeto':<44} {'Inventario':>12} {'Almacén':>12} {'Total':>12}")
    for r in rows:
        label = r["name"] + (f" +{r['enchant']}" if r["enchant"] else "") + (" (equipado)" if r["equipped"] else "")
        print(f"  {label[:44]:<44} {r['inventory']:>12,} {r['warehouse']:>12,} {r['total']:>12,}".replace(",", "."))
    return 0


def cmd_craft(args: argparse.Namespace) -> int:
    paths = Paths(args)
    cat = _load(paths)
    found_stock = _stock(paths, args.character)
    if cat is None or found_stock is None:
        return 1
    stock, learned = found_stock
    found = cat.search_recipes(args.query)
    if not found:
        print(f"ninguna receta coincide con «{args.query}»", file=sys.stderr)
        return 1
    owned = views.owned(cat, stock, learned)
    recipe = min(found, key=lambda r: (r.id not in owned, -r.success_rate, r.id))
    data = views.plan(cat, stock, recipe.id, args.n, "successes" if args.exitos else "attempts", not args.no_expand,
                      learned)
    r = data["recipe"]
    mine = "aprendida" if r["learned"] else "propia" if r["owned"] else "que no tienes"
    print(f"{r['name']} ({r['rate']} %, receta {mine}): {data['attempts']} intentos, "
          f"{data['expected_products']:.0f} productos esperados, {data['mp']} MP")
    if len(found) > 1:
        print("  otras: " + "; ".join(f"{cat.name(x.product_id)} {x.success_rate} % (id {x.id})" for x in found[:6]
                                      if x.id != recipe.id))
    print(f"  {'Material':<36} {'Necesario':>11} {'Inventario':>11} {'Almacén':>11} {'Falta':>11}")
    for b in data["base"]:
        print(f"  {b['name'][:36]:<36} {b['need']:>11,} {b['stock_inventory']:>11,} {b['stock_warehouse']:>11,} "
              f"{b['missing'] if b['missing'] else '✓':>11}".replace(",", "."))
    for c in data["crafts"]:
        print(f"  antes: {c['attempts']} intentos de {c['name']}" + ("" if c["owned"] else " (receta que no tienes)"))
    print("Tienes todo." if data["complete"] else "Falta material.")
    return 0


def _goal_target(paths: Paths, cat: catalog.Catalog | None, args: argparse.Namespace) -> tuple[str, int] | None:
    """(character, recipe id) for `watch goal|rm-goal`; None after printing why not."""
    if cat is None:
        print("[l2items] falta el catálogo: ./scripts/l2_ctl.sh items catalog", file=sys.stderr)
        return None
    query = " ".join(args.items)
    found = cat.search_recipes(query)
    if not found:
        print(f"[l2items] ninguna receta coincide con «{query}»", file=sys.stderr)
        return None
    name = args.character
    if not name:
        try:
            with Store(paths.db, readonly=True) as st:
                names = [c.name for c in st.characters()]
        except StoreMissing:
            names = []
        if len(names) != 1:
            print("[l2items] di de qué personaje con --character", file=sys.stderr)
            return None
        name = names[0]
    learned: frozenset[int] = frozenset()
    stock: views.Stock = {}
    got = _stock(paths, name)
    if got is None:
        return None
    stock, learned = got
    owned = views.owned(cat, stock, learned)
    recipe = min(found, key=lambda r: (r.id not in owned, -r.success_rate, r.id))
    return name, recipe.id


def cmd_watch(args: argparse.Namespace) -> int:
    paths = Paths(args)
    try:
        cat: catalog.Catalog | None = catalog.load(paths.catalog, paths.overrides)
    except catalog.CatalogMissing:
        cat = None  # ids still work
    try:
        if args.action in ("goal", "rm-goal"):
            target = _goal_target(paths, cat, args)
            if target is None or cat is None:
                return 1
            name, recipe_id = target
            product = cat.name(cat.recipes[recipe_id].product_id)
            if args.action == "goal":
                goal = watch.Goal(name, recipe_id, args.n, "successes" if args.exitos else "attempts", not args.no_expand)
                try:  # a goal set again after it finished starts a new count
                    with Store(paths.db, readonly=True) as st:
                        watch.set_goal(paths.watch, goal, cat=cat, st=st)
                except StoreMissing:
                    watch.set_goal(paths.watch, goal)
                print(f"vigilando lo que falta para {product} ({args.n} {'éxitos' if args.exitos else 'intentos'}, {name})")
            elif watch.remove_goal(paths.watch, name, recipe_id):
                print(f"ya no se vigila {product} ({name})")
            else:
                print(f"no había objetivo para {product} ({name})")
            return 0
        if args.action == "add":
            ids = watch.add(paths.watch, cat, args.items)
            print("vigilando: " + ", ".join(cat.name(i) if cat else f"#{i}" for i in ids))
        elif args.action == "rm":
            ids = watch.remove(paths.watch, cat, args.items)
            print("ya no se vigila: " + ", ".join(cat.name(i) if cat else f"#{i}" for i in ids))
        items = sorted(watch.load(paths.watch).items)
    except watch.WatchError as exc:
        print(f"[l2items] {exc}", file=sys.stderr)
        return 1
    if args.action == "list":
        goals = watch.load(paths.watch).goals
        if not items and not goals:
            print("no vigilas nada: l2_ctl.sh items watch add \"<nombre o id>\" | watch goal \"<receta>\" -n N")
        for i in items:
            print(f"  {cat.name(i) if cat else f'#{i}'} ({i})")
        if goals and cat is not None:
            try:
                with Store(paths.db, readonly=True) as st:
                    for p in watch.progress_all(cat, st, goals):
                        unit = "éxitos" if p["mode"] == "successes" else "intentos"
                        if p["finished"]:
                            state = "terminado"
                        else:
                            state = "¡listo para fabricar!" if p["complete"] else f"{p['covered']:.0%} reunido"
                        print(f"  {p['character']}: {p['name']}, {p['n']} {unit} — {watch.tally(p)} — {state}")
                        for m in p["materials"]:
                            print(f"      {m['name']:<36} {m['have']:>9,}/{m['need']:<9,} falta {m['missing']:,}".replace(",", "."))
            except StoreMissing:
                print("  (objetivos guardados; sin datos capturados todavía)")
    return 0


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="l2items", description="Inventario, almacén y recetas de tus personajes.")
    sub = parser.add_subparsers(dest="cmd", required=True, metavar="{service,serve,open,stop,demo,replay,catalog,status,inv,craft,watch}")
    p = sub.add_parser("service", help="captura + web durante la sesión de juego (lo lanza l2_ctl.sh run)")
    _common(p)
    p.add_argument("--port", type=int, default=DEFAULT_PORT)
    p.add_argument("--game-port", type=int, default=7777)
    p.add_argument("--runtime-dir")
    p.set_defaults(func=cmd_service)
    p = sub.add_parser("serve", help="solo la web, con lo ya guardado")
    _common(p)
    p.add_argument("--port", type=int, default=DEFAULT_PORT)
    p.add_argument("--open", action="store_true", help="abrir el navegador")
    p.set_defaults(func=cmd_serve)
    p = sub.add_parser("open", help="abrir la web (la del servicio, o servir lo guardado si no corre)")
    _common(p)
    p.add_argument("--port", type=int, default=DEFAULT_PORT)
    p.set_defaults(func=cmd_open)
    p = sub.add_parser("stop", help="parar el servicio (si no, se para solo al cerrar el juego)")
    p.add_argument("--runtime-dir")
    p.set_defaults(func=cmd_stop)
    p = sub.add_parser("demo", help="datos inventados en una carpeta, para ver y probar sin el juego")
    p.add_argument("--dir", required=True)
    p.set_defaults(func=cmd_demo)
    p = sub.add_parser("replay", help="pasar una captura pcap propia por el mismo camino que la captura en vivo")
    p.add_argument("pcap")
    p.add_argument("--db")
    p.set_defaults(func=cmd_replay)
    p = sub.add_parser("catalog", help="descargar y generar el catálogo (commit fijo, SHA-256)")
    _common(p)
    p.set_defaults(func=cmd_catalog)
    p = sub.add_parser("status", help="estado de la captura y personajes guardados")
    _common(p)
    p.set_defaults(func=cmd_status)
    p = sub.add_parser("inv", help="objetos de un personaje (inventario + almacén)")
    p.add_argument("character", nargs="?")
    p.add_argument("--buscar", dest="query")
    _common(p)
    p.set_defaults(func=cmd_inv)
    p = sub.add_parser("craft", help="lo necesario / tengo / falta para N intentos de una receta")
    p.add_argument("query", help="nombre (o parte) del producto o la receta")
    p.add_argument("-n", type=int, default=1)
    p.add_argument("--exitos", action="store_true", help="N es el número de éxitos, no de intentos")
    p.add_argument("--no-expand", action="store_true", help="no fabricar intermedios")
    p.add_argument("--character")
    _common(p)
    p.set_defaults(func=cmd_craft)
    p = sub.add_parser("watch", help="objetos vigilados: aviso por el MSN del juego cuando te cae uno")
    p.add_argument("action", nargs="?", choices=("list", "add", "rm", "goal", "rm-goal"), default="list")
    p.add_argument("items", nargs="*", help="objetos (nombre exacto, parte única o id) o, con goal, la receta")
    p.add_argument("-n", type=int, default=1, help="goal: intentos (o éxitos con --exitos)")
    p.add_argument("--exitos", action="store_true")
    p.add_argument("--no-expand", action="store_true", help="goal: no fabricar intermedios")
    p.add_argument("--character")
    _common(p)
    p.set_defaults(func=cmd_watch)
    args = parser.parse_args(argv)
    if getattr(args, "action", "list") in ("add", "rm", "goal", "rm-goal") and not args.items:
        parser.error("di qué objetos (nombre o id) o qué receta")
    if getattr(args, "n", 1) < 1:
        parser.error("-n debe ser al menos 1")
    rc: int = args.func(args)
    return rc


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
