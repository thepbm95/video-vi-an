"""Turn analyzed scenes into searchable ones: transcript, OCR and keyframe embeddings.

Runs after media analysis (source `indexed`). It does not add a source status: `indexed` keeps
meaning "scenes, keyframes and quality are written". A scene is embeddings-ready for a given
embedder when an `embeddings` row (entity_type=scene, model, version) exists for it; that row
plus its vector file is the per-scene marker, and a new `embedder_version` is a new namespace
whose rows are created on the next run.

Only eligible scenes (`eligible_scene_clause`) are processed. Per scene:
- transcript: the source proxy (`proxies/<source_id>/analysis.mp4`) is transcribed once; words
  are assigned to the scene containing their midpoint. `scenes.transcript` gets the normalized
  text, `scenes/<scene_id>/transcript.json` the words with source-timeline ms timestamps;
- OCR: every keyframe is read; spans below `ocr_min_confidence` are dropped, text is
  normalized (diacritics kept) and de-duplicated per scene keeping the best confidence;
- embedding: the normalized mean of the keyframe image vectors is written to
  `indexes/<version>-<model_key>/vectors/<scene_id>.npy` and upserted as the scene's
  embedding row.
Then the namespace index is rebuilt atomically from the DB mapping.

Job pipeline: `source_analyze` chains `source_index` (see media/analysis_service.py). The
`source_index` handler re-checks for eligible scenes still lacking an embedding after each
pass (e.g. added by a re-analysis that finished while it ran) and runs up to
`MAX_EXTRA_PASSES` more passes. `enqueue_missing_index_jobs` is the self-healing sweep for a
scheduler: it queues `source_index` for indexed sources with such pending scenes.

Without the `ml` extra, `index_unavailable_reason` reports why; the analysis chain then logs a
note and does not enqueue, so no failing index jobs pile up. A `source_index` job that does
run without the extra fails terminally with the `uv sync --extra ml` hint.

Idempotent: a rerun overwrites the same files/rows (whole JSON values are reassigned) and adds
no duplicate embedding rows. Disk errors (`OSError`, e.g. a keyframe that vanished) propagate
for the caller to retry; unsafe paths raise `UnsafePathError`.
"""

import json
import logging
import threading
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from importlib.util import find_spec
from pathlib import Path
from typing import Any

import numpy as np
from sqlalchemy import Select, func, select
from sqlalchemy.orm import Session, sessionmaker

from vian_studio.config import Settings, resolve_under_data_root
from vian_studio.domain.enums import EmbeddingEntityType, JobKind, SourceStatus
from vian_studio.domain.errors import IntelligenceDependencyError, NotFoundError
from vian_studio.intelligence.cut_profile import CutProfileFactory, build_cut_profile_stage
from vian_studio.intelligence.eligibility import eligible_scene_clause
from vian_studio.intelligence.embedder import build_embedder, open_clip_model_id
from vian_studio.intelligence.index import (
    VectorIndexStore,
    atomic_write,
    rebuild_lock,
    rebuild_scene_index,
    save_vector,
    vector_ref,
)
from vian_studio.intelligence.ocr import build_ocr_engine
from vian_studio.intelligence.protocols import (
    Embedder,
    OcrEngine,
    Transcriber,
    Transcript,
    TranscriptWord,
    normalize_vector,
)
from vian_studio.intelligence.regions import RegionsFactory, build_regions_stage
from vian_studio.intelligence.text import normalize_text
from vian_studio.intelligence.transcriber import build_transcriber
from vian_studio.jobs.runner import sanitize_error
from vian_studio.jobs.schemas import JobContext, JobError, JobHandler, RetryableJobError
from vian_studio.jobs.service import JobService
from vian_studio.models import Embedding, Job, Scene, SourceVideo
from vian_studio.repositories import EmbeddingRepository, JobRepository, SourceVideoRepository

logger = logging.getLogger(__name__)

