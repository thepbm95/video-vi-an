"""A hook/CTA text overlay on screen during a multi-panel clip crowds it (it can push a panel
label out on split2/split3 and covers part of the panels on the label-less layouts), so the
timeline prompt forbids it and the planner warns when it happens (a soft warning: never an
error, never a repair)."""

from typing import Any

from tests.helpers.planning import make_bounds
from tests.helpers.timelines import make_effect_draft

from vian_studio.planning.formats import FORMATS
from vian_studio.planning.prompts import EFFECT_RULES, effects_text
from vian_studio.planning.schemas import PlanningContext, TimelineDraft, timeline_warnings

BOUNDS = make_bounds(20)


def split(index: int, scene: str = "scene-10") -> Any:
    def edit(raw: dict[str, Any]) -> None:
        video = raw["timeline"]["tracks"]["video"][index]
        length = video["source_out_ms"] - video["source_in_ms"]
        start = BOUNDS[scene].start_ms
        panel = {"scene_id": scene, "source_in_ms": start, "source_out_ms": start + length}
        video.update(layout="split2", panels=[panel], label="Món 1")

    return edit


def warnings_of(draft: TimelineDraft) -> list[str]:
    ctx = PlanningContext(pillar="food_craving")
    return [w for w in timeline_warnings(draft.timeline, ctx) if "text" in w and "panel" in w]


def clip_free_of_text(draft: TimelineDraft) -> int:
    for index, clip in enumerate(draft.timeline.tracks.video):
        end = clip.timeline_in_ms + clip.duration_ms
        if not any(
            o.style != "body" and o.start_ms < end and o.end_ms > clip.timeline_in_ms
            for o in draft.timeline.tracks.text
        ):
            return index
    raise AssertionError("every clip has a hook or CTA on it")


def test_a_hook_over_a_multi_panel_clip_is_a_warning() -> None:
    draft = make_effect_draft(BOUNDS, split(0))
    found = warnings_of(draft)
    assert len(found) == 1
    assert "hook_primary" in found[0] and "scene-1" in found[0]
    assert "CTA" in found[0] or "next clip" in found[0]


def test_a_cta_over_a_multi_panel_clip_is_a_warning() -> None:
    last = len(make_effect_draft(BOUNDS, lambda raw: None).timeline.tracks.video) - 1
    found = warnings_of(make_effect_draft(BOUNDS, split(last)))
    assert len(found) == 1
    assert "cta" in found[0]


def test_a_multi_panel_clip_without_hook_or_cta_on_it_has_no_warning() -> None:
    plain = make_effect_draft(BOUNDS, lambda raw: None)
    index = clip_free_of_text(plain)
    assert warnings_of(make_effect_draft(BOUNDS, split(index))) == []


def test_a_single_clip_with_hook_has_no_warning() -> None:
    assert warnings_of(make_effect_draft(BOUNDS, lambda raw: None)) == []


def test_body_text_on_a_multi_panel_clip_is_not_warned() -> None:
    index = clip_free_of_text(make_effect_draft(BOUNDS, lambda raw: None))

    def edit(raw: dict[str, Any]) -> None:
        split(index)(raw)
        clip = raw["timeline"]["tracks"]["video"][index]
        raw["timeline"]["tracks"]["text"].append(
            {
                "text": "Nem rán",
                "start_ms": clip["timeline_in_ms"],
                "end_ms": clip["timeline_in_ms"] + 1500,
                "style": "body",
                "position": "bottom",
            }
        )

    assert warnings_of(make_effect_draft(BOUNDS, edit)) == []


def test_the_prompt_tells_claude_to_keep_hook_and_cta_off_multi_panel_clips() -> None:
    assert "đừng đặt chữ hook hoặc cta" in EFFECT_RULES
    assert "thẻ kết thúc" in EFFECT_RULES
    assert "clip kế tiếp" in EFFECT_RULES
    assert "đừng đặt chữ hook" not in effects_text(FORMATS["top3"])  # said once, in the rules
