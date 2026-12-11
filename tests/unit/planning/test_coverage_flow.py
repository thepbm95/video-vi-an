"""The library check wired to ideas (phase B, I4): what an idea needs, what is stored, and the
check over the real library (rejected renders and the last export are not reused)."""

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import select
from tests.fakes.intelligence import FakeEmbedder
from tests.helpers.scenes import make_factory, make_settings
from tests.integration.planning.test_planning_flow import World

from vian_studio.api.media import media_url
from vian_studio.brand.evidence import EvidenceResolver
from vian_studio.domain.enums import (
    ContentPillar,
    RenderStatus,
    ReviewDecision,
)
from vian_studio.intelligence.scene_search import SceneFilters, SceneHit
from vian_studio.models import Concept, RenderJob, Review, Scene, SceneUsage, Script, Timeline
from vian_studio.planning.coverage import (
    REASON_EXCLUDED,
    REASON_REPORTED,
    CoverageResult,
    MissingShot,
    ShotNeed,
)
from vian_studio.planning.coverage_flow import (
    ACTIONS,
    CoverageChecker,
    coverage_data,
    idea_needs,
    keyframe_url_of,
    unverified_dishes_of,
)

NOW = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)


@pytest.fixture
def world(tmp_path: Path) -> World:
    settings = make_settings(tmp_path, planning_seed=7, claude_max_images=12)
    return World(settings, make_factory(settings), FakeEmbedder())


def hit_of(scene: Scene, *, similarity: float = 0.6, lexical: float = 0.0) -> SceneHit:
    return SceneHit(
        scene_id=scene.id,
        source_video_id=scene.source_video_id,
        start_ms=scene.start_ms,
        end_ms=scene.end_ms,
        keyframes=list(scene.keyframes or []),
        transcript=scene.transcript,
        score=similarity,
        similarity=similarity,
        lexical=lexical,
        quality=0.8,
        recency=0.5,
        recent_uses=0,
    )


class EverySceneSearch:
    """Every query finds every eligible scene (best first); records what it was asked."""

    def __init__(self, hits: list[SceneHit]) -> None:
        self.hits = hits
        self.calls: list[tuple[str, SceneFilters | None]] = []

    def search(
        self, query: str, limit: int = 20, filters: SceneFilters | None = None
    ) -> list[SceneHit]:
        self.calls.append((query, filters))
        return self.hits[:limit]


def scenes_of(world: World) -> list[Scene]:
    with world.factory() as session:
        rows = list(session.scalars(select(Scene).order_by(Scene.start_ms)))
        session.expunge_all()
    return rows


def checker(world: World, hits: list[SceneHit]) -> tuple[CoverageChecker, EverySceneSearch]:
    search = EverySceneSearch(hits)
    return (
        CoverageChecker(
            world.settings, world.factory, search, EvidenceResolver(world.settings, world.factory)
        ),
        search,
    )


def need(index: int, **kwargs: Any) -> ShotNeed:
    return ShotNeed(index=index, description=f"cảnh {index}", query=f"cảnh {index}", **kwargs)


# ---- what an idea needs and what is stored -----------------------------------------------------

IDEA_DATA = {
    "origin": "user_idea",
    "idea": {
        "text": "Ý tự gõ",
        "shots": [
            {"shot_query": "nồi cá kho sôi", "duration_ms": 2500},
            {"shot_query": "tay gắp miếng cá", "needs_dish": "Cá kho tộ", "duration_ms": 3000},
        ],
        "unverified_dishes": ["Chả cá lăng"],
    },
}


def test_the_needs_of_an_idea_are_its_shots_in_the_ideas_own_words() -> None:
    first, second = idea_needs(IDEA_DATA)
    assert (first.index, first.description, first.query) == (0, "nồi cá kho sôi", "nồi cá kho sôi")
    assert (first.duration_ms, first.dish) == (2500, None)
    assert (second.index, second.dish, second.duration_ms) == (1, "Cá kho tộ", 3000)


