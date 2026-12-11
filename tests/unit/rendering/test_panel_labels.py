"""Panel labels never cover the on-screen text of their clip: each label takes the top of its
panel, else the bottom, else it is left out of the picture with a warning (the render never
fails). One pure function decides; the renderer and the render validator both use it."""

from pathlib import Path
from typing import Any

import pytest
from sqlalchemy.orm import Session, sessionmaker
from tests.helpers.brand import seed_snapshot
from tests.helpers.planning import dish_claims, make_bounds
from tests.helpers.render_seed import Library, seed_library
from tests.helpers.scenes import make_factory, make_settings
from tests.helpers.timelines import make_effect_draft

from vian_studio.brand.evidence import EvidenceResolver
from vian_studio.config import Settings
from vian_studio.planning.schemas import Timeline, TimelineDraft
from vian_studio.rendering.filtergraph import (
    ClipAsset,
    FilterGraphBuilder,
    PanelLabel,
    RenderAssets,
    place_panel_labels,
)
from vian_studio.rendering.subtitles import (
    BOX_PADDING,
    REF_HEIGHT,
    SAFE_ZONE,
    ApproxMeasure,
    TextLayout,
    TextLayouter,
    panel_label_top,
)
from vian_studio.rendering.validator import TimelineValidator

LAYOUTER = TextLayouter(ApproxMeasure())
DISSOLVE_MS = 300
SOURCE = Path("C:/data/source.mp4")
FONT = Path("C:/Windows/Fonts/arial.ttf")


def clip(raw: dict[str, Any], index: int) -> dict[str, Any]:
    result: dict[str, Any] = raw["timeline"]["tracks"]["video"][index]
    return result


def panel(raw: dict[str, Any], index: int, start_ms: int, scene: str, label: str | None) -> Any:
    video = clip(raw, index)
    item: dict[str, Any] = {
        "scene_id": scene,
        "source_in_ms": start_ms,
        "source_out_ms": start_ms + video["source_out_ms"] - video["source_in_ms"],
    }
    if label is not None:
        item["label"] = label
    return item


def top3_split3(ids: list[str], starts: dict[str, int]) -> Any:
    """The spec example: top3 whose last clip (with the CTA on screen) shows three dishes."""

    def edit(raw: dict[str, Any]) -> None:
        clip(raw, 6).update(
            layout="split3",
            label="Món 1",
            panels=[
                panel(raw, 6, starts[ids[10]], ids[10], "Món 2"),
                panel(raw, 6, starts[ids[11]], ids[11], "Món 3"),
            ],
        )

    return edit


def split2_at(index: int, ids: list[str], starts: dict[str, int], *, middle: bool) -> Any:
    def edit(raw: dict[str, Any]) -> None:
        video = clip(raw, index)
        video.update(
            layout="split2",
            label="Cận cảnh",
            panels=[panel(raw, index, starts[ids[10]], ids[10], "Mâm cơm")],
        )
        if middle:
            start = video["timeline_in_ms"]
            length = video["source_out_ms"] - video["source_in_ms"]
            raw["timeline"]["tracks"]["text"].insert(
                1,
                {
                    "text": "Thơm lừng",
                    "start_ms": start,
                    "end_ms": start + length,
                    "style": "body",
                    "position": "middle",
                },
            )

    return edit


def boxes_on_screen(timeline: Timeline, index: int) -> list[TextLayout]:
    start = sum(c.duration_ms for c in timeline.tracks.video[:index])
    end = start + timeline.tracks.video[index].duration_ms
    return [
        LAYOUTER.layout(o.text, o.style, o.position)
        for o in timeline.tracks.text
        if o.start_ms < end and start < o.end_ms
    ]


def intersects(a: TextLayout, b: TextLayout) -> bool:
    return (
        a.top < b.top + b.height
        and b.top < a.top + a.height
        and a.left < b.left + b.width
        and b.left < a.left + a.width
    )


def cell(number: int, rows: int) -> tuple[int, int]:
    height = REF_HEIGHT // rows
    return number * height, (number + 1) * height


def assert_clear(timeline: Timeline, labels: tuple[PanelLabel, ...]) -> None:
    for label in labels:
        if label.layout is None:
            continue
        rows = 1 + len(timeline.tracks.video[label.clip].panels)
        top, bottom = cell(label.panel, rows)
        box = label.layout
        assert box.fits and top <= box.top and box.top + box.height <= bottom
        assert box.top >= SAFE_ZONE.top and box.top + box.height <= REF_HEIGHT - SAFE_ZONE.bottom
        for other in boxes_on_screen(timeline, label.clip):
            assert not intersects(box, other), (label, other)


# ------------------------------------------------------------------ the pure decision
BOUNDS = make_bounds(20)
IDS = list(BOUNDS)
STARTS = {scene: bounds.start_ms for scene, bounds in BOUNDS.items()}
TOP3_CLAIMS = dish_claims([(IDS[1], "Cá kho tộ"), (IDS[3], "Thịt kho tàu"), (IDS[5], "Canh chua")])


