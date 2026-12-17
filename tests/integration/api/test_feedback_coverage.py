"""Every route that changes a video, an idea or a storyboard leaves its own feedback
events (phase B, task F4): the right kind, source and status, the place (clip, shot, second, scene,
target), what it was before and after, who did it, which project, and nothing at all when the call
is refused.

Phase C reads these rows to learn from the owner. A route that changes something and writes no
event teaches it nothing, so `test_every_changing_route_is_accounted_for` lists every route that
changes data and fails for one it has not been told about: add the event (and its test here) or
say why the route needs none."""

import uuid
from typing import Any

import pytest
from sqlalchemy import select
from tests.helpers.brand import seed_snapshot
from tests.helpers.render_seed import Library, seed_library
from tests.integration.api.conftest import ApiEnv, ApiEnvBuilder
from tests.integration.api.seeds import Draft, seed_draft, seed_render
from tests.integration.api.test_3d_suggestions import CURL, LOGO, asked_video
from tests.integration.api.test_coverage_routes import resolve, seed, stored_coverage
from tests.integration.api.test_flow_routes import body as flow_body
from tests.integration.api.test_flow_routes import make as make_flow_job
from tests.integration.api.test_flow_routes import ready as flow_ready
from tests.integration.api.test_flow_timeline import _ai_clip as ai_clip
from tests.integration.api.test_flow_timeline import _body as timeline_body
from tests.integration.api.test_flow_timeline import _insert as insert_ai_clip
from tests.integration.api.test_flow_timeline import _make as make_timeline_job
from tests.integration.api.test_flow_timeline import _ready as timeline_ready
from tests.integration.api.test_revise_idea_route import revise, seed_open_idea
from tests.integration.api.test_storyboard_routes import DOI, HOP, post, put_review, seed_idea
from tests.integration.api.test_storyboard_suggestions import decide

from vian_studio.api.auth import user_id_for
from vian_studio.api.openapi import build_openapi
from vian_studio.config import DEFAULT_PROJECT_ID
from vian_studio.domain.enums import RenderStatus, TimelineValidationStatus
from vian_studio.feedback_events.schemas import FeedbackEventOut
from vian_studio.feedback_events.service import list_feedback_events
from vian_studio.models import FeedbackEvent, Timeline

NOTE = "Mở đầu bằng cảnh khách đang chờ món"


# --- reading and checking -----------------------------------------------------------------------


def _all(env: ApiEnv) -> list[FeedbackEventOut]:
    with env.factory() as session:
        return list_feedback_events(session, DEFAULT_PROJECT_ID, limit=1000)


def _fresh(env: ApiEnv, known: set[uuid.UUID]) -> list[FeedbackEventOut]:
    """The events written since `known` was taken, oldest first."""
    return [e for e in _all(env) if e.id not in known]


def _known(env: ApiEnv) -> set[uuid.UUID]:
    return {e.id for e in _all(env)}


def _who_and_where(events: list[FeedbackEventOut]) -> None:
    """Whoever is signed in did it, in the one project there is."""
    for event in events:
        assert event.actor_name == "Nguoi dung A" and event.actor_id == str(user_id_for("Nguoi dung A"))
        assert event.project_id == DEFAULT_PROJECT_ID
        assert event.lesson_id is None  # no lesson has taken it yet


def _one(env: ApiEnv, known: set[uuid.UUID], **expected: Any) -> FeedbackEventOut:
    """Exactly one event since `known`, with these fields."""
    events = _fresh(env, known)
    assert len(events) == 1, [(e.kind, e.target_ref) for e in events]
    [event] = events
    _who_and_where(events)
    for name, value in expected.items():
        assert getattr(event, name) == value, f"{name}: {getattr(event, name)!r} != {value!r}"
    return event


def _nothing(env: ApiEnv, known: set[uuid.UUID]) -> None:
    assert _fresh(env, known) == []


# --- the editor: PATCH /timelines/{id}/edit -------------------------------------------------------


def _draft(env: ApiEnv, **kwargs: Any) -> Draft:
    # A short hook: its 2 s are enough to read it, so the house rules have nothing to lengthen.
    return seed_draft(env, hook="Mâm cơm đầy ắp", inside_guard=True, **kwargs)


def _edit(env: ApiEnv, draft: Draft, *ops: dict[str, Any], **extra: Any) -> Any:
    return env.client.patch(
        f"/api/timelines/{draft.timeline_id}/edit",
        headers=env.headers,
        json={"ops": list(ops), **extra},
    )


def test_edit_a_transition_is_one_transition_change(env: ApiEnv) -> None:
    draft = _draft(env)
    known = _known(env)
    res = _edit(env, draft, {"op": "set_transition", "clip_index": 1, "transition": "dissolve"})
    assert res.status_code == 200, res.text
    _one(
        env,
        known,
        source="editor",
        kind="transition_change",
        status="applied",
        timeline_id=draft.timeline_id,
        clip_index=1,
        scene_ref=draft.library.scene_ids[1],
        target_ref="transition:1",
        before={"transition_out": "cut"},
        after={"transition_out": "dissolve"},
        batch_id=None,
    )


def test_edit_the_effects_of_a_clip_is_one_effect_change(env: ApiEnv) -> None:
    draft = _draft(env)
    known = _known(env)
    res = _edit(
        env, draft, {"op": "set_effects", "clip_index": 2, "motion": "zoom_in", "look": "warm"}
    )
    assert res.status_code == 200, res.text
    _one(
        env,
        known,
        source="editor",
        kind="effect_change",
        timeline_id=draft.timeline_id,
        clip_index=2,
        scene_ref=draft.library.scene_ids[2],
        target_ref="clip:2",
        before={"motion": "none", "look": "none"},
        after={"motion": "zoom_in", "look": "warm"},
    )


def _save_restaurant(env: ApiEnv) -> None:
    body = {
        "display_name": "Nhà hàng Vị An",
        "branches": [{"name": "Cơ sở 1", "address": "12 Phố Huế, Hà Nội"}],
        "hotline": "0912 345 678",
    }
    assert env.client.put("/api/restaurant-info", headers=env.headers, json=body).status_code == 200


def test_edit_the_end_card_is_one_effect_change_on_the_whole_video(env: ApiEnv) -> None:
    draft = _draft(env)
    _save_restaurant(env)
    known = _known(env)
    res = _edit(env, draft, {"op": "set_end_card", "enabled": True})
    assert res.status_code == 200, res.text
    _one(
        env,
        known,
        source="editor",
        kind="effect_change",
        status="applied",
        timeline_id=draft.timeline_id,
        clip_index=None,
        scene_ref=None,
        target_ref="end_card",
        before={"end_card": False},
        after={"end_card": True},
        batch_id=None,
    )
    known = _known(env)
    assert _edit(env, draft, {"op": "set_end_card", "enabled": False}).status_code == 200
    _one(env, known, kind="effect_change", before={"end_card": True}, after={"end_card": False})


def test_edit_the_end_card_refused_leaves_no_event(env: ApiEnv) -> None:
    draft = _draft(env)
    known = _known(env)  # no restaurant details saved
    res = _edit(env, draft, {"op": "set_end_card", "enabled": True})
    assert res.status_code == 422
    assert res.json()["error"]["code"] == "restaurant_info_missing"
    _nothing(env, known)


def _extra_library(env: ApiEnv) -> Library:
    files = []
    for index in range(2):
        path = env.settings.data_root / "raw" / uuid.uuid4().hex[:8] / f"extra{index}.mp4"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"x")
        files.append(path)
    return seed_library(env.settings, env.factory, scenes=2, source_files=files)


def test_edit_inserting_a_scene_is_one_scene_insert(env: ApiEnv) -> None:
    draft = _draft(env)
    new_scene = _extra_library(env).scene_ids[0]
    known = _known(env)
    res = _edit(env, draft, {"op": "insert_scene", "scene_id": new_scene, "index": 2})
    assert res.status_code == 200, res.text
    event = _one(
        env,
        known,
        source="editor",
        kind="scene_insert",
        timeline_id=draft.timeline_id,
        clip_index=2,
        scene_ref=new_scene,
        before=None,
    )
    assert event.after is not None and "source_in_ms" in event.after


def test_edit_removing_a_scene_is_one_scene_remove(env: ApiEnv) -> None:
    draft = _draft(env)
    known = _known(env)
    assert _edit(env, draft, {"op": "remove_scene", "clip_index": 3}).status_code == 200
    event = _one(
        env,
        known,
        source="editor",
        kind="scene_remove",
        timeline_id=draft.timeline_id,
        clip_index=3,
        scene_ref=draft.library.scene_ids[3],
        after=None,
    )
    assert event.before is not None and "source_in_ms" in event.before


def test_edit_moving_a_scene_is_one_scene_reorder(env: ApiEnv) -> None:
    draft = _draft(env)
    known = _known(env)
    res = _edit(env, draft, {"op": "move_scene", "from_index": 4, "to_index": 2})
    assert res.status_code == 200, res.text
    _one(
        env,
        known,
        source="editor",
        kind="scene_reorder",
        timeline_id=draft.timeline_id,
        scene_ref=draft.library.scene_ids[4],
    )


