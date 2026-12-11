"""Xác nhận món over HTTP: the owner confirms, per clip or per scene, which menu dish the pictures
show. Covers the validation table, the text-conflict second look, the audit trail, atomic batches,
`affected_drafts`, the label states (fresh / suspended / orphaned) and the cheap, paged list."""

import uuid
from datetime import timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import event, select
from tests.helpers.brand import active_snapshot_id, seed_snapshot
from tests.helpers.dish_labels import T0, add_label
from tests.helpers.feedback import add_feedback
from tests.helpers.scenes import add_scene, add_source, quality
from tests.integration.api.conftest import ApiEnv, ApiEnvBuilder
from tests.integration.api.seeds import Draft, seed_draft, seed_render

from vian_studio.api.errors import ApiError
from vian_studio.api.routes import dish_labels as routes
from vian_studio.domain.enums import FeedbackEffect, RenderStatus
from vian_studio.domain.menu_messages import MENU_MISSING_MESSAGE
from vian_studio.models import AuditEvent, DishLabel, SourceVideo
from vian_studio.models.base import utcnow

KHO = "Cá kho tộ"
PHO = "Phở bò"
BUN = "Bún chả"
CANH = "Canh chua cá lóc"
MENU = [(KHO, ["cá kho làng Vũ Đại"]), (PHO, []), (BUN, []), (CANH, [])]
BASE = "/api/dish-labels"
RELABEL = FeedbackEffect.RELABEL
AI_LABEL = "Cảnh do AI tạo"


def _menu(env: ApiEnv) -> uuid.UUID:
    snapshot, _ = seed_snapshot(env.factory, MENU)
    return snapshot


def _clip(
    env: ApiEnv,
    texts: tuple[str | None, ...] = (None,),
    *,
    caption: str | None = None,
    keyframes: int = 1,
) -> tuple[uuid.UUID, list[uuid.UUID]]:
    source = add_source(env.settings, env.factory)
    if caption is not None:
        with env.factory() as session:
            row = session.get(SourceVideo, source)
            assert row is not None
            row.caption = caption
            session.commit()
    scenes = [
        add_scene(
            env.settings,
            env.factory,
            source,
            start_ms=index * 2000,
            transcript=text,
            keyframes=keyframes,
        )
        for index, text in enumerate(texts)
    ]
    return source, scenes


def _put_clip(env: ApiEnv, source: uuid.UUID, **body: Any) -> Any:
    return env.client.put(f"{BASE}/clips/{source}", headers=env.headers, json=body)


def _put_scene(env: ApiEnv, scene: uuid.UUID, **body: Any) -> Any:
    return env.client.put(f"{BASE}/scenes/{scene}", headers=env.headers, json=body)


def _batch(env: ApiEnv, source: uuid.UUID, **body: Any) -> Any:
    return env.client.put(f"{BASE}/clips/{source}/scenes", headers=env.headers, json=body)


def _clips(env: ApiEnv, **params: Any) -> dict[str, Any]:
    response = env.client.get(f"{BASE}/clips", params=params)
    assert response.status_code == 200, response.text
    page: dict[str, Any] = response.json()
    return page


def _item(env: ApiEnv, source: uuid.UUID) -> dict[str, Any]:
    for item in _clips(env, limit=200)["items"]:
        if item["source_id"] == str(source):
            found: dict[str, Any] = item
            return found
    raise AssertionError("clip is not listed")


def _detail(env: ApiEnv, source: uuid.UUID) -> dict[str, Any]:
    response = env.client.get(f"{BASE}/clips/{source}")
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


def _rows(env: ApiEnv) -> list[DishLabel]:
    with env.factory() as session:
        rows = list(session.scalars(select(DishLabel)))
        session.expunge_all()
        return rows


def _audit(env: ApiEnv, action: str) -> list[AuditEvent]:
    with env.factory() as session:
        rows = list(session.scalars(select(AuditEvent).where(AuditEvent.action == action)))
        session.expunge_all()
        return rows


def _code(response: Any) -> str:
    error: dict[str, Any] = response.json()["error"]
    return str(error["code"])


# ---------------------------------------------------------------- access


def test_an_anonymous_request_is_refused(build_env: ApiEnvBuilder) -> None:
    anonymous = build_env()
    for path in ("/summary", "/clips"):
        assert anonymous.client.get(BASE + path).status_code == 401


def test_a_mutation_without_the_csrf_token_is_refused(env: ApiEnv) -> None:
    _menu(env)
    source, scenes = _clip(env)
    for response in (
        env.client.put(f"{BASE}/clips/{source}", json={"dishes": [KHO]}),
        env.client.delete(f"{BASE}/clips/{source}"),
        env.client.put(f"{BASE}/scenes/{scenes[0]}", json={"dishes": [KHO]}),
        env.client.delete(f"{BASE}/scenes/{scenes[0]}"),
        env.client.put(
            f"{BASE}/clips/{source}/scenes",
            json={"items": [{"scene_id": str(scenes[0]), "dishes": [KHO]}]},
        ),
    ):
        assert response.status_code == 403
        assert _code(response) == "csrf_failed"
    assert _rows(env) == []


