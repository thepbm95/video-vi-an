import hashlib
import json
from collections.abc import Iterator
from pathlib import Path

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from vian_studio.config import Settings
from vian_studio.db import create_db_engine, session_factory
from vian_studio.domain.enums import (
    JobKind,
    SourcePlatform,
    SourceQuality,
    SourceStatus,
)
from vian_studio.domain.errors import UnsafePathError
from vian_studio.jobs.service import JobService
from vian_studio.models import Base, Job, SourceVideo
from vian_studio.sources.import_service import SourceImportError, SourceImportService
from vian_studio.sources.schemas import DiscoveredVideo, DownloadResult, ManualImport
from vian_studio.sources.yt_dlp_client import YtDlpError

FIXTURE = Path(__file__).parents[2] / "fixtures" / "tiktok" / "channel.json"
CHANNEL = "https://www.tiktok.com/@vianrestaurant"
ID1, ID2, ID3, ID4 = (f"730000000000000000{n}" for n in (1, 2, 3, 4))


def _fixture_videos() -> list[DiscoveredVideo]:
    entries = json.loads(FIXTURE.read_text(encoding="utf-8"))["entries"]
    return [
        DiscoveredVideo(
            platform_video_id=e.get("id"),
            url=e.get("url"),
            caption=e.get("description"),
            duration_ms=round(e["duration"] * 1000) if "duration" in e else None,
            extracted_meta={"uploader": e.get("uploader")},
        )
        for e in entries
    ]


class FakeExtractor:
    def __init__(self) -> None:
        self.videos = _fixture_videos()
        self.discover_error: YtDlpError | None = None
        self.download_errors: dict[str, YtDlpError] = {}
        self.contents: dict[str, bytes] = {}
        self.downloaded: list[str] = []
        self.archived: list[str] = []

    def mark_archived(self, video_id: str) -> None:
        self.archived.append(video_id)

    def discover(self, channel_url: str) -> list[DiscoveredVideo]:
        if self.discover_error is not None:
            raise self.discover_error
        return self.videos

    def download(self, video: DiscoveredVideo, destination: Path) -> DownloadResult:
        assert video.platform_video_id is not None
        if video.platform_video_id in self.download_errors:
            raise self.download_errors[video.platform_video_id]
        destination.mkdir(parents=True, exist_ok=True)
        path = destination / "source.mp4"
        data = self.contents.get(
            video.platform_video_id, f"bytes-{video.platform_video_id}".encode()
        )
        path.write_bytes(data)
        self.downloaded.append(video.platform_video_id)
        return DownloadResult(path=path, extension="mp4", size_bytes=len(data))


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


@pytest.fixture
def extractor() -> FakeExtractor:
    return FakeExtractor()


@pytest.fixture
def service(
    settings: Settings, factory: sessionmaker[Session], extractor: FakeExtractor
) -> SourceImportService:
    return SourceImportService(settings, factory, JobService(factory), extractor)


def extractor_archived(service: SourceImportService) -> list[str]:
    extractor = service._extractor
    assert isinstance(extractor, FakeExtractor)
    return extractor.archived


def _sources(factory: sessionmaker[Session]) -> list[SourceVideo]:
    with factory() as s:
        return list(s.scalars(select(SourceVideo).order_by(SourceVideo.platform_video_id)))


def _by_video_id(factory: sessionmaker[Session]) -> dict[str | None, SourceVideo]:
    return {r.platform_video_id: r for r in _sources(factory)}


def _analyze_jobs(factory: sessionmaker[Session]) -> list[Job]:
    with factory() as s:
        return list(s.scalars(select(Job).where(Job.kind == JobKind.SOURCE_ANALYZE)))


def _inbox_file(settings: Settings, name: str, data: bytes) -> Path:
    inbox = settings.data_root / "inbox"
    inbox.mkdir(parents=True, exist_ok=True)
    path = inbox / name
    path.write_bytes(data)
    return path


