"""Review queue, approve / reject / revise decisions, audit and export."""

import uuid

import pytest
from sqlalchemy import select
from tests.integration.api.conftest import ApiEnv
from tests.integration.api.seeds import seed_draft, seed_render

from vian_studio.domain.enums import JobKind, JobStatus, RenderStatus, ReviewDecision
from vian_studio.jobs.runner import JobRunner
from vian_studio.models import AuditEvent, Job, RenderJob, Review, Scene, Timeline
from vian_studio.reviews.jobs import make_export_handler


def _user_id(env: ApiEnv) -> str:
    return str(env.client.get("/api/session").json()["user_id"])


def _render(env: ApiEnv, status: RenderStatus = RenderStatus.AWAITING_HUMAN_REVIEW) -> uuid.UUID:
    draft = seed_draft(env)
    return seed_render(env, draft.timeline_id, status)


def _status(env: ApiEnv, render_id: uuid.UUID) -> RenderStatus:
    with env.factory() as session:
        row = session.get(RenderJob, render_id)
        assert row is not None
        return row.status


def test_queue_lists_drafts_waiting_for_a_person(env: ApiEnv) -> None:
    waiting = _render(env)
    _render(env, RenderStatus.RENDERING_REVIEW)
    items = env.client.get("/api/reviews").json()["items"]
    assert [item["id"] for item in items] == [str(waiting)]
    item = items[0]
    assert item["status"] == "awaiting_human_review"
    assert item["hook"]
    assert item["review_url"] == f"/api/media/render-{waiting}-review"
    assert item["preview_url"] == f"/api/media/render-{waiting}-preview"
    everything = env.client.get("/api/reviews", params={"status": "rendering_review"}).json()
    assert everything["total"] == 1
    assert env.client.get("/api/reviews", params={"status": "bogus"}).status_code == 422


def test_review_detail_has_qc_lineage_and_history(env: ApiEnv) -> None:
    render_id = _render(env)
    detail = env.client.get(f"/api/reviews/{render_id}").json()
    assert detail["id"] == str(render_id)
    assert detail["warnings"] == ["demo warning"]
    assert detail["editorial"]["result"]["decision"] == "pass"
    assert len(detail["lineage"]["clips"]) >= 5
    assert detail["history"] == []
    assert detail["caption"]
    assert env.client.get(f"/api/reviews/{uuid.uuid4()}").status_code == 404


def test_approve_records_the_reviewer_audits_and_queues_the_export(env: ApiEnv) -> None:
    render_id = _render(env)
    response = env.client.post(
        f"/api/reviews/{render_id}/approve", headers=env.headers, json={"notes": "Đẹp"}
    )
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "approved"
    assert _status(env, render_id) is RenderStatus.APPROVED
    user_id = _user_id(env)
    with env.factory() as session:
        review = session.scalars(select(Review)).one()
        assert review.reviewer == user_id
        assert review.decision is ReviewDecision.APPROVED
        assert review.notes == "Đẹp"
        audit = [r for r in session.scalars(select(AuditEvent)) if r.action == "review.approve"]
        assert len(audit) == 1
        assert audit[0].actor_id == user_id
        assert audit[0].subject_id == str(render_id)
        export = session.scalars(select(Job).where(Job.kind == JobKind.EXPORT)).one()
        assert export.payload == {"render_id": str(render_id)}
        assert body["job_id"] == str(export.id)


def test_a_draft_can_only_be_decided_once(env: ApiEnv) -> None:
    render_id = _render(env)
    assert (
        env.client.post(
            f"/api/reviews/{render_id}/approve", headers=env.headers, json={}
        ).status_code
        == 200
    )
    for action in ("approve", "reject", "revise"):
        again = env.client.post(
            f"/api/reviews/{render_id}/{action}", headers=env.headers, json={"notes": "x"}
        )
        assert again.status_code == 409
        assert again.json()["error"]["code"] == "review_state"
    with env.factory() as session:
        assert len(list(session.scalars(select(Review)))) == 1


