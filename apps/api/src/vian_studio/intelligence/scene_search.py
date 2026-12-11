"""Semantic scene search over the per-version vector index (Spec §8.4 step 3).

Eligibility (`eligible_scene_clause`, the one filter every search path uses): a scene is
searchable only when it still exists, `quality_scores.blocked` is not true,
`quality_scores.superseded_by` is absent (both keys written by media/analysis_service.py), and
its source is not `blocked`/`failed` (intelligence/eligibility.py). Candidates always come
from that SQL query over live scenes; index hits are only looked up by scene id, so a vector
whose scene was deleted (the embeddings table has no FK) or became ineligible after the index
was written can never surface. Before each search the index fingerprint is compared with the
DB mapping and a stale index is rebuilt.

Score (all components in [0, 1]; weights from `Settings.search_weight_*`)::

    score = W_sim * similarity + W_lex * lexical + W_q * quality + W_rec * recency
            - W_reuse * reuse - demote

- similarity: max(0, cosine(query text vector, scene keyframe vector)).
- lexical: query-token overlap with the scene transcript, OCR text and tags, averaged over an
  exact form (NFC, diacritics kept) and a diacritic-folded form; Vietnamese stop words ignored.
- quality: `scene_quality` (sharpness and exposure from `quality_scores`).
- recency: 0.5 ** (source age in days / `search_recency_half_life_days`), age from the source
  `published_at` (else `created_at`).
- reuse: min(1, (uses in the last `search_reuse_window_days` + `search_weight_planned_use` x
  uses by unrendered drafts of that window) / `search_reuse_saturation`); rendered uses are
  counted from `scene_usage`, planned ones from timelines without a render job.

- Báo sai (intelligence/corrections.py, active lessons only): removed dish words are cut out of
  the scene texts and added dish names appended before `lexical`; the `dish`/`tag` filters are
  re-checked on the corrected texts (and admit scenes whose added dish matches); a demoted
  scene loses `search_feedback_demote` once.

Scenes with neither similarity nor lexical relevance are dropped; ties are broken by scene id.
"""

import uuid
from collections import Counter
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, selectinload, sessionmaker

from vian_studio.config import Settings
from vian_studio.db import fold_text, folded
from vian_studio.intelligence.corrections import (
    SceneCorrection,
    corrected_texts,
    demote_penalty,
    load_corrections,
)
from vian_studio.intelligence.eligibility import eligible_scene_clause
from vian_studio.intelligence.index import (
    ExactCosineIndex,
    VectorIndexStore,
    rebuild_lock,
    rebuild_scene_index,
    scene_index_fingerprint,
)
from vian_studio.intelligence.protocols import Embedder
from vian_studio.intelligence.text import fold_diacritics, normalize_text, tokens
from vian_studio.models import RenderJob, Scene, SceneTag, SceneUsage, SourceVideo, Timeline
from vian_studio.planning.effects import stored_scene_ids

__all__ = [
    "SceneFilters",
    "SceneHit",
    "SceneSearchService",
    "ScoreWeights",
    "combine_score",
    "eligible_scene_clause",
    "lexical_overlap",
    "scene_quality",
]

IDEAL_BRIGHTNESS = 0.5
VIETNAMESE_STOP_WORDS = frozenset(
    {"và", "của", "là", "có", "các", "những", "một", "cho", "với", "thì", "mà", "ở", "này", "đó"}
)
_FOLDED_STOP_WORDS = frozenset(fold_diacritics(word) for word in VIETNAMESE_STOP_WORDS)


@dataclass(frozen=True)
class ScoreWeights:
    similarity: float
    lexical: float
    quality: float
    recency: float
    reuse: float

    @classmethod
    def from_settings(cls, settings: Settings) -> "ScoreWeights":
        return cls(
            similarity=settings.search_weight_similarity,
            lexical=settings.search_weight_lexical,
            quality=settings.search_weight_quality,
            recency=settings.search_weight_recency,
            reuse=settings.search_weight_reuse,
        )


