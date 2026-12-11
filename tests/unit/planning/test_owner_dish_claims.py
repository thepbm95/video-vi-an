"""Owner-confirmed dishes as evidence: `verified_dishes(owner=...)` and `ClaimChecker(owner=...)`.

The owner's set is the COMPLETE answer for a scene it covers (precedence rows 1, 2): a dish in it
is verified whatever the clip text says, any other dish is not even when the text names it.
"""

from pathlib import Path

import pytest
from sqlalchemy.orm import Session, sessionmaker
from tests.helpers.brand import seed_snapshot
from tests.helpers.scenes import make_factory, make_settings

from vian_studio.brand.evidence import EvidenceResolver
from vian_studio.config import Settings
from vian_studio.domain.enums import EvidenceStatus
from vian_studio.planning.claims import ClaimChecker, MenuNames, verified_dishes

MENU = [
    ("Cá kho tộ", ["cá kho làng Vũ Đại"]),
    ("Thịt kho tàu", []),
    ("Canh chua cá lóc", []),
    ("Cơm", []),
    ("Mâm cơm Tràng An", []),
    ("Bún", []),
    ("Phở bò", []),
]
NAMES = MenuNames(MENU)
SCENE = "scene-1"
OTHER = "scene-2"
V, UNKNOWN, CONFLICT = EvidenceStatus.VERIFIED, EvidenceStatus.UNKNOWN, EvidenceStatus.CONFLICT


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


def status(
    resolver: EvidenceResolver, dish: str, text: str, owner: set[str] | None
) -> EvidenceStatus:
    checker = ClaimChecker(resolver, {SCENE: text}, owner=None if owner is None else {SCENE: owner})
    return checker.check_dish(dish, [SCENE]).status


# ---- row 1: a dish in the owner's set is verified ---------------------------------------------


def test_an_owner_dish_is_verified_on_a_scene_without_any_text(resolver: EvidenceResolver) -> None:
    assert status(resolver, "Cá kho tộ", "", None) is UNKNOWN  # today: nothing to go on
    checker = ClaimChecker(resolver, {}, owner={SCENE: {"Cá kho tộ"}})
    decision = checker.check_dish("Cá kho tộ", [SCENE])
    assert decision.status is V
    assert decision.canonical_name == "Cá kho tộ" and decision.menu_item_id is not None
    assert decision.codes == ("owner_confirmed",)
    kinds = {ref.kind for ref in decision.evidence}
    assert kinds == {"snapshot", "menu_item"}  # no invented clip-text span


def test_an_owner_dish_is_verified_whatever_the_text_says(resolver: EvidenceResolver) -> None:
    assert status(resolver, "Cá kho tộ", "Thịt kho tàu nóng hổi", {"Cá kho tộ"}) is V
    # the same text without a decision would be a conflict
    assert status(resolver, "Cá kho tộ", "Thịt kho tàu nóng hổi", None) is CONFLICT


def test_an_owner_dish_is_verified_even_when_staff_removed_it_earlier(
    resolver: EvidenceResolver,
) -> None:
    # `removed` here stands for an older Báo sai report: the owner looked later (row 4)
    checker = ClaimChecker(
        resolver,
        {SCENE: "Cá kho tộ"},
        {SCENE: ("Cá kho tộ", "cá kho làng Vũ Đại")},
        owner={SCENE: {"Cá kho tộ"}},
    )
    assert checker.check_dish("Cá kho tộ", [SCENE]).status is V


def test_an_approved_alias_of_an_owner_dish_is_verified_and_reports_the_canonical_name(
    resolver: EvidenceResolver,
) -> None:
    checker = ClaimChecker(resolver, {}, owner={SCENE: {"Cá kho tộ"}})
    decision = checker.check_dish("cá kho làng Vũ Đại", [SCENE])
    assert decision.status is V and decision.canonical_name == "Cá kho tộ"


def test_a_name_without_diacritics_stays_unverified_like_the_text_rule(
    resolver: EvidenceResolver,
) -> None:
    assert status(resolver, "ca kho to", "", {"Cá kho tộ"}) is not V
    assert status(resolver, "ca kho to", "Cá kho tộ", None) is not V  # same as today


def test_every_dish_of_a_two_dish_set_is_verified_on_its_own(resolver: EvidenceResolver) -> None:
    owner = {"Cá kho tộ", "Thịt kho tàu"}
    assert status(resolver, "Cá kho tộ", "", owner) is V
    assert status(resolver, "Thịt kho tàu", "", owner) is V
    assert status(resolver, "Phở bò", "", owner) is not V


# ---- row 2: the set is exclusive ---------------------------------------------------------------


def test_a_dish_outside_the_owner_set_is_not_verified_even_if_the_text_names_it(
    resolver: EvidenceResolver,
) -> None:
    text = "Thịt kho tàu và Cá kho tộ"
    assert status(resolver, "Thịt kho tàu", text, None) is V
    assert status(resolver, "Thịt kho tàu", text, {"Cá kho tộ"}) is UNKNOWN
    assert status(resolver, "Cá kho tộ", text, {"Cá kho tộ"}) is V


def test_not_a_dish_blocks_a_dish_the_text_names(resolver: EvidenceResolver) -> None:
    decision = ClaimChecker(resolver, {SCENE: "Cá kho tộ"}, owner={SCENE: set()}).check_dish(
        "Cá kho tộ", [SCENE]
    )
    assert decision.status is UNKNOWN and decision.codes == ("menu_only",)


