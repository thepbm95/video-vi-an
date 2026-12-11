"""Real FFmpeg draws placed effects (G5): a sticker and the big numeral of a 2 s clip, each where
its placement puts it (a patch of the picture changes there, and in the effect's usual place it
does not)."""

from pathlib import Path

from tests.integration.rendering.test_text_look_ffmpeg import (
    BOUNDS,
    H,
    W,
    settings_for,
    two_seconds,
)
from tests.integration.rendering.test_transitions_render import gray_frame, render

from vian_studio.planning.schemas import Placement, TimelineDraft
from vian_studio.rendering.filtergraph import ClipAsset, RenderAssets
from vian_studio.rendering.subtitles import find_font


def with_effects(**effects: object) -> TimelineDraft:
    draft = two_seconds([])
    clip = draft.timeline.tracks.video[0]
    draft.timeline.tracks.video[0] = clip.model_copy(update=effects)
    return draft


def patch(a: bytes, b: bytes, cx: float, cy: float, half: int = 4) -> float:
    """Mean grey difference between `a` and `b` in a square round (cx, cy) (fractions)."""
    x, y = round(cx * W), round(cy * H)
    rows = range(max(0, y - half), min(H, y + half + 1))
    cols = range(max(0, x - half), min(W, x + half + 1))
    values = [abs(a[r * W + c] - b[r * W + c]) for r in rows for c in cols]
    return sum(values) / len(values)


def test_a_placed_sticker_and_a_placed_numeral_are_drawn_where_they_were_put(
    tmp_path: Path, media_sources: list[Path]
) -> None:
    settings = settings_for(tmp_path, False)
    inputs = RenderAssets(
        clips={s: ClipAsset(media_sources[0], True) for s in BOUNDS}, font=find_font(settings)
    )
    bare = tmp_path / "bare.mp4"
    render(settings, with_effects(), inputs, tmp_path / "work_bare", bare)
    placed = with_effects(
        sticker="yum",
        numeral=2,
        placements={
            "sticker": Placement(x=0.3, y=0.45, scale=1.0, rotation=-10),
            "numeral": Placement(x=0.7, y=0.3, scale=0.5, rotation=15),
        },
    )
    default = with_effects(sticker="yum")
    out, usual = tmp_path / "placed.mp4", tmp_path / "default.mp4"
    plan = render(settings, placed, inputs, tmp_path / "work_placed", out)
    assert plan.expected_duration_ms == 2_000 and not plan.warnings
    render(settings, default, inputs, tmp_path / "work_default", usual)

    # the sticker (it is up from 0.7 s to 2 s): at 30 % x 45 % of the frame, not in the corner
    now, was, corner = gray_frame(out, 1_700), gray_frame(bare, 1_700), gray_frame(usual, 1_700)
    assert patch(now, was, 0.3, 0.45) > 6
    assert patch(now, was, 0.7, 0.645) < 2  # the usual bottom right is left alone
    assert patch(corner, was, 0.7, 0.645) > 6  # ... which is where it would have been
    # the numeral (up from 0 to 1.2 s): its digit at 70 % x 30 %, none in the middle of the zone
    early, none = gray_frame(out, 400), gray_frame(bare, 400)
    assert patch(early, none, 0.7, 0.3, half=3) > 6
    assert patch(early, none, 0.5, 0.52, half=3) < 3
