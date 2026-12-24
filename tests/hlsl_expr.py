"""Tiny evaluator for the constant-size macros of our .fx shaders (texel / level-size maths), so tests can
check what the shader actually computes at a given buffer size instead of grepping its text.

Supports what those macros use: integer and float literals with HLSL division semantics (int / int truncates),
int(), float2(), scalar x vector arithmetic, BUFFER_WIDTH / BUFFER_HEIGHT and float2 constants passed in."""

import re
from typing import Dict, Tuple, Union


class I(int):
    """HLSL int: int / int truncates (positive operands), int / float is float."""

    def __truediv__(self, o):  # type: ignore[override]
        return I(int(self) // int(o)) if isinstance(o, I) else float(self) / o

    def __rtruediv__(self, o):  # type: ignore[override]
        return float(o) / float(self)


class V(tuple):
    """float2 with component-wise arithmetic against scalars and other float2."""

    def __new__(cls, x, y):
        return super().__new__(cls, (float(x), float(y)))

    def _op(self, o, f):
        ox, oy = (o[0], o[1]) if isinstance(o, tuple) else (o, o)
        return V(f(self[0], ox), f(self[1], oy))

    def __mul__(self, o):
        return self._op(o, lambda a, b: a * b)

    __rmul__ = __mul__

    def __truediv__(self, o):
        return self._op(o, lambda a, b: a / b)

    def __rtruediv__(self, o):
        return self._op(o, lambda a, b: b / a)


Num = Union[float, I, V]


def macro(src: str, name: str) -> Tuple[Tuple[str, ...], str]:
    """(parameter names, body) of a single-line function-like #define."""
    m = re.search(r"(?m)^#define\s+%s\(([^)]*)\)\s+(.+)$" % re.escape(name), src)
    if not m:
        raise KeyError(name)
    return tuple(p.strip() for p in m.group(1).split(",")), m.group(2).strip()


def _literal(tok: str) -> Num:
    return float(tok) if re.search(r"[.eE]", tok) else I(int(tok))


def call(src: str, name: str, args: Tuple[str, ...], size: Tuple[int, int],
         consts: Dict[str, V] = None) -> Num:
    """Evaluate macro `name` with literal args (as written in the shader) for a buffer of `size`."""
    params, body = macro(src, name)
    env: Dict[str, object] = {"BUFFER_WIDTH": I(size[0]), "BUFFER_HEIGHT": I(size[1]),
                              "float2": V, "int": lambda x: I(int(x)), "__builtins__": {}}
    env.update(consts or {})
    for p, a in zip(params, args):
        env[p] = _literal(a.strip())
    return eval(body, env)  # noqa: S307 - our own shader text, test-only
