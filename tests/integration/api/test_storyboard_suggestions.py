"""Staff's decision on a 3D / Flow suggestion of the storyboard (phase B, S4b): "Dùng" or "Bỏ qua"
is kept in the board (`Shot.suggestions[].used`) and written as an `ai_suggestion` feedback event.
Using a Flow suggestion only marks the intent: no Flow package is made here (that route asks for
the cost to be confirmed)."""

import copy
import uuid
from typing import Any

from sqlalchemy import select
from tests.integration.api.conftest import ApiEnv
from tests.integration.api.test_storyboard_routes import (
    DOI,
    events,
    get,
    jobs,
    put_review,
    seed_idea,
    status_of,
    stored,
)

from vian_studio.domain.enums import ConceptStatus, JobStatus
from vian_studio.models import Concept, FeedbackEvent, Job
from vian_studio.planning.display_text import find_banned_words

FLOW = {"kind": "flow", "value": "Cận cảnh nước sốt rưới lên đĩa", "reason": "Còn thiếu cảnh rưới"}


def url(concept_id: uuid.UUID, shot: int, item: int) -> str:
    return f"/api/concepts/{concept_id}/storyboard/suggestions/{shot}/{item}"


def decide(env: ApiEnv, concept_id: uuid.UUID, shot: int, item: int, used: Any) -> Any:
    return env.client.put(url(concept_id, shot, item), headers=env.headers, json={"used": used})


def add_flow_suggestion(env: ApiEnv, concept_id: uuid.UUID) -> None:
    """The first shot gets a second suggestion (a Flow one) after its 3D one."""
    with env.factory() as session:
        concept = session.get(Concept, concept_id)
        assert concept is not None and concept.data is not None
        data = copy.deepcopy(dict(concept.data))
        data["storyboard"]["shots"][0]["suggestions"].append(dict(FLOW))
        concept.data = data
        session.commit()


def suggestion_events(env: ApiEnv) -> list[FeedbackEvent]:
    return [e for e in events(env) if e.kind == "ai_suggestion"]


# ---- where it is refused ------------------------------------------------------------------------


def test_it_is_404_for_what_does_not_exist(env: ApiEnv) -> None:
    assert decide(env, uuid.uuid4(), 0, 0, True).status_code == 404
    concept_id, _ = seed_idea(env)
    assert decide(env, concept_id, 3, 0, True).status_code == 404  # the board has 3 shots: 0..2
    assert decide(env, concept_id, 0, 1, True).status_code == 404  # one suggestion on shot 0
    assert decide(env, concept_id, 1, 0, True).status_code == 404  # shot 1 has none
    assert events(env) == []


def test_it_is_409_without_a_board_and_after_the_idea_left_the_review(env: ApiEnv) -> None:
    no_board, _ = seed_idea(env, status=ConceptStatus.PROPOSED, board=False)
    assert decide(env, no_board, 0, 0, True).status_code == 409
    scripted, _ = seed_idea(env, status=ConceptStatus.VALIDATED)
    refused = decide(env, scripted, 0, 0, True)
    assert refused.status_code == 409
    assert not find_banned_words(refused.json()["error"]["message"])
    assert events(env) == []


def test_it_is_422_for_a_body_that_is_not_a_yes_or_no(env: ApiEnv) -> None:
    concept_id, _ = seed_idea(env)
    assert decide(env, concept_id, 0, 0, "co").status_code == 422
    assert decide(env, concept_id, 0, 0, None).status_code == 422
    assert decide(env, concept_id, -1, 0, True).status_code == 422
    bad = env.client.put(url(concept_id, 0, 0), headers=env.headers, json={"used": True, "x": 1})
    assert bad.status_code == 422
    assert env.client.put(url(concept_id, 0, 0), headers=env.headers, json={}).status_code == 422
    assert events(env) == []


def test_it_cannot_change_while_the_ai_is_working_on_the_board(env: ApiEnv) -> None:
    concept_id, _ = seed_idea(env)
    put_review(env, concept_id, {"shots": [DOI]})
    assert (
        env.client.post(
            f"/api/concepts/{concept_id}/storyboard/revise", headers=env.headers
        ).status_code
        == 202
    )
    assert decide(env, concept_id, 0, 0, True).status_code == 409
    with env.factory() as session:
        for job in session.scalars(select(Job)):
            job.status = JobStatus.SUCCEEDED
        session.commit()
    assert decide(env, concept_id, 0, 0, True).status_code == 200


# ---- Dùng / Bỏ qua ------------------------------------------------------------------------------