def test_edit_adding_and_removing_a_text_are_one_text_edit_each(env: ApiEnv) -> None:
    draft = _draft(env)
    known = _known(env)
    add = {
        "op": "add_text",
        "text": "Nóng hổi vừa ra lò",
        "start_ms": 8000,
        "end_ms": 11000,
        "style": "body",
        "position": "middle",
    }
    assert _edit(env, draft, add).status_code == 200
    with env.factory() as session:
        row = session.get(Timeline, draft.timeline_id)
        assert row is not None
        added = len(row.data["tracks"]["text"]) - 1
    added_event = _one(
        env, known, source="editor", kind="text_edit", target_ref=f"overlay:{added}", before=None
    )
    assert added_event.after is not None and added_event.after["text"] == "Nóng hổi vừa ra lò"
    known = _known(env)
    assert _edit(env, draft, {"op": "remove_text", "text_index": added}).status_code == 200
    removed = _one(env, known, source="editor", kind="text_edit", target_ref=f"overlay:{added}")
    assert removed.after is None and removed.before is not None


def test_edit_taking_a_change_back_is_one_undo_and_closes_the_first_event(env: ApiEnv) -> None:
    draft = _draft(env)
    assert (
        _edit(
            env, draft, {"op": "set_transition", "clip_index": 1, "transition": "dissolve"}
        ).status_code
        == 200
    )
    [original] = _all(env)
    known = _known(env)
    res = _edit(
        env, draft, {"op": "revert_event", "event_id": str(original.id)}, reason_text="Làm lại"
    )
    assert res.status_code == 200, res.text
    _one(
        env,
        known,
        source="editor",
        kind="undo",
        status="applied",
        timeline_id=draft.timeline_id,
        clip_index=1,
        scene_ref=draft.library.scene_ids[1],
        target_ref="transition:1",
        reason_text="Làm lại",
        before={"transition_out": "dissolve"},
        after={"transition_out": "cut", "reverted_event_id": str(original.id)},
    )
    assert [e.status for e in _all(env) if e.id == original.id] == ["discarded"]


def test_edit_with_two_operations_leaves_two_events_in_one_batch(env: ApiEnv) -> None:
    draft = _draft(env)
    res = _edit(
        env,
        draft,
        {"op": "set_transition", "clip_index": 1, "transition": "dissolve"},
        {"op": "set_effects", "clip_index": 2, "motion": "zoom_in"},
        reason_codes=["nhip_cham"],
        reason_text="Nhịp chậm",
    )
    assert res.status_code == 200, res.text
    first, second = _all(env)
    _who_and_where([first, second])
    assert (first.kind, second.kind) == ("transition_change", "effect_change")
    assert first.batch_id is not None and first.batch_id == second.batch_id
    assert (first.reason_codes, first.reason_text) == (["nhip_cham"], "Nhịp chậm")


@pytest.mark.parametrize(
    "op",
    [
        {"op": "set_transition", "clip_index": 99, "transition": "dissolve"},  # no such clip
        {"op": "set_transition", "clip_index": 1, "transition": "khong_co"},  # no such transition
        {"op": "set_effects", "clip_index": 2},  # asks for nothing
        {"op": "remove_text", "text_index": 0},  # the hook text stays
        {"op": "revert_event", "event_id": str(uuid.uuid4())},  # nothing to take back
    ],
)
def test_edit_refused_leaves_no_event(env: ApiEnv, op: dict[str, Any]) -> None:
    draft = _draft(env)
    known = _known(env)
    assert _edit(env, draft, op).status_code in (404, 409, 422)
    _nothing(env, known)


def test_edit_that_changes_nothing_leaves_no_event(env: ApiEnv) -> None:
    draft = _draft(env)
    known = _known(env)
    res = _edit(env, draft, {"op": "set_transition", "clip_index": 1, "transition": "cut"})
    assert res.status_code == 200, res.text
    _nothing(env, known)


# --- the editor: PATCH /timelines/{id}/overlays, POST .../overlay-layout --------------------------

BODY_TEXT = {
    "text": "Nóng hổi vừa ra lò",
    "start_ms": 8000,
    "end_ms": 11000,
    "style": "body",
    "position": "middle",
}
CENTRE = {"x": 0.5, "y": 0.5}


def _overlay_draft(env: ApiEnv) -> tuple[Draft, int]:
    """A script with a body text; the text's index."""
    draft = _draft(env)
    with env.factory() as session:
        row = session.get(Timeline, draft.timeline_id)
        assert row is not None
        data = dict(row.data)
        tracks = dict(data["tracks"])
        tracks["text"] = [*tracks["text"], dict(BODY_TEXT)]
        row.data = {**data, "tracks": tracks}
        session.commit()
        return draft, len(tracks["text"]) - 1


def _patch(env: ApiEnv, draft: Draft, body: dict[str, Any]) -> Any:
    detail = env.client.get(f"/api/timelines/{draft.timeline_id}", headers=env.headers)
    assert detail.status_code == 200, detail.text
    return env.client.patch(
        f"/api/timelines/{draft.timeline_id}/overlays",
        headers=env.headers,
        json={"updated_at": detail.json()["updated_at"], **body},
    )


def test_overlays_moving_a_text_is_one_overlay_move(env: ApiEnv) -> None:
    draft, index = _overlay_draft(env)
    known = _known(env)
    res = _patch(env, draft, {"texts": [{"index": index, "placement": {**CENTRE, "scale": 1.2}}]})
    assert res.status_code == 200, res.text
    placed = {"x": 0.5, "y": 0.5, "scale": 1.2, "rotation": 0.0}
    _one(
        env,
        known,
        source="editor",
        kind="overlay_move",
        status="applied",
        timeline_id=draft.timeline_id,
        target_ref=f"overlay:{index}",
        at_ms=BODY_TEXT["start_ms"],
        before={"placement": None},
        after={"placement": placed},
    )


def test_overlays_restyling_a_text_is_one_overlay_style(env: ApiEnv) -> None:
    draft, index = _overlay_draft(env)
    known = _known(env)
    res = _patch(env, draft, {"texts": [{"index": index, "look": "16b", "accent": "earth_orange"}]})
    assert res.status_code == 200, res.text
    _one(
        env,
        known,
        source="editor",
        kind="overlay_style",
        target_ref=f"overlay:{index}",
        before={"look": None, "accent": None},
        after={"look": "16b", "accent": "earth_orange"},
    )


def test_overlays_rewording_a_text_is_one_text_edit(env: ApiEnv) -> None:
    draft, index = _overlay_draft(env)
    known = _known(env)
    res = _patch(env, draft, {"texts": [{"index": index, "text": "Thơm lừng cả gian bếp"}]})
    assert res.status_code == 200, res.text
    _one(
        env,
        known,
        source="editor",
        kind="text_edit",
        target_ref=f"overlay:{index}",
        before={"text": BODY_TEXT["text"]},
        after={"text": "Thơm lừng cả gian bếp"},
    )


def test_overlays_moving_the_effect_of_a_clip_names_the_clip_and_its_scene(env: ApiEnv) -> None:
    draft, _ = _overlay_draft(env)
    with env.factory() as session:
        row = session.get(Timeline, draft.timeline_id)
        assert row is not None
        data = dict(row.data)
        tracks = dict(data["tracks"])
        video = [dict(c) for c in tracks["video"]]
        video[2]["sticker"] = "fire"
        row.data = {**data, "tracks": {**tracks, "video": video}}
        session.commit()
    known = _known(env)
    spot = {"x": 0.65, "y": 0.35, "scale": 1.5, "rotation": -12.0}
    res = _patch(env, draft, {"clips": [{"clip_index": 2, "placements": {"sticker": spot}}]})
    assert res.status_code == 200, res.text
    _one(
        env,
        known,
        source="editor",
        kind="overlay_move",
        clip_index=2,
        scene_ref=draft.library.scene_ids[2],
        target_ref="sticker:clip2",
        before={"placement": None},
        after={"placement": spot},
    )


def test_overlays_font_pack_is_one_overlay_style(env: ApiEnv) -> None:
    draft, _ = _overlay_draft(env)
    known = _known(env)
    assert _patch(env, draft, {"font_pack": "p3"}).status_code == 200
    _one(
        env,
        known,
        source="editor",
        kind="overlay_style",
        target_ref="font_pack",
        before={"font_pack": None},
        after={"font_pack": "p3"},
    )


@pytest.mark.parametrize(
    "change",
    [
        {"texts": [{"index": 99, "placement": CENTRE}]},  # not a text of the video
        {"texts": [{"index": 0, "placement": {"x": 0.5, "y": 0.97}}]},  # outside the safe zone
        {"font_pack": "khong_co"},
    ],
)
def test_overlays_refused_leaves_no_event(env: ApiEnv, change: dict[str, Any]) -> None:
    draft, _ = _overlay_draft(env)
    known = _known(env)
    assert _patch(env, draft, change).status_code == 422
    _nothing(env, known)


def test_overlay_layout_only_measures_and_writes_nothing(env: ApiEnv) -> None:
    draft, _ = _overlay_draft(env)
    known = _known(env)
    res = env.client.post(
        f"/api/timelines/{draft.timeline_id}/overlay-layout",
        headers=env.headers,
        json={"items": [{"text": "Nóng hổi", "style": "body", "placement": CENTRE}]},
    )
    assert res.status_code == 200, res.text
    _nothing(env, known)


# --- the editor: POST /timelines/{id}/revise-batch -----------------------------------------------


