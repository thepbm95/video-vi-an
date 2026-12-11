"""Concept generation, timelines, lineage, render enqueue, jobs and settings endpoints."""

import copy
import uuid
from typing import Any

import pytest
from sqlalchemy import select
from tests.integration.api.conftest import ApiEnv, ApiEnvBuilder
from tests.integration.api.seeds import seed_draft, seed_render

from vian_studio.domain.enums import (
    ConceptStatus,
    ContentPillar,
    JobKind,
    JobStatus,
    RenderStatus,
)
from vian_studio.models import Concept, Job, Scene, Setting, Timeline
from vian_studio.planning.scripting import SCRIPTING_FROM_KEY, SCRIPTING_JOB_KEY


def _jobs(env: ApiEnv, kind: JobKind) -> list[Job]:
    with env.factory() as session:
        rows = list(session.scalars(select(Job).where(Job.kind == kind)))
        session.expunge_all()
        return rows


# ------------------------------------------------------------------------------ concepts


def test_generate_concepts_queues_a_job(env: ApiEnv) -> None:
    response = env.client.post("/api/concepts/generate", headers=env.headers, json={})
    assert response.status_code == 202
    assert response.json()["kind"] == "concept_generate"
    [job] = _jobs(env, JobKind.CONCEPT_GENERATE)
    assert job.payload == {}
    again = env.client.post("/api/concepts/generate", headers=env.headers, json={})
    assert again.json()["id"] == response.json()["id"]


def test_generate_can_ask_for_several_scripts_in_one_job(env: ApiEnv) -> None:
    one = env.client.post("/api/concepts/generate", headers=env.headers, json={"drafts": 1})
    assert one.status_code == 202
    three = env.client.post("/api/concepts/generate", headers=env.headers, json={"drafts": 3})
    assert three.status_code == 202
    # A different count is a different job (the one-script job is still queued), not a duplicate.
    assert three.json()["id"] != one.json()["id"]
    payloads = sorted(str(job.payload) for job in _jobs(env, JobKind.CONCEPT_GENERATE))
    assert payloads == ["{'drafts': 3}", "{}"]
    again = env.client.post("/api/concepts/generate", headers=env.headers, json={"drafts": 3})
    assert again.json()["id"] == three.json()["id"]


def test_generate_can_be_scoped_to_a_batch_of_clips_with_a_campaign_note(env: ApiEnv) -> None:
    body = {
        "drafts": 2,
        "source_caption_prefix": "clip-0",
        "campaign_note": "Món mới: Chả cá lăng, có ở cả 2 cơ sở.",
    }
    response = env.client.post("/api/concepts/generate", headers=env.headers, json=body)
    assert response.status_code == 202
    [job] = _jobs(env, JobKind.CONCEPT_GENERATE)
    assert job.payload == {
        "drafts": 2,
        "source_caption_prefix": "clip-0",
        "campaign_note": "Món mới: Chả cá lăng, có ở cả 2 cơ sở.",
    }
    # The same batch asked again is a duplicate; another batch or another note is not.
    again = env.client.post("/api/concepts/generate", headers=env.headers, json=body)
    assert again.json()["id"] == response.json()["id"]
    other = env.client.post(
        "/api/concepts/generate",
        headers=env.headers,
        json={**body, "source_caption_prefix": "1793999999"},
    )
    assert other.json()["id"] != response.json()["id"]


def test_generate_rejects_an_empty_batch_prefix(env: ApiEnv) -> None:
    response = env.client.post(
        "/api/concepts/generate", headers=env.headers, json={"source_caption_prefix": " "}
    )
    assert response.status_code == 422


def _add_concept(env: ApiEnv, status: ConceptStatus) -> uuid.UUID:
    with env.factory() as session:
        concept = Concept(
            pillar=ContentPillar.FOOD_CRAVING,
            prompt_version="test",
            summary="Ý tưởng thử\nHook: thử\nTóm tắt",
            data={},
            status=status,
        )
        session.add(concept)
        session.commit()
        return concept.id


