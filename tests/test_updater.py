#!/usr/bin/env python3
"""Unit tests for the integrated L2 Sudamerica updater (scripts/l2_updater.py)."""

import os
import subprocess
import sys
import tempfile
import unittest

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
SCRIPTS_DIR = os.path.join(PROJECT_ROOT, "scripts")
L2_CTL = os.path.join(SCRIPTS_DIR, "l2_ctl.sh")

if SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, SCRIPTS_DIR)


class TestL2Updater(unittest.TestCase):
    def test_parse_updater_ini_skips_headers_and_parses_entries(self):
        import l2_updater

        sample = (
            "Version|1\n"
            "Bytes|2102576988\n"
            "AA578B2FE930C6ECB1739AB5768DE1CA|system\\Engine.dll|30747136\n"
            "Bytes|0\n"
            "b66a86eaace402b8c8c01c08113f1360|system\\Npcgrp.dat|225584\n"
        )
        entries = l2_updater.parse_updater_ini(sample)
        self.assertEqual(
            entries,
            [
                ("AA578B2FE930C6ECB1739AB5768DE1CA", "system\\Engine.dll", 30747136),
                ("B66A86EAACE402B8C8C01C08113F1360", "system\\Npcgrp.dat", 225584),
            ],
        )

    def test_resolve_case_insensitive_matches_existing_files(self):
        import l2_updater

        with tempfile.TemporaryDirectory() as tmpdir:
            sys_dir = os.path.join(tmpdir, "system")
            os.makedirs(sys_dir)
            real_path = os.path.join(sys_dir, "npcgrp.dat")
            with open(real_path, "wb") as f:
                f.write(b"test")

            resolved = l2_updater.resolve_case_insensitive(tmpdir, "system\\Npcgrp.dat")
            self.assertEqual(resolved, real_path)

            new_path = l2_updater.resolve_case_insensitive(tmpdir, "textures\\CustomNew.utx")
            self.assertEqual(new_path, os.path.join(tmpdir, "textures", "CustomNew.utx"))

    def test_patch_noagp_idempotent(self):
        import l2_updater

        with tempfile.TemporaryDirectory() as tmpdir:
            dll_path = os.path.join(tmpdir, "D3DDrv.dll")
            buf = bytearray(l2_updater.MSG_OFFSET + len(l2_updater.MSG_ORIG) + 16)
            buf[l2_updater.JMP_OFFSET : l2_updater.JMP_OFFSET + len(l2_updater.JMP_ORIG)] = (
                l2_updater.JMP_ORIG
            )
            buf[l2_updater.MSG_OFFSET : l2_updater.MSG_OFFSET + len(l2_updater.MSG_ORIG)] = (
                l2_updater.MSG_ORIG
            )
            with open(dll_path, "wb") as f:
                f.write(buf)

            self.assertEqual(l2_updater.patch_noagp(dll_path), "patched")
            self.assertTrue(os.path.isfile(dll_path + ".orig"))
            with open(dll_path, "rb") as f:
                patched = f.read()
            self.assertEqual(
                patched[l2_updater.JMP_OFFSET : l2_updater.JMP_OFFSET + len(l2_updater.JMP_PATCH)],
                l2_updater.JMP_PATCH,
            )
            self.assertEqual(
                patched[l2_updater.MSG_OFFSET : l2_updater.MSG_OFFSET + len(l2_updater.MSG_PATCH)],
                l2_updater.MSG_PATCH,
            )
            self.assertEqual(l2_updater.patch_noagp(dll_path), "already_patched")

    def test_l2_ctl_usage_lists_update_command(self):
        res = subprocess.run([L2_CTL, "invalid_cmd"], capture_output=True, text=True)
        self.assertIn("update", res.stdout)

    def test_patch_noagp_breaks_hardlink_safely(self):
        import l2_updater

        with tempfile.TemporaryDirectory() as tmpdir:
            dir_a = os.path.join(tmpdir, "a")
            dir_b = os.path.join(tmpdir, "b")
            os.makedirs(dir_a)
            os.makedirs(dir_b)
            dll_a = os.path.join(dir_a, "D3DDrv.dll")
            dll_b = os.path.join(dir_b, "D3DDrv.dll")

            buf = bytearray(l2_updater.MSG_OFFSET + len(l2_updater.MSG_ORIG) + 16)
            buf[l2_updater.JMP_OFFSET : l2_updater.JMP_OFFSET + len(l2_updater.JMP_ORIG)] = (
                l2_updater.JMP_ORIG
            )
            buf[l2_updater.MSG_OFFSET : l2_updater.MSG_OFFSET + len(l2_updater.MSG_ORIG)] = (
                l2_updater.MSG_ORIG
            )
            with open(dll_a, "wb") as f:
                f.write(buf)
            os.link(dll_a, dll_b)

            self.assertEqual(os.stat(dll_a).st_ino, os.stat(dll_b).st_ino)
            self.assertEqual(l2_updater.patch_noagp(dll_a), "patched")
            self.assertNotEqual(os.stat(dll_a).st_ino, os.stat(dll_b).st_ino)
            self.assertFalse(l2_updater._is_noagp_patched(dll_b))

    def test_sync_client_atomic_hardlink_isolation_and_qol_preservation(self):
        import gzip
        import hashlib
        from unittest import mock
        import l2_updater

        engine_new = b"NEW_ENGINE_BINARY_2026"
        font_official = b"OFFICIAL_L2FONT_BYTES"
        font_qol = b"CUSTOM_CATACOMBS_MAP_QOL"
        d3d9_remote = b"REMOTE_D3D9_SHOULD_SKIP"
        d3d9_dxvk = b"LOCAL_DXVK_D3D9"
        old_engine = b"OLD_ENGINE_BINARY"

        def md5_hex(data: bytes) -> str:
            return hashlib.md5(data).hexdigest().upper()

        updater_ini = (
            "Version|1\n"
            f"{md5_hex(engine_new)}|system\\Engine.dll|{len(engine_new)}\n"
            f"{md5_hex(font_official)}|systextures\\L2Font-e.utx|{len(font_official)}\n"
            f"{md5_hex(d3d9_remote)}|system\\d3d9.dll|{len(d3d9_remote)}\n"
        ).encode("utf-8")

        remote_map = {
            "http://mock/updater.ini": updater_ini,
            "http://mock/system/Engine.dll.gzip": gzip.compress(engine_new),
            "http://mock/systextures/L2Font-e.utx.gzip": gzip.compress(font_official),
            "http://mock/system/d3d9.dll.gzip": gzip.compress(d3d9_remote),
        }

        class _FakeResp:
            def __init__(self, payload: bytes):
                self._payload = payload
                self._pos = 0

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def read(self, n: int = -1) -> bytes:
                if n < 0:
                    data = self._payload[self._pos :]
                    self._pos = len(self._payload)
                    return data
                data = self._payload[self._pos : self._pos + n]
                self._pos += len(data)
                return data

        def fake_urlopen(req, timeout=30):
            url = req.full_url if hasattr(req, "full_url") else str(req)
            if url not in remote_map:
                raise AssertionError(f"Unexpected URL fetched: {url}")
            return _FakeResp(remote_map[url])

        with tempfile.TemporaryDirectory() as tmpdir:
            primary = os.path.join(tmpdir, "opt")
            mirror_siege = os.path.join(tmpdir, "asedio")
            mirror_plus = os.path.join(tmpdir, "plus")
            sandbox = os.path.join(tmpdir, "clan-mod")

            for d in (primary, mirror_siege, mirror_plus, sandbox):
                os.makedirs(os.path.join(d, "system"))
                os.makedirs(os.path.join(d, "systextures"))
                with open(os.path.join(d, "system", "d3d9.dll"), "wb") as f:
                    f.write(d3d9_dxvk)

            # Simulate cp -al hardlink between primary, mirror_plus, and isolated sandbox
            with open(os.path.join(primary, "system", "engine.dll"), "wb") as f:
                f.write(old_engine)
            os.link(
                os.path.join(primary, "system", "engine.dll"),
                os.path.join(mirror_plus, "system", "engine.dll"),
            )
            os.link(
                os.path.join(primary, "system", "engine.dll"),
                os.path.join(sandbox, "system", "engine.dll"),
            )

            # Custom QoL L2Font-e.utx in mirror_plus
            with open(os.path.join(mirror_plus, "systextures", "L2Font-e.utx"), "wb") as f:
                f.write(font_qol)

            with mock.patch("urllib.request.urlopen", side_effect=fake_urlopen):
                specs = [
                    l2_updater.MirrorSpec(path=mirror_siege, preserve_files=set()),
                    l2_updater.MirrorSpec(
                        path=mirror_plus,
                        preserve_files={"systextures\\L2Font-e.utx"},
                    ),
                ]
                ok, dl, mir, err = l2_updater.sync_client(
                    primary,
                    base_url="http://mock/",
                    skip_d3d9=True,
                    mirror_specs=specs,
                )

            self.assertEqual(err, 0)
            self.assertEqual(dl, 2)  # Engine.dll + L2Font-e.utx
            self.assertEqual(mir, 3)  # siege(Engine + L2Font) + plus(Engine only)

            # Primary updated (case-insensitive match on engine.dll)
            with open(os.path.join(primary, "system", "engine.dll"), "rb") as f:
                self.assertEqual(f.read(), engine_new)
            # Isolated sandbox was NOT mutated despite original hardlink!
            with open(os.path.join(sandbox, "system", "engine.dll"), "rb") as f:
                self.assertEqual(f.read(), old_engine)
            # mirror_plus got Engine.dll but KEPT custom QoL L2Font-e.utx
            with open(os.path.join(mirror_plus, "system", "engine.dll"), "rb") as f:
                self.assertEqual(f.read(), engine_new)
            with open(os.path.join(mirror_plus, "systextures", "L2Font-e.utx"), "rb") as f:
                self.assertEqual(f.read(), font_qol)
            # DXVK d3d9.dll untouched everywhere
            for d in (primary, mirror_siege, mirror_plus):
                with open(os.path.join(d, "system", "d3d9.dll"), "rb") as f:
                    self.assertEqual(f.read(), d3d9_dxvk)

    def test_sync_client_check_only_does_not_modify_disk(self):
        import hashlib
        from unittest import mock
        import l2_updater

        payload = b"NEW_FILE_DATA"
        ini = f"Version|1\n{hashlib.md5(payload).hexdigest().upper()}|system\\Engine.dll|{len(payload)}\n".encode()

        class _FakeResp:
            def __init__(self, payload: bytes):
                self._payload = payload
                self._pos = 0

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def read(self, n: int = -1) -> bytes:
                if n < 0:
                    data = self._payload[self._pos :]
                    self._pos = len(self._payload)
                    return data
                data = self._payload[self._pos : self._pos + n]
                self._pos += len(data)
                return data

        with tempfile.TemporaryDirectory() as tmpdir:
            os.makedirs(os.path.join(tmpdir, "system"))
            with mock.patch("urllib.request.urlopen", return_value=_FakeResp(ini)):
                ok, dl, mir, err = l2_updater.sync_client(
                    tmpdir, base_url="http://mock/", check_only=True
                )
            self.assertEqual((ok, dl, mir, err), (0, 0, 0, 0))
            self.assertFalse(os.path.exists(os.path.join(tmpdir, "updater.ini")))
            self.assertFalse(os.path.exists(os.path.join(tmpdir, "system", "Engine.dll")))

    def test_load_update_plan_from_servers_json(self):
        import l2_updater

        config_path = os.path.join(PROJECT_ROOT, "config", "servers.json")
        target_dir, target_preserve, mirrors = l2_updater.load_update_plan(
            config_path, PROJECT_ROOT, "l2suda-optimizado"
        )
        self.assertEqual(target_dir, os.path.join(PROJECT_ROOT, "clients", "l2suda-optimizado"))
        self.assertEqual(target_preserve, {"systextures\\l2font-e.utx", "system\\zonename-e.dat"},
                         "the daily client keeps its catacomb map (qol_overlay)")

        mirror_by_name = {os.path.basename(m.path): m for m in mirrors}
        self.assertEqual(sorted(mirror_by_name), ["l2suda-optimizado-plus"])
        self.assertIn("systextures\\l2font-e.utx", mirror_by_name["l2suda-optimizado-plus"].preserve_files)

    def test_load_update_plan_isolated_profile_is_not_mirrored(self):
        # a profile with mirror_with_primary false is updated only on request, keeping its preserve_files
        import json
        import l2_updater

        cfg = {"servers": {
            "base": {"client_dir": "clients/base", "updater": {"primary": True}},
            "lab": {"client_dir": "clients/lab",
                    "updater": {"mirror_with_primary": False, "preserve_files": ["system\\SkillGrp.dat"]}},
        }}
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "servers.json")
            with open(path, "w", encoding="utf-8") as f:
                json.dump(cfg, f)
            _, _, mirrors = l2_updater.load_update_plan(path, d, "base")
            self.assertEqual(mirrors, [])
            lab_dir, lab_preserve, lab_mirrors = l2_updater.load_update_plan(path, d, "lab")
        self.assertEqual(lab_dir, os.path.join(d, "clients", "lab"))
        self.assertEqual(lab_mirrors, [])
        self.assertEqual(lab_preserve, {"system\\skillgrp.dat"})

    def test_updater_rejects_path_traversal_and_normalizes_bypass_variants(self):
        import l2_updater

        with tempfile.TemporaryDirectory() as tmpdir:
            for bad in (
                "..\\outside.txt",
                "system\\..\\..\\evil.sh",
                "/tmp/absolute.txt",
                "C:\\Windows\\System32\\cmd.exe",
                "system\\bad\x00name.dll",
            ):
                with self.assertRaises(ValueError, msg=f"Should reject {bad!r}"):
                    l2_updater.resolve_case_insensitive(tmpdir, bad)

            bad_ini = "AA578B2FE930C6ECB1739AB5768DE1CA|../../etc/cron.d/pwn|12\n"
            with self.assertRaises(ValueError):
                l2_updater.parse_updater_ini(bad_ini)

            self.assertEqual(l2_updater._norm_rel("system\\.\\d3d9.dll"), "system\\d3d9.dll")
            self.assertEqual(l2_updater._norm_rel("system\\\\d3d9.dll"), "system\\d3d9.dll")

    def test_updater_rejects_invalid_md5_and_negative_size(self):
        import l2_updater

        with self.assertRaises(ValueError):
            l2_updater.parse_updater_ini("NOT_AN_MD5|system\\Engine.dll|10\n")
        with self.assertRaises(ValueError):
            l2_updater.parse_updater_ini("AA578B2FE930C6ECB1739AB5768DE1CA|system\\Engine.dll|-5\n")

    def test_updater_blocks_symlink_escape_and_uses_safe_mirror_temp(self):
        import l2_updater

        with tempfile.TemporaryDirectory() as tmpdir:
            base = os.path.join(tmpdir, "client")
            outside = os.path.join(tmpdir, "outside")
            os.makedirs(base)
            os.makedirs(outside)
            os.symlink(outside, os.path.join(base, "system"))
            with self.assertRaises(ValueError):
                l2_updater.resolve_case_insensitive(base, "system\\Engine.dll")

        updater_src = os.path.join(SCRIPTS_DIR, "l2_updater.py")
        with open(updater_src, "r", encoding="utf-8") as f:
            src = f.read()
        self.assertNotIn("shutil.copy2(dll_path, orig_path)", src)
        self.assertNotIn('.l2mir_{os.getpid()}_', src)


