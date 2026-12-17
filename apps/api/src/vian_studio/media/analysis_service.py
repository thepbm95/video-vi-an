"""Analyze one source into reusable scenes: probe, proxy, shots, keyframes, quality (Spec §8.3).

Status mapping (`source_videos.import_status`):
- `downloaded` -> `analyzing` when a run starts (so syncs stop re-queueing the source);
- `analyzing` -> `indexed` when the scene index (scenes + keyframes + quality) is written and at
  least one scene is accepted. Later stages (embeddings, eligibility) build on `indexed`;
- -> `blocked` when the media is corrupt/undecodable or every scene is blocked by quality
  (the source file is kept; `last_error` holds a sanitized reason);
- -> `failed` (by the job handler) for tool/IO problems once retries are exhausted.

Scene replacement policy, per source, keyed by `(start_ms, end_ms)`:
- a detected span that already has a row reuses that row (same id, same keyframe directory) and
  is overwritten with the current `analysis_version`, keyframes and scores, so a rerun with the
  same version creates no duplicates;
- an existing row whose span was not detected again is deleted (with its tags, embedding rows
  and `scenes/<id>/` keyframes) unless `scene_usage` references it; a referenced row is kept,
  marked `blocked` with `superseded_by=<version>` in `quality_scores`, and never deleted.

Derived files only: `proxies/<source_id>/analysis.mp4` and `scenes/<scene_id>/keyframe_0N.webp`
(data_root-relative POSIX paths in the DB). The source file is only ever read.
"""

import io
import logging
import os
import shutil
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from PIL import Image
from sqlalchemy import delete, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from vian_studio.config import Settings, resolve_under_data_root
from vian_studio.domain.enums import (
    EmbeddingEntityType,
    JobKind,
    SourcePlatform,
    SourceQuality,
    SourceStatus,
)
from vian_studio.domain.errors import (
    InvalidMediaError,
    NotFoundError,
    UnsafePathError,
    VianError,
)
from vian_studio.intelligence.indexing import (
    INDEX_JOB_PRIORITY,
    index_dedupe_key,
    index_unavailable_reason,
)
from vian_studio.jobs.runner import sanitize_error
from vian_studio.jobs.schemas import JobContext, JobError, JobHandler, RetryableJobError
from vian_studio.jobs.service import JobService
from vian_studio.media.ffmpeg import (
    PROXY_FPS,
    FfmpegTools,
    MediaCommandError,
    MediaToolNotFoundError,
    MediaToolTimeoutError,
    build_proxy,
    extract_frame_png,
    resolve_tools,
    sanitize_output,
)
from vian_studio.media.probe import MediaInfo, MediaProbe
from vian_studio.media.quality import QualityAnalyzer, QualityScores
from vian_studio.media.scene_detector import SceneDetector, SceneSpan
from vian_studio.models import Embedding, Job, Scene, SceneUsage, SourceVideo
from vian_studio.rendering.edge_black import (
    EDGE_DARK_KEY,
    EdgeDark,
    edge_dark_meta,
    measure_edge_dark,
)
from vian_studio.repositories import SceneRepository, SourceVideoRepository

logger = logging.getLogger(__name__)

ANALYSIS_VERSION = "media-v1"
# Spec §15.2: a platform copy is usable when its short side reaches this many pixels.
PLATFORM_OK_MIN_SHORT_SIDE = 720
# The analysis proxy must match the source video length within min(max(0.5 s, 3 %), 2 s).
PROXY_DURATION_TOLERANCE_MS = 500
PROXY_DURATION_TOLERANCE_RATIO = 0.03
PROXY_DURATION_TOLERANCE_CAP_MS = 2000
KEYFRAME_COUNT = 3
KEYFRAME_MARGIN_MS = 250
WEBP_QUALITY = 90
REASON_SUPERSEDED = "superseded"
ENQUEUE_ATTEMPTS = 3
ENQUEUE_BACKOFF_S = 0.1
# Stable scene ids per (source, span): reruns write to the same keyframe directory.
_SCENE_NAMESPACE = uuid.UUID("9b1f7c2e-4d0a-4f5e-9a51-6f3c8e2d7b10")


