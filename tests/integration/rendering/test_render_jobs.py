"""The render pipeline as queued jobs: one review render -> technical QC -> editorial QC."""

import uuid
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import select
from tests.fakes.claude import FakeClaudeClient
from tests.helpers.render_env import PLAN, Env, build_env
from tests.helpers.render_seed import seed_timeline
from tests.helpers.scenes import make_settings
from tests.helpers.timelines import make_draft

from vian_studio.config import Settings
from vian_studio.domain.enums import JobKind, JobStatus, RenderStatus
from vian_studio.domain.fingerprint import timeline_fingerprint
from vian_studio.jobs.runner import JobRunner
from vian_studio.jobs.schemas import JobContext
from vian_studio.jobs.service import JobService
from vian_studio.media.ffmpeg import MediaToolTimeoutError
from vian_studio.models import AiRun, Job, RenderJob, Timeline
from vian_studio.planning.claude_client import ClaudeProcessError, ClaudeUsageLimitError
from vian_studio.planning.service import ClaudePlanner, make_concept_generate_handler
from vian_studio.qc.editorial import EditorialQcService
from vian_studio.qc.technical import QcFinding, TechnicalQcReport
from vian_studio.rendering.filtergraph import RenderQuality
from vian_studio.rendering.jobs import (
    RenderServices,
    enqueue_render,
    make_editorial_qc_handler,
    make_render_preview_handler,
    make_render_review_handler,
)
from vian_studio.worker import register_handlers


class Pipeline:
    def __init__(self, env: Env, client: FakeClaudeClient) -> None:
        self.env = env
        self.client = client
        self.jobs = JobService(env.factory)
        self.technical = env.qc
        self.runner = JobRunner(env.settings, env.factory, retry_delay=timedelta(0))
        services = RenderServices(
            render=env.service,
            technical=self.technical,  # type: ignore[arg-type]
            editorial=EditorialQcService(
                env.settings, env.factory, ClaudePlanner(client, env.settings), env.tools, self.jobs
            ),
            jobs=self.jobs,
        )
        self.services = services
        self.runner.register(
            JobKind.RENDER_PREVIEW, make_render_preview_handler(lambda _c: services)
        )
        self.runner.register(JobKind.RENDER_REVIEW, make_render_review_handler(lambda _c: services))
        self.runner.register(JobKind.EDITORIAL_QC, make_editorial_qc_handler(lambda _c: services))

    def jobs_by_kind(self) -> dict[str, list[Job]]:
        with self.env.factory() as session:
            rows = list(session.scalars(select(Job).order_by(Job.created_at, Job.id)))
        grouped: dict[str, list[Job]] = {}
        for row in rows:
            grouped.setdefault(row.kind.value, []).append(row)
        return grouped


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return make_settings(tmp_path, render_preset="ultrafast", render_fps=30, claude_max_images=3)


def verdict(decision: str) -> dict[str, Any]:
    issues = (
        []
        if decision == "pass"
        else [{"code": "pacing", "severity": "error", "message": "Too slow", "at_ms": None}]
    )
    return {"decision": decision, "summary": f"decision {decision}", "issues": issues}


def test_a_draft_flows_through_every_stage_to_the_human_review_queue(
    settings: Settings, media_sources: list[Path]
) -> None:
    env = build_env(settings, media_sources)
    pipeline = Pipeline(env, FakeClaudeClient(verdict("pass")))
    enqueue_render(pipeline.jobs, env.timeline_id)
    enqueue_render(pipeline.jobs, env.timeline_id)  # a double click queues nothing new

    assert pipeline.runner.run_pending() == 2

    jobs = pipeline.jobs_by_kind()
    assert {kind: [j.status for j in rows] for kind, rows in jobs.items()} == {
        "render_preview": [JobStatus.SUCCEEDED],
        "editorial_qc": [JobStatus.SUCCEEDED],
    }
    (render,) = env.rows()
    assert render.status is RenderStatus.AWAITING_HUMAN_REVIEW
    assert render.output_path == f"renders/{render.id}/final.mp4"
    report = render.qc_report
    assert report is not None
    assert sorted(report["technical"]) == ["review"]
    assert report["technical"]["review"]["status"] == "passed"
    assert report["editorial"]["result"]["decision"] == "pass"
    assert sorted(report["artifacts"]) == ["review"]
    root = env.settings.data_root
    assert not (root / "renders" / str(render.id) / "draft.mp4").exists()
    assert (root / "renders" / str(render.id) / "final.mp4").is_file()
    assert len(list((root / "renders" / str(render.id) / "storyboard").glob("*.jpg"))) == 3
    with env.factory() as session:
        assert [r.purpose for r in session.scalars(select(AiRun))] == ["editorial_qc"]
    result = jobs["editorial_qc"][0].result
    assert result is not None and result["render_status"] == "awaiting_human_review"


