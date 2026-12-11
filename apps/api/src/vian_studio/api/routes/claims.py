"""Human review of the claims that block a draft (`planning/claim_review.py`)."""

import uuid
from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Body
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from vian_studio.api.audit import Actor
from vian_studio.api.dependencies import AuditDep, FactoryDep, PrincipalDep, ResolverDep
from vian_studio.api.errors import ApiError, conflict, not_found
from vian_studio.api.routes.planning import TimelineSummary, summarize
from vian_studio.domain.enums import ScriptStatus, TimelineValidationStatus
from vian_studio.feedback_events.schemas import FeedbackEventIn
from vian_studio.feedback_events.service import record_feedback_event
from vian_studio.models import RenderJob, Script, Timeline
from vian_studio.models.base import utcnow
from vian_studio.planning.claim_recheck import (
    current_approved_indices,
    current_blocking_indices,
    unverified_dish_claims,
)
from vian_studio.planning.claim_review import (
    APPROVALS_KEY,
    CONCEPT_REVIEW_KEY,
    claim_digest,
    concept_needs_review,
    stored_approvals,
)
from vian_studio.rendering.service import ACTIVE_RENDER_STATUSES

router = APIRouter(tags=["claims"])


class ClaimView(BaseModel):
    index: int
    text: str
    kind: str
    dish_name: str | None = None
    evidence: list[dict[str, str]]
    human_review: bool
    approved: bool
    blocking: bool
    approved_by: str | None = None
    approved_at: datetime | None = None
    approval_note: str | None = None
    # The deterministic check recorded when the draft was planned (status, codes).
    verdict: dict[str, Any] | None = None


class ApproveIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    note: str | None = Field(default=None, max_length=1000)


class EditIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str = Field(min_length=1, max_length=300)
    dish_name: str | None = Field(default=None, max_length=120)

    @field_validator("text")
    @classmethod
    def _text(cls, value: str) -> str:
        text = " ".join(value.split())
        if not text:
            raise ValueError("text must not be blank")
        return text

    @field_validator("dish_name")
    @classmethod
    def _dish(cls, value: str | None) -> str | None:
        return " ".join(value.split()) or None if value is not None else None


def _claims(timeline: Timeline) -> list[dict[str, Any]]:
    data = timeline.data if isinstance(timeline.data, dict) else {}
    return [dict(c) for c in data.get("claims") or [] if isinstance(c, dict)]


def _views(timeline: Timeline, stale: frozenset[int], approved: frozenset[int]) -> list[ClaimView]:
    """`stale`: dish claims today's approved menu no longer verifies. They block the render like
    a flagged claim, so they are shown as blocking (the UI offers approve/edit for those).
    `approved`: the approvals that still count (`current_approved_indices`)."""
    claims = _claims(timeline)
    report = timeline.validation_report or {}
    approvals = stored_approvals(report)
    raw_verdicts = report.get("claims")
    verdicts: list[Any] = raw_verdicts if isinstance(raw_verdicts, list) else []
    views: list[ClaimView] = []
    for index, claim in enumerate(claims):
        record = approvals.get(index) if index in approved else None
        at = record.get("at") if record else None
        views.append(
            ClaimView(
                index=index,
                text=str(claim.get("text", "")),
                kind=str(claim.get("kind", "")),
                dish_name=claim.get("dish_name"),
                evidence=[
                    {"kind": str(e.get("kind")), "ref": str(e.get("ref"))}
                    for e in claim.get("evidence") or []
                    if isinstance(e, dict)
                ],
                human_review=bool(claim.get("human_review")),
                approved=index in approved,
                blocking=(bool(claim.get("human_review")) or index in stale)
                and index not in approved,
                approved_by=record.get("by") if record else None,
                approved_at=datetime.fromisoformat(at) if isinstance(at, str) else None,
                approval_note=record.get("note") if record else None,
                verdict=verdicts[index] if index < len(verdicts) else None,
            )
        )
    return views


def _current_views(session: Session, resolver: ResolverDep, timeline: Timeline) -> list[ClaimView]:
    approved = current_approved_indices(session, _claims(timeline), timeline.validation_report)
    return _views(timeline, unverified_dish_claims(session, resolver, timeline), approved)


def _load(session: Session, timeline_id: uuid.UUID) -> Timeline:
    timeline = session.get(Timeline, timeline_id)
    if timeline is None:
        raise not_found("bản nháp")
    return timeline


def _check_editable(session: Session, timeline: Timeline) -> None:
    """Claims are frozen while a render of the draft is in flight, waiting for a decision or
    approved: whatever a person approves at the end must be what was rendered."""
    active = session.scalars(
        select(RenderJob.id).where(
            RenderJob.timeline_id == timeline.id, RenderJob.status.in_(ACTIVE_RENDER_STATUSES)
        )
    ).first()
    if active is not None:
        raise conflict(
            "timeline_frozen",
            "Bản nháp đang dựng, chờ duyệt hoặc đã duyệt; không thể sửa hay duyệt claim.",
        )


