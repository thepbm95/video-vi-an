"""Freeze and push (`freeze_push`): the tail of the clip holds one frame and pushes in to 130 % with
an ease-out; the clip keeps its planned slot (the stream is cut to the same length). A clip under
800 ms is drawn as `push_in` with a warning (never an error)."""

import re
from pathlib import Path
from typing import Any

import pytest
from tests.helpers.drawexpr import evaluate
from tests.helpers.planning import make_bounds
from tests.helpers.timelines import make_effect_draft

from vian_studio.config import Settings
from vian_studio.planning.schemas import TimelineDraft
from vian_studio.rendering.filtergraph import (
    FREEZE_MAX_MS,
    FREEZE_MIN_MS,
    FREEZE_PUSH_ZOOM,
    FREEZE_SHARE,
    ClipAsset,
    FfmpegPlan,
    FilterGraphBuilder,
    RenderAssets,
    RenderQuality,
    freeze_plan,
)
from vian_studio.rendering.subtitles import ApproxMeasure, TextLayouter

BOUNDS = make_bounds(20)
SOURCE = Path("C:/data/source.mp4")
FONT = Path("C:/Windows/Fonts/arial.ttf")
LAYOUTER = TextLayouter(ApproxMeasure())
FPS = 30
W, H = 1080, 1920


def clip(raw: dict[str, Any], index: int) -> dict[str, Any]:
    result: dict[str, Any] = raw["timeline"]["tracks"]["video"][index]
    return result


def draft_with(**fields: Any) -> TimelineDraft:
    """A story draft whose clip 1 has `fields`."""
    return make_effect_draft(
        BOUNDS,
        lambda raw: clip(raw, 1).update(motion="freeze_push", **fields),
        video_format="story",
    )


def build(draft: TimelineDraft, quality: RenderQuality = RenderQuality.REVIEW) -> FfmpegPlan:
    builder = FilterGraphBuilder(Settings(_env_file=None, render_fps=FPS), LAYOUTER)
    assets = RenderAssets(clips={s: ClipAsset(SOURCE, True) for s in BOUNDS}, font=FONT)
    return builder.build(draft, assets, quality=quality, ffmpeg="ffmpeg", output=Path("out.mp4"))


def chain(plan: FfmpegPlan, index: int = 1) -> str:
    return next(c for c in plan.filter_graph.split(";") if c.endswith(f"[v{index}]"))


def shortened(draft: TimelineDraft, duration_ms: int) -> TimelineDraft:
    """`draft` with clip 1 cut to `duration_ms` (the builder reads durations from the clips)."""
    copy = draft.model_copy(deep=True)
    video = copy.timeline.tracks.video
    video[1] = video[1].model_copy(update={"source_out_ms": video[1].source_in_ms + duration_ms})
    return copy


def planned(draft: TimelineDraft | None = None) -> int:
    """Clip 1's planned duration (ms) in the story draft."""
    return (draft or draft_with()).timeline.tracks.video[1].duration_ms


def corner(text: str, name: str, **variables: float) -> float:
    found = re.search(rf"{name}='([^']*)'", text.split("perspective=")[1])
    assert found, text
    return evaluate(found.group(1), **variables)


def test_constants() -> None:
    assert (FREEZE_PUSH_ZOOM, FREEZE_MAX_MS, FREEZE_SHARE, FREEZE_MIN_MS) == (1.3, 1400, 0.6, 480)


# ---------------------------------------------------------------- freeze_plan


@pytest.mark.parametrize(
    ("duration", "expected"),
    [
        (800, (10, 14)),  # d = 480 ms = 14 frames, held frame at (800 - 480) ms = frame 10
        (1200, (14, 22)),
        (2500, (33, 42)),  # d capped at 1400 ms
        (3000, (48, 42)),
        (799, None),  # 0.6 * 799 = 479 ms: under the minimum
        (700, None),
        (0, None),
    ],
)
def test_freeze_plan_holds_the_frame_where_the_tail_starts(
    duration: int, expected: tuple[int, int] | None
) -> None:
    assert freeze_plan(duration, FPS) == expected


def test_freeze_plan_follows_the_frame_rate() -> None:
    assert freeze_plan(2500, 24) == (round(1.1 * 24), round(1.4 * 24))


# ---------------------------------------------------------------- the graph


def test_the_clip_holds_one_frame_then_is_cut_back_to_its_slot() -> None:
    plan = build(draft_with())
    text = chain(plan)
    held, pushed = freeze_plan(planned(), FPS) or (0, 0)
    total = planned() * FPS // 1000
    assert f",loop=loop={total - held}:size=1:start={held + 1}," in text
    assert re.search(
        rf",loop=[^,]*,trim=duration={planned() / 1000:.3f},setpts=PTS-STARTPTS,perspective=", text
    )
    assert text.index("loop=") > text.index("trim=duration=")
    assert pushed == 42


def test_everything_before_the_motion_is_the_plain_clip_chain() -> None:
    fx = chain(build(draft_with()))
    plain_draft = make_effect_draft(
        BOUNDS, lambda raw: clip(raw, 1).update(motion="none"), video_format="story"
    )
    plain = chain(build(plain_draft))
    assert fx.startswith(plain.removesuffix("[v1]"))
    assert fx.endswith("setsar=1[v1]")


