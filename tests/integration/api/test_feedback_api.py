"""Báo sai API: save a lesson, validate it in plain words, list and retire lessons, and show
what each scene of a script is taken for."""

import uuid
from typing import Any

import pytest
from sqlalchemy import select
from tests.helpers.brand import seed_snapshot
from tests.integration.api.conftest import ApiEnv
from tests.integration.api.seeds import Draft, seed_draft

from vian_studio.domain.enums import EvidenceStatus
from vian_studio.models import AuditEvent, FeedbackItem, MenuItem, Scene

MENU = [("Canh chua cá lóc", []), ("Cá kho tộ", ["cá kho làng"])]


def _draft(env: ApiEnv) -> Draft:
    seed_snapshot(env.factory, MENU)
    return seed_draft(env)


def _clips(draft: Draft) -> list[str]:
    return [clip.scene_id for clip in draft.draft.timeline.tracks.video]


def _report(env: ApiEnv, draft: Draft, **body: Any) -> Any:
    return env.client.post(
        f"/api/timelines/{draft.timeline_id}/feedback", headers=env.headers, json=body
    )


def _say(env: ApiEnv, scene_id: str, text: str) -> None:
    with env.factory() as session:
        scene = session.get(Scene, uuid.UUID(scene_id))
        assert scene is not None
        scene.transcript = text
        session.commit()


def _actions(env: ApiEnv) -> list[str]:
    with env.factory() as session:
        return [row.action for row in session.scalars(select(AuditEvent))]


def _dishes(env: ApiEnv, draft: Draft, scene_id: str) -> list[str]:
    clips = env.client.get(f"/api/timelines/{draft.timeline_id}").json()["lineage"]["clips"]
    return next(c["scene"]["dishes"] for c in clips if c["scene_id"] == scene_id)