@dataclass(frozen=True)
class AnalysisResult:
    source_id: uuid.UUID
    analysis_version: str
    status: SourceStatus
    proxy_path: str
    scene_count: int
    accepted: int
    blocked: int
    superseded: int
    deleted: int

    def to_payload(self) -> dict[str, Any]:
        return {
            "source_id": str(self.source_id),
            "analysis_version": self.analysis_version,
            "status": self.status.value,
            "proxy_path": self.proxy_path,
            "scene_count": self.scene_count,
            "accepted": self.accepted,
            "blocked": self.blocked,
            "superseded": self.superseded,
            "deleted": self.deleted,
        }


@dataclass(frozen=True)
class _AnalyzedScene:
    span: SceneSpan
    scene_id: uuid.UUID
    keyframes: list[str]
    scores: QualityScores


def keyframe_times(span: SceneSpan, fps: float = PROXY_FPS) -> list[int]:
    """First/middle/last sample times, kept strictly inside the span."""
    frame_ms = 1000.0 / fps if fps > 0 else 40.0
    margin = min(span.duration_ms * 0.1, KEYFRAME_MARGIN_MS)
    first = span.start_ms + margin
    middle = span.start_ms + span.duration_ms / 2
    last = max(span.end_ms - max(margin, frame_ms), first)
    return [round(first), round(middle), round(last)]


def source_quality_for(platform: SourcePlatform, info: MediaInfo) -> SourceQuality:
    if platform is SourcePlatform.MANUAL:
        return SourceQuality.ORIGINAL
    short_side = min(info.display_width, info.display_height)
    if short_side >= PLATFORM_OK_MIN_SHORT_SIDE:
        return SourceQuality.PLATFORM_OK
    return SourceQuality.PLATFORM_LOW


def check_proxy_duration(name: str, source: MediaInfo, proxy: MediaInfo) -> None:
    """Refuse to index a proxy that does not cover the whole source video.

    Skipped (with a log line) when the source video duration is unknown even after the packet
    scan in `MediaProbe`; the container duration is never used as a stand-in.
    """
    expected = source.video_duration_ms
    if expected is None:
        logger.info("%s: source video duration unknown; proxy duration check skipped", name)
        return
    actual = proxy.video_duration_ms or proxy.duration_ms
    tolerance = min(
        max(PROXY_DURATION_TOLERANCE_MS, expected * PROXY_DURATION_TOLERANCE_RATIO),
        PROXY_DURATION_TOLERANCE_CAP_MS,
    )
    if abs(actual - expected) > tolerance:
        raise InvalidMediaError(
            f"{name}: proxy duration {actual} ms does not match source video {expected} ms"
        )


def store_edge_dark(factory: sessionmaker[Session], source_id: uuid.UUID, dark: EdgeDark) -> None:
    """Record `dark` in `extracted_meta["edge_dark"]` (a new dict: JSON columns are not tracked)."""
    with factory() as session:
        row = session.get(SourceVideo, source_id)
        if row is None:
            return
        row.extracted_meta = {**(row.extracted_meta or {}), EDGE_DARK_KEY: edge_dark_meta(dark)}
        session.commit()


