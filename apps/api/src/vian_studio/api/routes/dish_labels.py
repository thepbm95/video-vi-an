"""Xác nhận món: the owner looks at the pictures of a clip (or of one scene) and confirms which menu
dish they show. A confirmed label counts as evidence for NAMING that dish
(`intelligence.dish_labels`, `planning.claims`); this module only stores, lists and audits it.

- the clip's label is the default for its scenes, a scene's own label overrides it ("không phải
  món ăn" is a label too: an empty dish list); a clip label names ONE dish, a scene up to four;
- stored names are canonical names of the approved menu; the state of a label is `fresh`,
  `suspended` (staff reported the dish wrong AFTER the owner confirmed it) or `orphaned` (a stored
  name left the menu): both need a new confirmation (status `reconfirm`);
- the owner's second look: when the text of a covered scene verifies another dish than the one
  chosen, the request is refused (409) until it is sent again with `override_text`;
- every mutation is audited in its own transaction; a batch is all or nothing;
- every decision is also a feedback event (kind `dish_label`) in the same transaction, for the
  lessons of phase C: one per clip or scene set or cleared, a batch one per scene under one
  batch id.

The list costs a constant number of queries per page: labels, corrections and eligible scenes are
read for the whole library (at most a few thousand small rows), frames and suggestions only for
the clips of the requested page.
"""

import uuid
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from vian_studio.api.audit import Actor, AuditService
from vian_studio.api.dependencies import AuditDep, FactoryDep, PrincipalDep, SettingsDep
from vian_studio.api.errors import ApiError, not_found
from vian_studio.api.media import media_url
from vian_studio.brand.evidence import EvidenceResolver
from vian_studio.config import Settings
from vian_studio.db import search_fold
from vian_studio.domain.enums import EvidenceStatus, RenderStatus
from vian_studio.domain.menu_messages import MENU_MISSING_MESSAGE
from vian_studio.feedback_events.schemas import FeedbackEventIn
from vian_studio.feedback_events.service import record_feedback_event
from vian_studio.intelligence.corrections import load_corrections
from vian_studio.intelligence.dish_labels import (
    LabelRow,
    MenuIndex,
    OwnerLabels,
    SceneLabel,
    SourceNotRealError,
    load_owner_labels,
    require_real_footage,
    resolve_label,
)
from vian_studio.intelligence.dish_suggestions import (
    Suggestion,
    load_dish_suggestions,
    load_scene_suggestions,
)
from vian_studio.intelligence.eligibility import eligible_scene_clause
from vian_studio.models import DishLabel, RenderJob, Scene, SourceVideo, Timeline
from vian_studio.models.base import utcnow
from vian_studio.planning.claims import MenuNames, scene_clip_text, verified_dishes
from vian_studio.repositories import BrandSnapshotRepository
from vian_studio.sources.origin import origin_label

router = APIRouter(tags=["dish-labels"])

MAX_SCENE_DISHES = 4
MAX_BATCH_ITEMS = 200
MAX_FRAMES = 6
TEXT_CHARS = 120

Status = Literal["todo", "partial", "reconfirm", "done"]
ListStatus = Literal["all", "todo", "partial", "reconfirm", "done"]
State = Literal["fresh", "suspended", "orphaned"]

# ---------------------------------------------------------------------- request bodies


class DishLabelIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # Names of the approved menu (any case, with or without marks, an alias is fine).
    dishes: list[str] = Field(default_factory=list, max_length=MAX_SCENE_DISHES)
    # "Không phải món ăn" (a dining room, a person): an empty dish list on purpose.
    no_dish: bool = False
    # The owner saw the "text names another dish" warning and confirms anyway.
    override_text: bool = False


class DishSceneLabelIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    scene_id: uuid.UUID
    dishes: list[str] = Field(default_factory=list, max_length=MAX_SCENE_DISHES)
    no_dish: bool = False


class DishLabelBatchIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: list[DishSceneLabelIn] = Field(min_length=1, max_length=MAX_BATCH_ITEMS)
    override_text: bool = False


# ---------------------------------------------------------------------- responses


class DishSuggestionOut(BaseModel):
    dish: str
    # "text", "staff", "catalog_strong", "text_loose", "catalog", "filename", strongest first
    sources: list[str]
    scenes: int  # scenes of the clip supporting it
    of: int  # scenes of the clip considered
    snippet: str | None = None
    confidence: float


class DishLabelOut(BaseModel):
    level: Literal["clip", "scene"]
    dishes: list[str]  # the menu's current names; empty = "không phải món ăn"
    no_dish: bool
    confirmed_by: str
    confirmed_at: datetime
    overrode_text: bool
    state: State
    suspended_dishes: list[str] = Field(default_factory=list)
    orphaned_dishes: list[str] = Field(default_factory=list)