def test_a_set_meal_does_not_verify_the_plain_dish_it_contains(resolver: EvidenceResolver) -> None:
    assert status(resolver, "Mâm cơm Tràng An", "", {"Mâm cơm Tràng An"}) is V
    assert status(resolver, "Cơm", "", {"Mâm cơm Tràng An"}) is not V
    assert status(resolver, "Bún", "", {"Phở bò"}) is not V


# ---- combining scenes ---------------------------------------------------------------------------


def test_scenes_without_a_decision_keep_using_their_text(resolver: EvidenceResolver) -> None:
    checker = ClaimChecker(
        resolver,
        {SCENE: "", OTHER: "Thịt kho tàu"},
        owner={SCENE: {"Cá kho tộ"}},
    )
    assert checker.check_dish("Cá kho tộ", [SCENE]).status is V
    assert checker.check_dish("Thịt kho tàu", [SCENE]).status is not V  # SCENE has a decision
    assert checker.check_dish("Thịt kho tàu", [OTHER]).status is V  # OTHER has none
    assert checker.check_dish("Thịt kho tàu", [SCENE, OTHER]).status is V


def test_a_conflicting_scene_still_wins_over_an_owner_scene(resolver: EvidenceResolver) -> None:
    checker = ClaimChecker(resolver, {OTHER: "Thịt kho tàu"}, owner={SCENE: {"Cá kho tộ"}})
    assert checker.check_dish("Cá kho tộ", [SCENE, OTHER]).status is CONFLICT


def test_owner_none_and_an_empty_owner_map_are_today_s_behaviour(
    resolver: EvidenceResolver,
) -> None:
    for text in ("Cá kho tộ nóng", "Thịt kho tàu và Cá kho tộ", "ca kho to", "món ngon", ""):
        for dish in ("Cá kho tộ", "Thịt kho tàu", "Cơm"):
            today = ClaimChecker(resolver, {SCENE: text}).check_dish(dish, [SCENE])
            assert (
                ClaimChecker(resolver, {SCENE: text}, owner=None).check_dish(dish, [SCENE]) == today
            )
            assert (
                ClaimChecker(resolver, {SCENE: text}, owner={}).check_dish(dish, [SCENE]) == today
            )


# ---- verified_dishes ---------------------------------------------------------------------------


def test_verified_dishes_with_an_owner_set_is_that_set_with_no_resolver_call() -> None:
    class Boom:
        def resolve_dish_name(self, clip_text: str | None, proposed_name: str) -> object:
            raise AssertionError("the resolver must not be called")

    boom = Boom()
    assert verified_dishes(boom, "", NAMES, owner={"Cá kho tộ"}) == {"Cá kho tộ"}  # type: ignore[arg-type]
    text = "Thịt kho tàu"
    assert verified_dishes(boom, text, NAMES, owner={"Cá kho tộ"}) == {"Cá kho tộ"}  # type: ignore[arg-type]
    assert verified_dishes(boom, text, NAMES, owner=set()) == frozenset()  # type: ignore[arg-type]
    skipped = verified_dishes(boom, "", NAMES, owner={"Cá kho tộ", "Cơm"}, skip={"Cơm"})  # type: ignore[arg-type]
    assert skipped == {"Cá kho tộ"}


def test_verified_dishes_without_an_owner_is_unchanged(resolver: EvidenceResolver) -> None:
    text = "Thịt kho tàu và Cá kho tộ"
    assert verified_dishes(resolver, text, NAMES, owner=None) == {"Thịt kho tàu", "Cá kho tộ"}
    assert verified_dishes(resolver, text, NAMES) == verified_dishes(
        resolver, text, NAMES, owner=None
    )
    removed = ("Cá kho tộ", "cá kho làng Vũ Đại")
    assert verified_dishes(resolver, text, NAMES, removed, owner=None) == {"Thịt kho tàu"}


# ---- the invariant: the list Claude sees and the check on its answer are one set ---------------

SCENES: list[tuple[str, str, set[str] | None]] = [
    ("no decision, exact text", "Thịt kho tàu và Cá kho tộ", None),
    ("no decision, no text", "", None),
    ("textless confirmed", "", {"Cá kho tộ"}),
    ("confirmed against the text", "Thịt kho tàu và Cá kho tộ", {"Phở bò"}),
    ("two confirmed", "Cơm", {"Cá kho tộ", "Thịt kho tàu"}),
    ("not a dish", "Cá kho tộ", set()),
    ("alias text, same dish confirmed", "cá kho làng Vũ Đại", {"Cá kho tộ"}),
    ("set meal confirmed", "mâm cơm gia đình", {"Mâm cơm Tràng An"}),
]


@pytest.mark.parametrize(("label", "text", "owner"), SCENES, ids=[s[0] for s in SCENES])
def test_every_dish_the_planner_lists_passes_the_checker_and_nothing_else_does(
    resolver: EvidenceResolver, label: str, text: str, owner: set[str] | None
) -> None:
    listed = verified_dishes(resolver, text, NAMES, owner=owner)
    checker = ClaimChecker(resolver, {SCENE: text}, owner=None if owner is None else {SCENE: owner})
    for dish, _aliases in MENU:
        verdict = checker.check_dish(dish, [SCENE]).status is V
        assert verdict == (dish in listed), (label, dish)
    if owner is not None:  # a decision in force: the listed dishes ARE the owner's
        assert listed == frozenset(owner)
