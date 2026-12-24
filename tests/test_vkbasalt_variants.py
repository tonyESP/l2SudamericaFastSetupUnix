#!/usr/bin/env python3
"""
Tests for in-game A/B effect variants on the arrow keys (tools/patches/vkbasalt-ab-variants.patch).

Why: comparing two vkBasalt chains by relaunching the client loses the exact frame, light and camera,
so small differences (dls vs l2ws sharpening) are judged from memory. The patch builds every chain
declared in the config (effects, effects2, effects3...) on the same swapchain and switches between them
on a key press, so A/B happens on the very same frame.

Invariants locked here:
  * The patch applies cleanly on top of upstream vkBasalt + vkbasalt-lsfg-compat.patch (order matters).
  * Without effects2..N the layer behaves as before: no extra images, no variant keys polled
    (production config untouched; arrow keys stay free for the chat cursor).
  * Selecting a variant also re-enables effects; toggleKey (Right) still switches all effects off/on.
  * Alternative chains own their images/memory/command buffers and LogicalSwapchain::destroy frees them.
  * The A/B config is the production config plus effects2/effects3 and variant keys, nothing else:
    variant 1 (Up) == production chain, 2 (Down) == production WITHOUT l2gi, 3 (Left) == depth probe l2dp.
  * setup_vkbasalt.sh applies both patches and rebuilds the 32-bit layer the daily profile loads.
"""

import os
import sys
import re
import shutil
import subprocess
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from launcher_source import launcher_source, open_launcher  # noqa: E402,F401

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
VKB_SRC = os.path.join(PROJECT_ROOT, "tools", "vkbasalt", "src")
COMPAT_PATCH = os.path.join(PROJECT_ROOT, "tools", "patches", "vkbasalt-lsfg-compat.patch")
VARIANTS_PATCH = os.path.join(PROJECT_ROOT, "tools", "patches", "vkbasalt-ab-variants.patch")
PROD_TMPL = os.path.join(PROJECT_ROOT, "config", "vkBasalt.conf.template")
AB_TMPL = os.path.join(PROJECT_ROOT, "config", "vkBasalt.ab.conf.template")
APPLY_TUNING = os.path.join(PROJECT_ROOT, "scripts", "apply_tuning.sh")
SETUP_VKB = os.path.join(PROJECT_ROOT, "scripts", "setup_vkbasalt.sh")
L2_CTL = os.path.join(PROJECT_ROOT, "scripts", "l2_ctl.sh")

PATCHED_FILES = ("src/basalt.cpp", "src/logical_swapchain.hpp", "src/logical_swapchain.cpp")
AB_ONLY_KEYS = ("effects2", "effects3", "variantKey1", "variantKey2", "variantKey3", "l2ws", "l2atmos", "l2dp", "l2lut_prev",
                "mxaoab", "MXAOAB_SAMPLE_QUALITY", "toggleKey")
AB_ONLY_PREFIXES = ("L2WS_", "L2A_")


def _read(path: str) -> str:
    with open(path, encoding="utf-8") as f:
        return f.read()


def _kv(text: str) -> dict:
    out = {}
    for raw in text.splitlines():
        line = raw.split("#", 1)[0].strip()
        if line and "=" in line:
            k, v = line.split("=", 1)
            out[k.strip()] = v.strip().strip('"')
    return out


def _upstream_tree(dst: str) -> None:
    """Upstream vkBasalt sources (git HEAD of tools/vkbasalt/src) for the files the patches touch."""
    for rel in PATCHED_FILES:
        blob = subprocess.run(["git", "-C", VKB_SRC, "show", f"HEAD:{rel}"],
                              check=True, capture_output=True).stdout
        os.makedirs(os.path.join(dst, os.path.dirname(rel)), exist_ok=True)
        with open(os.path.join(dst, rel), "wb") as f:
            f.write(blob)


