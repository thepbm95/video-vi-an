"""Six more picture motions (pan_left, pan_right, pan_up, pan_down, swing, shake): the planner
accepts them only where their format declares them, a focus never goes with them, the prompt
names them, and the renderer's filters keep every corner of the frame on the picture."""

import math
import re
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError
from tests.helpers.planning import make_bounds
from tests.helpers.timelines import make_effect_draft

from vian_studio.config import Settings
from vian_studio.planning.effects import MOTIONS
from vian_studio.planning.formats import FORMATS
from vian_studio.planning.prompts import EFFECT_RULES, MOTION_TEXT
from vian_studio.planning.schemas import TimelineDraft
from vian_studio.rendering.filtergraph import (
    PAN_ZOOM,
    SHAKE_MS,
    SHAKE_ZOOM,
    SWING_DEGREES,
    SWING_SCALE,
    ClipAsset,
    FilterGraphBuilder,
    RenderAssets,
)
from vian_studio.rendering.subtitles import ApproxMeasure, TextLayouter

BOUNDS = make_bounds(20)  # 6 s scenes "scene-1".."scene-20"
FONT = Path("C:/Windows/Fonts/arial.ttf")  # the renderer needs one for its (empty) text layer
NEW_MOTIONS = ("pan_left", "pan_right", "pan_up", "pan_down", "swing", "shake")
PANS = ("pan_left", "pan_right", "pan_up", "pan_down")
FPS = 30
W, H = 1080, 1920
CROP = "scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,setsar=1,"
# A format that declares each new motion (clip 1 is a single-scene clip there).
FORMAT_FOR = {
    "pan_left": ("story", "food_craving"),
    "pan_right": ("story", "food_craving"),
    "pan_up": ("slow_closeup", "food_craving"),
    "pan_down": ("slow_closeup", "food_craving"),
    "swing": ("story", "food_craving"),
    "shake": ("kitchen", "food_craving"),
}
# The formats' motion sets before this change; every one keeps them all.
BEFORE = {
    "story": {"zoom_in", "zoom_out"},
    "top3": {"zoom_in", "zoom_out"},
    "slow_closeup": {"zoom_in", "spotlight"},
    "kitchen": {"push_in"},
    "guest_pov": {"zoom_in", "zoom_out"},
    "space": {"zoom_out"},
    "fast_montage": {"push_in"},
}
ADDED = {
    "story": {
        "pan_left",
        "pan_right",
        "swing",
        "freeze_push",
        "speed_ramp",
        "rack_focus",
        "letterbox",
        "shutter",
    },
    "top3": {"shake", "freeze_push", "speed_ramp", "shutter"},
    "slow_closeup": {"pan_up", "pan_down", "swing", "rack_focus", "letterbox"},
    "kitchen": {"shake", "freeze_push", "speed_ramp", "boomerang"},
    "guest_pov": {"pan_left", "pan_right", "boomerang", "rack_focus"},
    "space": {"pan_left", "pan_right", "pan_up", "pan_down", "swing", "rack_focus", "letterbox"},
    "fast_montage": {"shake", "speed_ramp", "boomerang"},
}


def clip(raw: dict[str, Any], index: int) -> dict[str, Any]:
    result: dict[str, Any] = raw["timeline"]["tracks"]["video"][index]
    return result


def errors(excinfo: pytest.ExceptionInfo[ValidationError]) -> str:
    return " | ".join(str(error["msg"]) for error in excinfo.value.errors())


def draft_with(motion: str, video_format: str, pillar: str, **fields: Any) -> TimelineDraft:
    return make_effect_draft(
        BOUNDS,
        lambda raw: clip(raw, 1).update(motion=motion, **fields),
        video_format=video_format,
        pillar=pillar,
    )


# ---------------------------------------------------------------- planner (schema, formats, prompt)


@pytest.mark.parametrize("motion", NEW_MOTIONS)
def test_a_new_motion_with_a_focus_is_refused(motion: str) -> None:
    video_format, pillar = FORMAT_FOR[motion]
    with pytest.raises(ValidationError) as excinfo:
        draft_with(motion, video_format, pillar, focus={"x": 0.2, "y": 0.8})
    assert "focus is only used with motion" in errors(excinfo)


@pytest.mark.parametrize("motion", NEW_MOTIONS)
def test_a_new_motion_without_a_focus_is_accepted_where_its_format_allows_it(motion: str) -> None:
    video_format, pillar = FORMAT_FOR[motion]
    draft = draft_with(motion, video_format, pillar)
    assert draft.timeline.tracks.video[1].motion == motion
    assert draft.timeline.tracks.video[1].focus is None


@pytest.mark.parametrize("motion", NEW_MOTIONS)
def test_a_new_motion_is_refused_by_a_format_that_does_not_declare_it(motion: str) -> None:
    video_format = next(key for key, fmt in FORMATS.items() if motion not in fmt.motions)
    pillar = FORMATS[video_format].pillars[0]
    with pytest.raises(ValidationError) as excinfo:
        make_effect_draft(
            BOUNDS,
            lambda raw: clip(raw, 0).update(motion=motion),
            pillar=pillar,
            video_format=video_format,
        )
    assert f"motion '{motion}' of scene" in errors(excinfo)