def test_revise_batch_leaves_one_event_per_item_sent(env: ApiEnv) -> None:
    draft = _draft(env)
    known = _known(env)
    res = env.client.post(
        f"/api/timelines/{draft.timeline_id}/revise-batch",
        headers=env.headers,
        json={
            "scene_reviews": [
                {"clip_index": 1, "verdict": "doi", "reason_codes": ["too_dark"], "note": "Tối"}
            ],
            "text_edits": [{"index": 0, "text": "Nóng hổi"}],
            "marks": [{"at_ms": 2500, "clip_index": 0, "text": "Cắt sớm hơn"}],
            "whole_note": "Nhịp hơi chậm",
        },
    )
    assert res.status_code == 202, res.text
    events = _fresh(env, known)
    assert [e.kind for e in events] == ["scene_verdict", "text_edit", "timed_note", "whole_note"]
    _who_and_where(events)
    assert {(e.source, e.status, e.timeline_id) for e in events} == {
        ("editor", "sent", draft.timeline_id)
    }
    assert {e.batch_id for e in events} == {uuid.UUID(res.json()["batch_id"])}
    verdict, edit, mark, whole = events
    assert (verdict.clip_index, verdict.verdict) == (1, "doi")
    assert verdict.scene_ref == draft.library.scene_ids[1]
    assert (verdict.reason_codes, verdict.reason_text) == (["too_dark"], "Tối")
    assert edit.target_ref == "overlay:0" and edit.after == {"text": "Nóng hổi"}
    assert (mark.at_ms, mark.clip_index, mark.reason_text) == (2500, 0, "Cắt sớm hơn")
    assert whole.reason_text == "Nhịp hơi chậm" and whole.clip_index is None


def test_revise_batch_refused_leaves_no_event(env: ApiEnv) -> None:
    draft = _draft(env)
    known = _known(env)
    url = f"/api/timelines/{draft.timeline_id}/revise-batch"
    assert env.client.post(url, headers=env.headers, json={}).status_code == 422
    bad = {"scene_reviews": [{"clip_index": 99, "verdict": "doi"}]}
    assert env.client.post(url, headers=env.headers, json=bad).status_code == 422
    _nothing(env, known)


# --- Báo sai: POST /timelines/{id}/feedback ------------------------------------------------------


def test_bao_sai_is_one_report_wrong_beside_its_lesson(env: ApiEnv) -> None:
    seed_snapshot(env.factory, [("Canh chua cá lóc", []), ("Cá kho tộ", [])])
    draft = seed_draft(env)
    first = draft.draft.timeline.tracks.video[0].scene_id
    known = _known(env)
    res = env.client.post(
        f"/api/timelines/{draft.timeline_id}/feedback",
        headers=env.headers,
        json={
            "kind": "wrong_dish",
            "reason": "Đây là canh chua",
            "scenes": [{"scene_id": first, "right_dish": "Canh chua cá lóc"}],
        },
    )
    assert res.status_code == 201, res.text
    _one(
        env,
        known,
        source="bao_sai",
        kind="report_wrong",
        status="applied",
        timeline_id=draft.timeline_id,
        reason_text="Đây là canh chua",
        after={
            "feedback_item_id": res.json()["feedback"]["id"],
            "kind": "wrong_dish",
            "action": "none",
            "scenes": 1,
        },
    )


def test_bao_sai_refused_leaves_no_event(env: ApiEnv) -> None:
    seed_snapshot(env.factory, [("Canh chua cá lóc", [])])
    draft = seed_draft(env)
    known = _known(env)
    url = f"/api/timelines/{draft.timeline_id}/feedback"
    assert (
        env.client.post(url, headers=env.headers, json={"kind": "other", "reason": " "}).status_code
        == 422
    )
    redo = {"kind": "other", "reason": "Làm lại", "action": "redo"}
    assert env.client.post(url, headers=env.headers, json=redo).status_code == 409
    _nothing(env, known)


# --- the storyboard ---------------------------------------------------------------------------


def test_storyboard_review_leaves_one_event_per_verdict_and_one_for_the_note(env: ApiEnv) -> None:
    concept_id, library = seed_idea(env)
    known = _known(env)
    assert put_review(env, concept_id, {"shots": [HOP]}).status_code == 200
    _one(
        env,
        known,
        source="storyboard",
        kind="shot_verdict",
        verdict="hop",
        status="applied",  # "Hợp" asks the AI for nothing
        concept_id=concept_id,
        shot_index=0,
        scene_ref=library.scene_ids[0],
    )
    known = _known(env)
    assert (
        put_review(env, concept_id, {"shots": [HOP, DOI], "note": "Nhịp hơi chậm"}).status_code
        == 200
    )
    verdict, note = _fresh(env, known)  # "Hợp" was unchanged: only "Đổi" and the note are new
    _who_and_where([verdict, note])
    assert (verdict.kind, verdict.verdict, verdict.status) == ("shot_verdict", "doi", "pending")
    assert (verdict.shot_index, verdict.scene_ref) == (1, library.scene_ids[1])
    assert (verdict.reason_codes, verdict.reason_text) == (["lech_mon"], "Cảnh này không đúng món")
    assert verdict.after == {
        "verdict": "doi",
        "reason_codes": ["lech_mon"],
        "note": "Cảnh này không đúng món",
    }
    assert (note.kind, note.status, note.reason_text) == (
        "storyboard_note",
        "pending",
        "Nhịp hơi chậm",
    )
    assert {e.source for e in (verdict, note)} == {"storyboard"}
    assert {e.concept_id for e in (verdict, note)} == {concept_id}


def test_storyboard_review_refused_leaves_no_event(env: ApiEnv) -> None:
    concept_id, _ = seed_idea(env)
    known = _known(env)
    assert (
        put_review(env, concept_id, {"shots": [{"index": 9, "verdict": "hop"}]}).status_code == 422
    )
    assert put_review(env, uuid.uuid4(), {"shots": [HOP]}).status_code == 404
    _nothing(env, known)


def test_storyboard_using_and_skipping_a_suggestion_is_one_ai_suggestion_each(env: ApiEnv) -> None:
    concept_id, library = seed_idea(env)
    known = _known(env)
    assert decide(env, concept_id, 0, 0, True).status_code == 200
    shown = {"kind": "threejs", "value": "steam3"}
    _one(
        env,
        known,
        source="storyboard",
        kind="ai_suggestion",
        verdict="hop",
        status="applied",
        concept_id=concept_id,
        shot_index=0,
        scene_ref=library.scene_ids[0],
        target_ref="suggestion:shot0:0",
        before={"used": False, **shown},
        after={"used": True, **shown},
    )
    known = _known(env)
    assert decide(env, concept_id, 0, 0, False).status_code == 200
    _one(env, known, kind="ai_suggestion", verdict="bo", target_ref="suggestion:shot0:0")


def test_storyboard_suggestion_refused_leaves_no_event(env: ApiEnv) -> None:
    concept_id, _ = seed_idea(env)
    known = _known(env)
    assert decide(env, concept_id, 5, 0, True).status_code == 404
    assert decide(env, concept_id, 0, 0, "co").status_code == 422
    _nothing(env, known)


def test_storyboard_sending_the_review_back_changes_the_old_events_and_adds_none(
    env: ApiEnv,
) -> None:
    concept_id, _ = seed_idea(env)
    put_review(env, concept_id, {"shots": [HOP, DOI], "note": "Chậm"})
    known = _known(env)
    assert post(env, concept_id, "/storyboard/revise").status_code == 202
    _nothing(env, known)  # the "Đổi" and the note are the events; sending them marks them sent
    asked = [e for e in _all(env) if e.status == "sent"]
    assert [e.kind for e in asked] == ["shot_verdict", "storyboard_note"]
    assert len({e.batch_id for e in asked}) == 1 and asked[0].batch_id is not None


def test_storyboard_approving_is_one_storyboard_review(env: ApiEnv) -> None:
    concept_id, _ = seed_idea(env)
    put_review(env, concept_id, {"shots": [HOP]})
    known = _known(env)
    assert post(env, concept_id, "/approve").status_code == 202
    _one(
        env,
        known,
        source="storyboard",
        kind="storyboard_review",
        verdict="hop",
        status="applied",
        concept_id=concept_id,
    )
    known = _known(env)
    assert post(env, concept_id, "/approve").status_code == 202  # pressed twice: the same job
    _nothing(env, known)


def test_storyboard_approving_what_is_not_ready_leaves_no_event(env: ApiEnv) -> None:
    concept_id, _ = seed_idea(env, pending_last=True)  # one shot is still to be found
    known = _known(env)
    assert post(env, concept_id, "/approve").status_code == 409
    _nothing(env, known)


def test_storyboard_a_note_on_an_idea_without_a_board_is_one_storyboard_note(env: ApiEnv) -> None:
    concept_id = seed_open_idea(env)
    known = _known(env)
    assert revise(env, concept_id, {"note": NOTE}).status_code == 202
    event = _one(
        env,
        known,
        source="storyboard",
        kind="storyboard_note",
        status="sent",
        concept_id=concept_id,
        target_ref="idea",
        reason_text=NOTE,
    )
    assert event.batch_id is not None


def test_storyboard_a_note_refused_leaves_no_event(env: ApiEnv) -> None:
    concept_id = seed_open_idea(env)
    known = _known(env)
    assert revise(env, concept_id, {"note": "  "}).status_code == 422
    assert revise(env, uuid.uuid4(), {"note": NOTE}).status_code == 404
    _nothing(env, known)


