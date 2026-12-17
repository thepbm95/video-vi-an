"""The storyboard of an idea (phase B, S4): read it, review it shot by shot, send it back to the AI,
ask for one late, approve it. The timeline is planned only after the approval.

A storyboard lives in `Concept.data` (`storyboard`, `storyboard_review`, `storyboard_approved`,
`coverage`) and the idea is `shortlisted` while it waits for staff. Every review and approval is
also written as a feedback event in the same transaction as the change it describes.
"""

import copy
import uuid
from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Path
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator
from sqlalchemy import literal_column, select, update
from sqlalchemy.orm import Session

from vian_studio.api.dependencies import AuditDep, FactoryDep, PrincipalDep
from vian_studio.api.errors import ApiError, conflict, not_found
from vian_studio.api.media import media_url
from vian_studio.api.queueing import queue_job
from vian_studio.api.schemas import JobOut
from vian_studio.domain.enums import ConceptStatus, ContentPillar, JobKind, JobStatus
from vian_studio.feedback_events.schemas import FeedbackEventIn
from vian_studio.feedback_events.service import record_feedback_event
from vian_studio.models import Concept, FeedbackEvent, Job, Scene
from vian_studio.models.base import utcnow
from vian_studio.planning.animated_attach import apply_to_board
from vian_studio.planning.formats import format_of
from vian_studio.planning.schemas import (
    MAX_STORYBOARD_SHOTS,
    StoryboardDraft,
    split_concept_data,
)
from vian_studio.sources.frame_text import HEAVY_TEXT_NOTICE

router = APIRouter(tags=["storyboard"])

REVIEW_KEY = "storyboard_review"
APPROVED_KEY = "storyboard_approved"
MAX_NOTE_CHARS = 1000
_DISH_FLAG = "dish_unverified:"
_HEAVY_TEXT_FLAG = "heavy_text:"
REVISE_IDEA_KIND = "revise_idea"  # the dedupe key prefix of an idea rewrite


# ---------------------------------------------------------------------------------- bodies


class ShotReviewIn(BaseModel):
    """ "Hợp" (keep) or "Đổi" (change) for one shot, with the reason chips and a typed note."""

    model_config = ConfigDict(extra="forbid")

    index: Annotated[int, Field(ge=0, lt=MAX_STORYBOARD_SHOTS)]
    verdict: Literal["hop", "doi"]
    reason_codes: Annotated[
        list[Annotated[str, Field(min_length=1, max_length=64)]], Field(max_length=20)
    ] = []
    note: Annotated[str, Field(max_length=MAX_NOTE_CHARS)] | None = None


class StoryboardReviewIn(BaseModel):
    """The whole review: it replaces the one stored. A shot left out has no mark."""

    model_config = ConfigDict(extra="forbid")

    shots: Annotated[list[ShotReviewIn], Field(max_length=MAX_STORYBOARD_SHOTS)] = []
    note: Annotated[str, Field(max_length=MAX_NOTE_CHARS)] | None = None

    @model_validator(mode="after")
    def _once_each(self) -> "StoryboardReviewIn":
        indexes = [item.index for item in self.shots]
        if len(set(indexes)) != len(indexes):
            raise ValueError("Mỗi cảnh chỉ được đánh dấu một lần.")
        return self


class SuggestionUseIn(BaseModel):
    """Staff's decision on one 3D / Flow suggestion: `true` = "Dùng", `false` = "Bỏ qua" (or
    "Hoàn tác"). Using a Flow suggestion only marks the intent."""

    model_config = ConfigDict(extra="forbid")

    used: bool


class ReviseIdeaIn(BaseModel):
    """Staff's note for the AI to rewrite an idea that has no storyboard yet."""

    model_config = ConfigDict(extra="forbid")

    note: Annotated[str, Field(max_length=MAX_NOTE_CHARS)]

    @field_validator("note")
    @classmethod
    def _filled(cls, value: str) -> str:
        text = value.strip()
        if not text:
            raise ValueError("Hãy viết góp ý để AI sửa lại ý tưởng.")
        return text


class ShotReviewOut(BaseModel):
    index: int
    verdict: Literal["hop", "doi"]
    reason_codes: list[str] = []
    note: str | None = None


