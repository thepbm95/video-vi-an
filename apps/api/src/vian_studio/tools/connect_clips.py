"""Nối kho clip có sẵn: `python -m vian_studio.tools.connect_clips --folder <thư mục clip>`.

Quét một thư mục clip đã lọc, đưa từng clip vào kho của studio bằng đường nhập có sẵn (việc
`source_import` trong hàng đợi, giống tải lên trên giao diện), rồi chạy worker để phân tích
(cắt cảnh, khung hình, chữ, giọng nói nếu đã cài gói ML) và in tiến trình. Xong thì khớp lại
kiến thức Vị An: nhãn món đã xác nhận, bài học Báo sai, mô tả danh mục (chặng `match` của
`import_vian_knowledge`), khớp clip theo hash nội dung (ưu tiên) hoặc theo tên file.

- File gốc KHÔNG bị sửa hay xoá: studio chỉ đọc rồi chép vào `data/originals/`.
- Chạy lại được: clip đã có trong kho (cùng hash) được bỏ qua.
- `--dry-run` chỉ liệt kê. `--no-analyze` chỉ xếp hàng nhập, không chạy worker.
"""

import argparse
import os
import shutil
import sys
import threading
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session, sessionmaker

from vian_studio.config import Settings, get_settings, resolve_under_data_root
from vian_studio.db import create_db_engine, session_factory
from vian_studio.domain.enums import JobKind, JobStatus
from vian_studio.jobs.service import JobService
from vian_studio.models import Job, Scene, SourceVideo
from vian_studio.repositories import SourceVideoRepository
from vian_studio.sources.jobs import INBOX_VIDEO
from vian_studio.sources.storage import VIDEO_EXTENSIONS, sha256_file
from vian_studio.tools.import_vian_knowledge import (
    KNOWLEDGE_FOLDER,
    Knowledge,
    KnowledgeError,
    Report,
    import_match,
    load_knowledge,
    record_audit,
)

PROGRESS_SECONDS = 10.0
_PIPELINE = (JobKind.SOURCE_IMPORT, JobKind.SOURCE_ANALYZE, JobKind.SOURCE_INDEX)


@dataclass
class ConnectStats:
    found: int = 0
    queued: int = 0
    already: int = 0
    empty: list[str] = field(default_factory=list)
    names: dict[str, str] = field(default_factory=dict)  # staged file -> caption


def find_videos(folder: Path, *, recursive: bool = True) -> list[Path]:
    """Video files of `folder` (by extension), sorted by name; hidden files are skipped."""
    pattern = "**/*" if recursive else "*"
    files = [
        path
        for path in folder.glob(pattern)
        if path.is_file()
        and not path.name.startswith(".")
        and path.suffix.lstrip(".").lower() in VIDEO_EXTENSIONS
    ]
    return sorted(files, key=lambda path: (len(path.name), path.name.casefold(), str(path)))


def _caption_for(path: Path, sha: str, knowledge: Knowledge | None) -> str:
    """The catalog's name for a clip known by hash (`95` for a file renamed on this machine),
    else the file name without its extension."""
    if knowledge is not None:
        for item in knowledge.clip_index:
            if item["sha256"].lower() == sha:
                return str(item["clip"]).rsplit(".", 1)[0]
    return path.stem


def _stage(settings: Settings, path: Path, sha: str) -> str:
    """Hard-link (else copy) `path` into the upload inbox; returns the path under data_root."""
    relative = f"{INBOX_VIDEO}/{sha[:16]}/{path.name}"
    target = resolve_under_data_root(relative, settings=settings)
    target.parent.mkdir(parents=True, exist_ok=True)
    if not target.exists():
        try:
            os.link(path, target)
        except OSError:
            shutil.copyfile(path, target)
    return relative


def queue_imports(
    settings: Settings,
    factory: sessionmaker[Session],
    folder: Path,
    knowledge: Knowledge | None,
    say: Callable[[str], None],
    *,
    dry_run: bool = False,
    recursive: bool = True,
    limit: int | None = None,
) -> ConnectStats:
    """Queue a `source_import` job for every clip of `folder` that is not in the store yet."""
    stats = ConnectStats()
    files = find_videos(folder, recursive=recursive)
    if limit is not None:
        files = files[:limit]
    stats.found = len(files)
    jobs = JobService(factory)
    seen: set[str] = set()
    for number, path in enumerate(files, 1):
        try:
            if path.stat().st_size == 0:
                stats.empty.append(path.name)
                say(f"[{number}/{stats.found}] {path.name}: file rỗng, bỏ qua")
                continue
            sha = sha256_file(path)
        except OSError as exc:
            stats.empty.append(path.name)
            say(f"[{number}/{stats.found}] {path.name}: không đọc được ({exc.__class__.__name__})")
            continue
        with factory() as session:
            known = SourceVideoRepository(session).get_by_hash(sha) is not None
        if known or sha in seen:
            stats.already += 1
            say(f"[{number}/{stats.found}] {path.name}: đã có trong kho")
            continue
        seen.add(sha)
        caption = _caption_for(path, sha, knowledge)
        stats.queued += 1
        if dry_run:
            say(f"[{number}/{stats.found}] {path.name}: sẽ nhập (tên hiển thị {caption})")
            continue
        relative = _stage(settings, path, sha)
        jobs.enqueue(
            JobKind.SOURCE_IMPORT,
            {"upload": relative, "caption": caption},
            dedupe_key=f"{JobKind.SOURCE_IMPORT.value}:{sha}",
        )
        say(f"[{number}/{stats.found}] {path.name}: đã xếp hàng nhập (tên hiển thị {caption})")
    return stats


