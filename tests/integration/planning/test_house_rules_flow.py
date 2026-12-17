"""House rules in the planner flow: a valid answer that breaks the shake limit is trimmed and
stored, the trims are listed in the report, and no second AI call is made."""

from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy.orm import Session, sessionmaker
from tests.fakes.claude import FakeClaudeClient
from tests.fakes.intelligence import FakeEmbedder
from tests.helpers.scenes import make_factory, make_settings
from tests.integration.planning.test_format_selection import concepts_with
from tests.integration.planning.test_planning_flow import World, timeline_for

from vian_studio.config import Settings
from vian_studio.domain.enums import ContentPillar
from vian_studio.models import Timeline
from vian_studio.planning.claude_client import ClaudeRequest
from vian_studio.planning.cut_fix import CUT_CODES


def _house_fixes(timeline: Timeline) -> list[str]:
    """The house fixes of the draft without the cut fixes (planning/cut_fix.py): the fake AI plans
    every clip from the first frame of its scene, which the guard of the scene boundary moves; those
    have their own tests (tests/unit/planning/test_cut_fix.py)."""
    fixes: list[str] = timeline.validation_report["house_fixes"]
    return [code for code in fixes if code.partition(":")[0] not in CUT_CODES]


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return make_settings(tmp_path, planning_seed=7, claude_max_images=12)


@pytest.fixture
def factory(settings: Settings) -> sessionmaker[Session]:
    return make_factory(settings)


@pytest.fixture
def world(settings: Settings, factory: sessionmaker[Session]) -> World:
    return World(settings, factory, FakeEmbedder())


def four_shakes(request: ClaudeRequest) -> dict[str, Any]:
    """Claude's kitchen answer with four shakes, on clips 0, 3, 5 and 6 (starting at 0, 7, 12
    and 14 s): the first two are kept (the second is 7 s after the first), the rest are trimmed."""
    draft = timeline_for(request)
    video = draft["timeline"]["tracks"]["video"]
    for index in (0, 3, 5, 6):
        video[index]["motion"] = "shake"
    # The hook has 9 words: it needs 2.7 s to read, so it is shown for 3 s (no text trim here).
    draft["timeline"]["tracks"]["text"][0]["end_ms"] = 3000
    return draft


def test_a_third_and_fourth_shake_are_trimmed_and_the_draft_is_kept_without_a_second_ai_call(
    world: World,
) -> None:
    world.scenes(40)
    client = FakeClaudeClient(concepts_with("kitchen"), four_shakes)
    timeline = world.service(client).create_draft(ContentPillar.FOOD_CRAVING)

    assert len(client.requests) == 2  # the concept, then one timeline; no repair
    video = timeline.data["tracks"]["video"]
    shaking = [i for i, clip in enumerate(video) if clip.get("motion") == "shake"]
    assert shaking == [0, 3]
    assert timeline.validation_report is not None
    assert _house_fixes(timeline) == [
        "shake_removed:clip_5",
        "shake_removed:clip_6",
    ]


def four_strong_transitions(request: ClaudeRequest) -> dict[str, Any]:
    """Claude's slow_closeup answer with four strong transitions after clips 0-3 (circle_open,
    fade_white, circle_open, fade_white). Its opening clip zooms, so R6 does not add a motion."""
    draft = timeline_for(request)
    tracks = draft["timeline"]["tracks"]
    video = tracks["video"]
    video[0]["motion"] = "zoom_in"
    for index, kind in enumerate(("circle_open", "fade_white", "circle_open", "fade_white")):
        video[index]["transition_out"] = kind
    # The hook has 9 words: it needs 2.7 s to read, so it is shown for 3 s (no text trim here).
    tracks["text"][0]["end_ms"] = 3000
    return draft


def test_a_third_and_fourth_strong_transition_are_softened_without_a_second_ai_call(
    world: World,
) -> None:
    world.scenes(40)
    client = FakeClaudeClient(concepts_with("slow_closeup"), four_strong_transitions)
    timeline = world.service(client).create_draft(ContentPillar.FOOD_CRAVING)

    assert len(client.requests) == 2  # the concept, then one timeline; no repair
    video = timeline.data["tracks"]["video"]
    assert [clip.get("transition_out", "cut") for clip in video[:4]] == [
        "circle_open",
        "fade_white",
        "dissolve",
        "dissolve",
    ]
    assert timeline.validation_report is not None
    assert _house_fixes(timeline) == [
        "strong_transition_softened:clip_2",
        "strong_transition_softened:clip_3",
    ]


def overlapping_bottom_texts(motion: str) -> Callable[[ClaudeRequest], dict[str, Any]]:
    """Claude's legacy answer whose body text (appended last: index 2) overlaps the CTA at the
    same place, bottom: the body starts first (24 s) and is trimmed to the CTA's start (25.5 s).
    The hook is shown for 4 s (no text lengthening here); the opening clip has `motion`, which
    the format allows (no R6 fix here)."""

    def answer(request: ClaudeRequest) -> dict[str, Any]:
        draft = timeline_for(request)
        tracks = draft["timeline"]["tracks"]
        tracks["video"][0]["motion"] = motion
        tracks["text"][0]["end_ms"] = 4000
        tracks["text"].append(
            {"text": "Món này ngon quá", "start_ms": 24_000, "end_ms": 27_000, "style": "body"}
        )
        return draft

    return answer


@pytest.mark.parametrize(
    ("video_format", "pillar", "motion"),
    [
        ("story", ContentPillar.FOOD_CRAVING, "zoom_in"),
        ("space", ContentPillar.BRAND_STORY, "pan_left"),
    ],
)
def test_overlapping_texts_of_a_legacy_format_are_trimmed_and_stored_without_a_second_ai_call(
    world: World, video_format: str, pillar: ContentPillar, motion: str
) -> None:
    world.scenes(40)
    client = FakeClaudeClient(concepts_with(video_format), overlapping_bottom_texts(motion))
    timeline = world.service(client).create_draft(pillar)

    assert len(client.requests) == 2  # the concept, then one timeline; no repair
    text = timeline.data["tracks"]["text"]
    assert (text[2]["start_ms"], text[2]["end_ms"]) == (24_000, 25_400)
    assert (text[1]["start_ms"], text[1]["end_ms"]) == (25_500, 28_000)  # the CTA, unchanged
    assert timeline.validation_report is not None
    assert _house_fixes(timeline) == ["text_overlap_trimmed:overlay_2"]
