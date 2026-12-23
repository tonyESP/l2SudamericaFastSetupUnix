#!/usr/bin/env python3
"""Reader for vkBasalt.conf shared by the tools that inspect it (build_l2fx, gen_color_lut).

Besides ``effects``, our patched vkBasalt (tools/patches/vkbasalt-ab-variants.patch) builds ``effects2``,
``effects3``... on the same swapchain, and it aborts on a missing .fx or LUT in any of them: every check has to look
at all chains, not only the first one.
"""
import re
from typing import Dict, List, Set

_CHAIN_RE = re.compile(r"^effects([2-9])?$")


def read(path: str) -> Dict[str, str]:
    """key -> value (outer quotes removed); comments and lines without '=' are ignored."""
    out: Dict[str, str] = {}
    with open(path, "r", encoding="utf-8") as f:
        for raw in f:
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            out[k.strip()] = v.strip().strip('"')
    return out


def split_chain(value: str) -> List[str]:
    return [e.strip() for e in value.split(":") if e.strip()]


def chains(kv: Dict[str, str]) -> Dict[str, List[str]]:
    """Every effect chain, in order: effects, effects2, effects3..."""
    found = {k: split_chain(v) for k, v in kv.items() if _CHAIN_RE.match(k)}
    return dict(sorted(found.items(), key=lambda item: int(item[0][7:] or 1)))


def all_effects(kv: Dict[str, str]) -> Set[str]:
    return {e for chain in chains(kv).values() for e in chain}
