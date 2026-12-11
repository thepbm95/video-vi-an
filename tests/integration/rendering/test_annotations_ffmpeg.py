"""Real FFmpeg draws a ring and an arrow over a clip (T11g): the video keeps its planned length, the
ring is drawn on (little of it at the start, all of it at the end) and goes off with the clip."""

from pathlib import Path
from typing import Any

from tests.helpers.planning import make_bounds
from tests.helpers.timelines import make_draft
from tests.integration.rendering.test_text_look_ffmpeg import difference, settings_for
from tests.integration.rendering.test_transitions_render import FRAME_MS, gray_frame, render

from vian_studio.media.ffmpeg import resolve_tools
from vian_studio.media.probe import MediaProbe
from vian_studio.planning.schemas import Annotation, TimelineDraft
from vian_studio.rendering.annotations import draw_annotation, resolve
from vian_studio.rendering.filtergraph import ClipAsset, RenderAssets
from vian_studio.rendering.subtitles import find_font

BOUNDS = make_bounds(12, start_ms=1_000, length_ms=6_000)
RING = {"kind": "ring", "placement": {"x": 0.5, "y": 0.5, "rotation": -14}, "aspect": 1.5}
ARROW = {
    "kind": "arrow",
    "text_ref": 1,
    "placement": {"x": 0.5, "y": 0.5},
    "target": {"x": 0.45, "y": 0.55},
}


def draft_for(
    annotations: list[dict[str, Any]], text: dict[str, Any] | None = None
) -> TimelineDraft:
    """One clip of 2.5 s with `annotations`; text 1 is the cta (placed at the top for the arrow)."""
    draft = make_draft(BOUNDS).model_copy(deep=True)
    first = draft.timeline.tracks.video[0]
    clip = first.model_copy(
        update={
            "source_out_ms": first.source_in_ms + 2_500,
            "annotations": [Annotation.model_validate(a) for a in annotations],
        }
    )
    hook, cta = draft.timeline.tracks.text
    draft.timeline.tracks.video[:] = [clip]
    draft.timeline.tracks.text[:] = [
        hook.model_copy(update={"end_ms": 2_000}),
        cta.model_copy(
            update={"start_ms": 300, "end_ms": 2_500, "position": "top", **(text or {})}
        ),
    ]
    return draft


def assets_for(settings: Any, media: list[Path]) -> RenderAssets:
    return RenderAssets(
        clips={s: ClipAsset(media[0], True) for s in BOUNDS}, font=find_font(settings)
    )


def test_a_ring_is_drawn_on_and_the_video_keeps_its_length(
    tmp_path: Path, media_sources: list[Path]
) -> None:
    settings = settings_for(tmp_path, True)
    output = tmp_path / "ring.mp4"
    plan = render(
        settings, draft_for([RING]), assets_for(settings, media_sources), tmp_path / "w", output
    )
    assert not [w for w in plan.warnings if "annotation" in w]
    assert (
        abs(MediaProbe(resolve_tools(settings)).probe(output).duration_ms - 2_500) <= FRAME_MS + 1
    )
    bare = tmp_path / "bare.mp4"
    render(
        settings,
        draft_for([]),
        assets_for(settings, media_sources),
        tmp_path / "w2",
        bare,
    )
    spec = resolve(Annotation.model_validate(RING), None)
    assert not isinstance(spec, str)
    ink = draw_annotation(spec).ink
    top, bottom = ink[1] / 1920, ink[3] / 1920
    early = difference(gray_frame(output, 100), gray_frame(bare, 100), top, bottom)
    mid = difference(gray_frame(output, 600), gray_frame(bare, 600), top, bottom)
    late = difference(gray_frame(output, 1_700), gray_frame(bare, 1_700), top, bottom)
    assert early < mid < late  # the ring is drawn on over the first second
    gone = difference(gray_frame(output, 2_400), gray_frame(bare, 2_400), top, bottom)
    assert gone < late  # and fades with the clip


def test_an_arrow_from_a_text_to_the_dish_renders(
    tmp_path: Path, media_sources: list[Path]
) -> None:
    settings = settings_for(tmp_path, True)
    output = tmp_path / "arrow.mp4"
    plan = render(
        settings, draft_for([ARROW]), assets_for(settings, media_sources), tmp_path / "w", output
    )
    assert not [w for w in plan.warnings if "annotation" in w]
    assert any(s.name == "annotation_00_0.png" for s in plan.staged)
    assert (
        abs(MediaProbe(resolve_tools(settings)).probe(output).duration_ms - 2_500) <= FRAME_MS + 1
    )
