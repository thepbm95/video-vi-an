"""`music_import` job: probe, copy and activate an uploaded track (Spec §9.3).

Payload `{"upload", "rights_note", "approved_by", "title"?}`. `upload` is the server-generated,
data-root-relative path under `inbox/music/`; `approved_by` is the reviewer's `str(uuid)` who
stated the licence. `MusicLibrary.import_asset` refuses a track without both.
"""

import uuid
from collections.abc import Callable
from typing import Any

from vian_studio.config import resolve_under_data_root
from vian_studio.domain.errors import VianError
from vian_studio.jobs.runner import sanitize_error
from vian_studio.jobs.schemas import JobContext, JobError, JobHandler, RetryableJobError
from vian_studio.media.ffmpeg import MediaToolNotFoundError, resolve_tools
from vian_studio.models import Job
from vian_studio.rendering.music import MusicLibrary

INBOX_MUSIC = "inbox/music"

LibraryBuilder = Callable[[JobContext], MusicLibrary]


def build_music_library(ctx: JobContext) -> MusicLibrary:
    try:
        tools = resolve_tools(ctx.settings)
    except MediaToolNotFoundError as exc:
        raise JobError(sanitize_error(str(exc))) from exc
    return MusicLibrary(ctx.settings, ctx.session_factory, tools)


def make_music_import_handler(build: LibraryBuilder = build_music_library) -> JobHandler:
    def handle_music_import(ctx: JobContext) -> dict[str, Any]:
        with ctx.session_factory() as session:
            job = session.get(Job, ctx.job_id)
            if job is None:
                raise JobError(f"job {ctx.job_id} disappeared")
            payload = dict(job.payload or {})
        relative = str(payload.get("upload") or "")
        if not relative.startswith(f"{INBOX_MUSIC}/") or ".." in relative:
            raise JobError("music_import only accepts files from the upload inbox")
        try:
            approver = uuid.UUID(str(payload.get("approved_by")))
            path = resolve_under_data_root(relative, settings=ctx.settings)
            asset = build(ctx).import_asset(
                path,
                str(payload.get("rights_note") or ""),
                approver,
                title=str(payload["title"]) if payload.get("title") else None,
            )
        except (VianError, ValueError) as exc:
            raise JobError(sanitize_error(str(exc))) from exc
        except OSError as exc:
            raise RetryableJobError(sanitize_error(f"{type(exc).__name__}: {exc}")) from exc
        path.unlink(missing_ok=True)  # the track is stored under music/<id>/
        return {"music_id": str(asset.id), "status": asset.status.value}

    return handle_music_import
