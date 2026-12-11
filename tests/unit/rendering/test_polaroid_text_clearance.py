"""Layout `polaroid`: the cards keep clear of the text that is on screen while their clip is.

The cards are laid out in the room the text leaves (moved and, where needed, a little smaller and
closer together); with no text on the clip they stay exactly where they always were. When text
above AND below leaves too little room the cards keep the best layout and `polaroid_over_text` is
warned, by the renderer and the validator alike."""

from pathlib import Path
from typing import Any

import pytest
from tests.helpers.brand import seed_snapshot
from tests.helpers.render_seed import seed_library
from tests.helpers.scenes import make_factory, make_settings
from tests.helpers.timelines import make_effect_draft
from tests.unit.rendering.test_collage_layouts import LAYOUTER, clip
from tests.unit.rendering.test_pip_layout import DISSOLVE_MS, build, text, video_chain
from tests.unit.rendering.test_polaroid_layout import polaroid_draft

from vian_studio.brand.evidence import EvidenceResolver
from vian_studio.planning.schemas import TimelineDraft
from vian_studio.rendering.collage import (
    CARD_DROP,
    POLAROID_ANGLES,
    card_bounds,
    polaroid_cards,
)
from vian_studio.rendering.filtergraph import RenderQuality, place_polaroids
from vian_studio.rendering.subtitles import REF_HEIGHT, REF_WIDTH, SAFE_ZONE
from vian_studio.rendering.validator import TimelineValidator

HOOKS = {
    1: "Giòn tan lắm",
    2: "Mâm cơm này khiến bạn muốn tan làm",
    3: "Mâm cơm này khiến bạn muốn tan làm sớm ngay",
    4: "Mâm cơm này khiến bạn muốn tan làm sớm ngay hôm nay nhé",
}
BODIES = {1: "Nem rán giòn tan", 3: "Mâm cơm này khiến bạn muốn tan làm sớm ngay hôm nay nhé"}
CLIP_WINDOW = (6000, 11000)  # clip 2 of the story plan


def placed_cards(draft: TimelineDraft) -> Any:
    (placed,) = place_polaroids(draft.timeline, LAYOUTER, DISSOLVE_MS)
    return placed


def text_boxes(draft: TimelineDraft) -> list[Any]:
    return [
        LAYOUTER.layout(o.text, o.style, o.position)
        for o in draft.timeline.tracks.text
        if o.start_ms < CLIP_WINDOW[1] and CLIP_WINDOW[0] < o.end_ms
    ]


def meets(box: Any, layout: Any, rise: int = 0) -> bool:
    """Independent check: the rotated card (raised by `rise`, its entrance) meets the text box."""
    return (
        box.y - rise < layout.top + layout.height
        and layout.top < box.y + box.h
        and box.x < layout.left + layout.width
        and layout.left < box.x + box.w
    )


def check_layout(draft: TimelineDraft, count: int, floor: float = 0.75) -> None:
    placed = placed_cards(draft)
    assert placed.over_text is False
    assert [c.angle for c in placed.cards] == list(POLAROID_ANGLES[:count])
    boxes = [card_bounds(c) for c in placed.cards]
    for box in boxes:
        assert SAFE_ZONE.left <= box.x and box.x + box.w <= REF_WIDTH - SAFE_ZONE.right
        assert SAFE_ZONE.top <= box.y and box.y + box.h <= REF_HEIGHT - SAFE_ZONE.bottom
        for layout in text_boxes(draft):
            assert not meets(box, layout, CARD_DROP), (box, layout)  # not even while it drops in
    for upper, lower in zip(boxes, boxes[1:], strict=False):
        width = min(upper.x + upper.w, lower.x + lower.w) - max(upper.x, lower.x)
        height = min(upper.y + upper.h, lower.y + lower.h) - max(upper.y, lower.y)
        assert max(0, width) * max(0, height) <= 0.12 * upper.w * upper.h
    for card, original in zip(placed.cards, polaroid_cards(count), strict=True):
        assert card.inner_w >= floor * original.inner_w, (card, original)  # still a readable photo
        assert card.inner_h >= floor * original.inner_h, (card, original)
        assert card.inner_w % 2 == 0 and card.inner_h % 2 == 0


