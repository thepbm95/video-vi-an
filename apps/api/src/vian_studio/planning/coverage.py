"""Library coverage of a storyboard: which shots the scene library can fill (PLAN 2.2).

Deterministic and AI-free. Each shot is searched (`SceneSearchService.search`, within the same
scope the planner's shortlist uses) and a hit covers the shot only when ALL of these hold:

- relevance: `similarity >= MIN_SIMILARITY` or `lexical >= MIN_LEXICAL` (the thresholds lean
  towards "missing": a wrong "covered" sends a bad scene to the timeline, a wrong "missing"
  only asks staff to look; calibrated by task I3, see the comment on the constants below);
- the scene is not excluded (an earlier export) nor reported (Báo sai / rejected render);
- the scene is at least as long as the shot (`ShotNeed.duration_ms`);
- when the shot names a dish: that dish is verified for the scene (`dishes_of`, the owner's
  "Xác nhận món" or the clip text). Nothing is invented: no `dishes_of` means unverified.

One library scene covers at most one shot: shots are matched to distinct scenes (a maximum
matching, best scores first, so a shared scene is handed to the shot that has no other choice).
Search itself already drops blocked or superseded scenes and applies Báo sai text corrections.

The answer is `CoverageResult`; `to_dict()` is the JSON stored in `Concept.data["coverage"]`:
`{ok, covered[{shot_index, description, shot_query, scene_id, score}], missing[{shot_index,
description, shot_query, best_score, best_scene_id, best_keyframe_url, reason}]}`. `reason` is a
code (`REASON_*`), the web turns it into a sentence. `best_score` is the search score (0..1) of the
best-ranked hit, or None when the search found nothing.
"""

import uuid
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Protocol

from vian_studio.db import fold_text
from vian_studio.intelligence.scene_search import SceneFilters, SceneHit
from vian_studio.sources.frame_text import HEAVY_TEXT_NOTICE

COVERED_STATUS_OK = "covered"
COVERED_STATUS_NOTICE = "covered_with_notice"

__all__ = [
    "COVERAGE_SEARCH_LIMIT",
    "COVERED_STATUS_NOTICE",
    "COVERED_STATUS_OK",
    "HEAVY_TEXT_NOTICE",
    "MIN_LEXICAL",
    "MIN_SIMILARITY",
    "REASON_DISH_UNVERIFIED",
    "REASON_EXCLUDED",
    "REASON_LOW_RELEVANCE",
    "REASON_NO_MATCH",
    "REASON_REPORTED",
    "REASON_SCENE_TAKEN",
    "REASON_TOO_SHORT",
    "CoverageResult",
    "CoveredShot",
    "MissingShot",
    "SceneSearcher",
    "ShotNeed",
    "check_coverage",
]

# Calibrated in task I3 (2026-12) on a copy of the real library (1256 scenes, 135 clips, all food
# and restaurant footage): 50 Vietnamese shot descriptions (21 present, 15 absent, 14 doubtful),
# each one's top 40 hits looked at by eye. Script and table: dieu-phoi/giai-doan-b/I3/.
# - Similarity (CLIP cosine) barely separates: right hits sit at 0.17..0.32, wrong ones reach
#   0.305, because every scene is food or restaurant. So it is only a fallback for clips that have
#   no tags or text yet: 0.32 is above every wrong hit measured.
# - Lexical (query words found in tags, transcript, OCR) is the real signal: it is high when the
#   query names a dish or object the analysis tagged. Wrong hits peaked at 0.75 on the absent
#   shots, but generic words ("khách", "trong", "bếp") lift unrelated scenes to 0.80..0.845
#   (seen: "khách bước vào quán" -> a seated guest, "người rửa bát" -> a pot of thịt kho). Right
#   hits were >= 0.86, except three at 0.80..0.82 (gỏi cuốn, đèn lồng, tranh treo tường). 0.85 gives
#   those up on purpose: a wrong "covered" is the costlier mistake.
# At (0.32, 0.85): 0 of 15 absent shots reported as covered, 17 of 21 present shots covered (the
# 4 missed show their closest scene to staff). The old guess (0.28, 0.6) reported 9 of 15 absent
# shots as covered. Margins are thin: re-run the calibration when the library or the tagger changes.
MIN_SIMILARITY = 0.32
MIN_LEXICAL = 0.85
# Hits fetched per shot: enough that excluded or too-short ones do not crowd out the rest.
COVERAGE_SEARCH_LIMIT = 40

