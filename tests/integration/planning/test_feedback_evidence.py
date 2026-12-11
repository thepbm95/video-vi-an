"""Báo sai and dish-name evidence: a removed dish is never evidence (planner, claim re-check),
format dish counts drop it, and an added dish never counts as evidence."""

import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy.orm import Session, sessionmaker
from tests.fakes.claude import FakeClaudeClient
from tests.fakes.intelligence import FakeEmbedder
from tests.helpers.brand import seed_snapshot
from tests.helpers.feedback import add_feedback, retire_feedback
from tests.helpers.planning import concept, dish_claims
from tests.helpers.render_seed import Library, seed_library, seed_timeline
from tests.helpers.scenes import make_factory, make_settings
from tests.helpers.timelines import make_draft
from tests.integration.planning.test_planning_flow import World, concepts_for, dish_timeline

from vian_studio.brand.evidence import EvidenceResolver
from vian_studio.config import Settings
from vian_studio.domain.enums import ContentPillar, FeedbackEffect, TimelineValidationStatus
from vian_studio.models import Timeline
from vian_studio.planning.claim_recheck import current_approved_indices, unverified_dish_claims
from vian_studio.planning.claim_review import APPROVALS_KEY, claim_digest
from vian_studio.planning.schemas import ConceptDraft, TimelineDraft
from vian_studio.rendering.subtitles import ApproxMeasure, TextLayouter
from vian_studio.rendering.validator import TimelineValidator

RELABEL = FeedbackEffect.RELABEL
DISH = "Cá kho tộ"


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return make_settings(tmp_path, planning_seed=7, claude_max_images=12)


@pytest.fixture
def factory(settings: Settings) -> sessionmaker[Session]:
    return make_factory(settings)


@pytest.fixture
def world(settings: Settings, factory: sessionmaker[Session]) -> World:
    return World(settings, factory, FakeEmbedder())


def remove_everywhere(world: World, right: str | None = None) -> None:
    add_feedback(world.factory, [(scene, DISH, right, RELABEL) for scene in world.scene_ids])


def test_the_planner_does_not_accept_a_removed_dish_as_evidence(world: World) -> None:
    world.scenes(20, transcript="Cá kho tộ nóng hổi")  # verified without the report
    remove_everywhere(world)
    flagged = dish_timeline(human_review=True)
    client = FakeClaudeClient(concepts_for, flagged, flagged)
    timeline = world.service(client).create_draft(ContentPillar.FOOD_CRAVING)
    assert len(client.requests) == 3 and client.remaining == 0  # the one existing repair only
    assert timeline.validation_status is TimelineValidationStatus.HUMAN_REVIEW
    assert timeline.validation_report is not None
    [reason] = timeline.validation_report["human_review_reasons"]
    assert DISH in reason


def test_format_dish_counts_drop_removed_dishes_and_never_count_added_ones(world: World) -> None:
    world.scenes(12, transcript="Cá kho tộ nóng hổi")
    service = world.service(FakeClaudeClient())
    menu = service._menu()
    assert service._library_stats(None, menu).dishes == {DISH}
    remove_everywhere(world, right="Thịt kho tàu")  # a menu dish, but added = not evidence
    assert service._library_stats(None, menu).dishes == frozenset()
    assert service._hit_dishes(service.search.search("cá kho tộ", 20), menu) == frozenset()
    draft = ConceptDraft.model_validate(concept("food_craving"))
    shortlist = service._shortlist(draft, ContentPillar.FOOD_CRAVING, frozenset(), set(), menu=menu)
    assert shortlist and all(DISH in scene.not_dishes for scene in shortlist)
    assert service._named_dishes(shortlist, menu) == frozenset()


def test_claim_recheck_follows_the_reports(
    settings: Settings, factory: sessionmaker[Session]
) -> None:
    seed_snapshot(factory, [(DISH, [])])
    library = seed_library(settings, factory, transcripts={0: "cá kho tộ nóng hổi"})
    first = library.scene_ids[0]
    timeline_id = seed_timeline(
        factory, make_draft(library.bounds, claims=dish_claims([(first, DISH)]))
    )
    resolver = EvidenceResolver(settings, factory)

    def unverified() -> frozenset[int]:
        with factory() as session:
            timeline = session.get(Timeline, timeline_id)
            assert timeline is not None
            return unverified_dish_claims(session, resolver, timeline)

    assert unverified() == frozenset()
    add_feedback(factory, [(uuid.UUID(first), DISH, None, RELABEL)])
    assert unverified() == frozenset({0})


