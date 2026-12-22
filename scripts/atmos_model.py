#!/usr/bin/env python3
"""Reference model of config/l2fx/l2_atmos.fx (aerial perspective) + offline preview on real A/B captures.

The shader mirrors this model (tests/test_atmos.py locks defaults and invariants), so parameters can be tuned on
captures before relaunching the client: the depth comes byte-exact from the l2dp probe capture (variant 3) of the
same frame, the colour from the production (or OFF) capture.

  z / z_edge  = rel = L2A_EDGE_1MD / (1 - d)                 (standard D3D9 Z, near << far)
  s           = saturate((rel - L2A_START) / (1 - L2A_START))
  haze_c      = min(1 - exp(-L2A_DENSITY * SIGMA_c * s^2), L2A_MAX)      (blue goes first: far turns cool)
  edge        = smoothstep(L2A_FADE_START, 1, rel)                        (hides the terrain cut-off)
  f_c         = lerp(haze_c, L2A_EDGE_MAX, edge)
  lin         = lerp(lin, luma(lin), L2A_DESAT * saturate(s / 0.75));  out = lin * (1 - f) + fog * f
HUD (d <= 1e-6) and sky (d >= 1) untouched. Fog colour = sky average weighted toward the horizon (lower rows).

Tuning 2026-12-22 (offline previews, 3 scenes): density 1.6 / max 0.65 washed the Giran outskirts (native
fog already there) in lavender; 0.8 / 0.40 / start 0.40 + fog desaturation 0.4 keeps mid-distance detail.

Usage: atmos_model.py <capture_dir> [--base prod|off] [--set L2A_X=v ...] [--out file.png]
"""

import argparse
import math
import os
import sys
from typing import Dict, List, Optional, Sequence, Tuple

from PIL import Image

DEFAULTS: Dict[str, float] = {
    "L2A_EDGE_1MD": 4.5e-4,     # raw 1 - d at the terrain cut-off (measured 2026-12-22, l2dp probe: 4.5-4.8e-4)
    "L2A_START": 0.40,          # haze starts at this fraction of the edge distance
    "L2A_DENSITY": 0.8,
    "L2A_MAX": 0.40,            # haze cap before the edge band
    "L2A_FADE_START": 0.90,     # edge band start (fraction of the edge distance)
    "L2A_EDGE_MAX": 0.85,       # fog amount at the cut-off (< 1 keeps a faint ridge silhouette)
    "L2A_DESAT": 0.35,
    "L2A_TAU": 0.6,             # fog colour EMA time constant (s)
    "L2A_FOG_DESAT": 0.4,       # haze is whiter than the sky it is measured from
    "L2A_DEFAULT_R": 0.62,      # fallback fog colour (sRGB) when no sky is visible
    "L2A_DEFAULT_G": 0.68,
    "L2A_DEFAULT_B": 0.75,
}
SIGMA: Tuple[float, float, float] = (0.75, 1.0, 1.35)
HUD_DEPTH = 1e-6
MIN_SKY = 0.02                  # sky fraction for full trust in the measured colour
GAMMA = 2.2
LUMA = (0.2126, 0.7152, 0.0722)

RGBf = Tuple[float, float, float]


def _p(params: Optional[Dict[str, float]]) -> Dict[str, float]:
    return {**DEFAULTS, **(params or {})}


def _smoothstep(e0: float, e1: float, x: float) -> float:
    t = min(max((x - e0) / (e1 - e0), 0.0), 1.0)
    return t * t * (3.0 - 2.0 * t)


def _s(d: float, p: Dict[str, float]) -> Tuple[float, float]:
    rel = p["L2A_EDGE_1MD"] / max(1.0 - d, 1e-7)
    return rel, min(max((rel - p["L2A_START"]) / (1.0 - p["L2A_START"]), 0.0), 1.0)


def fog_factors(d: float, params: Optional[Dict[str, float]] = None) -> RGBf:
    p = _p(params)
    if d <= HUD_DEPTH or d >= 1.0:
        return (0.0, 0.0, 0.0)
    rel, s = _s(d, p)
    e = _smoothstep(p["L2A_FADE_START"], 1.0, rel)
    out = []
    for sig in SIGMA:
        h = min(1.0 - math.exp(-p["L2A_DENSITY"] * sig * s * s), p["L2A_MAX"])
        out.append(h + (p["L2A_EDGE_MAX"] - h) * e)
    return (out[0], out[1], out[2])


def to_lin(c: Sequence[int]) -> RGBf:
    return ((c[0] / 255.0) ** GAMMA, (c[1] / 255.0) ** GAMMA, (c[2] / 255.0) ** GAMMA)


def default_fog(params: Optional[Dict[str, float]] = None) -> RGBf:
    p = _p(params)
    return (p["L2A_DEFAULT_R"] ** GAMMA, p["L2A_DEFAULT_G"] ** GAMMA, p["L2A_DEFAULT_B"] ** GAMMA)


