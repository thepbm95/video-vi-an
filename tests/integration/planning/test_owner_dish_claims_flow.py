"""Owner dish labels read from the database, then used by the measure and the claim checker.

Each test is a row of the precedence table of the plan (B3), run through the real loaders:
`owner_dishes_by_ref` -> `verified_dishes(owner=...)` -> `ClaimChecker(owner=...)`.
"""

import uuid
from datetime import timedelta
from pathlib import Path

import pytest
from sqlalchemy.orm import Session, sessionmaker
from tests.helpers.brand import seed_snapshot
from tests.helpers.dish_labels import T0, add_label
from tests.helpers.feedback import add_feedback
from tests.helpers.scenes import add_scene, add_source, make_factory, make_settings

from vian_studio.brand.evidence import EvidenceResolver
from vian_studio.config import Settings
from vian_studio.domain.enums import EvidenceStatus, FeedbackEffect
from vian_studio.intelligence.corrections import corrections_by_ref, removed_by_scene
from vian_studio.intelligence.dish_labels import owner_dishes_by_ref
from vian_studio.planning.claims import ClaimChecker, MenuNames, verified_dishes

MENU = [
    ("Cá kho tộ", ["cá kho làng Vũ Đại"]),
    ("Thịt kho tàu", []),
    ("Phở bò", []),
    ("Cơm", []),
]
NAMES = MenuNames(MENU)
RELABEL = FeedbackEffect.RELABEL
V = EvidenceStatus.VERIFIED


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return make_settings(tmp_path)


@pytest.fixture
def factory(settings: Settings) -> sessionmaker[Session]:
    return make_factory(settings)


@pytest.fixture
def resolver(settings: Settings, factory: sessionmaker[Session]) -> EvidenceResolver:
    seed_snapshot(factory, MENU)
    return EvidenceResolver(settings, factory)


class Outcome:
    """What the planner would show for one scene and what the claim check says about each dish."""

    def __init__(
        self,
        factory: sessionmaker[Session],
        resolver: EvidenceResolver,
        scene: uuid.UUID,
        text: str,
    ) -> None:
        ref = str(scene)
        with factory() as session:
            self.owner = owner_dishes_by_ref(session, [ref])
            removed = removed_by_scene(session, [ref])
            self.notes = corrections_by_ref(session, [ref]).get(ref)
        self.decision = ref in self.owner
        self.listed = verified_dishes(
            resolver,
            text,
            NAMES,
            removed.get(ref, ()),
            owner=self.owner.get(ref),
        )
        checker = ClaimChecker(resolver, {ref: text}, removed, owner=self.owner)
        self.verified = frozenset(
            name for name, _ in MENU if checker.check_dish(name, [ref]).status is V
        )
        # the invariant (B5.3): what is listed is exactly what the checker accepts
        if self.decision:
            assert self.verified == self.listed, (self.verified, self.listed)


def one_scene(settings: Settings, factory: sessionmaker[Session]) -> tuple[uuid.UUID, uuid.UUID]:
    source = add_source(settings, factory)
    return source, add_scene(settings, factory, source, start_ms=0)


# ---- 1: a decision in force and D in its set -----------------------------------------------------


def test_row_1_a_confirmed_dish_on_a_textless_scene_is_verified(
    settings: Settings, factory: sessionmaker[Session], resolver: EvidenceResolver
) -> None:
    _, scene = one_scene(settings, factory)
    add_label(factory, ["Cá kho tộ"], scene=scene)
    out = Outcome(factory, resolver, scene, "")
    assert out.decision and out.listed == out.verified == {"Cá kho tộ"}


def test_row_1_a_clip_default_reaches_its_scenes(
    settings: Settings, factory: sessionmaker[Session], resolver: EvidenceResolver
) -> None:
    source, scene = one_scene(settings, factory)
    add_label(factory, ["cá kho làng Vũ Đại"], source=source)  # stored under an alias
    out = Outcome(factory, resolver, scene, "")
    assert out.listed == out.verified == {"Cá kho tộ"}


# ---- 2: a decision in force, D not in its set ----------------------------------------------------


def test_row_2_the_owner_set_is_exclusive_even_over_exact_text(
    settings: Settings, factory: sessionmaker[Session], resolver: EvidenceResolver
) -> None:
    _, scene = one_scene(settings, factory)
    add_label(factory, ["Phở bò"], scene=scene)
    out = Outcome(factory, resolver, scene, "Thịt kho tàu và Cá kho tộ")
    assert out.listed == out.verified == {"Phở bò"}


def test_row_2_not_a_dish_on_a_scene_overrides_the_clip_dish_and_the_text(
    settings: Settings, factory: sessionmaker[Session], resolver: EvidenceResolver
) -> None:
    source, scene = one_scene(settings, factory)
    add_label(factory, ["Cá kho tộ"], source=source)
    add_label(factory, [], scene=scene)
    out = Outcome(factory, resolver, scene, "Cá kho tộ")
    assert out.decision and out.listed == out.verified == frozenset()


# ---- 3: a NEWER Báo sai removal suspends the dish ------------------------------------------------


def test_row_3_a_newer_removal_suspends_that_dish_and_the_others_keep_working(
    settings: Settings, factory: sessionmaker[Session], resolver: EvidenceResolver
) -> None:
    _, scene = one_scene(settings, factory)
    add_label(factory, ["Cá kho tộ", "Phở bò"], scene=scene, at=T0)
    add_feedback(
        factory, [(scene, "cá kho làng Vũ Đại", None, RELABEL)], created_at=T0 + timedelta(hours=1)
    )
    out = Outcome(factory, resolver, scene, "Cá kho tộ")
    assert out.decision
    assert out.listed == out.verified == {"Phở bò"}  # not "Cá kho tộ", though the text names it


