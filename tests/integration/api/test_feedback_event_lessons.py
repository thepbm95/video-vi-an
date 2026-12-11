"""What the project's lessons (phase C) will read from the feedback events: the list with its
`unlessoned_only` filter, the count that triggers a lesson run, and `LessonSource` with its adapter
over the existing Báo sai lessons. Nothing here reaches a prompt yet."""

import uuid
from datetime import UTC, datetime
from typing import Any

import pytest
from pydantic import ValidationError
from sqlalchemy import select
from tests.helpers.brand import seed_snapshot
from tests.integration.api.conftest import ApiEnv
from tests.integration.api.seeds import Draft, seed_draft

from vian_studio.api.auth import Principal, user_id_for
from vian_studio.config import DEFAULT_PROJECT_ID
from vian_studio.feedback_events.lessons import (
    LESSON_PURPOSES,
    BaoSaiLessonSource,
    LessonRule,
    LessonSource,
)
from vian_studio.feedback_events.schemas import FeedbackEventIn
from vian_studio.feedback_events.service import (
    count_unlessoned,
    list_feedback_events,
    record_feedback_event,
)
from vian_studio.models import FeedbackEvent, FeedbackItem

OTHER_PROJECT = "du-an-khac"
MENU: list[tuple[str, list[str]]] = [("Canh chua cá lóc", []), ("Cá kho tộ", [])]


def _who() -> Principal:
    return Principal(
        session_id=uuid.uuid4(), user_id=user_id_for("Nguoi dung A"), display_name="Nguoi dung A", expires_at=0
    )


def _add(env: ApiEnv, index: int, **fields: Any) -> uuid.UUID:
    """One event, stamped a minute apart so the order is known."""
    base: dict[str, Any] = {"source": "editor", "kind": "text_edit", "clip_index": index}
    with env.factory() as session:
        row = record_feedback_event(session, FeedbackEventIn(**(base | fields)), _who())
        row.created_at = datetime(2026, 12, 1, 8, index, tzinfo=UTC)
        session.commit()
        return row.id


# --- list_feedback_events(unlessoned_only) and count_unlessoned ---------------------------------


def test_an_event_with_a_lesson_is_not_unlessoned(env: ApiEnv) -> None:
    lessoned = _add(env, 0, lesson_id=uuid.uuid4())
    free = [_add(env, 1), _add(env, 2, kind="overlay_move")]
    with env.factory() as session:
        everything = list_feedback_events(session, DEFAULT_PROJECT_ID)
        assert [e.id for e in everything] == [lessoned, *free]
        only = list_feedback_events(session, DEFAULT_PROJECT_ID, unlessoned_only=True)
        assert [e.id for e in only] == free  # oldest first, like the plain list
        assert all(e.lesson_id is None for e in only)
        assert count_unlessoned(session, DEFAULT_PROJECT_ID) == 2


def test_unlessoned_only_combines_with_the_other_filters_and_the_limit(env: ApiEnv) -> None:
    timeline = uuid.uuid4()
    _add(env, 0, lesson_id=uuid.uuid4(), timeline_id=timeline)
    _add(env, 1, timeline_id=timeline)
    _add(env, 2, kind="overlay_move", timeline_id=timeline)
    _add(env, 3, kind="overlay_move")
    with env.factory() as session:

        def clips(**kw: Any) -> list[int | None]:
            rows = list_feedback_events(session, DEFAULT_PROJECT_ID, unlessoned_only=True, **kw)
            return [e.clip_index for e in rows]

        assert clips(timeline_id=timeline) == [1, 2]
        assert clips(kinds=["overlay_move"]) == [2, 3]
        assert clips(since=datetime(2026, 12, 1, 8, 2, tzinfo=UTC)) == [2, 3]
        assert clips(limit=2) == [2, 3]  # the newest two that have no lesson, oldest first


