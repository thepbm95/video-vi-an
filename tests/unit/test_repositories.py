from collections.abc import Iterator
from pathlib import Path

import pytest
from sqlalchemy import inspect, text
from sqlalchemy.exc import IntegrityError, StatementError
from sqlalchemy.orm import Session, sessionmaker

from vian_studio.config import Settings
from vian_studio.db import create_db_engine, session_factory
from vian_studio.domain.enums import (
    BrandSnapshotStatus,
    EvidenceStatus,
    JobKind,
    JobStatus,
    MusicAssetStatus,
    ReviewDecision,
    SourcePlatform,
    SourceStatus,
)
from vian_studio.domain.errors import (
    ImmutableFieldError,
    MusicRightsError,
    SecretSettingError,
)
from vian_studio.domain.schemas import ReviewCreate
from vian_studio.models import (
    Base,
    BrandSnapshot,
    Concept,
    Job,
    MenuItem,
    MusicAsset,
    RenderJob,
    Review,
    Script,
    SourceVideo,
    Timeline,
)
from vian_studio.models.base import utcnow
from vian_studio.repositories import (
    BrandSnapshotRepository,
    JobRepository,
    MusicAssetRepository,
    ReviewRepository,
    SettingRepository,
    SourceVideoRepository,
)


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
def session(factory: sessionmaker[Session]) -> Iterator[Session]:
    with factory() as s:
        yield s


def _source(video_id: str = "7300000000000000001", **overrides: object) -> SourceVideo:
    values: dict[str, object] = {
        "platform": SourcePlatform.TIKTOK,
        "platform_video_id": video_id,
        "url": f"https://www.tiktok.com/@nhahangvian/video/{video_id}",
        "file_path": f"raw/tiktok/{video_id}/source.mp4",
        "hash": "a" * 64,
    }
    values.update(overrides)
    return SourceVideo(**values)


def _render(session: Session) -> RenderJob:
    concept = Concept(pillar="food_craving", prompt_version="concept-v1", summary="Mâm cơm")
    script = Script(concept=concept, version=1, hook="Mâm cơm này", body="...", caption="?")
    timeline = Timeline(script=script, schema_version="1.0", data={"schema_version": "1.0"})
    render = RenderJob(timeline=timeline)
    session.add(render)
    session.flush()
    return render


def test_session_factory_enables_sqlite_pragmas(factory: sessionmaker[Session]) -> None:
    with factory() as s:
        assert s.execute(text("PRAGMA foreign_keys")).scalar_one() == 1
        assert s.execute(text("PRAGMA journal_mode")).scalar_one() == "wal"
        assert s.execute(text("PRAGMA busy_timeout")).scalar_one() >= 5000


def test_session_factory_builds_engine_from_settings(settings: Settings) -> None:
    factory = session_factory(settings)
    with factory() as s:
        assert s.execute(text("SELECT 1")).scalar_one() == 1
        s.get_bind().dispose()  # type: ignore[union-attr]
    assert (settings.data_root / "test.db").exists()


def test_source_platform_video_id_is_unique(session: Session) -> None:
    repo = SourceVideoRepository(session)
    repo.add(_source())
    session.commit()
    with pytest.raises(IntegrityError):
        repo.add(_source(file_path="raw/tiktok/other/source.mp4", hash="b" * 64))
    session.rollback()


def test_source_repository_get_list_and_update_status(session: Session) -> None:
    repo = SourceVideoRepository(session)
    created = repo.add(_source())
    session.commit()
    assert created.created_at is not None
    assert created.import_status is SourceStatus.DISCOVERED

    fetched = repo.get(created.id)
    assert fetched is not None
    assert repo.get_by_platform_id(SourcePlatform.TIKTOK, "7300000000000000001") is fetched
    assert [s.id for s in repo.list()] == [created.id]

    updated = repo.update_status(created.id, SourceStatus.FAILED, error="network")
    session.commit()
    assert updated.import_status is SourceStatus.FAILED
    assert updated.last_error == "network"
    assert updated.status_changed_at is not None