@pytest.mark.parametrize("count", [2, 3])
@pytest.mark.parametrize("lines", [1, 2, 3])
def test_the_cards_sit_below_a_hook_at_the_top_whatever_its_height(count: int, lines: int) -> None:
    texts = [text(6500, 9000, "hook_primary", HOOKS[lines], "top")]
    draft = polaroid_draft(count, texts=texts)
    assert len(text_boxes(draft)[0].lines) == lines  # the premise
    # three cards under a three-line hook are the tightest case: photos 70 % of the usual size
    check_layout(draft, count, 0.70 if (count, lines) == (3, 3) else 0.75)


@pytest.mark.parametrize("count", [2, 3])
@pytest.mark.parametrize("lines", [1, 3])
@pytest.mark.parametrize("style", ["body", "cta"])
def test_the_cards_sit_above_a_text_at_the_bottom(count: int, lines: int, style: str) -> None:
    texts = [text(6500, 9000, style, BODIES[lines], None)]
    draft = polaroid_draft(count, texts=texts)
    assert len(text_boxes(draft)[0].lines) == lines
    check_layout(draft, count)


@pytest.mark.parametrize("count", [2, 3])
def test_text_that_is_not_on_screen_while_the_clip_is_leaves_the_layout_as_it_was(
    count: int,
) -> None:
    texts = [text(1000, 5900, "hook_primary", HOOKS[4], "top")]
    placed = placed_cards(polaroid_draft(count, texts=texts))
    assert placed.cards == polaroid_cards(count) and placed.over_text is False


@pytest.mark.parametrize("count", [2, 3])
def test_without_text_on_the_clip_the_graph_is_exactly_the_one_the_cards_alone_give(
    count: int,
) -> None:
    far = polaroid_draft(count, texts=[text(1000, 5900, "hook_primary", HOOKS[4], "top")])
    none = polaroid_draft(count)
    cards = [c for c in build(none).filter_graph.split(";") if c.startswith("[v2")]
    assert cards == [c for c in build(far).filter_graph.split(";") if c.startswith("[v2")]
    assert placed_cards(none).cards == polaroid_cards(count)
    for number, card in enumerate(polaroid_cards(count), 1):
        assert any(f"x='{card.x}-overlay_w/2'" in c and f"[v2k{number}]" in c for c in cards)


@pytest.mark.parametrize("count", [2, 3])
def test_the_renderer_draws_the_cards_where_the_placement_put_them(count: int) -> None:
    texts = [text(6500, 9000, "hook_primary", HOOKS[2], "top")]
    draft = polaroid_draft(count, texts=texts)
    placed = placed_cards(draft)
    assert placed.cards != polaroid_cards(count)
    plan = build(draft)
    for number, card in enumerate(placed.cards, 1):
        assert f"crop={card.inner_w}:{card.inner_h}" in video_chain(plan, f"v2p{number}")
        assert any(
            f"x='{card.x}-overlay_w/2'" in c and f"y='{card.y}-overlay_h/2-" in c
            for c in plan.filter_graph.split(";")
            if c.startswith(f"[v2o{number - 1}][v2k{number}]") or f"[v2k{number}]overlay" in c
        )
    assert plan.warnings == ()


@pytest.mark.parametrize("count", [2, 3])
def test_the_preview_gets_the_same_layout_at_half_size(count: int) -> None:
    texts = [text(6500, 9000, "hook_primary", HOOKS[2], "top")]
    draft = polaroid_draft(count, texts=texts)
    placed = placed_cards(draft)
    plan = build(draft, RenderQuality.PREVIEW)
    for number, card in enumerate(placed.cards, 1):
        assert f"crop={card.inner_w // 2}:{card.inner_h // 2}" in video_chain(plan, f"v2p{number}")
        assert f"x='{round(card.x / 2)}-overlay_w/2'" in plan.filter_graph
        assert f"y='{round(card.y / 2)}-overlay_h/2-" in plan.filter_graph