@pytest.mark.parametrize("key", sorted(BEFORE))
def test_each_format_keeps_its_motions_and_gains_exactly_the_new_ones(key: str) -> None:
    motions = FORMATS[key].motions
    assert motions == frozenset(BEFORE[key] | ADDED[key])
    assert BEFORE[key] <= motions


def test_every_motion_except_none_has_a_prompt_text() -> None:
    assert set(MOTION_TEXT) == set(MOTIONS) - {"none"}
    for motion in NEW_MOTIONS:
        assert MOTION_TEXT[motion].startswith(motion + " (")


def test_the_prompt_gives_the_rules_for_the_new_motions() -> None:
    # Task X6 moved these rules into the mood choices (pan/swing/shake) and the restraint rules
    # (shake twice, focus); the meaning is the same.
    assert (
        "pan_left, pan_right, pan_up, pan_down cho cảnh rộng (không gian quán, bàn tiệc dài) "
        "hoặc swing cho món đẹp và chậm"
    ) in EFFECT_RULES
    assert ("shake cho cú chạm mạnh, lúc đổ vào chảo nóng hoặc chữ nhấn của hook") in EFFECT_RULES
    assert "shake tối đa hai lần" in EFFECT_RULES
    assert "không dùng với pan, swing, shake" in EFFECT_RULES


# ---------------------------------------------------------------- renderer (filter maths)

SETTINGS = Settings(_env_file=None, render_fps=FPS)
LAYOUTER = TextLayouter(ApproxMeasure())


def evaluate(expression: str, on: int) -> float:
    """An FFmpeg expression of a motion window (W, H, on, min, max, clip, sin, cos, PI)
    evaluated in Python, at frame `on`."""

    def clip_(value: float, low: float, high: float) -> float:
        return max(low, min(high, value))

    scope = {
        "W": W,
        "H": H,
        "on": on,
        "min": min,
        "max": max,
        "clip": clip_,
        "sin": math.sin,
        "cos": math.cos,
        "PI": math.pi,
    }
    return float(eval(expression, {"__builtins__": {}}, scope))  # noqa: S307 - test-made numbers


def video_chain(draft: TimelineDraft) -> str:
    builder = FilterGraphBuilder(SETTINGS, LAYOUTER)
    assets = RenderAssets(
        clips={s: ClipAsset(Path("C:/data/source.mp4"), True) for s in BOUNDS}, font=FONT
    )
    plan = builder.build(draft, assets, ffmpeg="ffmpeg", output=Path("out.mp4"))
    return next(c for c in plan.filter_graph.split(";") if c.endswith("[v1]"))


def corners(chain: str) -> dict[str, str]:
    found = dict(re.findall(r"([xy][0-3])='([^']*)'", chain.split("perspective=")[1]))
    assert sorted(found) == ["x0", "x1", "x2", "x3", "y0", "y1", "y2", "y3"]
    return found


def last_frame(draft: TimelineDraft) -> int:
    return max(1, round(draft.timeline.tracks.video[1].duration_ms * FPS / 1000) - 1)


def centre(motion: str, last: int) -> tuple[str, str]:
    """The centre expressions the brief specifies for each pan (p goes 0 -> 1)."""
    half_w, half_h = f"W/2/{PAN_ZOOM:g}", f"H/2/{PAN_ZOOM:g}"
    p = f"on/{last}"
    if motion == "pan_right":
        return f"({half_w}+(W-2*{half_w})*{p})", "H/2"
    if motion == "pan_left":
        return f"(W-{half_w}-(W-2*{half_w})*{p})", "H/2"
    if motion == "pan_down":
        return "W/2", f"({half_h}+(H-2*{half_h})*{p})"
    return "W/2", f"(H-{half_h}-(H-2*{half_h})*{p})"  # pan_up


@pytest.mark.parametrize("motion", PANS)
def test_a_pan_moves_a_window_of_one_over_pan_zoom_across_the_frame(motion: str) -> None:
    video_format, pillar = FORMAT_FOR[motion]
    draft = draft_with(motion, video_format, pillar)
    last = last_frame(draft)
    chain = video_chain(draft)
    assert CROP in chain and chain.index(CROP) < chain.index("perspective=")
    cx, cy = centre(motion, last)
    half_w, half_h = f"W/2/{PAN_ZOOM:g}", f"H/2/{PAN_ZOOM:g}"
    assert corners(chain) == {
        "x0": f"{cx}-{half_w}",
        "x1": f"{cx}+{half_w}",
        "y0": f"{cy}-{half_h}",
        "y2": f"{cy}+{half_h}",
        "x2": f"{cx}-{half_w}",
        "x3": f"{cx}+{half_w}",
        "y1": f"{cy}-{half_h}",
        "y3": f"{cy}+{half_h}",
    }
    assert chain.endswith(
        f",perspective=x0='{cx}-{half_w}':y0='{cy}-{half_h}':x1='{cx}+{half_w}':y1='{cy}-{half_h}':"
        f"x2='{cx}-{half_w}':y2='{cy}+{half_h}':x3='{cx}+{half_w}':y3='{cy}+{half_h}':"
        "interpolation=cubic:eval=frame,setsar=1[v1]"
    )
    assert "zoompan" not in chain


