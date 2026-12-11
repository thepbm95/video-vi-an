import hashlib
import shutil
from pathlib import Path

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from vian_studio.config import Settings
from vian_studio.db import create_db_engine, session_factory
from vian_studio.domain.enums import JobKind, JobStatus, SourcePlatform
from vian_studio.domain.errors import ImmutableFieldError
from vian_studio.jobs.service import JobService
from vian_studio.models import Base, Job, SourceVideo
from vian_studio.sources.import_service import SourceImportService
from vian_studio.sources.schemas import ManualImport
from vian_studio.sources.yt_dlp_client import YtDlpClient

# A tiny MP4-like payload; ingestion hashes and copies bytes and never decodes the container.
MP4_BYTES = b"\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00mp42isom" + b"frame" * 1000


def test_manual_import_twice_yields_one_immutable_source_and_one_job(tmp_path: Path) -> None:
    settings = Settings(
        _env_file=None,
        data_root=tmp_path / "data",
        database_url=f"sqlite:///{(tmp_path / 'data' / 'vian.db').as_posix()}",
    )
    engine = create_db_engine(settings)
    Base.metadata.create_all(engine)
    factory: sessionmaker[Session] = session_factory(settings, engine=engine)
    service = SourceImportService(
        settings, factory, JobService(factory), YtDlpClient(command=("never-run",))
    )

    fixture = tmp_path / "fixture.mp4"
    fixture.write_bytes(MP4_BYTES)
    inbox = settings.data_root / "inbox"
    inbox.mkdir(parents=True)
    inbox_file = inbox / "clip.mp4"
    shutil.copyfile(fixture, inbox_file)

    first = service.import_local(inbox_file, ManualImport(caption="Bun bo"))
    second = service.import_local(inbox_file, ManualImport(caption="different caption"))

    digest = hashlib.sha256(MP4_BYTES).hexdigest()
    assert first.id == second.id
    assert first.platform is SourcePlatform.MANUAL
    assert first.hash == digest
    assert first.file_path == f"originals/{digest}/source.mp4"
    assert second.caption == "Bun bo"  # the existing source is not rewritten

    stored = settings.data_root / "originals" / digest / "source.mp4"
    assert stored.read_bytes() == MP4_BYTES
    assert list(settings.data_root.rglob("source.*")) == [stored]
    assert not list(settings.data_root.rglob("*.tmp*"))

    with factory() as session:
        sources = list(session.scalars(select(SourceVideo)))
        jobs = list(session.scalars(select(Job)))
    assert len(sources) == 1
    assert len(jobs) == 1
    assert jobs[0].kind is JobKind.SOURCE_ANALYZE
    assert jobs[0].status is JobStatus.QUEUED
    assert jobs[0].payload == {"source_id": str(first.id)}

    # Immutability: the ORM validator and the SQLite trigger both refuse a path/hash change.
    with factory() as session:
        row = session.scalars(select(SourceVideo)).one()
        with pytest.raises(ImmutableFieldError):
            row.file_path = "originals/other/source.mp4"
    with factory() as session, pytest.raises(IntegrityError, match="immutable"):
        session.execute(text("UPDATE source_videos SET hash = :h"), {"h": "f" * 64})
    engine.dispose()