def job_counts(factory: sessionmaker[Session]) -> dict[str, dict[str, int]]:
    """{kind: {status: n}} for the clip pipeline jobs."""
    result: dict[str, dict[str, int]] = {}
    with factory() as session:
        rows = session.execute(
            select(Job.kind, Job.status, func.count())
            .where(Job.kind.in_(_PIPELINE))
            .group_by(Job.kind, Job.status)
        )
        for kind, status, count in rows:
            result.setdefault(kind.value, {})[status.value] = count
    return result


def progress_line(counts: dict[str, dict[str, int]]) -> str:
    names = {
        JobKind.SOURCE_IMPORT.value: "nhập",
        JobKind.SOURCE_ANALYZE.value: "phân tích",
        JobKind.SOURCE_INDEX.value: "lập chỉ mục",
    }
    parts = []
    for kind, label in names.items():
        by_status = counts.get(kind, {})
        total = sum(by_status.values())
        if total:
            done = by_status.get(JobStatus.SUCCEEDED.value, 0)
            failed = by_status.get(JobStatus.FAILED.value, 0)
            parts.append(f"{label} {done}/{total}" + (f" (lỗi {failed})" if failed else ""))
    return "Tiến trình: " + (", ".join(parts) if parts else "chưa có việc")


def run_pipeline(
    settings: Settings,
    factory: sessionmaker[Session],
    say: Callable[[str], None],
    *,
    interval: float = PROGRESS_SECONDS,
) -> None:
    """Run the studio worker until the queue is drained, printing progress every `interval`."""
    from vian_studio.worker import run_worker  # heavy imports only when really analysing

    stop = threading.Event()

    def watch() -> None:
        last = ""
        while not stop.wait(interval):
            line = progress_line(job_counts(factory))
            if line != last:
                say(line)
                last = line

    watcher = threading.Thread(target=watch, daemon=True)
    watcher.start()
    try:
        run_worker(settings, once=True)
    finally:
        stop.set()
        watcher.join(timeout=interval + 1)
    say(progress_line(job_counts(factory)))


def library_summary(factory: sessionmaker[Session]) -> str:
    with factory() as session:
        sources = session.scalar(select(func.count()).select_from(SourceVideo)) or 0
        scenes = session.scalar(select(func.count()).select_from(Scene)) or 0
        failed = (
            session.scalar(
                select(func.count())
                .select_from(Job)
                .where(Job.kind.in_(_PIPELINE), Job.status == JobStatus.FAILED)
            )
            or 0
        )
    return f"Kho clip: {sources} clip, {scenes} cảnh, {failed} việc lỗi."


def _utf8_streams() -> None:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            reconfigure(encoding="utf-8")


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="vian_studio.tools.connect_clips",
        description="Nối kho clip có sẵn vào studio: nhập, phân tích, khớp nhãn món",
    )
    parser.add_argument("--folder", type=Path, required=True, help="thư mục chứa clip đã lọc")
    parser.add_argument("--knowledge-dir", type=Path, default=KNOWLEDGE_FOLDER)
    parser.add_argument("--no-recursive", action="store_true", help="không quét thư mục con")
    parser.add_argument("--limit", type=int, help="chỉ nhập N clip đầu (thử)")
    parser.add_argument("--dry-run", action="store_true", help="chỉ liệt kê, không ghi gì")
    parser.add_argument("--no-analyze", action="store_true", help="chỉ xếp hàng nhập")
    parser.add_argument("--progress-seconds", type=float, default=PROGRESS_SECONDS)
    parser.add_argument("--db-url", help="ghi đè VIAN_DATABASE_URL")
    parser.add_argument("--data-root", type=Path, help="ghi đè VIAN_DATA_ROOT")
    args = parser.parse_args(argv)
    _utf8_streams()

    if not args.folder.is_dir():
        print(f"Không thấy thư mục clip: {args.folder}", file=sys.stderr)
        return 2
    knowledge: Knowledge | None
    try:
        knowledge = load_knowledge(args.knowledge_dir)
    except KnowledgeError as exc:
        print(f"Cảnh báo: không đọc được kiến thức ({exc}); vẫn nhập clip.", file=sys.stderr)
        knowledge = None

    settings: Settings = get_settings()
    overrides: dict[str, object] = {}
    if args.db_url:
        overrides["database_url"] = args.db_url
    if args.data_root:
        overrides["data_root"] = args.data_root
    if overrides:
        settings = settings.model_copy(update=overrides)

    def say(line: str) -> None:
        print(line, flush=True)

    engine = create_db_engine(settings)
    try:
        factory = session_factory(settings, engine=engine)
        stats = queue_imports(
            settings,
            factory,
            args.folder,
            knowledge,
            say,
            dry_run=args.dry_run,
            recursive=not args.no_recursive,
            limit=args.limit,
        )
        say(
            f"Tìm thấy {stats.found} clip: {stats.queued} mới, {stats.already} đã có, "
            f"{len(stats.empty)} lỗi/rỗng."
        )
        if args.dry_run or args.no_analyze:
            return 0
        run_pipeline(settings, factory, say, interval=args.progress_seconds)
        say(library_summary(factory))
        if knowledge is not None:
            report = Report()
            import_match(factory, knowledge, report, dry_run=False)
            for line in report.lines:
                say(line)
            record_audit(factory, report, "match")
    except OperationalError:
        print(
            "Không mở được cơ sở dữ liệu hoặc chưa có bảng; chạy `alembic upgrade head` trước.",
            file=sys.stderr,
        )
        return 3
    finally:
        engine.dispose()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