if __name__ == "__main__":
    unittest.main()


class TestUpdaterPartialFailureAndOverlay(unittest.TestCase):
    """Review 2026-12-23: updater.ini was written before any download succeeded, and the mirror step copied primary
    files that had failed to update (or that the primary deliberately replaces) into the peers."""

    def setUp(self):
        import gzip
        import hashlib
        self.md5 = lambda b: hashlib.md5(b).hexdigest().upper()
        self.engine = b"NEW_ENGINE"
        self.font = b"OFFICIAL_FONT"
        self.ini = ("Version|2\n"
                    f"{self.md5(self.engine)}|system\\Engine.dll|{len(self.engine)}\n"
                    f"{self.md5(self.font)}|systextures\\L2Font-e.utx|{len(self.font)}\n").encode()
        self.remote = {"http://mock/updater.ini": self.ini,
                       "http://mock/system/Engine.dll.gzip": gzip.compress(self.engine),
                       "http://mock/systextures/L2Font-e.utx.gzip": gzip.compress(self.font)}
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.primary = os.path.join(self.tmp.name, "daily")
        self.peer = os.path.join(self.tmp.name, "peer")
        for d in (self.primary, self.peer):
            os.makedirs(os.path.join(d, "system"))
            os.makedirs(os.path.join(d, "systextures"))

    def urlopen(self, fail=()):
        remote = self.remote

        class Resp:
            def __init__(self, data):
                self.data, self.pos = data, 0

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def read(self, n=-1):
                chunk = self.data[self.pos:] if n < 0 else self.data[self.pos:self.pos + n]
                self.pos += len(chunk)
                return chunk

        def fake(req, timeout=30):
            url = req.full_url
            if url in fail:
                raise OSError("network down")
            return Resp(remote[url])
        return fake

    def sync(self, preserve=(), peer_preserve=(), fail=()):
        from unittest import mock
        import l2_updater
        with mock.patch("urllib.request.urlopen", side_effect=self.urlopen(fail)):
            return l2_updater.sync_client(self.primary, base_url="http://mock/", preserve_files=preserve,
                                          mirror_specs=[l2_updater.MirrorSpec(self.peer, set(peer_preserve))])

    def read(self, base, rel):
        p = os.path.join(base, rel)
        if not os.path.exists(p):
            return None
        with open(p, "rb") as f:
            return f.read()

    def test_failed_download_leaves_manifests_and_peers_alone(self):
        with open(os.path.join(self.primary, "system", "Engine.dll"), "wb") as f:
            f.write(b"OLD")
        _, _, _, errors = self.sync(fail=("http://mock/system/Engine.dll.gzip",))
        self.assertEqual(errors, 1)
        self.assertIsNone(self.read(self.primary, "updater.ini"), "no manifest claiming a version we don't have")
        self.assertIsNone(self.read(self.peer, "updater.ini"))
        self.assertIsNone(self.read(self.peer, "system/Engine.dll"), "stale primary file must not be mirrored")
        self.assertEqual(self.read(self.peer, "systextures/L2Font-e.utx"), self.font)

    def test_file_the_primary_replaces_is_downloaded_for_peers_that_do_not(self):
        with open(os.path.join(self.primary, "systextures", "L2Font-e.utx"), "wb") as f:
            f.write(b"QOL_MAP")
        _, _, _, errors = self.sync(preserve={"systextures\\L2Font-e.utx"})
        self.assertEqual(errors, 0)
        self.assertEqual(self.read(self.primary, "systextures/L2Font-e.utx"), b"QOL_MAP")
        self.assertEqual(self.read(self.peer, "systextures/L2Font-e.utx"), self.font, "peer gets the official file")
        self.assertEqual(self.read(self.primary, "updater.ini"), self.ini)
        self.assertEqual(self.read(self.peer, "updater.ini"), self.ini)

    def test_file_both_replace_is_left_alone_everywhere(self):
        for d in (self.primary, self.peer):
            with open(os.path.join(d, "systextures", "L2Font-e.utx"), "wb") as f:
                f.write(b"QOL_MAP")
        self.sync(preserve={"systextures\\L2Font-e.utx"}, peer_preserve={"systextures\\L2Font-e.utx"})
        self.assertEqual(self.read(self.peer, "systextures/L2Font-e.utx"), b"QOL_MAP")
