"""Hand edits of a stored script: transitions, effects, scenes from the library, text (phase B, E1).

`PATCH /timelines/{id}/edit` takes a list of operations (planning/timeline_edit.py), applies them to
a copy of the stored script, checks the result with the planning schema, lets the house rules
normalise it (at most two strong transitions, a closing cut, ...) and saves the normalised script,
one feedback event per operation and the audit row in ONE transaction. A refused edit saves nothing.

`GET /formats/{id}/transitions` lists the transitions a video format may use, with their names.
"""

import uuid
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from fastapi import APIRouter
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from vian_studio.api.dependencies import (
    AuditDep,
    FactoryDep,
    PrincipalDep,
    ResolverDep,
    SettingsDep,
)
from vian_studio.api.errors import ApiError, conflict, not_found
from vian_studio.api.media import media_url
from vian_studio.api.routes.claims import _sync_status
from vian_studio.api.routes.planning import TimelineDetail, _timeline_detail
from vian_studio.brand.evidence import EvidenceDecision
from vian_studio.brand.restaurant import load_restaurant_info
from vian_studio.config import resolve_under_data_root
from vian_studio.domain.enums import (
    ACTIVE_JOB_STATUSES,
    EvidenceStatus,
    JobKind,
    RenderStatus,
    SourceOrigin,
    TimelineValidationStatus,
)
from vian_studio.domain.errors import UnsafePathError
from vian_studio.domain.menu_messages import MENU_MISSING_MESSAGE
from vian_studio.feedback_events.schemas import FeedbackEventIn
from vian_studio.feedback_events.service import record_feedback_event
from vian_studio.intelligence.corrections import removed_by_scene
from vian_studio.intelligence.dish_labels import owner_dishes_by_ref
from vian_studio.intelligence.eligibility import EXCLUDED_SOURCE_STATUSES
from vian_studio.intelligence.regions import needs_lid_time
from vian_studio.jobs.service import enqueue_in_session
from vian_studio.models import FeedbackEvent, Job, RenderJob, Scene, Script, Timeline
from vian_studio.models.base import utcnow
from vian_studio.planning.claim_review import APPROVALS_KEY, claim_digest, stored_approvals
from vian_studio.planning.claims import ClaimChecker, scene_clip_text
from vian_studio.planning.cut_fix import SceneCutFacts, retimed_beats, scene_cut_facts
from vian_studio.planning.effects import (
    MAX_STRONG_TRANSITIONS,
    TEXT_ANIMATIONS,
    TextAnimation,
    apply_checklist,
    apply_house_rules,
    apply_numerals,
    stored_scene_ids,
)
from vian_studio.planning.formats import FORMATS, Transition, VideoFormat, format_of, resolve_format
from vian_studio.planning.overlay_edit import (
    OverlayLayoutIn,
    OverlaysPatchIn,
    animation_label,
    animation_notes,
    apply_overlay_patch,
    check_annotation_boxes,
    check_effect_boxes,
    check_text_layouts,
    layout_box,
    layout_problems,
    min_font_size,
    safe_rect,
)
from vian_studio.planning.revise_batch import BatchProblem, ReviseBatchIn, plan_batch
from vian_studio.planning.schemas import (
    Claim,
    Placement,
    PlanningContext,
    SceneBounds,
    TimelineDraft,
    animated_scene_min_ms,
    timeline_warnings,
    validate_output,
)
from vian_studio.planning.schemas import Timeline as SchemaTimeline
from vian_studio.planning.steam_lid import lid_time_scenes
from vian_studio.planning.text_timing import is_warning, with_timing_fixes
from vian_studio.planning.timeline_diff import TimelineDiff, diff_timelines
from vian_studio.planning.timeline_edit import (
    END_CARD_REF,
    MAX_CLAIMS,
    REVERTIBLE_KINDS,
    TRANSITION_LABELS,
    ClaimChange,
    EditProblem,
    EditState,
    InsertSceneOp,
    PlannedEvent,
    RestoreOp,
    RevertEventOp,
    SceneInfo,
    TimelineEditIn,
    apply_ops,
    fix_message,
    fix_target,
    is_strong,
    new_batch_id,
    plain_problems,
    reconcile_claims,
    verified_dish_claim,
)
from vian_studio.rendering.look_layout import DEFAULT_FONT_PACK
from vian_studio.rendering.region_avoid import (
    FACE_WARNING,
    FrameRegions,
    faces_under,
    scene_frame_regions,
    window_regions,
)
from vian_studio.rendering.source_text import (
    OVERLAP_WARNING,
    SourceBox,
    boxes_in_window,
    clip_spans,
    overlaps,
    scene_source_boxes,
)
from vian_studio.rendering.subtitles import (
    POSITION_ANCHORS,
    REF_HEIGHT,
    REF_WIDTH,
    ApproxMeasure,
    PillowMeasure,
    TextLayouter,
    find_font,
)
from vian_studio.rendering.text_collide import OVERLAP_WARNING as TEXT_OVERLAP_WARNING
from vian_studio.rendering.text_collide import meeting_pairs
from vian_studio.rendering.validator import SceneRow, approved_menu, load_scene_rows

router = APIRouter(tags=["timeline-edit"])

_IN_FLIGHT = (
    RenderStatus.QUEUED,
    RenderStatus.RENDERING_PREVIEW,
    RenderStatus.TECHNICAL_QC,
    RenderStatus.RENDERING_REVIEW,
    RenderStatus.EDITORIAL_QC,
)


class EventRef(BaseModel):
    """A feedback event a request wrote: its id (an undo points at it), its kind, and the position
    of its change in the request: `ops` of the edit; `texts`, then `clips`, of the overlays patch.
    None for a setting that is not in one of those lists (the font pack, the checklist corner)."""

    id: uuid.UUID
    kind: str
    op_index: int | None = None


class EditFix(BaseModel):
    """Something the house rules changed after the edit, in words staff read."""

    code: str
    clip_index: int | None = None
    text_index: int | None = None
    message: str


class ClaimChangeOut(BaseModel):
    """What the edit did to the dish confirmations of the script."""

    action: Literal["added", "not_added", "removed", "trimmed"]
    dish_name: str | None = None
    message: str


class TimelineEditOut(BaseModel):
    """The script as the server now holds it (normalised), and what the server changed."""

    timeline: TimelineDetail
    fixes: list[EditFix]
    claim_changes: list[ClaimChangeOut]
    # Renders of this script that no longer match it and must be made again.
    invalidated_renders: list[str]
    # Feedback events written (one per operation that changed something).
    events: int
    # The same events with their ids and the operation each came from.
    event_ids: list[EventRef]


class TransitionOption(BaseModel):
    id: Transition
    label: str
    # Strong transitions: a video keeps at most `max_strong` of them.
    strong: bool


class AnimationOption(BaseModel):
    id: TextAnimation
    label: str


class FormatAnimationsOut(BaseModel):
    format: str
    name: str
    animations: list[AnimationOption]


class FormatTransitionsOut(BaseModel):
    format: str
    name: str
    max_strong: int
    transitions: list[TransitionOption]


