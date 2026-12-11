"""Human review of claims that block a render (Task 10 note): approve and edit, with audit."""

import uuid
from typing import Any

import pytest
from sqlalchemy import select
from tests.helpers.render_seed import Library
from tests.integration.api.conftest import ApiEnv
from tests.integration.api.seeds import Draft, seed_draft, seed_render

from vian_studio.brand.evidence import EvidenceResolver
from vian_studio.domain.enums import (
    JobKind,
    RenderStatus,
    ScriptStatus,
    TimelineValidationStatus,
)
from vian_studio.models import AuditEvent, Job, Script, Timeline
from vian_studio.rendering.subtitles import ApproxMeasure, TextLayouter
from vian_studio.rendering.validator import TimelineValidator

FACT = "Mở cửa từ 10 giờ sáng"


def _flagged(library: Library) -> list[dict[str, Any]]:
    scene = library.scene_ids[0]
    return [
        {
            "text": FACT,
            "kind": "brand_fact",
            "dish_name": None,
            "evidence": [{"kind": "scene_text", "ref": scene}],
            "human_review": True,
        },
        {  # a second, already fine claim
            "text": "Món nấu tại bếp",
            "kind": "brand_fact",
            "dish_name": None,
            "evidence": [{"kind": "scene_text", "ref": scene}],
            "human_review": False,
        },
    ]


def _seed(env: ApiEnv) -> Draft:
    return seed_draft(env, status=TimelineValidationStatus.HUMAN_REVIEW, claims=_flagged)


def _validator_codes(env: ApiEnv, draft: Draft) -> set[str]:
    validator = TimelineValidator(
        env.settings,
        env.factory,
        EvidenceResolver(env.settings, env.factory),
        TextLayouter(ApproxMeasure()),
    )
    report = validator.validate(draft.draft, timeline_id=draft.timeline_id)
    return {issue.code for issue in report.issues if issue.severity == "error"}


def _user_id(env: ApiEnv) -> str:
    return str(env.client.get("/api/session").json()["user_id"])


def _approve(env: ApiEnv, draft: Draft, index: int = 0, note: str | None = None) -> Any:
    return env.client.post(
        f"/api/timelines/{draft.timeline_id}/claims/{index}/approve",
        headers=env.headers,
        json={"note": note} if note else {},
    )


def test_claims_are_listed_with_their_blocking_state(env: ApiEnv) -> None:
    draft = _seed(env)
    claims = env.client.get(f"/api/timelines/{draft.timeline_id}/claims").json()
    assert [c["index"] for c in claims] == [0, 1]
    assert claims[0]["text"] == FACT
    assert claims[0]["human_review"] is True
    assert claims[0]["blocking"] is True
    assert claims[0]["approved"] is False
    assert claims[1]["blocking"] is False
    summary = env.client.get("/api/timelines").json()["items"][0]
    assert summary["needs_claim_review"] is True
    assert env.client.get(f"/api/timelines/{uuid.uuid4()}/claims").status_code == 404


def test_a_flagged_claim_blocks_the_validator_until_a_person_approves_it(env: ApiEnv) -> None:
    draft = _seed(env)
    assert "unverified_claim" in _validator_codes(env, draft)
    response = _approve(env, draft, note="Đã kiểm tra giờ mở cửa")
    assert response.status_code == 200
    assert "unverified_claim" not in _validator_codes(env, draft)


def test_approval_records_reviewer_note_and_audit(env: ApiEnv) -> None:
    draft = _seed(env)
    body = _approve(env, draft, note="Đã kiểm tra").json()
    claim = body[0]
    assert claim["approved"] is True
    assert claim["blocking"] is False
    assert claim["approved_by"] == _user_id(env)
    assert claim["approval_note"] == "Đã kiểm tra"
    with env.factory() as session:
        [event] = [a for a in session.scalars(select(AuditEvent)) if a.action == "claim.approve"]
    assert event.actor_id == _user_id(env)
    assert event.subject_id == str(draft.timeline_id)
    assert event.details["index"] == 0
    assert event.details["text"] == FACT


def test_approving_twice_is_idempotent(env: ApiEnv) -> None:
    draft = _seed(env)
    _approve(env, draft)
    assert _approve(env, draft).status_code == 200
    with env.factory() as session:
        events = [a for a in session.scalars(select(AuditEvent)) if a.action == "claim.approve"]
    assert len(events) == 1


