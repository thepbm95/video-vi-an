"""Job handlers that run a draft through the render pipeline (Spec §8.4 steps 8-10, §14).

    render_preview -> technical QC -> editorial_qc -> awaiting_human_review

Each stage is its own job so a crash or a Claude usage limit only repeats that stage:
- `render_preview` (payload `{"timeline_id", "voiceover_audio"?}`; the kind keeps its old name
  because it is stored in `jobs.kind`): starts a new attempt and renders the draft ONCE, at
  review quality (1080x1920 `final.mp4`), then technical QC; a pass moves the render to
  `editorial_qc` and queues `editorial_qc`;
- `render_review`: nothing queues it any more. It finishes a job queued by the old two-render
  pipeline (after its low-resolution preview passed): the same review render and QC, keeping
  the attempt the preview started;
- `editorial_qc` (payload `{"render_id"}`): Claude's verdict and its outcome (`qc/editorial.py`).
A failed technical QC marks the render `failed` with the findings in `qc_report["technical"]` and
fails the job (terminal: the same file would fail again). Start a draft with `enqueue_render`;
the first job has `dedupe_key=<timeline id>`, so a double click queues it once.
"""

import logging
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session, sessionmaker

from vian_studio.ai.factory import build_provider, settings_with_ai_provider
from vian_studio.brand.evidence import EvidenceResolver
from vian_studio.config import Settings
from vian_studio.domain.enums import JobKind, RenderStatus
from vian_studio.domain.errors import IntelligenceDependencyError
from vian_studio.intelligence.protocols import Transcriber, Transcript
from vian_studio.intelligence.transcriber import build_transcriber
from vian_studio.jobs.runner import sanitize_error, wait_deadline_passed
from vian_studio.jobs.schemas import JobContext, JobError, JobHandler
from vian_studio.jobs.service import JobService
from vian_studio.media.ffmpeg import MediaToolNotFoundError, resolve_tools
from vian_studio.models import Job, RenderJob
from vian_studio.models.base import utcnow
from vian_studio.planning.service import ClaudePlanner
from vian_studio.qc.editorial import EditorialQcService
from vian_studio.qc.technical import (
    TechnicalQcReport,
    TechnicalQcService,
    VoiceoverExpectation,
)
from vian_studio.rendering.filtergraph import RenderQuality
from vian_studio.rendering.service import RenderArtifact, RenderService
from vian_studio.rendering.validator import TimelineValidator
from vian_studio.speech.qc import PronunciationQc
from vian_studio.speech.service import build_tts_service

logger = logging.getLogger(__name__)


class TechnicalQcFailedError(JobError):
    """The render did not pass technical QC; the findings are in the render's `qc_report`."""


@dataclass
class RenderServices:
    render: RenderService
    technical: TechnicalQcService
    editorial: EditorialQcService
    jobs: JobService


ServicesBuilder = Callable[[JobContext], RenderServices]


# Models that could not be built in this process (missing `ml` extra, offline, CUDA), by
# (model, device, compute type). A later job does not retry them: each retry would re-import or
# re-download for nothing and re-record the same skip. A restart tries again.
_BUILD_FAILURES: dict[tuple[str, str, str], IntelligenceDependencyError] = {}


