#!/usr/bin/env python3
"""Render a config template: @L2_ROOT@ becomes the project's absolute path (vkBasalt confs, .desktop launchers).

  render_template.py <template> <dest> [--root DIR] [--mode OCTAL]

Any other @L2_...@ placeholder is an error (a typo would otherwise ship literally), and the destination is
written atomically: a failed render leaves the previous file in place.
"""
import argparse
import os
import re
import sys
import tempfile
from typing import List, Optional

PLACEHOLDER = "@L2_ROOT@"
PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
_ANY = re.compile(r"@L2_[A-Z0-9_]+@")


def render(text: str, root: str) -> str:
    if not os.path.isabs(root) or root.endswith("/") or "\n" in root or "@" in root:
        raise ValueError(f"raíz no válida (debe ser absoluta, sin '/' final): {root!r}")
    unknown = sorted(set(_ANY.findall(text)) - {PLACEHOLDER})
    if unknown:
        raise ValueError(f"marcadores desconocidos en la plantilla: {', '.join(unknown)}")
    return text.replace(PLACEHOLDER, root)


def write_atomic(path: str, text: str, mode: Optional[int] = None) -> None:
    folder = os.path.dirname(os.path.abspath(path))
    os.makedirs(folder, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=f".{os.path.basename(path)}.", dir=folder)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        os.chmod(tmp, mode if mode is not None else 0o644)
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.remove(tmp)
        raise


def main(argv: List[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("template")
    parser.add_argument("dest")
    parser.add_argument("--root", default=PROJECT_ROOT)
    parser.add_argument("--mode", type=lambda v: int(v, 8))
    args = parser.parse_args(argv[1:])
    try:
        with open(args.template, encoding="utf-8") as f:
            text = render(f.read(), os.path.abspath(args.root) if args.root != "/" else args.root)
        write_atomic(args.dest, text, args.mode)
    except (OSError, ValueError) as exc:
        print(f"[render_template] {args.template}: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