def test_source_hash_and_path_are_immutable_in_orm(session: Session) -> None:
    source = SourceVideoRepository(session).add(_source())
    session.commit()
    with pytest.raises(ImmutableFieldError):
        source.hash = "c" * 64
    with pytest.raises(ImmutableFieldError):
        source.file_path = "raw/tiktok/moved/source.mp4"


def test_source_hash_and_path_are_immutable_in_database(session: Session) -> None:
    source = SourceVideoRepository(session).add(_source())
    session.commit()
    for column, value in (("hash", "c" * 64), ("file_path", "raw/elsewhere.mp4")):
        with pytest.raises(IntegrityError, match="immutable"):
            session.execute(
                text(f"UPDATE source_videos SET {column} = :v WHERE id = :id"),
                {"v": value, "id": source.id.hex},
            )
        session.rollback()


def test_source_hash_and_path_can_be_set_once_after_discovery(session: Session) -> None:
    repo = SourceVideoRepository(session)
    source = repo.add(_source(file_path=None, hash=None))
    session.commit()
    source.file_path = "raw/tiktok/7300000000000000001/source.mp4"
    source.hash = "d" * 64
    session.commit()
    with pytest.raises(ImmutableFieldError):
        source.hash = "e" * 64


def test_active_job_dedupe_key_is_unique(session: Session) -> None:
    repo = JobRepository(session)
    first = repo.add(Job(kind=JobKind.SOURCE_ANALYZE, dedupe_key="src-1", payload={"id": 1}))
    session.commit()
    assert first.status is JobStatus.QUEUED
    assert first.priority == 100

    with pytest.raises(IntegrityError):
        repo.add(Job(kind=JobKind.SOURCE_ANALYZE, dedupe_key="src-1", payload={}))
    session.rollback()

    repo.update_status(first.id, JobStatus.RUNNING)
    session.commit()
    with pytest.raises(IntegrityError):
        repo.add(Job(kind=JobKind.SOURCE_ANALYZE, dedupe_key="src-1", payload={}))
    session.rollback()

    # Same key with a different kind is allowed.
    repo.add(Job(kind=JobKind.RENDER_PREVIEW, dedupe_key="src-1", payload={}))
    session.commit()
    assert repo.find_active(JobKind.SOURCE_ANALYZE, "src-1") is not None


def test_terminal_job_allows_reenqueue_with_same_dedupe_key(session: Session) -> None:
    repo = JobRepository(session)
    first = repo.add(Job(kind=JobKind.SOURCE_ANALYZE, dedupe_key="src-1", payload={}))
    session.commit()
    repo.update_status(first.id, JobStatus.SUCCEEDED)
    session.commit()
    assert repo.find_active(JobKind.SOURCE_ANALYZE, "src-1") is None

    second = repo.add(Job(kind=JobKind.SOURCE_ANALYZE, dedupe_key="src-1", payload={}))
    session.commit()
    assert second.id != first.id
    assert len(repo.list()) == 2


def test_review_decision_rejects_unknown_value_in_schema() -> None:
    assert ReviewCreate(reviewer="User C", decision="approved").decision is ReviewDecision.APPROVED
    with pytest.raises(ValueError):
        ReviewCreate(reviewer="User C", decision="maybe")


def test_review_decision_rejects_unknown_value_in_orm(session: Session) -> None:
    render = _render(session)
    session.add(Review(render_id=render.id, reviewer="User C", decision="maybe"))
    with pytest.raises(StatementError):
        session.flush()
    session.rollback()


def test_review_decision_rejects_unknown_value_in_database(session: Session) -> None:
    render = _render(session)
    session.commit()
    with pytest.raises(IntegrityError):
        session.execute(
            text(
                "INSERT INTO reviews (id, render_id, reviewer, decision, created_at, updated_at)"
                " VALUES (:id, :rid, 'User C', 'maybe', CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)"
            ),
            {"id": "f" * 32, "rid": render.id.hex},
        )
    session.rollback()


def test_review_repository_adds_validated_review(session: Session) -> None:
    render = _render(session)
    review = ReviewRepository(session).add_review(
        render.id, ReviewCreate(reviewer="User C", decision="rejected", notes="Mờ")
    )
    session.commit()
    assert review.decision is ReviewDecision.REJECTED
    assert ReviewRepository(session).list_for_render(render.id) == [review]


