#!/usr/bin/env python3
"""
Local TCP relay for Lineage 2 AuthServer connections under Wine.

Wine's WSAAsyncSelect can miss FD_CONNECT/FD_READ transitions when an external
AuthServer has high TCP SYN-ACK latency (e.g., anti-DDoS SYN-proxy > 50ms) and
the client overwrites the event mask before the handshake completes. Relaying
through 127.0.0.1 lets Wine complete the local TCP handshake immediately while
forwarding raw packets transparently to the remote AuthServer.
"""

import argparse
import errno
import ipaddress
import selectors
import signal
import socket
import sys
import threading
import time
from types import FrameType
from typing import Callable, Optional

_TCP_THIN_LINEAR_TIMEOUTS = 16
_TCP_THIN_DUPACK = 17
_DSCP_EF_TOS = 0xB8
_DEFAULT_MAX_CONNECTIONS = 64
# 0 = no idle limit: the login link stays quiet on the server-select screen; dead peers are found by keepalive.
_DEFAULT_IDLE_TIMEOUT = 0.0
# accept() errors that only mean "this one connection failed" or "out of resources for a moment"
_TRANSIENT_ACCEPT_ERRORS = {errno.ECONNABORTED, errno.EMFILE, errno.ENFILE, errno.ENOBUFS, errno.ENOMEM,
                            errno.EINTR, errno.EPROTO, errno.EPERM}


def _validate_port(port: int, label: str) -> None:
    if not (1 <= port <= 65535):
        raise ValueError(f"Invalid {label}: {port} (must be 1..65535)")


def _tune_tcp_socket(sock: socket.socket) -> None:
    """Apply per-socket low-latency TCP, keepalive, and Wi-Fi WMM QoS flags."""
    if sock.family != socket.AF_INET:
        return
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
    except OSError:
        pass
    try:
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    except OSError:
        pass
    quickack = getattr(socket, "TCP_QUICKACK", 12)
    for opt in (quickack, _TCP_THIN_LINEAR_TIMEOUTS, _TCP_THIN_DUPACK):
        try:
            sock.setsockopt(socket.IPPROTO_TCP, opt, 1)
        except OSError:
            pass
    try:
        sock.setsockopt(socket.IPPROTO_IP, socket.IP_TOS, _DSCP_EF_TOS)
    except OSError:
        pass


def _relay_pair(
    client_sock: socket.socket,
    remote_sock: socket.socket,
    idle_timeout: float = _DEFAULT_IDLE_TIMEOUT,
    poll_interval: float = 30.0,
) -> None:
    """Forward bytes bidirectionally with selectors (supports FD > 1023) and half-close.

    ``idle_timeout`` <= 0 keeps a quiet connection open for as long as both peers keep it."""
    quickack = getattr(socket, "TCP_QUICKACK", 12)
    selector = selectors.DefaultSelector()
    open_sides = {client_sock, remote_sock}
    last_activity = time.monotonic()

    try:
        selector.register(client_sock, selectors.EVENT_READ, data=remote_sock)
        selector.register(remote_sock, selectors.EVENT_READ, data=client_sock)

        while open_sides:
            wait = min(poll_interval, idle_timeout) if idle_timeout > 0 else poll_interval
            events = selector.select(timeout=wait)
            if not events:
                if idle_timeout > 0 and time.monotonic() - last_activity >= idle_timeout:
                    return
                continue
            for key, _ in events:
                src = key.fileobj
                dst = key.data
                assert isinstance(src, socket.socket)
                assert isinstance(dst, socket.socket)
                try:
                    data = src.recv(8192)
                except OSError:
                    return
                if src.family == socket.AF_INET:
                    try:
                        src.setsockopt(socket.IPPROTO_TCP, quickack, 1)
                    except OSError:
                        pass
                if not data:
                    try:
                        selector.unregister(src)
                    except (KeyError, ValueError):
                        pass
                    open_sides.discard(src)
                    try:
                        dst.shutdown(socket.SHUT_WR)
                    except OSError:
                        return
                    continue
                last_activity = time.monotonic()
                try:
                    dst.settimeout(30.0)
                    dst.sendall(data)
                except OSError:
                    return
    finally:
        selector.close()
        client_sock.close()
        remote_sock.close()