@unittest.skipUnless(os.path.isdir(os.path.join(VKB_SRC, ".git")) and shutil.which("patch"),
                     "vkBasalt source checkout (./scripts/setup_vkbasalt.sh) or patch(1) missing")

class TestPatchApplies(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="vkb-variants-")
        _upstream_tree(cls.tmp)
        for p in (COMPAT_PATCH, VARIANTS_PATCH):
            with open(p, "rb") as f:
                r = subprocess.run(["patch", "-d", cls.tmp, "-p1", "--forward", "-s"],
                                   input=f.read(), capture_output=True)
            if r.returncode != 0:
                raise AssertionError(f"{os.path.basename(p)} no aplica: {r.stdout!r} {r.stderr!r}")
        cls.basalt = _read(os.path.join(cls.tmp, "src", "basalt.cpp"))
        cls.sc_hpp = _read(os.path.join(cls.tmp, "src", "logical_swapchain.hpp"))
        cls.sc_cpp = _read(os.path.join(cls.tmp, "src", "logical_swapchain.cpp"))

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_no_rejects(self):
        for root, _dirs, files in os.walk(self.tmp):
            self.assertFalse([f for f in files if f.endswith((".rej", ".orig"))], root)

    def test_variants_read_from_config(self):
        self.assertIn('"effects" + std::to_string(', self.basalt)
        self.assertIn('"variantKey" + std::to_string(', self.basalt)
        for key in ('"Up"', '"Down"', '"Left"'):
            self.assertIn(key, self.basalt)

    def test_single_chain_builder_shared_by_all_variants(self):
        self.assertIn("createEffectChain(", self.basalt)
        # main chain and alternatives both go through it: no duplicated per-effect if/else ladder
        self.assertEqual(self.basalt.count('effectStrings[i] == std::string("smaa")'), 1)

    def test_keys_polled_only_when_variants_exist(self):
        self.assertIn("variantKeys.size() > 1", self.basalt)

    def test_selecting_variant_enables_effects(self):
        self.assertRegex(self.basalt, r"activeVariant\s*=\s*v;\s*\n\s*presentEffect\s*=\s*true;")

    def test_toggle_key_still_present(self):
        # toggleKey and variantKeyN accept a ':' list (arrow for the player + a spare key for ab_capture.py)
        self.assertIn('getOption<std::vector<std::string>>("toggleKey", {"Home"})', self.basalt)
        self.assertIn("anyKeyPressed(", self.basalt)

    def test_effect_state_is_logged(self):
        # ab_capture.py checks the layer log to confirm each mode really switched
        self.assertIn('Logger::info(presentEffect ? "effects on" : "effects off")', self.basalt)

    def test_alt_chains_owned_and_freed(self):
        self.assertIn("struct EffectVariant", self.sc_hpp)
        self.assertIn("std::vector<EffectVariant>", self.sc_hpp)
        for call in ("FreeCommandBuffers", "FreeMemory", "DestroyImage"):
            self.assertIn(call, self.sc_cpp.split("for (auto& variant : variants)", 1)[-1])