def test_wrong_dish_with_a_menu_dish_is_saved_as_a_lesson(env: ApiEnv) -> None:
    draft = _draft(env)
    first = _clips(draft)[0]
    _say(env, first, "món cá kho tộ nóng hổi")
    response = _report(
        env,
        draft,
        kind="wrong_dish",
        reason="  Đây là canh chua, không phải cá kho  ",
        scenes=[{"scene_id": first, "right_dish": "canh chua cá lóc"}],
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["job"] is None and body["deleted"] is False
    lesson = body["feedback"]
    assert lesson["created_by"] == "Nguoi dung A" and lesson["kind"] == "wrong_dish"
    assert lesson["active"] is True and lesson["concept_id"] is not None
    assert lesson["reason"] == "Đây là canh chua, không phải cá kho"
    assert lesson["timeline_id"] == str(draft.timeline_id)
    assert lesson["script_title"] == draft.draft.timeline.title
    assert lesson["scenes"] == [
        {
            "scene_id": first,
            "wrong_dish": "Cá kho tộ",  # filled by the server from what the scene is taken for
            "right_dish": "Canh chua cá lóc",  # the menu's own spelling
            "effect": "relabel",
            "keyframe_url": None,
        }
    ]
    assert _actions(env).count("feedback.create") == 1


def test_the_script_shows_what_each_scene_is_taken_for_after_corrections(env: ApiEnv) -> None:
    draft = _draft(env)
    first = _clips(draft)[0]
    _say(env, first, "món cá kho tộ nóng hổi")
    assert _dishes(env, draft, first) == ["Cá kho tộ"]
    _report(
        env,
        draft,
        kind="wrong_dish",
        reason="Là canh chua",
        scenes=[{"scene_id": first, "right_dish": "Canh chua cá lóc"}],
    )
    assert _dishes(env, draft, first) == ["Canh chua cá lóc"]


def test_effects_follow_the_kind(env: ApiEnv) -> None:
    draft = _draft(env)
    first, second = _clips(draft)[:2]
    cut = _report(
        env,
        draft,
        kind="bad_cut",
        reason="Cắt giữa động tác",
        scenes=[{"scene_id": first}, {"scene_id": first}],
    ).json()["feedback"]
    assert [(s["scene_id"], s["effect"]) for s in cut["scenes"]] == [(first, "demote")]
    other = _report(
        env, draft, kind="other", reason="Cảnh mờ", scenes=[{"scene_id": second}]
    ).json()["feedback"]
    assert [s["effect"] for s in other["scenes"]] == ["demote"]
    idea = _report(
        env, draft, kind="bad_idea", reason="Không hợp quán", scenes=[{"scene_id": second}]
    ).json()["feedback"]
    assert idea["scenes"] == []
    unknown = _report(
        env,
        draft,
        kind="wrong_dish",
        reason="Không rõ là món gì",
        scenes=[{"scene_id": second, "unknown": True}],
    ).json()["feedback"]
    assert unknown["scenes"] == [
        {
            "scene_id": second,
            "wrong_dish": None,
            "right_dish": None,
            "effect": "relabel",
            "keyframe_url": None,
        }
    ]


@pytest.mark.parametrize(
    ("body", "code"),
    [
        ({"kind": "other", "reason": "   "}, "feedback_reason_required"),
        ({"kind": "wrong_dish", "reason": "sai"}, "feedback_scenes_required"),
        ({"kind": "bad_cut", "reason": "sai", "scenes": []}, "feedback_scenes_required"),
        (
            {"kind": "wrong_dish", "reason": "sai", "scenes": [{"scene_id": "FIRST"}]},
            "feedback_dish_required",
        ),
        (
            {
                "kind": "wrong_dish",
                "reason": "sai",
                "scenes": [{"scene_id": "FIRST", "right_dish": "Cá kho tộ", "unknown": True}],
            },
            "feedback_dish_required",
        ),
        (
            {
                "kind": "wrong_dish",
                "reason": "sai",
                "scenes": [{"scene_id": "FIRST", "right_dish": "Phở bò"}],
            },
            "feedback_dish_not_on_menu",
        ),
        (
            {
                "kind": "wrong_dish",
                "reason": "sai",
                "scenes": [
                    {"scene_id": "FIRST", "wrong_dish": "Cá kho tộ", "right_dish": "cá kho làng"}
                ],
            },
            "feedback_same_dish",
        ),
        (
            {"kind": "bad_cut", "reason": "sai", "scenes": [{"scene_id": "OTHER"}]},
            "feedback_scene_not_in_script",
        ),
        ({"kind": "other", "reason": "x" * 1001}, "feedback_reason_too_long"),
        ({"kind": "other", "reason": "  " + "x" * 1001 + "  "}, "feedback_reason_too_long"),
    ],
)
def test_invalid_reports_are_refused_in_plain_words_and_save_nothing(
    env: ApiEnv, body: dict[str, Any], code: str
) -> None:
    draft = _draft(env)
    ids = {"FIRST": _clips(draft)[0], "OTHER": str(uuid.uuid4())}
    for scene in body.get("scenes", []):
        scene["scene_id"] = ids[scene["scene_id"]]
    response = _report(env, draft, **body)
    assert response.status_code == 422, response.text
    error = response.json()["error"]
    assert error["code"] == code and error["message"]
    with env.factory() as session:
        assert session.scalars(select(FeedbackItem)).all() == []
    assert "feedback.create" not in _actions(env)


def test_an_unknown_script_is_404_and_the_token_is_required(env: ApiEnv) -> None:
    missing = env.client.post(
        f"/api/timelines/{uuid.uuid4()}/feedback",
        headers=env.headers,
        json={"kind": "other", "reason": "sai"},
    )
    assert missing.status_code == 404
    draft = _draft(env)
    no_token = env.client.post(
        f"/api/timelines/{draft.timeline_id}/feedback", json={"kind": "other", "reason": "sai"}
    )
    assert no_token.status_code == 403


def test_lessons_are_listed_newest_first_and_retiring_hides_one(env: ApiEnv) -> None:
    draft = _draft(env)
    older = _report(env, draft, kind="other", reason="Thứ nhất").json()["feedback"]["id"]
    newer = _report(env, draft, kind="other", reason="Thứ hai").json()["feedback"]["id"]
    page = env.client.get("/api/feedback").json()
    assert [item["id"] for item in page["items"]] == [newer, older] and page["total"] == 2
    retired = env.client.post(f"/api/feedback/{older}/retire", headers=env.headers)
    assert retired.status_code == 200 and retired.json()["active"] is False
    assert [item["id"] for item in env.client.get("/api/feedback").json()["items"]] == [newer]
    every = env.client.get("/api/feedback", params={"include_retired": True}).json()
    assert {item["id"] for item in every["items"]} == {older, newer}
    assert _actions(env).count("feedback.retire") == 1
    gone = env.client.post(f"/api/feedback/{uuid.uuid4()}/retire", headers=env.headers)
    assert gone.status_code == 404


def test_retiring_a_relabel_gives_the_scene_its_label_back(env: ApiEnv) -> None:
    draft = _draft(env)
    first = _clips(draft)[0]
    _say(env, first, "món cá kho tộ nóng hổi")
    lesson = _report(
        env,
        draft,
        kind="wrong_dish",
        reason="Là canh chua",
        scenes=[{"scene_id": first, "right_dish": "Canh chua cá lóc"}],
    ).json()["feedback"]["id"]
    env.client.post(f"/api/feedback/{lesson}/retire", headers=env.headers)
    assert _dishes(env, draft, first) == ["Cá kho tộ"]


def test_a_reason_of_1000_characters_with_surrounding_spaces_is_accepted(env: ApiEnv) -> None:
    draft = _draft(env)
    response = _report(env, draft, kind="other", reason="   " + "x" * 1000 + "  " + chr(10))
    assert response.status_code == 201, response.text
    assert response.json()["feedback"]["reason"] == "x" * 1000


def test_an_explicit_wrong_dish_is_stored_under_its_menu_name(env: ApiEnv) -> None:
    draft = _draft(env)
    first, second = _clips(draft)[:2]
    lesson = _report(
        env,
        draft,
        kind="wrong_dish",
        reason="Không phải cá kho",
        scenes=[
            {"scene_id": first, "wrong_dish": "  cá kho làng ", "unknown": True},  # an alias
            {"scene_id": second, "wrong_dish": "Phở bò", "right_dish": "Canh chua cá lóc"},
        ],
    ).json()["feedback"]
    wrong = {s["scene_id"]: (s["wrong_dish"], s["right_dish"]) for s in lesson["scenes"]}
    assert wrong == {
        first: ("Cá kho tộ", None),  # the menu's own name, as the dialog shows it
        second: ("Phở bò", "Canh chua cá lóc"),  # not on the menu: kept as typed
    }


def test_an_unverified_menu_dish_is_neither_shown_nor_accepted_as_the_right_dish(
    env: ApiEnv,
) -> None:
    draft = _draft(env)
    first = _clips(draft)[0]
    _say(env, first, "món cá kho tộ nóng hổi")
    assert _dishes(env, draft, first) == ["Cá kho tộ"]
    with env.factory() as session:
        item = session.scalars(select(MenuItem).where(MenuItem.canonical_name == "Cá kho tộ")).one()
        item.status = EvidenceStatus.PROVISIONAL
        session.commit()
    assert _dishes(env, draft, first) == []  # the dialog never shows a dish staff cannot pick
    response = _report(
        env,
        draft,
        kind="wrong_dish",
        reason="Là cá kho",
        scenes=[{"scene_id": first, "right_dish": "Cá kho tộ"}],
    )
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "feedback_dish_not_on_menu"
    with env.factory() as session:
        assert session.scalars(select(FeedbackItem)).all() == []


def test_a_scene_deleted_from_the_library_cannot_be_reported(env: ApiEnv) -> None:
    draft = _draft(env)
    first = _clips(draft)[0]
    with env.factory() as session:
        scene = session.get(Scene, uuid.UUID(first))
        assert scene is not None
        session.delete(scene)
        session.commit()
    response = _report(env, draft, kind="bad_cut", reason="Cắt xấu", scenes=[{"scene_id": first}])
    assert response.status_code == 422
    error = response.json()["error"]
    assert error["code"] == "feedback_scene_missing" and error["message"]
    with env.factory() as session:
        assert session.scalars(select(FeedbackItem)).all() == []


def test_retiring_twice_is_harmless_and_audited_once(env: ApiEnv) -> None:
    draft = _draft(env)
    lesson = _report(env, draft, kind="other", reason="Sai").json()["feedback"]["id"]
    first = env.client.post(f"/api/feedback/{lesson}/retire", headers=env.headers)
    again = env.client.post(f"/api/feedback/{lesson}/retire", headers=env.headers)
    assert first.status_code == again.status_code == 200
    assert again.json()["active"] is False and again.json()["id"] == lesson
    assert _actions(env).count("feedback.retire") == 1


def test_retiring_needs_the_token(env: ApiEnv) -> None:
    draft = _draft(env)
    lesson = _report(env, draft, kind="other", reason="Sai").json()["feedback"]["id"]
    refused = env.client.post(f"/api/feedback/{lesson}/retire")
    assert refused.status_code == 403
    with env.factory() as session:
        item = session.get(FeedbackItem, uuid.UUID(lesson))
        assert item is not None and item.active is True
    assert "feedback.retire" not in _actions(env)


def test_a_huge_reason_is_refused_by_the_schema_and_saves_nothing(env: ApiEnv) -> None:
    """Final review: the body itself is bounded (4000), before the trimmed 1000 check."""
    draft = _draft(env)
    response = _report(env, draft, kind="other", reason="x" * 4001)
    assert response.status_code == 422, response.text
    error = response.json()["error"]
    assert error["code"] == "validation_error"
    assert any(d["loc"][-1] == "reason" for d in error["details"])
    with env.factory() as session:
        assert session.scalars(select(FeedbackItem)).all() == []
    within = _report(env, draft, kind="other", reason="x" * 4000)
    assert within.status_code == 422
    assert within.json()["error"]["code"] == "feedback_reason_too_long"  # the plain words