class DishFrameOut(BaseModel):
    scene_id: uuid.UUID
    url: str


class DishClipOut(BaseModel):
    source_id: uuid.UUID
    caption: str | None = None
    # Not real footage: an AI or animation made it, so no dish can be confirmed for it (422).
    origin: str | None = None
    origin_label: str | None = None
    scene_count: int  # eligible scenes
    scenes_labeled: int  # eligible scenes under a decision in force (their own or the clip's)
    scene_overrides: int  # eligible scenes with a label of their own
    status: Status
    sample_frames: list[DishFrameOut]
    # The clip-level label; None when only scenes (or nothing) are labelled.
    label: DishLabelOut | None = None
    suggestions: list[DishSuggestionOut]
    text_dishes: list[str]  # dishes the clip's own text verifies (for the conflict hint)


class DishClipPage(BaseModel):
    items: list[DishClipOut]
    total: int
    limit: int
    offset: int


class DishLabelSummary(BaseModel):
    clips_total: int  # real footage only; clips an AI or an animation made are counted apart
    clips_done: int
    clips_partial: int
    clips_todo: int
    clips_reconfirm: int
    scenes_covered: int
    scenes_total: int
    orphaned_labels: int
    ai_clips: int  # clips an AI or an animation made: hidden from this tab, no dish to confirm


class DishSceneOut(BaseModel):
    scene_id: uuid.UUID
    start_ms: int
    end_ms: int
    keyframe_urls: list[str]
    text: str  # up to 120 characters of what the scene says or shows
    origin: Literal["scene", "clip", "none"]
    label: DishLabelOut | None = None  # the label in effect for the scene
    suggestions: list[DishSuggestionOut]
    text_dishes: list[str]


class DishClipDetail(BaseModel):
    clip: DishClipOut
    scenes: list[DishSceneOut]


class DishLabelResult(BaseModel):
    clip: DishClipOut
    # The scenes the request touched, as in the detail view (empty for a clip-level change).
    scenes: list[DishSceneOut]
    # Unexported drafts with a dish claim citing a scene whose owner-confirmed dishes changed.
    affected_drafts: int


# ---------------------------------------------------------------------- the menu


@dataclass(frozen=True)
class _Menu:
    items: list[tuple[str, list[str]]]
    index: MenuIndex
    snapshot_id: uuid.UUID


def _menu(session: Session) -> _Menu:
    """Today's verified menu; refuses (409, in plain words) when there is none."""
    items = [
        item
        for item in BrandSnapshotRepository(session).approved_menu_items()
        if item.status is EvidenceStatus.VERIFIED
    ]
    if not items:
        raise ApiError(409, "brand_menu_missing", MENU_MISSING_MESSAGE)
    pairs = [
        (item.canonical_name, [a for a in item.aliases if isinstance(a, str)]) for item in items
    ]
    return _Menu(pairs, MenuIndex(pairs), items[0].snapshot_id)


class _PinnedResolver(EvidenceResolver):
    """The evidence resolver with the menu read once for the whole request: it re-reads the menu
    for every name it checks, which would make a page cost one query per scene and dish."""

    def __init__(self, settings: Settings, factory: sessionmaker[Session]) -> None:
        super().__init__(settings, factory)
        self._pinned: Any = None

    def _load_menu(self) -> Any:
        if self._pinned is None:
            self._pinned = super()._load_menu()
        return self._pinned


# ---------------------------------------------------------------------- reading


def _suggestion_out(found: Suggestion) -> DishSuggestionOut:
    return DishSuggestionOut(
        dish=found.dish,
        sources=list(found.sources),
        scenes=found.scenes,
        of=found.of,
        snippet=found.snippet,
        confidence=found.confidence,
    )


def _text_dishes(found: Iterable[Suggestion]) -> list[str]:
    return sorted(s.dish for s in found if "text" in s.sources)


def _label_out(
    row: LabelRow,
    menu: MenuIndex,
    *,
    orphaned: Sequence[str] = (),
    suspended: Iterable[str] = (),
) -> DishLabelOut:
    gone = sorted(set(suspended))
    return DishLabelOut(
        level="scene" if row.level == "scene" else "clip",
        dishes=[menu.canonical(name) or name for name in row.dishes],
        no_dish=not row.dishes,
        confirmed_by=row.confirmed_by,
        confirmed_at=row.confirmed_at,
        overrode_text=row.overrode_text,
        state="orphaned" if orphaned else "suspended" if gone else "fresh",
        suspended_dishes=gone,
        orphaned_dishes=list(orphaned),
    )


