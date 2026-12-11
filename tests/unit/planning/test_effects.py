"""Video effects in the timeline contract (spec 2026-11-07): defaults dump exactly as before,
each format allows only what it declares, panels are checked like clips, and a dish named in a
panel needs the evidence of THAT panel's scene."""

from collections.abc import Callable
from typing import Any

import pytest
from pydantic import ValidationError
from tests.helpers.planning import dish_claims, make_bounds
from tests.helpers.timelines import make_draft, make_effect_draft

from vian_studio.planning.claims import menu_terms
from vian_studio.planning.effects import (
    END_CARD_MS,
    LAYOUTS,
    MOTIONS,
    TEXT_ANIMATIONS,
    rendered_duration_ms,
    stored_scene_ids,
)
from vian_studio.planning.formats import FORMATS
from vian_studio.planning.schemas import PlanningContext, timeline_warnings

BOUNDS = make_bounds(20)  # 6 s scenes "scene-1".."scene-20"; plans use the first ones
CLIP_KEYS = {
    "scene_id",
    "source_in_ms",
    "source_out_ms",
    "timeline_in_ms",
    "crop_mode",
    "transition_out",
}
MENU = menu_terms([("Cá kho tộ", [])])
Edit = Callable[[dict[str, Any]], None]


def errors(excinfo: pytest.ExceptionInfo[ValidationError]) -> str:
    return " | ".join(str(error["msg"]) for error in excinfo.value.errors())


def panel(raw: dict[str, Any], clip: int, scene: str, label: str | None = None) -> dict[str, Any]:
    """A panel showing `scene` exactly as long as clip `clip` of the raw answer."""
    video = raw["timeline"]["tracks"]["video"][clip]
    length = video["source_out_ms"] - video["source_in_ms"]
    start = BOUNDS[scene].start_ms
    item: dict[str, Any] = {
        "scene_id": scene,
        "source_in_ms": start,
        "source_out_ms": start + length,
    }
    if label is not None:
        item["label"] = label
    return item


def clip(raw: dict[str, Any], index: int) -> dict[str, Any]:
    result: dict[str, Any] = raw["timeline"]["tracks"]["video"][index]
    return result


def text(raw: dict[str, Any], index: int) -> dict[str, Any]:
    result: dict[str, Any] = raw["timeline"]["tracks"]["text"][index]
    return result


def test_a_timeline_without_effects_dumps_exactly_as_before() -> None:
    dump = make_draft(BOUNDS).timeline.model_dump(mode="json")
    assert "end_card" not in dump
    assert all(set(item) == CLIP_KEYS for item in dump["tracks"]["video"])
    assert all(
        set(item) == {"text", "start_ms", "end_ms", "style", "position"}
        for item in dump["tracks"]["text"]
    )


def test_effects_are_kept_and_survive_a_round_trip() -> None:
    def edit(raw: dict[str, Any]) -> None:
        text(raw, 0)["animation"] = "pop"
        text(raw, 1).update(animation="highlight", highlight_text="món nào")
        clip(raw, 0)["motion"] = "zoom_in"
        clip(raw, 2).update(
            layout="split2", panels=[panel(raw, 2, "scene-10", "Mâm cơm")], label="Cận cảnh"
        )
        raw["timeline"]["end_card"] = True

    timeline = make_effect_draft(BOUNDS, edit).timeline
    assert timeline.scene_ids[:4] == ["scene-1", "scene-2", "scene-3", "scene-10"]
    assert timeline.labels() == [("scene-3", "Cận cảnh"), ("scene-10", "Mâm cơm")]
    dump = timeline.model_dump(mode="json")
    assert dump["end_card"] is True
    assert dump["tracks"]["video"][0]["motion"] == "zoom_in"
    assert dump["tracks"]["video"][2]["panels"] == [
        {
            "scene_id": "scene-10",
            "source_in_ms": 10_000,
            "source_out_ms": 15_000,
            "label": "Mâm cơm",
        }
    ]
    assert set(dump["tracks"]["video"][1]) == CLIP_KEYS  # untouched clips stay compact
    assert stored_scene_ids(dump)[:4] == ["scene-1", "scene-2", "scene-3", "scene-10"]
    again = make_effect_draft(BOUNDS, lambda raw: raw.update(timeline=dump))
    assert again.timeline == timeline


@pytest.mark.parametrize(
    ("video_format", "change", "message"),
    [
        ("fast_montage", lambda raw: clip(raw, 1).update(motion="spotlight"), "motion 'spotlight'"),
        ("slow_closeup", lambda raw: text(raw, 0).update(animation="pop"), "animation 'pop'"),
        (
            "kitchen",
            lambda raw: clip(raw, 2).update(layout="split2", panels=[panel(raw, 2, "scene-19")]),
            "layout 'split2'",
        ),
        ("space", lambda raw: clip(raw, 0).update(motion="zoom_in"), "motion 'zoom_in'"),
    ],
)
def test_an_effect_the_format_does_not_declare_is_rejected(
    video_format: str, change: Edit, message: str
) -> None:
    pillar = FORMATS[video_format].pillars[0]
    with pytest.raises(ValidationError) as excinfo:
        make_effect_draft(BOUNDS, change, pillar=pillar, video_format=video_format)
    assert message in errors(excinfo)


