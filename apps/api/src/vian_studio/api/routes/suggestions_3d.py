"""Where to use 3D on a script the owner approved: ask, then Dùng / Bỏ qua (phase B, task J3).

3D is proposed for a video when `render_threejs` is on AND the owner approved (a) its storyboard
("OK, chuyển sang biên tập": `storyboard_approved` in `Concept.data`; "Viết luôn" does not set
it), or (b) its script (POST .../script-approved, `script_approved` in the timeline's report), or
(c) a render of it. Anything else is refused (409 `timeline_not_ready_for_3d`). The proposals are
stored in the timeline's own `validation_report` (`suggestions_3d`), the same place in every case:
it needs no table, travels with the video it is about, and a copy does not take it along.

`POST /timelines/{id}/ai-suggestions` asks the AI on its own (planning/suggest_3d.py: its own
prompt and budget; the planner's prompt is not touched) and stores at most three proposals.
Nothing about the video changes by asking.

`POST .../ai-suggestions/{i}/accept` writes the effect (the code-only `transition_3d` /
`overlay_3d` of the clip). With an approved render (c) the approved video is never touched: the
effect goes on a COPY, a new draft of the same script to be rendered and approved again (a second
Dùng goes on the same copy while it has no render). With only the storyboard or the script
approved, the video is still being edited: the effect is written on it, as every other edit does,
and the renders of the old version are put back to "revision requested". `.../reject` only keeps
the answer (and, after a Dùng, takes the effect off again). Each decision is one `ai_suggestion`
feedback event in the same transaction (verdict `hop` / `bo`); the same decision again writes
nothing more. The effects run on this machine (Three.js): the label says so, "Miễn phí, chạy tại
máy".
"""

import copy
import uuid
from collections.abc import Mapping
from datetime import datetime
from typing import Any, Literal

from fastapi import APIRouter
from pydantic import BaseModel, ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from vian_studio.ai.base import ProviderMissing, ProviderRetryable, ProviderTerminal, ProviderWait
from vian_studio.api.dependencies import (
    AiProviderDep,
    AuditDep,
    FactoryDep,
    PrincipalDep,
    SettingsDep,
)
from vian_studio.api.errors import ApiError, conflict, not_found
from vian_studio.api.routes.storyboard import APPROVED_KEY
from vian_studio.api.routes.timelines_edit import _invalidate_renders
from vian_studio.domain.enums import RenderStatus, TimelineValidationStatus
from vian_studio.feedback_events.schemas import FeedbackEventIn
from vian_studio.feedback_events.service import record_feedback_event
from vian_studio.models import Concept, RenderJob, Script, Timeline
from vian_studio.models.base import utcnow
from vian_studio.planning.formats import format_of, resolve_format
from vian_studio.planning.schemas import TextOverlay, VideoClip
from vian_studio.planning.service import AUTO_APPROVER
from vian_studio.planning.steam_lid import lid_time_scenes
from vian_studio.planning.suggest_3d import (
    COST_LABEL,
    EFFECT_LABELS,
    SUGGEST_3D_VERSION,
    SceneFacts,
    Suggestion3d,
    apply_suggestion,
    kind_of,
    refusal,
    remove_suggestion,
    suggest_3d,
)
from vian_studio.planning.text_timing import (
    animated_scene_ids,
    retime_texts,
    with_timing_fixes,
)
from vian_studio.rendering.filtergraph import text_windows_of
from vian_studio.rendering.source_text import keyframe_size, scene_source_boxes
from vian_studio.rendering.subtitles import (
    ApproxMeasure,
    PillowMeasure,
    TextLayout,
    TextLayouter,
    find_font,
)
from vian_studio.rendering.threejs.graph import heavy_text
from vian_studio.rendering.validator import load_scene_rows

router = APIRouter(tags=["ai-suggestions"])

STATE_KEY = "suggestions_3d"  # in Timeline.validation_report
SCRIPT_APPROVED_KEY = "script_approved"  # in Timeline.validation_report: {"by", "at"}
NEW, USED, SKIPPED = "new", "hop", "bo"
_NOT_COPIED = ("render_validation", STATE_KEY)  # what a copy does not take from the report

Status = Literal["new", "hop", "bo"]


