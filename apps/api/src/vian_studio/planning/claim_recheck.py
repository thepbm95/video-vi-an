"""Re-resolve a stored timeline's dish claims against TODAY's approved menu.

A claim is verified when the draft is planned and again when it renders, but the menu can change
afterwards (the owner approves a new snapshot) and a person approves a render much later. The
review and claim endpoints use this to see which dish claims no longer hold.

It also decides which person approvals still count (`current_approved_indices`): the newest
person wins, so an approval given BEFORE an active Báo sai report that removed the claim's dish
from a scene the claim cites no longer counts; one given after the report does."""

import uuid
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from vian_studio.domain.enums import EvidenceStatus
from vian_studio.intelligence.corrections import corrections_by_ref, removed_by_scene
from vian_studio.intelligence.dish_labels import owner_dishes_by_ref
from vian_studio.models import Scene, Timeline
from vian_studio.planning.claim_review import approved_indices, stored_approvals
from vian_studio.planning.claims import ClaimChecker, DishResolver, scene_clip_text


def _scene_texts(session: Session, refs: set[str]) -> dict[str, str]:
    ids: dict[uuid.UUID, str] = {}
    for ref in refs:
        try:
            ids[uuid.UUID(ref)] = ref
        except ValueError:
            continue
    if not ids:
        return {}
    rows = session.scalars(select(Scene).where(Scene.id.in_(list(ids))))
    return {ids[row.id]: scene_clip_text(row.transcript, row.ocr) for row in rows}


def unverified_dish_claims(
    session: Session, resolver: DishResolver, timeline: Timeline
) -> frozenset[int]:
    """Indices of the `dish_name` claims whose dish is NOT verified by the current approved menu
    and the clip text of the scenes they cite (no cited scene counts as unverified)."""
    data: Any = timeline.data if isinstance(timeline.data, dict) else {}
    claims = [c for c in data.get("claims") or [] if isinstance(c, dict)]
    dishes: dict[int, tuple[str, list[str]]] = {}
    for index, claim in enumerate(claims):
        name = claim.get("dish_name")
        if claim.get("kind") != "dish_name" or not isinstance(name, str) or not name.strip():
            continue
        cited = [
            str(item.get("ref"))
            for item in claim.get("evidence") or []
            if isinstance(item, dict) and item.get("kind") == "scene_text"
        ]
        dishes[index] = (name, cited)
    if not dishes:
        return frozenset()
    refs = {ref for _, cited in dishes.values() for ref in cited}
    checker = ClaimChecker(
        resolver,
        _scene_texts(session, refs),
        removed_by_scene(session, refs),
        owner_dishes_by_ref(session, refs),
    )
    return frozenset(
        index
        for index, (name, cited) in dishes.items()
        if not cited or checker.check_dish(name, cited).status is not EvidenceStatus.VERIFIED
    )


def _cited_scenes(claim: Mapping[str, Any]) -> list[str]:
    return [
        str(item.get("ref"))
        for item in claim.get("evidence") or []
        if isinstance(item, Mapping) and item.get("kind") == "scene_text"
    ]


def _when(value: Any) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        at = datetime.fromisoformat(value)
    except ValueError:
        return None
    return at if at.tzinfo is not None else at.replace(tzinfo=UTC)


def overruled_approvals(
    session: Session, claims: Sequence[Mapping[str, Any]], report: Mapping[str, Any] | None
) -> frozenset[int]:
    """Approved dish claims whose approval is older than the active Báo sai report that removed
    the claim's dish from a scene it cites (an approval with no readable date counts as older)."""
    approvals = stored_approvals(report)
    dishes: dict[int, tuple[str, list[str]]] = {}
    for index in approved_indices(claims, report):
        claim = claims[index]
        name = claim.get("dish_name")
        cited = _cited_scenes(claim)
        if claim.get("kind") == "dish_name" and isinstance(name, str) and name.strip() and cited:
            dishes[index] = (name, cited)
    if not dishes:
        return frozenset()  # no database read for drafts without approved dish claims
    fixes = corrections_by_ref(session, {ref for _, cited in dishes.values() for ref in cited})
    overruled: set[int] = set()
    for index, (name, cited) in dishes.items():
        reported = [at for ref in cited if (fix := fixes.get(ref)) and (at := fix.removed_at(name))]
        if not reported:
            continue
        given = _when(approvals[index].get("at"))
        if given is None or given < max(reported):
            overruled.add(index)
    return frozenset(overruled)


def current_approved_indices(
    session: Session, claims: Sequence[Mapping[str, Any]], report: Mapping[str, Any] | None
) -> frozenset[int]:
    """`approved_indices` minus the approvals a later Báo sai report overruled."""
    return approved_indices(claims, report) - overruled_approvals(session, claims, report)


def current_blocking_indices(
    session: Session, claims: Sequence[Mapping[str, Any]], report: Mapping[str, Any] | None
) -> list[int]:
    """Claims flagged for human review without an approval that still counts (they block)."""
    approved = current_approved_indices(session, claims, report)
    return [
        index
        for index, claim in enumerate(claims)
        if claim.get("human_review") and index not in approved
    ]
