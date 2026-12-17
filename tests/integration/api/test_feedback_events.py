"""Feedback events: written in the caller's transaction, read back with filters, and a Báo sai
leaves its lesson as before plus one `report_wrong` row."""

import uuid
from datetime import UTC, datetime
from typing import Any

import pytest
from pydantic import ValidationError
from sqlalchemy import func, select
from tests.helpers.brand import seed_snapshot
from tests.helpers.planning import concept as concept_payload
from tests.integration.api.conftest import ApiEnv
from tests.integration.api.seeds import Draft, seed_draft

from vian_studio.api.auth import Principal, user_id_for
from vian_studio.config import DEFAULT_PROJECT_ID
from vian_studio.domain.enums import JobKind
from vian_studio.feedback_events.schemas import FeedbackEventIn, FeedbackEventOut
from vian_studio.feedback_events.service import list_feedback_events, record_feedback_event
from vian_studio.models import Concept, FeedbackEvent, FeedbackItem, Job, Script, Timeline
from vian_studio.repositories import FeedbackEventRepository

MENU: list[tuple[str, list[str]]] = [("Canh chua cá lóc", []), ("Cá kho tộ", [])]


def _who(env: ApiEnv) -> Principal:
    """The person the app signed in as 'Nguoi dung A', as the route sees them."""
    return Principal(
        session_id=uuid.uuid4(),
        user_id=user_id_for("Nguoi dung A"),
        display_name="Nguoi dung A",
        expires_at=0,
    )


def _draft(env: ApiEnv) -> Draft:
    seed_snapshot(env.factory, MENU)
    return seed_draft(env)


def _report(env: ApiEnv, draft: Draft, **body: Any) -> Any:
    return env.client.post(
        f"/api/timelines/{draft.timeline_id}/feedback", headers=env.headers, json=body
    )


def _events(env: ApiEnv) -> list[FeedbackEvent]:
    with env.factory() as session:
        return list(session.scalars(select(FeedbackEvent).order_by(FeedbackEvent.created_at)))


def _count(env: ApiEnv, model: Any) -> int:
    with env.factory() as session:
        return int(session.scalar(select(func.count()).select_from(model)) or 0)


def _event(**fields: Any) -> FeedbackEventIn:
    base: dict[str, Any] = {"source": "editor", "kind": "text_edit"}
    return FeedbackEventIn(**(base | fields))


# --- record_feedback_event -------------------------------------------------------------------


def test_record_adds_the_row_with_the_actor_and_defaults(env: ApiEnv) -> None:
    timeline_id = uuid.uuid4()
    with env.factory() as session:
        row = record_feedback_event(
            session,
            _event(
                timeline_id=timeline_id,
                clip_index=2,
                target_ref="hook",
                before={"text": "Cũ"},
                after={"text": "Mới"},
            ),
            _who(env),
        )
        assert row.id is not None  # flushed
        session.commit()
    [saved] = _events(env)
    assert saved.actor_name == "Nguoi dung A" and saved.actor_id == str(_who(env).user_id)
    assert (saved.source, saved.kind, saved.status) == ("editor", "text_edit", "applied")
    assert saved.project_id == DEFAULT_PROJECT_ID and saved.reason_codes == []
    assert saved.timeline_id == timeline_id and saved.clip_index == 2
    assert saved.before == {"text": "Cũ"} and saved.after == {"text": "Mới"}
    assert saved.batch_id is None and saved.lesson_id is None


def test_a_rolled_back_change_leaves_no_event(env: ApiEnv) -> None:
    with env.factory() as session:
        record_feedback_event(session, _event(), _who(env))
        assert session.scalar(select(func.count()).select_from(FeedbackEvent)) == 1
        session.rollback()
    assert _count(env, FeedbackEvent) == 0


def test_the_event_commits_with_the_change_it_describes(env: ApiEnv) -> None:
    _draft(env)
    with env.factory() as session:
        concept = session.scalars(select(Concept)).one()
        concept.data = {"đã": "sửa"}
        record_feedback_event(session, _event(concept_id=concept.id), _who(env))
        session.commit()
    with env.factory() as session:
        assert session.scalars(select(Concept)).one().data == {"đã": "sửa"}
    assert _count(env, FeedbackEvent) == 1


