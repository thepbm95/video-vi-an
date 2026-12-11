"""Library coverage of a storyboard (PLAN 2.2): deterministic, no AI, a fake search."""

import uuid
from collections.abc import Collection

from vian_studio.intelligence.scene_search import SceneFilters, SceneHit
from vian_studio.planning.coverage import (
    COVERED_STATUS_NOTICE,
    COVERED_STATUS_OK,
    HEAVY_TEXT_NOTICE,
    MIN_LEXICAL,
    MIN_SIMILARITY,
    REASON_DISH_UNVERIFIED,
    REASON_LOW_RELEVANCE,
    REASON_NO_MATCH,
    REASON_REPORTED,
    REASON_SCENE_TAKEN,
    REASON_TOO_SHORT,
    ShotNeed,
    check_coverage,
)

SOURCE = uuid.UUID(int=999)
GOOD = MIN_SIMILARITY + 0.2


def sid(n: int) -> uuid.UUID:
    return uuid.UUID(int=n)


def hit(
    n: int,
    *,
    similarity: float = GOOD,
    lexical: float = 0.0,
    duration_ms: int = 4000,
    score: float | None = None,
) -> SceneHit:
    return SceneHit(
        scene_id=sid(n),
        source_video_id=SOURCE,
        start_ms=0,
        end_ms=duration_ms,
        keyframes=[f"k{n}.jpg"],
        transcript=None,
        score=similarity if score is None else score,
        similarity=similarity,
        lexical=lexical,
        quality=0.8,
        recency=0.5,
        recent_uses=0,
    )


class FakeSearch:
    """query -> hits; records every call. Honours `source_ids` like the real service."""

    def __init__(self, by_query: dict[str, list[SceneHit]]) -> None:
        self.by_query = by_query
        self.calls: list[tuple[str, SceneFilters | None]] = []

    def search(
        self, query: str, limit: int = 20, filters: SceneFilters | None = None
    ) -> list[SceneHit]:
        self.calls.append((query, filters))
        hits = self.by_query.get(query, [])
        if filters is not None and filters.source_ids is not None:
            hits = [h for h in hits if h.source_video_id in filters.source_ids]
        return sorted(hits, key=lambda h: (-h.score, str(h.scene_id)))[:limit]


def need(index: int, query: str, **kwargs: object) -> ShotNeed:
    return ShotNeed(index=index, description=f"cảnh {index}", query=query, **kwargs)  # type: ignore[arg-type]


def test_every_shot_found_is_covered_and_ok() -> None:
    search = FakeSearch({"a": [hit(1)], "b": [hit(2)]})
    result = check_coverage([need(0, "a"), need(1, "b")], search)
    assert result.ok
    assert result.missing == []
    assert [(c.shot_index, c.scene_id) for c in result.covered] == [(0, sid(1)), (1, sid(2))]
    data = result.to_dict()
    assert data["ok"] is True and data["missing"] == []
    assert data["covered"][0]["scene_id"] == str(sid(1))


def test_a_shot_with_no_hit_is_missing_and_listed_verbatim() -> None:
    search = FakeSearch({"a": [hit(1)]})
    shots = [
        need(0, "a"),
        ShotNeed(index=1, description="1 cảnh cận tay cuốn chả", query="tay cuốn chả"),
    ]
    result = check_coverage(shots, search)
    assert not result.ok
    assert [c.shot_index for c in result.covered] == [0]
    (gap,) = result.missing
    assert gap.shot_index == 1
    assert gap.description == "1 cảnh cận tay cuốn chả"
    assert gap.shot_query == "tay cuốn chả"
    assert gap.reason == REASON_NO_MATCH
    assert gap.best_score is None and gap.best_scene_id is None
    assert result.to_dict()["missing"][0]["best_scene_id"] is None


def test_a_weak_match_is_missing_and_keeps_the_best_score_for_the_ui() -> None:
    weak = hit(1, similarity=MIN_SIMILARITY - 0.05, lexical=MIN_LEXICAL - 0.1, score=0.41)
    result = check_coverage(
        [need(0, "a")], FakeSearch({"a": [weak, hit(2, similarity=0.0, score=0.2)]})
    )
    (gap,) = result.missing
    assert gap.reason == REASON_LOW_RELEVANCE
    assert gap.best_score == 0.41
    assert gap.best_scene_id == sid(1)


def test_a_strong_lexical_match_alone_is_enough() -> None:
    lexical_only = hit(1, similarity=0.0, lexical=MIN_LEXICAL, score=0.5)
    assert check_coverage([need(0, "a")], FakeSearch({"a": [lexical_only]})).ok


