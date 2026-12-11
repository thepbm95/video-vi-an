"""Revise an idea that has no storyboard yet (phase B, S4b): `POST /concepts/{id}/revise-idea`
queues ONE `CONCEPT_GENERATE` job that rewrites the same idea from staff's note. Nothing is
rewritten here and no new idea is made: the route checks, writes the note as a feedback event and
queues."""

import uuid
from typing import Any

from sqlalchemy import select
from tests.integration.api.conftest import ApiEnv
from tests.integration.api.test_storyboard_routes import events, jobs, seed_idea, status_of, stored

from vian_studio.domain.enums import ConceptStatus, JobStatus
from vian_studio.models import Concept, Job
from vian_studio.planning.display_text import find_banned_words

NOTE = "Mở đầu bằng cảnh khách đang chờ món, bớt nhắc giá"


def revise(env: ApiEnv, concept_id: uuid.UUID, body: Any) -> Any:
    return env.client.post(
        f"/api/concepts/{concept_id}/revise-idea", headers=env.headers, json=body
    )


def seed_open_idea(env: ApiEnv, **extra: Any) -> uuid.UUID:
    concept_id, _ = seed_idea(env, status=ConceptStatus.PROPOSED, board=False, extra=extra or None)
    return concept_id


def test_it_is_404_for_an_unknown_idea(env: ApiEnv) -> None:
    assert revise(env, uuid.uuid4(), {"note": NOTE}).status_code == 404
    assert jobs(env) == []


def test_it_is_409_for_an_idea_that_already_has_a_board_or_is_no_longer_proposed(
    env: ApiEnv,
) -> None:
    with_board, _ = seed_idea(env)  # shortlisted, with a storyboard: that is the board's own route
    refused = revise(env, with_board, {"note": NOTE})
    assert refused.status_code == 409
    assert refused.json()["error"]["code"] == "storyboard_exists"
    assert not find_banned_words(refused.json()["error"]["message"])

    proposed_with_board, _ = seed_idea(env, status=ConceptStatus.PROPOSED)
    assert revise(env, proposed_with_board, {"note": NOTE}).status_code == 409
    for status in (ConceptStatus.VALIDATED, ConceptStatus.REJECTED):
        gone, _ = seed_idea(env, status=status, board=False)
        response = revise(env, gone, {"note": NOTE})
        assert response.status_code == 409
        assert response.json()["error"]["code"] == "concept_not_proposed"
        assert not find_banned_words(response.json()["error"]["message"])
    assert jobs(env) == [] and events(env) == []


def test_it_is_422_for_a_note_that_is_empty_too_long_or_not_alone(env: ApiEnv) -> None:
    concept_id = seed_open_idea(env)
    assert revise(env, concept_id, {}).status_code == 422
    assert revise(env, concept_id, {"note": ""}).status_code == 422
    assert revise(env, concept_id, {"note": "   \n "}).status_code == 422
    assert revise(env, concept_id, {"note": "x" * 1001}).status_code == 422
    assert revise(env, concept_id, {"note": NOTE, "auto_script": True}).status_code == 422
    assert revise(env, concept_id, {"note": 5}).status_code == 422
    assert jobs(env) == [] and events(env) == []


def test_it_queues_one_job_with_the_new_payload_key_and_writes_the_note_as_an_event(
    env: ApiEnv,
) -> None:
    concept_id = seed_open_idea(env)
    before = stored(env, concept_id)
    response = revise(env, concept_id, {"note": f"  {NOTE}  "})
    assert response.status_code == 202, response.text
    [job] = jobs(env)
    assert response.json()["id"] == str(job.id)
    payload = dict(job.payload)
    batch_id = payload["revise_idea"].pop("batch_id")
    assert payload == {
        "concept_id": str(concept_id),
        "auto_script": False,
        "revise_idea": {"note": NOTE},
    }
    assert job.dedupe_key == f"revise_idea:{concept_id}"

    [event] = events(env)
    assert (event.source, event.kind, event.status) == ("storyboard", "storyboard_note", "sent")
    assert event.concept_id == concept_id and event.target_ref == "idea"
    assert event.reason_text == NOTE and str(event.batch_id) == batch_id
    assert event.actor_name == "Nguoi dung A"
    # the route rewrites nothing: the idea is exactly as it was until the worker runs
    assert stored(env, concept_id) == before
    assert status_of(env, concept_id) is ConceptStatus.PROPOSED


def test_it_works_for_an_idea_the_owner_typed_too(env: ApiEnv) -> None:
    concept_id = seed_open_idea(env, origin="user_idea", idea={"text": "Ý của chủ", "shots": []})
    assert revise(env, concept_id, {"note": NOTE}).status_code == 202


def test_a_second_note_waits_for_the_first_rewrite_to_end(env: ApiEnv) -> None:
    concept_id = seed_open_idea(env)
    assert revise(env, concept_id, {"note": NOTE}).status_code == 202
    again = revise(env, concept_id, {"note": "Ngắn hơn nữa"})
    assert again.status_code == 409
    assert again.json()["error"]["code"] == "storyboard_busy"
    assert len(jobs(env)) == 1 and len(events(env)) == 1
    # the late storyboard waits as well: the idea is being rewritten
    late = env.client.post(f"/api/concepts/{concept_id}/storyboard", headers=env.headers)
    assert late.status_code == 409

    with env.factory() as session:
        for job in session.scalars(select(Job)):
            job.status = JobStatus.SUCCEEDED
        session.commit()
    assert revise(env, concept_id, {"note": "Ngắn hơn nữa"}).status_code == 202


def test_the_note_does_not_end_up_in_the_idea_before_the_ai_has_rewritten_it(env: ApiEnv) -> None:
    concept_id = seed_open_idea(env)
    revise(env, concept_id, {"note": NOTE})
    with env.factory() as session:
        row = session.get(Concept, concept_id)
        assert row is not None and NOTE not in str(row.data) and NOTE not in row.summary
