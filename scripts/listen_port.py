#!/usr/bin/env python3
"""Listening sockets for the local relays (auth relay, MSN bridge).

A relay binds its own port and reports the one it got: choosing a free port beforehand (``ss -tln``) and starting
the relay on it races any other process that takes the port in between.
"""
import errno
import os
import socket
import tempfile
from typing import Collection


def bind_listener(host: str, port: int, tries: int = 1, exclude: Collection[int] = (),
                  backlog: int = 32) -> socket.socket:
    """Listen on the first free port of ``port .. port+tries-1`` not in ``exclude``.

    Port 0 lets the kernel choose. Raises the last OSError when none is free (EADDRINUSE with ``tries=1`` names
    the port in its message).
    """
    if tries < 1:
        raise ValueError(f"tries must be >= 1, not {tries}")
    last: OSError = OSError(errno.EADDRINUSE, f"no free port in {port}..{port + tries - 1}")
    for candidate in range(port, port + tries) if port else (0,):
        if candidate in exclude or candidate > 65535:
            continue
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind((host, candidate))
            sock.listen(backlog)
        except OSError as exc:
            sock.close()
            if exc.errno != errno.EADDRINUSE:
                raise
            last = OSError(errno.EADDRINUSE, f"port {host}:{candidate} in use")
            continue
        return sock
    raise last


def write_port_file(path: str, *ports: int) -> None:
    """Write the ports, space-separated, so a reader sees either nothing or the whole line."""
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(os.path.abspath(path)), prefix=".port.")
    try:
        with os.fdopen(fd, "w") as f:
            f.write(" ".join(str(p) for p in ports) + "\n")
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except FileNotFoundError:
            pass
        raise
