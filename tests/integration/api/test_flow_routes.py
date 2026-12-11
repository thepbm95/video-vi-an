"""Google Flow work packages (phase B, W1): prepare the package of a missing shot, only after the
agreement to the cost; every package and every "Bỏ qua" is an `ai_suggestion` feedback event."""

import json
import uuid
from typing import Any

from sqlalchemy import select
from tests.helpers.brand import seed_snapshot
from tests.integration.api.conftest import ApiEnv
from tests.integration.api.test_coverage_routes import library, seed, stored, stored_coverage

from vian_studio.api.openapi import build_openapi
from vian_studio.domain.enums import ConceptStatus
from vian_studio.models import AuditEvent, FeedbackEvent, Scene
from vian_studio.planning.display_text import find_banned_words, technical_codes


def with_keyframes(env: ApiEnv, count: int = 2) -> list[str]:
    """Two scenes, each with real keyframe files under the data root; their ids."""
    lib = library(env)
    ids = lib.scene_ids[:2]
    with env.factory() as session:
        for scene_id in ids:
            scene = session.get(Scene, uuid.UUID(scene_id))
            assert scene is not None
            paths = []
            for n in range(1, count + 1):
                relative = f"keyframes/{scene_id}/{n}.jpg"
                path = env.settings.data_root / relative
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(f"frame-{scene_id}-{n}".encode())
                paths.append(relative)
            scene.keyframes = paths
        session.commit()
    return ids


def body(ids: list[str], **over: Any) -> dict[str, Any]:
    data: dict[str, Any] = {
        "shot_index": 1,
        "situation": "dao_chao",
        "start": {"scene_id": ids[0]},
        "end": {"scene_id": ids[1]},
        "confirm_cost": True,
    }
    data.update(over)
    return data


def make(env: ApiEnv, concept_id: uuid.UUID, payload: dict[str, Any]) -> Any:
    return env.client.post(
        f"/api/concepts/{concept_id}/flow-jobs", headers=env.headers, json=payload
    )


def nothing_written(env: ApiEnv, concept_id: uuid.UUID) -> None:
    assert "flow_jobs" not in stored(env, concept_id)
    assert not (env.settings.data_root / "flow-jobs").exists()
    with env.factory() as session:
        assert list(session.scalars(select(FeedbackEvent))) == []


def ready(env: ApiEnv) -> tuple[uuid.UUID, list[str]]:
    ids = with_keyframes(env)
    return seed(env, coverage=stored_coverage()), ids


# ---- options ------------------------------------------------------------------------------------


def test_the_options_list_the_situations_the_cost_and_an_unknown_balance(env: ApiEnv) -> None:
    data = env.client.get("/api/flow/options").json()
    assert len(data["situations"]) == 12
    assert data["situations"][0]["key"] == "dao_chao" and data["situations"][0]["label"]
    assert data["cost_credits"] == 10 and data["cost_label"] == "10 lượt mỗi lần tạo"
    assert data["balance"] == "Thiếu ở nguồn"
    for text in [*data["owner_steps"], *data["warnings"]]:
        assert not find_banned_words(text) and not technical_codes(text)


# ---- the agreement ------------------------------------------------------------------------------


def test_without_the_agreement_nothing_is_made(env: ApiEnv) -> None:
    concept_id, ids = ready(env)
    for extra in ({"confirm_cost": False}, {}):
        payload = body(ids)
        payload.pop("confirm_cost")
        payload.update(extra)
        response = make(env, concept_id, payload)
        assert response.status_code == 409
        assert response.json()["error"]["code"] == "flow_cost_unconfirmed"
        assert "10 lượt" in response.json()["error"]["message"]
    nothing_written(env, concept_id)


def test_with_the_agreement_the_package_is_made_and_recorded(env: ApiEnv) -> None:
    concept_id, ids = ready(env)
    response = make(env, concept_id, body(ids))
    assert response.status_code == 200, response.text
    job = response.json()
    assert job["status"] == "waiting_owner" and job["cost_confirmed"] is True
    assert job["cost_credits"] == 10 and job["balance"] == "Thiếu ở nguồn"
    assert job["shot_index"] == 1 and job["shot_description"] == "tay gắp miếng cá kho"
    assert job["dish"] is None and "the dish" in job["prompt"]
    folder = env.settings.data_root / job["folder"]
    assert sorted(p.name for p in folder.iterdir()) == [
        "end.jpg",
        "prompt.txt",
        "spec.json",
        "start.jpg",
    ]
    assert (folder / "start.jpg").read_bytes() == f"frame-{ids[0]}-1".encode()  # middle of 2 = 1
    assert (folder / "prompt.txt").read_text(encoding="utf-8").strip() == job["prompt"]
    assert json.loads((folder / "spec.json").read_text(encoding="utf-8"))["id"] == job["id"]
    # the source keyframes are copied, never moved
    assert (env.settings.data_root / "keyframes" / ids[0] / "1.jpg").exists()

    listed = env.client.get(f"/api/concepts/{concept_id}/flow-jobs").json()
    assert [j["id"] for j in listed["jobs"]] == [job["id"]]
    assert stored(env, concept_id)["flow_jobs"][0]["id"] == job["id"]
    assert stored(env, concept_id)["coverage"]["ok"] is False  # the coverage is left as it was

    with env.factory() as session:
        events = list(session.scalars(select(FeedbackEvent)))
        assert len(events) == 1
        event = events[0]
        assert (event.kind, event.source, event.verdict) == ("ai_suggestion", "create", "hop")
        assert event.concept_id == concept_id and event.shot_index == 1
        assert event.target_ref == f"flow:{job['id']}"
        assert event.after is not None and event.after["cost_confirmed"] is True
        assert event.after["cost_credits"] == 10
        assert event.after["start"] == {"scene_id": ids[0], "keyframe": 1}
        actions = [a.action for a in session.scalars(select(AuditEvent))]
        assert "flow.prepare" in actions


