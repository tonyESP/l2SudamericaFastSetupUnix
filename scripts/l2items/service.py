"""The l2items process of a game session: dumpcap -> tracker -> store, plus the local web in a thread.

Started by the launcher before Wine (the KeyPacket opens each connection) and shared by dual-box clients: one
instance per user (flock in the runtime dir). It ends by itself when no L2.exe has run for `grace` seconds (or
never started within `startup_grace`), so no launcher has to know whether it is the last one. The traffic only
goes through a pipe; nothing but the whitelisted result is ever written (spec §4).
"""
import fcntl
import grp
import os
import pwd
import re
import shlex
import shutil
import signal
import sqlite3
import subprocess
import threading
import time
from collections.abc import Callable
from typing import IO, Any

from l2items import pcap, tracker
from l2items.store import Store

STATUS_INTERVAL = 5.0
GRACE = 90.0
STARTUP_GRACE = 600.0
SETUP_HINT = "sin captura: falta dumpcap con permiso (./scripts/l2_ctl.sh items setup)"
_L2_EXE = re.compile(r"(^|[\\/])l2\.exe$")


def capture_argv(game_port: int = tracker.GAME_PORT, via_group: str | None = None) -> list[str]:
    """Server -> client side only (the client's own keystrokes and chat are not even captured), classic pcap to
    stdout, quiet. `via_group`: run it through `sg` (member of the group, but this session predates it)."""
    argv = ["dumpcap", "-i", "any", "-f", f"tcp src port {game_port}", "-P", "-w", "-", "-q"]
    return ["sg", via_group, "-c", shlex.join(argv)] if via_group else argv


def find_binary(name: str, path: str | None = None) -> str | None:
    """Like shutil.which but without requiring execute permission (dumpcap is root:wireshark 0750)."""
    for d in (path if path is not None else os.environ.get("PATH", "")).split(os.pathsep):
        candidate = os.path.join(d, name)
        if d and os.path.isfile(candidate):
            return candidate
    return None


def group_switch(binary: str | None, access: Callable[[str, int], bool] = os.access,
                 group_of: Callable[[str], str] = lambda p: grp.getgrgid(os.stat(p).st_gid).gr_name,
                 members: Callable[[str], list[str]] = lambda g: list(grp.getgrnam(g).gr_mem),
                 user: str | None = None, has_sg: bool | None = None) -> str | None:
    """The group to switch to with `sg` when this process cannot run dumpcap yet but the user is a member of its
    group (added by setup_items_capture.sh, not active until the next login); None when not needed or not possible."""
    if not binary or access(binary, os.X_OK):
        return None
    try:
        group = group_of(binary)
        name = user or pwd.getpwuid(os.getuid()).pw_name
        is_member = name in members(group)
    except (KeyError, OSError):
        return None
    sg_ok = has_sg if has_sg is not None else shutil.which("sg") is not None
    return group if is_member and sg_ok else None


def l2_running(proc: str = "/proc") -> bool:
    for pid in os.listdir(proc):
        if not pid.isdigit():
            continue
        try:
            with open(os.path.join(proc, pid, "cmdline"), "rb") as f:
                args = f.read().split(b"\x00")
        except OSError:
            continue
        if any(_L2_EXE.search(a.decode("utf-8", "replace").lower()) for a in args if a):
            return True
    return False


def runtime_dir() -> str:
    base = os.environ.get("XDG_RUNTIME_DIR")
    return os.path.join(base, "l2items") if base else f"/tmp/l2items-{os.getuid()}"


def acquire_instance(run_dir: str) -> IO[str] | None:
    """The instance lock (kept open while the service lives), or None if another instance holds it."""
    if os.path.islink(run_dir):
        raise PermissionError(f"{run_dir} es un enlace simbólico")
    os.makedirs(run_dir, mode=0o700, exist_ok=True)
    if os.stat(run_dir).st_uid != os.getuid():
        raise PermissionError(f"{run_dir} no es del usuario")
    os.chmod(run_dir, 0o700)
    lock = open(os.path.join(run_dir, "service.lock"), "a+", encoding="ascii")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        lock.close()
        return None
    lock.seek(0)
    lock.truncate()
    lock.write(f"{os.getpid()}\n")
    lock.flush()
    return lock


def stop_running(run_dir: str) -> int | None:
    """SIGTERM to the running instance (the process holding the lock, whose command line is l2items); its pid."""
    try:
        f = open(os.path.join(run_dir, "service.lock"), encoding="ascii")
    except FileNotFoundError:
        return None
    with f:
        try:
            fcntl.flock(f, fcntl.LOCK_SH | fcntl.LOCK_NB)
            return None  # nobody holds it: a stale pid must never be signalled
        except BlockingIOError:
            pass
        try:
            pid = int(f.read().split()[0])
        except (ValueError, IndexError):
            return None
    try:
        with open(f"/proc/{pid}/cmdline", "rb") as c:
            if b"l2items" not in c.read():
                return None
        os.kill(pid, signal.SIGTERM)
    except (OSError, ProcessLookupError):
        return None
    return pid