def test_using_a_suggestion_is_kept_in_the_board_and_written_as_a_hop_event(env: ApiEnv) -> None:
    concept_id, library = seed_idea(env)
    response = decide(env, concept_id, 0, 0, True)
    assert response.status_code == 200, response.text
    [suggestion] = response.json()["shots"][0]["suggestions"]
    assert suggestion == {
        "kind": "threejs",
        "value": "steam3",
        "reason": "Hơi nóng bay lên",
        "used": True,
    }
    # kept: a fresh read shows it, and the stored board is as compact as before
    assert get(env, concept_id).json()["shots"][0]["suggestions"][0]["used"] is True
    assert stored(env, concept_id)["storyboard"]["shots"][0]["suggestions"][0]["used"] is True

    [event] = suggestion_events(env)
    assert (event.source, event.kind, event.verdict, event.status) == (
        "storyboard",
        "ai_suggestion",
        "hop",
        "applied",
    )
    assert event.concept_id == concept_id and event.shot_index == 0
    assert event.scene_ref == library.scene_ids[0]
    assert event.target_ref == "suggestion:shot0:0"
    assert event.actor_name == "Nguoi dung A"
    assert event.before == {"used": False, "kind": "threejs", "value": "steam3"}
    assert event.after == {"used": True, "kind": "threejs", "value": "steam3"}


def test_skipping_a_suggestion_is_a_bo_event_and_changes_nothing_else(env: ApiEnv) -> None:
    concept_id, _ = seed_idea(env)
    before = stored(env, concept_id)
    response = decide(env, concept_id, 0, 0, False)
    assert response.status_code == 200, response.text
    assert response.json()["shots"][0]["suggestions"][0]["used"] is False
    [event] = suggestion_events(env)
    assert event.verdict == "bo"
    assert event.before == {"used": False, "kind": "threejs", "value": "steam3"}
    assert event.after == {"used": False, "kind": "threejs", "value": "steam3"}
    assert stored(env, concept_id) == before  # the board is byte for byte what it was


def test_taking_a_decision_back_writes_a_new_event_and_the_same_decision_twice_writes_none(
    env: ApiEnv,
) -> None:
    concept_id, _ = seed_idea(env)
    decide(env, concept_id, 0, 0, True)
    decide(env, concept_id, 0, 0, True)  # nothing changed
    assert [e.verdict for e in suggestion_events(env)] == ["hop"]
    decide(env, concept_id, 0, 0, False)  # "Hoàn tác" / "Bỏ qua"
    rows = suggestion_events(env)
    assert [e.verdict for e in rows] == ["hop", "bo"]
    assert rows[1].before is not None and rows[1].before["used"] is True
    assert "used" not in stored(env, concept_id)["storyboard"]["shots"][0]["suggestions"][0]
    decide(env, concept_id, 0, 0, False)
    assert len(suggestion_events(env)) == 2


def test_each_suggestion_of_a_shot_is_decided_on_its_own(env: ApiEnv) -> None:
    concept_id, _ = seed_idea(env)
    add_flow_suggestion(env, concept_id)
    decide(env, concept_id, 0, 1, True)
    first, second = get(env, concept_id).json()["shots"][0]["suggestions"]
    assert (first["used"], second["used"]) == (False, True)
    [event] = suggestion_events(env)
    assert event.target_ref == "suggestion:shot0:1"
    assert event.after == {"used": True, "kind": "flow", "value": FLOW["value"]}


def test_using_a_flow_suggestion_only_marks_the_intent(env: ApiEnv) -> None:
    concept_id, _ = seed_idea(env)
    add_flow_suggestion(env, concept_id)
    assert decide(env, concept_id, 0, 1, True).status_code == 200
    assert jobs(env) == []  # no Flow package, no job: those need the cost to be confirmed
    assert status_of(env, concept_id) is ConceptStatus.SHORTLISTED
    assert stored(env, concept_id)["storyboard"]["shots"][0]["suggestions"][1]["used"] is True


def test_a_decision_does_not_touch_the_review_nor_the_approval(env: ApiEnv) -> None:
    concept_id, _ = seed_idea(env)
    put_review(env, concept_id, {"shots": [DOI], "note": "Nhịp hơi chậm"})
    marks = [e.status for e in events(env) if e.kind != "ai_suggestion"]
    decide(env, concept_id, 0, 0, True)
    assert [e.status for e in events(env) if e.kind != "ai_suggestion"] == marks
    body = get(env, concept_id).json()
    assert body["review"]["shots"][0]["verdict"] == "doi" and body["approved"] is False


def test_a_board_without_decisions_is_read_exactly_as_before(env: ApiEnv) -> None:
    concept_id, _ = seed_idea(env)
    body = get(env, concept_id).json()
    assert body["shots"][0]["suggestions"][0]["used"] is False
    assert suggestion_events(env) == []
