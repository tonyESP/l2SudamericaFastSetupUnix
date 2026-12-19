#!/usr/bin/env python3
"""Case-insensitive MD5 sync client, QoL preserver, and AGP patcher for L2 Sudamerica updater.ini."""

import argparse
import concurrent.futures
from dataclasses import dataclass, field
import gzip
import hashlib
import json
import os
import posixpath
import re
import shutil
import sys
import tempfile
import urllib.parse
import urllib.request
from typing import Dict, Iterable, List, Optional, Set, Tuple

DEFAULT_BASE_URL = "http://l2updates.com/sudamerica/updater/"
MAX_INI_BYTES = 5 * 1024 * 1024
MAX_FILE_BYTES = 2 * 1024 * 1024 * 1024
_MD5_RE = re.compile(r"^[0-9A-Fa-f]{32}$")

JMP_OFFSET = 0x1C437
JMP_ORIG = b"\x39\x30"
JMP_PATCH = b"\xeb\x6f"

MSG_OFFSET = 0x1C4A2
MSG_ORIG = b"\xff\x15\x74\xd6\x0d\x10"
MSG_PATCH = b"\x31\xc0\x90\x90\x90\x90"


def _validate_rel_path(rel_path: str) -> str:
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


def _norm_rel(rel_path: str) -> str:
    return _validate_rel_path(rel_path).replace("/", "\\").lower()


@dataclass
class MirrorSpec:
    """Target peer client directory and its protected relative paths (case-insensitive)."""

    path: str
    preserve_files: Set[str] = field(default_factory=set)

    def __post_init__(self) -> None:
        self.preserve_files = {_norm_rel(p) for p in self.preserve_files}


