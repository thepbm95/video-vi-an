import unicodedata
import uuid
from pathlib import Path

import pytest
from sqlalchemy.orm import Session, sessionmaker
from tests.helpers.brand import seed_snapshot
from tests.helpers.scenes import make_factory, make_settings

import vian_studio.brand.evidence as evidence_module
from vian_studio.brand.evidence import EvidenceDecision, EvidenceResolver
from vian_studio.config import Settings
from vian_studio.domain.enums import BrandSnapshotStatus, EvidenceStatus

MENU = [
    ("Cá kho tộ", ["cá kho làng Vũ Đại"]),
    ("Thịt kho tàu", []),
    ("Canh chua cá lóc", []),
    ("Gà rang gừng", ["gà gừng"]),
]

Seeded = tuple[uuid.UUID, dict[str, uuid.UUID]]


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return make_settings(tmp_path)


@pytest.fixture
def factory(settings: Settings) -> sessionmaker[Session]:
    return make_factory(settings)


@pytest.fixture
def menu(factory: sessionmaker[Session]) -> Seeded:
    return seed_snapshot(factory, MENU)


@pytest.fixture
def resolver(settings: Settings, factory: sessionmaker[Session], menu: Seeded) -> EvidenceResolver:
    return EvidenceResolver(settings, factory)


def _ids(decision: EvidenceDecision, kind: str) -> set[str]:
    return {ref.id for ref in decision.evidence if ref.kind == kind}


# ---- the matrix -------------------------------------------------------------------------------


def test_clip_and_menu_exact_match_is_verified_with_evidence_ids(
    resolver: EvidenceResolver, menu: Seeded
) -> None:
    snapshot_id, items = menu
    decision = resolver.resolve_dish_name("Cá kho tộ 89k", "Cá kho tộ")
    assert decision.status is EvidenceStatus.VERIFIED
    assert decision.status == "verified"
    assert decision.canonical_name == "Cá kho tộ"
    assert decision.menu_item_id == items["Cá kho tộ"]
    assert decision.snapshot_id == snapshot_id
    assert _ids(decision, "menu_item") == {str(items["Cá kho tộ"])}
    assert _ids(decision, "snapshot") == {str(snapshot_id)}
    clip = [ref for ref in decision.evidence if ref.kind == "clip_text"]
    assert [(ref.text, ref.span) for ref in clip] == [("Cá kho tộ", (0, 9))]
    assert decision.reasons
    assert "clip_menu_exact" in decision.codes
    assert not decision.needs_human_review


def test_matching_ignores_case_punctuation_and_whitespace(resolver: EvidenceResolver) -> None:
    decision = resolver.resolve_dish_name("  CÁ   KHO TỘ!! ", "cá kho tộ")
    assert decision.status is EvidenceStatus.VERIFIED


def test_decomposed_unicode_equals_composed(resolver: EvidenceResolver) -> None:
    clip = unicodedata.normalize("NFD", "Cá kho tộ")
    assert resolver.resolve_dish_name(clip, "Cá kho tộ").status is EvidenceStatus.VERIFIED


def test_approved_alias_in_clip_is_verified_and_returns_canonical_name(
    resolver: EvidenceResolver, menu: Seeded
) -> None:
    _, items = menu
    decision = resolver.resolve_dish_name("Gà gừng nóng hổi", "Gà rang gừng")
    assert decision.status is EvidenceStatus.VERIFIED
    assert decision.canonical_name == "Gà rang gừng"
    assert decision.menu_item_id == items["Gà rang gừng"]
    assert "clip_menu_alias" in decision.codes


def test_proposed_name_is_approved_alias_and_clip_shows_canonical(
    resolver: EvidenceResolver,
) -> None:
    decision = resolver.resolve_dish_name("Cá kho tộ", "cá kho làng Vũ Đại")
    assert decision.status is EvidenceStatus.VERIFIED
    assert decision.canonical_name == "Cá kho tộ"


def test_alias_without_clip_evidence_is_not_verified(resolver: EvidenceResolver) -> None:
    decision = resolver.resolve_dish_name(None, "gà gừng")
    assert decision.status is EvidenceStatus.UNKNOWN