def test_without_an_approved_menu_every_route_says_so(env: ApiEnv) -> None:
    source, scenes = _clip(env)
    for response in (
        env.client.get(f"{BASE}/summary"),
        env.client.get(f"{BASE}/clips"),
        env.client.get(f"{BASE}/clips/{source}"),
        _put_clip(env, source, dishes=[KHO]),
        env.client.delete(f"{BASE}/clips/{source}", headers=env.headers),
        _put_scene(env, scenes[0], dishes=[KHO]),
        env.client.delete(f"{BASE}/scenes/{scenes[0]}", headers=env.headers),
        _batch(env, source, items=[{"scene_id": str(scenes[0]), "dishes": [KHO]}]),
    ):
        assert response.status_code == 409, response.text
        assert _code(response) == "brand_menu_missing"
        assert response.json()["error"]["message"] == MENU_MISSING_MESSAGE
    assert _rows(env) == []


# ---------------------------------------------------------------- validation table


def test_unknown_clips_and_scenes_are_not_found(env: ApiEnv) -> None:
    _menu(env)
    missing = uuid.uuid4()
    cases = [
        (env.client.get(f"{BASE}/clips/{missing}"), "clip"),
        (_put_clip(env, missing, dishes=[KHO]), "clip"),
        (env.client.delete(f"{BASE}/clips/{missing}", headers=env.headers), "clip"),
        (_put_scene(env, missing, dishes=[KHO]), "cảnh"),
        (env.client.delete(f"{BASE}/scenes/{missing}", headers=env.headers), "cảnh"),
        (_batch(env, missing, items=[{"scene_id": str(missing), "dishes": [KHO]}]), "clip"),
    ]
    for response, what in cases:
        assert response.status_code == 404, response.text
        assert _code(response) == "not_found"
        assert response.json()["error"]["message"] == f"Không tìm thấy {what}."


def test_the_validation_table(env: ApiEnv) -> None:
    _menu(env)
    source, scenes = _clip(env)
    off_menu = _put_clip(env, source, dishes=["Bò bít tết"])
    assert (off_menu.status_code, _code(off_menu)) == (422, "dish_label_not_on_menu")
    assert off_menu.json()["error"]["message"] == "Món phải là món trong menu đã duyệt."
    neither = _put_clip(env, source, dishes=[])
    assert (neither.status_code, _code(neither)) == (422, "dish_label_choice_required")
    assert neither.json()["error"]["message"] == "Hãy chọn món hoặc “Không phải món ăn”."
    both = _put_clip(env, source, dishes=[KHO], no_dish=True)
    assert (both.status_code, _code(both)) == (422, "dish_label_both")
    assert both.json()["error"]["message"] == "Không chọn món và “Không phải món ăn” cùng lúc."
    many = _put_clip(env, source, dishes=[KHO, PHO])
    assert (many.status_code, _code(many)) == (422, "dish_label_clip_single")
    assert many.json()["error"]["message"] == (
        "Clip có nhiều món thì hãy gắn món cho từng cảnh, đừng gắn cả clip."
    )
    assert _put_scene(env, scenes[0], dishes=["Bò bít tết"]).status_code == 422
    assert _code(_put_scene(env, scenes[0], dishes=[])) == "dish_label_choice_required"
    assert _code(_put_scene(env, scenes[0], dishes=[KHO], no_dish=True)) == "dish_label_both"
    assert _rows(env) == []


def test_a_scene_takes_up_to_four_dishes_and_a_clip_only_one(env: ApiEnv) -> None:
    _menu(env)
    source, scenes = _clip(env)
    assert _put_scene(env, scenes[0], dishes=[KHO, PHO, BUN, CANH]).status_code == 200
    assert _put_scene(env, scenes[0], dishes=[KHO, PHO, BUN, CANH, KHO]).status_code == 422
    assert _put_clip(env, source, dishes=[KHO, KHO]).status_code == 200  # the same dish twice
    with env.factory() as session:
        stored = {
            row.scene_id or row.source_video_id: row.dishes
            for row in session.scalars(select(DishLabel))
        }
    assert stored[source] == [KHO]
    assert stored[scenes[0]] == [KHO, PHO, BUN, CANH]


# ---------------------------------------------------------------- confirm and audit


def test_confirming_a_clip_stores_who_when_and_the_menu_snapshot(env: ApiEnv) -> None:
    snapshot = _menu(env)
    source, _ = _clip(env, caption="ca-kho-to-01")

    response = _put_clip(env, source, dishes=["cá kho làng vũ đại"])  # alias, any case

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["affected_drafts"] == 0
    label = body["clip"]["label"]
    assert label["level"] == "clip" and label["dishes"] == [KHO]  # the menu's own name
    assert label["no_dish"] is False and label["state"] == "fresh"
    assert label["confirmed_by"] == "Nguoi dung A" and label["overrode_text"] is False
    assert body["clip"]["status"] == "done"
    [row] = _rows(env)
    assert row.source_video_id == source and row.scene_id is None and row.dishes == [KHO]
    assert (
        row.confirmed_by == "Nguoi dung A"
        and row.confirmed_by_id == env.client.get("/api/session").json()["user_id"]
    )
    assert row.menu_snapshot_id == snapshot == active_snapshot_id(env.factory)
    assert abs((utcnow() - row.confirmed_at).total_seconds()) < 60
    [event_row] = _audit(env, "dish_label.confirm")
    assert (event_row.subject_type, event_row.subject_id) == ("source", str(source))
    assert event_row.details == {
        "level": "clip",
        "dishes": [KHO],
        "no_dish": False,
        "previous": None,
        "override_text": False,
    }