def test_storyboard_asking_for_a_late_board_writes_nothing(env: ApiEnv) -> None:
    concept_id = seed_open_idea(env)
    known = _known(env)
    assert post(env, concept_id, "/storyboard").status_code == 202  # only queues the work
    _nothing(env, known)


# --- the idea's missing shots ------------------------------------------------------------------


@pytest.mark.parametrize("action", ["upload", "animated", "flow", "edit_idea"])
def test_coverage_choice_is_one_coverage_choice(env: ApiEnv, action: str) -> None:
    concept_id = seed(env, coverage=stored_coverage())
    known = _known(env)
    res = resolve(env, concept_id, {"action": action, "confirm_cost": action == "flow"})
    assert res.status_code == 200, res.text
    after: dict[str, Any] = {"action": action, "shots": [1, 2]}
    if action == "flow":
        after["cost_confirmed"] = True
    _one(
        env,
        known,
        source="create",
        kind="coverage_choice",
        status="applied",
        concept_id=concept_id,
        reason_codes=[action],
        before=None,
        after=after,
    )


def test_coverage_a_new_choice_records_the_old_one_as_before(env: ApiEnv) -> None:
    concept_id = seed(env, coverage=stored_coverage())
    assert resolve(env, concept_id, {"action": "upload"}).status_code == 200
    known = _known(env)
    assert resolve(env, concept_id, {"action": "animated"}).status_code == 200
    _one(env, known, kind="coverage_choice", before={"action": "upload"})


def test_coverage_refused_and_recheck_leave_no_event(env: ApiEnv) -> None:
    concept_id = seed(env, coverage=stored_coverage())
    known = _known(env)
    assert resolve(env, concept_id, {"action": "flow"}).status_code == 409  # cost not agreed
    assert resolve(env, uuid.uuid4(), {"action": "upload"}).status_code == 404
    _nothing(env, known)


# --- Google Flow packages ----------------------------------------------------------------------


def test_flow_making_a_package_is_one_ai_suggestion_and_setting_it_aside_another(
    env: ApiEnv,
) -> None:
    concept_id, ids = flow_ready(env)
    known = _known(env)
    made = make_flow_job(env, concept_id, flow_body(ids))
    assert made.status_code == 200, made.text
    job = made.json()
    event = _one(
        env,
        known,
        source="create",
        kind="ai_suggestion",
        verdict="hop",
        status="applied",
        concept_id=concept_id,
        shot_index=1,
        target_ref=f"flow:{job['id']}",
        reason_codes=["flow", "dao_chao"],
    )
    assert event.after is not None and event.after["cost_confirmed"] is True
    known = _known(env)
    path = f"/api/concepts/{concept_id}/flow-jobs/{job['id']}/cancel"
    assert env.client.post(path, headers=env.headers).status_code == 200
    _one(
        env,
        known,
        source="create",
        kind="ai_suggestion",
        verdict="bo",
        concept_id=concept_id,
        shot_index=1,
        target_ref=f"flow:{job['id']}",
        before={"status": "waiting_owner"},
        after={"job_id": job["id"], "status": "cancelled"},
    )
    known = _known(env)
    assert env.client.post(path, headers=env.headers).status_code == 409  # already set aside
    _nothing(env, known)


def test_flow_a_package_for_a_place_in_a_video_points_at_its_video_and_clip(env: ApiEnv) -> None:
    draft = timeline_ready(env)
    known = _known(env)
    made = make_timeline_job(env, draft, timeline_body())
    assert made.status_code == 200, made.text
    job = made.json()
    event = _one(
        env,
        known,
        source="create",
        kind="ai_suggestion",
        verdict="hop",
        status="applied",
        timeline_id=draft.timeline_id,
        clip_index=2,
        shot_index=None,
        target_ref=f"flow:{job['id']}",
        reason_codes=["flow", "dao_chao"],
    )
    assert event.after is not None and event.after["insert_at"] == 2
    known = _known(env)
    path = f"/api/concepts/{event.concept_id}/flow-jobs/{job['id']}/cancel"
    assert env.client.post(path, headers=env.headers).status_code == 200
    _one(
        env,
        known,
        source="create",
        kind="ai_suggestion",
        verdict="bo",
        timeline_id=draft.timeline_id,
        clip_index=2,
        shot_index=None,
        target_ref=f"flow:{job['id']}",
        before={"status": "waiting_owner"},
    )


def test_flow_a_refused_package_for_a_place_leaves_no_event(env: ApiEnv) -> None:
    draft = timeline_ready(env)
    known = _known(env)
    unconfirmed = make_timeline_job(env, draft, timeline_body(confirm_cost=False))
    assert unconfirmed.status_code == 409
    assert make_timeline_job(env, draft, timeline_body(insert_at=0)).status_code == 409
    assert make_timeline_job(env, draft, timeline_body(situation="khong_co")).status_code == 422
    _nothing(env, known)


def test_flow_the_clip_put_in_the_video_is_one_scene_insert_and_one_ai_suggestion(
    env: ApiEnv,
) -> None:
    draft = timeline_ready(env)
    job = make_timeline_job(env, draft, timeline_body()).json()
    source = ai_clip(env, draft, job)
    known = _known(env)
    note = insert_ai_clip(env, source)
    assert note is not None and len(note["inserted"]) == 1
    events = _fresh(env, known)
    _who_and_where(events)
    assert sorted((e.source, e.kind) for e in events) == [
        ("create", "ai_suggestion"),
        ("editor", "scene_insert"),
    ]
    for event in events:
        assert event.timeline_id == draft.timeline_id and event.clip_index == 2
    insert = next(e for e in events if e.kind == "scene_insert")
    assert insert.scene_ref == note["inserted"][0] and insert.status == "applied"
    suggestion = next(e for e in events if e.kind == "ai_suggestion")
    assert suggestion.verdict == "hop" and suggestion.target_ref == f"flow:{job['id']}"
    known = _known(env)
    again = insert_ai_clip(env, source)  # the same clip again changes nothing
    assert again is not None and again["skipped"] == "already inserted"
    _nothing(env, known)


def test_flow_refused_package_leaves_no_event(env: ApiEnv) -> None:
    concept_id, ids = flow_ready(env)
    known = _known(env)
    assert make_flow_job(env, concept_id, flow_body(ids, confirm_cost=False)).status_code == 409
    assert make_flow_job(env, concept_id, flow_body(ids, situation="khong_co")).status_code == 422
    _nothing(env, known)


# --- what is not written yet -------------------------------------------------------------------


# --- the old script screen: PATCH /timelines/{id}/text -------------------------------------------


def _text(env: ApiEnv, draft: Draft, **body: Any) -> Any:
    return env.client.patch(
        f"/api/timelines/{draft.timeline_id}/text", headers=env.headers, json=body
    )


def _with_menu(env: ApiEnv) -> Draft:
    seed_snapshot(env.factory, [("Phở bò", ["pho bo"])])
    return _draft(env)


def test_the_old_text_route_leaves_one_text_edit_per_changed_field(env: ApiEnv) -> None:
    draft = _with_menu(env)
    known = _known(env)
    res = _text(env, draft, hook="Mâm cơm mới")
    assert res.status_code == 200, res.text
    _one(
        env,
        known,
        source="editor",
        kind="text_edit",
        status="applied",
        timeline_id=draft.timeline_id,
        target_ref="hook",
        before={"text": "Mâm cơm đầy ắp"},
        after={"text": "Mâm cơm mới"},
        batch_id=None,
    )
    known = _known(env)
    res = _text(env, draft, hook="Mâm cơm khác", caption="Bữa cơm nhà ấm áp")
    assert res.status_code == 200, res.text
    hook, caption = _fresh(env, known)
    assert (hook.target_ref, caption.target_ref) == ("hook", "caption")
    assert hook.after == {"text": "Mâm cơm khác"} and caption.after == {"text": "Bữa cơm nhà ấm áp"}
    assert hook.batch_id is not None and hook.batch_id == caption.batch_id  # one request


def test_the_old_text_route_leaves_nothing_when_refused_or_unchanged(env: ApiEnv) -> None:
    draft = _with_menu(env)
    known = _known(env)
    assert _text(env, draft, hook="Mâm cơm đầy ắp").status_code == 200  # the same words
    assert _text(env, draft).status_code == 400  # nothing to change
    assert _text(env, draft, hook=" ").status_code == 400
    assert (
        _text(env, draft, hook="Thử ngay Phở bò gia truyền").status_code == 400
    )  # undeclared dish
    _nothing(env, known)
    seed_render(env, draft.timeline_id, RenderStatus.APPROVED)
    assert _text(env, draft, hook="Mâm cơm mới").status_code == 409  # approved: frozen
    _nothing(env, known)


# --- the owner's verdict on a finished render: /reviews ---------------------------------------


def _review(env: ApiEnv, action: str, notes: str | None = None) -> tuple[uuid.UUID, Draft, Any]:
    seed_snapshot(env.factory, [("Phở bò", ["pho bo"])])
    draft = _draft(env)
    render_id = seed_render(env, draft.timeline_id)
    res = env.client.post(
        f"/api/reviews/{render_id}/{action}",
        headers=env.headers,
        json={"notes": notes} if notes is not None else {},
    )
    return render_id, draft, res


