"""Real FFmpeg draws text looks (`render_text_looks`): two overlays as PNG pictures (one turned
15 degrees by its placement), a 2 s clip of the planned length, the pictures where the text is."""

from pathlib import Path
from typing import Any

import pytest
from tests.helpers.planning import make_bounds
from tests.helpers.timelines import make_draft
from tests.integration.rendering.test_transitions_render import FRAME_MS, gray_frame, render

from vian_studio.config import Settings
from vian_studio.media.ffmpeg import resolve_tools
from vian_studio.media.probe import MediaProbe
from vian_studio.planning.schemas import Placement, TimelineDraft
from vian_studio.rendering.filtergraph import ClipAsset, RenderAssets
from vian_studio.rendering.subtitles import find_font

BOUNDS = make_bounds(12, start_ms=1_000, length_ms=6_000)
W, H = 54, 96  # gray_frame size


def settings_for(tmp_path: Path, looks: bool) -> Settings:
    settings = Settings(
        _env_file=None, data_root=tmp_path / "data", render_fps=30, render_text_looks=looks
    )
    if find_font(settings) is None:
        pytest.skip("no system font with Vietnamese support")
    return settings


def two_seconds(texts: list[dict[str, Any]]) -> TimelineDraft:
    """The first clip only, cut to 2 s, with `texts` (fields over the hook and the cta)."""
    draft = make_draft(BOUNDS).model_copy(deep=True)
    first = draft.timeline.tracks.video[0]
    clip = first.model_copy(update={"source_out_ms": first.source_in_ms + 2_000})
    hook, cta = draft.timeline.tracks.text
    draft.timeline.tracks.video[:] = [clip]
    draft.timeline.tracks.text[:] = [
        base.model_copy(update=update) for base, update in zip((hook, cta), texts, strict=False)
    ]
    return draft


def difference(a: bytes, b: bytes, top: float, bottom: float) -> float:
    lo, hi = int(top * H) * W, int(bottom * H) * W
    return sum(abs(x - y) for x, y in zip(a[lo:hi], b[lo:hi], strict=True)) / (hi - lo)


def test_two_looks_one_turned_render_for_the_planned_two_seconds(
    tmp_path: Path, media_sources: list[Path]
) -> None:
    looks = [
        {"look": "1", "animation": "pop", "start_ms": 0, "end_ms": 2_000},
        {
            "look": "7",
            "animation": "fade",
            "style": "body",
            "start_ms": 300,
            "end_ms": 2_000,
            "placement": Placement(x=0.5, y=0.62, rotation=15),
        },
    ]
    settings = settings_for(tmp_path, True)
    inputs = RenderAssets(
        clips={s: ClipAsset(media_sources[0], True) for s in BOUNDS}, font=find_font(settings)
    )
    output = tmp_path / "looks.mp4"
    plan = render(settings, two_seconds(looks), inputs, tmp_path / "work", output)
    assert plan.expected_duration_ms == 2_000
    assert len([s for s in plan.staged if s.name.startswith("look_")]) == 2
    assert "[lk0]" in plan.filter_graph and "[lk1]" in plan.filter_graph
    info = MediaProbe(resolve_tools(settings)).probe(output)
    assert abs(info.duration_ms - 2_000) <= FRAME_MS + 1

    bare = tmp_path / "bare.mp4"
    empty = two_seconds([])
    render(settings_for(tmp_path, False), empty, inputs, tmp_path / "work_bare", bare)
    at = gray_frame(output, 1_200), gray_frame(bare, 1_200)
    hook = plan.layouts[0]
    turned = plan.layouts[1]
    elsewhere = difference(*at, 0.9, 1.0)  # no text there: encoding noise only
    assert difference(*at, hook.top / 1920, (hook.top + hook.height) / 1920) > elsewhere + 3
    assert difference(*at, turned.top / 1920, (turned.top + turned.height) / 1920) > elsewhere + 3
