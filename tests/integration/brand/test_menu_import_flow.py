import copy
import hashlib
import json
import uuid
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker
from tests.helpers.brand import active_menu_names, active_snapshot_id, seed_snapshot
from tests.helpers.scenes import make_factory, make_settings

from vian_studio.brand.evidence import EvidenceResolver
from vian_studio.brand.service import BrandSyncService
from vian_studio.config import Settings
from vian_studio.domain.enums import BrandSnapshotStatus, EvidenceStatus
from vian_studio.domain.errors import (
    BrandSnapshotStateError,
    MenuImportError,
    MenuImportRefused,
    NotFoundError,
)
from vian_studio.models import BrandSnapshot, MenuItem
from vian_studio.repositories import BrandSnapshotRepository

REAL_MENU = Path(__file__).resolve().parents[5] / "menu" / "vian-menu.json"

MENU: dict[str, Any] = {
    "restaurant": "Vị An",
    "source": "Ảnh menu",
    "currency_unit": "nghìn đồng",
    "vat_included": False,
    "notes": [],
    "needs_owner_review": False,
    "owner_approved_on": "2026-10-29",
    "aliases_to_confirm": [],
    "extras": [],
    "items": [
        {
            "category": "Khai vị",
            "name": "Gỏi cuốn tôm thịt",
            "price_vua": 170,
            "price_nho": 119,
            "signature": True,
            "page": 1,
            "aliases": ["Gỏi cuốn tôm"],
        },
        {
            "category": "Canh",
            "name": "Canh cua mồng tơi",
            "price": 99,
            "page": 3,
            "aliases": ["Canh cua mùng tơi"],
        },
    ],
    "sets": [
        {
            "name": "Set Hồ Gươm",
            "price": 190,
            "serves": 1,
            "dishes": ["Rau muống luộc", "Cơm trắng"],
            "page": 6,
        }
    ],
}


def _write(path: Path, data: dict[str, Any]) -> Path:
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def _changed(**edit: Any) -> dict[str, Any]:
    data = copy.deepcopy(MENU)
    data["items"][1].update(edit)
    return data


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return make_settings(tmp_path)


@pytest.fixture
def factory(settings: Settings) -> sessionmaker[Session]:
    return make_factory(settings)


@pytest.fixture
def service(settings: Settings, factory: sessionmaker[Session]) -> BrandSyncService:
    return BrandSyncService(settings, factory)


@pytest.fixture
def menu_file(tmp_path: Path) -> Path:
    directory = tmp_path / "inbox"
    directory.mkdir()
    return _write(directory / "vian-menu.json", MENU)


def _count(factory: sessionmaker[Session], model: type[BrandSnapshot] | type[MenuItem]) -> int:
    with factory() as session:
        return session.scalar(select(func.count()).select_from(model)) or 0


def _statuses(factory: sessionmaker[Session]) -> dict[uuid.UUID, BrandSnapshotStatus]:
    with factory() as session:
        return {s.id: s.status for s in session.scalars(select(BrandSnapshot))}


def _items(factory: sessionmaker[Session], snapshot_id: uuid.UUID) -> dict[str, MenuItem]:
    with factory() as session:
        rows = session.scalars(select(MenuItem).where(MenuItem.snapshot_id == snapshot_id))
        return {row.canonical_name: row for row in rows}


def test_import_creates_one_approved_snapshot_with_verified_items(
    service: BrandSyncService, factory: sessionmaker[Session], menu_file: Path
) -> None:
    snapshot = service.import_menu_file(menu_file, reviewer="chủ nhà hàng")

    assert snapshot.status is BrandSnapshotStatus.APPROVED
    assert snapshot.approved_by == "chủ nhà hàng"
    assert snapshot.approved_at is not None
    assert [s for s, _ in _statuses(factory).items()] == [snapshot.id]
    items = _items(factory, snapshot.id)
    assert set(items) == {"Gỏi cuốn tôm thịt", "Canh cua mồng tơi", "Set Hồ Gươm"}
    assert all(item.status is EvidenceStatus.VERIFIED for item in items.values())
    assert items["Gỏi cuốn tôm thịt"].aliases == ["Gỏi cuốn tôm"]
    assert items["Set Hồ Gươm"].aliases == []
    assert active_snapshot_id(factory) == snapshot.id
    assert active_menu_names(factory) == set(items)


