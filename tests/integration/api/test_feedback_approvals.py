"""Newest person wins: a claim approval given BEFORE a Báo sai report that removed the claim's
dish from a scene it cites no longer counts (claim list, render, approving the video); a person
can approve the claim again after the report and that newer approval counts."""

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from tests.helpers.brand import seed_snapshot
from tests.helpers.feedback import add_feedback
from tests.helpers.render_seed import Library
from tests.integration.api.conftest import ApiEnv
from tests.integration.api.seeds import Draft, seed_draft, seed_render

from vian_studio.domain.enums import FeedbackEffect, RenderStatus
from vian_studio.models import Scene, Timeline
from vian_studio.planning.claim_review import APPROVALS_KEY, claim_digest

DISH = "Cá kho tộ"
RIGHT = "Canh chua cá lóc"
REPORTED = datetime.now(UTC) - timedelta(days=1)  # before any approval given in the test


def _claims(library: Library) -> list[dict[str, Any]]:
    return [
        {
            "text": DISH,
            "kind": "dish_name",
            "dish_name": DISH,
            "evidence": [{"kind": "scene_text", "ref": library.scene_ids[0]}],
            "human_review": True,
        }
    ]


def _seed(env: ApiEnv, approved_at: datetime) -> Draft:
    seed_snapshot(env.factory, [(DISH, [])])
    draft = seed_draft(env, claims=_claims)
    with env.factory() as session:
        scene = session.get(Scene, uuid.UUID(draft.library.scene_ids[0]))
        assert scene is not None
        scene.transcript = "cá kho tộ nóng hổi"
        timeline = session.get(Timeline, draft.timeline_id)
        assert timeline is not None
        claim = timeline.data["claims"][0]
        timeline.validation_report = {
            **(timeline.validation_report or {}),
            APPROVALS_KEY: {
                "0": {
                    "digest": claim_digest(claim),
                    "by": "reviewer-1",
                    "at": approved_at.isoformat(),
                }
            },
        }
        session.commit()
    return draft


def _report(env: ApiEnv, draft: Draft) -> None:
    scene = uuid.UUID(draft.library.scene_ids[0])
    add_feedback(env.factory, [(scene, DISH, None, FeedbackEffect.RELABEL)], created_at=REPORTED)


def _claim_list(env: ApiEnv, draft: Draft) -> list[dict[str, Any]]:
    response = env.client.get(f"/api/timelines/{draft.timeline_id}/claims")
    assert response.status_code == 200
    return list(response.json())


def _lineage_dishes(env: ApiEnv, draft: Draft, scene_id: str) -> list[str]:
    clips = env.client.get(f"/api/timelines/{draft.timeline_id}").json()["lineage"]["clips"]
    return list(next(c["scene"]["dishes"] for c in clips if c["scene_id"] == scene_id))


def _render(env: ApiEnv, draft: Draft) -> Any:
    return env.client.post(f"/api/scripts/{draft.script_id}/render", headers=env.headers, json={})


def test_an_approval_older_than_the_report_shows_as_blocking_and_can_be_given_again(
    env: ApiEnv,
) -> None:
    draft = _seed(env, approved_at=REPORTED - timedelta(hours=1))
    [before] = _claim_list(env, draft)
    assert before["approved"] is True and before["blocking"] is False
    _report(env, draft)
    [after] = _claim_list(env, draft)
    assert after["approved"] is False
    assert after["blocking"] is True
    refused = _render(env, draft)
    assert refused.status_code == 409
    assert refused.json()["error"]["code"] == "claims_need_review"

    again = env.client.post(
        f"/api/timelines/{draft.timeline_id}/claims/0/approve", headers=env.headers, json={}
    )
    assert again.status_code == 200
    assert again.json()[0]["approved"] is True  # a new approval, dated after the report
    assert again.json()[0]["blocking"] is False
    assert _render(env, draft).status_code == 202


def test_an_approval_given_after_the_report_still_counts(env: ApiEnv) -> None:
    draft = _seed(env, approved_at=REPORTED + timedelta(minutes=5))
    _report(env, draft)
    [claim] = _claim_list(env, draft)
    assert claim["approved"] is True and claim["blocking"] is False
    assert _render(env, draft).status_code == 202


def test_approving_the_video_refuses_a_claim_approved_before_the_report(env: ApiEnv) -> None:
    draft = _seed(env, approved_at=REPORTED - timedelta(hours=1))
    render_id = seed_render(env, draft.timeline_id, RenderStatus.AWAITING_HUMAN_REVIEW)
    _report(env, draft)
    response = env.client.post(f"/api/reviews/{render_id}/approve", headers=env.headers, json={})
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "claims_need_review"


def test_reporting_a_scene_named_only_by_an_approved_claim_overrules_the_approval(
    env: ApiEnv,
) -> None:
    """Final review: the scene's own text names no dish; the dish comes from the script's claim
    citing it. Báo sai on that scene removes that dish (shown as "Đang được coi là") and the
    older approval no longer passes."""
    draft = _seed(env, approved_at=datetime.now(UTC) - timedelta(hours=1))
    seed_snapshot(env.factory, [(DISH, []), (RIGHT, [])], replace_approved=True)
    scene_id = draft.library.scene_ids[0]
    clips = [c.scene_id for c in draft.draft.timeline.tracks.video]
    assert scene_id in clips
    with env.factory() as session:
        scene = session.get(Scene, uuid.UUID(scene_id))
        assert scene is not None
        scene.transcript = "món kho đậm đà ăn với cơm"  # no dish name of its own
        session.commit()
    [before] = _claim_list(env, draft)
    assert before["approved"] is True and before["blocking"] is False
    assert _lineage_dishes(env, draft, scene_id) == [DISH]

    response = env.client.post(
        f"/api/timelines/{draft.timeline_id}/feedback",
        headers=env.headers,
        json={
            "kind": "wrong_dish",
            "reason": "Đây là canh chua",
            "scenes": [{"scene_id": scene_id, "right_dish": RIGHT}],
        },
    )

    assert response.status_code == 201, response.text
    rows = response.json()["feedback"]["scenes"]
    assert [(r["wrong_dish"], r["right_dish"]) for r in rows] == [(DISH, RIGHT)]
    [after] = _claim_list(env, draft)
    assert after["approved"] is False and after["blocking"] is True
    assert _render(env, draft).json()["error"]["code"] == "claims_need_review"
    assert _lineage_dishes(env, draft, scene_id) == [RIGHT]


def test_a_claim_of_another_script_does_not_name_the_scene(env: ApiEnv) -> None:
    """Only THIS script's claims count for what a scene is taken for."""
    draft = _seed(env, approved_at=datetime.now(UTC) - timedelta(hours=1))
    other = seed_draft(env)  # its own library and timeline, no claims
    scene_id = other.library.scene_ids[0]
    with env.factory() as session:
        timeline = session.get(Timeline, draft.timeline_id)
        assert timeline is not None
        claims = timeline.data["claims"]
    assert claims[0]["evidence"][0]["ref"] != scene_id
    clips = env.client.get(f"/api/timelines/{other.timeline_id}").json()["lineage"]["clips"]
    assert all(c["scene"]["dishes"] == [] for c in clips if c["scene"])
