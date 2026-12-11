"""Job handlers for source intake, so no request ever downloads or hashes a video.

- `source_sync` (payload `{"channel_url"}`): `SourceImportService.sync_channel` over the yt-dlp
  client. The download archive lives at `state/tiktok-download-archive.txt` under the data root
  (built here, the composition root, via `resolve_under_data_root`; outside `raw/tiktok/<id>`).
- `source_import` (payload `{"upload", "caption"?, "published_at"?, "duration_ms"?, "origin"?,
  "origin_ref"?}`): imports a video the API stored under `inbox/video/` (a server-generated,
  data-root-relative path that is re-checked here) and removes the inbox copy once the original
  is stored. With `origin` ("flow") the sound is cut, the clip is labelled as made by an AI and
  its package (`origin_ref`) is marked imported (W2). A payload with `animated` (an animated
  scene plan, no `upload`) is first drawn by the Three.js stage into the inbox and then imported
  the same way with `origin` "animated" (J4).
"""

import uuid
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any

from vian_studio.config import Settings, resolve_under_data_root
from vian_studio.domain.enums import SourceOrigin
from vian_studio.domain.errors import UnsafePathError, VianError
from vian_studio.flow.intake import flow_ref, mark_job_imported
from vian_studio.jobs.runner import sanitize_error
from vian_studio.jobs.schemas import JobContext, JobError, JobHandler, RetryableJobError
from vian_studio.jobs.service import JobService
from vian_studio.models import Job
from vian_studio.sources.animated import make_animated_clip
from vian_studio.sources.import_service import SourceExtractor, SourceImportService
from vian_studio.sources.origin import origin_label, origin_warnings
from vian_studio.sources.schemas import ManualImport
from vian_studio.sources.storage import INBOX_VIDEO
from vian_studio.sources.yt_dlp_client import YtDlpClient

ARCHIVE_PATH = "state/tiktok-download-archive.txt"

ServiceBuilder = Callable[[JobContext], SourceImportService]
# Draws the animated scene plan of a payload to an mp4 in the inbox and returns its path.
AnimatedClipMaker = Callable[[JobContext, dict[str, Any]], Path]


def tiktok_archive_path(settings: Settings) -> Path:
    return resolve_under_data_root(ARCHIVE_PATH, settings=settings)


def build_import_service(ctx: JobContext) -> SourceImportService:
    extractor: SourceExtractor = YtDlpClient(archive_file=tiktok_archive_path(ctx.settings))
    return SourceImportService(
        ctx.settings, ctx.session_factory, JobService(ctx.session_factory), extractor
    )


def _payload(ctx: JobContext) -> dict[str, Any]:
    with ctx.session_factory() as session:
        job = session.get(Job, ctx.job_id)
        if job is None:
            raise JobError(f"job {ctx.job_id} disappeared")
        return dict(job.payload or {})


def _note_flow_package(
    ctx: JobContext, source_id: uuid.UUID, meta: dict[str, Any] | None
) -> dict[str, Any]:
    """A Flow clip is stored: the package it was made for becomes `imported`."""
    ref = flow_ref(meta)
    if ref is None:
        return {}
    with ctx.session_factory() as session:
        done = mark_job_imported(session, ref[0], ref[1], source_id)
        session.commit()
    return {"flow_job_imported": done}


def _discard(path: Path | None) -> None:
    if path is not None:
        try:
            path.unlink(missing_ok=True)
        except (OSError, UnsafePathError):
            pass


def make_source_sync_handler(build: ServiceBuilder = build_import_service) -> JobHandler:
    def handle_source_sync(ctx: JobContext) -> dict[str, Any]:
        url = str(_payload(ctx).get("channel_url") or "")
        if not url:
            raise JobError("source_sync needs a channel_url")
        summary = build(ctx).sync_channel(url)
        if summary.error:
            message = sanitize_error(summary.error)
            raise (RetryableJobError(message) if summary.retryable else JobError(message))
        if summary.failed and summary.retryable:
            raise RetryableJobError(
                sanitize_error(f"{summary.failed} video(s) failed: {'; '.join(summary.errors[:3])}")
            )
        return summary.model_dump(mode="json")

    return handle_source_sync


def make_source_import_handler(
    build: ServiceBuilder = build_import_service,
    animate: AnimatedClipMaker | None = None,
) -> JobHandler:
    def handle_source_import(ctx: JobContext) -> dict[str, Any]:
        payload = _payload(ctx)
        plan = payload.get("animated")
        relative = str(payload.get("upload") or "")
        if isinstance(plan, dict):
            if payload.get("origin") != SourceOrigin.ANIMATED.value:
                raise JobError("an animated scene is imported only as an animated clip")
        elif not relative.startswith(f"{INBOX_VIDEO}/") or ".." in relative:
            raise JobError("source_import only accepts files from the upload inbox")
        # the clip this job drew itself: removed again when it is not stored
        drawn: Path | None = None
        try:
            if isinstance(plan, dict):
                path = drawn = (animate or make_animated_clip)(ctx, plan)
            else:
                path = resolve_under_data_root(relative, settings=ctx.settings)
            published = payload.get("published_at")
            origin = payload.get("origin")
            ref = payload.get("origin_ref")
            animated_lines: tuple[str, ...] | None = None
            if isinstance(plan, dict):
                animated_lines = tuple(
                    str(line["text"]).strip()
                    for line in plan.get("lines") or ()
                    if isinstance(line, dict) and str(line.get("text") or "").strip()
                )
            meta = ManualImport(
                caption=payload.get("caption"),
                published_at=datetime.fromisoformat(published) if published else None,
                duration_ms=payload.get("duration_ms"),
                origin=SourceOrigin(origin) if origin else None,
                origin_ref=ref if isinstance(ref, dict) else None,
                animated_lines=animated_lines,
            )
            source = build(ctx).import_local(path, meta)
        except (VianError, ValueError) as exc:
            _discard(drawn)
            raise JobError(sanitize_error(str(exc))) from exc
        except OSError as exc:
            _discard(drawn)
            raise RetryableJobError(sanitize_error(f"{type(exc).__name__}: {exc}")) from exc
        try:
            path.unlink(missing_ok=True)
        except (OSError, UnsafePathError):
            pass  # the original is stored; a leftover inbox file is harmless
        result: dict[str, Any] = {"source_id": str(source.id), "status": source.import_status.value}
        if source.origin is not None:
            result["origin"] = source.origin
            result["origin_label"] = origin_label(source.origin)
            result["warnings"] = origin_warnings(source.origin)
            result.update(_note_flow_package(ctx, source.id, source.extracted_meta))
        return result

    return handle_source_import
