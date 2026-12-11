"""A clip from Flow comes back (phase B, W2): link it to its package and look at the idea again.

The owner runs a package in Flow by hand and uploads the file (`POST .../flow-jobs/{id}/import`).
It is imported like any clip, with three differences made in `sources/import_service.py`: the
sound is cut, `source_videos.origin` is `flow` (never evidence of a dish, see
`intelligence/dish_labels.py`) and `extracted_meta["flow"]` names the idea and the package.

This module is the rest: once the import has stored the clip the package becomes `imported`, and
once the clip is indexed the idea's library check runs again (the same check as the "Kiểm kho
lại" button), so a shot the clip fills stops being missing. Nothing here makes up a scene: a shot
that needs a dish stays missing, because the clip names no dish.

A package made for a PLACE in a script (W3, `timeline_id` and `insert_at` on the package) goes one
step further: once the clip is indexed its scenes are put in that script at that place with the
same `insert_scene` edit the editor makes (one `scene_insert` event per scene, one `ai_suggestion`
event for the package), under the name of the person who prepared the package. The scenes name no
dish and add no claim. An edit that is refused (the video was approved meanwhile, it is full...)
leaves the video as it was and only says why: the clip stays in the library, ready to be added by
hand.
"""

import logging
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from vian_studio.config import Settings
from vian_studio.domain.enums import ConceptStatus
from vian_studio.feedback_events.schemas import FeedbackEventIn
from vian_studio.feedback_events.service import record_feedback_event
from vian_studio.flow.spec import FLOW_JOBS_KEY, FlowJob
from vian_studio.models import Concept, Scene, SourceVideo
from vian_studio.planning.animated_attach import (
    animated_attachments,
    apply_to_board,
    attached_sources,
)
from vian_studio.planning.schemas import SCOPE_KEY, split_concept_data

if TYPE_CHECKING:  # the planning service is heavy: it is imported when a re-check really runs
    from vian_studio.brand.evidence import EvidenceResolver
    from vian_studio.planning.coverage import SceneSearcher

logger = logging.getLogger(__name__)

__all__ = [
    "animated_concept_id",
    "flow_ref",
    "insert_after_flow_import",
    "made_clip_concept_id",
    "mark_job_imported",
    "recheck_after_flow_import",
]

OPEN_STATUSES = (ConceptStatus.PROPOSED, ConceptStatus.SHORTLISTED)
FLOW_META_KEY = "flow"
ANIMATED_META_KEY = "animated"  # `extracted_meta` of an animated scene (J4)


def flow_ref(meta: Mapping[str, Any] | None) -> tuple[uuid.UUID, uuid.UUID] | None:
    """(idea id, package id) a Flow clip was imported for, from `extracted_meta["flow"]`."""
    ref = (meta or {}).get(FLOW_META_KEY)
    if not isinstance(ref, Mapping):
        return None
    try:
        return uuid.UUID(str(ref["concept_id"])), uuid.UUID(str(ref["job_id"]))
    except (KeyError, ValueError):
        return None


def animated_concept_id(meta: Mapping[str, Any] | None) -> uuid.UUID | None:
    """The idea an animated scene was made for (`extracted_meta["animated"]["concept_id"]`), None
    when it was made without one (the editor's "Thêm cảnh"): then nothing is re-checked."""
    ref = (meta or {}).get(ANIMATED_META_KEY)
    if not isinstance(ref, Mapping) or ref.get("concept_id") is None:
        return None
    try:
        return uuid.UUID(str(ref["concept_id"]))
    except ValueError:
        return None


def made_clip_concept_id(meta: Mapping[str, Any] | None) -> uuid.UUID | None:
    """The idea a clip the studio or Flow made was asked for: the Flow package's idea, else the
    animated scene's. The library check of that idea runs again once the clip is indexed."""
    ref = flow_ref(meta)
    return ref[0] if ref is not None else animated_concept_id(meta)


def mark_job_imported(
    session: Session, concept_id: uuid.UUID, job_id: uuid.UUID, source_id: uuid.UUID
) -> bool:
    """The package `job_id` became the clip `source_id`. False (nothing changed) when the idea
    or the package is gone, or the package was set aside or already came back."""
    concept = session.get(Concept, concept_id)
    if concept is None:
        return False
    raw = split_concept_data(concept.data)[1].get(FLOW_JOBS_KEY)
    items = raw if isinstance(raw, list) else []
    changed = False
    out: list[Any] = []
    for item in items:
        if isinstance(item, Mapping) and item.get("id") == str(job_id):
            if item.get("status") != "waiting_owner":
                return False
            item = {**item, "status": "imported", "source_id": str(source_id)}
            FlowJob.model_validate(item)  # what is stored stays a readable package
            changed = True
        out.append(item)
    if not changed:
        return False
    concept.data = {**(concept.data or {}), FLOW_JOBS_KEY: out}
    return True