def test_script_concept_queues_one_job_for_a_proposed_idea(env: ApiEnv) -> None:
    concept_id = _add_concept(env, ConceptStatus.PROPOSED)
    response = env.client.post(f"/api/concepts/{concept_id}/script", headers=env.headers)
    assert response.status_code == 202
    assert response.json()["kind"] == "concept_generate"
    [job] = _jobs(env, JobKind.CONCEPT_GENERATE)
    assert job.payload == {"concept_id": str(concept_id)}
    again = env.client.post(f"/api/concepts/{concept_id}/script", headers=env.headers)
    assert again.json()["id"] == response.json()["id"]


def test_script_concept_refuses_unknown_and_already_scripted_ideas(env: ApiEnv) -> None:
    missing = env.client.post(f"/api/concepts/{uuid.uuid4()}/script", headers=env.headers)
    assert missing.status_code == 404
    scripted = _add_concept(env, ConceptStatus.VALIDATED)
    refused = env.client.post(f"/api/concepts/{scripted}/script", headers=env.headers)
    assert refused.status_code == 409
    assert refused.json()["error"]["code"] == "concept_not_proposed"
    assert _jobs(env, JobKind.CONCEPT_GENERATE) == []


def _add_scripting(env: ApiEnv, data: dict[str, Any] | None = None) -> uuid.UUID:
    """An idea left in SCRIPTING (its script job died), as a worker crash leaves it."""
    with env.factory() as session:
        concept = Concept(
            pillar=ContentPillar.FOOD_CRAVING,
            prompt_version="test",
            summary="Ý tưởng thử\nHook: thử\nTóm tắt",
            data=data or {},
            status=ConceptStatus.SCRIPTING,
        )
        session.add(concept)
        session.commit()
        return concept.id


def _add_script_job(env: ApiEnv, concept_id: uuid.UUID, status: JobStatus) -> uuid.UUID:
    job = Job(
        kind=JobKind.CONCEPT_GENERATE,
        dedupe_key=f"script:{concept_id}",
        payload={"concept_id": str(concept_id)},
        status=status,
    )
    with env.factory() as session:
        session.add(job)
        session.commit()
        return job.id


def _held_idea(env: ApiEnv, job_status: JobStatus) -> tuple[uuid.UUID, uuid.UUID]:
    """An idea SCRIPTING and held by one script job in `job_status` (what the worker records)."""
    concept_id = _add_scripting(env)
    job_id = _add_script_job(env, concept_id, job_status)
    with env.factory() as session:
        concept = session.get(Concept, concept_id)
        assert concept is not None
        concept.data = {SCRIPTING_FROM_KEY: "proposed", SCRIPTING_JOB_KEY: str(job_id)}
        session.commit()
    return concept_id, job_id


def _concept_status(env: ApiEnv, concept_id: uuid.UUID) -> ConceptStatus:
    with env.factory() as session:
        concept = session.get(Concept, concept_id)
        assert concept is not None
        return concept.status


def test_script_concept_unsticks_an_idea_left_scripting_when_no_job_is_active(env: ApiEnv) -> None:
    concept_id = _add_scripting(env)
    response = env.client.post(f"/api/concepts/{concept_id}/script", headers=env.headers)
    assert response.status_code == 202
    [job] = _jobs(env, JobKind.CONCEPT_GENERATE)
    assert job.status is JobStatus.QUEUED
    assert _concept_status(env, concept_id) is ConceptStatus.PROPOSED


@pytest.mark.parametrize("status", [JobStatus.QUEUED, JobStatus.RUNNING])
def test_script_concept_refused_while_its_script_job_is_active(
    env: ApiEnv, status: JobStatus
) -> None:
    concept_id = _add_scripting(env)
    _add_script_job(env, concept_id, status)
    response = env.client.post(f"/api/concepts/{concept_id}/script", headers=env.headers)
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "concept_not_proposed"
    assert _concept_status(env, concept_id) is ConceptStatus.SCRIPTING
    assert len(_jobs(env, JobKind.CONCEPT_GENERATE)) == 1


@pytest.mark.parametrize(
    "data",
    [
        {"scripting_from": "shortlisted"},  # recorded when the script started
        {"storyboard_approved": {"by": "test", "at": "2026-12-10T00:00:00"}},  # older row
    ],
)
def test_script_concept_puts_back_the_approved_status_it_had(
    env: ApiEnv, data: dict[str, Any]
) -> None:
    concept_id = _add_scripting(env, data)
    response = env.client.post(f"/api/concepts/{concept_id}/script", headers=env.headers)
    # Not proposed any more: an approved storyboard is scripted by its own approval route.
    assert response.status_code == 409
    assert _concept_status(env, concept_id) is ConceptStatus.SHORTLISTED
    assert _jobs(env, JobKind.CONCEPT_GENERATE) == []