@pytest.mark.parametrize(
    ("action", "verdict", "notes"),
    [
        ("approve", "approve", None),
        ("approve", "approve", "Đẹp, đăng được"),
        ("revise", "revise", "Mở đầu chậm, cắt bớt cảnh đầu\nvà bỏ chữ thứ hai"),
        ("reject", "reject", "Sai món: đây không phải phở bò"),
    ],
)
def test_a_review_decision_is_one_render_review_with_the_words_kept_as_typed(
    env: ApiEnv, action: str, verdict: str, notes: str | None
) -> None:
    known = _known(env)
    render_id, draft, res = _review(env, action, notes)
    assert res.status_code == 200, res.text
    event = _one(
        env,
        known,
        source="review",
        kind="render_review",
        status="applied",
        timeline_id=draft.timeline_id,
        render_id=render_id,
        verdict=verdict,
        reason_text=notes,
        reason_codes=[],
    )
    assert event.concept_id is not None
    assert event.before == {"status": "awaiting_human_review"}
    assert event.after is not None and event.after["status"] == res.json()["status"]


def test_a_very_long_review_note_is_kept_whole(env: ApiEnv) -> None:
    long_note = "Không ổn. " * 150  # 1500 characters: more than a column of reason_text holds
    known = _known(env)
    _, _, res = _review(env, "reject", long_note)
    assert res.status_code == 200, res.text
    event = _one(env, known, kind="render_review", verdict="reject")
    assert event.after is not None and event.after["notes"] == long_note.strip()
    assert event.reason_text is not None and long_note.strip().startswith(event.reason_text)


def test_a_review_refused_leaves_no_event(env: ApiEnv) -> None:
    seed_snapshot(env.factory, [("Phở bò", ["pho bo"])])
    draft = _draft(env)
    known = _known(env)
    render_id = seed_render(env, draft.timeline_id)
    for action in ("reject", "revise"):  # a reason is needed
        res = env.client.post(f"/api/reviews/{render_id}/{action}", headers=env.headers, json={})
        assert res.status_code == 422
    busy = seed_render(env, draft.timeline_id, RenderStatus.RENDERING_REVIEW)
    res = env.client.post(f"/api/reviews/{busy}/approve", headers=env.headers, json={})
    assert res.status_code == 409  # not waiting for a decision
    _nothing(env, known)
    assert env.client.post(f"/api/reviews/{render_id}/approve", json={}).status_code == 403
    _nothing(env, known)
    assert (
        env.client.post(
            f"/api/reviews/{render_id}/approve", headers=env.headers, json={}
        ).status_code
        == 200
    )
    known = _known(env)
    again = env.client.post(
        f"/api/reviews/{render_id}/reject", headers=env.headers, json={"notes": "x"}
    )
    assert again.status_code == 409  # already decided
    _nothing(env, known)


# --- a claim of a script, edited or approved ---------------------------------------------------

DISH = "Cá kho tộ"


def _claims(library: Library) -> list[dict[str, Any]]:
    evidence = [{"kind": "scene_text", "ref": library.scene_ids[0]}]
    return [
        {
            "text": "Mở cửa từ 10 giờ sáng",
            "kind": "brand_fact",
            "dish_name": None,
            "evidence": evidence,
            "human_review": True,
        },
        {
            "text": DISH,
            "kind": "dish_name",
            "dish_name": DISH,
            "evidence": evidence,
            "human_review": True,
        },
    ]


def _flagged(env: ApiEnv) -> Draft:
    seed_snapshot(env.factory, [(DISH, []), ("Cá kho", [])])
    return seed_draft(
        env, status=TimelineValidationStatus.HUMAN_REVIEW, claims=_claims, hook="Mâm cơm đầy ắp"
    )


def _claim_edit(env: ApiEnv, draft: Draft, index: int, **body: Any) -> Any:
    return env.client.put(
        f"/api/timelines/{draft.timeline_id}/claims/{index}", headers=env.headers, json=body
    )


def test_editing_the_words_of_a_claim_is_one_claim_edit(env: ApiEnv) -> None:
    draft = _flagged(env)
    known = _known(env)
    assert _claim_edit(env, draft, 0, text="Mở cửa từ 9 giờ sáng").status_code == 200
    event = _one(
        env,
        known,
        source="review",
        kind="claim_edit",
        status="applied",
        timeline_id=draft.timeline_id,
        target_ref="claim:0",
        verdict=None,
        reason_codes=[],
        before={"text": "Mở cửa từ 10 giờ sáng"},
        after={"text": "Mở cửa từ 9 giờ sáng"},
    )
    assert event.concept_id is not None


def test_editing_only_the_dish_name_of_a_claim_says_so_in_its_reason_codes(env: ApiEnv) -> None:
    draft = _flagged(env)
    known = _known(env)
    assert _claim_edit(env, draft, 1, text=DISH, dish_name="Cá kho").status_code == 200
    _one(
        env,
        known,
        kind="claim_edit",
        target_ref="claim:1",
        reason_codes=["dish_name"],  # phase C keeps these apart: the dish-name rule must not learn
        before={"dish_name": DISH},
        after={"dish_name": "Cá kho"},
    )
    known = _known(env)  # words and name together are not a name-only edit
    assert _claim_edit(env, draft, 1, text="Cá kho nóng", dish_name=DISH).status_code == 200
    _one(
        env,
        known,
        kind="claim_edit",
        reason_codes=[],
        before={"text": DISH, "dish_name": "Cá kho"},
        after={"text": "Cá kho nóng", "dish_name": DISH},
    )


def test_approving_a_claim_is_one_claim_edit_with_the_verdict_approve(env: ApiEnv) -> None:
    draft = _flagged(env)
    known = _known(env)
    url = f"/api/timelines/{draft.timeline_id}/claims/0/approve"
    assert (
        env.client.post(url, headers=env.headers, json={"note": "Đã hỏi chủ quán"}).status_code
        == 200
    )
    event = _one(
        env,
        known,
        source="review",
        kind="claim_edit",
        status="applied",
        timeline_id=draft.timeline_id,
        target_ref="claim:0",
        verdict="approve",
        reason_text="Đã hỏi chủ quán",
        before=None,
        after={"text": "Mở cửa từ 10 giờ sáng", "kind": "brand_fact"},
    )
    assert event.concept_id is not None
    known = _known(env)
    assert env.client.post(url, headers=env.headers, json={}).status_code == 200  # idempotent
    _nothing(env, known)
    approve_dish = env.client.post(
        f"/api/timelines/{draft.timeline_id}/claims/1/approve", headers=env.headers, json={}
    )
    assert approve_dish.status_code == 200
    _one(
        env,
        known,
        kind="claim_edit",
        verdict="approve",
        reason_codes=["dish_name"],
        after={"text": DISH, "kind": "dish_name", "dish_name": DISH},
    )


def test_a_claim_change_refused_or_empty_leaves_no_event(env: ApiEnv) -> None:
    draft = _flagged(env)
    known = _known(env)
    assert _claim_edit(env, draft, 0, text="  ").status_code == 422
    assert _claim_edit(env, draft, 0, text="ok", dish_name="Cá kho").status_code == 422
    assert _claim_edit(env, draft, 9, text="ok").status_code == 404
    assert _claim_edit(env, draft, 0, text="Mở cửa từ 10 giờ sáng").status_code == 200  # same words
    base = f"/api/timelines/{draft.timeline_id}/claims"
    assert env.client.post(f"{base}/9/approve", headers=env.headers, json={}).status_code == 404
    assert env.client.post(f"{base}/0/approve", json={}).status_code == 403  # no CSRF token
    _nothing(env, known)


def test_accepting_and_rejecting_a_3d_suggestion_of_a_script_each_leave_one_event(
    build_env: ApiEnvBuilder,
) -> None:
    env = build_env(render_threejs=True)
    env.login()
    draft = asked_video(env, CURL, LOGO)  # an approved script the AI was asked about
    for index, (decision, verdict, clip_index) in enumerate(
        (("accept", "hop", 3), ("reject", "bo", 2))
    ):
        known = _known(env)
        res = env.client.post(
            f"/api/timelines/{draft.timeline_id}/ai-suggestions/{index}/{decision}",
            headers=env.headers,
        )
        assert res.status_code == 200, res.text
        _one(
            env,
            known,
            source="editor",
            kind="ai_suggestion",
            verdict=verdict,
            status="applied",
            timeline_id=draft.timeline_id,
            clip_index=clip_index,
            scene_ref=draft.library.scene_ids[clip_index],
            target_ref=f"suggestion3d:{index}",
        )
    known = _known(env)  # a decision that is refused leaves nothing
    for decision in ("accept", "reject"):
        url = f"/api/timelines/{draft.timeline_id}/ai-suggestions/9/{decision}"
        assert env.client.post(url, headers=env.headers).status_code == 404
    _nothing(env, known)


def test_approving_the_script_is_one_ai_suggestion_approve_and_only_once(env: ApiEnv) -> None:
    draft = _draft(env)
    known = _known(env)
    url = f"/api/timelines/{draft.timeline_id}/script-approved"
    assert env.client.post(url, headers=env.headers).status_code == 200
    _one(
        env,
        known,
        source="editor",
        kind="ai_suggestion",
        verdict="approve",
        status="applied",
        timeline_id=draft.timeline_id,
        target_ref="script_approved",
        before={"script_approved": False},
        after={"script_approved": True},
    )
    known = _known(env)
    assert env.client.post(url, headers=env.headers).status_code == 200  # again: nothing more
    assert env.client.post(url).status_code == 403  # no CSRF token
    assert (
        env.client.post(
            f"/api/timelines/{uuid.uuid4()}/script-approved", headers=env.headers
        ).status_code
        == 404
    )
    _nothing(env, known)


