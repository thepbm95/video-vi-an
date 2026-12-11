"""The storyboard routes (phase B, S4): read the board, review it shot by shot, send it back to the
AI, ask for a late one, approve it (which is what queues the script)."""

import uuid
from typing import Any

import pytest
from sqlalchemy import select
from tests.helpers.render_seed import Library, seed_library
from tests.integration.api.conftest import ApiEnv

from vian_studio.api.openapi import build_openapi
from vian_studio.domain.enums import ConceptStatus, ContentPillar, JobKind, JobStatus
from vian_studio.models import Concept, FeedbackEvent, Job, Scene
from vian_studio.planning.display_text import find_banned_words
from vian_studio.planning.schemas import StoryboardDraft

KEYFRAMES = 3


def _library(env: ApiEnv) -> Library:
    files = []
    for index in range(3):  # unique files: source paths are unique in the database
        path = env.settings.data_root / "raw" / uuid.uuid4().hex[:8] / f"source{index}.mp4"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"x")
        files.append(path)
    library = seed_library(env.settings, env.factory, scenes=6, source_files=files)
    with env.factory() as session:
        ids = [uuid.UUID(s) for s in library.scene_ids]
        for scene in session.scalars(select(Scene).where(Scene.id.in_(ids))):
            scene.keyframes = [f"keyframes/{scene.id}/{n}.jpg" for n in range(1, KEYFRAMES + 1)]
        session.commit()
    return library


def _board(library: Library, *, pending_last: bool = False) -> dict[str, Any]:
    scenes = library.scene_ids
    shots: list[dict[str, Any]] = [
        {
            "role": "hook",
            "scene_id": scenes[0],
            "keyframe_n": 3,
            "content": "Nồi canh bốc hơi nghi ngút",
            "on_screen_text": "Nóng hổi",
            "look": "warm",
            "effect": "zoom_in",
            "transition": "dissolve",
            "duration_ms": 5000,
            "suggestions": [{"kind": "threejs", "value": "steam3", "reason": "Hơi nóng bay lên"}],
        },
        {  # no keyframe_n: the middle keyframe is shown
            "role": "food",
            "scene_id": scenes[1],
            "content": "Bày món ra đĩa",
            "duration_ms": 5000,
        },
        {
            "role": "interaction",
            "scene_id": scenes[2],
            "keyframe_n": 1,
            "content": "Khách gắp món đầu tiên",
            "duration_ms": 5000,
        },
    ]
    if pending_last:
        shots.append(
            {
                "role": "cta",
                "source": "pending",
                "content": "Cảnh quay mặt tiền quán lúc chiều",
                "duration_ms": 5000,
            }
        )
    return StoryboardDraft.model_validate(
        {"summary": "Bữa cơm từ bếp ra bàn", "shots": shots}
    ).to_data()


def seed_idea(
    env: ApiEnv,
    *,
    status: ConceptStatus = ConceptStatus.SHORTLISTED,
    board: bool = True,
    pending_last: bool = False,
    extra: dict[str, Any] | None = None,
) -> tuple[uuid.UUID, Library]:
    library = _library(env)
    data: dict[str, Any] = {"title": "Mâm cơm", **(extra or {})}
    if board:
        data["storyboard"] = _board(library, pending_last=pending_last)
    with env.factory() as session:
        concept = Concept(
            pillar=ContentPillar.FOOD_CRAVING,
            prompt_version="concept-v1",
            summary="Mâm cơm gia đình",
            status=status,
            data=data,
        )
        session.add(concept)
        session.commit()
        return concept.id, library


def get(env: ApiEnv, concept_id: uuid.UUID) -> Any:
    return env.client.get(f"/api/concepts/{concept_id}/storyboard")


def put_review(env: ApiEnv, concept_id: uuid.UUID, body: dict[str, Any]) -> Any:
    return env.client.put(
        f"/api/concepts/{concept_id}/storyboard-review", headers=env.headers, json=body
    )


def post(env: ApiEnv, concept_id: uuid.UUID, tail: str) -> Any:
    return env.client.post(f"/api/concepts/{concept_id}{tail}", headers=env.headers)


def events(env: ApiEnv) -> list[FeedbackEvent]:
    with env.factory() as session:
        rows = list(session.scalars(select(FeedbackEvent).order_by(FeedbackEvent.created_at)))
        session.expunge_all()
    return rows


def jobs(env: ApiEnv) -> list[Job]:
    with env.factory() as session:
        rows = list(session.scalars(select(Job).where(Job.kind == JobKind.CONCEPT_GENERATE)))
        session.expunge_all()
    return rows


