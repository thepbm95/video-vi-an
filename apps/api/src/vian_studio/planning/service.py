"""Claude planning calls and the draft pipeline (Spec §7.1, §8.4 steps 1-6, §15.3).

`ClaudePlanner` makes the three structured calls (concepts, timeline, editorial QC). Each answer
goes through `schemas.validate_output`; an answer that is not JSON or fails validation gets
exactly ONE repair call (the original prompt + the rejected answer + the validator's errors).
A second failure raises the terminal `ClaudeInvalidOutputError`. Every attempt, failed or not,
becomes an `AiRunRecord` (provider, model, purpose, prompt version, input hash, usage) that the
caller persists into `ai_runs`; prompts themselves are never stored.

`PlanningService.create_draft(pillar=None)`:
1. pillar: explicit, or `PillarSelector` over the recent drafted pillars with the configured
   65/35 weights (deterministic: largest deficit, seeded tie-break; `trend` never automatic);
2. concept call with the brand brief, active approved menu, recent concepts, negative feedback
   (rejected concepts, rejected/revision-requested renders with their hook and scene ids) and
   scene-usage stats; all concepts are stored `proposed`;
3. per concept in Claude's order: retrieval over its scene queries (pillar fallbacks only when
   fewer than 30 scenes come back), scenes of the previous export excluded, best score per scene,
   near ties shuffled per draft, each source's best `planning_source_cap` scenes first, capped at
   `planning_shortlist_max` (60; at least 30 whenever 30 eligible scenes exist). A concept with
   fewer than `planning_min_scenes_per_concept` scenes is `archived` (no real footage for it);
4. timeline call on the locked shortlist (plus resized keyframes of the top scenes), validated
   against it, with every dish claim re-resolved by `ClaimChecker`;
5. a `scripts` row and a `timelines` row (`valid`, or `human_review` when a claim is flagged),
   whose `validation_report` links the AI run (prompt version, model, input hash).
"""

import hashlib
import json
import logging
import random
import uuid
from collections import Counter
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, TypeVar

from pydantic import BaseModel, ValidationError
from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload, sessionmaker

from vian_studio.brand.evidence import EvidenceResolver
from vian_studio.config import Settings, resolve_under_data_root
from vian_studio.domain.enums import (
    AiRunStatus,
    ConceptStatus,
    ContentPillar,
    EvidenceStatus,
    ReviewDecision,
    ScriptStatus,
    TimelineValidationStatus,
)
from vian_studio.domain.errors import IntelligenceDependencyError, UnsafePathError
from vian_studio.domain.menu_messages import MENU_MISSING_MESSAGE
from vian_studio.intelligence.corrections import (
    SceneCorrection,
    corrected_tags,
    load_corrections,
)
from vian_studio.intelligence.dish_labels import load_owner_labels
from vian_studio.intelligence.eligibility import READY_SOURCE_STATUSES, eligible_scene_clause
from vian_studio.intelligence.scene_search import SceneFilters, SceneHit, SceneSearchService
from vian_studio.jobs.runner import sanitize_error
from vian_studio.jobs.schemas import JobContext, JobError, JobHandler, RetryableJobError
from vian_studio.models import (
    AiRun,
    Concept,
    FeedbackItem,
    Job,
    RenderJob,
    Review,
    Scene,
    SceneUsage,
    Script,
    SourceVideo,
    Timeline,
)
from vian_studio.planning.claims import (
    ClaimChecker,
    ClaimVerdict,
    MenuNames,
    menu_terms,
    scene_clip_text,
    verified_dishes,
)
from vian_studio.planning.claude_client import ClaudeCliClient, ClaudeClient, ClaudeRequest
from vian_studio.planning.derive import fill_derived, timeline_answer_schema
from vian_studio.planning.effects import (
    apply_checklist,
    apply_effect_floor,
    apply_house_rules,
    apply_numerals,
    stored_scene_ids,
)
from vian_studio.planning.formats import (
    FORMAT_KEYS,
    FORMATS,
    PILLAR_FORMATS,
    VideoFormat,
    format_of,
    get_format,
    rank_candidates,
    resolve_format,
)
from vian_studio.planning.prompts import (
    CONCEPT_PROMPT_VERSION,
    QC_PROMPT_VERSION,
    SYSTEM_PROMPT,
    TIMELINE_PROMPT_VERSION,
    AudioPolicyNote,
    ConceptRequest,
    EditorialQcRequest,
    MenuEntry,
    ShortlistScene,
    TimelineRequest,
    render_concept_prompt,
    render_qc_prompt,
    render_repair_prompt,
    render_timeline_prompt,
)
from vian_studio.planning.schemas import (
    MAX_TARGET_DURATION_MS,
    MIN_TARGET_DURATION_MS,
    ConceptBatch,
    ConceptDraft,
    EditorialQcResult,
    PlanningContext,
    SceneBounds,
    TimelineDraft,
    json_schema_for,
    salvage_concepts,
    timeline_warnings,
    validate_output,
)
from vian_studio.planning.schemas import (
    Timeline as SchemaTimeline,
)
from vian_studio.planning.shortlist import (
    SHORTLIST_FLOOR,
    boost,
    diversify,
    ensure_share,
    shuffle_near_ties,
    spread_by_source,
)
from vian_studio.rendering.audio_policy import default_music_asset_id
from vian_studio.repositories import (
    BrandSnapshotRepository,
    SceneUsageRepository,
)

logger = logging.getLogger(__name__)

PURPOSE_CONCEPTS = "concept_generate"
PURPOSE_TIMELINE = "timeline_build"
PURPOSE_QC = "editorial_qc"
MAX_REPORTED_ERRORS = 30
# Report/job-result key: ideas dropped from a concept batch, each {index, title, reasons}.
DROPPED_CONCEPTS_KEY = "dropped_concepts"
# What staff read when an answer still fails validation after the repair (the technical detail
# goes to the logs and the AI-run records).
INVALID_OUTPUT_NOTICES = {
    PURPOSE_CONCEPTS: "AI viết ý tưởng chưa đạt yêu cầu sau khi sửa. Bấm Thử lại.",
    PURPOSE_TIMELINE: "AI viết kịch bản chưa đạt yêu cầu sau khi sửa. Bấm Thử lại.",
    PURPOSE_QC: "AI kiểm tra video chưa đạt yêu cầu sau khi sửa. Bấm Thử lại.",
}
REVIEW_REASON_MAX = 200  # same cap as ConceptDraft.human_review_reason
FALLBACK_QUERIES: dict[str, tuple[str, ...]] = {
    "food_craving": (
        "mâm cơm",
        "món ăn cận cảnh",
        "chế biến món ăn",
        "múc gắp rưới món",
        "khách thưởng thức",
        "không gian nhà hàng",
    ),
    "brand_story": (
        "mâm cơm gia đình",
        "bày mâm",
        "bàn tay gắp mời",
        "bữa cơm quây quần",
        "không gian nhà hàng",
    ),
}


class ClaudeInvalidOutputError(JobError):
    """Claude's answer failed validation twice (the first answer plus one repair)."""


class PlanningError(JobError):
    """The draft cannot be planned from the data available (terminal)."""


# "Làm lại kịch bản" of a script that was deleted meanwhile.
REDO_GONE_MESSAGE = "Kịch bản cần làm lại không còn nữa. Tạo ý tưởng mới ở bước ①."


class MenuNotApprovedError(PlanningError):
    """No approved menu with dishes: dish names cannot be checked, so no draft is planned."""


class NotEnoughScenesError(PlanningError):
    """No concept of the pillar found enough eligible scenes."""


# ---------------------------------------------------------------------- AI run records


@dataclass(frozen=True)
class AiRunRecord:
    provider: str
    model: str
    purpose: str
    prompt_version: str
    input_hash: str
    usage: dict[str, Any]
    estimated_cost: float
    result_status: AiRunStatus
    error: str | None = None
    id: uuid.UUID = field(default_factory=uuid.uuid4)


def persist_ai_runs(factory: sessionmaker[Session], records: Sequence[AiRunRecord]) -> None:
    """Store one `ai_runs` audit row per attempt (also used by editorial QC)."""
    if not records:
        return
    with factory() as session:
        session.add_all(
            AiRun(
                id=record.id,
                provider=record.provider,
                model=record.model,
                purpose=record.purpose,
                prompt_version=record.prompt_version,
                input_hash=record.input_hash,
                usage=record.usage,
                estimated_cost=record.estimated_cost,
                result_status=record.result_status,
                error=record.error,
            )
            for record in records
        )
        session.commit()


def _file_digest(path: Path) -> str:
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        return f"missing:{path.name}"


def input_hash(request: ClaudeRequest, model: str) -> str:
    """SHA-256 over everything that determines the answer (prompt, schema, images, model)."""
    payload = {
        "purpose": request.purpose,
        "prompt_version": request.prompt_version,
        "model": model,
        "system": request.system,
        "prompt": request.prompt,
        "schema": request.schema,
        "images": [_file_digest(path) for path in request.images],
    }
    if request.image_scenes:
        payload["image_scenes"] = list(request.image_scenes)
    canonical = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _format_errors(exc: ValidationError) -> list[str]:
    messages: list[str] = []
    for error in exc.errors(include_url=False)[:MAX_REPORTED_ERRORS]:
        location = ".".join(str(part) for part in error["loc"])
        message = str(error["msg"]).removeprefix("Value error, ")
        if error["loc"][-1:] == ("target_duration_ms",) and error["type"] in (
            "greater_than_equal",
            "less_than_equal",
        ):
            # Code sets target_duration_ms to the sum of the clips, so only the clips can fix it.
            message = (
                f"the clips last {error['input']} ms in total; a video lasts "
                f"{MIN_TARGET_DURATION_MS}-{MAX_TARGET_DURATION_MS} ms; add or remove clips"
            )
            location = "timeline.tracks.video"
        messages.append(f"{location}: {message}" if location else message)
    return messages


# ---------------------------------------------------------------------- planner

UNVERIFIED_DISH_HINT = (
    "remove or replace the dish name (in the claim, hook, overlays, caption and voice-over); "
    "use only dish names supported by the text of the candidate scenes (scene_text) used as clips"
)


NAMED_DISH_HINT = (
    "this format needs every item to name a dish, so do not drop the name or use human_review: "
    "use a dish name listed in verified_dishes of a scene in that item and cite that scene"
)


def unverified_dish_problems(
    timeline: SchemaTimeline, checker: Any, *, names_required: bool = False
) -> list[str]:
    """Dish claims that are not `verified` by the clip text. Schema validation lets Claude keep
    them with `human_review=true`, but such a draft cannot be rendered without a person, so the
    planner first asks for a repair that drops or replaces the name. A format whose items must
    each name a dish (`names_required`, Top 3) is told to take the name from `verified_dishes`
    instead: dropping or flagging the name would fail its own rule."""
    hint = NAMED_DISH_HINT if names_required else UNVERIFIED_DISH_HINT
    problems: list[str] = []
    for claim in timeline.claims:
        if claim.kind != "dish_name" or not claim.dish_name:
            continue
        if checker is None:
            status, codes = EvidenceStatus.UNKNOWN, ("no_checker",)
        else:
            decision = checker(claim)
            status, codes = decision.status, decision.codes
        if status is not EvidenceStatus.VERIFIED:
            problems.append(
                f"claims: dish name '{claim.dish_name}' is {status.value} "
                f"({', '.join(codes)}) in the cited clip text; {hint}"
            )
    return problems


def overlap_problems(
    timeline: SchemaTimeline,
    recent: Sequence[Mapping[str, Any]],
    *,
    window: int,
    max_share: float,
) -> list[str]:
    """Problems of a draft that reuses more than `max_share` of its scenes from one of the
    `window` latest drafts (`recent` is newest first)."""
    used = set(timeline.scene_ids)  # panels too; a repeated scene counts once
    if not used:
        return []
    problems: list[str] = []
    for number, item in enumerate(recent[:window], 1):
        shared = used & {str(s) for s in item.get("scene_ids") or []}
        if len(shared) > max_share * len(used):
            problems.append(
                f"timeline: {len(shared)} of {len(used)} scenes were already used by recent draft "
                f"#{number} ({item.get('format')}); pick other scenes from the shortlist so at "
                f"most {round(max_share * 100)}% repeat"
            )
    return problems


def needed_scenes(settings: Settings, fmt: VideoFormat) -> int:
    """Eligible scenes a format needs (the minimum clip need prompts and feasibility use)."""
    return max(settings.planning_min_scenes_per_concept, fmt.min_scenes)


