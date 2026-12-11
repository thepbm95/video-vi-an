"""The library check wired to ideas (phase B, I4): what an idea needs, how the answer is stored in
`Concept.data["coverage"]`, and the check itself over the real library.

`planning/coverage.py` is the pure, AI-free rule (a fake search is enough to test it). This module
adds what it must not know about: the shots of an idea (`Concept.data["idea"]["shots"]`, written by
the idea call), the scenes an earlier export or a rejected render took out (`CoverageChecker`),
the dishes verified for a scene (the owner's "Xác nhận món" or the clip text), and the JSON stored:

    coverage = {ok, covered[], missing[], unverified_dishes?, choice?}

- `unverified_dishes`: dishes the owner typed that the verified menu lacks (kept by the idea call,
  never required); staff answer them (a dish is a question for the owner, not a missing shot).
- `choice`: the way staff picked to fill the missing shots (`coverage-resolution`); it only lives
  while shots are missing.

Nothing here asks an AI anything, and a missing shot is never filled in with an invented one.
"""

import uuid
from collections.abc import Collection, Mapping, Sequence
from typing import Any

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from vian_studio.brand.evidence import EvidenceResolver
from vian_studio.config import Settings
from vian_studio.domain.enums import EvidenceStatus, ReviewDecision
from vian_studio.intelligence.corrections import load_corrections
from vian_studio.intelligence.dish_labels import load_owner_labels
from vian_studio.intelligence.scene_search import SceneFilters, SceneHit
from vian_studio.models import RenderJob, Review, Scene, SourceVideo, Timeline
from vian_studio.planning.animated_attach import animated_attachments, idea_attachments
from vian_studio.planning.claims import MenuNames, scene_clip_text, verified_dishes
from vian_studio.planning.coverage import CoverageResult, SceneSearcher, ShotNeed, check_coverage
from vian_studio.planning.effects import stored_scene_ids
from vian_studio.planning.schemas import IdeaShot
from vian_studio.repositories import BrandSnapshotRepository, SceneUsageRepository
from vian_studio.sources.frame_text import keyframe_size_lookup, scene_has_heavy_text

__all__ = [
    "ACTIONS",
    "COVERAGE_KEY",
    "CoverageChecker",
    "coverage_data",
    "idea_needs",
    "keyframe_url_of",
    "unverified_dishes_of",
]

COVERAGE_KEY = "coverage"
# The four ways staff may answer a missing shot (`POST /concepts/{id}/coverage-resolution`).
ACTIONS: tuple[str, ...] = ("upload", "animated", "flow", "edit_idea")


def idea_needs(extras: Mapping[str, Any]) -> list[ShotNeed]:
    """The shots a user-typed idea needs from the library, in order (`Concept.data["idea"]`).
    Empty for an idea that has none (one the AI proposed): there is nothing to check yet, and
    nothing is made up. The shot's own words are shown to staff verbatim."""
    idea = extras.get("idea")
    raw = idea.get("shots") if isinstance(idea, Mapping) else None
    needs: list[ShotNeed] = []
    for index, item in enumerate(raw if isinstance(raw, list) else []):
        try:
            # stored without `needs_dish` when it is null (compact JSON)
            shot = IdeaShot.model_validate({"needs_dish": None, **item})
        except (ValidationError, TypeError):
            continue
        needs.append(
            ShotNeed(
                index=index,
                description=shot.shot_query,
                query=shot.shot_query,
                duration_ms=shot.duration_ms,
                dish=shot.needs_dish,
            )
        )
    return needs


def unverified_dishes_of(extras: Mapping[str, Any]) -> list[str]:
    """Dishes the owner typed that the verified menu lacks (kept by the idea call)."""
    idea = extras.get("idea")
    raw = idea.get("unverified_dishes") if isinstance(idea, Mapping) else None
    return [name for name in raw if isinstance(name, str) and name] if isinstance(raw, list) else []


