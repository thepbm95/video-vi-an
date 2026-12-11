"""The person's decision on a draft (Spec §13.4, §14, §17.3).

A draft is decided only while it is `awaiting_human_review`; the status change is one
conditional UPDATE, so two people clicking at once produce exactly one decision. Each decision
appends a `reviews` row (reviewer = `str(user uuid)`), an audit event, and in the same
transaction moves the render:

- approve  -> `approved` and one `export` job (copies final.mp4 to `exports/approved/`);
- reject   -> `rejected`; the reason is kept and read by the planner as negative feedback;
- revise   -> `revision_requested` and one `concept_generate` job that replans the draft
  (`revision_of_*` payload, like the automatic editorial revision).

The follow-up job is inserted in the SAME transaction as the decision, so a crash can never leave
an approved render without its export (or a revision request without its replanning job).
Approving also re-checks the claims: a flagged claim without a current approval refuses (409),
whatever happened to the timeline since the claim review, and so does a dish claim that today's
approved menu no longer verifies (unless a person approved that exact claim). It re-checks scene
reuse too (Spec §9.3): the render-time check only sees APPROVED exports, so two drafts rendered
while awaiting review may share a scene; once one is approved the other can no longer be (409).
"""

import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.orm import Session, sessionmaker

from vian_studio.rendering.text_snapshot import render_text_snapshot
from vian_studio.api.audit import Actor, AuditService
from vian_studio.domain.enums import JobKind, RenderStatus, ReviewDecision
from vian_studio.domain.errors import NotFoundError, VianError
from vian_studio.domain.menu_messages import MENU_MISSING_MESSAGE
from vian_studio.feedback_events.schemas import FeedbackEventIn, FeedbackVerdict
from vian_studio.feedback_events.service import record_feedback_event
from vian_studio.jobs.service import enqueue_in_session
from vian_studio.models import RenderJob, Review, SceneUsage, Script, Timeline
from vian_studio.models.base import utcnow
from vian_studio.planning.claim_recheck import (
    current_approved_indices,
    current_blocking_indices,
    unverified_dish_claims,
)
from vian_studio.planning.claims import DishResolver
from vian_studio.rendering.validator import approved_menu_terms
from vian_studio.repositories import SceneUsageRepository

_TARGET = {
    ReviewDecision.APPROVED: RenderStatus.APPROVED,
    ReviewDecision.REJECTED: RenderStatus.REJECTED,
    ReviewDecision.REVISION_REQUESTED: RenderStatus.REVISION_REQUESTED,
}
_ACTION = {
    ReviewDecision.APPROVED: "review.approve",
    ReviewDecision.REJECTED: "review.reject",
    ReviewDecision.REVISION_REQUESTED: "review.revise",
}


_VERDICT: dict[ReviewDecision, FeedbackVerdict] = {
    ReviewDecision.APPROVED: "approve",
    ReviewDecision.REVISION_REQUESTED: "revise",
    ReviewDecision.REJECTED: "reject",
}
_REASON_TEXT_CHARS = 1000  # what a feedback event's reason_text holds


def record_review_event(
    session: Session,
    render: RenderJob,
    decision: ReviewDecision,
    actor: Actor,
    notes: str | None,
) -> None:
    """The owner's verdict on a finished render as a feedback event (kind `render_review`), in
    the transaction of the decision. The note is the best thing the lessons can learn from, so it
    is kept as typed: a note longer than the event's text column is cut there and given whole in
    `after.notes`."""
    timeline = session.get(Timeline, render.timeline_id)
    script = session.get(Script, timeline.script_id) if timeline is not None else None
    after: dict[str, Any] = {"status": _TARGET[decision].value}
    if notes is not None and len(notes) > _REASON_TEXT_CHARS:
        after["notes"] = notes
    record_feedback_event(
        session,
        FeedbackEventIn(
            source="review",
            kind="render_review",
            concept_id=script.concept_id if script is not None else None,
            timeline_id=render.timeline_id,
            render_id=render.id,
            verdict=_VERDICT[decision],
            reason_text=notes[:_REASON_TEXT_CHARS] if notes is not None else None,
            before={"status": RenderStatus.AWAITING_HUMAN_REVIEW.value},
            after=after,
        ),
        actor,
    )