def test_row_3_suspending_the_only_dish_leaves_nothing_nameable_but_keeps_the_decision(
    settings: Settings, factory: sessionmaker[Session], resolver: EvidenceResolver
) -> None:
    _, scene = one_scene(settings, factory)
    add_label(factory, ["Cá kho tộ"], scene=scene)
    add_feedback(factory, [(scene, "Cá kho tộ", None, RELABEL)], created_at=T0 + timedelta(hours=1))
    out = Outcome(factory, resolver, scene, "Thịt kho tàu")
    assert out.decision and out.listed == out.verified == frozenset()


# ---- 4: an OLDER removal is overruled ------------------------------------------------------------


def test_row_4_an_older_removal_is_overruled_by_the_confirmation(
    settings: Settings, factory: sessionmaker[Session], resolver: EvidenceResolver
) -> None:
    _, scene = one_scene(settings, factory)
    add_feedback(factory, [(scene, "Cá kho tộ", None, RELABEL)], created_at=T0 - timedelta(hours=1))
    add_label(factory, ["Cá kho tộ"], scene=scene, at=T0)
    out = Outcome(factory, resolver, scene, "")
    assert out.listed == out.verified == {"Cá kho tộ"}


def test_row_4_a_reconfirmation_after_a_removal_restores_the_dish(
    settings: Settings, factory: sessionmaker[Session], resolver: EvidenceResolver
) -> None:
    _, scene = one_scene(settings, factory)
    add_feedback(factory, [(scene, "Cá kho tộ", None, RELABEL)], created_at=T0)
    add_label(factory, ["Cá kho tộ"], scene=scene, at=T0 + timedelta(hours=2))
    assert Outcome(factory, resolver, scene, "").verified == {"Cá kho tộ"}


# ---- 5, 6: no decision -> today's text rules -----------------------------------------------------


def test_row_5_no_decision_and_a_removal_is_no_evidence(
    settings: Settings, factory: sessionmaker[Session], resolver: EvidenceResolver
) -> None:
    _, scene = one_scene(settings, factory)
    add_feedback(factory, [(scene, "Cá kho tộ", None, RELABEL)])
    out = Outcome(factory, resolver, scene, "Thịt kho tàu và Cá kho tộ")
    assert not out.decision and out.listed == out.verified == {"Thịt kho tàu"}


def test_row_6_no_decision_exact_text_is_verified_and_other_text_conflicts(
    settings: Settings, factory: sessionmaker[Session], resolver: EvidenceResolver
) -> None:
    _, scene = one_scene(settings, factory)
    out = Outcome(factory, resolver, scene, "Cá kho tộ")
    assert not out.decision and out.listed == out.verified == {"Cá kho tộ"}
    checker = ClaimChecker(resolver, {str(scene): "Cá kho tộ"})
    assert checker.check_dish("Phở bò", [str(scene)]).status is EvidenceStatus.CONFLICT


# ---- 7: an addition is never evidence ------------------------------------------------------------


def test_row_7_an_added_dish_is_never_evidence_with_or_without_a_decision(
    settings: Settings, factory: sessionmaker[Session], resolver: EvidenceResolver
) -> None:
    _, bare = one_scene(settings, factory)
    _, decided = one_scene(settings, factory)
    add_feedback(factory, [(bare, None, "Phở bò", RELABEL), (decided, None, "Phở bò", RELABEL)])
    add_label(factory, ["Cá kho tộ"], scene=decided)
    without = Outcome(factory, resolver, bare, "")
    assert not without.decision and without.listed == without.verified == frozenset()
    assert without.notes is not None and without.notes.added == ("Phở bò",)  # still a note
    with_label = Outcome(factory, resolver, decided, "")
    assert with_label.decision and with_label.listed == with_label.verified == {"Cá kho tộ"}
    assert with_label.notes is not None and with_label.notes.added == ("Phở bò",)


# ---- 8: an orphaned name voids the decision ------------------------------------------------------


def test_row_8_an_orphaned_name_voids_the_whole_decision_and_the_text_rules_apply(
    settings: Settings, factory: sessionmaker[Session], resolver: EvidenceResolver
) -> None:
    _, scene = one_scene(settings, factory)
    add_label(factory, ["Phở bò", "Món đã bỏ khỏi menu"], scene=scene)
    out = Outcome(factory, resolver, scene, "Cá kho tộ")
    assert not out.decision
    assert out.listed == out.verified == {"Cá kho tộ"}  # the text, not the label


def test_row_8_an_orphaned_label_on_a_textless_scene_names_nothing(
    settings: Settings, factory: sessionmaker[Session], resolver: EvidenceResolver
) -> None:
    _, scene = one_scene(settings, factory)
    add_label(factory, ["Món đã bỏ khỏi menu"], scene=scene)
    out = Outcome(factory, resolver, scene, "")
    assert not out.decision and out.listed == out.verified == frozenset()


# ---- 9: a multi-dish clip row is not inherited ---------------------------------------------------


def test_row_9_a_multi_dish_clip_row_is_not_inherited(
    settings: Settings, factory: sessionmaker[Session], resolver: EvidenceResolver
) -> None:
    source, scene = one_scene(settings, factory)
    own = add_scene(settings, factory, source, start_ms=3000)
    add_label(factory, ["Cá kho tộ", "Phở bò"], source=source)
    add_label(factory, ["Phở bò"], scene=own)
    inherits = Outcome(factory, resolver, scene, "Thịt kho tàu")
    assert not inherits.decision and inherits.listed == inherits.verified == {"Thịt kho tàu"}
    assert Outcome(factory, resolver, own, "Thịt kho tàu").listed == {"Phở bò"}