def _claim_at(timeline: Timeline, index: int) -> dict[str, Any]:
    claims = _claims(timeline)
    if not 0 <= index < len(claims):
        raise not_found("claim")
    return claims[index]


def _now_unverified(
    session: Session, resolver: ResolverDep, timeline: Timeline, index: int
) -> bool:
    """A dish claim that was fine when planned but today's menu no longer verifies it: a person
    may approve or fix it (the render is blocked by the validator otherwise)."""
    return index in unverified_dish_claims(session, resolver, timeline)


def _sync_status(session: Session, timeline: Timeline) -> None:
    """Keep the draft's review status truthful: held for review while anything blocks it (a
    flagged claim with no current approval, a concept nobody cleared), a normal valid draft
    once nothing does."""
    claims = _claims(timeline)
    report = timeline.validation_report or {}
    blocked = bool(current_blocking_indices(session, claims, report)) or concept_needs_review(
        report
    )
    script = session.get(Script, timeline.script_id)
    if blocked:
        if timeline.validation_status is TimelineValidationStatus.VALID:
            timeline.validation_status = TimelineValidationStatus.HUMAN_REVIEW
        if script is not None and script.status is ScriptStatus.DRAFT:
            script.status = ScriptStatus.HUMAN_REVIEW
        return
    if timeline.validation_status is TimelineValidationStatus.HUMAN_REVIEW:
        timeline.validation_status = TimelineValidationStatus.VALID
    if script is not None and script.status is ScriptStatus.HUMAN_REVIEW:
        script.status = ScriptStatus.DRAFT


def _record_claim_event(
    session: Session,
    who: Actor,
    timeline: Timeline,
    index: int,
    *,
    before: dict[str, Any] | None = None,
    after: dict[str, Any] | None = None,
    verdict: Literal["approve"] | None = None,
    reason_text: str | None = None,
    dish_name: bool = False,
) -> None:
    """A claim a person edited or approved, as a feedback event in the same transaction.
    `reason_codes ["dish_name"]` marks a decision about a dish name (a name-only edit, or the
    approval of a dish claim): the dish-name rule must not be learned from those as from wording."""
    script = session.get(Script, timeline.script_id)
    record_feedback_event(
        session,
        FeedbackEventIn(
            source="review",
            kind="claim_edit",
            concept_id=script.concept_id if script is not None else None,
            timeline_id=timeline.id,
            target_ref=f"claim:{index}",
            verdict=verdict,
            reason_codes=["dish_name"] if dish_name else [],
            reason_text=reason_text,
            before=before,
            after=after,
        ),
        who,
    )


@router.get("/timelines/{timeline_id}/claims", response_model=list[ClaimView])
def list_claims(
    timeline_id: uuid.UUID, factory: FactoryDep, resolver: ResolverDep
) -> list[ClaimView]:
    with factory() as session:
        return _current_views(session, resolver, _load(session, timeline_id))


@router.post("/timelines/{timeline_id}/claims/{index}/approve", response_model=list[ClaimView])
def approve_claim(
    timeline_id: uuid.UUID,
    index: int,
    factory: FactoryDep,
    audit: AuditDep,
    who: PrincipalDep,
    resolver: ResolverDep,
    body: Annotated[ApproveIn | None, Body()] = None,
) -> list[ClaimView]:
    """A person vouches for a flagged claim so the draft can render. Bound to the claim's
    current content; editing the claim cancels the approval."""
    note = body.note if body is not None else None
    with factory() as session:
        timeline = _load(session, timeline_id)
        _check_editable(session, timeline)
        claim = _claim_at(timeline, index)
        if not claim.get("human_review") and not _now_unverified(
            session, resolver, timeline, index
        ):
            raise conflict("claim_not_flagged", "Claim này không cần duyệt.")
        report = dict(timeline.validation_report or {})
        if index in current_approved_indices(session, _claims(timeline), report):
            return _current_views(session, resolver, timeline)  # already approved: idempotent
        approvals = {str(k): v for k, v in stored_approvals(report).items()}
        approvals[str(index)] = {
            "digest": claim_digest(claim),
            "by": str(who.user_id),
            "by_name": who.display_name,
            "at": utcnow().isoformat(),
            "note": (note or "").strip() or None,
        }
        timeline.validation_report = {**report, APPROVALS_KEY: approvals}
        _sync_status(session, timeline)
        _record_claim_event(
            session,
            who,
            timeline,
            index,
            verdict="approve",
            reason_text=note,
            after={
                key: claim[key]
                for key in ("text", "kind", "dish_name")
                if claim.get(key) is not None
            },
            dish_name=claim.get("kind") == "dish_name",
        )
        audit.record(
            who,
            "claim.approve",
            "timeline",
            timeline_id,
            {
                "index": index,
                "text": claim.get("text"),
                "kind": claim.get("kind"),
                "dish_name": claim.get("dish_name"),
                "note": note,
            },
            session=session,
        )
        session.commit()
        session.refresh(timeline)
        return _current_views(session, resolver, timeline)