def test_the_zoom_is_exactly_one_until_the_held_frame_and_130_percent_after_the_push() -> None:
    text = chain(build(draft_with()))
    held, pushed = freeze_plan(planned(), FPS) or (0, 0)
    # `on` counts from 1 in FFmpeg's perspective: the frame index is on - 1
    for on in (1, 2, held, held + 1):
        assert corner(text, "x0", on=on, W=W, H=H) == 0
        assert corner(text, "y0", on=on, W=W, H=H) == 0
        assert corner(text, "x1", on=on, W=W, H=H) == W
    end = W / 2 - W / 2 / FREEZE_PUSH_ZOOM
    for on in (held + pushed + 1, held + pushed + 5):
        assert corner(text, "x0", on=on, W=W, H=H) == pytest.approx(end)
        assert corner(text, "x1", on=on, W=W, H=H) == pytest.approx(W - end)
    # the last frame of the slot is one frame short of the full push: practically there
    last = planned() * FPS // 1000
    assert corner(text, "x0", on=last, W=W, H=H) == pytest.approx(end, abs=0.05)


def test_the_push_is_an_ease_out_that_only_ever_goes_in() -> None:
    text = chain(build(draft_with()))
    held, pushed = freeze_plan(planned(), FPS) or (0, 0)
    lefts = [corner(text, "x0", on=on, W=W, H=H) for on in range(held + 1, held + pushed + 3)]
    assert lefts == sorted(lefts)
    half = lefts[pushed // 2] / lefts[-1]
    assert half > 0.8  # most of the travel is done by the half way point (ease-out cubic)


def test_a_focus_aims_the_push_and_keeps_the_window_inside_the_frame() -> None:
    text = chain(build(draft_with(focus={"x": 0.2, "y": 0.8})))
    held, pushed = freeze_plan(planned(), FPS) or (0, 0)
    for on in range(1, planned() * FPS // 1000 + 1):
        x0 = corner(text, "x0", on=on, W=W, H=H)
        x1 = corner(text, "x1", on=on, W=W, H=H)
        y0 = corner(text, "y0", on=on, W=W, H=H)
        y2 = corner(text, "y2", on=on, W=W, H=H)
        assert -1e-6 <= x0 < x1 <= W + 1e-6 and -1e-6 <= y0 < y2 <= H + 1e-6
    assert corner(text, "x0", on=planned() * FPS // 1000, W=W, H=H) == pytest.approx(
        0
    )  # aimed at the left edge
    assert corner(text, "y2", on=planned() * FPS // 1000, W=W, H=H) == pytest.approx(
        H
    )  # and the bottom
    assert corner(text, "x1", on=planned() * FPS // 1000, W=W, H=H) < W


def test_a_soft_transition_lengthens_the_clip_and_the_loop_covers_the_overlap() -> None:
    def edit(raw: dict[str, Any]) -> None:
        clip(raw, 1).update(motion="freeze_push", transition_out="dissolve")

    draft = make_effect_draft(BOUNDS, edit, video_format="story")
    plan = build(draft)
    text = chain(plan)
    length_ms = int(
        re.search(r"loop=[^,]*,trim=duration=(\d+\.\d+)", text).group(1).replace(".", "")
    )  # type: ignore[union-attr]
    assert length_ms > planned()  # the planned length plus the overlap
    held, _ = freeze_plan(planned(), FPS) or (0, 0)  # the push is planned on the PLANNED length
    assert f"loop=loop={round(length_ms * FPS / 1000) - held}:size=1:start={held + 1}" in text


def test_the_preview_uses_the_same_frames_and_the_same_zoom() -> None:
    review = chain(build(draft_with(), RenderQuality.REVIEW))
    preview = chain(build(draft_with(), RenderQuality.PREVIEW))
    assert re.search(r"loop=[^,]*", review).group(0) == re.search(r"loop=[^,]*", preview).group(0)  # type: ignore[union-attr]
    assert review.split("perspective=")[1] == preview.split("perspective=")[1]


def test_a_clip_too_short_to_freeze_is_drawn_as_push_in_with_a_warning() -> None:
    draft = shortened(draft_with(), 700)
    plan = build(draft)
    text = chain(plan)
    assert "loop=" not in text
    push_in = draft.model_copy(deep=True)
    video = push_in.timeline.tracks.video
    video[1] = video[1].model_copy(update={"motion": "push_in"})
    assert text == chain(build(push_in))
    found = [w for w in plan.warnings if w.startswith("motion_simplified:")]
    assert found == ["motion_simplified: clip 1 is too short to freeze; drawn as push_in"]


def test_an_800_ms_clip_still_freezes_and_has_no_warning() -> None:
    plan = build(shortened(draft_with(), 800))
    assert "loop=" in chain(plan)
    assert not [w for w in plan.warnings if w.startswith("motion_simplified:")]


def test_the_other_motions_are_untouched() -> None:
    plain = make_effect_draft(
        BOUNDS, lambda raw: clip(raw, 1).update(motion="zoom_in"), video_format="story"
    )
    assert "loop=" not in build(plain).filter_graph
