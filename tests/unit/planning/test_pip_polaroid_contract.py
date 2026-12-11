"""`pip` and `polaroid` in the timeline contract: pip takes exactly one panel; neither takes a label
or a motion; each video format allows exactly the layouts it declares; the prompt describes them."""

from collections.abc import Callable
from typing import Any

import pytest
from pydantic import ValidationError
from tests.helpers.planning import dish_claims, make_bounds
from tests.helpers.timelines import make_effect_draft

from vian_studio.planning.effects import LAYOUTS, PANEL_RANGES, PANELS_PER_LAYOUT, panel_range
from vian_studio.planning.formats import FORMATS
from vian_studio.planning.prompts import EFFECT_RULES, LAYOUT_TEXT, effects_text

BOUNDS = make_bounds(20)  # 6 s scenes "scene-1".."scene-20"
IDS = list(BOUNDS)
LABEL_RULE = "labels are only used with layout split2/split3"
Edit = Callable[[dict[str, Any]], None]


def errors(excinfo: pytest.ExceptionInfo[ValidationError]) -> str:
    return " | ".join(str(error["msg"]) for error in excinfo.value.errors())


def clip(raw: dict[str, Any], index: int) -> dict[str, Any]:
    result: dict[str, Any] = raw["timeline"]["tracks"]["video"][index]
    return result


def panel(raw: dict[str, Any], index: int, scene: str, label: str | None = None) -> dict[str, Any]:
    """A panel showing `scene` exactly as long as clip `index` of the raw answer."""
    video = clip(raw, index)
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


def pip(count: int, *, label: str | None = None, clip_label: str | None = None) -> Edit:
    """A pip at clip 2 (story) with `count` panels; `label` goes on the first panel."""

    def edit(raw: dict[str, Any]) -> None:
        panels = [panel(raw, 2, IDS[9 + n], label if n == 0 else None) for n in range(count)]
        fields: dict[str, Any] = {"layout": "pip", "panels": panels}
        if clip_label is not None:
            fields["label"] = clip_label
        clip(raw, 2).update(**fields)

    return edit


def pip_draft(edit: Edit, video_format: str = "story") -> Any:
    return make_effect_draft(BOUNDS, edit, video_format=video_format)


def test_pip_is_a_layout_with_exactly_one_panel() -> None:
    assert "pip" in LAYOUTS
    assert PANELS_PER_LAYOUT["pip"] == 1


def test_pip_needs_exactly_one_panel() -> None:
    ok = pip_draft(pip(1))
    assert ok.timeline.tracks.video[2].layout == "pip"
    for count in (0, 2):
        with pytest.raises(ValidationError) as excinfo:
            pip_draft(pip(count))
        assert "layout 'pip' of scene" in errors(excinfo)
        assert f"needs 1 panel(s); got {count}" in errors(excinfo)


@pytest.mark.parametrize(
    "edit_factory",
    [lambda: pip(1, clip_label="Món 1"), lambda: pip(1, label="Món 2")],
    ids=["clip-label", "panel-label"],
)
def test_labels_are_refused_on_pip(edit_factory: Callable[[], Edit]) -> None:
    with pytest.raises(ValidationError) as excinfo:
        pip_draft(edit_factory())
    assert LABEL_RULE in errors(excinfo)


def test_a_motion_is_refused_on_pip() -> None:
    def with_motion(raw: dict[str, Any]) -> None:
        pip(1)(raw)
        clip(raw, 2)["motion"] = "zoom_in"

    with pytest.raises(ValidationError) as excinfo:
        pip_draft(with_motion)
    assert "motion is only used on one-panel clips" in errors(excinfo)


def test_the_panel_of_a_pip_is_checked_like_any_panel() -> None:
    def shorter(raw: dict[str, Any]) -> None:
        pip(1)(raw)
        clip(raw, 2)["panels"][0]["source_out_ms"] -= 100

    with pytest.raises(ValidationError) as excinfo:
        pip_draft(shorter)
    assert "a panel lasts as long as its clip" in errors(excinfo)

    def twice(raw: dict[str, Any]) -> None:
        pip(1)(raw)
        clip(raw, 2)["panels"][0].update(panel(raw, 2, clip(raw, 3)["scene_id"]))

    with pytest.raises(ValidationError) as excinfo:
        pip_draft(twice)
    assert "is used more than once" in errors(excinfo)


