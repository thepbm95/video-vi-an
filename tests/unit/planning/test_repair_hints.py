"""One repair call must be enough (task X6): when the planner picks an effect its video format
does not allow, the message names the field, the offending value, the clip or overlay it is on and
what is allowed, so the repair call can fix it in one go. Wording that earlier tasks pinned stays
byte-for-byte (their own tests); these tests pin the hints added on top."""

from collections.abc import Callable
from typing import Any

import pytest
from pydantic import ValidationError
from tests.helpers.planning import make_bounds
from tests.helpers.timelines import make_effect_draft

from vian_studio.planning.formats import FORMATS
from vian_studio.planning.schemas import PlanningContext, timeline_warnings

BOUNDS = make_bounds(20)  # 6 s scenes "scene-1".."scene-20"
Edit = Callable[[dict[str, Any]], None]


def errors(excinfo: pytest.ExceptionInfo[ValidationError]) -> str:
    return " | ".join(str(error["msg"]) for error in excinfo.value.errors())


def clip(raw: dict[str, Any], index: int) -> dict[str, Any]:
    result: dict[str, Any] = raw["timeline"]["tracks"]["video"][index]
    return result


def text(raw: dict[str, Any], index: int) -> dict[str, Any]:
    result: dict[str, Any] = raw["timeline"]["tracks"]["text"][index]
    return result


def panel(raw: dict[str, Any], index: int, scene: str, label: str | None = None) -> dict[str, Any]:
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


def rejected(edit: Edit, video_format: str) -> str:
    pillar = FORMATS[video_format].pillars[0]
    with pytest.raises(ValidationError) as excinfo:
        make_effect_draft(BOUNDS, edit, pillar=pillar, video_format=video_format)
    return errors(excinfo)


# ---------------------------------------------------------- the five values a format limits


def test_a_text_animation_the_format_does_not_allow_names_value_overlay_and_choices() -> None:
    message = rejected(lambda raw: text(raw, 1).update(animation="karaoke"), "slow_closeup")
    overlay = make_effect_draft(BOUNDS, lambda raw: None).timeline.tracks.text[1].text
    allowed = sorted(FORMATS["slow_closeup"].allowed_animations)
    assert (
        f"text animation 'karaoke' of '{overlay}' is not used in slow_closeup; use one of {allowed}"
    ) in message


def test_a_motion_the_format_does_not_allow_names_value_clip_and_choices() -> None:
    message = rejected(lambda raw: clip(raw, 0).update(motion="shake"), "story")
    allowed = sorted(FORMATS["story"].allowed_motions)
    assert (
        f"motion 'shake' of scene 'scene-1' is not used in story; use one of {allowed}"
    ) in message


def test_a_look_the_format_does_not_allow_names_value_clip_and_choices() -> None:
    message = rejected(lambda raw: clip(raw, 1).update(look="bw_reveal"), "slow_closeup")
    allowed = sorted(FORMATS["slow_closeup"].allowed_looks)
    assert (
        f"look 'bw_reveal' of scene 'scene-2' is not used in slow_closeup; use one of {allowed}"
    ) in message


def test_a_layout_the_format_does_not_allow_names_value_clip_and_choices() -> None:
    def edit(raw: dict[str, Any]) -> None:  # right panel count: only the format objects
        panels = [panel(raw, 2, "scene-10"), panel(raw, 2, "scene-11")]
        clip(raw, 2).update(layout="polaroid", panels=panels)

    message = rejected(edit, "kitchen")
    allowed = sorted(FORMATS["kitchen"].allowed_layouts)
    assert (
        f"layout 'polaroid' of scene 'scene-3' is not used in kitchen; use one of {allowed}"
    ) in message


def test_a_transition_the_format_does_not_allow_names_value_clip_and_choices() -> None:
    message = rejected(lambda raw: clip(raw, 0).update(transition_out="pixelize"), "story")
    allowed = sorted(FORMATS["story"].transitions)
    assert (
        f"transition 'pixelize' after scene 'scene-1' is not used in story; use one of {allowed}"
    ) in message


# ---------------------------------------------------------- panel counts and labels


def test_a_wrong_panel_count_says_how_to_fix_it() -> None:
    message = rejected(lambda raw: clip(raw, 2).update(layout="side2"), "story")
    assert "layout 'side2' of scene 'scene-3' needs 1 panel(s); got 0" in message
    assert "give the clip exactly that many panels or use layout 'single'" in message