def _scene_label_out(label: SceneLabel, menu: MenuIndex) -> DishLabelOut:
    return _label_out(label.row, menu, orphaned=label.orphaned, suspended=label.suspended)


@dataclass
class _Facts:
    """One clip's standing, from the labels alone (no per-page data)."""

    source_id: uuid.UUID
    caption: str | None
    scenes: list[uuid.UUID]  # eligible, in clip order
    label: DishLabelOut | None = None
    covered: int = 0
    overrides: int = 0
    orphaned: int = 0
    reconfirm: bool = False
    status: Status = "todo"
    suspended_by_clip: set[str] = field(default_factory=set)
    origin: str | None = None  # NULL = real footage; else an AI or animated clip (never named)


def _overview(
    session: Session, labels: OwnerLabels, menu: MenuIndex, only: uuid.UUID | None = None
) -> list[_Facts]:
    """Every clip that has scenes (or just `only`), oldest first, with its label standing."""
    clips = select(SourceVideo.id, SourceVideo.caption, SourceVideo.origin).order_by(
        SourceVideo.created_at, SourceVideo.id
    )
    scenes = (
        select(Scene.id, Scene.source_video_id)
        .join(SourceVideo, SourceVideo.id == Scene.source_video_id)
        .where(eligible_scene_clause())
        .order_by(Scene.source_video_id, Scene.start_ms, Scene.id)
    )
    if only is not None:
        clips = clips.where(SourceVideo.id == only)
        scenes = scenes.where(Scene.source_video_id == only)
    else:
        clips = clips.where(
            select(Scene.id).where(Scene.source_video_id == SourceVideo.id).exists()
        )
    by_clip: dict[uuid.UUID, list[uuid.UUID]] = {}
    for scene_id, source_id in session.execute(scenes):
        by_clip.setdefault(source_id, []).append(scene_id)
    out: list[_Facts] = []
    for source_id, caption, origin in session.execute(clips):
        facts = _Facts(source_id, caption, by_clip.get(source_id, []), origin=origin)
        for scene_id in facts.scenes:
            label = labels.for_scene(scene_id, source_id)
            if label is None:
                continue
            own = label.origin == "scene"
            facts.covered += 1 if label.decision else 0
            facts.overrides += 1 if own else 0
            if label.needs_reconfirm:
                facts.reconfirm = True
            if own:
                facts.orphaned += 1 if label.orphaned else 0
            else:
                facts.suspended_by_clip.update(label.suspended)
        row = labels.clip_row(source_id)
        if row is not None:
            resolved = resolve_label(row, menu)
            facts.label = _label_out(
                row, menu, orphaned=resolved.orphaned, suspended=facts.suspended_by_clip
            )
            if resolved.orphaned:
                facts.orphaned += 1
                facts.reconfirm = True
        facts.status = _status(facts, row)
        out.append(facts)
    return out


def _status(facts: _Facts, clip_row: LabelRow | None) -> Status:
    if facts.reconfirm:
        return "reconfirm"
    if facts.scenes:
        if facts.covered == len(facts.scenes):
            return "done"
        return "partial" if facts.covered else "todo"
    return "done" if clip_row is not None and len(clip_row.dishes) <= 1 else "todo"