def _music(**overrides: object) -> MusicAsset:
    values: dict[str, object] = {
        "title": "Nhạc nền 1",
        "file_path": "music/abc/track.mp3",
        "hash": "9" * 64,
        "duration_ms": 30000,
    }
    values.update(overrides)
    return MusicAsset(**values)


def test_music_asset_cannot_activate_without_rights_in_repository(session: Session) -> None:
    repo = MusicAssetRepository(session)
    asset = repo.add(_music())
    session.commit()
    assert asset.status is MusicAssetStatus.PENDING
    with pytest.raises(MusicRightsError):
        repo.update_status(asset.id, MusicAssetStatus.ACTIVE)

    asset.rights_note = "Licensed from X, invoice 42"
    with pytest.raises(MusicRightsError):
        repo.update_status(asset.id, MusicAssetStatus.ACTIVE)

    asset.approved_by = "User C"
    activated = repo.update_status(asset.id, MusicAssetStatus.ACTIVE)
    session.commit()
    assert activated.status is MusicAssetStatus.ACTIVE
    assert activated.approved_at is not None


def test_music_asset_cannot_activate_without_rights_in_database(session: Session) -> None:
    session.add(_music(status=MusicAssetStatus.ACTIVE, rights_note="ok", approved_by=None))
    with pytest.raises(IntegrityError):
        session.flush()
    session.rollback()

    session.add(_music(status=MusicAssetStatus.ACTIVE, rights_note="  ", approved_by="User C"))
    with pytest.raises(IntegrityError):
        session.flush()
    session.rollback()


def test_setting_repository_round_trips_json_and_rejects_secrets(session: Session) -> None:
    repo = SettingRepository(session)
    repo.set("pillar_ratio", {"food_craving": 0.65, "brand_story": 0.35})
    session.commit()
    assert repo.get_value("pillar_ratio") == {"food_craving": 0.65, "brand_story": 0.35}
    for key in ("claude_api_key", "session_secret", "tiktok_cookie", "lan_password"):
        with pytest.raises(SecretSettingError):
            repo.set(key, "x")


def test_schema_has_no_blob_columns(factory: sessionmaker[Session]) -> None:
    with factory() as s:
        inspector = inspect(s.get_bind())
        for table in inspector.get_table_names():
            for column in inspector.get_columns(table):
                assert "BLOB" not in str(column["type"]).upper(), (table, column["name"])
                assert "BINARY" not in str(column["type"]).upper(), (table, column["name"])


def _snapshot(
    session: Session, status: BrandSnapshotStatus, tag: str, names: list[str]
) -> BrandSnapshot:
    snapshot = BrandSnapshot(
        source_url=f"https://example.test/{tag}",
        fetched_at=utcnow(),
        content_hash=tag * 64,
        status=status,
        approved_by="owner" if status is BrandSnapshotStatus.APPROVED else None,
    )
    for name in names:
        snapshot.menu_items.append(
            MenuItem(canonical_name=name, aliases=[], status=EvidenceStatus.VERIFIED)
        )
    session.add(snapshot)
    session.flush()
    return snapshot


def test_approved_menu_items_is_empty_without_an_approved_snapshot(session: Session) -> None:
    _snapshot(session, BrandSnapshotStatus.STAGED, "a", ["Chả cá"])
    assert BrandSnapshotRepository(session).approved_menu_items() == []


def test_approved_menu_items_returns_only_the_approved_snapshot_items_sorted(
    session: Session,
) -> None:
    _snapshot(session, BrandSnapshotStatus.STAGED, "a", ["Cơm"])
    _snapshot(session, BrandSnapshotStatus.APPROVED, "b", ["Phở", "Bún", "Chả"])
    names = [i.canonical_name for i in BrandSnapshotRepository(session).approved_menu_items()]
    assert names == ["Bún", "Chả", "Phở"]


def test_approved_menu_items_is_empty_when_two_snapshots_are_approved(session: Session) -> None:
    _snapshot(session, BrandSnapshotStatus.APPROVED, "a", ["Cơm"])
    _snapshot(session, BrandSnapshotStatus.APPROVED, "b", ["Phở"])
    assert BrandSnapshotRepository(session).approved_menu_items() == []
