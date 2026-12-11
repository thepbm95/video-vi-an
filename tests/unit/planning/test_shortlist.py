import random
import uuid
from dataclasses import dataclass

from vian_studio.planning.shortlist import (
    diversify,
    ensure_share,
    shuffle_near_ties,
    spread_by_source,
)


@dataclass(frozen=True)
class Hit:
    scene_id: uuid.UUID
    source_video_id: uuid.UUID
    score: float


SOURCES = [uuid.UUID(int=100 + i) for i in range(3)]


def hits(scores: list[tuple[int, float]]) -> list[Hit]:
    """(source index, score) -> hits, best first."""
    made = [Hit(uuid.UUID(int=i), SOURCES[s], score) for i, (s, score) in enumerate(scores)]
    return sorted(made, key=lambda h: (-h.score, str(h.scene_id)))


def test_near_ties_are_shuffled_reproducibly_and_never_across_a_real_gap() -> None:
    ranked = hits([(0, 0.90), (1, 0.899), (2, 0.895), (0, 0.70), (1, 0.699)])
    first = shuffle_near_ties(ranked, 0.02, random.Random("seed:concept-1"))
    again = shuffle_near_ties(ranked, 0.02, random.Random("seed:concept-1"))
    assert first == again
    assert {h.score for h in first[:3]} == {0.90, 0.899, 0.895}
    assert {h.score for h in first[3:]} == {0.70, 0.699}
    orders = {
        tuple(h.scene_id for h in shuffle_near_ties(ranked, 0.02, random.Random(seed)))
        for seed in range(20)
    }
    assert len(orders) > 1  # different drafts see different orders
    assert shuffle_near_ties(ranked, 0.0, random.Random(1)) == ranked


def test_each_source_leads_with_at_most_n_scenes_and_nothing_is_dropped() -> None:
    ranked = hits([(0, 0.9 - i / 100) for i in range(8)] + [(1, 0.5), (2, 0.4)])
    shaped = diversify(ranked, per_source=3)
    assert len(shaped) == len(ranked) and set(shaped) == set(ranked)
    head = shaped[:5]
    assert [h.source_video_id for h in head].count(SOURCES[0]) == 3
    assert {h.source_video_id for h in head} == set(SOURCES)
    assert shaped[5:] == [h for h in ranked if h not in head]


def test_keyframes_go_round_robin_over_sources() -> None:
    items = ["a1", "a2", "a3", "b1", "c1", "b2"]
    assert spread_by_source(items, lambda item: item[0]) == ["a1", "b1", "c1", "a2", "b2", "a3"]


def test_new_clips_get_their_share_of_the_shortlist() -> None:
    ranked = hits([(0, 0.9 - i / 100) for i in range(8)] + [(1, 0.3), (1, 0.2), (1, 0.1)])
    fresh = {SOURCES[1]}
    chosen = ensure_share(ranked, lambda h: h.source_video_id in fresh, share=0.4, limit=5)
    assert len(chosen) == 5
    assert sum(h.source_video_id in fresh for h in chosen) == 2  # ceil(0.4 * 5)
    assert chosen[:3] == ranked[:3]  # the best old scenes stay, the weakest make room
    few = ensure_share(ranked, lambda h: False, share=0.4, limit=5)
    assert few == ranked[:5]  # no new clip: nothing to guarantee
