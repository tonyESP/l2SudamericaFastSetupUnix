#!/usr/bin/env python3
"""Reference model + offline preview of the depth-aware fake GI (config/l2fx/l2_gi.fx, effect "l2gi").

Mirrors the shader's maths so the look can be tuned on real captures before an in-game A/B:
  pyramid of linear colour, coverage and log depth (-ln(1 - d)) over WORLD pixels only (HUD depth 0 and sky
  depth 1 never feed it) at 1/16, 1/32, 1/64 -> per pixel, joint bilateral gather (2x2 bilinear taps per level,
  each weighted by a Gaussian in log z: light only bounces between surfaces at a similar distance) -> environment
  colour E -> on surfaces darker than E:
    * bleeding: the pixel x E's chroma (bounce light x albedo, clamped +-CAP), luma kept, strength
      L2G_BLEED x (1 - luma/luma(E)); each channel kept between the pixel's and E's chroma (no invented saturation);
    * fill: deep shadows (luma/luma(E) from DEEP_HI down to DEEP_LO) receive L2G_FILL x luma(E) of light with
      the pixel's own hue (indirect light x albedo); pure black takes E's hue.
  HUD, sky and lit surfaces are returned bit-exact.
The pyramid is built with PIL reduce (box means) instead of the shader's 4x4 prep + 2x2 bilinear steps: equal
when the buffer divides evenly. The preview is for tuning, the in-game capture is the verdict.

Preview (after SMAA, before l2bloom and the LUT: runs on the OFF capture, then the production grade; the
depth comes from the l2dp probe of the same capture set):
  gi_model.py <capture_dir> [--set L2G_X=v] [--no-grade] [--scale 2] [--out file.png]
"""

import argparse
import math
import os
import sys
from typing import Dict, List, Optional, Sequence, Tuple

from PIL import Image

from bloom_model import box_resize  # same directory: exact area means (PIL resize(BOX) loses texels)

DEFAULTS: Dict[str, float] = {
    "L2G_BLEED": 1.0,   # hue shift toward the local environment, x (1 - luma / env luma)
    "L2G_FILL": 0.12,   # deep shadows receive this fraction of the environment's light
    "L2G_SIGMA": 0.35,  # depth tolerance of a bounce, in log z (0.35 ~ +-40 % distance)
}
LUMA = (0.2126, 0.7152, 0.0722)
GAMMA = 2.2
HUD_DEPTH = 1e-6
DIVS = (16, 32, 64)     # pyramid levels gathered (fraction of the buffer)
CAP = 0.50              # bleeding tint clamped to [1 - CAP, 1 + CAP] per channel
DEEP_LO, DEEP_HI = 0.10, 0.45  # fill ramps in as luma / env luma falls from DEEP_HI to DEEP_LO
HUE_FLOOR = 0.03        # below HUE_FLOOR x env luma the fill blends from the pixel's hue to the environment's
MIN_WEIGHT = 1e-4       # gather weight below which a pixel has no environment (left untouched)

RGBf = Tuple[float, float, float]


def _p(params: Optional[Dict[str, float]]) -> Dict[str, float]:
    return {**DEFAULTS, **(params or {})}


def luma(c: Sequence[float]) -> float:
    return LUMA[0] * c[0] + LUMA[1] * c[1] + LUMA[2] * c[2]


def is_world(d: float) -> bool:
    return HUD_DEPTH < d < 1.0


def log_z(d: float) -> float:
    return -math.log(max(1.0 - d, 1e-9))


def _smooth(t: float) -> float:
    t = min(max(t, 0.0), 1.0)
    return t * t * (3.0 - 2.0 * t)


def shade(lin: RGBf, env: RGBf, p: Dict[str, float]) -> Optional[RGBf]:
    """New linear colour of a world pixel given its environment, or None when it is left untouched."""
    el = luma(env)
    if el <= 1e-6:
        return None
    ll = luma(lin)
    r = ll / el
    wsh = min(max(1.0 - r, 0.0), 1.0)                      # receives where darker than its environment
    sw = _smooth((DEEP_HI - r) / (DEEP_HI - DEEP_LO))      # deep shadow
    if wsh <= 0.0 and sw <= 0.0:
        return None
    fill = p["L2G_FILL"] * sw * el
    if ll <= 1e-6:
        return tuple(fill * env[c] / el for c in range(3))  # type: ignore[return-value]
    # bleeding: bounce light (the environment's chroma, clamped) x albedo, luma kept
    s = p["L2G_BLEED"] * wsh
    b = [lin[c] * (1.0 + s * (min(max(env[c] / el, 1.0 - CAP), 1.0 + CAP) - 1.0)) for c in range(3)]
    k = ll / luma(b)
    b = [v * k for v in b]
    # each channel stays between the pixel's own chroma and the environment's: the bounce mixes the two hues,
    # it never invents saturation (green on green stays exactly green)
    for c in range(3):
        lo, hi = sorted((lin[c] / ll, env[c] / el))
        b[c] = ll * min(max(b[c] / ll, lo), hi)
    k = ll / luma(b)
    b = [v * k for v in b]
    # fill: deep shadows get indirect light with their own hue (x albedo); pure black takes the environment's
    a = min(ll / (HUE_FLOOR * el), 1.0)
    return tuple(b[c] + fill * ((1.0 - a) * env[c] / el + a * b[c] / ll)  # type: ignore[return-value]
                 for c in range(3))