def stored(env: ApiEnv, concept_id: uuid.UUID) -> dict[str, Any]:
    with env.factory() as session:
        row = session.get(Concept, concept_id)
        assert row is not None
        return dict(row.data or {})


def status_of(env: ApiEnv, concept_id: uuid.UUID) -> ConceptStatus:
    with env.factory() as session:
        row = session.get(Concept, concept_id)
        assert row is not None
        return row.status


HOP = {"index": 0, "verdict": "hop"}
DOI = {
    "index": 1,
    "verdict": "doi",
    "reason_codes": ["lech_mon"],
    "note": "Cảnh này không đúng món",
}


# ---- GET ----------------------------------------------------------------------------------------


def test_get_is_404_for_an_unknown_idea_and_for_an_idea_without_a_board(env: ApiEnv) -> None:
    assert get(env, uuid.uuid4()).status_code == 404
    concept_id, _ = seed_idea(env, status=ConceptStatus.PROPOSED, board=False)
    assert get(env, concept_id).status_code == 404


def test_get_returns_the_shots_with_keyframe_urls_and_unused_suggestions(env: ApiEnv) -> None:
    concept_id, library = seed_idea(env)
    response = get(env, concept_id)
    assert response.status_code == 200
    body = response.json()
    assert body["concept_id"] == str(concept_id)
    assert body["status"] == "shortlisted"
    assert body["summary"] == "Bữa cơm từ bếp ra bàn"
    assert body["duration_ms"] == 15_000
    first, second, third = body["shots"]
    assert first["index"] == 0 and first["keyframe_n"] == 3
    assert first["keyframe_url"] == f"/api/media/keyframe-{library.scene_ids[0]}-3"
    # no keyframe_n stored: the middle keyframe of the scene
    assert second["keyframe_n"] == 2
    assert second["keyframe_url"] == f"/api/media/keyframe-{library.scene_ids[1]}-2"
    assert third["keyframe_url"] == f"/api/media/keyframe-{library.scene_ids[2]}-1"
    assert first["suggestions"] == [
        {"kind": "threejs", "value": "steam3", "reason": "Hơi nóng bay lên", "used": False}
    ]
    assert second["suggestions"] == []
    assert (first["look"], first["effect"], first["transition"]) == ("warm", "zoom_in", "dissolve")
    assert body["review"] is None and body["coverage"] is None
    assert body["approve_blocked"] is None


def test_a_keyframe_the_scene_does_not_have_is_replaced_by_its_middle_one(env: ApiEnv) -> None:
    concept_id, library = seed_idea(env)
    with env.factory() as session:  # the scene lost its keyframes
        scene = session.get(Scene, uuid.UUID(library.scene_ids[2]))
        assert scene is not None
        scene.keyframes = []
        session.commit()
    third = get(env, concept_id).json()["shots"][2]
    assert third["keyframe_url"] is None and third["keyframe_n"] is None


def test_a_pending_shot_has_no_scene_and_no_picture(env: ApiEnv) -> None:
    concept_id, _ = seed_idea(env, pending_last=True)
    last = get(env, concept_id).json()["shots"][-1]
    assert last["source"] == "pending"
    assert last["scene_id"] is None and last["keyframe_url"] is None


def test_a_dish_that_could_not_be_verified_is_flagged_in_plain_words(env: ApiEnv) -> None:
    concept_id, _ = seed_idea(env)
    with env.factory() as session:
        concept = session.get(Concept, concept_id)
        assert concept is not None and concept.data is not None
        board = dict(concept.data["storyboard"])
        board["trimmed"] = ["dish_unverified:shot_1:Cá kho tộ", "look_unknown:shot_0:xyz"]
        concept.data = {**concept.data, "storyboard": board}
        session.commit()
    body = get(env, concept_id).json()
    assert body["shots"][0]["warnings"] == []
    [warning] = body["shots"][1]["warnings"]
    assert "Cá kho tộ" in warning and not find_banned_words(warning)


COVERAGE = {
    "ok": False,
    "covered": [
        {
            "shot_index": 0,
            "description": "Nồi canh",
            "shot_query": "nồi canh bốc hơi",
            "scene_id": str(uuid.uuid4()),
            "score": 0.9,
        }
    ],
    "missing": [
        {
            "shot_index": 2,
            "description": "Khách gắp món",
            "shot_query": "khách gắp món",
            "best_score": 0.4,
            "best_scene_id": None,
            "best_keyframe_url": None,
            "reason": "low_relevance",
        }
    ],
}