class Suggestion3dOut(BaseModel):
    index: int
    clip_index: int
    # The scene of that clip (read from the video now): the storyboard's shots match by scene (K3).
    scene_id: str | None = None
    kind: Literal["transition_3d", "overlay_3d"]
    effect: str
    label: str  # the name staff read
    reason: str
    status: Status  # new: not decided; hop: Dùng; bo: Bỏ qua
    cost_label: str = COST_LABEL


class Suggestions3dOut(BaseModel):
    timeline_id: uuid.UUID
    asked: bool  # the AI was already asked about this video
    cost_label: str = COST_LABEL
    suggestions: list[Suggestion3dOut]
    # Where a Dùng goes: "copy" = a copy of the approved video (a render of it was approved),
    # "in_place" = the video itself (the owner approved its storyboard, no render approved yet),
    # None = neither holds (the stored proposals can only be read).
    mode: Literal["copy", "in_place"] | None = None
    # Which approvals hold (the gate is any one of them, plus the render_threejs switch): the owner
    # clicked "OK, chuyển sang biên tập" on the storyboard / approved this script (POST
    # .../script-approved). An approved render shows as mode "copy".
    storyboard_approved: bool = False
    script_approved: bool = False
    # The draft that carries the accepted effects (mode "copy"), None until one is made
    copy_timeline_id: uuid.UUID | None = None
    # Renders of the old version a Dùng in place put back to "revision requested"
    invalidated_renders: list[str] = []


# ---------------------------------------------------------------------- reading


Mode = Literal["copy", "in_place"]


def storyboard_approved(concept: Concept | None) -> bool:
    """The owner clicked "OK, chuyển sang biên tập" on the storyboard of this idea. A row written
    by the old "Viết luôn" (it recorded itself as the approver) is not that click."""
    if concept is None:
        return False
    mark = (concept.data or {}).get(APPROVED_KEY)
    if isinstance(mark, dict) and mark.get("by") == AUTO_APPROVER:
        return False
    return bool(mark)


def script_approved(timeline: Timeline) -> bool:
    """The owner approved this script (POST /timelines/{id}/script-approved)."""
    return bool((timeline.validation_report or {}).get(SCRIPT_APPROVED_KEY))


def _mode_of(session: Session, timeline: Timeline, script: Script) -> Mode | None:
    """Where a Dùng on this video goes, None when 3D may not be proposed for it. "copy": the owner
    approved a render of it, so it is never changed in place. "in_place": no render approved, but
    the owner approved its script or said "OK, chuyển sang biên tập" on the storyboard of its idea
    (`storyboard_approved` in `Concept.data`; "Viết luôn" does not set it), so it is still being
    edited."""
    approved = session.scalars(
        select(RenderJob.id).where(
            RenderJob.timeline_id == timeline.id, RenderJob.status == RenderStatus.APPROVED
        )
    ).first()
    if approved is not None:
        return "copy"
    if script_approved(timeline) or storyboard_approved(session.get(Concept, script.concept_id)):
        return "in_place"
    return None


def _ready(session: Session, timeline_id: uuid.UUID) -> tuple[Timeline, Script, Mode]:
    """The timeline, its script and where a Dùng goes (404 / 409 when 3D may not be proposed)."""
    timeline = session.get(Timeline, timeline_id)
    if timeline is None:
        raise not_found("bản nháp")
    script = session.get(Script, timeline.script_id)
    assert script is not None
    mode = _mode_of(session, timeline, script)
    if mode is None:
        raise conflict(
            "timeline_not_ready_for_3d",
            "Chỉ gợi ý hiệu ứng 3D khi chủ đã duyệt bảng phân cảnh, duyệt kịch bản hoặc "
            "duyệt bản dựng của video này.",
        )
    return timeline, script, mode


def _clips(timeline: Timeline) -> list[dict[str, Any]]:
    data = timeline.data if isinstance(timeline.data, dict) else {}
    tracks = data.get("tracks")
    video = tracks.get("video") if isinstance(tracks, dict) else None
    return [dict(c) for c in video or [] if isinstance(c, dict)]


def _state(timeline: Timeline) -> dict[str, Any] | None:
    state = (timeline.validation_report or {}).get(STATE_KEY)
    return state if isinstance(state, dict) and isinstance(state.get("items"), list) else None