def overlap_avoidable(request: TimelineRequest, settings: Settings) -> bool:
    """Can a draft of the request's format be built from scenes NOT used by the latest
    drafts? With too few fresh scenes in the shortlist a repair cannot succeed, so it is
    not worth a Claude call (the leftover overlap is only a warning)."""
    fmt = resolve_format(request.video_format, request.concept.pillar)
    if fmt is None:
        return True
    recent_used: set[str] = set()
    for item in request.recent_timelines[: settings.planning_overlap_window]:
        recent_used |= {str(s) for s in item.get("scene_ids") or []}
    fresh = {scene.scene_id for scene in request.shortlist} - recent_used
    return len(fresh) >= needed_scenes(settings, fmt)


ModelT = TypeVar("ModelT", bound=BaseModel)


class ClaudePlanner:
    """The three Claude calls; collects an `AiRunRecord` per attempt (`take_runs`)."""

    def __init__(self, client: ClaudeClient, settings: Settings) -> None:
        self.client = client
        self.settings = settings
        self._runs: list[AiRunRecord] = []
        # Id of the attempt whose answer the last call returned (the first draft when a repair
        # failed or broke it): the audit trail must point at the kept draft. Cleared by every
        # call, so it is None after a call that raised.
        self.kept_run_id: uuid.UUID | None = None
        # Ideas the last concept call dropped from its batch (see `salvage_concepts`).
        self.dropped_concepts: list[dict[str, Any]] = []
        # What `fill_derived` adjusted in each attempt's answer (planning/derive.py), by run id.
        self._notes: dict[uuid.UUID, list[str]] = {}

    @property
    def derived_notes(self) -> list[str]:
        """The adjustments made to the answer the last call kept (empty: none)."""
        return self._notes.get(self.kept_run_id, []) if self.kept_run_id is not None else []

    def take_runs(self) -> list[AiRunRecord]:
        runs, self._runs = self._runs, []
        return runs

    def generate_concepts(self, request: ConceptRequest) -> ConceptBatch:
        """3-5 ideas, as asked of Claude. When the repaired answer still fails only on some ideas
        (a hook over the word limit, ...), those ideas are dropped and listed in
        `dropped_concepts`, so the batch may hold fewer than 3 (at least one)."""
        ctx = PlanningContext(pillar=request.pillar, format_candidates=request.format_options)
        self.dropped_concepts = []

        def salvage(data: Any) -> ConceptBatch | None:
            rescued = salvage_concepts(data, ctx)
            if rescued is None:
                return None
            self.dropped_concepts = rescued.dropped
            # Each idea is validated; only the batch's 3-idea minimum is waived.
            return ConceptBatch.model_construct(concepts=rescued.concepts)

        return self._structured(
            ConceptBatch,
            ctx,
            purpose=PURPOSE_CONCEPTS,
            prompt_version=CONCEPT_PROMPT_VERSION,
            prompt=render_concept_prompt(request),
            images=(),
            model=self.settings.claude_model or None,
            salvage=salvage,
        )

    def timeline_context(self, request: TimelineRequest) -> PlanningContext:
        refs = {f"menu_item:{entry.id}" for entry in request.menu}
        refs |= {f"brand_fact:{fact['id']}" for fact in request.brand_facts if "id" in fact}
        refs |= {
            f"scene_text:{scene.scene_id}"
            for scene in request.shortlist
            # A scene the owner confirmed for a dish is citable without any text.
            if scene.transcript or scene.ocr_text or scene.verified_dishes
        }
        return PlanningContext(
            pillar=request.concept.pillar,
            concept_id=request.concept_id,
            scenes={
                s.scene_id: SceneBounds(s.start_ms, s.end_ms, s.source_video_id)
                for s in request.shortlist
            },
            evidence_refs=frozenset(refs),
            dish_checker=request.dish_checker,
            menu_terms=dict(request.menu_terms),
            voiceover_allowed=request.voiceover_allowed,
            video_format=request.video_format,
        )

    def build_timeline(self, request: TimelineRequest) -> TimelineDraft:
        check_overlap = overlap_avoidable(request, self.settings)
        fmt = resolve_format(request.video_format, request.concept.pillar)
        min_dishes = fmt.min_dishes if fmt is not None else 0
        ctx = self.timeline_context(request)
        # Off: today's schema and prompt. On: the planner writes the compact answer and the
        # recorded prompt version says so, to compare ai_runs (settings.planning_compact_answer).
        compact = self.settings.planning_compact_answer
        return self._structured(
            TimelineDraft,
            ctx,
            purpose=PURPOSE_TIMELINE,
            prompt_version=TIMELINE_PROMPT_VERSION + ("+compact" if compact else ""),
            prompt=render_timeline_prompt(request, compact=compact),
            images=tuple(path for _, path in request.images),
            model=self.settings.claude_model or None,
            image_scenes=tuple(scene_id for scene_id, _ in request.images),
            soft_check=lambda draft: (
                unverified_dish_problems(
                    draft.timeline, request.dish_checker, names_required=min_dishes > 0
                )
                + (
                    overlap_problems(
                        draft.timeline,
                        request.recent_timelines,
                        window=self.settings.planning_overlap_window,
                        max_share=self.settings.planning_overlap_max,
                    )
                    if check_overlap
                    else []
                )
            ),
            min_dishes=min_dishes,
            prepare=lambda data: fill_derived(data, ctx),
            schema=timeline_answer_schema() if compact else None,
            compact_repair=compact,
        )

    def editorial_qc(self, request: EditorialQcRequest) -> EditorialQcResult:
        return self._structured(
            EditorialQcResult,
            PlanningContext(pillar=request.pillar),
            purpose=PURPOSE_QC,
            prompt_version=QC_PROMPT_VERSION,
            prompt=render_qc_prompt(request),
            images=request.storyboard[: self.settings.claude_max_images],
            model=self.settings.claude_qc_model or self.settings.claude_model or None,
        )

    def _structured(
        self,
        model_cls: type[ModelT],
        ctx: PlanningContext,
        *,
        purpose: str,
        prompt_version: str,
        prompt: str,
        images: tuple[Path, ...],
        model: str | None,
        image_scenes: tuple[str, ...] = (),
        soft_check: Callable[[ModelT], list[str]] | None = None,
        salvage: Callable[[Any], ModelT | None] | None = None,
        min_dishes: int = 0,
        prepare: Callable[[Any], tuple[Any, list[str]]] | None = None,
        schema: dict[str, Any] | None = None,
        compact_repair: bool = False,
    ) -> ModelT:
        """Call, validate, and on failure repair ONCE.

        `prepare` turns the model's answer into the shape that is validated and returns notes on
        what it adjusted (the timeline: `fill_derived`); it runs on every attempt, never raises,
        and its notes are kept per attempt (`derived_notes`) and added to the repair errors.
        `schema` replaces the model's JSON schema (the compact timeline answer);
        `compact_repair` words the repair advice for beats without scene ids.

        `soft_check` lists problems of an answer that is valid but not good enough (for example
        a dish name without evidence). They trigger the repair like validation errors, but if
        the repair does not clear them, or breaks the answer, the first valid answer is returned
        and the caller marks it for human review instead of losing the draft.

        `salvage` turns an answer still invalid after the repair into the usable part of it
        (None: nothing usable); the repaired answer is tried first, then the first one."""
        schema = schema if schema is not None else json_schema_for(model_cls)
        current = prompt
        self.kept_run_id = None
        self._notes = {}
        fallback: ModelT | None = None
        fallback_run_id: uuid.UUID | None = None
        first_answer: tuple[Any, uuid.UUID | None] = (None, None)
        for attempt in (1, 2):
            request = ClaudeRequest(
                purpose=purpose,
                prompt_version=prompt_version,
                system=SYSTEM_PROMPT,
                prompt=current,
                schema=schema,
                images=images,
                model=model,
                image_scenes=image_scenes,
            )
            configured = model or self.client.model
            digest = input_hash(request, configured)
            try:
                result = self.client.complete_json(request)
            except Exception as exc:
                self._record(
                    purpose,
                    prompt_version,
                    digest,
                    configured,
                    AiRunStatus.FAILED,
                    attempt,
                    error=sanitize_error(f"{type(exc).__name__}: {exc}"),
                )
                if attempt == 2 and fallback is not None:
                    # The repair is only a refinement: a limit or crash there must not throw
                    # away a valid first draft (the job would retry and spend more calls).
                    logger.warning(
                        "%s repair failed (%s); keeping the first draft",
                        purpose,
                        type(exc).__name__,
                    )
                    self.kept_run_id = fallback_run_id
                    return fallback
                raise
            errors: list[str] = []
            value: ModelT | None = None
            notes: list[str] = []
            if result.data is None:
                errors = ["the answer is not valid JSON; return exactly one JSON object"]
            else:
                answer = result.data
                if prepare is not None:
                    answer, notes = prepare(answer)
                try:
                    value = validate_output(model_cls, answer, ctx)
                except ValidationError as exc:
                    errors = _format_errors(exc)
            soft = soft_check(value) if value is not None and soft_check is not None else []
            usage = {
                **result.usage,
                "attempt": attempt,
                "latency_ms": result.latency_ms,
                "num_turns": result.num_turns,
            }
            retry = bool(errors) or (bool(soft) and attempt == 1)
            self._record(
                purpose,
                prompt_version,
                digest,
                result.model,
                AiRunStatus.INVALID_OUTPUT if retry else AiRunStatus.SUCCEEDED,
                attempt,
                usage=usage,
                cost=result.cost_usd,
                provider=result.provider,
                error=sanitize_error("; ".join(errors or soft)) if errors or soft else None,
            )
            if notes:
                self._notes[self._runs[-1].id] = notes
            if value is not None and not retry:
                self.kept_run_id = self._runs[-1].id
                return value
            if attempt == 2:
                if fallback is not None:
                    logger.warning("%s repair broke the answer; keeping the first draft", purpose)
                    self.kept_run_id = fallback_run_id
                    return fallback
                detail = sanitize_error(
                    f"{purpose}: Claude output failed validation after one repair attempt: "
                    + "; ".join(errors)
                )
                if salvage is not None:
                    for data, run_id in ((result.data, self._runs[-1].id), first_answer):
                        rescued = salvage(data) if data is not None else None
                        if rescued is not None:
                            logger.warning("%s; keeping the valid part", detail)
                            self.kept_run_id = run_id
                            return rescued
                raise ClaudeInvalidOutputError(detail, notice=INVALID_OUTPUT_NOTICES.get(purpose))
            first_answer = (result.data, self._runs[-1].id)
            if value is not None:
                fallback = value
                fallback_run_id = self._runs[-1].id
                errors = soft
            logger.warning(
                "%s answer rejected (%d errors); one repair attempt", purpose, len(errors)
            )
            errors = errors + [f"note (auto-adjusted): {note}" for note in notes]
            # What the model wrote (compact when it wrote the compact form), not its expansion.
            previous = result.text
            if prepare is not None and result.data is not None:
                previous = json.dumps(result.data, ensure_ascii=False, separators=(",", ":"))
            current = render_repair_prompt(
                prompt, previous, errors, min_dishes=min_dishes, compact=compact_repair
            )
        raise AssertionError("unreachable")

    def _record(
        self,
        purpose: str,
        prompt_version: str,
        digest: str,
        model: str,
        status: AiRunStatus,
        attempt: int,
        *,
        usage: dict[str, Any] | None = None,
        cost: float | None = None,
        provider: str | None = None,
        error: str | None = None,
    ) -> None:
        self._runs.append(
            AiRunRecord(
                provider=provider or self.client.provider,
                model=model,
                purpose=purpose,
                prompt_version=prompt_version,
                input_hash=digest,
                usage=usage if usage is not None else {"attempt": attempt},
                estimated_cost=cost or 0.0,
                result_status=status,
                error=error,
            )
        )


# ---------------------------------------------------------------------- pillar selection


class PillarSelector:
    """Deterministic mix: pick the pillar furthest below its share (largest deficit
    `weight * (n + 1) - count`) of the history; ties go to the seeded `rng`. Over any run the
    count of each pillar stays within one draft of its quota (20 drafts at 65/35 -> 13/7)."""

    def __init__(self, weights: Mapping[ContentPillar, float], rng: random.Random) -> None:
        total = sum(weight for weight in weights.values() if weight > 0)
        if total <= 0:
            raise ValueError("at least one pillar weight must be positive")
        self.weights = {p: w / total for p, w in weights.items() if w > 0}
        self.rng = rng

    def choose(self, history: Sequence[ContentPillar]) -> ContentPillar:
        counts = Counter(p for p in history if p in self.weights)
        n = sum(counts.values()) + 1
        deficits = {p: w * n - counts[p] for p, w in self.weights.items()}
        best = max(deficits.values())
        tied = sorted(p for p, d in deficits.items() if best - d < 1e-9)
        return tied[0] if len(tied) == 1 else self.rng.choice(tied)

    def ranked(self, history: Sequence[ContentPillar]) -> list[ContentPillar]:
        """`choose(history)` first, then the other pillars by decreasing deficit (fallbacks)."""
        first = self.choose(history)
        counts = Counter(p for p in history if p in self.weights)
        n = sum(counts.values()) + 1
        rest = sorted(
            (p for p in self.weights if p is not first),
            key=lambda p: (-(self.weights[p] * n - counts[p]), p.value),
        )
        return [first, *rest]


