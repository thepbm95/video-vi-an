"""Generate with a video format and a clip source; the format shows on ideas and scripts."""

import uuid
from typing import Any

from sqlalchemy import select
from tests.helpers.scenes import add_scene, add_source
from tests.integration.api.conftest import ApiEnv
from tests.integration.api.seeds import seed_draft

from vian_studio.domain.enums import ConceptStatus, ContentPillar, JobKind, SourceStatus
from vian_studio.models import Concept, Job


def payloads(env: ApiEnv) -> list[dict[str, object]]:
    with env.factory() as session:
        return [
            dict(job.payload)
            for job in session.scalars(select(Job).where(Job.kind == JobKind.CONCEPT_GENERATE))
        ]


def ready_source(env: ApiEnv, status: SourceStatus = SourceStatus.INDEXED) -> uuid.UUID:
    source = add_source(env.settings, env.factory, status=status)
    add_scene(env.settings, env.factory, source, start_ms=0)
    return source


def post(env: ApiEnv, body: dict[str, object]) -> Any:
    return env.client.post("/api/concepts/generate", headers=env.headers, json=body)


def test_a_format_reaches_the_job_and_is_its_own_request(env: ApiEnv) -> None:
    plain = post(env, {})
    top3 = post(env, {"format": "top3"})
    assert top3.status_code == 202
    assert top3.json()["id"] != plain.json()["id"]
    assert sorted(map(str, payloads(env))) == ["{'format': 'top3'}", "{}"]


def test_an_unknown_format_is_refused(env: ApiEnv) -> None:
    assert post(env, {"format": "dance"}).status_code == 422


def test_a_format_of_another_pillar_is_refused_in_plain_words(env: ApiEnv) -> None:
    response = post(env, {"format": "space", "pillar": "food_craving"})
    assert response.status_code == 422
    error = response.json()["error"]
    assert error["code"] == "format_pillar_mismatch"
    assert "Kiểu video này không hợp với chủ đề" in error["message"]
    assert post(env, {"format": "kitchen", "pillar": "brand_story"}).status_code == 202


def test_only_new_and_new_plus_old_carry_their_window(env: ApiEnv) -> None:
    post(env, {"source_scope": {"mode": "new"}})
    post(env, {"source_scope": {"mode": "mixed", "days": 30}})
    post(env, {"source_scope": {"mode": "all"}})  # same as no scope: deduplicated with {}
    post(env, {})
    assert sorted(map(str, payloads(env))) == [
        "{'source_scope': {'mode': 'mixed', 'days': 30}}",
        "{'source_scope': {'mode': 'new', 'days': 14}}",
        "{}",
    ]
    assert post(env, {"source_scope": {"mode": "new", "days": 10}}).status_code == 422


def test_picked_clips_are_sent_sorted_and_must_be_ready(env: ApiEnv) -> None:
    first, second = ready_source(env), ready_source(env, SourceStatus.ELIGIBLE)
    ok = post(env, {"source_scope": {"mode": "pick", "source_ids": [str(second), str(first)]}})
    assert ok.status_code == 202
    assert payloads(env) == [
        {"source_scope": {"mode": "pick", "source_ids": sorted([str(first), str(second)])}}
    ]
    unfinished = ready_source(env, SourceStatus.DOWNLOADED)
    for ids in ([str(unfinished)], [str(uuid.uuid4())]):
        response = post(env, {"source_scope": {"mode": "pick", "source_ids": ids}})
        assert response.status_code == 422
        assert response.json()["error"]["code"] == "sources_not_ready"


def test_pick_needs_one_to_fifty_distinct_ids_and_only_pick_takes_ids(env: ApiEnv) -> None:
    source = str(ready_source(env))
    bad = [
        {"mode": "pick"},
        {"mode": "pick", "source_ids": []},
        {"mode": "pick", "source_ids": [source, source]},
        {"mode": "pick", "source_ids": [str(uuid.uuid4()) for _ in range(51)]},
        {"mode": "new", "source_ids": [source]},
    ]
    for scope in bad:
        assert post(env, {"source_scope": scope}).status_code == 422, scope


def test_ideas_and_scripts_show_their_format(env: ApiEnv) -> None:
    with env.factory() as session:
        session.add_all(
            [
                Concept(pillar=ContentPillar.FOOD_CRAVING, prompt_version="t", summary="a",
                        data={"format": "kitchen"}, status=ConceptStatus.PROPOSED),
                Concept(pillar=ContentPillar.BRAND_STORY, prompt_version="t", summary="b",
                        data={}, status=ConceptStatus.PROPOSED),
            ]
        )  # fmt: skip
        session.commit()
    formats = sorted(c["format"] for c in env.client.get("/api/concepts").json())
    assert formats == ["kitchen", "space"]
    old = seed_draft(env)  # stored before formats: read as the pillar formula
    new = seed_draft(env, report={"format": "slow_closeup"}, video_format="slow_closeup")
    items = {i["id"]: i for i in env.client.get("/api/timelines").json()["items"]}
    assert items[str(old.timeline_id)]["format"] == "story"
    assert items[str(new.timeline_id)]["format"] == "slow_closeup"
    detail = env.client.get(f"/api/timelines/{new.timeline_id}").json()
    assert detail["format"] == "slow_closeup"


def test_a_bad_pick_is_explained_in_plain_vietnamese(env: ApiEnv) -> None:
    response = post(env, {"source_scope": {"mode": "pick", "source_ids": []}})
    assert response.status_code == 422
    [detail] = response.json()["error"]["details"]
    assert detail["message"] == "Tự chọn clip: chọn từ 1 đến 50 clip."
    many = [str(uuid.uuid4()) for _ in range(51)]
    response = post(env, {"source_scope": {"mode": "pick", "source_ids": many}})
    assert "từ 1 đến 50 clip" in response.json()["error"]["details"][0]["message"]