class LazyTranscriber:
    """Builds the real transcriber on its first `transcribe` call.

    Faster-Whisper (`medium`) loads more than 1 GB, so it must not be built by every render,
    editorial-QC or voice-over-preview job, most of which never compare a voice-over. When the
    model cannot be built the failure surfaces as `IntelligenceDependencyError`, is remembered
    (`available` turns False, nothing is rebuilt) and the pronunciation QC records it as
    skipped."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._inner: Transcriber | None = None
        self._key = (settings.whisper_model, settings.whisper_device, settings.whisper_compute_type)
        self.model_id = f"lazy/{settings.whisper_model}"

    @property
    def available(self) -> bool:
        """False once building the model has failed in this process."""
        return self._key not in _BUILD_FAILURES

    def _resolve(self) -> Transcriber:
        if self._inner is not None:
            return self._inner
        known = _BUILD_FAILURES.get(self._key)
        if known is not None:
            raise IntelligenceDependencyError(str(known)) from None
        try:
            inner = build_transcriber(self._settings)
            if inner is None:
                raise IntelligenceDependencyError("no transcriber is configured")
        except IntelligenceDependencyError as exc:
            _BUILD_FAILURES[self._key] = exc
            raise
        except Exception as exc:  # model download, CUDA: never fail the render
            failure = IntelligenceDependencyError(f"transcriber unavailable ({type(exc).__name__})")
            failure.__cause__ = exc
            _BUILD_FAILURES[self._key] = failure
            raise failure from exc
        self._inner = inner
        self.model_id = inner.model_id
        return inner

    def transcribe(self, audio: Path, language: str = "vi") -> Transcript:
        return self._resolve().transcribe(audio, language)


def _optional_transcriber(settings: Settings) -> Transcriber | None:
    """A lazy transcriber, or None when it is switched off (the pronunciation check is then
    recorded as skipped, never an error). Nothing heavy is built here."""
    if settings.transcriber_provider == "none":
        return None
    return LazyTranscriber(settings)


def build_render_services(ctx: JobContext) -> RenderServices:
    """Default wiring: the real FFmpeg tools, the voice-over service, the configured AI provider."""
    settings, factory = ctx.settings, ctx.session_factory
    try:
        tools = resolve_tools(settings)
        tts = build_tts_service(settings, factory)
    except MediaToolNotFoundError as exc:
        raise JobError(sanitize_error(str(exc))) from exc
    validator = TimelineValidator(settings, factory, EvidenceResolver(settings, factory))
    jobs = JobService(factory)
    pronunciation = PronunciationQc(settings, factory, _optional_transcriber(settings), tts.guard)
    return RenderServices(
        render=RenderService(
            settings, factory, validator, tools, tts=tts, pronunciation=pronunciation
        ),
        technical=TechnicalQcService(settings, tools),
        editorial=EditorialQcService(
            settings,
            factory,
            ClaudePlanner(
                build_provider(settings_with_ai_provider(settings, factory), role="qc"), settings
            ),
            tools,
            jobs,
        ),
        jobs=jobs,
    )


def render_job_spec(
    timeline_id: uuid.UUID, *, voiceover_audio: str | None = None
) -> tuple[JobKind, dict[str, Any], str]:
    """(kind, payload, dedupe key) of the first render job of a timeline."""
    payload: dict[str, Any] = {"timeline_id": str(timeline_id)}
    if voiceover_audio:
        payload["voiceover_audio"] = voiceover_audio
    return JobKind.RENDER_PREVIEW, payload, str(timeline_id)


def enqueue_render(
    jobs: JobService, timeline_id: uuid.UUID, *, voiceover_audio: str | None = None
) -> Job:
    """Queue the render pipeline of a timeline (queued once per timeline). `voiceover_audio` is
    the uploaded recording, a path inside the data root, for the manual voice-over provider."""
    kind, payload, key = render_job_spec(timeline_id, voiceover_audio=voiceover_audio)
    return jobs.enqueue(kind, payload, dedupe_key=key)


def _load(ctx: JobContext) -> tuple[dict[str, Any], bool]:
    """The job payload and whether this run is the job's last attempt (no retry follows): its
    attempts are used up, or it has waited for Claude as long as it may (`job_max_wait_hours`)."""
    with ctx.session_factory() as session:
        job = session.get(Job, ctx.job_id)
        if job is None:
            raise JobError(f"job {ctx.job_id} disappeared")
        final = ctx.attempt >= job.max_attempts or wait_deadline_passed(job, ctx.settings)
        return dict(job.payload or {}), final


def _wait_expired(ctx: JobContext) -> bool:
    """The job has waited for Claude as long as it may (`job_max_wait_hours`): this run is its
    last chance, even for a usage limit or an account switch."""
    with ctx.session_factory() as session:
        job = session.get(Job, ctx.job_id)
        return job is not None and wait_deadline_passed(job, ctx.settings)


def _uuid(payload: dict[str, Any], key: str) -> uuid.UUID:
    try:
        return uuid.UUID(str(payload[key]))
    except (KeyError, ValueError) as exc:
        raise JobError(f"the job payload needs a valid {key}") from exc


def _recording(payload: dict[str, Any]) -> Path | None:
    raw = payload.get("voiceover_audio")
    return Path(str(raw)) if raw else None


def _expectation(artifact: RenderArtifact) -> VoiceoverExpectation | None:
    use = artifact.voiceover
    if use is None:
        return None
    return VoiceoverExpectation(use.start_ms, use.duration_ms, use.max_duration_ms)


def _record_technical(
    factory: sessionmaker[Session],
    artifact: RenderArtifact,
    report: TechnicalQcReport,
    *,
    next_status: RenderStatus,
) -> bool:
    """Store the report; moves render to next_status ONLY if status is not REVISION_REQUESTED.
    Returns True if advanced to next_status, False if halted (revision requested).
    """
    advanced = False
    with factory() as session:
        row = session.get(RenderJob, artifact.render_id)
        if row is None:
            raise JobError(f"render {artifact.render_id} disappeared")
        previous = dict(row.qc_report or {})
        technical = {**previous.get("technical", {}), artifact.quality.value: report.to_json()}
        row.qc_report = {**previous, "technical": technical}
        row.status_changed_at = utcnow()
        if not report.passed:
            if row.status is not RenderStatus.REVISION_REQUESTED:
                row.status = RenderStatus.FAILED
                row.last_error = sanitize_error(f"technical QC failed: {report.summary()}")
            session.commit()
            raise TechnicalQcFailedError(
                sanitize_error(
                    f"{artifact.quality.value} render failed technical QC: {report.summary()}"
                )
            )
        if row.status is RenderStatus.REVISION_REQUESTED:
            # Stale run: text was edited while rendering; do NOT overwrite REVISION_REQUESTED!
            advanced = False
        else:
            row.status = next_status
            row.last_error = None
            advanced = True
        session.commit()
    return advanced


def _technical(
    services: RenderServices, artifact: RenderArtifact, timeline_id: uuid.UUID
) -> TechnicalQcReport:
    draft = services.render.timeline_draft(timeline_id)
    return services.technical.check(
        artifact.path,
        draft.timeline,
        quality=artifact.quality,
        voiceover=_expectation(artifact),
        expected_duration_ms=artifact.expected_duration_ms,
        end_card_ms=artifact.end_card_ms,
    )


def _render_review(ctx: JobContext, build: ServicesBuilder, *, new_attempt: bool) -> dict[str, Any]:
    """The review render of a draft and its technical QC; a pass queues editorial QC."""
    payload, final = _load(ctx)
    timeline_id = _uuid(payload, "timeline_id")
    services = build(ctx)
    artifact = services.render.render(
        timeline_id,
        RenderQuality.REVIEW,
        voiceover_audio=_recording(payload),
        final_attempt=final,
        new_attempt=new_attempt,
    )
    report = _technical(services, artifact, timeline_id)
    advanced = _record_technical(
        ctx.session_factory, artifact, report, next_status=RenderStatus.EDITORIAL_QC
    )
    if advanced:
        services.jobs.enqueue(
            JobKind.EDITORIAL_QC,
            {"render_id": str(artifact.render_id)},
            dedupe_key=str(artifact.render_id),
        )
    return {
        "render_id": str(artifact.render_id),
        "review": artifact.relative_path,
        "warnings": list(artifact.warnings),
    }


def make_render_preview_handler(build: ServicesBuilder = build_render_services) -> JobHandler:
    """`render_preview`: the first job of the pipeline, so every run starts a new attempt."""

    def handle_render_preview(ctx: JobContext) -> dict[str, Any]:
        return _render_review(ctx, build, new_attempt=True)

    return handle_render_preview


def make_render_review_handler(build: ServicesBuilder = build_render_services) -> JobHandler:
    """`render_review`: only jobs queued before the one-render pipeline (see the module doc)."""

    def handle_render_review(ctx: JobContext) -> dict[str, Any]:
        return _render_review(ctx, build, new_attempt=False)

    return handle_render_review


def make_editorial_qc_handler(build: ServicesBuilder = build_render_services) -> JobHandler:
    def handle_editorial_qc(ctx: JobContext) -> dict[str, Any]:
        payload, final = _load(ctx)
        render_id = _uuid(payload, "render_id")
        services = build(ctx)
        result = services.editorial.check(
            render_id, final_attempt=final, wait_expired=_wait_expired(ctx)
        )
        with ctx.session_factory() as session:
            row = session.get(RenderJob, render_id)
            status = row.status.value if row is not None else None
        return {"render_id": str(render_id), "decision": result.decision, "render_status": status}

    return handle_editorial_qc