@pytest.mark.parametrize("motion", PANS)
def test_a_pan_keeps_every_corner_on_the_frame_and_touches_its_edges(motion: str) -> None:
    video_format, pillar = FORMAT_FOR[motion]
    draft = draft_with(motion, video_format, pillar)
    last = last_frame(draft)
    values = corners(video_chain(draft))
    for on in (0, last // 2, last):
        at = {name: evaluate(expr, on) for name, expr in values.items()}
        for name, value in at.items():
            limit = W if name.startswith("x") else H
            assert -1e-6 <= value <= limit + 1e-6, (motion, on, name, value)
        if on == 0 and motion == "pan_right":
            assert at["x0"] == pytest.approx(0) and at["x1"] < W
        if on == last and motion == "pan_right":
            assert at["x1"] == pytest.approx(W) and at["x0"] > 0
        if on == 0 and motion == "pan_left":
            assert at["x1"] == pytest.approx(W) and at["x0"] > 0
        if on == last and motion == "pan_left":
            assert at["x0"] == pytest.approx(0) and at["x1"] < W
        if on == 0 and motion == "pan_down":
            assert at["y0"] == pytest.approx(0) and at["y2"] < H
        if on == last and motion == "pan_down":
            assert at["y2"] == pytest.approx(H) and at["y0"] > 0
        if on == 0 and motion == "pan_up":
            assert at["y2"] == pytest.approx(H) and at["y0"] > 0
        if on == last and motion == "pan_up":
            assert at["y0"] == pytest.approx(0) and at["y2"] < H
        # the window is 1/PAN_ZOOM of the frame in both directions, whichever way it travels
        assert at["x1"] - at["x0"] == pytest.approx(W / PAN_ZOOM)
        assert at["y2"] - at["y0"] == pytest.approx(H / PAN_ZOOM)


def test_shake_offsets_stay_on_the_frame_during_the_first_700_ms() -> None:
    draft = draft_with("shake", *FORMAT_FOR["shake"])
    frames = max(1, round(SHAKE_MS * FPS / 1000))
    assert frames == 21
    values = corners(video_chain(draft))
    for on in range(frames):
        at = {name: evaluate(expr, on) for name, expr in values.items()}
        for name, value in at.items():
            limit = W if name.startswith("x") else H
            assert -1e-6 <= value <= limit + 1e-6, (on, name, value)
    assert SHAKE_ZOOM == 1.07


def test_shake_is_still_at_the_centre_from_frame_21_on() -> None:
    draft = draft_with("shake", *FORMAT_FOR["shake"])
    values = corners(video_chain(draft))
    for on in (21, 22, 60, last_frame(draft)):
        assert evaluate(f"({values['x0']})+({values['x1']})", on) / 2 == pytest.approx(W / 2)
        assert evaluate(f"({values['y0']})+({values['y2']})", on) / 2 == pytest.approx(H / 2)
        assert evaluate(values["x0"], on) == pytest.approx(W / 2 - W / 2 / SHAKE_ZOOM)
        assert evaluate(values["y0"], on) == pytest.approx(H / 2 - H / 2 / SHAKE_ZOOM)


def test_swing_tilts_the_picture_between_plus_and_minus_four_degrees() -> None:
    draft = draft_with("swing", *FORMAT_FOR["swing"])
    chain = video_chain(draft)
    period = draft.timeline.tracks.video[1].duration_ms / 1000
    radians = SWING_DEGREES * math.pi / 180
    assert CROP in chain and chain.index(CROP) < chain.index("rotate=")
    assert chain.endswith(
        f",scale=trunc(iw*1.132/2)*2:trunc(ih*1.132/2)*2,"
        f"rotate=a='{radians:.6f}*sin(2*PI*t/{period:.3f})':ow=iw:oh=ih:c=black,"
        "crop=1080:1920,setsar=1[v1]"
    )
    assert "scale=trunc(iw*1.132/2)*2:trunc(ih*1.132/2)*2" in chain
    assert "rotate=a='0.069813*sin(2*PI*t/" in chain
    assert "crop=1080:1920" in chain
    assert "perspective" not in chain and "zoompan" not in chain


def test_swing_scale_leaves_no_corner_showing_at_the_tilt() -> None:
    tilt = math.radians(SWING_DEGREES)
    assert SWING_SCALE >= math.cos(tilt) + (H / W) * math.sin(tilt)
    assert SWING_SCALE == 1.132


def test_pans_show_a_window_of_1_over_1_point_3_of_the_frame() -> None:
    assert PAN_ZOOM == 1.3


def test_shake_window_stays_inside_the_frame_at_its_largest_offset() -> None:
    # the centre moves at most 0.03 of the frame away from the middle (x), the window is
    # 1/SHAKE_ZOOM of it: its edge stays on the frame
    assert 0.5 / SHAKE_ZOOM + 0.03 <= 0.5
