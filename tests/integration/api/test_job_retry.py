"""Tests for POST /api/jobs/{id}/retry endpoint."""

import uuid
from typing import Any

import pytest
from sqlalchemy import select
from tests.integration.api.conftest import ApiEnv
from tests.integration.api.seeds import flagged_claims, seed_draft, seed_render

from vian_studio.domain.enums import JobKind, JobStatus, RenderStatus
from vian_studio.models import AuditEvent, Job


def _create_job(
    env: ApiEnv,
    *,
    kind: JobKind = JobKind.CONCEPT_GENERATE,
    status: JobStatus = JobStatus.FAILED,
    dedupe_key: str = "test-dedupe-1",
    payload: dict[str, Any] | None = None,
    worker_id: str | None = None,
) -> Job:
    with env.factory() as session:
        job = Job(
            kind=kind,
            status=status,
            dedupe_key=dedupe_key,
            payload=payload or {"prompt": "test"},
            worker_id=worker_id,
        )
        session.add(job)
        session.commit()
        session.refresh(job)
        session.expunge(job)
        return job


def test_retry_nonexistent_job_returns_404(env: ApiEnv) -> None:
    fake_id = uuid.uuid4()
    res = env.client.post(f"/api/jobs/{fake_id}/retry", headers=env.headers)
    assert res.status_code == 404
    assert "tác vụ" in res.json()["error"]["message"]


def test_retry_running_or_queued_job_returns_409(env: ApiEnv) -> None:
    queued_job = _create_job(env, status=JobStatus.QUEUED, dedupe_key="key-queued")
    res = env.client.post(f"/api/jobs/{queued_job.id}/retry", headers=env.headers)
    assert res.status_code == 409
    assert res.json()["error"]["code"] in ("job_active", "invalid_job_state")

    running_job = _create_job(env, status=JobStatus.RUNNING, dedupe_key="key-running")
    res = env.client.post(f"/api/jobs/{running_job.id}/retry", headers=env.headers)
    assert res.status_code == 409
    assert res.json()["error"]["code"] in ("job_active", "invalid_job_state")


def test_retry_succeeded_job_returns_409(env: ApiEnv) -> None:
    succeeded_job = _create_job(env, status=JobStatus.SUCCEEDED, dedupe_key="key-succeeded")
    res = env.client.post(f"/api/jobs/{succeeded_job.id}/retry", headers=env.headers)
    assert res.status_code == 409
    assert res.json()["error"]["code"] in ("invalid_job_state", "job_not_retryable")


def test_retry_failed_job_creates_new_job_and_audits(env: ApiEnv) -> None:
    failed_job = _create_job(env, status=JobStatus.FAILED, dedupe_key="key-failed")
    res = env.client.post(f"/api/jobs/{failed_job.id}/retry", headers=env.headers)
    assert res.status_code == 202, res.text
    data = res.json()
    assert data["status"] == "queued"
    assert data["kind"] == failed_job.kind.value
    assert data["id"] != str(failed_job.id)

    # Check audit log
    with env.factory() as session:
        audit_event = session.scalars(
            select(AuditEvent).where(
                AuditEvent.action == "job.retry",
                AuditEvent.subject_id == str(failed_job.id),
            )
        ).one_or_none()
        assert audit_event is not None
        assert audit_event.subject_type == "job"
        assert audit_event.details.get("job_id") == data["id"]


def test_retry_dead_running_job(env: ApiEnv, monkeypatch: pytest.MonkeyPatch) -> None:
    dead_job = _create_job(
        env,
        status=JobStatus.RUNNING,
        dedupe_key="key-dead",
        worker_id="fake-host:999999",
    )
    # Monkeypatch owner_is_dead to simulate worker died
    monkeypatch.setattr("vian_studio.api.routes.jobs.owner_is_dead", lambda worker_id, locked_at: True)

    res = env.client.post(f"/api/jobs/{dead_job.id}/retry", headers=env.headers)
    assert res.status_code == 202, res.text
    data = res.json()
    assert data["status"] == "queued"
    assert data["id"] != str(dead_job.id)

    # Old job should now be failed
    with env.factory() as session:
        old_row = session.get(Job, dead_job.id)
        assert old_row is not None
        assert old_row.status == JobStatus.FAILED


def test_retry_render_preview_blocked_by_claims(env: ApiEnv) -> None:
    draft = seed_draft(env, claims=flagged_claims)
    failed_job = _create_job(
        env,
        kind=JobKind.RENDER_PREVIEW,
        status=JobStatus.FAILED,
        dedupe_key=f"render:{draft.timeline_id}",
        payload={"timeline_id": str(draft.timeline_id)},
    )
    res = env.client.post(f"/api/jobs/{failed_job.id}/retry", headers=env.headers)
    assert res.status_code == 409
    assert res.json()["error"]["code"] == "claims_need_review"