class MediaAnalysisService:
    def __init__(
        self,
        settings: Settings,
        factory: sessionmaker[Session],
        *,
        tools: FfmpegTools | None = None,
        probe: MediaProbe | None = None,
        detector: SceneDetector | None = None,
        quality: QualityAnalyzer | None = None,
        analysis_version: str = ANALYSIS_VERSION,
    ) -> None:
        self.settings = settings
        self.factory = factory
        self.tools = tools or resolve_tools(settings)
        self.probe = probe or MediaProbe(self.tools)
        self.detector = detector or SceneDetector.from_settings(settings)
        self.quality = quality or QualityAnalyzer()
        self.analysis_version = analysis_version

    # ------------------------------------------------------------------ public

    def analyze_source(self, source_id: uuid.UUID) -> AnalysisResult:
        """Analyze `source_id` end to end. Corrupt media -> source `blocked` + InvalidMediaError."""
        source_path, platform, known_ids, was_blocked = self._begin(source_id)
        proxy_rel = f"proxies/{source_id}/analysis.mp4"
        try:
            info = self.probe.probe(source_path)
            self._note_edge_dark(source_id, source_path, info)
            proxy = resolve_under_data_root(proxy_rel, settings=self.settings)
            try:
                build_proxy(
                    self.tools,
                    source_path,
                    proxy,
                    has_audio=info.has_audio,
                    duration_ms=info.video_duration_ms,
                )
            except MediaCommandError as exc:
                raise InvalidMediaError(f"{source_path.name}: cannot decode: {exc.output}") from exc
            check_proxy_duration(source_path.name, info, self.probe.probe(proxy))
            spans = sorted(self.detector.detect(proxy))
            analyzed = [
                self._analyze_scene(proxy, span, known_ids.get((span.start_ms, span.end_ms)))
                for span in spans
            ]
        except InvalidMediaError as exc:
            reason = sanitize_output(str(exc), (source_path,))
            self.mark_status(source_id, SourceStatus.BLOCKED, error=reason)
            raise
        return self._persist(
            source_id, platform, info, proxy_rel, analyzed, keep_blocked=was_blocked
        )

    def mark_status(
        self, source_id: uuid.UUID, status: SourceStatus, *, error: str | None = None
    ) -> None:
        with self.factory() as session:
            SourceVideoRepository(session).update_status(
                source_id, status, error=sanitize_error(error) if error else None
            )
            session.commit()

    # ------------------------------------------------------------------ steps

    def _note_edge_dark(self, source_id: uuid.UUID, path: Path, info: MediaInfo) -> None:
        """Record the source's dark runs at its edges for the planner (no ffmpeg there). Best
        effort: a failed measure records nothing and never fails the analysis."""
        try:
            dark = measure_edge_dark(
                self.tools.ffmpeg, path, info.video_duration_ms or info.duration_ms
            )
            if dark is not None:
                store_edge_dark(self.factory, source_id, dark)
        except (VianError, OSError, SQLAlchemyError):
            logger.warning("edge dark of source %s not recorded", source_id, exc_info=True)

    def _begin(
        self, source_id: uuid.UUID
    ) -> tuple[Path, SourcePlatform, dict[tuple[int, int], uuid.UUID], bool]:
        """Move the source to `analyzing`; return its path, platform, existing scene ids and
        whether it was `blocked` (that status is kept: re-analysis never lifts it)."""
        with self.factory() as session:
            repo = SourceVideoRepository(session)
            source = repo.require(source_id)
            platform, relative = source.platform, source.file_path
            known = {
                (scene.start_ms, scene.end_ms): scene.id
                for scene in SceneRepository(session).list_for_source(source_id)
            }
            if relative is None:
                repo.update_status(source_id, SourceStatus.BLOCKED, error="source has no file")
                session.commit()
                raise InvalidMediaError("source has no stored file")
            was_blocked = source.import_status is SourceStatus.BLOCKED
            if not was_blocked:
                repo.update_status(source_id, SourceStatus.ANALYZING)
            session.commit()
        try:
            path = resolve_under_data_root(relative, settings=self.settings)
        except UnsafePathError as exc:
            self.mark_status(source_id, SourceStatus.BLOCKED, error="source path escapes data root")
            raise InvalidMediaError("source path escapes data root") from exc
        return path, platform, known, was_blocked

    def _analyze_scene(
        self, proxy: Path, span: SceneSpan, existing_id: uuid.UUID | None
    ) -> _AnalyzedScene:
        scene_id = existing_id or uuid.uuid5(
            _SCENE_NAMESPACE, f"{proxy.parent.name}:{span.start_ms}:{span.end_ms}"
        )
        directory_rel = f"scenes/{scene_id}"
        directory = resolve_under_data_root(directory_rel, settings=self.settings)
        directory.mkdir(parents=True, exist_ok=True)
        targets: list[Path] = []
        written: list[str] = []
        for index, at_ms in enumerate(keyframe_times(span), start=1):
            name = f"keyframe_{index:02d}.webp"
            target = directory / name
            targets.append(target)
            if self._write_keyframe(proxy, at_ms, target):
                written.append(f"{directory_rel}/{name}")
        return _AnalyzedScene(span, scene_id, written, self.quality.score(span, targets))

    def _write_keyframe(self, proxy: Path, at_ms: int, target: Path) -> bool:
        """Extract one frame to `target` (WebP, atomic). False when the frame is undecodable."""
        try:
            png = extract_frame_png(self.tools, proxy, at_ms)
        except MediaCommandError as exc:
            logger.warning("keyframe at %d ms of %s failed: %s", at_ms, proxy.name, exc.output)
            target.unlink(missing_ok=True)
            return False
        if not png:
            target.unlink(missing_ok=True)
            return False
        try:
            image = Image.open(io.BytesIO(png))
            image.load()
        except (OSError, ValueError):  # undecodable frame data
            target.unlink(missing_ok=True)
            return False
        temp = target.with_name(f".{target.stem}.{uuid.uuid4().hex}.tmp.webp")
        try:
            with image:  # disk errors here are transient and propagate (retry)
                image.convert("RGB").save(temp, format="WEBP", quality=WEBP_QUALITY)
            os.replace(temp, target)
        finally:
            temp.unlink(missing_ok=True)
        return True

    def _persist(
        self,
        source_id: uuid.UUID,
        platform: SourcePlatform,
        info: MediaInfo,
        proxy_rel: str,
        analyzed: list[_AnalyzedScene],
        *,
        keep_blocked: bool = False,
    ) -> AnalysisResult:
        removed_dirs: list[str] = []
        with self.factory() as session:
            existing = {
                (scene.start_ms, scene.end_ms): scene
                for scene in SceneRepository(session).list_for_source(source_id)
            }
            for item in analyzed:
                scene = existing.pop((item.span.start_ms, item.span.end_ms), None)
                if scene is None:
                    scene = Scene(
                        id=item.scene_id,
                        source_video_id=source_id,
                        start_ms=item.span.start_ms,
                        end_ms=item.span.end_ms,
                    )
                    session.add(scene)
                scene.keyframes = item.keyframes
                scene.quality_scores = {**item.scores.to_json(), "detector": item.span.detector}
                scene.analysis_version = self.analysis_version

            superseded, deleted = self._retire(session, list(existing.values()), removed_dirs)

            repo = SourceVideoRepository(session)
            source = repo.require(source_id)
            if source.duration_ms is None:
                # Display-only metadata: the container fallback is never used by
                # `check_proxy_duration`, which only trusts the video stream duration.
                source.duration_ms = info.video_duration_ms or info.duration_ms
            source.source_quality = source_quality_for(platform, info)
            accepted = sum(1 for item in analyzed if not item.scores.blocked)
            if accepted:
                status, error = SourceStatus.INDEXED, None
            else:
                reasons = sorted({r for item in analyzed for r in item.scores.reasons})
                status = SourceStatus.BLOCKED
                error = f"all scenes blocked by quality: {', '.join(reasons) or 'none detected'}"
            if keep_blocked:
                status = SourceStatus.BLOCKED  # blocked for duplicate/quality/manual reasons
            else:
                repo.update_status(source_id, status, error=error)
            session.commit()

        for relative in removed_dirs:
            shutil.rmtree(resolve_under_data_root(relative, settings=self.settings), True)
        return AnalysisResult(
            source_id=source_id,
            analysis_version=self.analysis_version,
            status=status,
            proxy_path=proxy_rel,
            scene_count=len(analyzed),
            accepted=accepted,
            blocked=len(analyzed) - accepted,
            superseded=superseded,
            deleted=deleted,
        )

    def _retire(
        self, session: Session, stale: list[Scene], removed_dirs: list[str]
    ) -> tuple[int, int]:
        """Delete stale unused scenes; keep used ones marked superseded. Returns (kept, deleted)."""
        if not stale:
            return 0, 0
        used = set(
            session.scalars(
                select(SceneUsage.scene_id)
                .where(SceneUsage.scene_id.in_([scene.id for scene in stale]))
                .distinct()
            )
        )
        superseded = deleted = 0
        for scene in stale:
            if scene.id in used:
                scores = dict(scene.quality_scores or {})
                reasons = list(scores.get("reasons") or [])
                if REASON_SUPERSEDED not in reasons:
                    reasons.append(REASON_SUPERSEDED)
                scores.update(blocked=True, reasons=reasons, superseded_by=self.analysis_version)
                scene.quality_scores = scores
                superseded += 1
                continue
            session.execute(
                delete(Embedding).where(
                    Embedding.entity_id == scene.id,
                    Embedding.entity_type.in_(
                        [EmbeddingEntityType.SCENE, EmbeddingEntityType.KEYFRAME]
                    ),
                )
            )
            session.delete(scene)
            removed_dirs.append(f"scenes/{scene.id}")
            deleted += 1
        session.flush()
        return superseded, deleted


