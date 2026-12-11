"""Import the owner-approved menu file: `python -m vian_studio.brand.import_menu --file ...`.

Runs against the database/data root from `Settings` (or `--db-url` / `--data-root`). It does not
create tables: apply the migrations first (`alembic upgrade head`).
"""

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path

from sqlalchemy.exc import OperationalError

from vian_studio.brand.service import BrandSyncService
from vian_studio.config import Settings, get_settings
from vian_studio.db import create_db_engine, session_factory
from vian_studio.domain.errors import MenuImportError


def _utf8_streams() -> None:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            reconfigure(encoding="utf-8")


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="vian_studio.brand.import_menu",
        description="Nhập menu đã được chủ nhà hàng duyệt từ file JSON",
    )
    parser.add_argument("--file", type=Path, required=True, help="đường dẫn file vian-menu.json")
    parser.add_argument("--reviewer", required=True, help="người duyệt (tối đa 120 ký tự)")
    parser.add_argument("--db-url", help="ghi đè VIAN_DATABASE_URL")
    parser.add_argument("--data-root", type=Path, help="ghi đè VIAN_DATA_ROOT")
    args = parser.parse_args(argv)
    _utf8_streams()

    settings: Settings = get_settings()
    overrides: dict[str, object] = {}
    if args.db_url:
        overrides["database_url"] = args.db_url
    if args.data_root:
        overrides["data_root"] = args.data_root
    if overrides:
        settings = settings.model_copy(update=overrides)

    engine = create_db_engine(settings)
    try:
        service = BrandSyncService(settings, session_factory(settings, engine=engine))
        snapshot = service.import_menu_file(args.file, reviewer=args.reviewer)
    except MenuImportError as exc:
        print(f"Không nhập menu: {exc}", file=sys.stderr)
        return 2
    except ValueError as exc:
        print(f"Tham số không hợp lệ: {exc}", file=sys.stderr)
        return 2
    except OperationalError:
        print(
            "Không mở được cơ sở dữ liệu hoặc chưa có bảng; chạy `alembic upgrade head` trước.",
            file=sys.stderr,
        )
        return 3
    finally:
        engine.dispose()

    data = snapshot.extracted_data
    print(
        f"Đã nhập menu: {data['item_count']} món, {data['set_count']} set. "
        f"Snapshot {snapshot.id} (đã duyệt bởi {snapshot.approved_by})."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
