"""Review decisions are atomic with their follow-up job and cannot bypass claim review."""

import uuid
from collections.abc import Callable

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from tests.integration.api.conftest import ApiEnv
from tests.integration.api.seeds import flagged_claims, seed_draft, seed_render

from vian_studio.domain.enums import JobKind, RenderStatus, TimelineValidationStatus
from vian_studio.models import AuditEvent, Job, RenderJob, Review, SceneUsage, Timeline
from vian_studio.models.base import utcnow


def _status(env: ApiEnv, render_id: uuid.UUID) -> RenderStatus:
    with env.factory() as session:
        row = session.get(RenderJob, render_id)
        assert row is not None
        return row.status


def _state(env: ApiEnv) -> tuple[int, int, int]:
    with env.factory() as session:
        reviews = len(list(session.scalars(select(Review))))
        audits = len(
            [a for a in session.scalars(select(AuditEvent)) if a.action.startswith("review.")]
        )
        jobs = len(list(session.scalars(select(Job))))
    return reviews, audits, jobs


@pytest.mark.parametrize(
    ("action", "kind"),
    [("approve", JobKind.EXPORT), ("revise", JobKind.CONCEPT_GENERATE)],
)
def test_a_failure_while_queueing_the_follow_up_rolls_the_decision_back(
    env: ApiEnv, monkeypatch: pytest.MonkeyPatch, action: str, kind: JobKind
) -> None:
    """Decision, review row, audit row and follow-up job commit together: a crash between
    'approved' and 'export queued' can no longer strand an approved render without its job."""
    import vian_studio.reviews.service as service_module

    render_id = seed_render(env, seed_draft(env).timeline_id)

    def boom(*_args: object, **_kwargs: object) -> None:
        raise RuntimeError("database went away")

    monkeypatch.setattr(service_module, "enqueue_in_session", boom)
    crashing = TestClient(
        env.app,
        base_url="http://localhost",
        client=("127.0.0.1", 1),
        raise_server_exceptions=False,
        cookies=env.client.cookies,
    )
    response = crashing.post(
        f"/api/reviews/{render_id}/{action}", headers=env.headers, json={"notes": "x"}
    )
    assert response.status_code == 500
    assert _status(env, render_id) is RenderStatus.AWAITING_HUMAN_REVIEW
    assert _state(env) == (0, 0, 0)

    monkeypatch.undo()
    retry = env.client.post(
        f"/api/reviews/{render_id}/{action}", headers=env.headers, json={"notes": "x"}
    )
    assert retry.status_code == 200
    with env.factory() as session:
        jobs = list(session.scalars(select(Job).where(Job.kind == kind)))
    assert len(jobs) == 1
    assert retry.json()["job_id"] == str(jobs[0].id)


def test_the_follow_up_job_is_deduplicated_inside_the_transaction(env: ApiEnv) -> None:
    draft = seed_draft(env)
    first = seed_render(env, draft.timeline_id)
    env.client.post(f"/api/reviews/{first}/revise", headers=env.headers, json={"notes": "a"})
    second = seed_render(env, draft.timeline_id)
    env.client.post(f"/api/reviews/{second}/revise", headers=env.headers, json={"notes": "b"})
    with env.factory() as session:
        assert (
            len(list(session.scalars(select(Job).where(Job.kind == JobKind.CONCEPT_GENERATE)))) == 1
        )


def test_a_draft_cannot_be_approved_with_an_unapproved_flagged_claim(env: ApiEnv) -> None:
    draft = seed_draft(env, claims=flagged_claims)
    render_id = seed_render(env, draft.timeline_id)
    response = env.client.post(f"/api/reviews/{render_id}/approve", headers=env.headers, json={})
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "claims_need_review"
    assert _status(env, render_id) is RenderStatus.AWAITING_HUMAN_REVIEW
    # rejecting never needs claim approval
    assert (
        env.client.post(
            f"/api/reviews/{render_id}/reject", headers=env.headers, json={"notes": "no"}
        ).status_code
        == 200
    )