# --- no route that changes data is left out ----------------------------------------------------

# --- animated scenes: "Bỏ cảnh này" ------------------------------------------------------------


def test_animated_taking_a_scene_out_and_back_is_one_scene_exclude_each(env: ApiEnv) -> None:
    from tests.helpers.scenes import add_scene, add_source

    scene = add_scene(
        env.settings, env.factory, add_source(env.settings, env.factory), start_ms=0, end_ms=2000
    )
    url = "/api/animated/templates/dish_carousel/exclusions"
    known = _known(env)
    res = env.client.post(url, headers=env.headers, json={"scene_id": str(scene)})
    assert res.status_code == 200 and res.json()["changed"] is True, res.text
    _one(
        env,
        known,
        source="create",
        kind="scene_exclude",
        status="applied",
        scene_ref=str(scene),
        target_ref="animated:dish_carousel",
        verdict="bo",
        reason_codes=["animated", "dish_carousel"],
        before={"excluded": False},
        after={"excluded": True},
    )
    known = _known(env)
    again = env.client.post(url, headers=env.headers, json={"scene_id": str(scene)})
    assert again.status_code == 200 and again.json()["changed"] is False
    _nothing(env, known)  # already out: nothing is written
    back = env.client.delete(f"{url}/{scene}", headers=env.headers)
    assert back.status_code == 200 and back.json()["excluded"] is False, back.text
    _one(
        env,
        known,
        kind="scene_exclude",
        verdict="hop",
        reason_codes=["animated", "dish_carousel", "restored"],
        before={"excluded": True},
        after={"excluded": False},
    )


def test_animated_a_refused_exclusion_leaves_no_event(env: ApiEnv) -> None:
    from tests.helpers.scenes import add_scene, add_source

    scene = add_scene(
        env.settings, env.factory, add_source(env.settings, env.factory), start_ms=0, end_ms=2000
    )
    known = _known(env)
    for template, scene_id, status in (
        ("logo3d", scene, 409),  # a template that shows no library scene
        ("spin_the_dish", scene, 404),
        ("dish_carousel", uuid.uuid4(), 404),  # a scene that is not there
    ):
        res = env.client.post(
            f"/api/animated/templates/{template}/exclusions",
            headers=env.headers,
            json={"scene_id": str(scene_id)},
        )
        assert res.status_code == status, (template, res.text)
    gone = env.client.delete(
        f"/api/animated/templates/dish_carousel/exclusions/{uuid.uuid4()}", headers=env.headers
    )
    assert gone.status_code == 404
    restore = env.client.delete(
        f"/api/animated/templates/dish_carousel/exclusions/{scene}", headers=env.headers
    )
    assert restore.status_code == 200 and restore.json()["changed"] is False
    _nothing(env, known)


# --- the library and the settings: dish labels, the idea check, deleting a video, lessons -----

LIB = "library"
KHO = "Cá kho tộ"
PHO = "Phở bò"
LABELS = "/api/dish-labels"


def _label_clip(env: ApiEnv, scenes: int = 2) -> tuple[uuid.UUID, list[uuid.UUID]]:
    from tests.helpers.scenes import add_scene, add_source

    seed_snapshot(env.factory, [(KHO, ["cá kho làng Vũ Đại"]), (PHO, [])])
    source = add_source(env.settings, env.factory)
    return source, [
        add_scene(env.settings, env.factory, source, start_ms=index * 2000, keyframes=1)
        for index in range(scenes)
    ]


def test_dish_label_confirming_a_clip_is_one_dish_label(env: ApiEnv) -> None:
    source, _ = _label_clip(env)
    known = _known(env)
    res = env.client.put(f"{LABELS}/clips/{source}", headers=env.headers, json={"dishes": [KHO]})
    assert res.status_code == 200, res.text
    _one(
        env,
        known,
        source=LIB,
        kind="dish_label",
        status="applied",
        target_ref=f"clip:{source}",
        scene_ref=None,
        verdict=None,
        before=None,
        after={"level": "clip", "dishes": [KHO], "no_dish": False},
        batch_id=None,
    )
    known = _known(env)  # a second decision on the same clip: the first one is the "before"
    res = env.client.put(f"{LABELS}/clips/{source}", headers=env.headers, json={"no_dish": True})
    assert res.status_code == 200, res.text
    _one(
        env,
        known,
        kind="dish_label",
        target_ref=f"clip:{source}",
        before={"dishes": [KHO], "no_dish": False},
        after={"level": "clip", "dishes": [], "no_dish": True},
    )


def test_dish_label_clearing_a_clip_is_one_dish_label_and_nothing_to_clear_is_none(
    env: ApiEnv,
) -> None:
    source, _ = _label_clip(env)
    url = f"{LABELS}/clips/{source}"
    known = _known(env)
    assert env.client.delete(url, headers=env.headers).status_code == 200  # nothing to clear
    _nothing(env, known)
    assert env.client.put(url, headers=env.headers, json={"dishes": [PHO]}).status_code == 200
    known = _known(env)
    assert env.client.delete(url, headers=env.headers).status_code == 200
    _one(
        env,
        known,
        source=LIB,
        kind="dish_label",
        status="applied",
        target_ref=f"clip:{source}",
        before={"dishes": [PHO], "no_dish": False},
        after=None,
    )


def test_dish_label_one_scene_is_one_dish_label_set_and_one_cleared(env: ApiEnv) -> None:
    source, scenes = _label_clip(env)
    url = f"{LABELS}/scenes/{scenes[0]}"
    known = _known(env)
    res = env.client.put(url, headers=env.headers, json={"dishes": [KHO, PHO]})
    assert res.status_code == 200, res.text
    _one(
        env,
        known,
        source=LIB,
        kind="dish_label",
        status="applied",
        scene_ref=str(scenes[0]),
        target_ref=f"scene:{scenes[0]}",
        before=None,
        after={
            "level": "scene",
            "source_id": str(source),
            "dishes": [KHO, PHO],
            "no_dish": False,
        },
    )
    known = _known(env)
    assert env.client.delete(url, headers=env.headers).status_code == 200
    _one(
        env,
        known,
        kind="dish_label",
        scene_ref=str(scenes[0]),
        target_ref=f"scene:{scenes[0]}",
        before={"dishes": [KHO, PHO], "no_dish": False},
        after=None,
    )
    known = _known(env)
    assert env.client.delete(url, headers=env.headers).status_code == 200  # already gone
    _nothing(env, known)


def test_dish_label_a_batch_is_one_dish_label_per_scene_under_one_batch_id(env: ApiEnv) -> None:
    source, scenes = _label_clip(env)
    assert (
        env.client.put(
            f"{LABELS}/scenes/{scenes[1]}", headers=env.headers, json={"dishes": [PHO]}
        ).status_code
        == 200
    )
    known = _known(env)
    res = env.client.put(
        f"{LABELS}/clips/{source}/scenes",
        headers=env.headers,
        json={
            "items": [
                {"scene_id": str(scenes[0]), "dishes": [KHO]},
                {"scene_id": str(scenes[1]), "no_dish": True},
            ]
        },
    )
    assert res.status_code == 200, res.text
    first, second = _fresh(env, known)  # in the order the owner sent them
    _who_and_where([first, second])
    assert (first.source, first.kind, first.status) == (LIB, "dish_label", "applied")
    assert (first.scene_ref, first.target_ref) == (str(scenes[0]), f"scene:{scenes[0]}")
    assert first.before is None
    assert first.after == {
        "level": "scene",
        "source_id": str(source),
        "dishes": [KHO],
        "no_dish": False,
    }
    assert (second.scene_ref, second.target_ref) == (str(scenes[1]), f"scene:{scenes[1]}")
    assert second.before == {"dishes": [PHO], "no_dish": False}
    assert second.after == {
        "level": "scene",
        "source_id": str(source),
        "dishes": [],
        "no_dish": True,
    }
    assert first.batch_id is not None and first.batch_id == second.batch_id


def test_dish_label_a_refused_call_leaves_no_event(env: ApiEnv) -> None:
    source, scenes = _label_clip(env)
    known = _known(env)
    clip, scene = f"{LABELS}/clips/{source}", f"{LABELS}/scenes/{scenes[0]}"
    both = {"dishes": [KHO], "no_dish": True}
    assert env.client.put(clip, headers=env.headers, json=both).status_code == 422
    assert env.client.put(clip, headers=env.headers, json={}).status_code == 422
    assert env.client.put(clip, headers=env.headers, json={"dishes": ["Món lạ"]}).status_code == 422
    assert (
        env.client.put(scene, headers=env.headers, json={"dishes": ["Món lạ"]}).status_code == 422
    )
    gone = f"{LABELS}/clips/{uuid.uuid4()}"
    assert env.client.put(gone, headers=env.headers, json={"dishes": [KHO]}).status_code == 404
    # One bad scene sinks the whole batch, and its good scene gets no event either.
    batch = {
        "items": [{"scene_id": str(scenes[0]), "dishes": [KHO]}, {"scene_id": str(uuid.uuid4())}]
    }
    assert env.client.put(f"{clip}/scenes", headers=env.headers, json=batch).status_code == 404
    assert env.client.put(clip, json={"dishes": [KHO]}).status_code == 403  # no CSRF token
    _nothing(env, known)


def _flagged_idea(env: ApiEnv) -> Draft:
    return seed_draft(env, report={"concept_human_review": True})