@router.get("/formats/{format_id}/animations", response_model=FormatAnimationsOut)
def format_animations(format_id: str) -> FormatAnimationsOut:
    """How a text may appear in a video format, named: "none" first, then the catalogue order."""
    fmt = FORMATS.get(format_id)
    if fmt is None:
        raise not_found("kiểu video")
    ids = ["none", *(key for key in TEXT_ANIMATIONS if key in fmt.text_animations)]
    return FormatAnimationsOut(
        format=fmt.key,
        name=fmt.name,
        animations=[
            AnimationOption(id=key, label=animation_label(key))  # type: ignore[arg-type]
            for key in ids
        ],
    )


@router.get("/formats/{format_id}/transitions", response_model=FormatTransitionsOut)
def format_transitions(format_id: str) -> FormatTransitionsOut:
    """The transitions a video format uses, named, in the order of the catalogue."""
    fmt = FORMATS.get(format_id)
    if fmt is None:
        raise not_found("kiểu video")
    options = [
        TransitionOption(id=key, label=label, strong=is_strong(key))  # type: ignore[arg-type]
        for key, label in TRANSITION_LABELS.items()
        if key in fmt.transitions
    ]
    return FormatTransitionsOut(
        format=fmt.key, name=fmt.name, max_strong=MAX_STRONG_TRANSITIONS, transitions=options
    )


def _scene_infos(session: Session, scene_ids: Sequence[str]) -> dict[str, SceneInfo]:
    """What the library says about the scenes an edit inserts (missing ones are left out)."""
    infos: dict[str, SceneInfo] = {}
    for scene_id, row in load_scene_rows(session, list(scene_ids)).items():
        scores = row.scene.quality_scores or {}
        usable = not (
            scores.get("blocked")
            or scores.get("superseded_by")
            or row.source.import_status in EXCLUDED_SOURCE_STATUSES
        )
        anim_min = animated_scene_min_ms(
            row.source.origin,
            row.scene.start_ms,
            row.scene.end_ms,
            source_duration_ms=row.source.duration_ms,
            extracted_meta=row.source.extracted_meta,
            ocr_text=scene_clip_text(None, row.scene.ocr) or None,
        )
        infos[scene_id] = SceneInfo(
            row.scene.start_ms,
            row.scene.end_ms,
            usable,
            row.source.duration_ms,
            animated_min_ms=anim_min or 0,
        )
    return infos


def _stored_decision(_claim: object) -> EvidenceDecision:
    return EvidenceDecision(
        status=EvidenceStatus.VERIFIED,
        canonical_name=None,
        menu_item_id=None,
        snapshot_id=None,
        evidence=(),
        reasons=(),
        codes=("kept_as_stored",),
    )


def _context(
    *,
    data: dict[str, Any],
    report: dict[str, Any],
    rows: dict[str, SceneRow],
    checker: ClaimChecker,
    trusted: set[str],
    terms: dict[str, str],
    menu_ids: frozenset[str],
    claims: list[dict[str, Any]],
) -> PlanningContext:
    """The schema check of the edited script. A claim that was already stored is not judged again
    here (the render gate judges every claim with today's menu); a new claim is."""
    clip_ids = stored_scene_ids(data)
    refs = {f"menu_item:{item}" for item in menu_ids} | {f"scene_text:{s}" for s in clip_ids}
    for claim in claims:
        for item in claim.get("evidence") or []:
            refs.add(f"{item.get('kind')}:{item.get('ref')}")

    def judge(claim: Claim) -> EvidenceDecision:
        if claim_digest(claim.model_dump(mode="json")) in trusted:
            return _stored_decision(claim)
        return checker(claim)

    audio = (data.get("tracks") or {}).get("audio") or {}
    music = audio.get("music_asset_id")
    return PlanningContext(
        pillar=str(data.get("pillar")),
        scenes={
            scene_id: SceneBounds(
                row.scene.start_ms,
                row.scene.end_ms,
                str(row.scene.source_video_id),
                animated_scene_min_ms(
                    row.source.origin,
                    row.scene.start_ms,
                    row.scene.end_ms,
                    source_duration_ms=row.source.duration_ms,
                    extracted_meta=row.source.extracted_meta,
                    ocr_text=scene_clip_text(None, row.scene.ocr) or None,
                ),
            )
            for scene_id, row in rows.items()
        },
        evidence_refs=frozenset(refs),
        dish_checker=judge,
        menu_terms=terms,
        voiceover_allowed=bool(report.get("voiceover_allowed", True)),
        music_asset_ids=frozenset({str(music)} if music else ()),
        video_format=format_of(report, data.get("pillar")),
    )


def _invalid(exc: ValidationError) -> ApiError:
    problems: list[str] = []
    for error in exc.errors(include_url=False):
        problems += str(error["msg"]).removeprefix("Value error, ").split("; ")
    plain = plain_problems(problems)
    return ApiError(
        422,
        "edit_invalid",
        "Chưa lưu: " + " ".join(plain),
        details=[{"message": sentence} for sentence in plain],
    )


def _check_end_card(session: Session, state: EditState) -> None:
    """The end card is drawn from the restaurant details saved in Cài đặt; turning it on without
    them would only make the render skip it with a warning, so the edit is refused (422)."""
    turned_on = any(
        event.kind == "effect_change"
        and event.target_ref == END_CARD_REF
        and (event.after or {}).get("end_card") is True
        for event in state.events
    )
    if turned_on and load_restaurant_info(session) is None:
        raise ApiError(
            422,
            "restaurant_info_missing",
            "Chưa bật được thẻ kết: chưa có thông tin quán. "
            "Hãy thêm tên quán và địa chỉ trong Cài đặt rồi bật lại.",
        )


def _check_new_text(state: EditState, settings: Any) -> None:
    """Text added by this edit must fit the safe zone of the frame (like the hook/caption route)."""
    font = find_font(settings)
    layouter = TextLayouter(
        PillowMeasure(font) if font is not None else ApproxMeasure(),
        balance=settings.render_text_looks,
    )
    for event in state.events:
        if event.kind != "text_edit" or event.after is None:
            continue
        overlay = event.after
        position = overlay.get("position")
        layout = layouter.layout(
            str(overlay["text"]),
            str(overlay.get("style", "body")),
            position if position in POSITION_ANCHORS else None,
        )
        if not layout.fits:
            raise ApiError(
                422,
                "text_safe_zone",
                f"Chữ “{str(overlay['text'])[:30]}” không vừa vùng an toàn của khung hình: "
                "hãy rút ngắn chữ.",
            )


def _remap_approvals(
    report: dict[str, Any], index_map: dict[int, int]
) -> dict[str, dict[str, Any]]:
    """Claim approvals follow their claim to its new index; a dropped claim loses its approval
    (an approval is bound to the claim's content, so a changed claim never inherits one)."""
    return {
        str(index_map[old]): value
        for old, value in stored_approvals(report).items()
        if old in index_map
    }