def test_the_count_is_per_project_and_falls_when_a_lesson_takes_the_event(env: ApiEnv) -> None:
    first, second = _add(env, 0), _add(env, 1)
    _add(env, 2, project_id=OTHER_PROJECT)
    with env.factory() as session:
        assert count_unlessoned(session, DEFAULT_PROJECT_ID) == 2
        assert count_unlessoned(session, OTHER_PROJECT) == 1
        assert count_unlessoned(session, "chua-co-du-lieu") == 0
        assert [e.clip_index for e in list_feedback_events(session, OTHER_PROJECT)] == [2]
        lesson = uuid.uuid4()
        for event_id in (first, second):  # what phase C does once it has made a lesson
            row = session.get(FeedbackEvent, event_id)
            assert row is not None
            row.lesson_id = lesson
        session.commit()
    with env.factory() as session:
        assert count_unlessoned(session, DEFAULT_PROJECT_ID) == 0
        assert list_feedback_events(session, DEFAULT_PROJECT_ID, unlessoned_only=True) == []
        assert count_unlessoned(session, OTHER_PROJECT) == 1


def test_the_count_includes_every_kind_of_event_not_yet_in_a_lesson(env: ApiEnv) -> None:
    """What counts as worth a lesson (an undone change, a discarded note) is phase C's call: this
    count is only 'no lesson yet', so it matches the list with `unlessoned_only`."""
    _add(env, 0, kind="undo")
    _add(env, 1, status="discarded")
    _add(env, 2, status="pending")
    with env.factory() as session:
        listed = list_feedback_events(session, DEFAULT_PROJECT_ID, unlessoned_only=True)
        assert count_unlessoned(session, DEFAULT_PROJECT_ID) == len(listed) == 3


# --- LessonRule and the Báo sai adapter -------------------------------------------------------


def _rule(**over: Any) -> LessonRule:
    fields: dict[str, Any] = {"id": "bai-1", "text": "Đừng ghép cảnh tối"} | over
    return LessonRule(**fields)


def test_a_rule_has_short_text_and_safe_defaults() -> None:
    rule = _rule()
    assert (rule.examples, rule.hits, rule.active, rule.scope) == ([], 0, True, "project")
    assert _rule(text="x" * 200).text == "x" * 200
    for bad in ({"text": "x" * 201}, {"text": ""}, {"id": ""}, {"hits": -1}, {"scope": "khac"}):
        with pytest.raises(ValidationError):
            _rule(**bad)
    with pytest.raises(ValidationError):
        LessonRule(id="a", text="b", extra="c")  # type: ignore[call-arg]


def test_the_purposes_are_the_four_places_a_lesson_can_be_used() -> None:
    assert LESSON_PURPOSES == ("idea", "storyboard", "timeline", "scene_search")


def _draft(env: ApiEnv) -> Draft:
    seed_snapshot(env.factory, MENU)
    return seed_draft(env)


def _report(env: ApiEnv, draft: Draft, **body: Any) -> dict[str, Any]:
    response = env.client.post(
        f"/api/timelines/{draft.timeline_id}/feedback", headers=env.headers, json=body
    )
    assert response.status_code == 201, response.text
    lesson: dict[str, Any] = response.json()["feedback"]
    return lesson


def _stamp(env: ApiEnv, lesson: dict[str, Any], minute: int) -> None:
    """Order the lessons by the clock the test chooses, not the machine's."""
    with env.factory() as session:
        item = session.get(FeedbackItem, uuid.UUID(lesson["id"]))
        assert item is not None
        item.created_at = datetime(2026, 12, 2, 9, minute, tzinfo=UTC)
        session.commit()


def _event_of(env: ApiEnv, lesson: dict[str, Any]) -> uuid.UUID:
    with env.factory() as session:
        rows = list(
            session.scalars(select(FeedbackEvent).where(FeedbackEvent.kind == "report_wrong"))
        )
    [match] = [r for r in rows if (r.after or {}).get("feedback_item_id") == lesson["id"]]
    return match.id


