"""Render enqueue preflight, claim freezing and concept review."""

import pytest
from sqlalchemy import select
from tests.integration.api.conftest import ApiEnv
from tests.integration.api.seeds import flagged_claims, seed_draft, seed_render

from vian_studio.domain.enums import (
    JobKind,
    RenderStatus,
    ScriptStatus,
    TimelineValidationStatus,
)
from vian_studio.models import AuditEvent, Job, Script, Timeline


def _render_jobs(env: ApiEnv) -> list[Job]:
    with env.factory() as session:
        return list(session.scalars(select(Job).where(Job.kind == JobKind.RENDER_PREVIEW)))


@pytest.mark.parametrize("status", [RenderStatus.APPROVED, RenderStatus.AWAITING_HUMAN_REVIEW])
def test_render_is_refused_up_front_for_decided_or_waiting_drafts(
    env: ApiEnv, status: RenderStatus
) -> None:
    draft = seed_draft(env)
    seed_render(env, draft.timeline_id, status)
    response = env.client.post(
        f"/api/scripts/{draft.script_id}/render", headers=env.headers, json={}
    )
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "render_state"
    assert not _render_jobs(env)


@pytest.mark.parametrize("status", [RenderStatus.FAILED, RenderStatus.REJECTED])
def test_failed_or_rejected_renders_may_be_rendered_again(
    env: ApiEnv, status: RenderStatus
) -> None:
    draft = seed_draft(env)
    seed_render(env, draft.timeline_id, status)
    queued = env.client.post(f"/api/scripts/{draft.script_id}/render", headers=env.headers, json={})
    assert queued.status_code == 202


def test_a_concept_flagged_for_human_review_needs_a_person_before_rendering(env: ApiEnv) -> None:
    draft = seed_draft(env, report={"concept_human_review": True})
    refused = env.client.post(
        f"/api/scripts/{draft.script_id}/render", headers=env.headers, json={}
    )
    assert refused.status_code == 409
    assert refused.json()["error"]["code"] == "concept_needs_review"
    assert not _render_jobs(env)

    approved = env.client.post(
        f"/api/timelines/{draft.timeline_id}/concept-review/approve",
        headers=env.headers,
        json={"note": "Ý tưởng ổn"},
    )
    assert approved.status_code == 200
    assert approved.json()["id"] == str(draft.timeline_id)
    queued = env.client.post(f"/api/scripts/{draft.script_id}/render", headers=env.headers, json={})
    assert queued.status_code == 202
    with env.factory() as session:
        actions = [a.action for a in session.scalars(select(AuditEvent))]
    assert actions.count("concept.review_approve") == 1


def test_concept_review_approval_needs_a_flagged_concept_and_csrf(env: ApiEnv) -> None:
    plain = seed_draft(env)
    url = f"/api/timelines/{plain.timeline_id}/concept-review/approve"
    assert env.client.post(url, headers=env.headers, json={}).status_code == 409
    assert env.client.post(url, json={}).status_code == 403


# ------------------------------------------------------------------------------ claim freezing


def test_claims_are_frozen_while_a_render_is_active(env: ApiEnv) -> None:
    """approve claim -> render -> edit claim must not reach approval with the edited text."""
    draft = seed_draft(env, status=TimelineValidationStatus.HUMAN_REVIEW, claims=flagged_claims)
    approve = f"/api/timelines/{draft.timeline_id}/claims/0/approve"
    assert env.client.post(approve, headers=env.headers, json={}).status_code == 200
    seed_render(env, draft.timeline_id, RenderStatus.AWAITING_HUMAN_REVIEW)
    edited = env.client.put(
        f"/api/timelines/{draft.timeline_id}/claims/0",
        headers=env.headers,
        json={"text": "Mở cửa từ 5 giờ sáng"},
    )
    assert edited.status_code == 409
    assert edited.json()["error"]["code"] == "timeline_frozen"


@pytest.mark.parametrize(
    "status",
    [
        RenderStatus.QUEUED,
        RenderStatus.RENDERING_PREVIEW,
        RenderStatus.RENDERING_REVIEW,
        RenderStatus.EDITORIAL_QC,
        RenderStatus.AWAITING_HUMAN_REVIEW,
    ],
)
def test_claim_approval_is_frozen_while_a_render_is_active(
    env: ApiEnv, status: RenderStatus
) -> None:
    draft = seed_draft(env, status=TimelineValidationStatus.HUMAN_REVIEW, claims=flagged_claims)
    seed_render(env, draft.timeline_id, status)
    response = env.client.post(
        f"/api/timelines/{draft.timeline_id}/claims/0/approve", headers=env.headers, json={}
    )
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "timeline_frozen"


def test_a_failed_render_does_not_freeze_the_claims(env: ApiEnv) -> None:
    draft = seed_draft(env, status=TimelineValidationStatus.HUMAN_REVIEW, claims=flagged_claims)
    seed_render(env, draft.timeline_id, RenderStatus.FAILED)
    response = env.client.post(
        f"/api/timelines/{draft.timeline_id}/claims/0/approve", headers=env.headers, json={}
    )
    assert response.status_code == 200


def test_editing_a_claim_puts_the_draft_back_into_review(env: ApiEnv) -> None:
    draft = seed_draft(env, status=TimelineValidationStatus.HUMAN_REVIEW, claims=flagged_claims)
    env.client.post(
        f"/api/timelines/{draft.timeline_id}/claims/0/approve", headers=env.headers, json={}
    )
    with env.factory() as session:
        timeline = session.get(Timeline, draft.timeline_id)
        assert timeline is not None
        assert timeline.validation_status is TimelineValidationStatus.VALID
    env.client.put(
        f"/api/timelines/{draft.timeline_id}/claims/0",
        headers=env.headers,
        json={"text": "Mở cửa từ 9 giờ sáng"},
    )
    with env.factory() as session:
        timeline = session.get(Timeline, draft.timeline_id)
        assert timeline is not None
        script = session.get(Script, timeline.script_id)
        assert timeline.validation_status is TimelineValidationStatus.HUMAN_REVIEW
        assert script is not None and script.status is ScriptStatus.HUMAN_REVIEW
    assert env.client.get("/api/timelines").json()["items"][0]["needs_claim_review"] is True
