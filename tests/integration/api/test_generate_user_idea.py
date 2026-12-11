"""POST /concepts/generate with user_idea (phase B, I1): the owner's typed idea goes into the job;
a blank or over-long one is refused with 422; a request without it is the job it always was."""

from typing import Any

from sqlalchemy import select
from tests.integration.api.conftest import ApiEnv

from vian_studio.domain.enums import JobKind
from vian_studio.models import Job


def jobs(env: ApiEnv) -> list[Job]:
    with env.factory() as session:
        rows = list(session.scalars(select(Job).where(Job.kind == JobKind.CONCEPT_GENERATE)))
        session.expunge_all()
    return rows


def post(env: ApiEnv, body: dict[str, object]) -> Any:
    return env.client.post("/api/concepts/generate", headers=env.headers, json=body)


def test_the_idea_goes_into_the_payload_trimmed_and_the_key_names_it(env: ApiEnv) -> None:
    response = post(env, {"pillar": "brand_story", "user_idea": "  Quay nồi kho sôi.  "})
    assert response.status_code == 202
    [job] = jobs(env)
    assert dict(job.payload) == {"pillar": "brand_story", "user_idea": "Quay nồi kho sôi."}
    assert job.dedupe_key.startswith("manual:brand_story:idea-")
    assert dict(job.payload).get("drafts") is None


def test_the_same_idea_twice_is_one_job_and_another_idea_is_another(env: ApiEnv) -> None:
    first = post(env, {"user_idea": "Quay nồi kho sôi."})
    again = post(env, {"user_idea": "Quay nồi kho sôi."})
    other = post(env, {"user_idea": "Quay bàn tay gắp cá."})
    assert first.json()["id"] == again.json()["id"] != other.json()["id"]
    assert len(jobs(env)) == 2


def test_the_idea_is_not_mixed_up_with_the_plain_job_of_the_same_pillar(env: ApiEnv) -> None:
    plain = post(env, {"pillar": "brand_story"})
    idea = post(env, {"pillar": "brand_story", "user_idea": "Quay nồi kho sôi."})
    assert plain.json()["id"] != idea.json()["id"]


def test_auto_script_false_rides_along_and_drafts_are_dropped(env: ApiEnv) -> None:
    post(env, {"user_idea": "Quay nồi kho sôi.", "auto_script": False, "drafts": 3})
    [job] = jobs(env)
    assert dict(job.payload) == {"user_idea": "Quay nồi kho sôi.", "auto_script": False}


def test_a_blank_idea_is_refused(env: ApiEnv) -> None:
    for blank in ("", "   ", "\n\t"):
        response = post(env, {"pillar": "brand_story", "user_idea": blank})
        assert response.status_code == 422, blank
    assert jobs(env) == []


def test_an_idea_over_1500_characters_is_refused_and_1500_is_fine(env: ApiEnv) -> None:
    assert post(env, {"user_idea": "x" * 1501}).status_code == 422
    assert jobs(env) == []
    assert post(env, {"user_idea": "x" * 1500}).status_code == 202


def test_the_idea_must_be_text(env: ApiEnv) -> None:
    assert post(env, {"user_idea": 5}).status_code == 422
    assert post(env, {"user_idea": ["a"]}).status_code == 422


def test_without_an_idea_the_job_is_exactly_the_old_one(env: ApiEnv) -> None:
    assert post(env, {"pillar": "brand_story", "user_idea": None}).status_code == 202
    [job] = jobs(env)
    assert dict(job.payload) == {"pillar": "brand_story"}
    assert job.dedupe_key == "manual:brand_story"