@pytest.mark.parametrize("job_status", [JobStatus.QUEUED, JobStatus.RUNNING])
def test_script_concept_refused_while_the_job_holding_the_idea_is_active(
    env: ApiEnv, job_status: JobStatus
) -> None:
    concept_id, job_id = _held_idea(env, job_status)
    response = env.client.post(f"/api/concepts/{concept_id}/script", headers=env.headers)
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "concept_not_proposed"
    assert _concept_status(env, concept_id) is ConceptStatus.SCRIPTING
    assert [job.id for job in _jobs(env, JobKind.CONCEPT_GENERATE)] == [job_id]


@pytest.mark.parametrize("job_status", [JobStatus.FAILED, JobStatus.CANCELLED, JobStatus.SUCCEEDED])
def test_script_concept_takes_back_an_idea_whose_holder_has_ended(
    env: ApiEnv, job_status: JobStatus
) -> None:
    concept_id, _ = _held_idea(env, job_status)
    response = env.client.post(f"/api/concepts/{concept_id}/script", headers=env.headers)
    assert response.status_code == 202
    assert _concept_status(env, concept_id) is ConceptStatus.PROPOSED
    with env.factory() as session:
        concept = session.get(Concept, concept_id)
        assert concept is not None
        assert SCRIPTING_JOB_KEY not in (concept.data or {})
    assert sorted(job.status for job in _jobs(env, JobKind.CONCEPT_GENERATE)) == sorted(
        [job_status, JobStatus.QUEUED]
    )


def test_script_concept_takes_back_an_idea_whose_holder_is_gone(env: ApiEnv) -> None:
    concept_id = _add_scripting(env, {SCRIPTING_JOB_KEY: str(uuid.uuid4())})
    response = env.client.post(f"/api/concepts/{concept_id}/script", headers=env.headers)
    assert response.status_code == 202
    assert _concept_status(env, concept_id) is ConceptStatus.PROPOSED


@pytest.mark.parametrize("drafts", [0, 6, -1])
def test_generate_refuses_an_out_of_range_script_count(env: ApiEnv, drafts: int) -> None:
    response = env.client.post(
        "/api/concepts/generate", headers=env.headers, json={"drafts": drafts}
    )
    assert response.status_code == 422
    assert _jobs(env, JobKind.CONCEPT_GENERATE) == []


def test_generate_accepts_a_content_pillar_but_never_trend(env: ApiEnv) -> None:
    ok = env.client.post(
        "/api/concepts/generate", headers=env.headers, json={"pillar": "brand_story"}
    )
    assert ok.status_code == 202
    assert _jobs(env, JobKind.CONCEPT_GENERATE)[0].payload == {"pillar": "brand_story"}
    trend = env.client.post("/api/concepts/generate", headers=env.headers, json={"pillar": "trend"})
    assert trend.status_code == 422


def test_generating_does_no_heavy_work_in_the_request(env: ApiEnv) -> None:
    env.client.post("/api/concepts/generate", headers=env.headers, json={})
    [job] = _jobs(env, JobKind.CONCEPT_GENERATE)
    assert job.status is JobStatus.QUEUED  # only the worker plans


# ------------------------------------------------------------------------------ timelines


def test_timeline_list_and_detail(env: ApiEnv) -> None:
    draft = seed_draft(env)
    listing = env.client.get("/api/timelines").json()
    assert listing["total"] == 1
    item = listing["items"][0]
    assert item["id"] == str(draft.timeline_id)
    assert item["script_id"] == str(draft.script_id)
    assert item["pillar"] == "food_craving"

    detail = env.client.get(f"/api/timelines/{draft.timeline_id}").json()
    assert detail["hook"]
    assert detail["caption"]
    assert detail["duration_ms"] > 0
    assert len(detail["lineage"]["clips"]) >= 5
    assert env.client.get(f"/api/timelines/{uuid.uuid4()}").status_code == 404