def test_text_in_the_overlap_into_the_next_clip_counts_as_on_screen() -> None:
    start = 11000 + DISSOLVE_MS // 3
    texts = [text(start, start + 800, "hook_primary", HOOKS[2], "top")]
    soft = placed_cards(polaroid_draft(3, transition="slide", texts=texts))
    cut = placed_cards(polaroid_draft(3, texts=texts))
    assert soft.cards != polaroid_cards(3)
    assert cut.cards == polaroid_cards(3)


def impossible_draft(count: int = 3) -> TimelineDraft:
    texts = [
        text(6500, 9000, "hook_primary", HOOKS[2], "top"),
        text(6500, 9000, "body", BODIES[3], "bottom"),
    ]
    return polaroid_draft(count, texts=texts)


@pytest.mark.parametrize("count", [2, 3])
def test_with_text_above_and_below_leaving_no_room_it_keeps_a_layout_and_warns(
    count: int,
) -> None:
    draft = impossible_draft(count)
    placed = placed_cards(draft)
    assert placed.over_text is True and placed.clip == 2
    assert [c.angle for c in placed.cards] == list(POLAROID_ANGLES[:count])
    assert any(meets(card_bounds(c), layout) for c in placed.cards for layout in text_boxes(draft))
    plan = build(draft)
    warned = [w for w in plan.warnings if w.startswith("polaroid_over_text: ")]
    assert warned == [f"polaroid_over_text: {placed.warning}"]
    assert "clip 2" in placed.warning


def validator_report(tmp_path: Path, count: int, with_bottom: bool) -> tuple[Any, Any, Any]:
    settings = make_settings(tmp_path)
    factory = make_factory(settings)
    library = seed_library(settings, factory, scenes=12)
    seed_snapshot(factory, [("Món không xuất hiện trong video", [])])
    ids = library.scene_ids
    bounds = library.bounds

    def edit(raw: dict[str, Any]) -> None:
        video = clip(raw, 2)
        length = video["source_out_ms"] - video["source_in_ms"]
        panels = []
        for n in range(count):
            start = bounds[ids[9 + n]].start_ms
            panels.append(
                {"scene_id": ids[9 + n], "source_in_ms": start, "source_out_ms": start + length}
            )
        video.update(layout="polaroid", panels=panels)
        begin = video["timeline_in_ms"] + 500
        raw["timeline"]["tracks"]["text"].append(
            text(begin, begin + 2000, "hook_primary", HOOKS[2], "top")
        )
        if with_bottom:
            raw["timeline"]["tracks"]["text"].append(
                text(begin, begin + 2000, "body", BODIES[3], "bottom")
            )

    draft = make_effect_draft(bounds, edit, video_format="story")
    validator = TimelineValidator(settings, factory, EvidenceResolver(settings, factory), LAYOUTER)
    report = validator.validate(draft)
    (placed,) = place_polaroids(draft.timeline, LAYOUTER, settings.render_dissolve_ms)
    return report, placed, draft


def test_the_validator_warns_polaroid_over_text_exactly_when_the_renderer_does(
    tmp_path: Path,
) -> None:
    report, placed, _ = validator_report(tmp_path, 3, with_bottom=True)
    assert placed.over_text
    warned = [issue for issue in report.warnings if issue.code == "polaroid_over_text"]
    assert [(issue.message, issue.path) for issue in warned] == [
        (placed.warning, "tracks.video[2]")
    ]
    assert "polaroid_over_text" not in {issue.code for issue in report.errors}


def test_the_validator_stays_quiet_when_the_cards_fit_around_the_text(tmp_path: Path) -> None:
    report, placed, _ = validator_report(tmp_path, 2, with_bottom=False)
    assert not placed.over_text
    assert "polaroid_over_text" not in {issue.code for issue in report.warnings}