def test_evidence_ref_names_page_and_kind_without_paths(
    service: BrandSyncService, factory: sessionmaker[Session], menu_file: Path
) -> None:
    snapshot = service.import_menu_file(menu_file, reviewer="owner")

    items = _items(factory, snapshot.id)
    assert items["Canh cua mồng tơi"].evidence_ref == (
        "owner-menu:vian-menu.json#page-3;category=Canh"
    )
    assert items["Set Hồ Gươm"].evidence_ref == "owner-menu:vian-menu.json#page-6;category=set"
    for item in items.values():
        ref = item.evidence_ref or ""
        assert "\\" not in ref and "/" not in ref and ":\\" not in ref
        assert str(menu_file.parent) not in ref


def test_prices_and_signature_stay_in_metadata_not_in_names(
    service: BrandSyncService, factory: sessionmaker[Session], menu_file: Path
) -> None:
    snapshot = service.import_menu_file(menu_file, reviewer="owner")

    with factory() as session:
        stored = session.get(BrandSnapshot, snapshot.id)
        assert stored is not None
        data = stored.extracted_data
        items = list(session.scalars(select(MenuItem).where(MenuItem.snapshot_id == snapshot.id)))
    assert data["source"] == "owner_menu_file"
    assert data["owner_approved_on"] == "2026-10-29"
    assert (data["item_count"], data["set_count"]) == (2, 1)
    by_name = {e["name"]: e for e in data["entries"]}
    assert by_name["Gỏi cuốn tôm thịt"]["details"] == {
        "price_vua": 170,
        "price_nho": 119,
        "signature": True,
    }
    assert by_name["Set Hồ Gươm"]["details"]["dishes"] == ["Rau muống luộc", "Cơm trắng"]
    for item in items:
        assert not any(ch.isdigit() for ch in item.canonical_name)
        assert all(not any(ch.isdigit() for ch in alias) for alias in item.aliases)


def test_source_copy_is_stored_under_data_root_with_sha256(
    service: BrandSyncService, settings: Settings, menu_file: Path, factory: sessionmaker[Session]
) -> None:
    snapshot = service.import_menu_file(menu_file, reviewer="owner")

    assert snapshot.raw_ref == f"brand/snapshots/{snapshot.id}/vian-menu.json"
    stored = (settings.data_root / snapshot.raw_ref).resolve()
    assert stored.is_relative_to(settings.data_root.resolve())
    assert stored.read_bytes() == menu_file.read_bytes()
    digest = hashlib.sha256(menu_file.read_bytes()).hexdigest()
    assert snapshot.content_hash == digest
    assert snapshot.extracted_data["sha256"] == digest
    assert list(stored.parent.iterdir()) == [stored]  # no temp files left behind
    assert snapshot.source_url == "owner-menu:vian-menu.json"


def test_alias_resolves_to_canonical_name_through_the_evidence_resolver(
    service: BrandSyncService, settings: Settings, factory: sessionmaker[Session], menu_file: Path
) -> None:
    service.import_menu_file(menu_file, reviewer="owner")
    resolver = EvidenceResolver(settings, factory)

    spoken = resolver.resolve_dish_name("Canh cua mùng tơi 99k", "Canh cua mồng tơi")
    folded = resolver.resolve_dish_name("canh cua mung to", "Canh cua mồng tơi")
    set_name = resolver.resolve_dish_name("Set Hồ Gươm cho một người", "Set Hồ Gươm")
    absent = resolver.resolve_dish_name("Phở bò tái", "Phở bò")

    assert spoken.status is EvidenceStatus.VERIFIED
    assert spoken.canonical_name == "Canh cua mồng tơi"
    assert folded.status is not EvidenceStatus.VERIFIED
    assert set_name.status is EvidenceStatus.VERIFIED
    assert absent.status is not EvidenceStatus.VERIFIED
    assert absent.canonical_name is None


@pytest.mark.parametrize(
    "mutate",
    [
        lambda d: d.update(needs_owner_review=True),
        lambda d: d.pop("owner_approved_on"),
    ],
)
def test_unreviewed_file_is_refused_and_leaves_nothing(
    service: BrandSyncService,
    factory: sessionmaker[Session],
    settings: Settings,
    tmp_path: Path,
    mutate: Any,
) -> None:
    data = copy.deepcopy(MENU)
    mutate(data)
    path = _write(tmp_path / "vian-menu.json", data)

    with pytest.raises(MenuImportRefused):
        service.import_menu_file(path, reviewer="owner")

    assert _count(factory, BrandSnapshot) == 0
    assert _count(factory, MenuItem) == 0
    assert not (settings.data_root / "brand").exists()


