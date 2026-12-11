"""`export` job: copy an approved draft to `exports/approved/<render id>.mp4` (Spec §17.3)."""

import os
import shutil
import uuid
from typing import Any

from vian_studio.config import resolve_under_data_root
from vian_studio.domain.enums import RenderStatus
from vian_studio.jobs.runner import sanitize_error
from vian_studio.jobs.schemas import JobContext, JobError, JobHandler, RetryableJobError
from vian_studio.models import Job, RenderJob

EXPORT_DIR = "exports/approved"


def make_export_handler() -> JobHandler:
    def handle_export(ctx: JobContext) -> dict[str, Any]:
        with ctx.session_factory() as session:
            job = session.get(Job, ctx.job_id)
            payload = dict(job.payload or {}) if job is not None else {}
            try:
                render_id = uuid.UUID(str(payload.get("render_id")))
            except ValueError as exc:
                raise JobError("export needs a render_id") from exc
            render = session.get(RenderJob, render_id)
            if render is None or render.status is not RenderStatus.APPROVED:
                raise JobError("only an approved render can be exported")
        source = resolve_under_data_root(f"renders/{render_id}/final.mp4", settings=ctx.settings)
        if not source.is_file():
            raise JobError("the approved render has no final.mp4")
        target = resolve_under_data_root(f"{EXPORT_DIR}/{render_id}.mp4", settings=ctx.settings)
        temp = target.with_name(f".{target.name}.{uuid.uuid4().hex}.tmp")
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, temp)
            os.replace(temp, target)
        except OSError as exc:
            raise RetryableJobError(sanitize_error(f"{type(exc).__name__}: {exc}")) from exc
        finally:
            temp.unlink(missing_ok=True)
        return {"render_id": str(render_id), "export": f"{EXPORT_DIR}/{render_id}.mp4"}

    return handle_export
