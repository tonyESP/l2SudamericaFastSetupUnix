#!/usr/bin/env python3
"""Reference model + offline preview of the HUD-masked bloom (config/l2fx/l2_bloom.fx, effect "l2bloom").

Mirrors the shader's maths so the look can be tuned on real captures before an in-game A/B:
  pseudo-HDR (per-channel inverse Reinhard, input capped at MAX_IN) -> soft-knee emission (energy from the
  pseudo-HDR luma, colour of the visible source) above a threshold that
  is RELATIVE to the neighbourhood (32x18 grid of mean linear luma), decided on 4x4 block means (thin bright
  strokes such as nameplates average out) -> HUD (depth <= 1e-6) emits nothing, sky (depth == 1) emits L2B_SKY
  of it -> pyramid from 1/4 down to 1/128 -> additive upsample -> composite in pseudo-HDR
  with forward Reinhard (rolls off toward white, never clips); HUD receives nothing.
The pyramid filters differ slightly (shader: 13-tap down / 9-tap tent up; model: 2x2 box down / bilinear up):
the preview is for tuning, the in-game capture is the verdict.

Preview (the effect sits after SMAA and before the LUT, so it runs on the OFF capture and the production grade
is applied after it; the depth/HUD mask comes from the l2dp probe of the same capture set):
  bloom_model.py <capture_dir> [--set L2B_X=v] [--no-grade] [--out file.png]
"""

import argparse
import json
import os
import sys
from typing import Dict, Iterable, List, Optional, Sequence, Tuple, cast

from PIL import Image

RGBf = Tuple[float, float, float]

DEFAULTS: Dict[str, float] = {
    "L2B_THRESHOLD": 6.0,   # pseudo-HDR luma where emission starts (linear 0.86, sRGB ~240): near-clipped only
    "L2B_KNEE": 0.25,       # soft knee half-width, fraction of the threshold (starts at sRGB ~234)
    "L2B_RELATIVE": 1.5,    # threshold >= RELATIVE x pseudo-HDR mean of the neighbourhood
    "L2B_INTENSITY": 0.3,   # fraction of the emitted energy added back (spread over LEVELS)
    "L2B_NEUTRAL": 0.2,     # neutral (white/grey) sources emit this fraction: surfaces, not lights
    "L2B_SKY": 0.15,        # sky (depth == 1) emits this fraction: not a light source, it veiled sunsets
}
LUMA = (0.2126, 0.7152, 0.0722)
GAMMA = 2.2
MAX_IN = 0.97
HUD_DEPTH = 1e-6
LEVELS = 6
CHROMA_LO, CHROMA_HI = 0.50, 0.80  # neutral below, full above (1 - min/max, linear): fire ~0.98, skin 0.29-0.48
BLOCK = 4  # emission is decided on 4x4 block means: thin bright strokes (names, signs) average out
GRID_W, GRID_H = 32, 18


def _p(params: Optional[Dict[str, float]]) -> Dict[str, float]:
    return {**DEFAULTS, **(params or {})}


def inv_reinhard(c: float) -> float:
    m = min(max(c, 0.0), MAX_IN)
    return m / (1.0 - m)


def reinhard(h: float) -> float:
    return h / (1.0 + h)


def _luma(c: Sequence[float]) -> float:
    return LUMA[0] * c[0] + LUMA[1] * c[1] + LUMA[2] * c[2]


def emission(lin: Sequence[float], lavg: float, params: Optional[Dict[str, float]] = None) -> RGBf:
    """Pseudo-HDR energy a linear colour emits, given the neighbourhood's mean linear luma.

    Energy = soft-knee excess of the pseudo-HDR luma; colour = the visible linear colour (normalised to luma 1).
    Per-channel pseudo-HDR colour inflated a clipped channel and turned warm-white halos orange (test_bloom)."""
    p = _p(params)
    h = [inv_reinhard(c) for c in lin]
    lh = _luma(h)
    ll = _luma(lin)
    thr = max(p["L2B_THRESHOLD"], p["L2B_RELATIVE"] * inv_reinhard(lavg))
    k = p["L2B_KNEE"] * thr
    soft = min(max(lh - thr + k, 0.0), 2.0 * k)
    soft = soft * soft / (4.0 * k + 1e-5)
    excess = max(soft, lh - thr)
    if excess <= 0.0 or ll <= 0.0:
        return (0.0, 0.0, 0.0)
    # chroma of the visible source: lights in L2 are coloured, clipped whites are surfaces (cloth, hair, walls)
    mx = max(lin)
    chroma = 1.0 - min(lin) / mx if mx > 0.0 else 0.0
    t = min(max((chroma - CHROMA_LO) / (CHROMA_HI - CHROMA_LO), 0.0), 1.0)
    excess *= p["L2B_NEUTRAL"] + (1.0 - p["L2B_NEUTRAL"]) * t * t * (3.0 - 2.0 * t)
    k = excess / ll
    return (lin[0] * k, lin[1] * k, lin[2] * k)