@router.patch("/timelines/{timeline_id}/edit", response_model=TimelineEditOut)
def edit_timeline(
    timeline_id: uuid.UUID,
    body: TimelineEditIn,
    factory: FactoryDep,
    settings: SettingsDep,
    audit: AuditDep,
    who: PrincipalDep,
    resolver: ResolverDep,
) -> TimelineEditOut:
    """Apply `body.ops` in order; save the normalised script, or nothing."""
    with factory() as session:
        return apply_edit(
            session,
            timeline_id=timeline_id,
            body=body,
            settings=settings,
            audit=audit,
            who=who,
            resolver=resolver,
        )


def apply_edit(
    session: Session,
    *,
    timeline_id: uuid.UUID,
    body: TimelineEditIn,
    settings: Any,
    audit: Any,
    who: Any,
    resolver: Any,
    before_commit: Callable[[Session], None] | None = None,
) -> TimelineEditOut:
    """The edit of `edit_timeline` in the caller's session. `before_commit` runs just before the
    commit (when something changed), so a change made there is saved or lost with the edit: the
    Flow clip that comes back puts itself in the video this way (flow/intake.py)."""
    timeline, script = _editable(session, timeline_id)
    data: dict[str, Any] = dict(timeline.data) if isinstance(timeline.data, dict) else {}
    report: dict[str, Any] = dict(timeline.validation_report or {})
    fmt: VideoFormat | None = resolve_format(
        format_of(report, data.get("pillar")), data.get("pillar")
    )

    ops = _resolve_reverts(session, timeline_id, body.ops)
    inserts = [op.scene_id for op in ops if isinstance(op, InsertSceneOp)]
    try:
        state = apply_ops(
            data,
            report.get("beats") or [],
            ops,
            fmt=fmt,
            scenes=_scene_infos(session, inserts),
        )
    except EditProblem as problem:
        raise ApiError(problem.status, problem.code, problem.message) from problem
    if not state.events:  # nothing the person asked changes anything
        return _unchanged(session, timeline, script, data)
    _check_end_card(session, state)
    _check_new_text(state, settings)

    terms, menu_ids = _approved_menu(session)
    clip_ids = set(stored_scene_ids(state.data))
    rows, checker = _claim_checker(session, resolver, clip_ids)
    old_claims = [c for c in data.get("claims") or [] if isinstance(c, dict)]
    claims, index_map, changes = reconcile_claims(old_claims, clip_ids)
    trusted = {claim_digest(c) for c in claims}
    changes += _new_dish_claims(state, claims, checker, clip_ids)
    state.data["claims"] = claims
    context = _context(
        data=state.data,
        report=report,
        rows=rows,
        checker=checker,
        trusted=trusted,
        terms=terms,
        menu_ids=menu_ids,
        claims=claims,
    )
    try:
        draft = validate_output(
            TimelineDraft, {"beats": state.beats, "timeline": state.data}, context
        )
        keep_scenes = _chosen_transition_scenes(state)
        lid_scenes = frozenset(
            scene_id for scene_id, row in rows.items() if needs_lid_time(row.scene.regions)
        )
        animated = frozenset(
            scene_id
            for scene_id, row in rows.items()
            if row.source.origin == SourceOrigin.ANIMATED.value
        )
        normalised, fixes = _normalise(
            draft,
            fmt,
            keep_scenes,
            lid_scenes,
            animated,
            dissolve_ms=settings.render_dissolve_ms,
            long_dissolve_ms=settings.render_long_dissolve_ms,
            fps=settings.render_fps,
            scene_facts={sid: scene_cut_facts(row.scene, row.source) for sid, row in rows.items()},
            chosen_scenes=_chosen_transition_any(state),
        )
        final = validate_output(
            TimelineDraft,
            {
                "beats": [
                    b.model_dump(mode="json")
                    for b in retimed_beats(draft.beats, draft.timeline, normalised)
                ],
                "timeline": normalised.model_dump(mode="json"),
            },
            context,
        )
    except ValidationError as exc:
        raise _invalid(exc) from exc

    stored = final.timeline.model_dump(mode="json")
    verdicts = checker.report(final.timeline.claims)
    beats = [beat.model_dump(mode="json") for beat in final.beats]
    new_report: dict[str, Any] = {
        **report,
        "beats": beats,
        "claims": [verdict.to_json() for verdict in verdicts],
        "warnings": timeline_warnings(final.timeline, context)
        + list(report.get("repetition_warnings") or [])
        + list(report.get("scope_warnings") or [])
        + list(report.get("plan_warnings") or [])
        + list(report.get("heavy_text_warnings") or []),
        "timeline_edited_at": utcnow().isoformat(),
    }
    # The text times were fitted again to the scene changes the edit left: what the rule did, and
    # what it could only warn about, is kept with the video (planning/text_timing.py).
    new_report = with_timing_fixes(new_report, fixes)
    new_report["warnings"] += [fix_message(code) for code in fixes if is_warning(code)]
    if APPROVALS_KEY in report:
        new_report[APPROVALS_KEY] = _remap_approvals(report, index_map)
    new_report.pop("render_validation", None)
    timeline.data = stored
    timeline.validation_report = new_report
    if timeline.validation_status is TimelineValidationStatus.INVALID:
        timeline.validation_status = TimelineValidationStatus.VALID
    script.body = "\n".join(
        f"[{b['role']} {b['start_ms']}-{b['end_ms']} ms] {b['description']}" for b in beats
    )
    script.claims = new_report["claims"]
    _sync_status(session, timeline)

    kept = _kept_transitions(final.timeline, keep_scenes)
    _note_lowered(state, draft.timeline, final.timeline, keep_scenes)
    recorded = _record_events(
        session, who, timeline, script, state.events, body.reason_text, body.reason_codes, fixes
    )
    invalidated = _invalidate_renders(session, timeline_id)
    audit.record(
        who,
        action="timeline.edit",
        subject_type="timeline",
        subject_id=timeline_id,
        details={
            "script_id": str(timeline.script_id),
            "operations": [event.kind for event in state.events],
            "fixes": fixes,
            "claim_changes": [change.action for change in changes],
            "invalidated_renders": invalidated,
        },
        session=session,
    )
    if before_commit is not None:
        before_commit(session)
    session.commit()
    session.refresh(timeline)
    session.refresh(script)
    return TimelineEditOut(
        timeline=_timeline_detail(session, timeline, script, stored),
        fixes=[_fix(code, kept) for code in fixes],
        claim_changes=[
            ClaimChangeOut(action=c.action, dish_name=c.dish_name, message=c.message)
            for c in changes
        ],
        invalidated_renders=invalidated,
        events=len(recorded),
        event_ids=recorded,
    )


def _unchanged(
    session: Session, timeline: Timeline, script: Script, data: dict[str, Any]
) -> TimelineEditOut:
    return TimelineEditOut(
        timeline=_timeline_detail(session, timeline, script, data),
        fixes=[],
        claim_changes=[],
        invalidated_renders=[],
        events=0,
        event_ids=[],
    )