TRANSCRIPT_FILENAME = "transcript.json"
# Extra `source_index` passes when scenes appear while a pass runs (see module docstring).
MAX_EXTRA_PASSES = 2
# Lower number = claimed first (JobService.claim); indexing runs after pending analyses.
INDEX_JOB_PRIORITY = 200
INDEXABLE_SOURCE_STATUSES = (SourceStatus.INDEXED, SourceStatus.ELIGIBLE)
# Modules each provider needs; probed with `find_spec` (no import, no model load).
_PROVIDER_MODULES: dict[str, tuple[str, ...]] = {
    "open_clip": ("open_clip", "torch"),
    "faster_whisper": ("faster_whisper",),
    "easyocr": ("easyocr", "torch"),
}


def pending_scenes(model_id: str, version: str) -> Select[uuid.UUID, uuid.UUID]:
    """(scene_id, source_id) of eligible scenes with keyframes and no embedding row for
    `model_id`/`version`."""
    embedded = select(Embedding.entity_id).where(
        Embedding.entity_type == EmbeddingEntityType.SCENE,
        Embedding.model == model_id,
        Embedding.version == version,
    )
    return (
        select(Scene.id, Scene.source_video_id)
        .join(SourceVideo, Scene.source_video_id == SourceVideo.id)
        .where(
            eligible_scene_clause(),
            Scene.id.not_in(embedded),
            func.json_array_length(Scene.keyframes) > 0,
        )
        .order_by(Scene.source_video_id, Scene.start_ms)
    )


def embedder_identity(settings: Settings) -> tuple[str, str] | None:
    """(model_id, version) the configured embedder will record, without loading it."""
    if settings.embedder_provider == "none":
        return None
    return (
        open_clip_model_id(settings.embedder_model, settings.embedder_pretrained),
        settings.embedder_version,
    )


def index_unavailable_reason(settings: Settings) -> str | None:
    """Why `source_index` cannot run with these settings, or None. Cheap: import probe only."""
    if settings.embedder_provider == "none":
        return "embedder_provider=none"
    providers = [settings.embedder_provider, settings.transcriber_provider, settings.ocr_provider]
    missing = sorted(
        {
            module
            for provider in providers
            for module in _PROVIDER_MODULES.get(provider, ())
            if find_spec(module) is None
        }
    )
    if missing:
        return (
            f"ML packages not installed ({', '.join(missing)}); install them with "
            "`uv sync --extra ml` or set the providers to 'none'"
        )
    return None


def enqueue_missing_index_jobs(
    settings: Settings,
    factory: sessionmaker[Session],
    *,
    identity: tuple[str, str] | None = None,
    limit: int = 100,
) -> list[uuid.UUID]:
    """Self-healing sweep: queue `source_index` for indexed sources that have pending scenes
    (see `pending_scenes`) and no active index job. Returns the source ids queued now."""
    active_identity = identity or embedder_identity(settings)
    if active_identity is None:
        return []
    stmt = (
        select(Scene.source_video_id)
        .join(SourceVideo, Scene.source_video_id == SourceVideo.id)
        .where(
            Scene.id.in_(pending_scenes(*active_identity).with_only_columns(Scene.id)),
            SourceVideo.import_status.in_(INDEXABLE_SOURCE_STATUSES),
        )
        .distinct()
        .order_by(Scene.source_video_id)
    )
    with factory() as session:
        candidates = list(session.scalars(stmt))
        repo = JobRepository(session)
        candidates = [
            source_id
            for source_id in candidates
            if repo.find_active(JobKind.SOURCE_INDEX, index_dedupe_key(source_id)) is None
        ][:limit]
    jobs = JobService(factory)
    for source_id in candidates:
        jobs.enqueue(
            JobKind.SOURCE_INDEX,
            {"source_id": str(source_id)},
            index_dedupe_key(source_id),
            priority=INDEX_JOB_PRIORITY,
        )
    return candidates


