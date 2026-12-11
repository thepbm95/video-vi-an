"""Worker entry point: `python -m vian_studio.worker [--once]`."""

import argparse
import logging
import threading
from collections.abc import Callable, Sequence

from sqlalchemy.orm import Session, sessionmaker

from vian_studio.config import Settings, get_settings
from vian_studio.db import create_db_engine, session_factory
from vian_studio.domain.enums import JobKind
from vian_studio.intelligence.indexing import (
    AdapterFactory,
    build_adapters,
    enqueue_missing_index_jobs,
    index_unavailable_reason,
    make_source_index_handler,
)
from vian_studio.jobs.runner import JobRunner
from vian_studio.media.analysis_service import make_source_analyze_handler
from vian_studio.planning.service import make_concept_generate_handler
from vian_studio.rendering.jobs import (
    make_editorial_qc_handler,
    make_render_preview_handler,
    make_render_review_handler,
)
from vian_studio.rendering.music_jobs import make_music_import_handler
from vian_studio.reviews.jobs import make_export_handler
from vian_studio.sources.jobs import make_source_import_handler, make_source_sync_handler
from vian_studio.speech.jobs import make_voice_sample_handler

logger = logging.getLogger(__name__)


IndexProbe = Callable[[Settings], str | None]


def _available(_settings: Settings) -> str | None:
    return None


def resolve_index_probe(
    adapters: AdapterFactory, index_unavailable: IndexProbe | None
) -> IndexProbe:
    """The ML availability probe: explicit if given; else the import probe for the default
    adapters, while a custom `adapters` factory (fakes, preloaded models) counts as available."""
    if index_unavailable is not None:
        return index_unavailable
    return index_unavailable_reason if adapters is build_adapters else _available


def register_pipeline_handlers(
    runner: JobRunner,
    *,
    adapters: AdapterFactory = build_adapters,
    index_unavailable: IndexProbe | None = None,
) -> None:
    """Register the source pipeline: `source_analyze` (which chains `source_index` on success
    unless the probe gives a reason) and `source_index`. `adapters` selects the ML adapters
    (default: from Settings, cached); the probe defaults per `resolve_index_probe`.
    `run_worker` also schedules the missing-index sweep (`make_index_sweep`)."""
    probe = resolve_index_probe(adapters, index_unavailable)
    runner.register(JobKind.SOURCE_ANALYZE, make_source_analyze_handler(probe))
    runner.register(JobKind.SOURCE_INDEX, make_source_index_handler(adapters))


def register_handlers(runner: JobRunner) -> None:
    """Register every job-kind handler. Later tasks add their handlers here."""
    register_pipeline_handlers(runner)
    runner.register(JobKind.CONCEPT_GENERATE, make_concept_generate_handler())
    runner.register(JobKind.RENDER_PREVIEW, make_render_preview_handler())
    runner.register(JobKind.RENDER_REVIEW, make_render_review_handler())
    runner.register(JobKind.EDITORIAL_QC, make_editorial_qc_handler())
    runner.register(JobKind.SOURCE_SYNC, make_source_sync_handler())
    runner.register(JobKind.SOURCE_IMPORT, make_source_import_handler())
    runner.register(JobKind.EXPORT, make_export_handler())
    runner.register(JobKind.MUSIC_IMPORT, make_music_import_handler())
    runner.register(JobKind.VOICE_SAMPLE, make_voice_sample_handler())


def make_index_sweep(
    settings: Settings, factory: sessionmaker[Session], probe: IndexProbe
) -> Callable[[], int]:
    """The self-healing sweep (`enqueue_missing_index_jobs`), skipped while the probe gives a
    reason (no ML extra -> no index jobs that would only fail). Errors are logged, never
    raised, so the worker loop keeps running. Returns how many sources were queued."""

    def sweep() -> int:
        reason = probe(settings)
        if reason is not None:
            logger.debug("missing-index sweep skipped: %s", reason)
            return 0
        try:
            queued = enqueue_missing_index_jobs(settings, factory)
        except Exception:
            logger.exception("missing-index sweep failed")
            return 0
        if queued:
            logger.info("missing-index sweep queued source_index for %d source(s)", len(queued))
        return len(queued)

    return sweep


def run_worker(
    settings: Settings,
    *,
    once: bool = False,
    poll_interval: float = 2.0,
    adapters: AdapterFactory = build_adapters,
    index_unavailable: IndexProbe | None = None,
) -> None:
    """Recover stale jobs, run the missing-index sweep, then drain the queue (`once`) or poll
    until interrupted (Ctrl+C), sweeping every `index_sweep_interval_s` while idle."""
    engine = create_db_engine(settings)
    try:
        factory = session_factory(settings, engine=engine)
        runner = JobRunner(settings, factory)
        if adapters is build_adapters and index_unavailable is None:
            register_handlers(runner)  # the extension point later tasks add handlers to
        else:  # injected adapters/probe (tests, embedding callers)
            register_pipeline_handlers(
                runner, adapters=adapters, index_unavailable=index_unavailable
            )
        sweep = make_index_sweep(
            settings, factory, resolve_index_probe(adapters, index_unavailable)
        )
        if once:
            runner.recover()
            sweep()
            runner.run_pending()
            return
        runner.register_periodic(sweep, interval=settings.index_sweep_interval_s)
        stop = threading.Event()
        try:
            runner.run_forever(stop, poll_interval=poll_interval)
        except KeyboardInterrupt:
            stop.set()
            logger.info("worker interrupted; shutting down")
    finally:
        engine.dispose()


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="vian_studio.worker", description="Vi An job worker")
    parser.add_argument("--once", action="store_true", help="drain due jobs, then exit")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    run_worker(get_settings(), once=args.once)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