def _handle_client(
    client_sock: socket.socket,
    target_host: str,
    target_port: int,
    connect_timeout: float,
    sem: threading.BoundedSemaphore,
    idle_timeout: float,
) -> None:
    """Connect to the upstream AuthServer and relay traffic for one client.

    Always closes both sockets and releases the connection slot, whatever fails."""
    remote_sock: Optional[socket.socket] = None
    try:
        _tune_tcp_socket(client_sock)
        try:
            remote_sock = socket.create_connection(
                (target_host, target_port), timeout=connect_timeout
            )
            remote_sock.settimeout(None)
            _tune_tcp_socket(remote_sock)
        except (OSError, UnicodeError, ValueError) as exc:
            print(
                f"[l2_auth_proxy] upstream connect failed {target_host}:{target_port}: {exc}",
                file=sys.stderr,
                flush=True,
            )
            return
        _relay_pair(client_sock, remote_sock, idle_timeout=idle_timeout)
    finally:
        client_sock.close()
        if remote_sock is not None:
            remote_sock.close()
        sem.release()


def _accept_loop(
    server_sock,
    handle: Callable[[socket.socket], None],
    sem: threading.BoundedSemaphore,
    stop: threading.Event,
    retry_delay: float = 0.1,
) -> None:
    """Accept clients until ``stop`` is set; ``handle`` runs once per accepted socket (it owns the slot)."""
    while not stop.is_set():
        try:
            client_sock, _ = server_sock.accept()
        except socket.timeout:
            continue
        except OSError as exc:
            if exc.errno in _TRANSIENT_ACCEPT_ERRORS:
                print(f"[l2_auth_proxy] WARN: accept: {exc}; reintentando", file=sys.stderr, flush=True)
                time.sleep(retry_delay)
                continue
            print(f"[l2_auth_proxy] accept error: {exc}", file=sys.stderr, flush=True)
            return
        if not sem.acquire(blocking=False):
            print("[l2_auth_proxy] WARN: max connections reached; dropping client", file=sys.stderr, flush=True)
            client_sock.close()
            continue
        handle(client_sock)


def run_proxy(
    listen_host: str,
    listen_port: int,
    target_host: str,
    target_port: int,
    connect_timeout: float = 10.0,
    max_connections: int = _DEFAULT_MAX_CONNECTIONS,
    idle_timeout: float = _DEFAULT_IDLE_TIMEOUT,
    stop_event: Optional[threading.Event] = None,
) -> None:
    """Bind the local TCP listener and relay connections with strict resource limits."""
    _validate_port(listen_port, "listen_port")
    _validate_port(target_port, "target_port")
    if connect_timeout <= 0:
        raise ValueError(f"Invalid connect_timeout: {connect_timeout} (must be > 0)")
    if max_connections < 1:
        raise ValueError(f"Invalid max_connections: {max_connections} (must be >= 1)")

    try:
        if not ipaddress.ip_address(listen_host).is_loopback:
            print(
                f"[l2_auth_proxy] WARN: binding non-loopback address {listen_host}",
                file=sys.stderr,
                flush=True,
            )
    except ValueError:
        pass

    server_sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    server_sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    server_sock.bind((listen_host, listen_port))
    server_sock.listen(min(64, max_connections))
    server_sock.settimeout(0.5)

    local_stop = stop_event if stop_event is not None else threading.Event()
    if threading.current_thread() is threading.main_thread():
        def _handle_signal(_signum: int, _frame: Optional[FrameType]) -> None:
            local_stop.set()

        signal.signal(signal.SIGINT, _handle_signal)
        signal.signal(signal.SIGTERM, _handle_signal)

    sem = threading.BoundedSemaphore(max_connections)

    def _spawn(client_sock: socket.socket) -> None:
        threading.Thread(
            target=_handle_client,
            args=(client_sock, target_host, target_port, connect_timeout, sem, idle_timeout),
            daemon=True,
        ).start()

    try:
        _accept_loop(server_sock, _spawn, sem, local_stop)
    finally:
        server_sock.close()


def main(argv: Optional[list[str]] = None) -> int:
    """CLI entrypoint."""
    parser = argparse.ArgumentParser(description="Local TCP AuthServer relay for Wine")
    parser.add_argument("--listen-host", default="127.0.0.1")
    parser.add_argument("--listen-port", type=int, default=21060)
    parser.add_argument("--target-host", required=True)
    parser.add_argument("--target-port", type=int, default=2106)
    parser.add_argument("--connect-timeout", type=float, default=10.0)
    parser.add_argument("--max-connections", type=int, default=_DEFAULT_MAX_CONNECTIONS)
    args = parser.parse_args(argv)

    try:
        run_proxy(
            listen_host=args.listen_host,
            listen_port=args.listen_port,
            target_host=args.target_host,
            target_port=args.target_port,
            connect_timeout=args.connect_timeout,
            max_connections=args.max_connections,
        )
    except ValueError as exc:
        print(f"[l2_auth_proxy] ERROR: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