def _picture_size(settings: Any, keyframes: Any) -> tuple[int, int] | None:
    """The size of the first keyframe of a scene that can be read (the picture's header only):
    the shape of the footage, which is what the render's 9:16 crop depends on."""
    for relative in keyframes or []:
        size = keyframe_size(str(relative), settings)
        if size is not None:
            return size
    return None


def _facts(session: Session, settings: Any, clips: list[dict[str, Any]]) -> dict[str, SceneFacts]:
    """What the library says of the scenes the clips use (regions, own text, lid, tags, the shape
    of the picture and the text burned into it). The own-text flag is the render's (`heavy_text`:
    enough burned-in text to smear a swirl), not any text at all."""
    ids = sorted({str(c.get("scene_id")) for c in clips})
    rows = load_scene_rows(session, ids)
    needs_lid = lid_time_scenes(session, ids)
    found: dict[str, SceneFacts] = {}
    sizes: dict[str, tuple[int, int] | None] = {}
    for scene_id, row in rows.items():
        scene = row.scene
        has_text = heavy_text(scene.ocr, lambda relative: keyframe_size(relative, settings))
        boxes = scene_source_boxes(scene.ocr, settings, sizes)
        tags = sorted(scene.tags, key=lambda t: (-t.confidence, t.tag))
        found[scene_id] = SceneFacts(
            start_ms=scene.start_ms,
            end_ms=scene.end_ms,
            source_ms=row.source.duration_ms,  # what the render may read past a clip's end
            regions=scene.regions,
            has_text=has_text,
            needs_lid_time=scene_id in needs_lid,
            tags=tuple(dict.fromkeys(t.tag for t in tags)),
            frame=_picture_size(settings, scene.keyframes),
            text_rows=tuple((top, bottom) for _, top, _, bottom in boxes),
        )
    return found


def _text_windows(settings: Any, timeline: Timeline) -> list[tuple[int, int, TextLayout]] | None:
    """The boxes the render draws the video's texts in (the same layouter and look rules as the
    render: `text_windows_of`), for placing a logo clear of them. None when the stored texts do
    not read (then a logo is not checked here and the render decides)."""
    data = timeline.data if isinstance(timeline.data, dict) else {}
    tracks = data.get("tracks")
    raw = tracks.get("text") if isinstance(tracks, dict) else None
    try:
        overlays = [TextOverlay.model_validate(o) for o in raw or []]
    except ValidationError:
        return None
    font = find_font(settings)
    layouter = TextLayouter(
        PillowMeasure(font) if font is not None else ApproxMeasure(),
        balance=settings.render_text_looks,
    )
    body = sum(
        int(c.get("source_out_ms", 0)) - int(c.get("source_in_ms", 0)) for c in _clips(timeline)
    )
    pack = data.get("font_pack")
    return text_windows_of(
        overlays,
        pack if isinstance(pack, str) else None,
        body,
        layouter,
        settings.render_text_looks,
    )


def _view(
    session: Session, timeline: Timeline, invalidated: list[str] | None = None
) -> Suggestions3dOut:
    script = session.get(Script, timeline.script_id)
    assert script is not None
    state = _state(timeline)
    items = state["items"] if state else []
    out: list[Suggestion3dOut] = []
    clips = _clips(timeline)
    for index, item in enumerate(items):
        kind = kind_of(str(item.get("effect")))
        if kind is None:
            continue
        clip = clips[item["clip_index"]] if 0 <= item["clip_index"] < len(clips) else {}
        scene = clip.get("scene_id")
        out.append(
            Suggestion3dOut(
                index=index,
                clip_index=item["clip_index"],
                scene_id=scene if isinstance(scene, str) else None,
                kind=kind,
                effect=item["effect"],
                label=EFFECT_LABELS[item["effect"]],
                reason=item["reason"],
                status=item.get("status", NEW),
            )
        )
    raw = state.get("copy_timeline_id") if state else None
    return Suggestions3dOut(
        timeline_id=timeline.id,
        asked=state is not None,
        suggestions=out,
        mode=_mode_of(session, timeline, script),
        storyboard_approved=storyboard_approved(session.get(Concept, script.concept_id)),
        script_approved=script_approved(timeline),
        copy_timeline_id=uuid.UUID(raw) if raw else None,
        invalidated_renders=invalidated or [],
    )


