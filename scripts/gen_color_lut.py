#!/usr/bin/env python3
"""
Bake the vkBasalt colour chain (SweetFX Tonemap -> Vibrance -> Curves) into one 3D .cube LUT.

Every vkBasalt ReShade pass writes an 8-bit UNORM image, so three colour passes quantise the
frame three times. A single ``lut`` pass reproduces the same per-pixel maths with one quantisation
and a cheaper shader. The maths below is a line-by-line port of:
  * sweetfx/Shaders/SweetFX/Tonemap.fx      (v1.1, CeeJay.dk)
  * reshade-shaders/Shaders/Vibrance.fx     (v1.1.1, CeeJay.dk)
  * reshade-shaders/Shaders/Curves.fx       (Mode 0 = luma, Formula 4 = simplified Catmull-Rom)
Each pass clamps to [0,1] like the UNORM render target it used to write.

vkBasalt v0.3.2.10 .cube loader quirks handled here:
  * truncation: ``(unsigned char) 255 * x`` floors, so values are written as (k + 0.5) / 255;
  * only lines starting with a digit are data lines (no leading spaces/signs);
  * a missing file leaves the cube at 255 (white screen) -> ``ensure`` must run before launch.

Usage:
  gen_color_lut.py write  --grade config/color_grade.json --out tools/vkbasalt/luts/l2_remaster.cube
  gen_color_lut.py ensure --vkbasalt-conf tools/vkbasalt/vkBasalt.conf --grade config/color_grade.json \
                         [--forbid-lut tools/vkbasalt/luts/l2_remaster.cube]

``--forbid-lut`` is used by A/B sessions (``L2_COLOR_GRADE``): it refuses to rewrite the shared default LUT.
Grades are validated strictly: an operator this generator does not implement fails instead of being dropped.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import sys
import tempfile
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import vkbasalt_conf  # noqa: E402

RGB = Tuple[float, float, float]
Params = Mapping[str, Any]

GENERATOR_VERSION = "1"
DIGEST_PREFIX = "# source-sha256: "
GRADE_KEYS = frozenset({"tonemap", "vibrance", "curves", "lut_size"})
# Optional operators (absent = no-op, so older grades stay valid).
OPTIONAL_GRADE_KEYS = frozenset({"white_balance", "gamut_map"})
GAMUT_MAP_KEYS = frozenset({"knee"})
WHITE_BALANCE_KEYS = frozenset({"temp", "tint", "protect_lo", "protect_hi"})


def validate_params(params: Params) -> None:
    """Reject grade keys this generator would silently ignore ("_"-prefixed keys are comments)."""
    if not isinstance(params, Mapping):
        raise ValueError("grade debe ser un objeto JSON")
    unknown = sorted(k for k in params if not k.startswith("_") and k not in GRADE_KEYS | OPTIONAL_GRADE_KEYS)
    wb = params.get("white_balance")
    if wb is not None:
        if not isinstance(wb, Mapping):
            raise ValueError("white_balance debe ser un objeto JSON")
        unknown += sorted(f"white_balance.{k}" for k in wb if not k.startswith("_") and k not in WHITE_BALANCE_KEYS)
    gm = params.get("gamut_map")
    if gm is not None:
        if not isinstance(gm, Mapping):
            raise ValueError("gamut_map debe ser un objeto JSON")
        unknown += sorted(f"gamut_map.{k}" for k in gm if not k.startswith("_") and k not in GAMUT_MAP_KEYS)
        knee = gm.get("knee")
        if not isinstance(knee, (int, float)) or not 0.0 < float(knee) <= 1.0:
            raise ValueError(f"gamut_map.knee debe estar en (0, 1], no {knee!r}")
    if unknown:
        raise ValueError(f"operadores de grade no soportados por gen_color_lut.py: {', '.join(unknown)}")
    missing = sorted(GRADE_KEYS - set(params))
    if missing:
        raise ValueError(f"grade incompleto, faltan: {', '.join(missing)}")


def _sat(v: float) -> float:
    return 0.0 if v < 0.0 else 1.0 if v > 1.0 else v


def _clamp3(c: Sequence[float]) -> RGB:
    return (_sat(c[0]), _sat(c[1]), _sat(c[2]))


def tonemap(c: Sequence[float], p: Params) -> RGB:
    fog = p.get("FogColor", [0.0, 0.0, 1.0])
    defog = float(p.get("Defog", 0.0))
    exposure = 2.0 ** float(p.get("Exposure", 0.0))
    gamma = float(p.get("Gamma", 1.0))
    bleach = float(p.get("Bleach", 0.0))
    sat = float(p.get("Saturation", 0.0))

    col = [_sat(c[i] - defog * fog[i] * 2.55) * exposure for i in range(3)]
    col = [v ** gamma if v > 0.0 else 0.0 for v in col]
    lum = 0.2126 * col[0] + 0.7152 * col[1] + 0.0722 * col[2]
    L = _sat(10.0 * (lum - 0.45))
    out = []
    for v in col:
        a2 = bleach * v
        r1 = 2.0 * v * lum
        r2 = 1.0 - 2.0 * (1.0 - lum) * (1.0 - v)
        out.append(v + (1.0 - a2) * (a2 * (r1 + (r2 - r1) * L)))
    mg = (out[0] + out[1] + out[2]) / 3.0
    res = []
    for v in out:
        d = (v - mg) * sat
        res.append((v + d) / (1.0 + d))
    return (res[0], res[1], res[2])


def vibrance(c: Sequence[float], p: Params) -> RGB:
    strength = float(p.get("Vibrance", 0.15))
    bal = p.get("VibranceRGBBalance", [1.0, 1.0, 1.0])
    luma = 0.212656 * c[0] + 0.715158 * c[1] + 0.072186 * c[2]
    saturation = max(c) - min(c)
    out = []
    for i in range(3):
        k = float(bal[i]) * strength
        sign = (k > 0) - (k < 0)
        t = 1.0 + k * (1.0 - sign * saturation)
        out.append(luma + (c[i] - luma) * t)
    return (out[0], out[1], out[2])


def curves(c: Sequence[float], p: Params) -> RGB:
    mode, formula = int(p.get("Mode", 0)), int(p.get("Formula", 4))
    if mode != 0 or formula != 4:
        raise ValueError(f"Curves Mode={mode}/Formula={formula} not ported (only Mode 0 + Formula 4)")
    blend = float(p.get("Contrast", 0.65)) * 2.0
    luma = 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]
    x = luma * (luma * (1.5 - luma) + 0.5)
    x = luma + (x - luma) * blend
    return (x + c[0] - luma, x + c[1] - luma, x + c[2] - luma)


_LUMA = (0.2126, 0.7152, 0.0722)


def _srgb_to_lin(v: float) -> float:
    return v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4


def _lin_to_srgb(v: float) -> float:
    v = max(v, 0.0)
    return v * 12.92 if v <= 0.0031308 else 1.055 * v ** (1.0 / 2.4) - 0.055


def white_balance(c: Sequence[float], p: Params) -> RGB:
    """Warm/cool white balance as linear-light channel gains, luma-preserving.

    Tones whose brightest channel is >= protect_hi are returned untouched (smoothstep blend from
    protect_lo) so UI text, cyan nameplates and white cloth never shift hue. Approved in-game
    2026-12-21 at temp 0.8 with protection 0.55..0.80 (0.85..1.0 turned grey sign text yellow)."""
    t, g = float(p.get("temp", 0.0)), float(p.get("tint", 0.0))
    lo, hi = float(p.get("protect_lo", 0.85)), float(p.get("protect_hi", 1.0))
    lin = [_srgb_to_lin(v) for v in c]
    gains = (1.0 + 0.10 * t, 1.0 - 0.06 * g, 1.0 - 0.10 * t)
    out = [v * k for v, k in zip(lin, gains)]
    y0 = sum(w * v for w, v in zip(_LUMA, lin))
    y1 = sum(w * v for w, v in zip(_LUMA, out))
    scale = y0 / max(y1, 1e-6)
    warmed = [_lin_to_srgb(v * scale) for v in out]
    keep = min(max((max(c) - lo) / max(hi - lo, 1e-3), 0.0), 1.0)
    keep = keep * keep * (3.0 - 2.0 * keep)
    return (
        warmed[0] * (1.0 - keep) + c[0] * keep,
        warmed[1] * (1.0 - keep) + c[1] * keep,
        warmed[2] * (1.0 - keep) + c[2] * keep,
    )


def gamut_map(c: Sequence[float], p: Params) -> RGB:
    """Hue- and luma-preserving chroma compression with a film-like shoulder (photoreal candidate, 2026-12-22).

    Production clipped 14-29 % of sky pixels in blue (flat gradient, cyan drift) because each pass clamps its
    channels. Here a colour is written c = L + (c - L) and only its chroma (c - L) is scaled. ``s`` = how far the
    colour reaches toward the [0,1] gamut boundary along that line (1 = on it, > 1 = outside). Colours with
    s <= ``knee`` are untouched (whites, greys, UI text, every moderate colour); above it s is soft-compressed,
    f(s) = knee + (1 - knee) (1 - exp(-(s - knee) / (1 - knee))) < 1, so gradients survive and nothing clips.
    A first version compressed the max channel instead and dimmed pure white (255 -> 236): rejected."""
    knee = float(p["knee"])
    col = list(c)
    lum = _LUMA[0] * col[0] + _LUMA[1] * col[1] + _LUMA[2] * col[2]
    if lum <= 0.0:
        return (0.0, 0.0, 0.0)
    if lum >= 1.0:                                 # brighter than white: nothing to keep but white
        return (1.0, 1.0, 1.0)
    reach = 0.0                                    # s = max over channels of (distance to bound) used by chroma
    for v in col:
        d = v - lum
        if d > 0.0:
            reach = max(reach, d / (1.0 - lum))
        elif d < 0.0:
            reach = max(reach, -d / lum)
    if reach <= knee or knee >= 1.0:
        return _clamp3(col)
    target = knee + (1.0 - knee) * (1.0 - math.exp(-(reach - knee) / (1.0 - knee)))
    k = target / reach
    return _clamp3([lum + (v - lum) * k for v in col])


def grade(c: Sequence[float], params: Params) -> RGB:
    if params.get("gamut_map") is not None:
        # No per-pass clamps: the baked LUT is the whole chain, so intermediate values may leave [0,1]
        # and the gamut map brings them back without hue shifts.
        col: Sequence[float] = _clamp3(c)
        if "white_balance" in params:
            col = white_balance(col, params["white_balance"])
        col = tonemap([max(v, 0.0) for v in col], params["tonemap"])
        col = vibrance(col, params["vibrance"])
        col = curves(col, params["curves"])
        return gamut_map(col, params["gamut_map"])
    col = _clamp3(c)
    if "white_balance" in params:
        col = _clamp3(white_balance(col, params["white_balance"]))
    col = _clamp3(tonemap(col, params["tonemap"]))
    col = _clamp3(vibrance(col, params["vibrance"]))
    return _clamp3(curves(col, params["curves"]))


def source_digest(params: Params) -> str:
    blob = json.dumps({"v": GENERATOR_VERSION, "p": params}, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def _encode(v: float) -> str:
    k = int(round(_sat(v) * 255.0))
    return f"{(k + 0.5) / 255.0:.6f}"


def render_cube(params: Params) -> str:
    validate_params(params)
    n = int(params["lut_size"])
    if not 2 <= n <= 256:
        raise ValueError(f"lut_size {n} outside vkBasalt range [2,256]")
    lines: List[str] = [
        "# Generated by scripts/gen_color_lut.py - do not edit; edit config/color_grade.json",
        DIGEST_PREFIX + source_digest(params),
        "# Values are (k+0.5)/255: vkBasalt truncates instead of rounding",
        'TITLE "L2 Remaster grade"',
        f"LUT_3D_SIZE {n}",
    ]
    inv = 1.0 / (n - 1)
    for b in range(n):
        for g in range(n):
            for r in range(n):
                out = grade((r * inv, g * inv, b * inv), params)
                lines.append(" ".join(_encode(v) for v in out))
    return "\n".join(lines) + "\n"


def write_cube(out: str, params: Params) -> None:
    text = render_cube(params)  # compute fully before touching the disk
    d = os.path.dirname(os.path.abspath(out))
    os.makedirs(d, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".lut-", suffix=".tmp", dir=d)
    try:
        with os.fdopen(fd, "w", encoding="ascii", newline="\n") as f:
            f.write(text)
        os.chmod(tmp, 0o644)  # mkstemp creates 0600
        os.replace(tmp, out)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def sample_trilinear(cube: Sequence[Tuple[int, int, int]], n: int, c: Sequence[float]) -> RGB:
    """GPU-equivalent trilinear lookup (vkBasalt lut.frag scale/offset maps c to grid c*(n-1))."""
    pos = [_sat(v) * (n - 1) for v in c]
    i0 = [min(int(p), n - 2) for p in pos]
    f = [pos[k] - i0[k] for k in range(3)]
    acc = [0.0, 0.0, 0.0]
    for dz in (0, 1):
        for dy in (0, 1):
            for dx in (0, 1):
                w = (f[0] if dx else 1 - f[0]) * (f[1] if dy else 1 - f[1]) * (f[2] if dz else 1 - f[2])
                idx = ((i0[2] + dz) * n + (i0[1] + dy)) * n + (i0[0] + dx)
                for ch in range(3):
                    acc[ch] += w * cube[idx][ch]
    return (acc[0], acc[1], acc[2])


def current_digest(path: str) -> Optional[str]:
    try:
        with open(path, "r", encoding="ascii", errors="replace") as f:
            for _ in range(5):
                line = f.readline()
                if line.startswith(DIGEST_PREFIX):
                    return line[len(DIGEST_PREFIX):].strip()
    except OSError:
        return None
    return None


def ensure(vkbasalt_conf_path: str, grade_json: str, forbid_lut: Optional[str] = None) -> str:
    """Make sure the LUT a vkBasalt config uses exists and matches the grade. Returns a status.

    ``forbid_lut``: a LUT path that must never be written (compared after resolving symlinks).
    """
    conf = vkbasalt_conf.read(vkbasalt_conf_path)
    if "lut" not in vkbasalt_conf.all_effects(conf):
        return "lut no usado"
    lut = conf.get("lutFile")
    if not lut:
        raise ValueError(f"{vkbasalt_conf_path}: effect 'lut' sin lutFile")
    if forbid_lut and os.path.realpath(lut) == os.path.realpath(forbid_lut):
        raise ValueError(f"{vkbasalt_conf_path}: lutFile apunta a la LUT protegida {forbid_lut}; "
                         "usa una config vkBasalt con su propio lutFile para un grade alternativo")
    with open(grade_json, "r", encoding="utf-8") as f:
        params = json.load(f)
    validate_params(params)
    if current_digest(lut) == source_digest(params):
        return f"al día: {lut}"
    write_cube(lut, params)
    return f"generado: {lut}"


def render_png(params: Params):
    """The grade as a PNG strip for config/l2fx/l2_lut.fxh: lut_size slices (blue) of lut_size^2 texels side by side,
    x = red, y = green. Used for in-game A/B of grade candidates: vkBasalt's built-in "lut" takes one lutFile
    for every variant. Values are rounded (the shader samples UNORM texels exactly; no .cube truncation quirk)."""
    from PIL import Image  # local import: the .cube path must not need PIL
    validate_params(params)
    n = int(params["lut_size"])
    if not 2 <= n <= 128:
        raise ValueError(f"lut_size {n} fuera de rango para PNG [2,128]")
    img = Image.new("RGB", (n * n, n))
    px = img.load()
    assert px is not None
    inv = 1.0 / (n - 1)
    for b in range(n):
        for gg in range(n):
            for r in range(n):
                out = grade((r * inv, gg * inv, b * inv), params)
                px[b * n + r, gg] = tuple(int(round(_sat(v) * 255.0)) for v in out)
    return img


def ensure_png(grade_json: str, out: str) -> str:
    """Write the PNG strip unless ``out`` was already generated from this exact grade (digest in <out>.sha256).
    vkBasalt crashes on a missing texture file, so the launcher calls this before every --ab session."""
    with open(grade_json, "r", encoding="utf-8") as f:
        params = json.load(f)
    digest = source_digest(params)
    stamp = out + ".sha256"
    try:
        with open(stamp, "r", encoding="utf-8") as f:
            if f.read().strip() == digest and os.path.isfile(out):
                return "al día"
    except OSError:
        pass
    img = render_png(params)
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    tmp = f"{out}.tmp.{os.getpid()}.png"
    img.save(tmp)
    os.replace(tmp, out)
    with open(stamp, "w", encoding="utf-8") as f:
        f.write(digest + "\n")
    return "generado"


def ensure_ab_pngs(vkbasalt_conf_path: str, grades_dir: str, out_dir: str) -> List[str]:
    """Build the PNG of every ``l2lut_<name>`` effect some chain uses, from ``<grades_dir>/color_grade.<name>.json``
    into ``<out_dir>/l2_grade_<name>.png``. Returns one status line per LUT."""
    used = sorted(e for e in vkbasalt_conf.all_effects(vkbasalt_conf.read(vkbasalt_conf_path)) if e.startswith("l2lut_"))
    status = []
    for effect in used:
        name = effect[len("l2lut_"):]
        out = os.path.join(out_dir, f"l2_grade_{name}.png")
        status.append(f"{name}: {ensure_png(os.path.join(grades_dir, f'color_grade.{name}.json'), out)}")
    return status


def main(argv: List[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    w = sub.add_parser("write")
    w.add_argument("--grade", required=True)
    w.add_argument("--out", required=True)
    e = sub.add_parser("ensure")
    e.add_argument("--vkbasalt-conf", required=True)
    e.add_argument("--grade", required=True)
    e.add_argument("--forbid-lut", help="LUT path that must never be rewritten (A/B sessions)")
    ab = sub.add_parser("ab-pngs")
    ab.add_argument("--vkbasalt-conf", required=True)
    ab.add_argument("--grades-dir", required=True)
    ab.add_argument("--out-dir", required=True)
    pn = sub.add_parser("png")
    pn.add_argument("--grade", required=True)
    pn.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    try:
        if a.cmd == "write":
            with open(a.grade, "r", encoding="utf-8") as f:
                write_cube(a.out, json.load(f))
            print(f"generado: {a.out}")
        elif a.cmd == "ab-pngs":
            print("; ".join(ensure_ab_pngs(a.vkbasalt_conf, a.grades_dir, a.out_dir)) or "sin LUT candidatas")
        elif a.cmd == "png":
            print(f"{ensure_png(a.grade, a.out)}: {a.out}")
        else:
            print(ensure(a.vkbasalt_conf, a.grade, a.forbid_lut))
    except (OSError, ValueError, KeyError) as exc:  # JSONDecodeError is a ValueError
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
