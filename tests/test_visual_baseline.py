#!/usr/bin/env python3
"""
Visual regression guard for Lineage 2 Linux Core.

Locks the declared visual baseline (DXVK, vkBasalt, Option.ini [ClippingRange]) so that
any future change that silently lowers image quality fails CI, and verifies the
per-launch enforcement path that undoes the client's own Option.ini rewrites.

Root cause covered (2026-12-21): the client rewrites Option.ini in-world (Options window
sliders cannot represent extended ranges), silently dropping [ClippingRange] from
10/8/8/8 to 8/6/4/6. Templates were only applied on first install or --force.
"""

import json
import os
import subprocess
import sys
import tempfile
import unittest

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
SCRIPTS_DIR = os.path.join(PROJECT_ROOT, "scripts")
CONFIG_DIR = os.path.join(PROJECT_ROOT, "config")
SERVERS_JSON = os.path.join(CONFIG_DIR, "servers.json")
PATCHER = os.path.join(SCRIPTS_DIR, "patch_option_ini.py")
GUARD = os.path.join(SCRIPTS_DIR, "visual_guard.py")

sys.path.insert(0, SCRIPTS_DIR)

# Minimum acceptable visual quality. Raising is free; lowering must be a deliberate edit here.
# Terrain=8 is the engine maximum: Terrain=10 made the client discard the whole section in-world
# and fall back to 8/6/4/6 (verified 2026-12-21). Do not raise Terrain above 8.
CLIPPING_FLOORS = {
    "Terrain": 8.0,
    "Actor": 8.0,
    "StaticMesh": 8.0,
    "StaticMeshLod": 8.0,
}
VISUAL_PROFILES = ("l2suda-optimizado", "l2suda-optimizado-plus")

# [Video] floors, derived from engine.dll disassembly (2026-12-21):
#   RenderActorLimited: 1->50, 2->100, 3->200, 4->300, 5->400, >=6->10000 rendered actors (0x1057a361).
#   WeatherEffect: 0 none, 1 half particle density, 2 full, 3 double (0x10606077).
VIDEO_FLOORS = {
    "RenderActorLimited": 6,
    "WeatherEffect": 2,
}
# Engine quality locks (engine.dll / nwindow.dll disassembly, 2026-12-21). The client can lower these
# silently, so the daily profiles re-impose exact values at every launch:
#   IsKeepMinFrameRate=True is a global low-quality mode (drops >=2 texture mips, forces ModelDetail and
#   SkipAnim, disables pawn shadows, nearest fog band, shrinks clipping ranges).
#   ModelDetail is inverted: 1/True *reduces* character mesh detail (0x106dd4c9).
#   TextureDetail=0 is full resolution (0x1073e910).
#   [L2WaterEffect] EffectType: only 1 and 2 are handled; 2 is the full reflection path.
VIDEO_QUALITY_LOCKS = {
    "IsKeepMinFrameRate": "False",
    "TextureDetail": "0",
    "ModelDetail": "0",
    "SkipAnim": "0",
    "PawnShadow": "True",
    "RenderDeco": "True",
}
WATER_QUALITY_LOCKS = {
    "IsUseEffect": "True",
    "EffectType": "2",
}
# Siege is CPU-bound in mass PvP: it must keep the actor cap and weather off.
SIEGE_VIDEO_CEILINGS = {
    "RenderActorLimited": 2,
    "WeatherEffect": 0,
}


def _kv(content: str) -> dict:
    out = {}
    for raw in content.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        out[k.strip()] = v.strip()
    return out


def _read(path: str) -> str:
    with open(path, "r", encoding="utf-8", errors="surrogateescape") as f:
        return f.read()