class StoryboardReviewOut(BaseModel):
    shots: list[ShotReviewOut] = []
    note: str | None = None
    by: str | None = None
    at: datetime | None = None


class ShotSuggestionOut(BaseModel):
    """A 3D effect or a new Flow scene the AI suggests; it is never used until staff take it."""

    kind: str
    value: str
    reason: str
    used: bool = False


class StoryboardShotOut(BaseModel):
    index: int
    role: str
    source: Literal["library", "pending"]
    scene_id: str | None = None
    keyframe_n: int | None = None
    keyframe_url: str | None = None
    content: str
    on_screen_text: str | None = None
    look: str | None = None
    effect: str | None = None
    transition: str | None = None
    duration_ms: int
    suggestions: list[ShotSuggestionOut] = []
    # Plain Vietnamese: what staff should check before approving (a dish the scene cannot name).
    warnings: list[str] = []


class VisualPlanOut(BaseModel):
    font_pack: str | None = None
    text_look: str | None = None
    accent: str | None = None


class CoveredShotOut(BaseModel):
    shot_index: int
    description: str
    shot_query: str
    scene_id: str
    score: float
    status: Literal["covered", "covered_with_notice"] = "covered"
    notice: str | None = None


class MissingShotOut(BaseModel):
    shot_index: int
    description: str
    shot_query: str
    # A code (planning/coverage.py REASON_*): the web turns it into a sentence.
    reason: str
    best_score: float | None = None
    best_scene_id: str | None = None
    best_keyframe_url: str | None = None


CoverageAction = Literal["upload", "animated", "flow", "edit_idea"]


class CoverageOfferOut(BaseModel):
    """One of the four ways to answer a missing shot, in words staff read. Never an AI filling
    the gap: a clip is shot, made as an animation or by Flow and imported, or the idea changes."""

    action: CoverageAction
    label: str
    note: str
    # Flow costs turns of the account: it runs only after staff agree (`confirm_cost`).
    needs_confirm: bool = False


class CoverageChoiceOut(BaseModel):
    """The way staff picked for the missing shots; kept while shots are still missing."""

    action: CoverageAction
    by: str | None = None
    at: datetime | None = None
    shots: list[int] = []
    cost_confirmed: bool = False


class StoryboardCoverageOut(BaseModel):
    """What the library covers of the storyboard (`Concept.data["coverage"]`), as stored, plus
    what staff can do about missing shots (`offers`, only while some are missing)."""

    ok: bool
    covered: list[CoveredShotOut] = []
    missing: list[MissingShotOut] = []
    # Dishes the owner typed that the verified menu lacks: a question for the owner, not a gap.
    unverified_dishes: list[str] = []
    choice: CoverageChoiceOut | None = None
    offers: list[CoverageOfferOut] = []


COVERAGE_OFFERS: tuple[CoverageOfferOut, ...] = (
    CoverageOfferOut(
        action="upload",
        label="Bổ sung clip",
        note="Quay hoặc tải thêm clip cho các cảnh thiếu, rồi kiểm kho lại.",
    ),
    CoverageOfferOut(
        action="animated",
        label="Dùng cảnh hoạt hoạ",
        note="Miễn phí: tạo clip hoạt hoạ cho từng cảnh thiếu, nhập thành clip nguồn mới rồi "
        "kiểm kho lại.",
    ),
    CoverageOfferOut(
        action="flow",
        label="Tạo bằng AI Flow",
        note="Tốn lượt: chỉ chạy khi bạn đồng ý dùng lượt; kết quả nhập thành clip nguồn mới "
        "rồi kiểm kho lại.",
        needs_confirm=True,
    ),
    CoverageOfferOut(
        action="edit_idea",
        label="Sửa ý tưởng",
        note="Bỏ hoặc đổi các cảnh thiếu trong ý tưởng, rồi kiểm kho lại.",
    ),
)


class StoryboardOut(BaseModel):
    concept_id: uuid.UUID
    status: ConceptStatus
    pillar: ContentPillar
    format: str | None = None
    concept_summary: str
    summary: str
    visual_plan: VisualPlanOut | None = None
    shots: list[StoryboardShotOut]
    duration_ms: int
    review: StoryboardReviewOut | None = None
    coverage: StoryboardCoverageOut | None = None
    approved: bool = False
    approved_at: datetime | None = None
    # Why "OK, chuyển sang biên tập" is locked (Vietnamese), None when the board can be approved.
    approve_blocked: str | None = None


