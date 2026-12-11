import json
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import select
from tests.helpers.scenes import make_factory, make_settings

from vian_studio.brand.import_menu import main
from vian_studio.models import BrandSnapshot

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
    "items": [{"category": "Canh", "name": "Canh cua mồng tơi", "price": 99, "page": 3}],
    "sets": [
        {"name": "Set Hồ Gươm", "price": 190, "serves": 1, "dishes": ["Cơm trắng"], "page": 6}
    ],
}


def _args(tmp_path: Path, menu: Path, *extra: str) -> list[str]:
    settings = make_settings(tmp_path)
    return [
        "--file",
        str(menu),
        "--reviewer",
        "chủ nhà hàng",
        "--db-url",
        settings.database_url,
        "--data-root",
        str(settings.data_root),
        *extra,
    ]


def _menu_file(tmp_path: Path, data: dict[str, Any] = MENU) -> Path:
    path = tmp_path / "vian-menu.json"
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return path


def _snapshots(tmp_path: Path) -> list[BrandSnapshot]:
    factory = make_factory(make_settings(tmp_path))
    with factory() as session:
        return list(session.scalars(select(BrandSnapshot)))


def test_cli_imports_menu_and_prints_vietnamese_summary(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    make_factory(make_settings(tmp_path))  # the schema comes from migrations in real use

    code = main(_args(tmp_path, _menu_file(tmp_path)))

    out = capsys.readouterr().out
    (snapshot,) = _snapshots(tmp_path)
    assert code == 0
    assert "1 món" in out and "1 set" in out
    assert str(snapshot.id) in out
    assert snapshot.approved_by == "chủ nhà hàng"


def test_cli_reimport_is_idempotent(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    make_factory(make_settings(tmp_path))
    menu = _menu_file(tmp_path)

    assert main(_args(tmp_path, menu)) == 0
    assert main(_args(tmp_path, menu)) == 0

    assert len(_snapshots(tmp_path)) == 1


def test_cli_refuses_unreviewed_menu(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    make_factory(make_settings(tmp_path))
    menu = _menu_file(tmp_path, dict(MENU, needs_owner_review=True))

    code = main(_args(tmp_path, menu))

    captured = capsys.readouterr()
    assert code == 2
    assert "chưa được chủ quán duyệt" in captured.err
    assert _snapshots(tmp_path) == []


def test_cli_reports_missing_database_tables(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code = main(_args(tmp_path, _menu_file(tmp_path)))

    assert code == 3
    assert "alembic" in capsys.readouterr().err
