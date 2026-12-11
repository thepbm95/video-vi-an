from pathlib import Path

import pytest
from sqlalchemy.orm import Session, sessionmaker
from tests.helpers.brand import seed_snapshot
from tests.helpers.scenes import make_factory, make_settings

from vian_studio.brand.evidence import EvidenceResolver
from vian_studio.speech.grounding import DishGuard
from vian_studio.speech.protocols import BrandMenuMissingError


@pytest.fixture
def guard(tmp_path: Path) -> DishGuard:
    settings = make_settings(tmp_path)
    factory: sessionmaker[Session] = make_factory(settings)
    seed_snapshot(factory, [("Gà", []), ("Cá kho tộ", [])])
    return DishGuard(EvidenceResolver(settings, factory), factory)


def test_single_token_dish_needs_the_exact_diacritics(guard: DishGuard) -> None:
    assert [m.canonical for m in guard.mentions("Gà rán nóng")] == ["Gà"]
    assert guard.mentions("gả con về nhà chồng") == []
    assert guard.mentions("ga ran") == []


def test_multi_token_dish_without_marks_is_still_a_mention_with_a_bad_spelling(
    guard: DishGuard,
) -> None:
    [mention] = guard.mentions("ca kho to thơm lừng")
    assert mention.canonical == "Cá kho tộ" and mention.exact_spelling is False


@pytest.fixture
def com_guard(tmp_path: Path) -> DishGuard:
    settings = make_settings(tmp_path)
    factory: sessionmaker[Session] = make_factory(settings)
    seed_snapshot(factory, [("Cơm", []), ("Mâm cơm Tràng An", [])])
    return DishGuard(EvidenceResolver(settings, factory), factory)


def test_a_set_meal_is_not_the_single_word_dish_com(com_guard: DishGuard) -> None:
    assert [m.canonical for m in com_guard.mentions("Cơm nóng")] == ["Cơm"]
    assert com_guard.mentions("Một mâm cơm đầy đủ") == []
    assert [m.canonical for m in com_guard.mentions("Mâm cơm Tràng An")] == ["Mâm cơm Tràng An"]
    assert com_guard.unverified("Một mâm cơm đầy đủ", ("Cơm",), ()) == ()


def test_single_word_dishes_that_fold_to_the_same_word_are_told_apart(tmp_path: Path) -> None:
    settings = make_settings(tmp_path)
    factory: sessionmaker[Session] = make_factory(settings)
    seed_snapshot(factory, [("Bò", []), ("Bơ", [])])  # both fold to "bo"
    guard = DishGuard(EvidenceResolver(settings, factory), factory)
    assert [m.canonical for m in guard.mentions("Bơ nóng")] == ["Bơ"]
    assert [m.canonical for m in guard.mentions("Bò nóng")] == ["Bò"]
    assert sorted(m.canonical for m in guard.mentions("Bò và bơ")) == ["Bò", "Bơ"]
    assert guard.mentions("bo nong") == []  # unmarked single word is still no mention


def test_only_the_exact_adjacent_words_mam_com_make_com_generic_in_the_guard(
    com_guard: DishGuard,
) -> None:
    for text in ("mắm cơm nóng", "mầm cơm nóng", "Cái mâm, cơm nóng"):
        assert [m.canonical for m in com_guard.mentions(text)] == ["Cơm"], text
    assert com_guard.unverified("mắm cơm nóng", ("Cơm",), ()) == ("Cơm",)


def test_with_no_approved_menu_the_guard_fails_closed(tmp_path: Path) -> None:
    settings = make_settings(tmp_path)
    factory: sessionmaker[Session] = make_factory(settings)
    guard = DishGuard(EvidenceResolver(settings, factory), factory)
    with pytest.raises(BrandMenuMissingError):
        guard.unverified("Hôm nay trời đẹp", (), ())  # not even a dish-free text passes
    seed_snapshot(factory, [])  # an approved snapshot with no dishes is no menu either
    with pytest.raises(BrandMenuMissingError):
        guard.unverified("Hôm nay trời đẹp", (), ())
    seed_snapshot(factory, [("Cá kho tộ", [])], replace_approved=True)
    assert guard.unverified("Hôm nay trời đẹp", (), ()) == ()
