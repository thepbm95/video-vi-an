"""POST /concepts/generate with auto_script: false asks the worker for a storyboard; true (the
default) leaves the job exactly as it was."""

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


def test_auto_script_true_or_absent_leaves_the_job_unchanged(env: ApiEnv) -> None:
    plain = post(env, {"pillar": "food_craving", "drafts": 2})
    explicit = post(env, {"pillar": "food_craving", "drafts": 2, "auto_script": True})
    assert plain.status_code == explicit.status_code == 202
    assert plain.json()["id"] == explicit.json()["id"]  # the same request: deduplicated
    [job] = jobs(env)
    assert dict(job.payload) == {"pillar": "food_craving", "drafts": 2}
    assert job.dedupe_key == "manual:food_craving:2"


def test_auto_script_false_is_its_own_job_with_the_flag_in_the_payload(env: ApiEnv) -> None:
    plain = post(env, {"pillar": "brand_story"})
    board = post(env, {"pillar": "brand_story", "auto_script": False, "drafts": 3})
    assert board.status_code == 202
    assert board.json()["id"] != plain.json()["id"]
    by_key = {job.dedupe_key: job for job in jobs(env)}
    assert dict(by_key["manual:brand_story"].payload) == {"pillar": "brand_story"}
    assert dict(by_key["manual:brand_story:storyboard"].payload) == {
        "pillar": "brand_story",
        "auto_script": False,
    }


def test_auto_script_must_be_a_boolean(env: ApiEnv) -> None:
    assert post(env, {"auto_script": "maybe"}).status_code == 422