@router.put("/timelines/{timeline_id}/claims/{index}", response_model=list[ClaimView])
def edit_claim(
    timeline_id: uuid.UUID,
    index: int,
    body: EditIn,
    factory: FactoryDep,
    audit: AuditDep,
    who: PrincipalDep,
    resolver: ResolverDep,
) -> list[ClaimView]:
    """Fix a claim's wording (and a dish claim's dish name). Cancels any approval of it; the
    claim stays flagged until a person approves the new wording."""
    with factory() as session:
        timeline = _load(session, timeline_id)
        _check_editable(session, timeline)
        claim = _claim_at(timeline, index)
        if not claim.get("human_review") and not _now_unverified(
            session, resolver, timeline, index
        ):
            raise conflict("claim_not_flagged", "Chỉ sửa được claim đang chờ duyệt.")
        if claim.get("kind") == "dish_name":
            if not body.dish_name:
                raise ApiError(422, "dish_name_required", "Claim món ăn cần có tên món.")
        elif body.dish_name:
            raise ApiError(422, "dish_name_not_allowed", "Claim này không mang tên món.")
        # A claim that only became unverified (menu changed) is flagged by its edit, so the new
        # wording needs a person's approval like any flagged claim.
        edited = {**claim, "text": body.text, "dish_name": body.dish_name, "human_review": True}
        data = dict(timeline.data)
        claims = _claims(timeline)
        claims[index] = edited
        data["claims"] = claims  # JSON columns are reassigned whole (not mutated in place)
        timeline.data = data
        report = dict(timeline.validation_report or {})
        approvals = {str(k): v for k, v in stored_approvals(report).items()}
        approvals.pop(str(index), None)
        timeline.validation_report = {**report, APPROVALS_KEY: approvals}
        _sync_status(session, timeline)
        changed = [
            key
            for key, new in (("text", body.text), ("dish_name", body.dish_name))
            if claim.get(key) != new
        ]
        if changed:  # an edit to the same words and name teaches nothing
            _record_claim_event(
                session,
                who,
                timeline,
                index,
                before={key: claim.get(key) for key in changed},
                after={key: edited[key] for key in changed},
                dish_name=changed == ["dish_name"],  # a name-only fix: the lessons keep it apart
            )
        audit.record(
            who,
            "claim.edit",
            "timeline",
            timeline_id,
            {
                "index": index,
                "old_text": claim.get("text"),
                "new_text": body.text,
                "old_dish_name": claim.get("dish_name"),
                "new_dish_name": body.dish_name,
            },
            session=session,
        )
        session.commit()
        session.refresh(timeline)
        return _current_views(session, resolver, timeline)


class ConceptApproveIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    note: str | None = Field(default=None, max_length=1000)


@router.post("/timelines/{timeline_id}/concept-review/approve", response_model=TimelineSummary)
def approve_concept(
    timeline_id: uuid.UUID,
    factory: FactoryDep,
    audit: AuditDep,
    who: PrincipalDep,
    body: Annotated[ConceptApproveIn | None, Body()] = None,
) -> TimelineSummary:
    """A person clears the planner's `concept_human_review` flag so the draft can be rendered."""
    note = body.note if body is not None else None
    with factory() as session:
        timeline = _load(session, timeline_id)
        report = dict(timeline.validation_report or {})
        if not report.get("concept_human_review"):
            raise conflict("concept_not_flagged", "Ý tưởng này không cần duyệt.")
        script = session.get(Script, timeline.script_id)
        assert script is not None
        if not report.get(CONCEPT_REVIEW_KEY):
            _check_editable(session, timeline)
            timeline.validation_report = {
                **report,
                CONCEPT_REVIEW_KEY: {
                    "by": str(who.user_id),
                    "by_name": who.display_name,
                    "at": utcnow().isoformat(),
                    "note": (note or "").strip() or None,
                },
            }
            _sync_status(session, timeline)
            record_feedback_event(
                session,
                FeedbackEventIn(
                    source="review",
                    kind="concept_review",
                    concept_id=script.concept_id,
                    timeline_id=timeline.id,
                    verdict="approve",
                    reason_text=note,
                    before={"concept_review": "needed"},
                    after={"concept_review": "approved"},
                ),
                who,
            )
            audit.record(
                who,
                "concept.review_approve",
                "timeline",
                timeline_id,
                {"note": note},
                session=session,
            )
            session.commit()
            session.refresh(timeline)
        return summarize(session, timeline, script)