def test_menu_only_without_clip_text_is_unknown(resolver: EvidenceResolver, menu: Seeded) -> None:
    snapshot_id, items = menu
    for clip in (None, "", "   "):
        decision = resolver.resolve_dish_name(clip, "Cá kho tộ")
        assert decision.status is EvidenceStatus.UNKNOWN
        assert decision.needs_human_review
        assert _ids(decision, "menu_item") == {str(items["Cá kho tộ"])}
        assert _ids(decision, "snapshot") == {str(snapshot_id)}
        assert "menu_only" in decision.codes


def test_menu_only_with_unrelated_clip_text_is_unknown(resolver: EvidenceResolver) -> None:
    decision = resolver.resolve_dish_name("Giảm 20% hôm nay", "Cá kho tộ")
    assert decision.status is EvidenceStatus.UNKNOWN


def test_clip_only_dish_not_on_menu_is_provisional(
    resolver: EvidenceResolver, menu: Seeded
) -> None:
    snapshot_id, _ = menu
    decision = resolver.resolve_dish_name("Bún bò Huế đặc biệt", "Bún bò Huế")
    assert decision.status is EvidenceStatus.PROVISIONAL
    assert decision.menu_item_id is None
    assert "clip_only" in decision.codes
    assert _ids(decision, "snapshot") == {str(snapshot_id)}
    assert [ref.text for ref in decision.evidence if ref.kind == "clip_text"] == ["Bún bò Huế"]


def test_clip_names_a_different_menu_dish_is_conflict(
    resolver: EvidenceResolver, menu: Seeded
) -> None:
    _, items = menu
    decision = resolver.resolve_dish_name("Thịt kho tàu 79k", "Cá kho tộ")
    assert decision.status is EvidenceStatus.CONFLICT
    assert decision.needs_human_review
    assert _ids(decision, "menu_item") == {str(items["Cá kho tộ"]), str(items["Thịt kho tàu"])}
    assert "clip_menu_conflict" in decision.codes


def test_clip_names_menu_dish_but_proposed_is_not_on_menu_is_conflict(
    resolver: EvidenceResolver,
) -> None:
    decision = resolver.resolve_dish_name("Thịt kho tàu", "Bún bò Huế")
    assert decision.status is EvidenceStatus.CONFLICT


def test_no_snapshot_at_all_is_unknown(settings: Settings, factory: sessionmaker[Session]) -> None:
    decision = EvidenceResolver(settings, factory).resolve_dish_name("Cá kho tộ", "Cá kho tộ")
    assert decision.status is EvidenceStatus.UNKNOWN
    assert decision.snapshot_id is None
    assert "no_active_snapshot" in decision.codes
    assert decision.reasons


@pytest.mark.parametrize(
    "status",
    [BrandSnapshotStatus.STAGED, BrandSnapshotStatus.SUPERSEDED, BrandSnapshotStatus.REJECTED],
)
def test_only_approved_snapshot_counts(
    settings: Settings, factory: sessionmaker[Session], status: BrandSnapshotStatus
) -> None:
    seed_snapshot(factory, MENU, status=status)
    decision = EvidenceResolver(settings, factory).resolve_dish_name("Cá kho tộ", "Cá kho tộ")
    assert decision.status is EvidenceStatus.UNKNOWN
    assert "no_active_snapshot" in decision.codes


def test_two_approved_snapshots_fail_closed(
    settings: Settings, factory: sessionmaker[Session]
) -> None:
    seed_snapshot(factory, MENU)
    seed_snapshot(factory, MENU, source_url="https://nhahangvian.com/gioi-thieu/")
    decision = EvidenceResolver(settings, factory).resolve_dish_name("Cá kho tộ", "Cá kho tộ")
    assert decision.status is EvidenceStatus.UNKNOWN
    assert "ambiguous_active_snapshot" in decision.codes


