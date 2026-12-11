"""A storyboard idea the library cannot fill (phase B, I4): the four ways to answer the missing
shots (`coverage-resolution`) and the re-check once clips were added (`recheck`)."""

import uuid
from typing import Any

import pytest
from sqlalchemy import select
from tests.helpers.render_seed import Library, seed_library
from tests.integration.api.conftest import ApiEnv
from tests.unit.planning.test_coverage_flow import hit_of

from vian_studio.api.openapi import build_openapi
from vian_studio.api.routes.coverage import get_lazy_search
from vian_studio.domain.enums import ConceptStatus, ContentPillar
from vian_studio.intelligence.scene_search import SceneFilters, SceneHit
from vian_studio.models import AuditEvent, Concept, FeedbackEvent, Scene
from vian_studio.planning.display_text import find_banned_words, technical_codes

SHOTS: list[dict[str, Any]] = [
    {"shot_query": "nồi cá kho sôi trên bếp", "duration_ms": 2500},
    {"shot_query": "tay gắp miếng cá kho", "duration_ms": 3000},
    {"shot_query": "bát cơm nóng bốc hơi", "duration_ms": 2500},
]


def missing_item(index: int, description: str, **over: Any) -> dict[str, Any]:
    return {
        "shot_index": index,
        "description": description,
        "shot_query": description,
        "best_score": None,
        "best_scene_id": None,
        "best_keyframe_url": None,
        "reason": "no_match",
        **over,
    }


def stored_coverage(**over: Any) -> dict[str, Any]:
    return {
        "ok": False,
        "covered": [
            {
                "shot_index": 0,
                "description": SHOTS[0]["shot_query"],
                "shot_query": SHOTS[0]["shot_query"],
                "scene_id": str(uuid.uuid4()),
                "score": 0.7,
            }
        ],
        "missing": [
            missing_item(1, SHOTS[1]["shot_query"]),
            missing_item(2, SHOTS[2]["shot_query"], reason="low_relevance", best_score=0.3),
        ],
        **over,
    }


def library(env: ApiEnv) -> Library:
    files = []
    for index in range(3):
        path = env.settings.data_root / "raw" / uuid.uuid4().hex[:8] / f"source{index}.mp4"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"x")
        files.append(path)
    return seed_library(env.settings, env.factory, scenes=6, source_files=files)


def seed(
    env: ApiEnv,
    *,
    status: ConceptStatus = ConceptStatus.PROPOSED,
    coverage: dict[str, Any] | None = None,
    shots: list[dict[str, Any]] | None = None,
    extra: dict[str, Any] | None = None,
) -> uuid.UUID:
    data: dict[str, Any] = {"title": "Ý tự gõ", "origin": "user_idea", **(extra or {})}
    data["idea"] = {"text": "Ý tự gõ", "shots": SHOTS if shots is None else shots}
    if coverage is not None:
        data["coverage"] = coverage
    with env.factory() as session:
        concept = Concept(
            pillar=ContentPillar.FOOD_CRAVING,
            prompt_version="idea-complete-v1",
            summary="Ý tự gõ",
            status=status,
            data=data,
        )
        session.add(concept)
        session.commit()
        return concept.id


def resolve(env: ApiEnv, concept_id: uuid.UUID, body: dict[str, Any]) -> Any:
    return env.client.post(
        f"/api/concepts/{concept_id}/coverage-resolution", headers=env.headers, json=body
    )


def recheck(env: ApiEnv, concept_id: uuid.UUID) -> Any:
    return env.client.post(f"/api/concepts/{concept_id}/recheck", headers=env.headers)


def stored(env: ApiEnv, concept_id: uuid.UUID) -> dict[str, Any]:
    with env.factory() as session:
        row = session.get(Concept, concept_id)
        assert row is not None
        return dict(row.data or {})


def events(env: ApiEnv) -> list[FeedbackEvent]:
    with env.factory() as session:
        rows = list(session.scalars(select(FeedbackEvent).order_by(FeedbackEvent.created_at)))
        session.expunge_all()
    return rows