def test_get_returns_the_stored_coverage_and_blocks_approval_while_a_shot_is_missing(
    env: ApiEnv,
) -> None:
    concept_id, _ = seed_idea(env, extra={"coverage": COVERAGE})
    body = get(env, concept_id).json()
    assert body["coverage"]["ok"] is False
    assert body["coverage"]["missing"][0]["shot_index"] == 2
    assert body["coverage"]["missing"][0]["reason"] == "low_relevance"
    assert body["approve_blocked"] and not find_banned_words(body["approve_blocked"])


# ---- PUT review ---------------------------------------------------------------------------------


def test_review_is_404_409_and_422_where_it_should_be(env: ApiEnv) -> None:
    assert put_review(env, uuid.uuid4(), {"shots": [HOP]}).status_code == 404
    no_board, _ = seed_idea(env, status=ConceptStatus.PROPOSED, board=False)
    assert put_review(env, no_board, {"shots": [HOP]}).status_code == 409
    scripted, _ = seed_idea(env, status=ConceptStatus.VALIDATED)
    assert put_review(env, scripted, {"shots": [HOP]}).status_code == 409
    concept_id, _ = seed_idea(env)
    outside = {"shots": [{"index": 3, "verdict": "hop"}]}
    assert put_review(env, concept_id, outside).status_code == 422
    twice = {"shots": [HOP, {"index": 0, "verdict": "doi"}]}
    assert put_review(env, concept_id, twice).status_code == 422
    unknown = {"shots": [{"index": 0, "verdict": "bo"}]}
    assert put_review(env, concept_id, unknown).status_code == 422
    assert put_review(env, concept_id, {"shots": [HOP], "x": 1}).status_code == 422
    assert events(env) == [] and "storyboard_review" not in stored(env, concept_id)


def test_review_is_kept_and_written_as_feedback_events(env: ApiEnv) -> None:
    concept_id, library = seed_idea(env)
    response = put_review(env, concept_id, {"shots": [HOP, DOI], "note": "Nhịp hơi chậm"})
    assert response.status_code == 200, response.text
    review = response.json()["review"]
    assert [s["verdict"] for s in review["shots"]] == ["hop", "doi"]
    assert review["note"] == "Nhịp hơi chậm" and review["by"] == "Nguoi dung A"
    assert get(env, concept_id).json()["review"]["shots"][1]["note"] == "Cảnh này không đúng món"

    rows = events(env)
    assert [(e.kind, e.verdict, e.shot_index) for e in rows] == [
        ("shot_verdict", "hop", 0),
        ("shot_verdict", "doi", 1),
        ("storyboard_note", None, None),
    ]
    assert {e.source for e in rows} == {"storyboard"}
    assert {e.concept_id for e in rows} == {concept_id}
    assert rows[1].scene_ref == library.scene_ids[1]
    assert rows[1].reason_codes == ["lech_mon"]
    assert rows[1].reason_text == "Cảnh này không đúng món"
    assert rows[1].before is None and rows[1].after == {
        "verdict": "doi",
        "reason_codes": ["lech_mon"],
        "note": "Cảnh này không đúng món",
    }
    assert [e.status for e in rows] == ["applied", "pending", "pending"]
    assert rows[0].actor_name == "Nguoi dung A"
    assert rows[2].reason_text == "Nhịp hơi chậm"


def test_the_same_review_again_writes_no_new_event_and_a_change_replaces_the_pending_one(
    env: ApiEnv,
) -> None:
    concept_id, _ = seed_idea(env)
    put_review(env, concept_id, {"shots": [HOP, DOI]})
    assert len(events(env)) == 2
    put_review(env, concept_id, {"shots": [HOP, DOI]})
    assert len(events(env)) == 2  # nothing changed

    put_review(env, concept_id, {"shots": [HOP, {"index": 1, "verdict": "hop"}]})
    rows = events(env)
    assert len(rows) == 3
    assert rows[1].status == "discarded"  # the old "Đổi" is no longer asked for
    assert rows[2].verdict == "hop" and rows[2].before == {
        "verdict": "doi",
        "reason_codes": ["lech_mon"],
        "note": "Cảnh này không đúng món",
    }


def test_a_review_taken_back_is_removed_and_its_pending_event_discarded(env: ApiEnv) -> None:
    concept_id, _ = seed_idea(env)
    put_review(env, concept_id, {"shots": [DOI], "note": "Chậm"})
    response = put_review(env, concept_id, {"shots": []})
    assert response.json()["review"] is None
    assert "storyboard_review" not in stored(env, concept_id)
    assert [e.status for e in events(env)] == ["discarded", "discarded"]


# ---- revise -------------------------------------------------------------------------------------


