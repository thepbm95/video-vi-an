"""Read the drawing back out of a filter graph: FFmpeg expressions of `t`/`on` evaluated in Python.

The renderer's effects are `drawtext` / `drawbox` / `perspective` arguments that are expressions
(`fontsize`, `x`, `y`, `alpha`, window corners). Tests evaluate them here at chosen times instead
of trusting the string."""

import math
import re
from typing import Any


def _clip(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def _round(value: float) -> float:
    return float(math.floor(value + 0.5)) if value >= 0 else -float(math.floor(-value + 0.5))


def evaluate(expression: str, **variables: float) -> float:
    """An FFmpeg expression (numbers, + - * /, clip, min, max, round, sin, cos, exp, pow, lt,
    gt, between, PI, abs, floor, trunc) evaluated in Python with `variables` (`t`, `on`, `W`...)."""
    scope: dict[str, Any] = {
        "PI": math.pi,
        "min": min,
        "max": max,
        "clip": _clip,
        "round": _round,
        "sin": math.sin,
        "cos": math.cos,
        "exp": math.exp,
        "pow": math.pow,
        "abs": abs,
        "floor": math.floor,
        "trunc": math.trunc,
        "lt": lambda a, b: 1.0 if a < b else 0.0,
        "gt": lambda a, b: 1.0 if a > b else 0.0,
        "gte": lambda a, b: 1.0 if a >= b else 0.0,
        "between": lambda v, lo, hi: 1.0 if lo <= v <= hi else 0.0,
        **variables,
    }
    return float(eval(expression.strip("'"), {"__builtins__": {}}, scope))  # noqa: S307 - own numbers


def argument(name: str, filters: str) -> str:
    """The value of `name=` in one filter string (quoted expressions keep their quotes)."""
    body = re.sub(r"^[a-z]+=", ":", filters)  # `drawbox=x=1:...` -> `:x=1:...`
    match = re.search(rf"(?:^|:){name}=('[^']*'|[^:]+)(?=:|$)", body)
    assert match, (name, filters)
    return match.group(1)


def drawtexts(graph: str, prefix: str) -> list[str]:
    """Every `drawtext` of `graph` whose textfile starts with `prefix` (e.g. `overlay_01_w`)."""
    return re.findall(
        rf"drawtext=fontfile=font\.ttf:textfile={re.escape(prefix)}[^:]*:.*?enable='[^']*'", graph
    )
