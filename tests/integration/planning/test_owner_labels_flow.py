"""Owner-confirmed dish labels reach every consumer of the dish measure: the planner (library
stats, shortlist, the checker on Claude's answer), the render re-check (`timeline_draft`), the
validator, the claim re-check and the lineage.

With no label rows everything is as before: the shortlist, its prompt and the stats are the text
rule only. The end-to-end flow at the bottom is the plan's item 11 (confirm a textless scene,
plan, re-check passes; remove the label, the re-check blocks; Báo sai after the confirmation
suspends; re-confirming restores)."""

import time
import uuid
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import delete, select
from sqlalchemy.orm import Session, selectinload, sessionmaker
from tests.fakes.claude import FakeClaudeClient, block
from tests.fakes.intelligence import FakeEmbedder
from tests.helpers.brand import active_snapshot_id
from tests.helpers.dish_labels import add_label
from tests.helpers.feedback import add_feedback
from tests.helpers.planning import concept
from tests.helpers.scenes import make_factory, make_settings, quality
from tests.integration.planning.test_planning_flow import World, concepts_for, timeline_for
from tests.unit.planning.test_prompt_budget import fixed_request

from vian_studio.api.lineage import scene_dishes
from vian_studio.brand.evidence import EvidenceResolver
from vian_studio.config import Settings
from vian_studio.domain.enums import (
    ContentPillar,
    EvidenceStatus,
    FeedbackEffect,
    SourcePlatform,
    SourceStatus,
    TimelineValidationStatus,
)
from vian_studio.intelligence.corrections import removed_by_scene
from vian_studio.media.ffmpeg import FfmpegTools
from vian_studio.models import DishLabel, MenuItem, Scene, SourceVideo, Timeline
from vian_studio.planning.claim_recheck import unverified_dish_claims
from vian_studio.planning.claims import ClaimChecker, MenuNames, verified_dishes
from vian_studio.planning.formats import FORMATS
from vian_studio.planning.prompts import render_timeline_prompt
from vian_studio.planning.schemas import ConceptDraft
from vian_studio.planning.service import LibraryStats
from vian_studio.rendering.service import RenderService, TimelineInvalidError
from vian_studio.rendering.validator import TimelineValidator

KHO_TO, THIT = "Cá kho tộ", "Thịt kho tàu"  # the World's menu
RELABEL = FeedbackEffect.RELABEL
VERIFIED = EvidenceStatus.VERIFIED


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return make_settings(tmp_path, planning_seed=7, claude_max_images=12)


@pytest.fixture
def factory(settings: Settings) -> sessionmaker[Session]:
    return make_factory(settings)


@pytest.fixture
def world(settings: Settings, factory: sessionmaker[Session]) -> World:
    return World(settings, factory, FakeEmbedder())


def shortlist_of(world: World) -> tuple[Any, list[Any]]:
    service = world.service(FakeClaudeClient())
    menu = service._menu()
    draft = ConceptDraft.model_validate(concept("food_craving"))
    shortlist = service._shortlist(draft, ContentPillar.FOOD_CRAVING, frozenset(), set(), menu=menu)
    assert shortlist
    return service, shortlist


def drop_labels(factory: sessionmaker[Session]) -> None:
    with factory() as session:
        session.execute(delete(DishLabel))
        session.commit()


# ---- library stats, shortlist ---------------------------------------------------------------


def test_a_confirmed_clip_counts_toward_the_dishes_a_format_can_name(world: World) -> None:
    world.scenes(12)  # no text at all
    service = world.service(FakeClaudeClient())
    menu = service._menu()
    assert service._library_stats(None, menu).dishes == frozenset()
    add_label(world.factory, [KHO_TO], source=world.sources[0])
    add_label(world.factory, [THIT], source=world.sources[1])
    stats = service._library_stats(None, menu)
    assert stats.scenes == 12 and stats.dishes == {KHO_TO, THIT}
    hits = service.search.search("cá kho tộ", 20)
    assert service._hit_dishes(hits, menu) <= {KHO_TO, THIT}
    assert service._hit_dishes(hits, menu)  # the labelled scenes are among the hits


def test_the_shortlist_lists_the_owner_dishes_and_the_checker_is_built_from_it(
    world: World,
) -> None:
    world.scenes(12)
    add_label(world.factory, [KHO_TO], source=world.sources[0])
    source_of = {str(sid): world.sources[i % 4] for i, sid in enumerate(world.scene_ids)}
    _, shortlist = shortlist_of(world)
    labelled = {s.scene_id for s in shortlist if source_of[s.scene_id] == world.sources[0]}
    assert labelled
    for scene in shortlist:
        if scene.scene_id in labelled:
            assert scene.owner_dishes == (KHO_TO,) and scene.verified_dishes == (KHO_TO,)
        else:
            assert scene.owner_dishes is None and scene.verified_dishes == ()
    # `owner_dishes` is not in what Claude reads
    assert all("owner_dishes" not in s.to_prompt() for s in shortlist)