class ReviewStateError(VianError):
    """The render is not waiting for a human decision (already decided, or still rendering)."""


class SceneReuseError(ReviewStateError):
    """The draft uses a scene of the previous approved export: two consecutive exports must not
    share footage."""


class ClaimsNeedReviewError(ReviewStateError):
    """A claim flagged for human review has no current approval, so the draft cannot pass."""


class MenuMissingError(ReviewStateError):
    """No approved menu exists, so a render cannot be approved for export."""


class DishClaimsStaleError(ClaimsNeedReviewError):
    """A dish claim was verified when the draft rendered but today's menu no longer verifies it."""


class RenderTextChangedError(ReviewStateError):
    """The timeline text changed after this render was produced."""



@dataclass(frozen=True)
class Decision:
    render_id: uuid.UUID
    status: RenderStatus
    review_id: uuid.UUID
    job_id: uuid.UUID | None  # export (approve) or replanning (revise) job


class ReviewService:
    def __init__(
        self,
        factory: sessionmaker[Session],
        audit: AuditService,
        resolver: DishResolver,
        *,
        allow_scene_reuse: bool = False,
    ) -> None:
        self._allow_scene_reuse = allow_scene_reuse
        self._factory = factory
        self._audit = audit
        self._resolver = resolver

    def decide(
        self,
        render_id: uuid.UUID,
        decision: ReviewDecision,
        actor: Actor,
        notes: str | None,
    ) -> Decision:
        target = _TARGET[decision]
        now = utcnow()
        with self._factory() as session:
            render = session.get(RenderJob, render_id)
            if render is None:
                raise NotFoundError(f"render {render_id} not found")
            timeline_id = render.timeline_id
            if decision is ReviewDecision.APPROVED:
                self._require_claims_reviewed(session, timeline_id)
                self._require_dishes_still_verified(session, timeline_id)
                self._require_render_text_matches(session, render, timeline_id)
            changed = session.execute(
                update(RenderJob)
                .where(
                    RenderJob.id == render_id,
                    RenderJob.status == RenderStatus.AWAITING_HUMAN_REVIEW,
                )
                .values(status=target, status_changed_at=now, updated_at=now)
                .execution_options(synchronize_session=False)
            ).rowcount  # type: ignore[attr-defined]
            if changed != 1:
                session.refresh(render)
                raise ReviewStateError(
                    f"render is {render.status.value}; only drafts awaiting review can be decided"
                )
            if decision is ReviewDecision.APPROVED and not self._allow_scene_reuse:
                # After the conditional UPDATE: it holds the write lock, so two simultaneous
                # approvals cannot both pass this check. Raising rolls the UPDATE back.
                self._require_no_scene_reuse(session, render_id, timeline_id)
            review = Review(
                render_id=render_id,
                reviewer=str(actor.user_id),
                decision=decision,
                notes=notes,
            )
            session.add(review)
            session.flush()
            job_id = self._queue_follow_up(session, decision, render_id, timeline_id)
            record_review_event(session, render, decision, actor, notes)
            self._audit.record(
                actor,
                _ACTION[decision],
                "render",
                render_id,
                {
                    "timeline_id": str(timeline_id),
                    "notes": notes,
                    "job_id": str(job_id) if job_id else None,
                },
                session=session,
            )
            session.commit()
            review_id = review.id
        return Decision(render_id, target, review_id, job_id)

    @staticmethod
    def _require_no_scene_reuse(
        session: Session, render_id: uuid.UUID, timeline_id: uuid.UUID
    ) -> None:
        used = set(
            session.scalars(select(SceneUsage.scene_id).where(SceneUsage.render_id == render_id))
        )
        previous = SceneUsageRepository(session).previous_export_scene_ids(
            exclude_timeline_id=timeline_id
        )
        shared = used & previous
        if shared:
            raise SceneReuseError(
                f"Bản dựng này dùng lại {len(shared)} cảnh của bản xuất đã duyệt gần nhất; "
                "hai bản xuất liên tiếp không được dùng chung cảnh. "
                "Hãy từ chối hoặc yêu cầu dựng lại."
            )

    @staticmethod
    def _require_claims_reviewed(session: Session, timeline_id: uuid.UUID) -> None:
        timeline = session.get(Timeline, timeline_id)
        if timeline is None:
            return
        data = timeline.data if isinstance(timeline.data, dict) else {}
        claims = [c for c in data.get("claims") or [] if isinstance(c, dict)]
        blocked = current_blocking_indices(session, claims, timeline.validation_report)
        if blocked:
            raise ClaimsNeedReviewError(
                f"Còn {len(blocked)} nội dung cần người duyệt xác nhận (vị trí {blocked}). "
                "Hãy duyệt hoặc sửa các nội dung đó trước khi duyệt bản dựng."
            )

    def _require_dishes_still_verified(self, session: Session, timeline_id: uuid.UUID) -> None:
        """Dish claims are resolved again against the CURRENT approved menu: the menu may have
        changed since the render, and a person's approval only covers the exact claim."""
        timeline = session.get(Timeline, timeline_id)
        if timeline is None:
            return
        if not approved_menu_terms(session):
            # Without an approved menu nothing about dish names can be checked: do not export.
            raise MenuMissingError(MENU_MISSING_MESSAGE)
        data = timeline.data if isinstance(timeline.data, dict) else {}
        claims = [c for c in data.get("claims") or [] if isinstance(c, dict)]
        approved = current_approved_indices(session, claims, timeline.validation_report)
        stale = sorted(unverified_dish_claims(session, self._resolver, timeline) - approved)
        if stale:
            raise DishClaimsStaleError(
                f"{len(stale)} tên món (vị trí {stale}) không còn khớp với thực đơn đã duyệt "
                "hiện tại. Hãy từ chối bản dựng, duyệt hoặc sửa các nội dung đó rồi dựng lại."
            )

    @staticmethod
    def _require_render_text_matches(
        session: Session, render: RenderJob, timeline_id: uuid.UUID
    ) -> None:
        timeline = session.get(Timeline, timeline_id)
        if timeline is None:
            return
        qc = render.qc_report or {}
        rendered = qc.get("rendered_text")
        if not isinstance(rendered, dict):
            return
        current = render_text_snapshot(timeline.data)
        # Only keys present in the snapshot are compared (older renders have no voice-over key).
        if any(current.get(key) != value for key, value in rendered.items() if key in current):
            raise RenderTextChangedError(
                "Nội dung chữ mở đầu, chú thích hoặc lời đọc đã thay đổi sau khi dựng; "
                "hãy dựng lại bản mới trước khi duyệt."
            )

    def _queue_follow_up(
        self,
        session: Session,
        decision: ReviewDecision,
        render_id: uuid.UUID,
        timeline_id: uuid.UUID,
    ) -> uuid.UUID | None:
        if decision is ReviewDecision.APPROVED:
            return enqueue_in_session(
                session, JobKind.EXPORT, {"render_id": str(render_id)}, f"export:{render_id}"
            ).id
        if decision is ReviewDecision.REVISION_REQUESTED:
            payload = self._revision_payload(session, render_id, timeline_id)
            if payload:
                return enqueue_in_session(
                    session, JobKind.CONCEPT_GENERATE, payload, f"revision:{timeline_id}"
                ).id
        return None

    @staticmethod
    def _revision_payload(
        session: Session, render_id: uuid.UUID, timeline_id: uuid.UUID
    ) -> dict[str, Any]:
        timeline = session.get(Timeline, timeline_id)
        if timeline is None:
            return {}
        report = timeline.validation_report or {}
        depth = report.get("revision_depth")
        return {
            "pillar": str(timeline.data.get("pillar")),
            "revision_of_timeline_id": str(timeline_id),
            "revision_of_render_id": str(render_id),
            "revision_depth": (depth if isinstance(depth, int) else 0) + 1,
        }