def horizon_weight(y_norm: float) -> float:
    return 0.02 + y_norm ** 4


def fog_colour(lin: List[List[RGBf]], sky: List[List[bool]], params: Optional[Dict[str, float]] = None) -> RGBf:
    """Horizon-weighted mean of the linear sky colour, blended to the default when little sky is visible."""
    h = len(lin)
    acc = [0.0, 0.0, 0.0]
    wsum = 0.0
    n_sky = 0
    n = 0
    for y, row in enumerate(lin):
        w = horizon_weight((y + 0.5) / h)
        for x, c in enumerate(row):
            n += 1
            if sky[y][x]:
                n_sky += 1
                wsum += w
                for i in range(3):
                    acc[i] += c[i] * w
    dflt = default_fog(params)
    if n_sky == 0:
        return dflt
    k = min((n_sky / n) / MIN_SKY, 1.0)
    sky_c = [acc[i] / wsum for i in range(3)]
    lum = sum(LUMA[i] * sky_c[i] for i in range(3))
    fd = _p(params)["L2A_FOG_DESAT"]
    sky_c = [c + (lum - c) * fd for c in sky_c]
    return tuple(dflt[i] + (sky_c[i] - dflt[i]) * k for i in range(3))  # type: ignore[return-value]


def ema_alpha(frametime_ms: float, params: Optional[Dict[str, float]] = None) -> float:
    return min(1.0 - math.exp(-(frametime_ms / 1000.0) / _p(params)["L2A_TAU"]), 1.0)


def apply(img: Image.Image, depth: List[List[float]], fog: RGBf,
          params: Optional[Dict[str, float]] = None) -> Image.Image:
    p = _p(params)
    src = img.convert("RGB")
    w, h = src.size
    px = list(src.getdata())
    out = []
    inv = 1.0 / GAMMA
    for y in range(h):
        drow = depth[y]
        for x in range(w):
            c = px[y * w + x]
            d = drow[x]
            f = fog_factors(d, p)
            if f == (0.0, 0.0, 0.0):
                out.append(c)
                continue
            _, s = _s(d, p)
            lin = to_lin(c)
            ds = p["L2A_DESAT"] * min(s / 0.75, 1.0)
            lum = LUMA[0] * lin[0] + LUMA[1] * lin[1] + LUMA[2] * lin[2]
            res = []
            for i in range(3):
                v = lin[i] + (lum - lin[i]) * ds
                v = v * (1.0 - f[i]) + fog[i] * f[i]
                res.append(int(round(255.0 * min(max(v, 0.0), 1.0) ** inv)))
            out.append((res[0], res[1], res[2]))
    res_img = Image.new("RGB", (w, h))
    res_img.putdata(out)
    return res_img


def _probe_depth(probe: Image.Image) -> List[List[float]]:
    import depth_probe as dp  # same directory
    w, h = probe.size
    px = list(probe.convert("RGB").getdata())
    rows = []
    for y in range(h):
        row = []
        for x in range(w):
            cls, omd = dp.decode(*px[y * w + x])
            row.append(0.0 if cls in ("hud", "invalid") else 1.0 if cls == "sky" else 1.0 - omd)  # type: ignore
        rows.append(row)
    return rows


def preview(capture_dir: str, base: str = "prod", params: Optional[Dict[str, float]] = None,
            out: Optional[str] = None) -> Tuple[str, RGBf]:
    names = {"prod": "1_prod_0.png", "off": "0_off_0.png"}
    img = Image.open(os.path.join(capture_dir, names[base])).convert("RGB")
    depth = _probe_depth(Image.open(os.path.join(capture_dir, "3_l2dp_0.png")))
    w, h = img.size
    px = list(img.getdata())
    lin = [[to_lin(px[y * w + x]) for x in range(w)] for y in range(h)]
    sky = [[depth[y][x] >= 1.0 for x in range(w)] for y in range(h)]
    fog = fog_colour(lin, sky, params)
    res = apply(img, depth, fog, params)
    out = out or os.path.join(capture_dir, f"atmos_preview_{base}.png")
    res.save(out)
    return out, fog


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("capture_dir")
    ap.add_argument("--base", choices=("prod", "off"), default="prod")
    ap.add_argument("--set", action="append", default=[], metavar="L2A_X=v")
    ap.add_argument("--out")
    args = ap.parse_args(argv)
    params: Dict[str, float] = {}
    for kv in args.set:
        k, v = kv.split("=", 1)
        if k not in DEFAULTS:
            print(f"ERROR: parámetro desconocido {k}", file=sys.stderr)
            return 2
        params[k] = float(v)
    out, fog = preview(args.capture_dir, args.base, params, args.out)
    srgb = tuple(round(c ** (1 / GAMMA), 3) for c in fog)
    print(f"{out}  fog(sRGB)={srgb}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