@router.get("/timelines/{timeline_id}/ai-suggestions", response_model=Suggestions3dOut)
def get_3d_suggestions(timeline_id: uuid.UUID, factory: FactoryDep) -> Suggestions3dOut:
    """What was proposed for this video so far (nothing is asked here)."""
    with factory() as session:
        timeline = session.get(Timeline, timeline_id)
        if timeline is None:
            raise not_found("bản nháp")
        return _view(session, timeline)


# ---------------------------------------------------------------------- script approved


@router.post("/timelines/{timeline_id}/script-approved", response_model=Suggestions3dOut)
def approve_script(
    timeline_id: uuid.UUID, factory: FactoryDep, audit: AuditDep, who: PrincipalDep
) -> Suggestions3dOut:
    """The owner approves this script (its text and scenes), which lets 3D be proposed for it
    before any render is approved. The mark (`script_approved`: who, when) lives in the
    timeline's own `validation_report`, because a script is one timeline: a redo or a revision
    is another timeline and starts unapproved. Done once: asking again changes nothing and writes
    no second event. 409 while the script still has something to settle (not valid)."""
    with factory() as session:
        timeline = session.get(Timeline, timeline_id)
        if timeline is None:
            raise not_found("bản nháp")
        script = session.get(Script, timeline.script_id)
        assert script is not None
        if script_approved(timeline):
            return _view(session, timeline)
        if timeline.validation_status is not TimelineValidationStatus.VALID:
            raise conflict(
                "script_not_ready",
                "Kịch bản còn mục cần xem hoặc chưa kiểm xong nên chưa duyệt được.",
            )
        report = dict(timeline.validation_report or {})
        report[SCRIPT_APPROVED_KEY] = {"by": who.display_name, "at": utcnow().isoformat()}
        timeline.validation_report = report
        record_feedback_event(
            session,
            FeedbackEventIn(
                source="editor",
                kind="ai_suggestion",  # the nearest kind: it is what lets 3D suggestions begin
                concept_id=script.concept_id,
                timeline_id=timeline_id,
                target_ref=SCRIPT_APPROVED_KEY,
                verdict="approve",
                before={"script_approved": False},
                after={"script_approved": True},
            ),
            who,
        )
        audit.record(
            who,
            action="timeline.script_approved",
            subject_type="timeline",
            subject_id=timeline_id,
            details={"script_id": str(timeline.script_id)},
            session=session,
        )
        session.commit()
        session.refresh(timeline)
        return _view(session, timeline)


# ---------------------------------------------------------------------- asking


@router.post("/timelines/{timeline_id}/ai-suggestions", response_model=Suggestions3dOut)
def ask_3d_suggestions(  # noqa: PLR0913
    timeline_id: uuid.UUID,
    factory: FactoryDep,
    settings: SettingsDep,
    audit: AuditDep,
    who: PrincipalDep,
    provider: AiProviderDep,
    refresh: bool = False,
) -> Suggestions3dOut:
    """Ask the AI where 3D would suit this approved video (one call; at most three proposals).
    Asked once: a second call returns the stored ones, unless `refresh` asks again and none was
    decided yet. 409: not approved, 3D switched off, or `refresh` over decided proposals."""
    with factory() as session:
        timeline, _script, mode = _ready(session, timeline_id)
        state = _state(timeline)
        if state is not None and not refresh:
            return _view(session, timeline)
        if state is not None and any(i.get("status", NEW) != NEW for i in state["items"]):
            raise conflict(
                "suggestions_decided", "Đã có gợi ý được chọn Dùng hoặc Bỏ qua nên không hỏi lại."
            )
        if not settings.render_threejs:
            raise conflict("threejs_off", "Hiệu ứng 3D chưa được bật trên máy này.")
        clips = _clips(timeline)
        facts = _facts(session, settings, clips)
        windows = _text_windows(settings, timeline)
    try:
        found = suggest_3d(
            provider,
            clips,
            facts,
            fps=settings.render_fps,
            dissolve_ms=settings.render_dissolve_ms,
            long_dissolve_ms=settings.render_long_dissolve_ms,
            text_windows=windows,
        )
    except ProviderWait as exc:
        raise ApiError(
            503, "ai_busy", "Công cụ AI đang bận hoặc hết lượt. Hãy thử lại sau ít phút."
        ) from exc
    except ProviderMissing as exc:
        raise ApiError(
            503, "ai_missing", "Chưa dùng được công cụ AI trên máy này. Hãy kiểm tra mục Cài đặt."
        ) from exc
    except (ProviderRetryable, ProviderTerminal) as exc:
        raise ApiError(502, "ai_failed", "Công cụ AI chưa trả lời được. Hãy thử lại sau.") from exc
    with factory() as session:
        timeline, _script, mode = _ready(session, timeline_id)
        state = _state(timeline)
        if state is not None and not refresh:  # someone asked at the same time: theirs stands
            return _view(session, timeline)
        report = dict(timeline.validation_report or {})
        report[STATE_KEY] = {
            "version": SUGGEST_3D_VERSION,
            "asked_at": utcnow().isoformat(),
            "provider": provider.provider,
            "model": provider.model,
            "items": [
                {"clip_index": s.clip_index, "effect": s.effect, "reason": s.reason, "status": NEW}
                for s in found
            ],
            "copy_timeline_id": None if state is None else state.get("copy_timeline_id"),
        }
        timeline.validation_report = report  # the video itself (`data`) is not touched
        audit.record(
            who,
            action="timeline.ai_suggestions",
            subject_type="timeline",
            subject_id=timeline_id,
            details={"proposals": len(found), "provider": provider.provider},
            session=session,
        )
        session.commit()
        session.refresh(timeline)
        return _view(session, timeline)