def test_pip_is_allowed_in_kitchen_story_and_guest_pov_only() -> None:
    assert {key for key, fmt in FORMATS.items() if "pip" in fmt.layouts} == {
        "kitchen",
        "story",
        "guest_pov",
    }
    assert FORMATS["guest_pov"].max_panel_clips == 1  # it had none
    assert FORMATS["story"].max_panel_clips == 2
    assert FORMATS["kitchen"].max_panel_clips == 1


def test_a_pip_clip_is_refused_in_a_format_that_does_not_use_it() -> None:
    claims = dish_claims([(IDS[1], "Cá kho tộ"), (IDS[3], "Thịt kho tàu"), (IDS[5], "Canh chua")])
    with pytest.raises(ValidationError) as excinfo:
        make_effect_draft(BOUNDS, pip(1), video_format="top3", claims=claims)
    assert "layout 'pip' of scene" in errors(excinfo)
    assert "is not used in top3" in errors(excinfo)


def test_no_format_gets_more_than_two_multi_panel_clips() -> None:
    assert max(fmt.max_panel_clips for fmt in FORMATS.values()) <= 2


def test_every_layout_but_single_has_its_prompt_line() -> None:
    assert set(LAYOUT_TEXT) == set(LAYOUTS) - {"single"}
    assert LAYOUT_TEXT["pip"] == (
        "pip (hình trong hình: cảnh chính đầy khung, 1 cảnh phụ nhỏ ở góc; panels có đúng 1 "
        "cảnh; không dùng label)"
    )


def test_the_format_prompts_name_pip_where_it_is_allowed() -> None:
    for key in ("kitchen", "story", "guest_pov"):
        assert LAYOUT_TEXT["pip"] in effects_text(FORMATS[key]), key
    assert LAYOUT_TEXT["pip"] not in effects_text(FORMATS["top3"])


def test_the_rules_list_pip_among_the_multi_panel_layouts_without_labels() -> None:
    assert "đang chiếu, đừng đặt chữ hook hoặc cta" in EFFECT_RULES
    assert "pip" in EFFECT_RULES.split("đang chiếu")[0].split("Trong lúc")[-1]


def test_the_rules_say_when_to_use_pip() -> None:
    assert "pip để khoe một chi tiết trong khi hành động chính vẫn chạy" in EFFECT_RULES
    assert "món ăn trong lúc người nấu làm" in EFFECT_RULES


def test_the_word_tieng_stays_out_of_the_effect_text() -> None:
    assert "tiếng" not in LAYOUT_TEXT["pip"]
    assert "tiếng" not in EFFECT_RULES


# ------------------------------------------------------------------ polaroid (2 or 3 panels)
def polaroid(
    count: int, *, label: str | None = None, clip_label: str | None = None, clip_index: int = 2
) -> Edit:
    """A polaroid at clip `clip_index` (story) with `count` panels; `label` is on the first."""

    def edit(raw: dict[str, Any]) -> None:
        panels = [
            panel(raw, clip_index, IDS[9 + n], label if n == 0 else None) for n in range(count)
        ]
        fields: dict[str, Any] = {"layout": "polaroid", "panels": panels}
        if clip_label is not None:
            fields["label"] = clip_label
        clip(raw, clip_index).update(**fields)

    return edit


def test_polaroid_takes_a_range_of_panels_and_the_other_layouts_keep_one_number() -> None:
    assert "polaroid" in LAYOUTS
    assert PANEL_RANGES == {"polaroid": (2, 3)}
    assert "polaroid" not in PANELS_PER_LAYOUT
    assert [
        panel_range(name) for name in ("single", "split2", "split3", "grid4", "side2", "pip")
    ] == [
        (0, 0),
        (1, 1),
        (2, 2),
        (3, 3),
        (1, 1),
        (1, 1),
    ]
    assert panel_range("polaroid") == (2, 3)


@pytest.mark.parametrize("count", [2, 3])
def test_polaroid_accepts_two_or_three_panels(count: int) -> None:
    draft = pip_draft(polaroid(count))
    assert draft.timeline.tracks.video[2].layout == "polaroid"
    assert len(draft.timeline.tracks.video[2].panels) == count


def test_polaroid_refuses_one_panel_and_four() -> None:
    for count in (0, 1):
        with pytest.raises(ValidationError) as excinfo:
            pip_draft(polaroid(count))
        assert "layout 'polaroid' of scene" in errors(excinfo)
        assert f"needs 2 or 3 panel(s); got {count}" in errors(excinfo)
    with pytest.raises(ValidationError) as excinfo:
        pip_draft(polaroid(4))
    assert "at most 3 items" in errors(excinfo)