def test_revise_needs_a_review_that_asks_for_something(env: ApiEnv) -> None:
    assert post(env, uuid.uuid4(), "/storyboard/revise").status_code == 404
    no_board, _ = seed_idea(env, status=ConceptStatus.PROPOSED, board=False)
    assert post(env, no_board, "/storyboard/revise").status_code == 409
    concept_id, _ = seed_idea(env)
    assert post(env, concept_id, "/storyboard/revise").status_code == 409  # no review
    put_review(env, concept_id, {"shots": [HOP]})  # only "Hợp": nothing to change
    assert post(env, concept_id, "/storyboard/revise").status_code == 409
    assert jobs(env) == []


def test_revise_queues_one_storyboard_only_job_and_sends_the_pending_notes(env: ApiEnv) -> None:
    concept_id, _ = seed_idea(env)
    put_review(env, concept_id, {"shots": [HOP, DOI], "note": "Nhịp hơi chậm"})
    first = post(env, concept_id, "/storyboard/revise")
    assert first.status_code == 202, first.text
    again = post(env, concept_id, "/storyboard/revise")
    assert again.json()["id"] == first.json()["id"]
    [job] = jobs(env)
    assert dict(job.payload) == {
        "concept_id": str(concept_id),
        "auto_script": False,
        "storyboard_only": True,
    }
    assert job.dedupe_key == f"storyboard_only:{concept_id}"
    rows = events(env)
    assert [e.status for e in rows] == ["applied", "sent", "sent"]
    assert rows[1].batch_id is not None and rows[1].batch_id == rows[2].batch_id
    assert rows[0].batch_id is None
    # the review is kept for the worker to read
    assert stored(env, concept_id)["storyboard_review"]["shots"][1]["verdict"] == "doi"


def test_a_review_cannot_change_while_the_ai_is_working_on_the_board(env: ApiEnv) -> None:
    concept_id, _ = seed_idea(env)
    put_review(env, concept_id, {"shots": [DOI]})
    assert post(env, concept_id, "/storyboard/revise").status_code == 202
    assert put_review(env, concept_id, {"shots": [HOP]}).status_code == 409
    assert post(env, concept_id, "/approve").status_code == 409
    with env.factory() as session:
        for job in session.scalars(select(Job)):
            job.status = JobStatus.SUCCEEDED
        session.commit()
    assert put_review(env, concept_id, {"shots": [HOP]}).status_code == 200


# ---- late storyboard ----------------------------------------------------------------------------


def test_a_late_storyboard_is_for_an_idea_that_has_none_yet(env: ApiEnv) -> None:
    assert post(env, uuid.uuid4(), "/storyboard").status_code == 404
    done, _ = seed_idea(env)
    assert post(env, done, "/storyboard").status_code == 409
    concept_id, _ = seed_idea(env, status=ConceptStatus.PROPOSED, board=False)
    first = post(env, concept_id, "/storyboard")
    assert first.status_code == 202, first.text
    assert post(env, concept_id, "/storyboard").json()["id"] == first.json()["id"]
    [job] = jobs(env)
    assert dict(job.payload) == {"concept_id": str(concept_id), "auto_script": False}
    assert job.dedupe_key == f"storyboard:{concept_id}"
    assert status_of(env, concept_id) is ConceptStatus.PROPOSED


# ---- approve ------------------------------------------------------------------------------------


def test_approve_queues_exactly_one_script_job_and_writes_one_event(env: ApiEnv) -> None:
    concept_id, _ = seed_idea(env)
    put_review(env, concept_id, {"shots": [HOP], "note": "Được rồi"})
    first = post(env, concept_id, "/approve")
    assert first.status_code == 202, first.text
    second = post(env, concept_id, "/approve")
    assert second.json()["id"] == first.json()["id"]
    [job] = jobs(env)
    assert dict(job.payload) == {"concept_id": str(concept_id)}
    assert job.dedupe_key == f"script:{concept_id}"
    approved = stored(env, concept_id)["storyboard_approved"]
    assert approved["by"] == "Nguoi dung A" and approved["at"]
    kinds = [(e.kind, e.status) for e in events(env)]
    assert kinds.count(("storyboard_review", "applied")) == 1
    assert ("storyboard_note", "resolved") in kinds  # the note is closed by the decision
    assert get(env, concept_id).json()["approved"] is True
    # the timeline is not planned here: the worker does it
    assert status_of(env, concept_id) is ConceptStatus.SHORTLISTED


