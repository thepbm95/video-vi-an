"""`voice_sample` job: normalize an uploaded listening sample for a voice profile (Spec §9.3).

Payload `{"profile_id", "upload"}`; `upload` is the server-generated, data-root-relative path
under `inbox/voice/`. Attaching a sample deactivates the voice until a person activates it.
"""

import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

from vian_studio.config import resolve_under_data_root
from vian_studio.domain.errors import VianError
from vian_studio.jobs.runner import sanitize_error
from vian_studio.jobs.schemas import JobContext, JobError, JobHandler
from vian_studio.media.ffmpeg import MediaToolNotFoundError, resolve_tools
from vian_studio.models import Job
from vian_studio.speech.audio import FfmpegAudioProcessor
from vian_studio.speech.voices import VoiceCatalog

INBOX_VOICE = "inbox/voice"

CatalogBuilder = Callable[[JobContext], VoiceCatalog]


def build_voice_catalog(ctx: JobContext) -> VoiceCatalog:
    try:
        audio = FfmpegAudioProcessor(resolve_tools(ctx.settings))
    except MediaToolNotFoundError as exc:
        raise JobError(sanitize_error(str(exc))) from exc
    return VoiceCatalog(ctx.settings, ctx.session_factory, audio)


def make_voice_sample_handler(build: CatalogBuilder = build_voice_catalog) -> JobHandler:
    def handle_voice_sample(ctx: JobContext) -> dict[str, Any]:
        with ctx.session_factory() as session:
            job = session.get(Job, ctx.job_id)
            if job is None:
                raise JobError(f"job {ctx.job_id} disappeared")
            payload = dict(job.payload or {})
        relative = str(payload.get("upload") or "")
        if not relative.startswith(f"{INBOX_VOICE}/") or ".." in relative:
            raise JobError("voice_sample only accepts files from the upload inbox")
        try:
            profile_id = uuid.UUID(str(payload.get("profile_id")))
            path: Path = resolve_under_data_root(relative, settings=ctx.settings)
            profile = build(ctx).attach_sample(profile_id, path)
        except VianError:
            raise  # TtsError subclasses are already JobError / RetryableJobError
        except ValueError as exc:
            raise JobError(sanitize_error(str(exc))) from exc
        path.unlink(missing_ok=True)
        return {"profile_id": str(profile.id), "active": bool(profile.active)}

    return handle_voice_sample