# ---------------------------------------------------------------------- one render per draft


def count_work(pipeline: Pipeline, monkeypatch: pytest.MonkeyPatch) -> dict[str, list[Any]]:
    """Record every FFmpeg render (`RenderService._run`) and every technical QC pass."""
    seen: dict[str, list[Any]] = {"renders": [], "technical_qc": []}
    service = pipeline.env.service
    real_run = service._run  # noqa: SLF001 - the one FFmpeg call of a render

    def run(plan: Any, work: Path) -> None:
        seen["renders"].append(plan.output.name)
        real_run(plan, work)

    monkeypatch.setattr(service, "_run", run)
    real_check = pipeline.services.technical.check

    def check(*args: Any, **kwargs: Any) -> TechnicalQcReport:
        seen["technical_qc"].append(kwargs.get("quality"))
        return real_check(*args, **kwargs)

    monkeypatch.setattr(pipeline.services.technical, "check", check)
    return seen


def test_a_draft_is_rendered_once_at_review_quality_and_checked_once(
    settings: Settings, media_sources: list[Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    env = build_env(settings, media_sources)
    pipeline = Pipeline(env, FakeClaudeClient(verdict("pass")))
    seen = count_work(pipeline, monkeypatch)
    enqueue_render(pipeline.jobs, env.timeline_id)

    assert pipeline.runner.run_once()  # the render job
    (render,) = env.rows()
    assert render.status is RenderStatus.EDITORIAL_QC
    assert render.output_path == f"renders/{render.id}/final.mp4"
    assert render.qc_report is not None
    assert sorted(render.qc_report["artifacts"]) == ["review"]
    assert sorted(render.qc_report["technical"]) == ["review"]
    assert len(seen["renders"]) == 1
    assert seen["technical_qc"] == [RenderQuality.REVIEW]

    assert pipeline.runner.run_pending() == 1  # editorial QC, nothing else
    (render,) = env.rows()
    assert render.status is RenderStatus.AWAITING_HUMAN_REVIEW
    assert {kind: [j.status for j in rows] for kind, rows in pipeline.jobs_by_kind().items()} == {
        "render_preview": [JobStatus.SUCCEEDED],
        "editorial_qc": [JobStatus.SUCCEEDED],
    }
    assert len(seen["renders"]) == 1 and len(seen["technical_qc"]) == 1
    assert not (env.settings.data_root / "renders" / str(render.id) / "draft.mp4").exists()
    with env.factory() as session:  # the render records the data it was made of (K4 autorev)
        stored = session.get(Timeline, env.timeline_id)
        assert stored is not None and render.qc_report is not None
        assert render.qc_report["rendered_data"] == timeline_fingerprint(stored.data)


def test_a_render_review_job_queued_before_the_upgrade_still_completes(
    settings: Settings, media_sources: list[Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    # The old pipeline's state between its two renders: draft.mp4 passed technical QC and the
    # `render_review` job is queued (with the old preview handler's payload and dedupe key).
    env = build_env(settings, media_sources)
    old = env.service.render(env.timeline_id, RenderQuality.PREVIEW)
    pipeline = Pipeline(env, FakeClaudeClient(verdict("pass")))
    pipeline.jobs.enqueue(
        JobKind.RENDER_REVIEW, {"timeline_id": str(env.timeline_id)}, str(env.timeline_id)
    )
    seen = count_work(pipeline, monkeypatch)

    assert pipeline.runner.run_pending() == 2  # render_review, editorial_qc

    (render,) = env.rows()
    assert render.id == old.render_id
    assert render.status is RenderStatus.AWAITING_HUMAN_REVIEW
    assert render.output_path == f"renders/{render.id}/final.mp4"
    assert render.qc_report is not None
    assert render.qc_report["technical"]["review"]["status"] == "passed"
    assert render.qc_report["editorial"]["result"]["decision"] == "pass"
    assert sorted(render.qc_report["artifacts"]) == ["preview", "review"]  # the same attempt
    assert seen["technical_qc"] == [RenderQuality.REVIEW] and len(seen["renders"]) == 1
    jobs = pipeline.jobs_by_kind()
    assert [j.status for j in jobs["render_review"]] == [JobStatus.SUCCEEDED]
    assert [j.status for j in jobs["editorial_qc"]] == [JobStatus.SUCCEEDED]


def test_a_render_row_left_in_a_preview_status_by_a_crash_is_picked_up_again(
    settings: Settings, media_sources: list[Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    # The worker died while the old pipeline rendered the preview; on restart the running
    # `render_preview` job is queued again and must finish on the same row, rendered once.
    env = build_env(settings, media_sources)
    old = env.service.render(env.timeline_id, RenderQuality.PREVIEW)
    with env.factory() as session:
        row = session.get(RenderJob, old.render_id)
        assert row is not None
        row.status = RenderStatus.RENDERING_PREVIEW
        session.commit()
    pipeline = Pipeline(env, FakeClaudeClient(verdict("pass")))
    seen = count_work(pipeline, monkeypatch)
    enqueue_render(pipeline.jobs, env.timeline_id)

    assert pipeline.runner.run_pending() == 2  # render_preview, editorial_qc

    (render,) = env.rows()
    assert render.id == old.render_id
    assert render.status is RenderStatus.AWAITING_HUMAN_REVIEW
    assert render.output_path == f"renders/{render.id}/final.mp4"
    assert render.qc_report is not None
    assert sorted(render.qc_report["artifacts"]) == ["review"]  # a new attempt: nothing old
    assert len(seen["renders"]) == 1 and seen["technical_qc"] == [RenderQuality.REVIEW]


def test_a_text_edit_during_the_render_is_never_overwritten(
    settings: Settings, media_sources: list[Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    env = build_env(settings, media_sources)
    pipeline = Pipeline(env, FakeClaudeClient(verdict("pass")))
    seen = count_work(pipeline, monkeypatch)
    counted_run = env.service._run  # noqa: SLF001

    def run_then_edit(plan: Any, work: Path) -> None:
        counted_run(plan, work)
        with env.factory() as session:  # what PATCH /timelines/{id}/text does to the render
            (row,) = session.scalars(select(RenderJob)).all()
            row.status = RenderStatus.REVISION_REQUESTED
            session.commit()

    monkeypatch.setattr(env.service, "_run", run_then_edit)
    enqueue_render(pipeline.jobs, env.timeline_id)
    pipeline.runner.run_pending()

    (render,) = env.rows()
    assert render.status is RenderStatus.REVISION_REQUESTED
    assert render.qc_report is not None
    assert render.qc_report["technical"]["review"]["status"] == "passed"  # recorded, not used
    jobs = pipeline.jobs_by_kind()
    assert list(jobs) == ["render_preview"]  # no editorial QC of a stale video
    assert jobs["render_preview"][0].status is JobStatus.SUCCEEDED
    assert len(seen["renders"]) == 1 and pipeline.client.requests == []


def test_a_failed_technical_qc_stops_the_pipeline_with_the_findings_recorded(
    settings: Settings, media_sources: list[Path]
) -> None:
    env = build_env(settings, media_sources)
    pipeline = Pipeline(env, FakeClaudeClient())

    class FailingQc:
        def check(self, *args: Any, **kwargs: Any) -> TechnicalQcReport:
            return TechnicalQcReport(
                (QcFinding("black_frames", "error", "2 black segment(s)", 4_000),)
            )

    pipeline.services.technical = FailingQc()  # type: ignore[assignment]
    enqueue_render(pipeline.jobs, env.timeline_id)
    pipeline.runner.run_pending()

    jobs = pipeline.jobs_by_kind()
    assert list(jobs) == ["render_preview"]  # nothing was queued after the failure
    assert jobs["render_preview"][0].status is JobStatus.FAILED
    assert "black_frames" in (jobs["render_preview"][0].last_error or "")
    (render,) = env.rows()
    assert render.status is RenderStatus.FAILED
    assert render.qc_report is not None
    assert render.qc_report["technical"]["review"]["findings"][0]["code"] == "black_frames"
    assert pipeline.client.requests == []  # Claude is only asked about technically clean renders


def test_a_revise_verdict_queues_one_revision_that_the_planning_handler_stamps(
    settings: Settings, media_sources: list[Path]
) -> None:
    env = build_env(settings, media_sources)
    pipeline = Pipeline(env, FakeClaudeClient(verdict("revise")))
    enqueue_render(pipeline.jobs, env.timeline_id)
    for _stage in ("render", "editorial"):  # not the revision job: no handler yet
        assert pipeline.runner.run_once()

    (render,) = env.rows()
    assert render.status is RenderStatus.REVISION_REQUESTED
    (revision,) = pipeline.jobs_by_kind()["concept_generate"]
    assert revision.status is JobStatus.QUEUED

    # the planning handler (fake planner) stamps the new draft as depth 1 of this chain
    new_id: list[uuid.UUID] = []

    class FakePlanning:
        def create_draft(self, pillar: object) -> Timeline:
            draft = make_draft(env.library.bounds, plan=PLAN, hook="Một hook mới hoàn toàn")
            new_id.append(seed_timeline(env.factory, draft))
            with env.factory() as session:
                row = session.get(Timeline, new_id[0])
                assert row is not None
                session.expunge(row)
                return row

    pipeline.runner.register(
        JobKind.CONCEPT_GENERATE,
        make_concept_generate_handler(lambda _c: FakePlanning()),  # type: ignore[arg-type,return-value]
    )
    pipeline.runner.run_pending()
    with env.factory() as session:
        stamped = session.get(Timeline, new_id[0])
        assert stamped is not None and stamped.validation_report is not None
        assert stamped.validation_report["revision_of"] == str(env.timeline_id)
        assert stamped.validation_report["revision_depth"] == 1
        assert stamped.validation_report["revision_of_render_id"] == str(render.id)
    done = pipeline.jobs_by_kind()["concept_generate"][0]
    assert done.status is JobStatus.SUCCEEDED
    assert done.result is not None and done.result["revision_depth"] == 1


def test_a_bad_payload_is_a_terminal_job_error(
    settings: Settings, media_sources: list[Path]
) -> None:
    env = build_env(settings, media_sources)
    pipeline = Pipeline(env, FakeClaudeClient())
    pipeline.jobs.enqueue(JobKind.RENDER_PREVIEW, {"timeline_id": "nope"}, "bad")
    pipeline.jobs.enqueue(JobKind.EDITORIAL_QC, {}, "bad2")
    pipeline.runner.run_pending()
    statuses = [j.status for rows in pipeline.jobs_by_kind().values() for j in rows]
    assert statuses == [JobStatus.FAILED, JobStatus.FAILED]


def test_the_worker_registers_the_render_stages(settings: Settings) -> None:
    from tests.helpers.scenes import make_factory

    runner = JobRunner(settings, make_factory(settings))
    register_handlers(runner)
    assert {JobKind.RENDER_PREVIEW, JobKind.RENDER_REVIEW, JobKind.EDITORIAL_QC} <= set(
        runner._handlers  # noqa: SLF001 - the registry is the thing under test
    )
    assert JobKind.CONCEPT_GENERATE in runner._handlers  # noqa: SLF001
    _ = JobContext  # imported for the type of the handlers used above
    _ = RenderJob


# ---------------------------------------------------------------------- exhausted retries


def render_status(env: Env) -> RenderStatus:
    (row,) = env.rows()
    return row.status


def test_a_claude_failure_that_outlasts_every_retry_still_ends_in_the_review_queue(
    settings: Settings, media_sources: list[Path]
) -> None:
    env = build_env(settings, media_sources)
    pipeline = Pipeline(env, FakeClaudeClient(*[ClaudeProcessError("crash") for _ in range(3)]))
    enqueue_render(pipeline.jobs, env.timeline_id)
    assert pipeline.runner.run_once()  # the render

    assert pipeline.runner.run_once()  # editorial QC, attempt 1: Claude crashed
    assert render_status(env) is RenderStatus.EDITORIAL_QC  # a retry is still coming
    assert pipeline.runner.run_once()  # attempt 2
    assert render_status(env) is RenderStatus.EDITORIAL_QC
    assert pipeline.runner.run_once()  # attempt 3 = the last: a person takes over

    (render,) = env.rows()
    assert render.status is RenderStatus.AWAITING_HUMAN_REVIEW
    assert render.qc_report is not None
    assert any(w.startswith("editorial_qc_unavailable") for w in render.qc_report["warnings"])
    editorial = render.qc_report["editorial"]
    assert editorial["result"]["decision"] == "human_review"
    assert "retries exhausted" in editorial["disposition"]["warning"]
    (job,) = pipeline.jobs_by_kind()["editorial_qc"]
    assert job.status is JobStatus.SUCCEEDED and job.attempt == 3
    assert not pipeline.runner.run_once()  # nothing left to retry


def test_a_transient_render_error_that_outlasts_every_retry_fails_the_render(
    settings: Settings, media_sources: list[Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    env = build_env(settings, media_sources)
    pipeline = Pipeline(env, FakeClaudeClient())

    def timeout(*args: object, **kwargs: object) -> None:
        raise MediaToolTimeoutError("ffmpeg timed out after 900s")

    monkeypatch.setattr(env.service, "_run", timeout)
    enqueue_render(pipeline.jobs, env.timeline_id)
    assert pipeline.runner.run_once()
    assert render_status(env) is RenderStatus.RENDERING_REVIEW
    assert pipeline.runner.run_once()
    assert render_status(env) is RenderStatus.RENDERING_REVIEW
    assert pipeline.runner.run_once()  # the third and last run

    (render,) = env.rows()
    assert render.status is RenderStatus.FAILED
    assert render.last_error and "retries exhausted" in render.last_error
    (job,) = pipeline.jobs_by_kind()["render_preview"]
    assert job.status is JobStatus.FAILED and job.attempt == 3


def test_a_direct_review_re_render_is_judged_again_not_stuck_on_the_old_verdict(
    settings: Settings, media_sources: list[Path]
) -> None:
    env = build_env(settings, media_sources)
    pipeline = Pipeline(env, FakeClaudeClient(verdict("pass"), verdict("pass")))
    enqueue_render(pipeline.jobs, env.timeline_id)
    pipeline.runner.run_pending()
    assert render_status(env) is RenderStatus.AWAITING_HUMAN_REVIEW
    assert len(pipeline.client.requests) == 1

    pipeline.jobs.enqueue(JobKind.RENDER_REVIEW, {"timeline_id": str(env.timeline_id)}, "again")
    pipeline.runner.run_pending()

    (render,) = env.rows()
    assert render.status is RenderStatus.AWAITING_HUMAN_REVIEW
    assert len(pipeline.client.requests) == 2  # the new final.mp4 was checked again
    assert (
        render.qc_report is not None
        and render.qc_report["editorial"]["result"]["decision"] == "pass"
    )
    assert pipeline.client.remaining == 0


def _editorial_job(pipeline: Pipeline) -> Job:
    (job,) = pipeline.jobs_by_kind()["editorial_qc"]
    return job


def _make_due(env: Env, job_id: uuid.UUID, *, waiting_since: timedelta | None = None) -> None:
    from sqlalchemy import update

    from vian_studio.jobs.runner import WAIT_RESULT_KEY
    from vian_studio.models.base import utcnow

    values: dict[str, Any] = {"run_after": utcnow() - timedelta(seconds=1)}
    if waiting_since is not None:
        started = (utcnow() - waiting_since).isoformat()
        values["result"] = {
            WAIT_RESULT_KEY: {"started_at": started, "retry_at": started, "reason": "x"}
        }
    with env.factory() as session:
        session.execute(update(Job).where(Job.id == job_id).values(**values))
        session.commit()


def test_a_usage_limit_at_editorial_qc_waits_and_then_continues(
    settings: Settings, media_sources: list[Path]
) -> None:
    env = build_env(settings, media_sources)
    limits = [ClaudeUsageLimitError("limit") for _ in range(4)]
    pipeline = Pipeline(env, FakeClaudeClient(*limits, verdict("pass")))
    enqueue_render(pipeline.jobs, env.timeline_id)
    assert pipeline.runner.run_once()  # the render

    for _ in range(4):  # more limits than attempts: none of them is used up
        assert pipeline.runner.run_once()
        job = _editorial_job(pipeline)
        assert (job.status, job.attempt) == (JobStatus.QUEUED, 0)
        assert (job.last_error or "").startswith("Tài khoản Claude đã hết lượt dùng.")
        assert render_status(env) is RenderStatus.EDITORIAL_QC
        _make_due(env, job.id)

    assert pipeline.runner.run_once()  # Claude is back
    assert _editorial_job(pipeline).status is JobStatus.SUCCEEDED
    (render,) = env.rows()
    assert render.status is RenderStatus.AWAITING_HUMAN_REVIEW
    assert render.qc_report is not None
    assert render.qc_report["editorial"]["result"]["decision"] == "pass"


def test_a_claude_wait_past_the_maximum_still_ends_in_the_review_queue(
    settings: Settings, media_sources: list[Path]
) -> None:
    env = build_env(settings, media_sources)
    pipeline = Pipeline(env, FakeClaudeClient(*[ClaudeUsageLimitError("limit") for _ in range(2)]))
    enqueue_render(pipeline.jobs, env.timeline_id)
    assert pipeline.runner.run_once()  # the render
    assert pipeline.runner.run_once()  # editorial QC: usage limit -> waits
    job = _editorial_job(pipeline)
    _make_due(env, job.id, waiting_since=timedelta(hours=25))

    assert pipeline.runner.run_once()  # the last chance: a person takes over
    (render,) = env.rows()
    assert render.status is RenderStatus.AWAITING_HUMAN_REVIEW
    assert render.qc_report is not None
    assert any(w.startswith("editorial_qc_unavailable") for w in render.qc_report["warnings"])


def test_a_usage_limit_on_the_last_attempt_waits_instead_of_skipping_editorial_qc(
    settings: Settings, media_sources: list[Path]
) -> None:
    # Two ordinary failures used up the retries; the third run hits a usage limit. A wait uses
    # no attempt, so the draft waits for Claude instead of reaching a person unchecked.
    env = build_env(settings, media_sources)
    client = FakeClaudeClient(
        ClaudeProcessError("crash"),
        ClaudeProcessError("crash"),
        ClaudeUsageLimitError("limit"),
        verdict("pass"),
    )
    pipeline = Pipeline(env, client)
    enqueue_render(pipeline.jobs, env.timeline_id)
    assert pipeline.runner.run_once()  # the render
    assert pipeline.runner.run_once() and pipeline.runner.run_once()  # two crashes
    assert pipeline.runner.run_once()  # last attempt: usage limit
    job = _editorial_job(pipeline)
    assert job.status is JobStatus.QUEUED
    assert (job.last_error or "").startswith("Tài khoản Claude đã hết lượt dùng.")
    assert render_status(env) is RenderStatus.EDITORIAL_QC
    _make_due(env, job.id)

    assert pipeline.runner.run_once()  # Claude is back
    (render,) = env.rows()
    assert render.status is RenderStatus.AWAITING_HUMAN_REVIEW
    assert render.qc_report is not None
    assert render.qc_report["editorial"]["result"]["decision"] == "pass"
    assert not any(w.startswith("editorial_qc_unavailable") for w in render.qc_report["warnings"])