@pytest.mark.parametrize(
    "bad",
    [
        {"kind": "khong_co"},
        {"source": "khong_co"},
        {"status": "khong_co"},
        {"verdict": "khong_co"},
        {"reason_text": "x" * 1001},
        {"clip_index": -1},
        {"reason_codes": [""]},
        {"actor_name": "Người khác"},  # the actor is never taken from the body
    ],
)
def test_an_unknown_value_is_refused_before_anything_is_written(bad: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        _event(**bad)


def test_reason_text_is_trimmed_and_blank_means_none() -> None:
    assert _event(reason_text="  Cắt vụng  ").reason_text == "Cắt vụng"
    assert _event(reason_text="   ").reason_text is None
    assert _event(reason_text="x" * 1000).reason_text == "x" * 1000


# --- list / GET -------------------------------------------------------------------------------


def _seed_three(env: ApiEnv) -> tuple[uuid.UUID, uuid.UUID]:
    first, second = uuid.uuid4(), uuid.uuid4()
    with env.factory() as session:
        for index, (timeline_id, kind) in enumerate(
            [(first, "text_edit"), (first, "overlay_move"), (second, "text_edit")]
        ):
            row = record_feedback_event(
                session, _event(timeline_id=timeline_id, kind=kind, clip_index=index), _who(env)
            )
            row.created_at = datetime(2026, 12, 1, 8, index, tzinfo=UTC)
        session.commit()
    return first, second


def test_list_filters_by_timeline_and_kind_and_since(env: ApiEnv) -> None:
    first, second = _seed_three(env)
    with env.factory() as session:
        everything = list_feedback_events(session, DEFAULT_PROJECT_ID)
        assert [e.clip_index for e in everything] == [0, 1, 2]  # oldest first
        assert all(isinstance(e, FeedbackEventOut) for e in everything)
        assert [
            e.clip_index
            for e in list_feedback_events(session, DEFAULT_PROJECT_ID, timeline_id=first)
        ] == [0, 1]
        assert [
            e.clip_index
            for e in list_feedback_events(session, DEFAULT_PROJECT_ID, kinds=["text_edit"])
        ] == [0, 2]
        assert [
            e.clip_index
            for e in list_feedback_events(
                session, DEFAULT_PROJECT_ID, since=datetime(2026, 12, 1, 8, 1, tzinfo=UTC)
            )
        ] == [1, 2]
        assert list_feedback_events(session, "du-an-khac") == []
        newest = list_feedback_events(session, DEFAULT_PROJECT_ID, limit=2)
        assert [e.clip_index for e in newest] == [1, 2]  # the newest two, still oldest first
    assert second != first


def test_list_orders_same_timestamp_events_by_insertion_order(env: ApiEnv) -> None:
    """Two events written in the same clock tick share `created_at` (Windows' clock is coarse);
    listing must keep their insertion order instead of sorting by their random UUIDs."""
    tied = datetime(2026, 12, 1, 8, 0, tzinfo=UTC)
    timeline_id = uuid.uuid4()
    batch_id = uuid.uuid4()
    # Neither ascending nor descending UUID order matches insertion order [0, 1, 2, 3].
    ids = [
        uuid.UUID("00000000-0000-0000-0000-000000000002"),
        uuid.UUID("00000000-0000-0000-0000-000000000004"),
        uuid.UUID("00000000-0000-0000-0000-000000000001"),
        uuid.UUID("00000000-0000-0000-0000-000000000003"),
    ]
    who = _who(env)
    with env.factory() as session:
        for index, event_id in enumerate(ids):
            session.add(
                FeedbackEvent(
                    id=event_id,
                    project_id=DEFAULT_PROJECT_ID,
                    source="storyboard",
                    kind="shot_verdict" if index < 3 else "storyboard_note",
                    timeline_id=timeline_id,
                    batch_id=batch_id,
                    clip_index=index,
                    actor_id=str(who.user_id),
                    actor_name=who.display_name,
                    created_at=tied,
                    updated_at=tied,
                )
            )
            session.flush()
        session.commit()
    with env.factory() as session:
        listed = list_feedback_events(session, DEFAULT_PROJECT_ID)
        assert [e.clip_index for e in listed] == [0, 1, 2, 3]
        assert [e.id for e in listed] == ids
        newest_two = list_feedback_events(session, DEFAULT_PROJECT_ID, limit=2)
        assert [e.clip_index for e in newest_two] == [2, 3]
        repo = FeedbackEventRepository(session)
        assert [e.clip_index for e in repo.list_for_timeline(timeline_id)] == [0, 1, 2, 3]
        assert [e.clip_index for e in repo.list_for_batch(batch_id)] == [0, 1, 2, 3]


def test_get_endpoint_filters_and_returns_every_field(env: ApiEnv) -> None:
    first, _second = _seed_three(env)
    rows = env.client.get("/api/feedback-events", params={"timeline_id": str(first)}).json()
    assert [r["clip_index"] for r in rows] == [0, 1]
    assert {r["actor_name"] for r in rows} == {"Nguoi dung A"} and rows[0][
        "project_id"
    ] == DEFAULT_PROJECT_ID
    assert {"id", "created_at", "reason_codes", "before", "after", "lesson_id", "status"} <= set(
        rows[0]
    )
    by_kind = env.client.get(
        "/api/feedback-events", params=[("kind", "text_edit"), ("kind", "overlay_move")]
    ).json()
    assert len(by_kind) == 3
    only = env.client.get("/api/feedback-events", params={"kind": "overlay_move"}).json()
    assert [r["clip_index"] for r in only] == [1]
    since = env.client.get(
        "/api/feedback-events", params={"since": "2026-12-01T08:02:00+00:00"}
    ).json()
    assert [r["clip_index"] for r in since] == [2]
    naive = env.client.get("/api/feedback-events", params={"since": "2026-12-01T08:02:00"}).json()
    assert [r["clip_index"] for r in naive] == [2]
    assert env.client.get("/api/feedback-events", params={"limit": 1}).json()[0]["clip_index"] == 2


def test_get_endpoint_refuses_an_unknown_kind_and_needs_a_login(
    env: ApiEnv, build_env: Any
) -> None:
    assert env.client.get("/api/feedback-events", params={"kind": "khong_co"}).status_code == 422
    assert env.client.get("/api/feedback-events", params={"limit": 0}).status_code == 422
    stranger = build_env()  # never signed in
    assert stranger.client.get("/api/feedback-events").status_code == 401


# --- Báo sai ----------------------------------------------------------------------------------


def test_bao_sai_still_saves_the_lesson_and_adds_one_report_wrong_row(env: ApiEnv) -> None:
    draft = _draft(env)
    first = draft.draft.timeline.tracks.video[0].scene_id
    response = _report(
        env,
        draft,
        kind="wrong_dish",
        reason="  Đây là canh chua  ",
        scenes=[{"scene_id": first, "right_dish": "Canh chua cá lóc"}],
    )
    assert response.status_code == 201, response.text
    lesson = response.json()["feedback"]
    assert lesson["active"] is True and lesson["reason"] == "Đây là canh chua"
    assert _count(env, FeedbackItem) == 1
    [event] = _events(env)
    assert (event.source, event.kind, event.status) == ("bao_sai", "report_wrong", "applied")
    assert event.timeline_id == draft.timeline_id
    assert str(event.concept_id) == lesson["concept_id"]
    assert event.actor_name == "Nguoi dung A" and event.project_id == DEFAULT_PROJECT_ID
    assert event.reason_text == "Đây là canh chua" and event.lesson_id is None
    assert event.after == {
        "feedback_item_id": lesson["id"],
        "kind": "wrong_dish",
        "action": "none",
        "scenes": 1,
    }
    shown = env.client.get(
        "/api/feedback-events",
        params={"timeline_id": str(draft.timeline_id), "kind": "report_wrong"},
    ).json()
    assert [row["id"] for row in shown] == [str(event.id)]


def test_a_refused_bao_sai_leaves_no_event(env: ApiEnv) -> None:
    draft = _draft(env)
    assert _report(env, draft, kind="other", reason="   ").status_code == 422
    redo = _report(env, draft, kind="other", reason="Làm lại", action="redo")
    assert redo.status_code == 409  # the idea has no stored payload
    assert _count(env, FeedbackItem) == 0 and _count(env, FeedbackEvent) == 0


def test_bao_sai_with_redo_records_the_queued_job_in_after(env: ApiEnv) -> None:
    draft = _draft(env)
    with env.factory() as session:
        script = session.get(Script, draft.script_id)
        assert script is not None
        concept = session.get(Concept, script.concept_id)
        assert concept is not None
        concept.data = concept_payload("food_craving")
        session.commit()
    response = _report(env, draft, kind="other", reason="Làm lại", action="redo")
    assert response.status_code == 201, response.text
    [event] = _events(env)
    with env.factory() as session:
        job = session.scalars(select(Job).where(Job.kind == JobKind.CONCEPT_GENERATE)).one()
    assert event.after is not None and event.after["action"] == "redo"
    assert event.after["job_id"] == str(job.id)


def test_bao_sai_with_delete_keeps_the_event_after_the_script_is_gone(env: ApiEnv) -> None:
    draft = _draft(env)
    response = _report(env, draft, kind="bad_idea", reason="Không hợp quán", action="delete")
    assert response.status_code == 201, response.text
    assert _count(env, Timeline) == 0 and _count(env, FeedbackItem) == 1
    [event] = _events(env)
    assert event.timeline_id == draft.timeline_id and event.kind == "report_wrong"
