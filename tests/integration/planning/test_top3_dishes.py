"""Top 3 has no dead end: it is offered only when three dishes can be NAMED (verified by the clip
text, the check a dish_name claim gets), the planner is told which scene carries which verified
name, and the one repair steers it to those names (the 2026-11-11 case)."""

from pathlib import Path
from typing import Any

import pytest
from sqlalchemy.orm import Session, sessionmaker
from tests.fakes.claude import FakeClaudeClient, block
from tests.fakes.intelligence import FakeEmbedder
from tests.helpers.brand import active_snapshot_id
from tests.helpers.planning import concept, dish_claims
from tests.helpers.scenes import make_factory, make_settings
from tests.integration.planning.test_planning_flow import World, concepts_for, timeline_for

from vian_studio.config import Settings
from vian_studio.domain.enums import (
    ConceptStatus,
    ContentPillar,
    EvidenceStatus,
    TimelineValidationStatus,
)
from vian_studio.models import Concept, MenuItem
from vian_studio.planning.claude_client import ClaudeRequest
from vian_studio.planning.formats import FORMATS
from vian_studio.planning.service import NotEnoughScenesError

# The World's menu has KHO_TO and THIT; the tests add CANH and CUA.
KHO_TO, THIT, CANH, CUA = "Cá kho tộ", "Thịt kho tàu", "Canh chua cá lóc", "Canh cua mồng tơi"
PER_GROUP = 8


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return make_settings(tmp_path, planning_seed=7, claude_max_images=12)


@pytest.fixture
def factory(settings: Settings) -> sessionmaker[Session]:
    return make_factory(settings)


@pytest.fixture
def world(settings: Settings, factory: sessionmaker[Session]) -> World:
    return World(settings, factory, FakeEmbedder())


def add_menu(world: World, names: list[str]) -> None:
    """More dishes in the approved menu snapshot the World seeded."""
    snapshot_id = active_snapshot_id(world.factory)
    assert snapshot_id is not None
    with world.factory() as session:
        for name in names:
            session.add(
                MenuItem(
                    snapshot_id=snapshot_id,
                    canonical_name=name,
                    aliases=[],
                    status=EvidenceStatus.VERIFIED,
                )
            )
        session.commit()


def library(world: World, *, third_verified: bool) -> None:
    """Scenes that name THIT and CANH exactly, a third group that names KHO_TO exactly or only
    without diacritics ("ca kho to": the loose matcher finds the dish, the claim check does
    not), and scenes without any text."""
    add_menu(world, [CANH, CUA])
    world.scenes(PER_GROUP, transcript=f"{THIT} thơm lừng")
    world.scenes(PER_GROUP, transcript=f"{CANH} nóng hổi")
    world.scenes(PER_GROUP, transcript=f"{KHO_TO} sánh nước" if third_verified else "ca kho to")
    world.scenes(PER_GROUP)


def test_top3_is_not_offered_when_the_third_dish_is_only_loosely_named(world: World) -> None:
    library(world, third_verified=False)
    client = FakeClaudeClient()
    service = world.service(client)
    stats = service._library_stats(None, service._menu())
    assert stats.dishes == {THIT, CANH}  # "ca kho to" is a look-alike, not the menu name
    assert not service._feasible(FORMATS["top3"], stats, None)
    expected = "ít nhất 3 món khác nhau; kho clip mới có 2 món"
    with pytest.raises(NotEnoughScenesError, match=expected):
        service.create_draft(video_format="top3")
    assert client.requests == []


def test_top3_is_offered_when_three_dishes_are_verified(world: World) -> None:
    library(world, third_verified=True)
    client = FakeClaudeClient(concepts_for, timeline_for)
    service = world.service(client)
    assert service._library_stats(None, service._menu()).dishes == {KHO_TO, THIT, CANH}
    service.create_draft(ContentPillar.FOOD_CRAVING)
    offered = [o["key"] for o in block(client.requests[0], "format_options")]
    assert "top3" in offered


