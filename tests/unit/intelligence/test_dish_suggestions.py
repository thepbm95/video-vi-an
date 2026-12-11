"""Suggestions for the owner's confirmation screen: ranking and aggregation (never evidence)."""

import uuid
from datetime import UTC, datetime
from pathlib import Path

import pytest
from sqlalchemy.orm import Session, sessionmaker
from tests.helpers.brand import seed_snapshot
from tests.helpers.scenes import make_factory, make_settings

from vian_studio.brand.evidence import EvidenceResolver
from vian_studio.config import Settings
from vian_studio.intelligence.corrections import FeedbackSceneRow, build_corrections
from vian_studio.intelligence.dish_suggestions import (
    DishSuggester,
    SceneEvidence,
    Suggestion,
)

MENU = [
    ("Cá kho tộ", ["cá kho làng Vũ Đại"]),
    ("Thịt kho tàu", []),
    ("Phở bò", []),
    ("Bún chả", []),
    ("Canh chua cá lóc", []),
    ("Gà nướng", []),
    ("Cơm", []),
]
NOW = datetime(2026, 11, 10, 9, 0, tzinfo=UTC)


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return make_settings(tmp_path)


@pytest.fixture
def factory(settings: Settings) -> sessionmaker[Session]:
    return make_factory(settings)


@pytest.fixture
def suggester(settings: Settings, factory: sessionmaker[Session]) -> DishSuggester:
    seed_snapshot(factory, MENU)
    return DishSuggester(EvidenceResolver(settings, factory), MENU)


def scene(
    text: str = "",
    tags: tuple[tuple[str, float, str], ...] = (),
    correction: object = None,
) -> SceneEvidence:
    return SceneEvidence(uuid.uuid4(), text, tags, correction)  # type: ignore[arg-type]


def removal(scene_id: uuid.UUID, wrong: str | None, right: str | None = None):  # type: ignore[no-untyped-def]
    rows = [FeedbackSceneRow(scene_id, "relabel", wrong, right, NOW)]
    return build_corrections(rows, MENU)[scene_id]


def dishes(found: list[Suggestion]) -> list[str]:
    return [s.dish for s in found]


def by_dish(found: list[Suggestion]) -> dict[str, Suggestion]:
    return {s.dish: s for s in found}


# ---- ranking ---------------------------------------------------------------------------------


def test_sources_rank_text_then_staff_then_catalog_then_loose_text_then_weak_then_filename(
    suggester: DishSuggester,
) -> None:
    sid = uuid.uuid4()
    staff = removal(sid, None, "Phở bò")
    clip = [
        SceneEvidence(
            sid,
            "Cá kho tộ nóng hổi và thịt kho tau",  # exact + a no-diacritics look-alike
            (
                ("Bún chả", 0.6, "catalog"),  # a tag that IS a menu name: strong
                ("rưới nước canh chua cá lóc", 0.7, "catalog"),  # a weak mention
            ),
            staff,
        )
    ]
    found = suggester.for_clip("ga-nuong-01.mp4", clip)
    assert dishes(found)[:4] == ["Cá kho tộ", "Phở bò", "Bún chả", "Thịt kho tàu"]
    ranks = {s.dish: s.sources[0] for s in found}
    assert ranks["Cá kho tộ"] == "text"
    assert ranks["Phở bò"] == "staff"
    assert ranks["Bún chả"] == "catalog_strong"
    assert ranks["Thịt kho tàu"] == "text_loose"
    assert ranks["Canh chua cá lóc"] == "catalog"
    assert ranks["Gà nướng"] == "filename"
    assert dishes(found)[4:] == ["Canh chua cá lóc", "Gà nướng"]


def test_a_catalog_tag_with_a_weak_dish_mention_ranks_below_a_tag_that_is_the_dish(
    suggester: DishSuggester,
) -> None:
    clip = [
        scene(
            tags=(
                ("món ăn kèm phở bò nóng", 0.7, "catalog"),
                ("Cá kho tộ", 0.6, "catalog"),
            )
        )
    ]
    found = suggester.for_clip(None, clip)
    assert dishes(found) == ["Cá kho tộ", "Phở bò"]
    assert [s.sources for s in found] == [("catalog_strong",), ("catalog",)]


def test_a_confident_catalog_mention_is_strong_and_a_name_alias_tag_counts_as_the_dish(
    suggester: DishSuggester,
) -> None:
    clip = [scene(tags=(("quay cận cảnh phở bò", 0.95, "catalog"),))]
    assert by_dish(suggester.for_clip(None, clip))["Phở bò"].sources == ("catalog_strong",)
    alias = [scene(tags=(("Cá kho làng Vũ Đại", 0.6, "catalog"),))]
    assert dishes(suggester.for_clip(None, alias)) == ["Cá kho tộ"]


def test_tags_of_other_models_are_not_suggestions(suggester: DishSuggester) -> None:
    clip = [scene(tags=(("Phở bò", 0.99, "vision-v1"),))]
    assert suggester.for_clip(None, clip) == []


def test_loose_text_is_below_an_exact_catalog_tag_and_never_called_exact(
    suggester: DishSuggester,
) -> None:
    clip = [scene("ca kho to", (("Bún chả", 0.6, "catalog"),))]
    found = by_dish(suggester.for_clip(None, clip))
    assert found["Cá kho tộ"].sources == ("text_loose",)
    assert dishes(suggester.for_clip(None, clip)) == ["Bún chả", "Cá kho tộ"]


