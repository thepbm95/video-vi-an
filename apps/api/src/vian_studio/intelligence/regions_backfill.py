"""Dò vùng (đĩa, nồi, chảo, bát, đĩa) cho các cảnh đã có sẵn, chạy tay.

`python -m vian_studio.intelligence.regions_backfill [--only-missing | --no-only-missing]
[--limit N] [--dry-run] [--db-url URL] [--data-root DIR]`

The import pass runs the regions stage only for new sources, and only with
`VIAN_IMPORT_REGIONS=true`. This command runs the same stage (`RegionsStage`, the same detector and
the same scene selection, `select_targets`) for the scenes already in the library. The flag is not
needed here.
- default `--only-missing`: scenes with no regions, or regions of another `regions_version`;
  `--no-only-missing` also redoes the scenes of the current version;
- one scene at a time, one commit per scene: a stopped run (Ctrl+C, a crash) keeps what it
  finished, and the next run selects only what is left;
- `--dry-run` counts the scenes and writes nothing (the detector is not loaded).

It runs in this process, not through the job queue: the job kinds are a CHECK constraint in the
schema, and a new kind would need a table-rebuilding migration.

Exit codes: 0 done (or nothing to do), 1 stopped by an error (run it again), 2 cannot start
(missing `ml` extra, the detector's version differs from `regions_version`, bad arguments).
"""

import argparse
import sys
import time
import uuid
from collections.abc import Callable, Sequence
from pathlib import Path

from sqlalchemy.orm import Session, sessionmaker

from vian_studio.config import Settings, get_settings
from vian_studio.db import create_db_engine, session_factory
from vian_studio.domain.errors import IntelligenceDependencyError
from vian_studio.intelligence.regions import RegionsFactory, build_regions_stage, select_targets


def _format_seconds(seconds: float) -> str:
    minutes, rest = divmod(int(round(seconds)), 60)
    return f"{minutes} phút {rest} giây" if minutes else f"{rest} giây"


def run_backfill(
    settings: Settings,
    *,
    factory: sessionmaker[Session],
    source_id: uuid.UUID | None = None,
    only_missing: bool = True,
    limit: int | None = None,
    dry_run: bool = False,
    stage_factory: RegionsFactory = build_regions_stage,
    report: Callable[[str], None] = print,
) -> int:
    """Select the scenes, then detect them one by one. Returns the exit code (see the module
    docstring)."""
    version = settings.regions_version
    targets = select_targets(
        factory, version, source_id=source_id, only_missing=only_missing, limit=limit
    )
    scope = (
        "cảnh chưa có vùng hoặc có vùng phiên bản cũ"
        if only_missing
        else "mọi cảnh đủ điều kiện (kể cả đã đúng phiên bản)"
    )
    report(f"Phiên bản vùng: {version}. Chọn: {scope}.")
    if dry_run:
        report(f"Chạy thử: {len(targets)} cảnh sẽ được dò. Không ghi gì.")
        return 0
    if not targets:
        report("Không có cảnh nào cần dò.")
        return 0
    try:
        stage = stage_factory(settings, factory)
    except IntelligenceDependencyError as exc:
        report(f"Không chạy được: {exc}")
        return 2
    if stage.detector.version != version:
        report(
            f"Bộ dò có phiên bản {stage.detector.version}, khác regions_version {version}: "
            "dừng, không ghi gì."
        )
        return 2

    report(f"Bắt đầu dò {len(targets)} cảnh.")
    started = time.monotonic()

    def progress(done: int, total: int) -> None:
        elapsed = time.monotonic() - started
        rate = done / elapsed if elapsed > 0 else 0.0
        left = elapsed / done * (total - done)
        report(
            f"[{done}/{total}] {rate:.2f} cảnh/giây, đã chạy {elapsed:.0f} s, "
            f"còn khoảng {_format_seconds(left)}"
        )

    try:
        result = stage.run_targets(targets, on_scene=progress)
    except Exception as exc:
        report(
            f"Dừng giữa chừng: {type(exc).__name__}: {exc}. "
            "Cảnh đã xong được giữ; chạy lại lệnh để dò tiếp."
        )
        return 1
    report(
        f"Xong: dò {result.detected} cảnh, bỏ qua {result.skipped} "
        f"(thiếu ảnh khung), không đo được chuyển động {result.motion_failed}."
    )
    return 0


def _utf8_streams() -> None:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            reconfigure(encoding="utf-8")


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="vian_studio.intelligence.regions_backfill",
        description="Dò vùng đĩa/nồi/chảo/bát/đĩa cho các cảnh đã có sẵn",
    )
    parser.add_argument(
        "--only-missing",
        action=argparse.BooleanOptionalAction,
        default=True,
        help=(
            "mặc định: chỉ cảnh chưa có vùng hoặc vùng phiên bản cũ; "
            "--no-only-missing dò lại cả cảnh đúng phiên bản"
        ),
    )
    parser.add_argument(
        "--limit", type=int, help="chỉ dò N cảnh đầu (theo nguồn, rồi theo thời gian)"
    )
    parser.add_argument(
        "--dry-run", action="store_true", help="chỉ đếm số cảnh, không dò, không ghi"
    )
    parser.add_argument("--db-url", help="ghi đè VIAN_DATABASE_URL")
    parser.add_argument("--data-root", type=Path, help="ghi đè VIAN_DATA_ROOT")
    _utf8_streams()  # before parsing: --help prints here
    args = parser.parse_args(argv)
    if args.limit is not None and args.limit < 1:
        parser.error("--limit phải lớn hơn 0")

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
        factory = session_factory(settings, engine=engine)
        return run_backfill(
            settings,
            factory=factory,
            only_missing=args.only_missing,
            limit=args.limit,
            dry_run=args.dry_run,
            report=lambda line: print(line, flush=True),
        )
    finally:
        engine.dispose()


if __name__ == "__main__":
    raise SystemExit(main())