def test_an_edit_made_behind_the_api_cannot_slip_through_the_final_approval(env: ApiEnv) -> None:
    """approve claim -> render -> (claim changed behind the API) -> approve render."""
    draft = seed_draft(env, status=TimelineValidationStatus.HUMAN_REVIEW, claims=flagged_claims)
    assert (
        env.client.post(
            f"/api/timelines/{draft.timeline_id}/claims/0/approve", headers=env.headers, json={}
        ).status_code
        == 200
    )
    render_id = seed_render(env, draft.timeline_id)
    with env.factory() as session:
        timeline = session.get(Timeline, draft.timeline_id)
        assert timeline is not None
        data = dict(timeline.data)
        claims = [dict(c) for c in data["claims"]]
        claims[0]["text"] = "Đã bị sửa sau khi duyệt"
        data["claims"] = claims
        timeline.data = data
        session.commit()
    response = env.client.post(f"/api/reviews/{render_id}/approve", headers=env.headers, json={})
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "claims_need_review"


def _use_scene(env: ApiEnv, scene_id: str, render_id: uuid.UUID) -> None:
    with env.factory() as session:
        session.add(
            SceneUsage(
                scene_id=uuid.UUID(scene_id),
                render_id=render_id,
                used_at=utcnow(),
                duration_ms=1000,
            )
        )
        session.commit()


def test_two_drafts_sharing_a_scene_cannot_both_be_approved(env: ApiEnv) -> None:
    """A and B rendered while neither was an export, so both may use scene S (Spec §9.3 is
    checked at render time against APPROVED exports only). Approving A makes it the previous
    export, so approving B would publish S twice in a row: refused with 409."""
    draft_a, draft_b = seed_draft(env), seed_draft(env)
    render_a = seed_render(env, draft_a.timeline_id)
    render_b = seed_render(env, draft_b.timeline_id)
    shared = draft_a.library.scene_ids[3]
    _use_scene(env, shared, render_a)
    _use_scene(env, shared, render_b)

    approve_a = env.client.post(f"/api/reviews/{render_a}/approve", headers=env.headers, json={})
    assert approve_a.status_code == 200
    approve_b = env.client.post(f"/api/reviews/{render_b}/approve", headers=env.headers, json={})
    assert approve_b.status_code == 409
    assert approve_b.json()["error"]["code"] == "scene_reuse_conflict"
    assert _status(env, render_b) is RenderStatus.AWAITING_HUMAN_REVIEW
    with env.factory() as session:
        exports = list(session.scalars(select(Job).where(Job.kind == JobKind.EXPORT)))
    assert [job.payload["render_id"] for job in exports] == [str(render_a)]
    # the person can still reject it (or ask for a rebuild)
    reject_b = env.client.post(
        f"/api/reviews/{render_b}/reject", headers=env.headers, json={"notes": "trùng cảnh"}
    )
    assert reject_b.status_code == 200


def test_drafts_with_different_scenes_can_both_be_approved(env: ApiEnv) -> None:
    draft_a, draft_b = seed_draft(env), seed_draft(env)
    render_a = seed_render(env, draft_a.timeline_id)
    render_b = seed_render(env, draft_b.timeline_id)
    _use_scene(env, draft_a.library.scene_ids[3], render_a)
    _use_scene(env, draft_b.library.scene_ids[3], render_b)
    for render in (render_a, render_b):
        response = env.client.post(f"/api/reviews/{render}/approve", headers=env.headers, json={})
        assert response.status_code == 200


def test_two_drafts_sharing_a_scene_can_both_be_approved_when_the_owner_allows_it(
    build_env: Callable[..., ApiEnv],
) -> None:
    env = build_env(allow_consecutive_scene_reuse=True)
    env.login()
    draft_a, draft_b = seed_draft(env), seed_draft(env)
    render_a = seed_render(env, draft_a.timeline_id)
    render_b = seed_render(env, draft_b.timeline_id)
    shared = draft_a.library.scene_ids[3]
    _use_scene(env, shared, render_a)
    _use_scene(env, shared, render_b)

    assert env.client.post(
        f"/api/reviews/{render_a}/approve", headers=env.headers, json={}
    ).status_code == 200
    assert env.client.post(
        f"/api/reviews/{render_b}/approve", headers=env.headers, json={}
    ).status_code == 200
