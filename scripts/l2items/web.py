"""Local read-only web of l2items: a fixed set of static files and a small JSON API (spec §4, §5).

Security: loopback only; the Host header must name this server (DNS rebinding); Sec-Fetch-Site must be
same-origin or none; GET/HEAD only; static files from a fixed map (no paths from the request reach the disk);
the database is opened read-only per request; strict CSP and no CORS. `App.handle` is the API without HTTP,
so tests and agents can call it directly.
"""
import ipaddress
import json
import os
import threading
import time
import urllib.parse
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, TypeGuard

from l2items import catalog, views, watch
from l2items.catalog import Catalog
from l2items.store import SnapshotRow, Store, StoreMissing

STATIC_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")
STATIC = {  # URL path -> (file, content type). Nothing else is ever served from disk.
    "/": ("index.html", "text/html; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/app.css": ("app.css", "text/css; charset=utf-8"),
    "/favicon.svg": ("favicon.svg", "image/svg+xml"),
}
CSP = ("default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; connect-src 'self'; "
       "base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
SECURITY_HEADERS = {
    "Content-Security-Policy": CSP,
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Cross-Origin-Opener-Policy": "same-origin",
    "Cross-Origin-Resource-Policy": "same-origin",
    "X-Frame-Options": "DENY",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=(), usb=()",
}
ALLOWED_FETCH_SITES = {"same-origin", "none"}
MAX_N = 100_000
MAX_BODY = 4096  # the only write (POST /api/watch) carries a tiny JSON object
WRITE_HEADER = "X-L2items"  # custom header: a cross-site page cannot send it without a CORS preflight (never answered)

Query = dict[str, list[str]]
Response = tuple[int, dict[str, Any]]


class Forbidden(PermissionError):
    pass


class BadRequest(ValueError):
    """400: the query is wrong."""


class NotFound(LookupError):
    """404: no such character, recipe or data yet."""


class Unavailable(RuntimeError):
    """503: the catalog is missing or unreadable."""


def _one(query: Query, key: str, default: str | None = None) -> str | None:
    values = query.get(key)
    return values[0] if values else default


def _time(query: Query, key: str) -> float:
    """A Unix time (seconds, decimals allowed) within a sane range."""
    try:
        value = float(_one(query, key) or "")
    except ValueError:
        raise BadRequest(f"'{key}' debe ser un instante (segundos Unix)") from None
    if not 0 <= value <= 2 ** 40:
        raise BadRequest(f"'{key}' fuera de rango")
    return value


def _int(query: Query, key: str, lo: int, hi: int) -> int:
    raw = _one(query, key)
    try:
        value = int(raw or "")
    except ValueError:
        raise BadRequest(f"'{key}' debe ser un número") from None
    if not lo <= value <= hi:
        raise BadRequest(f"'{key}' fuera de rango ({lo}–{hi})")
    return value


class App:
    def __init__(self, db_path: str, catalog_path: str, overrides_path: str | None = None) -> None:
        self.db_path = db_path
        self.catalog_path = catalog_path
        self.overrides_path = overrides_path
        self.watch_path = os.path.join(os.path.dirname(catalog_path), "watch.json")  # next to the catalog
        self._lock = threading.Lock()  # catalog reload
        self._write_lock = threading.Lock()  # watch.json read-modify-write
        self._catalog: Catalog | None = None
        self._catalog_key: tuple[float, float] | None = None
        self._catalog_error: str | None = None

    def catalog(self) -> Catalog | None:
        """The catalog, reloaded when its files change; None (with the reason kept) if it cannot be loaded."""
        def mtime(p: str | None) -> float:
            return os.path.getmtime(p) if p and os.path.exists(p) else 0.0
        key = (mtime(self.catalog_path), mtime(self.overrides_path))
        with self._lock:
            if key != self._catalog_key:
                self._catalog_key = key
                try:
                    self._catalog, self._catalog_error = catalog.load(self.catalog_path, self.overrides_path), None
                except catalog.CatalogMissing:
                    self._catalog, self._catalog_error = None, "falta el catálogo: ./scripts/l2_ctl.sh items catalog"
                except (OSError, ValueError) as exc:
                    self._catalog, self._catalog_error = None, f"catálogo ilegible: {exc}"
            return self._catalog

    def _store(self) -> Store | None:
        try:
            return Store(self.db_path, readonly=True)
        except StoreMissing:
            return None

    def handle(self, path: str, query: Query) -> Response:
        routes = {"/api/status": self._status, "/api/items": self._items, "/api/recipes": self._recipes,
                  "/api/craft": self._craft, "/api/periods": self._periods, "/api/gains": self._gains,
                  "/api/watch": self._watch_view}
        route = routes.get(path)
        if route is None:
            return HTTPStatus.NOT_FOUND, {"error": "no existe"}
        try:
            return HTTPStatus.OK, route(query)
        except BadRequest as exc:
            return HTTPStatus.BAD_REQUEST, {"error": str(exc)}
        except NotFound as exc:
            return HTTPStatus.NOT_FOUND, {"error": str(exc)}
        except Unavailable as exc:
            return HTTPStatus.SERVICE_UNAVAILABLE, {"error": str(exc)}

    def _need_catalog(self) -> Catalog:
        cat = self.catalog()
        if cat is None:
            raise Unavailable(self._catalog_error or "sin catálogo")
        return cat

    def _character(self, name: str) -> tuple[SnapshotRow | None, SnapshotRow | None, frozenset[int]]:
        """Latest inventory, latest warehouse and learned recipes of a captured character."""
        st = self._store()
        if st is None:
            raise NotFound("todavía no hay nada capturado")
        with st:
            if name not in {c.name for c in st.characters()}:
                raise NotFound(f"personaje desconocido: {name}")
            return st.latest(name, "inventory"), st.latest(name, "warehouse"), st.learned(name).recipe_ids

    def _stock(self, query: Query) -> tuple[views.Stock, frozenset[int]]:
        """The character's usable materials and learned recipes; none when the query names no character."""
        name = _one(query, "character")
        if not name:
            return {}, frozenset()
        inventory, warehouse, learned = self._character(name)
        return views.stock(inventory, warehouse), learned

    def _watch_view(self, query: Query) -> dict[str, Any]:
        """Watched items and recipe goals (of one character, or all), goals with their progress now."""
        try:
            wl = watch.load(self.watch_path)
        except watch.WatchError as exc:
            raise Unavailable(str(exc)) from None
        cat = self.catalog()
        name = _one(query, "character")
        items = [{"id": i, "name": cat.name(i) if cat else f"#{i}"} for i in sorted(wl.items)]
        mine = [g for g in wl.goals if not name or g.character == name]
        st = self._store()
        try:
            known = watch.progress_all(cat, st, mine) if cat is not None and st is not None else []
            by_key = {(p["character"], p["recipe"]): p for p in known}
            goals = [by_key.get((g.character, g.recipe_id)) or
                     {"character": g.character, "recipe": g.recipe_id, "n": g.n, "mode": g.mode, "expand": g.expand,
                      "since": g.since, "name": f"receta {g.recipe_id}", "materials": [], "complete": False,
                      "covered": 0.0, "attempts": g.n, "tried": 0, "made": 0, "finished": False, "left": g.n}
                     for g in mine]
            for p in goals:
                p["tally"] = watch.tally(p)
        finally:
            if st is not None:
                st.close()
        return {"items": items, "goals": goals}

    def write(self, path: str, body: Any) -> Response:
        """The web's only write: edit data/l2items/watch.json; returns the new watch view."""
        if path != "/api/watch":
            return HTTPStatus.METHOD_NOT_ALLOWED, {"error": "solo lectura"}
        try:
            if not isinstance(body, dict):
                raise BadRequest("se esperaba un objeto JSON")
            op = body.get("op")
            with self._write_lock:
                if op in ("add_item", "remove_item"):
                    item = body.get("item")
                    if not isinstance(item, int) or isinstance(item, bool) or not 0 < item < 2 ** 31:
                        raise BadRequest("'item' es un id numérico")
                    (watch.add if op == "add_item" else watch.remove)(self.watch_path, None, [str(item)])
                elif op in ("set_goal", "remove_goal"):
                    name, recipe = body.get("character"), body.get("recipe")
                    if not isinstance(name, str) or not isinstance(recipe, int) or isinstance(recipe, bool):
                        raise BadRequest("'character' y 'recipe' son obligatorios")
                    if op == "remove_goal":
                        watch.remove_goal(self.watch_path, name, recipe)
                    else:
                        cat = self._need_catalog()
                        if recipe not in cat.recipes:
                            raise NotFound(f"receta desconocida: {recipe}")
                        self._character(name)  # NotFound if never captured
                        n, mode = body.get("n"), body.get("mode", "attempts")
                        if not isinstance(n, int) or isinstance(n, bool) or not isinstance(mode, str):
                            raise BadRequest("'n' es un número")
                        st = self._store()
                        try:  # a goal set again after it finished starts a new count
                            watch.set_goal(self.watch_path, watch.Goal(name, recipe, n, mode, bool(body.get("expand", True))),
                                           cat=cat, st=st)
                        finally:
                            if st is not None:
                                st.close()
                elif op == "adjust_goal":
                    name, recipe = body.get("character"), body.get("recipe")
                    tried, made = body.get("tried"), body.get("made")
                    if not (isinstance(name, str) and _is_int(recipe) and _is_int(tried) and _is_int(made)):
                        raise BadRequest("'character', 'recipe', 'tried' y 'made' son obligatorios")
                    st = self._store()
                    if st is None:
                        raise NotFound("sin datos capturados")
                    try:
                        if not watch.adjust_goal(self.watch_path, self._need_catalog(), st, name, recipe, tried, made):
                            raise NotFound(f"no vigilas la receta {recipe} de {name}")
                    finally:
                        st.close()
                else:
                    raise BadRequest("'op' es add_item, remove_item, set_goal, remove_goal o adjust_goal")
            return HTTPStatus.OK, self._watch_view({})
        except (BadRequest, watch.WatchError) as exc:
            return HTTPStatus.BAD_REQUEST, {"error": str(exc)}
        except NotFound as exc:
            return HTTPStatus.NOT_FOUND, {"error": str(exc)}
        except Unavailable as exc:
            return HTTPStatus.SERVICE_UNAVAILABLE, {"error": str(exc)}

    def _watched(self) -> list[int]:
        try:
            return sorted(watch.load(self.watch_path).items)
        except watch.WatchError:
            return []

    def _status(self, _query: Query) -> dict[str, Any]:
        cat = self.catalog()
        info: dict[str, Any] = {"ok": cat is not None, "error": self._catalog_error}
        if cat:
            info.update(source=dict(cat.source), items=len(cat.items), recipes=len(cat.recipes))
        st = self._store()
        if st is None:
            return {"revision": 0, "capture": {}, "characters": [], "catalog": info, "watched": self._watched()}
        with st:
            return {"revision": st.revision(), "capture": st.capture_status(),
                    "characters": [views.character(c) for c in st.characters()], "catalog": info,
                    "watched": self._watched()}

    def _items(self, query: Query) -> dict[str, Any]:
        name = _one(query, "character")
        if not name:
            raise BadRequest("falta 'character'")
        inventory, warehouse, _learned = self._character(name)
        return views.items(self.catalog(), name, inventory, warehouse)

    def _recipes(self, query: Query) -> dict[str, Any]:
        cat = self._need_catalog()
        scope = _one(query, "scope", "mine")
        if scope not in ("mine", "all"):
            raise BadRequest("'scope' es mine o all")
        stock, learned = self._stock(query)
        return views.recipes(cat, stock, _one(query, "q", "") or "", scope, learned=learned)

    def _craft(self, query: Query) -> dict[str, Any]:
        cat = self._need_catalog()
        recipe_id = _int(query, "recipe", 0, 2 ** 31)
        n = _int(query, "n", 1, MAX_N)
        mode = _one(query, "mode", "attempts") or "attempts"
        if mode not in ("attempts", "successes"):
            raise BadRequest("'mode' es attempts o successes")
        if recipe_id not in cat.recipes:
            raise NotFound(f"receta desconocida: {recipe_id}")
        stock, learned = self._stock(query)
        return views.plan(cat, stock, recipe_id, n, mode, _one(query, "expand", "1") == "1", learned)


    def _ledger(self, query: Query) -> tuple[str, Store]:
        name = _one(query, "character")
        if not name:
            raise BadRequest("falta 'character'")
        st = self._store()
        if st is None:
            raise NotFound("todavía no hay nada capturado")
        return name, st

    def _periods(self, query: Query) -> dict[str, Any]:
        kind = _one(query, "kind", "session") or "session"
        if kind not in views.PERIOD_KINDS:
            raise BadRequest("'kind' es session, day, week o month")
        name, st = self._ledger(query)
        with st:
            return views.periods(self.catalog(), kind, st.sessions(name, 10_000),
                                 lambda a, b: st.gains(name, a, b), time.time())

    def _gains(self, query: Query) -> dict[str, Any]:
        start, end = _time(query, "from"), _time(query, "to")
        if end <= start:
            raise BadRequest("'to' debe ser posterior a 'from'")
        name, st = self._ledger(query)
        with st:
            sessions = st.sessions(name, 10_000)
            return views.gains(self.catalog(), st.gains(name, start, end), start, end,
                               views.active_time(sessions, start, end))


class Handler(BaseHTTPRequestHandler):
    server_version = "l2items"
    sys_version = ""
    app: App  # set by make_server
    allowed_hosts: frozenset[str] = frozenset()

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002 (stdlib signature)
        pass  # no request log: it would only hold character names and searches

    def _send(self, status: int, body: bytes, content_type: str, cache: str) -> None:
        self.send_response(status)
        for k, v in SECURITY_HEADERS.items():
            self.send_header(k, v)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", cache)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _json(self, status: int, data: dict[str, Any]) -> None:
        self._send(status, json.dumps(data, ensure_ascii=False).encode(), "application/json; charset=utf-8",
                   "no-store")

    def _guard(self) -> bool:
        if (self.headers.get("Host") or "").lower() not in self.allowed_hosts:
            self._json(HTTPStatus.FORBIDDEN, {"error": "Host no permitido"})
            return False
        site = self.headers.get("Sec-Fetch-Site")
        if site is not None and site not in ALLOWED_FETCH_SITES:
            self._json(HTTPStatus.FORBIDDEN, {"error": "petición de otro sitio"})
            return False
        return True

    def do_GET(self) -> None:  # noqa: N802 (stdlib name)
        if not self._guard():
            return
        url = urllib.parse.urlsplit(self.path)
        if url.path.startswith("/api/"):
            status, data = self.app.handle(url.path, urllib.parse.parse_qs(url.query))
            self._json(status, data)
            return
        entry = STATIC.get(url.path)
        if entry is None:
            self._json(HTTPStatus.NOT_FOUND, {"error": "no existe"})
            return
        with open(os.path.join(STATIC_DIR, entry[0]), "rb") as f:
            self._send(HTTPStatus.OK, f.read(), entry[1], "no-cache")

    do_HEAD = do_GET  # noqa: N815

    def _not_allowed(self) -> None:
        if self._guard():
            self._json(HTTPStatus.METHOD_NOT_ALLOWED, {"error": "solo lectura"})

    do_PUT = do_DELETE = do_PATCH = do_OPTIONS = _not_allowed  # noqa: N815

    def _write_guard(self) -> bool:
        """Writes demand what only our own page sends: same-origin fetch, own Origin, custom header, JSON."""
        origin = (self.headers.get("Origin") or "").lower()
        if (self.headers.get("Sec-Fetch-Site") != "same-origin" or not origin.startswith("http://")
                or origin[len("http://"):] not in self.allowed_hosts or self.headers.get(WRITE_HEADER) != "1"):
            self._json(HTTPStatus.FORBIDDEN, {"error": "escritura solo desde la propia web"})
            return False
        if (self.headers.get("Content-Type") or "").split(";")[0].strip().lower() != "application/json":
            self._json(HTTPStatus.UNSUPPORTED_MEDIA_TYPE, {"error": "se esperaba application/json"})
            return False
        return True

    def do_POST(self) -> None:  # noqa: N802 (stdlib name)
        if not self._guard():
            return
        path = urllib.parse.urlsplit(self.path).path
        if path != "/api/watch":
            self._json(HTTPStatus.METHOD_NOT_ALLOWED, {"error": "solo lectura"})
            return
        if not self._write_guard():
            return
        try:
            length = int(self.headers.get("Content-Length") or "-1")
        except ValueError:
            length = -1
        if not 0 <= length <= MAX_BODY:
            self.close_connection = True  # the unread body must not be taken for the next request
            self._json(HTTPStatus.REQUEST_ENTITY_TOO_LARGE if length > MAX_BODY else HTTPStatus.LENGTH_REQUIRED,
                       {"error": f"cuerpo de hasta {MAX_BODY} bytes"})
            return
        try:
            body = json.loads(self.rfile.read(length) or b"null")
        except ValueError:
            self._json(HTTPStatus.BAD_REQUEST, {"error": "JSON no válido"})
            return
        status, data = self.app.write(path, body)
        self._json(status, data)


def make_server(app: App, host: str = "127.0.0.1", port: int = 7781) -> ThreadingHTTPServer:
    """A server bound to a loopback address only (raises ValueError otherwise)."""
    if not ipaddress.ip_address(host).is_loopback:
        raise ValueError(f"la web solo escucha en loopback, no en {host}")
    class BoundHandler(Handler):
        pass

    BoundHandler.app = app
    server = ThreadingHTTPServer((host, port), BoundHandler)
    server.daemon_threads = True
    bound = server.server_address[1]
    BoundHandler.allowed_hosts = frozenset({f"127.0.0.1:{bound}", f"localhost:{bound}"})
    return server


def _is_int(value: Any) -> TypeGuard[int]:
    return isinstance(value, int) and not isinstance(value, bool)
