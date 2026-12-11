"""A dish claim verified at render time is re-checked against today's menu (final review I-10)."""

import uuid
from typing import Any

from sqlalchemy import select
from tests.helpers.brand import seed_snapshot
from tests.helpers.render_seed import Library
from tests.integration.api.conftest import ApiEnv
from tests.integration.api.seeds import Draft, seed_draft, seed_render

from vian_studio.brand.evidence import EvidenceResolver
from vian_studio.domain.enums import BrandSnapshotStatus, RenderStatus
from vian_studio.models import RenderJob, Scene, Timeline
from vian_studio.planning.claim_review import claim_digest
from vian_studio.rendering.subtitles import ApproxMeasure, TextLayouter
from vian_studio.rendering.validator import TimelineValidator

DISH = "Cá kho tộ"


def _claims(library: Library, *, human_review: bool = False) -> list[dict[str, Any]]:
    return [
        {
            "text": DISH,
            "kind": "dish_name",
            "dish_name": DISH,
            "evidence": [{"kind": "scene_text", "ref": library.scene_ids[0]}],
            "human_review": human_review,
        }
    ]


def _seed(
    env: ApiEnv,
    *,
    human_review: bool = False,
    approved: bool = False,
    status: RenderStatus = RenderStatus.AWAITING_HUMAN_REVIEW,
) -> tuple[Draft, uuid.UUID]:
    seed_snapshot(env.factory, [(DISH, [])])
    draft = seed_draft(env, claims=lambda lib: _claims(lib, human_review=human_review))
    with env.factory() as session:
        scene = session.get(Scene, uuid.UUID(draft.library.scene_ids[0]))
        assert scene is not None
        scene.transcript = "cá kho tộ nóng hổi"
        if approved:
            timeline = session.get(Timeline, draft.timeline_id)
            assert timeline is not None
            claim = timeline.data["claims"][0]
            timeline.validation_report = {
                **(timeline.validation_report or {}),
                "claim_approvals": {"0": {"digest": claim_digest(claim), "by": "reviewer-1"}},
            }
        session.commit()
    return draft, seed_render(env, draft.timeline_id, status)


def _replace_menu(env: ApiEnv) -> None:
    seed_snapshot(env.factory, [("Thịt kho tàu", [])], replace_approved=True)


def _approve_render(env: ApiEnv, render_id: uuid.UUID) -> Any:
    return env.client.post(f"/api/reviews/{render_id}/approve", headers=env.headers, json={})


def _approve_claim(env: ApiEnv, draft: Draft) -> Any:
    return env.client.post(
        f"/api/timelines/{draft.timeline_id}/claims/0/approve", headers=env.headers, json={}
    )


def _render_status(env: ApiEnv, render_id: uuid.UUID) -> RenderStatus:
    with env.factory() as session:
        return session.scalars(select(RenderJob.status).where(RenderJob.id == render_id)).one()


def test_a_still_verified_dish_claim_can_be_approved(env: ApiEnv) -> None:
    _, render_id = _seed(env)
    assert _approve_render(env, render_id).status_code == 200


def test_a_dish_dropped_from_the_menu_after_render_refuses_the_approval(env: ApiEnv) -> None:
    _, render_id = _seed(env)
    _replace_menu(env)
    response = _approve_render(env, render_id)
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "claims_need_review"
    assert _render_status(env, render_id) is RenderStatus.AWAITING_HUMAN_REVIEW


def test_a_person_approved_dish_claim_survives_a_menu_change(env: ApiEnv) -> None:
    _, render_id = _seed(env, human_review=True, approved=True)
    _replace_menu(env)
    assert _approve_render(env, render_id).status_code == 200


