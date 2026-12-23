#!/usr/bin/env python3
"""
Tests for setup_windows.ps1 / setup_windows.cmd, the unattended Windows installer.

Static checks run everywhere. Behavioural checks need PowerShell: Windows PowerShell 5.1 on Windows (CI windows job),
pwsh elsewhere (skipped if missing). They run the real script against a fake client and compare its Option.ini
byte for byte with scripts/patch_option_ini.py, so both platforms apply the same crash-guards and overrides.
"""
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
PS1 = os.path.join(ROOT, "setup_windows.ps1")
CMD = os.path.join(ROOT, "setup_windows.cmd")
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import patch_option_ini  # noqa: E402


def read(path):
    with open(path, "rb") as f:
        return f.read()


def ps_value(name):
    m = re.search(r"^\$%s\s*=\s*'([^']*)'" % name, read(PS1).decode("ascii"), re.M)
    return m.group(1) if m else None


def powershell():
    return shutil.which("powershell") if os.name == "nt" else shutil.which("pwsh")


def ps_env():
    # like a double click: Windows PowerShell 5.1 must not inherit the PowerShell 7 module path of a CI step
    env = dict(os.environ)
    if os.name == "nt":
        env.pop("PSModulePath", None)
    return env


def server_overrides(server_id, mode=""):
    return patch_option_ini.load_server_overrides(os.path.join(ROOT, "config", "servers.json"), server_id, mode)


def dxvk_archive():
    path = os.path.join(ROOT, "downloads", "dxvk-%s.tar.gz" % ps_value("DxvkVersion"))
    return path if os.path.isfile(path) else None


class TestStatic(unittest.TestCase):
    def test_ascii_only(self):
        # Windows PowerShell 5.1 reads BOM-less scripts as ANSI: non-ASCII text would be garbled
        read(PS1).decode("ascii")
        read(CMD).decode("ascii")

    def test_cmd_is_a_crlf_wrapper_for_the_ps1(self):
        raw = read(CMD)
        self.assertNotIn(b"\n", raw.replace(b"\r\n", b""), "setup_windows.cmd must use CRLF")
        self.assertIn(b'-ExecutionPolicy Bypass -File "%~dp0setup_windows.ps1" %*', raw)

    def test_dxvk_matches_linux_setup(self):
        sh = read(os.path.join(ROOT, "scripts", "setup_dxvk.sh")).decode()
        self.assertIn('DXVK_VERSION="%s"' % ps_value("DxvkVersion"), sh)
        self.assertIn('DXVK_SHA256="%s"' % ps_value("DxvkSha256"), sh)
        self.assertRegex(ps_value("DxvkSha256"), r"^[0-9a-f]{64}$")

    def test_crash_guards_match_python(self):
        src = read(PS1).decode("ascii")
        m = re.search(r"\$CrashGuards = \[ordered\]@\{(.*?)\}", src)
        ps = re.findall(r"(\w+) = '([^']*)'", m.group(1))
        self.assertEqual(ps, list(patch_option_ini.CRASH_GUARDS))

    def test_profiles_point_to_existing_templates_and_servers(self):
        src = read(PS1).decode("ascii")
        with open(os.path.join(ROOT, "config", "servers.json")) as f:
            data = json.load(f)
        entries = re.findall(r"Id = '([^']+)'; Mode = '([^']*)'; Option = '([^']+)'; Dxvk = '([^']+)'", src)
        self.assertEqual({(e[0], e[1]) for e in entries}, {("l2suda-optimizado", ""), ("l2suda-optimizado", "asedio")})
        for sid, mode, opt, dx in entries:
            self.assertIn(sid, data["servers"])
            self.assertTrue(os.path.isfile(os.path.join(ROOT, "config", opt)), opt)
            self.assertTrue(os.path.isfile(os.path.join(ROOT, "config", dx)), dx)
            decl = data["modes"][mode] if mode else data["servers"][sid]
            self.assertEqual(decl.get("dxvk_template", "dxvk.conf.template"), dx)
            if mode:
                self.assertEqual(decl["option_template"], opt)

    def test_no_cmdlets_from_utility_module_for_hashing(self):
        self.assertNotIn("Get-FileHash -", read(PS1).decode("ascii"))

    def test_never_touches_protected_files(self):
        note = "ban-safe: never touches l2.exe, l2.ini, cliext.dll or .utx files."
        src = read(PS1).decode("ascii").lower()
        self.assertIn(note, src)
        for name in ("l2.ini", "cliext.dll", ".utx"):
            self.assertNotIn(name, src.replace(note, ""))