def test_retry_render_preview_blocked_by_concept_needs_review(env: ApiEnv) -> None:
    draft = seed_draft(env, report={"concept_human_review": True})
    failed_job = _create_job(
        env,
        kind=JobKind.RENDER_PREVIEW,
        status=JobStatus.FAILED,
        dedupe_key=f"render:{draft.timeline_id}",
        payload={"timeline_id": str(draft.timeline_id)},
    )
    res = env.client.post(f"/api/jobs/{failed_job.id}/retry", headers=env.headers)
    assert res.status_code == 409
    assert res.json()["error"]["code"] == "concept_needs_review"


def test_retry_render_preview_blocked_by_active_render(env: ApiEnv) -> None:
    draft = seed_draft(env)
    seed_render(env, draft.timeline_id, RenderStatus.AWAITING_HUMAN_REVIEW)
    failed_job = _create_job(
        env,
        kind=JobKind.RENDER_PREVIEW,
        status=JobStatus.FAILED,
        dedupe_key=f"render:{draft.timeline_id}",
        payload={"timeline_id": str(draft.timeline_id)},
    )
    res = env.client.post(f"/api/jobs/{failed_job.id}/retry", headers=env.headers)
    assert res.status_code == 409
    assert res.json()["error"]["code"] == "render_state"


def test_retry_render_preview_succeeds_when_gates_pass(env: ApiEnv) -> None:
    draft = seed_draft(env)
    seed_render(env, draft.timeline_id, RenderStatus.FAILED)
    failed_job = _create_job(
        env,
        kind=JobKind.RENDER_PREVIEW,
        status=JobStatus.FAILED,
        dedupe_key=f"render:{draft.timeline_id}",
        payload={"timeline_id": str(draft.timeline_id)},
    )
    res = env.client.post(f"/api/jobs/{failed_job.id}/retry", headers=env.headers)
    assert res.status_code == 202, res.text
    assert res.json()["status"] == "queued"
    assert res.json()["kind"] == JobKind.RENDER_PREVIEW.value


def test_retry_render_review_succeeds_when_render_failed(env: ApiEnv) -> None:
    draft = seed_draft(env)
    seed_render(env, draft.timeline_id, RenderStatus.FAILED)
    failed_job = _create_job(
        env,
        kind=JobKind.RENDER_REVIEW,
        status=JobStatus.FAILED,
        dedupe_key=f"render-review:{draft.timeline_id}",
        payload={"timeline_id": str(draft.timeline_id)},
    )
    res = env.client.post(f"/api/jobs/{failed_job.id}/retry", headers=env.headers)
    assert res.status_code == 202, res.text
    assert res.json()["status"] == "queued"
    assert res.json()["kind"] == JobKind.RENDER_REVIEW.value


def test_retry_render_review_blocked_when_awaiting_human_review(env: ApiEnv) -> None:
    draft = seed_draft(env)
    seed_render(env, draft.timeline_id, RenderStatus.AWAITING_HUMAN_REVIEW)
    failed_job = _create_job(
        env,
        kind=JobKind.RENDER_REVIEW,
        status=JobStatus.FAILED,
        dedupe_key=f"render-review:{draft.timeline_id}",
        payload={"timeline_id": str(draft.timeline_id)},
    )
    res = env.client.post(f"/api/jobs/{failed_job.id}/retry", headers=env.headers)
    assert res.status_code == 409
    assert res.json()["error"]["code"] == "render_state"


def test_retry_export_blocked_when_render_not_approved(env: ApiEnv) -> None:
    draft = seed_draft(env)
    render_id = seed_render(env, draft.timeline_id, RenderStatus.AWAITING_HUMAN_REVIEW)
    failed_job = _create_job(
        env,
        kind=JobKind.EXPORT,
        status=JobStatus.FAILED,
        dedupe_key=f"export:{render_id}",
        payload={"render_id": str(render_id)},
    )
    res = env.client.post(f"/api/jobs/{failed_job.id}/retry", headers=env.headers)
    assert res.status_code == 409
    assert res.json()["error"]["code"] == "render_not_approved"


def test_retry_export_succeeds_when_render_approved(env: ApiEnv) -> None:
    draft = seed_draft(env)
    render_id = seed_render(env, draft.timeline_id, RenderStatus.APPROVED)
    failed_job = _create_job(
        env,
        kind=JobKind.EXPORT,
        status=JobStatus.FAILED,
        dedupe_key=f"export:{render_id}",
        payload={"render_id": str(render_id)},
    )
    res = env.client.post(f"/api/jobs/{failed_job.id}/retry", headers=env.headers)
    assert res.status_code == 202, res.text
    assert res.json()["status"] == "queued"
    assert res.json()["kind"] == JobKind.EXPORT.value