def test_a_dish_claim_that_became_unverified_can_be_approved_by_a_person(env: ApiEnv) -> None:
    draft, render_id = _seed(env, status=RenderStatus.REJECTED)
    _replace_menu(env)
    validator = TimelineValidator(
        env.settings,
        env.factory,
        EvidenceResolver(env.settings, env.factory),
        TextLayouter(ApproxMeasure()),
    )
    codes = {i.code for i in validator.validate(draft.draft).errors}
    assert "unverified_dish" in codes  # the render would be blocked...
    response = _approve_claim(env, draft)  # ...and used to answer 409 claim_not_flagged
    assert response.status_code == 200
    assert response.json()[0]["approved"] is True
    # an edit of a now-unverified claim flags it, so the new wording is reviewed again
    edited = env.client.put(
        f"/api/timelines/{draft.timeline_id}/claims/0",
        headers=env.headers,
        json={"text": "Thịt kho tàu", "dish_name": "Thịt kho tàu"},
    )
    assert edited.status_code == 200
    assert edited.json()[0]["human_review"] is True
    assert edited.json()[0]["approved"] is False


def test_a_verified_unflagged_claim_is_still_not_reviewable(env: ApiEnv) -> None:
    draft, _ = _seed(env, status=RenderStatus.REJECTED)
    response = _approve_claim(env, draft)
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "claim_not_flagged"


def test_the_stale_dish_refusal_is_vietnamese_and_says_what_to_do(env: ApiEnv) -> None:
    _, render_id = _seed(env)
    _replace_menu(env)
    message = _approve_render(env, render_id).json()["error"]["message"]
    assert "món" in message and "từ chối" in message.lower()
    assert "claim(s)" not in message and "no longer" not in message


def test_approval_is_refused_when_no_menu_is_approved(env: ApiEnv) -> None:
    _, render_id = _seed(env)
    with env.factory() as session:
        from vian_studio.models import BrandSnapshot

        for snapshot in session.scalars(select(BrandSnapshot)):
            snapshot.status = BrandSnapshotStatus.SUPERSEDED
        session.commit()
    response = _approve_render(env, render_id)
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "brand_menu_missing"
    assert "vian_studio.brand.import_menu" in response.json()["error"]["message"]
    assert _render_status(env, render_id) is RenderStatus.AWAITING_HUMAN_REVIEW


def test_reject_approve_claim_rerender_then_approve_works_end_to_end(env: ApiEnv) -> None:
    draft, rejected = _seed(env, status=RenderStatus.REJECTED)
    _replace_menu(env)  # the dish is no longer on the menu
    validator = TimelineValidator(
        env.settings,
        env.factory,
        EvidenceResolver(env.settings, env.factory),
        TextLayouter(ApproxMeasure()),
    )
    assert "unverified_dish" in {i.code for i in validator.validate(draft.draft).errors}
    assert _approve_claim(env, draft).status_code == 200  # a person vouches for the claim
    # the re-rendered draft now passes the dish gate ...
    report = validator.validate(draft.draft, timeline_id=draft.timeline_id)
    assert "unverified_dish" not in {i.code for i in report.errors}
    # ... and the new render of the same timeline can be approved
    rerender = seed_render(env, draft.timeline_id, RenderStatus.AWAITING_HUMAN_REVIEW)
    assert rerender != rejected
    assert _approve_render(env, rerender).status_code == 200


def test_the_claim_list_flags_a_dish_claim_the_current_menu_no_longer_verifies(
    env: ApiEnv,
) -> None:
    """The web UI offers "approve" only for `blocking` claims: a dish claim stored with
    `human_review=false` that the menu no longer verifies must show as blocking, or the draft is
    stuck (the render is refused and nobody can see why)."""
    draft, _ = _seed(env, status=RenderStatus.REJECTED)
    listed = env.client.get(f"/api/timelines/{draft.timeline_id}/claims").json()
    assert listed[0]["blocking"] is False  # still on the menu: nothing to review
    _replace_menu(env)
    listed = env.client.get(f"/api/timelines/{draft.timeline_id}/claims").json()
    assert listed[0]["human_review"] is False
    assert listed[0]["blocking"] is True
    assert listed[0]["approved"] is False
    approved = _approve_claim(env, draft).json()
    assert approved[0]["approved"] is True
    assert approved[0]["blocking"] is False
