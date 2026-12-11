"""Two texts shown together keep apart (T-collide): the rule (their boxes do not meet), the mover
(the nearest free spot in the safe zone; a person's text stays; no spot: warned), the renderer
(only with `render_text_looks`) and the arrow that follows the text it starts at."""

from pathlib import Path
from typing import Any

from tests.helpers.planning import make_bounds
from tests.helpers.timelines import make_effect_draft
from tests.unit.rendering.test_look_motion_render import FONT, SOURCE, warned

from vian_studio.config import Settings
from vian_studio.planning.schemas import TimelineDraft
from vian_studio.rendering.filtergraph import (
    ClipAsset,
    FfmpegPlan,
    FilterGraphBuilder,
    RenderAssets,
    RenderQuality,
)
from vian_studio.rendering.look_layout import text_box
from vian_studio.rendering.subtitles import ApproxMeasure, TextLayouter
from vian_studio.rendering.text_collide import (
    Avoid,
    boxes_meet,
    meeting_pairs,
    separate_texts,
)

BOUNDS = make_bounds(20)
LAYOUTER = TextLayouter(ApproxMeasure(), balance=True)
ARROW = {
    "kind": "arrow",
    "text_ref": 1,
    "placement": {"x": 0.5, "y": 0.5},
    "target": {"x": 0.45, "y": 0.62},
}
MORE = "Mâm cơm này khiến bạn thèm không cưỡng nổi"


def draft_of(*texts: dict[str, Any], annotate: bool | dict[str, Any] = False) -> TimelineDraft:
    """A script whose texts are the hook (0-2 s, top) and the cta, then `texts` more; each one
    is the fields to put on the next text (the first two change the hook and the cta)."""

    def edit(raw: dict[str, Any]) -> None:
        track = raw["timeline"]["tracks"]["text"]
        for number, fields in enumerate(texts):
            if number < len(track):
                track[number].update(fields)
            else:
                track.append({"style": "body", "animation": "none", **fields})
        if annotate:
            mark = ARROW if annotate is True else {**ARROW, **annotate}
            raw["timeline"]["tracks"]["video"][0]["annotations"] = [mark]

    return make_effect_draft(BOUNDS, edit)


COLLIDING = (
    {"text": MORE, "start_ms": 0, "end_ms": 2_000},
    {"text": "Nhìn là thèm!", "start_ms": 300, "end_ms": 2_500, "position": "top"},
)


def apart(draft: TimelineDraft, index: int, other: int) -> bool:
    boxes = [text_box(o, None, True, LAYOUTER).bounds for o in draft.timeline.tracks.text]
    return not boxes_meet(boxes[index], boxes[other])


def build(draft: TimelineDraft, assets: RenderAssets | None = None, **settings: Any) -> FfmpegPlan:
    config = Settings(_env_file=None, render_fps=30, **{"render_text_looks": True, **settings})
    given = assets or RenderAssets(clips={s: ClipAsset(SOURCE, True) for s in BOUNDS}, font=FONT)
    return FilterGraphBuilder(config, LAYOUTER).build(
        draft, given, quality=RenderQuality.REVIEW, ffmpeg="ffmpeg", output=Path("out.mp4")
    )


def moved(draft: TimelineDraft, index: int, **fields: Any) -> TimelineDraft:
    changed = draft.model_copy(deep=True)
    track = changed.timeline.tracks.text
    track[index] = track[index].model_copy(update=fields)
    return changed


# ---------------------------------------------------------------- the rule
def test_boxes_meet_only_when_they_share_area() -> None:
    assert boxes_meet((0, 0, 10, 10), (5, 5, 20, 20))
    assert not boxes_meet((0, 0, 10, 10), (10, 0, 20, 10))  # edges that touch do not meet
    assert not boxes_meet((0, 0, 10, 10), (0, 11, 10, 20))


def test_a_pair_meets_only_if_it_is_shown_together_and_the_boxes_meet() -> None:
    draft = draft_of(*COLLIDING)
    assert meeting_pairs(draft.timeline, None, True, LAYOUTER) == [(0, 1)]
    later = draft_of(COLLIDING[0], {**COLLIDING[1], "start_ms": 2_000, "end_ms": 4_000})
    assert meeting_pairs(later.timeline, None, True, LAYOUTER) == []  # one after the other
    elsewhere = draft_of(COLLIDING[0], {**COLLIDING[1], "position": "middle"})
    assert meeting_pairs(elsewhere.timeline, None, True, LAYOUTER) == []  # far apart