def index_dedupe_key(source_id: uuid.UUID) -> str:
    return f"{JobKind.SOURCE_INDEX.value}:{source_id}"


@dataclass(frozen=True)
class IndexingResult:
    source_id: uuid.UUID
    model: str
    version: str
    scenes: int
    transcribed: int
    ocr_spans: int
    embedded: int
    index_size: int

    def to_payload(self) -> dict[str, Any]:
        return {
            "source_id": str(self.source_id),
            "model": self.model,
            "version": self.version,
            "scenes": self.scenes,
            "transcribed": self.transcribed,
            "ocr_spans": self.ocr_spans,
            "embedded": self.embedded,
            "index_size": self.index_size,
        }


@dataclass(frozen=True)
class _Target:
    scene_id: uuid.UUID
    start_ms: int
    end_ms: int
    keyframes: list[tuple[str, Path]]


@dataclass
class _Output:
    words: list[TranscriptWord] = field(default_factory=list)
    ocr: list[dict[str, Any]] | None = None
    vector_ref: str | None = None


def _atomic_write_text(target: Path, text: str) -> None:
    atomic_write(target, lambda handle: handle.write(text.encode("utf-8")))


class SceneIndexer:
    def __init__(
        self,
        settings: Settings,
        factory: sessionmaker[Session],
        *,
        embedder: Embedder,
        transcriber: Transcriber | None = None,
        ocr: OcrEngine | None = None,
    ) -> None:
        self.settings = settings
        self.factory = factory
        self.embedder = embedder
        self.transcriber = transcriber
        self.ocr = ocr
        self.store = VectorIndexStore(
            settings,
            model=embedder.model_id,
            version=embedder.version,
            dimension=embedder.dimension,
        )

    # ------------------------------------------------------------------ public

    def index_source(self, source_id: uuid.UUID) -> IndexingResult:
        targets = self._targets(source_id)
        transcript = self._transcribe(source_id) if self.transcriber and targets else None
        outputs = {target.scene_id: self._process(target, transcript) for target in targets}
        if transcript is not None:
            for target in targets:
                self._write_transcript_file(target, transcript, outputs[target.scene_id].words)
        self._persist(outputs)
        index_size = self.rebuild_index()
        return IndexingResult(
            source_id=source_id,
            model=self.embedder.model_id,
            version=self.embedder.version,
            scenes=len(targets),
            transcribed=sum(1 for out in outputs.values() if out.words),
            ocr_spans=sum(len(out.ocr or []) for out in outputs.values()),
            embedded=sum(1 for out in outputs.values() if out.vector_ref),
            index_size=index_size,
        )

    def rebuild_index(self) -> int:
        """Rebuild this embedder's namespace index; returns the number of vectors."""
        with rebuild_lock(self.store), self.factory() as session:
            return len(rebuild_scene_index(self.store, session))

    def pending_scene_ids(self, source_id: uuid.UUID) -> list[uuid.UUID]:
        """Eligible scenes of `source_id` with keyframes but no embedding for this embedder."""
        stmt = pending_scenes(self.embedder.model_id, self.embedder.version).where(
            Scene.source_video_id == source_id
        )
        with self.factory() as session:
            return [scene_id for scene_id, _ in session.execute(stmt)]

    def index_source_settled(
        self, source_id: uuid.UUID, *, max_extra_passes: int = MAX_EXTRA_PASSES
    ) -> tuple[IndexingResult, int]:
        """`index_source`, repeated while eligible scenes are still pending (bounded).

        Returns the last pass's result and the number of passes run."""
        result = self.index_source(source_id)
        passes = 1
        while passes <= max_extra_passes and self.pending_scene_ids(source_id):
            result = self.index_source(source_id)
            passes += 1
        if passes > max_extra_passes:
            pending = self.pending_scene_ids(source_id)
            if pending:
                logger.warning(
                    "source %s: %d scene(s) still pending after %d passes; "
                    "left for the missing-index sweep",
                    source_id,
                    len(pending),
                    passes,
                )
        return result, passes

    # ------------------------------------------------------------------ steps

    def _targets(self, source_id: uuid.UUID) -> list[_Target]:
        with self.factory() as session:
            SourceVideoRepository(session).require(source_id)
            stmt = (
                select(Scene)
                .join(SourceVideo, Scene.source_video_id == SourceVideo.id)
                .where(Scene.source_video_id == source_id, eligible_scene_clause())
                .order_by(Scene.start_ms)
            )
            scenes = list(session.scalars(stmt))
            return [
                _Target(
                    scene_id=scene.id,
                    start_ms=scene.start_ms,
                    end_ms=scene.end_ms,
                    keyframes=[
                        (relative, resolve_under_data_root(relative, settings=self.settings))
                        for relative in (scene.keyframes or [])
                    ],
                )
                for scene in scenes
            ]

    def _transcribe(self, source_id: uuid.UUID) -> Transcript:
        assert self.transcriber is not None
        proxy = resolve_under_data_root(f"proxies/{source_id}/analysis.mp4", settings=self.settings)
        return self.transcriber.transcribe(proxy, language=self.settings.transcript_language)

    def _process(self, target: _Target, transcript: Transcript | None) -> _Output:
        output = _Output()
        if transcript is not None:
            output.words = [
                TranscriptWord(word.start_ms, word.end_ms, text, word.probability)
                for word in transcript.words
                if target.start_ms <= (word.start_ms + word.end_ms) / 2 < target.end_ms
                and (text := normalize_text(word.text))
            ]
        if self.ocr is not None:
            output.ocr = self._read_ocr(target)
        paths = [path for _, path in target.keyframes]
        if paths:
            vectors = self.embedder.embed_images(paths)
            mean = np.mean(np.stack([normalize_vector(v) for v in vectors]), axis=0)
            ref = vector_ref(self.embedder.version, self.embedder.model_id, target.scene_id)
            save_vector(ref, normalize_vector(mean), settings=self.settings)
            output.vector_ref = ref
        return output

    def _read_ocr(self, target: _Target) -> list[dict[str, Any]]:
        assert self.ocr is not None
        best: dict[str, dict[str, Any]] = {}
        for relative, path in target.keyframes:
            for span in self.ocr.read(path):
                text = normalize_text(span.text)
                if not text or span.confidence < self.settings.ocr_min_confidence:
                    continue
                key = text.casefold()
                current = best.get(key)
                if current is None or span.confidence > current["confidence"]:
                    best[key] = {
                        "text": text,
                        "confidence": round(float(span.confidence), 4),
                        "keyframe": relative,
                        "box": [[x, y] for x, y in span.box],
                        "model": self.ocr.model_id,
                    }
        return list(best.values())

    def _write_transcript_file(
        self, target: _Target, transcript: Transcript, words: list[TranscriptWord]
    ) -> None:
        relative = f"scenes/{target.scene_id}/{TRANSCRIPT_FILENAME}"
        document = {
            "model": transcript.model,
            "language": transcript.language,
            "scene_start_ms": target.start_ms,
            "scene_end_ms": target.end_ms,
            "words": [word.to_json() for word in words],
        }
        _atomic_write_text(
            resolve_under_data_root(relative, settings=self.settings),
            json.dumps(document, ensure_ascii=False, indent=2),
        )

    def _persist(self, outputs: dict[uuid.UUID, _Output]) -> None:
        with self.factory() as session:
            embeddings = EmbeddingRepository(session)
            for scene_id, output in outputs.items():
                scene = session.get(Scene, scene_id)
                if scene is None:  # deleted by a concurrent re-analysis
                    continue
                if self.transcriber is not None:
                    text = normalize_text(" ".join(word.text for word in output.words))
                    scene.transcript = text or None
                if output.ocr is not None:
                    scene.ocr = list(output.ocr)  # reassign the whole JSON value
                if output.vector_ref is not None:
                    embeddings.upsert(
                        EmbeddingEntityType.SCENE,
                        scene_id,
                        self.embedder.model_id,
                        self.embedder.version,
                        output.vector_ref,
                    )
            session.commit()