def spec_example() -> TimelineDraft:
    return make_effect_draft(
        BOUNDS, top3_split3(IDS, STARTS), video_format="top3", claims=TOP3_CLAIMS
    )


def test_spec_example_labels_never_cover_the_cta() -> None:
    timeline = spec_example().timeline
    labels = place_panel_labels(timeline, LAYOUTER, DISSOLVE_MS)
    assert [(label.clip, label.panel, label.text) for label in labels] == [
        (6, 0, "Món 1"),
        (6, 1, "Món 2"),
        (6, 2, "Món 3"),
    ]
    assert_clear(timeline, labels)
    first, second, third = labels
    assert first.layout is not None and first.layout.top == panel_label_top(0, 3)
    assert second.layout is not None and second.layout.top == panel_label_top(1, 3)
    # the bottom third holds the CTA (1292-1400) in its whole safe part: no room, left out
    assert third.layout is None and "on-screen text" in third.reason


def test_a_label_under_the_hook_moves_to_the_bottom_of_its_panel() -> None:
    timeline = make_effect_draft(BOUNDS, split2_at(0, IDS, STARTS, middle=False)).timeline
    labels = place_panel_labels(timeline, LAYOUTER, DISSOLVE_MS)
    assert_clear(timeline, labels)
    hook = labels[0]
    assert hook.layout is not None
    assert hook.layout.top + hook.layout.height == REF_HEIGHT // 2 - 24  # bottom of panel 0
    lower = labels[1]
    assert lower.layout is not None and lower.layout.top == panel_label_top(1, 2)


def test_a_label_over_middle_text_moves_to_the_bottom_of_its_panel() -> None:
    timeline = make_effect_draft(BOUNDS, split2_at(2, IDS, STARTS, middle=True)).timeline
    assert timeline.tracks.text[1].position == "middle"
    labels = place_panel_labels(timeline, LAYOUTER, DISSOLVE_MS)
    assert_clear(timeline, labels)
    top, lower = labels
    assert top.layout is not None and top.layout.top == panel_label_top(0, 2)
    assert lower.layout is not None
    assert lower.layout.top + lower.layout.height == REF_HEIGHT - SAFE_ZONE.bottom - 24


def test_a_label_with_no_free_place_is_dropped_and_the_render_still_builds() -> None:
    draft = spec_example()
    builder = FilterGraphBuilder(Settings(_env_file=None, render_fps=30), LAYOUTER)
    assets = RenderAssets(clips={s: ClipAsset(SOURCE, True) for s in BOUNDS}, font=FONT)
    plan = builder.build(draft, assets, ffmpeg="ffmpeg", output=Path("out.mp4"))
    names = [f.name for f in plan.staged if f.name.startswith("label_06_")]
    assert names == ["label_06_0.txt", "label_06_1.txt"]  # "Món 3" is not drawn
    labels = place_panel_labels(draft.timeline, LAYOUTER, DISSOLVE_MS)
    for label in labels[:2]:
        assert label.layout is not None
        assert f":y={round(label.layout.top + BOX_PADDING)}" in plan.filter_graph
    dropped = [w for w in plan.warnings if w.startswith("panel_label_dropped")]
    assert dropped == [f"panel_label_dropped: {labels[2].warning}"]
    assert "Món 3" in labels[2].warning


# ------------------------------------------------------------------ the validator agrees
@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return make_settings(tmp_path)


@pytest.fixture
def factory(settings: Settings) -> sessionmaker[Session]:
    return make_factory(settings)


def test_the_validator_warns_about_exactly_the_labels_the_renderer_drops(
    settings: Settings, factory: sessionmaker[Session]
) -> None:
    library: Library = seed_library(settings, factory, scenes=12)
    seed_snapshot(factory, [("Món không xuất hiện trong video", [])])
    ids = library.scene_ids
    starts = {scene: bounds.start_ms for scene, bounds in library.bounds.items()}
    claims = dish_claims([(ids[1], "Cá kho tộ"), (ids[3], "Thịt kho tàu"), (ids[5], "Canh chua")])
    draft = make_effect_draft(
        library.bounds, top3_split3(ids, starts), video_format="top3", claims=claims
    )
    validator = TimelineValidator(settings, factory, EvidenceResolver(settings, factory), LAYOUTER)
    report = validator.validate(draft)
    warned = [issue for issue in report.warnings if issue.code == "panel_label_dropped"]
    expected = [
        label
        for label in place_panel_labels(draft.timeline, LAYOUTER, settings.render_dissolve_ms)
        if label.layout is None
    ]
    assert len(expected) == 1
    assert [(issue.message, issue.path) for issue in warned] == [
        (label.warning, label.path) for label in expected
    ]
    assert expected[0].path == "tracks.video[6].panels[1].label"
    assert "panel_label_dropped" not in {issue.code for issue in report.errors}