class TestOptionOverridesPatcher(unittest.TestCase):
    def setUp(self):
        import patch_option_ini  # noqa: E402

        self.mod = patch_option_ini
        self.tmp = tempfile.TemporaryDirectory()
        self.ini = os.path.join(self.tmp.name, "Option.ini")

    def tearDown(self):
        self.tmp.cleanup()

    def _write(self, data: bytes) -> None:
        with open(self.ini, "wb") as f:
            f.write(data)

    def _raw(self) -> bytes:
        with open(self.ini, "rb") as f:
            return f.read()

    def test_overrides_replace_existing_keys_preserving_crlf(self):
        self._write(
            b"[Video]\r\nUseAGP=False\r\nGPUAnimation=False\r\nPostProc=0\r\nStartupFullScreen=False\r\n"
            b"[ClippingRange]\r\nTerrain=8.000000\r\nStaticMesh=4.000000\r\nPawn=3.000000\r\n[Audio]\r\nX=1\r\n"
        )
        changed = self.mod.patch_option_ini(
            self.ini, {"ClippingRange": {"Terrain": "10.000000", "StaticMesh": "8.000000"}}
        )
        self.assertTrue(changed)
        raw = self._raw()
        self.assertNotIn(b"\n", raw.replace(b"\r\n", b""))
        self.assertIn(b"Terrain=10.000000\r\n", raw)
        self.assertIn(b"StaticMesh=8.000000\r\n", raw)
        self.assertIn(b"Pawn=3.000000\r\n", raw, "keys not overridden must be left untouched")
        self.assertIn(b"[Audio]\r\nX=1\r\n", raw)

    def test_overrides_insert_missing_key_inside_its_section(self):
        self._write(b"[ClippingRange]\nTerrain=8.000000\n[Audio]\nX=1\n")
        self.mod.patch_option_ini(self.ini, {"ClippingRange": {"StaticMeshLod": "8.000000"}})
        txt = self._raw().decode()
        sec = txt.split("[ClippingRange]", 1)[1].split("[Audio]", 1)[0]
        self.assertIn("StaticMeshLod=8.000000", sec)

    def test_overrides_create_missing_section(self):
        self._write(b"[Video]\nUseAGP=False\n")
        self.mod.patch_option_ini(self.ini, {"ClippingRange": {"Terrain": "10.000000"}})
        txt = self._raw().decode()
        self.assertIn("[ClippingRange]\nTerrain=10.000000", txt)

    def test_section_and_key_match_is_case_insensitive(self):
        self._write(b"[clippingrange]\nterrain=8.000000\n")
        self.mod.patch_option_ini(self.ini, {"ClippingRange": {"Terrain": "10.000000"}})
        txt = self._raw().decode()
        self.assertIn("Terrain=10.000000", txt)
        self.assertNotIn("terrain=8", txt)
        self.assertEqual(txt.lower().count("[clippingrange]"), 1)

    def test_overrides_are_idempotent(self):
        self._write(b"[ClippingRange]\r\nTerrain=8.000000\r\n")
        ov = {"ClippingRange": {"Terrain": "10.000000"}}
        self.mod.patch_option_ini(self.ini, ov)
        first = self._raw()
        self.assertFalse(self.mod.patch_option_ini(self.ini, ov))
        self.assertEqual(self._raw(), first)

    def test_overrides_cannot_weaken_crash_guards(self):
        self._write(b"[Video]\nUseAGP=False\n")
        for key in ("UseAGP", "GPUAnimation", "PostProc", "StartupFullScreen", "useagp"):
            with self.assertRaises(ValueError):
                self.mod.patch_option_ini(self.ini, {"Video": {key: "True"}})
        self.assertIn(b"UseAGP=False", self._raw())

    def test_cli_applies_server_overrides_from_servers_json(self):
        servers = {
            "servers": {
                "srv-a": {"option_overrides": {"ClippingRange": {"Terrain": "10.000000"}}},
                "srv-b": {},
            }
        }
        sj = os.path.join(self.tmp.name, "servers.json")
        with open(sj, "w", encoding="utf-8") as f:
            json.dump(servers, f)

        self._write(b"[ClippingRange]\nTerrain=8.000000\n")
        res = subprocess.run(
            [sys.executable, PATCHER, self.ini, "--servers-json", sj, "--server", "srv-a"],
            capture_output=True, text=True,
        )
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn(b"Terrain=10.000000", self._raw())

        self._write(b"[ClippingRange]\nTerrain=8.000000\n")
        res = subprocess.run(
            [sys.executable, PATCHER, self.ini, "--servers-json", sj, "--server", "srv-b"],
            capture_output=True, text=True,
        )
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn(b"Terrain=8.000000", self._raw())
        self.assertIn(b"UseAGP=False", self._raw(), "crash guards always applied")

        res = subprocess.run(
            [sys.executable, PATCHER, self.ini, "--servers-json", sj, "--server", "nope"],
            capture_output=True, text=True,
        )
        self.assertNotEqual(res.returncode, 0)