# ---------------------------------------------------------------------------------- reading


def _keyframe_counts(session: Session, scene_ids: list[str]) -> dict[str, int]:
    keys: list[uuid.UUID] = []
    for raw in scene_ids:
        try:
            keys.append(uuid.UUID(raw))
        except ValueError:
            continue
    if not keys:
        return {}
    rows = session.execute(select(Scene.id, Scene.keyframes).where(Scene.id.in_(keys)))
    return {str(scene_id): len(frames or []) for scene_id, frames in rows}


def _keyframe(
    scene_id: str | None, wanted: int | None, counts: dict[str, int]
) -> tuple[int | None, str | None]:
    """The keyframe shown for a shot: the one the board names, else the middle one (what the
    planner keeps too). None when the scene has no keyframe at all."""
    count = counts.get(scene_id or "", 0)
    if scene_id is None or count < 1:
        return None, None
    chosen = wanted if wanted is not None and 1 <= wanted <= count else (count + 1) // 2
    return chosen, media_url("keyframe", scene_id, chosen)


def storyboard_cards(
    session: Session, concepts: list[Concept]
) -> dict[uuid.UUID, tuple[str | None, int, float]]:
    """Per idea that has a storyboard: (cover picture, number of shots, seconds). The cover is the
    picture of the first shot that has a scene."""
    boards: dict[uuid.UUID, list[dict[str, Any]]] = {}
    for concept in concepts:
        board = (concept.data or {}).get("storyboard")
        shots = board.get("shots") if isinstance(board, dict) else None
        if isinstance(shots, list) and shots:
            boards[concept.id] = [shot for shot in shots if isinstance(shot, dict)]
    covers = {
        concept_id: next((shot for shot in shots if shot.get("scene_id")), None)
        for concept_id, shots in boards.items()
    }
    counts = _keyframe_counts(
        session, [str(shot["scene_id"]) for shot in covers.values() if shot is not None]
    )
    cards: dict[uuid.UUID, tuple[str | None, int, float]] = {}
    for concept_id, shots in boards.items():
        cover = covers[concept_id]
        url = (
            _keyframe(str(cover["scene_id"]), _int(cover.get("keyframe_n")), counts)[1]
            if cover is not None
            else None
        )
        total = sum(_int(shot.get("duration_ms")) or 0 for shot in shots)
        cards[concept_id] = (url, len(shots), round(total / 1000, 1))
    return cards