def test_a_stored_top3_idea_is_refused_before_any_claude_call_without_three_verified_dishes(
    world: World,
) -> None:
    library(world, third_verified=False)
    with world.factory() as session:
        idea = Concept(
            pillar=ContentPillar.FOOD_CRAVING,
            prompt_version="concept-v1",
            summary="s",
            data=concept("food_craving", format="top3"),
            status=ConceptStatus.PROPOSED,
        )
        session.add(idea)
        session.commit()
        idea_id = idea.id
    client = FakeClaudeClient()
    with pytest.raises(NotEnoughScenesError) as excinfo:
        world.service(client).script_existing_concept(idea_id)
    assert "ít nhất 3 món khác nhau; mới tìm được 2 món" in str(excinfo.value)
    assert client.requests == []


# ---- the 2026-11-11 case ----------------------------------------------------------------------


def top3_answer(request: ClaudeRequest, *, third: str) -> Any:
    """A Top 3 answer from the shortlist. Items 1 and 2 name KHO_TO and THIT from scenes whose
    `verified_dishes` carry them; item 3 is `third`: CUA from scenes that only show "Canh cua"
    (the name is only partly there), or any other dish from the scenes that carry it."""
    shortlist = block(request, "shortlist")
    carrying: dict[str, list[str]] = {}
    for scene in shortlist:
        for dish in scene.get("verified_dishes", []):
            carrying.setdefault(dish, []).append(scene["scene_id"])
    carrying[CUA] = [s["scene_id"] for s in shortlist if "Canh cua" in (s["transcript"] or "")]
    plain = [s["scene_id"] for s in shortlist if not s["transcript"]]
    items = [(dish, carrying[dish][:2]) for dish in (KHO_TO, THIT, third)]
    scene_ids = [plain[0], *(scene for _, scenes in items for scene in scenes), plain[1]]
    claims = dish_claims([(scenes[0], dish) for dish, scenes in items])
    return timeline_for(request, scene_ids=scene_ids, claims=claims)


def test_the_repair_steers_top3_to_a_verified_name_instead_of_the_dead_end(world: World) -> None:
    library(world, third_verified=True)
    world.scenes(PER_GROUP, transcript="Canh cua nóng")  # only a part of "Canh cua mồng tơi"
    client = FakeClaudeClient(
        concepts_for,
        lambda request: top3_answer(request, third=CUA),  # attempt 1: the partial name
        lambda request: top3_answer(request, third=CANH),  # attempt 2: a name from verified_dishes
    )
    timeline = world.service(client).create_draft(video_format="top3")

    assert [r.purpose for r in client.requests] == [
        "concept_generate",
        "timeline_build",
        "timeline_build",
    ]
    # The shortlist says which scene carries which verified name; no name, no field.
    shortlist = block(client.requests[1], "shortlist")
    named = {tuple(s["verified_dishes"]) for s in shortlist if "verified_dishes" in s}
    assert named == {(KHO_TO,), (THIT,), (CANH,)}  # the "Canh cua" scenes carry none
    assert all("verified_dishes" not in s for s in shortlist if not s["transcript"])
    partly_named = [s for s in shortlist if "Canh cua" in (s["transcript"] or "")]
    assert partly_named and all("verified_dishes" not in s for s in partly_named)
    assert "verified_dishes của CHÍNH cảnh" in client.requests[1].prompt
    # The repair prompt shows the Top 3 way out, not the dead end.
    repair = client.requests[2].prompt
    assert "clip_menu_partial" in repair  # the error
    assert "đổi tên món sang một tên có trong verified_dishes" in repair
    assert "đặt human_review" not in repair
    assert "remove or replace the dish name" not in repair and "omit the dish name" not in repair
    # The repaired answer is a clean, verified Top 3.
    assert timeline.validation_status is TimelineValidationStatus.VALID
    report = timeline.validation_report or {}
    assert report["kept_attempt"] == 2 and report["human_review_reasons"] == []
    assert {c["canonical_name"] for c in report["claims"]} == {KHO_TO, THIT, CANH}
    assert all(c["status"] == "verified" for c in report["claims"])


def test_other_formats_keep_their_repair_advice_and_do_not_get_the_top3_rules(
    world: World,
) -> None:
    library(world, third_verified=True)
    client = FakeClaudeClient(concepts_for, timeline_for)
    world.service(client).create_draft(video_format="guest_pov")
    prompt = client.requests[1].prompt
    assert "Cần 3 món khác nhau" not in prompt
    shortlist = block(client.requests[1], "shortlist")
    assert any("verified_dishes" in s for s in shortlist)  # the field is for every format