def test_not_a_dish_empties_verified_dishes_even_for_a_scene_whose_text_names_one(
    world: World,
) -> None:
    world.scenes(8, transcript=f"{THIT} thơm lừng")
    add_label(world.factory, [], scene=world.scene_ids[0])
    _, shortlist = shortlist_of(world)
    by_id = {s.scene_id: s for s in shortlist}
    quiet = by_id[str(world.scene_ids[0])]
    assert quiet.owner_dishes == () and quiet.verified_dishes == ()
    others = [s for s in shortlist if s.scene_id != quiet.scene_id]
    assert others and all(s.verified_dishes == (THIT,) and s.owner_dishes is None for s in others)


# ---- the invariant (plan B5.3) --------------------------------------------------------------


def test_every_verified_dish_of_every_shortlist_scene_passes_the_checker_built_from_it(
    world: World, factory: sessionmaker[Session]
) -> None:
    """The list Claude is shown and the check on its answer are one set: for each scene and each
    dish in its `verified_dishes`, `ClaimChecker(owner=...)` says VERIFIED for a claim citing it;
    and no dish outside that list is VERIFIED for a scene the owner decided."""
    world.scenes(8, transcript=f"{THIT} thơm lừng")
    world.scenes(8, transcript=f"{KHO_TO} sánh nước")
    world.scenes(8)
    add_label(factory, [KHO_TO], scene=world.scene_ids[0])  # overrules the text (THIT)
    add_label(factory, [], scene=world.scene_ids[1])  # "không phải món ăn" over the text
    add_label(factory, [THIT], scene=world.scene_ids[20])  # a textless scene
    add_label(factory, [KHO_TO], source=world.sources[3])  # a clip default
    service, shortlist = shortlist_of(world)
    with factory() as session:
        texts = {
            str(s.id): (s.transcript or "")
            for s in session.scalars(select(Scene).where(Scene.id.in_(world.scene_ids)))
        }
        removed = removed_by_scene(session, [s.scene_id for s in shortlist])
    checker = ClaimChecker(
        service.resolver,
        texts,
        removed,
        owner={s.scene_id: s.owner_dishes for s in shortlist if s.owner_dishes is not None},
    )
    seen_owner = seen_text = 0
    for scene in shortlist:
        for dish in scene.verified_dishes:
            assert checker.check_dish(dish, [scene.scene_id]).status is VERIFIED, (scene, dish)
        if scene.owner_dishes is not None:
            seen_owner += 1
            for dish in (KHO_TO, THIT):
                verified = checker.check_dish(dish, [scene.scene_id]).status is VERIFIED
                assert verified == (dish in scene.verified_dishes), (scene, dish)
        elif scene.verified_dishes:
            seen_text += 1
    assert seen_owner >= 3 and seen_text >= 1


# ---- nothing changes without labels ---------------------------------------------------------


def test_a_library_without_labels_gets_the_text_rule_and_the_same_prompt(
    world: World, factory: sessionmaker[Session]
) -> None:
    """No label rows: every shortlist scene carries what the text rule alone says (measured here
    straight from `claims.verified_dishes`), no scene has an owner decision, and the rendered
    timeline prompt is the same byte for byte as after a label was added and removed again."""
    world.scenes(6, transcript=f"{THIT} thơm lừng")
    world.scenes(6, transcript=f"{KHO_TO} sánh nước")
    world.scenes(6)
    service, shortlist = shortlist_of(world)
    names = MenuNames((e.name, list(e.aliases)) for e in service._menu())
    with factory() as session:
        rows = {
            str(s.id): s.transcript or ""
            for s in session.scalars(select(Scene).where(Scene.id.in_(world.scene_ids)))
        }
    for scene in shortlist:
        expected = verified_dishes(service.resolver, rows[scene.scene_id], names)
        assert scene.verified_dishes == tuple(sorted(expected))
        assert scene.owner_dishes is None
    request = replace(fixed_request(), shortlist=tuple(shortlist))
    before = render_timeline_prompt(request)
    assert "owner_dishes" not in before
    add_label(factory, [THIT], scene=world.scene_ids[0])
    drop_labels(factory)
    _, again = shortlist_of(world)
    assert render_timeline_prompt(replace(request, shortlist=tuple(again))) == before