# Calibration (task I3, 2026-12: 50 shot descriptions, top hits checked by eye on a copy of the real
# library). Wrong hits: similarity up to 0.305 and lexical up to 0.75 on absent shots, and 0.80 to
# 0.845 on generic words ("khách bước vào quán" -> a seated guest). Right hits: lexical >= 0.86
# (dish names), a few at 0.80..0.82 that are given up on purpose. These pin the measured edges.
def test_the_measured_wrong_hits_stay_missing() -> None:
    for similarity, lexical in [(0.305, 0.75), (0.21, 0.845), (0.145, 0.80)]:
        wrong = hit(1, similarity=similarity, lexical=lexical, score=0.5)
        result = check_coverage([need(0, "a")], FakeSearch({"a": [wrong]}))
        assert result.missing[0].reason == REASON_LOW_RELEVANCE, (similarity, lexical)


def test_the_measured_right_hits_are_covered() -> None:
    by_text = hit(1, similarity=0.10, lexical=0.86, score=0.5)  # "đầu bếp đảo chảo lửa", dish names
    by_picture = hit(2, similarity=0.32, lexical=0.0, score=0.5)
    assert check_coverage([need(0, "a")], FakeSearch({"a": [by_text]})).ok
    assert check_coverage([need(0, "a")], FakeSearch({"a": [by_picture]})).ok


def test_the_thresholds_lean_to_missing() -> None:
    assert MIN_SIMILARITY >= 0.31  # above the best wrong hit measured (0.305)
    assert MIN_LEXICAL > 0.845  # above the generic-word false hits measured (0.80..0.845)
    assert MIN_LEXICAL <= 0.86  # the lowest right dish-name match measured


def test_a_scene_shorter_than_the_shot_does_not_cover_it() -> None:
    search = FakeSearch({"a": [hit(1, duration_ms=1500)]})
    result = check_coverage([need(0, "a", duration_ms=3000)], search)
    assert result.missing[0].reason == REASON_TOO_SHORT
    assert result.missing[0].best_scene_id == sid(1)
    assert check_coverage([need(0, "a", duration_ms=1500)], search).ok  # exactly long enough


def test_a_reported_scene_is_dropped_and_another_one_takes_its_place() -> None:
    search = FakeSearch({"a": [hit(1, score=0.9), hit(2, score=0.5)]})
    result = check_coverage([need(0, "a")], search, reported={sid(1)})
    assert result.ok and result.covered[0].scene_id == sid(2)
    alone = check_coverage([need(0, "a")], FakeSearch({"a": [hit(1)]}), reported={sid(1)})
    assert alone.missing[0].reason == REASON_REPORTED


def test_an_excluded_scene_is_dropped_too() -> None:
    result = check_coverage([need(0, "a")], FakeSearch({"a": [hit(1)]}), excluded={sid(1)})
    assert not result.ok and result.missing[0].reason == "excluded"


def test_one_scene_never_covers_two_shots() -> None:
    search = FakeSearch({"a": [hit(1)], "b": [hit(1)]})
    result = check_coverage([need(0, "a"), need(1, "b")], search)
    assert [c.shot_index for c in result.covered] == [0]
    (gap,) = result.missing
    assert gap.shot_index == 1 and gap.reason == REASON_SCENE_TAKEN
    assert gap.best_scene_id == sid(1)  # the scene it would have used


def test_a_shared_scene_is_reassigned_when_that_covers_every_shot() -> None:
    # scene 1 fits both shots, scene 2 only shot 0 -> shot 0 must give scene 1 up
    search = FakeSearch({"a": [hit(1, score=0.9), hit(2, score=0.8)], "b": [hit(1, score=0.7)]})
    result = check_coverage([need(0, "a"), need(1, "b")], search)
    assert result.ok
    assert {c.shot_index: c.scene_id for c in result.covered} == {0: sid(2), 1: sid(1)}


def test_a_shot_that_needs_a_dish_needs_a_scene_verified_for_it() -> None:
    search = FakeSearch({"a": [hit(1, score=0.9), hit(2, score=0.6)]})
    verified: dict[uuid.UUID, Collection[str]] = {sid(1): {"Chả cá"}, sid(2): {"Bún chả"}}

    def dishes_of(scene_id: uuid.UUID) -> Collection[str]:
        return verified.get(scene_id, ())

    got = check_coverage([need(0, "a", dish="bún chả")], search, dishes_of=dishes_of)
    assert got.ok and got.covered[0].scene_id == sid(2)  # case and accents are folded
    none = check_coverage([need(0, "a", dish="Nem rán")], search, dishes_of=dishes_of)
    assert none.missing[0].reason == REASON_DISH_UNVERIFIED
    assert none.missing[0].best_scene_id == sid(1)
    # no way to verify a dish (no callable): never invented
    assert check_coverage([need(0, "a", dish="Bún chả")], search).missing[0].reason == (
        REASON_DISH_UNVERIFIED
    )