def test_superseded_menu_items_are_ignored(
    settings: Settings, factory: sessionmaker[Session]
) -> None:
    seed_snapshot(factory, [("Món cũ", [])], status=BrandSnapshotStatus.SUPERSEDED)
    seed_snapshot(factory, MENU)
    resolver = EvidenceResolver(settings, factory)
    # Not on the active menu, but present in the clip: clip-only.
    assert resolver.resolve_dish_name("Món cũ", "Món cũ").status is EvidenceStatus.PROVISIONAL


# ---- fuzzy / boundary cases --------------------------------------------------------------------


def test_diacritic_fold_only_clip_match_is_provisional_not_verified(
    resolver: EvidenceResolver,
) -> None:
    decision = resolver.resolve_dish_name("ca kho to 89k", "Cá kho tộ")
    assert decision.status is EvidenceStatus.PROVISIONAL
    assert "clip_menu_folded" in decision.codes
    assert decision.canonical_name == "Cá kho tộ"
    assert decision.needs_human_review


def test_diacritic_fold_only_proposed_name_is_provisional(resolver: EvidenceResolver) -> None:
    decision = resolver.resolve_dish_name("Cá kho tộ", "ca kho to")
    assert decision.status is EvidenceStatus.PROVISIONAL
    assert decision.canonical_name == "Cá kho tộ"


def test_fold_only_on_both_sides_is_provisional(resolver: EvidenceResolver) -> None:
    assert resolver.resolve_dish_name("CA KHO TO", "ca kho to").status is EvidenceStatus.PROVISIONAL


def test_fold_match_of_a_different_dish_is_conflict(resolver: EvidenceResolver) -> None:
    assert resolver.resolve_dish_name("thit kho tau", "Cá kho tộ").status is EvidenceStatus.CONFLICT


def test_wrong_diacritics_are_never_verified(resolver: EvidenceResolver) -> None:
    # "tô" (bowl) is not "tộ": equal only after folding -> needs review, not verified.
    decision = resolver.resolve_dish_name("Cá kho tô", "Cá kho tộ")
    assert decision.status is EvidenceStatus.PROVISIONAL
    assert "clip_menu_folded" in decision.codes


def test_one_edit_typo_is_near_match_and_provisional(resolver: EvidenceResolver) -> None:
    decision = resolver.resolve_dish_name("Cá kho tộp", "Cá kho tộ")
    assert decision.status is EvidenceStatus.PROVISIONAL
    assert "clip_menu_near" in decision.codes


def test_typo_beyond_edit_threshold_is_unknown(resolver: EvidenceResolver) -> None:
    assert resolver.resolve_dish_name("Cá khoo tộoo", "Cá kho tộ").status is EvidenceStatus.UNKNOWN


def test_edit_distance_threshold_comes_from_settings(
    tmp_path: Path, factory: sessionmaker[Session]
) -> None:
    seed_snapshot(factory, [("Bún chả", [])])
    default = EvidenceResolver(make_settings(tmp_path), factory)
    strict = EvidenceResolver(make_settings(tmp_path, evidence_max_edit_distance=0), factory)
    near = default.resolve_dish_name("Bún chảo", "Bún chả")
    assert near.status is EvidenceStatus.PROVISIONAL and "clip_menu_near" in near.codes
    assert strict.resolve_dish_name("Bún chảo", "Bún chả").status is EvidenceStatus.UNKNOWN


def test_short_names_are_never_fuzzy_matched(
    tmp_path: Path, factory: sessionmaker[Session]
) -> None:
    seed_snapshot(factory, [("Gà", []), ("Cơm", [])])
    resolver = EvidenceResolver(make_settings(tmp_path), factory)
    assert resolver.resolve_dish_name("Cam", "Cơm").status is EvidenceStatus.UNKNOWN


def test_partial_clip_text_is_provisional(resolver: EvidenceResolver) -> None:
    # Only "kho tộ" is readable in the clip: a fragment of the menu name, never verified.
    decision = resolver.resolve_dish_name("kho tộ", "Cá kho tộ")
    assert decision.status is EvidenceStatus.PROVISIONAL
    assert "clip_menu_partial" in decision.codes