def test_top3_shows_its_dishes_side_by_side_in_one_clip_only() -> None:
    ids = list(BOUNDS)
    claims = dish_claims([(ids[1], "Cá kho tộ"), (ids[3], "Thịt kho tàu"), (ids[5], "Canh chua")])

    def split(*indexes: int) -> Edit:
        def edit(raw: dict[str, Any]) -> None:
            for n, index in enumerate(indexes):
                clip(raw, index).update(
                    layout="split3",
                    panels=[panel(raw, index, ids[10 + 2 * n]), panel(raw, index, ids[11 + 2 * n])],
                )

        return edit

    ok = make_effect_draft(BOUNDS, split(6), video_format="top3", claims=claims)
    assert ok.timeline.tracks.video[6].layout == "split3"
    with pytest.raises(ValidationError) as excinfo:
        make_effect_draft(BOUNDS, split(0, 6), video_format="top3", claims=claims)
    assert "top3 shows at most 1 multi-panel clips; got 2" in errors(excinfo)


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (
            lambda raw: clip(raw, 2).update(layout="split2"),
            "layout 'split2' of scene 'scene-3' needs 1 panel(s); got 0",
        ),
        (
            lambda raw: clip(raw, 2).update(
                layout="split2", panels=[{**panel(raw, 2, "scene-10"), "source_out_ms": 12_000}]
            ),
            "a panel lasts as long as its clip",
        ),
        (
            lambda raw: clip(raw, 2).update(layout="split2", panels=[panel(raw, 2, "scene-4")]),
            "scene 'scene-4' is used more than once",
        ),
        (
            lambda raw: clip(raw, 2).update(
                layout="split2",
                panels=[{"scene_id": "not-listed", "source_in_ms": 0, "source_out_ms": 5000}],
            ),
            "unknown scene_id 'not-listed'",
        ),
        (lambda raw: clip(raw, 2).update(label="Cận cảnh"), "only used with layout split2/split3"),
        (
            lambda raw: clip(raw, 2).update(
                layout="split2", motion="zoom_in", panels=[panel(raw, 2, "scene-10")]
            ),
            "motion is only used on one-panel clips",
        ),
        (
            lambda raw: clip(raw, 0).update(focus={"x": 0.3, "y": 0.4}),
            "focus is only used with motion 'spotlight', 'zoom_in', 'zoom_out' or 'push_in'",
        ),
        (lambda raw: text(raw, 1).update(animation="highlight"), "needs highlight_text"),
        (
            lambda raw: text(raw, 1).update(animation="highlight", highlight_text="cá kho"),
            "is not part of the text",
        ),
        (
            lambda raw: text(raw, 1).update(highlight_text="món nào"),
            "only used with animation 'highlight'",
        ),
        (lambda raw: clip(raw, 0).update(motion="wobble"), "Input should be"),
    ],
)
def test_effect_fields_are_checked(change: Edit, message: str) -> None:
    with pytest.raises(ValidationError) as excinfo:
        make_effect_draft(BOUNDS, change)
    assert message in errors(excinfo)


def labelled(cited: str) -> Edit:
    def edit(raw: dict[str, Any]) -> None:
        clip(raw, 2).update(layout="split2", panels=[panel(raw, 2, "scene-10", "Cá kho tộ")])
        raw["timeline"]["claims"] = dish_claims([(cited, "Cá kho tộ")])

    return edit


def test_a_dish_named_in_a_panel_needs_a_claim_citing_that_panel() -> None:
    draft = make_effect_draft(BOUNDS, labelled("scene-10"), menu_terms=MENU)
    assert draft.timeline.labels() == [("scene-10", "Cá kho tộ")]
    with pytest.raises(ValidationError) as excinfo:
        make_effect_draft(BOUNDS, labelled("scene-1"), menu_terms=MENU)
    assert "names 'Cá kho tộ' but no dish_name claim cites scene_text 'scene-10'" in errors(excinfo)


def test_a_dish_claim_may_cite_a_panel_scene() -> None:
    draft = make_effect_draft(BOUNDS, labelled("scene-10"), menu_terms=MENU)
    assert draft.timeline.claims[0].evidence[0].ref == "scene-10"


@pytest.mark.parametrize(
    ("motion", "video_format", "pillar"),
    [
        ("zoom_in", "story", "food_craving"),
        ("zoom_out", "space", "brand_story"),
        ("push_in", "kitchen", "food_craving"),
        ("spotlight", "slow_closeup", "food_craving"),
    ],
)
def test_a_focus_aims_every_zoom_motion_and_the_spotlight(
    motion: str, video_format: str, pillar: str
) -> None:
    def edit(raw: dict[str, Any]) -> None:
        clip(raw, 1).update(motion=motion, focus={"x": 0.2, "y": 0.8})

    draft = make_effect_draft(BOUNDS, edit, video_format=video_format, pillar=pillar)
    focus = draft.timeline.tracks.video[1].focus
    assert focus is not None and (focus.x, focus.y) == (0.2, 0.8)