class Watchdog:
    def __init__(self, game_alive: Callable[[], bool], stop: threading.Event, grace: float = GRACE,
                 startup_grace: float = STARTUP_GRACE, interval: float = 5.0) -> None:
        self._alive, self._stop = game_alive, stop
        self._grace, self._startup, self._interval = grace, startup_grace, interval

    def run(self) -> None:
        start = time.monotonic()
        last_seen: float | None = None
        while not self._stop.wait(self._interval):
            now = time.monotonic()
            if self._alive():
                last_seen = now
            elif (last_seen is None and now - start > self._startup) or \
                    (last_seen is not None and now - last_seen > self._grace):
                self._stop.set()


class Service:
    def __init__(self, db_path: str, game_port: int = tracker.GAME_PORT,
                 write_interval: float = tracker.WRITE_INTERVAL) -> None:
        self.store = Store(db_path)
        self.tracker = tracker.Tracker(game_port, write_interval)
        self._started = time.time()
        self._last_status = 0.0
        self.error: str | None = None
        self.capturing = False

    def _apply(self, events: list[tracker.TrackerEvent]) -> None:
        """Store the events; a storage error (disk full, locked) is reported and the capture goes on."""
        for ev in events:
            try:
                if isinstance(ev, tracker.Snapshot):
                    self.store.save(ev)
                elif isinstance(ev, tracker.RecipeBook):
                    self.store.save_recipe_book(ev)
                elif isinstance(ev, tracker.SessionStart):
                    self.store.start_session(ev)
                elif isinstance(ev, tracker.Delta):
                    self.store.record_delta(ev)
                elif ev.character:
                    self.store.mark_stale(ev.character)
            except sqlite3.Error as exc:
                self.error = f"no se pudo guardar: {exc}"

    def status(self) -> dict[str, Any]:
        return dict(self.tracker.status(), capturing=self.capturing, error=self.error, started_at=self._started,
                    updated_at=time.time(), characters=self.tracker.characters())

    def _publish(self, force: bool = False) -> None:
        now = time.monotonic()
        if force or now - self._last_status >= STATUS_INTERVAL:
            self._last_status = now
            try:
                self.store.set_capture_status(self.status())
            except sqlite3.Error:
                pass  # the status is best effort; the error itself is already in self.error

    def consume(self, stream: IO[bytes]) -> None:
        """Feed a classic pcap stream (pipe or file) through the tracker into the store, until it ends."""
        self.capturing = True
        self._publish(force=True)
        try:
            for seg in pcap.read_segments(stream):
                self._apply(self.tracker.feed(seg))
                self._publish()
        except ValueError as exc:
            self.error = str(exc)
        finally:
            self.capturing = False

    def capture(self, argv: list[str], stop: threading.Event) -> int:
        """Run the capture tool and consume its output until it ends or `stop` is set; its exit code."""
        try:
            # own process group: a wrapper (sg -> sh -> dumpcap) must not leave dumpcap holding the pipe
            proc = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True)
        except OSError:
            self.error = SETUP_HINT
            self._publish(force=True)
            return 127
        errors: list[bytes] = []
        drain = threading.Thread(target=lambda: errors.append(proc.stderr.read(4096) if proc.stderr else b""),
                                 daemon=True)
        drain.start()

        def stopper() -> None:
            while not stop.wait(0.5):
                if proc.poll() is not None:
                    return
            if proc.poll() is None:
                try:
                    os.killpg(proc.pid, signal.SIGTERM)
                except ProcessLookupError:
                    pass
        threading.Thread(target=stopper, daemon=True).start()
        assert proc.stdout is not None
        with proc.stdout:
            self.consume(proc.stdout)
        rc = proc.wait()
        drain.join(1)
        if rc != 0 and not stop.is_set():
            message = b"".join(errors).decode("utf-8", "replace").strip().splitlines()
            self.error = f"la captura terminó ({rc}): {message[0] if message else 'sin mensaje'}"
            if any("permission" in m.lower() or "permiso" in m.lower() for m in message):
                self.error += f" — {SETUP_HINT}"
        self._publish(force=True)
        return rc

    def finish(self) -> None:
        self._apply(self.tracker.flush())
        self.capturing = False
        self._publish(force=True)
        self.store.close()


def run(db_path: str, start_web: Callable[[], Callable[[], None] | None], argv: list[str],
        game_alive: Callable[[], bool] = l2_running, grace: float = GRACE,
        startup_grace: float = STARTUP_GRACE) -> int:
    """The whole session service (main thread): web, watchdog, capture; returns when the game is gone."""
    stop = threading.Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: stop.set())
    svc = Service(db_path)
    shutdown_web = start_web()
    threading.Thread(target=Watchdog(game_alive, stop, grace, startup_grace).run, daemon=True).start()
    try:
        rc = svc.capture(argv, stop)
        if rc != 0:
            stop.wait()  # no capture: keep the web up while the game runs
    finally:
        svc.finish()
        if shutdown_web:
            shutdown_web()
    return 0