def grid_luma(lin: List[List[RGBf]], hud: List[List[bool]]) -> List[List[float]]:
    h, w = len(lin), len(lin[0])
    out = []
    for gy in range(GRID_H):
        y0, y1 = gy * h // GRID_H, max((gy + 1) * h // GRID_H, gy * h // GRID_H + 1)
        row = []
        for gx in range(GRID_W):
            x0, x1 = gx * w // GRID_W, max((gx + 1) * w // GRID_W, gx * w // GRID_W + 1)
            s = n = 0.0
            for y in range(y0, y1):
                for x in range(x0, x1):
                    if not hud[y][x]:
                        s += _luma(lin[y][x])
                        n += 1
            row.append(s / n if n else 0.0)
        out.append(row)
    return out


def sample_grid(grid: List[List[float]], u: float, v: float) -> float:
    """Bilinear sample at uv in [0,1] with texel centres at (i+0.5)/N, clamped (like a LINEAR/CLAMP sampler)."""
    x = min(max(u * GRID_W - 0.5, 0.0), GRID_W - 1.0)
    y = min(max(v * GRID_H - 0.5, 0.0), GRID_H - 1.0)
    x0, y0 = int(x), int(y)
    x1, y1 = min(x0 + 1, GRID_W - 1), min(y0 + 1, GRID_H - 1)
    fx, fy = x - x0, y - y0
    top = grid[y0][x0] + (grid[y0][x1] - grid[y0][x0]) * fx
    bot = grid[y1][x0] + (grid[y1][x1] - grid[y1][x0]) * fx
    return top + (bot - top) * fy


def _planes(size: Tuple[int, int], data: List[RGBf]) -> List[Image.Image]:
    out = []
    for ch in range(3):
        im = Image.new("F", size)
        im.putdata([d[ch] for d in data])
        out.append(im)
    return out


def _area_weights(n_src: int, n_dst: int) -> List[List[Tuple[int, float]]]:
    """Per output texel, (source index, weight) of the exact area mean over [j, j + 1) x n_src / n_dst."""
    scale = n_src / n_dst
    out = []
    for j in range(n_dst):
        a, b = j * scale, (j + 1) * scale
        taps = []
        for i in range(int(a), min(n_src, int(b) + 1)):
            cover = min(b, i + 1) - max(a, i)
            if cover > 1e-12:
                taps.append((i, cover / scale))
        out.append(taps)
    return out


def box_resize(im: Image.Image, size: Tuple[int, int]) -> Image.Image:
    """Exact area-mean resample of a float image (PIL's resize(BOX) silently dropped a lone bright texel at a
    non-integer ratio: 80x45 -> 40x22 returned all zeros)."""
    (sw, sh), (dw, dh) = im.size, size
    src = list(im.getdata())
    wx, wy = _area_weights(sw, dw), _area_weights(sh, dh)
    rows = [[sum(src[y * sw + i] * k for i, k in taps) for taps in wx] for y in range(sh)]
    out = Image.new("F", size)
    out.putdata([sum(rows[i][x] * k for i, k in taps) for taps in wy for x in range(dw)])
    return out