REASON_NO_MATCH = "no_match"  # the search found nothing at all
REASON_LOW_RELEVANCE = "low_relevance"  # the best hit does not look enough like the shot
REASON_EXCLUDED = "excluded"  # the only fitting scenes were used in an earlier export
REASON_REPORTED = "reported"  # the only fitting scenes were reported (Báo sai / rejected)
REASON_TOO_SHORT = "too_short"  # the fitting scenes are shorter than the shot
REASON_DISH_UNVERIFIED = "dish_unverified"  # the shot names a dish no fitting scene is verified for
REASON_SCENE_TAKEN = "scene_taken"  # every fitting scene already covers another shot


class SceneSearcher(Protocol):
    """What the check needs of `SceneSearchService` (tests pass a fake)."""

    def search(
        self, query: str, limit: int = 20, filters: SceneFilters | None = None
    ) -> list[SceneHit]: ...


@dataclass(frozen=True)
class ShotNeed:
    """One shot the storyboard needs a library scene for."""

    index: int
    description: str  # shown to staff verbatim when the shot is missing
    query: str  # search phrase; the description is used when it is blank
    duration_ms: int | None = None  # a scene must last at least this long
    dish: str | None = None  # a menu dish the scene must be verified for


@dataclass(frozen=True)
class CoveredShot:
    shot_index: int
    description: str
    shot_query: str
    scene_id: uuid.UUID
    score: float
    status: str = COVERED_STATUS_OK
    notice: str | None = None

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "shot_index": self.shot_index,
            "description": self.description,
            "shot_query": self.shot_query,
            "scene_id": str(self.scene_id),
            "score": self.score,
        }
        if self.status != COVERED_STATUS_OK:
            out["status"] = self.status
        if self.notice is not None:
            out["notice"] = self.notice
        return out


@dataclass(frozen=True)
class MissingShot:
    shot_index: int
    description: str
    shot_query: str
    reason: str
    best_score: float | None = None
    best_scene_id: uuid.UUID | None = None
    best_keyframe_url: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "shot_index": self.shot_index,
            "description": self.description,
            "shot_query": self.shot_query,
            "best_score": self.best_score,
            "best_scene_id": str(self.best_scene_id) if self.best_scene_id else None,
            "best_keyframe_url": self.best_keyframe_url,
            "reason": self.reason,
        }


@dataclass(frozen=True)
class CoverageResult:
    covered: list[CoveredShot]
    missing: list[MissingShot]

    @property
    def ok(self) -> bool:
        return not self.missing

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "covered": [item.to_dict() for item in self.covered],
            "missing": [item.to_dict() for item in self.missing],
        }


def _score(hit: SceneHit) -> float:
    return round(min(1.0, max(0.0, hit.score)), 4)


def _folded_dishes(dishes: Collection[str]) -> frozenset[str]:
    return frozenset(fold_text(name) or "" for name in dishes) - {""}


def _failure(
    hit: SceneHit,
    need: ShotNeed,
    *,
    min_similarity: float,
    min_lexical: float,
    excluded: Collection[uuid.UUID],
    reported: Collection[uuid.UUID],
    dishes_of: Callable[[uuid.UUID], Collection[str]] | None,
) -> str | None:
    """Why `hit` cannot cover `need` (the first failing check), None when it can."""
    if hit.scene_id in reported:
        return REASON_REPORTED
    if hit.scene_id in excluded:
        return REASON_EXCLUDED
    if hit.similarity < min_similarity and hit.lexical < min_lexical:
        return REASON_LOW_RELEVANCE
    if need.duration_ms is not None and hit.end_ms - hit.start_ms < need.duration_ms:
        return REASON_TOO_SHORT
    dish = fold_text(need.dish) if need.dish else None
    if dish and (dishes_of is None or dish not in _folded_dishes(dishes_of(hit.scene_id))):
        return REASON_DISH_UNVERIFIED
    return None


def _match(
    clean_candidates: Sequence[Sequence[SceneHit]],
    all_candidates: Sequence[Sequence[SceneHit]] | None = None,
) -> dict[int, SceneHit]:
    """Shot position -> scene, no scene used twice, preferring clean scenes and falling back to
    heavy-text scenes only when no clean scene covers a shot."""
    owner: dict[uuid.UUID, int] = {}  # scene -> shot position holding it

    def place(position: int, seen: set[uuid.UUID], pool: Sequence[Sequence[SceneHit]]) -> bool:
        for hit in pool[position]:
            if hit.scene_id in seen:
                continue
            seen.add(hit.scene_id)
            holder = owner.get(hit.scene_id)
            if holder is None or place(holder, seen, pool):
                owner[hit.scene_id] = position
                return True
        return False

    for position in range(len(clean_candidates)):
        place(position, set(), clean_candidates)
    pool = all_candidates if all_candidates is not None else clean_candidates
    if all_candidates is not None:
        matched = set(owner.values())
        for position in range(len(all_candidates)):
            if position not in matched and place(position, set(), all_candidates):
                matched = set(owner.values())
    by_scene = {hit.scene_id: hit for options in pool for hit in options}
    return {position: by_scene[scene_id] for scene_id, position in owner.items()}