# ---------------------------------------------------------------------- service


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


# Said with every "not enough dishes" refusal: what counts as a named dish (claims.verified_dishes).
DISH_NAME_TIP = "Tên món phải ghi đúng như trong thực đơn; sai dấu hay thiếu chữ thì chưa tính."


@dataclass(frozen=True)
class LibraryStats:
    """Eligible scenes in a scope and the approved menu dishes their clip text names."""

    scenes: int
    dishes: frozenset[str]


def _with_default_format(batch: ConceptBatch, default: str) -> ConceptBatch:
    """Concepts that named no format get the first offered one (stored with the concept)."""
    return batch.model_copy(
        update={
            "concepts": [
                c if c.format is not None else c.model_copy(update={"format": default})
                for c in batch.concepts
            ]
        }
    )


def _place_text(timeline: SchemaTimeline, fmt: VideoFormat | None) -> SchemaTimeline:
    """Body overlays without a position get the format's one, stored in the data so the
    renderer needs no format."""
    if fmt is None or fmt.text_position is None:
        return timeline
    text = [
        overlay.model_copy(update={"position": fmt.text_position})
        if overlay.style == "body" and overlay.position is None
        else overlay
        for overlay in timeline.tracks.text
    ]
    return timeline.model_copy(update={"tracks": timeline.tracks.model_copy(update={"text": text})})


def _default_end_card(timeline: SchemaTimeline, fmt: VideoFormat | None) -> SchemaTimeline:
    """An `end_card` Claude left null gets the format's default, stored in the data so the
    renderer needs no format (old timelines without the field never get a card)."""
    if timeline.end_card is not None or fmt is None:
        return timeline
    return timeline.model_copy(update={"end_card": fmt.end_card_default})


SCOPE_KEY = "_scope"
SOURCE_MODES = ("all", "new", "mixed", "pick")
DEFAULT_NEW_DAYS = 14


@dataclass(frozen=True)
class DraftScope:
    """One batch of clips planned on its own: only scenes of `source_ids` may be shortlisted
    (`None` = the whole library) and `note` is the owner's context for the batch (for example the
    new dish being introduced), given to Claude as `campaign_note`. `mode` says how the clips were
    chosen ("Tất cả", "Chỉ clip mới" within `days`, "Mới + cũ" with `fresh_ids` favoured, or
    "Tự chọn clip"). `restored` = remembered by an idea (scripting it later or a revision: staff
    cannot change it, so refusals say to make a new idea); `gone` = picked clips left out
    because they were deleted or are no longer ready."""

    source_ids: frozenset[uuid.UUID] | None = None
    note: str = ""
    mode: str = "all"
    days: int | None = None
    fresh_ids: frozenset[uuid.UUID] = frozenset()
    restored: bool = False
    gone: int = 0


STALE_PICK_MESSAGE = (
    "Các clip đã chọn không còn dùng được (đã xoá hoặc chưa xử lý xong). Tạo ý tưởng mới và "
    "chọn lại clip."
)
BROKEN_SCOPE_MESSAGE = (
    "Nguồn clip đã lưu của ý tưởng này bị hỏng. Tạo ý tưởng mới và chọn lại nguồn clip."
)
# `code: text` like every other warning; the web shows the code in plain words.
GONE_CLIPS_WARNING = (
    "scope_clips_gone: {n} clip đã chọn không còn dùng được nên không có trong video."
)


def _stored_ids(raw: object) -> frozenset[uuid.UUID]:
    if not isinstance(raw, list):
        raise PlanningError(BROKEN_SCOPE_MESSAGE)
    try:
        return frozenset(uuid.UUID(str(item)) for item in raw)
    except ValueError as exc:
        raise PlanningError(BROKEN_SCOPE_MESSAGE) from exc


def restore_scope(session: Session, remembered: object) -> DraftScope | None:
    """The clip source an idea remembers (`Concept.data["_scope"]`), for scripting it later or
    planning a revision of its draft. Picked clips that were deleted or are no longer ready are
    dropped; when none is left the draft cannot stay inside the pick and is refused."""
    if remembered is None:
        return None
    if not isinstance(remembered, Mapping):
        raise PlanningError(BROKEN_SCOPE_MESSAGE)
    raw_ids = remembered.get("source_ids")
    source_ids = _stored_ids(raw_ids) if raw_ids is not None else None
    raw_fresh = remembered.get("fresh_ids")
    fresh_ids = _stored_ids(raw_fresh) if raw_fresh is not None else frozenset()
    mode = remembered.get("mode") or "all"
    if mode not in SOURCE_MODES:
        raise PlanningError(BROKEN_SCOPE_MESSAGE)
    days = remembered.get("days")
    if days is not None and (not isinstance(days, int) or isinstance(days, bool) or days < 1):
        raise PlanningError(BROKEN_SCOPE_MESSAGE)
    gone = 0
    if mode == "pick":
        if not source_ids:  # a pick always stores the clips it picked
            raise PlanningError(BROKEN_SCOPE_MESSAGE)
        ready = frozenset(
            session.scalars(
                select(SourceVideo.id).where(
                    SourceVideo.id.in_(source_ids),
                    SourceVideo.import_status.in_(READY_SOURCE_STATUSES),
                )
            )
        )
        if not ready:
            raise PlanningError(STALE_PICK_MESSAGE)
        gone = len(source_ids - ready)
        source_ids = ready
    return DraftScope(
        source_ids=source_ids,
        note=str(remembered.get("note") or ""),
        mode=str(mode),
        days=days,
        fresh_ids=fresh_ids,
        restored=True,
        gone=gone,
    )


_SCOPE_TAILS = {
    "new": "Chọn Mới + cũ hoặc nhập thêm clip.",
    "pick": "Chọn thêm clip.",
}
# A remembered clip source (a revision) cannot be changed by staff: a new idea can.
_RESTORED_SCOPE_TAILS = {
    "new": "Tạo ý tưởng mới với Mới + cũ, hoặc nhập thêm clip.",
    "pick": "Tạo ý tưởng mới và chọn thêm clip.",
}


def _scope_tail(scope: DraftScope | None, default: str) -> str:
    """What staff can do when the clip source is short of scenes."""
    if scope is None:
        return default
    tails = _RESTORED_SCOPE_TAILS if scope.restored else _SCOPE_TAILS
    return tails.get(scope.mode, default)