def test_a_focus_without_a_motion_is_still_refused() -> None:
    with pytest.raises(ValidationError) as excinfo:
        make_effect_draft(BOUNDS, lambda raw: clip(raw, 1).update(focus={"x": 0.2, "y": 0.8}))
    assert "focus is only used with motion" in errors(excinfo)


def test_a_focus_outside_the_frame_is_refused() -> None:
    def edit(raw: dict[str, Any]) -> None:
        clip(raw, 1).update(motion="zoom_in", focus={"x": 1.2, "y": 0.5})

    with pytest.raises(ValidationError):
        make_effect_draft(BOUNDS, edit, video_format="story")


def test_two_spotlights_within_ten_seconds_are_a_warning_not_an_error() -> None:
    def edit(raw: dict[str, Any]) -> None:
        for index in (1, 2):
            clip(raw, index)["motion"] = "spotlight"
        clip(raw, 2)["focus"] = {"x": 0.25, "y": 0.6}

    draft = make_effect_draft(BOUNDS, edit, video_format="slow_closeup")
    ctx = PlanningContext(pillar="food_craving", video_format="slow_closeup")
    assert any("spotlight" in warning for warning in timeline_warnings(draft.timeline, ctx))


def test_every_format_declares_only_known_effects() -> None:
    for fmt in FORMATS.values():
        assert fmt.text_animations <= set(TEXT_ANIMATIONS) - {"none"}, fmt.key
        assert fmt.motions <= set(MOTIONS) - {"none"}, fmt.key
        assert fmt.layouts <= set(LAYOUTS) - {"single"}, fmt.key
        assert fmt.allowed_animations == fmt.text_animations | {"none"}
        assert fmt.allowed_motions == fmt.motions | {"none"}
        assert fmt.allowed_layouts == fmt.layouts | {"single"}
        assert (fmt.max_panel_clips > 0) == bool(fmt.layouts), fmt.key


def test_the_catalog_follows_the_spec_examples() -> None:
    assert FORMATS["fast_montage"].text_animations == {
        "pop",
        "bounce",
        "shake_text",
        "slide_in",
        "slam",
        "punch",
    }
    assert FORMATS["fast_montage"].motions == {
        "push_in",
        "shake",
        "speed_ramp",
        "boomerang",
    }
    assert FORMATS["fast_montage"].layouts == {"grid4"}
    assert FORMATS["slow_closeup"].motions == {
        "zoom_in",
        "spotlight",
        "pan_up",
        "pan_down",
        "swing",
        "rack_focus",
        "letterbox",
    }
    assert FORMATS["top3"].layouts == {"split3", "grid4", "polaroid"}
    assert FORMATS["top3"].max_panel_clips == 1
    assert FORMATS["story"].layouts == {"split2", "side2", "pip", "polaroid"}
    assert FORMATS["story"].max_panel_clips == 2
    assert FORMATS["kitchen"].text_animations == {
        "typewriter",
        "highlight",
        "bounce",
        "shake_text",
        "slide_in",
        "karaoke",
        "slam",
        "marker",
        "punch",
    }
    assert FORMATS["space"].motions == {
        "zoom_out",
        "pan_left",
        "pan_right",
        "pan_up",
        "pan_down",
        "swing",
        "rack_focus",
        "letterbox",
    }
    defaults = {key for key, fmt in FORMATS.items() if fmt.end_card_default}
    assert defaults == {"story", "top3", "slow_closeup", "kitchen", "guest_pov", "space"}
    assert FORMATS["slow_closeup"].end_card_default is True
    assert FORMATS["fast_montage"].end_card_default is False


def test_the_end_card_adds_its_length_and_scene_ids_read_stored_panels() -> None:
    assert END_CARD_MS == 2_500
    assert rendered_duration_ms(28_000, True) == 30_500
    assert rendered_duration_ms(28_000, False) == 28_000
    data = {
        "tracks": {
            "video": [
                {"scene_id": "a", "panels": [{"scene_id": "b"}, {"scene_id": "c"}]},
                {"scene_id": "b"},
                "junk",
            ]
        }
    }
    assert stored_scene_ids(data) == ["a", "b", "c"]
    assert stored_scene_ids({}) == [] and stored_scene_ids({"tracks": "x"}) == []


def test_slow_closeup_near_ceiling_keeps_body_inside_35s_and_adds_end_card_on_top() -> None:
    # A valid slow_closeup at the 35 s planning ceiling (hook 4s + 6 details*4s + 2 resolution*3.5s)
    # validates because fmt.duration_ms (15-35 s) applies to the body, while the 2.5 s end card is
    # added on top (37.5 s rendered, no trimming of the body).
    plan = (
        ("hook", 4000),
        *(("detail", 4000),) * 6,
        ("resolution", 3500),
        ("resolution", 3500),
    )
    draft = make_effect_draft(
        BOUNDS,
        lambda raw: raw["timeline"].update(end_card=True),
        video_format="slow_closeup",
        plan=plan,
    )
    assert draft.timeline.target_duration_ms == 35_000
    assert rendered_duration_ms(draft.timeline.duration_ms, True) == 37_500