def check_coverage(
    shots: Sequence[ShotNeed],
    search: SceneSearcher,
    *,
    scope: SceneFilters | None = None,
    excluded: Collection[uuid.UUID] = (),
    reported: Collection[uuid.UUID] = (),
    dishes_of: Callable[[uuid.UUID], Collection[str]] | None = None,
    heavy_text_of: Callable[[uuid.UUID], bool] | None = None,
    keyframe_url: Callable[[SceneHit], str | None] | None = None,
    attached: Mapping[int, uuid.UUID] | None = None,
    min_similarity: float = MIN_SIMILARITY,
    min_lexical: float = MIN_LEXICAL,
    limit: int = COVERAGE_SEARCH_LIMIT,
) -> CoverageResult:
    """Which `shots` the library covers and which it lacks.

    `scope` is the planner's `SceneFilters` (source scope); `excluded` are scenes of an earlier
    export and `reported` scenes staff reported or rejected; `dishes_of(scene_id)` gives the
    dishes verified for a scene (the owner's decision or the clip text); `heavy_text_of(scene_id)`
    marks real-clip scenes with heavy burned-in text (skipped while clean scenes cover the shot,
    kept with a notice when no clean scene does); `keyframe_url(hit)` names the keyframe shown
    for a missing shot's closest scene.

    `attached` (shot index -> scene) are the animated scenes made for one shot (`animated_attach`):
    such a shot is covered by its own scene without a search (a card has nothing to match by
    meaning), and that scene covers no other shot.
    """
    ordered = sorted(shots, key=lambda shot: shot.index)
    own = {
        index: scene
        for index, scene in (attached or {}).items()
        if index in {s.index for s in ordered}
    }
    taken = frozenset(own.values())
    ranked: list[list[SceneHit]] = []
    clean_candidates: list[list[SceneHit]] = []
    all_candidates: list[list[SceneHit]] = []
    failures: list[dict[uuid.UUID, str | None]] = []
    for need in ordered:
        query = need.query.strip() or need.description.strip()
        hits = search.search(query, limit, scope) if query and need.index not in own else []
        hits = sorted(
            (hit for hit in hits if hit.scene_id not in taken),
            key=lambda hit: (-hit.score, str(hit.scene_id)),
        )
        why = {
            hit.scene_id: _failure(
                hit,
                need,
                min_similarity=min_similarity,
                min_lexical=min_lexical,
                excluded=excluded,
                reported=reported,
                dishes_of=dishes_of,
            )
            for hit in hits
        }
        valid = [hit for hit in hits if why[hit.scene_id] is None]
        if heavy_text_of is None:
            clean_hits, text_hits = valid, []
        else:
            clean_hits = [hit for hit in valid if not heavy_text_of(hit.scene_id)]
            text_hits = [hit for hit in valid if heavy_text_of(hit.scene_id)]
        ranked.append(hits)
        failures.append(why)
        clean_candidates.append(clean_hits)
        all_candidates.append(clean_hits + text_hits)
    assigned = _match(clean_candidates, all_candidates if heavy_text_of is not None else None)

    covered: list[CoveredShot] = []
    missing: list[MissingShot] = []
    for position, need in enumerate(ordered):
        query = need.query.strip() or need.description.strip()
        if need.index in own:
            covered.append(CoveredShot(need.index, need.description, query, own[need.index], 1.0))
            continue
        chosen = assigned.get(position)
        if chosen is not None:
            noticed = heavy_text_of is not None and heavy_text_of(chosen.scene_id)
            covered.append(
                CoveredShot(
                    need.index,
                    need.description,
                    query,
                    chosen.scene_id,
                    _score(chosen),
                    status=COVERED_STATUS_NOTICE if noticed else COVERED_STATUS_OK,
                    notice=HEAVY_TEXT_NOTICE if noticed else None,
                )
            )
            continue
        if all_candidates[position]:  # fitting scenes exist, other shots hold them
            best, reason = all_candidates[position][0], REASON_SCENE_TAKEN
        elif ranked[position]:
            best = ranked[position][0]
            reason = failures[position][best.scene_id] or REASON_NO_MATCH
        else:
            missing.append(MissingShot(need.index, need.description, query, REASON_NO_MATCH))
            continue
        missing.append(
            MissingShot(
                need.index,
                need.description,
                query,
                reason,
                best_score=_score(best),
                best_scene_id=best.scene_id,
                best_keyframe_url=keyframe_url(best) if keyframe_url else None,
            )
        )
    return CoverageResult(covered, missing)
