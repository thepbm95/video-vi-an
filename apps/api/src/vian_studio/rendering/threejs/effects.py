"""The approved Three.js effects and the checks on a job's parameters.

The owner approved this set from the spike reel (shatter, curl, particles, InkBleed, Swirl as scene
transitions; logo3d, carousel, sparks2, steam3 as overlays). Ripple and the swirl-on-stir effect
were dropped and are not here. An effect id is also the only thing a caller may name: it maps to a
page module in `tools/threejs/page/effects` and to fixed parameters (the gl-transitions shader is
pinned by the id, never taken from the caller).

Parameters are data only. A value that names a file must be a `/work/...` path (the job's work
folder) or an `/assets/...` path (the tool's shipped fonts and shaders); the stage server mounts
nothing else, and the check here refuses anything else before a process starts.
"""

from __future__ import annotations

import math
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any, Literal

from vian_studio.domain.errors import VianError

EFFECT_NAME = re.compile(r"[a-z0-9-]+")  # same rule as the page (stage.js) and render.mjs
FRAME_FILE = "f%04d"  # numbered frames: f0001.jpg ... (the page writes them, ffmpeg reads them)

Mode = Literal["opaque", "screen", "alpha"]
# opaque: the whole picture (a transition holds clip A and clip B), jpeg frames -> mp4.
# screen: light on black, blended with the `screen` mode over the clip, jpeg frames -> mp4.
# alpha: real transparency, png frames -> mov (qtrle with alpha).

DIR_KEYS = frozenset({"aDir", "bDir", "dir"})  # folders of numbered frames / cards
FILE_KEYS = frozenset({"motion", "font"})  # motion.json, a font file
URL_KEYS = DIR_KEYS | FILE_KEYS
COUNT_KEYS = ("aCount", "bCount")
MAX_COUNT = 2000
_URL = re.compile(r"/(work|assets)/([A-Za-z0-9_./-]+)")


class InvalidStageJobError(VianError):
    """The job names an effect or a parameter the stage does not accept (nothing was started)."""


@dataclass(frozen=True)
class EffectSpec:
    id: str
    module: str  # page/effects/<module>.js
    mode: Mode
    default_frames: int
    required: tuple[str, ...] = ()
    defaults: Mapping[str, Any] = field(
        default_factory=dict
    )  # approved timing; a caller may change
    fixed: Mapping[str, Any] = field(default_factory=dict)  # not changeable by a caller
    layer_filter: str | None = None  # fixed ffmpeg filter on the layer (alpha mode)

    @property
    def suffix(self) -> str:
        return ".mov" if self.mode == "alpha" else ".mp4"

    @property
    def frame_format(self) -> Literal["jpeg", "png"]:
        return "png" if self.mode == "alpha" else "jpeg"


_TRANSITION = ("aDir", "aCount", "bDir", "bCount")
_GL_TIMING = {"bOffset": 20, "t0": 24, "t1": 66}
_SEGMENT_FRAMES = 90  # 3.0 s at 30 fps, the length every spike segment was approved at


def _specs() -> tuple[EffectSpec, ...]:
    return (
        EffectSpec(
            "shatter", "shatter", "opaque", _SEGMENT_FRAMES, _TRANSITION,
            defaults={"bOffset": 20, "tImpact": 24, "seed": 11},
        ),
        EffectSpec(
            "curl", "curl", "opaque", _SEGMENT_FRAMES, _TRANSITION,
            defaults={"bOffset": 20, "t0": 24, "t1": 70, "angle": 18},
        ),
        EffectSpec(
            "particles", "particles", "opaque", _SEGMENT_FRAMES, _TRANSITION,
            defaults={"bOffset": 20, "t": [16, 42, 44, 72], "seed": 5},
        ),
        EffectSpec(
            "ink-bleed", "gltrans", "opaque", _SEGMENT_FRAMES, _TRANSITION,
            defaults=_GL_TIMING, fixed={"name": "InkBleed"},
        ),
        EffectSpec(
            "swirl", "gltrans", "opaque", _SEGMENT_FRAMES, _TRANSITION,
            defaults={**_GL_TIMING, "over": {"strength": "0.38", "radius": "0.75"}},
            fixed={"name": "Swirl"},
        ),
        EffectSpec(
            "logo3d", "logo3d", "opaque", 84, ("aDir", "aCount"),
            defaults={
                "font": "/assets/fonts/BeVietnamPro-ExtraBold.ttf",
                "tIn0": 12, "tIn1": 46, "sweep0": 40, "sweep1": 74, "y": 360,
            },
        ),
        EffectSpec("carousel", "carousel", "opaque", 96, ("dir",), defaults={"seed": 4}),
        EffectSpec("sparks2", "sparks2", "screen", 68, ("motion",), defaults={"seed": 7}),
        EffectSpec(
            "steam3", "steam3", "alpha", 48, ("motion", "ex", "ey"),
            defaults={"seed": 41, "spread": 230, "rise": 0.2},
            layer_filter="gblur=sigma=2.8",
        ),
    )  # fmt: skip