# ---------------------------------------------------------------------- deciding


def _retimed(
    session: Session, settings: Any, data: dict[str, Any], report: Mapping[str, Any] | None
) -> tuple[dict[str, Any], list[str]]:
    """`data` with the texts fitted to the scene changes its clips now have (a 3D transition
    makes a longer change than the join it replaces): a text that would come up inside one comes
    up after it, as the house rules do (planning/text_timing.py, K2fix-textedge). Only a text
    that moves is rewritten; data that does not read is returned as it is. Also the codes of what
    the rule did or only warned about (a person's own text), for the video's `house_fixes`."""
    tracks = data.get("tracks")
    if not isinstance(tracks, dict):
        return data, []
    raw = [dict(t) for t in tracks.get("text") or []]
    try:
        # the schema check of a clip needs the planning context; the timing only reads the fields
        clips = [VideoClip.model_construct(**c) for c in tracks.get("video") or []]
        texts = [TextOverlay.model_validate(t) for t in raw]
    except ValidationError:
        return data, []
    pillar = data.get("pillar")
    fmt = resolve_format(format_of(report, pillar), pillar)
    fitted, fixes = retime_texts(
        clips,
        texts,
        fmt,
        animated_scenes=animated_scene_ids(session, [c.scene_id for c in clips]),
        end_card=data.get("end_card") is True,
        dissolve_ms=settings.render_dissolve_ms,
        long_dissolve_ms=settings.render_long_dissolve_ms,
        fps=settings.render_fps,
    )
    if fitted == texts:
        return data, fixes
    for index, (old, new) in enumerate(zip(texts, fitted, strict=True)):
        if new != old:
            raw[index] = new.model_dump(mode="json")
    return {**data, "tracks": {**tracks, "text": raw}}, fixes


def _data_with(
    session: Session, settings: Any, source: Timeline, items: list[dict[str, Any]]
) -> tuple[dict[str, Any], list[str]]:
    """The approved script's data with every accepted proposal written on its clip."""
    data: dict[str, Any] = copy.deepcopy(dict(source.data))
    clips: list[dict[str, Any]] = _clips(source)
    for item in items:
        if item.get("status") == USED:
            clips = apply_suggestion(clips, Suggestion3d(**_fields(item)))
    tracks = dict(data.get("tracks") or {})
    tracks["video"] = clips
    data["tracks"] = tracks
    return _retimed(session, settings, data, source.validation_report)


def _fields(item: dict[str, Any]) -> dict[str, Any]:
    return {"clip_index": item["clip_index"], "effect": item["effect"], "reason": item["reason"]}


