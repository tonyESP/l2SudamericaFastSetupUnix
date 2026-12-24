#!/usr/bin/env python3
"""Decode depth-probe captures (config/l2fx/l2_depth_probe.fx, effect "l2dp").

The probe writes t = -log10(1 - d) as 16 bits in R/G and a class in B (see the shader header). This tool reads
captures of the probe mode (scripts/ab_capture.py, label "l2dp") and reports the farthest world depth, i.e. the
terrain cut-off (pop-in edge) as raw (1 - d): the AP_EDGE_1MD parameter of l2_atmos.fx (docs/SHADER_ROADMAP.md §4).
It also reports the "near-sky" band (0.9999 <= d < 1), which l2_world_sharpen.fx misclassifies as sky.

Usage: depth_probe.py <capture.png|capture_dir> [...] [--preview]   (--preview writes <name>.preview.png)
"""

import argparse
import glob
import json
import math
import os
import sys
from typing import Dict, Iterable, List, Optional, Tuple, cast

from PIL import Image

DECADES = 8.0
HUD_DEPTH = 1e-6
NEARSKY_DEPTH = 0.9999
CLASS_BY_BLUE = {0: "hud", 85: "world", 170: "nearsky", 255: "sky"}
EDGE_QUANTILE = 0.001          # farthest 0.1 % of world pixels: robust to a stray texel

HUD_RGB = (0, 0, 0)
SKY_RGB = (80, 140, 255)
NEARSKY_RGB = (255, 0, 255)

RGB = Tuple[int, int, int]


def encode(d: float) -> RGB:
    """Python mirror of PS_DepthProbe (used by the tests to lock the format)."""
    if d <= HUD_DEPTH:
        return (0, 0, 0)
    if d >= 1.0:
        return (0, 0, 255)
    t = -math.log10(max(1.0 - d, 1e-8))
    v = int(math.floor(min(max(t / DECADES, 0.0), 1.0) * 65535.0 + 0.5))
    return (v >> 8, v & 255, 170 if d >= NEARSKY_DEPTH else 85)


def decode(r: int, g: int, b: int) -> Tuple[str, Optional[float]]:
    """Return (class, 1 - d); 1 - d is None for HUD/sky (no depth information)."""
    cls = CLASS_BY_BLUE.get(b, "invalid")
    if cls in ("world", "nearsky"):
        t = ((r << 8) | g) / 65535.0 * DECADES
        return cls, 10.0 ** (-t)
    return cls, None


def analyze(img: Image.Image) -> Dict[str, object]:
    px = list(img.convert("RGB").getdata())
    counts = {c: 0 for c in CLASS_BY_BLUE.values()}
    invalid = 0
    world: List[float] = []
    nearsky: List[float] = []
    for r, g, b in px:
        cls, omd = decode(r, g, b)
        if cls == "invalid":
            invalid += 1
            continue
        counts[cls] += 1
        if cls == "world":
            world.append(omd)  # type: ignore[arg-type]
        elif cls == "nearsky":
            nearsky.append(omd)  # type: ignore[arg-type]
    n = len(px)
    if invalid > 0.01 * n:
        raise ValueError(f"no es un frame de la sonda: {invalid}/{n} píxeles con clase desconocida")
    world.sort()
    edge = world[min(int(len(world) * EDGE_QUANTILE), len(world) - 1)] if world else None
    return {
        "pixels": n,
        "invalid": invalid,
        "fractions": {c: counts[c] / n for c in counts},
        "edge_1md": edge,
        "world_median_1md": world[len(world) // 2] if world else None,
        "nearsky_min_1md": min(nearsky) if nearsky else None,
    }


def preview(img: Image.Image) -> Image.Image:
    """False colour for eyes: world grey by log-depth (white = far), HUD black, sky blue, near-sky magenta."""
    out = []
    for r, g, b in cast(Iterable[Tuple[int, int, int]], img.convert("RGB").getdata()):
        cls, omd = decode(r, g, b)
        if cls == "hud":
            out.append(HUD_RGB)
        elif cls == "sky":
            out.append(SKY_RGB)
        elif cls == "nearsky":
            out.append(NEARSKY_RGB)
        elif cls == "world":
            y = int(round(255 * min(-math.log10(omd) / DECADES, 1.0)))  # type: ignore[arg-type]
            out.append((y, y, y))
        else:
            out.append((255, 0, 0))
    res = Image.new("RGB", img.size)
    res.putdata(out)
    return res


def _inputs(paths: List[str]) -> List[str]:
    files: List[str] = []
    for p in paths:
        if os.path.isdir(p):
            files += sorted(glob.glob(os.path.join(p, "*l2dp*.png")))
        else:
            files.append(p)
    return files


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("paths", nargs="+")
    ap.add_argument("--preview", action="store_true")
    args = ap.parse_args(argv)
    files = _inputs(args.paths)
    if not files:
        print("ERROR: no hay capturas de la sonda (*l2dp*.png)", file=sys.stderr)
        return 2
    rc = 0
    for f in files:
        img = Image.open(f)
        try:
            res = analyze(img)
        except ValueError as e:
            print(json.dumps({"file": f, "error": str(e)}))
            rc = 1
            continue
        print(json.dumps({"file": f, **res}))
        if args.preview:
            preview(img).save(os.path.splitext(f)[0] + ".preview.png")
    return rc


if __name__ == "__main__":
    sys.exit(main())