class Pyramid:
    """Levels of (premultiplied linear rgb, coverage, coverage x log z) means, as flat lists."""

    def __init__(self, lin: List[RGBf], depth: List[float], size: Tuple[int, int]):
        w, h = size
        cov = [1.0 if is_world(d) else 0.0 for d in depth]
        planes = []
        for c in range(3):
            planes.append([lin[i][c] * cov[i] for i in range(w * h)])
        planes.append(cov)
        planes.append([log_z(depth[i]) * cov[i] for i in range(w * h)])
        ims = []
        for vals in planes:
            im = Image.new("F", size)
            im.putdata(vals)
            ims.append(im)
        self.w, self.h = w, h
        self.levels = []
        for div in DIVS:
            # the shader's level is BUFFER / div truncated (1008 px: 1/32 = 31; reduce rounds up to 32), its
            # texels means over the same screen area (cropping to a multiple shifted 1/64 by up to 48 px)
            lw, lh = w // div, h // div
            lv = [im.reduce(div) if (w % div, h % div) == (0, 0) else box_resize(im, (lw, lh))
                  for im in ims]
            self.levels.append((lv[0].size, [list(im.getdata()) for im in lv]))

    def gather(self, x: int, y: int, z: float, sigma: float) -> Optional[RGBf]:
        acc = [0.0, 0.0, 0.0]
        ws = 0.0
        for (lw, lh), dat in self.levels:
            fx = (x + 0.5) / self.w * lw - 0.5   # uv mapping, as the shader samples (texel centres (t + 0.5) / lw)
            fy = (y + 0.5) / self.h * lh - 0.5
            x0, y0 = math.floor(fx), math.floor(fy)
            for ty in (y0, y0 + 1):
                wy = 1.0 - abs(ty - fy)
                cy = min(max(ty, 0), lh - 1)
                for tx in (x0, x0 + 1):
                    wx = 1.0 - abs(tx - fx)
                    cx = min(max(tx, 0), lw - 1)
                    j = cy * lw + cx
                    cov = dat[3][j]
                    if cov <= 0.0:
                        continue
                    dz = (z - dat[4][j] / cov) / sigma
                    k = wx * wy * math.exp(-0.5 * dz * dz)
                    acc[0] += k * dat[0][j]
                    acc[1] += k * dat[1][j]
                    acc[2] += k * dat[2][j]
                    ws += k * cov
        if ws <= MIN_WEIGHT:
            return None
        return (acc[0] / ws, acc[1] / ws, acc[2] / ws)


def apply(img: Image.Image, depth: List[List[float]], params: Optional[Dict[str, float]] = None) -> Image.Image:
    p = _p(params)
    img = img.convert("RGB")
    w, h = img.size
    px = list(img.getdata())
    lin = [tuple((v / 255.0) ** GAMMA for v in c) for c in px]
    dflat = [depth[i // w][i % w] for i in range(w * h)]
    pyr = Pyramid(lin, dflat, (w, h))  # type: ignore[arg-type]
    out = []
    for i, src in enumerate(px):
        d = dflat[i]
        if not is_world(d):
            out.append(src)
            continue
        env = pyr.gather(i % w, i // w, log_z(d), p["L2G_SIGMA"])
        res = shade(lin[i], env, p) if env else None  # type: ignore[arg-type]
        if res is None:
            out.append(src)
            continue
        out.append(tuple(min(255, max(0, int(round(255.0 * min(max(v, 0.0), 1.0) ** (1.0 / GAMMA)))))
                         for v in res))
    res_img = Image.new("RGB", (w, h))
    res_img.putdata(out)
    return res_img


def preview(capture_dir: str, params: Optional[Dict[str, float]] = None, grade: bool = True,
            scale: int = 1, out: Optional[str] = None) -> str:
    import bloom_model as bm  # same directory: probe decoding and grade
    img = Image.open(os.path.join(capture_dir, "0_off_0.png")).convert("RGB")
    probe = [f for f in sorted(os.listdir(capture_dir))
             if "l2dp" in f and f.endswith(".png") and "preview" not in f]
    if not probe:
        raise SystemExit(f"sin captura de la sonda l2dp en {capture_dir} (profundidad)")
    pr = Image.open(os.path.join(capture_dir, probe[0]))
    if scale > 1:
        size = (img.size[0] // scale, img.size[1] // scale)
        img, pr = img.resize(size, Image.NEAREST), pr.resize(size, Image.NEAREST)
    res = apply(img, bm._probe_depth(pr), params)
    if grade:
        res = bm._grade(res, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                                          "config", "color_grade.json"))
    out = out or os.path.join(capture_dir, "gi_preview.png")
    res.save(out)
    return out


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    ap.add_argument("capture_dir")
    ap.add_argument("--set", action="append", default=[], metavar="L2G_X=v")
    ap.add_argument("--no-grade", action="store_true")
    ap.add_argument("--scale", type=int, default=1, help="downscale factor for a quicker preview")
    ap.add_argument("--out")
    args = ap.parse_args(argv)
    params: Dict[str, float] = {}
    for kv in args.set:
        k, v = kv.split("=", 1)
        if k not in DEFAULTS:
            print(f"ERROR: parámetro desconocido {k}", file=sys.stderr)
            return 2
        params[k] = float(v)
    print(preview(args.capture_dir, params, not args.no_grade, args.scale, args.out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