def _working_copy(session: Session, state: dict[str, Any]) -> Timeline | None:
    """The draft that carries the accepted effects, while no render was made of it."""
    raw = state.get("copy_timeline_id")
    if not raw:
        return None
    existing = session.get(Timeline, uuid.UUID(raw))
    if existing is None or existing.archived_at is not None:
        return None
    rendered = session.scalars(
        select(RenderJob.id).where(RenderJob.timeline_id == existing.id).limit(1)
    ).first()
    return None if rendered is not None else existing


def _copy_report(source: Timeline, now: datetime) -> dict[str, Any]:
    report = {k: v for k, v in (source.validation_report or {}).items() if k not in _NOT_COPIED}
    report["copied_from_timeline_id"] = str(source.id)
    report["timeline_edited_at"] = now.isoformat()
    return report


@router.post(
    "/timelines/{timeline_id}/ai-suggestions/{index}/accept", response_model=Suggestions3dOut
)
def accept_3d_suggestion(  # noqa: PLR0913
    timeline_id: uuid.UUID,
    index: int,
    factory: FactoryDep,
    audit: AuditDep,
    who: PrincipalDep,
    settings: SettingsDep,
) -> Suggestions3dOut:
    """Dùng: write the effect on a copy of the approved video (a new draft to render and approve
    again) and keep the decision as one `ai_suggestion` event."""
    return _decide(factory, audit, who, timeline_id, index, accept=True, settings=settings)


@router.post(
    "/timelines/{timeline_id}/ai-suggestions/{index}/reject", response_model=Suggestions3dOut
)
def reject_3d_suggestion(  # noqa: PLR0913
    timeline_id: uuid.UUID,
    index: int,
    factory: FactoryDep,
    audit: AuditDep,
    who: PrincipalDep,
    settings: SettingsDep,
) -> Suggestions3dOut:
    """Bỏ qua: only the decision is kept (one `ai_suggestion` event); the video is not changed."""
    return _decide(factory, audit, who, timeline_id, index, accept=False, settings=settings)


def _decide(  # noqa: PLR0913, PLR0915
    factory: Any,
    audit: Any,
    who: Any,
    timeline_id: uuid.UUID,
    index: int,
    *,
    accept: bool,
    settings: Any,
) -> Suggestions3dOut:
    with factory() as session:
        source, script, mode = _ready(session, timeline_id)
        state = _state(source)
        if state is None or not 0 <= index < len(state["items"]):
            raise not_found("gợi ý hiệu ứng 3D này")
        state = copy.deepcopy(state)
        items: list[dict[str, Any]] = state["items"]
        item = items[index]
        was = item.get("status", NEW)
        verdict: Literal["hop", "bo"] = "hop" if accept else "bo"
        if was == verdict:  # the same decision again: nothing new to keep
            return _view(session, source)
        if accept:
            _recheck(session, source, items, index, settings)
        item["status"] = verdict
        now = utcnow()
        made: Timeline | None = None
        invalidated: list[str] = []
        timing: list[str] | None = None  # the text-timing codes of the video that was written
        if mode == "copy":
            made, timing = _on_copy(
                session, settings, source, state, items, accept=accept, was=was, now=now
            )
            if made is not None:
                state["copy_timeline_id"] = str(made.id)
        elif accept or was == USED:  # in place: the video is still being edited
            invalidated, timing = _in_place(session, settings, source, item, accept=accept, now=now)
        report = dict(source.validation_report or {})
        if mode == "in_place" and (accept or was == USED):
            report.pop("render_validation", None)
            report["timeline_edited_at"] = now.isoformat()
            if timing is not None:
                report = with_timing_fixes(report, timing)
        report[STATE_KEY] = state
        source.validation_report = report
        clip = _clips(source)[item["clip_index"]]
        shown = {"kind": kind_of(item["effect"]), "effect": item["effect"]}
        record_feedback_event(
            session,
            FeedbackEventIn(
                source="editor",
                kind="ai_suggestion",
                concept_id=script.concept_id,
                timeline_id=source.id,
                clip_index=item["clip_index"],
                at_ms=clip.get("timeline_in_ms"),
                scene_ref=str(clip.get("scene_id"))[:64],
                target_ref=f"suggestion3d:{index}",
                verdict=verdict,
                before={"used": was == USED, **shown},
                after={"used": accept, **shown},
                result_timeline_id=made.id if accept and made is not None else None,
            ),
            who,
        )
        audit.record(
            who,
            action="timeline.ai_suggestion.accept" if accept else "timeline.ai_suggestion.reject",
            subject_type="timeline",
            subject_id=timeline_id,
            details={
                "index": index,
                "effect": item["effect"],
                "mode": mode,
                "copy_timeline_id": None if made is None else str(made.id),
                "invalidated_renders": invalidated,
                "text_timing_fixes": timing or [],
            },
            session=session,
        )
        session.commit()
        session.refresh(source)
        return _view(session, source, invalidated)