def test_only_drafts_awaiting_review_can_be_decided(env: ApiEnv) -> None:
    render_id = _render(env, RenderStatus.RENDERING_REVIEW)
    response = env.client.post(f"/api/reviews/{render_id}/approve", headers=env.headers, json={})
    assert response.status_code == 409
    assert _status(env, render_id) is RenderStatus.RENDERING_REVIEW
    assert (
        env.client.post(
            f"/api/reviews/{uuid.uuid4()}/approve", headers=env.headers, json={}
        ).status_code
        == 404
    )


@pytest.mark.parametrize("action", ["reject", "revise"])
def test_reject_and_revise_need_a_reason(env: ApiEnv, action: str) -> None:
    render_id = _render(env)
    for body in ({}, {"notes": "   "}):
        response = env.client.post(
            f"/api/reviews/{render_id}/{action}", headers=env.headers, json=body
        )
        assert response.status_code == 422
    assert _status(env, render_id) is RenderStatus.AWAITING_HUMAN_REVIEW


def test_reject_keeps_the_reason(env: ApiEnv) -> None:
    render_id = _render(env)
    response = env.client.post(
        f"/api/reviews/{render_id}/reject", headers=env.headers, json={"notes": "Sai món"}
    )
    assert response.status_code == 200
    assert response.json()["status"] == "rejected"
    assert response.json()["job_id"] is None
    with env.factory() as session:
        review = session.scalars(select(Review)).one()
        assert (review.decision, review.notes) == (ReviewDecision.REJECTED, "Sai món")
        actions = {r.action for r in session.scalars(select(AuditEvent))}
    assert "review.reject" in actions


def test_revise_queues_a_replanning_job(env: ApiEnv) -> None:
    draft = seed_draft(env)
    render_id = seed_render(env, draft.timeline_id)
    response = env.client.post(
        f"/api/reviews/{render_id}/revise", headers=env.headers, json={"notes": "Hook yếu"}
    )
    assert response.status_code == 200
    assert response.json()["status"] == "revision_requested"
    with env.factory() as session:
        job = session.scalars(select(Job).where(Job.kind == JobKind.CONCEPT_GENERATE)).one()
        assert job.payload["revision_of_timeline_id"] == str(draft.timeline_id)
        assert job.payload["revision_of_render_id"] == str(render_id)
        assert job.payload["revision_depth"] == 1
        assert job.payload["pillar"] == "food_craving"
        assert response.json()["job_id"] == str(job.id)
        actions = {r.action for r in session.scalars(select(AuditEvent))}
    assert "review.revise" in actions


def test_decisions_require_the_csrf_token(env: ApiEnv) -> None:
    render_id = _render(env)
    response = env.client.post(f"/api/reviews/{render_id}/approve", json={})
    assert response.status_code == 403
    assert _status(env, render_id) is RenderStatus.AWAITING_HUMAN_REVIEW


def test_history_shows_earlier_decisions_by_reviewer(env: ApiEnv) -> None:
    render_id = _render(env)
    env.client.post(f"/api/reviews/{render_id}/reject", headers=env.headers, json={"notes": "no"})
    history = env.client.get(f"/api/reviews/{render_id}").json()["history"]
    assert history[0]["decision"] == "rejected"
    assert history[0]["reviewer"] == _user_id(env)
    assert history[0]["notes"] == "no"


def test_export_job_copies_the_approved_final(env: ApiEnv) -> None:
    render_id = _render(env)
    env.client.post(f"/api/reviews/{render_id}/approve", headers=env.headers, json={})
    runner = JobRunner(env.settings, env.factory)
    runner.register(JobKind.EXPORT, make_export_handler())
    runner.run_pending()
    exported = env.settings.data_root / "exports" / "approved" / f"{render_id}.mp4"
    source = env.settings.data_root / "renders" / str(render_id) / "final.mp4"
    assert exported.read_bytes() == source.read_bytes()
    with env.factory() as session:
        job = session.scalars(select(Job).where(Job.kind == JobKind.EXPORT)).one()
        assert job.status is JobStatus.SUCCEEDED