def test_the_box_of_a_turned_text_is_the_box_around_it() -> None:
    turned = {
        **COLLIDING[1],
        "position": "middle",
        "placement": {"x": 0.5, "y": 0.2, "rotation": 8},
    }
    draft = draft_of(COLLIDING[0], turned)
    box = text_box(draft.timeline.tracks.text[1], None, True, LAYOUTER).bounds
    assert box[1] < 0.2 * 1920 < box[3]
    assert meeting_pairs(draft.timeline, None, True, LAYOUTER) == [(0, 1)]


# ---------------------------------------------------------------- the mover
def test_the_later_text_moves_to_the_nearest_free_position() -> None:
    draft = draft_of(*COLLIDING)
    result = separate_texts(draft.timeline, None, True, LAYOUTER)
    assert result.moves == {1: {"position": "middle"}} and result.left == []
    assert apart(moved(draft, 1, position="middle"), 0, 1)


def test_a_text_of_a_person_stays_and_the_other_one_moves() -> None:
    draft = draft_of(COLLIDING[0], {**COLLIDING[1], "origin": "user"})
    result = separate_texts(draft.timeline, None, True, LAYOUTER)
    assert list(result.moves) == [0] and result.left == []
    both = draft_of({**COLLIDING[0], "origin": "user"}, {**COLLIDING[1], "origin": "user"})
    stuck = separate_texts(both.timeline, None, True, LAYOUTER)
    assert stuck.moves == {} and stuck.left == [(0, 1)]


def test_a_text_with_a_placement_of_its_own_is_not_moved() -> None:
    placed = {**COLLIDING[1], "placement": {"x": 0.5, "y": 0.16}}
    draft = draft_of(COLLIDING[0], placed)
    first = text_box(draft.timeline.tracks.text[0], None, True, LAYOUTER).bounds
    second = text_box(draft.timeline.tracks.text[1], None, True, LAYOUTER).bounds
    assert boxes_meet(first, second)
    result = separate_texts(draft.timeline, None, True, LAYOUTER)
    assert 1 not in result.moves  # the placed text stays (the hook, which has none, moves)
    assert list(result.moves) == [0] and result.left == []


def test_a_placed_text_that_an_arrow_starts_at_slides_and_keeps_its_x_and_turn() -> None:
    placed = {**COLLIDING[1], "placement": {"x": 0.4, "y": 0.16, "rotation": 4}}
    draft = draft_of(COLLIDING[0], placed, annotate=True)
    result = separate_texts(draft.timeline, None, True, LAYOUTER)
    assert list(result.moves) == [1] and result.left == []
    slid = result.moves[1]["placement"]
    assert (slid.x, slid.rotation) == (0.4, 4.0) and slid.y != 0.16
    assert apart(moved(draft, 1, placement=slid), 0, 1)


def test_a_spot_where_the_arrow_of_the_text_could_not_be_drawn_is_not_free() -> None:
    near = {"target": {"x": 0.45, "y": 0.52}}  # too close to the text if it sat in the middle
    draft = draft_of(*COLLIDING, annotate=near)
    result = separate_texts(draft.timeline, None, True, LAYOUTER)
    assert result.moves == {1: {"position": "bottom"}} and result.left == []
    plain = draft_of(*COLLIDING)  # with no arrow the middle is free
    assert separate_texts(plain.timeline, None, True, LAYOUTER).moves == {1: {"position": "middle"}}


def test_a_text_is_not_put_where_its_arrow_would_run_across_another_text() -> None:
    draft = draft_of(*COLLIDING, annotate=True)  # the arrow goes down to the dish at y 0.62
    hook = text_box(draft.timeline.tracks.text[0], None, True, LAYOUTER).bounds
    below = (0, 800, 1080, 1500)  # burned-in text there: only the part above it is free
    result = separate_texts(
        draft.timeline, None, True, LAYOUTER, avoid=lambda _: Avoid(hard=[below])
    )
    slid = result.moves[1]["placement"]
    assert slid.y * 1920 > hook[3]  # under the hook: above it the arrow would cross the hook
    assert result.left == []


def test_with_no_free_spot_the_text_stays_and_the_pair_is_left() -> None:
    draft = draft_of(*COLLIDING)
    everywhere = (0, 0, 1080, 1920)  # burned-in text over the whole frame: nowhere is clear
    result = separate_texts(
        draft.timeline, None, True, LAYOUTER, avoid=lambda _: Avoid(hard=[everywhere])
    )
    assert result.moves == {} and result.left == [(0, 1)]