def test_a_diacritic_free_name_is_normalised_to_the_menu_name(env: ApiEnv) -> None:
    _menu(env)
    source, _ = _clip(env)
    assert _put_clip(env, source, dishes=["ca kho to"]).status_code == 200
    assert _rows(env)[0].dishes == [KHO]


def test_confirming_again_replaces_the_row_and_audits_the_previous_value(env: ApiEnv) -> None:
    _menu(env)
    source, _ = _clip(env)
    _put_clip(env, source, dishes=[KHO])
    before = _rows(env)[0].confirmed_at

    assert _put_clip(env, source, no_dish=True).status_code == 200

    [row] = _rows(env)
    assert row.dishes == [] and row.confirmed_at >= before
    second = _audit(env, "dish_label.confirm")[-1]
    assert second.details["previous"] == {"dishes": [KHO], "no_dish": False}
    assert second.details["no_dish"] is True
    assert len(_audit(env, "dish_label.confirm")) == 2


def test_the_audit_row_is_written_in_the_same_transaction(
    env: ApiEnv, monkeypatch: pytest.MonkeyPatch
) -> None:
    _menu(env)
    source, _ = _clip(env)

    def boom(*_args: Any, **_kwargs: Any) -> None:
        raise RuntimeError("audit failed")

    monkeypatch.setattr(routes.AuditService, "record", boom)
    assert _put_clip(env, source, dishes=[KHO]).status_code == 500
    assert _rows(env) == []


def test_a_concurrent_first_insert_is_retried_as_an_update(
    env: ApiEnv, monkeypatch: pytest.MonkeyPatch
) -> None:
    _menu(env)
    source, _ = _clip(env)
    real = routes._find_label
    raced = {"done": False}

    def blind(session: Any, **target: Any) -> Any:
        if not raced["done"]:
            raced["done"] = True
            add_label(env.factory, [PHO], source=source)  # another request inserted first
            return None
        return real(session, **target)

    monkeypatch.setattr(routes, "_find_label", blind)

    response = _put_clip(env, source, dishes=[KHO])

    assert response.status_code == 200, response.text
    [row] = _rows(env)
    assert row.dishes == [KHO]


# ---------------------------------------------------------------- clip default, scene override


def test_the_clip_default_reaches_its_scenes_and_a_scene_override_wins(env: ApiEnv) -> None:
    _menu(env)
    source, scenes = _clip(env, (None, None, None))
    _put_clip(env, source, dishes=[KHO])

    detail = _detail(env, source)
    assert [s["origin"] for s in detail["scenes"]] == ["clip", "clip", "clip"]
    assert all(s["label"]["dishes"] == [KHO] for s in detail["scenes"])
    assert detail["clip"]["scenes_labeled"] == 3

    response = _put_scene(env, scenes[1], dishes=[PHO])
    assert response.status_code == 200, response.text
    assert response.json()["scenes"][0]["origin"] == "scene"
    detail = _detail(env, source)
    by_id = {s["scene_id"]: s for s in detail["scenes"]}
    assert by_id[str(scenes[1])]["origin"] == "scene"
    assert by_id[str(scenes[1])]["label"]["dishes"] == [PHO]
    assert by_id[str(scenes[0])]["origin"] == "clip"
    assert detail["clip"]["scene_overrides"] == 1
    [audit_row] = _audit(env, "dish_label.confirm")[-1:]
    assert audit_row.subject_type == "scene" and audit_row.details["level"] == "scene"


def test_not_a_dish_on_a_scene_overrides_a_clip_dish(env: ApiEnv) -> None:
    _menu(env)
    source, scenes = _clip(env, (None, None))
    _put_clip(env, source, dishes=[KHO])

    assert _put_scene(env, scenes[0], no_dish=True).status_code == 200

    first, second = _detail(env, source)["scenes"]
    assert first["origin"] == "scene" and first["label"]["no_dish"] is True
    assert first["label"]["dishes"] == []
    assert second["origin"] == "clip" and second["label"]["dishes"] == [KHO]


def test_a_scene_without_any_label_has_origin_none(env: ApiEnv) -> None:
    _menu(env)
    source, _ = _clip(env)
    scene = _detail(env, source)["scenes"][0]
    assert scene["origin"] == "none" and scene["label"] is None
    assert _item(env, source)["label"] is None and _item(env, source)["status"] == "todo"


# ---------------------------------------------------------------- un-confirm


