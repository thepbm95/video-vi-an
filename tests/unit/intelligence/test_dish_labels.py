"""Owner dish labels: which row decides a scene and what it means against today's menu."""

import uuid
from datetime import UTC, datetime, timedelta
from typing import Literal

from vian_studio.intelligence.corrections import (
    FeedbackSceneRow,
    SceneCorrection,
    build_corrections,
)
from vian_studio.intelligence.dish_labels import (
    LabelRow,
    MenuIndex,
    OwnerLabels,
    effective_row,
    resolve_label,
)
from vian_studio.intelligence.text import dish_key

MENU = [("Bò lúc lắc", ["bò lắc"]), ("Phở bò", []), ("Cá kho tộ", ["cá kho làng Vũ Đại"])]
T0 = datetime(2026, 11, 10, 9, 0, tzinfo=UTC)
A, SRC = uuid.UUID(int=1), uuid.UUID(int=100)


def row(*dishes: str, level: Literal["scene", "clip"] = "scene", at: datetime = T0) -> LabelRow:
    return LabelRow(level=level, dishes=dishes, confirmed_at=at)


def removal(dish: str, at: datetime) -> SceneCorrection:
    return build_corrections([FeedbackSceneRow(A, "relabel", dish, None, at)], MENU)[A]


def test_dish_key_lives_in_text_and_is_still_exported_by_corrections() -> None:
    from vian_studio.intelligence import corrections, text

    assert corrections.dish_key is text.dish_key is dish_key
    assert dish_key("Bò  Lúc LẮC") == "bo luc lac"


# ---- which row decides -----------------------------------------------------------------------


def test_scene_row_beats_clip_row() -> None:
    scene, clip = row("Phở bò"), row("Bò lúc lắc", level="clip")
    assert effective_row(scene, clip) is scene


def test_an_empty_scene_row_beats_a_clip_dish() -> None:
    scene, clip = row(), row("Bò lúc lắc", level="clip")
    chosen = effective_row(scene, clip)
    assert chosen is scene and chosen.dishes == ()


def test_a_single_dish_clip_row_is_inherited_and_so_is_an_empty_one() -> None:
    clip = row("Bò lúc lắc", level="clip")
    assert effective_row(None, clip) is clip
    empty = row(level="clip")
    assert effective_row(None, empty) is empty


def test_a_multi_dish_clip_row_is_never_inherited() -> None:
    assert effective_row(None, row("Bò lúc lắc", "Phở bò", level="clip")) is None


def test_a_scene_row_still_wins_over_a_multi_dish_clip_row() -> None:
    scene = row("Phở bò")
    assert effective_row(scene, row("Bò lúc lắc", "Phở bò", level="clip")) is scene


def test_no_rows_no_decision() -> None:
    assert effective_row(None, None) is None


# ---- what a row means ------------------------------------------------------------------------


def test_stored_names_map_to_current_canonical_names_through_aliases() -> None:
    label = resolve_label(row("bò lắc", "pho bo"), MENU)
    assert label.decision and label.dishes == {"Bò lúc lắc", "Phở bò"}
    assert not label.orphaned and not label.suspended and not label.needs_reconfirm


def test_canonical_name_wins_over_an_alias_of_another_item() -> None:
    menu = [("Gỏi", ["Phở bò"]), ("Phở bò", [])]
    assert resolve_label(row("Phở bò"), menu).dishes == {"Phở bò"}


def test_a_renamed_dish_without_alias_is_orphaned_and_voids_the_whole_decision() -> None:
    label = resolve_label(row("Phở bò", "Bún đã bỏ khỏi menu"), MENU)
    assert not label.decision
    assert label.orphaned == ("Bún đã bỏ khỏi menu",)
    assert label.dishes == frozenset() and label.needs_reconfirm


def test_a_renamed_dish_that_kept_its_old_name_as_alias_is_not_orphaned() -> None:
    menu = [("Bò lúc lắc sốt tiêu", ["Bò lúc lắc"])]
    label = resolve_label(row("Bò lúc lắc"), menu)
    assert label.decision and label.dishes == {"Bò lúc lắc sốt tiêu"}