APPROVED_EFFECTS: Mapping[str, EffectSpec] = {spec.id: spec for spec in _specs()}

# Pages that make a whole clip of their own (the animated scenes, `rendering/threejs/animated.py`).
# They are NOT overlays or transitions: a timeline can never name them (`APPROVED_EFFECTS` is what
# the filter graph and the validator read), only the animated-scene maker renders them.
STANDALONE_EFFECTS: Mapping[str, EffectSpec] = {
    "card": EffectSpec(
        "card", "card", "opaque", 90, ("lines", "font"),
        defaults={"font": "/assets/fonts/BeVietnamPro-ExtraBold.ttf", "seed": 9},
    ),
}  # fmt: skip


def effect_spec(effect: str) -> EffectSpec:
    """The approved effect named `effect` (or a standalone page), or `InvalidStageJobError`
    (also for an unsafe name)."""
    spec = None
    if EFFECT_NAME.fullmatch(effect):
        spec = APPROVED_EFFECTS.get(effect) or STANDALONE_EFFECTS.get(effect)
    if spec is None:
        raise InvalidStageJobError("Hiệu ứng 3D này chưa được duyệt hoặc tên không hợp lệ.")
    return spec


def _check_json(value: Any, key: str) -> None:
    if value is None or isinstance(value, bool | int | str):
        return
    if isinstance(value, float):
        if math.isfinite(value):
            return
    elif isinstance(value, list):
        for item in value:
            _check_json(item, key)
        return
    elif isinstance(value, dict):
        for name, item in value.items():
            if not isinstance(name, str):
                break
            _check_json(item, key)
        else:
            return
    raise InvalidStageJobError(f'Tham số "{key}" của hiệu ứng 3D phải là dữ liệu thuần.')


def _check_url(key: str, value: Any, work_dir: Path, tools_dir: Path) -> None:
    match = _URL.fullmatch(value) if isinstance(value, str) else None
    if match is None or ".." in PurePosixPath(match.group(2)).parts:
        raise InvalidStageJobError(f'Đường dẫn "{key}" phải nằm trong thư mục làm việc.')
    root = work_dir if match.group(1) == "work" else tools_dir / "assets"
    target = root.joinpath(*PurePosixPath(match.group(2)).parts)
    found = target.is_dir() if key in DIR_KEYS else target.is_file()
    if not found:
        raise InvalidStageJobError(f'Thiếu dữ liệu đầu vào cho "{key}".')


def build_params(
    spec: EffectSpec,
    params: Mapping[str, Any],
    *,
    frames: int,
    work_dir: Path,
    tools_dir: Path,
) -> dict[str, Any]:
    """Defaults < caller values < fixed values, validated. Returns what the page receives."""
    merged: dict[str, Any] = {**spec.defaults, **params, **spec.fixed}
    if spec.module in ("carousel", "card"):
        merged["frames"] = frames  # the page paces the camera / the fade out by the length
    for key in spec.required:
        if key not in merged:
            raise InvalidStageJobError(f'Thiếu tham số "{key}" cho hiệu ứng 3D.')
    for key, value in merged.items():
        _check_json(value, key)
        if key in URL_KEYS:
            _check_url(key, value, work_dir, tools_dir)
    for key in COUNT_KEYS:
        count = merged.get(key)
        if key in merged and (
            not isinstance(count, int) or isinstance(count, bool) or not 1 <= count <= MAX_COUNT
        ):
            raise InvalidStageJobError(f'Tham số "{key}" phải là số khung hình hợp lệ.')
    return merged
