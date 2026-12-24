#!/usr/bin/env python3
"""The lsfg-vk v2 conf.toml for `l2_ctl.sh run --lsfg`: one "L2" profile active in the game's process.

  lsfg_conf.py <out> <process> <multiplier 2..4> <flow_scale 0.25..1> <performance 0|1> <fp16 0|1> <pacing vsync|none>
"""
import json
import math
import os
import sys
from typing import List

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from render_template import write_atomic  # noqa: E402

_TRUE, _FALSE = ("1", "true", "True"), ("0", "false", "False")


def _flag(name: str, value: str) -> str:
    if value in _TRUE:
        return "true"
    if value in _FALSE:
        return "false"
    raise ValueError(f"{name} debe ser 0/1: {value!r}")


def render(process: str, multiplier: str, flow_scale: str, performance: str, fp16: str, pacing: str) -> str:
    try:
        mult = int(multiplier)
        flow = float(flow_scale)
    except ValueError as exc:
        raise ValueError(f"multiplicador o flow_scale no numérico: {exc}") from exc
    if mult not in (2, 3, 4):
        raise ValueError(f"multiplicador fuera de 2..4: {mult}")
    if not math.isfinite(flow) or not 0.25 <= flow <= 1.0:
        raise ValueError(f"flow_scale fuera de 0.25..1: {flow_scale}")
    if pacing not in ("vsync", "none"):
        raise ValueError(f"pacing debe ser vsync o none: {pacing!r}")
    return (
        "version = 2\n\n"
        "[global]\n"
        f"allow_fp16 = {_flag('fp16', fp16)}\n\n"
        "[[profile]]\n"
        'name = "L2"\n'
        f"active_in = [{json.dumps(process)}]\n"
        f"multiplier = {mult}\n"
        f"flow_scale = {flow:.2f}\n"
        f"performance_mode = {_flag('performance', performance)}\n"
        f"pacing_mode = {json.dumps(pacing)}\n"
    )


def main(argv: List[str]) -> int:
    if len(argv) != 8:
        print(__doc__, file=sys.stderr)
        return 2
    try:
        write_atomic(argv[1], render(*argv[2:8]))
    except (OSError, ValueError) as exc:
        print(f"[lsfg_conf] {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
