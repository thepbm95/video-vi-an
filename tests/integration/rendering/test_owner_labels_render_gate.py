"""The render gate (validator, `timeline_draft`) and the claim re-check follow the owner's dish
labels: a textless scene the owner confirmed is citable and verified, and the same stored draft
is blocked by the existing stale-claim path (`unverified_dish`) once the label is gone."""

import uuid
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import delete
from sqlalchemy.orm import Session, sessionmaker
from tests.helpers.brand import seed_snapshot
from tests.helpers.dish_labels import add_label
from tests.helpers.planning import dish_claims
from tests.helpers.render_seed import Library, seed_library, seed_timeline
from tests.helpers.scenes import make_factory, make_settings
from tests.helpers.timelines import make_draft

from vian_studio.brand.evidence import EvidenceResolver
from vian_studio.media.ffmpeg import FfmpegTools
from vian_studio.models import DishLabel, Timeline
from vian_studio.planning.claim_recheck import unverified_dish_claims
from vian_studio.planning.schemas import TimelineDraft
from vian_studio.rendering.service import RenderService, TimelineInvalidError
from vian_studio.rendering.validator import TimelineValidator

DISH, OTHER = "Cá kho tộ", "Thịt kho tàu"


class Rig:
    """A stored draft with one dish claim citing scene 0 (which has no text at all)."""

    def __init__(self, tmp_path: Path, claimed: str = DISH, *, text: str | None = None) -> None:
        self.settings = make_settings(tmp_path)
        self.factory: sessionmaker[Session] = make_factory(self.settings)
        seed_snapshot(self.factory, [(DISH, []), (OTHER, [])])
        self.library: Library = seed_library(
            self.settings, self.factory, scenes=8, transcripts={0: text} if text else None
        )
        self.scene = self.library.scene_ids[0]
        self.draft: TimelineDraft = make_draft(
            self.library.bounds, claims=dish_claims([(self.scene, claimed)])
        )
        self.timeline_id = seed_timeline(self.factory, self.draft)
        self.resolver = EvidenceResolver(self.settings, self.factory)
        self.validator = TimelineValidator(self.settings, self.factory, self.resolver)
        self.render = RenderService(
            self.settings, self.factory, self.validator, FfmpegTools("ffmpeg", "ffprobe")
        )

    def label(self, dishes: list[str], **where: Any) -> None:
        add_label(self.factory, dishes, **where)

    def drop(self) -> None:
        with self.factory() as session:
            session.execute(delete(DishLabel))
            session.commit()

    def codes(self) -> set[str]:
        report = self.validator.validate(self.draft, timeline_id=self.timeline_id)
        return {issue.code for issue in report.errors}

    def stale(self) -> frozenset[int]:
        with self.factory() as session:
            timeline = session.get(Timeline, self.timeline_id)
            assert timeline is not None
            return unverified_dish_claims(session, self.resolver, timeline)

    def rechecked(self) -> TimelineDraft:
        return self.render.timeline_draft(self.timeline_id)


@pytest.fixture
def rig(tmp_path: Path) -> Rig:
    return Rig(tmp_path)


def test_without_a_label_a_textless_scene_cannot_name_a_dish(rig: Rig) -> None:
    assert "unverified_dish" in rig.codes()
    assert rig.stale() == frozenset({0})
    with pytest.raises(TimelineInvalidError):
        rig.rechecked()


def test_a_confirmed_textless_scene_is_citable_and_verified_at_render_time(rig: Rig) -> None:
    rig.label([DISH], scene=uuid.UUID(rig.scene))
    assert "unverified_dish" not in rig.codes()
    assert rig.stale() == frozenset()
    rechecked = rig.rechecked()  # the schema re-check: the scene_text ref is in the evidence
    assert [c.dish_name for c in rechecked.timeline.claims] == [DISH]


def test_a_clip_default_label_reaches_the_scene(rig: Rig) -> None:
    source = rig.library.bounds[rig.scene].source_video_id
    rig.label([DISH], source=uuid.UUID(source))
    assert rig.stale() == frozenset()
    assert "unverified_dish" not in rig.codes()
    rig.rechecked()


def test_removing_the_label_blocks_the_stored_draft_by_the_existing_stale_path(rig: Rig) -> None:
    rig.label([DISH], scene=uuid.UUID(rig.scene))
    rig.rechecked()
    rig.drop()
    assert "unverified_dish" in rig.codes()
    assert rig.stale() == frozenset({0})
    with pytest.raises(TimelineInvalidError):
        rig.rechecked()


def test_a_label_for_another_dish_does_not_verify_the_claim(rig: Rig) -> None:
    rig.label([OTHER], scene=uuid.UUID(rig.scene))
    assert "unverified_dish" in rig.codes()
    assert rig.stale() == frozenset({0})
    with pytest.raises(TimelineInvalidError):
        rig.rechecked()


def test_not_a_dish_blocks_a_claim_the_text_would_have_verified(tmp_path: Path) -> None:
    rig = Rig(tmp_path, text=f"{DISH} nóng hổi")
    assert rig.stale() == frozenset() and "unverified_dish" not in rig.codes()
    rig.label([], scene=uuid.UUID(rig.scene))  # "không phải món ăn"
    assert rig.stale() == frozenset({0})
    assert "unverified_dish" in rig.codes()


def test_a_label_on_a_scene_the_claim_does_not_cite_changes_nothing(rig: Rig) -> None:
    rig.label([DISH], scene=uuid.UUID(rig.library.scene_ids[1]))
    assert rig.stale() == frozenset({0})
