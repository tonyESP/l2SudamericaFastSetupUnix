"""L2_REQUIRE_FXC turns "offline shader compiler missing" skips into failures (CI builds fxc; a silent skip there
would hide that the shader tests no longer run)."""
import os
import stat
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import fxc_support  # noqa: E402


def _run(case_cls):
    result = unittest.TestResult()
    unittest.defaultTestLoader.loadTestsFromTestCase(case_cls).run(result)
    return result


class TestRequireFxc(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.fxc = os.path.join(self.tmp.name, "fxc")
        self.inc = os.path.join(self.tmp.name, "Shaders")

    def _build(self):
        with open(self.fxc, "w") as f:
            f.write("#!/bin/sh\n")
        os.chmod(self.fxc, os.stat(self.fxc).st_mode | stat.S_IXUSR)
        os.mkdir(self.inc)

    def _case(self):
        calls = []

        @fxc_support.needs_fxc
        class Case(unittest.TestCase):
            def test_a(self):
                calls.append("a")

        return Case, calls

    def _patched(self, env):
        return mock.patch.multiple(fxc_support, FXC=self.fxc, RESHADE_INCLUDE=self.inc), \
            mock.patch.dict(os.environ, env, clear=False)

    def _run_with(self, env):
        p1, p2 = self._patched(env)
        with p1, p2:
            if "L2_REQUIRE_FXC" not in env:
                os.environ.pop("L2_REQUIRE_FXC", None)
            case, calls = self._case()
            return _run(case), calls

    def test_missing_skips_by_default(self):
        res, calls = self._run_with({})
        self.assertEqual((len(res.skipped), len(res.failures), calls), (1, 0, []))
        self.assertIn("build_fxc.sh", res.skipped[0][1])

    def test_missing_fails_when_required(self):
        res, calls = self._run_with({"L2_REQUIRE_FXC": "1"})
        self.assertEqual((len(res.skipped), len(res.failures), calls), (0, 1, []))
        self.assertIn("L2_REQUIRE_FXC", res.failures[0][1])

    def test_missing_include_dir_counts_as_missing(self):
        self._build()
        os.rmdir(self.inc)
        res, _ = self._run_with({"L2_REQUIRE_FXC": "1"})
        self.assertEqual(len(res.failures), 1)

    def test_non_executable_fxc_counts_as_missing(self):
        self._build()
        os.chmod(self.fxc, 0o644)
        res, _ = self._run_with({})
        self.assertEqual(len(res.skipped), 1)

    def test_present_runs(self):
        self._build()
        for env in ({}, {"L2_REQUIRE_FXC": "1"}):
            res, calls = self._run_with(env)
            self.assertEqual((len(res.skipped), len(res.failures), len(res.errors), calls), (0, 0, 0, ["a"]))

    def test_method_decorator_and_inline_call(self):
        p1, p2 = self._patched({"L2_REQUIRE_FXC": "1"})
        with p1, p2:
            class Case(unittest.TestCase):
                @fxc_support.needs_fxc
                def test_m(self):
                    pass

                def test_inline(self):
                    fxc_support.require_fxc(self)

            res = _run(Case)
        self.assertEqual(len(res.failures), 2)


class TestShaderTestsUseTheSwitch(unittest.TestCase):
    """Every test that runs fxc goes through fxc_support, so L2_REQUIRE_FXC covers it."""

    def test_no_ad_hoc_fxc_skips(self):
        here = os.path.dirname(os.path.abspath(__file__))
        for name in sorted(os.listdir(here)):
            if not name.startswith("test_") or not name.endswith(".py") or name == "test_fxc_support.py":
                continue
            with open(os.path.join(here, name), encoding="utf-8") as f:
                src = f.read()
            if '"fxc", "fxc"' not in src and "FXC" not in src:
                continue
            self.assertNotRegex(src, r"skip(Unless|If)\([^)]*FXC", name)
            self.assertNotRegex(src, r'os\.path\.join\(PROJECT_ROOT, "tools", "vkbasalt", "fxc", "fxc"\)', name)


class TestCiRequiresFxc(unittest.TestCase):
    def test_ci_verify_builds_fxc_and_requires_it(self):
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        with open(os.path.join(root, "scripts", "dev", "ci_verify.sh"), encoding="utf-8") as f:
            src = f.read()
        build = src.index("scripts/dev/ci_fxc.sh")
        tests = src.index("scripts/dev/coverage.sh")  # runs the unit suite
        self.assertLess(build, tests)
        self.assertRegex(src, r"(?m)^export L2_REQUIRE_FXC=1$")


if __name__ == "__main__":
    unittest.main()