def _on_copy(  # noqa: PLR0913
    session: Session,
    settings: Any,
    source: Timeline,
    state: dict[str, Any],
    items: list[dict[str, Any]],
    *,
    accept: bool,
    was: str,
    now: datetime,
) -> tuple[Timeline | None, list[str] | None]:
    """The approved video is not touched: the effect goes on the draft that carries the accepted
    ones (a new copy of it, or the earlier copy while no render was made of it). Also the
    text-timing codes written to the copy (None: nothing was written)."""
    made = _working_copy(session, state)
    timing: list[str] | None = None
    if accept and made is None:
        data, timing = _data_with(session, settings, source, items)
        made = Timeline(
            script_id=source.script_id,
            schema_version=source.schema_version,
            data=data,
            validation_status=source.validation_status,
            validation_report=with_timing_fixes(_copy_report(source, now), timing),
        )
        session.add(made)
        session.flush()
    elif made is not None and (accept or was == USED):  # Dùng more, or a Bỏ qua after a Dùng
        made.data, timing = _data_with(session, settings, source, items)
        made.validation_report = with_timing_fixes(
            {**(made.validation_report or {}), "timeline_edited_at": now.isoformat()}, timing
        )
    return made, timing


def _in_place(  # noqa: PLR0913
    session: Session,
    settings: Any,
    timeline: Timeline,
    item: dict[str, Any],
    *,
    accept: bool,
    now: datetime,
) -> tuple[list[str], list[str] | None]:
    """Write (or, after a Dùng, take off) the effect on the video itself, as every other edit of
    a script not yet approved does: renders of the old version are put back to "revision
    requested" (the ids are returned) and the stored render check is dropped. Also the
    text-timing codes of the written video (None: its texts were not read again; the caller
    stores them in the report)."""
    suggestion = Suggestion3d(**_fields(item))
    clips = _clips(timeline)
    clips = apply_suggestion(clips, suggestion) if accept else remove_suggestion(clips, suggestion)
    data: dict[str, Any] = copy.deepcopy(dict(timeline.data))
    tracks = dict(data.get("tracks") or {})
    tracks["video"] = clips
    data["tracks"] = tracks
    timing: list[str] | None = None
    if accept:
        data, timing = _retimed(session, settings, data, timeline.validation_report)
    timeline.data = data
    return _invalidate_renders(session, timeline.id), timing


def _recheck(
    session: Session,
    source: Timeline,
    items: list[dict[str, Any]],
    index: int,
    settings: Any,
) -> None:
    """The proposal against the library as it is now and the video with the other accepted ones on
    it (409 when it no longer fits, or when 3D was switched off since it was asked: the render
    would leave every 3D effect out)."""
    if not settings.render_threejs:
        raise conflict(
            "threejs_off",
            "Hiệu ứng 3D đang tắt trên máy này nên chưa dùng được gợi ý này. "
            "Hãy bật lại hiệu ứng 3D trong Cài đặt rồi bấm Dùng.",
        )
    others = [i for n, i in enumerate(items) if n != index]
    clips = _clips(source)
    for other in others:
        if other.get("status") == USED:
            clips = apply_suggestion(clips, Suggestion3d(**_fields(other)))
    item = items[index]
    why = refusal(
        item["effect"],
        item["clip_index"],
        clips,
        _facts(session, settings, clips),
        fps=settings.render_fps,
        dissolve_ms=settings.render_dissolve_ms,
        long_dissolve_ms=settings.render_long_dissolve_ms,
        text_windows=_text_windows(settings, source),
    )
    if why is not None:
        raise conflict("suggestion_not_possible", "Gợi ý này không còn dùng được cho video này.")