def recheck_after_flow_import(
    settings: Settings,
    factory: sessionmaker[Session],
    search: "SceneSearcher",
    resolver: "EvidenceResolver",
    source_id: uuid.UUID,
) -> dict[str, Any]:
    """Look for the idea's shots in the library again, now that `source_id` (a Flow clip, or an
    animated scene made for the idea) is in it. The clip joins the clips the idea was planned in,
    so a picked set does not hide it. Returns a short note for the job result; it never raises (the
    import already succeeded)."""
    try:
        return _recheck(settings, factory, search, resolver, source_id)
    except Exception as exc:  # the clip is imported and indexed: a failed re-check is only reported
        logger.warning("flow re-check for source %s failed: %s", source_id, type(exc).__name__)
        return {"skipped": f"error: {type(exc).__name__}"}


def _recheck(
    settings: Settings,
    factory: sessionmaker[Session],
    search: "SceneSearcher",
    resolver: "EvidenceResolver",
    source_id: uuid.UUID,
) -> dict[str, Any]:
    from vian_studio.planning.coverage_flow import (
        COVERAGE_KEY,
        CoverageChecker,
        coverage_data,
        idea_needs,
    )
    from vian_studio.planning.service import PlanningError, restore_scope

    with factory() as session:
        source = session.get(SourceVideo, source_id)
        concept_id = made_clip_concept_id(source.extracted_meta) if source is not None else None
        if concept_id is None:
            return {"skipped": "not a flow clip"}
        concept = session.get(Concept, concept_id)
        if concept is None:
            return {"skipped": "idea is gone"}
        if concept.status not in OPEN_STATUSES:
            return {"skipped": "idea is no longer open"}
        if apply_to_board(session, concept):  # a pending shot a scene was made for (K4-animcover)
            session.commit()
        extras = split_concept_data(concept.data)[1]
        needs = idea_needs(extras)
        if not needs:
            return {"skipped": "idea has no shot list"}
        try:
            scope = restore_scope(session, extras.get(SCOPE_KEY))
        except PlanningError:
            return {"skipped": "scope is unusable"}
        made = {source_id, *attached_sources(animated_attachments(session, concept_id))}
        ids = scope.source_ids | made if scope and scope.source_ids is not None else None
        previous = extras.get(COVERAGE_KEY)
    result = CoverageChecker(settings, factory, search, resolver).check(needs, ids, concept_id)
    with factory() as session:
        concept = session.get(Concept, concept_id)
        if concept is None:
            return {"skipped": "idea is gone"}
        extras = split_concept_data(concept.data)[1]
        data = {**(concept.data or {}), COVERAGE_KEY: coverage_data(result, extras, previous)}
        stored = data.get(SCOPE_KEY)
        if isinstance(stored, Mapping) and isinstance(stored.get("source_ids"), list):
            fresh = [str(item) for item in made if str(item) not in stored["source_ids"]]
            if fresh:  # later re-checks keep finding them
                data[SCOPE_KEY] = {**stored, "source_ids": [*stored["source_ids"], *fresh]}
        concept.data = data
        session.commit()
    return {"concept_id": str(concept_id), "ok": result.ok, "missing": len(result.missing)}


# ---------------------------------------------------------------------- a place in a script (W3)


@dataclass(frozen=True)
class _Actor:
    """Whoever prepared the package (the same person id a sign-in of that name gets)."""

    user_id: uuid.UUID
    display_name: str


def _stored_package(concept: Concept | None, job_id: uuid.UUID) -> FlowJob | None:
    if concept is None:
        return None
    raw = split_concept_data(concept.data)[1].get(FLOW_JOBS_KEY)
    for item in raw if isinstance(raw, list) else []:
        if isinstance(item, Mapping) and item.get("id") == str(job_id):
            try:
                return FlowJob.model_validate(item)
            except ValueError:
                return None
    return None