class TestDeclaredVisualBaseline(unittest.TestCase):
    def setUp(self):
        with open(SERVERS_JSON, "r", encoding="utf-8") as f:
            _data = json.load(f)
        self.servers = _data["servers"]
        self.modes = _data["modes"]

    def test_visual_profiles_enforce_clipping_floors(self):
        for sid in VISUAL_PROFILES:
            ov = self.servers[sid].get("option_overrides", {}).get("ClippingRange", {})
            for key, floor in CLIPPING_FLOORS.items():
                self.assertIn(key, ov, f"{sid}: [ClippingRange] {key} not enforced at launch")
                self.assertGreaterEqual(float(ov[key]), floor, f"{sid}: {key} below visual floor")

    def test_terrain_does_not_exceed_engine_maximum(self):
        for sid, srv in self.servers.items():
            terrain = srv.get("option_overrides", {}).get("ClippingRange", {}).get("Terrain")
            if terrain is not None:
                self.assertLessEqual(float(terrain), 8.0, f"{sid}: Terrain>8 triggers in-world reset")

    def test_overrides_are_well_formed_floats(self):
        for sid, srv in self.servers.items():
            for section, keys in srv.get("option_overrides", {}).items():
                self.assertIsInstance(keys, dict, f"{sid}:{section}")
                for k, v in keys.items():
                    self.assertIsInstance(v, str, f"{sid}:{section}.{k} must be a string")
                    if section == "ClippingRange":
                        self.assertRegex(v, r"^\d+\.\d{6}$", f"{sid}:{section}.{k}")

    def test_optimized_template_agrees_with_enforced_overrides(self):
        tmpl = _read(os.path.join(CONFIG_DIR, "Option.optimized.ini.template"))
        sec = _kv(tmpl.split("[ClippingRange]", 1)[1].split("[", 1)[0])
        for sid in VISUAL_PROFILES:
            ov = self.servers[sid]["option_overrides"]["ClippingRange"]
            for k, v in ov.items():
                self.assertEqual(float(sec[k]), float(v), f"template vs {sid} drift on {k}")

    def test_visual_profiles_enforce_video_floors(self):
        for sid in VISUAL_PROFILES:
            ov = self.servers[sid].get("option_overrides", {}).get("Video", {})
            for key, floor in VIDEO_FLOORS.items():
                self.assertIn(key, ov, f"{sid}: [Video] {key} not enforced at launch")
                self.assertRegex(ov[key], r"^\d+$", f"{sid}: [Video] {key} must be an integer string")
                self.assertGreaterEqual(int(ov[key]), floor, f"{sid}: [Video] {key} below visual floor")

    def test_optimized_template_agrees_with_video_overrides(self):
        tmpl = _read(os.path.join(CONFIG_DIR, "Option.optimized.ini.template"))
        sec = _kv(tmpl.split("[Video]", 1)[1].split("[", 1)[0])
        for sid in VISUAL_PROFILES:
            for k, v in self.servers[sid]["option_overrides"]["Video"].items():
                self.assertEqual(sec[k], v, f"template vs {sid} drift on [Video] {k}")

    def test_visual_profiles_lock_engine_quality_settings(self):
        for sid in VISUAL_PROFILES:
            ov = self.servers[sid].get("option_overrides", {})
            for section, locks in (("Video", VIDEO_QUALITY_LOCKS), ("L2WaterEffect", WATER_QUALITY_LOCKS)):
                for key, want in locks.items():
                    self.assertEqual(ov.get(section, {}).get(key), want,
                                     f"{sid}: [{section}] {key} must be re-imposed as {want}")

    def test_optimized_template_agrees_with_quality_locks(self):
        tmpl = _read(os.path.join(CONFIG_DIR, "Option.optimized.ini.template"))
        for section, locks in (("Video", VIDEO_QUALITY_LOCKS), ("L2WaterEffect", WATER_QUALITY_LOCKS)):
            sec = _kv(tmpl.split(f"[{section}]", 1)[1].split("[", 1)[0])
            for key, want in locks.items():
                self.assertEqual(sec.get(key), want, f"template [{section}] {key}")

    def test_siege_profile_does_not_inherit_quality_locks(self):
        # Siege deliberately runs ModelDetail=1 / SkipAnim=1 / no pawn shadows / no water effect.
        ov = self.modes["asedio"].get("option_overrides", {})
        self.assertNotIn("L2WaterEffect", ov)
        for key in VIDEO_QUALITY_LOCKS:
            if key != "IsKeepMinFrameRate":
                self.assertNotIn(key, ov.get("Video", {}), f"siege must not force daily {key}")

    def test_siege_profile_keeps_cpu_cheap_video_settings(self):
        tmpl = _kv(_read(os.path.join(CONFIG_DIR, "Option.siege.ini.template")).split("[Video]", 1)[1].split("[", 1)[0])
        ov = self.modes["asedio"].get("option_overrides", {}).get("Video", {})
        for key, ceiling in SIEGE_VIDEO_CEILINGS.items():
            self.assertLessEqual(int(tmpl[key]), ceiling, f"siege template {key}")
            if key in ov:
                self.assertLessEqual(int(ov[key]), ceiling, f"siege override {key}")

    def test_dxvk_templates_keep_default_texture_memory(self):
        # DXVK docs: textureMemory only caps *mapped* locked textures; it never affects quality or VRAM.
        # 0 (unlimited) lets a 32-bit L2.exe exhaust its address space in long sessions. Keep default (100).
        for name in ("dxvk.conf.template", "dxvk.siege.conf.template"):
            active = _kv(_read(os.path.join(CONFIG_DIR, name)))
            self.assertNotIn("d3d9.textureMemory", active, f"{name}: leave d3d9.textureMemory at DXVK default")

    def test_vkbasalt_smaa_threshold_keeps_ui_text_crisp(self):
        # 0.05 (half the SMAA default) made luma edge detection soften UI glyphs.
        active = _kv(_read(os.path.join(CONFIG_DIR, "vkBasalt.conf.template")))
        self.assertGreaterEqual(float(active["smaaThreshold"]), 0.10)

    def test_dxvk_template_image_quality_floor(self):
        active = _kv(_read(os.path.join(CONFIG_DIR, "dxvk.conf.template")))
        self.assertEqual(active.get("d3d9.samplerAnisotropy"), "16")
        # -0.375 adopted 2026-12-21 (sharper distant textures); below -0.5 shimmer outweighs the gain
        lod = float(active.get("d3d9.samplerLodBias", "0"))
        self.assertLessEqual(lod, -0.375)
        self.assertGreaterEqual(lod, -0.5)
        self.assertEqual(active.get("d3d9.clampNegativeLodBias"), "False")

    def test_vkbasalt_template_effect_chain_and_strengths(self):
        # Phase B (2026-12-21): tonemap:vibrance:curves were folded into one LUT pass (fewer 8-bit
        # re-quantisations); CAS was replaced by luma-only DLS (less colour haloing on UI text).
        active = _kv(_read(os.path.join(CONFIG_DIR, "vkBasalt.conf.template")))
        chain = active["effects"].split(":")
        # Phase C2 (2026-12-21): MXAO first (it needs the untouched frame), then AA, deband, grade, sharpen.
        # l2bloom (2026-12-22, won the in-game A/B in Goddard): glare around fire after AA, before deband/grade.
        # l2gi (2026-12-22, won the in-game A/B: field, lake, temple): depth-aware fake GI right after AA.
        self.assertEqual(chain, ["mxao", "smaa", "l2gi", "l2bloom", "deband", "lut", "dls"])
        self.assertTrue(active["l2gi"].strip('"').endswith("/config/l2fx/l2_gi.fx"))
        self.assertTrue(active["l2bloom"].strip('"').endswith("/config/l2fx/l2_bloom.fx"))
        for legacy in ("tonemap", "vibrance", "curves"):
            self.assertNotIn(legacy, chain, "colour passes live in the LUT (config/color_grade.json)")
        self.assertTrue(active["lutFile"].strip('"').endswith("/tools/vkbasalt/luts/l2_remaster.cube"))
        self.assertGreaterEqual(float(active["dlsSharpness"]), 0.3)
        # Above ~0.35 DLS gain at Nyquist (3.24x at 0.40) re-sharpens the stair-steps SMAA just blended.
        self.assertLessEqual(float(active["dlsSharpness"]), 0.35)
        self.assertLessEqual(float(active["dlsDenoise"]), 0.3)
        self.assertEqual(active.get("enableOnLaunch"), "True")

    def test_vkbasalt_deband_thresholds_preserve_texture_detail(self):
        # Numeric model (2026-12-21): avgdiff/middiff 1.2/1.1 remove the same sky/fog/DXT1 banding as
        # 2.4/2.2 but keep far more low-contrast texture detail (sigma=4 LSB: 72% -> 96% preserved).
        # Below 1.0 noisy skies start banding again.
        active = _kv(_read(os.path.join(CONFIG_DIR, "vkBasalt.conf.template")))
        for key in ("debandAvgdiff", "debandMiddiff"):
            self.assertGreaterEqual(float(active[key]), 1.0, key)
            self.assertLessEqual(float(active[key]), 1.2, key)

    def test_vkbasalt_toggle_key_does_not_collide_with_game_bindings(self):
        # Verified in-game 2026-12-21: Home (vkBasalt's default) also moves the L2 camera, so A/B
        # toggling changed the view. F1-F12 are skill bars. The right arrow is unbound in this client.
        active = _kv(_read(os.path.join(CONFIG_DIR, "vkBasalt.conf.template")))
        self.assertEqual(active.get("toggleKey"), "Right")

    def test_launcher_reports_configured_toggle_key(self):
        ctl = _read(os.path.join(SCRIPTS_DIR, "l2_ctl.sh"))
        self.assertNotIn("toggle: Home", ctl, "toggle key must be read from the active vkBasalt config")
        self.assertIn("toggle: ${vkb_toggle}", ctl)

    def test_vkbasalt_template_mxao_matches_approved_a2c(self):
        # A2c approved in-game 2026-12-21 over A2b (0.8/2.0/0.4): ~2x local darkening, no halos on
        # the HUD, nameplates or flat floor; whole chain ~1.5 ms at 1080p on the T1200.
        active = _kv(_read(os.path.join(CONFIG_DIR, "vkBasalt.conf.template")))
        self.assertEqual(active.get("depthCapture"), "on")
        self.assertTrue(active["mxao"].strip('"').endswith("/tools/vkbasalt/l2fx/l2_mxao.fx"))
        self.assertEqual(float(active["MXAO_SSAO_AMOUNT"]), 1.2)
        self.assertEqual(float(active["MXAO_SAMPLE_RADIUS"]), 3.0)
        self.assertEqual(float(active["MXAO_FADE_DEPTH_END"]), 0.6)
        self.assertEqual(int(active["MXAO_GLOBAL_SAMPLE_QUALITY_PRESET"]), 1)  # 8 samples: 24 measured <1 % less grain (2026-12-23)

    def test_launcher_builds_and_sanitizes_depth_effects(self):
        ctl = _read(os.path.join(SCRIPTS_DIR, "l2_ctl.sh"))
        self.assertIn('build_l2fx.py" ensure', ctl)
        self.assertIn('build_l2fx.py" sanitize --vkbasalt-conf', ctl)
        i_sanitize = ctl.index('build_l2fx.py" sanitize')
        self.assertLess(i_sanitize, ctl.index('export VKBASALT_CONFIG_FILE="${vkb_conf}"'))

    def test_launcher_disables_dxvk_layout_features_only_for_depth_capture(self):
        # DXVK 3.2.1 unified image layouts keep depth in GENERAL while vkBasalt assumes
        # DEPTH_STENCIL_ATTACHMENT_OPTIMAL; defrag could relocate the depth image under vkBasalt.
        ctl = _read(os.path.join(SCRIPTS_DIR, "l2_ctl.sh"))
        self.assertIn("dxvk.enableUnifiedImageLayouts=False;dxvk.enableMemoryDefrag=False", ctl)
        self.assertIn('build_l2fx.py" uses-depth', ctl)

    def test_setup_vkbasalt_fetches_pinned_quint_and_builds_l2fx(self):
        setup = _read(os.path.join(SCRIPTS_DIR, "setup_vkbasalt.sh"))
        self.assertIn("https://github.com/martymcmodding/qUINT.git", setup)
        self.assertIn("98fed77b26669202027f575a6d8f590426c21ebd", setup)
        self.assertIn('build_l2fx.py" ensure', setup)

    def test_launcher_color_grade_override_cannot_clobber_default_lut(self):
        # L2_COLOR_GRADE=<json> selects another grade for an A/B session; it must never rewrite the
        # shared default LUT (dual-box sessions and the default chain would silently change colour).
        ctl = _read(os.path.join(SCRIPTS_DIR, "l2_ctl.sh"))
        self.assertIn('${L2_COLOR_GRADE:-${L2_CONFIG_DIR}/color_grade.json}', ctl)
        self.assertIn('--forbid-lut "${L2_TOOLS_DIR}/vkbasalt/luts/l2_remaster.cube"', ctl)

    def test_launcher_ensures_lut_before_enabling_vkbasalt(self):
        # A missing .cube leaves vkBasalt's cube at 255 -> white screen. The launcher must generate or
        # verify the LUT and fall back to no vkBasalt if that fails.
        ctl = _read(os.path.join(SCRIPTS_DIR, "l2_ctl.sh"))
        self.assertIn('gen_color_lut.py" ensure --vkbasalt-conf "${vkb_conf}"', ctl)
        self.assertIn('--grade "${grade_json}"', ctl)
        self.assertIn("L2_VKBASALT_CONF", ctl, "A/B override for the vkBasalt config")
        self.assertNotIn('VKBASALT_CONFIG_FILE="${L2_TOOLS_DIR}/vkbasalt/vkBasalt.conf"', ctl)
        self.assertEqual(ctl.count('export VKBASALT_CONFIG_FILE="${vkb_conf}"'), 3)
        i_ensure = ctl.index('gen_color_lut.py" ensure')
        self.assertLess(i_ensure, ctl.index('export VKBASALT_CONFIG_FILE="${vkb_conf}"'))

    def test_apply_tuning_generates_lut(self):
        apply = _read(os.path.join(SCRIPTS_DIR, "apply_tuning.sh"))
        self.assertIn('gen_color_lut.py" ensure', apply)

    def test_visual_profiles_keep_vkbasalt_and_dxvk_enabled(self):
        for sid in VISUAL_PROFILES:
            self.assertTrue(self.servers[sid].get("dxvk"), sid)
            self.assertTrue(self.servers[sid].get("vkbasalt"), sid)
            self.assertTrue(self.servers[sid].get("nvidia_af_16x"), sid)


