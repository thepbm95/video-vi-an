"""Shaping the scene shortlist so drafts do not all start from the same scenes (phần 2 §D, §E).

Pure functions over hits ordered best first (anything with `scene_id`, `source_video_id`,
`score`): near ties are shuffled with a per-draft seed (reproducible), each source's best
`per_source` scenes lead (nothing is dropped, so the size guarantees of the planner hold), new
clips can be boosted and guaranteed a share, and keyframes go round-robin over sources.
"""

import dataclasses
import math
import random
import uuid
from collections import Counter
from collections.abc import Callable, Sequence
from typing import Protocol

from vian_studio.intelligence.scene_search import SceneHit

SHORTLIST_FLOOR = 30  # the planner adds its fallback queries only below this many scenes


class Ranked(Protocol):
    @property
    def scene_id(self) -> uuid.UUID: ...

    @property
    def source_video_id(self) -> uuid.UUID: ...

    @property
    def score(self) -> float: ...


def shuffle_near_ties[H: Ranked](
    ranked: Sequence[H], epsilon: float, rng: random.Random
) -> list[H]:
    """Shuffle runs of hits whose score is within `epsilon` of the run's best one."""
    if epsilon <= 0:
        return list(ranked)
    result: list[H] = []
    run: list[H] = []
    for hit in ranked:
        if run and run[0].score - hit.score >= epsilon:
            rng.shuffle(run)
            result += run
            run = []
        run.append(hit)
    rng.shuffle(run)
    return result + run


def diversify[H: Ranked](ranked: Sequence[H], *, per_source: int) -> list[H]:
    """Every source's best `per_source` hits first (in rank order), then all the others."""
    taken: Counter[uuid.UUID] = Counter()
    head: list[H] = []
    tail: list[H] = []
    for hit in ranked:
        if taken[hit.source_video_id] < per_source:
            taken[hit.source_video_id] += 1
            head.append(hit)
        else:
            tail.append(hit)
    return head + tail


def spread_by_source[T](items: Sequence[T], source: Callable[[T], object]) -> list[T]:
    """Round-robin over sources (in order of first appearance), keeping each source's order."""
    queues: dict[object, list[T]] = {}
    for item in items:
        queues.setdefault(source(item), []).append(item)
    result: list[T] = []
    while any(queues.values()):
        for queue in queues.values():
            if queue:
                result.append(queue.pop(0))
    return result


def boost(hits: Sequence[SceneHit], fresh: frozenset[uuid.UUID], bonus: float) -> list[SceneHit]:
    """Scenes of new clips get `bonus` added to their score ("Mới + cũ")."""
    return [
        dataclasses.replace(hit, score=hit.score + bonus) if hit.source_video_id in fresh else hit
        for hit in hits
    ]


def ensure_share[H: Ranked](
    ordered: Sequence[H], is_fresh: Callable[[H], bool], *, share: float, limit: int
) -> list[H]:
    """The first `limit` hits, with at least `ceil(share * limit)` fresh ones when that many
    exist: the lowest-ranked other hits make room for the next fresh ones."""
    chosen = list(ordered[:limit])
    want = math.ceil(share * len(chosen))
    missing = want - sum(1 for hit in chosen if is_fresh(hit))
    spare = [hit for hit in ordered[limit:] if is_fresh(hit)][: max(0, missing)]
    room = len(spare)
    for index in range(len(chosen) - 1, -1, -1):
        if room == 0:
            break
        if not is_fresh(chosen[index]):
            del chosen[index]
            room -= 1
    return chosen + spare