def test_the_adapter_reads_the_active_lessons_newest_first(env: ApiEnv) -> None:
    draft = _draft(env)
    first_scene = draft.draft.timeline.tracks.video[0].scene_id
    dish = _report(
        env,
        draft,
        kind="wrong_dish",
        reason="  Đây là canh chua,\n  không phải cá kho  ",
        scenes=[{"scene_id": first_scene, "right_dish": "Canh chua cá lóc"}],
    )
    idea = _report(env, draft, kind="bad_idea", reason="Ý này không hợp quán")
    _stamp(env, dish, 1)
    _stamp(env, idea, 2)
    source: LessonSource = BaoSaiLessonSource(env.factory)
    rules = source.active_lessons(DEFAULT_PROJECT_ID, "idea")
    assert [r.id for r in rules] == [idea["id"], dish["id"]]  # newest first
    newest, oldest = rules
    assert newest.text == "Ý này không hợp quán" and newest.scope == "project"
    assert oldest.text == "Đây là canh chua, không phải cá kho"  # one line, trimmed
    assert oldest.scope == "scene"  # it names scenes
    assert (newest.active, newest.hits) == (True, 0)  # Báo sai does not count its uses
    # the structured copy of each report is the example the rule came from
    assert oldest.examples == [_event_of(env, dish)]
    assert newest.examples == [_event_of(env, idea)]
    for purpose in ("storyboard", "timeline"):
        assert [r.id for r in source.active_lessons(DEFAULT_PROJECT_ID, purpose)] == [
            idea["id"],
            dish["id"],
        ]


def test_scene_search_gets_only_the_lessons_that_name_scenes(env: ApiEnv) -> None:
    draft = _draft(env)
    scene = draft.draft.timeline.tracks.video[1].scene_id
    dish = _report(
        env,
        draft,
        kind="wrong_dish",
        reason="Sai món",
        scenes=[{"scene_id": scene, "right_dish": "Cá kho tộ"}],
    )
    _report(env, draft, kind="other", reason="Nhịp chậm")
    rules = BaoSaiLessonSource(env.factory).active_lessons(DEFAULT_PROJECT_ID, "scene_search")
    assert [r.id for r in rules] == [dish["id"]]


def test_a_retired_lesson_and_another_project_give_nothing(env: ApiEnv) -> None:
    draft = _draft(env)
    kept = _report(env, draft, kind="other", reason="Giữ lại")
    gone = _report(env, draft, kind="other", reason="Bỏ đi")
    assert (
        env.client.post(f"/api/feedback/{gone['id']}/retire", headers=env.headers).status_code
        == 200
    )
    source = BaoSaiLessonSource(env.factory)
    assert [r.id for r in source.active_lessons(DEFAULT_PROJECT_ID, "idea")] == [kept["id"]]
    # the old lessons belong to the one project there is today
    assert source.active_lessons(OTHER_PROJECT, "idea") == []


def test_a_long_reason_is_cut_to_200_characters_and_the_limit_is_kept(env: ApiEnv) -> None:
    draft = _draft(env)
    long = _report(env, draft, kind="other", reason="Rất dài " * 100)
    _stamp(env, long, 0)
    for number in range(3):
        _stamp(env, _report(env, draft, kind="other", reason=f"Bài {number}"), number + 1)
    [*recent, _oldest] = BaoSaiLessonSource(env.factory, limit=4).active_lessons(
        DEFAULT_PROJECT_ID, "idea"
    )
    assert len(recent) == 3 and long["id"] not in [r.id for r in recent]
    rules = BaoSaiLessonSource(env.factory).active_lessons(DEFAULT_PROJECT_ID, "idea")
    cut = next(r for r in rules if r.id == long["id"])
    assert len(cut.text) == 200 and cut.text.endswith("…")
    assert cut.text.startswith("Rất dài Rất dài")


def test_an_old_lesson_without_a_copy_has_no_examples(env: ApiEnv) -> None:
    draft = _draft(env)
    lesson = _report(env, draft, kind="other", reason="Từ trước khi có sự kiện")
    with env.factory() as session:  # a lesson saved before the events existed
        for row in session.scalars(select(FeedbackEvent)):
            session.delete(row)
        session.commit()
    [rule] = BaoSaiLessonSource(env.factory).active_lessons(DEFAULT_PROJECT_ID, "idea")
    assert rule.id == lesson["id"] and rule.examples == []


def test_an_unknown_purpose_is_a_programming_error(env: ApiEnv) -> None:
    with pytest.raises(ValueError, match="purpose"):
        BaoSaiLessonSource(env.factory).active_lessons(DEFAULT_PROJECT_ID, "khac")  # type: ignore[arg-type]