class TestAbConfig(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.prod = _kv(_read(PROD_TMPL))
        cls.ab = _kv(_read(AB_TMPL))

    def test_variant_chains(self):
        prod_chain = self.prod["effects"].split(":")
        self.assertIn("dls", prod_chain)
        self.assertEqual(self.ab["effects"].split(":"), prod_chain)
        self.assertIn("l2bloom", prod_chain)
        self.assertIn("l2gi", prod_chain)
        # 2026-12-23: Down = production with MXAO at 24 samples instead of 8 (only the sample-quality uniform differs,
        # own name in the l2_mxao_ab.fx wrapper). Measured: <1 % less grain, +0.27 ms -> production stays at 8.
        self.assertEqual(self.ab["effects2"].split(":"), ["mxaoab" if e == "mxao" else e for e in prod_chain])
        self.assertEqual(self.ab["mxaoab"], "/mnt/disk4u/L2/tools/vkbasalt/l2fx/l2_mxao_ab.fx")
        self.assertEqual(int(self.prod["MXAO_GLOBAL_SAMPLE_QUALITY_PRESET"]), 1)
        self.assertEqual(int(self.ab["MXAOAB_SAMPLE_QUALITY"]), 3)
        self.assertEqual(self.ab["effects3"].split(":"), ["l2dp"])

    def test_variant_keys_are_arrows_and_toggle_unchanged(self):
        # first key = what the player presses; second = spare key L2 ignores, used by scripts/ab_capture.py
        self.assertEqual((self.ab["variantKey1"], self.ab["variantKey2"], self.ab["variantKey3"]),
                         ("Up:XF86Launch5", "Down:XF86Launch6", "Left:XF86Launch7"))
        self.assertEqual(self.prod["toggleKey"], "Right")
        self.assertEqual(self.ab["toggleKey"], "Right:XF86Launch8")

    def test_no_drift_from_production(self):
        common = {k: v for k, v in self.ab.items() if k not in AB_ONLY_KEYS and not k.startswith(AB_ONLY_PREFIXES)}
        self.assertEqual(common, {k: v for k, v in self.prod.items() if k != "toggleKey"})

    def test_production_has_no_variants(self):
        self.assertFalse([k for k in self.prod if k.startswith(("effects2", "effects3", "variantKey"))])


class TestWiring(unittest.TestCase):
    def test_apply_tuning_deploys_ab_config(self):
        src = _read(APPLY_TUNING)
        m = re.search(r"^\s*for ab_name in ([^;\n]+)", src, re.M)
        self.assertIsNotNone(m, "apply_tuning.sh no despliega las configs A/B")
        self.assertIn("ab", m.group(1).split())
        self.assertIn('vkbasalt/vkBasalt.${ab_name}.conf"', src)

    def test_setup_applies_both_patches_in_order(self):
        src = _read(SETUP_VKB)
        i_compat = src.find("vkbasalt-lsfg-compat.patch")
        i_var = src.find("vkbasalt-ab-variants.patch")
        self.assertGreater(i_compat, -1)
        self.assertGreater(i_var, i_compat)

    def test_setup_restores_pristine_sources_when_the_patch_set_changes(self):
        # a tree patched with an older version of a patch neither reverse- nor forward-applies the new one: the
        # forward `patch` failed and aborted the setup (review 2026-12-23)
        src = _read(SETUP_VKB)
        i_stamp = src.find('PATCH_STAMP="$(cat "${VKBASALT_PATCHES[@]}"')
        i_reset = src.find('git -C "${VKBASALT_SRC}" reset -q --hard')
        i_apply = src.find('patch -d "${VKBASALT_SRC}" -p1 --forward')
        i_mark = src.find('printf \'%s\\n\' "${PATCH_STAMP}" > "${SRC_STAMP_FILE}"')
        self.assertTrue(-1 < i_stamp < i_reset < i_apply < i_mark, (i_stamp, i_reset, i_apply, i_mark))
        self.assertIn('!= "${PATCH_STAMP}" ]]; then', src[i_stamp:i_reset])

    def test_setup_builds_32bit_layer(self):
        src = _read(SETUP_VKB)
        self.assertIn("-m32", src)
        self.assertIn("VKBASALT_BUILD32", src)

    def test_run_ab_flag_selects_ab_config(self):
        src = launcher_source()
        self.assertRegex(src, r"\n\s*--ab\)\n\s*cli_ab=1")
        # --ab wins over L2_VKBASALT_CONF and points at the deployed A/B config
        self.assertRegex(src, r'if \[\[ "\$\{cli_ab\}" == "1" \]\]; then\n\s*vkb_conf="\$\{L2_TOOLS_DIR\}/vkbasalt/vkBasalt\.ab\.conf"')
        self.assertIn("[--ab]", src)

    def test_launcher_reports_variant_keys(self):
        src = launcher_source()
        self.assertIn("variantKey", src)


if __name__ == "__main__":
    unittest.main()