def combine_score(
    *,
    similarity: float,
    lexical: float,
    quality: float,
    recency: float,
    reuse: float,
    weights: ScoreWeights,
) -> float:
    """W_sim*similarity + W_lex*lexical + W_q*quality + W_rec*recency - W_reuse*reuse."""
    return (
        weights.similarity * similarity
        + weights.lexical * lexical
        + weights.quality * quality
        + weights.recency * recency
        - weights.reuse * reuse
    )


def _clamp(value: Any) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return 0.0
    return min(1.0, max(0.0, number))


def scene_quality(scores: Mapping[str, Any] | None) -> float:
    """0.5 * sharpness + 0.5 * exposure, exposure = 1 - |brightness - 0.5| / 0.5; in [0, 1]."""
    if not scores:
        return 0.0
    sharpness = _clamp(scores.get("sharpness"))
    brightness = _clamp(scores.get("brightness"))
    exposure = 1.0 - min(1.0, abs(brightness - IDEAL_BRIGHTNESS) / IDEAL_BRIGHTNESS)
    return 0.5 * sharpness + 0.5 * exposure


def lexical_overlap(query: str, texts: list[str]) -> float:
    """Share of query tokens found in `texts`, averaged over exact and folded forms."""
    exact_query = {t for t in tokens(query) if t not in VIETNAMESE_STOP_WORDS}
    folded_query = {fold_diacritics(t) for t in exact_query} - _FOLDED_STOP_WORDS
    if not exact_query:
        return 0.0
    exact_doc = {t for text in texts for t in tokens(text)}
    folded_doc = {fold_diacritics(t) for t in exact_doc}
    exact = len(exact_query & exact_doc) / len(exact_query)
    folded = len(folded_query & folded_doc) / len(folded_query) if folded_query else 0.0
    return (exact + folded) / 2


@dataclass(frozen=True)
class SceneFilters:
    """Hard filters applied after eligibility. `None` disables a filter."""

    min_quality: float | None = None
    max_source_age_days: float | None = None
    source_ids: frozenset[uuid.UUID] | None = None
    exclude_scene_ids: frozenset[uuid.UUID] = frozenset()
    min_duration_ms: int | None = None
    max_duration_ms: int | None = None
    max_recent_uses: int | None = None
    tag: str | None = None
    dish: str | None = None


@dataclass(frozen=True)
class SceneHit:
    scene_id: uuid.UUID
    source_video_id: uuid.UUID
    start_ms: int
    end_ms: int
    keyframes: list[str]
    transcript: str | None
    score: float
    similarity: float
    lexical: float
    quality: float
    recency: float
    recent_uses: int
    planned_uses: int = 0


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


def _added_matching(
    corrections: Mapping[uuid.UUID, SceneCorrection], needle: str, *, exact: bool
) -> list[uuid.UUID]:
    """Scenes whose staff-added dish equals (tag filter) or contains (dish filter) `needle`."""
    wanted = fold_text(needle) or ""
    found: list[uuid.UUID] = []
    for scene_id, correction in corrections.items():
        names = [fold_text(name) or "" for name in correction.added]
        if any(name == wanted if exact else wanted in name for name in names):
            found.append(scene_id)
    return found


def _filters_still_match(
    scene: Scene, source: SourceVideo, filters: SceneFilters, correction: SceneCorrection
) -> bool:
    """The `tag`/`dish` filters checked again on the corrected texts (the SQL saw the originals):
    a removed dish no longer satisfies them, an added one does."""
    tags = corrected_texts([tag.tag for tag in scene.tags], correction)
    if filters.tag:
        wanted = fold_text(filters.tag.strip())
        if not any(fold_text(tag) == wanted for tag in tags):
            return False
    if filters.dish:
        needle = fold_text(filters.dish.strip()) or ""
        texts = [
            *corrected_texts([scene.transcript or "", source.caption or ""], correction),
            *tags,
        ]
        if not any(needle in (fold_text(text) or "") for text in texts):
            return False
    return True


