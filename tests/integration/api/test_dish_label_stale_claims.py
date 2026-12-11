"""Owner dish labels in the review gate, the claims routes and the lineage: a dish claim backed
only by a label holds while the label stands; removing the label makes the stored claim stale
(`DishClaimsStaleError` -> 409 `claims_need_review`), exactly like a dish dropped from the menu."""

import uuid
from typing import Any

from sqlalchemy import delete, select
from tests.helpers.brand import seed_snapshot
from tests.helpers.dish_labels import add_label
from tests.integration.api.conftest import ApiEnv
from tests.integration.api.seeds import Draft, seed_draft, seed_render

from vian_studio.domain.enums import RenderStatus
from vian_studio.models import DishLabel, Scene

DISH = "Cá kho tộ"


def _seed(env: ApiEnv, *, label: bool = True) -> tuple[Draft, uuid.UUID]:
    """A draft whose dish claim cites scene 0, a scene WITHOUT text: only the label names it."""
    seed_snapshot(env.factory, [(DISH, [])])
    draft = seed_draft(
        env,
        claims=lambda lib: [
            {
                "text": DISH,
                "kind": "dish_name",
                "dish_name": DISH,
                "evidence": [{"kind": "scene_text", "ref": lib.scene_ids[0]}],
                "human_review": False,
            }
        ],
    )
    if label:
        add_label(env.factory, [DISH], scene=uuid.UUID(draft.library.scene_ids[0]))
    return draft, seed_render(env, draft.timeline_id, RenderStatus.AWAITING_HUMAN_REVIEW)


def _drop_labels(env: ApiEnv) -> None:
    with env.factory() as session:
        session.execute(delete(DishLabel))
        session.commit()


def _approve(env: ApiEnv, render_id: uuid.UUID) -> Any:
    return env.client.post(f"/api/reviews/{render_id}/approve", headers=env.headers, json={})


def test_a_dish_claim_backed_by_a_label_can_be_approved(env: ApiEnv) -> None:
    _, render_id = _seed(env)
    assert _approve(env, render_id).status_code == 200


def test_removing_the_label_makes_the_stored_dish_claim_stale(env: ApiEnv) -> None:
    draft, render_id = _seed(env)
    assert (
        env.client.get(f"/api/timelines/{draft.timeline_id}/claims").json()[0]["blocking"] is False
    )
    _drop_labels(env)
    response = _approve(env, render_id)
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "claims_need_review"
    assert "món" in response.json()["error"]["message"]
    listed = env.client.get(f"/api/timelines/{draft.timeline_id}/claims").json()
    assert (
        listed[0]["blocking"] is True
    )  # the claims route shows it as blocking, a person may vouch


def test_lineage_shows_the_confirmed_dish_and_flags_the_scene(env: ApiEnv) -> None:
    draft, _ = _seed(env)
    clips = env.client.get(f"/api/timelines/{draft.timeline_id}").json()["lineage"]["clips"]
    by_scene = {clip["scene_id"]: clip["scene"] for clip in clips}
    first = by_scene[draft.library.scene_ids[0]]
    assert first["dishes"] == [DISH] and first["owner_confirmed"] is True
    second = by_scene[draft.library.scene_ids[1]]
    assert second["dishes"] == [] and second["owner_confirmed"] is False
    _drop_labels(env)
    clips = env.client.get(f"/api/timelines/{draft.timeline_id}").json()["lineage"]["clips"]
    again = {clip["scene_id"]: clip["scene"] for clip in clips}[draft.library.scene_ids[0]]
    # the script's own claim still names the dish, so staff can remove it with Báo sai
    assert again["dishes"] == [DISH] and again["owner_confirmed"] is False


def test_the_seeded_scene_really_has_no_text(env: ApiEnv) -> None:
    draft, _ = _seed(env)
    with env.factory() as session:
        scene = session.scalars(
            select(Scene).where(Scene.id == uuid.UUID(draft.library.scene_ids[0]))
        ).one()
        assert not scene.transcript and not scene.ocr