@unittest.skipUnless(powershell(), "PowerShell not available")
class TestBehaviour(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="l2win_")
        self.client = os.path.join(self.tmp, "Lineage II")  # space in the path on purpose
        self.system = os.path.join(self.client, "system")
        os.makedirs(self.system)
        exe = os.path.join(self.system, "L2.exe")
        if os.name == "nt":
            shutil.copy(os.path.join(os.environ["SystemRoot"], "System32", "hostname.exe"), exe)
        else:
            with open(exe, "w") as f:
                f.write("#!/bin/sh\nexit 0\n")
            os.chmod(exe, 0o755)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def ps(self, *args):
        cmd = [powershell(), "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", PS1,
               "-NonInteractive", "-NoShortcut", "-ClientDir", self.client, *args]
        return subprocess.run(cmd, capture_output=True, text=True, timeout=300, env=ps_env())

    def ini(self):
        return os.path.join(self.system, "Option.ini")

    def python_reference(self, raw, server_id, mode=""):
        path = os.path.join(self.tmp, "ref.ini")
        with open(path, "wb") as f:
            f.write(raw)
        patch_option_ini.patch_option_ini(path, server_overrides(server_id, mode))
        return read(path)

    def assert_run_matches_python(self, raw, perfil="optimizado", mode=""):
        with open(self.ini(), "wb") as f:
            f.write(raw)
        res = self.ps("-Run", "-Perfil", perfil)
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertEqual(read(self.ini()), self.python_reference(raw, "l2suda-optimizado", mode))

    def test_run_matches_python_on_template(self):
        self.assert_run_matches_python(read(os.path.join(ROOT, "config", "Option.optimized.ini.template")))

    def test_run_matches_python_on_crlf_lowercase_missing_sections(self):
        raw = (b"[Video]\r\nuseagp=True\r\nPostProc=1\r\nGamePlayViewportX=1920\r\n\r\n"
               b"[ClippingRange]\r\nterrain=6.000000\r\n\r\n[Game]\r\nCamera=1\xe9\r\n")
        self.assert_run_matches_python(raw)

    def test_run_matches_python_on_duplicate_sections_and_no_trailing_newline(self):
        raw = b"[Video]\nPostProc=1\n\n[Game]\nA=1\n[Video]\nX=2\n[L2WaterEffect]\nIsUseEffect=False"
        self.assert_run_matches_python(raw)

    def test_run_matches_python_when_one_section_needs_inserts(self):
        self.assert_run_matches_python(b"[Video]\r\nPostProc=1\r\n", "asedio", "asedio")

    def test_run_siege_applies_only_crash_guards(self):
        raw = read(os.path.join(ROOT, "config", "Option.siege.ini.template")).replace(b"PostProc=0", b"PostProc=1")
        self.assert_run_matches_python(raw, "asedio", "asedio")

    def test_relative_client_dir_works(self):
        with open(self.ini(), "wb") as f:
            f.write(b"[Video]\nPostProc=1\n")
        res = subprocess.run([powershell(), "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", PS1, "-NonInteractive",
                              "-Run", "-ClientDir", os.path.basename(self.client)],
                             cwd=self.tmp, capture_output=True, text=True, timeout=300, env=ps_env())
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertIn(b"PostProc=0", read(self.ini()))

    def test_missing_client_fails_cleanly(self):
        shutil.rmtree(self.system)
        res = self.ps("-NoDxvk")
        self.assertEqual(res.returncode, 1)
        self.assertIn("No se encontro system\\L2.exe", res.stdout)

    def test_install_without_dxvk_writes_backup_profile_and_resolution(self):
        with open(self.ini(), "wb") as f:
            f.write(b"[Video]\r\nOld=1\r\n")
        res = self.ps("-NoDxvk", "-Width", "2560", "-Height", "1440", "-RefreshRate", "144")
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertEqual(read(self.ini() + ".bak"), b"[Video]\r\nOld=1\r\n")
        text = read(self.ini()).decode("latin-1")
        for line in ("GamePlayViewportX=2560", "GamePlayViewportY=1368", "RefreshRate=144", "Terrain=8.000000",
                     "IsKeepMinFrameRate=False", "UseAGP=False", "StartupFullScreen=False"):
            self.assertRegex(text, r"(?m)^%s\r?$" % re.escape(line))
        dx = read(os.path.join(self.system, "dxvk.conf")).decode()
        self.assertRegex(dx, r"(?m)^d3d9\.maxFrameRate = 144\r?$")
        self.assertIn("d3d9.deviceLossOnFocusLoss", dx)
        # a second install keeps the first backup (the user's original settings)
        self.assertEqual(self.ps("-NoDxvk").returncode, 0)
        self.assertEqual(read(self.ini() + ".bak"), b"[Video]\r\nOld=1\r\n")

    @unittest.skipUnless(os.name == "nt", "desktop shortcut only exists on Windows")
    def test_install_creates_launcher_shortcut(self):
        res = subprocess.run([powershell(), "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", PS1,
                              "-NonInteractive", "-NoDxvk", "-ClientDir", self.client],
                             capture_output=True, text=True, timeout=300, env=ps_env())
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        desktop = subprocess.run([powershell(), "-NoProfile", "-Command", "[Environment]::GetFolderPath('Desktop')"],
                                 capture_output=True, text=True, env=ps_env()).stdout.strip()
        lnk = os.path.join(desktop, "L2 Sudamerica (optimizado).lnk")
        self.addCleanup(lambda: os.path.exists(lnk) and os.remove(lnk))
        args = subprocess.run([powershell(), "-NoProfile", "-Command",
                               "(New-Object -ComObject WScript.Shell).CreateShortcut('%s').Arguments" % lnk],
                              capture_output=True, text=True, env=ps_env()).stdout
        self.assertIn("-Run -NonInteractive -Perfil optimizado", args)
        self.assertIn('-ClientDir "%s"' % self.client, args)

    @unittest.skipUnless(dxvk_archive() or os.environ.get("CI"), "no DXVK archive and not in CI (needs download)")
    def test_install_puts_verified_dxvk_and_backs_up_other_d3d9(self):
        dl = os.path.join(self.tmp, "dl")
        os.makedirs(dl)
        if dxvk_archive():
            shutil.copy(dxvk_archive(), dl)
        with open(os.path.join(self.system, "d3d9.dll"), "wb") as f:
            f.write(b"reshade")
        res = self.ps("-DownloadDir", dl)
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        archive = os.path.join(dl, "dxvk-%s.tar.gz" % ps_value("DxvkVersion"))
        self.assertEqual(hashlib.sha256(read(archive)).hexdigest(), ps_value("DxvkSha256"))
        with tarfile.open(archive) as tf:
            want = tf.extractfile("dxvk-%s/x32/d3d9.dll" % ps_value("DxvkVersion")).read()
        self.assertEqual(read(os.path.join(self.system, "d3d9.dll")), want)
        self.assertEqual(read(os.path.join(self.system, "d3d9.dll.bak")), b"reshade")

    def test_corrupt_archive_is_replaced_by_a_verified_download_or_refused(self):
        dl = os.path.join(self.tmp, "dl")
        os.makedirs(dl)
        with open(os.path.join(dl, "dxvk-%s.tar.gz" % ps_value("DxvkVersion")), "wb") as f:
            f.write(b"not dxvk")
        res = self.ps("-DownloadDir", dl)
        dll = os.path.join(self.system, "d3d9.dll")
        if os.environ.get("CI"):  # online: the bad file must be replaced by a verified download
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        if res.returncode == 0:
            self.assertTrue(os.path.isfile(dll))
        else:  # offline: nothing installed from the bad file
            self.assertFalse(os.path.exists(dll))


if __name__ == "__main__":
    unittest.main()