def test_partial_proposed_name_with_exact_clip_is_provisional(resolver: EvidenceResolver) -> None:
    decision = resolver.resolve_dish_name("Cá kho tộ", "cá kho")
    assert decision.status is EvidenceStatus.PROVISIONAL
    assert decision.canonical_name == "Cá kho tộ"
    assert "proposed_partial" in decision.codes


def test_single_token_overlap_is_not_a_partial_match(resolver: EvidenceResolver) -> None:
    assert resolver.resolve_dish_name("kho", "Cá kho tộ").status is EvidenceStatus.UNKNOWN


def test_longer_clip_text_containing_the_menu_name_is_verified(resolver: EvidenceResolver) -> None:
    decision = resolver.resolve_dish_name("Cá kho tộ đặc biệt nhà làm", "Cá kho tộ")
    assert decision.status is EvidenceStatus.VERIFIED


def test_multiple_dishes_in_clip_text_verify_the_proposed_one(
    resolver: EvidenceResolver, menu: Seeded
) -> None:
    _, items = menu
    clip = "Thịt kho tàu | Cá kho tộ | Gà rang gừng"
    decision = resolver.resolve_dish_name(clip, "Cá kho tộ")
    assert decision.status is EvidenceStatus.VERIFIED
    assert decision.menu_item_id == items["Cá kho tộ"]
    assert "other_dishes_in_clip" in decision.codes


def test_multiple_dishes_in_clip_without_the_proposed_one_is_conflict(
    resolver: EvidenceResolver,
) -> None:
    clip = "Thịt kho tàu | Gà rang gừng"
    assert resolver.resolve_dish_name(clip, "Cá kho tộ").status is EvidenceStatus.CONFLICT


def test_longest_menu_name_wins_inside_the_clip(
    settings: Settings, factory: sessionmaker[Session]
) -> None:
    seed_snapshot(factory, [("Cá kho", []), ("Cá kho tộ", [])])
    resolver = EvidenceResolver(settings, factory)
    # "Cá kho" is part of "Cá kho tộ" in the clip: proposing the shorter dish must not verify.
    assert resolver.resolve_dish_name("Cá kho tộ", "Cá kho tộ").status is EvidenceStatus.VERIFIED
    assert resolver.resolve_dish_name("Cá kho tộ", "Cá kho").status is EvidenceStatus.CONFLICT


def test_near_similar_menu_names_are_not_merged(
    settings: Settings, factory: sessionmaker[Session]
) -> None:
    seed_snapshot(factory, [("Gà nướng muối ớt", []), ("Gà nướng muối ót", [])])
    resolver = EvidenceResolver(settings, factory)
    decision = resolver.resolve_dish_name("Gà nướng muối ớt", "Gà nướng muối ót")
    assert decision.status is EvidenceStatus.CONFLICT


def test_proposed_name_not_on_menu_and_not_in_clip_is_unknown(resolver: EvidenceResolver) -> None:
    assert resolver.resolve_dish_name(None, "Bún bò Huế").status is EvidenceStatus.UNKNOWN
    assert resolver.resolve_dish_name("Giảm 20%", "Bún bò Huế").status is EvidenceStatus.UNKNOWN


def test_blank_proposed_name_is_unknown(resolver: EvidenceResolver) -> None:
    decision = resolver.resolve_dish_name("Cá kho tộ", "  ")
    assert decision.status is EvidenceStatus.UNKNOWN
    assert "blank_proposed_name" in decision.codes


def test_every_decision_has_reasons_and_codes(resolver: EvidenceResolver) -> None:
    cases = [
        ("Cá kho tộ", "Cá kho tộ"),
        (None, "Cá kho tộ"),
        ("Thịt kho tàu", "Cá kho tộ"),
        ("Bún bò Huế", "Bún bò Huế"),
        ("ca kho to", "Cá kho tộ"),
    ]
    for clip, proposed in cases:
        decision = resolver.resolve_dish_name(clip, proposed)
        assert decision.reasons and all(reason.strip() for reason in decision.reasons)
        assert decision.codes
        assert decision.snapshot_id is not None


def test_resolver_never_uses_claude() -> None:
    source = Path(evidence_module.__file__).read_text(encoding="utf-8").lower()
    assert "anthropic" not in source
    assert "claude" not in source
