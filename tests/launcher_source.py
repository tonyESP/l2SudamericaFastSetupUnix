"""The launcher's source as one text: scripts/l2_ctl.sh followed by the scripts/lib/*.sh it sources, in order.

For the older tests that look for text in the launcher: since cmd_run was split into scripts/lib/run_*.sh, the
code they check can live in either file. New tests should run the launcher (tests/launcher_tree.py) instead.
"""
import io
import os
import re

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
L2_CTL = os.path.join(ROOT, "scripts", "l2_ctl.sh")


def launcher_source() -> str:
    with open(L2_CTL, encoding="utf-8") as f:
        text = f.read()
    parts = [text]
    for rel in re.findall(r'^source "\$\{SCRIPT_DIR\}/(lib/[\w.]+\.sh)"', text, re.M):
        with open(os.path.join(ROOT, "scripts", rel), encoding="utf-8") as f:
            parts.append(f.read())
    return "\n".join(parts)


def open_launcher(*_args, **_kwargs) -> io.StringIO:
    """Drop-in for open(L2_CTL, ...) in `with ... as f: f.read()`."""
    return io.StringIO(launcher_source())