def _new_dish_claims(
    state: EditState, claims: list[dict[str, Any]], checker: ClaimChecker, clip_ids: set[str]
) -> list[ClaimChange]:
    """Dish claims asked for by inserted scenes: kept only when the planning check verifies the
    dish from the clip text (or the owner's confirmation); otherwise the scene stays, unclaimed."""
    changes: list[ClaimChange] = []
    for scene_id, dish in state.dish_requests:
        if scene_id not in clip_ids:
            continue  # inserted, then removed again in the same request
        claim, change = verified_dish_claim(checker.check_dish, scene_id, dish)
        if claim is not None and len(claims) >= MAX_CLAIMS:
            claim, change = (
                None,
                ClaimChange(
                    "not_added",
                    "Đã đủ số xác nhận tối đa cho một video nên chưa ghi thêm món này.",
                    dish,
                ),
            )
        if claim is not None:
            claims.append(claim)
        changes.append(change)
    return changes


def _chosen_transition_scenes(state: EditState) -> set[str]:
    """The scenes whose strong transition the person chose in this request (a change, or an undo
    that put one back): the house rules keep those and lower another strong one instead."""
    chosen: set[str] = set()
    for event in state.events:
        if event.kind not in ("transition_change", "undo") or event.after is None:
            continue
        if event.scene_ref and is_strong(str(event.after.get("transition_out", "cut"))):
            chosen.add(event.scene_ref)
        for restored in event.after.get("softened") or []:
            if is_strong(str(restored["transition_out"])):
                chosen.add(str(restored["scene_ref"]))
    return chosen


def _chosen_transition_any(state: EditState) -> set[str]:
    """The scenes whose transition (of any kind) the person chose in this request, or whose old
    one an undo put back: the cut fixes (planning/cut_fix.py) never change those transitions."""
    chosen: set[str] = set()
    for event in state.events:
        if event.kind not in ("transition_change", "undo") or event.after is None:
            continue
        if event.scene_ref:
            chosen.add(event.scene_ref)
        chosen.update(str(restored["scene_ref"]) for restored in event.after.get("softened") or [])
    return chosen


def _kept_transitions(timeline: Any, chosen: set[str]) -> list[int]:
    """The clips (in the saved video) whose chosen strong transition is still strong."""
    return [
        index
        for index, clip in enumerate(timeline.tracks.video[:-1])
        if str(clip.scene_id) in chosen and is_strong(clip.transition_out)
    ]


def _note_lowered(state: EditState, before: Any, after: Any, chosen: set[str]) -> None:
    """Which transitions the rules lowered although the person did not choose them: noted on the
    event of the change that caused it (`before.softened` holds the old kind, so an undo can put
    it back). Only the person's own last transition event carries it."""
    lowered = [
        (index, str(old.scene_id), old.transition_out, new.transition_out)
        for index, (old, new) in enumerate(
            zip(before.tracks.video, after.tracks.video, strict=True)
        )
        if old.transition_out != new.transition_out
        and str(old.scene_id) not in chosen
        and index < len(after.tracks.video) - 1  # the closing cut is not a lowering
    ]
    cause = next(
        (
            event
            for event in reversed(state.events)
            if event.kind in ("transition_change", "undo")
            and event.scene_ref in chosen
            and event.after is not None
            and is_strong(str(event.after.get("transition_out", "cut")))
        ),
        None,
    )
    if not lowered or cause is None:
        return
    cause.before = {
        **(cause.before or {}),
        "softened": [
            {"clip_index": i, "scene_ref": scene, "transition_out": old}
            for i, scene, old, _ in lowered
        ],
    }
    cause.after = {
        **(cause.after or {}),
        "softened": [
            {"clip_index": i, "scene_ref": scene, "transition_out": new}
            for i, scene, _, new in lowered
        ],
    }


def _resolve_reverts(session: Session, timeline_id: uuid.UUID, ops: Sequence[Any]) -> list[Any]:
    """`revert_event` operations become the restore of the stored change they name (only the
    transition and effect changes of THIS script that are still in force)."""
    resolved: list[Any] = []
    seen: set[uuid.UUID] = set()
    for op in ops:
        if not isinstance(op, RevertEventOp):
            resolved.append(op)
            continue
        row = session.get(FeedbackEvent, op.event_id)
        if row is None or row.timeline_id != timeline_id or row.source != "editor":
            raise not_found("thay đổi cần hoàn tác")
        if row.kind not in REVERTIBLE_KINDS or not row.scene_ref or not row.before:
            raise ApiError(422, "undo_not_supported", "Chưa hoàn tác được loại thay đổi này.")
        if row.status != "applied" or op.event_id in seen:
            raise conflict("already_undone", "Thay đổi này đã được hoàn tác rồi.")
        seen.add(op.event_id)
        before = dict(row.before)
        lowered = before.pop("softened", None)
        resolved.append(
            RestoreOp(
                row.id,
                row.kind,
                row.scene_ref,
                before,
                [item for item in lowered or [] if isinstance(item, dict)],
            )
        )
    return resolved


def _normalise(
    draft: TimelineDraft,
    fmt: VideoFormat | None,
    keep_scenes: set[str] | None = None,
    lid_scenes: frozenset[str] = frozenset(),
    animated_scenes: frozenset[str] = frozenset(),
    dissolve_ms: int | None = None,
    fps: int | None = None,
    scene_facts: Mapping[str, SceneCutFacts] | None = None,
    chosen_scenes: set[str] | None = None,
    long_dissolve_ms: int | None = None,
) -> tuple[Any, list[str]]:
    """The house rules after an edit: the server is where the editing limits live. `keep_scenes`:
    scenes whose strong transition the person chose now (kept; another strong one is lowered).
    `lid_scenes`: scenes with a pot that gets steam only with a lid moment (R1e).
    `animated_scenes`: scenes cut from an animated clip (no text runs over the cut into one).
    `scene_facts`: what the library knows of the scenes, for the cut fixes (planning/cut_fix.py);
    `chosen_scenes`: scenes whose transition the person chose now, which those fixes only warn
    about (their source windows are still slid out of dark edges and for a transition's footage)."""
    timeline = draft.timeline
    if fmt is None:
        return timeline, []
    keep = frozenset(
        index
        for index, clip in enumerate(timeline.tracks.video)
        if str(clip.scene_id) in (keep_scenes or ())
    )
    timeline, fixes = apply_house_rules(
        timeline,
        fmt,
        opening_motion=False,
        keep_strong=keep,
        lid_scenes=lid_scenes,
        animated_scenes=animated_scenes,
        dissolve_ms=dissolve_ms,
        long_dissolve_ms=long_dissolve_ms,
        fps=fps,
        scene_facts=scene_facts,
        keep_transitions=frozenset(
            index
            for index, clip in enumerate(timeline.tracks.video)
            if str(clip.scene_id) in (chosen_scenes or ())
        ),
    )
    timeline, numeral_fixes = apply_numerals(timeline, draft.beats, fmt)
    timeline, checklist_fixes = apply_checklist(timeline, fmt)
    every = fixes + numeral_fixes + checklist_fixes
    return timeline, [code for code in every if "_skipped" not in code]


def _fix(code: str, kept: Sequence[int] = ()) -> EditFix:
    name, clip, text = fix_target(code)
    return EditFix(code=name, clip_index=clip, text_index=text, message=fix_message(code, kept))


