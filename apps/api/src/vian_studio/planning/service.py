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

`PlanningService.create_storyboard` (job payload `auto_script=false`) runs steps 1-3 the same way,
but an idea without enough scenes stays `proposed` (not archived), and step 4 is a storyboard
call for the first idea that fits: its shots are kept in `Concept.data["storyboard"]`, the idea
becomes `shortlisted` and no timeline is written.

`PlanningService.create_idea` (job payload `user_idea`) is the owner's own idea: one `idea_complete`
call turns it into an idea plus the shots the library must hold (`Concept.data["idea"]`,
`data["origin"] == "user_idea"`); a dish the verified menu lacks is kept but never required
(`planning/idea.py`). Then every shot is looked for in the library (`planning/coverage_flow.py`):
enough scenes and the storyboard call picks among them; missing shots and the plan stops with the
gaps stored in `Concept.data["coverage"]` (the AI is never asked to fill them). No timeline.
"""

import hashlib
import json
import logging
import random
import time
import uuid
from collections import Counter
from collections.abc import Callable, Collection, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from functools import partial
from pathlib import Path
from typing import Any, TypeVar

from pydantic import BaseModel, ValidationError
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session, selectinload, sessionmaker

from vian_studio.ai.base import (
    STEP_REPAIR,
    STEP_REPAIR_SEMANTIC,
    AiProvider,
    provider_key,
    provider_label,
)
from vian_studio.ai.factory import build_provider, settings_with_ai_provider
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
from vian_studio.domain.errors import IntelligenceDependencyError, UnsafePathError, VianError
from vian_studio.domain.fingerprint import timeline_fingerprint
from vian_studio.domain.menu_messages import MENU_MISSING_MESSAGE
from vian_studio.intelligence.corrections import (
    SceneCorrection,
    corrected_tags,
    load_corrections,
)
from vian_studio.intelligence.cut_profile import prompt_pace
from vian_studio.intelligence.dish_labels import load_owner_labels
from vian_studio.intelligence.eligibility import READY_SOURCE_STATUSES, eligible_scene_clause
from vian_studio.intelligence.scene_search import SceneFilters, SceneHit, SceneSearchService
from vian_studio.jobs.runner import sanitize_error
from vian_studio.jobs.schemas import (
    JobContext,
    JobError,
    JobHandler,
    RetryableJobError,
    WaitingJobError,
)
from vian_studio.media.ffmpeg import resolve_tools
from vian_studio.models import (
    AiRun,
    Concept,
    FeedbackEvent,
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
from vian_studio.planning.animated_attach import (
    animated_attachments,
    attached_sources,
    idea_attachments,
    mark_kept_scenes,
    pin_idea_scenes,
    scene_min_durations,
)
from vian_studio.planning.claims import (
    ClaimChecker,
    ClaimVerdict,
    MenuNames,
    find_dish_mentions,
    menu_terms,
    scene_clip_text,
    verified_dishes,
)
from vian_studio.planning.claude_client import ClaudeRequest
from vian_studio.planning.coverage import CoverageResult, ShotNeed
from vian_studio.planning.coverage_flow import (
    COVERAGE_KEY,
    CoverageChecker,
    coverage_data,
    idea_needs,
)
from vian_studio.planning.cut_fix import is_cut_warning, load_scene_cut_facts, retimed_beats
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
from vian_studio.planning.idea import idea_dish_problems, settle_idea
from vian_studio.planning.prompts import (
    CONCEPT_PROMPT_VERSION,
    IDEA_COMPLETE_PROMPT_VERSION,
    QC_PROMPT_VERSION,
    STORYBOARD_PROMPT_VERSION,
    SYSTEM_PROMPT,
    TIMELINE_PROMPT_VERSION,
    AudioPolicyNote,
    ConceptRequest,
    EditorialQcRequest,
    IdeaRequest,
    MenuEntry,
    ShortlistScene,
    StoryboardRequest,
    TimelineRequest,
    render_concept_prompt,
    render_idea_complete_prompt,
    render_qc_prompt,
    render_repair_prompt,
    render_storyboard_prompt,
    render_timeline_prompt,
)
from vian_studio.planning.revise_batch import (
    WARN_FEEDBACK_OVERRIDDEN,
    BatchKeep,
    RevisionWarning,
    batch_of_payload,
    feedback_overridden,
    hand_transitions,
    keep_from_batch,
    kept_scene_problems,
    restore_user_edits,
    revision_from_batch,
    scene_change_reasons,
    settle_batch,
)
from vian_studio.planning.scene_strip import MIN_STRIP_LONG_SIDE, ensure_strip
from vian_studio.planning.schemas import (
    MAX_TARGET_DURATION_MS,
    MIN_TARGET_DURATION_MS,
    REVIEW_KEYS,
    SCOPE_KEY,
    USER_IDEA_MAX_CHARS,
    ConceptBatch,
    ConceptDraft,
    EditorialQcResult,
    IdeaDraft,
    PlanningContext,
    SceneBounds,
    StoryboardDraft,
    TimelineDraft,
    animated_scene_min_ms,
    json_schema_for,
    salvage_concepts,
    split_concept_data,
    storyboard_revision,
    timeline_warnings,
    validate_output,
)
from vian_studio.planning.schemas import (
    Timeline as SchemaTimeline,
)
from vian_studio.planning.scripting import (
    begin_scripting,
    effective_status,
    leave_scripting,
    running_job,
)
from vian_studio.planning.shortlist import (
    SHORTLIST_FLOOR,
    boost,
    diversify,
    ensure_share,
    shuffle_near_ties,
    spread_by_source,
)
from vian_studio.planning.steam_lid import lid_time_scenes
from vian_studio.planning.storyboard_follow import board_scene_ids, follow_report
from vian_studio.planning.text_timing import animated_scene_ids
from vian_studio.planning.timeline_edit import fix_message
from vian_studio.rendering.audio_policy import default_music_asset_id
from vian_studio.repositories import (
    BrandSnapshotRepository,
    SceneUsageRepository,
)
from vian_studio.sources.frame_text import (
    HEAVY_TEXT_NOTICE,
    keyframe_size_lookup,
    scene_has_heavy_text,
)

logger = logging.getLogger(__name__)

PURPOSE_CONCEPTS = "concept_generate"
PURPOSE_TIMELINE = "timeline_build"
PURPOSE_QC = "editorial_qc"
PURPOSE_STORYBOARD = "storyboard"
PURPOSE_IDEA_COMPLETE = "idea_complete"
MAX_REPORTED_ERRORS = 30
# Scene strips cut at once (4 short ffmpeg calls each; only the first ask of a scene is slow).
STRIP_WORKERS = 4
# Report/job-result key: ideas dropped from a concept batch, each {index, title, reasons}.
DROPPED_CONCEPTS_KEY = "dropped_concepts"
# What staff read when an answer still fails validation after the repair (the technical detail
# goes to the logs and the AI-run records).
INVALID_OUTPUT_NOTICES = {
    PURPOSE_CONCEPTS: "AI viết ý tưởng chưa đạt yêu cầu sau khi sửa. Bấm Thử lại.",
    PURPOSE_TIMELINE: "AI viết kịch bản chưa đạt yêu cầu sau khi sửa. Bấm Thử lại.",
    PURPOSE_QC: "AI kiểm tra video chưa đạt yêu cầu sau khi sửa. Bấm Thử lại.",
    PURPOSE_STORYBOARD: "AI lập bảng phân cảnh chưa đạt yêu cầu sau khi sửa. Bấm Thử lại.",
    PURPOSE_IDEA_COMPLETE: "AI hoàn thiện ý tưởng chưa đạt yêu cầu sau khi sửa. Bấm Thử lại.",
}
# Told when the storyboard of a saved idea could not be made for a reason staff cannot act on
# (the AI was busy or unreachable); the late storyboard route tries again.
STORYBOARD_LATER_NOTICE = (
    "AI chưa lập được bảng phân cảnh lúc này. Bấm Lập bảng phân cảnh để thử lại."
)
# "Viết luôn" with the owner's own idea: the storyboard is approved by code when it is ready. Told
# when the script that follows could not be made (the approved storyboard waits for the same click
# staff would give: "OK, chuyển sang biên tập" queues the script again).
SCRIPT_LATER_NOTICE = (
    "AI chưa viết được kịch bản từ bảng phân cảnh này. Mở bảng phân cảnh và bấm OK, chuyển sang "
    "biên tập để thử lại."
)
# What "Viết luôn" used to write as the approver of a storyboard (it no longer approves anything).
# Rows made then still carry it; they are not the owner's approval (routes/suggestions_3d.py).
AUTO_APPROVER = "Tự duyệt khi bấm Viết luôn"
_DISH_FLAG = "dish_unverified:"  # a note of StoryboardDraft.trimmed (settle_storyboard)
_HEAVY_TEXT_FLAG = "heavy_text:"  # fallback scene with heavy burned-in text (settle_storyboard)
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
    """The AI provider's answer failed validation twice (the first answer plus one repair). The
    failed job keeps the code `ai_output_invalid` (jobs/schemas.py `failure_code`), and staff read
    `INVALID_OUTPUT_NOTICES` (Vietnamese), never the technical detail."""

    failure_code = "ai_output_invalid"


class PlanningError(JobError):
    """The draft cannot be planned from the data available (terminal)."""


# "Làm lại kịch bản" of a script that was deleted meanwhile.
REDO_GONE_MESSAGE = "Kịch bản cần làm lại không còn nữa. Tạo ý tưởng mới ở bước ①."
# An automatic revision whose draft a person changed while Claude wrote: its rewrite is dropped.
REVISION_EDITED_MESSAGE = "Bạn đã tự sửa nên AI không ghi đè."


class AutoScriptStop(PlanningError):
    """The storyboard of an idea is not ready to be approved by code: staff review it first. The
    message says why, in words staff can read."""


class MenuNotApprovedError(PlanningError):
    """No approved menu with dishes: dish names cannot be checked, so no draft is planned."""


class NotEnoughScenesError(PlanningError):
    """No concept of the pillar found enough eligible scenes."""


class CoverageMissingError(PlanningError):
    """The library lacks scenes for some shots of an idea (phase B): the plan STOPS here. The gaps
    are already stored in `Concept.data["coverage"]`; nobody asks the AI to fill them."""

    def __init__(
        self, concept_id: uuid.UUID, pillar: ContentPillar, result: CoverageResult
    ) -> None:
        self.concept_id = concept_id
        self.pillar = pillar
        self.result = result
        listed = "; ".join(
            f"Cảnh {gap.shot_index + 1} · {gap.description}" for gap in result.missing
        )
        super().__init__(
            f"Kho clip còn thiếu {len(result.missing)} cảnh của ý tưởng này ({listed}). "
            "Bổ sung clip, đổi cảnh hoặc sửa ý tưởng rồi kiểm kho lại."
        )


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


def unverified_shot_dishes(
    board: StoryboardDraft, verified: Mapping[str, Collection[str]], terms: Mapping[str, str]
) -> list[tuple[int, str]]:
    """(shot index, menu dish) for each library shot whose text names a dish its own scene cannot
    name (not in that scene's `verified_dishes`). A pending shot has no scene: it only asks for
    footage, so its text is not held to a scene."""
    found: list[tuple[int, str]] = []
    for index, shot in enumerate(board.shots):
        if shot.scene_id is None:
            continue
        text = " ".join(part for part in (shot.content, shot.on_screen_text) if part)
        allowed = set(verified.get(shot.scene_id, ()))
        found += [(index, name) for name in sorted(find_dish_mentions(text, terms) - allowed)]
    return found


def storyboard_dish_problems(
    board: StoryboardDraft, verified: Mapping[str, Collection[str]], terms: Mapping[str, str]
) -> list[str]:
    """Repair advice for `unverified_shot_dishes` (empty when the answer is clean)."""
    return [
        f"shots[{index}]: the text names the dish '{name}' but the scene of that shot cannot name "
        "it (it is not in that scene's verified_dishes); name a dish only for a scene that lists "
        "it, otherwise say it in general words or choose a scene that lists it"
        for index, name in unverified_shot_dishes(board, verified, terms)
    ]


MAX_TRIM_NOTES = 64  # StoryboardDraft.trimmed


def fix_storyboard_keyframes(
    board: StoryboardDraft,
    *,
    image_scenes: Sequence[str],
    keyframe_counts: Mapping[str, int],
) -> StoryboardDraft:
    """`keyframe_n` of every shot as the number of a keyframe of ITS OWN scene (what
    `media_url("keyframe", scene_id, n)` takes). The model names an image number ("ảnh N = cảnh
    S"); it is trusted only when image N really is the shot's scene. The images are each
    scene's middle keyframe, so a right N, a wrong N and no N all end at the middle keyframe;
    a wrong N is also written down (`keyframe_fixed:shot_i`). A shot without a scene, or a scene
    without keyframes, ends with None."""
    shots = []
    notes = list(board.trimmed)
    for index, shot in enumerate(board.shots):
        count = keyframe_counts.get(shot.scene_id or "", 0)
        given = shot.keyframe_n
        right = (
            given is not None
            and 1 <= given <= len(image_scenes)
            and image_scenes[given - 1] == shot.scene_id
        )
        if given is not None and not right and len(notes) < MAX_TRIM_NOTES:
            notes.append(f"keyframe_fixed:shot_{index}")
        middle = count // 2 + 1 if shot.scene_id is not None and count >= 1 else None
        shots.append(shot.model_copy(update={"keyframe_n": middle}))
    return board.model_copy(update={"shots": shots, "trimmed": notes})


def settle_storyboard(
    board: StoryboardDraft,
    *,
    image_scenes: Sequence[str],
    keyframe_counts: Mapping[str, int],
    verified: Mapping[str, Collection[str]],
    terms: Mapping[str, str],
    heavy_text_scenes: Collection[str] = (),
) -> StoryboardDraft:
    """The model's storyboard as it is kept: `used` is code's to set (a suggestion the model
    marked used starts unused), keyframes belong to their scene, a dish name the repair left
    in a shot is written down (`dish_unverified:shot_i:name`), and any fallback scene with heavy
    burned-in text is flagged (`heavy_text:shot_i`) for the screen to warn about."""
    board = board.model_copy(
        update={
            "shots": [
                shot.model_copy(
                    update={
                        "suggestions": [
                            item.model_copy(update={"used": False}) for item in shot.suggestions
                        ]
                    }
                )
                for shot in board.shots
            ]
        }
    )
    board = fix_storyboard_keyframes(
        board, image_scenes=image_scenes, keyframe_counts=keyframe_counts
    )
    notes = list(board.trimmed)
    for index, name in unverified_shot_dishes(board, verified, terms):
        if len(notes) < MAX_TRIM_NOTES:
            notes.append(f"dish_unverified:shot_{index}:{name[:60]}")
    if heavy_text_scenes:
        heavy_set = set(heavy_text_scenes)
        for index, shot in enumerate(board.shots):
            tag = f"{_HEAVY_TEXT_FLAG}shot_{index}"
            if shot.scene_id in heavy_set and tag not in notes and len(notes) < MAX_TRIM_NOTES:
                notes.append(tag)
    return board.model_copy(update={"trimmed": notes})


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
_NO_REPAIR_IMAGES = frozenset({"codex", "agy"})  # providers whose repair call carries no pictures


class ClaudePlanner:
    """The three Claude calls; collects an `AiRunRecord` per attempt (`take_runs`)."""

    def __init__(self, client: AiProvider, settings: Settings) -> None:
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

    @property
    def _provider(self) -> str:
        """The `Settings.ai_provider` value of the adapter in use ("claude", "codex", "agy")."""
        return provider_key(str(getattr(self.client, "provider", "")))

    def _qc_max_images(self) -> int:
        """Frames the video check looks at: the agy sheets hold at most `agy_qc_max_images`."""
        cap = self.settings.claude_max_images
        return min(cap, self.settings.agy_qc_max_images) if self._provider == "agy" else cap

    def _compact(self) -> bool:
        """The compact timeline answer for the provider in use: its own entry of
        `planning_compact_by_provider`, else `planning_compact_answer` (Claude: off)."""
        by_provider = self.settings.planning_compact_by_provider
        return by_provider.get(self._provider, self.settings.planning_compact_answer)

    def _model(self, *, qc: bool = False) -> str | None:
        """`claude_model` is a Claude model name: only Claude is sent it. Codex and agy answer
        with their own configured model (a Claude name would make them fail); None asks for it."""
        if self._provider != "claude":
            return None
        if qc:
            return self.settings.claude_qc_model or self.settings.claude_model or None
        return self.settings.claude_model or None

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
            model=self._model(),
            salvage=salvage,
        )

    def complete_idea(self, request: IdeaRequest) -> IdeaDraft:
        """The owner's typed idea as a ConceptDraft plus its shots (phase B, I1). A hook that names
        a dish the verified menu lacks triggers the one repair; what stays is flagged by the
        caller (`settle_idea`) instead of losing the idea."""
        return self._structured(
            IdeaDraft,
            PlanningContext(pillar=request.pillar, format_candidates=request.format_options),
            purpose=PURPOSE_IDEA_COMPLETE,
            # A revision (S4b) is recorded as its own version: the answers can be told apart.
            prompt_version=IDEA_COMPLETE_PROMPT_VERSION + ("+revise" if request.revision else ""),
            prompt=render_idea_complete_prompt(request),
            images=(),
            model=self._model(),
            soft_check=lambda idea: idea_dish_problems(idea, request.menu),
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
                s.scene_id: SceneBounds(s.start_ms, s.end_ms, s.source_video_id, s.animated_min_ms)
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
        compact = self._compact()
        return self._structured(
            TimelineDraft,
            ctx,
            purpose=PURPOSE_TIMELINE,
            prompt_version=TIMELINE_PROMPT_VERSION + ("+compact" if compact else ""),
            prompt=render_timeline_prompt(request, compact=compact),
            images=tuple(path for _, path in request.images),
            model=self._model(),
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
                + (
                    kept_scene_problems(
                        request.scene_review,
                        draft.timeline.scene_ids,
                        available={s.scene_id for s in request.shortlist},
                    )
                    if request.scene_review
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
            images=request.storyboard[: self._qc_max_images()],
            model=self._model(qc=True),
        )

    def storyboard_context(self, request: StoryboardRequest) -> PlanningContext:
        return PlanningContext(
            pillar=request.concept.pillar,
            concept_id=request.concept_id,
            scenes={
                s.scene_id: SceneBounds(s.start_ms, s.end_ms, s.source_video_id, s.animated_min_ms)
                for s in request.shortlist
            },
            video_format=request.video_format,
        )

    def build_storyboard(self, request: StoryboardRequest) -> StoryboardDraft:
        """The storyboard of one idea (phase B): shots over the locked shortlist. A dish name a
        scene cannot name (`verified_dishes`) triggers the one repair; what stays is flagged by
        the caller (`settle_storyboard`) instead of losing the storyboard."""
        verified = {s.scene_id: s.verified_dishes for s in request.shortlist}
        return self._structured(
            StoryboardDraft,
            self.storyboard_context(request),
            purpose=PURPOSE_STORYBOARD,
            prompt_version=STORYBOARD_PROMPT_VERSION,
            prompt=render_storyboard_prompt(request),
            images=tuple(path for _, path in request.images),
            model=self._model(),
            image_scenes=tuple(scene_id for scene_id, _ in request.images),
            soft_check=lambda board: storyboard_dish_problems(board, verified, request.menu_terms),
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
        step = purpose
        for attempt in (1, 2):
            # Codex and agy get no pictures with the repair: it fixes the structure of an answer
            # the pictures already informed (the original prompt is resent), and each picture costs
            # a tool call. Claude keeps its behaviour.
            sends_images = attempt == 1 or self._provider not in _NO_REPAIR_IMAGES
            request = ClaudeRequest(
                purpose=purpose,
                prompt_version=prompt_version,
                system=SYSTEM_PROMPT,
                prompt=current,
                schema=schema,
                images=images if sends_images else (),
                model=model,
                image_scenes=image_scenes if sends_images else (),
                step=step,
            )
            configured = model or self.client.model
            digest = input_hash(request, configured)
            started = time.monotonic()
            try:
                result = self.client.complete_json(request)
            except Exception as exc:
                self._log_call(request, attempt, started, failed=True)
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
            self._log_call(request, attempt, started)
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
                # The name of the provider that answered (ai/base.py), never a fixed "Claude".
                label = provider_label(getattr(self.client, "provider", "")) or "AI"
                detail = sanitize_error(
                    f"{purpose}: {label} output failed validation after one repair attempt: "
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
            # What the second call fixes decides its model (ai/base.py AI_STEPS): the structure of
            # an answer that did not validate, or a valid answer's dish/overlap/house-rule problem.
            step = STEP_REPAIR if errors else STEP_REPAIR_SEMANTIC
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

    def _log_call(
        self, request: ClaudeRequest, attempt: int, started: float, *, failed: bool = False
    ) -> None:
        """One INFO line per AI call: where the minutes of a script go (provider, step, attempt,
        pictures sent, prompt size, seconds)."""
        logger.info(
            "AI call: provider=%s purpose=%s attempt=%d images=%d prompt_bytes=%d seconds=%.1f%s",
            self._provider,
            request.purpose,
            attempt,
            len(request.images),
            len(request.prompt.encode("utf-8")),
            time.monotonic() - started,
            " failed" if failed else "",
        )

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


@dataclass
class _Proposal:
    """The ideas of one concept call (saved as `proposed`) and what the checks on them and the
    next call need."""

    pillar: ContentPillar
    scope: DraftScope | None
    hint_pillar: str | None
    menu: tuple[MenuEntry, ...]
    feedback: tuple[dict[str, Any], ...]
    offered: list[str]
    format_history: list[str]
    concept_runs: list[AiRunRecord]
    dropped: list[dict[str, Any]]
    batch: ConceptBatch
    concept_ids: list[uuid.UUID]


@dataclass(frozen=True)
class StoryboardOutcome:
    """What an `auto_script=false` plan leaves: the ideas it saved, the one that got a storyboard
    and that storyboard."""

    concept_ids: list[uuid.UUID]
    storyboard_concept_id: uuid.UUID
    storyboard: StoryboardDraft
    pillar: ContentPillar


@dataclass(frozen=True)
class IdeaOutcome:
    """What a user-typed idea leaves: the stored idea (`proposed`) as the model completed it and
    the checks settled it (no timeline and no storyboard are made)."""

    concept_id: uuid.UUID
    idea: IdeaDraft
    pillar: ContentPillar
    # What happened after the idea was saved: the library check (None: it did not get that far),
    # the shots it found no scene for, and whether the storyboard was made (else why not).
    coverage_ok: bool | None = None
    missing_shots: int = 0
    storyboard_created: bool = False
    storyboard_error: str | None = None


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


# What an idea keeps when it is rewritten from staff's note: the clip source it was planned in and
# where it came from. Its shots, coverage and choices are about the old version.
_REVISE_KEPT = (SCOPE_KEY, "origin")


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
        return self._across_pillars(self._plan, pillar, scope, video_format)

    def create_storyboard(
        self,
        pillar: ContentPillar | None = None,
        *,
        scope: DraftScope | None = None,
        video_format: str | None = None,
    ) -> "StoryboardOutcome":
        """`create_draft` for `auto_script=false`: the same ideas and shortlists, but the plan
        stops at the first idea with enough scenes, which gets a storyboard (one Claude call)
        instead of a timeline. The ideas that do not fit are NOT archived: staff may still ask
        for their storyboard later. The same pillar fallback as `create_draft`."""
        return self._across_pillars(self._plan_storyboard, pillar, scope, video_format)

    def create_idea(
        self,
        user_idea: str,
        pillar: ContentPillar | None = None,
        *,
        scope: DraftScope | None = None,
        video_format: str | None = None,
    ) -> "IdeaOutcome":
        """The idea the owner typed, completed by one Claude call into an idea plus the shots the
        library must hold, and stored as a `proposed` idea (`data["origin"] == "user_idea"`). No
        library check, no storyboard and no timeline: those are later steps. The pillar comes
        from the request or the format, else from the mix, as in `create_draft`."""
        return self._across_pillars(
            partial(self._plan_idea, user_idea=user_idea), pillar, scope, video_format
        )

    def revise_idea(self, concept_id: uuid.UUID, note: str) -> "IdeaOutcome":
        """Rewrite an idea that has no storyboard yet from staff's note: THE SAME idea (one Claude
        call, `idea_complete` with the idea as it stands and the note; no new idea is made).

        An idea the owner typed is completed again and its shots are looked for in the library
        again (`_after_idea`: the storyboard follows when the library covers them); the old
        coverage and the choice made for its gaps go, they were about the old shots. An idea the AI
        proposed is only rewritten: it has no shots and nothing is checked. The idea is changed
        only when the answer is good; a failure leaves it exactly as it was."""
        if not self._menu_terms():
            raise MenuNotApprovedError(MENU_MISSING_MESSAGE)
        with self.factory() as session:
            row = session.get(Concept, concept_id)
            if row is None:
                raise PlanningError("ý tưởng không tồn tại")
            payload, extras = split_concept_data(row.data)
            if extras.get("storyboard") is not None:
                raise PlanningError(
                    "ý tưởng đã có bảng phân cảnh: hãy sửa ngay trên bảng phân cảnh"
                )
            if row.status is not ConceptStatus.PROPOSED:
                raise PlanningError(
                    f"ý tưởng đang ở trạng thái {row.status.value}, "
                    "chỉ sửa được ý tưởng mới đề xuất"
                )
            try:
                draft = ConceptDraft.model_validate(payload)
            except ValueError as exc:
                raise PlanningError("ý tưởng thiếu dữ liệu để sửa") from exc
            pillar = row.pillar
            scope = restore_scope(session, extras.get(SCOPE_KEY))
            stored = extras.get("idea")
            owner_idea = extras.get("origin") == "user_idea" and isinstance(stored, dict)
            typed = stored.get("text") if isinstance(stored, dict) else None
            text = typed if owner_idea and isinstance(typed, str) and typed else row.summary
            previous: dict[str, Any] = {
                "title": draft.title,
                "hook": draft.hook,
                "summary": draft.summary,
                "angle": draft.angle,
            }
            if owner_idea and isinstance(stored, dict):
                for key in ("shots", "unverified_dishes"):
                    if stored.get(key):
                        previous[key] = stored[key]
        menu = self._menu()
        # The idea keeps its video format: a note rewrites the idea, it does not pick another kind.
        offered = (
            [draft.format]
            if draft.format is not None and get_format(draft.format) is not None
            else rank_candidates(
                pillar.value,
                self._recent_formats(),
                set(PILLAR_FORMATS[pillar.value]),
                limit=self.settings.planning_format_candidates,
            )
        )
        request = IdeaRequest(
            pillar=pillar.value,
            user_idea=text,
            brand_brief=self.settings.brand_brief,
            menu=menu,
            format_options=tuple(offered),
            campaign_note=scope.note if scope else "",
            revision={"previous": previous, "note": note},
        )
        try:
            idea = self.planner.complete_idea(request)
        finally:
            self._persist_runs()
        rewritten = idea.concept
        if rewritten.format is None:
            rewritten = rewritten.model_copy(update={"format": offered[0]})
        idea = settle_idea(idea.model_copy(update={"concept": rewritten}), menu)
        self._persist_revised_idea(concept_id, idea, text, owner_idea=owner_idea)
        saved = IdeaOutcome(concept_id=concept_id, idea=idea, pillar=pillar)
        return self._after_idea(saved, scope) if owner_idea else saved

    def _persist_revised_idea(
        self, concept_id: uuid.UUID, idea: IdeaDraft, text: str, *, owner_idea: bool
    ) -> None:
        """Put the rewritten idea in the row of the same idea: its fields, its shots (an owner's
        idea) and nothing of what was about the old version (coverage, choices). The clip source
        and the origin stay."""
        draft = idea.concept
        with self.factory() as session:
            row = session.get(Concept, concept_id)
            if (
                row is None
                or row.status is not ConceptStatus.PROPOSED
                or (row.data or {}).get("storyboard") is not None
            ):
                raise PlanningError(
                    "ý tưởng đã đổi trong lúc AI sửa: mở lại ý tưởng rồi sửa lại nếu cần"
                )
            kept = {key: value for key, value in (row.data or {}).items() if key in _REVISE_KEPT}
            data: dict[str, Any] = {**draft.model_dump(mode="json"), **kept}
            if owner_idea:
                data["idea"] = idea.to_data(text)
            row.data = data
            row.summary = f"{draft.title}\nHook: {draft.hook}\n{draft.summary}"
            session.commit()

    def _plan_idea(
        self,
        pillar: ContentPillar,
        weights: dict[ContentPillar, float],
        history: list[ContentPillar],
        *,
        explicit: bool,
        fallback_from: list[ContentPillar],
        user_idea: str,
        scope: DraftScope | None = None,
        forced_format: str | None = None,
        from_format: bool = False,
    ) -> "IdeaOutcome":
        if not self._menu_terms():
            # Fail closed before spending a Claude call on an idea the dish guard cannot check.
            raise MenuNotApprovedError(MENU_MISSING_MESSAGE)
        menu = self._menu()
        # Any format of the pillar may be offered: the library is not asked here, so a format the
        # clips cannot fill yet still gets its shots and the check afterwards says what is missing.
        offered = (
            [forced_format]
            if forced_format is not None
            else rank_candidates(
                pillar.value,
                self._recent_formats(),
                set(PILLAR_FORMATS[pillar.value]),
                limit=self.settings.planning_format_candidates,
            )
        )
        request = IdeaRequest(
            pillar=pillar.value,
            user_idea=user_idea,
            brand_brief=self.settings.brand_brief,
            menu=menu,
            format_options=tuple(offered),
            campaign_note=scope.note if scope else "",
        )
        try:
            idea = self.planner.complete_idea(request)
        finally:
            self._persist_runs()
        concept = idea.concept
        if concept.format is None:
            concept = concept.model_copy(update={"format": offered[0]})
        idea = settle_idea(idea.model_copy(update={"concept": concept}), menu)
        saved = IdeaOutcome(
            concept_id=self._persist_idea(idea, user_idea, scope), idea=idea, pillar=pillar
        )
        return self._after_idea(saved, scope)

    def _after_idea(self, saved: "IdeaOutcome", scope: DraftScope | None) -> "IdeaOutcome":
        """What follows a saved idea: every shot is looked for in the library. Enough scenes: the
        storyboard call picks among them. Missing shots: stop (the gaps are stored, no AI call).
        The idea is saved either way; a storyboard that cannot be made now is left for the late
        storyboard route (the owner's click) and the reason is told."""
        concept_id = saved.concept_id
        try:
            self.storyboard_concept(concept_id, scope=scope)
        except CoverageMissingError as stop:
            return replace(saved, coverage_ok=False, missing_shots=len(stop.result.missing))
        except Exception as exc:
            logger.warning("the storyboard of idea %s was not made: %s", concept_id, exc)
            reason = (
                INVALID_OUTPUT_NOTICES[PURPOSE_STORYBOARD]
                if isinstance(exc, ClaudeInvalidOutputError)
                else str(exc)
                if isinstance(exc, PlanningError)
                else STORYBOARD_LATER_NOTICE
            )
            return replace(
                saved, coverage_ok=self._stored_coverage_ok(concept_id), storyboard_error=reason
            )
        return replace(saved, coverage_ok=True, storyboard_created=True)

    def _stored_coverage_ok(self, concept_id: uuid.UUID) -> bool | None:
        with self.factory() as session:
            row = session.get(Concept, concept_id)
            stored = (row.data or {}).get(COVERAGE_KEY) if row is not None else None
        ok = stored.get("ok") if isinstance(stored, dict) else None
        return ok if isinstance(ok, bool) else None

    def _board_for_script(
        self, concept_id: uuid.UUID, board: StoryboardDraft | None
    ) -> dict[str, Any] | None:
        """The approved board for the script prompt; the scenes the owner made for a shot of it
        (animated scenes, `planning/animated_attach.py`) are marked to keep."""
        if board is None:
            return None
        with self.factory() as session:
            made = {item.scene_id for item in animated_attachments(session, concept_id)}
        return mark_kept_scenes(board.to_data(), made)

    def _with_attached_scenes(
        self, concept_id: uuid.UUID, board: StoryboardDraft
    ) -> StoryboardDraft:
        """The animated scenes made for a shot of the idea are on its board even when the AI chose
        other scenes (K4-animcover): the owner made them for those shots."""
        with self.factory() as session:
            row = session.get(Concept, concept_id)
            scenes = idea_attachments(animated_attachments(session, concept_id))
            extras = split_concept_data(row.data)[1] if row is not None else {}
            min_durations = scene_min_durations(session, scenes.values())
        words = {need.index: need.description for need in idea_needs(extras)}
        pinned = pin_idea_scenes(
            board.to_data(), scenes, words, len(words), min_durations=min_durations
        )
        return board if pinned is None else StoryboardDraft.model_validate(pinned)

    def _with_animated_sources(
        self, concept_id: uuid.UUID, scope: DraftScope | None
    ) -> DraftScope | None:
        """The animated scenes made for a shot of this idea belong to the clips it is planned in
        (a picked set must not hide them), so the scenes pinned to the board can be shortlisted."""
        if scope is None or scope.source_ids is None:
            return scope
        with self.factory() as session:
            made = attached_sources(animated_attachments(session, concept_id))
        if not made or scope.source_ids.issuperset(made):
            return scope
        return replace(scope, source_ids=scope.source_ids | frozenset(made))

    def _check_coverage(
        self,
        concept_id: uuid.UUID,
        needs: Sequence[ShotNeed],
        extras: Mapping[str, Any],
        scope: DraftScope | None,
    ) -> CoverageResult:
        """Look for every shot in the library (no AI) and keep the answer in the idea."""
        result = CoverageChecker(self.settings, self.factory, self.search, self.resolver).check(
            needs, scope.source_ids if scope is not None else None, concept_id
        )
        with self.factory() as session:
            row = session.get(Concept, concept_id)
            if row is not None:
                data = dict(row.data or {})
                data[COVERAGE_KEY] = coverage_data(result, extras, data.get(COVERAGE_KEY))
                row.data = data
                session.commit()
        return result

    def _across_pillars[PlanT](
        self,
        plan: Callable[..., PlanT],
        pillar: ContentPillar | None,
        scope: DraftScope | None,
        video_format: str | None,
    ) -> PlanT:
        """Pick the pillar (explicit, from the format, or the mix) and run `plan` on it."""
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
            return plan(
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
                return plan(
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
        proposal = self._propose_ideas(
            pillar,
            weights,
            history,
            explicit=explicit,
            fallback_from=fallback_from,
            scope=scope,
            forced_format=forced_format,
            from_format=from_format,
        )
        chosen, closest = self._pick_fitting(proposal, archive=True)
        if chosen is None:
            raise self._no_fit_error(proposal, closest)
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
            menu=proposal.menu,
            feedback=proposal.feedback,
            concept_runs=proposal.concept_runs,
            scope=scope,
            from_format=from_format,
            format_selection={
                "selected": draft.format,
                "explicit": forced_format is not None,
                "candidates": proposal.offered,
                "recent_formats": proposal.format_history[:8],
            },
            extra_report=({DROPPED_CONCEPTS_KEY: proposal.dropped} if proposal.dropped else None),
        )

    def _plan_storyboard(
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
    ) -> "StoryboardOutcome":
        proposal = self._propose_ideas(
            pillar,
            weights,
            history,
            explicit=explicit,
            fallback_from=fallback_from,
            scope=scope,
            forced_format=forced_format,
            from_format=from_format,
        )
        chosen, closest = self._pick_fitting(proposal, archive=False)
        if chosen is None:
            raise self._no_fit_error(proposal, closest)
        concept_id, draft, shortlist = chosen
        board = self._storyboard_concept(
            concept_id, draft, shortlist, pillar=pillar, feedback=proposal.feedback, scope=scope
        )
        return StoryboardOutcome(
            concept_ids=proposal.concept_ids,
            storyboard_concept_id=concept_id,
            storyboard=board,
            pillar=pillar,
        )

    def _propose_ideas(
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
    ) -> "_Proposal":
        """The first half of a plan: the checks that need no Claude call, the concept call and
        the ideas it brought, saved as `proposed`."""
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
        return _Proposal(
            pillar=pillar,
            scope=scope,
            hint_pillar=hint_pillar,
            menu=menu,
            feedback=feedback,
            offered=offered,
            format_history=format_history,
            concept_runs=concept_runs,
            dropped=dropped,
            batch=batch,
            concept_ids=concept_ids,
        )

    def _pick_fitting(
        self, proposal: "_Proposal", *, archive: bool
    ) -> tuple[
        tuple[uuid.UUID, ConceptDraft, list[ShortlistScene]] | None,
        tuple[VideoFormat, LibraryStats] | None,
    ]:
        """The first idea, in Claude's order, whose shortlist has the scenes and dishes its
        format needs, and the closest miss (for the message when none fits). `archive`: an idea
        that does not fit is archived (a draft that will be scripted); otherwise it stays
        proposed (a storyboard run)."""
        pillar, scope, menu = proposal.pillar, proposal.scope, proposal.menu
        feedback = proposal.feedback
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
        for concept_id, draft in zip(proposal.concept_ids, proposal.batch.concepts, strict=True):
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
            if archive:
                self._set_concept_status(concept_id, ConceptStatus.ARCHIVED)
            stats = self._shortlist_stats(shortlist, menu)
            if closest is None or stats.scenes > closest[1].scenes:
                closest = (fmt, stats)
        return chosen, closest

    def _no_fit_error(
        self, proposal: "_Proposal", closest: tuple[VideoFormat, LibraryStats] | None
    ) -> NotEnoughScenesError:
        if closest is None:  # no concept at all: judged as the pillar's own formula
            legacy = resolve_format(None, proposal.pillar.value)
            assert legacy is not None
            closest = (legacy, LibraryStats(0, frozenset()))
        return NotEnoughScenesError(
            self._concepts_shortage_message(*closest, proposal.scope, pillar=proposal.hint_pillar)
        )

    def storyboard_concept(
        self, concept_id: uuid.UUID, *, scope: DraftScope | None = None, revise: bool = False
    ) -> "StoryboardOutcome":
        """The storyboard of an idea that was proposed earlier (one Claude call; the idea itself
        is not asked for again), after the same shortlist and fit check a new idea gets.

        `revise`: the idea already has a storyboard waiting for staff (`shortlisted`) and a
        review of it; the model gets the old board and the review and the new board replaces it."""
        if not self._menu_terms():
            raise MenuNotApprovedError(MENU_MISSING_MESSAGE)
        with self.factory() as session:
            concept = session.get(Concept, concept_id)
            if concept is None:
                raise PlanningError("ý tưởng không tồn tại")
            wanted = ConceptStatus.SHORTLISTED if revise else ConceptStatus.PROPOSED
            if concept.status is not wanted:
                raise PlanningError(
                    f"ý tưởng đang ở trạng thái {concept.status.value}, "
                    + (
                        "chỉ sửa được bảng phân cảnh đang chờ duyệt"
                        if revise
                        else "chỉ lập bảng phân cảnh được cho ý tưởng mới đề xuất"
                    )
                )
            pillar = concept.pillar
            payload, extras = split_concept_data(concept.data)
            needs = [] if revise else idea_needs(extras)
            revision = storyboard_revision(extras) if revise else None
            if revise and revision is None:
                raise PlanningError("chưa có bảng phân cảnh và góp ý để sửa")
            if scope is None:
                scope = restore_scope(session, extras.get(SCOPE_KEY))
            try:
                draft = ConceptDraft.model_validate(payload)
            except ValueError as exc:
                raise PlanningError("ý tưởng thiếu dữ liệu để lập bảng phân cảnh") from exc
        pinned: list[uuid.UUID] = []
        if needs:
            # An idea that came with its shots (the owner's own): the library must hold them all
            # before the AI is asked for a storyboard, and the scenes that cover them lead the
            # candidates. Nothing is invented to fill a gap.
            checked = self._check_coverage(concept_id, needs, extras, scope)
            if not checked.ok:
                raise CoverageMissingError(concept_id, pillar, checked)
            pinned = [item.scene_id for item in checked.covered]
        scope = self._with_animated_sources(concept_id, scope)
        feedback = self._negative_feedback()
        rejected = {
            scene_id
            for item in feedback
            for scene_id in item.get("scene_ids", [])
            if item["kind"] == "rejected_render"
        }
        menu = self._menu()
        fmt = resolve_format(draft.format, pillar.value)
        assert fmt is not None
        shortlist = self._shortlist(
            draft,
            pillar,
            self._previous_export_scenes(),
            rejected,
            scope,
            seed_key=str(concept_id),
            minimum=self._needed_scenes(fmt),
            min_dishes=fmt.min_dishes,
            menu=menu,
            pinned=pinned,
        )
        if not self._concept_fits(fmt, shortlist, menu):
            raise NotEnoughScenesError(
                self._idea_shortage_message(
                    fmt, self._shortlist_stats(shortlist, menu), pillar, scope
                )
            )
        board = self._storyboard_concept(
            concept_id,
            draft,
            shortlist,
            pillar=pillar,
            feedback=feedback,
            scope=scope,
            revision=revision,
        )
        return StoryboardOutcome(
            concept_ids=[concept_id],
            storyboard_concept_id=concept_id,
            storyboard=board,
            pillar=pillar,
        )

    def _storyboard_concept(
        self,
        concept_id: uuid.UUID,
        draft: ConceptDraft,
        shortlist: list[ShortlistScene],
        *,
        pillar: ContentPillar,
        feedback: Sequence[dict[str, Any]],
        scope: DraftScope | None,
        revision: dict[str, Any] | None = None,
    ) -> StoryboardDraft:
        """The storyboard call of one idea that fits: ask, settle the answer (suggestions unused,
        keyframes of the right scene, dish names flagged), keep it in `Concept.data` and mark the
        idea `shortlisted` (a storyboard waits for staff). A revision replaces the old board: its
        review and approval go (the new board is reviewed afresh) and the notes sent to the model
        are closed."""
        fmt = resolve_format(draft.format, pillar.value)
        assert fmt is not None
        request = StoryboardRequest(
            concept_id=str(concept_id),
            concept=draft,
            shortlist=tuple(shortlist),
            negative_feedback=tuple(feedback),
            images=self._images(shortlist),
            campaign_note=scope.note if scope else "",
            video_format=fmt.key,
            menu_terms=self._menu_terms(),
            revision=revision,
        )
        try:
            board = self.planner.build_storyboard(request)
        except BaseException as exc:
            self._persist_runs()
            # The idea is saved: a job that runs again asks for its storyboard (no new ideas).
            setattr(exc, RESUME_CONCEPT_ATTR, concept_id)
            raise
        self._persist_runs()
        board = settle_storyboard(
            board,
            image_scenes=tuple(scene_id for scene_id, _ in request.images),
            keyframe_counts=self._keyframe_counts([s.scene_id for s in shortlist]),
            verified={s.scene_id: s.verified_dishes for s in shortlist},
            terms=request.menu_terms,
            heavy_text_scenes={s.scene_id for s in shortlist if s.has_heavy_text},
        )
        board = self._with_attached_scenes(concept_id, board)
        with self.factory() as session:
            row = session.get(Concept, concept_id)
            if row is not None:
                kept = {k: v for k, v in (row.data or {}).items() if k not in REVIEW_KEYS}
                row.data = {**kept, "storyboard": board.to_data()}
                row.status = ConceptStatus.SHORTLISTED
                if revision is not None:
                    session.execute(
                        update(FeedbackEvent)
                        .where(
                            FeedbackEvent.concept_id == concept_id,
                            FeedbackEvent.source == "storyboard",
                            FeedbackEvent.status == "sent",
                        )
                        .values(status="resolved")
                    )
                session.commit()
        return board

    def _keyframe_counts(self, scene_ids: Sequence[str]) -> dict[str, int]:
        """How many keyframes each scene has: the range of `keyframe_n` of its shots."""
        with self.factory() as session:
            rows = session.execute(
                select(Scene.id, Scene.keyframes).where(
                    Scene.id.in_([uuid.UUID(scene_id) for scene_id in scene_ids])
                )
            )
            return {str(scene_id): len(keyframes or []) for scene_id, keyframes in rows}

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
        storyboard: StoryboardDraft | None = None,
        scene_review: Mapping[str, Any] | None = None,
        keep: BatchKeep | None = None,
        revision_based_on: str | None = None,
    ) -> Timeline:
        """Write the script (timeline) of one chosen concept: the Claude call and its checks.
        `storyboard`: the board staff approved; the script follows it and is checked against it.
        `keep`: a batch revision (revise_batch.py): what the person set in the old version is given
        back by code after the answer, and a note the house rules undo is reported."""
        fmt = resolve_format(draft.format, pillar.value)
        assert fmt is not None
        selection = format_selection or {
            "selected": fmt.key,
            "explicit": True,
            "candidates": [fmt.key],
            "recent_formats": self._recent_formats()[:8],
        }
        self._begin_scripting(concept_id, restore_status)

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
            storyboard=self._board_for_script(concept_id, storyboard),
            scene_review=scene_review,
        )
        try:
            result = self.planner.build_timeline(timeline_request)
        except BaseException as exc:
            self._persist_runs()
            self._leave_scripting(concept_id, restore_status)
            # The idea is saved: a job that runs again (a Claude wait, a transient error) scripts
            # this same idea instead of asking for a new batch (no duplicate ideas).
            setattr(exc, RESUME_CONCEPT_ATTR, concept_id)
            raise
        # The answer is compared with the approved board as the model wrote it, before any code
        # (effect floor, house rules) touches it: only the model's own differences count.
        animated_mins = {
            s.scene_id: s.animated_min_ms for s in shortlist if s.animated_min_ms is not None
        }
        plan_report = (
            follow_report(storyboard, result.timeline, animated_mins=animated_mins)
            if storyboard is not None
            else {}
        )
        # A batch revision: what the person placed, styled or drew in the old version comes back
        # by code, whatever the AI wrote, before the effect floor and the house rules run.
        keep_warnings: list[Any] = []
        text_map: dict[int, int] = {}
        kept_strong: frozenset[int] = frozenset()
        if keep is not None:
            restored, keep_warnings, text_map, kept_strong = restore_user_edits(
                result.timeline, keep
            )
            result = result.model_copy(update={"timeline": restored})
        # Every draft shows its format's effects: what Claude left plain gets the format's
        # gentle default (planning/effects.py); Claude's own choices are kept. Then the house
        # rules trim what breaks the editing limits; they record it, never reject.
        floored = apply_effect_floor(result.timeline, fmt)
        with self.factory() as lid_session:  # steam over a pot needs the lid moment (R1e)
            clip_scenes = [c.scene_id for c in floored.tracks.video]
            lid_scenes = lid_time_scenes(lid_session, clip_scenes)
            animated = animated_scene_ids(lid_session, clip_scenes)
            cut_facts = load_scene_cut_facts(lid_session, clip_scenes)
        timeline, house_fixes = apply_house_rules(
            floored,
            fmt,
            lid_scenes=lid_scenes,
            keep_strong=kept_strong,
            animated_scenes=animated,
            dissolve_ms=self.settings.render_dissolve_ms,
            long_dissolve_ms=self.settings.render_long_dissolve_ms,
            fps=self.settings.render_fps,
            scene_facts=cut_facts,  # windows out of the dark, transitions with footage (T4/T5/T6)
        )
        # a clip the cut fixes trimmed moved the clock: the beats follow it
        result = result.model_copy(update={"beats": retimed_beats(result.beats, floored, timeline)})
        if keep is not None:  # a note whose text the rules changed back is not done
            keep_warnings += feedback_overridden(floored, timeline, house_fixes, keep, text_map)
        # Code-only numerals ("Số lớn", Top 3) come after the rules, so a collage they made single
        # is eligible; their fix codes join the same list.
        timeline, numeral_fixes = apply_numerals(timeline, result.beats, fmt)
        house_fixes += numeral_fixes
        # The checklist ticks ("Danh sách tích món") are code-only too, set from the dishes the
        # timeline verified; the rules and the numerals have already decided which clips stay.
        timeline, checklist_fixes = apply_checklist(timeline, fmt)
        house_fixes += checklist_fixes
        heavy_by_scene = {s.scene_id: s.has_heavy_text for s in shortlist}
        heavy_used = any(heavy_by_scene.get(sid, False) for sid in timeline.scene_ids)
        if heavy_used:
            notes = list(timeline.editor_notes)
            if HEAVY_TEXT_NOTICE not in notes and len(notes) < 10:
                notes.append(HEAVY_TEXT_NOTICE)
                timeline = timeline.model_copy(update={"editor_notes": notes})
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
            **plan_report,
            **self._cut_warnings(plan_report, house_fixes),
            **({"derived": derived_notes} if derived_notes else {}),
            **({"heavy_text_warnings": [HEAVY_TEXT_NOTICE]} if heavy_used else {}),
            **(
                {"scope_warnings": [GONE_CLIPS_WARNING.format(n=scope.gone)]}
                if scope is not None and scope.gone
                else {}
            ),
            **(extra_report or {}),
            **self._scene_change_report(scene_review, revision, result.timeline),
            **(
                {"revision_warnings": [w.to_json() for w in keep_warnings]} if keep_warnings else {}
            ),
        }
        if (
            revision_of is not None
            and revision_based_on is not None
            and self._changed_since(revision_of, revision_based_on)
        ):
            # A person changed the draft while Claude wrote its rewrite: the rewrite was planned
            # on the old version, so it is dropped (the idea is back to its state before)
            self._leave_scripting(concept_id, restore_status)
            raise PlanningError(REVISION_EDITED_MESSAGE, notice=REVISION_EDITED_MESSAGE)
        return self._persist_timeline(concept_id, result, checker, ctx, report)

    @staticmethod
    def _cut_warnings(plan_report: Mapping[str, Any], house_fixes: Sequence[str]) -> dict[str, Any]:
        """`plan_warnings` (the key the draft's warnings list reads) with what the cut fixes only
        warn about (planning/cut_fix.py) after the storyboard's own; nothing when there is none."""
        messages = [fix_message(code) for code in house_fixes if is_cut_warning(code)]
        if not messages:
            return {}
        return {"plan_warnings": [*(plan_report.get("plan_warnings") or []), *messages]}

    def _changed_since(self, timeline_id: uuid.UUID, fingerprint: str) -> bool:
        """True when the stored draft has changed since `fingerprint` was taken, or is gone."""
        with self.factory() as session:
            row = session.get(Timeline, timeline_id)
            return row is None or timeline_fingerprint(row.data) != fingerprint

    @staticmethod
    def _scene_change_report(
        scene_review: Mapping[str, Any] | None,
        revision: Mapping[str, Any] | None,
        timeline: SchemaTimeline,
    ) -> dict[str, Any]:
        """`revision_scene_reasons` (scene id -> a reason in Vietnamese) for the scenes a batch
        revision changed that the owner did not mark "Đổi" or "Bỏ": the screen "AI đã đổi gì"
        shows it next to the scene. Nothing when there is no batch or no such change."""
        if not scene_review or not revision:
            return {}
        previous = revision.get("previous")
        clips = previous.get("clips") if isinstance(previous, Mapping) else None
        reasons = scene_change_reasons(
            scene_review,
            [c for c in clips or [] if isinstance(c, Mapping)],
            timeline.scene_ids,
            timeline.editor_notes,
        )
        return {"revision_scene_reasons": reasons} if reasons else {}

    def script_existing_concept(
        self, concept_id: uuid.UUID, *, scope: DraftScope | None = None, board_ready: bool = False
    ) -> Timeline:
        """Plan the script of an idea that was proposed earlier but never scripted (one Claude call
        for the timeline; the concept itself is not asked for again). `board_ready`: script it from
        the storyboard waiting for review as if approved, WITHOUT recording an approval."""
        return self._script_stored_concept(concept_id, scope=scope, board_ready=board_ready)

    def auto_script_idea(self, concept_id: uuid.UUID) -> Timeline:
        """ "Viết luôn" with the owner's own idea: plan the script from its storyboard by code (one
        Claude call). It is NOT an approval: no `storyboard_approved` is recorded (that is only
        the "OK, chuyển sang biên tập" click, and 3D suggestions wait for it). Raises
        `AutoScriptStop` (nothing is changed) when staff must look first: the library lacks a
        shot, a dish the menu does not verify is in the idea or on a shot, or the board is not
        waiting for review. A script that fails afterwards leaves the idea waiting for review, so
        the "OK, chuyển sang biên tập" click can try again."""
        with self.factory() as session:
            concept = session.get(Concept, concept_id)
            if concept is None:
                raise PlanningError("ý tưởng không tồn tại")
            problem = _auto_approve_problem(concept)
            if problem is not None:
                raise AutoScriptStop(problem)
        return self.script_existing_concept(concept_id, board_ready=True)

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
        review_batch: Mapping[str, Any] | None = None,
    ) -> Timeline:
        """ "Yêu cầu sửa" (a reviewer's note) or an editorial QC "revise": script the SAME idea
        again (one timeline call, no new concepts) with the old version shown as `previous`, its
        scenes kept in the shortlist and left out of the anti-repetition check, so the fix keeps
        what was fine. The old draft is kept; the new one records `revision_of`.

        `review_batch` (the editor's "Gửi AI sửa tất cả", revise_batch.py): every old scene is
        pinned except the ones marked "Đổi" or "Bỏ" (left out of the shortlist) and the ones with
        only a note; a scene not marked is kept without saying so, unless the batch has a note on
        the whole video. After the answer, a held scene that is missing is repaired once. What was
        typed (a note on a scene, a text, a second, the whole video) goes to the AI."""
        with self.factory() as session:
            timeline = session.get(Timeline, timeline_id)
            script = session.get(Script, timeline.script_id) if timeline is not None else None
            if script is None or session.get(Concept, script.concept_id) is None:
                raise PlanningError(REDO_GONE_MESSAGE)
            idea = script.concept_id
            data = timeline.data if timeline is not None and isinstance(timeline.data, dict) else {}
            report = (
                timeline.validation_report
                if timeline is not None and isinstance(timeline.validation_report, dict)
                else {}
            )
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
        if not review_batch:
            return self._script_stored_concept(
                idea,
                revision_of=timeline_id,
                revision=revision,
                pinned=pinned,
                revision_based_on=timeline_fingerprint(data),
            )
        fmt = get_format(str(report.get("format") or ""))
        marked = revision_from_batch(
            review_batch, previous["clips"], floor_ms=fmt.duration_ms[0] if fmt else None
        )
        return self._script_stored_concept(
            idea,
            revision_of=timeline_id,
            revision=revision,
            pinned=marked.pinned,
            exclude_scene_ids=marked.excluded,
            scene_review=marked.prompt,
            keep=keep_from_batch(
                review_batch, data, marked.pinned, hand_transitions(self.factory, timeline_id)
            ),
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
        scene_review: Mapping[str, Any] | None = None,
        keep: BatchKeep | None = None,
        board_ready: bool = False,
        revision_based_on: str | None = None,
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
            payload, extras = split_concept_data(concept.data)
            # An approved storyboard (staff said "OK") is scripted from the `shortlisted` state.
            # An idea this job holds (its retry) is judged by the status it had before its script.
            status = effective_status(session, concept)
            approved = (
                status is ConceptStatus.SHORTLISTED
                and (bool(extras.get("storyboard_approved")) or board_ready)
                and not again
            )
            if not again and not approved and status is not ConceptStatus.PROPOSED:
                raise PlanningError(
                    f"ý tưởng đang ở trạng thái {status.value}, chỉ lập kịch bản được "
                    "cho ý tưởng mới đề xuất"
                )
            pillar = concept.pillar
            scripts = select(func.count()).select_from(Script)
            has_scripts = bool(session.scalar(scripts.where(Script.concept_id == concept_id)))
            # The script follows the board staff approved: its scenes lead the shortlist (pinned).
            board = _approved_board(extras) if approved else None
            if board is not None:
                pinned = tuple(
                    uuid.UUID(scene_id) for scene_id in board_scene_ids(board) if _is_uuid(scene_id)
                )
            remembered = extras.get(SCOPE_KEY)
            if scope is None:
                scope = restore_scope(session, remembered)
            try:
                draft = ConceptDraft.model_validate(payload)
            except ValueError as exc:
                raise PlanningError("ý tưởng thiếu dữ liệu để lập kịch bản") from exc
        scope = self._with_animated_sources(concept_id, scope)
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
                    reported_left_out=bool(exclude_scene_ids) and revision_of is None,
                    review_left_out=bool(exclude_scene_ids) and revision_of is not None,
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
                ConceptStatus.SHORTLISTED
                if approved
                else ConceptStatus.PROPOSED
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
                else {
                    "revision_of": str(revision_of),
                    **(
                        {"revision_excluded_scenes": sorted(str(s) for s in exclude_scene_ids)}
                        if exclude_scene_ids
                        else {}
                    ),
                }
                if revision_of is not None
                else None
            ),
            revision=revision,
            revision_of=revision_of,
            storyboard=board,
            scene_review=scene_review,
            keep=keep,
            revision_based_on=revision_based_on,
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
        review_left_out: bool = False,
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
        elif stats.scenes < needed and review_left_out:
            text = (
                f"Ý tưởng này theo kiểu “{fmt.name}” mới tìm được {stats.scenes} cảnh phù hợp "
                f"(cần ít nhất {needed}) vì đã loại các cảnh bạn chọn “Đổi” hoặc “Bỏ”."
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
        heavy: dict[uuid.UUID, bool] = {}
        sizes: dict[str, tuple[int, int] | None] = {}

        def collect(queries: Sequence[str]) -> None:
            for query in dict.fromkeys(queries):
                for active in searches:
                    for hit in self.search.search(query, limit, active):
                        current = best.get(hit.scene_id)
                        if current is None or hit.score > current.score:
                            best[hit.scene_id] = hit

        def rank(hits: Sequence[SceneHit]) -> list[SceneHit]:
            items = list(hits)
            if fresh:  # "Mới + cũ": new clips rank higher and keep a share of the shortlist
                items = boost(items, fresh, self.settings.planning_fresh_boost)
            ranked_hits = sorted(items, key=lambda h: (-h.score, str(h.scene_id)))
            rng = random.Random(f"{self.settings.planning_seed}:{seed_key}")
            ranked_hits = shuffle_near_ties(ranked_hits, self.settings.planning_tie_epsilon, rng)
            ranked_hits = diversify(ranked_hits, per_source=self.settings.planning_source_cap)
            if fresh:
                ranked_hits = ensure_share(
                    ranked_hits,
                    lambda hit: hit.source_video_id in fresh,
                    share=self.settings.planning_fresh_share,
                    limit=limit,
                )
            return ranked_hits[:limit]

        collect([*draft.scene_queries, *([draft.dish_focus] if draft.dish_focus else [])])
        self._mark_heavy_text(best.keys(), heavy, sizes)
        clean_hits = [hit for sid, hit in best.items() if not heavy.get(sid, False)]
        clean_ranked = rank(clean_hits)
        named: dict[uuid.UUID, frozenset[str]] = {}  # scene -> dishes it can name (decided once)
        if len(clean_hits) < max(SHORTLIST_FLOOR, minimum) or (
            min_dishes > 0 and len(self._hit_dishes(clean_ranked, menu, named)) < min_dishes
        ):
            collect(FALLBACK_QUERIES[pillar.value])
            self._mark_heavy_text(best.keys(), heavy, sizes)
            clean_hits = [hit for sid, hit in best.items() if not heavy.get(sid, False)]
            clean_ranked = rank(clean_hits)
        need_fallback = (
            not clean_ranked
            or len(clean_ranked) < minimum
            or (min_dishes > 0 and len(self._hit_dishes(clean_ranked, menu, named)) < min_dishes)
        )
        if need_fallback:
            text_hits = [hit for sid, hit in best.items() if heavy.get(sid, False)]
            ranked = (clean_ranked + rank(text_hits))[:limit]
        else:
            ranked = clean_ranked
        if pinned:
            ranked = self._with_pinned(ranked, pinned, excluded, scope, limit)
            self._mark_heavy_text([hit.scene_id for hit in ranked], heavy, sizes)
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
            sources = {
                source.id: source
                for source in session.scalars(
                    select(SourceVideo).where(
                        SourceVideo.id.in_({s.source_video_id for s in scenes.values()})
                    )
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
                source = sources.get(scene.source_video_id)
                anim_min = (
                    animated_scene_min_ms(
                        source.origin,
                        scene.start_ms,
                        scene.end_ms,
                        source_duration_ms=source.duration_ms,
                        extracted_meta=source.extracted_meta,
                        ocr_text=ocr,
                    )
                    if source is not None
                    else None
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
                        nhip=prompt_pace(scene.cut_profile),
                        owner_notes=correction.notes() if correction else (),
                        not_dishes=correction.removed_terms if correction else (),
                        verified_dishes=tuple(sorted(named[scene.id])),
                        owner_dishes=None if owner is None else tuple(sorted(owner)),
                        has_heavy_text=heavy.get(scene.id, False),
                        animated_min_ms=anim_min,
                    )
                )
        return shortlist

    def _mark_heavy_text(
        self,
        scene_ids: Collection[uuid.UUID],
        cache: dict[uuid.UUID, bool],
        sizes: dict[str, tuple[int, int] | None],
    ) -> None:
        missing = [sid for sid in scene_ids if sid not in cache]
        if not missing:
            return
        size_of = keyframe_size_lookup(self.settings, sizes)
        with self.factory() as session:
            rows = session.execute(
                select(Scene.id, Scene.ocr, SourceVideo.origin)
                .join(SourceVideo, Scene.source_video_id == SourceVideo.id)
                .where(Scene.id.in_(missing))
            ).all()
        for scene_id, ocr, origin in rows:
            cache[scene_id] = scene_has_heavy_text(ocr, size_of, origin=origin)
        for scene_id in missing:
            cache.setdefault(scene_id, False)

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
        """One picture per top scene (Spec §7.3), at most `claude_max_images`, taken
        round-robin over the source clips so Claude sees several clips. The picture is the
        scene's 4-frame strip (`scene_strip`: its pace, not one moment); a scene whose strip
        cannot be made keeps its middle keyframe. The scenes and their number do not change."""
        picked = [s for s in shortlist if s.keyframe is not None]
        spread = spread_by_source(picked, lambda s: s.source_video_id)[
            : self.settings.claude_max_images
        ]
        strips = self._scene_strips(spread) if self._strips_fit(len(spread)) else {}
        return tuple(
            (s.scene_id, strips.get(s.scene_id) or s.keyframe) for s in spread if s.keyframe
        )

    def _strips_fit(self, count: int) -> bool:
        """A 2x2 strip is read only when each picture reaches the AI on its own and big enough:
        agy joins several pictures into grid sheets (`agy_contact_sheet`, more than one image),
        where a cell would shrink the frames to ~100 px, so there the middle keyframe stays; and
        a resize limit under `MIN_STRIP_LONG_SIDE` would do the same."""
        sheets = self._provider_in_use() == "agy" and self.settings.agy_contact_sheet and count > 1
        return not sheets and self.settings.claude_image_max_px >= MIN_STRIP_LONG_SIDE

    def _provider_in_use(self) -> str:
        return self.planner._provider

    def _scene_strips(self, scenes: Sequence[ShortlistScene]) -> dict[str, Path]:
        """The strip of each scene that can have one (cut once, then read from its file)."""
        if not scenes or not self.settings.planning_scene_strip:
            return {}
        try:
            tools = resolve_tools(self.settings)
        except VianError as exc:
            logger.warning("no scene strips: %s", exc)
            return {}

        def one(scene: ShortlistScene) -> tuple[str, Path | None]:
            try:
                proxy = resolve_under_data_root(
                    f"proxies/{scene.source_video_id}/analysis.mp4", settings=self.settings
                )
                folder = resolve_under_data_root(f"scenes/{scene.scene_id}", settings=self.settings)
            except UnsafePathError:
                return scene.scene_id, None
            strip = ensure_strip(
                tools,
                proxy,
                folder,
                scene.start_ms,
                scene.end_ms,
                long_side=self.settings.claude_image_max_px,
            )
            return scene.scene_id, strip

        with ThreadPoolExecutor(max_workers=STRIP_WORKERS) as pool:
            found = dict(pool.map(one, scenes))
        return {scene_id: path for scene_id, path in found.items() if path is not None}

    # ------------------------------------------------------------------ persistence

    def _persist_runs(self) -> list[AiRunRecord]:
        records = self.planner.take_runs()
        persist_ai_runs(self.factory, records)
        return records

    @staticmethod
    def _remembered_scope(scope: DraftScope | None) -> dict[str, Any]:
        """An idea planned inside a batch remembers it, so scripting it later (the "Lập kịch bản"
        button) stays inside the same clips with the same campaign note."""
        if scope is None or not (scope.source_ids is not None or scope.note or scope.mode != "all"):
            return {}
        return {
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

    def _persist_idea(self, idea: IdeaDraft, text: str, scope: DraftScope | None) -> uuid.UUID:
        """Save the owner's idea as a normal idea plus what it adds (`origin`, `idea`)."""
        draft = idea.concept
        with self.factory() as session:
            row = Concept(
                pillar=ContentPillar(draft.pillar),
                prompt_version=IDEA_COMPLETE_PROMPT_VERSION,
                summary=f"{draft.title}\nHook: {draft.hook}\n{draft.summary}",
                data={
                    **draft.model_dump(mode="json"),
                    "origin": "user_idea",
                    "idea": idea.to_data(text),
                    **self._remembered_scope(scope),
                },
                status=ConceptStatus.PROPOSED,
            )
            session.add(row)
            session.commit()
            return row.id

    def _persist_concepts(
        self, batch: ConceptBatch, scope: DraftScope | None = None
    ) -> list[uuid.UUID]:
        remembered = self._remembered_scope(scope)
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

    def _begin_scripting(self, concept_id: uuid.UUID, restore: ConceptStatus) -> None:
        """Mark the idea SCRIPTING, remembering the status to put back if its script job stops
        (planning/scripting.py)."""
        with self.factory() as session:
            concept = session.get(Concept, concept_id)
            if concept is not None:
                begin_scripting(concept, restore)
                session.commit()

    def _leave_scripting(self, concept_id: uuid.UUID, status: ConceptStatus) -> None:
        with self.factory() as session:
            concept = session.get(Concept, concept_id)
            if concept is not None:
                leave_scripting(concept, status)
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
            + list(report.get("scope_warnings") or [])
            + list(report.get("plan_warnings") or [])
            + list(report.get("heavy_text_warnings") or [])
            + [
                str(w["message"])
                for w in report.get("revision_warnings") or []
                if isinstance(w, Mapping) and w.get("message")
            ],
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
                leave_scripting(concept, ConceptStatus.VALIDATED)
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
    """Default wiring: the configured AI provider, scene search over the configured embedder."""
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
        ClaudePlanner(
            build_provider(settings_with_ai_provider(settings, factory), role="planner"), settings
        ),
        SceneSearchService(settings, factory, adapters.embedder),
        EvidenceResolver(settings, factory),
    )


def _auto_approve_problem(concept: Concept) -> str | None:
    """Why the storyboard of `concept` may not be approved by code (what staff read), or None."""
    _, extras = split_concept_data(concept.data)
    board = _approved_board(extras)
    if concept.status is not ConceptStatus.SHORTLISTED or board is None:
        return "Ý tưởng chưa có bảng phân cảnh chờ duyệt."
    coverage = extras.get("coverage")
    coverage = coverage if isinstance(coverage, Mapping) else {}
    gaps = any(shot.scene_id is None for shot in board.shots) or coverage.get("ok") is False
    if gaps:
        return (
            "Kho clip còn thiếu cảnh của bảng này: cần quay hoặc nhập thêm clip rồi mới duyệt được."
        )
    idea = extras.get("idea")
    idea = idea if isinstance(idea, Mapping) else {}
    dishes = [
        str(name) for source in (coverage, idea) for name in source.get("unverified_dishes") or []
    ]
    if dishes:
        return (
            f"Món {', '.join(dict.fromkeys(dishes))} chưa được xác nhận trong thực đơn: xem bảng "
            "phân cảnh rồi bấm OK, chuyển sang biên tập."
        )
    if any(note.startswith(_DISH_FLAG) for note in board.trimmed):
        return (
            "Bảng phân cảnh có tên món chưa xác minh cho cảnh: xem lại bảng rồi bấm OK, chuyển "
            "sang biên tập."
        )
    return None


def _approved_board(extras: Mapping[str, Any]) -> StoryboardDraft | None:
    """The stored storyboard of an idea whose board staff approved; None when it cannot be read
    (the script is then planned without it, as before phase B)."""
    raw = extras.get("storyboard")
    if not isinstance(raw, Mapping):
        return None
    try:
        return StoryboardDraft.model_validate(raw)
    except ValidationError:
        logger.warning("the approved storyboard cannot be read; the script is planned without it")
        return None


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


def _create_storyboard(
    service: Any, pillar: ContentPillar | None, scope: DraftScope | None, video_format: str | None
) -> Any:
    """`create_storyboard` with only the options that are set (like `_create_draft`)."""
    options: dict[str, Any] = {}
    if scope is not None:
        options["scope"] = scope
    if video_format is not None:
        options["video_format"] = video_format
    return service.create_storyboard(pillar, **options)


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
    batch = batch_of_payload(payload)
    try:
        timeline_id = uuid.UUID(str(raw))
    except ValueError:
        return None
    notes = ""
    with ctx.session_factory() as session:
        timeline = session.get(Timeline, timeline_id)
        if timeline is None or timeline.script is None or timeline.script.concept is None:
            if batch is not None:  # never a new idea in place of the one the marks were made on
                raise JobError(REDO_GONE_MESSAGE)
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
        if batch is not None:
            return service.revise_script(
                timeline_id, notes=notes, qc_issues=issues, review_batch=batch
            )
        return service.revise_script(timeline_id, notes=notes, qc_issues=issues)
    except NotEnoughScenesError as exc:
        if batch is not None:  # the marks are about THIS idea: say what is missing, plan nothing
            raise JobError(str(exc), notice=str(exc)) from exc
        logger.warning("revision of %s no longer fits its idea; planning afresh", timeline_id)
        return None
    except (OSError, TimeoutError) as exc:
        raise RetryableJobError(sanitize_error(f"{type(exc).__name__}: {exc}")) from exc


def _revise_batch_draft(ctx: JobContext, build: ServiceBuilder, payload: Mapping[str, Any]) -> Any:
    """`_revise_draft`, and for a job that carries the editor's batch also the end of its
    feedback events: `sent` -> `resolved` with the new script, or `failed` when the job
    cannot run again (a retry or a wait keeps them `sent`)."""
    batch = batch_of_payload(payload)
    if batch is None:
        return _revise_draft(ctx, build, payload)
    try:
        revised = _revise_draft(ctx, build, payload)
    except BaseException as exc:
        if _is_final_failure(ctx, exc):
            settle_batch(ctx.session_factory, batch.get("batch_id"), "failed")
        raise
    if revised is not None:
        settle_batch(
            ctx.session_factory,
            batch.get("batch_id"),
            "resolved",
            revised.id,
            not_applied=_not_applied(revised),
        )
    return revised


def _not_applied(revised: Any) -> list[RevisionWarning]:
    """The notes of a batch the house rules undid in the new script (its report keeps them)."""
    report = getattr(revised, "validation_report", None)
    items = report.get("revision_warnings") if isinstance(report, dict) else None
    return [
        RevisionWarning(
            WARN_FEEDBACK_OVERRIDDEN,
            str(item.get("message", "")),
            at_ms=item.get("at_ms"),
            event_kind=item.get("event_kind"),
            target_ref=item.get("target_ref"),
        )
        for item in items or []
        if isinstance(item, dict) and item.get("code") == WARN_FEEDBACK_OVERRIDDEN
    ]


def _is_final_failure(ctx: JobContext, exc: BaseException) -> bool:
    """True when the job will not run again after `exc`: a terminal error, or a retryable one on
    the last attempt. A wait does not use an attempt, and an interrupt releases the job."""
    if isinstance(exc, WaitingJobError) or not isinstance(exc, Exception):
        return False
    if not isinstance(exc, RetryableJobError):
        return True
    with ctx.session_factory() as session:
        job = session.get(Job, ctx.job_id)
        return job is not None and ctx.attempt >= job.max_attempts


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
        if concept is None or effective_status(session, concept) is not ConceptStatus.PROPOSED:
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


def _resume_storyboard(
    ctx: JobContext,
    service: Any,
    concept_id: uuid.UUID,
    pillar: ContentPillar | None,
    scope: DraftScope | None,
    video_format: str | None,
) -> Any:
    """`_resume_draft` for a storyboard run: ask for the storyboard of the remembered idea; plan
    afresh when it no longer fits or staff changed it meanwhile."""
    try:
        if scope is not None:
            return service.storyboard_concept(concept_id, scope=scope)
        return service.storyboard_concept(concept_id)
    except NotEnoughScenesError:
        logger.warning("remembered idea %s no longer fits; planning afresh", concept_id)
    except (MenuNotApprovedError, CoverageMissingError):
        raise
    except PlanningError:
        if _resumable_concept(ctx, {RESUME_CONCEPT_KEY: str(concept_id)}) is not None:
            raise  # still an open idea: the refusal is about something else
        logger.warning("remembered idea %s changed meanwhile; planning afresh", concept_id)
    return _create_storyboard(service, pillar, scope, video_format)


def make_concept_generate_handler(build: ServiceBuilder = build_planning_service) -> JobHandler:
    """`JobKind.CONCEPT_GENERATE` handler. Payload: `{"pillar"?, "format"?, "source_scope"?,
    "source_caption_prefix"?, "campaign_note"?, "drafts"?, "redo_of_timeline_id"?,
    "exclude_scene_ids"?, "auto_script"?, "user_idea"?, "revise_idea"?}`; `{}` = "Để AI chọn"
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

    def batch_options(
        ctx: JobContext, payload: dict[str, Any]
    ) -> tuple[DraftScope | None, str | None, ContentPillar | None]:
        """The clip source, video format and pillar a job asks for (and, for a revision, the ones
        its draft remembers)."""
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
            origin_scope, origin_format = _revision_origin(ctx, payload, with_scope=scope is None)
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
        return scope, video_format, pillar

    def storyboard_job(ctx: JobContext, payload: dict[str, Any]) -> dict[str, Any]:
        """`auto_script=false`: the ideas, their shortlists and the storyboard of the first idea
        that fits (or of the idea `concept_id` names); no timeline is written."""
        raw_concept = payload.get("concept_id")
        # `storyboard_only`: redo the storyboard of an idea that already has one (staff sent it
        # back with their review); no other keyword reaches a service that does not know it.
        revise: dict[str, Any] = {"revise": True} if payload.get("storyboard_only") else {}
        try:
            if raw_concept:
                concept_uuid = payload_uuid("concept_id", raw_concept)
                prefix = str(payload.get("source_caption_prefix") or "").strip()
                note = str(payload.get("campaign_note") or "").strip()
                service = build(ctx)
                if prefix:
                    try:
                        idea_scope = service.resolve_scope(prefix, note)
                    except PlanningError as exc:
                        raise JobError(str(exc)) from exc
                    outcome = service.storyboard_concept(concept_uuid, scope=idea_scope, **revise)
                else:
                    outcome = service.storyboard_concept(concept_uuid, **revise)
            else:
                scope, video_format, pillar = batch_options(ctx, payload)
                resume = _resumable_concept(ctx, payload)
                if resume is not None:
                    outcome = _resume_storyboard(
                        ctx, build(ctx), resume, pillar, scope, video_format
                    )
                else:
                    outcome = _create_storyboard(build(ctx), pillar, scope, video_format)
        except CoverageMissingError as stop:
            # Not a failure: the idea is kept with the shots the library lacks (stored in it).
            return {
                "concept_ids": [str(stop.concept_id)],
                "storyboard_concept_id": str(stop.concept_id),
                "pillar": stop.pillar.value,
                "coverage_ok": False,
                "missing_shots": len(stop.result.missing),
            }
        except (OSError, TimeoutError) as exc:
            _remember_resume(ctx, exc)
            raise RetryableJobError(sanitize_error(f"{type(exc).__name__}: {exc}")) from exc
        except RetryableJobError as exc:
            _remember_resume(ctx, exc)
            raise
        return {
            "concept_ids": [str(item) for item in outcome.concept_ids],
            "storyboard_concept_id": str(outcome.storyboard_concept_id),
            "pillar": outcome.pillar.value,
        }

    def auto_script_fields(service: PlanningService, concept_id: uuid.UUID) -> dict[str, Any]:
        """The job-result keys of the script that follows an owner's idea. The idea and its
        storyboard are saved, so a script that cannot be made is told, never a failed job (a
        retry would ask the AI for the idea again)."""
        try:
            timeline = service.auto_script_idea(concept_id)
        except AutoScriptStop as stop:
            return {"script_stopped": str(stop)}
        except Exception as exc:
            logger.warning("the script of idea %s was not made: %s", concept_id, exc)
            return {
                "script_error": str(exc) if isinstance(exc, PlanningError) else SCRIPT_LATER_NOTICE
            }
        return {
            "timeline_id": str(timeline.id),
            "timeline_ids": [str(timeline.id)],
            "script_created": True,
        }

    def idea_result(outcome: IdeaOutcome) -> dict[str, Any]:
        """The job-result keys of an idea that was completed (or rewritten)."""
        return {
            "concept_ids": [str(outcome.concept_id)],
            "idea_concept_id": str(outcome.concept_id),
            "pillar": outcome.pillar.value,
            "unverified_dishes": list(outcome.idea.unverified_dishes),
            "warnings": list(outcome.idea.warnings),
            "coverage_ok": outcome.coverage_ok,
            "missing_shots": outcome.missing_shots,
            "storyboard_created": outcome.storyboard_created,
            **({"storyboard_error": outcome.storyboard_error} if outcome.storyboard_error else {}),
        }

    def revise_idea_job(ctx: JobContext, payload: dict[str, Any]) -> dict[str, Any]:
        """`revise_idea`: staff's note rewrites the idea `concept_id` (it has no storyboard yet;
        see `PlanningService.revise_idea`). The note's feedback event is `sent` until the job ends:
        `resolved` with the rewritten idea, `failed` when the job cannot run again."""
        raw = payload.get("revise_idea")
        spec = raw if isinstance(raw, dict) else {}
        batch_id = spec.get("batch_id")
        note = spec.get("note")
        text = note.strip() if isinstance(note, str) else ""
        try:
            if not text:
                raise JobError("Góp ý sửa ý tưởng đang trống. Viết lại góp ý.")
            concept_uuid = payload_uuid("concept_id", payload.get("concept_id"))
            try:
                outcome = build(ctx).revise_idea(concept_uuid, text)
            except (OSError, TimeoutError) as exc:
                raise RetryableJobError(sanitize_error(f"{type(exc).__name__}: {exc}")) from exc
        except BaseException as exc:
            if _is_final_failure(ctx, exc):
                settle_batch(ctx.session_factory, batch_id, "failed")
            raise
        settle_batch(ctx.session_factory, batch_id, "resolved")
        return {**idea_result(outcome), "idea_revised": True}

    def idea_job(ctx: JobContext, payload: dict[str, Any]) -> dict[str, Any]:
        """`user_idea`: the owner's typed idea completed into one stored idea and its shots (one
        Claude call); no library check, storyboard or timeline is made here."""
        raw = payload.get("user_idea")
        text = raw.strip() if isinstance(raw, str) else ""
        if not text:
            raise JobError("Ý tưởng gửi lên đang trống. Gõ lại ý tưởng.")
        if len(text) > USER_IDEA_MAX_CHARS:
            raise JobError(f"Ý tưởng dài quá {USER_IDEA_MAX_CHARS} ký tự. Gõ ngắn lại.")
        scope, video_format, pillar = batch_options(ctx, payload)
        service = build(ctx)
        try:
            outcome = service.create_idea(text, pillar, scope=scope, video_format=video_format)
        except (OSError, TimeoutError) as exc:
            raise RetryableJobError(sanitize_error(f"{type(exc).__name__}: {exc}")) from exc
        # "Viết luôn" (auto_script absent or true): a storyboard the library fully covers is
        # approved by code and scripted at once. Only a literal false stops at the review.
        script: dict[str, Any] = {}
        if outcome.storyboard_created and payload.get("auto_script") is not False:
            script = auto_script_fields(service, outcome.concept_id)
        return {**idea_result(outcome), **script}

    def _run_concept_generate(ctx: JobContext) -> dict[str, Any]:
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
            return single_result(redone, str(redone.data.get("concept_id")), redo_of=str(redo_of))
        if payload.get("revise_idea") is not None:
            # Staff's note on an idea with no storyboard: the same idea is rewritten (S4b).
            return revise_idea_job(ctx, payload)
        revised = _revise_batch_draft(ctx, build, payload)
        if revised is not None:
            return single_result(
                revised,
                str(revised.data.get("concept_id")),
                **_stamp_revision(ctx, revised.id, payload),
            )
        if payload.get("user_idea") is not None:
            # The owner typed the idea: it is completed (and kept) whatever `auto_script` says.
            return idea_job(ctx, payload)
        if payload.get("auto_script") is False:
            # Only a literal false: an absent or true key is today's flow, byte for byte.
            return storyboard_job(ctx, payload)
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
                        idea_scope = service.resolve_scope(prefix, note)
                    except PlanningError as exc:
                        raise JobError(str(exc)) from exc
                    scripted = service.script_existing_concept(concept_uuid, scope=idea_scope)
                else:
                    scripted = build(ctx).script_existing_concept(concept_uuid)
            except (OSError, TimeoutError) as exc:
                raise RetryableJobError(sanitize_error(f"{type(exc).__name__}: {exc}")) from exc
            return single_result(
                scripted, str(concept_uuid), **_stamp_revision(ctx, scripted.id, payload)
            )
        scope, video_format, pillar = batch_options(ctx, payload)
        # One run plans ONE script (the first idea with enough eligible scenes); the other ideas of
        # its batch stay unscripted. `drafts` asks for several runs in a row (each is a Claude
        # call).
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
                    logger.warning(
                        "draft %d of %d failed; keeping the earlier ones", attempt + 1, wanted
                    )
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

    def handle_concept_generate(ctx: JobContext) -> dict[str, Any]:
        # The ideas this job starts SCRIPTING name it as their holder (planning/scripting.py).
        with running_job(ctx.job_id):
            return _run_concept_generate(ctx)

    return handle_concept_generate
