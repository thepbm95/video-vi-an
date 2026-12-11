"""A storyboard idea the library cannot fill (phase B, I4): how staff answer the missing shots and
the library check run again once clips were added.

The check itself (`planning/coverage.py`) is deterministic and AI-free and runs when the idea is
made; its answer lives in `Concept.data["coverage"]`. Nothing here makes up a scene: the four
answers are to shoot or upload a clip, to make it as an animation or with Flow (a NEW source clip,
later, then checked again like any clip), or to change the idea. Animation and Flow only set a
waiting flag here; what makes those clips is a later step.
"""

import uuid
from collections.abc import Callable
from typing import Annotated, Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy.orm import Session

from vian_studio.api.dependencies import (
    AuditDep,
    FactoryDep,
    PrincipalDep,
    ResolverDep,
    SettingsDep,
    get_scene_search,
)
from vian_studio.api.errors import conflict, not_found
from vian_studio.api.routes.flow import FlowJobIn, FlowShotIn, prepare_flow_job, remove_package
from vian_studio.api.routes.storyboard import (
    CoverageAction,
    StoryboardCoverageOut,
    coverage_view,
)
from vian_studio.domain.enums import ConceptStatus
from vian_studio.feedback_events.schemas import FeedbackEventIn
from vian_studio.feedback_events.service import record_feedback_event
from vian_studio.flow.spec import FlowJob
from vian_studio.models import Concept
from vian_studio.models.base import utcnow
from vian_studio.planning.animated_attach import (
    animated_attachments,
    apply_to_board,
    attached_sources,
)
from vian_studio.planning.coverage import SceneSearcher
from vian_studio.planning.coverage_flow import (
    COVERAGE_KEY,
    CoverageChecker,
    coverage_data,
    idea_needs,
)
from vian_studio.planning.schemas import SCOPE_KEY, split_concept_data
from vian_studio.planning.service import PlanningError, restore_scope

router = APIRouter(tags=["coverage"])

# Staff answer the missing shots of an idea that is still being planned.
OPEN_STATUSES = (ConceptStatus.PROPOSED, ConceptStatus.SHORTLISTED)
WAITING_ACTIONS = ("animated", "flow")


def get_lazy_search(settings: SettingsDep, factory: FactoryDep) -> Callable[[], SceneSearcher]:
    """Scene search, built only when a request really searches (it loads the embedder), so a
    refused request never pays for it."""
    return lambda: get_scene_search(settings, factory)


LazySearchDep = Annotated[Callable[[], SceneSearcher], Depends(get_lazy_search)]


# ---------------------------------------------------------------------------------- bodies


class CoverageStateOut(BaseModel):
    """The library check of one idea, with where the idea stands."""

    concept_id: uuid.UUID
    status: ConceptStatus
    has_storyboard: bool
    coverage: StoryboardCoverageOut


class CoverageResolutionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: CoverageAction
    # Flow costs turns of the account: it is only chosen once staff agreed to that.
    confirm_cost: bool = False
    # Flow only: with the agreement, a package is prepared for each shot listed here (the
    # frames and the situation staff chose). Left out, the choice is only recorded.
    flow_jobs: list[FlowShotIn] = Field(default_factory=list, max_length=12)

    @model_validator(mode="after")
    def _packages_are_for_flow(self) -> "CoverageResolutionIn":
        if self.flow_jobs and self.action != "flow":
            raise ValueError("Chỉ cách làm bằng AI Flow mới có gói Flow.")
        return self


class MissingShotRefOut(BaseModel):
    shot_index: int
    description: str


class CoverageResolutionOut(CoverageStateOut):
    action: CoverageAction
    # The shots still to fill, in the idea's own words (for "upload": what to shoot or load).
    shots: list[MissingShotRefOut]
    # True for animation and Flow: only the flag is set, the clips come in a later step.
    waiting: bool
    # Flow: the packages prepared by this call (the owner runs them in Flow and uploads the files).
    flow_jobs: list[FlowJob] = Field(default_factory=list)
    message: str
    # "edit_idea": the text to put in the box that sends the idea back to the AI.
    idea_hint: str | None = None


# ---------------------------------------------------------------------------------- helpers


def _load(session: Session, concept_id: uuid.UUID) -> tuple[Concept, dict[str, Any]]:
    concept = session.get(Concept, concept_id)
    if concept is None:
        raise not_found("ý tưởng")
    return concept, split_concept_data(concept.data)[1]