def test_a_polaroid_range_is_spelled_out_with_the_fix() -> None:
    def edit(raw: dict[str, Any]) -> None:
        clip(raw, 2).update(layout="polaroid", panels=[panel(raw, 2, "scene-10")])

    message = rejected(edit, "story")
    assert "layout 'polaroid' of scene 'scene-3' needs 2 or 3 panel(s); got 1" in message
    assert "give the clip exactly that many panels or use layout 'single'" in message


def test_a_label_on_a_single_clip_says_to_remove_it() -> None:
    message = rejected(lambda raw: clip(raw, 2).update(label="Cận cảnh"), "story")
    assert "label of scene 'scene-3' is only used with layout split2/split3" in message
    assert "remove the label" in message


def test_a_label_on_a_label_less_layout_names_the_layout_and_says_to_remove_it() -> None:
    def edit(raw: dict[str, Any]) -> None:
        clip(raw, 2).update(layout="side2", panels=[panel(raw, 2, "scene-10", "Món 2")])

    message = rejected(edit, "story")
    assert (
        "labels are only used with layout split2/split3 (scene 'scene-3' uses layout 'side2')"
    ) in message
    assert "remove the labels" in message


def test_a_focus_on_a_motion_that_ignores_it_names_the_motion() -> None:
    def edit(raw: dict[str, Any]) -> None:
        clip(raw, 0).update(motion="pan_left", focus={"x": 0.3, "y": 0.4})

    message = rejected(edit, "story")
    assert (
        "focus is only used with motion 'spotlight', 'zoom_in', 'zoom_out' or 'push_in' "
        "(scene 'scene-1' has motion 'pan_left')"
    ) in message
    assert "remove focus" in message


def test_a_motion_on_a_collage_says_to_set_none() -> None:
    def edit(raw: dict[str, Any]) -> None:
        clip(raw, 2).update(layout="side2", motion="zoom_in", panels=[panel(raw, 2, "scene-10")])

    message = rejected(edit, "story")
    assert "motion is only used on one-panel clips (scene 'scene-3' uses layout 'side2')" in message
    assert "set motion to 'none'" in message


def test_too_many_collage_clips_name_them_and_say_what_to_do() -> None:
    def edit(raw: dict[str, Any]) -> None:
        for index, scene in ((0, "scene-10"), (2, "scene-11"), (4, "scene-12")):
            clip(raw, index).update(layout="side2", panels=[panel(raw, index, scene)])

    message = rejected(edit, "story")
    assert "story shows at most 2 multi-panel clips; got 3" in message
    assert "scene-1" in message.split("got 3")[1]
    assert "layout 'single'" in message.split("got 3")[1]


# ---------------------------------------------------------- the soft warning about hook/CTA text


def _hook_on_collage(layout: str, video_format: str) -> list[str]:
    def edit(raw: dict[str, Any]) -> None:
        if layout == "split2":
            clip(raw, 0).update(layout="split2", panels=[panel(raw, 0, "scene-10")], label="Món 1")
        else:
            clip(raw, 0).update(layout=layout, panels=[panel(raw, 0, "scene-10")])

    draft = make_effect_draft(
        BOUNDS,
        edit,
        pillar=FORMATS[video_format].pillars[0],
        video_format=video_format,
    )
    ctx = PlanningContext(pillar=FORMATS[video_format].pillars[0])
    return [w for w in timeline_warnings(draft.timeline, ctx) if "hook_primary" in w]


def test_the_hook_warning_is_true_for_a_layout_with_labels() -> None:
    (found,) = _hook_on_collage("split2", "story")
    assert "split2 clip of scene 'scene-1'" in found
    assert "panel labels" in found and "may be left out" in found
    assert "are dropped" not in found
    assert "next clip or the end card" in found


@pytest.mark.parametrize("layout", ["side2", "pip"])
def test_the_hook_warning_is_true_for_a_layout_without_labels(layout: str) -> None:
    (found,) = _hook_on_collage(layout, "story")
    assert f"{layout} clip of scene 'scene-1'" in found
    assert "labels" not in found  # these layouts have none to hide or drop
    assert "covers part of the clip's panels" in found
    assert "next clip or the end card" in found
