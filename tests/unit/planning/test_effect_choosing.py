"""Task X6: the planner can use every value its format allows (a timeline built on each one
validates), and the whole loop works with the scripted Claude client: the prompt carries the
choosing guidance, and a wrong pick is named in the one repair call.

This does NOT try the wording on the real planner (no `claude` CLI here); it checks only that
the prompt contains the guidance and that what the guidance recommends is accepted."""

from pathlib import Path
from typing import Any

import pytest
from tests.fakes.claude import FakeClaudeClient, block
from tests.helpers.planning import build_draft, concept, dish_claims, make_bounds
from tests.helpers.scenes import make_settings
from tests.helpers.timelines import NEUTRAL_MENU_TERMS, verified_checker

from vian_studio.planning.effects import PANEL_RANGES, PANELS_PER_LAYOUT
from vian_studio.planning.formats import FORMATS
from vian_studio.planning.prompts import (
    EFFECT_RULES,
    ShortlistScene,
    TimelineRequest,
    effects_text,
)
from vian_studio.planning.schemas import (
    ConceptDraft,
    PlanningContext,
    TimelineDraft,
    validate_output,
)
from vian_studio.planning.service import ClaudePlanner

SCENES = make_bounds(24, length_ms=6000)
IDS = list(SCENES)


def raw_draft(key: str) -> dict[str, Any]:
    fmt = FORMATS[key]
    data = build_draft(fmt.pillars[0], SCENES, video_format=key)
    if key == "top3":
        items = [beat for beat in data["beats"] if beat["role"] == "item"]
        dishes = ("Cá kho tộ", "Thịt kho tàu", "Canh chua")
        data["timeline"]["claims"] = dish_claims(
            [(beat["scene_ids"][0], dish) for beat, dish in zip(items, dishes, strict=True)]
        )
    return data


def validates(key: str, data: dict[str, Any]) -> TimelineDraft:
    ctx = PlanningContext(
        pillar=FORMATS[key].pillars[0],
        concept_id="concept-1",
        scenes=SCENES,
        evidence_refs=frozenset(f"scene_text:{scene_id}" for scene_id in SCENES),
        dish_checker=verified_checker,
        menu_terms=NEUTRAL_MENU_TERMS,
        video_format=key,
    )
    return validate_output(TimelineDraft, data, ctx)


def video(data: dict[str, Any], index: int) -> dict[str, Any]:
    result: dict[str, Any] = data["timeline"]["tracks"]["video"][index]
    return result


def panels_for(data: dict[str, Any], index: int, count: int) -> list[dict[str, Any]]:
    """`count` panels on scenes no clip uses, each as long as clip `index`."""
    clip = video(data, index)
    length = clip["source_out_ms"] - clip["source_in_ms"]
    free = IDS[len(data["timeline"]["tracks"]["video"]) :]
    return [
        {
            "scene_id": scene,
            "source_in_ms": SCENES[scene].start_ms,
            "source_out_ms": SCENES[scene].start_ms + length,
        }
        for scene in free[:count]
    ]


def spread() -> list[tuple[str, str, str]]:
    """(format, kind, value) for every value each format allows besides the plain ones."""
    cases: list[tuple[str, str, str]] = []
    for key, fmt in sorted(FORMATS.items()):
        cases += [(key, "animation", v) for v in sorted(fmt.text_animations)]
        cases += [(key, "motion", v) for v in sorted(fmt.motions)]
        cases += [(key, "look", v) for v in sorted(fmt.looks)]
        cases += [(key, "layout", v) for v in sorted(fmt.layouts)]
        cases += [(key, "transition", v) for v in sorted(fmt.transitions)]
    return cases


@pytest.mark.parametrize(("key", "kind", "value"), spread())
def test_every_value_a_format_allows_validates_in_that_format(
    key: str, kind: str, value: str
) -> None:
    data = raw_draft(key)
    clip = video(data, 2)
    if kind == "animation":
        overlay = data["timeline"]["tracks"]["text"][0]
        overlay["animation"] = value
        if value == "highlight":
            overlay["highlight_text"] = overlay["text"].split()[0]
    elif kind == "motion":
        clip["motion"] = value  # focus stays null: the centre
    elif kind == "look":
        clip["look"] = value
    elif kind == "layout":
        fewest, _ = (
            PANEL_RANGES[value] if value in PANEL_RANGES else (PANELS_PER_LAYOUT[value],) * 2
        )
        clip["layout"] = value
        clip["panels"] = panels_for(data, 2, fewest)
    else:
        clip["transition_out"] = value
    validates(key, data)