def test_an_owner_dish_reaches_claude_only_through_verified_dishes(world: World) -> None:
    world.scenes(8)
    add_label(world.factory, [KHO_TO], source=world.sources[0])
    _, shortlist = shortlist_of(world)
    prompt = render_timeline_prompt(replace(fixed_request(), shortlist=tuple(shortlist)))
    assert "owner_dishes" not in prompt
    plain = render_timeline_prompt(
        replace(
            fixed_request(),
            shortlist=tuple(replace(s, owner_dishes=None) for s in shortlist),
        )
    )
    assert prompt == plain  # the field changes nothing in the prompt
    assert f'"verified_dishes": ["{KHO_TO}"]' in prompt or KHO_TO in prompt


# ---- timing ---------------------------------------------------------------------------------


def test_library_stats_over_a_big_library_stays_one_bulk_load(
    world: World, factory: sessionmaker[Session], capsys: pytest.CaptureFixture[str]
) -> None:
    """~1,250 scenes with and without labels: the loader is one read of the small table and the
    early stop (no format needs more than `cap` dishes) still ends the checks."""
    names = [f"Món số {n:03d} đặc biệt" for n in range(12)]
    snapshot_id = active_snapshot_id(factory)
    assert snapshot_id is not None
    sources: list[uuid.UUID] = []
    with factory() as session:
        for name in names:
            session.add(
                MenuItem(
                    snapshot_id=snapshot_id,
                    canonical_name=name,
                    aliases=[],
                    status=EvidenceStatus.VERIFIED,
                )
            )
        for _ in range(25):
            source = SourceVideo(
                platform=SourcePlatform.TIKTOK,
                platform_video_id=uuid.uuid4().hex[:16],
                import_status=SourceStatus.INDEXED,
            )
            session.add(source)
            session.flush()
            sources.append(source.id)
        for index in range(1250):
            session.add(
                Scene(
                    source_video_id=sources[index % 25],
                    start_ms=index * 1000,
                    end_ms=index * 1000 + 900,
                    keyframes=[],
                    transcript="Lời nói chung chung, không tên món" if index % 5 else None,
                    quality_scores=quality(),
                    analysis_version="media-v1",
                )
            )
        session.commit()
    service = world.service(FakeClaudeClient())
    entries = service._menu()

    def run() -> tuple[float, int]:
        started = time.perf_counter()
        stats = service._library_stats(None, entries)
        return time.perf_counter() - started, len(stats.dishes)

    without, dishes_without = run()
    assert dishes_without == 0
    add_label(factory, [names[0]], source=sources[0])  # one label: still a full scan
    one_label, dishes_one = run()
    assert dishes_one == 1
    for name, source in zip(names[1:], sources[1:], strict=False):  # a clip default per dish
        add_label(factory, [name], source=source)
    with_labels, dishes_with = run()
    cap = max(fmt.min_dishes for fmt in FORMATS.values())
    assert dishes_with == cap  # the early stop still ends the checks at the cap
    with capsys.disabled():
        print(
            f"\nlibrary_stats, 1250 scenes: {without * 1000:.0f} ms without labels, "
            f"{one_label * 1000:.0f} ms with 1 label (full scan), "
            f"{with_labels * 1000:.0f} ms with 12 clip labels (stops at the cap)"
        )
    assert one_label < max(0.5, without * 3)  # one small read, never a query per scene
    assert with_labels < max(0.5, without * 3)


# ---- the whole flow (plan item 11) ----------------------------------------------------------


def cite_a_confirmed_scene(request: Any) -> dict[str, Any]:
    shortlist = block(request, "shortlist")
    carriers = [s["scene_id"] for s in shortlist if s.get("verified_dishes")]
    others = [s["scene_id"] for s in shortlist if not s.get("verified_dishes")]
    dish = next(s for s in shortlist if s["scene_id"] == carriers[0])["verified_dishes"][0]
    claim = {
        "text": f"Món {dish}",
        "kind": "dish_name",
        "dish_name": dish,
        "evidence": [{"kind": "scene_text", "ref": carriers[0]}],
        "human_review": False,
    }
    return timeline_for(
        request, scene_ids=[carriers[0], *others], claims=[claim], hook=f"{dish} nóng hổi đây"
    )