class FakeSearch:
    """Every query finds the given scenes (all of them, best first)."""

    def __init__(self) -> None:
        self.hits: list[SceneHit] = []
        self.calls: list[SceneFilters | None] = []

    def search(
        self, query: str, limit: int = 20, filters: SceneFilters | None = None
    ) -> list[SceneHit]:
        self.calls.append(filters)
        return self.hits[:limit]


@pytest.fixture
def search(env: ApiEnv) -> FakeSearch:
    fake = FakeSearch()
    env.app.dependency_overrides[get_lazy_search] = lambda: lambda: fake
    return fake


def scene_hits(env: ApiEnv, count: int) -> list[SceneHit]:
    with env.factory() as session:
        scenes = list(session.scalars(select(Scene).order_by(Scene.start_ms)))[:count]
        return [hit_of(scene) for scene in scenes]


# ---- GET /concepts/{id}/coverage ---------------------------------------------------------------


def test_the_coverage_of_an_idea_is_read_with_the_four_offers_while_shots_are_missing(
    env: ApiEnv,
) -> None:
    concept_id = seed(env, coverage=stored_coverage(unverified_dishes=["Chả cá lăng"]))
    response = env.client.get(f"/api/concepts/{concept_id}/coverage")
    assert response.status_code == 200
    body = response.json()
    assert body["concept_id"] == str(concept_id)
    assert body["status"] == "proposed" and body["has_storyboard"] is False
    coverage = body["coverage"]
    assert coverage["ok"] is False
    assert [item["shot_index"] for item in coverage["missing"]] == [1, 2]
    assert coverage["missing"][1]["reason"] == "low_relevance"
    assert coverage["unverified_dishes"] == ["Chả cá lăng"]
    assert [offer["action"] for offer in coverage["offers"]] == [
        "upload",
        "animated",
        "flow",
        "edit_idea",
    ]
    assert [offer["needs_confirm"] for offer in coverage["offers"]] == [False, False, True, False]
    for offer in coverage["offers"]:  # staff read these
        for text in (offer["label"], offer["note"]):
            assert not find_banned_words(text) and not technical_codes(text)


def test_a_complete_coverage_has_no_offers(env: ApiEnv) -> None:
    concept_id = seed(env, coverage={"ok": True, "covered": [], "missing": []})
    coverage = env.client.get(f"/api/concepts/{concept_id}/coverage").json()["coverage"]
    assert coverage["ok"] is True and coverage["offers"] == []


def test_there_is_nothing_to_read_for_an_unknown_idea_or_an_unchecked_one(env: ApiEnv) -> None:
    assert env.client.get(f"/api/concepts/{uuid.uuid4()}/coverage").status_code == 404
    assert env.client.get(f"/api/concepts/{seed(env)}/coverage").status_code == 404


def test_the_storyboard_read_carries_the_offers_too(env: ApiEnv) -> None:
    library_ = library(env)
    board = {
        "summary": "Bữa cơm",
        "shots": [
            {
                "role": "hook",
                "scene_id": library_.scene_ids[0],
                "content": "Nồi",
                "duration_ms": 15_000,
            }
        ],
    }
    concept_id = seed(
        env,
        status=ConceptStatus.SHORTLISTED,
        coverage=stored_coverage(),
        extra={"storyboard": board},
    )
    body = env.client.get(f"/api/concepts/{concept_id}/storyboard").json()
    assert [offer["action"] for offer in body["coverage"]["offers"]][0] == "upload"
    assert body["approve_blocked"]  # still locked while shots are missing


def test_the_concept_list_says_how_many_shots_are_missing(env: ApiEnv) -> None:
    gap = seed(env, coverage=stored_coverage())
    full = seed(env, coverage={"ok": True, "covered": [], "missing": []})
    plain = seed(env)
    by_id = {item["id"]: item for item in env.client.get("/api/concepts").json()}
    assert (by_id[str(gap)]["coverage_ok"], by_id[str(gap)]["coverage_missing"]) == (False, 2)
    assert (by_id[str(full)]["coverage_ok"], by_id[str(full)]["coverage_missing"]) == (True, 0)
    assert by_id[str(plain)]["coverage_ok"] is None


# ---- POST /concepts/{id}/coverage-resolution ---------------------------------------------------


