"""The timeline follows the approved storyboard (phase B, S5).

A storyboard rides along in the timeline prompt ONLY when the owner approved one: without it the
prompt is byte for byte the one of timeline-v18. With it, the scenes of the board lead the
shortlist (pinned), the answer is checked softly against the board and every difference is kept
in `validation_report["plan_deviations"]`; a difference the model did not explain in
`editor_notes` is also a warning.
"""

import hashlib
import uuid
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import select
from tests.fakes.claude import FakeClaudeClient, block
from tests.fakes.intelligence import FakeEmbedder
from tests.helpers.planning import make_bounds
from tests.helpers.scenes import make_factory, make_settings
from tests.helpers.timelines import make_effect_draft
from tests.integration.planning.test_planning_flow import (
    World,
    concepts_for,
    timeline_for,
)
from tests.unit.planning.test_house_rules import readable, tune
from tests.unit.planning.test_prompt_budget import (
    TIMELINE_PROMPT_BUDGET,
    fixed_request,
    whole_prompt_length,
)

from vian_studio.domain.enums import ConceptStatus, ContentPillar, TimelineValidationStatus
from vian_studio.models import Concept, Timeline
from vian_studio.planning.claude_client import ClaudeRequest
from vian_studio.planning.display_text import find_banned_words
from vian_studio.planning.prompts import (
    STORYBOARD_FOLLOW_RULE,
    TIMELINE_PROMPT_VERSION,
    read_data_block,
    render_timeline_prompt,
    storyboard_follow_blocks,
)
from vian_studio.planning.schemas import (
    MAX_STORYBOARD_SHOTS,
    StoryboardDraft,
    split_concept_data,
)
from vian_studio.planning.schemas import Timeline as SchemaTimeline
from vian_studio.planning.storyboard_follow import (
    PLAN_DURATION_TOLERANCE_MS,
    board_scene_ids,
    plan_deviations,
    unexplained_warning,
)

# ---- the default prompt is untouched ------------------------------------------------------------

# SHA-256 of render_timeline_prompt(fixed_request()) measured at the start of S5 (timeline-v18,
# commit f3c8b69), before this task touched prompts.py. They must never change with this task:
# a prompt without a storyboard stays byte for byte as it was.
# Re-pinned 2026-12-16 (cut-and-join T3a): the one sentence about the pictures now says each is a
# 2x2 strip of 4 moments. Re-pinned 2026-12-17 (T3b, timeline-v19): the `nhip` rule line, the
# shorter picture sentence and default-values line; the version was bumped with it.
# Re-pinned (long dissolve, timeline-v20): the transition rule line says when a dissolve
# (now about 1 s) fits, and a few redundant words were cut to stay in the budget. Re-pinned again
# (steam dropped): the steam field leaves the planner's schema and the rules.
DEFAULT_PROMPT_SHA = "ae80334c182eae9c5638b95f419faf98e898c6fb7d0088cd3a6153d34c6d733d"
COMPACT_PROMPT_SHA = "4e3bf23ecc8111319c83793a5d42484655150295f8bc3372855db48531e10581"


