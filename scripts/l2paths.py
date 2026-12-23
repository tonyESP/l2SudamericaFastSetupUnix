#!/usr/bin/env python3
"""Paths and files inside a game client: safe relative paths (Windows or POSIX), case-insensitive lookup on Linux,
MD5 and atomic writes that break hardlinks. Shared by the updater and the QoL overlay."""

import hashlib
import os
import posixpath
import shutil
import tempfile
from typing import Dict, Optional, Tuple


def validate_rel_path(rel_path: str) -> str:
    """Validate and normalize a Windows/POSIX relative patch path against traversal attacks."""
    if "\x00" in rel_path:
        raise ValueError(f"Invalid NUL byte in path: {rel_path!r}")
    cleaned = rel_path.strip().replace("\\", "/")
    if not cleaned:
        raise ValueError("Empty relative path")
    if cleaned.startswith("/") or ":" in cleaned.split("/", 1)[0]:
        raise ValueError(f"Absolute or drive-prefixed path rejected: {rel_path!r}")
    raw_parts = [p for p in cleaned.split("/") if p]
    if any(p == ".." for p in raw_parts):
        raise ValueError(f"Path traversal segment rejected: {rel_path!r}")
    normalized = posixpath.normpath("/".join(raw_parts))
    if normalized in ("", ".") or normalized.startswith("/") or normalized.startswith(".."):
        raise ValueError(f"Unsafe normalized path rejected: {rel_path!r}")
    return normalized


def norm_rel(rel_path: str) -> str:
    return validate_rel_path(rel_path).replace("/", "\\").lower()


def resolve_case_insensitive(base_dir: str, rel_path: str) -> str:
    """Resolve rel_path inside base_dir matching existing casing on Linux ext4, blocking escapes."""
    safe_posix = validate_rel_path(rel_path)
    parts = safe_posix.split("/")
    real_base = os.path.realpath(base_dir)
    cur = real_base
    for idx, part in enumerate(parts):
        if os.path.isdir(cur):
            entries = {entry.lower(): entry for entry in os.listdir(cur)}
            if part.lower() in entries:
                cur = os.path.join(cur, entries[part.lower()])
                continue
        cur = os.path.join(cur, *parts[idx:])
        break
    real_cur = os.path.realpath(cur)
    if os.path.commonpath([real_base, real_cur]) != real_base:
        raise ValueError(f"Resolved path escapes client directory: {rel_path!r} -> {real_cur}")
    return cur


def file_md5(
    path: str, md5_cache: Optional[Dict[Tuple[int, int, int, int], str]] = None
) -> str:
    key: Optional[Tuple[int, int, int, int]] = None
    if md5_cache is not None:
        st = os.stat(path)
        key = (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns)
        cached = md5_cache.get(key)
        if cached is not None:
            return cached
    h = hashlib.md5()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    digest = h.hexdigest().upper()
    if md5_cache is not None and key is not None:
        md5_cache[key] = digest
    return digest


def atomic_write_bytes(target: str, data: bytes, mode: int = 0o644) -> None:
    """Write bytes atomically via temp file + os.replace to avoid corruption and break hardlinks."""
    parent = os.path.dirname(os.path.abspath(target))
    os.makedirs(parent, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(prefix=".l2upd_", dir=parent)
    try:
        with os.fdopen(fd, "wb") as out:
            out.write(data)
        os.chmod(tmp_path, mode)
        os.replace(tmp_path, target)
    except Exception:
        if os.path.exists(tmp_path):
            os.unlink(tmp_path)
        raise


def atomic_mirror_file(src: str, dst: str, allow_hardlink: bool = True) -> None:
    """Mirror src -> dst atomically, preferring hardlink on same FS to avoid duplicating heavy assets."""
    parent = os.path.dirname(os.path.abspath(dst))
    os.makedirs(parent, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(prefix=".l2mir_", dir=parent)
    os.close(fd)
    try:
        if allow_hardlink:
            try:
                os.unlink(tmp_path)
                os.link(src, tmp_path)
                os.replace(tmp_path, dst)
                return
            except OSError:
                pass
        shutil.copy2(src, tmp_path)
        os.replace(tmp_path, dst)
    except Exception:
        if os.path.exists(tmp_path):
            os.unlink(tmp_path)
        raise
