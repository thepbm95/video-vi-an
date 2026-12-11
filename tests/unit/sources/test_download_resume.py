import json
import subprocess
from collections.abc import Iterator, Sequence
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

import vian_studio.sources.yt_dlp_client as client_module
from vian_studio.config import Settings
from vian_studio.db import create_db_engine, session_factory
from vian_studio.domain.enums import SourceStatus
from vian_studio.jobs.service import JobService
from vian_studio.models import Base, SourceVideo
from vian_studio.sources.import_service import SourceImportService
from vian_studio.sources.schemas import DiscoveredVideo
from vian_studio.sources.yt_dlp_client import YtDlpClient

CHANNEL = "https://www.tiktok.com/@vianrestaurant"
VIDEO_ID = "7300000000000000001"


class ChannelRunner:
    """Fake yt-dlp: serves one-video discovery and writes an output file on download."""

    def __call__(self, args: Sequence[str], **_: Any) -> subprocess.CompletedProcess[str]:
        if "--dump-single-json" in args:
            entry = {"id": VIDEO_ID, "url": f"{CHANNEL}/video/{VIDEO_ID}", "title": "t"}
            stdout = json.dumps({"entries": [entry]})
            return subprocess.CompletedProcess(list(args), 0, stdout, "")
        template = Path(args[list(args).index("-o") + 1])
        template.parent.mkdir(parents=True, exist_ok=True)
        (template.parent / "source.mp4").write_bytes(b"video-bytes")
        return subprocess.CompletedProcess(list(args), 0, "", "")


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(
        _env_file=None,
        data_root=tmp_path / "data",
        database_url=f"sqlite:///{(tmp_path / 'data' / 'test.db').as_posix()}",
    )


@pytest.fixture
def factory(settings: Settings) -> Iterator[sessionmaker[Session]]:
    engine = create_db_engine(settings)
    Base.metadata.create_all(engine)
    yield session_factory(settings, engine=engine)
    engine.dispose()


def test_failed_placement_is_retryable_and_archive_written_only_after_commit(
    settings: Settings, factory: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
) -> None:
    archive = settings.data_root / "raw" / "tiktok" / "archive.txt"
    client = YtDlpClient(command=("fake",), runner=ChannelRunner(), archive_file=archive)
    service = SourceImportService(settings, factory, JobService(factory), client)

    real_replace = client_module.os.replace
    calls = {"n": 0}

    def flaky_replace(src: Any, dst: Any) -> None:
        calls["n"] += 1
        if calls["n"] == 1:
            raise PermissionError("file locked by antivirus")
        real_replace(src, dst)

    monkeypatch.setattr(client_module.os, "replace", flaky_replace)

    first = service.sync_channel(CHANNEL)
    assert first.failed == 1 and first.retryable is True and first.downloaded == 0
    assert not archive.exists() or VIDEO_ID not in archive.read_text(encoding="utf-8")
    with factory() as s:
        row = s.scalars(select(SourceVideo)).one()
        assert row.import_status is SourceStatus.FAILED and row.file_path is None

    second = service.sync_channel(CHANNEL)
    assert second.failed == 0 and second.downloaded == 1
    with factory() as s:
        row = s.scalars(select(SourceVideo)).one()
        assert row.import_status is SourceStatus.DOWNLOADED and row.file_path is not None
    assert archive.read_text(encoding="utf-8").splitlines() == [f"tiktok {VIDEO_ID}"]


def test_discover_still_lists_archived_entries(settings: Settings) -> None:
    # The DB (UNIQUE platform id) is the dedupe authority; the archive never hides a listing.
    archive = settings.data_root / "archive.txt"
    client = YtDlpClient(command=("fake",), runner=ChannelRunner(), archive_file=archive)
    client.mark_archived(VIDEO_ID)
    videos: list[DiscoveredVideo] = client.discover(CHANNEL)
    assert [v.platform_video_id for v in videos] == [VIDEO_ID]


def test_a_corrupt_archive_does_not_stop_the_sync(
    settings: Settings, factory: sessionmaker[Session]
) -> None:
    archive = settings.data_root / "raw" / "tiktok" / "archive.txt"
    archive.parent.mkdir(parents=True, exist_ok=True)
    archive.write_bytes(b"tiktok 123\n\xff\xfe\x80 not utf-8\n")
    client = YtDlpClient(command=("fake",), runner=ChannelRunner(), archive_file=archive)
    service = SourceImportService(settings, factory, JobService(factory), client)

    for _ in range(2):  # the same on every run: the archive is advisory
        summary = service.sync_channel(CHANNEL)
        assert summary.error is None and summary.failed == 0
        assert any("archive not updated" in message for message in summary.errors)
    with factory() as s:
        assert s.scalars(select(SourceVideo)).one().import_status is SourceStatus.DOWNLOADED


class FlvRunner(ChannelRunner):
    """yt-dlp that can only produce a container the studio does not accept."""

    def __init__(self) -> None:
        self.downloads = 0

    def __call__(self, args: Sequence[str], **_: Any) -> subprocess.CompletedProcess[str]:
        if "--dump-single-json" in args:
            return super().__call__(args)
        self.downloads += 1
        template = Path(args[list(args).index("-o") + 1])
        template.parent.mkdir(parents=True, exist_ok=True)
        (template.parent / "source.flv").write_bytes(b"flv-bytes")
        return subprocess.CompletedProcess(list(args), 0, "", "")


def test_an_unsupported_video_type_is_failed_once_and_not_downloaded_again(
    settings: Settings, factory: sessionmaker[Session]
) -> None:
    runner = FlvRunner()
    client = YtDlpClient(command=("fake",), runner=runner)
    service = SourceImportService(settings, factory, JobService(factory), client)

    first = service.sync_channel(CHANNEL)
    assert first.failed == 1 and first.retryable is False
    assert "unsupported video type: .flv" in first.errors[0]
    with factory() as s:
        row = s.scalars(select(SourceVideo)).one()
        assert row.import_status is SourceStatus.FAILED and row.file_path is None
        assert row.last_error is not None and ".flv" in row.last_error

    for _ in range(2):  # later syncs leave the row alone: no download, no new failure
        again = service.sync_channel(CHANNEL)
        assert again.failed == 0 and again.downloaded == 0 and again.retryable is False
    assert runner.downloads == 1
