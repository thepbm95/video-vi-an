"""Real FFmpeg draws the text looks that move by themselves (T11e): every one of them is accepted
by ffmpeg, keeps the planned two seconds, and has put its picture where the text is by the time its
motion is over; a wipe's geq runs only inside its window (the picture is whole after it)."""

from pathlib import Path
from typing import Any

import pytest
from tests.helpers.planning import dish_claims, make_bounds
from tests.helpers.timelines import make_effect_draft
from tests.integration.rendering.test_text_look_ffmpeg import difference, settings_for, two_seconds
from tests.integration.rendering.test_transitions_render import FRAME_MS, gray_frame, render

from vian_studio.media.ffmpeg import resolve_tools
from vian_studio.media.probe import MediaProbe
from vian_studio.rendering.filtergraph import ClipAsset, RenderAssets
from vian_studio.rendering.subtitles import find_font
from vian_studio.rendering.text_looks import MORE_LOOKS

BOUNDS = make_bounds(12, start_ms=1_000, length_ms=6_000)
TEXTS = {"30": "3 món phải thử", "25": "tuyệt vời", "23": "Phiếu gọi món"}
GENERIC = "Nóng hổi vừa thổi vừa ăn"
LABELS = ("16b", "16c")


def assets_for(settings: Any, media: list[Path]) -> RenderAssets:
    return RenderAssets(
        clips={s: ClipAsset(media[0], True) for s in BOUNDS}, font=find_font(settings)
    )


@pytest.mark.parametrize("look", [look for look in MORE_LOOKS if look not in LABELS])
def test_a_look_with_its_own_motion_renders_two_seconds_and_shows_its_picture(
    look: str, tmp_path: Path, media_sources: list[Path]
) -> None:
    settings = settings_for(tmp_path, True)
    text = TEXTS.get(look, GENERIC)
    draft = two_seconds([{"look": look, "text": text, "start_ms": 0, "end_ms": 2_000}])
    output = tmp_path / f"look_{look}.mp4"
    plan = render(settings, draft, assets_for(settings, media_sources), tmp_path / "work", output)
    assert not [w for w in plan.warnings if w.startswith(("text_look_skipped", "look_cost"))]
    assert plan.expected_duration_ms == 2_000
    info = MediaProbe(resolve_tools(settings)).probe(output)
    assert abs(info.duration_ms - 2_000) <= FRAME_MS + 1

    bare = tmp_path / "bare.mp4"
    render(
        settings_for(tmp_path, False),
        two_seconds([]),
        assets_for(settings, media_sources),
        tmp_path / "w2",
        bare,
    )
    at = gray_frame(output, 1_700), gray_frame(bare, 1_700)  # the motion is over by then
    box = plan.layouts[0]
    elsewhere = difference(*at, 0.9, 1.0)
    assert difference(*at, box.top / 1920, (box.top + box.height) / 1920) > elsewhere + 1.5


@pytest.mark.parametrize("look", LABELS)
def test_a_label_over_a_verified_dish_renders(
    look: str, tmp_path: Path, media_sources: list[Path]
) -> None:
    settings = settings_for(tmp_path, True)

    def edit(raw: dict[str, Any]) -> None:
        video = raw["timeline"]["tracks"]["video"][0]
        video["source_out_ms"] = video["source_in_ms"] + 2_000

    draft = make_effect_draft(BOUNDS, edit, claims=dish_claims([("scene-1", "Cá kho tộ")]))
    draft = draft.model_copy(deep=True)
    draft.timeline.tracks.video[:] = draft.timeline.tracks.video[:1]
    draft.timeline.tracks.text[:] = [
        draft.timeline.tracks.text[0].model_copy(
            update={"look": look, "text": "Món mới", "start_ms": 0, "end_ms": 2_000}
        )
    ]
    output = tmp_path / f"label_{look}.mp4"
    plan = render(settings, draft, assets_for(settings, media_sources), tmp_path / "work", output)
    assert not [w for w in plan.warnings if "skipped" in w]
    assert any(s.name.startswith("look_") for s in plan.staged)
    assert (
        abs(MediaProbe(resolve_tools(settings)).probe(output).duration_ms - 2_000) <= FRAME_MS + 1
    )


def test_the_geq_of_a_wipe_is_only_in_the_window_and_a_dark_picture_comes_whole_after_it(
    tmp_path: Path, media_sources: list[Path]
) -> None:
    settings = settings_for(tmp_path, True)
    draft = two_seconds([{"look": "11", "text": GENERIC, "start_ms": 0, "end_ms": 2_000}])
    output = tmp_path / "wipe.mp4"
    plan = render(settings, draft, assets_for(settings, media_sources), tmp_path / "work", output)
    geq = [c for c in plan.filter_graph.split(";") if "geq=" in c]
    assert len(geq) == 1 and "trim=start=0.150:duration=0.900" in geq[0]
    bare = tmp_path / "bare.mp4"
    render(
        settings_for(tmp_path, False),
        two_seconds([]),
        assets_for(settings, media_sources),
        tmp_path / "w2",
        bare,
    )
    box = plan.layouts[0]
    top, bottom = box.top / 1920, (box.top + box.height) / 1920
    early = difference(gray_frame(output, 250), gray_frame(bare, 250), top, bottom)
    late = difference(gray_frame(output, 1_700), gray_frame(bare, 1_700), top, bottom)
    assert late > early  # more of the picture is there at the end of the wipe than at its start