def test_invalid_file_is_rejected_and_keeps_the_active_snapshot(
    service: BrandSyncService, factory: sessionmaker[Session], menu_file: Path, tmp_path: Path
) -> None:
    first = service.import_menu_file(menu_file, reviewer="owner")
    bad = copy.deepcopy(MENU)
    bad["items"].append(dict(bad["items"][1]))  # duplicate name
    bad_path = _write(tmp_path / "bad.json", bad)

    with pytest.raises(MenuImportError, match="trùng tên món"):
        service.import_menu_file(bad_path, reviewer="owner")

    assert _statuses(factory) == {first.id: BrandSnapshotStatus.APPROVED}


@pytest.mark.parametrize("reviewer", ["", "   ", "x" * 121])
def test_bad_reviewer_is_rejected_before_anything_is_written(
    service: BrandSyncService,
    factory: sessionmaker[Session],
    settings: Settings,
    menu_file: Path,
    reviewer: str,
) -> None:
    with pytest.raises(ValueError, match="reviewer"):
        service.import_menu_file(menu_file, reviewer=reviewer)

    assert _count(factory, BrandSnapshot) == 0
    assert not (settings.data_root / "brand").exists()


def test_reimporting_identical_content_is_idempotent(
    service: BrandSyncService,
    factory: sessionmaker[Session],
    settings: Settings,
    menu_file: Path,
    tmp_path: Path,
) -> None:
    first = service.import_menu_file(menu_file, reviewer="owner")
    again = service.import_menu_file(menu_file, reviewer="someone else")
    copied = tmp_path / "elsewhere" / "renamed.json"
    copied.parent.mkdir()
    copied.write_bytes(menu_file.read_bytes())
    renamed = service.import_menu_file(copied, reviewer="owner")

    assert again.id == renamed.id == first.id
    assert again.approved_by == "owner"  # original approval is kept
    assert _count(factory, BrandSnapshot) == 1
    assert _count(factory, MenuItem) == 3
    assert [p.name for p in (settings.data_root / "brand" / "snapshots").iterdir()] == [
        str(first.id)
    ]


def test_changed_content_creates_a_new_snapshot_that_supersedes_the_old(
    service: BrandSyncService, factory: sessionmaker[Session], menu_file: Path, tmp_path: Path
) -> None:
    first = service.import_menu_file(menu_file, reviewer="owner")
    changed = _write(tmp_path / "v2.json", _changed(name="Canh cua rau đay", aliases=[]))

    second = service.import_menu_file(changed, reviewer="owner")

    assert second.id != first.id
    assert _statuses(factory) == {
        first.id: BrandSnapshotStatus.SUPERSEDED,
        second.id: BrandSnapshotStatus.APPROVED,
    }
    assert active_snapshot_id(factory) == second.id
    names = active_menu_names(factory)
    assert "Canh cua rau đay" in names and "Canh cua mồng tơi" not in names


def test_reimporting_older_content_reactivates_that_snapshot(
    service: BrandSyncService, factory: sessionmaker[Session], menu_file: Path, tmp_path: Path
) -> None:
    first = service.import_menu_file(menu_file, reviewer="owner")
    second = service.import_menu_file(
        _write(tmp_path / "v2.json", _changed(name="Canh cua rau đay", aliases=[])),
        reviewer="owner",
    )

    back = service.import_menu_file(menu_file, reviewer="owner")

    assert back.id == first.id
    assert _statuses(factory) == {
        first.id: BrandSnapshotStatus.APPROVED,
        second.id: BrandSnapshotStatus.SUPERSEDED,
    }
    assert _count(factory, BrandSnapshot) == 2


def test_import_supersedes_a_website_snapshot(
    service: BrandSyncService, factory: sessionmaker[Session], menu_file: Path
) -> None:
    website_id, _ = seed_snapshot(factory, [("Cá kho", [])])

    imported = service.import_menu_file(menu_file, reviewer="owner")

    assert _statuses(factory) == {
        website_id: BrandSnapshotStatus.SUPERSEDED,
        imported.id: BrandSnapshotStatus.APPROVED,
    }
    assert active_menu_names(factory) >= {"Set Hồ Gươm"}