def _record_events(
    session: Session,
    who: Any,
    timeline: Timeline,
    script: Script,
    events: Sequence[PlannedEvent],
    reason_text: str | None,
    reason_codes: list[str],
    fixes: Sequence[str],
) -> list[EventRef]:
    """One event per operation that changed something, in the transaction of the change. What the
    server then normalised is on the last event (`after.server_fixes`)."""
    batch = new_batch_id(len(events))
    last = len(events) - 1
    begun = utcnow()  # the clock can be coarse: stamp the events in the order of the operations
    refs: list[EventRef] = []
    for number, planned in enumerate(events):
        after = planned.after
        if number == last and fixes:
            after = {**(after or {}), "server_fixes": list(fixes)}
        row = record_feedback_event(
            session,
            FeedbackEventIn(
                source="editor",
                kind=planned.kind,  # type: ignore[arg-type]
                concept_id=script.concept_id,
                timeline_id=timeline.id,
                clip_index=planned.clip_index,
                at_ms=planned.at_ms,
                scene_ref=planned.scene_ref,
                target_ref=planned.target_ref,
                reason_codes=reason_codes,
                reason_text=reason_text,
                before=planned.before,
                after=after,
                batch_id=batch,
                status="applied",
            ),
            who,
        )
        row.created_at = begun + timedelta(microseconds=number)
        refs.append(EventRef(id=row.id, kind=planned.kind, op_index=planned.op_index))
        if planned.reverts is not None:  # the change it took back is no longer in force
            taken_back = session.get(FeedbackEvent, planned.reverts)
            if taken_back is not None:
                taken_back.status = "discarded"
    return refs


def _editable(session: Session, timeline_id: uuid.UUID) -> tuple[Timeline, Script]:
    """The script and its row of text, unless it is missing or already approved (404 / 409)."""
    timeline = session.get(Timeline, timeline_id)
    if timeline is None:
        raise not_found("bản nháp")
    script = session.get(Script, timeline.script_id)
    assert script is not None
    approved = session.scalars(
        select(RenderJob.id).where(
            RenderJob.timeline_id == timeline_id, RenderJob.status == RenderStatus.APPROVED
        )
    ).first()
    if approved is not None:
        raise conflict(
            "timeline_approved", "Bản nháp đã được duyệt đạt chuẩn; không thể sửa nội dung."
        )
    return timeline, script


def _approved_menu(session: Session) -> tuple[dict[str, str], frozenset[str]]:
    terms, menu_ids = approved_menu(session)
    if not terms:
        raise conflict("brand_menu_missing", MENU_MISSING_MESSAGE)
    return terms, menu_ids


def _claim_checker(
    session: Session, resolver: Any, clip_ids: set[str]
) -> tuple[dict[str, SceneRow], ClaimChecker]:
    """The scenes of the video and the claim check over them (the planning check, today's menu)."""
    rows = load_scene_rows(session, sorted(clip_ids))
    checker = ClaimChecker(
        resolver,
        {sid: scene_clip_text(r.scene.transcript, r.scene.ocr) for sid, r in rows.items()},
        removed_by_scene(session, sorted(clip_ids)),
        owner_dishes_by_ref(session, sorted(clip_ids)),
    )
    return rows, checker


def _invalidate_renders(session: Session, timeline_id: uuid.UUID) -> list[str]:
    """Renders of the old version (waiting for a decision, or running) must be made again."""
    renders = session.scalars(
        select(RenderJob).where(
            RenderJob.timeline_id == timeline_id,
            RenderJob.status.in_((RenderStatus.AWAITING_HUMAN_REVIEW, *_IN_FLIGHT)),
        )
    ).all()
    now = utcnow()
    ids: list[str] = []
    for render in renders:
        render.status = RenderStatus.REVISION_REQUESTED
        render.last_error = "Kịch bản đã được chỉnh sửa; cần dựng lại bản mới."
        render.status_changed_at = now
        render.updated_at = now
        ids.append(str(render.id))
    return ids


# ---------------------------------------------------------------------- overlays (G3)


class OverlayPatchOut(BaseModel):
    """The script as saved, and what the change cost."""

    timeline: TimelineDetail
    # Renders of this script that no longer match it and must be made again.
    invalidated_renders: list[str]
    # Feedback events written (one per change that changed something).
    events: int
    event_ids: list[EventRef]
    # Plain Vietnamese notes on the texts this request changed (they do not stop the save): a text
    # that covers the text already burned into the clip under it, or may cover a person's face.
    warnings: list[str] = Field(default_factory=list)


def _regions_under(
    session: Session, settings: Any, data: dict[str, Any]
) -> list[FrameRegions | None]:
    """The dishes and faces of the scene of each clip of the script, in the frame (R3), in the
    order of its clips; None for a clip with panels (it shows its scene smaller) or a scene
    with no regions."""
    clips = [c for c in (data.get("tracks") or {}).get("video") or [] if isinstance(c, dict)]
    ids = [str(c["scene_id"]) for c in clips if c.get("scene_id") and not c.get("panels")]
    rows = load_scene_rows(session, ids)
    sizes: dict[str, tuple[int, int] | None] = {}
    found: list[FrameRegions | None] = []
    for clip in clips:
        row = rows.get(str(clip.get("scene_id")))
        covered = row is not None and not clip.get("panels")
        regions = None
        if covered and row is not None:
            regions = scene_frame_regions(row.scene.regions, settings, sizes)
        found.append(None if regions is None or regions.empty else regions)
    return found


def _faces_under_text(
    spans: list[tuple[int, int]],
    regions: list[FrameRegions | None],
    start_ms: int,
    end_ms: int,
    bounds: SourceBox,
) -> bool:
    """Does a text block at `bounds`, shown from `start_ms` to `end_ms`, cover a face of the
    clip under it by the share the render warns about?"""
    seen = window_regions(spans, regions, start_ms, end_ms).faces_seen
    return bool(faces_under(bounds, seen))


def _source_text_under(
    session: Session, settings: Any, data: dict[str, Any]
) -> tuple[list[tuple[int, int]], list[tuple[SourceBox, ...]]]:
    """Where each clip of the script sits on its clock and the boxes of the text burned into it
    (Scene.ocr in the frame; a clip with panels shows its scene smaller, so it gives none)."""
    clips = [c for c in (data.get("tracks") or {}).get("video") or [] if isinstance(c, dict)]
    ids = [str(c["scene_id"]) for c in clips if c.get("scene_id") and not c.get("panels")]
    rows = load_scene_rows(session, ids)
    sizes: dict[str, tuple[int, int] | None] = {}
    durations: list[int] = []
    per_clip: list[tuple[SourceBox, ...]] = []
    for clip in clips:
        durations.append(int(clip.get("source_out_ms") or 0) - int(clip.get("source_in_ms") or 0))
        row = rows.get(str(clip.get("scene_id")))
        covered = row is not None and not clip.get("panels")
        per_clip.append(
            scene_source_boxes(row.scene.ocr, settings, sizes) if covered and row else ()
        )
    return clip_spans(durations), per_clip


def _layouter(settings: Any) -> TextLayouter:
    font = find_font(settings)
    return TextLayouter(
        PillowMeasure(font) if font is not None else ApproxMeasure(),
        balance=settings.render_text_looks,
    )


