"""Shared gate for the tests that compile shaders with the offline ReShade FX harness (scripts/build_fxc.sh).

Without the harness those tests skip; with L2_REQUIRE_FXC=1 (set by scripts/dev/ci_verify.sh, which builds it)
they fail instead, so CI notices when the shader tests stop running.
"""
import functools
import inspect
import os
import unittest

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FXC = os.path.join(PROJECT_ROOT, "tools", "vkbasalt", "fxc", "fxc")
RESHADE_INCLUDE = os.path.join(PROJECT_ROOT, "tools", "vkbasalt", "reshade-shaders", "Shaders")


def missing_reason():
    """None when fxc and the ReShade include dir are usable, else why not."""
    if not os.access(FXC, os.X_OK):
        return f"fxc not built: {FXC} (./scripts/build_fxc.sh)"
    if not os.path.isdir(RESHADE_INCLUDE):
        return f"no ReShade include dir {RESHADE_INCLUDE} (./scripts/setup_vkbasalt.sh)"
    return None


def require_fxc(test: unittest.TestCase) -> None:
    """Skip the running test if fxc is missing, or fail it when L2_REQUIRE_FXC=1."""
    reason = missing_reason()
    if reason is None:
        return
    if os.environ.get("L2_REQUIRE_FXC") == "1":
        test.fail(f"{reason}; L2_REQUIRE_FXC=1 demands it (scripts/dev/ci_fxc.sh builds it)")
    test.skipTest(reason)


def needs_fxc(obj):
    """Decorator for a TestCase class or a test method: checked when the test runs, not at import."""
    if inspect.isclass(obj):
        orig = obj.setUp

        @functools.wraps(orig)
        def setUp(self):
            require_fxc(self)
            orig(self)

        obj.setUp = setUp
        return obj

    @functools.wraps(obj)
    def wrapper(self, *args, **kwargs):
        require_fxc(self)
        return obj(self, *args, **kwargs)

    return wrapper