def pyramid(emit: List[List[RGBf]]) -> List[List[Image.Image]]:
    """Down levels 1/4 .. 1/128 at the shader's sizes (BUFFER / div truncated, 1008 px: 1/128 = 7), each one the
    box mean of the previous over the same screen area (the shader's taps sit at the level's own uv)."""
    qh, qw = len(emit), len(emit[0])
    down = [_planes((qw, qh), [e for row in emit for e in row])]
    for _ in range(LEVELS - 1):
        w, h = down[-1][0].size
        # even sizes: reduce(2) (exact 2x2 means). Odd: area means at the truncated size; reduce rounds up
        # (45 -> 23) and cropping to even shifts the content up to one texel at the far edge
        if w % 2 == 0 and h % 2 == 0:
            down.append([pl.reduce(2) for pl in down[-1]])
        else:
            down.append([box_resize(pl, (w // 2, h // 2)) for pl in down[-1]])
    return down


def bloom_buffer(emit: List[List[RGBf]], size: Tuple[int, int]) -> List[Image.Image]:
    """Full-resolution bloom (3 float planes) from the 1/4-res block emission: pyramid down to 1/128, additive
    bilinear upsample back to 1/4, then bilinear to the full size."""
    down = pyramid(emit)
    up = down[-1]
    for lvl in range(LEVELS - 2, -1, -1):
        sz = down[lvl][0].size
        up = [_add(u.resize(sz, Image.Resampling.BILINEAR), d) for u, d in zip(up, down[lvl])]
    return [pl.resize(size, Image.Resampling.BILINEAR) for pl in up]


def _add(a: Image.Image, b: Image.Image) -> Image.Image:
    out = Image.new("F", a.size)
    out.putdata([x + y for x, y in zip(a.getdata(), b.getdata())])
    return out


def apply(img: Image.Image, depth: List[List[float]], params: Optional[Dict[str, float]] = None) -> Image.Image:
    p = _p(params)
    img = img.convert("RGB")
    w, h = img.size
    px = list(img.getdata())
    lin = [[tuple((v / 255.0) ** GAMMA for v in px[y * w + x]) for x in range(w)] for y in range(h)]
    hud = [[depth[y][x] <= HUD_DEPTH for x in range(w)] for y in range(h)]
    grid = grid_luma(lin, hud)
    sky_k = p["L2B_SKY"]
    qw, qh = (w + BLOCK - 1) // BLOCK, (h + BLOCK - 1) // BLOCK
    zero = (0.0, 0.0, 0.0)
    emit: List[List[RGBf]] = []
    any_emit = False
    for by in range(qh):
        row: List[RGBf] = []
        for bx in range(qw):
            acc = [0.0, 0.0, 0.0]
            n = n_world = n_sky = 0
            for y in range(by * BLOCK, min((by + 1) * BLOCK, h)):
                for x in range(bx * BLOCK, min((bx + 1) * BLOCK, w)):
                    n += 1
                    if hud[y][x]:
                        continue  # HUD counts as black: it never emits and dims what touches it
                    if depth[y][x] >= 1.0:
                        n_sky += 1
                    else:
                        n_world += 1
                    for c in range(3):
                        acc[c] += lin[y][x][c]
            weight = (n_world + sky_k * n_sky) / n
            if weight <= 0.0:
                row.append(zero)
                continue
            mean = (acc[0] / n, acc[1] / n, acc[2] / n)
            e = emission(mean, sample_grid(grid, (bx + 0.5) * BLOCK / w, (by + 0.5) * BLOCK / h), p)
            e = (e[0] * weight, e[1] * weight, e[2] * weight)
            any_emit = any_emit or e != zero
            row.append(e)
        emit.append(row)
    if not any_emit:
        return img.copy()
    # Down0 is BUFFER / 4 truncated, as in the shader (PS_Emit never reaches a last partial block)
    emit = [row[:w // BLOCK] for row in emit[:h // BLOCK]]
    planes = [list(pl.getdata()) for pl in bloom_buffer(emit, (w, h))]
    inten = p["L2B_INTENSITY"] / LEVELS
    out = []
    for i, src in enumerate(px):
        y, x = divmod(i, w)
        if hud[y][x]:
            out.append(src)
            continue
        res = []
        for c in range(3):
            b = planes[c][i] * inten
            if b <= 0.0:
                res.append(src[c])
                continue
            l = lin[y][x][c]
            hc = inv_reinhard(l)
            ol = l + reinhard(hc + b) - reinhard(hc)
            res.append(min(255, max(0, int(round(255.0 * min(ol, 1.0) ** (1.0 / GAMMA))))))
        out.append(tuple(res))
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


def _grade(img: Image.Image, grade_json: str) -> Image.Image:
    import gen_color_lut as g  # same directory
    with open(grade_json, "r", encoding="utf-8") as f:
        params = json.load(f)
    cache: Dict[Tuple[int, int, int], Tuple[int, int, int]] = {}
    out = []
    for c in cast(Iterable[Tuple[int, int, int]], img.getdata()):
        if c not in cache:
            cache[c] = tuple(min(255, max(0, int(round(v * 255))))  # type: ignore[assignment]
                             for v in g.grade(tuple(v / 255 for v in c), params))
        out.append(cache[c])
    res = Image.new("RGB", img.size)
    res.putdata(out)
    return res


def preview(capture_dir: str, params: Optional[Dict[str, float]] = None, grade: bool = True,
            out: Optional[str] = None) -> str:
    img = Image.open(os.path.join(capture_dir, "0_off_0.png")).convert("RGB")
    probe = [f for f in sorted(os.listdir(capture_dir)) if "l2dp" in f and f.endswith(".png")]
    if not probe:
        raise SystemExit(f"sin captura de la sonda l2dp en {capture_dir} (máscara de HUD)")
    res = apply(img, _probe_depth(Image.open(os.path.join(capture_dir, probe[0]))), params)
    if grade:
        res = _grade(res, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                                       "config", "color_grade.json"))
    out = out or os.path.join(capture_dir, "bloom_preview.png")
    res.save(out)
    return out


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("capture_dir")
    ap.add_argument("--set", action="append", default=[], metavar="L2B_X=v")
    ap.add_argument("--no-grade", action="store_true")
    ap.add_argument("--out")
    args = ap.parse_args(argv)
    params: Dict[str, float] = {}
    for kv in args.set:
        k, v = kv.split("=", 1)
        if k not in DEFAULTS:
            print(f"ERROR: parámetro desconocido {k}", file=sys.stderr)
            return 2
        params[k] = float(v)
    print(preview(args.capture_dir, params, not args.no_grade, args.out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
