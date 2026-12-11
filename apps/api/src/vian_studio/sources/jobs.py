"""Job handlers for source intake, so no request ever downloads or hashes a video.

- `source_sync` (payload `{"channel_url"}`): `SourceImportService.sync_channel` over the yt-dlp
  client. The download archive lives at `state/tiktok-download-archive.txt` under the data root
  (built here, the composition root, via `resolve_under_data_root`; outside `raw/tiktok/<id>`).
- `source_import` (payload `{"upload", "caption"?, "published_at"?, "duration_ms"?}`): imports a
  video the API stored under `inbox/video/` (a server-generated, data-root-relative path that is
  re-checked here) and removes the inbox copy once the original is stored.
"""

from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any

from vian_studio.config import Settings, resolve_under_data_root
from vian_studio.domain.errors import UnsafePathError, VianError
from vian_studio.jobs.runner import sanitize_error
from vian_studio.jobs.schemas import JobContext, JobError, JobHandler, RetryableJobError
from vian_studio.jobs.service import JobService
from vian_studio.models import Job
from vian_studio.sources.import_service import SourceExtractor, SourceImportService
from vian_studio.sources.schemas import ManualImport
from vian_studio.sources.yt_dlp_client import YtDlpClient

ARCHIVE_PATH = "state/tiktok-download-archive.txt"
INBOX_VIDEO = "inbox/video"

ServiceBuilder = Callable[[JobContext], SourceImportService]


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


def make_source_import_handler(build: ServiceBuilder = build_import_service) -> JobHandler:
    def handle_source_import(ctx: JobContext) -> dict[str, Any]:
        payload = _payload(ctx)
        relative = str(payload.get("upload") or "")
        if not relative.startswith(f"{INBOX_VIDEO}/") or ".." in relative:
            raise JobError("source_import only accepts files from the upload inbox")
        try:
            path = resolve_under_data_root(relative, settings=ctx.settings)
            published = payload.get("published_at")
            meta = ManualImport(
                caption=payload.get("caption"),
                published_at=datetime.fromisoformat(published) if published else None,
                duration_ms=payload.get("duration_ms"),
            )
            source = build(ctx).import_local(path, meta)
        except (VianError, ValueError) as exc:
            raise JobError(sanitize_error(str(exc))) from exc
        except OSError as exc:
            raise RetryableJobError(sanitize_error(f"{type(exc).__name__}: {exc}")) from exc
        try:
            path.unlink(missing_ok=True)
        except (OSError, UnsafePathError):
            pass  # the original is stored; a leftover inbox file is harmless
        return {"source_id": str(source.id), "status": source.import_status.value}

    return handle_source_import