def test_an_idea_without_shots_needs_nothing_and_a_broken_shot_is_skipped() -> None:
    assert idea_needs({}) == []
    assert idea_needs({"storyboard": {"shots": []}}) == []
    assert idea_needs({"idea": {"shots": "nope"}}) == []
    broken = {
        "idea": {"shots": [{"shot_query": ""}, {"shot_query": "bát cơm", "duration_ms": 2000}]}
    }
    [only] = idea_needs(broken)
    assert (only.index, only.description) == (1, "bát cơm")


def test_the_unverified_dishes_wait_for_the_owner_inside_the_coverage() -> None:
    assert unverified_dishes_of(IDEA_DATA) == ["Chả cá lăng"]
    assert unverified_dishes_of({}) == []
    result = CoverageResult(covered=[], missing=[])
    assert coverage_data(result, IDEA_DATA)["unverified_dishes"] == ["Chả cá lăng"]
    assert "unverified_dishes" not in coverage_data(result, {})


def test_a_choice_is_kept_only_while_shots_are_missing() -> None:
    choice = {"action": "upload", "by": "Nguoi dung A", "at": "2026-12-01T00:00:00+00:00", "shots": [1]}
    gap = CoverageResult(covered=[], missing=[MissingShot(1, "cảnh", "cảnh", "no_match")])
    assert coverage_data(gap, {}, {"choice": choice})["choice"] == choice
    assert "choice" not in coverage_data(CoverageResult([], []), {}, {"choice": choice})
    assert "choice" not in coverage_data(gap, {}, None)


def test_the_four_actions_are_the_ones_the_plan_names() -> None:
    assert ACTIONS == ("upload", "animated", "flow", "edit_idea")


def test_the_keyframe_of_a_closest_scene_is_named_like_the_media_route(world: World) -> None:
    world.scenes(1)
    [scene] = scenes_of(world)
    shown = hit_of(scene)
    shown = SceneHit(**{**shown.__dict__, "keyframes": ["a.jpg", "b.jpg", "c.jpg"]})
    assert keyframe_url_of(shown) == media_url("keyframe", scene.id, 2)
    assert keyframe_url_of(SceneHit(**{**shown.__dict__, "keyframes": []})) is None


# ---- the check over the real library -----------------------------------------------------------


def test_an_available_library_covers_every_shot_with_its_own_scene(world: World) -> None:
    world.scenes(6)
    scenes = scenes_of(world)
    run, search = checker(world, [hit_of(scene) for scene in scenes])
    result = run.check([need(0, duration_ms=2000), need(1, duration_ms=2000)])
    assert result.ok
    assert len({item.scene_id for item in result.covered}) == 2
    # no clip source given: the whole library is searched
    assert all(call[1] is not None and call[1].source_ids is None for call in search.calls)


def test_the_check_searches_inside_the_given_clips_only(world: World) -> None:
    world.scenes(6)
    source = world.sources[0]
    run, search = checker(world, [])
    run.check([need(0)], frozenset({source}))
    assert [call[1].source_ids for call in search.calls if call[1] is not None] == [
        frozenset({source})
    ]


def test_a_scene_of_a_rejected_render_does_not_cover_a_shot(world: World) -> None:
    world.scenes(2)
    first, second = scenes_of(world)
    with world.factory() as session:
        script = Script(
            concept=Concept(
                pillar=ContentPillar.FOOD_CRAVING, prompt_version="c", summary="Concept cũ"
            ),
            version=1,
            hook="h",
            body="b",
            caption="c",
        )
        timeline = Timeline(
            script=script,
            schema_version="1.0",
            data={"tracks": {"video": [{"scene_id": str(first.id)}]}},
        )
        render = RenderJob(timeline=timeline)
        session.add(render)
        session.flush()
        session.add(Review(render_id=render.id, reviewer="staff", decision=ReviewDecision.REJECTED))
        session.commit()
    run, _ = checker(world, [hit_of(first)])
    result = run.check([need(0)])
    assert not result.ok
    assert result.missing[0].reason == REASON_REPORTED
    # another scene still covers it
    other, _ = checker(world, [hit_of(first), hit_of(second)])
    assert other.check([need(0)]).covered[0].scene_id == second.id