# ---------------------------------------------------------------------- job handler


@dataclass(frozen=True)
class IntelligenceAdapters:
    embedder: Embedder
    transcriber: Transcriber | None = None
    ocr: OcrEngine | None = None


# Settings -> adapters, or None when the embedder is disabled (`embedder_provider=none`).
AdapterFactory = Callable[[Settings], IntelligenceAdapters | None]

_ADAPTER_CACHE: dict[tuple[Any, ...], IntelligenceAdapters] = {}
_ADAPTER_LOCK = threading.Lock()


def build_adapters(settings: Settings) -> IntelligenceAdapters | None:
    """Adapters selected by `settings`, built once per process per configuration (models are
    heavy to load). Raises `IntelligenceDependencyError` when the `ml` extra is missing."""
    if settings.embedder_provider == "none":
        return None
    key = tuple(
        getattr(settings, name)
        for name in sorted(type(settings).model_fields)
        if name.startswith(("embedder_", "whisper_", "ocr_", "transcriber_"))
        and not isinstance(getattr(settings, name), list)
    ) + (tuple(settings.ocr_languages),)
    with _ADAPTER_LOCK:
        cached = _ADAPTER_CACHE.get(key)
        if cached is None:
            embedder = build_embedder(settings)
            assert embedder is not None
            cached = IntelligenceAdapters(
                embedder=embedder,
                transcriber=build_transcriber(settings),
                ocr=build_ocr_engine(settings),
            )
            _ADAPTER_CACHE[key] = cached
        return cached