class TestEnforcementWiring(unittest.TestCase):
    def test_launch_enforces_overrides_with_opt_out(self):
        ctl = _read(os.path.join(SCRIPTS_DIR, "l2_ctl.sh"))
        self.assertIn('--servers-json "${L2_CONFIG_DIR}/servers.json" --server "${s_id}"', ctl)
        self.assertIn("L2_OPTION_OVERRIDES", ctl)

    def test_apply_tuning_enforces_overrides(self):
        apply = _read(os.path.join(SCRIPTS_DIR, "apply_tuning.sh"))
        self.assertIn('--servers-json "${L2_CONFIG_DIR}/servers.json" --server "${SERVER_ID}"', apply)

    def test_apply_tuning_rejects_unknown_profile_before_writing(self):
        # review finding #2: unknown id must fail before any file is written
        import shutil
        with tempfile.TemporaryDirectory() as tmp:
            for d in ("scripts", "config"):
                shutil.copytree(os.path.join(PROJECT_ROOT, d), os.path.join(tmp, d),
                                ignore=shutil.ignore_patterns("__pycache__", "relay", "credentials*"))
            sysdir = os.path.join(tmp, "clients", "typo-id", "system")
            os.makedirs(sysdir)
            env = dict(os.environ, L2_PROJECT_ROOT=tmp)
            res = subprocess.run(["bash", os.path.join(tmp, "scripts", "apply_tuning.sh"), "typo-id"],
                                 capture_output=True, text=True, env=env)
            self.assertNotEqual(res.returncode, 0)
            self.assertEqual(os.listdir(sysdir), [], "nothing may be written for an unknown profile")

    def test_mangohud_csv_logs_every_frame(self):
        # log_interval=100 sampled ~1 of 6 frames at 60 FPS and hid stutter spikes from A/B measurements
        ctl = _read(os.path.join(SCRIPTS_DIR, "l2_ctl.sh"))
        self.assertIn("toggle_logging=Shift_L+F2,log_interval=0", ctl)
        self.assertNotIn("log_interval=100", ctl)

    def test_exit_trap_helpers_do_not_use_function_locals(self):
        # Regression 2026-12-21: cleanup_run runs from the EXIT trap after run_server returned, so the
        # function-local _dualbox_dir was gone and `set -u` aborted with "variable sin asignar" (exit 1),
        # skipping the rest of the cleanup.
        ctl = _read(os.path.join(SCRIPTS_DIR, "l2_ctl.sh"))
        body = ctl.split("    cleanup_run() {", 1)[1].split("\n    }\n", 1)[0]
        for local in ("${_dualbox_dir}", "${client_dir}", "${client_system_dir}", "${s_id}"):
            self.assertNotIn(local, body)

    def test_doctor_runs_visual_guard(self):
        ctl = _read(os.path.join(SCRIPTS_DIR, "l2_ctl.sh"))
        self.assertIn("visual_guard.py", ctl)


