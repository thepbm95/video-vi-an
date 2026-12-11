"""Kho kịch bản: "Cất vào kho" and "Lấy lại" for unrendered scripts (archive / unarchive), and
"Xoá" from the library, which needs no reason and writes no lesson."""

import uuid
from typing import Any

from sqlalchemy import func, select
from tests.helpers.brand import seed_snapshot
from tests.integration.api.conftest import ApiEnv
from tests.integration.api.seeds import Draft, seed_draft, seed_render

from vian_studio.domain.enums import ConceptStatus, JobKind, JobStatus, RenderStatus
from vian_studio.jobs.service import JobService
from vian_studio.models import AuditEvent, Concept, FeedbackItem, Job, RenderJob, Script, Timeline

MENU = [("Canh chua cá lóc", []), ("Cá kho tộ", [])]


def _draft(env: ApiEnv) -> Draft:
    seed_snapshot(env.factory, MENU)
    return seed_draft(env)


def _archive(env: ApiEnv, timeline_id: uuid.UUID) -> Any:
    return env.client.post(f"/api/timelines/{timeline_id}/archive", headers=env.headers)


def _unarchive(env: ApiEnv, timeline_id: uuid.UUID) -> Any:
    return env.client.post(f"/api/timelines/{timeline_id}/unarchive", headers=env.headers)


def _archived_at(env: ApiEnv, timeline_id: uuid.UUID) -> Any:
    with env.factory() as session:
        timeline = session.get(Timeline, timeline_id)
        assert timeline is not None
        return timeline.archived_at


def _audit_count(env: ApiEnv, action: str) -> int:
    with env.factory() as session:
        return int(
            session.scalar(
                select(func.count()).select_from(AuditEvent).where(AuditEvent.action == action)
            )
            or 0
        )


def _ids(page: Any) -> list[str]:
    return [item["id"] for item in page["items"]]


def test_archiving_an_unrendered_script_sets_archived_at_and_audits_once(env: ApiEnv) -> None:
    draft = _draft(env)

    response = _archive(env, draft.timeline_id)

    assert response.status_code == 200, response.text
    assert response.json()["archived_at"] is not None
    assert _archived_at(env, draft.timeline_id) is not None
    assert _audit_count(env, "timeline.archive") == 1
    with env.factory() as session:
        event = session.scalars(
            select(AuditEvent).where(AuditEvent.action == "timeline.archive")
        ).one()
        assert event.subject_id == str(draft.timeline_id)


def test_an_archived_script_leaves_the_default_list_and_joins_the_archive_list(
    env: ApiEnv,
) -> None:
    kept = _draft(env)
    archived = seed_draft(env)
    before = env.client.get("/api/timelines").json()
    assert before["total"] == 2

    assert _archive(env, archived.timeline_id).status_code == 200

    default = env.client.get("/api/timelines").json()
    assert default["total"] == 1
    assert _ids(default) == [str(kept.timeline_id)]
    shelf = env.client.get("/api/timelines", params={"archived": "true"}).json()
    assert shelf["total"] == 1
    assert _ids(shelf) == [str(archived.timeline_id)]
    assert shelf["items"][0]["archived_at"] is not None


def test_archiving_twice_is_harmless_and_writes_no_second_audit(env: ApiEnv) -> None:
    draft = _draft(env)

    first = _archive(env, draft.timeline_id)
    second = _archive(env, draft.timeline_id)

    assert first.status_code == 200 and second.status_code == 200
    assert second.json()["archived_at"] == first.json()["archived_at"]
    assert _audit_count(env, "timeline.archive") == 1


def test_a_script_with_a_render_cannot_be_archived(env: ApiEnv) -> None:
    draft = _draft(env)
    seed_render(env, draft.timeline_id, RenderStatus.AWAITING_HUMAN_REVIEW)

    response = _archive(env, draft.timeline_id)

    assert response.status_code == 409, response.text
    assert response.json()["error"]["code"] == "script_has_render"
    assert _archived_at(env, draft.timeline_id) is None
    assert _audit_count(env, "timeline.archive") == 0


def test_archiving_an_unknown_script_is_not_found(env: ApiEnv) -> None:
    response = _archive(env, uuid.uuid4())

    assert response.status_code == 404


def test_restoring_an_archived_script_puts_it_back_in_the_default_list(env: ApiEnv) -> None:
    draft = _draft(env)
    assert _archive(env, draft.timeline_id).status_code == 200

    response = _unarchive(env, draft.timeline_id)

    assert response.status_code == 200, response.text
    assert response.json()["archived_at"] is None
    assert _archived_at(env, draft.timeline_id) is None
    assert _ids(env.client.get("/api/timelines").json()) == [str(draft.timeline_id)]
    assert env.client.get("/api/timelines", params={"archived": "true"}).json()["total"] == 0
    assert _audit_count(env, "timeline.unarchive") == 1


def test_restoring_a_script_that_is_not_archived_changes_nothing(env: ApiEnv) -> None:
    draft = _draft(env)

    response = _unarchive(env, draft.timeline_id)

    assert response.status_code == 200, response.text
    assert response.json()["archived_at"] is None
    assert _audit_count(env, "timeline.unarchive") == 0


def test_restoring_an_unknown_script_is_not_found(env: ApiEnv) -> None:
    response = _unarchive(env, uuid.uuid4())

    assert response.status_code == 404


def test_the_detail_of_an_archived_script_shows_when_it_was_archived(env: ApiEnv) -> None:
    draft = _draft(env)
    assert _archive(env, draft.timeline_id).status_code == 200

    response = env.client.get(f"/api/timelines/{draft.timeline_id}")

    assert response.status_code == 200, response.text
    assert response.json()["archived_at"] is not None