def test_a_verified_dish_is_named_in_the_prompt_and_an_unknown_one_is_refused(
    env: ApiEnv,
) -> None:
    concept_id, ids = ready(env)
    seed_snapshot(env.factory, [("Chả cá lăng", ["cha ca lang"])])
    refused = make(env, concept_id, body(ids, dish="Bò lúc lắc"))
    assert refused.status_code == 409 and refused.json()["error"]["code"] == "flow_spec_refused"
    nothing_written(env, concept_id)
    made = make(env, concept_id, body(ids, dish="cha ca lang"))
    assert made.status_code == 200
    assert made.json()["dish"] == "Chả cá lăng" and "Chả cá lăng" in made.json()["prompt"]


# ---- what the package may be made for -----------------------------------------------------------


def test_only_a_missing_shot_of_an_open_unfinished_idea_gets_a_package(env: ApiEnv) -> None:
    concept_id, ids = ready(env)
    assert make(env, uuid.uuid4(), body(ids)).status_code == 404
    covered = make(env, concept_id, body(ids, shot_index=0))
    assert covered.status_code == 409 and covered.json()["error"]["code"] == "flow_shot_not_missing"
    complete = seed(env, coverage={"ok": True, "covered": [], "missing": []})
    assert make(env, complete, body(ids)).json()["error"]["code"] == "flow_nothing_missing"
    unchecked = seed(env)
    assert make(env, unchecked, body(ids)).json()["error"]["code"] == "flow_nothing_missing"
    scripted = seed(env, status=ConceptStatus.SCRIPTING, coverage=stored_coverage())
    assert make(env, scripted, body(ids)).json()["error"]["code"] == "concept_not_open"
    nothing_written(env, concept_id)


def test_an_unknown_situation_is_a_validation_error(env: ApiEnv) -> None:
    concept_id, ids = ready(env)
    response = make(env, concept_id, body(ids, situation="biet_thu"))
    assert response.status_code == 422
    nothing_written(env, concept_id)


def test_the_frames_must_be_real_and_different(env: ApiEnv) -> None:
    concept_id, ids = ready(env)
    unknown = make(env, concept_id, body(ids, start={"scene_id": str(uuid.uuid4())}))
    assert unknown.status_code == 409 and unknown.json()["error"]["code"] == "flow_frame_missing"
    assert "Thiếu ở nguồn" in unknown.json()["error"]["message"]
    far = make(env, concept_id, body(ids, end={"scene_id": ids[1], "keyframe": 9}))
    assert far.json()["error"]["code"] == "flow_frame_missing"
    (env.settings.data_root / "keyframes" / ids[1] / "1.jpg").unlink()  # file gone
    gone = make(env, concept_id, body(ids, end={"scene_id": ids[1], "keyframe": 1}))
    assert gone.json()["error"]["code"] == "flow_frame_missing"
    same = make(
        env,
        concept_id,
        body(
            ids, start={"scene_id": ids[0], "keyframe": 2}, end={"scene_id": ids[0], "keyframe": 2}
        ),
    )
    assert same.status_code == 409 and same.json()["error"]["code"] == "flow_spec_refused"
    nothing_written(env, concept_id)


# ---- one waiting package per shot, and "Bỏ qua" -------------------------------------------------


def test_a_shot_has_one_waiting_package_until_it_is_set_aside(env: ApiEnv) -> None:
    concept_id, ids = ready(env)
    first = make(env, concept_id, body(ids)).json()
    again = make(env, concept_id, body(ids, situation="bay_mam"))
    assert again.status_code == 409 and again.json()["error"]["code"] == "flow_job_exists"
    other_shot = make(env, concept_id, body(ids, shot_index=2, situation="gap_mieng"))
    assert other_shot.status_code == 200

    path = f"/api/concepts/{concept_id}/flow-jobs/{first['id']}/cancel"
    cancelled = env.client.post(path, headers=env.headers)
    assert cancelled.status_code == 200 and cancelled.json()["status"] == "cancelled"
    assert (env.settings.data_root / first["folder"] / "prompt.txt").exists()  # nothing deleted
    assert env.client.post(path, headers=env.headers).status_code == 409
    missing = f"/api/concepts/{concept_id}/flow-jobs/{uuid.uuid4()}/cancel"
    assert env.client.post(missing, headers=env.headers).status_code == 404

    remade = make(env, concept_id, body(ids, situation="bay_mam"))
    assert remade.status_code == 200 and remade.json()["id"] != first["id"]
    with env.factory() as session:
        events = list(session.scalars(select(FeedbackEvent).order_by(FeedbackEvent.created_at)))
        assert [(e.kind, e.verdict) for e in events] == [
            ("ai_suggestion", "hop"),
            ("ai_suggestion", "hop"),
            ("ai_suggestion", "bo"),
            ("ai_suggestion", "hop"),
        ]
        assert events[2].before == {"status": "waiting_owner"}


def test_the_routes_are_in_the_published_contract() -> None:
    paths = build_openapi()["paths"]
    assert "get" in paths["/api/flow/options"]
    assert "get" in paths["/api/concepts/{concept_id}/flow-jobs"]
    assert "post" in paths["/api/concepts/{concept_id}/flow-jobs"]
    assert "post" in paths["/api/concepts/{concept_id}/flow-jobs/{job_id}/cancel"]