# ---------------------------------------------------------------------- job handler


def make_source_analyze_handler(
    index_unavailable: Callable[[Settings], str | None] = index_unavailable_reason,
) -> JobHandler:
    """`JobKind.SOURCE_ANALYZE` handler factory. Payload: `{"source_id": "<uuid>"}`.

    Corrupt media -> terminal `JobError` (source already `blocked`). Timeouts and `OSError`
    -> `RetryableJobError`; the source keeps `analyzing` with `last_error` while a retry is
    pending and becomes `failed` on the final attempt. Missing ffmpeg -> `failed`, terminal.

    On success with status `indexed` it chains `source_index` (`enqueue_index_job`), unless
    `index_unavailable(settings)` gives a reason (e.g. the `ml` extra is not installed): then
    it only logs a note and records `index_skipped`, so no failing index jobs pile up.
    """

    def handle_source_analyze(ctx: JobContext) -> dict[str, Any]:
        with ctx.session_factory() as session:
            job = session.get(Job, ctx.job_id)
            if job is None:
                raise JobError(f"job {ctx.job_id} disappeared")
            payload, max_attempts = dict(job.payload or {}), job.max_attempts
        try:
            source_id = uuid.UUID(str(payload["source_id"]))
        except (KeyError, ValueError) as exc:
            raise JobError("source_analyze payload needs a valid source_id") from exc

        try:
            service = MediaAnalysisService(ctx.settings, ctx.session_factory)
            result = service.analyze_source(source_id)
        except InvalidMediaError as exc:
            raise JobError(sanitize_error(str(exc))) from exc
        except NotFoundError as exc:
            raise JobError(str(exc)) from exc
        except MediaToolNotFoundError as exc:
            _mark_failed(ctx, source_id, str(exc))
            raise JobError(str(exc)) from exc
        except (MediaToolTimeoutError, OSError) as exc:
            message = sanitize_error(f"{type(exc).__name__}: {exc}")
            final = ctx.attempt >= max_attempts
            status = SourceStatus.FAILED if final else SourceStatus.ANALYZING
            _mark(ctx, source_id, status, message)
            raise RetryableJobError(message) from exc
        except Exception as exc:
            _mark_failed(ctx, source_id, f"{type(exc).__name__}: {exc}")
            raise

        output = result.to_payload()
        if result.status is SourceStatus.INDEXED:
            reason = index_unavailable(ctx.settings)
            if reason is None:
                job_id = enqueue_index_job(ctx, source_id)
                output["index_job_id"] = None if job_id is None else str(job_id)
            else:
                logger.info("source %s: source_index not queued: %s", source_id, reason)
                output.update(index_job_id=None, index_skipped=reason)
        return output

    return handle_source_analyze