def _hide_paths(message: str, settings: Settings) -> str:
    for root in {str(settings.data_root.resolve()), str(settings.data_root)}:
        message = message.replace(root, "<data_root>")
    return sanitize_error(message)


def _run_regions(ctx: JobContext, source_id: uuid.UUID, regions: RegionsFactory) -> dict[str, Any]:
    """Regions stage result for the job output; its failures never fail the index job."""
    try:
        stage = regions(ctx.settings, ctx.session_factory)
        return {"regions": stage.run_source(source_id).to_payload()}
    except IntelligenceDependencyError as exc:
        return {"regions_skipped": sanitize_error(str(exc))}
    except Exception as exc:
        logger.exception("regions for source %s failed", source_id)
        return {"regions_error": _hide_paths(f"{type(exc).__name__}: {exc}", ctx.settings)}


def _run_cut_profile(
    ctx: JobContext, source_id: uuid.UUID, cut_profile: CutProfileFactory
) -> dict[str, Any]:
    """Best effort: the rhythm of every scene of the source (intelligence/cut_profile.py). Needs
    no flag and no ML extra; a failure goes to the result and never fails the index job."""
    try:
        stage = cut_profile(ctx.settings, ctx.session_factory)
        return {"cut_profile": stage.run_source(source_id).to_payload()}
    except Exception as exc:
        logger.exception("cut_profile for source %s failed", source_id)
        return {"cut_profile_error": _hide_paths(f"{type(exc).__name__}: {exc}", ctx.settings)}