def test_last_approval_clears_the_timelines_review_status(env: ApiEnv) -> None:
    draft = _seed(env)
    _approve(env, draft)
    with env.factory() as session:
        timeline = session.get(Timeline, draft.timeline_id)
        assert timeline is not None
        script = session.get(Script, timeline.script_id)
        assert timeline.validation_status is TimelineValidationStatus.VALID
        assert script is not None and script.status is ScriptStatus.DRAFT
    assert env.client.get("/api/timelines").json()["items"][0]["needs_claim_review"] is False


def test_unflagged_unknown_and_unauthenticated_approvals_are_refused(env: ApiEnv) -> None:
    draft = _seed(env)
    assert _approve(env, draft, index=1).status_code == 409  # nothing to approve
    assert _approve(env, draft, index=7).status_code == 404
    missing = env.client.post(
        f"/api/timelines/{uuid.uuid4()}/claims/0/approve", headers=env.headers
    )
    assert missing.status_code == 404
    no_csrf = env.client.post(f"/api/timelines/{draft.timeline_id}/claims/0/approve", json={})
    assert no_csrf.status_code == 403


def test_editing_a_claim_cancels_its_approval(env: ApiEnv) -> None:
    draft = _seed(env)
    _approve(env, draft)
    edited = env.client.put(
        f"/api/timelines/{draft.timeline_id}/claims/0",
        headers=env.headers,
        json={"text": "Mở cửa từ 9 giờ sáng"},
    )
    assert edited.status_code == 200
    claim = edited.json()[0]
    assert claim["text"] == "Mở cửa từ 9 giờ sáng"
    assert claim["approved"] is False
    assert claim["blocking"] is True
    assert "unverified_claim" in _validator_codes(env, draft)
    with env.factory() as session:
        [event] = [a for a in session.scalars(select(AuditEvent)) if a.action == "claim.edit"]
    assert event.details["old_text"] == FACT
    assert event.details["new_text"] == "Mở cửa từ 9 giờ sáng"


def test_an_approval_does_not_survive_a_change_made_behind_the_api(env: ApiEnv) -> None:
    draft = _seed(env)
    _approve(env, draft)
    with env.factory() as session:
        timeline = session.get(Timeline, draft.timeline_id)
        assert timeline is not None
        data = dict(timeline.data)
        claims = [dict(c) for c in data["claims"]]
        claims[0]["text"] = "Đã bị sửa ngoài luồng duyệt"
        data["claims"] = claims
        timeline.data = data
        session.commit()
    claims_now = env.client.get(f"/api/timelines/{draft.timeline_id}/claims").json()
    assert claims_now[0]["approved"] is False
    assert claims_now[0]["blocking"] is True


def test_edit_validation(env: ApiEnv) -> None:
    draft = _seed(env)
    url = f"/api/timelines/{draft.timeline_id}/claims/0"
    assert env.client.put(url, headers=env.headers, json={"text": "  "}).status_code == 422
    assert env.client.put(url, headers=env.headers, json={"text": "x" * 301}).status_code == 422
    # a brand_fact claim carries no dish name
    assert (
        env.client.put(
            url, headers=env.headers, json={"text": "ok", "dish_name": "Cá kho"}
        ).status_code
        == 422
    )
    assert env.client.put(url, json={"text": "ok"}).status_code == 403
    assert (
        env.client.put(
            f"/api/timelines/{draft.timeline_id}/claims/9", headers=env.headers, json={"text": "ok"}
        ).status_code
        == 404
    )


def test_render_is_refused_while_a_claim_needs_review(env: ApiEnv) -> None:
    draft = _seed(env)
    refused = env.client.post(
        f"/api/scripts/{draft.script_id}/render", headers=env.headers, json={}
    )
    assert refused.status_code == 409
    assert refused.json()["error"]["code"] == "claims_need_review"
    with env.factory() as session:
        assert not list(session.scalars(select(Job).where(Job.kind == JobKind.RENDER_PREVIEW)))
    _approve(env, draft)
    queued = env.client.post(f"/api/scripts/{draft.script_id}/render", headers=env.headers, json={})
    assert queued.status_code == 202


@pytest.mark.parametrize("action", ["approve", "edit"])
def test_claims_of_an_approved_render_are_frozen(env: ApiEnv, action: str) -> None:
    draft = _seed(env)
    seed_render(env, draft.timeline_id, RenderStatus.APPROVED)
    if action == "approve":
        assert _approve(env, draft).status_code == 409
    else:
        response = env.client.put(
            f"/api/timelines/{draft.timeline_id}/claims/0",
            headers=env.headers,
            json={"text": "Đổi chữ"},
        )
        assert response.status_code == 409