# ------------------------------------------------- newest person wins: approval vs report

REPORTED = datetime.now(UTC) - timedelta(days=1)  # before any approval given in the test


class Approved:
    """A dish claim held for review (citing scene 0, whose text says DISH) that a person
    approved at `approved_at`."""

    def __init__(
        self, settings: Settings, factory: sessionmaker[Session], approved_at: datetime
    ) -> None:
        self.factory = factory
        seed_snapshot(factory, [(DISH, []), ("Thịt kho tàu", [])])
        self.library: Library = seed_library(
            settings, factory, transcripts={0: "cá kho tộ nóng hổi", 1: "cá kho tộ"}
        )
        self.cited = uuid.UUID(self.library.scene_ids[0])
        claims = [{**dish_claims([(str(self.cited), DISH)])[0], "human_review": True}]
        self.draft: TimelineDraft = make_draft(self.library.bounds, claims=claims)
        self.timeline_id = seed_timeline(factory, self.draft)
        with factory() as session:
            timeline = session.get(Timeline, self.timeline_id)
            assert timeline is not None
            claim = timeline.data["claims"][0]
            timeline.validation_report = {
                **(timeline.validation_report or {}),
                APPROVALS_KEY: {
                    "0": {
                        "digest": claim_digest(claim),
                        "by": "reviewer-1",
                        "at": approved_at.isoformat(),
                    }
                },
            }
            session.commit()
        self.validator = TimelineValidator(
            settings, factory, EvidenceResolver(settings, factory), TextLayouter(ApproxMeasure())
        )

    def approved(self) -> frozenset[int]:
        with self.factory() as session:
            timeline = session.get(Timeline, self.timeline_id)
            assert timeline is not None
            claims = list(timeline.data["claims"])
            return current_approved_indices(session, claims, timeline.validation_report)

    def render_errors(self) -> set[str]:
        report = self.validator.validate(self.draft, timeline_id=self.timeline_id)
        return {issue.code for issue in report.errors}

    def report(self, scene: uuid.UUID, wrong: str | None, right: str | None = None) -> uuid.UUID:
        return add_feedback(self.factory, [(scene, wrong, right, RELABEL)], created_at=REPORTED)


def test_an_approval_older_than_a_report_on_the_cited_scene_no_longer_passes(
    settings: Settings, factory: sessionmaker[Session]
) -> None:
    rig = Approved(settings, factory, approved_at=REPORTED - timedelta(hours=1))
    assert rig.approved() == frozenset({0})
    assert rig.render_errors() == set()
    lesson = rig.report(rig.cited, DISH)
    assert rig.approved() == frozenset()
    assert "unverified_dish" in rig.render_errors()
    retire_feedback(factory, lesson)  # the report no longer holds: the approval counts again
    assert rig.approved() == frozenset({0})
    assert rig.render_errors() == set()


def test_an_approval_given_after_the_report_still_passes(
    settings: Settings, factory: sessionmaker[Session]
) -> None:
    rig = Approved(settings, factory, approved_at=REPORTED + timedelta(minutes=5))
    rig.report(rig.cited, DISH)
    assert rig.approved() == frozenset({0})
    assert rig.render_errors() == set()


def test_an_older_approval_survives_reports_about_other_scenes_or_dishes(
    settings: Settings, factory: sessionmaker[Session]
) -> None:
    rig = Approved(settings, factory, approved_at=REPORTED - timedelta(hours=1))
    rig.report(uuid.UUID(rig.library.scene_ids[1]), DISH)  # a scene the claim does not cite
    rig.report(rig.cited, "Thịt kho tàu")  # another dish on the cited scene
    assert rig.approved() == frozenset({0})
    assert rig.render_errors() == set()


def test_a_later_report_that_the_scene_is_the_dish_restores_an_older_approval(
    settings: Settings, factory: sessionmaker[Session]
) -> None:
    rig = Approved(settings, factory, approved_at=REPORTED - timedelta(hours=1))
    rig.report(rig.cited, DISH)
    assert rig.approved() == frozenset()
    add_feedback(
        factory, [(rig.cited, None, DISH, RELABEL)], created_at=REPORTED + timedelta(hours=1)
    )
    assert rig.approved() == frozenset({0})
