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
        entries = re.findall(r"Id = '([^']+)'; Mode = '([^']*)'; Option = '([^']+)'; Dxvk = '([^']+)'; "
                             r"Slot = '([^']+)'; DxvkFile = '([^']+)'", src)
        self.assertEqual({(e[0], e[1]) for e in entries}, {("l2suda-optimizado", ""), ("l2suda-optimizado", "asedio")})
        for sid, mode, opt, dx, slot, dxfile in entries:
            # same slot and file names as the Linux launcher (run_modes.py, l2_ctl.sh)
            self.assertEqual(slot, mode or "diario")
            self.assertEqual(dxfile, "dxvk.%s.conf" % mode if mode else "dxvk.conf")
            self.assertIn(sid, data["servers"])
            self.assertTrue(os.path.isfile(os.path.join(ROOT, "config", opt)), opt)
            self.assertTrue(os.path.isfile(os.path.join(ROOT, "config", dx)), dx)
            decl = data["modes"][mode] if mode else data["servers"][sid]
            self.assertEqual(decl.get("dxvk_template", "dxvk.conf.template"), dx)
            if mode:
                self.assertEqual(decl["option_template"], opt)

    def test_dxvk_dll_hash_matches_the_archive(self):
        # -RemoveDxvk deletes system\d3d9.dll only when it is this exact DLL
        self.assertRegex(ps_value("DxvkD3d9Sha256"), r"^[0-9a-f]{64}$")
        if dxvk_archive():
            with tarfile.open(dxvk_archive()) as tf:
                dll = tf.extractfile("dxvk-%s/x32/d3d9.dll" % ps_value("DxvkVersion")).read()
            self.assertEqual(hashlib.sha256(dll).hexdigest(), ps_value("DxvkD3d9Sha256"))

    def test_readme_runs_the_cmd_wrapper(self):
        # a bare .ps1 is refused by the default execution policy; the .cmd passes -ExecutionPolicy Bypass
        readme = read(os.path.join(ROOT, "README.md")).decode()
        self.assertIn("setup_windows.cmd -ClientDir", readme)
        self.assertNotIn(".\\setup_windows.ps1 -ClientDir", readme)

    def test_ci_pins_actions_and_limits_permissions(self):
        ci = read(os.path.join(ROOT, ".github", "workflows", "ci.yml")).decode().replace("\r\n", "\n")  # CRLF checkout
        uses = re.findall(r"uses:\s*(\S+)", ci)
        self.assertTrue(uses)
        for u in uses:
            self.assertRegex(u, r"^[\w.-]+/[\w.-]+@[0-9a-f]{40}$", "pin actions by commit SHA: " + u)
        self.assertRegex(ci, r"(?m)^permissions:\n\s+contents: read$")
        self.assertIn("dxvk-", ci, "the DXVK archive is cached between runs")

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
        # long form: GitHub's Windows TEMP uses 8.3 names (RUNNER~1), unlike the paths a player passes
        self.tmp = os.path.realpath(tempfile.mkdtemp(prefix="l2win_"))
        self.client = os.path.join(self.tmp, "Lineage II")  # space in the path on purpose
        self.appdata = os.path.join(self.tmp, "appdata")
        self.system = os.path.join(self.client, "system")
        os.makedirs(self.system)
        exe = os.path.join(self.system, "L2.exe")
        if os.name == "nt":
            shutil.copy(os.path.join(os.environ["SystemRoot"], "System32", "hostname.exe"), exe)
        else:
            with open(exe, "w") as f:  # records what the launcher passed to DXVK
                f.write('#!/bin/sh\nprintf "%s" "$DXVK_CONFIG_FILE" > "$(dirname "$0")/../launched.txt"\n')
            os.chmod(exe, 0o755)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def ps(self, *args, script=PS1, **env_extra):
        cmd = [powershell(), "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", script,
               "-NonInteractive", "-NoShortcut", "-ClientDir", self.client, *args]
        env = ps_env()
        env["LOCALAPPDATA"] = self.appdata
        env.update(env_extra)
        return subprocess.run(cmd, capture_output=True, text=True, timeout=300, env=env, stdin=subprocess.DEVNULL)

    def ps_eval(self, code, **env_extra):
        """Dot-sources the installer (its main part does not run) and evaluates code."""
        env = ps_env()
        env.update(env_extra)
        res = subprocess.run([powershell(), "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command",
                              ". '%s'; %s" % (PS1.replace("'", "''"), code)],
                             capture_output=True, text=True, timeout=120, env=env, stdin=subprocess.DEVNULL)
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        return res.stdout.strip()

    def sys_file(self, name):
        return os.path.join(self.system, name)

    def launched_with(self):
        """DXVK_CONFIG_FILE seen by the fake L2.exe (Start-Process is asynchronous)."""
        path = os.path.join(self.client, "launched.txt")
        import time
        for _ in range(100):
            if os.path.exists(path):
                with open(path) as f:
                    return f.read()
            time.sleep(0.05)
        self.fail("L2.exe was not started")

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
        if mode:  # this file is already the mode's: -Run patches it in place instead of switching slots
            with open(self.sys_file(".l2_option_mode"), "w") as f:
                f.write(mode + "\n")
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
        # StartupResolution as adapt_display.py writes it on Linux: the full screen, not the viewport
        for line in ("GamePlayViewportX=2560", "GamePlayViewportY=1368", "StartupResolutionX=2560",
                     "StartupResolutionY=1440", "RefreshRate=144", "Terrain=8.000000",
                     "IsKeepMinFrameRate=False", "UseAGP=False", "StartupFullScreen=False"):
            self.assertRegex(text, r"(?m)^%s\r?$" % re.escape(line))
        dx = read(os.path.join(self.system, "dxvk.conf")).decode()
        self.assertRegex(dx, r"(?m)^d3d9\.maxFrameRate = 144\r?$")
        self.assertIn("d3d9.deviceLossOnFocusLoss", dx)
        # a second install keeps the first backup (the user's original settings)
        self.assertEqual(self.ps("-NoDxvk").returncode, 0)
        self.assertEqual(read(self.ini() + ".bak"), b"[Video]\r\nOld=1\r\n")


    # --- per-mode settings, as on Linux -------------------------------------------------------------------------
    @unittest.skipIf(os.name == "nt", "the fake L2.exe that records its environment is a shell script")
    def test_modes_keep_their_own_option_ini_and_dxvk_conf(self):
        self.assertEqual(self.ps("-NoDxvk", "-Width", "2560", "-Height", "1440", "-RefreshRate", "144").returncode, 0)
        siege_dx = read(self.sys_file("dxvk.asedio.conf")).decode()
        self.assertRegex(siege_dx, r"(?m)^d3d9\.samplerAnisotropy = 4\r?$", "the siege template")
        self.assertRegex(siege_dx, r"(?m)^d3d9\.maxFrameRate = 144\r?$", "same frame cap as the daily mode")
        self.assertIn(b"GamePlayViewportX=2560", read(self.sys_file("Option.asedio.ini")))
        daily = read(self.ini()).replace(b"[Video]", b"[Video]\r\nMyDailyTweak=1", 1)
        with open(self.ini(), "wb") as f:
            f.write(daily)

        res = self.ps("-Run", "-Perfil", "asedio")
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertEqual(self.launched_with(), self.sys_file("dxvk.asedio.conf"))
        self.assertIn(b"SkipAnim=1", read(self.ini()), "Option.ini is the siege one")
        self.assertIn(b"MyDailyTweak=1", read(self.sys_file("Option.diario.ini")), "daily settings kept aside")
        self.assertEqual(read(self.sys_file(".l2_option_mode")).strip(), b"asedio")

        os.remove(os.path.join(self.client, "launched.txt"))
        self.assertEqual(self.ps("-Run", "-Perfil", "optimizado").returncode, 0)
        self.assertEqual(self.launched_with(), self.sys_file("dxvk.conf"))
        self.assertIn(b"MyDailyTweak=1", read(self.ini()), "the daily Option.ini is back")
        self.assertIn(b"SkipAnim=1", read(self.sys_file("Option.asedio.ini")))

    def test_slot_switch_matches_python_in_every_state(self):
        # the same crash-safe order as scripts/run_modes.py: compare both over every combination of files
        import itertools
        import run_modes
        tmpl = os.path.join(self.tmp, "template.ini")
        with open(tmpl, "wb") as f:
            f.write(b"T")
        cases = []
        for ini, marker, diario, asedio, slot, with_tmpl in itertools.product(
                (None, b"I"), (None, b"asedio\n", b"diario\n", b"bad slot\n"), (None, b"D"), (None, b"A"),
                ("diario", "asedio"), (True, False)):
            cases.append(dict(ini=ini, marker=marker, diario=diario, asedio=asedio, slot=slot, tmpl=with_tmpl))

        def build(base, c):
            os.makedirs(base)
            for name, data in (("Option.ini", c["ini"]), (".l2_option_mode", c["marker"]),
                               ("Option.diario.ini", c["diario"]), ("Option.asedio.ini", c["asedio"])):
                if data is not None:
                    with open(os.path.join(base, name), "wb") as f:
                        f.write(data)

        def snapshot(base):
            return {n: read(os.path.join(base, n)) for n in sorted(os.listdir(base))}

        calls = []
        for i, c in enumerate(cases):
            py, ps = os.path.join(self.tmp, "py%d" % i), os.path.join(self.tmp, "ps%d" % i)
            build(py, c)
            build(ps, c)
            c["py_result"] = run_modes.select_option_ini(py, c["slot"], tmpl if c["tmpl"] else None)
            calls.append("Select-OptionSlot '%s' '%s' '%s'" % (ps, c["slot"], tmpl if c["tmpl"] else ""))
        out = self.ps_eval("; ".join(calls)).splitlines()
        self.assertEqual(len(out), len(cases), out)
        for i, c in enumerate(cases):
            with self.subTest(case=c):
                self.assertEqual(out[i], c["py_result"])
                self.assertEqual(snapshot(os.path.join(self.tmp, "ps%d" % i)),
                                 snapshot(os.path.join(self.tmp, "py%d" % i)))

    def test_atomic_write_does_not_share_a_fixed_temporary_name(self):
        # "<file>.tmp" was fixed: two writers of one file (two shortcuts clicked at once) wrote the same temp file
        target = self.sys_file("Option.ini")
        os.makedirs(target + ".tmp")  # whatever else may sit at the old fixed name
        self.ps_eval("Write-BytesAtomic '%s' ([byte[]](65, 66))" % target)
        self.assertEqual(read(target), b"AB")
        self.assertEqual(sorted(os.listdir(self.system)), ["L2.exe", "Option.ini", "Option.ini.tmp"])

    def test_run_waits_for_another_run_of_the_same_client(self):
        # -Run switches Option.ini slots and patches the file: two at once could interleave those steps
        holder = subprocess.Popen(
            [powershell(), "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command",
             ". '%s'; $m = New-Object Threading.Mutex($false, (Get-RunMutexName '%s')); [void]$m.WaitOne(); "
             "'held'; [Console]::Out.Flush(); Start-Sleep 60" % (PS1.replace("'", "''"), self.system)],
            stdout=subprocess.PIPE, text=True, env=ps_env(), stdin=subprocess.DEVNULL)
        self.addCleanup(holder.wait)
        self.addCleanup(holder.kill)
        self.assertEqual(holder.stdout.readline().strip(), "held")
        with open(self.ini(), "wb") as f:
            f.write(b"[Video]\r\nUseAGP=True\r\n")
        out = self.ps_eval("$RunLockTimeoutMs = 300; try { Invoke-Run '%s'; 'launched' } catch { $_.Exception.Message }"
                           % self.client)
        self.assertIn("otra apertura", out)
        self.assertEqual(read(self.ini()), b"[Video]\r\nUseAGP=True\r\n", "nothing touched while it waits")
        holder.kill()
        holder.wait()
        # the owner died without releasing it: an abandoned mutex is simply taken over
        out = self.ps_eval("$RunLockTimeoutMs = 300; Invoke-Run '%s'; 'launched'" % self.client)
        self.assertTrue(out.endswith("launched"), out)

    def test_rerun_keeps_in_game_settings_and_returns_to_the_daily_slot(self):
        self.assertEqual(self.ps("-NoDxvk", "-Width", "2560", "-Height", "1440", "-RefreshRate", "144").returncode, 0)
        with open(self.ini(), "ab") as f:
            f.write(b"[Game]\r\nKeepMe=1\r\n")
        self.assertEqual(self.ps("-Run", "-Perfil", "asedio").returncode, 0)  # leaves the siege slot active
        res = self.ps("-NoDxvk")
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertEqual(read(self.sys_file(".l2_option_mode")).strip(), b"diario")
        text = read(self.ini())
        self.assertIn(b"KeepMe=1", text, "a re-run does not reset the player's settings")
        self.assertIn(b"GamePlayViewportX=2560", text, "nor the screen size")
        self.assertRegex(read(self.sys_file("dxvk.conf")).decode(), r"(?m)^d3d9\.maxFrameRate = 144\r?$")

    # --- -Run errors are visible ------------------------------------------------------------------------------
    def test_run_error_is_logged(self):
        os.makedirs(self.ini())  # unreadable Option.ini: the hidden shortcut window would swallow the error
        res = self.ps("-Run")
        self.assertEqual(res.returncode, 1)
        with open(os.path.join(self.appdata, "L2Sudamerica", "run.log"), encoding="utf-8") as f:
            log = f.read()
        self.assertIn("ERROR", log)
        self.assertIn("Option.ini", log)

    # --- DXVK removal and backups ----------------------------------------------------------------------------
    def dxvk_dll(self):
        local = os.path.join(ROOT, "tools", "dxvk_32", "d3d9.dll")
        if os.path.isfile(local):
            return read(local)
        if dxvk_archive():
            with tarfile.open(dxvk_archive()) as tf:
                return tf.extractfile("dxvk-%s/x32/d3d9.dll" % ps_value("DxvkVersion")).read()
        self.skipTest("no DXVK d3d9.dll at hand")

    def test_remove_dxvk_restores_the_previous_d3d9(self):
        with open(self.sys_file("d3d9.dll"), "wb") as f:
            f.write(self.dxvk_dll())
        with open(self.sys_file("d3d9.dll.bak"), "wb") as f:
            f.write(b"reshade")
        res = self.ps("-RemoveDxvk")
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertEqual(read(self.sys_file("d3d9.dll")), b"reshade")
        self.assertFalse(os.path.exists(self.sys_file("d3d9.dll.bak")))

    def test_remove_dxvk_never_deletes_a_foreign_d3d9(self):
        with open(self.sys_file("d3d9.dll"), "wb") as f:
            f.write(b"someone else's dll")
        res = self.ps("-RemoveDxvk")
        self.assertEqual(res.returncode, 1)
        self.assertEqual(read(self.sys_file("d3d9.dll")), b"someone else's dll")

    @unittest.skipUnless(dxvk_archive(), "needs the DXVK archive in downloads/")
    def test_second_foreign_d3d9_gets_a_dated_backup(self):
        dl = os.path.join(self.tmp, "dl")
        os.makedirs(dl)
        shutil.copy(dxvk_archive(), dl)
        with open(self.sys_file("d3d9.dll.bak"), "wb") as f:
            f.write(b"first")
        with open(self.sys_file("d3d9.dll"), "wb") as f:
            f.write(b"second")
        res = self.ps("-DownloadDir", dl)
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertEqual(read(self.sys_file("d3d9.dll.bak")), b"first")
        dated = [n for n in os.listdir(self.system) if n.startswith("d3d9.dll.bak-")]
        self.assertEqual(len(dated), 1, os.listdir(self.system))
        self.assertEqual(read(self.sys_file(dated[0])), b"second")

    # --- Program Files and UAC virtualisation ----------------------------------------------------------------
    @unittest.skipIf(os.name == "nt" or os.geteuid() == 0, "needs a read-only directory (POSIX, not root)")
    def test_read_only_program_files_fails_with_a_clear_message(self):
        with open(self.ini(), "wb") as f:
            f.write(b"[Video]\n")
        os.chmod(self.system, 0o555)
        self.addCleanup(os.chmod, self.system, 0o755)
        res = self.ps("-NoDxvk", ProgramFiles=self.tmp)
        self.assertEqual(res.returncode, 1, res.stdout + res.stderr)
        self.assertIn("Program Files", res.stdout)

    def make_virtualstore_copy(self):
        root = os.path.splitdrive(self.client)[1].lstrip("\\/")
        vs_system = os.path.join(self.appdata, "VirtualStore", root, "system")
        os.makedirs(vs_system)
        with open(os.path.join(vs_system, "Option.ini"), "wb") as f:
            f.write(b"[Video]\nPostProc=1\n")
        return vs_system

    def test_virtualstore_copy_is_found_under_program_files(self):
        # unit level, so it also runs on Windows (where CreateProcess re-sets %ProgramFiles% for every process)
        vs_system = self.make_virtualstore_copy()
        code = "$ProgramFilesRoots = @('%s'); Get-OptionDir '%s'" % (self.tmp, self.system)
        self.assertEqual(self.ps_eval(code, LOCALAPPDATA=self.appdata).splitlines()[-1], vs_system)
        code = "$ProgramFilesRoots = @('%s'); Get-OptionDir '%s'" % (os.path.join(self.tmp, "elsewhere"), self.system)
        self.assertEqual(self.ps_eval(code, LOCALAPPDATA=self.appdata).splitlines()[-1], self.system)

    @unittest.skipIf(os.name == "nt", "Windows re-sets %ProgramFiles% per process: covered by the unit test above")
    def test_virtualstore_copy_is_the_one_patched(self):
        # under Program Files a legacy 32-bit L2.exe reads %LOCALAPPDATA%\VirtualStore\... once a copy exists there
        vs_system = self.make_virtualstore_copy()
        with open(self.ini(), "wb") as f:
            f.write(b"[Video]\nPostProc=1\n")
        res = self.ps("-Run", ProgramFiles=self.tmp)
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertIn(b"PostProc=0", read(os.path.join(vs_system, "Option.ini")))
        self.assertEqual(read(self.ini()), b"[Video]\nPostProc=1\n", "the file the game does not read is left alone")
        self.assertIn("VirtualStore", res.stdout)

    # --- the shortcut must not depend on the download folder -------------------------------------------------
    def test_install_copies_itself_to_localappdata(self):
        self.assertEqual(self.ps("-NoDxvk").returncode, 0)
        app = os.path.join(self.appdata, "L2Sudamerica")
        self.assertEqual(read(os.path.join(app, "setup_windows.ps1")), read(PS1))
        for name in ("servers.json", "Option.optimized.ini.template", "Option.siege.ini.template",
                     "dxvk.conf.template", "dxvk.siege.conf.template"):
            self.assertTrue(os.path.isfile(os.path.join(app, "config", name)), name)
        with open(self.ini(), "ab") as f:
            f.write(b"[Video]\r\nPostProc=1\r\n")
        res = self.ps("-Run", script=os.path.join(app, "setup_windows.ps1"))
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertNotIn(b"PostProc=1", read(self.ini()))

    # --- resolution -------------------------------------------------------------------------------------------
    def test_invalid_resolution_is_refused_before_touching_anything(self):
        res = self.ps("-NoDxvk", "-Width", "100", "-Height", "50")
        self.assertEqual(res.returncode, 1)
        self.assertIn("Resolucion", res.stdout)
        self.assertFalse(os.path.exists(self.ini()))

    # --- small helpers ----------------------------------------------------------------------------------------
    def test_shortcut_argument_quoting_survives_a_drive_root(self):
        # "D:\" in a command line: the backslash would escape the closing quote
        self.assertEqual(self.ps_eval("ConvertTo-QuotedArg 'D:\\'"), '"D:\\\\"')
        self.assertEqual(self.ps_eval("ConvertTo-QuotedArg 'C:\\Lineage II'"), '"C:\\Lineage II"')

    def test_client_dir_argument_keeps_a_drive_root(self):
        # TrimEnd('\\') turned "D:\" into "D:", which means "the current folder on drive D"
        self.assertEqual(self.ps_eval("ConvertTo-DirArg 'D:\\'"), "D:\\")
        self.assertEqual(self.ps_eval("ConvertTo-DirArg '\"C:\\L2\\\"'"), "C:\\L2")

    def test_driver_display_modes_are_made_usable(self):
        # Windows VMs report CurrentRefreshRate 1 ("hardware default"): the install failed on its own validation
        self.assertEqual(self.ps_eval("$m = ConvertTo-DisplayMode 1024 768 1; '{0}x{1}@{2}' -f $m.Width, $m.Height, $m.Hz"),
                         "1024x768@60")
        self.assertEqual(self.ps_eval("$m = ConvertTo-DisplayMode 2560 1440 144; '{0}x{1}@{2}' -f $m.Width, $m.Height, $m.Hz"),
                         "2560x1440@144")
        self.assertEqual(self.ps_eval("$null -eq (ConvertTo-DisplayMode 320 200 60)"), "True")

    def test_tar_comes_from_system32_first(self):
        # a Git-for-Windows GNU tar earlier in PATH reads "C:\..." as a remote host
        sysroot = os.path.join(self.tmp, "Windows")
        os.makedirs(os.path.join(sysroot, "System32"))
        tar = os.path.join(sysroot, "System32", "tar.exe")
        with open(tar, "w") as f:
            f.write("")
        self.assertEqual(self.ps_eval("Get-TarPath '%s'" % sysroot), tar)  # the env var: PowerShell needs the real one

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
        self.assertIn("-Run -ErrorBox -NonInteractive -Perfil optimizado", args)
        self.assertIn('-ClientDir "%s"' % self.client, args)
        app_script = os.path.join(os.environ["LOCALAPPDATA"], "L2Sudamerica", "setup_windows.ps1")
        self.assertIn('-File "%s"' % app_script, args, "the shortcut runs the copy, not the download folder")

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