def test_idea_check_approving_is_one_concept_review_and_only_once(env: ApiEnv) -> None:
    draft = _flagged_idea(env)
    url = f"/api/timelines/{draft.timeline_id}/concept-review/approve"
    known = _known(env)
    res = env.client.post(url, headers=env.headers, json={"note": "Ý này ổn, quay thật"})
    assert res.status_code == 200, res.text
    event = _one(
        env,
        known,
        source="review",
        kind="concept_review",
        status="applied",
        timeline_id=draft.timeline_id,
        verdict="approve",
        reason_text="Ý này ổn, quay thật",
        before={"concept_review": "needed"},
        after={"concept_review": "approved"},
    )
    assert event.concept_id is not None
    known = _known(env)
    assert env.client.post(url, headers=env.headers, json={}).status_code == 200  # already cleared
    _nothing(env, known)


def test_idea_check_refused_leaves_no_event(env: ApiEnv) -> None:
    plain = seed_draft(env)  # the planner did not flag its idea
    known = _known(env)
    url = f"/api/timelines/{plain.timeline_id}/concept-review/approve"
    assert env.client.post(url, headers=env.headers, json={}).status_code == 409
    flagged = _flagged_idea(env)
    url = f"/api/timelines/{flagged.timeline_id}/concept-review/approve"
    assert env.client.post(url, json={}).status_code == 403  # no CSRF token
    assert (
        env.client.post(
            f"/api/timelines/{uuid.uuid4()}/concept-review/approve", headers=env.headers, json={}
        ).status_code
        == 404
    )
    _nothing(env, known)


def test_deleting_a_video_in_the_library_is_one_timeline_delete_written_before_it_goes(
    env: ApiEnv,
) -> None:
    draft = _draft(env)
    render = seed_render(env, draft.timeline_id, RenderStatus.AWAITING_HUMAN_REVIEW)
    known = _known(env)
    res = env.client.post(f"/api/timelines/{draft.timeline_id}/delete", headers=env.headers)
    assert res.status_code == 200, res.text
    event = _one(
        env,
        known,
        source=LIB,
        kind="timeline_delete",
        status="applied",
        timeline_id=draft.timeline_id,
        before={"validation_status": "valid", "renders": 1},
        after={"deleted": True, "via": "library"},
    )
    assert event.concept_id is not None
    with env.factory() as session:  # the video is gone, what the owner decided about it is not
        assert session.get(Timeline, draft.timeline_id) is None
        assert session.get(FeedbackEvent, event.id) is not None
    assert render


def test_deleting_a_video_refused_leaves_no_event(env: ApiEnv) -> None:
    approved = _draft(env)
    seed_render(env, approved.timeline_id, RenderStatus.APPROVED)
    known = _known(env)
    url = f"/api/timelines/{approved.timeline_id}/delete"
    assert env.client.post(url, headers=env.headers).status_code == 409
    assert (
        env.client.post(f"/api/timelines/{uuid.uuid4()}/delete", headers=env.headers).status_code
        == 404
    )
    assert env.client.post(url).status_code == 403  # no CSRF token
    _nothing(env, known)


def test_animated_making_a_scene_is_one_animated_scene_and_the_same_request_is_not_another(
    build_env: ApiEnvBuilder,
) -> None:
    from tests.integration.api.test_animated_scenes import save_info, stock_menu

    env = build_env(render_threejs=True)
    env.login()
    stock_menu(env)
    save_info(env)
    known = _known(env)
    body = {"template": "price_card", "seconds": 5, "dish": "gỏi cuốn tôm thịt"}
    res = env.client.post("/api/animated/scenes", headers=env.headers, json=body)
    assert res.status_code == 202, res.text
    event = _one(
        env,
        known,
        source="create",
        kind="animated_scene",
        status="applied",
        verdict="hop",
        concept_id=None,
        target_ref="animated:price_card",
        reason_codes=["animated", "price_card"],
        before=None,
        after={
            "job_id": res.json()["id"],
            "template": "price_card",
            "seconds": 5,
            "dish": "Gỏi cuốn tôm thịt",
        },
    )
    again = env.client.post("/api/animated/scenes", headers=env.headers, json=body)
    assert again.json()["id"] == res.json()["id"]  # the same job: the same decision
    assert [e.id for e in _fresh(env, known)] == [event.id]


def test_animated_making_a_scene_for_an_idea_names_the_idea(build_env: ApiEnvBuilder) -> None:
    from tests.integration.api.test_animated_scenes import save_info, stock_menu

    env = build_env(render_threejs=True)
    env.login()
    stock_menu(env)
    save_info(env)
    concept_id = seed(env, coverage=stored_coverage())
    known = _known(env)
    res = env.client.post(
        "/api/animated/scenes",
        headers=env.headers,
        json={"template": "logo3d", "concept_id": str(concept_id)},
    )
    assert res.status_code == 202, res.text
    _one(env, known, kind="animated_scene", concept_id=concept_id, target_ref="animated:logo3d")


def test_animated_a_refused_scene_leaves_no_event(build_env: ApiEnvBuilder) -> None:
    env = build_env(render_threejs=True)
    env.login()
    known = _known(env)
    post = env.client.post
    assert (
        post("/api/animated/scenes", headers=env.headers, json={"template": "x"}).status_code == 422
    )
    assert (
        post(
            "/api/animated/scenes",
            headers=env.headers,
            json={"template": "logo3d", "concept_id": str(uuid.uuid4())},
        ).status_code
        == 404
    )
    assert post("/api/animated/scenes", json={"template": "logo3d"}).status_code == 403
    off = build_env()
    off.login()
    refused = off.client.post(
        "/api/animated/scenes", headers=off.headers, json={"template": "logo3d"}
    )
    assert refused.status_code == 409  # the 3D drawing is switched off
    _nothing(env, known)
    _nothing(off, set())


def test_lesson_switching_one_off_is_one_lesson_retire_and_only_once(env: ApiEnv) -> None:
    from tests.helpers.feedback import add_feedback

    from vian_studio.domain.enums import FeedbackKind

    draft = _draft(env)
    lesson = add_feedback(env.factory, [], kind=FeedbackKind.OTHER, timeline_id=draft.timeline_id)
    url = f"/api/feedback/{lesson}/retire"
    known = _known(env)
    res = env.client.post(url, headers=env.headers)
    assert res.status_code == 200 and res.json()["active"] is False, res.text
    _one(
        env,
        known,
        source="bao_sai",
        kind="lesson_retire",
        status="applied",
        timeline_id=draft.timeline_id,
        target_ref=f"lesson:{lesson}",
        before={"active": True},
        after={"active": False},
        lesson_id=None,  # this event is not taken by a lesson: it is about one
    )
    known = _known(env)
    assert env.client.post(url, headers=env.headers).status_code == 200  # already off
    _nothing(env, known)


def test_lesson_switching_off_refused_leaves_no_event(env: ApiEnv) -> None:
    known = _known(env)
    assert (
        env.client.post(f"/api/feedback/{uuid.uuid4()}/retire", headers=env.headers).status_code
        == 404
    )
    assert env.client.post(f"/api/feedback/{uuid.uuid4()}/retire").status_code == 403
    _nothing(env, known)