# ---- removals -----------------------------------------------------------------------------------


def test_a_dish_staff_removed_from_a_scene_is_never_suggested_from_it(
    suggester: DishSuggester,
) -> None:
    sid = uuid.uuid4()
    fix = removal(sid, "Cá kho tộ")
    clip = [
        SceneEvidence(sid, "Cá kho tộ", (("Cá kho tộ", 0.9, "catalog"),), fix),
    ]
    assert suggester.for_clip("ca-kho-to.mp4", clip) == []


def test_a_removal_on_one_scene_only_takes_that_scene_out_of_the_count(
    suggester: DishSuggester,
) -> None:
    sid = uuid.uuid4()
    clip = [
        SceneEvidence(sid, "Cá kho tộ", (), removal(sid, "cá kho làng Vũ Đại")),  # alias removal
        scene("Cá kho tộ"),
        scene("Cá kho tộ"),
    ]
    found = by_dish(suggester.for_clip(None, clip))
    assert (found["Cá kho tộ"].scenes, found["Cá kho tộ"].of) == (2, 3)


def test_a_dish_added_then_removed_by_staff_is_not_suggested(suggester: DishSuggester) -> None:
    sid = uuid.uuid4()
    rows = [
        FeedbackSceneRow(sid, "relabel", None, "Phở bò", NOW),
        FeedbackSceneRow(sid, "relabel", "Phở bò", None, NOW),
    ]
    fix = build_corrections(rows, MENU)[sid]
    assert suggester.for_clip(None, [SceneEvidence(sid, "", (), fix)]) == []


def test_a_staff_dish_that_is_not_on_the_menu_is_dropped(suggester: DishSuggester) -> None:
    sid = uuid.uuid4()
    fix = build_corrections([FeedbackSceneRow(sid, "relabel", None, "Món lạ", NOW)], MENU)[sid]
    assert suggester.for_clip(None, [SceneEvidence(sid, "", (), fix)]) == []


# ---- aggregation over the clip ------------------------------------------------------------------


def test_more_supporting_scenes_rank_higher_within_the_same_source(
    suggester: DishSuggester,
) -> None:
    clip = [
        scene("Thịt kho tàu"),
        scene("Cá kho tộ"),
        scene("Cá kho tộ"),
        scene("Cá kho tộ"),
        scene(""),
    ]
    found = suggester.for_clip(None, clip)
    assert dishes(found) == ["Cá kho tộ", "Thịt kho tàu"]
    assert [(s.scenes, s.of) for s in found] == [(3, 5), (1, 5)]


def test_a_better_source_beats_more_scenes(suggester: DishSuggester) -> None:
    clip = [scene("Cá kho tộ"), scene("", (("Phở bò", 0.6, "catalog"),)), scene("ca kho to")]
    clip += [scene("ca kho to"), scene("ca kho to")]
    found = suggester.for_clip(None, clip)
    assert dishes(found)[0] == "Cá kho tộ"  # one exact scene outranks the tag and 4 loose ones


def test_equal_rank_and_scenes_fall_back_to_confidence_then_name(
    suggester: DishSuggester,
) -> None:
    clip = [scene(tags=(("quay phở bò", 0.5, "catalog"), ("quay thịt kho tàu", 0.7, "catalog")))]
    assert dishes(suggester.for_clip(None, clip)) == ["Thịt kho tàu", "Phở bò"]


def test_one_dish_from_several_sources_lists_them_strongest_first_with_a_snippet(
    suggester: DishSuggester,
) -> None:
    clip = [scene("xin chào\nCá kho tộ hôm nay", (("cá kho tộ om", 0.95, "catalog"),))]
    only = suggester.for_clip("ca-kho-to.mp4", clip)
    assert len(only) == 1
    assert only[0].sources == ("text", "catalog_strong", "filename")
    assert only[0].snippet == "Cá kho tộ hôm nay"
    assert only[0].confidence == 1.0
    assert only[0].to_json()["sources"] == ["text", "catalog_strong", "filename"]


# ---- the file name ------------------------------------------------------------------------------


def test_the_file_name_supports_every_scene_that_did_not_remove_the_dish(
    suggester: DishSuggester,
) -> None:
    sid = uuid.uuid4()
    clip = [scene(), SceneEvidence(sid, "", (), removal(sid, "Cá kho tộ"))]
    found = by_dish(suggester.for_clip("Ca_kho_to-03", clip))
    assert found["Cá kho tộ"].sources == ("filename",)
    assert (found["Cá kho tộ"].scenes, found["Cá kho tộ"].of) == (1, 2)
    only = [SceneEvidence(sid, "", (), removal(sid, "Cá kho tộ"))]
    assert suggester.for_clip("ca-kho-to", only) == []


def test_a_clip_without_scenes_can_still_be_suggested_by_its_file_name(
    suggester: DishSuggester,
) -> None:
    found = suggester.for_clip("canh-chua-ca-loc.mp4", [])
    assert dishes(found) == ["Canh chua cá lóc"]
    assert (found[0].scenes, found[0].of) == (0, 0)


def test_nothing_to_go_on_gives_nothing(suggester: DishSuggester) -> None:
    assert suggester.for_clip(None, []) == []
    assert suggester.for_clip("IMG_0042.mp4", [scene("xin chào các bạn")]) == []