def test_a_shot_without_a_dish_ignores_dish_labels() -> None:
    search = FakeSearch({"a": [hit(1)]})
    assert check_coverage([need(0, "a")], search, dishes_of=lambda _s: ()).ok


def test_the_scope_filter_reaches_the_search_and_an_empty_query_falls_back_to_the_description() -> (
    None
):
    scope = SceneFilters(source_ids=frozenset({uuid.UUID(int=1)}))
    search = FakeSearch({"cảnh 0": [hit(1)]})
    result = check_coverage([need(0, "  ")], search, scope=scope)
    assert search.calls[0][0] == "cảnh 0"
    assert search.calls[0][1] is not None and search.calls[0][1].source_ids == scope.source_ids
    assert not result.ok  # SOURCE is outside the scope


def test_the_same_input_gives_the_same_answer() -> None:
    hits = [hit(i, score=0.5) for i in range(1, 5)]
    search = FakeSearch({"a": hits, "b": hits})
    first = check_coverage([need(0, "a"), need(1, "b")], search).to_dict()
    assert first == check_coverage([need(0, "a"), need(1, "b")], search).to_dict()


def test_keyframe_url_comes_from_the_caller_and_is_optional() -> None:
    weak = hit(1, similarity=0.01, score=0.1)
    search = FakeSearch({"a": [weak]})
    plain = check_coverage([need(0, "a")], search)
    assert plain.missing[0].best_keyframe_url is None
    linked = check_coverage(
        [need(0, "a")], search, keyframe_url=lambda h: f"/media/keyframe/{h.scene_id}/0"
    )
    assert linked.missing[0].best_keyframe_url == f"/media/keyframe/{sid(1)}/0"


def test_no_shots_is_ok_and_empty() -> None:
    result = check_coverage([], FakeSearch({}))
    assert result.ok and result.covered == [] and result.missing == []


def test_heavy_text_scene_is_skipped_when_a_clean_scene_covers_the_shot() -> None:
    search = FakeSearch({"a": [hit(1, score=0.95), hit(2, score=0.5)]})
    result = check_coverage([need(0, "a")], search, heavy_text_of=lambda s: s == sid(1))
    assert result.ok
    assert result.covered[0].scene_id == sid(2)
    assert result.covered[0].status == COVERED_STATUS_OK
    assert result.covered[0].notice is None


def test_heavy_text_scene_is_kept_with_notice_when_no_clean_scene_fits() -> None:
    weak_clean = hit(2, similarity=MIN_SIMILARITY - 0.1, lexical=0.0, score=0.1)
    search = FakeSearch({"a": [hit(1, score=0.8), weak_clean]})
    result = check_coverage([need(0, "a")], search, heavy_text_of=lambda s: s == sid(1))
    assert result.ok
    assert result.missing == []
    assert result.covered[0].scene_id == sid(1)
    assert result.covered[0].status == COVERED_STATUS_NOTICE
    assert result.covered[0].notice == HEAVY_TEXT_NOTICE
    dumped = result.to_dict()
    assert dumped["ok"] is True
    assert dumped["covered"][0]["status"] == "covered_with_notice"
    assert dumped["covered"][0]["notice"] == "AI lưu ý: cảnh có chữ in sẵn"


def test_clean_matching_prefers_all_clean_and_uses_heavy_text_only_when_needed() -> None:
    # Shot 0 has clean 1 and heavy 2; Shot 1 has clean 1 and clean 3 -> both clean (0 notices).
    both_clean = FakeSearch(
        {
            "a": [hit(1, score=0.9), hit(2, score=0.8)],
            "b": [hit(1, score=0.9), hit(3, score=0.7)],
        }
    )
    res1 = check_coverage(
        [need(0, "a"), need(1, "b")], both_clean, heavy_text_of=lambda s: s == sid(2)
    )
    assert res1.ok and all(c.notice is None for c in res1.covered)
    assert {c.shot_index: c.scene_id for c in res1.covered} == {0: sid(1), 1: sid(3)}

    # Shot 0 has clean 1 and heavy 2; Shot 1 ONLY has clean 1 -> 1 gets 1, 0 falls back to 2.
    fallback = FakeSearch({"a": [hit(1, score=0.9), hit(2, score=0.8)], "b": [hit(1, score=0.9)]})
    res2 = check_coverage(
        [need(0, "a"), need(1, "b")], fallback, heavy_text_of=lambda s: s == sid(2)
    )
    assert res2.ok
    by_shot = {c.shot_index: c for c in res2.covered}
    assert by_shot[1].scene_id == sid(1) and by_shot[1].notice is None
    assert by_shot[0].scene_id == sid(2) and by_shot[0].notice == HEAVY_TEXT_NOTICE