def _open(concept: Concept) -> None:
    if concept.status not in OPEN_STATUSES:
        raise conflict(
            "concept_not_open",
            "Ý tưởng không còn ở bước lập bảng phân cảnh "
            f"(đang ở trạng thái {concept.status.value}).",
        )


def _state(concept: Concept, extras: dict[str, Any]) -> CoverageStateOut:
    coverage = coverage_view(extras)
    if coverage is None:
        raise not_found("kết quả kiểm kho")
    return CoverageStateOut(
        concept_id=concept.id,
        status=concept.status,
        has_storyboard="storyboard" in extras,
        coverage=coverage,
    )


def _message(action: str, count: int, prepared: int = 0) -> str:
    if action == "upload":
        return (
            f"Cần quay hoặc tải thêm {count} cảnh (danh sách bên dưới). "
            "Tải clip lên rồi bấm Kiểm kho lại."
        )
    if action == "animated":
        return (
            f"Đã ghi nhận: dùng cảnh hoạt hoạ cho {count} cảnh thiếu. Mỗi cảnh sẽ thành clip "
            "nguồn mới gắn nhãn hoạt hoạ rồi kiểm kho lại; chưa tạo clip nào ở bước này."
        )
    if action == "flow" and prepared:
        return (
            f"Đã chuẩn bị {prepared} gói Flow cho {count} cảnh thiếu. Bạn tự chạy từng gói trong "
            "Flow, tải clip về rồi nhập vào ý tưởng này: clip sẽ gắn nhãn AI và kho được kiểm lại."
        )
    if action == "flow":
        return (
            f"Đã ghi nhận: tạo {count} cảnh thiếu bằng AI Flow sau khi bạn đồng ý dùng lượt. "
            "Mỗi cảnh sẽ thành clip nguồn mới gắn nhãn AI rồi kiểm kho lại; "
            "chưa tạo clip nào ở bước này."
        )
    return (
        f"Sửa ý tưởng: bỏ hoặc đổi {count} cảnh còn thiếu rồi gửi lại cho AI. Xong sẽ kiểm kho lại."
    )


# ---------------------------------------------------------------------------------- routes


@router.get("/concepts/{concept_id}/coverage", response_model=CoverageStateOut)
def get_coverage(concept_id: uuid.UUID, factory: FactoryDep) -> CoverageStateOut:
    """What the library covers of an idea's shots (also for an idea that has no storyboard yet)."""
    with factory() as session:
        concept, extras = _load(session, concept_id)
        return _state(concept, extras)