def test_sync_ingests_valid_entries_and_skips_missing_metadata(
    service: SourceImportService, factory: sessionmaker[Session], settings: Settings
) -> None:
    summary = service.sync_channel(CHANNEL)

    assert summary.error is None
    assert summary.discovered == 6
    assert summary.created == 3  # ID1, ID2, ID4; no-id and no-url entries are skipped
    assert summary.skipped_missing_metadata == 2
    assert len(summary.skipped) == 2
    assert any("missing platform_video_id" in r for r in summary.skipped)
    assert any(ID3 in r and "missing url" in r for r in summary.skipped)
    assert summary.duplicates == 1  # ID2 repeated in the same listing
    assert summary.downloaded == 3 and summary.failed == 0

    rows = _by_video_id(factory)
    assert set(rows) == {ID1, ID2, ID4}
    first = rows[ID1]
    assert first.platform is SourcePlatform.TIKTOK
    assert first.import_status is SourceStatus.DOWNLOADED
    assert first.file_path == f"raw/tiktok/{ID1}/source.mp4"
    assert first.hash == hashlib.sha256(f"bytes-{ID1}".encode()).hexdigest()
    assert first.source_quality is SourceQuality.UNKNOWN
    assert first.duration_ms == 23400
    assert rows[ID4].caption is None and rows[ID4].duration_ms is None
    on_disk = settings.data_root / "raw" / "tiktok" / ID1
    assert (on_disk / "source.mp4").is_file()
    info = json.loads((on_disk / "info.json").read_text(encoding="utf-8"))
    assert info["platform_video_id"] == ID1
    assert len(_analyze_jobs(factory)) == 3
    assert sorted(extractor_archived(service)) == [ID1, ID2, ID4]


def test_sync_twice_is_idempotent_and_does_not_redownload(
    service: SourceImportService, factory: sessionmaker[Session], extractor: FakeExtractor
) -> None:
    service.sync_channel(CHANNEL)
    extractor.downloaded.clear()
    second = service.sync_channel(CHANNEL)

    assert second.created == 0 and second.existing == 3 and second.downloaded == 0
    assert extractor.downloaded == []
    assert len(_sources(factory)) == 3
    assert len(_analyze_jobs(factory)) == 3


def test_extractor_failure_preserves_old_rows_and_reports_retryable_error(
    service: SourceImportService, factory: sessionmaker[Session], extractor: FakeExtractor
) -> None:
    service.sync_channel(CHANNEL)

    def snapshot() -> list[tuple[object, ...]]:
        return [
            (r.id, r.import_status, r.file_path, r.hash, r.updated_at) for r in _sources(factory)
        ]

    before = snapshot()
    jobs_before = len(_analyze_jobs(factory))

    extractor.discover_error = YtDlpError("HTTP 429 rate limited token=***", retryable=True)
    summary = service.sync_channel(CHANNEL)

    assert summary.error is not None and "429" in summary.error
    assert summary.retryable is True
    assert summary.created == 0
    assert snapshot() == before
    assert len(_analyze_jobs(factory)) == jobs_before


def test_extractor_failure_message_is_sanitized_again(
    service: SourceImportService, extractor: FakeExtractor
) -> None:
    extractor.discover_error = YtDlpError("boom password=hunter2", retryable=True)
    summary = service.sync_channel(CHANNEL)
    assert summary.error is not None and "hunter2" not in summary.error


def test_manual_import_still_works_when_extractor_is_down(
    service: SourceImportService, extractor: FakeExtractor, settings: Settings
) -> None:
    extractor.discover_error = YtDlpError("down", retryable=True)
    assert service.sync_channel(CHANNEL).error is not None
    path = _inbox_file(settings, "clip.mp4", b"manual-bytes")
    source = service.import_local(path, ManualImport(caption="Bun bo"))
    assert source.platform is SourcePlatform.MANUAL