def test_unconfirming_returns_the_clip_to_todo_and_audits_the_previous_value(env: ApiEnv) -> None:
    _menu(env)
    source, _ = _clip(env)
    _put_clip(env, source, dishes=[KHO])

    response = env.client.delete(f"{BASE}/clips/{source}", headers=env.headers)

    assert response.status_code == 200, response.text
    assert response.json()["clip"]["status"] == "todo" and response.json()["clip"]["label"] is None
    assert _rows(env) == []
    [clear] = _audit(env, "dish_label.clear")
    assert clear.details == {"level": "clip", "previous": {"dishes": [KHO], "no_dish": False}}
    again = env.client.delete(f"{BASE}/clips/{source}", headers=env.headers)  # nothing left
    assert again.status_code == 200
    assert len(_audit(env, "dish_label.clear")) == 1


def test_unconfirming_a_scene_goes_back_to_inheriting(env: ApiEnv) -> None:
    _menu(env)
    source, scenes = _clip(env, (None, None))
    _put_clip(env, source, dishes=[KHO])
    _put_scene(env, scenes[0], dishes=[PHO])

    response = env.client.delete(f"{BASE}/scenes/{scenes[0]}", headers=env.headers)

    assert response.status_code == 200, response.text
    assert response.json()["scenes"][0]["origin"] == "clip"
    assert [r.source_video_id for r in _rows(env)] == [source]
    [clear] = _audit(env, "dish_label.clear")
    assert clear.subject_type == "scene" and clear.details["level"] == "scene"


# ---------------------------------------------------------------- text conflict second look


def test_a_text_dish_other_than_the_chosen_one_needs_a_second_look(env: ApiEnv) -> None:
    _menu(env)
    source, _ = _clip(env, (f"{PHO} nóng hổi",))

    refused = _put_clip(env, source, dishes=[KHO])

    assert refused.status_code == 409
    assert _code(refused) == "dish_label_text_conflict"
    assert refused.json()["error"]["message"] == (
        f"Chữ trong clip ghi “{PHO}” nhưng bạn chọn món khác. "
        "Nếu chữ ghi sai, hãy bấm xác nhận thêm lần nữa."
    )
    assert _rows(env) == []

    accepted = _put_clip(env, source, dishes=[KHO], override_text=True)

    assert accepted.status_code == 200, accepted.text
    assert accepted.json()["clip"]["label"]["overrode_text"] is True
    [row] = _rows(env)
    assert row.overrode_text is True
    assert _audit(env, "dish_label.confirm")[0].details["override_text"] is True


def test_choosing_the_dish_the_text_names_needs_no_second_look(env: ApiEnv) -> None:
    _menu(env)
    source, _ = _clip(env, (f"{KHO} nóng hổi",))

    response = _put_clip(env, source, dishes=[KHO], override_text=True)  # nothing to override

    assert response.status_code == 200
    assert _rows(env)[0].overrode_text is False


def test_not_a_dish_against_text_that_names_a_dish_needs_a_second_look(env: ApiEnv) -> None:
    _menu(env)
    source, scenes = _clip(env, (f"{KHO} nóng hổi",))
    assert _code(_put_scene(env, scenes[0], no_dish=True)) == "dish_label_text_conflict"
    assert _put_scene(env, scenes[0], no_dish=True, override_text=True).status_code == 200


def test_a_clip_default_is_checked_against_the_scenes_it_would_cover(env: ApiEnv) -> None:
    _menu(env)
    source, scenes = _clip(env, (None, f"{PHO} nóng hổi"))
    assert _code(_put_clip(env, source, dishes=[KHO])) == "dish_label_text_conflict"
    # the conflicting scene has its own decision, so the clip default does not reach it
    assert _put_scene(env, scenes[1], dishes=[PHO]).status_code == 200
    assert _put_clip(env, source, dishes=[KHO]).status_code == 200


def test_a_dish_staff_removed_from_the_scene_is_not_text_evidence(env: ApiEnv) -> None:
    _menu(env)
    source, scenes = _clip(env, (f"{PHO} nóng hổi",))
    add_feedback(env.factory, [(scenes[0], PHO, None, RELABEL)])
    assert _put_clip(env, source, dishes=[KHO]).status_code == 200


def test_a_text_dish_that_is_only_a_look_alike_needs_no_second_look(env: ApiEnv) -> None:
    _menu(env)
    source, _ = _clip(env, ("pho bo nong hoi",))  # no diacritics: not verified by the text
    assert _put_clip(env, source, dishes=[KHO]).status_code == 200


def test_the_batch_is_checked_per_scene_for_a_text_conflict(env: ApiEnv) -> None:
    _menu(env)
    source, scenes = _clip(env, (None, f"{PHO} nóng hổi"))
    items = [
        {"scene_id": str(scenes[0]), "dishes": [KHO]},
        {"scene_id": str(scenes[1]), "dishes": [KHO]},
    ]
    assert _code(_batch(env, source, items=items)) == "dish_label_text_conflict"
    assert _rows(env) == []
    ok = _batch(env, source, items=items, override_text=True)
    assert ok.status_code == 200, ok.text
    by_scene = {r.scene_id: r.overrode_text for r in _rows(env)}
    assert by_scene == {scenes[0]: False, scenes[1]: True}


# ---------------------------------------------------------------- batch