def test_lineage_walks_draft_to_scenes_to_source_clips(env: ApiEnv) -> None:
    draft = seed_draft(env)
    lineage = env.client.get(f"/api/timelines/{draft.timeline_id}/lineage").json()
    assert lineage["timeline_id"] == str(draft.timeline_id)
    clips = lineage["clips"]
    assert [c["index"] for c in clips] == list(range(len(clips)))
    for clip in clips:
        bounds = draft.library.bounds[clip["scene_id"]]
        assert clip["scene"]["start_ms"] == bounds.start_ms
        assert clip["scene"]["end_ms"] == bounds.end_ms
        assert clip["source"]["id"] == bounds.source_video_id
        assert clip["source"]["media_url"] == f"/api/media/source-{bounds.source_video_id}"
        assert clip["duration_ms"] == clip["source_out_ms"] - clip["source_in_ms"]


def _store_collage(
    env: ApiEnv, timeline_id: uuid.UUID, index: int, panels: list[dict[str, Any]]
) -> None:
    """Give the stored timeline's clip `index` a grid4 layout with `panels`, as the planner does."""
    with env.factory() as session:
        row = session.get(Timeline, timeline_id)
        assert row is not None
        data = copy.deepcopy(row.data)
        data["tracks"]["video"][index].update(layout="grid4", panels=panels)
        row.data = data
        session.commit()


def _give_keyframes(env: ApiEnv, scene_id: str, count: int) -> None:
    with env.factory() as session:
        scene = session.get(Scene, uuid.UUID(scene_id))
        assert scene is not None
        scene.keyframes = [f"frame-{n}.jpg" for n in range(count)]
        session.commit()


def _panel(start_ms: int, scene_id: str, label: str | None = None) -> dict[str, Any]:
    return {
        "scene_id": scene_id,
        "source_in_ms": start_ms,
        "source_out_ms": start_ms + 2_000,
        "label": label,
    }


def test_lineage_lists_the_panel_scenes_of_a_collage_cut(env: ApiEnv) -> None:
    draft = seed_draft(env)
    own = draft.library.scene_ids[0]
    others = [sid for sid in draft.library.scene_ids if sid != own][:3]
    for sid in others:
        _give_keyframes(env, sid, 2)
    _store_collage(
        env,
        draft.timeline_id,
        0,
        [
            _panel(draft.library.bounds[others[0]].start_ms, others[0], "Món 2"),
            _panel(draft.library.bounds[others[1]].start_ms, others[1]),
            _panel(draft.library.bounds[others[2]].start_ms, others[2], "Món 4"),
        ],
    )
    lineage = env.client.get(f"/api/timelines/{draft.timeline_id}/lineage").json()
    first, plain = lineage["clips"][0], lineage["clips"][1]
    assert first["layout"] == "grid4"
    assert [p["scene_id"] for p in first["panels"]] == others
    assert [p["label"] for p in first["panels"]] == ["Món 2", None, "Món 4"]
    for panel, sid in zip(first["panels"], others, strict=True):
        assert panel["scene"]["id"] == sid
        assert len(panel["scene"]["keyframe_urls"]) == 2
    assert first["scene"]["id"] == own
    assert plain["layout"] == "single"
    assert plain["panels"] == []


def test_a_collage_panel_of_a_removed_scene_has_no_scene(env: ApiEnv) -> None:
    draft = seed_draft(env)
    own = draft.library.scene_ids[0]
    other = next(sid for sid in draft.library.scene_ids if sid != own)
    gone = str(uuid.uuid4())
    _store_collage(
        env,
        draft.timeline_id,
        0,
        [_panel(0, other), _panel(0, gone), _panel(0, other)],
    )
    response = env.client.get(f"/api/timelines/{draft.timeline_id}/lineage")
    assert response.status_code == 200
    panels = response.json()["clips"][0]["panels"]
    assert [p["scene_id"] for p in panels] == [other, gone, other]
    assert [p["scene"] is None for p in panels] == [False, True, False]


# ------------------------------------------------------------------------------ render