class PlanningService:
    def __init__(
        self,
        settings: Settings,
        factory: sessionmaker[Session],
        planner: ClaudePlanner,
        search: SceneSearchService,
        resolver: EvidenceResolver,
        *,
        rng: random.Random | None = None,
        now: Callable[[], datetime] | None = None,
    ) -> None:
        self.settings = settings
        self.factory = factory
        self.planner = planner
        self.search = search
        self.resolver = resolver
        self.rng = rng or random.Random(settings.planning_seed)
        self.now = now or (lambda: datetime.now(UTC))

    def pillar_weights(self) -> dict[ContentPillar, float]:
        return {
            ContentPillar.FOOD_CRAVING: self.settings.pillar_weight_food_craving,
            ContentPillar.BRAND_STORY: self.settings.pillar_weight_brand_story,
        }

    # ------------------------------------------------------------------ pipeline

    def resolve_scope(self, caption_prefix: str, note: str = "") -> DraftScope:
        """The batch of clips whose caption (the file name without its extension) starts with
        `caption_prefix`."""
        prefix = caption_prefix.strip()
        with self.factory() as session:
            ids = frozenset(
                session.scalars(
                    select(SourceVideo.id).where(
                        SourceVideo.caption.startswith(prefix, autoescape=True)
                    )
                )
            )
        if not prefix or not ids:
            raise PlanningError(f"không có clip nào có tên bắt đầu bằng '{prefix}'")
        return DraftScope(source_ids=ids, note=note.strip())

    def build_scope(
        self,
        *,
        mode: str = "all",
        days: int | None = None,
        source_ids: Sequence[uuid.UUID] = (),
        caption_prefix: str = "",
        note: str = "",
    ) -> DraftScope:
        """The clips a draft may use. "new" = clips imported (`SourceVideo.created_at`, not the
        publish date) in the last `days`; "mixed" = every clip, the new ones favoured; "pick" =
        exactly the picked clips, each one analysed. `caption_prefix` (the old batch filter)
        narrows any mode."""
        if mode not in SOURCE_MODES:
            raise PlanningError("cách chọn nguồn clip này không có")
        if days is not None and (isinstance(days, bool) or days < 1):
            raise PlanningError("số ngày tính clip mới phải lớn hơn 0")
        prefix = caption_prefix.strip()
        base = self.resolve_scope(prefix, note).source_ids if prefix else None
        window = days or DEFAULT_NEW_DAYS
        cutoff = self.now() - timedelta(days=window)
        wanted = frozenset(source_ids)
        with self.factory() as session:
            recent = frozenset(
                session.scalars(select(SourceVideo.id).where(SourceVideo.created_at >= cutoff))
            )
            ready = frozenset(
                session.scalars(
                    select(SourceVideo.id).where(
                        SourceVideo.id.in_(wanted),
                        SourceVideo.import_status.in_(READY_SOURCE_STATUSES),
                    )
                )
            )

        def within(ids: frozenset[uuid.UUID]) -> frozenset[uuid.UUID]:
            return ids if base is None else ids & base

        clean_note = note.strip()
        if mode == "new":
            ids = within(recent)
            if not ids:
                raise PlanningError(
                    f"Chưa có clip nào nhập trong {window} ngày qua. Chọn Mới + cũ hoặc nhập thêm "
                    "clip."
                )
            return DraftScope(source_ids=ids, note=clean_note, mode="new", days=window)
        if mode == "mixed":
            return DraftScope(
                source_ids=base,
                note=clean_note,
                mode="mixed",
                days=window,
                fresh_ids=within(recent),
            )
        if mode == "pick":
            if not wanted or ready != wanted:
                raise PlanningError(
                    "Có clip đã chọn không còn trong kho hoặc chưa xử lý xong. Chọn lại clip."
                )
            if not within(wanted):
                raise PlanningError(
                    f"Không clip nào đã chọn có tên bắt đầu bằng '{prefix}'. Chọn lại clip."
                )
            return DraftScope(source_ids=within(wanted), note=clean_note, mode="pick")
        return DraftScope(source_ids=base, note=clean_note)

    def create_draft(
        self,
        pillar: ContentPillar | None = None,
        *,
        scope: DraftScope | None = None,
        video_format: str | None = None,
    ) -> Timeline:
        """Plan one draft. An explicit pillar is planned as is. An automatic pick falls back
        to the next pillar when no concept of the picked one finds enough scenes, so a pillar
        without footage can never block the other one forever. An explicit `video_format`
        decides the pillar when none is given (its first pillar)."""
        weights = self.pillar_weights()
        history = self._recent_pillars()
        from_format = False
        if video_format is not None:
            fmt = get_format(video_format)
            if fmt is None:
                raise PlanningError("kiểu video này không có trong danh mục")
            if pillar is None:
                pillar = ContentPillar(fmt.pillars[0])
                from_format = True  # the pillar follows the format; staff did not choose it
            elif pillar.value not in fmt.pillars:
                raise PlanningError(f"Kiểu “{fmt.name}” không hợp với chủ đề đã chọn.")
        if pillar is not None:
            if pillar not in weights:
                raise PlanningError(f"pillar '{pillar}' is not an automatic content pillar")
            return self._plan(
                pillar,
                weights,
                history,
                explicit=not from_format,
                fallback_from=[],
                scope=scope,
                forced_format=video_format,
                from_format=from_format,
            )
        candidates = PillarSelector(weights, self.rng).ranked(history)
        tried: list[ContentPillar] = []
        for index, candidate in enumerate(candidates):
            try:
                return self._plan(
                    candidate, weights, history, explicit=False, fallback_from=tried, scope=scope
                )
            except NotEnoughScenesError:
                if index == len(candidates) - 1:
                    raise
                logger.warning("pillar %s lacks footage; falling back", candidate.value)
                tried = [*tried, candidate]
        raise AssertionError("unreachable")

    def _plan(
        self,
        pillar: ContentPillar,
        weights: dict[ContentPillar, float],
        history: list[ContentPillar],
        *,
        explicit: bool,
        fallback_from: list[ContentPillar],
        scope: DraftScope | None = None,
        forced_format: str | None = None,
        from_format: bool = False,
    ) -> Timeline:
        if not self._menu_terms():
            # Fail closed before spending a Claude call on a draft the dish guard cannot check.
            raise MenuNotApprovedError(MENU_MISSING_MESSAGE)
        menu = self._menu()
        feedback = self._negative_feedback()
        stats = self._library_stats(scope, menu)
        format_history = self._recent_formats()
        # Hints name other formats of the pillar staff chose; otherwise any format may help.
        hint_pillar = pillar.value if explicit else None
        if forced_format is not None:
            forced = FORMATS[forced_format]
            if not self._fits(forced, stats):
                # Refused before any Claude call, in words staff can act on.
                raise NotEnoughScenesError(
                    self._shortage_message(forced, stats, scope, pillar=hint_pillar)
                )
            offered = [forced_format]
        else:
            feasible = {
                key
                for key in PILLAR_FORMATS[pillar.value]
                if self._feasible(FORMATS[key], stats, scope)
            }
            offered = rank_candidates(
                pillar.value,
                format_history,
                feasible,
                limit=self.settings.planning_format_candidates,
            )
            if not offered:
                legacy = resolve_format(None, pillar.value)
                assert legacy is not None
                raise NotEnoughScenesError(
                    self._shortage_message(legacy, stats, scope, pillar=hint_pillar)
                )
        concept_request = ConceptRequest(
            pillar=pillar.value,
            pillar_mix={p.value: w for p, w in weights.items()},
            brand_brief=self.settings.brand_brief,
            count=self.settings.planning_concept_count,
            recent_pillars=tuple(p.value for p in history),
            menu=menu,
            recent_concepts=self._recent_concepts(),
            negative_feedback=feedback,
            scene_usage=self._scene_usage(),
            audio_policy=self._audio_policy(),
            campaign_note=scope.note if scope else "",
            format_options=tuple(offered),
        )
        try:
            batch = self.planner.generate_concepts(concept_request)
        finally:
            concept_runs = self._persist_runs()
        dropped = list(self.planner.dropped_concepts)
        batch = _with_default_format(batch, offered[0])
        concept_ids = self._persist_concepts(batch, scope)

        excluded = self._previous_export_scenes()
        rejected = {
            scene_id
            for item in feedback
            for scene_id in item.get("scene_ids", [])
            # A "Yêu cầu sửa" note asks for a fix: its scenes are not rejected.
            if item["kind"] == "rejected_render"
        }
        chosen: tuple[uuid.UUID, ConceptDraft, list[ShortlistScene]] | None = None
        closest: tuple[VideoFormat, LibraryStats] | None = None
        for concept_id, draft in zip(concept_ids, batch.concepts, strict=True):
            fmt = resolve_format(draft.format, pillar.value)
            assert fmt is not None
            shortlist = self._shortlist(
                draft,
                pillar,
                excluded,
                rejected,
                scope,
                seed_key=str(concept_id),
                minimum=self._needed_scenes(fmt),
                min_dishes=fmt.min_dishes,
                menu=menu,
            )
            if self._concept_fits(fmt, shortlist, menu):
                chosen = (concept_id, draft, shortlist)
                break
            logger.info("concept %s dropped: %d eligible scenes", concept_id, len(shortlist))
            self._set_concept_status(concept_id, ConceptStatus.ARCHIVED)
            stats = self._shortlist_stats(shortlist, menu)
            if closest is None or stats.scenes > closest[1].scenes:
                closest = (fmt, stats)
        if chosen is None:
            if closest is None:  # no concept at all: judged as the pillar's own formula
                legacy = resolve_format(None, pillar.value)
                assert legacy is not None
                closest = (legacy, LibraryStats(0, frozenset()))
            raise NotEnoughScenesError(
                self._concepts_shortage_message(*closest, scope, pillar=hint_pillar)
            )
        concept_id, draft, shortlist = chosen
        return self._script_concept(
            concept_id,
            draft,
            shortlist,
            pillar=pillar,
            weights=weights,
            history=history,
            explicit=explicit,
            fallback_from=fallback_from,
            menu=menu,
            feedback=feedback,
            concept_runs=concept_runs,
            scope=scope,
            from_format=from_format,
            format_selection={
                "selected": draft.format,
                "explicit": forced_format is not None,
                "candidates": offered,
                "recent_formats": format_history[:8],
            },
            extra_report={DROPPED_CONCEPTS_KEY: dropped} if dropped else None,
        )

    @staticmethod
    def _named_dishes(
        shortlist: Sequence[ShortlistScene], menu: tuple[MenuEntry, ...]
    ) -> frozenset[str]:
        """Distinct menu dishes the shortlisted scenes can name: the union of their
        `verified_dishes` (`_shortlist` decided them with the dish_name claim check, Báo sai
        removals included). `menu` is the one the shortlist was built with."""
        return frozenset(name for scene in shortlist for name in scene.verified_dishes)

    def _shortlist_stats(
        self, shortlist: Sequence[ShortlistScene], menu: tuple[MenuEntry, ...]
    ) -> LibraryStats:
        return LibraryStats(len(shortlist), self._named_dishes(shortlist, menu))

    def _concept_fits(
        self,
        fmt: VideoFormat,
        shortlist: Sequence[ShortlistScene],
        menu: tuple[MenuEntry, ...],
    ) -> bool:
        """Has one concept's shortlist the scenes and named dishes its format needs? The one
        per-concept check, for a new draft (`_plan`) and a stored idea
        (`script_existing_concept`)."""
        return self._fits(fmt, self._shortlist_stats(shortlist, menu))

    def _script_concept(
        self,
        concept_id: uuid.UUID,
        draft: ConceptDraft,
        shortlist: list[ShortlistScene],
        *,
        pillar: ContentPillar,
        weights: dict[ContentPillar, float],
        history: list[ContentPillar],
        explicit: bool,
        fallback_from: list[ContentPillar],
        menu: tuple[MenuEntry, ...],
        feedback: Sequence[dict[str, Any]],
        concept_runs: list[Any],
        scope: DraftScope | None = None,
        format_selection: dict[str, Any] | None = None,
        from_format: bool = False,
        restore_status: ConceptStatus = ConceptStatus.PROPOSED,
        extra_report: Mapping[str, Any] | None = None,
        revision: dict[str, Any] | None = None,
        revision_of: uuid.UUID | None = None,
    ) -> Timeline:
        """Write the script (timeline) of one chosen concept: the Claude call and its checks."""
        fmt = resolve_format(draft.format, pillar.value)
        assert fmt is not None
        selection = format_selection or {
            "selected": fmt.key,
            "explicit": True,
            "candidates": [fmt.key],
            "recent_formats": self._recent_formats()[:8],
        }
        self._set_concept_status(concept_id, ConceptStatus.SCRIPTING)

        checker = ClaimChecker(
            self.resolver,
            {
                s.scene_id: scene_clip_text(s.transcript, [{"text": s.ocr_text or ""}])
                for s in shortlist
            },
            {s.scene_id: s.not_dishes for s in shortlist if s.not_dishes},
            # The owner's decisions come from the shortlist itself: the names Claude was shown in
            # `verified_dishes` and the check on its answer are one set (no second database read).
            owner={s.scene_id: s.owner_dishes for s in shortlist if s.owner_dishes is not None},
        )
        timeline_request = TimelineRequest(
            concept_id=str(concept_id),
            concept=draft,
            shortlist=tuple(shortlist),
            voiceover_allowed=self.rng.random() < self.settings.voiceover_draft_share,
            menu=menu,
            negative_feedback=tuple(feedback),
            images=self._images(shortlist),
            dish_checker=checker,
            # Every approved-snapshot item, whatever its status: naming a provisional or
            # conflicting dish without a claim must be caught too.
            menu_terms=self._menu_terms(),
            audio_policy=self._audio_policy(),
            campaign_note=scope.note if scope else "",
            video_format=fmt.key,
            # A revision may reuse the scenes of the version it fixes.
            recent_timelines=self._recent_timelines(skip=revision_of),
            overlap_window=self.settings.planning_overlap_window,
            overlap_max=self.settings.planning_overlap_max,
            revision=revision,
        )
        try:
            result = self.planner.build_timeline(timeline_request)
        except BaseException as exc:
            self._persist_runs()
            self._set_concept_status(concept_id, restore_status)
            # The idea is saved: a job that runs again (a Claude wait, a transient error) scripts
            # this same idea instead of asking for a new batch (no duplicate ideas).
            setattr(exc, RESUME_CONCEPT_ATTR, concept_id)
            raise
        # Every draft shows its format's effects: what Claude left plain gets the format's
        # gentle default (planning/effects.py); Claude's own choices are kept. Then the house
        # rules trim what breaks the editing limits; they record it, never reject.
        timeline, house_fixes = apply_house_rules(apply_effect_floor(result.timeline, fmt), fmt)
        # Code-only numerals ("Số lớn", Top 3) come after the rules, so a collage they made single
        # is eligible; their fix codes join the same list.
        timeline, numeral_fixes = apply_numerals(timeline, result.beats, fmt)
        house_fixes += numeral_fixes
        # The checklist ticks ("Danh sách tích món") are code-only too, set from the dishes the
        # timeline verified; the rules and the numerals have already decided which clips stay.
        timeline, checklist_fixes = apply_checklist(timeline, fmt)
        house_fixes += checklist_fixes
        result = result.model_copy(update={"timeline": timeline})
        kept_run_id = self.planner.kept_run_id
        derived_notes = list(self.planner.derived_notes)
        runs = self._persist_runs()
        kept = next((run for run in runs if run.id == kept_run_id), runs[-1])
        ctx = self.planner.timeline_context(timeline_request)
        leftover = overlap_problems(
            result.timeline,
            timeline_request.recent_timelines,
            window=self.settings.planning_overlap_window,
            max_share=self.settings.planning_overlap_max,
        )
        report = {
            "ai_run_id": str(kept.id),
            "provider": kept.provider,
            "prompt_version": kept.prompt_version,
            "model": kept.model,
            "input_hash": kept.input_hash,
            "kept_attempt": kept.usage.get("attempt"),
            "concept_ai_run_id": str(concept_runs[-1].id) if concept_runs else None,
            "attempts": len(runs),
            "pillar_selection": {
                "selected": pillar.value,
                "explicit": explicit,
                "from_format": from_format,
                "weights": {p.value: w for p, w in weights.items()},
                "recent_pillars": [p.value for p in history],
                "fallback_from": [p.value for p in fallback_from],
            },
            "format": fmt.key,
            "format_selection": {**selection, "selected": fmt.key},
            "concept_human_review": draft.human_review,
            "concept_review_reason": _plain_reason(draft.human_review_reason)
            if draft.human_review
            else None,
            "voiceover_allowed": timeline_request.voiceover_allowed,
            "shortlist": [scene.scene_id for scene in shortlist],
            "beats": [beat.model_dump(mode="json") for beat in result.beats],
            "repetition_warnings": leftover,
            "house_fixes": house_fixes,
            **({"derived": derived_notes} if derived_notes else {}),
            **(
                {"scope_warnings": [GONE_CLIPS_WARNING.format(n=scope.gone)]}
                if scope is not None and scope.gone
                else {}
            ),
            **(extra_report or {}),
        }
        return self._persist_timeline(concept_id, result, checker, ctx, report)

    def script_existing_concept(
        self, concept_id: uuid.UUID, *, scope: DraftScope | None = None
    ) -> Timeline:
        """Plan the script of an idea that was proposed earlier but never scripted (one Claude call
        for the timeline; the concept itself is not asked for again)."""
        return self._script_stored_concept(concept_id, scope=scope)

    def redo_script(
        self,
        timeline_id: uuid.UUID,
        exclude_scene_ids: frozenset[uuid.UUID] = frozenset(),
        *,
        concept_id: uuid.UUID | None = None,
    ) -> Timeline:
        """The "Làm lại kịch bản" action after a Báo sai: script the reported draft's idea again
        (one Claude call, the timeline; no new concepts) inside the clips the idea remembers and in
        its video format, without `exclude_scene_ids` in this shortlist. The reported draft is
        kept; the new one records `redo_of`. `concept_id` (carried by the redo job) is used when
        the reported draft was deleted meanwhile ("Gửi và xoá kịch bản" after "Gửi và làm lại")."""
        with self.factory() as session:
            timeline = session.get(Timeline, timeline_id)
            script = session.get(Script, timeline.script_id) if timeline is not None else None
            idea = script.concept_id if script is not None else concept_id
            if idea is None or session.get(Concept, idea) is None:
                raise PlanningError(REDO_GONE_MESSAGE)
        return self._script_stored_concept(
            idea, redo_of=timeline_id, exclude_scene_ids=exclude_scene_ids
        )

    def revise_script(
        self,
        timeline_id: uuid.UUID,
        *,
        notes: str = "",
        qc_issues: Sequence[Mapping[str, Any]] = (),
    ) -> Timeline:
        """"Yêu cầu sửa" (a reviewer's note) or an editorial QC "revise": script the SAME idea
        again (one timeline call, no new concepts) with the old version shown as `previous`, its
        scenes kept in the shortlist and left out of the anti-repetition check, so the fix keeps
        what was fine. The old draft is kept; the new one records `revision_of`."""
        with self.factory() as session:
            timeline = session.get(Timeline, timeline_id)
            script = session.get(Script, timeline.script_id) if timeline is not None else None
            if script is None or session.get(Concept, script.concept_id) is None:
                raise PlanningError(REDO_GONE_MESSAGE)
            idea = script.concept_id
            data = timeline.data if timeline is not None and isinstance(timeline.data, dict) else {}
        previous = _previous_version(data)
        revision = {
            "notes": notes.strip(),
            "qc_issues": [dict(issue) for issue in qc_issues],
            "previous": previous,
        }
        pinned = tuple(
            uuid.UUID(str(clip["scene_id"]))
            for clip in previous["clips"]
            if _is_uuid(clip["scene_id"])
        )
        return self._script_stored_concept(
            idea, revision_of=timeline_id, revision=revision, pinned=pinned
        )

    def _script_stored_concept(
        self,
        concept_id: uuid.UUID,
        *,
        scope: DraftScope | None = None,
        redo_of: uuid.UUID | None = None,
        exclude_scene_ids: frozenset[uuid.UUID] = frozenset(),
        revision_of: uuid.UUID | None = None,
        revision: dict[str, Any] | None = None,
        pinned: tuple[uuid.UUID, ...] = (),
    ) -> Timeline:
        """The timeline call for an idea stored in `concepts`: a proposed idea (Lập kịch bản) or,
        with `redo_of`, the idea of a reported draft (any status). A failed redo leaves that idea
        VALIDATED when it still has a stored script (the status read here may be a stale
        SCRIPTING), ARCHIVED when its scripts were deleted meanwhile ("Gửi và xoá kịch bản")."""
        if not self._menu_terms():
            raise MenuNotApprovedError(MENU_MISSING_MESSAGE)
        with self.factory() as session:
            concept = session.get(Concept, concept_id)
            if concept is None:
                raise PlanningError("ý tưởng không tồn tại")
            again = redo_of is not None or revision_of is not None
            if not again and concept.status is not ConceptStatus.PROPOSED:
                raise PlanningError(
                    f"ý tưởng đang ở trạng thái {concept.status.value}, chỉ lập kịch bản được "
                    "cho ý tưởng mới đề xuất"
                )
            pillar = concept.pillar
            scripts = select(func.count()).select_from(Script)
            has_scripts = bool(session.scalar(scripts.where(Script.concept_id == concept_id)))
            payload = dict(concept.data or {})
            remembered = payload.pop(SCOPE_KEY, None)
            if scope is None:
                scope = restore_scope(session, remembered)
            try:
                draft = ConceptDraft.model_validate(payload)
            except ValueError as exc:
                raise PlanningError("ý tưởng thiếu dữ liệu để lập kịch bản") from exc
        weights = self.pillar_weights()
        feedback = self._negative_feedback()
        rejected = {
            scene_id
            for item in feedback
            for scene_id in item.get("scene_ids", [])
            # A "Yêu cầu sửa" note asks for a fix: its scenes are not rejected.
            if item["kind"] == "rejected_render"
        }
        menu = self._menu()
        fmt = resolve_format(draft.format, pillar.value)
        assert fmt is not None
        shortlist = self._shortlist(
            draft,
            pillar,
            self._previous_export_scenes() | exclude_scene_ids,
            rejected,
            scope,
            seed_key=str(concept_id),
            minimum=self._needed_scenes(fmt),
            min_dishes=fmt.min_dishes,
            menu=menu,
            pinned=pinned,
        )
        if not self._concept_fits(fmt, shortlist, menu):
            # Refused before the timeline call, by the same check a new draft gets.
            raise NotEnoughScenesError(
                self._idea_shortage_message(
                    fmt,
                    self._shortlist_stats(shortlist, menu),
                    pillar,
                    scope,
                    reported_left_out=bool(exclude_scene_ids),
                )
            )
        return self._script_concept(
            concept_id,
            draft,
            shortlist,
            pillar=pillar,
            weights=weights,
            history=self._recent_pillars(),
            explicit=True,
            fallback_from=[],
            menu=menu,
            feedback=feedback,
            concept_runs=[],
            scope=scope,
            restore_status=(
                ConceptStatus.PROPOSED
                if not again
                else ConceptStatus.VALIDATED
                if has_scripts
                else ConceptStatus.ARCHIVED
            ),
            extra_report=(
                {
                    "redo_of": str(redo_of),
                    "redo_excluded_scenes": sorted(str(s) for s in exclude_scene_ids),
                }
                if redo_of is not None
                else {"revision_of": str(revision_of)}
                if revision_of is not None
                else None
            ),
            revision=revision,
            revision_of=revision_of,
        )

    # ------------------------------------------------------------------ inputs

    def _audio_policy(self) -> AudioPolicyNote:
        """The render's sound policy (rendering/audio_policy.py), told to Claude."""
        return AudioPolicyNote(
            source_audio_kept=self.settings.render_source_audio == "keep",
            music_bed=default_music_asset_id(self.settings) is not None,
        )

    def _recent_pillars(self) -> list[ContentPillar]:
        """Pillars of the most recent drafts (concepts that got a script), oldest first."""
        stmt = (
            select(Concept.pillar)
            .join(Script, Script.concept_id == Concept.id)
            .order_by(Script.created_at.desc(), Script.id.desc())
            .limit(self.settings.planning_history_size)
        )
        with self.factory() as session:
            return list(reversed(list(session.scalars(stmt))))

    def _recent_formats(self) -> list[str]:
        """Formats of the latest drafts, newest first (an old draft: its pillar's formula)."""
        stmt = (
            select(Timeline.validation_report, Timeline.data)
            .order_by(Timeline.created_at.desc(), Timeline.id.desc())
            .limit(self.settings.planning_history_size)
        )
        with self.factory() as session:
            rows = session.execute(stmt).all()
        keys: list[str] = []
        for report, data in rows:
            pillar = data.get("pillar") if isinstance(data, dict) else None
            key = format_of(report if isinstance(report, dict) else None, pillar)
            if key is not None:
                keys.append(key)
        return keys

    def _recent_timelines(self, skip: uuid.UUID | None = None) -> tuple[dict[str, Any], ...]:
        """The latest drafts, newest first, as the timeline prompt shows them (without `skip`,
        the version a revision fixes)."""
        stmt = (
            select(Timeline.data, Timeline.validation_report)
            .order_by(Timeline.created_at.desc(), Timeline.id.desc())
            .limit(self.settings.planning_recent_timelines)
        )
        if skip is not None:
            stmt = stmt.where(Timeline.id != skip)
        with self.factory() as session:
            rows = session.execute(stmt).all()
        items: list[dict[str, Any]] = []
        for data, report in rows:
            data = data if isinstance(data, dict) else {}
            report = report if isinstance(report, dict) else {}
            items.append(
                {
                    "format": format_of(report, data.get("pillar")),
                    "hook": data.get("hook"),
                    "beats": [
                        str(beat.get("role"))
                        for beat in report.get("beats") or []
                        if isinstance(beat, dict)
                    ],
                    "scene_ids": _timeline_scene_ids(data),
                }
            )
        return tuple(items)

    def _library_stats(self, scope: DraftScope | None, menu: tuple[MenuEntry, ...]) -> LibraryStats:
        """Eligible scenes in `scope` and the distinct menu dishes their clip text can NAME
        (`claims.verified_dishes`: the check a dish_name claim gets), so a format is offered only
        when the planner can really write its dish names."""
        stmt = (
            select(Scene.id, Scene.source_video_id, Scene.transcript, Scene.ocr)
            .join(SourceVideo, Scene.source_video_id == SourceVideo.id)
            .where(eligible_scene_clause())
        )
        if scope is not None and scope.source_ids is not None:
            stmt = stmt.where(Scene.source_video_id.in_(scope.source_ids))
        names = MenuNames((entry.name, list(entry.aliases)) for entry in menu)
        # No format needs more than this many dishes: once found, stop checking (the checks are
        # the slow part), so `dishes` is exact below the cap and "enough" at it.
        cap = max(fmt.min_dishes for fmt in FORMATS.values())
        count = 0
        dishes: set[str] = set()
        with self.factory() as session:
            corrections = load_corrections(session)
            labels = load_owner_labels(session, corrections)  # one bulk read of a small table
            for scene_id, source_id, transcript, ocr in session.execute(stmt):
                count += 1
                if names.terms and len(dishes) < cap:
                    dishes |= self._verified_in_scene(
                        transcript,
                        ocr,
                        names,
                        corrections.get(scene_id),
                        skip=dishes,
                        owner=labels.dishes_for(scene_id, source_id) if labels else None,
                    )
        return LibraryStats(count, frozenset(dishes))

    def _verified_in_scene(
        self,
        transcript: str | None,
        ocr: Sequence[Any] | None,
        names: MenuNames,
        correction: SceneCorrection | None,
        skip: Collection[str] = (),
        owner: Collection[str] | None = None,
    ) -> frozenset[str]:
        """The menu dishes one scene can name: the owner's confirmed dishes when a decision is in
        force for it (`owner`, then the text is not looked at), else the dishes its clip text names
        exactly. Dishes staff reported it is NOT never count on the text path (an added dish is no
        evidence either: only the clip text or the owner proves a name)."""
        return verified_dishes(
            self.resolver,
            scene_clip_text(transcript, ocr),
            names,
            correction.removed_terms if correction else (),
            owner=owner,
            skip=skip,
        )

    def _needed_scenes(self, fmt: VideoFormat) -> int:
        return needed_scenes(self.settings, fmt)

    def _fits(self, fmt: VideoFormat, stats: LibraryStats) -> bool:
        return stats.scenes >= self._needed_scenes(fmt) and len(stats.dishes) >= fmt.min_dishes

    def _feasible(self, fmt: VideoFormat, stats: LibraryStats, scope: DraftScope | None) -> bool:
        """May "Để AI chọn" offer `fmt`? Legacy formats always over the whole library (the
        shortlist step judges them, as before formats existed); inside "Chỉ clip mới" / "Tự chọn
        clip" every format must fit, so a short scope is explained before any Claude call."""
        if fmt.legacy and (scope is None or scope.mode not in ("new", "pick")):
            return True
        return self._fits(fmt, stats)

    def _shortage_message(
        self,
        fmt: VideoFormat,
        stats: LibraryStats,
        scope: DraftScope | None,
        *,
        pillar: str | None = None,
    ) -> str:
        """Why `fmt` cannot be planned, in plain Vietnamese, with formats that would work
        (only formats of `pillar` when staff chose one). The words follow the clip source."""
        mode = scope.mode if scope is not None else "all"
        where = {"new": "Clip mới", "pick": "Các clip đã chọn"}.get(mode, "Kho clip")
        needed = self._needed_scenes(fmt)
        if stats.scenes < needed:
            tail = _scope_tail(scope, "Nhập thêm clip.")
            text = f"{where} chưa đủ cảnh để làm kiểu này (có {stats.scenes}, cần {needed}). {tail}"
        else:
            text = (
                f"Kiểu “{fmt.name}” cần cảnh có chữ hoặc lời nói tên ít nhất {fmt.min_dishes} món "
                f"khác nhau; {where.lower()} mới có {len(stats.dishes)} món. {DISH_NAME_TIP} "
                "Hãy nhập thêm clip có ghi đúng tên món, xác nhận món cho clip ở thẻ "
                "“Xác nhận món”, hoặc chọn kiểu video khác."
            )
        return text + self._other_formats_hint(fmt, stats, pillar)

    def _idea_shortage_message(
        self,
        fmt: VideoFormat,
        stats: LibraryStats,
        pillar: ContentPillar,
        scope: DraftScope | None,
        *,
        reported_left_out: bool = False,
    ) -> str:
        """Why a stored idea cannot be scripted in its format, in plain Vietnamese; what to do
        follows the idea's clip source (a pick needs a new idea with more clips). A redo that
        left out reported scenes is short because of them (the idea was scripted from these
        clips before), so it says that instead of asking for more clips."""
        needed = self._needed_scenes(fmt)
        if stats.scenes < needed and reported_left_out:
            text = (
                f"Ý tưởng này theo kiểu “{fmt.name}” mới tìm được {stats.scenes} cảnh phù hợp "
                f"(cần ít nhất {needed}) vì đã bỏ các cảnh bị báo sai."
            )
        elif stats.scenes < needed:
            tail = _scope_tail(scope, "Nhập hoặc phân tích thêm clip.")
            text = (
                f"Ý tưởng này theo kiểu “{fmt.name}” mới tìm được {stats.scenes} cảnh phù hợp "
                f"(cần ít nhất {needed}). {tail}"
            )
        else:
            text = (
                f"Ý tưởng này theo kiểu “{fmt.name}” cần cảnh có chữ hoặc lời nói tên ít nhất "
                f"{fmt.min_dishes} món khác nhau; mới tìm được {len(stats.dishes)} món. "
                f"{DISH_NAME_TIP} Hãy nhập thêm clip có ghi đúng tên món, xác nhận món cho clip "
                "ở thẻ “Xác nhận món”, hoặc chọn ý tưởng khác."
            )
        # The idea keeps its format: another format means a new idea.
        return text + self._other_formats_hint(
            fmt, stats, pillar.value, lead="Hoặc tạo ý tưởng mới theo kiểu"
        )

    def _concepts_shortage_message(
        self,
        fmt: VideoFormat,
        stats: LibraryStats,
        scope: DraftScope | None,
        *,
        pillar: str | None = None,
    ) -> str:
        """Why none of the ideas Claude proposed could be scripted, in plain Vietnamese: the
        idea that came closest, its format's name, what was found and what it needs."""
        needed = self._needed_scenes(fmt)
        if stats.scenes < needed:
            tail = _scope_tail(scope, "Nhập hoặc phân tích thêm clip.")
            text = (
                f"Chưa có ý tưởng nào theo kiểu “{fmt.name}” tìm được đủ cảnh phù hợp "
                f"(có {stats.scenes}, cần {needed}). {tail}"
            )
        else:
            text = (
                f"Chưa có ý tưởng nào theo kiểu “{fmt.name}” tìm được cảnh có chữ hoặc lời nói "
                f"tên ít nhất {fmt.min_dishes} món khác nhau (có {len(stats.dishes)} món). "
                f"{DISH_NAME_TIP} Hãy nhập thêm clip có ghi đúng tên món, xác nhận món cho clip ở "
                "thẻ “Xác nhận món”, hoặc chọn kiểu video khác."
            )
        return text + self._other_formats_hint(fmt, stats, pillar)

    def _other_formats_hint(
        self,
        fmt: VideoFormat,
        stats: LibraryStats,
        pillar: str | None,
        *,
        lead: str = "Gợi ý kiểu khác",
    ) -> str:
        """The "Gợi ý kiểu khác" hint: formats `stats` allows (of `pillar` when given)."""
        keys = PILLAR_FORMATS[pillar] if pillar is not None else FORMAT_KEYS
        others = [
            FORMATS[key].name for key in keys if key != fmt.key and self._fits(FORMATS[key], stats)
        ]
        return f" {lead}: {', '.join(others)}." if others else ""

    def _menu(self) -> tuple[MenuEntry, ...]:
        with self.factory() as session:
            items = BrandSnapshotRepository(session).approved_menu_items()
            return tuple(
                MenuEntry(
                    str(item.id),
                    item.canonical_name,
                    tuple(a for a in item.aliases if isinstance(a, str)),
                )
                for item in items
                if item.status is EvidenceStatus.VERIFIED
            )

    def _menu_terms(self) -> dict[str, str]:
        """Undeclared-name detection terms from every item of the approved snapshot."""
        with self.factory() as session:
            items = BrandSnapshotRepository(session).approved_menu_items()
            return menu_terms(
                (item.canonical_name, [a for a in item.aliases if isinstance(a, str)])
                for item in items
            )

    def _recent_concepts(self) -> tuple[dict[str, Any], ...]:
        stmt = (
            select(Concept)
            .order_by(Concept.created_at.desc(), Concept.id)
            .limit(self.settings.planning_history_size)
        )
        with self.factory() as session:
            return tuple(
                {
                    "concept_id": str(c.id),
                    "pillar": c.pillar.value,
                    "status": c.status.value,
                    "summary": c.summary,
                }
                for c in session.scalars(stmt)
            )

    def _negative_feedback(self) -> tuple[dict[str, Any], ...]:
        limit = self.settings.planning_feedback_limit
        items: list[dict[str, Any]] = []
        with self.factory() as session:
            concepts = session.scalars(
                select(Concept)
                .where(Concept.status == ConceptStatus.REJECTED)
                .order_by(Concept.created_at.desc(), Concept.id)
                .limit(limit)
            )
            items += [
                {
                    "kind": "rejected_concept",
                    "concept_id": str(c.id),
                    "pillar": c.pillar.value,
                    "summary": c.summary,
                }
                for c in concepts
            ]
            rows = session.execute(
                select(Review, Timeline)
                .join(RenderJob, Review.render_id == RenderJob.id)
                .join(Timeline, RenderJob.timeline_id == Timeline.id)
                .where(
                    Review.decision.in_(
                        [ReviewDecision.REJECTED, ReviewDecision.REVISION_REQUESTED]
                    )
                )
                .order_by(Review.created_at.desc(), Review.id)
                .limit(limit)
            )
            for review, timeline in rows:
                data = timeline.data if isinstance(timeline.data, dict) else {}
                items.append(
                    {
                        "kind": "rejected_render"
                        if review.decision is ReviewDecision.REJECTED
                        else "revision_requested",
                        "render_id": str(review.render_id),
                        "title": data.get("title"),
                        "hook": data.get("hook"),
                        "notes": review.notes,
                        "scene_ids": _timeline_scene_ids(data),
                    }
                )
            lessons = session.scalars(
                select(FeedbackItem)
                .where(FeedbackItem.active.is_(True))
                .order_by(FeedbackItem.created_at.desc(), FeedbackItem.id)
                .limit(limit)
            )
            # Báo sai lessons: typed by staff, fenced like every other item. No `scene_ids` key,
            # so a mislabelled scene is not treated as a rejected one.
            items += [
                {
                    "kind": "owner_feedback",
                    "feedback_kind": lesson.kind.value,
                    "reason": lesson.reason,
                    "scenes": [
                        {
                            "scene_id": str(row.scene_id),
                            "wrong_dish": row.wrong_dish,
                            "right_dish": row.right_dish,
                        }
                        for row in lesson.scenes
                    ],
                }
                for lesson in lessons
            ]
        return tuple(items)

    def _scene_usage(self) -> tuple[dict[str, Any], ...]:
        cutoff = self.now() - timedelta(days=self.settings.search_reuse_window_days)
        stmt = (
            select(SceneUsage.scene_id, func.count(), func.max(SceneUsage.used_at))
            .where(SceneUsage.used_at >= cutoff)
            .group_by(SceneUsage.scene_id)
            .order_by(func.count().desc(), SceneUsage.scene_id)
            .limit(30)
        )
        with self.factory() as session:
            return tuple(
                {"scene_id": str(sid), "uses": int(count), "last_used_at": _aware(last).isoformat()}
                for sid, count, last in session.execute(stmt)
            )

    def _previous_export_scenes(self) -> frozenset[uuid.UUID]:
        """Scenes of the most recent APPROVED export (any age): never reused in the next one
        (Spec §9.3). Drafts that were never approved do not count."""
        if self.settings.allow_consecutive_scene_reuse:
            return frozenset()
        with self.factory() as session:
            return SceneUsageRepository(session).previous_export_scene_ids()

    def _shortlist(
        self,
        draft: ConceptDraft,
        pillar: ContentPillar,
        excluded: frozenset[uuid.UUID],
        rejected: set[str],
        scope: DraftScope | None = None,
        *,
        seed_key: str = "",
        minimum: int = 0,
        min_dishes: int = 0,
        menu: tuple[MenuEntry, ...] = (),
        pinned: Sequence[uuid.UUID] = (),
    ) -> list[ShortlistScene]:
        """The locked scenes of one concept. The pillar's fallback searches run when the concept
        queries find fewer than `max(30, minimum)` scenes or, for a format that needs
        `min_dishes` different dishes, when the scenes that would be shortlisted name fewer."""
        limit = self.settings.planning_shortlist_max
        filters = SceneFilters(
            exclude_scene_ids=excluded, source_ids=scope.source_ids if scope else None
        )
        fresh = scope.fresh_ids if scope is not None else frozenset()
        if scope is not None and scope.source_ids is not None:
            fresh = fresh & scope.source_ids
        # "Mới + cũ": the same queries again over the new clips only, so their scenes compete
        # even when every query's top `limit` over the whole library is old footage.
        searches = [filters]
        if fresh:
            searches.append(SceneFilters(exclude_scene_ids=excluded, source_ids=fresh))
        best: dict[uuid.UUID, SceneHit] = {}

        def collect(queries: Sequence[str]) -> None:
            for query in dict.fromkeys(queries):
                for active in searches:
                    for hit in self.search.search(query, limit, active):
                        current = best.get(hit.scene_id)
                        if current is None or hit.score > current.score:
                            best[hit.scene_id] = hit

        def rank() -> list[SceneHit]:
            hits = list(best.values())
            if fresh:  # "Mới + cũ": new clips rank higher and keep a share of the shortlist
                hits = boost(hits, fresh, self.settings.planning_fresh_boost)
            ranked = sorted(hits, key=lambda h: (-h.score, str(h.scene_id)))
            rng = random.Random(f"{self.settings.planning_seed}:{seed_key}")
            ranked = shuffle_near_ties(ranked, self.settings.planning_tie_epsilon, rng)
            ranked = diversify(ranked, per_source=self.settings.planning_source_cap)
            if fresh:
                ranked = ensure_share(
                    ranked,
                    lambda hit: hit.source_video_id in fresh,
                    share=self.settings.planning_fresh_share,
                    limit=limit,
                )
            return ranked[:limit]

        collect([*draft.scene_queries, *([draft.dish_focus] if draft.dish_focus else [])])
        ranked = rank()
        named: dict[uuid.UUID, frozenset[str]] = {}  # scene -> dishes it can name (decided once)
        if len(best) < max(SHORTLIST_FLOOR, minimum) or (
            min_dishes > 0 and len(self._hit_dishes(ranked, menu, named)) < min_dishes
        ):
            collect(FALLBACK_QUERIES[pillar.value])
            ranked = rank()
        if pinned:
            ranked = self._with_pinned(ranked, pinned, excluded, scope, limit)
        if not ranked:
            return []
        names = MenuNames((entry.name, list(entry.aliases)) for entry in menu)
        with self.factory() as session:
            scenes = {
                scene.id: scene
                for scene in session.scalars(
                    select(Scene)
                    .where(Scene.id.in_([hit.scene_id for hit in ranked]))
                    .options(selectinload(Scene.tags))
                )
            }
            corrections = load_corrections(session, list(scenes))
            labels = load_owner_labels(session, corrections, scene_ids=list(scenes))
            shortlist: list[ShortlistScene] = []
            for hit in ranked:
                scene = scenes.get(hit.scene_id)
                if scene is None:
                    continue
                correction = corrections.get(scene.id)
                ocr = scene_clip_text(None, scene.ocr) or None
                # The owner's decision (None: none in force), decided here once: it is both the
                # scene's `verified_dishes` and what the checker on Claude's answer is built from.
                owner = (
                    labels.dishes_for(scene.id, scene.source_video_id)
                    if labels and names.terms
                    else None
                )
                if owner is not None:
                    named[scene.id] = owner
                elif scene.id not in named:
                    named[scene.id] = (
                        self._verified_in_scene(scene.transcript, scene.ocr, names, correction)
                        if names.terms
                        else frozenset()
                    )
                shortlist.append(
                    ShortlistScene(
                        scene_id=str(scene.id),
                        source_video_id=str(scene.source_video_id),
                        start_ms=scene.start_ms,
                        end_ms=scene.end_ms,
                        score=hit.score,
                        transcript=scene.transcript,
                        ocr_text=ocr,
                        tags=corrected_tags(
                            tuple(sorted({tag.tag for tag in scene.tags})), correction
                        ),
                        quality=hit.quality,
                        recent_uses=hit.recent_uses,
                        planned_uses=hit.planned_uses,
                        previously_rejected=str(scene.id) in rejected,
                        keyframe=self._keyframe(scene.keyframes),
                        owner_notes=correction.notes() if correction else (),
                        not_dishes=correction.removed_terms if correction else (),
                        verified_dishes=tuple(sorted(named[scene.id])),
                        owner_dishes=None if owner is None else tuple(sorted(owner)),
                    )
                )
        return shortlist

    def _with_pinned(
        self,
        ranked: list[SceneHit],
        pinned: Sequence[uuid.UUID],
        excluded: frozenset[uuid.UUID],
        scope: DraftScope | None,
        limit: int,
    ) -> list[SceneHit]:
        """`ranked` with the still-eligible `pinned` scenes (a revision's old version) first, in
        their order, so a fix can keep them; the shortlist keeps its size limit."""
        have = {hit.scene_id: hit for hit in ranked}
        wanted = [s for s in dict.fromkeys(pinned) if s not in excluded]
        missing = [s for s in wanted if s not in have]
        if missing:
            stmt = (
                select(Scene)
                .join(SourceVideo, Scene.source_video_id == SourceVideo.id)
                .where(eligible_scene_clause(), Scene.id.in_(missing))
            )
            if scope is not None and scope.source_ids is not None:
                stmt = stmt.where(Scene.source_video_id.in_(scope.source_ids))
            top = ranked[0].score if ranked else 1.0
            with self.factory() as session:
                for scene in session.scalars(stmt):
                    have[scene.id] = SceneHit(
                        scene_id=scene.id,
                        source_video_id=scene.source_video_id,
                        start_ms=scene.start_ms,
                        end_ms=scene.end_ms,
                        keyframes=list(scene.keyframes or []),
                        transcript=scene.transcript,
                        score=top,
                        similarity=0.0,
                        lexical=0.0,
                        quality=0.0,
                        recency=0.0,
                        recent_uses=0,
                    )
        first = [have[s] for s in wanted if s in have]
        chosen = {hit.scene_id for hit in first}
        rest = [hit for hit in ranked if hit.scene_id not in chosen]
        return (first + rest)[: max(limit, len(first))]

    def _hit_dishes(
        self,
        hits: Sequence[SceneHit],
        menu: tuple[MenuEntry, ...],
        named: dict[uuid.UUID, frozenset[str]] | None = None,
    ) -> frozenset[str]:
        """Distinct menu dishes the clip text (transcript, on-screen text) of `hits` can name.
        `named` remembers what was decided per scene, so the caller does not decide it twice."""
        names = MenuNames((entry.name, list(entry.aliases)) for entry in menu)
        if not names.terms or not hits:
            return frozenset()
        known = named if named is not None else {}
        found: set[str] = set()
        with self.factory() as session:
            ids = [hit.scene_id for hit in hits if hit.scene_id not in known]
            corrections = load_corrections(session, ids)
            labels = load_owner_labels(session, corrections, scene_ids=ids)
            rows = session.execute(
                select(Scene.id, Scene.source_video_id, Scene.transcript, Scene.ocr).where(
                    Scene.id.in_(ids)
                )
            )
            for scene_id, source_id, transcript, ocr in rows:
                known[scene_id] = self._verified_in_scene(
                    transcript,
                    ocr,
                    names,
                    corrections.get(scene_id),
                    owner=labels.dishes_for(scene_id, source_id) if labels else None,
                )
        for hit in hits:
            found |= known.get(hit.scene_id, frozenset())
        return frozenset(found)

    def _keyframe(self, keyframes: list[str] | None) -> Path | None:
        if not keyframes:
            return None
        try:
            path = resolve_under_data_root(keyframes[len(keyframes) // 2], settings=self.settings)
        except UnsafePathError:
            return None
        return path if path.is_file() else None

    def _images(self, shortlist: list[ShortlistScene]) -> tuple[tuple[str, Path], ...]:
        """One keyframe per top scene (Spec §7.3), at most `claude_max_images`, taken
        round-robin over the source clips so Claude sees several clips."""
        picked = [s for s in shortlist if s.keyframe is not None]
        spread = spread_by_source(picked, lambda s: s.source_video_id)
        return tuple(
            (s.scene_id, s.keyframe)
            for s in spread[: self.settings.claude_max_images]
            if s.keyframe
        )

    # ------------------------------------------------------------------ persistence

    def _persist_runs(self) -> list[AiRunRecord]:
        records = self.planner.take_runs()
        persist_ai_runs(self.factory, records)
        return records

    def _persist_concepts(
        self, batch: ConceptBatch, scope: DraftScope | None = None
    ) -> list[uuid.UUID]:
        # An idea planned inside a batch remembers it, so scripting it later (the "Lập kịch bản"
        # button) stays inside the same clips with the same campaign note.
        remembered = (
            {
                SCOPE_KEY: {
                    "source_ids": sorted(str(i) for i in scope.source_ids)
                    if scope.source_ids is not None
                    else None,
                    "note": scope.note,
                    "mode": scope.mode,
                    "days": scope.days,
                    "fresh_ids": sorted(str(i) for i in scope.fresh_ids),
                }
            }
            if scope is not None
            and (scope.source_ids is not None or scope.note or scope.mode != "all")
            else {}
        )
        with self.factory() as session:
            rows = [
                Concept(
                    pillar=ContentPillar(draft.pillar),
                    prompt_version=CONCEPT_PROMPT_VERSION,
                    summary=f"{draft.title}\nHook: {draft.hook}\n{draft.summary}",
                    data={**draft.model_dump(mode="json"), **remembered},
                    status=ConceptStatus.PROPOSED,
                )
                for draft in batch.concepts
            ]
            session.add_all(rows)
            session.commit()
            return [row.id for row in rows]

    def _set_concept_status(self, concept_id: uuid.UUID, status: ConceptStatus) -> None:
        with self.factory() as session:
            concept = session.get(Concept, concept_id)
            if concept is not None:
                concept.status = status
                session.commit()

    def _persist_timeline(
        self,
        concept_id: uuid.UUID,
        result: TimelineDraft,
        checker: ClaimChecker,
        ctx: PlanningContext,
        report: dict[str, Any],
    ) -> Timeline:
        verdicts = checker.report(result.timeline.claims)
        needs_review = bool(report.get("concept_human_review")) or any(
            verdict.needs_review for verdict in verdicts
        )
        report = {
            **report,
            "human_review_reasons": _human_review_reasons(report, verdicts),
            "claims": [verdict.to_json() for verdict in verdicts],
            "warnings": timeline_warnings(result.timeline, ctx)
            + list(report.get("repetition_warnings") or [])
            + list(report.get("scope_warnings") or []),
        }
        fmt = resolve_format(report.get("format"), result.timeline.pillar)
        timeline_data = _default_end_card(_place_text(result.timeline, fmt), fmt)
        with self.factory() as session:
            version = (
                session.scalar(
                    select(func.max(Script.version)).where(Script.concept_id == concept_id)
                )
                or 0
            ) + 1
            script = Script(
                concept_id=concept_id,
                version=version,
                hook=timeline_data.hook,
                body="\n".join(
                    f"[{b.role} {b.start_ms}-{b.end_ms} ms] {b.description}" for b in result.beats
                ),
                caption=timeline_data.caption,
                claims=report["claims"],
                status=ScriptStatus.HUMAN_REVIEW if needs_review else ScriptStatus.DRAFT,
            )
            row = Timeline(
                script=script,
                schema_version=timeline_data.schema_version,
                data=timeline_data.model_dump(mode="json"),
                validation_status=TimelineValidationStatus.HUMAN_REVIEW
                if needs_review
                else TimelineValidationStatus.VALID,
                validation_report=report,
            )
            session.add(row)
            concept = session.get(Concept, concept_id)
            if concept is not None:
                concept.status = ConceptStatus.VALIDATED
            session.commit()
            session.refresh(row)
            session.expunge(row)
            return row


def _plain_reason(text: str | None) -> str | None:
    """Model text shown to staff: one plain line, no control characters, capped (never HTML)."""
    if not text:
        return None
    line = " ".join("".join(ch if ch.isprintable() else " " for ch in text).split())
    return line[:REVIEW_REASON_MAX] or None


def _human_review_reasons(report: Mapping[str, Any], verdicts: Sequence[ClaimVerdict]) -> list[str]:
    """Why a draft is `human_review`, in words the reviewer can read."""
    reasons: list[str] = []
    if report.get("concept_human_review"):
        reasons.append("the planner flagged the concept itself for human review")
    for verdict in verdicts:
        if verdict.kind == "dish_name" and verdict.status is not EvidenceStatus.VERIFIED:
            reasons.append(
                f"dish name '{verdict.dish_name}' is {verdict.status.value} "
                f"({', '.join(verdict.codes)}) in the clip text and was not removed by the "
                "repair attempt; approve the claim or remove the name before rendering"
            )
        elif verdict.human_review:
            reasons.append(f"claim '{verdict.text}' was flagged for human review by the planner")
    return reasons


def _timeline_scene_ids(data: Mapping[str, Any]) -> list[str]:
    """Scenes a stored draft shows: clips, then panels."""
    return stored_scene_ids(data)


# ---------------------------------------------------------------------- job handler

ServiceBuilder = Callable[[JobContext], PlanningService]


def build_planning_service(ctx: JobContext) -> PlanningService:
    """Default wiring: Claude CLI client, scene search over the configured embedder."""
    from vian_studio.intelligence.indexing import build_adapters

    settings = ctx.settings
    try:
        adapters = build_adapters(settings)
    except IntelligenceDependencyError as exc:
        raise JobError(sanitize_error(str(exc))) from exc
    if adapters is None:
        raise JobError("planning needs scene search; set an embedder (embedder_provider)")
    factory = ctx.session_factory
    return PlanningService(
        settings,
        factory,
        ClaudePlanner(ClaudeCliClient(settings), settings),
        SceneSearchService(settings, factory, adapters.embedder),
        EvidenceResolver(settings, factory),
    )


def _is_uuid(value: object) -> bool:
    try:
        uuid.UUID(str(value))
    except ValueError:
        return False
    return True


def _previous_version(data: Mapping[str, Any]) -> dict[str, Any]:
    """The version a revision fixes, as REVISION_RULE shows it: hook, texts and clips."""
    raw_tracks = data.get("tracks")
    tracks: Mapping[str, Any] = raw_tracks if isinstance(raw_tracks, dict) else {}
    clip_keys = ("scene_id", "timeline_in_ms", "source_in_ms", "source_out_ms", "motion", "layout")
    text_keys = ("style", "text", "start_ms", "end_ms", "animation", "position")
    return {
        "hook": data.get("hook"),
        "caption": data.get("caption"),
        "clips": [
            {key: clip[key] for key in clip_keys if key in clip}
            for clip in tracks.get("video") or []
            if isinstance(clip, dict) and clip.get("scene_id")
        ],
        "texts": [
            {key: text[key] for key in text_keys if key in text}
            for text in tracks.get("text") or []
            if isinstance(text, dict)
        ],
    }


def _stamp_revision(
    ctx: JobContext, timeline_id: uuid.UUID, payload: Mapping[str, Any]
) -> dict[str, Any]:
    """A draft planned for an editorial-QC revision records where it came from and how deep the
    chain is (`revision_depth`), so QC can never request a second automatic revision of it."""
    source = payload.get("revision_of_timeline_id")
    if not isinstance(source, str):
        return {}
    depth = payload.get("revision_depth")
    stamp = {
        "revision_of": source,
        "revision_of_render_id": payload.get("revision_of_render_id"),
        "revision_depth": depth if isinstance(depth, int) and depth >= 1 else 1,
    }
    with ctx.session_factory() as session:
        row = session.get(Timeline, timeline_id)
        if row is not None:
            row.validation_report = {**(row.validation_report or {}), **stamp}
            session.commit()
    return {"revision_of": source, "revision_depth": stamp["revision_depth"]}


def _revision_origin(
    ctx: JobContext, payload: Mapping[str, Any], *, with_scope: bool = True
) -> tuple[DraftScope | None, str | None]:
    """A revision is planned like the draft it revises: inside the clips that draft's idea
    remembers (picked, new or a batch, with its note) and in the draft's video format. Both
    enqueuers (editorial QC, a reviewer's "Yêu cầu sửa") only name the timeline. The remembered
    clips are restored (and checked) only `with_scope`, i.e. when the job brings no source."""
    raw = payload.get("revision_of_timeline_id")
    if not isinstance(raw, str):
        return None, None
    try:
        timeline_id = uuid.UUID(raw)
    except ValueError:
        return None, None
    with ctx.session_factory() as session:
        timeline = session.get(Timeline, timeline_id)
        if timeline is None:
            return None, None
        concept = timeline.script.concept if timeline.script is not None else None
        data = concept.data if concept is not None and isinstance(concept.data, dict) else {}
        report = timeline.validation_report if isinstance(timeline.validation_report, dict) else {}
        key = report.get("format") or data.get("format")
        video_format = key if isinstance(key, str) and get_format(key) is not None else None
        remembered = restore_scope(session, data.get(SCOPE_KEY)) if with_scope else None
        return remembered, video_format


MAX_DRAFTS_PER_JOB = 5
# A planning job whose script call failed after its ideas were saved remembers the chosen idea in
# its payload under this key; its next run scripts that idea (`script_existing_concept`) instead
# of asking Claude for a new batch, so a wait or a retry never duplicates ideas.
RESUME_CONCEPT_KEY = "resume_concept_id"
RESUME_CONCEPT_ATTR = "resume_concept_id"  # set on the exception by `_script_concept`


def _uuid_list(raw: object) -> list[uuid.UUID]:
    if not isinstance(raw, list):
        return []
    try:
        return [uuid.UUID(str(item)) for item in raw]
    except ValueError as exc:
        raise JobError("Danh sách clip đã chọn không hợp lệ. Chọn lại clip.") from exc


def _create_draft(
    service: Any, pillar: ContentPillar | None, scope: DraftScope | None, video_format: str | None
) -> Any:
    """`create_draft` with only the options that are set (older planners take `pillar` only)."""
    options: dict[str, Any] = {}
    if scope is not None:
        options["scope"] = scope
    if video_format is not None:
        options["video_format"] = video_format
    return service.create_draft(pillar, **options)


# A revision job that brings a clip source or note of its own plans a new idea (older payloads).
_OWN_SOURCE_KEYS = ("concept_id", "campaign_note", "source_scope", "source_caption_prefix")


def _revise_draft(ctx: JobContext, build: ServiceBuilder, payload: Mapping[str, Any]) -> Any:
    """A revision (a reviewer's "Yêu cầu sửa", editorial QC "revise") re-scripts the SAME idea
    with the reviewer's typed note / QC's issues (`revise_script`). None when this job is not
    such a revision, or the idea is gone or no longer has the scenes its format needs: the job
    then plans a new idea as before."""
    raw = payload.get("revision_of_timeline_id")
    if not raw or any(payload.get(key) for key in _OWN_SOURCE_KEYS):
        return None
    try:
        timeline_id = uuid.UUID(str(raw))
    except ValueError:
        return None
    notes = ""
    with ctx.session_factory() as session:
        timeline = session.get(Timeline, timeline_id)
        if timeline is None or timeline.script is None or timeline.script.concept is None:
            return None
        raw_render = payload.get("revision_of_render_id")
        render_id = uuid.UUID(str(raw_render)) if raw_render and _is_uuid(raw_render) else None
        if render_id is not None:
            review = session.scalars(
                select(Review)
                .where(
                    Review.render_id == render_id,
                    Review.decision == ReviewDecision.REVISION_REQUESTED,
                )
                .order_by(Review.created_at.desc(), Review.id.desc())
                .limit(1)
            ).first()
            notes = (review.notes or "") if review is not None else ""
    raw_issues = payload.get("qc_issues")
    issues = [i for i in raw_issues if isinstance(i, dict)] if isinstance(raw_issues, list) else []
    service = build(ctx)
    if not hasattr(service, "revise_script"):
        return None
    try:
        return service.revise_script(timeline_id, notes=notes, qc_issues=issues)
    except NotEnoughScenesError:
        logger.warning("revision of %s no longer fits its idea; planning afresh", timeline_id)
        return None
    except (OSError, TimeoutError) as exc:
        raise RetryableJobError(sanitize_error(f"{type(exc).__name__}: {exc}")) from exc


def _resumable_concept(ctx: JobContext, payload: dict[str, Any]) -> uuid.UUID | None:
    """The idea an earlier run of this job saved but could not script, while it is still a
    proposed idea (staff may have scripted or rejected it meanwhile: then plan afresh)."""
    raw = payload.get(RESUME_CONCEPT_KEY)
    if not raw:
        return None
    try:
        concept_id = uuid.UUID(str(raw))
    except ValueError:
        return None
    with ctx.session_factory() as session:
        concept = session.get(Concept, concept_id)
        if concept is None or concept.status is not ConceptStatus.PROPOSED:
            return None
    return concept_id


def _remember_resume(ctx: JobContext, exc: BaseException) -> None:
    """Store the idea the failed script call was for in the job payload (see
    `RESUME_CONCEPT_KEY`). Nothing to do when the failure came before any idea was saved."""
    concept_id = getattr(exc, RESUME_CONCEPT_ATTR, None)
    if not isinstance(concept_id, uuid.UUID):
        return
    with ctx.session_factory() as session:
        job = session.get(Job, ctx.job_id)
        if job is None:
            return
        job.payload = {**(job.payload or {}), RESUME_CONCEPT_KEY: str(concept_id)}
        session.commit()


def _resume_draft(
    ctx: JobContext,
    service: Any,
    concept_id: uuid.UUID,
    pillar: ContentPillar | None,
    scope: DraftScope | None,
    video_format: str | None,
) -> Any:
    """Script the remembered idea; plan afresh if it no longer has the scenes it needs, or if
    staff scripted, rejected or deleted it after `_resumable_concept` looked."""
    try:
        if scope is not None:
            return service.script_existing_concept(concept_id, scope=scope)
        return service.script_existing_concept(concept_id)
    except NotEnoughScenesError:
        logger.warning("remembered idea %s no longer fits; planning afresh", concept_id)
    except MenuNotApprovedError:
        raise
    except PlanningError:
        if _resumable_concept(ctx, {RESUME_CONCEPT_KEY: str(concept_id)}) is not None:
            raise  # still an open idea: the refusal is about something else
        logger.warning("remembered idea %s changed meanwhile; planning afresh", concept_id)
    return _create_draft(service, pillar, scope, video_format)


def make_concept_generate_handler(build: ServiceBuilder = build_planning_service) -> JobHandler:
    """`JobKind.CONCEPT_GENERATE` handler. Payload: `{"pillar"?, "format"?, "source_scope"?,
    "source_caption_prefix"?, "campaign_note"?, "drafts"?, "redo_of_timeline_id"?,
    "exclude_scene_ids"?}`; `{}` = "Để AI chọn"
    over all clips with the configured pillar mix. Claude errors keep their retryable/terminal
    class; `OSError`/`TimeoutError` (busy index or keyframe files) are retryable."""

    def payload_uuid(name: str, raw: object) -> uuid.UUID:
        try:
            return uuid.UUID(str(raw))
        except ValueError as exc:
            raise JobError(f"concept_generate payload has an invalid {name}") from exc

    def single_result(timeline: Any, concept_id: str, **extra: Any) -> dict[str, Any]:
        return {
            "timeline_id": str(timeline.id),
            "timeline_ids": [str(timeline.id)],
            "concept_id": concept_id,
            "drafts_planned": 1,
            "drafts_requested": 1,
            "pillar": timeline.data.get("pillar"),
            "validation_status": timeline.validation_status.value,
            **extra,
        }

    def handle_concept_generate(ctx: JobContext) -> dict[str, Any]:
        with ctx.session_factory() as session:
            job = session.get(Job, ctx.job_id)
            if job is None:
                raise JobError(f"job {ctx.job_id} disappeared")
            payload = dict(job.payload or {})
        raw_redo = payload.get("redo_of_timeline_id")
        if raw_redo:
            # "Làm lại kịch bản" after a Báo sai (api/routes/feedback.py): the same idea again.
            redo_of = payload_uuid("redo_of_timeline_id", raw_redo)
            excluded = frozenset(_uuid_list(payload.get("exclude_scene_ids")))
            raw_idea = payload.get("concept_id")
            idea = payload_uuid("concept_id", raw_idea) if raw_idea else None
            try:
                redone = build(ctx).redo_script(redo_of, excluded, concept_id=idea)
            except (OSError, TimeoutError) as exc:
                raise RetryableJobError(sanitize_error(f"{type(exc).__name__}: {exc}")) from exc
            return single_result(
                redone, str(redone.data.get("concept_id")), redo_of=str(redo_of)
            )
        revised = _revise_draft(ctx, build, payload)
        if revised is not None:
            return single_result(
                revised,
                str(revised.data.get("concept_id")),
                **_stamp_revision(ctx, revised.id, payload),
            )
        raw_concept = payload.get("concept_id")
        if raw_concept:
            # Script an idea that already exists (no new concept batch is asked for).
            concept_uuid = payload_uuid("concept_id", raw_concept)
            prefix = str(payload.get("source_caption_prefix") or "").strip()
            note = str(payload.get("campaign_note") or "").strip()
            try:
                if prefix:
                    service = build(ctx)
                    try:
                        scope = service.resolve_scope(prefix, note)
                    except PlanningError as exc:
                        raise JobError(str(exc)) from exc
                    scripted = service.script_existing_concept(concept_uuid, scope=scope)
                else:
                    scripted = build(ctx).script_existing_concept(concept_uuid)
            except (OSError, TimeoutError) as exc:
                raise RetryableJobError(sanitize_error(f"{type(exc).__name__}: {exc}")) from exc
            return single_result(
                scripted, str(concept_uuid), **_stamp_revision(ctx, scripted.id, payload)
            )
        scope: DraftScope | None = None
        prefix = str(payload.get("source_caption_prefix") or "").strip()
        note = str(payload.get("campaign_note") or "").strip()
        raw_format = payload.get("format")
        video_format = str(raw_format) if raw_format is not None else None
        if video_format is not None and get_format(video_format) is None:
            raise JobError(f"concept_generate payload has an unknown format {video_format!r}")
        raw_scope = payload.get("source_scope")
        if raw_scope is not None and not isinstance(raw_scope, dict):
            raise JobError("Nguồn clip gửi lên không hợp lệ. Chọn lại nguồn clip.")
        if raw_scope is not None and str(raw_scope.get("mode") or "all") != "all":
            days = raw_scope.get("days")
            if days is not None and (not isinstance(days, int) or isinstance(days, bool)):
                raise JobError("Số ngày tính clip mới không hợp lệ. Chọn 7, 14 hoặc 30 ngày.")
            source_ids = _uuid_list(raw_scope.get("source_ids"))
            try:
                scope = build(ctx).build_scope(
                    mode=str(raw_scope.get("mode")),
                    days=days,
                    source_ids=source_ids,
                    caption_prefix=prefix,
                    note=note,
                )
            except PlanningError as exc:
                raise JobError(str(exc)) from exc
        elif prefix:
            try:
                scope = build(ctx).resolve_scope(prefix, note)
            except PlanningError as exc:
                raise JobError(str(exc)) from exc
        elif note:
            scope = DraftScope(note=note)
        if scope is None or video_format is None:
            origin_scope, origin_format = _revision_origin(
                ctx, payload, with_scope=scope is None
            )
            scope = scope if scope is not None else origin_scope
            video_format = video_format if video_format is not None else origin_format
        raw = payload.get("pillar")
        pillar: ContentPillar | None = None
        if raw is not None:
            try:
                pillar = ContentPillar(str(raw))
            except ValueError as exc:
                raise JobError(f"concept_generate payload has an unknown pillar {raw!r}") from exc
            if pillar is ContentPillar.TREND:
                raise JobError("pillar 'trend' is never planned automatically")
        # One run plans ONE script (the first idea with enough eligible scenes); the other ideas of
        # its batch stay unscripted. `drafts` asks for several runs in a row (each is a Claude call).
        try:
            wanted = max(1, min(MAX_DRAFTS_PER_JOB, int(payload.get("drafts") or 1)))
        except (TypeError, ValueError):
            wanted = 1
        timelines: list[Any] = []
        resume = _resumable_concept(ctx, payload)
        for attempt in range(wanted):
            try:
                if attempt == 0 and resume is not None:
                    timelines.append(
                        _resume_draft(ctx, build(ctx), resume, pillar, scope, video_format)
                    )
                else:
                    timelines.append(_create_draft(build(ctx), pillar, scope, video_format))
            except (OSError, TimeoutError) as exc:
                if timelines:
                    break  # keep the drafts already planned; the rest can be asked for again
                _remember_resume(ctx, exc)
                raise RetryableJobError(sanitize_error(f"{type(exc).__name__}: {exc}")) from exc
            except RetryableJobError as exc:
                if timelines:
                    logger.warning(
                        "draft %d of %d failed; keeping the earlier ones", attempt + 1, wanted
                    )
                    break
                _remember_resume(ctx, exc)
                raise
            except Exception:
                if timelines:
                    logger.warning("draft %d of %d failed; keeping the earlier ones", attempt + 1, wanted)
                    break
                raise
        timeline = timelines[-1]
        revision = _stamp_revision(ctx, timeline.id, payload)
        dropped = [
            item
            for planned in timelines
            for item in (getattr(planned, "validation_report", None) or {}).get(
                DROPPED_CONCEPTS_KEY, []
            )
        ]
        return {
            "timeline_id": str(timeline.id),
            "timeline_ids": [str(item.id) for item in timelines],
            "drafts_planned": len(timelines),
            "drafts_requested": wanted,
            "pillar": timeline.data.get("pillar"),
            "validation_status": timeline.validation_status.value,
            **({DROPPED_CONCEPTS_KEY: dropped} if dropped else {}),
            **revision,
        }

    return handle_concept_generate