def test_export_refuses_a_render_that_is_not_approved(env: ApiEnv) -> None:
    render_id = _render(env)
    from vian_studio.jobs.service import JobService

    job = JobService(env.factory).enqueue(
        JobKind.EXPORT, {"render_id": str(render_id)}, f"export:{render_id}"
    )
    runner = JobRunner(env.settings, env.factory)
    runner.register(JobKind.EXPORT, make_export_handler())
    runner.run_pending()
    with env.factory() as session:
        row = session.get(Job, job.id)
        assert row is not None and row.status is JobStatus.FAILED
    assert not (env.settings.data_root / "exports").exists()


def test_download_video_requires_approved_status(env: ApiEnv) -> None:
    render_id = _render(env, RenderStatus.AWAITING_HUMAN_REVIEW)
    res = env.client.get(f"/api/reviews/{render_id}/video")
    assert res.status_code == 409
    assert res.json()["error"]["code"] == "render_not_approved"


def test_download_video_serves_approved_file(env: ApiEnv) -> None:
    render_id = _render(env)
    env.client.post(f"/api/reviews/{render_id}/approve", headers=env.headers, json={})
    runner = JobRunner(env.settings, env.factory)
    runner.register(JobKind.EXPORT, make_export_handler())
    runner.run_pending()

    res = env.client.get(f"/api/reviews/{render_id}/video")
    assert res.status_code == 200
    assert "video/mp4" in res.headers["content-type"]
    assert f'attachment; filename="vian-{render_id}.mp4"' in res.headers.get("content-disposition", "")
    assert res.content == b"\x00\x00\x00\x18ftypmp42final"


def test_download_caption_requires_approved_status(env: ApiEnv) -> None:
    render_id = _render(env, RenderStatus.AWAITING_HUMAN_REVIEW)
    res = env.client.get(f"/api/reviews/{render_id}/caption")
    assert res.status_code == 409
    assert res.json()["error"]["code"] == "render_not_approved"


def test_download_caption_serves_text_file(env: ApiEnv) -> None:
    render_id = _render(env)
    env.client.post(f"/api/reviews/{render_id}/approve", headers=env.headers, json={})
    res = env.client.get(f"/api/reviews/{render_id}/caption")
    assert res.status_code == 200
    assert "text/plain" in res.headers["content-type"]
    assert f'attachment; filename="vian-{render_id}-caption.txt"' in res.headers.get("content-disposition", "")
    text = res.text
    assert len(text) > 0


def test_download_cover_requires_approved_status(env: ApiEnv) -> None:
    render_id = _render(env, RenderStatus.AWAITING_HUMAN_REVIEW)
    res = env.client.get(f"/api/reviews/{render_id}/cover")
    assert res.status_code == 409
    assert res.json()["error"]["code"] == "render_not_approved"


def _give_first_clip_scene_a_keyframe(env: ApiEnv, timeline_id: uuid.UUID) -> None:
    with env.factory() as session:
        timeline = session.get(Timeline, timeline_id)
        assert timeline is not None
        first_scene = uuid.UUID(str(timeline.data["tracks"]["video"][0]["scene_id"]))
        relative = f"scenes/{first_scene}/keyframe_01.webp"
        path = env.settings.data_root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"fake webp")
        scene = session.get(Scene, first_scene)
        assert scene is not None
        scene.keyframes = [relative]
        session.commit()


def test_download_cover_falls_back_to_the_first_clip_keyframe(env: ApiEnv) -> None:
    draft = seed_draft(env)
    _give_first_clip_scene_a_keyframe(env, draft.timeline_id)
    render_id = seed_render(env, draft.timeline_id)
    env.client.post(f"/api/reviews/{render_id}/approve", headers=env.headers, json={})
    res = env.client.get(f"/api/reviews/{render_id}/cover")
    assert res.status_code == 200, res.text
    assert res.headers["content-type"].startswith("image/")
    assert f"vian-{render_id}-cover" in res.headers.get("content-disposition", "")


def test_download_cover_returns_404_when_no_cover(env: ApiEnv) -> None:
    render_id = _render(env)
    env.client.post(f"/api/reviews/{render_id}/approve", headers=env.headers, json={})
    res = env.client.get(f"/api/reviews/{render_id}/cover")
    # No cover.jpg or keyframe was created in the mock directory
    assert res.status_code == 404