def test_the_batch_saves_every_item_with_one_audit_row(env: ApiEnv) -> None:
    _menu(env)
    source, scenes = _clip(env, (None, None, None))
    _put_scene(env, scenes[2], dishes=[BUN])  # replaced by the batch

    response = _batch(
        env,
        source,
        items=[
            {"scene_id": str(scenes[0]), "dishes": [KHO]},
            {"scene_id": str(scenes[1]), "dishes": [PHO, BUN]},
            {"scene_id": str(scenes[2]), "no_dish": True},
        ],
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert [s["scene_id"] for s in body["scenes"]] == [str(s) for s in scenes]
    assert body["clip"]["status"] == "done" and body["clip"]["scenes_labeled"] == 3
    stored = {row.scene_id: row.dishes for row in _rows(env)}
    assert stored == {scenes[0]: [KHO], scenes[1]: [PHO, BUN], scenes[2]: []}
    [event_row] = _audit(env, "dish_label.confirm_scenes")
    assert event_row.subject_type == "source" and event_row.subject_id == str(source)
    assert event_row.details["items"] == 3
    assert event_row.details["first"] == [str(s) for s in scenes]
    assert len(_audit(env, "dish_label.confirm")) == 1  # the setup one: the batch adds none


def test_one_invalid_item_saves_nothing(env: ApiEnv) -> None:
    _menu(env)
    source, scenes = _clip(env, (None, None))

    response = _batch(
        env,
        source,
        items=[
            {"scene_id": str(scenes[0]), "dishes": [KHO]},
            {"scene_id": str(scenes[1]), "dishes": ["Bò bít tết"]},
        ],
    )

    assert response.status_code == 422
    assert _code(response) == "dish_label_not_on_menu"
    assert _rows(env) == []
    assert _audit(env, "dish_label.confirm_scenes") == []


def test_a_scene_of_another_clip_in_the_batch_saves_nothing(env: ApiEnv) -> None:
    _menu(env)
    source, scenes = _clip(env, (None,))
    _, other_scenes = _clip(env, (None,))

    response = _batch(
        env,
        source,
        items=[
            {"scene_id": str(scenes[0]), "dishes": [KHO]},
            {"scene_id": str(other_scenes[0]), "dishes": [KHO]},
        ],
    )

    assert response.status_code == 404
    assert _rows(env) == []


def test_an_empty_batch_is_refused(env: ApiEnv) -> None:
    _menu(env)
    source, _ = _clip(env)
    assert _batch(env, source, items=[]).status_code == 422


# ---------------------------------------------------------------- affected drafts


def _dish_claim(dish: str, scene: str) -> dict[str, Any]:
    return {
        "text": dish,
        "kind": "dish_name",
        "dish_name": dish,
        "evidence": [{"kind": "scene_text", "ref": scene}],
        "human_review": False,
    }


def _draft_citing(env: ApiEnv) -> Draft:
    return seed_draft(
        env,
        claims=lambda lib: [_dish_claim(KHO, lib.scene_ids[0])],
        evidence_refs=frozenset(),
    )


def test_affected_drafts_counts_unexported_drafts_citing_a_changed_scene(env: ApiEnv) -> None:
    _menu(env)
    open_draft = _draft_citing(env)
    approved = _draft_citing(env)
    seed_render(env, approved.timeline_id, RenderStatus.APPROVED)
    scene = uuid.UUID(open_draft.library.scene_ids[0])
    with_same_scene = uuid.UUID(approved.library.scene_ids[0])

    first = _put_scene(env, scene, dishes=[KHO])
    unrelated = _put_scene(env, with_same_scene, dishes=[KHO])
    same = _put_scene(env, scene, dishes=[KHO])  # nothing changes
    removed = env.client.delete(f"{BASE}/scenes/{scene}", headers=env.headers)

    assert first.json()["affected_drafts"] == 1
    assert unrelated.json()["affected_drafts"] == 0  # only an exported draft cites that scene
    assert same.json()["affected_drafts"] == 0
    assert removed.json()["affected_drafts"] == 1


def test_a_clip_label_counts_the_drafts_citing_any_scene_of_the_clip(env: ApiEnv) -> None:
    _menu(env)
    draft = _draft_citing(env)
    scene = uuid.UUID(draft.library.scene_ids[0])
    with env.factory() as session:
        from vian_studio.models import Scene

        source = session.get(Scene, scene)
        assert source is not None
        source_id = source.source_video_id

    response = _put_clip(env, source_id, dishes=[PHO])

    assert response.json()["affected_drafts"] == 1


# ---------------------------------------------------------------- states


def test_a_dish_that_left_the_menu_makes_the_label_orphaned(env: ApiEnv) -> None:
    _menu(env)
    source, _ = _clip(env)
    _put_clip(env, source, dishes=[BUN])
    seed_snapshot(env.factory, [(KHO, []), (PHO, [])], replace_approved=True)

    item = _item(env, source)

    assert item["label"]["state"] == "orphaned" and item["label"]["orphaned_dishes"] == [BUN]
    assert item["label"]["dishes"] == [BUN]
    assert item["status"] == "reconfirm"
    assert _clips(env, status="reconfirm")["total"] == 1
    assert env.client.get(f"{BASE}/summary").json()["orphaned_labels"] == 1
    scene = _detail(env, source)["scenes"][0]
    assert scene["origin"] == "clip" and scene["label"]["state"] == "orphaned"


def test_a_newer_bao_sai_removal_suspends_the_label_and_confirming_again_restores_it(
    env: ApiEnv,
) -> None:
    _menu(env)
    source, scenes = _clip(env, (None, None))
    add_label(env.factory, [KHO], source=source, at=T0)
    add_feedback(env.factory, [(scenes[0], KHO, None, RELABEL)], created_at=T0 + timedelta(hours=1))

    item = _item(env, source)

    assert item["label"]["state"] == "suspended" and item["label"]["suspended_dishes"] == [KHO]
    assert item["status"] == "reconfirm"
    assert (
        _clips(env, status="reconfirm")["total"] == 1 and _clips(env, status="done")["total"] == 0
    )
    states = [s["label"]["state"] for s in _detail(env, source)["scenes"]]
    assert states == ["suspended", "fresh"]

    assert _put_clip(env, source, dishes=[KHO]).status_code == 200  # newer than the removal

    assert _item(env, source)["label"]["state"] == "fresh"
    assert _item(env, source)["status"] == "done"


def test_an_older_bao_sai_removal_does_not_suspend(env: ApiEnv) -> None:
    _menu(env)
    source, scenes = _clip(env)
    add_label(env.factory, [KHO], source=source, at=T0)
    add_feedback(env.factory, [(scenes[0], KHO, None, RELABEL)], created_at=T0 - timedelta(hours=1))
    assert _item(env, source)["label"]["state"] == "fresh"


# ---------------------------------------------------------------- list, summary, search


def test_the_summary_agrees_with_the_list_filters(env: ApiEnv) -> None:
    _menu(env)
    todo, _ = _clip(env, (None,))
    done_clip, _ = _clip(env, (None, None))
    partial, partial_scenes = _clip(env, (None, None))
    stale, _ = _clip(env, (None,))
    by_scenes, by_scene_ids = _clip(env, (None, None))
    add_label(env.factory, [KHO], source=done_clip)
    add_label(env.factory, [PHO], scene=partial_scenes[0])
    add_label(env.factory, [BUN], source=stale)
    for scene in by_scene_ids:
        add_label(env.factory, [KHO, PHO], scene=scene)
    seed_snapshot(env.factory, [(KHO, []), (PHO, []), (CANH, [])], replace_approved=True)

    summary = env.client.get(f"{BASE}/summary").json()

    assert summary == {
        "clips_total": 5,
        "clips_done": 2,
        "clips_partial": 1,
        "clips_todo": 1,
        "clips_reconfirm": 1,
        "scenes_covered": 5,
        "scenes_total": 8,
        "orphaned_labels": 1,
        "ai_clips": 0,
    }
    for status, key in (
        ("todo", "clips_todo"),
        ("partial", "clips_partial"),
        ("done", "clips_done"),
        ("reconfirm", "clips_reconfirm"),
        ("all", "clips_total"),
    ):
        page = _clips(env, status=status)
        assert page["total"] == summary[key] == len(page["items"])
        assert status == "all" or {i["status"] for i in page["items"]} == {status}
    assert {i["source_id"] for i in _clips(env, status="todo")["items"]} == {str(todo)}
    assert {i["source_id"] for i in _clips(env, status="partial")["items"]} == {str(partial)}
    assert {i["source_id"] for i in _clips(env, status="reconfirm")["items"]} == {str(stale)}
    assert {i["source_id"] for i in _clips(env, status="done")["items"]} == {
        str(done_clip),
        str(by_scenes),
    }


def test_the_search_ignores_case_and_accents(env: ApiEnv) -> None:
    _menu(env)
    wanted, _ = _clip(env, caption="Chả Cá Lăng - quay 01")
    _clip(env, caption="ca-kho-to-01")
    _clip(env, caption="cha-ca-thu")

    def found(q: str) -> set[str]:
        return {i["source_id"] for i in _clips(env, q=q)["items"]}

    assert found("CHẢ CÁ LĂNG") == found("cha ca lang") == {str(wanted)}
    assert len(found("cha ca")) == 2  # "cha-ca-thu" too: "-" is a space in a file name
    assert found("khong co") == set()


def test_the_list_is_paged(env: ApiEnv) -> None:
    _menu(env)
    ids = [str(_clip(env)[0]) for _ in range(5)]
    first = _clips(env, limit=2, offset=0)
    last = _clips(env, limit=2, offset=4)
    assert (first["total"], first["limit"], first["offset"]) == (5, 2, 0)
    assert len(first["items"]) == 2 and len(last["items"]) == 1
    seen = [i["source_id"] for o in (0, 2, 4) for i in _clips(env, limit=2, offset=o)["items"]]
    assert sorted(seen) == sorted(ids)


def test_a_clip_without_a_ready_scene_is_still_listed(env: ApiEnv) -> None:
    _menu(env)
    source = add_source(env.settings, env.factory)
    add_scene(env.settings, env.factory, source, start_ms=0, scores=quality(blocked=True))

    item = _item(env, source)

    assert item["scene_count"] == 0 and item["sample_frames"] == [] and item["status"] == "todo"
    assert _detail(env, source)["scenes"] == []


def test_sample_frames_are_evenly_spaced_middle_keyframes(env: ApiEnv) -> None:
    _menu(env)
    source, scenes = _clip(env, tuple(None for _ in range(9)), keyframes=3)

    frames = _item(env, source)["sample_frames"]

    order = [str(s) for s in scenes]
    picked = [f["scene_id"] for f in frames]
    assert len(picked) == 6 and len(set(picked)) == 6
    places = [order.index(p) for p in picked]
    assert places == sorted(places)  # in clip order
    assert places[0] <= 1 and places[-1] >= 7  # spread over the whole clip
    assert all(f["url"] == f"/api/media/keyframe-{f['scene_id']}-2" for f in frames)  # middle of 3
    five, _ = _clip(env, (None, None, None, None, None), keyframes=2)
    frames = _item(env, five)["sample_frames"]
    assert len(frames) == 5
    assert all(f["url"].endswith("-1") for f in frames)  # the middle of 2 keyframes is the first
    few, _ = _clip(env, (None, None))
    assert len(_item(env, few)["sample_frames"]) == 2


def test_the_list_item_carries_suggestions_and_the_text_dishes(env: ApiEnv) -> None:
    _menu(env)
    source, _ = _clip(env, (f"{KHO} nóng hổi", None), caption="pho-bo-01")

    item = _item(env, source)

    assert item["scene_count"] == 2 and item["text_dishes"] == [KHO]
    first = item["suggestions"][0]
    assert first["dish"] == KHO and first["sources"][0] == "text"
    assert (first["scenes"], first["of"]) == (1, 2)
    assert first["snippet"] == f"{KHO} nóng hổi"
    assert {"dish", "sources", "scenes", "of", "snippet", "confidence"} <= set(first)
    assert PHO in [s["dish"] for s in item["suggestions"]]  # from the file name


def test_the_detail_lists_every_scene_with_frames_text_and_suggestions(env: ApiEnv) -> None:
    _menu(env)
    long_text = f"{KHO} " + "rất ngon " * 40
    source, scenes = _clip(env, (long_text, None), keyframes=3)

    detail = _detail(env, source)

    assert detail["clip"]["source_id"] == str(source)
    first, second = detail["scenes"]
    assert first["scene_id"] == str(scenes[0]) and second["scene_id"] == str(scenes[1])
    assert first["keyframe_urls"] == [f"/api/media/keyframe-{scenes[0]}-{n}" for n in (1, 2, 3)]
    assert 0 < len(first["text"]) <= 121 and first["text"].startswith(KHO)
    assert second["text"] == ""
    assert [s["dish"] for s in first["suggestions"]] == [KHO]
    assert first["text_dishes"] == [KHO] and second["suggestions"] == []
    assert (first["start_ms"], first["end_ms"]) == (0, 1000)


# ---------------------------------------------------------------- cost


def test_one_page_costs_the_same_number_of_queries_however_big_the_library(env: ApiEnv) -> None:
    _menu(env)

    def grow(count: int, tag: str) -> uuid.UUID:
        """`count` clips with text, a clip label, a scene label and a Báo sai removal each."""
        last = uuid.uuid4()
        for index in range(count):
            source, scenes = _clip(env, (f"{KHO} {tag} {index}", f"{PHO} nóng", None))
            add_label(env.factory, [BUN], source=source)
            add_label(env.factory, [CANH], scene=scenes[1])
            add_feedback(env.factory, [(scenes[0], KHO, None, RELABEL)])
            last = source
        return last

    grow(25, "một")
    engine = env.factory.kw["bind"]
    seen: list[str] = []

    def record(_conn: Any, _cursor: Any, statement: str, *_rest: Any) -> None:
        seen.append(statement)

    def page_queries() -> int:
        seen.clear()
        event.listen(engine, "before_cursor_execute", record)
        try:
            response = env.client.get(f"{BASE}/clips", params={"limit": 25})
        finally:
            event.remove(engine, "before_cursor_execute", record)
        assert response.status_code == 200 and len(response.json()["items"]) == 25
        return len(seen)

    small = page_queries()
    grow(25, "hai")  # twice the clips, scenes, labels and lessons: the same page
    large = page_queries()

    print(f"QUERIES one page of 25 clips: {small} then {large}")
    for statement in seen:
        print("  ", " ".join(statement.split())[:110])
    assert small == large
    assert large <= 40


def test_the_summary_costs_a_constant_number_of_queries(env: ApiEnv) -> None:
    _menu(env)
    for index in range(10):
        _clip(env, (f"{KHO} số {index}", None))
    engine = env.factory.kw["bind"]
    seen: list[str] = []

    def record(_conn: Any, _cursor: Any, statement: str, *_rest: Any) -> None:
        seen.append(statement)

    def queries() -> int:
        seen.clear()
        event.listen(engine, "before_cursor_execute", record)
        try:
            assert env.client.get(f"{BASE}/summary").status_code == 200
        finally:
            event.remove(engine, "before_cursor_execute", record)
        return len(seen)

    few = queries()
    for index in range(10):
        _clip(env, (f"{PHO} số {index}", None, None))
    assert queries() == few


# ---------------------------------------------------------------- a clip an AI made is never named

AI_REFUSED = "Cảnh do AI tạo không gắn tên món được."


def _make_ai(env: ApiEnv, source: uuid.UUID, origin: str = "flow") -> None:
    with env.factory() as session:
        row = session.get(SourceVideo, source)
        assert row is not None
        row.origin = origin
        session.commit()


def _refused(response: Any) -> None:
    assert response.status_code == 422, response.text
    assert response.json()["error"] == {"code": "source_not_real", "message": AI_REFUSED}


def test_a_clip_an_ai_made_refuses_a_clip_label_and_stores_nothing(env: ApiEnv) -> None:
    _menu(env)
    source, _ = _clip(env)
    _make_ai(env, source)

    _refused(_put_clip(env, source, dishes=[KHO]))
    _refused(_put_clip(env, source, no_dish=True))

    assert _rows(env) == []
    assert _audit(env, "dish_label.confirm") == []


def test_a_scene_of_an_ai_clip_refuses_a_scene_label_and_stores_nothing(env: ApiEnv) -> None:
    _menu(env)
    source, scenes = _clip(env, (None, None))
    _make_ai(env, source)

    _refused(_put_scene(env, scenes[0], dishes=[PHO]))
    _refused(_put_scene(env, scenes[1], no_dish=True))

    assert _rows(env) == []
    assert _audit(env, "dish_label.confirm") == []


def test_a_batch_on_an_ai_clip_refuses_and_stores_no_scene(env: ApiEnv) -> None:
    _menu(env)
    source, scenes = _clip(env, (None, None))
    _make_ai(env, source)
    items = [{"scene_id": str(scene), "dishes": [KHO]} for scene in scenes]

    _refused(_batch(env, source, items=items))

    assert _rows(env) == []
    assert _audit(env, "dish_label.confirm_scenes") == []


def test_the_write_itself_refuses_an_ai_clip_below_the_route(env: ApiEnv) -> None:
    _menu(env)
    source, scenes = _clip(env)
    _make_ai(env, source)
    who = SimpleNamespace(display_name="chủ quán", user_id=uuid.uuid4())

    with env.factory() as session:
        menu = routes._menu(session)
        with pytest.raises(ApiError) as clip_refused:
            routes._store(session, who, menu, source=source, dishes=[KHO], overrode_text=False)
        with pytest.raises(ApiError) as scene_refused:
            routes._store(session, who, menu, scene=scenes[0], dishes=[KHO], overrode_text=False)
        session.rollback()

    assert clip_refused.value.status_code == 422 and clip_refused.value.code == "source_not_real"
    assert scene_refused.value.status_code == 422 and scene_refused.value.code == "source_not_real"
    assert _rows(env) == []


def test_a_real_clip_beside_an_ai_clip_still_takes_its_label(env: ApiEnv) -> None:
    _menu(env)
    ai, _ = _clip(env)
    real, real_scenes = _clip(env)
    _make_ai(env, ai)

    assert _put_clip(env, real, dishes=[KHO]).status_code == 200
    assert _put_scene(env, real_scenes[0], dishes=[PHO]).status_code == 200
    _refused(_put_clip(env, ai, dishes=[KHO]))

    assert {row.source_video_id for row in _rows(env) if row.source_video_id} == {real}
    assert len(_rows(env)) == 2


def test_a_clip_an_ai_made_is_not_counted_in_the_progress(env: ApiEnv) -> None:
    _menu(env)
    real, _ = _clip(env, (None, None))
    ai, _ = _clip(env, (None, None, None))
    _make_ai(env, ai)

    before = env.client.get(f"{BASE}/summary").json()
    assert before["clips_total"] == 1 and before["clips_todo"] == 1
    assert before["scenes_total"] == 2

    assert _put_clip(env, real, dishes=[KHO]).status_code == 200
    after = env.client.get(f"{BASE}/summary").json()
    assert after["clips_total"] == 1 and after["clips_done"] == 1 and after["clips_todo"] == 0
    assert after["scenes_covered"] == 2 and after["scenes_total"] == 2


def test_an_ai_clip_is_never_listed_and_is_counted_apart(env: ApiEnv) -> None:
    _menu(env)
    real, _ = _clip(env)
    ai, _ = _clip(env)
    _make_ai(env, ai)

    for status in ("all", "todo"):
        listed = _clips(env, status=status)
        assert [item["source_id"] for item in listed["items"]] == [str(real)]
        assert listed["total"] == 1
    summary = env.client.get(f"{BASE}/summary").json()
    assert summary["clips_total"] == 1 and summary["ai_clips"] == 1
    # the clip's own page still says where it comes from
    assert _detail(env, ai)["clip"]["origin_label"] == AI_LABEL
    assert _item(env, real)["origin"] is None and _item(env, real)["origin_label"] is None