def test_a_textless_confirmed_scene_is_cited_planned_rendered_blocked_suspended_restored(
    world: World, settings: Settings, factory: sessionmaker[Session]
) -> None:
    world.scenes(20)  # none of the scenes has any text
    add_label(factory, [KHO_TO], source=world.sources[0], at=datetime.now(UTC) - timedelta(days=1))
    client = FakeClaudeClient(concepts_for, cite_a_confirmed_scene)
    service = world.service(client)
    timeline = service.create_draft(ContentPillar.FOOD_CRAVING)

    # planned: one attempt, valid, the claim is verified by the owner's confirmation
    assert [r.purpose for r in client.requests] == ["concept_generate", "timeline_build"]
    assert timeline.validation_status is TimelineValidationStatus.VALID
    report = timeline.validation_report or {}
    [claim] = report["claims"]
    assert claim["status"] == "verified" and claim["codes"] == ["owner_confirmed"]
    assert "owner_dishes" not in client.requests[1].prompt
    timeline_id = timeline.id
    cited = uuid.UUID(timeline.data["claims"][0]["evidence"][0]["ref"])

    validator = TimelineValidator(settings, factory, EvidenceResolver(settings, factory))
    render = RenderService(settings, factory, validator, FfmpegTools("ffmpeg", "ffprobe"))
    resolver = validator.resolver

    def stale() -> frozenset[int]:
        with factory() as session:
            row = session.get(Timeline, timeline_id)
            assert row is not None
            return unverified_dish_claims(session, resolver, row)

    def gate_errors() -> set[str]:
        with factory() as session:
            row = session.get(Timeline, timeline_id)
            assert row is not None
            draft = render.timeline_draft(timeline_id)
        return {i.code for i in validator.validate(draft, timeline_id=timeline_id).errors}

    # render re-check: the textless scene is citable and the claim holds
    assert stale() == frozenset()
    assert "unverified_dish" not in gate_errors()
    with factory() as session:
        assert (session.get(Scene, cited) or Scene()).transcript is None

    # the label is removed: the existing stale-claim path blocks the stored draft
    drop_labels(factory)
    assert stale() == frozenset({0})
    with pytest.raises(TimelineInvalidError):
        render.timeline_draft(timeline_id)

    # confirmed again, then a Báo sai AFTER the confirmation suspends the dish: blocked again
    add_label(factory, [KHO_TO], source=world.sources[0], at=datetime.now(UTC) - timedelta(hours=2))
    assert stale() == frozenset()
    add_feedback(factory, [(cited, KHO_TO, None, RELABEL)])
    assert stale() == frozenset({0})
    with pytest.raises(TimelineInvalidError):
        render.timeline_draft(timeline_id)

    # the owner confirms again after the report: restored
    drop_labels(factory)
    add_label(factory, [KHO_TO], source=world.sources[0], at=datetime.now(UTC) + timedelta(hours=1))
    assert stale() == frozenset()
    assert "unverified_dish" not in gate_errors()


def test_lineage_shows_the_owner_dishes_and_keeps_the_claimed_ones(
    world: World, factory: sessionmaker[Session]
) -> None:
    world.scenes(4, transcript=f"{THIT} thơm lừng")
    add_label(factory, [KHO_TO], scene=world.scene_ids[0])
    with factory() as session:
        scenes = list(
            session.scalars(
                select(Scene).where(Scene.id.in_(world.scene_ids)).options(selectinload(Scene.tags))
            )
        )
        claimed = {str(world.scene_ids[0]): [THIT], str(world.scene_ids[1]): [KHO_TO]}
        dishes = scene_dishes(session, scenes, claimed)
    # confirmed: the owner's dish (tags and text skipped), the claimed one stays
    assert dishes[world.scene_ids[0]] == sorted([KHO_TO, THIT])
    # not confirmed: text and claim as before
    assert dishes[world.scene_ids[1]] == sorted([KHO_TO, THIT])
    assert dishes[world.scene_ids[2]] == [THIT]


# ---- the shortage messages point to the new way out -----------------------------------------


def test_the_dish_shortage_messages_tell_staff_they_can_confirm_dishes(world: World) -> None:
    service = world.service(FakeClaudeClient())
    stats = LibraryStats(60, frozenset({KHO_TO}))
    fmt = FORMATS["top3"]
    texts = [
        service._shortage_message(fmt, stats, None),
        service._idea_shortage_message(fmt, stats, ContentPillar.FOOD_CRAVING, None),
        service._concepts_shortage_message(fmt, stats, None),
    ]
    for text in texts:
        assert "xác nhận món cho clip ở thẻ “Xác nhận món”" in text.replace("\n", " ")
        assert "ghi đúng tên món" in text  # the older advice stays
        assert "Tên món phải ghi đúng như trong thực đơn" in text