@pytest.mark.parametrize("action", ["upload", "animated", "flow", "edit_idea"])
def test_every_action_is_recorded_once_as_a_choice_and_an_event(env: ApiEnv, action: str) -> None:
    concept_id = seed(env, coverage=stored_coverage())
    response = resolve(env, concept_id, {"action": action, "confirm_cost": action == "flow"})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["action"] == action
    assert [(s["shot_index"], s["description"]) for s in body["shots"]] == [
        (1, SHOTS[1]["shot_query"]),
        (2, SHOTS[2]["shot_query"]),
    ]
    assert not find_banned_words(body["message"]) and not technical_codes(body["message"])
    assert body["coverage"]["ok"] is False
    choice = body["coverage"]["choice"]
    assert choice["action"] == action and choice["shots"] == [1, 2] and choice["by"]
    assert stored(env, concept_id)["coverage"]["choice"]["action"] == action
    # the missing shots stay missing: nothing was made up
    assert len(stored(env, concept_id)["coverage"]["missing"]) == 2
    [event] = events(env)
    assert (event.source, event.kind, event.concept_id) == ("create", "coverage_choice", concept_id)
    assert event.reason_codes == [action]
    assert event.after is not None and event.after["action"] == action
    assert event.after["shots"] == [1, 2]
    with env.factory() as session:
        audit = list(
            session.scalars(select(AuditEvent).where(AuditEvent.action == "coverage.resolve"))
        )
    assert len(audit) == 1


def test_upload_lists_the_shots_to_shoot_or_load_in_the_ideas_own_words(env: ApiEnv) -> None:
    concept_id = seed(env, coverage=stored_coverage())
    body = resolve(env, concept_id, {"action": "upload"}).json()
    assert body["waiting"] is False
    assert "2 cảnh" in body["message"]
    assert body["idea_hint"] is None


def test_animated_and_flow_only_set_the_waiting_flag_no_clip_is_made(env: ApiEnv) -> None:
    concept_id = seed(env, coverage=stored_coverage())
    animated = resolve(env, concept_id, {"action": "animated"}).json()
    assert animated["waiting"] is True and "chưa tạo clip" in animated["message"]
    flow = resolve(env, concept_id, {"action": "flow", "confirm_cost": True}).json()
    assert flow["waiting"] is True
    assert flow["coverage"]["choice"]["cost_confirmed"] is True
    # still the same gaps: no clip was made and nothing was invented to fill them
    assert [m["shot_index"] for m in stored(env, concept_id)["coverage"]["missing"]] == [1, 2]


def test_flow_is_never_chosen_without_the_owner_agreeing_to_the_cost(env: ApiEnv) -> None:
    concept_id = seed(env, coverage=stored_coverage())
    for body in ({"action": "flow"}, {"action": "flow", "confirm_cost": False}):
        response = resolve(env, concept_id, body)
        assert response.status_code == 409
        assert response.json()["error"]["code"] == "flow_cost_unconfirmed"
    assert "choice" not in stored(env, concept_id)["coverage"]
    assert events(env) == []


def test_edit_idea_hands_back_the_text_to_put_in_the_ai_box(env: ApiEnv) -> None:
    concept_id = seed(env, coverage=stored_coverage())
    body = resolve(env, concept_id, {"action": "edit_idea"}).json()
    assert body["idea_hint"] == (
        f"Bỏ hoặc đổi cảnh {SHOTS[1]['shot_query']}; {SHOTS[2]['shot_query']}"
    )


def test_a_new_choice_replaces_the_old_one_and_is_an_event_of_its_own(env: ApiEnv) -> None:
    concept_id = seed(env, coverage=stored_coverage())
    resolve(env, concept_id, {"action": "upload"})
    resolve(env, concept_id, {"action": "edit_idea"})
    assert stored(env, concept_id)["coverage"]["choice"]["action"] == "edit_idea"
    first, second = events(env)
    assert first.before is None and second.before == {"action": "upload"}