def test_render_enqueues_the_scripts_latest_timeline(env: ApiEnv) -> None:
    draft = seed_draft(env)
    response = env.client.post(
        f"/api/scripts/{draft.script_id}/render", headers=env.headers, json={}
    )
    assert response.status_code == 202
    assert response.json()["kind"] == "render_preview"
    [job] = _jobs(env, JobKind.RENDER_PREVIEW)
    assert job.payload == {"timeline_id": str(draft.timeline_id)}
    assert job.dedupe_key == str(draft.timeline_id)
    again = env.client.post(f"/api/scripts/{draft.script_id}/render", headers=env.headers, json={})
    assert again.json()["id"] == response.json()["id"]


def _queue_render_work(env: ApiEnv, kind: JobKind, dedupe_key: str) -> None:
    with env.factory() as session:
        session.add(Job(kind=kind, status=JobStatus.QUEUED, dedupe_key=dedupe_key, payload={}))
        session.commit()


def test_a_second_render_request_is_refused_while_the_first_is_still_in_the_pipeline(
    env: ApiEnv,
) -> None:
    draft = seed_draft(env)
    render_id = seed_render(env, draft.timeline_id, RenderStatus.TECHNICAL_QC)
    # Preview is done; the review render is queued, then its editorial QC will run on the render.
    _queue_render_work(env, JobKind.RENDER_REVIEW, str(draft.timeline_id))
    refused = env.client.post(
        f"/api/scripts/{draft.script_id}/render", headers=env.headers, json={}
    )
    assert refused.status_code == 409
    assert refused.json()["error"]["code"] == "render_in_progress"
    assert _jobs(env, JobKind.RENDER_PREVIEW) == []

    # The editorial QC of the render itself counts as pending work too.
    with env.factory() as session:
        for job in session.scalars(select(Job)):
            session.delete(job)
        session.commit()
    _queue_render_work(env, JobKind.EDITORIAL_QC, str(render_id))
    again = env.client.post(f"/api/scripts/{draft.script_id}/render", headers=env.headers, json={})
    assert again.status_code == 409 and again.json()["error"]["code"] == "render_in_progress"


def test_a_render_stuck_in_a_pipeline_status_with_no_pending_job_can_be_requested_again(
    env: ApiEnv,
) -> None:
    draft = seed_draft(env)
    seed_render(env, draft.timeline_id, RenderStatus.RENDERING_PREVIEW)  # the worker died
    response = env.client.post(
        f"/api/scripts/{draft.script_id}/render", headers=env.headers, json={}
    )
    assert response.status_code == 202


def test_render_of_an_unknown_script_is_404(env: ApiEnv) -> None:
    response = env.client.post(f"/api/scripts/{uuid.uuid4()}/render", headers=env.headers, json={})
    assert response.status_code == 404


def test_render_requires_csrf(env: ApiEnv) -> None:
    draft = seed_draft(env)
    assert env.client.post(f"/api/scripts/{draft.script_id}/render", json={}).status_code == 403


# ------------------------------------------------------------------------------ jobs


def test_job_status_listing_and_filters(env: ApiEnv) -> None:
    queued = env.client.post("/api/sources/sync", headers=env.headers).json()
    one = env.client.get(f"/api/jobs/{queued['id']}")
    assert one.status_code == 200
    assert one.json()["status"] == "queued"
    page = env.client.get("/api/jobs", params={"kind": "source_sync"}).json()
    assert page["total"] == 1
    assert env.client.get("/api/jobs", params={"kind": "render_review"}).json()["total"] == 0
    assert env.client.get("/api/jobs", params={"status": "nope"}).status_code == 422
    assert env.client.get(f"/api/jobs/{uuid.uuid4()}").status_code == 404


def test_job_logs_are_redacted(env: ApiEnv) -> None:
    queued = env.client.post("/api/sources/sync", headers=env.headers).json()
    log = env.settings.data_root / "logs" / "jobs" / "x.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    log.write_text("start\napi_key=sk-supersecretvalue1\nBearer abcdef123456\nend\n")
    with env.factory() as session:
        job = session.get(Job, uuid.UUID(queued["id"]))
        assert job is not None
        job.log_path = "logs/jobs/x.log"
        job.last_error = "boom token=hunter2 secret: 'p@ss'"
        job.result = {"note": "password=letmein", "n": 1}
        session.commit()
    body = env.client.get(f"/api/jobs/{queued['id']}/logs").json()
    text = "\n".join(body["lines"])
    assert "start" in text and "end" in text
    for secret in ("sk-supersecretvalue1", "abcdef123456", "hunter2", "p@ss"):
        assert secret not in text
    assert "***" in text
    detail = env.client.get(f"/api/jobs/{queued['id']}").text
    assert "letmein" not in detail and "hunter2" not in detail


