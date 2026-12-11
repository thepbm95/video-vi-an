"""Every job kind the API queues has a handler registered in the worker."""

from tests.helpers.scenes import make_factory, make_settings

from vian_studio.domain.enums import JobKind
from vian_studio.jobs.runner import JobRunner
from vian_studio.worker import register_handlers

QUEUED_BY_THE_API = {
    JobKind.SOURCE_SYNC,
    JobKind.SOURCE_IMPORT,
    JobKind.SOURCE_ANALYZE,
    JobKind.CONCEPT_GENERATE,
    JobKind.RENDER_PREVIEW,
    JobKind.EXPORT,
    JobKind.MUSIC_IMPORT,
    JobKind.VOICE_SAMPLE,
}


def test_the_worker_handles_every_kind_the_api_queues(tmp_path) -> None:  # type: ignore[no-untyped-def]
    settings = make_settings(tmp_path)
    runner = JobRunner(settings, make_factory(settings))
    register_handlers(runner)
    assert QUEUED_BY_THE_API <= set(runner._handlers)


def test_only_the_documented_reserved_kinds_lack_a_handler(tmp_path) -> None:  # type: ignore[no-untyped-def]
    from vian_studio.domain.enums import RESERVED_JOB_KINDS

    settings = make_settings(tmp_path)
    runner = JobRunner(settings, make_factory(settings))
    register_handlers(runner)
    assert set(JobKind) - set(runner._handlers) == set(RESERVED_JOB_KINDS)
    assert JobKind.SOURCE_DOWNLOAD in RESERVED_JOB_KINDS
    assert JobKind.TTS_GENERATE in RESERVED_JOB_KINDS  # the preview job was removed
    assert JobKind.CLEANUP in RESERVED_JOB_KINDS  # only the manual CLI cleans up now
    assert JobKind.BRAND_SYNC in RESERVED_JOB_KINDS  # the menu comes from the owner's file