@router.post("/concepts/{concept_id}/coverage-resolution", response_model=CoverageResolutionOut)
def resolve_coverage(
    concept_id: uuid.UUID,
    body: CoverageResolutionIn,
    factory: FactoryDep,
    settings: SettingsDep,
    audit: AuditDep,
    who: PrincipalDep,
) -> CoverageResolutionOut:
    """Staff choose how the missing shots get filled: upload (the shots to shoot or load come
    back), animated, flow (a waiting flag; Flow only after `confirm_cost`, and then a package for
    each shot of `flow_jobs`, see `api/routes/flow.py`) or edit_idea. The choice is kept in the
    coverage and written as a `coverage_choice` feedback event."""
    with factory() as session:
        concept, extras = _load(session, concept_id)
        _open(concept)
        coverage = coverage_view(extras)
        if coverage is None:
            raise conflict(
                "coverage_unknown",
                "Ý tưởng này chưa được kiểm kho: hãy bấm Kiểm kho lại trước.",
            )
        if coverage.ok:
            raise conflict(
                "coverage_complete",
                "Kho đã đủ cảnh cho ý tưởng này: không cần xử lý cảnh thiếu.",
            )
        if body.action == "flow" and not body.confirm_cost:
            raise conflict(
                "flow_cost_unconfirmed",
                "Tạo bằng AI Flow tốn lượt của tài khoản: chỉ chạy khi bạn đồng ý dùng lượt.",
            )
        gaps = [
            MissingShotRefOut(shot_index=g.shot_index, description=g.description)
            for g in coverage.missing
        ]
        shots = [gap.shot_index for gap in gaps]
        prepared: list[FlowJob] = []
        try:
            for shot in body.flow_jobs:  # the packages Flow needs, made only with the agreement
                request = FlowJobIn(**shot.model_dump(), confirm_cost=body.confirm_cost)
                prepared.append(
                    prepare_flow_job(session, factory, settings, audit, who, concept, request)
                )
            choice: dict[str, Any] = {
                "action": body.action,
                "by": who.display_name,
                "at": utcnow().isoformat(),
                "shots": shots,
            }
            if body.action == "flow":
                choice["cost_confirmed"] = True
            data = dict(concept.data or {})
            data[COVERAGE_KEY] = {**data[COVERAGE_KEY], "choice": choice}
            concept.data = data
            before = {"action": coverage.choice.action} if coverage.choice is not None else None
            after: dict[str, Any] = {"action": body.action, "shots": shots}
            if body.action == "flow":
                after["cost_confirmed"] = True
            record_feedback_event(
                session,
                FeedbackEventIn(
                    source="create",
                    kind="coverage_choice",
                    concept_id=concept_id,
                    reason_codes=[body.action],
                    before=before,
                    after=after,
                ),
                who,
            )
            audit.record(
                who,
                "coverage.resolve",
                "concept",
                concept_id,
                {"action": body.action, "shots": len(shots)},
                session=session,
            )
            session.commit()
        except BaseException:
            session.rollback()
            for job in prepared:
                remove_package(settings.data_root, job)
            raise
        session.refresh(concept)
        state = _state(concept, split_concept_data(concept.data)[1])
    hint = (
        "Bỏ hoặc đổi cảnh " + "; ".join(gap.description for gap in gaps)
        if body.action == "edit_idea"
        else None
    )
    return CoverageResolutionOut(
        **state.model_dump(),
        action=body.action,
        shots=gaps,
        waiting=body.action in WAITING_ACTIONS,
        flow_jobs=prepared,
        message=_message(body.action, len(gaps), len(prepared)),
        idea_hint=hint,
    )


@router.post("/concepts/{concept_id}/recheck", response_model=CoverageStateOut)
def recheck_coverage(
    concept_id: uuid.UUID,
    factory: FactoryDep,
    settings: SettingsDep,
    resolver: ResolverDep,
    lazy_search: LazySearchDep,
) -> CoverageStateOut:
    """Look for the idea's shots in the library again (after clips were added): no AI, the same
    check as when the idea was made, inside the clips the idea was planned in. A choice made for
    the missing shots stays while some are still missing."""
    with factory() as session:
        concept, extras = _load(session, concept_id)
        _open(concept)
        board_changed = apply_to_board(session, concept)  # a pending shot a scene was made for
        if board_changed:
            session.commit()
            extras = split_concept_data(concept.data)[1]
        needs = idea_needs(extras)
        if not needs and board_changed:
            # The AI's own idea has no shot list to check; its board took the scene made for a
            # pending shot, and nothing is missing that this check knows of.
            return CoverageStateOut(
                concept_id=concept_id,
                status=concept.status,
                has_storyboard=True,
                coverage=StoryboardCoverageOut(ok=True, covered=[], missing=[]),
            )
        if not needs:
            raise conflict(
                "coverage_no_shots",
                "Ý tưởng này không có danh sách cảnh để kiểm kho.",
            )
        try:
            scope = restore_scope(session, extras.get(SCOPE_KEY))
        except PlanningError as exc:
            raise conflict("scope_unusable", str(exc)) from exc
        made = attached_sources(animated_attachments(session, concept_id))
        ids = scope.source_ids | frozenset(made) if scope and scope.source_ids is not None else None
        previous = extras.get(COVERAGE_KEY)
    result = CoverageChecker(settings, factory, lazy_search(), resolver).check(
        needs, ids, concept_id
    )
    with factory() as session:
        concept, extras = _load(session, concept_id)
        data = {**(concept.data or {}), COVERAGE_KEY: coverage_data(result, extras, previous)}
        stored = data.get(SCOPE_KEY)
        if isinstance(stored, dict) and isinstance(stored.get("source_ids"), list):
            fresh = [str(item) for item in made if str(item) not in stored["source_ids"]]
            if fresh:  # later checks and the storyboard keep finding the scenes made for the idea
                data[SCOPE_KEY] = {**stored, "source_ids": [*stored["source_ids"], *fresh]}
        concept.data = data
        session.commit()
        session.refresh(concept)
        return _state(concept, split_concept_data(concept.data)[1])