@router.patch("/timelines/{timeline_id}/overlays", response_model=OverlayPatchOut)
def edit_overlays(
    timeline_id: uuid.UUID,
    body: OverlaysPatchIn,
    factory: FactoryDep,
    settings: SettingsDep,
    audit: AuditDep,
    who: PrincipalDep,
    resolver: ResolverDep,
) -> OverlayPatchOut:
    """Move, scale or turn texts and effects, change the look of a text, the font pack and the
    checklist corner. Saved only when the planning schema, the safe zone and the minimum text size
    accept the whole request; the version of the script (`updated_at`) must still be the one the
    person edited."""
    with factory() as session:
        timeline, script = _editable(session, timeline_id)
        if _same_instant(body.updated_at, timeline.updated_at) is False:
            raise conflict(
                "timeline_changed",
                "Kịch bản vừa được lưu một thay đổi khác: hãy tải lại rồi chỉnh tiếp.",
            )
        data: dict[str, Any] = dict(timeline.data) if isinstance(timeline.data, dict) else {}
        report: dict[str, Any] = dict(timeline.validation_report or {})
        fmt = resolve_format(format_of(report, data.get("pillar")), data.get("pillar"))
        try:
            state = apply_overlay_patch(
                data,
                body,
                lid_time_scenes(session, [str(c.get("scene_id")) for c in _video_clips(data)]),
                fmt,
            )
            if not state.events:  # nothing the person asks changes anything
                return OverlayPatchOut(
                    timeline=_timeline_detail(session, timeline, script, data),
                    invalidated_renders=[],
                    events=0,
                    event_ids=[],
                )
            layouter = _layouter(settings)
            check_text_layouts(state, layouter)
        except EditProblem as problem:
            raise ApiError(problem.status, problem.code, problem.message) from problem
        spans, per_clip = _source_text_under(session, settings, state.data)
        region_clips = _regions_under(session, settings, state.data)
        over_source: list[str] = []
        over_face: list[str] = []
        for index in dict.fromkeys(state.changed_texts):
            text = state.texts[index]
            position = text.get("position")
            placed = text.get("placement")
            block = layouter.layout(
                str(text["text"]),
                str(text["style"]),
                position if position in POSITION_ANCHORS else None,
                Placement.model_validate(placed) if placed is not None else None,
            )
            under = boxes_in_window(spans, per_clip, int(text["start_ms"]), int(text["end_ms"]))
            if overlaps(block.bounds, under):
                over_source.append(
                    f"Chữ số {index + 1}: {OVERLAP_WARNING}: hãy dời sang chỗ trống."
                )
            if _faces_under_text(
                spans, region_clips, int(text["start_ms"]), int(text["end_ms"]), block.bounds
            ):
                over_face.append(f"Chữ số {index + 1}: {FACE_WARNING}: hãy dời sang chỗ trống.")

        terms, menu_ids = _approved_menu(session)
        clip_ids = set(stored_scene_ids(state.data))
        rows, checker = _claim_checker(session, resolver, clip_ids)
        claims = [c for c in state.data.get("claims") or [] if isinstance(c, dict)]
        context = _context(
            data=state.data,
            report=report,
            rows=rows,
            checker=checker,
            trusted={claim_digest(c) for c in claims},  # no claim changes here
            terms=terms,
            menu_ids=menu_ids,
            claims=claims,
        )
        try:
            draft = validate_output(
                TimelineDraft, {"beats": report.get("beats") or [], "timeline": state.data}, context
            )
        except ValidationError as exc:
            raise _invalid(exc) from exc
        try:  # the whole box of what was moved, now that the script is valid
            check_effect_boxes(state, draft.timeline, layouter.measure)
            check_annotation_boxes(
                state, draft.timeline, layouter, bool(settings.render_text_looks)
            )
        except EditProblem as problem:
            raise ApiError(problem.status, problem.code, problem.message) from problem
        over_text = _over_other_text(draft.timeline, state.changed_texts, layouter, settings)
        reveal_notes = animation_notes(
            draft.timeline, state, looks=bool(settings.render_text_looks)
        )
        stored = draft.timeline.model_dump(mode="json")
        new_report: dict[str, Any] = {
            **report,
            "warnings": timeline_warnings(draft.timeline, context)
            + list(report.get("repetition_warnings") or [])
            + list(report.get("scope_warnings") or [])
            + list(report.get("plan_warnings") or [])
            + list(report.get("heavy_text_warnings") or []),
            "overlays_edited_at": utcnow().isoformat(),
        }
        new_report.pop("render_validation", None)
        timeline.data = stored
        timeline.validation_report = new_report

        recorded = _record_events(
            session, who, timeline, script, state.events, body.reason_text, body.reason_codes, []
        )
        invalidated = _invalidate_renders(session, timeline_id)
        audit.record(
            who,
            action="timeline.edit_overlays",
            subject_type="timeline",
            subject_id=timeline_id,
            details={
                "script_id": str(timeline.script_id),
                "changes": [event.kind for event in state.events],
                "invalidated_renders": invalidated,
            },
            session=session,
        )
        session.commit()
        session.refresh(timeline)
        session.refresh(script)
        return OverlayPatchOut(
            timeline=_timeline_detail(session, timeline, script, stored),
            invalidated_renders=invalidated,
            events=len(recorded),
            event_ids=recorded,
            warnings=[*over_source, *over_face, *over_text, *reveal_notes],
        )


def _over_other_text(
    timeline: SchemaTimeline, changed: Sequence[int], layouter: TextLayouter, settings: Any
) -> list[str]:
    """A plain Vietnamese note for each text the request changed that is drawn over another text
    shown at the same time (the boxes the renderer draws meet). It never stops the save."""
    if not changed or len(timeline.tracks.text) < 2:
        return []
    pairs = meeting_pairs(
        timeline,
        timeline.font_pack or DEFAULT_FONT_PACK,
        bool(settings.render_text_looks),
        layouter,
    )
    return [
        f"Chữ số {index + 1}: {TEXT_OVERLAP_WARNING}: hãy dời sang chỗ trống."
        for index in dict.fromkeys(changed)
        if any(index in pair for pair in pairs)
    ]


def _same_instant(sent: datetime, stored: datetime) -> bool:
    """The version the person sent is the stored one (a time without a zone is read as UTC)."""
    sent = sent if sent.tzinfo is not None else sent.replace(tzinfo=UTC)
    return sent == stored


class Box(BaseModel):
    left: int
    top: int
    width: int
    height: int


class Bounds(BaseModel):
    """The smallest upright box around a block once it is turned."""

    left: int
    top: int
    right: int
    bottom: int


class Point(BaseModel):
    x: float
    y: float


class LayoutProblemOut(BaseModel):
    code: str
    message: str