def test_the_panel_count_messages_of_the_older_layouts_are_unchanged() -> None:
    def split2_with_two(raw: dict[str, Any]) -> None:
        clip(raw, 2).update(layout="split2", panels=[panel(raw, 2, IDS[9]), panel(raw, 2, IDS[10])])

    with pytest.raises(ValidationError) as excinfo:
        pip_draft(split2_with_two)
    assert "layout 'split2' of scene 'scene-3' needs 1 panel(s); got 2" in errors(excinfo)


@pytest.mark.parametrize(
    "edit_factory",
    [lambda: polaroid(2, clip_label="Món 1"), lambda: polaroid(2, label="Món 2")],
    ids=["clip-label", "panel-label"],
)
def test_labels_are_refused_on_polaroid(edit_factory: Callable[[], Edit]) -> None:
    with pytest.raises(ValidationError) as excinfo:
        pip_draft(edit_factory())
    assert LABEL_RULE in errors(excinfo)


def test_a_motion_is_refused_on_polaroid() -> None:
    def with_motion(raw: dict[str, Any]) -> None:
        polaroid(2)(raw)
        clip(raw, 2)["motion"] = "zoom_in"

    with pytest.raises(ValidationError) as excinfo:
        pip_draft(with_motion)
    assert "motion is only used on one-panel clips" in errors(excinfo)


def test_polaroid_is_allowed_in_story_space_and_top3_only() -> None:
    assert {key for key, fmt in FORMATS.items() if "polaroid" in fmt.layouts} == {
        "story",
        "space",
        "top3",
    }
    assert FORMATS["space"].max_panel_clips == 1  # it had none
    assert FORMATS["top3"].max_panel_clips == 1
    assert FORMATS["story"].max_panel_clips == 2


def test_a_polaroid_clip_is_valid_in_top3_and_refused_in_kitchen() -> None:
    claims = dish_claims([(IDS[1], "Cá kho tộ"), (IDS[3], "Thịt kho tàu"), (IDS[5], "Canh chua")])
    ok = make_effect_draft(BOUNDS, polaroid(3, clip_index=6), video_format="top3", claims=claims)
    assert ok.timeline.tracks.video[6].layout == "polaroid"
    with pytest.raises(ValidationError) as excinfo:
        pip_draft(polaroid(2), video_format="kitchen")
    assert "layout 'polaroid' of scene" in errors(excinfo)
    assert "is not used in kitchen" in errors(excinfo)


def test_no_more_multi_panel_clips_than_the_format_allows_with_a_polaroid() -> None:
    def two_more(raw: dict[str, Any]) -> None:
        polaroid(2)(raw)
        clip(raw, 4).update(layout="pip", panels=[panel(raw, 4, IDS[12])])
        clip(raw, 5).update(layout="pip", panels=[panel(raw, 5, IDS[13])])

    with pytest.raises(ValidationError) as excinfo:
        pip_draft(two_more)
    assert "story shows at most 2 multi-panel clips; got 3" in errors(excinfo)


def test_the_polaroid_prompt_line_and_where_it_is_told() -> None:
    assert LAYOUT_TEXT["polaroid"] == (
        "polaroid (cắt ghép: cảnh chính làm nền mờ, 2–3 cảnh phụ thành thẻ ảnh nghiêng hiện lần "
        "lượt; panels có 2 hoặc 3 cảnh; không dùng label)"
    )
    for key in ("story", "space", "top3"):
        assert LAYOUT_TEXT["polaroid"] in effects_text(FORMATS[key]), key
    assert LAYOUT_TEXT["polaroid"] not in effects_text(FORMATS["kitchen"])
    assert "tiếng" not in LAYOUT_TEXT["polaroid"]


def test_the_rules_cover_polaroid_like_the_other_collages() -> None:
    assert "(split2/split3/grid4/side2/pip/polaroid) đang chiếu, đừng đặt chữ hook" in EFFECT_RULES
    assert "grid4, side2, pip và polaroid không dùng label" in EFFECT_RULES
    assert "polaroid gom 2–3 món hoặc khoảnh khắc đã xong vào một nhịp" in EFFECT_RULES
    assert "hợp nhất ở gần cuối" in EFFECT_RULES
    assert "polaroid và bw_reveal mỗi video một lần" in EFFECT_RULES