def _int(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _warnings(board: StoryboardDraft) -> dict[int, list[str]]:
    """The dish names the planner could not verify and heavy burned-in text notices, by shot."""
    found: dict[int, list[str]] = {}
    for note in board.trimmed:
        if note.startswith(_DISH_FLAG):
            _, shot, name = note.split(":", 2) if note.count(":") >= 2 else ("", "", "")
            try:
                index = int(shot.removeprefix("shot_"))
            except ValueError:
                continue
            message = (
                f"Tên món “{name}” chưa được xác minh cho cảnh này: hãy kiểm lại trước khi duyệt."
            )
        elif note.startswith(_HEAVY_TEXT_FLAG):
            shot = note.removeprefix(_HEAVY_TEXT_FLAG)
            try:
                index = int(shot.removeprefix("shot_"))
            except ValueError:
                continue
            message = HEAVY_TEXT_NOTICE
        else:
            continue
        items = found.setdefault(index, [])
        if message not in items:
            items.append(message)
    return found


def _parse_board(concept: Concept) -> StoryboardDraft | None:
    _, extras = split_concept_data(concept.data)
    raw = extras.get("storyboard")
    if raw is None:
        return None
    try:
        return StoryboardDraft.model_validate(raw)
    except ValidationError as exc:
        raise conflict(
            "storyboard_unreadable",
            "Bảng phân cảnh đã lưu không đọc được. Hãy lập lại bảng phân cảnh cho ý tưởng này.",
        ) from exc


def coverage_view(extras: dict[str, Any]) -> StoryboardCoverageOut | None:
    """The stored coverage with the offers for it (none once the library covers every shot)."""
    raw = extras.get("coverage")
    if not isinstance(raw, dict):
        return None
    try:
        coverage = StoryboardCoverageOut.model_validate(raw)
    except ValidationError:
        return None
    if coverage.ok:
        return coverage
    return coverage.model_copy(update={"offers": list(COVERAGE_OFFERS)})


def coverage_summary(data: Any) -> tuple[bool | None, int | None]:
    """(is the library complete, shots missing) of an idea; (None, None) when never checked."""
    raw = data.get("coverage") if isinstance(data, dict) else None
    if not isinstance(raw, dict) or not isinstance(raw.get("ok"), bool):
        return None, None
    missing = raw.get("missing")
    return raw["ok"], len(missing) if isinstance(missing, list) else 0


def _coverage(extras: dict[str, Any]) -> StoryboardCoverageOut | None:
    return coverage_view(extras)


def _review(extras: dict[str, Any]) -> StoryboardReviewOut | None:
    raw = extras.get(REVIEW_KEY)
    if not isinstance(raw, dict):
        return None
    try:
        return StoryboardReviewOut.model_validate(raw)
    except ValidationError:
        return None


def _approve_block(
    concept: Concept,
    board: StoryboardDraft,
    review: StoryboardReviewOut | None,
    coverage: StoryboardCoverageOut | None,
) -> ApiError | None:
    """Why this storyboard cannot be approved yet, or None."""
    if concept.status is not ConceptStatus.SHORTLISTED:
        return conflict(
            "concept_not_shortlisted",
            "Ý tưởng không còn ở bước duyệt bảng phân cảnh "
            f"(đang ở trạng thái {concept.status.value}).",
        )
    pending = sum(1 for shot in board.shots if shot.source == "pending")
    missing = len(coverage.missing) if coverage is not None and not coverage.ok else 0
    if pending or missing:
        return conflict(
            "storyboard_missing_scenes",
            f"Kho clip còn thiếu {max(pending, missing)} cảnh của bảng này: cần quay hoặc nhập "
            "thêm clip rồi mới duyệt được.",
        )
    if review is not None and any(item.verdict == "doi" for item in review.shots):
        return conflict(
            "storyboard_marked_change",
            "Còn cảnh đang đánh dấu Đổi: gửi AI chỉnh lại, hoặc đổi dấu thành Hợp, rồi mới duyệt.",
        )
    return None


def _view(session: Session, concept: Concept, board: StoryboardDraft) -> StoryboardOut:
    _, extras = split_concept_data(concept.data)
    scene_ids = [shot.scene_id for shot in board.shots if shot.scene_id]
    counts = _keyframe_counts(session, scene_ids)
    warnings = _warnings(board)
    shots: list[StoryboardShotOut] = []
    for index, shot in enumerate(board.shots):
        frame, url = _keyframe(shot.scene_id, shot.keyframe_n, counts)
        shots.append(
            StoryboardShotOut(
                index=index,
                role=shot.role,
                source=shot.source,
                scene_id=shot.scene_id,
                keyframe_n=frame,
                keyframe_url=url,
                content=shot.content,
                on_screen_text=shot.on_screen_text,
                look=shot.look,
                effect=shot.effect,
                transition=shot.transition,
                duration_ms=shot.duration_ms,
                suggestions=[
                    ShotSuggestionOut(
                        kind=item.kind, value=item.value, reason=item.reason, used=item.used
                    )
                    for item in shot.suggestions
                ],
                warnings=warnings.get(index, []),
            )
        )
    review = _review(extras)
    coverage = _coverage(extras)
    approved = extras.get(APPROVED_KEY)
    approved = approved if isinstance(approved, dict) else {}
    blocked = _approve_block(concept, board, review, coverage)
    plan = board.visual_plan
    return StoryboardOut(
        concept_id=concept.id,
        status=concept.status,
        pillar=concept.pillar,
        format=format_of(concept.data, concept.pillar.value),
        concept_summary=concept.summary,
        summary=board.summary,
        visual_plan=VisualPlanOut(**plan.model_dump()) if plan is not None else None,
        shots=shots,
        duration_ms=sum(shot.duration_ms for shot in board.shots),
        review=review,
        coverage=coverage,
        approved=bool(approved),
        approved_at=_when(approved.get("at")),
        approve_blocked=blocked.message if blocked is not None else None,
    )


def _when(raw: Any) -> datetime | None:
    try:
        return datetime.fromisoformat(str(raw)) if raw else None
    except ValueError:
        return None


def _load(session: Session, concept_id: uuid.UUID) -> tuple[Concept, StoryboardDraft | None]:
    concept = session.get(Concept, concept_id)
    if concept is None:
        raise not_found("ý tưởng")
    return concept, _parse_board(concept)


def _need_board(board: StoryboardDraft | None) -> StoryboardDraft:
    if board is None:
        raise conflict(
            "storyboard_missing",
            "Ý tưởng này chưa có bảng phân cảnh: hãy lập bảng phân cảnh trước.",
        )
    return board


def _busy(session: Session, concept_id: uuid.UUID, *, own: str | None = None) -> None:
    """The AI is already working on this idea (its storyboard, or its script): staff must wait.
    `own` is the kind of job the request itself queues: an active one is not a conflict (queueing
    again returns it)."""
    keys = [
        f"{kind}:{concept_id}"
        for kind in ("storyboard_only", "storyboard", "script", REVISE_IDEA_KIND)
        if kind != own
    ]
    active = session.scalars(
        select(Job.id)
        .where(
            Job.kind == JobKind.CONCEPT_GENERATE,
            Job.status.in_((JobStatus.QUEUED, JobStatus.RUNNING)),
            Job.dedupe_key.in_(keys),
        )
        .limit(1)
    ).first()
    if active is not None:
        raise conflict(
            "storyboard_busy",
            "AI đang làm việc với ý tưởng này: chờ xong (xem Tiến độ tác vụ) rồi hãy tiếp tục.",
        )


def _ready_for_staff(concept: Concept) -> None:
    if concept.status is not ConceptStatus.SHORTLISTED:
        raise conflict(
            "concept_not_shortlisted",
            "Ý tưởng không còn ở bước duyệt bảng phân cảnh "
            f"(đang ở trạng thái {concept.status.value}).",
        )


# ---------------------------------------------------------------------------------- routes


@router.get("/concepts/{concept_id}/storyboard", response_model=StoryboardOut)
def get_storyboard(concept_id: uuid.UUID, factory: FactoryDep) -> StoryboardOut:
    """The storyboard of an idea with the picture of every shot and what the library covers."""
    with factory() as session:
        concept, board = _load(session, concept_id)
        if board is None:
            raise not_found("bảng phân cảnh")
        return _view(session, concept, board)


def _shot_state(item: ShotReviewIn | ShotReviewOut) -> dict[str, Any]:
    """The part of a mark that counts as "changed": verdict, reason chips, note."""
    state: dict[str, Any] = {"verdict": item.verdict}
    if item.reason_codes:
        state["reason_codes"] = list(item.reason_codes)
    if item.note and item.note.strip():
        state["note"] = item.note.strip()
    return state


def _discard_pending(
    session: Session, concept_id: uuid.UUID, kind: str, shot_index: int | None
) -> None:
    """The earlier unsent mark of this shot (or the note) is no longer what staff want."""
    stmt = update(FeedbackEvent).where(
        FeedbackEvent.concept_id == concept_id,
        FeedbackEvent.source == "storyboard",
        FeedbackEvent.kind == kind,
        FeedbackEvent.status == "pending",
    )
    if shot_index is not None:
        stmt = stmt.where(FeedbackEvent.shot_index == shot_index)
    session.execute(stmt.values(status="discarded"))


@router.put("/concepts/{concept_id}/storyboard-review", response_model=StoryboardOut)
def put_storyboard_review(
    concept_id: uuid.UUID, body: StoryboardReviewIn, factory: FactoryDep, who: PrincipalDep
) -> StoryboardOut:
    """Save staff's marks (Hợp / Đổi, reason chips, a note per shot and a general note). Each
    changed mark is also a `shot_verdict` feedback event (the note a `storyboard_note`), written
    in the same transaction."""
    with factory() as session:
        concept, loaded = _load(session, concept_id)
        board = _need_board(loaded)
        _ready_for_staff(concept)
        _busy(session, concept_id)
        if any(item.index >= len(board.shots) for item in body.shots):
            raise ApiError(
                422,
                "shot_out_of_range",
                f"Bảng chỉ có {len(board.shots)} cảnh: không có cảnh bạn vừa đánh dấu.",
            )
        data = dict(concept.data or {})
        old = _review(split_concept_data(data)[1])
        before = {item.index: item for item in old.shots} if old is not None else {}
        now = {item.index: item for item in body.shots}
        for index in sorted(before.keys() | now.keys()):
            was = _shot_state(before[index]) if index in before else None
            is_now = _shot_state(now[index]) if index in now else None
            if was == is_now:
                continue
            _discard_pending(session, concept_id, "shot_verdict", index)
            if is_now is None:
                continue
            item = now[index]
            record_feedback_event(
                session,
                FeedbackEventIn(
                    source="storyboard",
                    kind="shot_verdict",
                    concept_id=concept_id,
                    shot_index=index,
                    scene_ref=board.shots[index].scene_id,
                    verdict=item.verdict,
                    reason_codes=list(item.reason_codes),
                    reason_text=item.note,
                    before=was,
                    after=is_now,
                    status="applied" if item.verdict == "hop" else "pending",
                ),
                who,
            )
        old_note = (old.note or "").strip() if old is not None else ""
        new_note = (body.note or "").strip()
        if old_note != new_note:
            _discard_pending(session, concept_id, "storyboard_note", None)
            if new_note:
                record_feedback_event(
                    session,
                    FeedbackEventIn(
                        source="storyboard",
                        kind="storyboard_note",
                        concept_id=concept_id,
                        reason_text=new_note,
                        before={"note": old_note} if old_note else None,
                        after={"note": new_note},
                        status="pending",
                    ),
                    who,
                )
        stored: dict[str, Any] = {}
        if now:
            stored["shots"] = [{"index": index, **_shot_state(now[index])} for index in sorted(now)]
        if new_note:
            stored["note"] = new_note
        if stored:
            stored |= {"by": who.display_name, "at": utcnow().isoformat()}
            data[REVIEW_KEY] = stored
        else:
            data.pop(REVIEW_KEY, None)
        concept.data = data
        session.commit()
        session.refresh(concept)
        return _view(session, concept, board)


@router.put(
    "/concepts/{concept_id}/storyboard/suggestions/{shot_index}/{suggestion_index}",
    response_model=StoryboardOut,
)
def put_suggestion_use(
    concept_id: uuid.UUID,
    shot_index: Annotated[int, Path(ge=0)],
    suggestion_index: Annotated[int, Path(ge=0)],
    body: SuggestionUseIn,
    factory: FactoryDep,
    who: PrincipalDep,
) -> StoryboardOut:
    """Keep staff's "Dùng" / "Bỏ qua" on a 3D or Flow suggestion of a shot (`used` in the stored
    board) and write it as an `ai_suggestion` feedback event (`hop` = used, `bo` = skipped, with
    the state before and after). The same decision again writes no second event. Using a Flow
    suggestion is only a mark of intent: no Flow package is made here (that is a separate route
    that asks for the cost to be confirmed)."""
    with factory() as session:
        concept, loaded = _load(session, concept_id)
        board = _need_board(loaded)
        _ready_for_staff(concept)
        _busy(session, concept_id)
        data = copy.deepcopy(dict(concept.data or {}))
        raw_shots = (data.get("storyboard") or {}).get("shots") or []
        if shot_index >= len(raw_shots):
            raise not_found("cảnh trong bảng phân cảnh")
        raw_items = raw_shots[shot_index].get("suggestions") or []
        if suggestion_index >= len(raw_items):
            raise not_found("gợi ý của cảnh này")
        item = raw_items[suggestion_index]
        was = bool(item.get("used"))
        state = {"kind": item.get("kind"), "value": item.get("value")}
        target = f"suggestion:shot{shot_index}:{suggestion_index}"
        verdict: Literal["hop", "bo"] = "hop" if body.used else "bo"
        last = session.scalars(
            select(FeedbackEvent.verdict)
            .where(
                FeedbackEvent.concept_id == concept_id,
                FeedbackEvent.kind == "ai_suggestion",
                FeedbackEvent.target_ref == target,
            )
            .order_by(
                FeedbackEvent.created_at.desc(),
                literal_column("feedback_events.rowid").desc(),
                FeedbackEvent.id.desc(),
            )
            .limit(1)
        ).first()
        if last != verdict:
            record_feedback_event(
                session,
                FeedbackEventIn(
                    source="storyboard",
                    kind="ai_suggestion",
                    concept_id=concept_id,
                    shot_index=shot_index,
                    scene_ref=board.shots[shot_index].scene_id,
                    target_ref=target,
                    verdict=verdict,
                    before={"used": was, **state},
                    after={"used": body.used, **state},
                ),
                who,
            )
        if body.used:
            item["used"] = True
        else:
            item.pop("used", None)  # stored compact: only a used suggestion carries the key
        if was != body.used:
            concept.data = data
        session.commit()
        session.refresh(concept)
        return _view(session, concept, _need_board(_parse_board(concept)))


@router.post("/concepts/{concept_id}/storyboard/revise", response_model=JobOut, status_code=202)
def revise_storyboard(
    concept_id: uuid.UUID, factory: FactoryDep, audit: AuditDep, who: PrincipalDep
) -> JobOut:
    """ "Gửi AI chỉnh ý tưởng": the AI redoes the storyboard (no timeline) from staff's marks. The
    unsent marks become one batch of feedback events."""
    with factory() as session:
        concept, loaded = _load(session, concept_id)
        board = _need_board(loaded)
        _ready_for_staff(concept)
        review = _review(split_concept_data(concept.data)[1])
        if review is None or not (
            (review.note or "").strip() or any(item.verdict == "doi" for item in review.shots)
        ):
            raise conflict(
                "nothing_to_revise",
                "Chưa có góp ý nào để gửi AI: hãy đánh dấu Đổi ở một cảnh hoặc viết góp ý chung.",
            )
        _busy(session, concept_id, own="storyboard_only")
    batch_id = uuid.uuid4()

    def send(session: Session) -> None:
        session.execute(
            update(FeedbackEvent)
            .where(
                FeedbackEvent.concept_id == concept_id,
                FeedbackEvent.source == "storyboard",
                FeedbackEvent.status == "pending",
            )
            .values(status="sent", batch_id=batch_id)
        )

    return queue_job(
        factory,
        audit,
        who,
        action="storyboard.revise",
        kind=JobKind.CONCEPT_GENERATE,
        payload={"concept_id": str(concept_id), "auto_script": False, "storyboard_only": True},
        dedupe_key=f"storyboard_only:{concept_id}",
        subject_type="concept",
        subject_id=concept_id,
        details={"concept_id": str(concept_id), "shots": len(board.shots)},
        inside=send,
    )


@router.post("/concepts/{concept_id}/storyboard", response_model=JobOut, status_code=202)
def create_storyboard(
    concept_id: uuid.UUID, factory: FactoryDep, audit: AuditDep, who: PrincipalDep
) -> JobOut:
    """Plan the storyboard of an idea that was proposed without one (one AI call, no timeline)."""
    with factory() as session:
        concept = session.get(Concept, concept_id)
        if concept is None:
            raise not_found("ý tưởng")
        if concept.status is not ConceptStatus.PROPOSED:
            raise conflict(
                "concept_not_proposed",
                f"Ý tưởng đang ở trạng thái {concept.status.value}: chỉ lập bảng phân cảnh được "
                "cho ý tưởng mới đề xuất.",
            )
        _busy(session, concept_id, own="storyboard")
    return queue_job(
        factory,
        audit,
        who,
        action="storyboard.create",
        kind=JobKind.CONCEPT_GENERATE,
        payload={"concept_id": str(concept_id), "auto_script": False},
        dedupe_key=f"storyboard:{concept_id}",
        subject_type="concept",
        subject_id=concept_id,
        details={"concept_id": str(concept_id)},
    )


@router.post("/concepts/{concept_id}/revise-idea", response_model=JobOut, status_code=202)
def revise_idea(
    concept_id: uuid.UUID,
    body: ReviseIdeaIn,
    factory: FactoryDep,
    audit: AuditDep,
    who: PrincipalDep,
) -> JobOut:
    """ "Sửa ý tưởng" before there is a storyboard (the library lacked scenes, or none was asked
    for yet): the AI rewrites THIS idea from staff's note (same idea, no new one; an idea the owner
    typed is completed again and its shots are looked for in the library again). The route only
    checks, writes the note as a feedback event (`sent`, closed by the job) and queues the job;
    the idea changes when the AI has answered."""
    batch_id = uuid.uuid4()
    with factory() as session:
        concept = session.get(Concept, concept_id)
        if concept is None:
            raise not_found("ý tưởng")
        extras = split_concept_data(concept.data)[1]
        if extras.get("storyboard") is not None:
            raise conflict(
                "storyboard_exists",
                "Ý tưởng này đã có bảng phân cảnh: hãy đánh dấu cảnh cần đổi rồi bấm Gửi AI chỉnh "
                "ý tưởng trên bảng.",
            )
        if concept.status is not ConceptStatus.PROPOSED:
            raise conflict(
                "concept_not_proposed",
                f"Ý tưởng đang ở trạng thái {concept.status.value}: chỉ sửa được ý tưởng mới "
                "đề xuất.",
            )
        _busy(session, concept_id)
        title = str(concept.summary or "").split("\n", 1)[0][:200]

    def note_it(session: Session) -> None:
        record_feedback_event(
            session,
            FeedbackEventIn(
                source="storyboard",
                kind="storyboard_note",
                concept_id=concept_id,
                target_ref="idea",
                reason_text=body.note,
                before={"idea": title} if title else None,
                status="sent",
                batch_id=batch_id,
            ),
            who,
        )

    return queue_job(
        factory,
        audit,
        who,
        action="concept.revise_idea",
        kind=JobKind.CONCEPT_GENERATE,
        payload={
            "concept_id": str(concept_id),
            "auto_script": False,
            "revise_idea": {"note": body.note, "batch_id": str(batch_id)},
        },
        dedupe_key=f"{REVISE_IDEA_KIND}:{concept_id}",
        subject_type="concept",
        subject_id=concept_id,
        details={"concept_id": str(concept_id)},
        inside=note_it,
    )


@router.post("/concepts/{concept_id}/approve", response_model=JobOut, status_code=202)
def approve_storyboard(
    concept_id: uuid.UUID, factory: FactoryDep, audit: AuditDep, who: PrincipalDep
) -> JobOut:
    """ "OK, chuyển sang biên tập": staff approve the storyboard and the script (timeline) is
    planned from it. One script job per idea: a second click gets the same job back."""
    with factory() as session:
        concept, loaded = _load(session, concept_id)
        _need_board(loaded)
        _busy(session, concept_id, own="script")
        if concept.status is ConceptStatus.SHORTLISTED and apply_to_board(session, concept):
            session.commit()  # a pending shot a scene was made for (K4-animcover)
        concept, loaded = _load(session, concept_id)
        board = _need_board(loaded)
        extras = split_concept_data(concept.data)[1]
        blocked = _approve_block(concept, board, _review(extras), _coverage(extras))
        if blocked is not None:
            raise blocked

    def mark(session: Session) -> None:
        row = session.get(Concept, concept_id)
        if row is None or (row.data or {}).get(APPROVED_KEY):
            return  # already approved (a second click, or a script that failed and is retried)
        row.data = {
            **(row.data or {}),
            APPROVED_KEY: {"by": who.display_name, "at": utcnow().isoformat()},
        }
        session.execute(
            update(FeedbackEvent)
            .where(
                FeedbackEvent.concept_id == concept_id,
                FeedbackEvent.source == "storyboard",
                FeedbackEvent.status == "pending",
            )
            .values(status="resolved")
        )
        record_feedback_event(
            session,
            FeedbackEventIn(
                source="storyboard",
                kind="storyboard_review",
                concept_id=concept_id,
                verdict="hop",
                before={"status": ConceptStatus.SHORTLISTED.value},
                after={"approved": True, "shots": len(board.shots)},
            ),
            who,
        )

    return queue_job(
        factory,
        audit,
        who,
        action="storyboard.approve",
        kind=JobKind.CONCEPT_GENERATE,
        payload={"concept_id": str(concept_id)},
        dedupe_key=f"script:{concept_id}",
        subject_type="concept",
        subject_id=concept_id,
        details={"concept_id": str(concept_id), "shots": len(board.shots)},
        inside=mark,
    )