def test_a_scene_of_the_last_approved_export_does_not_cover_a_shot(world: World) -> None:
    world.scenes(2)
    first, second = scenes_of(world)
    with world.factory() as session:
        script = Script(
            concept=Concept(
                pillar=ContentPillar.FOOD_CRAVING, prompt_version="c", summary="Concept cũ"
            ),
            version=1,
            hook="h",
            body="b",
            caption="c",
        )
        timeline = Timeline(script=script, schema_version="1.0", data={})
        render = RenderJob(timeline=timeline, status=RenderStatus.APPROVED, status_changed_at=NOW)
        session.add(render)
        session.flush()
        session.add(
            SceneUsage(scene_id=first.id, render_id=render.id, used_at=NOW, duration_ms=1000)
        )
        session.commit()
    run, _ = checker(world, [hit_of(first)])
    result = run.check([need(0)])
    assert result.missing[0].reason == REASON_EXCLUDED
    # ... unless the owner allows the same scene in two exports in a row
    world.settings.allow_consecutive_scene_reuse = True
    again, _ = checker(world, [hit_of(first)])
    assert again.check([need(0)]).ok


def test_a_shot_that_names_a_dish_needs_a_scene_verified_for_it(world: World) -> None:
    world.scenes(1, transcript="Niêu cá kho tộ sánh nước màu")
    world.scenes(1)
    named, plain = scenes_of(world)
    run, _ = checker(world, [hit_of(plain), hit_of(named)])
    result = run.check([need(0, dish="Cá kho tộ")])
    assert result.ok
    assert result.covered[0].scene_id == named.id
    nothing, _ = checker(world, [hit_of(plain)])
    assert not nothing.check([need(0, dish="Cá kho tộ")]).ok


def test_real_heavy_text_scene_is_dropped_if_clean_exists_else_covered_with_notice_unless_flow(
    world: World,
) -> None:
    from vian_studio.domain.enums import SourceOrigin
    from vian_studio.models import SourceVideo
    from vian_studio.planning.coverage import COVERED_STATUS_NOTICE, HEAVY_TEXT_NOTICE

    world.scenes(2)
    heavy, clean = scenes_of(world)
    with world.factory() as session:
        row = session.get(Scene, heavy.id)
        assert row is not None
        row.ocr = [{"text": "Chữ in sẵn rất dài", "keyframe": row.keyframes[0]}]
        session.commit()
    both, _ = checker(world, [hit_of(heavy, similarity=0.9), hit_of(clean, similarity=0.5)])
    picked_clean = both.check([need(0)])
    assert picked_clean.ok and picked_clean.covered[0].scene_id == clean.id
    assert picked_clean.covered[0].notice is None

    only_heavy, _ = checker(world, [hit_of(heavy, similarity=0.9)])
    fallback = only_heavy.check([need(0)])
    assert fallback.ok
    assert fallback.covered[0].scene_id == heavy.id
    assert fallback.covered[0].status == COVERED_STATUS_NOTICE
    assert fallback.covered[0].notice == HEAVY_TEXT_NOTICE

    # Flow clip with OCR text is exempt from the heavy-text rule
    with world.factory() as session:
        row = session.get(Scene, heavy.id)
        assert row is not None
        src = session.get(SourceVideo, row.source_video_id)
        assert src is not None
        src.origin = SourceOrigin.FLOW
        session.commit()
    flow_res = only_heavy.check([need(0)])
    assert flow_res.ok and flow_res.covered[0].notice is None