def _mark_inserted(concept: Concept, job_id: uuid.UUID, scene_ids: list[str]) -> None:
    raw = split_concept_data(concept.data)[1].get(FLOW_JOBS_KEY)
    out: list[Any] = []
    for item in raw if isinstance(raw, list) else []:
        if isinstance(item, Mapping) and item.get("id") == str(job_id):
            item = {**item, "inserted": scene_ids}
            FlowJob.model_validate(item)  # what is stored stays a readable package
        out.append(item)
    concept.data = {**(concept.data or {}), FLOW_JOBS_KEY: out}


def insert_after_flow_import(
    settings: Settings,
    factory: sessionmaker[Session],
    resolver: "EvidenceResolver",
    source_id: uuid.UUID,
) -> dict[str, Any] | None:
    """Put the scenes of the indexed Flow clip `source_id` in the script its package was made for,
    at the place it was made for. None when the clip is not one of a place package (a real clip, or
    one made for a missing shot). Otherwise a short note for the job result: `inserted` (the scene
    ids) and `clip_index`, or `skipped` with the reason. It never raises: the clip is imported and
    indexed already, so a failed insert only leaves it in the library."""
    try:
        return _insert(settings, factory, resolver, source_id)
    except Exception as exc:  # the clip is safe in the library: report, do not fail the index job
        logger.warning("flow insert for source %s failed: %s", source_id, type(exc).__name__)
        return {"skipped": f"error: {type(exc).__name__}"}


def _insert(
    settings: Settings,
    factory: sessionmaker[Session],
    resolver: "EvidenceResolver",
    source_id: uuid.UUID,
) -> dict[str, Any] | None:
    from vian_studio.api.audit import AuditService
    from vian_studio.api.auth import user_id_for
    from vian_studio.api.errors import ApiError
    from vian_studio.api.routes.timelines_edit import apply_edit
    from vian_studio.planning.timeline_edit import MAX_OPS, InsertSceneOp, TimelineEditIn

    with factory() as session:
        source = session.get(SourceVideo, source_id)
        ref = flow_ref(source.extracted_meta) if source is not None else None
        if source is None or source.origin is None or ref is None:
            return None
        concept_id, job_id = ref
        job = _stored_package(session.get(Concept, concept_id), job_id)
        if job is None or job.timeline_id is None or job.insert_at is None:
            return None
        timeline_id, at = job.timeline_id, job.insert_at
        if job.inserted is not None:
            return {"skipped": "already inserted"}
        if job.status != "imported" or job.source_id != source_id:
            return {"skipped": "package is not waiting for this clip"}
        scenes = [
            str(scene.id)
            for scene in session.scalars(
                select(Scene)
                .where(Scene.source_video_id == source_id)
                .order_by(Scene.start_ms, Scene.id)
            )
            if not (scene.quality_scores or {}).get("blocked")
        ][:MAX_OPS]
    if not scenes:
        return {"skipped": "clip has no usable scene"}
    actor = _Actor(user_id_for(job.created_by), job.created_by)
    audit = AuditService(factory)
    body = TimelineEditIn(
        ops=[
            InsertSceneOp(op="insert_scene", scene_id=scene_id, index=at + number)
            for number, scene_id in enumerate(scenes)
        ],
        reason_codes=["flow", job.situation],
    )

    def mark(session: Session) -> None:
        concept = session.get(Concept, concept_id)
        if concept is None:
            raise ApiError(404, "concept_not_found", "ý tưởng không còn")
        _mark_inserted(concept, job_id, scenes)
        record_feedback_event(
            session,
            FeedbackEventIn(
                source="create",
                kind="ai_suggestion",
                concept_id=concept_id,
                timeline_id=timeline_id,
                clip_index=at,
                target_ref=f"flow:{job_id}",
                verdict="hop",
                reason_codes=["flow", job.situation],
                before={"status": "imported"},
                after={"job_id": str(job_id), "inserted": scenes, "clip_index": at},
            ),
            actor,
        )
        audit.record(
            actor,
            "flow.insert",
            "timeline",
            timeline_id,
            {"job": str(job_id), "scenes": len(scenes), "clip_index": at},
            session=session,
        )

    with factory() as session:
        try:
            done = apply_edit(
                session,
                timeline_id=timeline_id,
                body=body,
                settings=settings,
                audit=audit,
                who=actor,
                resolver=resolver,
                before_commit=mark,
            )
        except ApiError as refused:
            session.rollback()
            return {"skipped": refused.message}
    if done.events == 0:
        return {"skipped": "nothing changed"}
    return {
        "timeline_id": str(timeline_id),
        "inserted": scenes,
        "clip_index": at,
        "fixes": [fix.message for fix in done.fixes],
    }