def test_a_choice_is_refused_in_the_wrong_state(env: ApiEnv) -> None:
    assert resolve(env, uuid.uuid4(), {"action": "upload"}).status_code == 404
    unchecked = seed(env)
    assert (
        resolve(env, unchecked, {"action": "upload"}).json()["error"]["code"] == "coverage_unknown"
    )
    complete = seed(env, coverage={"ok": True, "covered": [], "missing": []})
    assert (
        resolve(env, complete, {"action": "upload"}).json()["error"]["code"] == "coverage_complete"
    )
    closed = seed(env, status=ConceptStatus.REJECTED, coverage=stored_coverage())
    assert resolve(env, closed, {"action": "upload"}).json()["error"]["code"] == "concept_not_open"
    concept_id = seed(env, coverage=stored_coverage())
    assert resolve(env, concept_id, {"action": "invent"}).status_code == 422
    assert resolve(env, concept_id, {"action": "upload", "extra": 1}).status_code == 422
    assert events(env) == []


# ---- POST /concepts/{id}/recheck ---------------------------------------------------------------


def test_recheck_after_the_clips_were_added_finds_every_shot_and_clears_the_choice(
    env: ApiEnv, search: FakeSearch
) -> None:
    library(env)
    concept_id = seed(env, coverage=stored_coverage())
    resolve(env, concept_id, {"action": "upload"})
    assert recheck(env, concept_id).json()["coverage"]["ok"] is False  # nothing new yet
    assert stored(env, concept_id)["coverage"]["choice"]["action"] == "upload"  # still waiting

    search.hits = scene_hits(env, 6)  # the clips arrived
    response = recheck(env, concept_id)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["coverage"]["ok"] is True
    assert body["coverage"]["missing"] == [] and len(body["coverage"]["covered"]) == 3
    assert body["coverage"]["offers"] == [] and body["coverage"]["choice"] is None
    assert body["status"] == "proposed"
    assert stored(env, concept_id)["coverage"]["ok"] is True
    assert "choice" not in stored(env, concept_id)["coverage"]


def test_recheck_with_too_few_scenes_still_lists_what_is_missing(
    env: ApiEnv, search: FakeSearch
) -> None:
    library(env)
    concept_id = seed(env, coverage={"ok": True, "covered": [], "missing": []})
    search.hits = scene_hits(env, 2)  # one scene covers one shot only
    coverage = recheck(env, concept_id).json()["coverage"]
    assert coverage["ok"] is False
    assert [item["shot_index"] for item in coverage["missing"]] == [2]
    assert coverage["missing"][0]["reason"] == "scene_taken"


def test_recheck_searches_inside_the_clips_the_idea_was_planned_in(
    env: ApiEnv, search: FakeSearch
) -> None:
    source = uuid.uuid4()
    concept_id = seed(env, extra={"_scope": {"source_ids": [str(source)], "mode": "all"}})
    recheck(env, concept_id)
    assert search.calls and all(
        call is not None and call.source_ids == frozenset({source}) for call in search.calls
    )


def test_recheck_keeps_the_dishes_the_owner_must_answer(env: ApiEnv, search: FakeSearch) -> None:
    concept_id = seed(env, extra={})
    with env.factory() as session:
        row = session.get(Concept, concept_id)
        assert row is not None and row.data is not None
        data = dict(row.data)
        data["idea"] = {**data["idea"], "unverified_dishes": ["Chả cá lăng"]}
        row.data = data
        session.commit()
    coverage = recheck(env, concept_id).json()["coverage"]
    assert coverage["unverified_dishes"] == ["Chả cá lăng"]


def test_recheck_is_refused_without_shots_or_in_the_wrong_state(
    env: ApiEnv, search: FakeSearch
) -> None:
    assert recheck(env, uuid.uuid4()).status_code == 404
    without = seed(env, shots=[])
    assert recheck(env, without).json()["error"]["code"] == "coverage_no_shots"
    closed = seed(env, status=ConceptStatus.REJECTED)
    assert recheck(env, closed).json()["error"]["code"] == "concept_not_open"
    assert search.calls == []


def test_the_routes_are_in_the_published_contract() -> None:
    paths = build_openapi()["paths"]
    assert "post" in paths["/api/concepts/{concept_id}/coverage-resolution"]
    assert "post" in paths["/api/concepts/{concept_id}/recheck"]
    assert "get" in paths["/api/concepts/{concept_id}/coverage"]
