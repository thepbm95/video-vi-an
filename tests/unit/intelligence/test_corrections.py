import uuid
from datetime import UTC, datetime, timedelta

from vian_studio.intelligence.corrections import (
    FeedbackSceneRow,
    SceneCorrection,
    build_corrections,
    corrected_dishes,
    corrected_tags,
    corrected_texts,
    demote_penalty,
    dish_key,
    evidence_dishes,
    strip_dishes,
)

A, B = uuid.UUID(int=1), uuid.UUID(int=2)
MENU = [("Bò lúc lắc", ["bò lắc"]), ("Phở bò", []), ("Gà", [])]


def relabel(wrong: str | None, right: str | None, scene: uuid.UUID = A) -> FeedbackSceneRow:
    return FeedbackSceneRow(scene, "relabel", wrong, right)


def test_dish_key_ignores_case_spacing_and_marks() -> None:
    assert dish_key("Bò  Lúc LẮC") == dish_key("bo luc lac") == "bo luc lac"


def test_a_wrong_dish_is_removed_with_its_menu_aliases_and_a_right_dish_is_added() -> None:
    out = build_corrections([relabel("Bò lúc lắc", "Phở bò")], MENU)
    assert set(out) == {A}
    fix = out[A]
    assert fix.removed == ("Bò lúc lắc",)
    assert set(fix.removed_terms) == {"Bò lúc lắc", "bò lắc"}
    assert fix.added == ("Phở bò",) and fix.demoted is False
    assert fix.removes("bo luc lac") and fix.removes("Bò lắc") and not fix.removes("Phở bò")


def test_unknown_right_dish_only_removes() -> None:
    fix = build_corrections([relabel("Bò lúc lắc", None)], MENU)[A]
    assert fix.removed == ("Bò lúc lắc",) and fix.added == ()


def test_the_newest_report_wins_for_the_same_dish() -> None:
    older_not, newer_is = relabel("Phở bò", None), relabel(None, "Phở bò")
    fix = build_corrections([older_not, newer_is])[A]
    assert fix.added == ("Phở bò",) and fix.removed == ()
    fix = build_corrections([newer_is, older_not])[A]
    assert fix.removed == ("Phở bò",) and fix.added == ()


def test_a_scene_left_with_no_effect_has_no_correction() -> None:
    assert build_corrections([relabel("Phở bò", None), relabel(None, None, B)]) == {
        A: build_corrections([relabel("Phở bò", None)])[A]
    }


def test_demote_is_flat_however_many_reports() -> None:
    fix = build_corrections([FeedbackSceneRow(A, "demote"), FeedbackSceneRow(A, "demote")])[A]
    assert fix.demoted and demote_penalty(fix, 0.3) == 0.3
    assert demote_penalty(None, 0.3) == 0.0
    assert demote_penalty(SceneCorrection(), 0.3) == 0.0


def test_strip_dishes_cuts_whole_words_and_keeps_text_without_a_match() -> None:
    assert strip_dishes("Đĩa bò lúc lắc nóng", ["Bò lúc lắc"]) == "đĩa nóng"
    assert strip_dishes("bo luc lac", ["Bò lúc lắc"]) == ""
    assert strip_dishes("Phở bò tái", ["Bò lúc lắc"]) == "Phở bò tái"  # untouched
    # A one-word dish must match with its diacritics (like planning.claims.find_dish_mentions).
    assert strip_dishes("gả con gái", ["Gà"]) == "gả con gái"
    assert strip_dishes("gà luộc", ["Gà"]) == "luộc"


def test_corrected_texts_cut_removed_words_and_append_added_dishes() -> None:
    fix = build_corrections([relabel("Bò lúc lắc", "Phở bò")], MENU)[A]
    assert corrected_texts(["món bò lúc lắc", "bò lắc"], fix) == ["món", "", "Phở bò"]
    assert corrected_texts(["món bò lúc lắc"], None) == ["món bò lúc lắc"]


def test_corrected_tags_drop_emptied_tags_and_keep_order() -> None:
    fix = build_corrections([relabel("Bò lúc lắc", "Phở bò")], MENU)[A]
    assert corrected_tags(("Bò lúc lắc", "cận cảnh", "đĩa bò lúc lắc", "cận cảnh"), fix) == (
        "cận cảnh",
        "đĩa",
    )
    assert corrected_tags(("b", "a"), None) == ("b", "a")


def test_an_added_dish_is_shown_but_never_counts_as_evidence() -> None:
    fix = build_corrections([relabel("Bò lúc lắc", "Phở bò")], MENU)[A]
    assert corrected_dishes({"Bò lúc lắc", "Gà"}, fix) == ["Gà", "Phở bò"]
    assert evidence_dishes({"Bò lúc lắc", "Gà"}, fix) == {"Gà"}
    assert evidence_dishes({"Bò lúc lắc"}, None) == {"Bò lúc lắc"}
    assert corrected_dishes({"Gà"}, None) == ["Gà"]


def test_notes_tell_claude_in_plain_words() -> None:
    rows = [relabel("Bò lúc lắc", "Phở bò"), FeedbackSceneRow(A, "demote")]
    assert build_corrections(rows)[A].notes() == (
        "không phải món Bò lúc lắc",
        "là món Phở bò",
        "bị hạ ưu tiên vì nhân viên báo sai: chỉ dùng khi không còn cảnh khác",
    )
    assert SceneCorrection().notes() == ()


def test_the_newest_report_wins_across_menu_aliases() -> None:
    older_not, newer_is = relabel("bò lắc", None), relabel(None, "Bò lúc lắc")
    fix = build_corrections([older_not, newer_is], MENU)[A]
    assert fix.added == ("Bò lúc lắc",) and fix.removed == () and fix.removed_terms == ()
    fix = build_corrections([newer_is, older_not], MENU)[A]
    assert fix.removed == ("bò lắc",) and fix.added == ()
    assert set(fix.removed_terms) == {"Bò lúc lắc", "bò lắc"}


def test_removed_at_dates_the_removal_in_effect_under_every_alias() -> None:
    first = datetime(2026, 11, 1, tzinfo=UTC)
    later = first + timedelta(days=1)
    rows = [
        FeedbackSceneRow(A, "relabel", "Bò lúc lắc", None, first),
        FeedbackSceneRow(A, "relabel", "bò lắc", None, later),  # the same dish, reported again
    ]
    fix = build_corrections(rows, MENU)[A]
    assert fix.removed_at("Bò lúc lắc") == later and fix.removed_at("bo lac") == later
    assert fix.removed_at("Phở bò") is None
    cancelled = rows + [FeedbackSceneRow(A, "relabel", None, "Bò lúc lắc", later)]
    restored = build_corrections(cancelled, MENU)[A]  # "là món" cancels it: no date left
    assert restored.removed_since == () and restored.removed_at("Bò lúc lắc") is None
    undated = build_corrections([relabel("Bò lúc lắc", None)], MENU)[A]
    assert undated.removes("Bò lúc lắc") and undated.removed_at("Bò lúc lắc") is None