class TestVisualGuardAudit(unittest.TestCase):
    """visual_guard.py detects drift between declared baseline and deployed client files."""

    def setUp(self):
        import visual_guard  # noqa: E402

        self.vg = visual_guard
        self.tmp = tempfile.TemporaryDirectory()
        root = self.tmp.name
        self.root = root
        os.makedirs(os.path.join(root, "config"))
        os.makedirs(os.path.join(root, "tools", "vkbasalt"))
        os.makedirs(os.path.join(root, "clients", "p1", "system"))
        self._w("config/dxvk.conf.template", "d3d9.samplerAnisotropy = 16\n")
        self._w("config/dxvk.siege.conf.template", "d3d9.samplerAnisotropy = 4\n")
        self._w("config/vkBasalt.conf.template", "effects = cas\nx = /mnt/disk4u/L2/tools\n")
        self._w("tools/vkbasalt/vkBasalt.conf", f"effects = cas\nx = {root}/tools\n")
        self._w("clients/p1/system/dxvk.conf", "d3d9.samplerAnisotropy = 16\n")
        self._w("clients/p1/system/Option.ini", "[ClippingRange]\r\nTerrain=10.000000\r\n")
        self.servers = {
            "servers": {
                "p1": {"dxvk": True, "vkbasalt": True,
                       "option_overrides": {"ClippingRange": {"Terrain": "10.000000"}}},
                "missing-client": {"dxvk": True},
            }
        }
        self._w("config/servers.json", json.dumps(self.servers))

    def tearDown(self):
        self.tmp.cleanup()

    def _w(self, rel: str, text: str) -> None:
        with open(os.path.join(self.root, rel), "w", encoding="utf-8", newline="") as f:
            f.write(text)

    def test_clean_tree_has_no_findings(self):
        self.assertEqual(self.vg.audit(self.root), [])

    def test_detects_dxvk_drift(self):
        self._w("clients/p1/system/dxvk.conf", "d3d9.samplerAnisotropy = 4\n")
        findings = self.vg.audit(self.root)
        self.assertTrue(any(f["kind"] == "dxvk" and f["server"] == "p1" for f in findings), findings)

    def test_detects_vkbasalt_drift(self):
        self._w("tools/vkbasalt/vkBasalt.conf", "effects = smaa\n")
        findings = self.vg.audit(self.root)
        self.assertTrue(any(f["kind"] == "vkbasalt" for f in findings), findings)

    def test_detects_option_ini_drift(self):
        self._w("clients/p1/system/Option.ini", "[ClippingRange]\r\nTerrain=8.000000\r\n")
        findings = self.vg.audit(self.root)
        hit = [f for f in findings if f["kind"] == "option_ini"]
        self.assertEqual(len(hit), 1, findings)
        self.assertIn("Terrain", hit[0]["detail"])

    def test_siege_profile_uses_declared_dxvk_template(self):
        self.servers["servers"]["p1"]["dxvk_template"] = "dxvk.siege.conf.template"
        self._w("config/servers.json", json.dumps(self.servers))
        self._w("clients/p1/system/dxvk.conf", "d3d9.samplerAnisotropy = 4\n")
        self.assertEqual([f for f in self.vg.audit(self.root) if f["kind"] == "dxvk"], [])

    def test_display_owned_framerate_is_not_drift(self):
        # adapt_display.py legitimately rewrites d3d9.maxFrameRate to the panel Hz (review finding #1)
        self._w("config/dxvk.conf.template", "d3d9.maxFrameRate = 60\nd3d9.samplerAnisotropy = 16\n")
        self._w("clients/p1/system/dxvk.conf", "d3d9.maxFrameRate = 144\nd3d9.samplerAnisotropy = 16\n")
        self.assertEqual(self.vg.audit(self.root), [])
        self._w("clients/p1/system/dxvk.conf", "d3d9.maxFrameRate = 144\nd3d9.samplerAnisotropy = 4\n")
        self.assertTrue(any(f["kind"] == "dxvk" for f in self.vg.audit(self.root)))

    def test_missing_or_unsafe_declared_template_is_reported(self):
        for bad in ("dxvk.seige.conf.template", "../etc/passwd"):
            self.servers["servers"]["p1"]["dxvk_template"] = bad
            self._w("config/servers.json", json.dumps(self.servers))
            findings = self.vg.audit(self.root)
            self.assertTrue(any(f["kind"] == "config" and f["server"] == "p1" for f in findings), (bad, findings))

    def test_missing_or_stale_lut_is_reported(self):
        import gen_color_lut  # noqa: E402
        lut = os.path.join(self.root, "tools", "vkbasalt", "luts", "l2_remaster.cube")
        tmpl = "effects = lut:cas\nlutFile = \"/mnt/disk4u/L2/tools/vkbasalt/luts/l2_remaster.cube\"\n"
        self._w("config/vkBasalt.conf.template", tmpl)
        self._w("tools/vkbasalt/vkBasalt.conf", tmpl.replace("/mnt/disk4u/L2", self.root))
        grade = {"tonemap": {}, "vibrance": {"Vibrance": 0.0}, "curves": {"Contrast": 0.0}, "lut_size": 2}
        self._w("config/color_grade.json", json.dumps(grade))
        self.assertTrue(any(f["kind"] == "vkbasalt" and "LUT" in f["detail"] for f in self.vg.audit(self.root)))
        gen_color_lut.write_cube(lut, grade)
        self.assertEqual(self.vg.audit(self.root), [])
        grade["vibrance"]["Vibrance"] = 0.5
        self._w("config/color_grade.json", json.dumps(grade))
        self.assertTrue(any(f["kind"] == "vkbasalt" and "LUT" in f["detail"] for f in self.vg.audit(self.root)))

    def test_missing_live_vkbasalt_conf_is_reported(self):
        os.unlink(os.path.join(self.root, "tools", "vkbasalt", "vkBasalt.conf"))
        self.assertTrue(any(f["kind"] == "vkbasalt" for f in self.vg.audit(self.root)))

    def test_option_ini_of_another_mode_is_not_drift(self):
        # with --asedio active, Option.ini is the siege file and the daily one waits as Option.diario.ini
        self._w("clients/p1/system/.l2_option_mode", "asedio\n")
        self._w("clients/p1/system/Option.ini", "[ClippingRange]\r\nTerrain=4.000000\r\n")
        self._w("clients/p1/system/Option.diario.ini", "[ClippingRange]\r\nTerrain=10.000000\r\n")
        self.assertEqual(self.vg.audit(self.root), [])
        self._w("clients/p1/system/Option.diario.ini", "[ClippingRange]\r\nTerrain=8.000000\r\n")
        hit = [f for f in self.vg.audit(self.root) if f["kind"] == "option_ini"]
        self.assertEqual(len(hit), 1)
        self.assertIn("Option.diario.ini", hit[0]["detail"])

    def test_qol_overlay_missing_or_reverted_is_reported(self):
        import hashlib
        data = b"catacomb map"
        self.servers["servers"]["p1"]["client_dir"] = "clients/p1"
        self.servers["servers"]["p1"]["qol_overlay"] = {
            "files": {"system\\zonename-e.dat": hashlib.md5(data).hexdigest().upper()}}
        self._w("config/servers.json", json.dumps(self.servers))
        self._w("clients/p1/system/zonename-e.dat", "official")
        hit = [f for f in self.vg.audit(self.root) if f["kind"] == "qol"]
        self.assertEqual(len(hit), 1, hit)
        self.assertIn("zonename-e.dat", hit[0]["detail"])
        with open(os.path.join(self.root, "clients/p1/system/zonename-e.dat"), "wb") as f:
            f.write(data)
        self.assertEqual(self.vg.audit(self.root), [])

    def test_cli_exit_code_and_json(self):
        res = subprocess.run([sys.executable, GUARD, "--root", self.root, "--json"],
                             capture_output=True, text=True)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(json.loads(res.stdout), [])
        self._w("clients/p1/system/dxvk.conf", "x\n")
        res = subprocess.run([sys.executable, GUARD, "--root", self.root],
                             capture_output=True, text=True)
        self.assertEqual(res.returncode, 1)


class TestRepoServersDeclareSiegeTemplate(unittest.TestCase):
    def test_asedio_declares_siege_dxvk_template(self):
        with open(SERVERS_JSON, "r", encoding="utf-8") as f:
            data = json.load(f)
        self.assertEqual(data["modes"]["asedio"].get("dxvk_template"), "dxvk.siege.conf.template")
        apply = _read(os.path.join(SCRIPTS_DIR, "apply_tuning.sh"))
        self.assertIn("dxvk_template", apply, "apply_tuning must read the declarative template")
        ctl = _read(os.path.join(SCRIPTS_DIR, "l2_ctl.sh"))
        self.assertIn('export DXVK_CONFIG_FILE="${_mode_dxvk}"', ctl, "run must use the mode's dxvk.conf")


if __name__ == "__main__":
    unittest.main()