# ---- a job waiting for Claude (account switch / usage limit) ---------------------------------


def _create_waiting_job(
    env: ApiEnv,
    *,
    dedupe_key: str = "key-wait",
    kind: JobKind = JobKind.CONCEPT_GENERATE,
    reason: str = "claude_usage_limit",
) -> Job:
    from datetime import timedelta

    from vian_studio.jobs.runner import WAIT_RESULT_KEY
    from vian_studio.models.base import utcnow

    now = utcnow()
    retry_at = now + timedelta(hours=3)
    with env.factory() as session:
        job = Job(
            kind=kind,
            status=JobStatus.QUEUED,
            dedupe_key=dedupe_key,
            payload={"pillar": "brand_story"},
            run_after=retry_at,
            last_error=(
                "Tài khoản Claude đã hết lượt dùng. Hệ thống sẽ tự chạy lại lúc 13:32. "
                "Nếu đã đổi sang tài khoản khác, bấm Thử lại."
            ),
            result={
                WAIT_RESULT_KEY: {
                    "started_at": now.isoformat(),
                    "retry_at": retry_at.isoformat(),
                    "reason": reason,
                }
            },
        )
        session.add(job)
        session.commit()
        session.refresh(job)
        session.expunge(job)
        return job


def test_a_job_waiting_for_claude_reports_when_it_runs_again(env: ApiEnv) -> None:
    waiting = _create_waiting_job(env)
    data = env.client.get(f"/api/jobs/{waiting.id}", headers=env.headers).json()
    assert data["status"] == "queued"
    assert data["waiting_until"] is not None
    assert data["last_error"].startswith("Tài khoản Claude đã hết lượt dùng.")

    plain = _create_job(env, status=JobStatus.QUEUED, dedupe_key="key-plain")
    assert env.client.get(f"/api/jobs/{plain.id}", headers=env.headers).json()[
        "waiting_until"
    ] is None


def test_a_waiting_job_names_its_wait_reason_and_a_plain_job_has_none(env: ApiEnv) -> None:
    # The code only (ai/base.py wait_reason_for), never the technical sentence.
    waiting = _create_waiting_job(env, dedupe_key="key-reason", reason="codex_usage_limit")
    data = env.client.get(f"/api/jobs/{waiting.id}", headers=env.headers).json()
    assert data["wait_reason"] == "codex_usage_limit"

    plain = _create_job(env, status=JobStatus.QUEUED, dedupe_key="key-reason-plain")
    plain_data = env.client.get(f"/api/jobs/{plain.id}", headers=env.headers).json()
    assert plain_data["wait_reason"] is None


def _create_job_with_result(
    env: ApiEnv, *, status: JobStatus, dedupe_key: str, result: dict | None
) -> Job:
    with env.factory() as session:
        job = Job(
            kind=JobKind.CONCEPT_GENERATE,
            status=status,
            dedupe_key=dedupe_key,
            payload={},
            last_error="Claude trả lời quá lâu. Hãy bấm Thử lại.",
            result=result,
        )
        session.add(job)
        session.commit()
        session.refresh(job)
        session.expunge(job)
        return job


def test_a_failed_job_reports_the_code_of_its_provider_failure(env: ApiEnv) -> None:
    failed = _create_job_with_result(
        env, status=JobStatus.FAILED, dedupe_key="key-code", result={"error_code": "ai_timeout"}
    )
    data = env.client.get(f"/api/jobs/{failed.id}", headers=env.headers).json()
    assert data["error_code"] == "ai_timeout"

    plain = _create_job_with_result(
        env, status=JobStatus.FAILED, dedupe_key="key-plain-f", result=None
    )
    plain_data = env.client.get(f"/api/jobs/{plain.id}", headers=env.headers).json()
    assert plain_data["error_code"] is None

    # Only a failed job shows it: a queued job with an old code in its result shows none.
    queued = _create_job_with_result(
        env, status=JobStatus.QUEUED, dedupe_key="key-code-q", result={"error_code": "ai_timeout"}
    )
    queued_data = env.client.get(f"/api/jobs/{queued.id}", headers=env.headers).json()
    assert queued_data["error_code"] is None


