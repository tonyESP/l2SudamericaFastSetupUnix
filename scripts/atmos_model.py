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
HUD (d <= 1e-6) and sky (d >= 1) untouched. Fog colour is LOCAL: gaussian mean of the sky around each 32x18 cell
(a far object fades into its own background); global horizon-weighted sky colour where no sky is near.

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
GRID_W, GRID_H = 32, 18         # local fog colour grid (one cell ~60x60 px at 1080p)
LOCAL_RADIUS = 3                # neighbourhood in cells (7x7), gaussian sigma below
LOCAL_SIGMA = 2.0
LOCAL_MIN = 0.3                 # weighted sky coverage of the neighbourhood for full trust in the local colour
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
    sky_c = _desat([acc[i] / wsum for i in range(3)], _p(params)["L2A_FOG_DESAT"])
    return tuple(dflt[i] + (sky_c[i] - dflt[i]) * k for i in range(3))  # type: ignore[return-value]


def _desat(c: Sequence[float], amount: float) -> RGBf:
    lum = sum(LUMA[i] * c[i] for i in range(3))
    return (c[0] + (lum - c[0]) * amount, c[1] + (lum - c[1]) * amount, c[2] + (lum - c[2]) * amount)


def local_fog_grid(lin: List[List[RGBf]], sky: List[List[bool]],
                   params: Optional[Dict[str, float]] = None) -> List[List[RGBf]]:
    """Per-cell fog colour: gaussian mean of the sky in a 7x7-cell neighbourhood, global colour where no sky is near.

    Mirrors PS_SkyGrid + PS_LocalFog: a distant object fades into the sky around it (yellow sunset above,
    lavender haze at the horizon), not into one screen-wide average."""
    p = _p(params)
    h, w = len(lin), len(lin[0])
    glob = fog_colour(lin, sky, p)
    cells = []
    for cy in range(GRID_H):
        row = []
        y0, y1 = cy * h // GRID_H, max((cy + 1) * h // GRID_H, cy * h // GRID_H + 1)
        for cx in range(GRID_W):
            x0, x1 = cx * w // GRID_W, max((cx + 1) * w // GRID_W, cx * w // GRID_W + 1)
            acc = [0.0, 0.0, 0.0]
            n = tot = 0
            for y in range(y0, min(y1, h)):
                for x in range(x0, min(x1, w)):
                    tot += 1
                    if sky[y][x]:
                        n += 1
                        for i in range(3):
                            acc[i] += lin[y][x][i]
            row.append(((acc[0] / max(n, 1), acc[1] / max(n, 1), acc[2] / max(n, 1)), n / max(tot, 1)))
        cells.append(row)
    out = []
    for cy in range(GRID_H):
        orow = []
        for cx in range(GRID_W):
            acc = [0.0, 0.0, 0.0]
            ws = gs = 0.0
            for dy in range(-LOCAL_RADIUS, LOCAL_RADIUS + 1):
                for dx in range(-LOCAL_RADIUS, LOCAL_RADIUS + 1):
                    nx, ny = cx + dx, cy + dy
                    if not (0 <= nx < GRID_W and 0 <= ny < GRID_H):
                        continue
                    g = math.exp(-(dx * dx + dy * dy) / (2.0 * LOCAL_SIGMA * LOCAL_SIGMA))
                    (c, a) = cells[ny][nx]
                    for i in range(3):
                        acc[i] += c[i] * a * g
                    ws += a * g
                    gs += g
            local = _desat([acc[i] / ws for i in range(3)], p["L2A_FOG_DESAT"]) if ws > 0 else glob
            trust = min((ws / gs) / LOCAL_MIN, 1.0)
            orow.append(tuple(glob[i] + (local[i] - glob[i]) * trust for i in range(3)))  # type: ignore[misc]
        out.append(orow)
    return out  # type: ignore[return-value]


def sample_grid(grid: List[List[RGBf]], u: float, v: float) -> RGBf:
    """Bilinear sample with clamp-to-edge, like a LINEAR sampler on the 32x18 texture."""
    fx = min(max(u * GRID_W - 0.5, 0.0), GRID_W - 1.0)
    fy = min(max(v * GRID_H - 0.5, 0.0), GRID_H - 1.0)
    x0, y0 = int(fx), int(fy)
    x1, y1 = min(x0 + 1, GRID_W - 1), min(y0 + 1, GRID_H - 1)
    tx, ty = fx - x0, fy - y0
    out = []
    for i in range(3):
        top = grid[y0][x0][i] * (1 - tx) + grid[y0][x1][i] * tx
        bot = grid[y1][x0][i] * (1 - tx) + grid[y1][x1][i] * tx
        out.append(top * (1 - ty) + bot * ty)
    return (out[0], out[1], out[2])


def ema_alpha(frametime_ms: float, params: Optional[Dict[str, float]] = None) -> float:
    return min(1.0 - math.exp(-(frametime_ms / 1000.0) / _p(params)["L2A_TAU"]), 1.0)


def apply(img: Image.Image, depth: List[List[float]], fog,
          params: Optional[Dict[str, float]] = None) -> Image.Image:
    """fog: one linear colour (RGBf) or a GRID_H x GRID_W grid from local_fog_grid (sampled bilinearly)."""
    p = _p(params)
    is_grid = isinstance(fog, list)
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
            fc = sample_grid(fog, (x + 0.5) / w, (y + 0.5) / h) if is_grid else fog
            lin = to_lin(c)
            ds = p["L2A_DESAT"] * min(s / 0.75, 1.0)
            lum = LUMA[0] * lin[0] + LUMA[1] * lin[1] + LUMA[2] * lin[2]
            res = []
            for i in range(3):
                v = lin[i] + (lum - lin[i]) * ds
                v = v * (1.0 - f[i]) + fc[i] * f[i]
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
    res = apply(img, depth, local_fog_grid(lin, sky, params), params)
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
