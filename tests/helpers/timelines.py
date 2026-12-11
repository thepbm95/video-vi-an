"""TimelineDraft factories for rendering tests: validated through the real planning schema."""

from collections.abc import Callable, Mapping
from typing import Any

from tests.helpers.planning import build_draft

from vian_studio.brand.evidence import EvidenceDecision
from vian_studio.domain.enums import EvidenceStatus
from vian_studio.planning.schemas import (
    PlanningContext,
    SceneBounds,
    TimelineDraft,
    validate_output,
)

# The planner fails closed without menu terms; this one never occurs in test texts.
NEUTRAL_MENU_TERMS = {"mon khong xuat hien trong video": "Món không xuất hiện trong video"}


def verified_checker(_claim: object) -> EvidenceDecision:
    return EvidenceDecision(
        status=EvidenceStatus.VERIFIED,
        canonical_name=None,
        menu_item_id=None,
        snapshot_id=None,
        evidence=(),
        reasons=(),
        codes=("test",),
    )


def _context(
    bounds: Mapping[str, SceneBounds],
    *,
    pillar: str,
    music_asset_ids: frozenset[str],
    evidence_refs: frozenset[str],
    menu_terms: Mapping[str, str] | None,
    video_format: str | None,
) -> PlanningContext:
    return PlanningContext(
        pillar=pillar,
        concept_id="concept-1",
        scenes=dict(bounds),
        evidence_refs=evidence_refs | {f"scene_text:{scene_id}" for scene_id in bounds},
        dish_checker=verified_checker,
        menu_terms=dict(NEUTRAL_MENU_TERMS if menu_terms is None else menu_terms),
        voiceover_allowed=True,
        music_asset_ids=music_asset_ids,
        video_format=video_format,
    )


def make_draft(
    bounds: Mapping[str, SceneBounds],
    *,
    pillar: str = "food_craving",
    music_asset_ids: frozenset[str] = frozenset(),
    evidence_refs: frozenset[str] = frozenset(),
    menu_terms: Mapping[str, str] | None = None,
    video_format: str | None = None,
    **kwargs: Any,
) -> TimelineDraft:
    """A schema-valid draft over `bounds` (see `tests.helpers.planning.build_draft`)."""
    raw = build_draft(pillar, bounds, video_format=video_format, **kwargs)
    ctx = _context(
        bounds,
        pillar=pillar,
        music_asset_ids=music_asset_ids,
        evidence_refs=evidence_refs,
        menu_terms=menu_terms,
        video_format=video_format,
    )
    return validate_output(TimelineDraft, raw, ctx)


def make_effect_draft(
    bounds: Mapping[str, SceneBounds],
    edit: Callable[[dict[str, Any]], None],
    *,
    pillar: str = "food_craving",
    music_asset_ids: frozenset[str] = frozenset(),
    evidence_refs: frozenset[str] = frozenset(),
    menu_terms: Mapping[str, str] | None = None,
    video_format: str | None = None,
    **kwargs: Any,
) -> TimelineDraft:
    """`make_draft` with `edit(raw)` applied to Claude's raw answer before validation: how tests
    add effects (panels, animations, end_card) and still go through the real schema."""
    raw = build_draft(pillar, bounds, video_format=video_format, **kwargs)
    edit(raw)
    ctx = _context(
        bounds,
        pillar=pillar,
        music_asset_ids=music_asset_ids,
        evidence_refs=evidence_refs,
        menu_terms=menu_terms,
        video_format=video_format,
    )
    return validate_output(TimelineDraft, raw, ctx)