class OverlayLayoutItem(BaseModel):
    overlay_index: int | None
    style: str
    fits: bool
    font_size: int
    # The smallest font this text may have (placed text: 48 px, the hook 52).
    min_font_size: int
    lines: list[str]
    # The block BEFORE the turn, and the box around it AFTER the turn, in the 1080x1920 frame.
    box: Box
    bounds: Bounds
    # The centre the block is turned about.
    center: Point
    rotation: float
    problems: list[LayoutProblemOut]
    # Not errors: the text covers the text already burned into the clip under it, or may cover a
    # person's face (stored texts only), and the boxes of the burned-in text so the editor can draw
    # them.
    warnings: list[LayoutProblemOut] = Field(default_factory=list)
    source_text: list[Box] = Field(default_factory=list)


class OverlayLayoutClip(BaseModel):
    """What the editor needs to know about the steam of one clip (R1e)."""

    clip_index: int
    steam: bool
    # When the lid comes off, ms from the start of the clip (null = nobody said).
    steam_open_ms: int | None
    # The scene has a pot or wok the lid detector could not vouch for and the clip has no lid
    # moment: steam is left out until a person gives one (PATCH .../overlays, `steam_open_ms`).
    steam_needs_lid_time: bool


class OverlayLayoutOut(BaseModel):
    frame: dict[str, int]
    safe_zone: Bounds
    items: list[OverlayLayoutItem]
    clips: list[OverlayLayoutClip] = Field(default_factory=list)


def _video_clips(data: dict[str, Any]) -> list[dict[str, Any]]:
    return [c for c in (data.get("tracks") or {}).get("video") or [] if isinstance(c, dict)]


@router.post("/timelines/{timeline_id}/overlay-layout", response_model=OverlayLayoutOut)
def overlay_layout(
    timeline_id: uuid.UUID, body: OverlayLayoutIn, factory: FactoryDep, settings: SettingsDep
) -> OverlayLayoutOut:
    """The box the server draws a text in (and why one does not fit) for a text and a place, so
    the editor can show exactly what the render will do. Saves nothing."""
    with factory() as session:
        timeline = session.get(Timeline, timeline_id)
        if timeline is None:
            raise not_found("bản nháp")
        data: dict[str, Any] = timeline.data if isinstance(timeline.data, dict) else {}
        texts: list[dict[str, Any]] = (data.get("tracks") or {}).get("text") or []
        spans, per_clip = _source_text_under(session, settings, data)
        region_clips = _regions_under(session, settings, data)
        video = _video_clips(data)
        lid_scenes = lid_time_scenes(session, [str(c.get("scene_id")) for c in video])
        clip_flags = [
            OverlayLayoutClip(
                clip_index=index,
                steam=bool(clip.get("steam", False)),
                steam_open_ms=clip.get("steam_open_ms"),
                steam_needs_lid_time=(
                    clip.get("steam_open_ms") is None and str(clip.get("scene_id")) in lid_scenes
                ),
            )
            for index, clip in enumerate(video)
        ]
    layouter = _layouter(settings)
    items: list[OverlayLayoutItem] = []
    for query in body.items:
        stored: dict[str, Any] = {}
        if query.overlay_index is not None:
            if query.overlay_index >= len(texts):
                raise ApiError(
                    422,
                    "text_out_of_range",
                    f"Chữ số {query.overlay_index + 1} không có: video đang có {len(texts)} chữ.",
                )
            stored = texts[query.overlay_index]
        text = query.text if query.text is not None else str(stored["text"])
        style = query.style if query.style is not None else str(stored["style"])
        position = query.position if query.position is not None else stored.get("position")
        placement = query.placement
        if placement is None and stored.get("placement") is not None:
            placement = Placement.model_validate(stored["placement"])
        layout = layouter.layout(
            text, style, position if position in POSITION_ANCHORS else None, placement
        )
        left, top, right, bottom = layout.bounds
        under: tuple[SourceBox, ...] = ()
        if query.overlay_index is not None:
            under = boxes_in_window(spans, per_clip, int(stored["start_ms"]), int(stored["end_ms"]))
        covers = overlaps(layout.bounds, under)
        over_face = query.overlay_index is not None and _faces_under_text(
            spans,
            region_clips,
            int(stored["start_ms"]),
            int(stored["end_ms"]),
            layout.bounds,
        )
        notes = []
        if covers:
            notes.append(
                LayoutProblemOut(
                    code="text_over_source_text",
                    message=f"{OVERLAP_WARNING}: hãy dời sang chỗ trống.",
                )
            )
        if over_face:  # not an error: the person decides
            notes.append(
                LayoutProblemOut(
                    code="text_over_face", message=f"{FACE_WARNING}: hãy dời sang chỗ trống."
                )
            )
        items.append(
            OverlayLayoutItem(
                overlay_index=query.overlay_index,
                style=style,
                fits=layout.fits,
                font_size=layout.font_size,
                min_font_size=min_font_size(style, placement is not None),
                lines=list(layout.lines),
                box=Box(**layout_box(layout)),
                bounds=Bounds(left=left, top=top, right=right, bottom=bottom),
                center=Point(x=layout.center_x, y=layout.top + layout.height / 2),
                rotation=layout.rotation,
                problems=[
                    LayoutProblemOut(code=p.code, message=p.message)
                    for p in layout_problems(layout.problems)
                ],
                warnings=notes,
                source_text=[
                    Box(left=b[0], top=b[1], width=b[2] - b[0], height=b[3] - b[1]) for b in under
                ],
            )
        )
    zone_left, zone_top, zone_right, zone_bottom = safe_rect()
    return OverlayLayoutOut(
        frame={"width": REF_WIDTH, "height": REF_HEIGHT},
        safe_zone=Bounds(left=zone_left, top=zone_top, right=zone_right, bottom=zone_bottom),
        items=items,
        clips=clip_flags,
    )


# ---------------------------------------------------------------------- revise-batch (E2a)


class ReviseBatchOut(BaseModel):
    """The send was taken: one rewrite is queued and every item is on record."""

    job_id: uuid.UUID
    batch_id: uuid.UUID
    # Feedback events written (one per verdict, wording, note at a second and whole-video note).
    events: int