def test_download_failure_marks_only_that_row_failed(
    service: SourceImportService,
    factory: sessionmaker[Session],
    extractor: FakeExtractor,
    settings: Settings,
) -> None:
    extractor.download_errors[ID2] = YtDlpError("network password=hunter2", retryable=True)
    summary = service.sync_channel(CHANNEL)

    assert summary.failed == 1 and summary.downloaded == 2 and summary.retryable is True
    assert all("hunter2" not in e for e in summary.errors)
    failed = _by_video_id(factory)[ID2]
    assert failed.import_status is SourceStatus.FAILED
    assert failed.file_path is None and failed.hash is None
    assert failed.last_error is not None and "hunter2" not in failed.last_error
    assert not (settings.data_root / "raw" / "tiktok" / ID2 / "source.mp4").exists()

    # Retry succeeds without touching the completed rows.
    del extractor.download_errors[ID2]
    extractor.downloaded.clear()
    again = service.sync_channel(CHANNEL)
    assert again.downloaded == 1 and extractor.downloaded == [ID2]
    assert _by_video_id(factory)[ID2].file_path is not None


def test_existing_file_is_adopted_not_redownloaded_or_overwritten(
    service: SourceImportService,
    factory: sessionmaker[Session],
    extractor: FakeExtractor,
    settings: Settings,
) -> None:
    existing = settings.data_root / "raw" / "tiktok" / ID1
    existing.mkdir(parents=True)
    (existing / "source.mp4").write_bytes(b"already-here")

    service.sync_channel(CHANNEL)

    assert ID1 not in extractor.downloaded
    assert (existing / "source.mp4").read_bytes() == b"already-here"
    assert _by_video_id(factory)[ID1].hash == hashlib.sha256(b"already-here").hexdigest()


def test_downloaded_duplicate_content_is_not_stored_twice(
    service: SourceImportService,
    factory: sessionmaker[Session],
    extractor: FakeExtractor,
    settings: Settings,
) -> None:
    manual = service.import_local(
        _inbox_file(settings, "original.mp4", b"same-content"), ManualImport()
    )
    extractor.contents[ID1] = b"same-content"

    summary = service.sync_channel(CHANNEL)

    assert summary.duplicate_content == 1
    row = _by_video_id(factory)[ID1]
    assert row.hash is None and row.file_path is None
    assert row.linked_source_id == manual.id
    assert row.import_status is SourceStatus.BLOCKED
    assert not (settings.data_root / "raw" / "tiktok" / ID1 / "source.mp4").exists()


def test_import_local_duplicate_hash_with_different_filename(
    service: SourceImportService, factory: sessionmaker[Session], settings: Settings
) -> None:
    a = service.import_local(_inbox_file(settings, "a.mp4", b"same"), ManualImport())
    b = service.import_local(_inbox_file(settings, "renamed.mp4", b"same"), ManualImport())

    assert a.id == b.id
    assert len(_sources(factory)) == 1
    stored = list((settings.data_root / "originals").rglob("source.*"))
    assert len(stored) == 1
    assert a.file_path == f"originals/{hashlib.sha256(b'same').hexdigest()}/source.mp4"
    assert len(_analyze_jobs(factory)) == 1


def test_import_local_records_manual_row(service: SourceImportService, settings: Settings) -> None:
    path = _inbox_file(settings, "Clip.MOV", b"mov-bytes")
    source = service.import_local(path, ManualImport(caption="Canh chua"))

    assert source.platform is SourcePlatform.MANUAL
    assert source.source_quality is SourceQuality.ORIGINAL
    assert source.import_status is SourceStatus.DOWNLOADED
    assert source.caption == "Canh chua"
    assert source.file_path is not None and source.file_path.endswith("/source.mov")
    assert source.extracted_meta is not None
    assert source.extracted_meta["original_filename"] == "Clip.MOV"
    assert path.read_bytes() == b"mov-bytes"  # inbox copy untouched


def test_import_local_rejects_path_traversal(
    service: SourceImportService, settings: Settings, tmp_path: Path
) -> None:
    outside = tmp_path / "outside.mp4"
    outside.write_bytes(b"x")
    settings.data_root.mkdir(parents=True, exist_ok=True)

    with pytest.raises(UnsafePathError):
        service.import_local(Path("../outside.mp4"), ManualImport())
    with pytest.raises(UnsafePathError):
        service.import_local(settings.data_root / ".." / "outside.mp4", ManualImport())
    with pytest.raises(UnsafePathError):
        service.import_local(outside, ManualImport())