def coverage_data(
    result: CoverageResult,
    extras: Mapping[str, Any],
    previous: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """The JSON kept in `Concept.data["coverage"]`: the result of the check, the dishes that wait
    for the owner (left out when there are none), and staff's earlier choice while shots are still
    missing (a complete library needs no choice)."""
    data = result.to_dict()
    dishes = unverified_dishes_of(extras)
    if dishes:
        data["unverified_dishes"] = dishes
    choice = previous.get("choice") if previous is not None else None
    if isinstance(choice, Mapping) and not result.ok:
        data["choice"] = dict(choice)
    return data


def keyframe_url_of(hit: SceneHit) -> str | None:
    """The picture shown for a scene: its middle keyframe, as `api.media.media_url` names it
    (kept here so planning does not import the web layer; a test pins the two together)."""
    count = len(hit.keyframes)
    if count < 1:
        return None
    return f"/api/media/keyframe-{hit.scene_id}-{(count + 1) // 2}"


class CoverageChecker:
    """`check_coverage` over the real library: the same scenes taken out as the planner's
    shortlist (the last approved export; scenes of a rejected render), the dishes verified for a
    scene, and the keyframe of the closest scene for a missing shot."""

    def __init__(
        self,
        settings: Settings,
        factory: sessionmaker[Session],
        search: SceneSearcher,
        resolver: EvidenceResolver,
    ) -> None:
        self.settings = settings
        self.factory = factory
        self.search = search
        self.resolver = resolver

    def check(
        self,
        needs: Sequence[ShotNeed],
        source_ids: frozenset[uuid.UUID] | None = None,
        concept_id: uuid.UUID | None = None,
    ) -> CoverageResult:
        """Which `needs` the library covers, searched inside `source_ids` (None: every clip).
        `concept_id`: the idea checked; a shot an animated scene was made for counts as covered by
        that scene (`planning/animated_attach.py`)."""
        names = self._menu_names()
        attached = self._attached(concept_id)
        cache: dict[uuid.UUID, frozenset[str]] = {}
        heavy_cache: dict[uuid.UUID, bool] = {}
        sizes_cache: dict[str, tuple[int, int] | None] = {}
        return check_coverage(
            needs,
            self.search,
            scope=SceneFilters(source_ids=source_ids),
            excluded=self._previous_export(),
            reported=self._rejected(),
            dishes_of=lambda scene_id: self._dishes_of(scene_id, names, cache),
            heavy_text_of=lambda scene_id: self._has_heavy_text(scene_id, sizes_cache, heavy_cache),
            keyframe_url=keyframe_url_of,
            attached=attached,
        )

    def _has_heavy_text(
        self,
        scene_id: uuid.UUID,
        sizes_cache: dict[str, tuple[int, int] | None],
        heavy_cache: dict[uuid.UUID, bool],
    ) -> bool:
        if scene_id in heavy_cache:
            return heavy_cache[scene_id]
        with self.factory() as session:
            row = session.execute(
                select(Scene.ocr, SourceVideo.origin)
                .join(SourceVideo, Scene.source_video_id == SourceVideo.id)
                .where(Scene.id == scene_id)
            ).first()
        if row is None:
            heavy_cache[scene_id] = False
            return False
        ocr, origin = row
        found = scene_has_heavy_text(
            ocr,
            keyframe_size_lookup(self.settings, sizes_cache),
            origin=origin,
        )
        heavy_cache[scene_id] = found
        return found

    def _attached(self, concept_id: uuid.UUID | None) -> dict[int, uuid.UUID]:
        if concept_id is None:
            return {}
        with self.factory() as session:
            return idea_attachments(animated_attachments(session, concept_id))

    def _previous_export(self) -> Collection[uuid.UUID]:
        if self.settings.allow_consecutive_scene_reuse:
            return frozenset()
        with self.factory() as session:
            return SceneUsageRepository(session).previous_export_scene_ids()

    def _rejected(self) -> Collection[uuid.UUID]:
        """Scenes of the renders staff rejected (what the planner calls `rejected_render`)."""
        stmt = (
            select(Timeline.data)
            .join(RenderJob, RenderJob.timeline_id == Timeline.id)
            .join(Review, Review.render_id == RenderJob.id)
            .where(Review.decision == ReviewDecision.REJECTED)
            .order_by(Review.created_at.desc(), Review.id)
            .limit(self.settings.planning_feedback_limit)
        )
        found: set[uuid.UUID] = set()
        with self.factory() as session:
            for data in session.scalars(stmt):
                for raw in stored_scene_ids(data) if isinstance(data, dict) else []:
                    try:
                        found.add(uuid.UUID(raw))
                    except ValueError:
                        continue
        return found

    def _menu_names(self) -> MenuNames:
        with self.factory() as session:
            items = BrandSnapshotRepository(session).approved_menu_items()
            return MenuNames(
                (item.canonical_name, [a for a in item.aliases if isinstance(a, str)])
                for item in items
                if item.status is EvidenceStatus.VERIFIED
            )

    def _dishes_of(
        self,
        scene_id: uuid.UUID,
        names: MenuNames,
        cache: dict[uuid.UUID, frozenset[str]],
    ) -> frozenset[str]:
        """The menu dishes this scene can name: the owner's decision when one is in force, else
        what its clip text says (the one rule `verified_dishes` gives the planner too)."""
        if scene_id in cache:
            return cache[scene_id]
        found: frozenset[str] = frozenset()
        if names.terms:
            with self.factory() as session:
                row = session.execute(
                    select(Scene.source_video_id, Scene.transcript, Scene.ocr).where(
                        Scene.id == scene_id
                    )
                ).first()
                if row is not None:
                    source_id, transcript, ocr = row
                    corrections = load_corrections(session, [scene_id])
                    labels = load_owner_labels(session, corrections, scene_ids=[scene_id])
                    correction = corrections.get(scene_id)
                    found = verified_dishes(
                        self.resolver,
                        scene_clip_text(transcript, ocr),
                        names,
                        correction.removed_terms if correction else (),
                        owner=labels.dishes_for(scene_id, source_id) if labels else None,
                    )
        cache[scene_id] = found
        return found
