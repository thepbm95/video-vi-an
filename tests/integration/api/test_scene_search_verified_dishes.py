"""Scene search shows the dishes a scene may be named after (phase B, W3): only what the owner
confirmed or the clip's own text verifies, never for a clip an AI made; `insert_scene` still goes
through the claim check."""

import uuid
from typing import Any

import pytest
from sqlalchemy import select
from tests.helpers.brand import seed_snapshot
from tests.helpers.dish_labels import add_label
from tests.helpers.scenes import add_scene, add_source
from tests.integration.api.conftest import ApiEnv
from tests.integration.api.seeds import seed_draft

from vian_studio.api.dependencies import get_scene_search
from vian_studio.intelligence.scene_search import SceneFilters, SceneHit
from vian_studio.models import Scene, SourceVideo

DISH = "Chả cá lăng"


class _Hits:
    """A search that returns the scenes it is given, in order."""

    def __init__(self, env: ApiEnv, scenes: list[uuid.UUID]) -> None:
        self.env = env
        self.scenes = scenes

    def search(
        self, query: str, limit: int = 20, filters: SceneFilters | None = None
    ) -> list[SceneHit]:
        hits = []
        with self.env.factory() as session:
            for scene_id in self.scenes:
                scene = session.get(Scene, scene_id)
                hits.append(
                    SceneHit(
                        scene_id=scene_id,
                        source_video_id=scene.source_video_id if scene else uuid.uuid4(),
                        start_ms=0,
                        end_ms=3000,
                        keyframes=[],
                        transcript=scene.transcript if scene else None,
                        score=0.9,
                        similarity=0.8,
                        lexical=0.9,
                        quality=0.85,
                        recency=0.7,
                        recent_uses=0,
                    )
                )
        return hits


def _scene(env: ApiEnv, text: str | None, origin: str | None = None) -> uuid.UUID:
    source = add_source(env.settings, env.factory)
    scene = add_scene(env.settings, env.factory, source, start_ms=0, end_ms=3000, transcript=text)
    if origin is not None:
        with env.factory() as session:
            row = session.get(SourceVideo, source)
            assert row is not None
            row.origin = origin
            session.commit()
    return scene


def _search(env: ApiEnv, scenes: list[uuid.UUID]) -> list[dict[str, Any]]:
    fake = _Hits(env, scenes)
    env.app.dependency_overrides[get_scene_search] = lambda: fake
    res = env.client.get("/api/scenes/search", params={"q": "cá"})
    assert res.status_code == 200, res.text
    hits: list[dict[str, Any]] = res.json()
    assert [h["scene_id"] for h in hits] == [str(s) for s in scenes]
    return hits


def test_a_dish_the_clip_text_says_is_listed(env: ApiEnv) -> None:
    seed_snapshot(env.factory, [(DISH, ["cha ca lang"])])
    said = _scene(env, "chả cá lăng nóng hổi")
    plain = _scene(env, "một đĩa rau luộc")
    silent = _scene(env, None)
    hits = _search(env, [said, plain, silent])
    assert [h["verified_dishes"] for h in hits] == [[DISH], [], []]


def test_a_look_alike_or_an_off_menu_dish_is_not_listed(env: ApiEnv) -> None:
    seed_snapshot(env.factory, [(DISH, [])])
    look_alike = _scene(env, "cha ca lang")  # no diacritics: not the written name
    off_menu = _scene(env, "bò lúc lắc nóng hổi")
    assert [h["verified_dishes"] for h in _search(env, [look_alike, off_menu])] == [[], []]


def test_the_owner_confirmation_is_listed_and_a_no_dish_answer_empties_the_list(
    env: ApiEnv,
) -> None:
    seed_snapshot(env.factory, [(DISH, []), ("Phở bò", [])])
    confirmed = _scene(env, "một đĩa rau luộc")
    add_label(env.factory, [DISH], scene=confirmed)
    not_a_dish = _scene(env, "phở bò nóng hổi")
    add_label(env.factory, [], scene=not_a_dish)
    hits = _search(env, [confirmed, not_a_dish])
    assert [h["verified_dishes"] for h in hits] == [[DISH], []]


def test_a_scene_of_an_ai_clip_lists_no_dish_whatever_it_says_or_the_owner_confirmed(
    env: ApiEnv,
) -> None:
    seed_snapshot(env.factory, [(DISH, [])])
    scenes = []
    for origin in ("flow", "animated"):
        scene = _scene(env, "chả cá lăng nóng hổi", origin)
        add_label(env.factory, [DISH], scene=scene)
        scenes.append(scene)
    real = _scene(env, "chả cá lăng nóng hổi")
    hits = _search(env, [*scenes, real])
    assert [h["verified_dishes"] for h in hits] == [[], [], [DISH]]


def test_without_an_approved_menu_or_with_a_gone_scene_nothing_is_listed(env: ApiEnv) -> None:
    said = _scene(env, "chả cá lăng nóng hổi")
    assert [h["verified_dishes"] for h in _search(env, [said])] == [[]]
    seed_snapshot(env.factory, [(DISH, [])])
    fake = _Hits(env, [said, uuid.uuid4()])  # the second scene is in no table
    env.app.dependency_overrides[get_scene_search] = lambda: fake
    hits = env.client.get("/api/scenes/search", params={"q": "cá"}).json()
    assert [h["verified_dishes"] for h in hits] == [[DISH], []]


@pytest.mark.parametrize("origin", ["flow", "animated"])
def test_insert_scene_still_goes_through_the_claim_check(env: ApiEnv, origin: str) -> None:
    seed_snapshot(env.factory, [(DISH, [])])
    draft = seed_draft(env, hook="Mâm cơm đầy ắp")
    real = _scene(env, "chả cá lăng nóng hổi")
    made = _scene(env, "chả cá lăng nóng hổi", origin)
    add_label(env.factory, [DISH], scene=made)

    def insert(scene: uuid.UUID) -> Any:
        return env.client.patch(
            f"/api/timelines/{draft.timeline_id}/edit",
            headers=env.headers,
            json={
                "ops": [
                    {"op": "insert_scene", "scene_id": str(scene), "index": 3, "dish_name": DISH}
                ]
            },
        )

    refused = insert(made)  # the list shows no dish for it, and the claim is not written either
    assert refused.status_code == 200, refused.text
    assert [c["action"] for c in refused.json()["claim_changes"]] == ["not_added"]
    assert refused.json()["timeline"]["data"]["claims"] == []
    # a real scene the search lists the dish for: the claim is added by the same check
    listed = _search(env, [real])[0]["verified_dishes"]
    assert listed == [DISH]
    kept = insert(real)
    assert kept.status_code == 200, kept.text
    assert [c["action"] for c in kept.json()["claim_changes"]] == ["added"]
    with env.factory() as session:
        assert list(session.scalars(select(Scene.id).where(Scene.id == real)))