def test_a_text_slides_when_no_named_position_is_free() -> None:
    draft = draft_of(*COLLIDING)
    taken = [
        text_box(
            moved(draft, 1, position=name).timeline.tracks.text[1], None, True, LAYOUTER
        ).bounds
        for name in ("middle", "bottom")
    ]
    result = separate_texts(draft.timeline, None, True, LAYOUTER, avoid=lambda _: Avoid(hard=taken))
    assert result.left == [] and list(result.moves[1]) == ["placement"]
    slid = result.moves[1]["placement"]
    assert apart(moved(draft, 1, placement=slid), 0, 1)
    box = text_box(moved(draft, 1, placement=slid).timeline.tracks.text[1], None, True, LAYOUTER)
    assert box.fits and not any(boxes_meet(box.bounds, t) for t in taken)


def test_text_burned_into_the_clip_is_kept_clear_of() -> None:
    draft = draft_of(*COLLIDING)
    middle = text_box(
        moved(draft, 1, position="middle").timeline.tracks.text[1], None, True, LAYOUTER
    )
    box = middle.bounds
    result = separate_texts(draft.timeline, None, True, LAYOUTER, avoid=lambda _: Avoid(hard=[box]))
    assert result.moves == {1: {"position": "bottom"}}  # the middle is taken: the next nearest


def test_the_dish_is_kept_clear_of_when_a_spot_allows_and_not_when_none_does() -> None:
    draft = draft_of(*COLLIDING)
    box = text_box(moved(draft, 1, position="middle").timeline.tracks.text[1], None, True, LAYOUTER)
    around = box.bounds
    kept = separate_texts(
        draft.timeline, None, True, LAYOUTER, avoid=lambda _: Avoid(soft=[around])
    )
    assert kept.moves == {1: {"position": "bottom"}}
    everywhere = (0, 0, 1080, 1920)
    none = separate_texts(
        draft.timeline, None, True, LAYOUTER, avoid=lambda _: Avoid(soft=[everywhere])
    )
    assert none.moves == {1: {"position": "middle"}}  # no spot clear of the dish: still apart


def test_no_collision_moves_nothing() -> None:
    draft = draft_of()
    result = separate_texts(draft.timeline, None, True, LAYOUTER)
    assert result.moves == {} and result.left == []


# ---------------------------------------------------------------- the renderer
def test_the_renderer_moves_the_text_the_way_the_mover_says() -> None:
    draft = draft_of(*COLLIDING)
    plan = build(draft)
    expected = build(moved(draft, 1, position="middle"))
    assert plan.filter_graph == expected.filter_graph
    assert not warned(plan, "text_overlap")


def test_with_the_looks_off_the_renderer_moves_nothing_and_warns_of_nothing() -> None:
    draft = draft_of(*COLLIDING)
    plan = build(draft, render_text_looks=False)
    assert plan.filter_graph != build(moved(draft, 1, position="middle")).filter_graph
    assert not warned(plan, "text_overlap")


def test_a_script_without_a_collision_keeps_its_graph() -> None:
    draft = draft_of()
    assert build(draft).filter_graph == build(moved(draft, 0)).filter_graph
    assert not warned(build(draft), "text_overlap")


def test_the_renderer_warns_of_a_pair_it_cannot_part() -> None:
    both = draft_of({**COLLIDING[0], "origin": "user"}, {**COLLIDING[1], "origin": "user"})
    plan = build(both)
    [message] = warned(plan, "text_overlap")
    assert "overlay 0" in message and "overlay 1" in message
    assert plan.filter_graph == build(both).filter_graph


def test_the_renderer_keeps_off_the_text_burned_into_the_clip_and_the_dish() -> None:
    draft = draft_of(*COLLIDING)
    middle = text_box(
        moved(draft, 1, position="middle").timeline.tracks.text[1], None, True, LAYOUTER
    )
    ocr = {s: (middle.bounds,) for s in BOUNDS}
    assets = RenderAssets(
        clips={s: ClipAsset(SOURCE, True) for s in BOUNDS}, font=FONT, source_text=ocr
    )
    plan = build(draft, assets)
    assert plan.filter_graph == build(moved(draft, 1, position="bottom"), assets).filter_graph


def test_the_arrow_of_a_moved_text_starts_at_the_text_where_it_is_now() -> None:
    draft = draft_of(*COLLIDING, annotate=True)
    plan = build(draft)
    assert not warned(plan, "annotation_skipped") and not warned(plan, "text_overlap")
    assert plan.filter_graph == build(moved(draft, 1, position="middle")).filter_graph
    still = build(draft, render_text_looks=False)
    assert not any(s.name.startswith("annotation") for s in still.staged)