def enqueue_index_job(ctx: JobContext, source_id: uuid.UUID) -> uuid.UUID | None:
    """Chain `source_index` after a successful analysis (its transaction is committed).

    Deduplicated on `source_index:<source_id>` while one is queued/running. A DB error is
    retried in place (`ENQUEUE_ATTEMPTS`, short backoff); if it persists, a warning is logged
    and None returned: the analysis stays successful (re-running the whole pipeline for a
    queue hiccup would be wasteful) and `enqueue_missing_index_jobs` picks the source up later.
    """
    for attempt in range(1, ENQUEUE_ATTEMPTS + 1):
        try:
            job = JobService(ctx.session_factory).enqueue(
                JobKind.SOURCE_INDEX,
                {"source_id": str(source_id)},
                index_dedupe_key(source_id),
                priority=INDEX_JOB_PRIORITY,
            )
            return job.id
        except SQLAlchemyError as exc:
            if attempt == ENQUEUE_ATTEMPTS:
                logger.warning(
                    "could not enqueue source_index for %s after %d attempts: %s",
                    source_id,
                    attempt,
                    sanitize_error(str(exc)),
                )
                return None
            time.sleep(ENQUEUE_BACKOFF_S * attempt)
    return None


def _mark(ctx: JobContext, source_id: uuid.UUID, status: SourceStatus, error: str) -> None:
    try:
        with ctx.session_factory() as session:
            repo = SourceVideoRepository(session)
            if repo.require(source_id).import_status is SourceStatus.BLOCKED:
                return  # a retry or failure of a re-analysis never lifts or hides a block
            repo.update_status(source_id, status, error=sanitize_error(error))
            session.commit()
    except Exception:
        logger.exception("could not record %s for source %s", status.value, source_id)


def _mark_failed(ctx: JobContext, source_id: uuid.UUID, error: str) -> None:
    _mark(ctx, source_id, SourceStatus.FAILED, error)
