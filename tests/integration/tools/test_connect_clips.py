"""Nối kho clip: xếp hàng nhập từ một thư mục, chạy việc nhập, khớp tên theo hash."""

import hashlib
import json
from pathlib import Path

import pytest
from sqlalchemy import select
from tests.helpers.scenes import make_factory, make_settings

from vian_studio.domain.enums import JobKind, JobStatus
from vian_studio.jobs.runner import JobRunner
from vian_studio.models import Job, SourceVideo
from vian_studio.sources.jobs import make_source_import_handler
from vian_studio.tools.connect_clips import (
    find_videos,
    job_counts,
    main,
    progress_line,
    queue_imports,
)
from vian_studio.tools.import_vian_knowledge import KNOWLEDGE_FOLDER, load_knowledge

MP4 = b"\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00mp42isom" + b"frame" * 500


def _folder(tmp_path: Path) -> Path:
    folder = tmp_path / "kho-clip"
    (folder / "con").mkdir(parents=True)
    (folder / "1.mp4").write_bytes(MP4 + b"1")
    (folder / "con" / "ten-khac.mp4").write_bytes(MP4 + b"2")
    (folder / "ghi-chu.txt").write_text("không phải clip", encoding="utf-8")
    (folder / ".an.mp4").write_bytes(MP4)
    (folder / "rong.mp4").write_bytes(b"")
    return folder


def test_only_video_files_are_found_and_hidden_ones_are_skipped(tmp_path: Path) -> None:
    folder = _folder(tmp_path)
    assert [p.name for p in find_videos(folder)] == ["1.mp4", "rong.mp4", "ten-khac.mp4"]
    assert [p.name for p in find_videos(folder, recursive=False)] == ["1.mp4", "rong.mp4"]


def test_queue_then_import_keeps_the_original_and_names_the_clip_by_hash(tmp_path: Path) -> None:
    settings = make_settings(tmp_path)
    factory = make_factory(settings)
    folder = _folder(tmp_path)
    # The catalog knows the second file by another name (it was renamed on this machine).
    digest = hashlib.sha256(MP4 + b"2").hexdigest()
    root = tmp_path / "vi-an"
    (root / "menu").mkdir(parents=True)
    (root / "menu" / "vian-menu.json").write_bytes(
        (KNOWLEDGE_FOLDER / "menu" / "vian-menu.json").read_bytes()
    )
    (root / "catalog").mkdir()
    (root / "catalog" / "clip-index.json").write_text(
        json.dumps({"schema": 1, "clips": [{"clip": "77.mp4", "sha256": digest}]}),
        encoding="utf-8",
    )
    lines: list[str] = []

    stats = queue_imports(settings, factory, folder, load_knowledge(root), lines.append)

    assert (stats.found, stats.queued, stats.already, len(stats.empty)) == (3, 2, 0, 1)
    with factory() as session:
        jobs = session.scalars(select(Job).where(Job.kind == JobKind.SOURCE_IMPORT)).all()
        assert sorted(job.payload["caption"] for job in jobs) == ["1", "77"]
        assert all(job.payload["upload"].startswith("inbox/video/") for job in jobs)

    runner = JobRunner(settings, factory)
    runner.register(JobKind.SOURCE_IMPORT, make_source_import_handler())
    runner.run_pending()

    with factory() as session:
        sources = {s.caption: s for s in session.scalars(select(SourceVideo))}
        assert set(sources) == {"1", "77"} and sources["77"].hash == digest
        stored = sources["77"].file_path
        assert stored is not None and (settings.data_root / stored).is_file()
        analyse = session.scalars(select(Job).where(Job.kind == JobKind.SOURCE_ANALYZE)).all()
        assert len(analyse) == 2  # the existing import path queued the analysis
    assert (folder / "1.mp4").read_bytes() == MP4 + b"1"  # the original is untouched
    assert not any(p.is_file() for p in (settings.data_root / "inbox" / "video").rglob("*"))

    again = queue_imports(settings, factory, folder, None, lines.append)
    assert (again.queued, again.already) == (0, 2)  # same bytes: already in the store


def test_dry_run_lists_but_queues_nothing(tmp_path: Path) -> None:
    settings = make_settings(tmp_path)
    factory = make_factory(settings)
    lines: list[str] = []
    stats = queue_imports(settings, factory, _folder(tmp_path), None, lines.append, dry_run=True)
    assert stats.queued == 2 and any("sẽ nhập" in line for line in lines)
    with factory() as session:
        assert session.scalars(select(Job)).all() == []
    assert not (settings.data_root / "inbox").exists()


def test_progress_line_counts_the_pipeline_jobs(tmp_path: Path) -> None:
    settings = make_settings(tmp_path)
    factory = make_factory(settings)
    assert progress_line(job_counts(factory)) == "Tiến trình: chưa có việc"
    queue_imports(settings, factory, _folder(tmp_path), None, lambda _line: None)
    assert "nhập 0/2" in progress_line(job_counts(factory))
    with factory() as session:
        job = session.scalars(select(Job)).first()
        assert job is not None
        job.status = JobStatus.SUCCEEDED
        session.commit()
    assert "nhập 1/2" in progress_line(job_counts(factory))


def test_cli_dry_run_and_missing_folder(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    settings = make_settings(tmp_path)
    make_factory(settings)
    db = ["--db-url", settings.database_url, "--data-root", str(settings.data_root)]
    assert main(["--folder", str(_folder(tmp_path)), "--dry-run", *db]) == 0
    assert "Tìm thấy 3 clip: 2 mới" in capsys.readouterr().out
    assert main(["--folder", str(tmp_path / "khong-co"), *db]) == 2