# Route -> the tests above that cover its events.
RECORDS: dict[str, tuple[str, ...]] = {
    "POST /api/animated/templates/{template}/exclusions": (
        "test_animated_taking_a_scene_out_and_back_is_one_scene_exclude_each",
        "test_animated_a_refused_exclusion_leaves_no_event",
    ),
    "DELETE /api/animated/templates/{template}/exclusions/{scene_id}": (
        "test_animated_taking_a_scene_out_and_back_is_one_scene_exclude_each",
        "test_animated_a_refused_exclusion_leaves_no_event",
    ),
    "PATCH /api/timelines/{timeline_id}/edit": (
        "test_edit_a_transition_is_one_transition_change",
        "test_edit_the_effects_of_a_clip_is_one_effect_change",
        "test_edit_inserting_a_scene_is_one_scene_insert",
        "test_edit_removing_a_scene_is_one_scene_remove",
        "test_edit_moving_a_scene_is_one_scene_reorder",
        "test_edit_adding_and_removing_a_text_are_one_text_edit_each",
        "test_edit_taking_a_change_back_is_one_undo_and_closes_the_first_event",
        "test_edit_the_end_card_is_one_effect_change_on_the_whole_video",
        "test_edit_the_end_card_refused_leaves_no_event",
    ),
    "PATCH /api/timelines/{timeline_id}/overlays": (
        "test_overlays_moving_a_text_is_one_overlay_move",
        "test_overlays_restyling_a_text_is_one_overlay_style",
        "test_overlays_rewording_a_text_is_one_text_edit",
        "test_overlays_moving_the_effect_of_a_clip_names_the_clip_and_its_scene",
        "test_overlays_font_pack_is_one_overlay_style",
    ),
    "POST /api/timelines/{timeline_id}/revise-batch": (
        "test_revise_batch_leaves_one_event_per_item_sent",
    ),
    "POST /api/timelines/{timeline_id}/feedback": (
        "test_bao_sai_is_one_report_wrong_beside_its_lesson",
    ),
    "PUT /api/concepts/{concept_id}/storyboard-review": (
        "test_storyboard_review_leaves_one_event_per_verdict_and_one_for_the_note",
    ),
    "PUT /api/concepts/{concept_id}/storyboard/suggestions/{shot_index}/{suggestion_index}": (
        "test_storyboard_using_and_skipping_a_suggestion_is_one_ai_suggestion_each",
    ),
    "POST /api/concepts/{concept_id}/storyboard/revise": (
        "test_storyboard_sending_the_review_back_changes_the_old_events_and_adds_none",
    ),
    "POST /api/concepts/{concept_id}/approve": (
        "test_storyboard_approving_is_one_storyboard_review",
    ),
    "POST /api/concepts/{concept_id}/revise-idea": (
        "test_storyboard_a_note_on_an_idea_without_a_board_is_one_storyboard_note",
    ),
    "POST /api/concepts/{concept_id}/coverage-resolution": (
        "test_coverage_choice_is_one_coverage_choice",
    ),
    "POST /api/concepts/{concept_id}/flow-jobs": (
        "test_flow_making_a_package_is_one_ai_suggestion_and_setting_it_aside_another",
    ),
    "POST /api/timelines/{timeline_id}/flow-jobs": (
        "test_flow_a_package_for_a_place_in_a_video_points_at_its_video_and_clip",
        "test_flow_the_clip_put_in_the_video_is_one_scene_insert_and_one_ai_suggestion",
    ),
    "POST /api/concepts/{concept_id}/flow-jobs/{job_id}/cancel": (
        "test_flow_making_a_package_is_one_ai_suggestion_and_setting_it_aside_another",
    ),
    "POST /api/timelines/{timeline_id}/ai-suggestions/{index}/accept": (
        "test_accepting_and_rejecting_a_3d_suggestion_of_a_script_each_leave_one_event",
    ),
    "POST /api/timelines/{timeline_id}/ai-suggestions/{index}/reject": (
        "test_accepting_and_rejecting_a_3d_suggestion_of_a_script_each_leave_one_event",
    ),
    "POST /api/timelines/{timeline_id}/script-approved": (
        "test_approving_the_script_is_one_ai_suggestion_approve_and_only_once",
    ),
    "PATCH /api/timelines/{timeline_id}/text": (
        "test_the_old_text_route_leaves_one_text_edit_per_changed_field",
        "test_the_old_text_route_leaves_nothing_when_refused_or_unchanged",
    ),
    "POST /api/reviews/{render_id}/approve": (
        "test_a_review_decision_is_one_render_review_with_the_words_kept_as_typed",
        "test_a_review_refused_leaves_no_event",
    ),
    "POST /api/reviews/{render_id}/reject": (
        "test_a_review_decision_is_one_render_review_with_the_words_kept_as_typed",
        "test_a_very_long_review_note_is_kept_whole",
    ),
    "POST /api/reviews/{render_id}/revise": (
        "test_a_review_decision_is_one_render_review_with_the_words_kept_as_typed",
    ),
    "PUT /api/timelines/{timeline_id}/claims/{index}": (
        "test_editing_the_words_of_a_claim_is_one_claim_edit",
        "test_editing_only_the_dish_name_of_a_claim_says_so_in_its_reason_codes",
        "test_a_claim_change_refused_or_empty_leaves_no_event",
    ),
    "POST /api/timelines/{timeline_id}/claims/{index}/approve": (
        "test_approving_a_claim_is_one_claim_edit_with_the_verdict_approve",
        "test_a_claim_change_refused_or_empty_leaves_no_event",
    ),
    "PUT /api/dish-labels/clips/{source_id}": (
        "test_dish_label_confirming_a_clip_is_one_dish_label",
        "test_dish_label_a_refused_call_leaves_no_event",
    ),
    "DELETE /api/dish-labels/clips/{source_id}": (
        "test_dish_label_clearing_a_clip_is_one_dish_label_and_nothing_to_clear_is_none",
    ),
    "PUT /api/dish-labels/clips/{source_id}/scenes": (
        "test_dish_label_a_batch_is_one_dish_label_per_scene_under_one_batch_id",
        "test_dish_label_a_refused_call_leaves_no_event",
    ),
    "PUT /api/dish-labels/scenes/{scene_id}": (
        "test_dish_label_one_scene_is_one_dish_label_set_and_one_cleared",
        "test_dish_label_a_refused_call_leaves_no_event",
    ),
    "DELETE /api/dish-labels/scenes/{scene_id}": (
        "test_dish_label_one_scene_is_one_dish_label_set_and_one_cleared",
    ),
    "POST /api/timelines/{timeline_id}/concept-review/approve": (
        "test_idea_check_approving_is_one_concept_review_and_only_once",
        "test_idea_check_refused_leaves_no_event",
    ),
    "POST /api/animated/scenes": (
        "test_animated_making_a_scene_is_one_animated_scene_and_the_same_request_is_not_another",
        "test_animated_making_a_scene_for_an_idea_names_the_idea",
        "test_animated_a_refused_scene_leaves_no_event",
    ),
    "POST /api/timelines/{timeline_id}/delete": (
        "test_deleting_a_video_in_the_library_is_one_timeline_delete_written_before_it_goes",
        "test_deleting_a_video_refused_leaves_no_event",
    ),
    "POST /api/feedback/{feedback_id}/retire": (
        "test_lesson_switching_one_off_is_one_lesson_retire_and_only_once",
        "test_lesson_switching_off_refused_leaves_no_event",
    ),
}

# Routes that change data and need no feedback event, and why.
NO_EVENT: dict[str, str] = {
    "POST /api/auth/login": "session",
    "POST /api/auth/logout": "session",
    "PUT /api/settings": "settings",
    "POST /api/settings/validate": "checks settings, saves nothing",
    "PUT /api/restaurant-info": "restaurant details, not a video",
    "POST /api/restaurant-info/map": "restaurant details, not a video",
    "POST /api/brand/menu": "the menu, not a video",
    "POST /api/sources/import": "library: clips",
    "POST /api/sources/sync": "library: clips",
    "POST /api/sources/{source_id}/analyze": "library: clips",
    "POST /api/music": "library: music",
    "POST /api/music/uploads": "library: music",
    "POST /api/music/{music_id}/approve": "library: music",
    "POST /api/music/{music_id}/retire": "library: music",
    "POST /api/voices": "settings: voices",
    "POST /api/voices/{profile_id}/activate": "settings: voices",
    "POST /api/voices/{profile_id}/deactivate": "settings: voices",
    "POST /api/voices/{profile_id}/sample": "settings: voices",
    "POST /api/jobs/{job_id}/retry": "runs the same work again, nothing decided",
    "POST /api/concepts/generate": "queues the AI, nothing changed yet",
    "POST /api/concepts/{concept_id}/script": "queues the AI, nothing changed yet",
    "POST /api/concepts/{concept_id}/storyboard": "queues the AI (the late-board test above)",
    "POST /api/concepts/{concept_id}/recheck": "recomputes the coverage, nobody chose",
    "POST /api/concepts/{concept_id}/flow-jobs/{job_id}/import": "loads the clip the owner made",
    "POST /api/scripts/{script_id}/render": "queues a render",
    "POST /api/timelines/{timeline_id}/voiceover": "queues a voice-over render",
    "POST /api/timelines/{timeline_id}/overlay-layout": "only measures (test_overlay_layout)",
    "POST /api/timelines/{timeline_id}/ai-suggestions": "asks the AI, nothing decided yet (J3)",
    "POST /api/timelines/{timeline_id}/archive": "housekeeping of the list",
    "POST /api/timelines/{timeline_id}/unarchive": "housekeeping of the list",
    "PUT /api/timelines/{timeline_id}/featured": "housekeeping of the list",
}

# Routes whose decisions could teach the lessons but the plan (2.5) does not list: decide with C.
NOT_IN_PLAN: dict[str, str] = {}

# Known gaps: routes that exist but write nothing, each with its xfail test (none now).
GAPS: dict[str, str] = {}


def _changing_routes() -> set[str]:
    found = set()
    for path, operations in build_openapi()["paths"].items():
        for method in operations:
            if method in ("post", "put", "patch", "delete"):
                found.add(f"{method.upper()} {path}")
    return found


def test_every_changing_route_is_accounted_for() -> None:
    sorted_groups = [set(RECORDS), set(NO_EVENT), set(NOT_IN_PLAN), set(GAPS)]
    for index, group in enumerate(sorted_groups):  # a route is in one list only
        for other in sorted_groups[index + 1 :]:
            assert not group & other, group & other
    known = set().union(*sorted_groups)
    routes = _changing_routes()
    assert sorted(routes - known) == [], (
        "a route that changes data has no feedback event test: write its event and a test in this "
        "file, or add it to NO_EVENT with the reason"
    )
    assert sorted(known - routes) == [], "listed here but not a route any more"


def test_the_listed_tests_exist() -> None:
    here = globals()
    names = {name for tests in RECORDS.values() for name in tests} | set(GAPS.values())
    missing = sorted(name for name in names if not callable(here.get(name)))
    assert missing == [], missing
    for tests in RECORDS.values():
        assert tests, "a recording route needs at least one test"


def test_the_events_this_file_reads_are_the_ones_in_the_table(env: ApiEnv) -> None:
    """The reader used here is `list_feedback_events`: it sees what a raw query does."""
    draft = _draft(env)
    assert (
        _edit(
            env, draft, {"op": "set_transition", "clip_index": 1, "transition": "dissolve"}
        ).status_code
        == 200
    )
    with env.factory() as session:
        raw = list(session.scalars(select(FeedbackEvent)))
    assert [e.id for e in _all(env)] == [r.id for r in raw]