def test_no_menu_orphans_everything() -> None:
    assert not resolve_label(row("Phở bò"), []).decision


def test_an_empty_row_is_a_decision_with_no_dish() -> None:
    label = resolve_label(row(), MENU)
    assert label.decision and label.no_dish and label.dishes == frozenset()
    assert not resolve_label(row("Phở bò"), MENU).no_dish


def test_a_newer_removal_suspends_that_dish_only_and_the_decision_stays() -> None:
    fix = removal("Bò lúc lắc", T0 + timedelta(hours=1))
    label = resolve_label(row("Bò lúc lắc", "Phở bò"), MENU, fix)
    assert label.decision and label.dishes == {"Phở bò"}
    assert label.suspended == ("Bò lúc lắc",) and label.needs_reconfirm


def test_a_suspended_only_dish_leaves_an_exclusive_empty_set() -> None:
    label = resolve_label(row("Bò lúc lắc"), MENU, removal("bò lắc", T0 + timedelta(minutes=1)))
    assert label.decision and label.dishes == frozenset() and not label.no_dish


def test_an_older_removal_does_not_suspend() -> None:
    fix = removal("Bò lúc lắc", T0 - timedelta(hours=1))
    label = resolve_label(row("Bò lúc lắc"), MENU, fix)
    assert label.dishes == {"Bò lúc lắc"} and not label.suspended


def test_a_removal_at_the_very_moment_of_the_confirmation_does_not_suspend() -> None:
    label = resolve_label(row("Bò lúc lắc"), MENU, removal("Bò lúc lắc", T0))
    assert label.dishes == {"Bò lúc lắc"}


def test_a_removal_of_another_dish_or_an_addition_changes_nothing() -> None:
    fix = build_corrections(
        [FeedbackSceneRow(A, "relabel", "Phở bò", "Cá kho tộ", T0 + timedelta(hours=1))], MENU
    )[A]
    assert resolve_label(row("Bò lúc lắc"), MENU, fix).dishes == {"Bò lúc lắc"}
    assert resolve_label(row("Cá kho tộ"), MENU, fix).dishes == {"Cá kho tộ"}  # added != removed


def test_naive_timestamps_are_read_as_utc() -> None:
    naive = LabelRow("scene", ("Bò lúc lắc",), T0.replace(tzinfo=None))
    assert not resolve_label(naive, MENU, removal("Bò lúc lắc", T0 - timedelta(hours=1))).suspended


# ---- OwnerLabels -----------------------------------------------------------------------------


def test_owner_labels_answers_per_scene_with_origin() -> None:
    other = uuid.UUID(int=2)
    labels = OwnerLabels({A: row("Phở bò")}, {SRC: row("Bò lúc lắc", level="clip")}, MENU)
    assert labels.dishes_for(A, SRC) == frozenset({"Phở bò"})
    assert labels.dishes_for(other, SRC) == frozenset({"Bò lúc lắc"})
    inherited = labels.for_scene(other, SRC)
    assert inherited is not None and inherited.origin == "clip"
    assert labels.dishes_for(other, uuid.UUID(int=101)) is None
    assert labels.dishes_for(other, None) is None


def test_owner_labels_orphaned_scene_has_no_decision_in_force_but_can_be_flagged() -> None:
    labels = OwnerLabels({A: row("Món cũ")}, {}, MENU)
    assert labels.dishes_for(A, SRC) is None
    flagged = labels.for_scene(A, SRC)
    assert flagged is not None and flagged.orphaned == ("Món cũ",)


def test_owner_labels_uses_the_scenes_correction() -> None:
    fix = {A: removal("Phở bò", T0 + timedelta(minutes=5))}
    labels = OwnerLabels({A: row("Phở bò", "Cá kho tộ")}, {}, MenuIndex(MENU), fix)
    assert labels.dishes_for(A, SRC) == frozenset({"Cá kho tộ"})
    assert labels.dishes_for(uuid.UUID(int=2), SRC) is None


def test_an_empty_owner_labels_is_falsy() -> None:
    assert not OwnerLabels({}, {}, MENU)
    assert OwnerLabels({A: row()}, {}, MENU)