def test_job_logs_never_read_outside_the_data_root(env: ApiEnv, tmp_path: object) -> None:
    queued = env.client.post("/api/sources/sync", headers=env.headers).json()
    with env.factory() as session:
        job = session.get(Job, uuid.UUID(queued["id"]))
        assert job is not None
        job.log_path = "../../../Windows/win.ini"
        session.commit()
    response = env.client.get(f"/api/jobs/{queued['id']}/logs")
    assert response.status_code == 200
    assert "[extensions]" not in response.text
    assert len(response.json()["lines"]) >= 1  # the generated status lines remain


# ------------------------------------------------------------------------------ settings


def test_settings_read_never_returns_secrets(build_env: ApiEnvBuilder) -> None:
    api = build_env(
        gemini_api_key="DUMMY_gem_secret_key",
    )
    api.login()
    response = api.client.get("/api/settings")
    assert response.status_code == 200
    text = response.text
    for secret in ("DUMMY_gem_secret_key", api.app.state.auth.secret):
        assert secret not in text
    body = response.json()
    assert body["secrets_configured"]["gemini_api_key"] is True
    assert "claude_api_key" not in body["secrets_configured"]
    assert body["effective"]["tts_provider"] == "manual"
    assert body["effective"]["tiktok_channel_url"].startswith("https://")
    assert not any("secret" in key or "pin" in key for key in body["effective"])


def test_settings_update_validates_and_stores_overrides(env: ApiEnv) -> None:
    bad = env.client.put(
        "/api/settings",
        headers=env.headers,
        json={"values": {"drafts_per_day": 3, "nonsense": 1, "gemini_api_key": "x"}},
    )
    assert bad.status_code == 422
    keys = {d["key"] for d in bad.json()["error"]["details"]}
    assert keys == {"drafts_per_day", "nonsense", "gemini_api_key"}

    ok = env.client.put(
        "/api/settings",
        headers=env.headers,
        json={
            "values": {"tiktok_channel_url": "https://www.tiktok.com/@other"},
        },
    )
    assert ok.status_code == 200
    expected = {"tiktok_channel_url": "https://www.tiktok.com/@other"}
    assert ok.json()["overrides"] == expected
    with env.factory() as session:
        stored = {row.key: row.value for row in session.scalars(select(Setting))}
    assert stored == expected
    got = env.client.get("/api/settings").json()["overrides"]
    assert got["tiktok_channel_url"] == "https://www.tiktok.com/@other"


def test_settings_validate_is_a_dry_run(env: ApiEnv) -> None:
    ok = env.client.post(
        "/api/settings/validate",
        headers=env.headers,
        json={"values": {"tiktok_channel_url": "https://www.tiktok.com/@other/"}},
    )
    assert ok.status_code == 200
    assert ok.json() == {
        "valid": True,
        "errors": [],
        "normalized": {"tiktok_channel_url": "https://www.tiktok.com/@other"},
    }
    bad = env.client.post(
        "/api/settings/validate",
        headers=env.headers,
        json={"values": {"tiktok_channel_url": "http://www.tiktok.com/@a"}},
    )
    assert bad.json()["valid"] is False
    assert bad.json()["errors"][0]["key"] == "tiktok_channel_url"
    with env.factory() as session:
        assert not list(session.scalars(select(Setting)))


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("tiktok_channel_url", "http://www.tiktok.com/@a"),
        ("tiktok_channel_url", "https://evil.example/@a"),
        ("tiktok_channel_url", "https://www.tiktok.com.evil.example/@a"),
        ("drafts_per_day", 3),  # the daily-drafts setting was removed with the scheduler
    ],
)
def test_settings_reject_unsafe_values(env: ApiEnv, key: str, value: object) -> None:
    response = env.client.post(
        "/api/settings/validate", headers=env.headers, json={"values": {key: value}}
    )
    assert response.json()["valid"] is False