@pytest.mark.parametrize(
    "setup",
    ["unknown", "no_board", "proposed", "scripted", "marked_change", "pending_shot", "missing"],
)
def test_approve_is_refused_until_the_board_is_ready(env: ApiEnv, setup: str) -> None:
    code = 409
    if setup == "unknown":
        concept_id, code = uuid.uuid4(), 404
    elif setup == "no_board":
        concept_id, _ = seed_idea(env, status=ConceptStatus.PROPOSED, board=False)
    elif setup == "proposed":
        concept_id, _ = seed_idea(env, status=ConceptStatus.PROPOSED)
    elif setup == "scripted":
        concept_id, _ = seed_idea(env, status=ConceptStatus.VALIDATED)
    elif setup == "marked_change":
        concept_id, _ = seed_idea(env)
        put_review(env, concept_id, {"shots": [DOI]})
    elif setup == "pending_shot":
        concept_id, _ = seed_idea(env, pending_last=True)
    else:
        concept_id, _ = seed_idea(env, extra={"coverage": COVERAGE})
    response = post(env, concept_id, "/approve")
    assert response.status_code == code, response.text
    assert jobs(env) == []
    if code == 409:
        assert not find_banned_words(response.json()["error"]["message"])
        assert "storyboard_approved" not in stored(env, concept_id)
        assert events(env) == [] or all(e.kind != "storyboard_review" for e in events(env))


def test_approve_goes_through_when_the_library_covers_every_shot(env: ApiEnv) -> None:
    ok = {**COVERAGE, "ok": True, "missing": []}
    concept_id, _ = seed_idea(env, extra={"coverage": ok})
    assert post(env, concept_id, "/approve").status_code == 202


# ---- the list of ideas --------------------------------------------------------------------------


def test_the_list_of_ideas_shows_cover_shot_count_and_seconds(env: ApiEnv) -> None:
    with_board, library = seed_idea(env)
    plain, _ = seed_idea(env, status=ConceptStatus.PROPOSED, board=False)
    rows = {row["id"]: row for row in env.client.get("/api/concepts").json()}
    card = rows[str(with_board)]
    assert card["cover_url"] == f"/api/media/keyframe-{library.scene_ids[0]}-3"
    assert card["shot_count"] == 3 and card["duration_seconds"] == 15.0
    bare = rows[str(plain)]
    assert bare["cover_url"] is None
    assert bare["shot_count"] is None and bare["duration_seconds"] is None


# ---- the contract -------------------------------------------------------------------------------


def test_the_new_routes_are_in_the_contract() -> None:
    paths = build_openapi()["paths"]
    assert "get" in paths["/api/concepts/{concept_id}/storyboard"]
    assert "post" in paths["/api/concepts/{concept_id}/storyboard"]
    assert "put" in paths["/api/concepts/{concept_id}/storyboard-review"]
    for tail in ("/storyboard", "/storyboard/revise", "/approve"):
        schema = paths[f"/api/concepts/{{concept_id}}{tail}"]["post"]["responses"]["202"][
            "content"
        ]["application/json"]["schema"]
        assert schema["$ref"].endswith("/JobOut"), tail
    shot = build_openapi()["components"]["schemas"]["StoryboardShotOut"]["properties"]
    assert {"keyframe_url", "suggestions", "warnings"} <= set(shot)
    card = build_openapi()["components"]["schemas"]["ConceptOut"]["properties"]
    assert {"cover_url", "shot_count", "duration_seconds"} <= set(card)


def test_heavy_text_notice_shows_in_storyboard_warnings_and_covered_without_blocking_approve(
    env: ApiEnv,
) -> None:
    from vian_studio.sources.frame_text import HEAVY_TEXT_NOTICE

    concept_id, library = seed_idea(env)
    with env.factory() as session:
        row = session.get(Concept, concept_id)
        assert row is not None
        data = dict(row.data or {})
        board = dict(data["storyboard"])
        board["trimmed"] = ["heavy_text:shot_0"]
        data["storyboard"] = board
        data["coverage"] = {
            "ok": True,
            "covered": [
                {
                    "shot_index": 0,
                    "description": "Cảnh 1",
                    "shot_query": "cảnh 1",
                    "scene_id": library.scene_ids[0],
                    "score": 0.7,
                    "status": "covered_with_notice",
                    "notice": HEAVY_TEXT_NOTICE,
                }
            ],
            "missing": [],
        }
        row.data = data
        session.commit()

    body = get(env, concept_id).json()
    assert HEAVY_TEXT_NOTICE in body["shots"][0]["warnings"]
    assert body["coverage"]["ok"] is True
    assert body["coverage"]["covered"][0]["status"] == "covered_with_notice"
    assert body["coverage"]["covered"][0]["notice"] == HEAVY_TEXT_NOTICE
    assert body["approve_blocked"] is None
    assert post(env, concept_id, "/approve").status_code == 202