def test_import_local_rejects_unsupported_or_missing_files(
    service: SourceImportService, settings: Settings
) -> None:
    with pytest.raises(SourceImportError):
        service.import_local(_inbox_file(settings, "notes.txt", b"x"), ManualImport())
    with pytest.raises(SourceImportError):
        service.import_local(_inbox_file(settings, "empty.mp4", b""), ManualImport())
    with pytest.raises(SourceImportError):
        service.import_local(settings.data_root / "inbox" / "missing.mp4", ManualImport())


def test_unsafe_extractor_video_id_is_skipped(
    service: SourceImportService, factory: sessionmaker[Session], extractor: FakeExtractor
) -> None:
    extractor.videos = [
        DiscoveredVideo(platform_video_id="../../evil", url="https://www.tiktok.com/@x/video/1"),
        DiscoveredVideo(platform_video_id="a/b", url="https://www.tiktok.com/@x/video/2"),
    ]
    summary = service.sync_channel(CHANNEL)
    assert summary.created == 0 and summary.skipped_missing_metadata == 2
    assert all("unsafe platform_video_id" in r for r in summary.skipped)
    with factory() as s:
        assert s.scalar(select(func.count()).select_from(SourceVideo)) == 0


def test_windows_reserved_and_non_numeric_ids_are_skipped(
    service: SourceImportService, factory: sessionmaker[Session], extractor: FakeExtractor
) -> None:
    extractor.videos = [
        DiscoveredVideo(platform_video_id=name, url="https://www.tiktok.com/@x/video/1")
        for name in ("CON", "nul", "abc-def", "12.3", "1" * 33)
    ]
    summary = service.sync_channel(CHANNEL)
    assert summary.created == 0 and summary.skipped_missing_metadata == 5


def test_unsafe_path_error_in_one_video_does_not_abort_sync(
    service: SourceImportService,
    factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import vian_studio.sources.import_service as module

    real = module.tiktok_dir

    def flaky(settings: Settings, video_id: str) -> Path:
        if video_id == ID1:
            raise UnsafePathError("Path escapes data root: 'boom password=hunter2'")
        return real(settings, video_id)

    monkeypatch.setattr(module, "tiktok_dir", flaky)
    summary = service.sync_channel(CHANNEL)

    assert summary.failed == 1 and summary.downloaded == 2
    assert summary.error is None
    assert summary.retryable is False  # a path escape is not transient
    assert any(ID1 in e and "hunter2" not in e for e in summary.errors)
    row = _by_video_id(factory)[ID1]
    assert row.import_status is SourceStatus.FAILED
    assert row.last_error is not None and "hunter2" not in row.last_error


def test_unexpected_database_error_is_recorded_not_raised(
    service: SourceImportService, monkeypatch: pytest.MonkeyPatch
) -> None:
    from sqlalchemy.exc import OperationalError

    def broken(*_: object, **__: object) -> None:
        raise OperationalError("stmt", {}, Exception("database is locked"))

    monkeypatch.setattr(service, "_get_or_create_discovered", broken)
    summary = service.sync_channel(CHANNEL)
    assert summary.failed == 3 and summary.retryable is True
    assert summary.created == 0


def test_import_local_recovers_orphaned_stored_file(
    service: SourceImportService, factory: sessionmaker[Session], settings: Settings
) -> None:
    # A crash after the copy but before the DB insert leaves a content-addressed orphan.
    digest = hashlib.sha256(b"orphan").hexdigest()
    orphan = settings.data_root / "originals" / digest / "source.mp4"
    orphan.parent.mkdir(parents=True)
    orphan.write_bytes(b"orphan")
    before = orphan.stat().st_mtime_ns

    first = service.import_local(_inbox_file(settings, "x.mp4", b"orphan"), ManualImport())
    again = service.import_local(_inbox_file(settings, "y.mp4", b"orphan"), ManualImport())

    assert first.id == again.id and len(_sources(factory)) == 1
    assert first.file_path == f"originals/{digest}/source.mp4"
    assert orphan.stat().st_mtime_ns == before  # reused, not rewritten
    assert len(_analyze_jobs(factory)) == 1