def _file_md5(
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


def _atomic_write_bytes(target: str, data: bytes, mode: int = 0o644) -> None:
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


def _atomic_mirror_file(src: str, dst: str, allow_hardlink: bool = True) -> None:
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


def _is_noagp_patched(dll_path: str) -> bool:
    if not os.path.isfile(dll_path):
        return False
    with open(dll_path, "rb") as f:
        f.seek(JMP_OFFSET)
        cur_jmp = f.read(len(JMP_PATCH))
        f.seek(MSG_OFFSET)
        cur_msg = f.read(len(MSG_PATCH))
    return cur_jmp == JMP_PATCH and cur_msg == MSG_PATCH


def patch_noagp(dll_path: str, backup: bool = True) -> str:
    """Patch D3DDrv.dll atomically to skip the AGP deactivation warning dialog."""
    with open(dll_path, "rb") as f:
        data = bytearray(f.read())

    if len(data) <= MSG_OFFSET + len(MSG_ORIG):
        raise ValueError(f"Unexpected D3DDrv.dll size: {len(data)}")

    cur_jmp = bytes(data[JMP_OFFSET : JMP_OFFSET + len(JMP_ORIG)])
    cur_msg = bytes(data[MSG_OFFSET : MSG_OFFSET + len(MSG_ORIG)])

    if cur_jmp == JMP_PATCH and cur_msg == MSG_PATCH:
        return "already_patched"

    if cur_jmp != JMP_ORIG or cur_msg != MSG_ORIG:
        raise ValueError(
            f"Unsupported D3DDrv.dll bytes at AGP check: {cur_jmp.hex()} / {cur_msg.hex()}"
        )

    if backup:
        orig_path = dll_path + ".orig"
        _atomic_write_bytes(orig_path, bytes(data))

    data[JMP_OFFSET : JMP_OFFSET + len(JMP_PATCH)] = JMP_PATCH
    data[MSG_OFFSET : MSG_OFFSET + len(MSG_PATCH)] = MSG_PATCH

    _atomic_write_bytes(dll_path, bytes(data))
    return "patched"


def parse_updater_ini(raw_text: str) -> List[Tuple[str, str, int]]:
    """Parse updater.ini lines into validated (md5_upper, rel_path, expected_size)."""
    entries: List[Tuple[str, str, int]] = []
    seen: Set[str] = set()
    for line in raw_text.splitlines():
        line = line.strip()
        if not line or "|" not in line or line.startswith(("Version|", "Bytes|")):
            continue
        parts = line.split("|")
        if len(parts) < 3:
            raise ValueError(f"Malformed updater.ini entry: {line!r}")
        md5_hex, rel_path, size_str = parts[0].strip(), parts[1].strip(), parts[2].strip()
        if not _MD5_RE.match(md5_hex):
            raise ValueError(f"Invalid MD5 digest in updater.ini: {md5_hex!r}")
        size_bytes = int(size_str)
        if size_bytes < 0 or size_bytes > MAX_FILE_BYTES:
            raise ValueError(f"Invalid file size in updater.ini for {rel_path!r}: {size_bytes}")
        norm = _norm_rel(rel_path)
        if norm in seen:
            continue
        seen.add(norm)
        entries.append((md5_hex.upper(), rel_path, size_bytes))
    return entries


def resolve_case_insensitive(base_dir: str, rel_path: str) -> str:
    """Resolve rel_path inside base_dir matching existing casing on Linux ext4, blocking escapes."""
    safe_posix = _validate_rel_path(rel_path)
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


def _matches_expected_or_patched_d3ddrv(
    target: str,
    rel_path: str,
    md5_exp: str,
    expected_size: Optional[int] = None,
    md5_cache: Optional[Dict[Tuple[int, int, int, int], str]] = None,
) -> bool:
    if os.path.isfile(target):
        if expected_size is None or os.path.getsize(target) == expected_size:
            if _file_md5(target, md5_cache) == md5_exp:
                return True
    if _norm_rel(rel_path) == "system\\d3ddrv.dll" and _is_noagp_patched(target):
        orig = target + ".orig"
        if os.path.isfile(orig):
            if expected_size is None or os.path.getsize(orig) == expected_size:
                if _file_md5(orig, md5_cache) == md5_exp:
                    return True
    return False


def _ensure_d3ddrv_patched(client_dir: str) -> None:
    dll_path = resolve_case_insensitive(client_dir, "system\\D3DDrv.dll")
    if not os.path.isfile(dll_path):
        return
    try:
        status = patch_noagp(dll_path)
        print(f"[UPDATER] D3DDrv.dll ({os.path.basename(client_dir)}): {status}")
    except ValueError as exc:
        print(f"[WARN] No se pudo parchear {dll_path}: {exc}", file=sys.stderr)


def load_update_plan(
    config_path: str, project_root: str, server_id: str
) -> Tuple[str, Set[str], List[MirrorSpec]]:
    """Build declarative update plan (target_dir, preserve_files, mirrors) from config/servers.json."""
    with open(config_path, "r", encoding="utf-8") as f:
        data = json.load(f)

    servers = data.get("servers", {})
    if server_id not in servers:
        raise KeyError(f"Servidor no encontrado en servers.json: {server_id}")

    target_srv = servers[server_id]
    target_dir = os.path.join(project_root, target_srv["client_dir"])
    target_upd = target_srv.get("updater") or {}
    target_preserve = {_norm_rel(p) for p in target_upd.get("preserve_files", [])}

    mirrors: List[MirrorSpec] = []
    if target_upd.get("primary", False):
        for peer_id, peer_srv in servers.items():
            if peer_id == server_id:
                continue
            peer_upd = peer_srv.get("updater") or {}
            if peer_upd.get("mirror_with_primary", False):
                mirrors.append(
                    MirrorSpec(
                        path=os.path.join(project_root, peer_srv["client_dir"]),
                        preserve_files=set(peer_upd.get("preserve_files", [])),
                    )
                )

    return target_dir, target_preserve, mirrors


def sync_client(
    client_dir: str,
    base_url: str = DEFAULT_BASE_URL,
    skip_d3d9: bool = True,
    workers: int = 6,
    mirror_dirs: Optional[List[str]] = None,
    mirror_specs: Optional[List[MirrorSpec]] = None,
    preserve_files: Optional[Iterable[str]] = None,
    check_only: bool = False,
) -> Tuple[int, int, int, int]:
    """Download, MD5-verify, re-patch D3DDrv.dll, and mirror to peers while preserving QoL overrides."""
    parsed_base = urllib.parse.urlparse(base_url)
    if parsed_base.scheme not in ("http", "https"):
        raise ValueError(f"Unsupported updater base URL scheme: {parsed_base.scheme!r}")

    req = urllib.request.Request(
        base_url + "updater.ini", headers={"User-Agent": "L2SudamericaUpdater"}
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        ini_bytes = resp.read(MAX_INI_BYTES + 1)
    if len(ini_bytes) > MAX_INI_BYTES:
        raise ValueError(f"updater.ini exceeds maximum allowed size ({MAX_INI_BYTES} bytes)")

    entries = parse_updater_ini(ini_bytes.decode("utf-8", errors="replace"))
    norm_preserve = {_norm_rel(p) for p in (preserve_files or [])}

    all_mirrors: List[MirrorSpec] = []
    seen_mirror_paths: Set[str] = {os.path.realpath(client_dir)}
    for spec in list(mirror_specs or []) + [
        MirrorSpec(path=mdir, preserve_files=set()) for mdir in (mirror_dirs or [])
    ]:
        real_spec = os.path.realpath(spec.path)
        if real_spec not in seen_mirror_paths:
            seen_mirror_paths.add(real_spec)
            all_mirrors.append(spec)

    pending: List[Tuple[str, str, str, int]] = []
    already_ok = 0
    md5_cache: Dict[Tuple[int, int, int, int], str] = {}

    for md5_exp, rel_path, size_bytes in entries:
        norm = _norm_rel(rel_path)
        if skip_d3d9 and norm == "system\\d3d9.dll":
            continue
        if norm in norm_preserve:
            print(f"[UPDATER] Preservado (QoL) en {os.path.basename(client_dir)}: {rel_path}")
            continue
        target = resolve_case_insensitive(client_dir, rel_path)
        if _matches_expected_or_patched_d3ddrv(target, rel_path, md5_exp, size_bytes, md5_cache):
            already_ok += 1
            continue
        pending.append((md5_exp, rel_path, target, size_bytes))

    if check_only:
        total_mb = sum(item[3] for item in pending) / (1024 * 1024)
        print(
            f"[CHECK] {os.path.basename(client_dir)}: al_dia={already_ok}, "
            f"pendientes={len(pending)} ({total_mb:.1f} MiB)"
        )
        for _, rel_path, _, size_bytes in pending:
            print(f"  [PENDIENTE] {rel_path} ({size_bytes / (1024 * 1024):.2f} MiB)")
        for spec in all_mirrors:
            if not os.path.isdir(spec.path):
                continue
            mir_pending = 0
            for md5_exp, rel_path, size_bytes in entries:
                norm = _norm_rel(rel_path)
                if skip_d3d9 and norm == "system\\d3d9.dll":
                    continue
                if norm in spec.preserve_files:
                    print(f"  [PRESERVADO] {os.path.basename(spec.path)}: {rel_path}")
                    continue
                dst = resolve_case_insensitive(spec.path, rel_path)
                if not _matches_expected_or_patched_d3ddrv(
                    dst, rel_path, md5_exp, size_bytes, md5_cache
                ):
                    mir_pending += 1
            print(f"[CHECK] Espejo {os.path.basename(spec.path)}: pendientes={mir_pending}")
        return already_ok, 0, 0, 0

    _atomic_write_bytes(os.path.join(client_dir, "updater.ini"), ini_bytes)

    total_pending = len(pending)

    def _read_bounded(resp, limit: int, label: str) -> bytes:
        chunks: List[bytes] = []
        total = 0
        while True:
            chunk = resp.read(65536)
            if not chunk:
                break
            total += len(chunk)
            if total > limit:
                raise ValueError(f"Download exceeds size cap for {label}: >{limit} bytes")
            chunks.append(chunk)
        return b"".join(chunks)

    def _download(item: Tuple[str, str, str, int]) -> str:
        md5_exp, rel_path, target, size_bytes = item
        safe_posix = _validate_rel_path(rel_path)
        url = base_url + urllib.parse.quote(safe_posix, safe="/") + ".gzip"
        dl_req = urllib.request.Request(url, headers={"User-Agent": "L2SudamericaUpdater"})
        max_raw = min(MAX_FILE_BYTES, max(size_bytes * 2 + 1024 * 1024, 16 * 1024 * 1024))
        with urllib.request.urlopen(dl_req, timeout=120) as resp:
            raw = _read_bounded(resp, max_raw, rel_path)
        max_dec = min(MAX_FILE_BYTES, max(size_bytes, 16 * 1024 * 1024))
        try:
            import io
            with gzip.GzipFile(fileobj=io.BytesIO(raw)) as gz:
                data = _read_bounded(gz, max_dec, rel_path)
        except OSError:
            data = raw
        actual = hashlib.md5(data).hexdigest().upper()
        if actual != md5_exp:
            raise ValueError(f"MD5 mismatch for {rel_path}: {actual} != {md5_exp}")
        _atomic_write_bytes(target, data)
        return rel_path

    downloaded = 0
    errors = 0
    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(_download, item): item[1] for item in pending}
        for fut in concurrent.futures.as_completed(futures):
            try:
                rel = fut.result()
                downloaded += 1
                print(f"[UPDATER] [{downloaded}/{total_pending}] Actualizado: {rel}", flush=True)
            except Exception as exc:
                errors += 1
                print(f"[ERR] {futures[fut]}: {exc}", file=sys.stderr, flush=True)

    _ensure_d3ddrv_patched(client_dir)

    mirrored = 0
    for spec in all_mirrors:
        if not os.path.isdir(spec.path):
            continue
        _atomic_write_bytes(os.path.join(spec.path, "updater.ini"), ini_bytes)
        peer_name = os.path.basename(spec.path)
        peer_mirrored = 0
        for md5_exp, rel_path, size_bytes in entries:
            norm = _norm_rel(rel_path)
            if skip_d3d9 and norm == "system\\d3d9.dll":
                continue
            if norm in spec.preserve_files:
                print(f"[UPDATER] Preservado (QoL) en {peer_name}: {rel_path}")
                continue
            src = resolve_case_insensitive(client_dir, rel_path)
            dst = resolve_case_insensitive(spec.path, rel_path)
            if not os.path.isfile(src):
                continue
            if _matches_expected_or_patched_d3ddrv(dst, rel_path, md5_exp, size_bytes, md5_cache):
                continue
            is_d3ddrv = norm == "system\\d3ddrv.dll"
            if is_d3ddrv and os.path.isfile(src + ".orig"):
                _atomic_mirror_file(src + ".orig", dst + ".orig", allow_hardlink=False)
            _atomic_mirror_file(src, dst, allow_hardlink=not is_d3ddrv)
            mirrored += 1
            peer_mirrored += 1
        _ensure_d3ddrv_patched(spec.path)
        print(f"[UPDATER] Espejo {peer_name}: {peer_mirrored} archivo(s) sincronizado(s).")

    return already_ok, downloaded, mirrored, errors


def main(argv: Optional[List[str]] = None) -> int:
    """CLI entrypoint."""
    parser = argparse.ArgumentParser(description="Sync L2 Sudamerica client files intelligently")
    parser.add_argument("client_dir", nargs="?", help="Path to L2 client root directory")
    parser.add_argument("--config", help="Path to config/servers.json for declarative update plan")
    parser.add_argument("--project-root", help="Project root directory (used with --config)")
    parser.add_argument("--server-id", help="Server ID inside servers.json (used with --config)")
    parser.add_argument(
        "--mirror-dir",
        action="append",
        default=[],
        help="Optional peer client directory to update from client_dir without extra downloads",
    )
    parser.add_argument(
        "--preserve",
        action="append",
        default=[],
        help="Relative file path to preserve (skip overwriting) on the target client",
    )
    parser.add_argument("--keep-d3d9", action="store_true", help="Do not skip system/d3d9.dll")
    parser.add_argument(
        "--check",
        action="store_true",
        help="Dry-run audit: check pending updates and QoL protections without writing files",
    )
    args = parser.parse_args(argv)

    mirror_specs: List[MirrorSpec] = []
    preserve_files: Set[str] = {_norm_rel(p) for p in args.preserve}

    if args.config and args.server_id:
        proj_root = args.project_root or os.path.abspath(
            os.path.join(os.path.dirname(args.config), "..")
        )
        client_dir, cfg_preserve, mirror_specs = load_update_plan(
            args.config, proj_root, args.server_id
        )
        preserve_files |= cfg_preserve
    elif args.client_dir:
        client_dir = args.client_dir
    else:
        parser.error("Provide either client_dir or --config + --server-id")

    ok, dl, mir, err = sync_client(
        client_dir,
        skip_d3d9=not args.keep_d3d9,
        mirror_dirs=args.mirror_dir,
        mirror_specs=mirror_specs,
        preserve_files=preserve_files,
        check_only=args.check,
    )
    print(
        f"[UPDATER] Completado: al_dia={ok}, descargados={dl}, espejados={mir}, errores={err}"
    )
    return 1 if err else 0


if __name__ == "__main__":
    sys.exit(main())
