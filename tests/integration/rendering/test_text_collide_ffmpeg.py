"""Real FFmpeg draws two texts that were drawn over each other (T-collide): the renderer moves the
later one, so the picture is the one of a script that was apart from the start, and different
from the one where a person's texts stay where they are."""

from pathlib import Path
from typing import Any

from tests.helpers.timelines import make_draft
from tests.integration.rendering.test_annotations_ffmpeg import (
    ARROW,
    BOUNDS,
    assets_for,
    draft_for,
)
from tests.integration.rendering.test_text_look_ffmpeg import settings_for
from tests.integration.rendering.test_transitions_render import gray_frame, render

from vian_studio.planning.schemas import TimelineDraft

HOOK = {"text": "Mâm cơm này khiến bạn muốn tan làm sớm", "start_ms": 0, "end_ms": 2_000}


def colliding(**cta: Any) -> TimelineDraft:
    """The hook at the top and a text with an arrow at the top too, shown together."""
    draft = draft_for([ARROW], {"text": "Nhìn là thèm!", "position": "top", **cta})
    first = draft.timeline.tracks.text[0].model_copy(update=HOOK)
    draft.timeline.tracks.text[0] = first
    return draft


def test_the_later_text_is_drawn_apart_from_the_hook(
    tmp_path: Path, media_sources: list[Path]
) -> None:
    settings = settings_for(tmp_path, True)
    assets = assets_for(settings, media_sources)
    auto = tmp_path / "auto.mp4"
    plan = render(settings, colliding(), assets, tmp_path / "w1", auto)
    assert not [w for w in plan.warnings if "text_overlap" in w or "annotation" in w]
    by_hand = colliding(position="bottom")  # where the mover puts it: the middle is too near
    # the target of the arrow, which would then be too short to draw
    expected = tmp_path / "expected.mp4"
    render(settings, by_hand, assets, tmp_path / "w2", expected)
    assert gray_frame(auto, 450) == gray_frame(expected, 450)
    kept = tmp_path / "kept.mp4"  # a person's texts stay: drawn over each other
    draft = colliding()
    texts = [t.model_copy(update={"origin": "user"}) for t in draft.timeline.tracks.text]
    draft.timeline.tracks.text[:] = texts
    plan = render(settings, draft, assets, tmp_path / "w3", kept)
    assert [w for w in plan.warnings if w.startswith("text_overlap")]
    assert gray_frame(kept, 450) != gray_frame(auto, 450)


def test_a_script_without_a_collision_is_drawn_as_before(
    tmp_path: Path, media_sources: list[Path]
) -> None:
    settings = settings_for(tmp_path, True)
    assets = assets_for(settings, media_sources)
    apart = colliding(position="middle")
    plan = render(settings, apart, assets, tmp_path / "w", tmp_path / "a.mp4")
    assert not [w for w in plan.warnings if "text_overlap" in w]
    assert make_draft(BOUNDS) is not None  # the helpers still build a plain script
