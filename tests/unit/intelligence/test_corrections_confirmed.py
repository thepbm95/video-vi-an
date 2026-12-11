"""Báo sai removals against the owner's confirmation: an OLDER removal is overruled (row 4)."""

import uuid
from datetime import UTC, datetime, timedelta

from vian_studio.intelligence.corrections import (
    FeedbackSceneRow,
    build_corrections,
    corrected_dishes,
    evidence_dishes,
)

A, B = uuid.UUID(int=1), uuid.UUID(int=2)
MENU = [("Bò lúc lắc", ["bò lắc"]), ("Phở bò", []), ("Gà", [])]
CONFIRMED_AT = datetime(2026, 11, 10, 9, 0, tzinfo=UTC)
BEFORE, AFTER = CONFIRMED_AT - timedelta(hours=1), CONFIRMED_AT + timedelta(hours=1)
OWNER = {A: {"bo luc lac": CONFIRMED_AT}}


def relabel(
    wrong: str | None,
    right: str | None = None,
    at: datetime | None = None,
    scene: uuid.UUID = A,
) -> FeedbackSceneRow:
    return FeedbackSceneRow(scene, "relabel", wrong, right, at)


def test_a_removal_older_than_the_confirmation_is_dropped_everywhere() -> None:
    out = build_corrections([relabel("Bò lúc lắc", at=BEFORE)], MENU, OWNER)
    assert A not in out  # no removal, no `removed_terms`, no note, no `not_dishes`
    assert build_corrections([relabel("Bò lúc lắc", at=BEFORE)], MENU, OWNER) == {}


def test_a_newer_removal_is_kept_with_its_date() -> None:
    fix = build_corrections([relabel("Bò lúc lắc", at=AFTER)], MENU, OWNER)[A]
    assert fix.removed == ("Bò lúc lắc",)
    assert set(fix.removed_terms) == {"Bò lúc lắc", "bò lắc"}
    assert fix.notes() == ("không phải món Bò lúc lắc",)
    assert fix.removed_at("bò lắc") == AFTER


def test_a_removal_at_the_very_moment_of_the_confirmation_is_kept() -> None:
    fix = build_corrections([relabel("Bò lúc lắc", at=CONFIRMED_AT)], MENU, OWNER)[A]
    assert fix.removes("Bò lúc lắc")


def test_the_removal_is_matched_to_the_confirmed_dish_under_any_menu_name() -> None:
    # reported as an alias, confirmed under the canonical name (and the other way round)
    assert build_corrections([relabel("bò lắc", at=BEFORE)], MENU, OWNER) == {}
    by_alias = {A: {"bo lac": CONFIRMED_AT}}
    assert build_corrections([relabel("Bò lúc lắc", at=BEFORE)], MENU, by_alias) == {}
    # diacritics and case do not matter either
    assert build_corrections([relabel("BO LUC LAC", at=BEFORE)], MENU, OWNER) == {}


def test_only_the_confirmed_dish_on_that_scene_is_overruled() -> None:
    rows = [
        relabel("Phở bò", at=BEFORE),  # another dish
        relabel("Bò lúc lắc", at=BEFORE, scene=B),  # another scene
        relabel("Bò lúc lắc", at=BEFORE),  # confirmed: overruled
    ]
    out = build_corrections(rows, MENU, OWNER)
    assert out[A].removed == ("Phở bò",)
    assert out[B].removed == ("Bò lúc lắc",)


def test_a_removal_without_a_date_cannot_be_older_and_is_kept() -> None:
    assert build_corrections([relabel("Bò lúc lắc")], MENU, OWNER)[A].removed == ("Bò lúc lắc",)


def test_a_newer_removal_survives_an_older_one_of_the_same_dish() -> None:
    rows = [relabel("Bò lúc lắc", at=BEFORE), relabel("bò lắc", at=AFTER)]
    fix = build_corrections(rows, MENU, OWNER)[A]
    assert fix.removed == ("bò lắc",) and fix.removed_at("Bò lúc lắc") == AFTER


def test_an_overruled_removal_still_lets_its_right_dish_be_added_as_a_note() -> None:
    fix = build_corrections([relabel("Bò lúc lắc", "Phở bò", at=BEFORE)], MENU, OWNER)[A]
    assert fix.removed == () and fix.added == ("Phở bò",)
    assert fix.notes() == ("là món Phở bò",)
    assert evidence_dishes({"Phở bò"}, fix) == {"Phở bò"}  # not removed
    assert corrected_dishes({"Bò lúc lắc"}, fix) == ["Bò lúc lắc", "Phở bò"]


def test_an_overruled_removal_does_not_cancel_an_earlier_addition_of_the_same_dish() -> None:
    rows = [
        relabel(None, "Bò lúc lắc", at=BEFORE - timedelta(hours=1)),
        relabel("Bò lúc lắc", None, at=BEFORE),
    ]
    assert build_corrections(rows, MENU, OWNER)[A].added == ("Bò lúc lắc",)


def test_an_added_dish_is_still_never_evidence() -> None:
    fix = build_corrections([relabel(None, "Gà", at=AFTER)], MENU, {A: {"ga": CONFIRMED_AT}})[A]
    assert fix.added == ("Gà",) and fix.removed == ()
    assert evidence_dishes(set(), fix) == set()  # adding adds nothing to the proof


def test_a_demote_is_not_touched_by_a_confirmation() -> None:
    rows = [FeedbackSceneRow(A, "demote", None, None, BEFORE), relabel("Bò lúc lắc", at=BEFORE)]
    out = build_corrections(rows, MENU, OWNER)
    assert out[A].demoted and out[A].removed == ()


def test_without_confirmations_the_result_is_exactly_todays() -> None:
    rows = [
        relabel("Bò lúc lắc", "Phở bò", at=BEFORE),
        relabel("Gà", None, at=AFTER, scene=B),
        FeedbackSceneRow(B, "demote", None, None, AFTER),
    ]
    today = build_corrections(rows, MENU)
    assert build_corrections(rows, MENU, None) == today
    assert build_corrections(rows, MENU, {}) == today
    assert build_corrections(rows, MENU, {A: {}}) == today
    assert today[A].removed == ("Bò lúc lắc",)


def test_naive_dates_are_read_as_utc() -> None:
    rows = [relabel("Bò lúc lắc", at=BEFORE.replace(tzinfo=None))]
    assert build_corrections(rows, MENU, OWNER) == {}