def test_losing_the_creation_race_returns_the_existing_snapshot(
    service: BrandSyncService,
    factory: sessionmaker[Session],
    settings: Settings,
    menu_file: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    winner = service.import_menu_file(menu_file, reviewer="owner")
    real = BrandSnapshotRepository.find_by_content
    calls = {"n": 0}

    def blind_first_lookup(
        self: BrandSnapshotRepository, source_url: str, content_hash: str
    ) -> BrandSnapshot | None:
        calls["n"] += 1
        return None if calls["n"] == 1 else real(self, source_url, content_hash)

    monkeypatch.setattr(BrandSnapshotRepository, "find_by_content", blind_first_lookup)

    loser = service.import_menu_file(menu_file, reviewer="owner")

    assert loser.id == winner.id
    assert _count(factory, BrandSnapshot) == 1
    assert [p.name for p in (settings.data_root / "brand" / "snapshots").iterdir()] == [
        str(winner.id)
    ]


@pytest.mark.parametrize("kind", ["missing", "directory", "oversize", "not_utf8"])
def test_unusable_input_paths_are_rejected_cleanly(
    service: BrandSyncService,
    factory: sessionmaker[Session],
    settings: Settings,
    tmp_path: Path,
    kind: str,
) -> None:
    path = tmp_path / "input.json"
    if kind == "directory":
        path.mkdir()
    elif kind == "oversize":
        path.write_bytes(b" " * (2 * 1024 * 1024 + 1))
    elif kind == "not_utf8":
        path.write_bytes(b"\xff\xfe\x00")

    with pytest.raises(MenuImportError) as info:
        service.import_menu_file(path, reviewer="owner")

    assert str(tmp_path) not in str(info.value)
    assert _count(factory, BrandSnapshot) == 0
    assert not (settings.data_root / "brand").exists()


def test_stored_paths_never_escape_the_data_root(
    service: BrandSyncService, settings: Settings, tmp_path: Path
) -> None:
    hostile = _write(tmp_path / "..%2f..%2fevil.json", MENU)

    snapshot = service.import_menu_file(hostile, reviewer="owner")

    assert snapshot.raw_ref is not None
    assert snapshot.raw_ref == f"brand/snapshots/{snapshot.id}/vian-menu.json"
    assert (
        (settings.data_root / snapshot.raw_ref)
        .resolve()
        .is_relative_to(settings.data_root.resolve())
    )
    assert not (tmp_path / "evil.json").exists()


@pytest.mark.skipif(not REAL_MENU.is_file(), reason="owner menu file not present")
def test_real_owner_menu_imports_and_grounds_dish_names(
    service: BrandSyncService, factory: sessionmaker[Session], settings: Settings
) -> None:
    snapshot = service.import_menu_file(REAL_MENU, reviewer="chủ nhà hàng")

    items = _items(factory, snapshot.id)
    raw = json.loads(REAL_MENU.read_text(encoding="utf-8"))
    assert (len(raw["items"]), len(raw["sets"])) == (111, 5)
    assert len(items) == 116
    assert all(i.status is EvidenceStatus.VERIFIED for i in items.values())
    resolver = EvidenceResolver(settings, factory)
    alias = resolver.resolve_dish_name("gỏi cuốn tôm", "gỏi cuốn tôm")
    region = resolver.resolve_dish_name("Canh cua mùng tơi", "Canh cua mồng tơi")
    absent = resolver.resolve_dish_name("Phở bò tái", "Phở bò")
    assert alias.status is EvidenceStatus.VERIFIED
    assert alias.canonical_name == "Gỏi cuốn tôm thịt"
    assert region.status is EvidenceStatus.VERIFIED
    assert region.canonical_name == "Canh cua mồng tơi"
    assert absent.status is not EvidenceStatus.VERIFIED
    assert absent.canonical_name is None
    assert not any("phở" in name.casefold() for name in items)


# ---- approve: the one way a snapshot becomes the active menu ----------------------------------
# `import_menu_file` always ends with `approve`; these drive `approve` directly on snapshots
# seeded in each status, so every rule of the approval step stays covered.


def test_only_an_approved_snapshot_supplies_the_menu_and_evidence(
    service: BrandSyncService, factory: sessionmaker[Session], settings: Settings
) -> None:
    resolver = EvidenceResolver(settings, factory)
    staged_id, _ = seed_snapshot(
        factory, [("Cá kho tộ", []), ("Thịt kho tàu", [])], status=BrandSnapshotStatus.STAGED
    )
    assert active_snapshot_id(factory) is None
    assert active_menu_names(factory) == set()
    # A staged menu is not evidence yet.
    assert resolver.resolve_dish_name("Cá kho tộ", "Cá kho tộ").status is EvidenceStatus.UNKNOWN

    reviewer = uuid.uuid4()
    approved = service.approve(staged_id, reviewer)

    assert approved.status is BrandSnapshotStatus.APPROVED
    assert approved.approved_by == str(reviewer)
    assert approved.approved_at is not None
    assert all(i.status is EvidenceStatus.VERIFIED for i in _items(factory, staged_id).values())
    assert active_snapshot_id(factory) == staged_id
    assert active_menu_names(factory) == {"Cá kho tộ", "Thịt kho tàu"}
    verified = resolver.resolve_dish_name("Cá kho tộ 89k", "Cá kho tộ")
    assert verified.status is EvidenceStatus.VERIFIED
    assert verified.snapshot_id == staged_id
    assert resolver.resolve_dish_name("Thịt kho tàu", "Cá kho tộ").status is EvidenceStatus.CONFLICT


def test_approving_a_new_snapshot_supersedes_the_previous_one(
    service: BrandSyncService, factory: sessionmaker[Session]
) -> None:
    first_id, _ = seed_snapshot(factory, [("Cá kho", [])])
    second_id, _ = seed_snapshot(
        factory, [("Gà nướng lá chanh", [])], status=BrandSnapshotStatus.STAGED
    )

    service.approve(second_id, "chef-a")

    assert _statuses(factory) == {
        first_id: BrandSnapshotStatus.SUPERSEDED,
        second_id: BrandSnapshotStatus.APPROVED,
    }
    assert active_menu_names(factory) == {"Gà nướng lá chanh"}


def test_a_superseded_snapshot_can_be_approved_again(
    service: BrandSyncService, factory: sessionmaker[Session]
) -> None:
    first_id, _ = seed_snapshot(factory, [("Cá kho", [])])
    second_id, _ = seed_snapshot(factory, [("Gà rán", [])], status=BrandSnapshotStatus.STAGED)
    service.approve(second_id, "chef-a")

    service.approve(first_id, "chef-a")

    assert _statuses(factory) == {
        first_id: BrandSnapshotStatus.APPROVED,
        second_id: BrandSnapshotStatus.SUPERSEDED,
    }
    assert active_menu_names(factory) == {"Cá kho"}


def test_failed_approval_keeps_the_previous_active_snapshot(
    service: BrandSyncService, factory: sessionmaker[Session], menu_file: Path
) -> None:
    first = service.import_menu_file(menu_file, reviewer="owner")
    with pytest.raises(NotFoundError):
        service.approve(uuid.uuid4(), "chef-a")
    assert _statuses(factory) == {first.id: BrandSnapshotStatus.APPROVED}
    assert active_snapshot_id(factory) == first.id
    assert "Canh cua mồng tơi" in active_menu_names(factory)


@pytest.mark.parametrize("reviewer", ["", "   ", "	", "x" * 121])
def test_approve_rejects_a_blank_or_overlong_reviewer_and_changes_nothing(
    service: BrandSyncService, factory: sessionmaker[Session], reviewer: str
) -> None:
    staged_id, _ = seed_snapshot(factory, [("Cá kho", [])], status=BrandSnapshotStatus.STAGED)
    with pytest.raises(ValueError, match="reviewer"):
        service.approve(staged_id, reviewer)
    assert _statuses(factory) == {staged_id: BrandSnapshotStatus.STAGED}
    assert active_menu_names(factory) == set()


def test_approving_twice_is_idempotent(
    service: BrandSyncService, factory: sessionmaker[Session]
) -> None:
    staged_id, _ = seed_snapshot(factory, [("Cá kho", [])], status=BrandSnapshotStatus.STAGED)
    once = service.approve(staged_id, "chef-a")
    twice = service.approve(staged_id, "someone-else")
    assert twice.approved_by == "chef-a"
    assert twice.approved_at == once.approved_at
    assert _statuses(factory) == {staged_id: BrandSnapshotStatus.APPROVED}


def test_a_rejected_snapshot_cannot_be_approved(
    service: BrandSyncService, factory: sessionmaker[Session]
) -> None:
    rejected_id, _ = seed_snapshot(factory, [("X", [])], status=BrandSnapshotStatus.REJECTED)
    with pytest.raises(ValueError, match="rejected"):
        service.approve(rejected_id, "chef-a")
    assert _statuses(factory) == {rejected_id: BrandSnapshotStatus.REJECTED}


def test_an_empty_snapshot_cannot_replace_the_current_menu(
    service: BrandSyncService, factory: sessionmaker[Session]
) -> None:
    current_id, _ = seed_snapshot(factory, [("Cá kho", [])])
    empty_id, _ = seed_snapshot(factory, [], status=BrandSnapshotStatus.STAGED)
    with pytest.raises(BrandSnapshotStateError, match="không có món"):
        service.approve(empty_id, "chef-a")
    assert _statuses(factory) == {
        current_id: BrandSnapshotStatus.APPROVED,
        empty_id: BrandSnapshotStatus.STAGED,
    }
    assert active_menu_names(factory) == {"Cá kho"}