@pytest.mark.parametrize(
    "key",
    ["pillar_weight_food_craving", "pillar_weight_brand_story", "voiceover_draft_share"]
    + ["tts_provider"],
)
def test_settings_the_worker_ignores_are_not_editable(env: ApiEnv, key: str) -> None:
    """An override nobody reads would be reported as in force: refuse it instead."""
    value = "gemini" if key == "tts_provider" else 0.5
    response = env.client.put("/api/settings", headers=env.headers, json={"values": {key: value}})
    assert response.status_code == 422
    assert response.json()["error"]["details"][0]["key"] == key
    body = env.client.get("/api/settings").json()
    assert body["editable"] == ["ai_provider", "tiktok_channel_url"]
    assert body["overrides"] == {}


def test_a_stale_override_of_a_removed_key_is_not_reported_as_effective(env: ApiEnv) -> None:
    with env.factory() as session:
        session.add(Setting(key="tts_provider", value="gemini"))
        session.commit()
    body = env.client.get("/api/settings").json()
    assert body["overrides"] == {}
    assert body["effective"]["tts_provider"] == "manual"  # what the worker really uses


def test_a_stored_drafts_per_day_row_is_ignored(env: ApiEnv) -> None:
    """The daily-drafts schedule was removed; an old `settings` row must not break the screen."""
    with env.factory() as session:
        session.add(Setting(key="drafts_per_day", value=3))
        session.commit()
    response = env.client.get("/api/settings")
    assert response.status_code == 200
    body = response.json()
    assert body["overrides"] == {}
    assert "drafts_per_day" not in body["effective"]
    assert body["editable"] == ["ai_provider", "tiktok_channel_url"]


def test_the_channel_override_is_used_by_the_next_sync(env: ApiEnv) -> None:
    env.client.put(
        "/api/settings",
        headers=env.headers,
        json={"values": {"tiktok_channel_url": "https://www.tiktok.com/@other"}},
    )
    env.client.post("/api/sources/sync", headers=env.headers)
    [job] = _jobs(env, JobKind.SOURCE_SYNC)
    assert job.payload == {"channel_url": "https://www.tiktok.com/@other"}


def test_setting_changes_are_audited(env: ApiEnv) -> None:
    from vian_studio.models import AuditEvent

    env.client.put(
        "/api/settings",
        headers=env.headers,
        json={"values": {"tiktok_channel_url": "https://www.tiktok.com/@other"}},
    )
    with env.factory() as session:
        actions = [row.action for row in session.scalars(select(AuditEvent))]
    assert "settings.update" in actions


# ------------------------------------------------------------------------------ featured scripts


def _featured_flags(env: ApiEnv) -> dict[str, bool]:
    page = env.client.get("/api/timelines", headers=env.headers).json()
    return {item["id"]: item["featured"] for item in page["items"]}


def test_a_script_can_be_featured_and_unfeatured(env: ApiEnv) -> None:
    first = seed_draft(env).timeline_id
    second = seed_draft(env).timeline_id
    assert _featured_flags(env) == {str(first): False, str(second): False}

    url = f"/api/timelines/{first}/featured"
    response = env.client.put(url, headers=env.headers, json={"featured": True})
    assert response.status_code == 200
    assert response.json()["featured"] is True
    assert _featured_flags(env) == {str(first): True, str(second): False}
    # idempotent
    again = env.client.put(url, headers=env.headers, json={"featured": True})
    assert again.status_code == 200 and again.json()["featured"] is True

    off = env.client.put(url, headers=env.headers, json={"featured": False})
    assert off.json()["featured"] is False
    assert _featured_flags(env) == {str(first): False, str(second): False}


def test_featuring_an_unknown_script_is_not_found(env: ApiEnv) -> None:
    response = env.client.put(
        f"/api/timelines/{uuid.uuid4()}/featured", headers=env.headers, json={"featured": True}
    )
    assert response.status_code == 404


def test_featuring_keeps_the_rest_of_the_validation_report(env: ApiEnv) -> None:
    timeline_id = seed_draft(env, report={"note": "giữ nguyên"}).timeline_id
    env.client.put(
        f"/api/timelines/{timeline_id}/featured", headers=env.headers, json={"featured": True}
    )
    from vian_studio.models import Timeline

    with env.factory() as session:
        report = session.get(Timeline, timeline_id).validation_report  # type: ignore[union-attr]
    assert report["note"] == "giữ nguyên"