class SceneSearchService:
    def __init__(
        self,
        settings: Settings,
        factory: sessionmaker[Session],
        embedder: Embedder,
        *,
        now: Callable[[], datetime] | None = None,
    ) -> None:
        self.settings = settings
        self.factory = factory
        self.embedder = embedder
        self.weights = ScoreWeights.from_settings(settings)
        self.now = now or (lambda: datetime.now(UTC))
        self.store = VectorIndexStore(
            settings,
            model=embedder.model_id,
            version=embedder.version,
            dimension=embedder.dimension,
        )

    def search(
        self, query: str, limit: int = 20, filters: SceneFilters | None = None
    ) -> list[SceneHit]:
        active = filters or SceneFilters()
        text = normalize_text(query)
        if not text or limit <= 0:
            return []
        query_vector = self.embedder.embed_text(text)
        now = self.now()
        with self.factory() as session:
            index = self._index(session)
            similarities = dict(index.search(query_vector, len(index)))
            corrections = load_corrections(session)
            rows = self._candidates(session, active, corrections)
            uses = self._recent_uses(session, [scene.id for scene, _ in rows], now)
            planned = self._planned_uses(session, [scene.id for scene, _ in rows], now)
            hits = [
                hit
                for scene, source in rows
                if (
                    hit := self._hit(
                        text,
                        scene,
                        source,
                        similarities,
                        uses,
                        planned,
                        now,
                        active,
                        corrections.get(scene.id),
                    )
                )
            ]
        hits.sort(key=lambda hit: (-hit.score, str(hit.scene_id)))
        return hits[:limit]

    # ------------------------------------------------------------------ steps

    def _index(self, session: Session) -> ExactCosineIndex:
        """The namespace index, rebuilt first when missing or when its fingerprint no longer
        matches the DB mapping (e.g. a slower, stale rebuild landed last)."""
        index = self.store.load()
        if index is not None and index.fingerprint == scene_index_fingerprint(self.store, session):
            return index
        with rebuild_lock(self.store):  # single-flight: concurrent searches rebuild once
            index = self.store.load()
            if index is not None and index.fingerprint == scene_index_fingerprint(
                self.store, session
            ):
                return index
            return rebuild_scene_index(self.store, session)

    def _candidates(
        self,
        session: Session,
        filters: SceneFilters,
        corrections: Mapping[uuid.UUID, SceneCorrection],
    ) -> list[tuple[Scene, SourceVideo]]:
        stmt = (
            select(Scene, SourceVideo)
            .join(SourceVideo, Scene.source_video_id == SourceVideo.id)
            .where(eligible_scene_clause())
            .options(selectinload(Scene.tags))
        )
        if filters.source_ids is not None:
            stmt = stmt.where(Scene.source_video_id.in_(filters.source_ids))
        if filters.exclude_scene_ids:
            stmt = stmt.where(Scene.id.not_in(filters.exclude_scene_ids))
        if filters.min_duration_ms is not None:
            stmt = stmt.where(Scene.end_ms - Scene.start_ms >= filters.min_duration_ms)
        if filters.max_duration_ms is not None:
            stmt = stmt.where(Scene.end_ms - Scene.start_ms <= filters.max_duration_ms)
        if filters.tag:
            clean_tag = filters.tag.strip()
            stmt = stmt.where(
                or_(
                    Scene.tags.any(folded(SceneTag.tag) == fold_text(clean_tag)),
                    Scene.id.in_(_added_matching(corrections, clean_tag, exact=True)),
                )
            )
        if filters.dish:
            # Folded on both sides: Vietnamese capitals match (SQLite ilike folds ASCII only).
            escaped = (
                (fold_text(filters.dish.strip()) or "")
                .replace("\\", "\\\\")
                .replace("%", "\\%")
                .replace("_", "\\_")
            )
            clean_dish = f"%{escaped}%"
            stmt = stmt.where(
                or_(
                    folded(Scene.transcript).like(clean_dish, escape="\\"),
                    Scene.tags.any(folded(SceneTag.tag).like(clean_dish, escape="\\")),
                    folded(SourceVideo.caption).like(clean_dish, escape="\\"),
                    Scene.id.in_(_added_matching(corrections, filters.dish.strip(), exact=False)),
                )
            )
        return [(scene, source) for scene, source in session.execute(stmt)]

    def _recent_uses(
        self, session: Session, scene_ids: list[uuid.UUID], now: datetime
    ) -> Counter[uuid.UUID]:
        if not scene_ids:
            return Counter()
        cutoff = now - timedelta(days=self.settings.search_reuse_window_days)
        stmt = (
            select(SceneUsage.scene_id, func.count())
            .where(SceneUsage.scene_id.in_(scene_ids), SceneUsage.used_at >= cutoff)
            .group_by(SceneUsage.scene_id)
        )
        return Counter({scene_id: int(count) for scene_id, count in session.execute(stmt)})

    def _planned_uses(
        self, session: Session, scene_ids: list[uuid.UUID], now: datetime
    ) -> Counter[uuid.UUID]:
        """Uses by drafts scripted in the reuse window with no `scene_usage` rows yet (rendering
        writes them only after a review-quality render; queued, preview or failed renders
        leave a draft planned)."""
        if not scene_ids:
            return Counter()
        cutoff = now - timedelta(days=self.settings.search_reuse_window_days)
        rendered = (
            select(SceneUsage.id)
            .join(RenderJob, SceneUsage.render_id == RenderJob.id)
            .where(RenderJob.timeline_id == Timeline.id)
            .exists()
        )
        stmt = (
            select(Timeline.data)
            .where(Timeline.created_at >= cutoff, ~rendered)
            .order_by(Timeline.created_at.desc(), Timeline.id)
            .limit(self.settings.search_planned_scan_limit)
        )
        wanted = {str(scene_id): scene_id for scene_id in scene_ids}
        counts: Counter[uuid.UUID] = Counter()
        for data in session.scalars(stmt):
            for key in stored_scene_ids(data) if isinstance(data, dict) else []:
                if key in wanted:
                    counts[wanted[key]] += 1
        return counts

    def _hit(
        self,
        query: str,
        scene: Scene,
        source: SourceVideo,
        similarities: dict[uuid.UUID, float],
        uses: Counter[uuid.UUID],
        planned: Counter[uuid.UUID],
        now: datetime,
        filters: SceneFilters,
        correction: SceneCorrection | None = None,
    ) -> SceneHit | None:
        quality = scene_quality(scene.quality_scores)
        if filters.min_quality is not None and quality < filters.min_quality:
            return None
        born = _aware(source.published_at or source.created_at)
        age_days = max(0.0, (now - born).total_seconds() / 86400)
        if filters.max_source_age_days is not None and age_days > filters.max_source_age_days:
            return None
        recent_uses = uses[scene.id]
        if filters.max_recent_uses is not None and recent_uses > filters.max_recent_uses:
            return None
        if correction is not None and not _filters_still_match(scene, source, filters, correction):
            return None

        similarity = max(0.0, similarities.get(scene.id, 0.0))
        texts = [scene.transcript or ""]
        texts.extend(
            str(span.get("text", "")) for span in (scene.ocr or []) if isinstance(span, dict)
        )
        texts.extend(tag.tag for tag in scene.tags)
        lexical = lexical_overlap(query, corrected_texts(texts, correction))
        if similarity <= 0.0 and lexical <= 0.0:
            return None
        half_life = self.settings.search_recency_half_life_days
        recency = 0.5 ** (age_days / half_life) if half_life > 0 else 1.0
        planned_uses = planned[scene.id]
        saturation = max(1, self.settings.search_reuse_saturation)
        weighted = recent_uses + self.settings.search_weight_planned_use * planned_uses
        reuse = min(1.0, weighted / saturation)
        score = combine_score(
            similarity=similarity,
            lexical=lexical,
            quality=quality,
            recency=recency,
            reuse=reuse,
            weights=self.weights,
        )
        score -= demote_penalty(correction, self.settings.search_feedback_demote)
        return SceneHit(
            scene_id=scene.id,
            source_video_id=scene.source_video_id,
            start_ms=scene.start_ms,
            end_ms=scene.end_ms,
            keyframes=list(scene.keyframes or []),
            transcript=scene.transcript,
            score=score,
            similarity=similarity,
            lexical=lexical,
            quality=quality,
            recency=recency,
            recent_uses=recent_uses,
            planned_uses=planned_uses,
        )