def test_retry_runs_a_job_waiting_for_claude_now_without_a_duplicate(env: ApiEnv) -> None:
    from vian_studio.models.base import utcnow

    waiting = _create_waiting_job(env)
    res = env.client.post(f"/api/jobs/{waiting.id}/retry", headers=env.headers)
    assert res.status_code == 202, res.text
    data = res.json()
    assert data["id"] == str(waiting.id)  # the same job, not a new one
    assert data["status"] == "queued"
    with env.factory() as session:
        jobs = list(session.scalars(select(Job)))
        row = session.get(Job, waiting.id)
        assert row is not None and row.run_after is not None
        assert row.run_after <= utcnow()
        assert row.attempt == waiting.attempt
        audit = session.scalars(
            select(AuditEvent).where(
                AuditEvent.action == "job.retry_now",
                AuditEvent.subject_id == str(waiting.id),
            )
        ).one_or_none()
    assert len(jobs) == 1
    assert audit is not None


def test_retry_of_a_plain_queued_job_is_still_refused(env: ApiEnv) -> None:
    queued = _create_job(env, status=JobStatus.QUEUED, dedupe_key="key-q2")
    res = env.client.post(f"/api/jobs/{queued.id}/retry", headers=env.headers)
    assert res.status_code == 409
    assert res.json()["error"]["code"] == "job_active"


def test_retry_now_wakes_every_job_waiting_for_claude(env: ApiEnv) -> None:
    # The owner switched to an account with quota: one click runs all the Claude waits now.
    from vian_studio.models.base import utcnow

    clicked = _create_waiting_job(env, dedupe_key="key-a")
    login = _create_waiting_job(env, dedupe_key="key-b", reason="claude_login")
    qc = _create_waiting_job(env, dedupe_key="key-c", kind=JobKind.EDITORIAL_QC)
    other = _create_waiting_job(env, dedupe_key="key-d", reason="gemini_quota")
    plain = _create_job(env, status=JobStatus.QUEUED, dedupe_key="key-e")
    res = env.client.post(f"/api/jobs/{clicked.id}/retry", headers=env.headers)
    assert res.status_code == 202, res.text
    now = utcnow()
    with env.factory() as session:
        rows = {job.id: job for job in session.scalars(select(Job))}
    for woken in (clicked, login, qc):
        run_after = rows[woken.id].run_after
        assert run_after is not None and run_after <= now
        assert rows[woken.id].status is JobStatus.QUEUED
        assert rows[woken.id].attempt == woken.attempt
    other_after = rows[other.id].run_after
    assert other_after is not None and other_after > now
    assert rows[plain.id].run_after is None
    assert len(rows) == 5  # nothing duplicated


def test_retry_now_on_a_job_the_worker_took_still_wakes_the_others(env: ApiEnv) -> None:
    from sqlalchemy import update

    from vian_studio.models.base import utcnow

    clicked = _create_waiting_job(env, dedupe_key="key-a")
    other = _create_waiting_job(env, dedupe_key="key-b", reason="claude_login")
    # the worker claimed the clicked job between the page load and the click
    with env.factory() as session:
        session.execute(
            update(Job)
            .where(Job.id == clicked.id)
            .values(status=JobStatus.RUNNING, worker_id="w-1")
        )
        session.commit()
    res = env.client.post(f"/api/jobs/{clicked.id}/retry", headers=env.headers)
    assert res.status_code == 409
    assert res.json()["error"]["code"] == "job_active"
    with env.factory() as session:
        row = session.get(Job, other.id)
        assert row is not None and row.run_after is not None
        assert row.run_after <= utcnow()
        running = session.get(Job, clicked.id)
        assert running is not None and running.status is JobStatus.RUNNING


def test_retry_of_a_removed_tts_generate_job_queues_then_fails_in_the_worker(env: ApiEnv) -> None:
    """`tts_generate` has no handler any more (reserved, like `source_download`): the retry route
    accepts it (no gate applies) and the worker fails the new job at once, with a clear error."""
    from vian_studio.jobs.runner import JobRunner
    from vian_studio.worker import register_handlers

    old = _create_job(
        env,
        kind=JobKind.TTS_GENERATE,
        dedupe_key=f"tts_preview:{uuid.uuid4()}",
        payload={"timeline_id": str(uuid.uuid4()), "upload": None},
    )
    res = env.client.post(f"/api/jobs/{old.id}/retry", headers=env.headers)
    assert res.status_code == 202, res.text
    assert res.json()["kind"] == "tts_generate"
    assert res.json()["status"] == "queued"

    runner = JobRunner(env.settings, env.factory)
    register_handlers(runner)
    runner.run_pending()
    with env.factory() as session:
        retried = session.get(Job, uuid.UUID(res.json()["id"]))
        assert retried is not None
        assert retried.status is JobStatus.FAILED
        assert "no handler registered for tts_generate" in (retried.last_error or "")