def sha(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def test_a_prompt_without_a_storyboard_is_byte_for_byte_the_old_one() -> None:
    request = fixed_request()
    assert request.storyboard is None
    assert sha(render_timeline_prompt(request)) == DEFAULT_PROMPT_SHA
    assert sha(render_timeline_prompt(request, compact=True)) == COMPACT_PROMPT_SHA


def test_the_prompt_version_was_bumped_with_the_nhip_rule() -> None:
    assert TIMELINE_PROMPT_VERSION == "timeline-v20"


# ---- a storyboard in the prompt -----------------------------------------------------------------

ROLES = ("hook", "preparation", "food", "food", "food", "experience", "interaction")
EFFECTS = ("push_in", None, "slow_push", None, "pull_out", None, None)
TRANSITIONS = ("cut", "dissolve", "cut", "cut", "wipeleft", "cut", "cut")
LOOKS = ("warm", None, "warm", None, None, "warm", None)
TEXTS = (
    "Mâm cơm hôm nay có gì?",
    None,
    "Nồi kho sôi liu riu",
    None,
    "Thơm nức mũi",
    None,
    "Bạn chọn món nào?",
)


def board_of(scene_ids: list[str], *, count: int = len(ROLES)) -> StoryboardDraft:
    shots: list[dict[str, Any]] = []
    for index in range(count):
        shot: dict[str, Any] = {
            "role": ROLES[index % len(ROLES)],
            "scene_id": scene_ids[index],
            "content": f"Cảnh số {index + 1} của mâm cơm",
            "duration_ms": 2500,
            "source": "library",
        }
        for key, values in (
            ("effect", EFFECTS),
            ("transition", TRANSITIONS),
            ("look", LOOKS),
            ("on_screen_text", TEXTS),
        ):
            value = values[index % len(values)]
            if value is not None:
                shot[key] = value
        shots.append(shot)
    return StoryboardDraft.model_validate({"summary": "Mâm cơm gia đình", "shots": shots})


def with_board(count: int = len(ROLES)) -> Any:
    request = fixed_request()
    ids = [scene.scene_id for scene in request.shortlist]
    from dataclasses import replace

    return replace(request, storyboard=board_of(ids, count=count).to_data())


def test_the_follow_rule_has_no_title_and_never_says_tieng() -> None:
    assert not STORYBOARD_FOLLOW_RULE.startswith("Bảng phân cảnh đã duyệt")
    assert "tiếng" not in STORYBOARD_FOLLOW_RULE.lower()
    assert "editor_notes" in STORYBOARD_FOLLOW_RULE


def test_a_storyboard_adds_the_rule_and_a_compact_block_after_the_idea_data() -> None:
    request = with_board()
    prompt = render_timeline_prompt(request)
    assert STORYBOARD_FOLLOW_RULE in prompt
    shots = read_data_block(prompt, "storyboard")
    assert [shot["scene_id"] for shot in shots] == [
        scene.scene_id for scene in request.shortlist[: len(ROLES)]
    ]
    assert [shot["role"] for shot in shots] == list(ROLES)
    first = shots[0]
    assert first == {
        "scene_id": request.shortlist[0].scene_id,
        "role": "hook",
        "on_screen_text": TEXTS[0],
        "look": "warm",
        "effect": "push_in",
        "transition": "cut",
        "duration_ms": 2500,
    }
    # the shot's description and the keyframe number are for the screen, not for the timeline
    assert all("content" not in shot and "keyframe_n" not in shot for shot in shots)
    # a value the board does not set is left out
    assert "look" not in shots[1] and "on_screen_text" not in shots[1]
    assert prompt.index("<<<DATA name=concept>>>") < prompt.index("<<<DATA name=storyboard>>>")


def test_the_rest_of_the_prompt_is_unchanged_by_a_storyboard() -> None:
    plain = render_timeline_prompt(fixed_request())
    request = with_board()
    added = "\n\n".join(storyboard_follow_blocks(request.storyboard))
    assert render_timeline_prompt(request).replace("\n\n" + added, "", 1) == plain


# Budget with a storyboard (S5, Opus: the plan allows at most +3,000 characters).
# The default prompt keeps TIMELINE_PROMPT_BUDGET (38,008): without a board nothing is added.
# Measured 2026-12-11 on the same fixed request with a board of 12 shots (MAX_STORYBOARD_SHOTS,
# most of them with a text, a look, an effect and a transition): +2,244 characters over the
# request without a board (the rule is 449 of them, a compact shot about 150); a board of 7
# shots (the longest food story) costs +1,521. Plus 5 % = 2,356.2, rounded up. The same extra
# holds for the compact-answer prompt. Why it is above zero: the model has to be told the board
# and its scene ids (the shot text, look, effect, transition and length it must keep) or it
# cannot follow it; the shot description and keyframe number are left out to keep it small.
# Raise it only with the manager's approval.
STORYBOARD_EXTRA_BUDGET = 2_357
MAX_STORYBOARD_EXTRA = 3_000  # the ceiling the plan gives this task


def test_a_storyboard_may_add_at_most_the_extra_the_manager_approved() -> None:
    plain = whole_prompt_length(fixed_request())
    for shots in (len(ROLES), MAX_STORYBOARD_SHOTS):
        extra = whole_prompt_length(with_board(shots)) - plain
        assert extra <= STORYBOARD_EXTRA_BUDGET, (shots, extra)
    assert STORYBOARD_EXTRA_BUDGET <= MAX_STORYBOARD_EXTRA
    assert whole_prompt_length(with_board(MAX_STORYBOARD_SHOTS)) <= (
        TIMELINE_PROMPT_BUDGET + STORYBOARD_EXTRA_BUDGET
    )


def test_the_compact_answer_prompt_adds_no_more_than_the_other_one() -> None:
    plain = whole_prompt_length(fixed_request(), compact=True)
    extra = whole_prompt_length(with_board(MAX_STORYBOARD_SHOTS), compact=True) - plain
    assert extra <= STORYBOARD_EXTRA_BUDGET, extra


# ---- the soft check -----------------------------------------------------------------------------

BOUNDS = make_bounds(12)
IDS = list(BOUNDS)  # scene-1 ... scene-12; a "story" draft shows scene-1 ... scene-7


def draft_timeline(
    *changes: tuple[int, dict[str, Any]], scenes: dict[str, str] | None = None
) -> SchemaTimeline:
    """A 'story' draft over scene-1..7; `scenes` renames scenes (in the clips and the beats)."""
    edit = tune(*changes)

    def rename(raw: dict[str, Any]) -> None:
        edit(raw)
        for clip in raw["timeline"]["tracks"]["video"]:
            clip["scene_id"] = (scenes or {}).get(clip["scene_id"], clip["scene_id"])
        for beat in raw["beats"]:
            beat["scene_ids"] = [(scenes or {}).get(s, s) for s in beat["scene_ids"]]

    return make_effect_draft(BOUNDS, readable(rename), video_format="story").timeline


def story_board(**over: Any) -> StoryboardDraft:
    """A board that says what a plain 'story' draft over scene-1..7 already is: nothing differs."""
    data = board_of(IDS[:7]).model_dump(mode="json")
    plan = (2000, 4000, 5000, 5000, 4000, 5000, 3000)
    for shot, duration in zip(data["shots"], plan, strict=True):
        shot["duration_ms"] = duration
        for key in ("effect", "look", "transition", "on_screen_text"):
            shot.pop(key, None)
    data.update(over)
    return StoryboardDraft.model_validate(data)


def test_the_scenes_of_a_board_are_its_library_shots_in_order() -> None:
    assert board_scene_ids(story_board()) == IDS[:7]


def test_a_timeline_that_does_what_the_board_says_has_no_deviation() -> None:
    assert plan_deviations(story_board(), draft_timeline()) == []


def test_a_dropped_scene_an_added_scene_and_a_changed_order_are_found() -> None:
    board = story_board()
    dropped = draft_timeline(scenes={"scene-2": "scene-9"})
    assert plan_deviations(board, dropped) == ["scene_dropped:shot_1", "scene_added:scene-9"]
    swapped = draft_timeline(scenes={"scene-1": "scene-2", "scene-2": "scene-1"})
    # each scene keeps the length of the place it moved to
    assert plan_deviations(board, swapped) == [
        "scene_order",
        "duration_changed:shot_0",
        "duration_changed:shot_1",
    ]


def test_a_different_transition_effect_look_or_length_is_found_per_shot() -> None:
    data = story_board().model_dump(mode="json")
    data["shots"][1].update(transition="dissolve", effect="push_in", look="warm")
    data["shots"][2].update(duration_ms=3000)
    board = StoryboardDraft.model_validate(data)
    assert plan_deviations(board, draft_timeline()) == [
        "transition_changed:shot_1",
        "effect_changed:shot_1",
        "look_changed:shot_1",
        "duration_changed:shot_2",
    ]


def test_a_length_within_the_tolerance_is_not_a_deviation() -> None:
    data = story_board().model_dump(mode="json")
    data["shots"][2]["duration_ms"] = 5000 + PLAN_DURATION_TOLERANCE_MS
    assert plan_deviations(StoryboardDraft.model_validate(data), draft_timeline()) == []


def test_the_last_shot_transition_is_not_compared_because_nothing_follows_it() -> None:
    data = story_board().model_dump(mode="json")
    data["shots"][6]["transition"] = "dissolve"
    assert plan_deviations(StoryboardDraft.model_validate(data), draft_timeline()) == []


def test_the_text_on_screen_must_appear_in_a_text_overlay_or_a_label() -> None:
    data = story_board().model_dump(mode="json")
    data["shots"][0]["on_screen_text"] = "Mâm cơm này khiến bạn muốn tan làm sớm"  # the hook
    data["shots"][3]["on_screen_text"] = "Chữ không ai viết"
    found = plan_deviations(StoryboardDraft.model_validate(data), draft_timeline())
    assert found == ["text_changed:shot_3"]


def test_a_dropped_scene_is_not_also_reported_for_its_text_or_length() -> None:
    data = story_board().model_dump(mode="json")
    data["shots"][1].update(on_screen_text="Chữ không ai viết", duration_ms=9000)
    board = StoryboardDraft.model_validate(data)
    found = plan_deviations(board, draft_timeline(scenes={"scene-2": "scene-9"}))
    assert found == ["scene_dropped:shot_1", "scene_added:scene-9"]


def test_the_warning_is_made_only_for_a_difference_nobody_explained() -> None:
    found = ["scene_dropped:shot_1", "scene_added:scene-9"]
    warning = unexplained_warning(found, editor_notes=[])
    assert warning is not None and warning.startswith("plan_deviation: ")
    assert "2" in warning
    assert find_banned_words(warning) == []
    assert unexplained_warning(found, editor_notes=["  "]) == warning
    assert (
        unexplained_warning(found, editor_notes=["Thiếu cảnh nồi kho nên đổi cảnh khác."]) is None
    )
    assert unexplained_warning([], editor_notes=[]) is None


# ---- the service: pinned scenes, the report, the old flow ---------------------------------------

WORLD_ROLES = (
    ("hook", 2000),
    ("preparation", 4000),
    ("food", 5000),
    ("food", 5000),
    ("food", 4000),
    ("experience", 5000),
    ("interaction", 3000),
)


@pytest.fixture
def world(tmp_path: Path) -> World:
    settings = make_settings(tmp_path, planning_seed=7, claude_max_images=12)
    world = World(settings, make_factory(settings), FakeEmbedder())
    world.scenes(24)
    return world


def storyboard_answer(request: ClaudeRequest) -> dict[str, Any]:
    """Seven library shots over the LAST scenes of the shortlist: scenes the timeline would not
    pick on its own, so only the pin can bring them in."""
    assert request.purpose == "storyboard"
    scenes = [item["scene_id"] for item in block(request, "shortlist")][-7:]
    shots = [
        {
            "role": role,
            "scene_id": scene_id,
            "content": f"Cảnh số {index + 1} của mâm cơm",
            "duration_ms": duration,
            "source": "library",
        }
        for index, ((role, duration), scene_id) in enumerate(zip(WORLD_ROLES, scenes, strict=True))
    ]
    return {"summary": "Mâm cơm gia đình từ lúc bày đến lúc ăn", "shots": shots}


def shortlisted_idea(world: World) -> uuid.UUID:
    """An idea whose storyboard waits for staff (what the storyboard job leaves)."""
    world.service(FakeClaudeClient(concepts_for, storyboard_answer)).create_storyboard(
        ContentPillar.FOOD_CRAVING
    )
    with world.factory() as session:
        row = session.scalars(
            select(Concept).where(Concept.status == ConceptStatus.SHORTLISTED)
        ).first()
        assert row is not None
        return row.id


def approved_idea(world: World) -> tuple[uuid.UUID, list[str]]:
    """An idea with a storyboard that staff approved (what the approve route leaves)."""
    concept_id = shortlisted_idea(world)
    with world.factory() as session:
        row = session.get(Concept, concept_id)
        assert row is not None
        row.data = {**(row.data or {}), "storyboard_approved": {"by": "Nguoi dung A", "at": "2026-12-11"}}
        session.commit()
        _, extras = split_concept_data(row.data)
    return concept_id, [shot["scene_id"] for shot in extras["storyboard"]["shots"]]


def report_of(world: World) -> dict[str, Any]:
    with world.factory() as session:
        row = session.scalars(select(Timeline)).one()
        return dict(row.validation_report or {})


def test_an_approved_storyboard_reaches_the_timeline_prompt_and_pins_its_scenes(
    world: World,
) -> None:
    concept_id, board_ids = approved_idea(world)
    seen: list[ClaudeRequest] = []

    def follow(request: ClaudeRequest) -> dict[str, Any]:
        seen.append(request)
        return timeline_for(
            request, scene_ids=[s["scene_id"] for s in block(request, "storyboard")]
        )

    client = FakeClaudeClient(follow)
    timeline = world.service(client).script_existing_concept(concept_id)

    [request] = seen
    assert STORYBOARD_FOLLOW_RULE in request.prompt
    shots = block(request, "storyboard")
    assert [shot["scene_id"] for shot in shots] == board_ids
    # the scenes of the board lead the shortlist, in the board's order
    shortlist = [item["scene_id"] for item in block(request, "shortlist")]
    assert shortlist[: len(board_ids)] == board_ids
    report = report_of(world)
    assert report["plan_deviations"] == []
    assert not any(str(w).startswith("plan_deviation") for w in report["warnings"])
    assert report["prompt_version"] == TIMELINE_PROMPT_VERSION
    assert timeline.validation_status is TimelineValidationStatus.VALID
    assert timeline.data["tracks"]["video"][0]["scene_id"] == board_ids[0]


def test_a_difference_without_an_explanation_is_kept_and_warned_about(world: World) -> None:
    concept_id, board_ids = approved_idea(world)

    # a scene of the shortlist that is not on the board
    replaced = ""

    def drop_one(request: ClaudeRequest) -> dict[str, Any]:
        nonlocal replaced
        ids = [s["scene_id"] for s in block(request, "storyboard")]
        replaced = ids[1] = [s["scene_id"] for s in block(request, "shortlist")][-8]
        return timeline_for(request, scene_ids=ids)

    world.service(FakeClaudeClient(drop_one)).script_existing_concept(concept_id)
    report = report_of(world)
    dropped, added = report["plan_deviations"]
    assert dropped == "scene_dropped:shot_1"
    assert added == f"scene_added:{replaced}"
    [warning] = [w for w in report["warnings"] if str(w).startswith("plan_deviation")]
    assert find_banned_words(warning) == []


def test_a_difference_the_model_explained_is_kept_without_a_warning(world: World) -> None:
    concept_id, _ = approved_idea(world)

    def explained(request: ClaudeRequest) -> dict[str, Any]:
        ids = [s["scene_id"] for s in block(request, "storyboard")]
        ids[1] = [s["scene_id"] for s in block(request, "shortlist")][-8]
        answer = timeline_for(request, scene_ids=ids)
        answer["timeline"]["editor_notes"] = ["Cảnh thứ hai bị thay vì clip cũ hơi rung."]
        return answer

    world.service(FakeClaudeClient(explained)).script_existing_concept(concept_id)
    report = report_of(world)
    assert report["plan_deviations"]
    assert not any(str(w).startswith("plan_deviation") for w in report["warnings"])


def test_a_stored_idea_without_an_approved_storyboard_is_scripted_exactly_as_before(
    world: World,
) -> None:
    seen: list[ClaudeRequest] = []

    def plain(request: ClaudeRequest) -> dict[str, Any]:
        seen.append(request)
        return timeline_for(request)

    timeline = world.service(FakeClaudeClient(concepts_for, plain)).create_draft(
        ContentPillar.FOOD_CRAVING
    )
    [request] = seen
    assert "name=storyboard" not in request.prompt
    assert STORYBOARD_FOLLOW_RULE not in request.prompt
    report = report_of(world)
    assert "plan_deviations" not in report and "plan_warnings" not in report
    assert timeline is not None


def test_a_revision_or_redo_of_a_script_is_not_pinned_to_the_board(world: World) -> None:
    """The board is the first script's brief: "Yêu cầu sửa" works from the old version and its
    notes, and the board's scenes may be the very ones staff want changed."""
    concept_id, _ = approved_idea(world)
    seen: list[ClaudeRequest] = []

    def answer(request: ClaudeRequest) -> dict[str, Any]:
        seen.append(request)
        if "name=storyboard" in request.prompt:
            return timeline_for(
                request, scene_ids=[s["scene_id"] for s in block(request, "storyboard")]
            )
        return timeline_for(request)

    service = world.service(FakeClaudeClient(answer, answer))
    first = service.script_existing_concept(concept_id)
    service.revise_script(first.id, notes="Đổi nhịp cho nhanh hơn")
    assert ["name=storyboard" in request.prompt for request in seen] == [True, False]


def test_a_board_that_is_not_approved_is_not_followed(world: World) -> None:
    concept_id = shortlisted_idea(world)
    seen: list[ClaudeRequest] = []

    def plain(request: ClaudeRequest) -> dict[str, Any]:
        seen.append(request)
        return timeline_for(request)

    # not approved and not proposed: today's rule refuses it, no call is made
    from vian_studio.planning.service import PlanningError

    with pytest.raises(PlanningError):
        world.service(FakeClaudeClient(plain)).script_existing_concept(concept_id)
    assert seen == []