@router.post(
    "/timelines/{timeline_id}/revise-batch", response_model=ReviseBatchOut, status_code=202
)
def revise_batch(
    timeline_id: uuid.UUID,
    body: ReviseBatchIn,
    factory: FactoryDep,
    audit: AuditDep,
    who: PrincipalDep,
) -> ReviseBatchOut:
    """The "Gửi AI sửa tất cả" send: queue ONE rewrite of the script (the old version stays) that
    carries everything the person marked, and record each item as a feedback event (status
    `sent`, one batch id) in the same transaction. Refused while an earlier rewrite of this
    script is queued or running."""
    with factory() as session:
        timeline, script = _editable(session, timeline_id)
        _approved_menu(session)  # the rewrite cannot run without an approved menu
        data: dict[str, Any] = dict(timeline.data) if isinstance(timeline.data, dict) else {}
        batch_id = uuid.uuid4()
        try:
            plan = plan_batch(body, data, batch_id)
        except BatchProblem as problem:
            raise ApiError(422, problem.code, problem.message) from problem
        key = f"revision:{timeline_id}"
        if _active_revision(session, key):
            raise _revision_pending()
        report = timeline.validation_report if isinstance(timeline.validation_report, dict) else {}
        depth = report.get("revision_depth")
        job = enqueue_in_session(
            session,
            JobKind.CONCEPT_GENERATE,
            {
                "pillar": str(data.get("pillar")),
                "revision_of_timeline_id": str(timeline_id),
                "revision_depth": (depth if isinstance(depth, int) else 0) + 1,
                "revision_batch": plan.batch,
            },
            key,
        )
        if (job.payload or {}).get("revision_batch", {}).get("batch_id") != str(batch_id):
            raise _revision_pending()  # another send queued its rewrite first: nothing is kept
        begun = utcnow()  # the clock can be coarse: stamp the events in the order of the items
        for number, item in enumerate(plan.events):
            row = record_feedback_event(
                session,
                FeedbackEventIn(
                    source="editor",
                    kind=item.kind,  # type: ignore[arg-type]
                    concept_id=script.concept_id,
                    timeline_id=timeline_id,
                    clip_index=item.clip_index,
                    at_ms=item.at_ms,
                    scene_ref=item.scene_ref,
                    target_ref=item.target_ref,
                    verdict=item.verdict,  # type: ignore[arg-type]
                    reason_codes=item.reason_codes,
                    reason_text=item.reason_text,
                    before=item.before,
                    after=item.after,
                    batch_id=batch_id,
                    status="sent",
                ),
                who,
            )
            row.created_at = begun + timedelta(microseconds=number)
        audit.record(
            who,
            action="timeline.revise_batch",
            subject_type="timeline",
            subject_id=timeline_id,
            details={
                "batch_id": str(batch_id),
                "job_id": str(job.id),
                "events": len(plan.events),
                "scene_reviews": len(plan.batch["scene_reviews"]),
                "text_edits": len(plan.batch["text_edits"]),
                "marks": len(plan.batch["marks"]),
                "whole_note": bool(plan.batch["whole_note"]),
            },
            session=session,
        )
        session.commit()
        return ReviseBatchOut(job_id=job.id, batch_id=batch_id, events=len(plan.events))


def _active_revision(session: Session, key: str) -> bool:
    return (
        session.scalars(
            select(Job.id)
            .where(
                Job.kind == JobKind.CONCEPT_GENERATE,
                Job.status.in_(ACTIVE_JOB_STATUSES),
                Job.dedupe_key == key,
            )
            .limit(1)
        ).first()
        is not None
    )


def _revision_pending() -> ApiError:
    return conflict(
        "revision_pending",
        "AI đang sửa kịch bản này theo góp ý trước. Chờ AI sửa xong rồi gửi thêm.",
    )


# ---------------------------------------------------------------------- diff (E3)


class TimelineDiffOut(TimelineDiff):
    """What a rewrite or a redo changed against the version it came from."""

    timeline_id: uuid.UUID
    # "revision" (AI rewrote it after notes), "redo" (made again after a report), or None when the
    # script is not derived from another.
    relation: Literal["revision", "redo"] | None = None
    previous_timeline_id: uuid.UUID | None = None
    # The version before was deleted: nothing to compare with.
    previous_missing: bool = False
    # The video built from the version before, when it has one (the screen plays it next to the
    # new one).
    previous_render_id: uuid.UUID | None = None
    previous_review_url: str | None = None
    previous_preview_url: str | None = None
    changed: bool = False
    total_changes: int = 0


@router.get("/timelines/{timeline_id}/diff", response_model=TimelineDiffOut)
def timeline_diff(
    timeline_id: uuid.UUID, factory: FactoryDep, settings: SettingsDep
) -> TimelineDiffOut:
    """What the AI changed in this script compared with the one it rewrote or made again."""
    with factory() as session:
        timeline = session.get(Timeline, timeline_id)
        if timeline is None:
            raise not_found("bản nháp")
        report = timeline.validation_report if isinstance(timeline.validation_report, dict) else {}
        relation: Literal["revision", "redo"] | None = None
        raw: object = None
        for name, key in (("revision", "revision_of"), ("redo", "redo_of")):
            if report.get(key):
                relation, raw = name, report[key]  # type: ignore[assignment]
                break
        if relation is None:
            return TimelineDiffOut(timeline_id=timeline_id)
        try:
            previous_id = uuid.UUID(str(raw))
        except ValueError:
            return TimelineDiffOut(timeline_id=timeline_id)
        previous = session.get(Timeline, previous_id)
        if previous is None:
            return TimelineDiffOut(
                timeline_id=timeline_id,
                relation=relation,
                previous_timeline_id=previous_id,
                previous_missing=True,
            )
        old: dict[str, Any] = previous.data if isinstance(previous.data, dict) else {}
        new: dict[str, Any] = timeline.data if isinstance(timeline.data, dict) else {}
        raw_reasons = report.get("revision_scene_reasons")
        reasons = (
            {str(k): v for k, v in raw_reasons.items() if isinstance(v, str)}
            if isinstance(raw_reasons, dict)
            else None
        )
        diff = diff_timelines(old, new, _keyframe_urls(session, old, new), reasons)
        render = _previous_render(session, settings, previous_id)
        return TimelineDiffOut(
            **diff.model_dump(),
            timeline_id=timeline_id,
            relation=relation,
            previous_timeline_id=previous_id,
            previous_render_id=render[0] if render else None,
            previous_review_url=render[1] if render else None,
            previous_preview_url=render[2] if render else None,
            changed=diff.total > 0,
            total_changes=diff.total,
        )


def _keyframe_urls(
    session: Session, old: dict[str, Any], new: dict[str, Any]
) -> Callable[[str], str | None]:
    """The first keyframe of each scene either version uses (scenes that no longer exist: none)."""
    ids: set[uuid.UUID] = set()
    for data in (old, new):
        for scene_id in stored_scene_ids(data):
            try:
                ids.add(uuid.UUID(str(scene_id)))
            except ValueError:
                continue
    with_keyframes = (
        {
            row.id: bool(row.keyframes)
            for row in session.execute(select(Scene.id, Scene.keyframes).where(Scene.id.in_(ids)))
        }
        if ids
        else {}
    )

    def url(scene_id: str) -> str | None:
        try:
            key = uuid.UUID(scene_id)
        except ValueError:
            return None
        return media_url("keyframe", key, 1) if with_keyframes.get(key) else None

    return url


def _previous_render(
    session: Session, settings: Any, timeline_id: uuid.UUID
) -> tuple[uuid.UUID, str | None, str | None] | None:
    """The newest build of the version before that has a video file to play."""
    renders = session.scalars(
        select(RenderJob)
        .where(RenderJob.timeline_id == timeline_id)
        .order_by(RenderJob.created_at.desc(), RenderJob.id)
    )
    for render in renders:
        review = _render_file_url(settings, render.id, "final.mp4", "review")
        preview = _render_file_url(settings, render.id, "draft.mp4", "preview")
        if review or preview:
            return render.id, review, preview
    return None


def _render_file_url(settings: Any, render_id: uuid.UUID, name: str, variant: str) -> str | None:
    try:
        path = resolve_under_data_root(f"renders/{render_id}/{name}", settings=settings)
        if not path.is_file():
            return None
    except (UnsafePathError, OSError, ValueError):
        return None
    return media_url("render", render_id, variant)