def _delete(env: ApiEnv, timeline_id: uuid.UUID) -> Any:
    return env.client.post(f"/api/timelines/{timeline_id}/delete", headers=env.headers)


def _count(env: ApiEnv, model: Any) -> int:
    with env.factory() as session:
        return int(session.scalar(select(func.count()).select_from(model)) or 0)


def test_deleting_an_unrendered_script_needs_no_reason_and_writes_no_lesson(env: ApiEnv) -> None:
    draft = _draft(env)
    with env.factory() as session:
        script = session.get(Script, draft.script_id)
        assert script is not None
        concept_id = script.concept_id
    lessons_before = _count(env, FeedbackItem)

    response = _delete(env, draft.timeline_id)

    assert response.status_code == 200, response.text
    assert response.json() == {"deleted": True}
    with env.factory() as session:
        assert session.get(Timeline, draft.timeline_id) is None
        assert session.get(Script, draft.script_id) is None  # no other script uses it
        concept = session.get(Concept, concept_id)
        assert concept is not None and concept.status is ConceptStatus.ARCHIVED
        event = session.scalars(
            select(AuditEvent).where(AuditEvent.action == "timeline.delete")
        ).one()
        assert event.details is not None and event.details["via"] == "library"
    assert _count(env, FeedbackItem) == lessons_before
    assert env.client.get(f"/api/timelines/{draft.timeline_id}").status_code == 404


def test_deleting_an_archived_script_removes_it_from_the_archive(env: ApiEnv) -> None:
    draft = _draft(env)
    assert _archive(env, draft.timeline_id).status_code == 200

    response = _delete(env, draft.timeline_id)

    assert response.status_code == 200, response.text
    shelf = env.client.get("/api/timelines", params={"archived": "true"}).json()
    assert shelf["total"] == 0 and shelf["items"] == []


def test_an_approved_script_cannot_be_deleted_from_the_library(env: ApiEnv) -> None:
    draft = _draft(env)
    render_id = seed_render(env, draft.timeline_id, RenderStatus.APPROVED)

    response = _delete(env, draft.timeline_id)

    assert response.status_code == 409, response.text
    assert response.json()["error"]["code"] == "script_approved"
    with env.factory() as session:
        assert session.get(Timeline, draft.timeline_id) is not None
        assert session.get(RenderJob, render_id) is not None
    assert _count(env, FeedbackItem) == 0


def test_deleting_an_unknown_script_is_not_found(env: ApiEnv) -> None:
    response = _delete(env, uuid.uuid4())

    assert response.status_code == 404


def _render(env: ApiEnv, script_id: uuid.UUID) -> Any:
    return env.client.post(f"/api/scripts/{script_id}/render", headers=env.headers, json={})


def test_building_an_archived_script_takes_it_out_of_the_library(env: ApiEnv) -> None:
    draft = _draft(env)
    assert _archive(env, draft.timeline_id).status_code == 200

    response = _render(env, draft.script_id)

    assert response.status_code == 202, response.text
    assert _archived_at(env, draft.timeline_id) is None
    default = env.client.get("/api/timelines").json()
    assert _ids(default) == [str(draft.timeline_id)]
    assert default["items"][0]["archived_at"] is None
    assert env.client.get("/api/timelines", params={"archived": "true"}).json()["total"] == 0


def test_building_a_script_that_is_not_archived_leaves_the_library_alone(env: ApiEnv) -> None:
    draft = _draft(env)

    response = _render(env, draft.script_id)

    assert response.status_code == 202, response.text
    assert _archived_at(env, draft.timeline_id) is None
    assert _audit_count(env, "timeline.unarchive") == 0


def test_retrying_a_failed_build_of_an_archived_script_takes_it_out_of_the_library(
    env: ApiEnv,
) -> None:
    draft = _draft(env)
    job = JobService(env.factory).enqueue(
        JobKind.RENDER_PREVIEW, {"timeline_id": str(draft.timeline_id)}, str(draft.timeline_id)
    )
    with env.factory() as session:
        row = session.get(Job, job.id)
        assert row is not None
        row.status = JobStatus.FAILED
        session.commit()
    assert _archive(env, draft.timeline_id).status_code == 200

    response = env.client.post(f"/api/jobs/{job.id}/retry", headers=env.headers)

    assert response.status_code == 202, response.text
    assert _archived_at(env, draft.timeline_id) is None


def test_a_script_being_built_cannot_be_archived(env: ApiEnv) -> None:
    draft = _draft(env)
    job = JobService(env.factory).enqueue(
        JobKind.RENDER_PREVIEW, {"timeline_id": str(draft.timeline_id)}, str(draft.timeline_id)
    )
    with env.factory() as session:  # queued: no RenderJob row exists yet
        assert session.scalar(select(func.count()).select_from(RenderJob)) == 0

    response = _archive(env, draft.timeline_id)

    assert response.status_code == 409, response.text
    assert response.json()["error"]["code"] == "script_rendering"
    assert response.json()["error"]["message"] == (
        "Video của kịch bản này đang được dựng nên không cất vào kho được."
    )
    assert _archived_at(env, draft.timeline_id) is None
    assert _audit_count(env, "timeline.archive") == 0

    with env.factory() as session:
        row = session.get(Job, job.id)
        assert row is not None
        row.status = JobStatus.FAILED
        session.commit()
    response = _archive(env, draft.timeline_id)

    assert response.status_code == 200, response.text
    assert _archived_at(env, draft.timeline_id) is not None
    assert _count(env, RenderJob) == 0