def _recheck_flow_idea(
    ctx: JobContext, source_id: uuid.UUID, embedder: Any
) -> dict[str, Any] | None:
    """A clip made with Flow (or an animated scene made for an idea, J4) is now searchable: look at
    the idea it was made for again (W2) and, when a Flow clip was made for a place in a script, put
    it there (W3). None for any other clip. Never
    raises: the index is done, the re-check and the insert only add a note."""
    from vian_studio.brand.evidence import EvidenceResolver
    from vian_studio.flow.intake import (
        insert_after_flow_import,
        made_clip_concept_id,
        recheck_after_flow_import,
    )
    from vian_studio.intelligence.scene_search import SceneSearchService

    with ctx.session_factory() as session:
        row = session.get(SourceVideo, source_id)
        if row is None or row.origin is None or made_clip_concept_id(row.extracted_meta) is None:
            return None
    search = SceneSearchService(ctx.settings, ctx.session_factory, embedder)
    resolver = EvidenceResolver(ctx.settings, ctx.session_factory)
    note = recheck_after_flow_import(ctx.settings, ctx.session_factory, search, resolver, source_id)
    placed = insert_after_flow_import(ctx.settings, ctx.session_factory, resolver, source_id)
    return note if placed is None else {**note, "timeline_insert": placed}


def make_source_index_handler(
    adapters: AdapterFactory = build_adapters,
    regions: RegionsFactory = build_regions_stage,
    cut_profile: CutProfileFactory = build_cut_profile_stage,
) -> JobHandler:
    """`JobKind.SOURCE_INDEX` handler factory. Payload: `{"source_id": "<uuid>"}`.

    Idempotent (`SceneIndexer.index_source`). Error mapping:
    - `OSError` (incl. `PermissionError`) and `TimeoutError` -> `RetryableJobError`;
    - missing `ml` extra -> terminal `JobError` with the install hint;
    - other ML runtime failures (`RuntimeError` from torch/CTranslate2, `ValueError` from a bad
      model output) -> terminal `JobError` "ML runtime error: ..." with data_root paths hidden.
    The source status is never changed (it stays `indexed`).

    With `Settings.import_regions` on, the pass ends with the regions stage
    (intelligence/regions.py): its numbers go to the result as `regions`; if it cannot run, the
    reason goes to `regions_skipped` (missing `ml` extra) or `regions_error`, and the index job
    still succeeds.

    After the regions stage (so `shot_size` can use them) the pass measures the rhythm of each
    scene (`cut_profile`, no flag, no ML): the numbers go to the result as `cut_profile`, a
    failure as `cut_profile_error`; the index job still succeeds.
    """

    def handle_source_index(ctx: JobContext) -> dict[str, Any]:
        with ctx.session_factory() as session:
            job = session.get(Job, ctx.job_id)
            if job is None:
                raise JobError(f"job {ctx.job_id} disappeared")
            payload = dict(job.payload or {})
        try:
            source_id = uuid.UUID(str(payload["source_id"]))
        except (KeyError, ValueError) as exc:
            raise JobError("source_index payload needs a valid source_id") from exc

        try:
            selected = adapters(ctx.settings)
            if selected is None:
                return {"source_id": str(source_id), "skipped": "embedder_provider=none"}
            indexer = SceneIndexer(
                ctx.settings,
                ctx.session_factory,
                embedder=selected.embedder,
                transcriber=selected.transcriber,
                ocr=selected.ocr,
            )
            result, passes = indexer.index_source_settled(source_id)
            output = {**result.to_payload(), "passes": passes}
            if ctx.settings.import_regions:
                output.update(_run_regions(ctx, source_id, regions))
            output.update(_run_cut_profile(ctx, source_id, cut_profile))
            note = _recheck_flow_idea(ctx, source_id, selected.embedder)
            if note is not None:
                output["flow_recheck"] = note
            return output
        except IntelligenceDependencyError as exc:
            raise JobError(sanitize_error(str(exc))) from exc
        except NotFoundError as exc:
            raise JobError(str(exc)) from exc
        except (OSError, TimeoutError) as exc:
            raise RetryableJobError(
                _hide_paths(f"{type(exc).__name__}: {exc}", ctx.settings)
            ) from exc
        except (RuntimeError, ValueError) as exc:
            logger.exception("source_index %s failed in an ML adapter", source_id)
            raise JobError(_hide_paths(f"ML runtime error: {exc}", ctx.settings)) from exc

    return handle_source_index