@pytest.mark.parametrize("key", sorted(FORMATS))
def test_a_timeline_mixing_the_formats_values_validates(key: str) -> None:
    """Several kinds at once, the way the guidance asks (a style, not a demo): every kind from
    the format's own lists on different clips, one collage where the format has any."""
    fmt = FORMATS[key]
    data = raw_draft(key)
    clips = data["timeline"]["tracks"]["video"]
    motions = sorted(fmt.motions)
    looks = sorted(fmt.looks)
    soft = sorted(fmt.transitions - {"cut", "match_cut"})
    for number, clip in enumerate(clips[:-1]):
        if number % 3 == 0 and motions:
            clip["motion"] = motions[number % len(motions)]
        if number % 3 == 1 and looks:
            clip["look"] = looks[number % len(looks)]
        if number % 2 == 1 and soft:
            clip["transition_out"] = soft[number % len(soft)]
    animations = sorted(fmt.text_animations - {"highlight"})
    for number, overlay in enumerate(data["timeline"]["tracks"]["text"]):
        overlay["animation"] = animations[number % len(animations)]
    layouts = sorted(fmt.layouts)
    if layouts:
        collage = video(data, 4 if key == "top3" else 3)
        collage.update(motion="none", look="none")
        collage["layout"] = layouts[0]
        fewest = (
            PANEL_RANGES[layouts[0]][0]
            if layouts[0] in PANEL_RANGES
            else PANELS_PER_LAYOUT[layouts[0]]
        )
        collage["panels"] = panels_for(data, 4 if key == "top3" else 3, fewest)
    validates(key, data)


# ---------------------------------------------------------------- the scripted planner


def story_request() -> TimelineRequest:
    shortlist = tuple(
        ShortlistScene(
            scene_id=scene_id,
            source_video_id=bounds.source_video_id,
            start_ms=bounds.start_ms,
            end_ms=bounds.end_ms,
            score=0.5,
            transcript="Canh chua cá lóc nóng hổi",
        )
        for scene_id, bounds in SCENES.items()
    )
    return TimelineRequest(
        concept_id="concept-1",
        concept=ConceptDraft.model_validate(concept("food_craving")),
        shortlist=shortlist,
        voiceover_allowed=False,
        video_format="story",
        menu_terms=dict(NEUTRAL_MENU_TERMS),
        dish_checker=verified_checker,
    )


def test_the_planner_sends_the_choosing_guidance_and_accepts_what_it_recommends(
    tmp_path: Path,
) -> None:
    good = raw_draft("story")
    video(good, 0)["motion"] = "pan_right"  # calm and wide: a pan
    video(good, 1)["look"] = "warm"
    video(good, 1)["transition_out"] = "circle_open"
    good["timeline"]["tracks"]["text"][1]["animation"] = "wave"
    client = FakeClaudeClient(good)
    draft = ClaudePlanner(client, make_settings(tmp_path)).build_timeline(story_request())
    (sent,) = client.requests
    assert EFFECT_RULES in sent.prompt
    assert effects_text(FORMATS["story"]) in sent.prompt
    assert "MỘT phong cách thống nhất" in sent.prompt
    assert draft.timeline.tracks.video[0].motion == "pan_right"
    assert draft.timeline.tracks.video[1].look == "warm"


def test_one_repair_call_is_enough_to_fix_values_the_format_does_not_allow(tmp_path: Path) -> None:
    bad = raw_draft("story")
    video(bad, 0)["motion"] = "shake"  # story has no shake
    video(bad, 1)["look"] = "fade_in_color"  # nor this look
    video(bad, 2)["transition_out"] = "pixelize"  # nor this transition
    bad["timeline"]["tracks"]["text"][0]["animation"] = "shake_text"  # nor this animation
    fixed = raw_draft("story")
    video(fixed, 0)["motion"] = "zoom_in"
    client = FakeClaudeClient(bad, fixed)
    draft = ClaudePlanner(client, make_settings(tmp_path)).build_timeline(story_request())
    assert len(client.requests) == 2
    shown = " | ".join(block(client.requests[1], "errors"))
    story = FORMATS["story"]
    for expected in (
        f"motion 'shake' of scene '{IDS[0]}' is not used in story; "
        f"use one of {sorted(story.allowed_motions)}",
        f"look 'fade_in_color' of scene '{IDS[1]}' is not used in story; "
        f"use one of {sorted(story.allowed_looks)}",
        f"transition 'pixelize' after scene '{IDS[2]}' is not used in story; "
        f"use one of {sorted(story.transitions)}",
        f"text animation 'shake_text' of '{bad['timeline']['tracks']['text'][0]['text']}' is not "
        f"used in story; use one of {sorted(story.allowed_animations)}",
    ):
        assert expected in shown
    assert draft.timeline.tracks.video[0].motion == "zoom_in"