def _sample_frames(
    session: Session, source_ids: Sequence[uuid.UUID]
) -> dict[uuid.UUID, list[DishFrameOut]]:
    """Up to six evenly spaced eligible scenes of each clip, the middle keyframe of each."""
    if not source_ids:
        return {}
    rows = session.execute(
        select(Scene.source_video_id, Scene.id, Scene.keyframes)
        .join(SourceVideo, SourceVideo.id == Scene.source_video_id)
        .where(Scene.source_video_id.in_(source_ids), eligible_scene_clause())
        .order_by(Scene.source_video_id, Scene.start_ms, Scene.id)
    )
    framed: dict[uuid.UUID, list[tuple[uuid.UUID, int]]] = {}
    for source_id, scene_id, keyframes in rows:
        if keyframes:
            framed.setdefault(source_id, []).append((scene_id, len(keyframes)))
    out: dict[uuid.UUID, list[DishFrameOut]] = {}
    for source_id, scenes in framed.items():
        count = min(MAX_FRAMES, len(scenes))
        # the centre of each of `count` equal parts of the clip
        picks = [scenes[(2 * i + 1) * len(scenes) // (2 * count)] for i in range(count)]
        out[source_id] = [
            DishFrameOut(
                scene_id=scene_id, url=media_url("keyframe", scene_id, (frames - 1) // 2 + 1)
            )
            for scene_id, frames in picks
        ]
    return out


def _clip_outs(
    session: Session, resolver: EvidenceResolver, menu: _Menu, facts: Sequence[_Facts]
) -> list[DishClipOut]:
    ids = [f.source_id for f in facts]
    frames = _sample_frames(session, ids)
    suggestions = load_dish_suggestions(session, resolver, ids)
    return [
        DishClipOut(
            source_id=f.source_id,
            caption=f.caption,
            scene_count=len(f.scenes),
            scenes_labeled=f.covered,
            scene_overrides=f.overrides,
            status=f.status,
            sample_frames=frames.get(f.source_id, []),
            label=f.label,
            origin=f.origin,
            origin_label=origin_label(f.origin),
            suggestions=[_suggestion_out(s) for s in suggestions.get(f.source_id, [])],
            text_dishes=_text_dishes(suggestions.get(f.source_id, [])),
        )
        for f in facts
    ]


def _snippet(text: str) -> str:
    flat = " ".join(text.split())
    return flat if len(flat) <= TEXT_CHARS else flat[:TEXT_CHARS].rstrip() + "…"


def _scene_outs(
    session: Session,
    resolver: EvidenceResolver,
    menu: _Menu,
    labels: OwnerLabels,
    source_id: uuid.UUID,
    only: Collection[uuid.UUID] | None = None,
) -> list[DishSceneOut]:
    """The scenes of a clip as the detail view shows them: every eligible one, or just `only`
    (whatever their eligibility)."""
    stmt = (
        select(
            Scene.id,
            Scene.start_ms,
            Scene.end_ms,
            Scene.keyframes,
            Scene.transcript,
            Scene.ocr,
        )
        .join(SourceVideo, SourceVideo.id == Scene.source_video_id)
        .where(Scene.source_video_id == source_id)
        .order_by(Scene.start_ms, Scene.id)
    )
    stmt = stmt.where(eligible_scene_clause()) if only is None else stmt.where(Scene.id.in_(only))
    suggestions = load_scene_suggestions(session, resolver, source_id)
    outs: list[DishSceneOut] = []
    for scene_id, start_ms, end_ms, keyframes, transcript, ocr in session.execute(stmt):
        label = labels.for_scene(scene_id, source_id)
        found = suggestions.get(scene_id, [])
        outs.append(
            DishSceneOut(
                scene_id=scene_id,
                start_ms=start_ms,
                end_ms=end_ms,
                keyframe_urls=[
                    media_url("keyframe", scene_id, n + 1) for n in range(len(keyframes or []))
                ],
                text=_snippet(scene_clip_text(transcript, ocr)),
                origin=label.origin if label is not None else "none",
                label=_scene_label_out(label, menu.index) if label is not None else None,
                suggestions=[_suggestion_out(s) for s in found],
                text_dishes=_text_dishes(found),
            )
        )
    return outs


def _clip_exists(session: Session, source_id: uuid.UUID) -> None:
    if session.get(SourceVideo, source_id) is None:
        raise not_found("clip")


# ---------------------------------------------------------------------- reads (routes)


@router.get("/dish-labels/summary", response_model=DishLabelSummary)
def summary(factory: FactoryDep) -> DishLabelSummary:
    """Progress of the confirmation: clips by status, scenes covered, labels to redo."""
    with factory() as session:
        menu = _menu(session)
        # A clip an AI or an animation made is not part of the work to confirm: not counted.
        facts = [
            f
            for f in _overview(session, load_owner_labels(session), menu.index)
            if f.origin is None
        ]
        count = [f.status for f in facts]
        ai_clips = session.scalar(
            select(func.count()).select_from(SourceVideo).where(SourceVideo.origin.is_not(None))
        )
        return DishLabelSummary(
            clips_total=len(facts),
            clips_done=count.count("done"),
            clips_partial=count.count("partial"),
            clips_todo=count.count("todo"),
            clips_reconfirm=count.count("reconfirm"),
            scenes_covered=sum(f.covered for f in facts),
            scenes_total=sum(len(f.scenes) for f in facts),
            orphaned_labels=sum(f.orphaned for f in facts),
            ai_clips=int(ai_clips or 0),
        )


@router.get("/dish-labels/clips", response_model=DishClipPage)
def list_clips(
    factory: FactoryDep,
    settings: SettingsDep,
    status: ListStatus = "all",
    q: Annotated[str | None, Query(max_length=120)] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 25,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> DishClipPage:
    """One page of clips, oldest first (a stable order while the owner works down the list).
    `status`: todo = nothing labelled, partial = some scenes labelled, done = every scene
    covered, reconfirm = a label to confirm again. `q` ignores case and Vietnamese marks."""
    with factory() as session:
        menu = _menu(session)
        # Clips an AI or an animation made are never listed here (see the summary's ai_clips).
        facts = [
            f
            for f in _overview(session, load_owner_labels(session), menu.index)
            if f.origin is None
        ]
        if status != "all":
            facts = [f for f in facts if f.status == status]
        wanted = search_fold(q.strip()) if q and q.strip() else None
        if wanted:
            facts = [
                f
                for f in facts
                if f.caption
                and (
                    wanted in (search_fold(f.caption) or "")
                    or wanted in (search_fold(f.caption, spaced=True) or "")
                )
            ]
        page = facts[offset : offset + limit]
        resolver = _PinnedResolver(settings, factory)
        return DishClipPage(
            items=_clip_outs(session, resolver, menu, page),
            total=len(facts),
            limit=limit,
            offset=offset,
        )


@router.get("/dish-labels/clips/{source_id}", response_model=DishClipDetail)
def get_clip(source_id: uuid.UUID, factory: FactoryDep, settings: SettingsDep) -> DishClipDetail:
    """One clip with every eligible scene: frames, text, the label in effect and where it comes
    from (`origin`), and suggestions per scene."""
    with factory() as session:
        menu = _menu(session)
        _clip_exists(session, source_id)
        labels = load_owner_labels(session)
        resolver = _PinnedResolver(settings, factory)
        [facts] = _overview(session, labels, menu.index, source_id)
        [clip] = _clip_outs(session, resolver, menu, [facts])
        return DishClipDetail(
            clip=clip, scenes=_scene_outs(session, resolver, menu, labels, source_id)
        )


# ---------------------------------------------------------------------- writing


def _retrying[T](work: Callable[[], T]) -> T:
    """Run a whole request; if a concurrent request inserted the same label first (the unique
    constraint refuses ours) run it once more, now as an update."""
    try:
        return work()
    except IntegrityError:
        return work()


def _find_label(
    session: Session, *, source: uuid.UUID | None = None, scene: uuid.UUID | None = None
) -> DishLabel | None:
    stmt = select(DishLabel)
    stmt = (
        stmt.where(DishLabel.scene_id == scene)
        if scene is not None
        else stmt.where(DishLabel.source_video_id == source)
    )
    return session.scalars(stmt).first()


def _previous(row: DishLabel | None) -> dict[str, Any] | None:
    if row is None:
        return None
    return {"dishes": list(row.dishes), "no_dish": not row.dishes}


def _choose(menu: _Menu, dishes: Sequence[str], no_dish: bool, *, clip: bool) -> list[str]:
    """The canonical menu names for a request (validated in the order of the error table)."""
    if dishes and no_dish:
        raise ApiError(422, "dish_label_both", "Không chọn món và “Không phải món ăn” cùng lúc.")
    if not dishes and not no_dish:
        raise ApiError(422, "dish_label_choice_required", "Hãy chọn món hoặc “Không phải món ăn”.")
    chosen: list[str] = []
    for name in dishes:
        canonical = menu.index.canonical(name)
        if canonical is None:
            raise ApiError(422, "dish_label_not_on_menu", "Món phải là món trong menu đã duyệt.")
        if canonical not in chosen:
            chosen.append(canonical)
    if clip and len(chosen) > 1:
        raise ApiError(
            422,
            "dish_label_clip_single",
            "Clip có nhiều món thì hãy gắn món cho từng cảnh, đừng gắn cả clip.",
        )
    return chosen


def _conflicts(
    session: Session,
    resolver: EvidenceResolver,
    menu: _Menu,
    wanted: Mapping[uuid.UUID, Sequence[str]],
) -> dict[uuid.UUID, list[str]]:
    """Scene -> dishes its own text verifies (the text rule alone, no owner label; dishes staff
    removed do not count) that are not among the dishes chosen for it."""
    if not wanted:
        return {}
    names = MenuNames(menu.items)
    fixes = load_corrections(session, wanted)
    found: dict[uuid.UUID, list[str]] = {}
    rows = session.execute(
        select(Scene.id, Scene.transcript, Scene.ocr).where(Scene.id.in_(list(wanted)))
    )
    for scene_id, transcript, ocr in rows:
        fix = fixes.get(scene_id)
        verified = verified_dishes(
            resolver,
            scene_clip_text(transcript, ocr),
            names,
            fix.removed_terms if fix is not None else (),
            skip=list(wanted[scene_id]),
        )
        if verified:
            found[scene_id] = sorted(verified)
    return found


def _second_look(conflicts: Mapping[uuid.UUID, Sequence[str]], override_text: bool) -> None:
    if conflicts and not override_text:
        first = next(iter(conflicts.values()))[0]
        raise ApiError(
            409,
            "dish_label_text_conflict",
            f"Chữ trong clip ghi “{first}” nhưng bạn chọn món khác. "
            "Nếu chữ ghi sai, hãy bấm xác nhận thêm lần nữa.",
        )


def _owner_sets(
    session: Session, scene_ids: Sequence[uuid.UUID]
) -> dict[uuid.UUID, frozenset[str] | None]:
    """The dishes the owner's decisions let each scene be named after (None = no decision)."""
    if not scene_ids:
        return {}
    sources = {
        scene_id: source_id
        for scene_id, source_id in session.execute(
            select(Scene.id, Scene.source_video_id).where(Scene.id.in_(list(scene_ids)))
        )
    }
    labels = load_owner_labels(session)
    return {sid: labels.dishes_for(sid, sources.get(sid)) for sid in scene_ids}


def _affected_drafts(session: Session, changed: Collection[uuid.UUID]) -> int:
    """Timelines not yet approved that have a dish claim citing a scene in `changed`. A scene
    counts when its owner-confirmed dishes differ before and after the request; whether a given
    claim stops holding is not decided here (that is what the claim gate shows)."""
    if not changed:
        return 0
    wanted = {str(scene_id) for scene_id in changed}
    approved = select(RenderJob.timeline_id).where(RenderJob.status == RenderStatus.APPROVED)
    count = 0
    for (data,) in session.execute(select(Timeline.data).where(Timeline.id.not_in(approved))):
        claims = data.get("claims") if isinstance(data, dict) else None
        if any(
            isinstance(claim, dict)
            and claim.get("kind") == "dish_name"
            and any(
                isinstance(item, dict)
                and item.get("kind") == "scene_text"
                and item.get("ref") in wanted
                for item in claim.get("evidence") or []
            )
            for claim in claims or []
        ):
            count += 1
    return count


def _real_footage(
    session: Session, *, source: uuid.UUID | None = None, scene: uuid.UUID | None = None
) -> None:
    """The write refuses a clip an AI made (422 `source_not_real`), whatever the route."""
    try:
        require_real_footage(session, source_id=source, scene_id=scene)
    except SourceNotRealError as refused:
        raise ApiError(422, refused.code, refused.message) from refused


def _store(
    session: Session,
    who: Any,
    menu: _Menu,
    *,
    source: uuid.UUID | None = None,
    scene: uuid.UUID | None = None,
    dishes: Sequence[str],
    overrode_text: bool,
) -> dict[str, Any] | None:
    """Insert or replace the label of one target; returns the previous value for the audit."""
    _real_footage(session, source=source, scene=scene)
    row = _find_label(session, source=source, scene=scene)
    previous = _previous(row)
    if row is None:
        row = DishLabel(source_video_id=source, scene_id=scene, dishes=list(dishes))
        session.add(row)
    row.dishes = list(dishes)
    row.menu_snapshot_id = menu.snapshot_id
    row.confirmed_by = who.display_name
    row.confirmed_by_id = str(who.user_id)
    row.confirmed_at = utcnow()
    row.overrode_text = overrode_text
    session.flush()
    return previous


def _scene_source(session: Session, scene_id: uuid.UUID) -> uuid.UUID:
    source_id = session.scalar(select(Scene.source_video_id).where(Scene.id == scene_id))
    if source_id is None:
        raise not_found("cảnh")
    return source_id


def _result(
    session: Session,
    resolver: EvidenceResolver,
    menu: _Menu,
    source_id: uuid.UUID,
    scene_ids: Collection[uuid.UUID],
    affected: int,
) -> DishLabelResult:
    labels = load_owner_labels(session)
    [facts] = _overview(session, labels, menu.index, source_id)
    [clip] = _clip_outs(session, resolver, menu, [facts])
    scenes = _scene_outs(session, resolver, menu, labels, source_id, scene_ids) if scene_ids else []
    return DishLabelResult(clip=clip, scenes=scenes, affected_drafts=affected)


@router.put("/dish-labels/clips/{source_id}", response_model=DishLabelResult)
def confirm_clip(
    source_id: uuid.UUID,
    body: DishLabelIn,
    factory: FactoryDep,
    settings: SettingsDep,
    audit: AuditDep,
    who: PrincipalDep,
) -> DishLabelResult:
    """Set the clip's label: the default for every scene of the clip without a label of its own."""

    def work() -> DishLabelResult:
        with factory() as session:
            menu = _menu(session)
            _clip_exists(session, source_id)
            _real_footage(session, source=source_id)
            chosen = _choose(menu, body.dishes, body.no_dish, clip=True)
            resolver = _PinnedResolver(settings, factory)
            scenes = list(
                session.scalars(select(Scene.id).where(Scene.source_video_id == source_id))
            )
            own = set(
                session.scalars(select(DishLabel.scene_id).where(DishLabel.scene_id.in_(scenes)))
            )
            covered = {
                scene_id: chosen
                for scene_id in session.scalars(
                    select(Scene.id)
                    .join(SourceVideo, SourceVideo.id == Scene.source_video_id)
                    .where(Scene.source_video_id == source_id, eligible_scene_clause())
                )
                if scene_id not in own
            }
            conflicts = _conflicts(session, resolver, menu, covered)
            _second_look(conflicts, body.override_text)
            before = _owner_sets(session, scenes)
            previous = _store(
                session,
                who,
                menu,
                source=source_id,
                dishes=chosen,
                overrode_text=bool(conflicts),
            )
            changed = {s for s, was in _owner_sets(session, scenes).items() if was != before[s]}
            affected = _affected_drafts(session, changed)
            _label_event(
                session,
                who,
                source_id=source_id,
                previous=previous,
                dishes=chosen,
                overrode_text=bool(conflicts),
            )
            _record(
                audit,
                who,
                "dish_label.confirm",
                "source",
                source_id,
                session,
                level="clip",
                dishes=chosen,
                no_dish=not chosen,
                previous=previous,
                override_text=bool(conflicts),
            )
            session.commit()
            return _result(session, resolver, menu, source_id, (), affected)

    return _retrying(work)


def _record(
    audit: AuditService,
    who: Any,
    action: str,
    subject: str,
    subject_id: uuid.UUID,
    session: Session,
    **details: Any,
) -> None:
    audit.record(who, action, subject, subject_id, details, session=session)


def _label_event(
    session: Session,
    who: Actor,
    *,
    source_id: uuid.UUID,
    scene_id: uuid.UUID | None = None,
    previous: dict[str, Any] | None,
    dishes: Sequence[str] | None,
    overrode_text: bool = False,
    batch_id: uuid.UUID | None = None,
) -> None:
    """The owner's decision on one clip or scene as a feedback event. `dishes` None = the label was
    cleared (no `after`); `previous` None = there was none before."""
    after: dict[str, Any] | None = None
    if dishes is not None:
        after = {"level": "clip" if scene_id is None else "scene"}
        if scene_id is not None:
            after["source_id"] = str(source_id)
        after.update(dishes=list(dishes), no_dish=not dishes)
    record_feedback_event(
        session,
        FeedbackEventIn(
            source="library",
            kind="dish_label",
            scene_ref=str(scene_id) if scene_id is not None else None,
            target_ref=f"scene:{scene_id}" if scene_id is not None else f"clip:{source_id}",
            reason_codes=["override_text"] if overrode_text else [],
            before=previous,
            after=after,
            batch_id=batch_id,
        ),
        who,
    )


@router.delete("/dish-labels/clips/{source_id}", response_model=DishLabelResult)
def clear_clip(
    source_id: uuid.UUID,
    factory: FactoryDep,
    settings: SettingsDep,
    audit: AuditDep,
    who: PrincipalDep,
) -> DishLabelResult:
    """Un-confirm the clip's label. Nothing to remove changes nothing and writes no audit row."""
    with factory() as session:
        menu = _menu(session)
        _clip_exists(session, source_id)
        resolver = _PinnedResolver(settings, factory)
        row = _find_label(session, source=source_id)
        affected = 0
        if row is not None:
            scenes = list(
                session.scalars(select(Scene.id).where(Scene.source_video_id == source_id))
            )
            before = _owner_sets(session, scenes)
            previous = _previous(row)
            session.delete(row)
            session.flush()
            changed = {s for s, was in _owner_sets(session, scenes).items() if was != before[s]}
            affected = _affected_drafts(session, changed)
            _label_event(session, who, source_id=source_id, previous=previous, dishes=None)
            _record(
                audit,
                who,
                "dish_label.clear",
                "source",
                source_id,
                session,
                level="clip",
                previous=previous,
            )
            session.commit()
        return _result(session, resolver, menu, source_id, (), affected)


@router.put("/dish-labels/scenes/{scene_id}", response_model=DishLabelResult)
def confirm_scene(
    scene_id: uuid.UUID,
    body: DishLabelIn,
    factory: FactoryDep,
    settings: SettingsDep,
    audit: AuditDep,
    who: PrincipalDep,
) -> DishLabelResult:
    """Set one scene's own label: it overrides the clip's (even "không phải món ăn")."""

    def work() -> DishLabelResult:
        with factory() as session:
            menu = _menu(session)
            source_id = _scene_source(session, scene_id)
            _real_footage(session, scene=scene_id)
            chosen = _choose(menu, body.dishes, body.no_dish, clip=False)
            resolver = _PinnedResolver(settings, factory)
            conflicts = _conflicts(session, resolver, menu, {scene_id: chosen})
            _second_look(conflicts, body.override_text)
            before = _owner_sets(session, [scene_id])
            previous = _store(
                session, who, menu, scene=scene_id, dishes=chosen, overrode_text=bool(conflicts)
            )
            changed = {s for s, was in _owner_sets(session, [scene_id]).items() if was != before[s]}
            affected = _affected_drafts(session, changed)
            _label_event(
                session,
                who,
                source_id=source_id,
                scene_id=scene_id,
                previous=previous,
                dishes=chosen,
                overrode_text=bool(conflicts),
            )
            _record(
                audit,
                who,
                "dish_label.confirm",
                "scene",
                scene_id,
                session,
                level="scene",
                dishes=chosen,
                no_dish=not chosen,
                previous=previous,
                override_text=bool(conflicts),
            )
            session.commit()
            return _result(session, resolver, menu, source_id, [scene_id], affected)

    return _retrying(work)


@router.delete("/dish-labels/scenes/{scene_id}", response_model=DishLabelResult)
def clear_scene(
    scene_id: uuid.UUID,
    factory: FactoryDep,
    settings: SettingsDep,
    audit: AuditDep,
    who: PrincipalDep,
) -> DishLabelResult:
    """Back to inheriting the clip's label. Nothing to remove changes nothing."""
    with factory() as session:
        menu = _menu(session)
        source_id = _scene_source(session, scene_id)
        resolver = _PinnedResolver(settings, factory)
        row = _find_label(session, scene=scene_id)
        affected = 0
        if row is not None:
            before = _owner_sets(session, [scene_id])
            previous = _previous(row)
            session.delete(row)
            session.flush()
            changed = {s for s, was in _owner_sets(session, [scene_id]).items() if was != before[s]}
            affected = _affected_drafts(session, changed)
            _label_event(
                session, who, source_id=source_id, scene_id=scene_id, previous=previous, dishes=None
            )
            _record(
                audit,
                who,
                "dish_label.clear",
                "scene",
                scene_id,
                session,
                level="scene",
                previous=previous,
            )
            session.commit()
        return _result(session, resolver, menu, source_id, [scene_id], affected)


@router.put("/dish-labels/clips/{source_id}/scenes", response_model=DishLabelResult)
def confirm_scenes(
    source_id: uuid.UUID,
    body: DishLabelBatchIn,
    factory: FactoryDep,
    settings: SettingsDep,
    audit: AuditDep,
    who: PrincipalDep,
) -> DishLabelResult:
    """Label several scenes of one clip at once: all or nothing, one audit row."""

    def work() -> DishLabelResult:
        with factory() as session:
            menu = _menu(session)
            _clip_exists(session, source_id)
            _real_footage(session, source=source_id)
            items = {item.scene_id: item for item in body.items}  # a repeated scene: the last wins
            in_clip = set(
                session.scalars(
                    select(Scene.id).where(
                        Scene.source_video_id == source_id, Scene.id.in_(list(items))
                    )
                )
            )
            if in_clip != set(items):
                raise not_found("cảnh")
            chosen = {
                scene_id: _choose(menu, item.dishes, item.no_dish, clip=False)
                for scene_id, item in items.items()
            }
            resolver = _PinnedResolver(settings, factory)
            conflicts = _conflicts(session, resolver, menu, chosen)
            _second_look(conflicts, body.override_text)
            scene_ids = list(items)
            before = _owner_sets(session, scene_ids)
            batch_id = uuid.uuid4()
            for scene_id, dishes in chosen.items():
                previous = _store(
                    session,
                    who,
                    menu,
                    scene=scene_id,
                    dishes=dishes,
                    overrode_text=scene_id in conflicts,
                )
                _label_event(
                    session,
                    who,
                    source_id=source_id,
                    scene_id=scene_id,
                    previous=previous,
                    dishes=dishes,
                    overrode_text=scene_id in conflicts,
                    batch_id=batch_id,
                )
            changed = {s for s, was in _owner_sets(session, scene_ids).items() if was != before[s]}
            affected = _affected_drafts(session, changed)
            _record(
                audit,
                who,
                "dish_label.confirm_scenes",
                "source",
                source_id,
                session,
                items=len(items),
                first=[str(s) for s in scene_ids[:5]],
                override_text=bool(conflicts),
            )
            session.commit()
            return _result(session, resolver, menu, source_id, scene_ids, affected)

    return _retrying(work)
