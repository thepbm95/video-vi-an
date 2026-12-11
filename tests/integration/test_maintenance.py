"""Safe cleanup: exact dry-run list, retention boundaries, and the things that must never go."""

import os
import shutil
import subprocess
import sys
import uuid
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import delete, select
from sqlalchemy.orm import Session, sessionmaker

from vian_studio.config import Settings
from vian_studio.db import create_db_engine, session_factory
from vian_studio.domain.enums import (
    ContentPillar,
    EmbeddingEntityType,
    JobKind,
    JobStatus,
    RenderStatus,
    SourcePlatform,
    SourceStatus,
)
from vian_studio.intelligence.indexing import embedder_identity
from vian_studio.jobs import maintenance
from vian_studio.jobs.maintenance import Candidate, cleanup
from vian_studio.jobs.service import JobService
from vian_studio.models import (
    Base,
    Concept,
    Embedding,
    Job,
    MusicAsset,
    RenderJob,
    Scene,
    Script,
    SourceVideo,
    Timeline,
)

NOW = datetime(2026, 10, 29, 12, 0, tzinfo=UTC)
DAY = timedelta(days=1)


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(
        _env_file=None,
        data_root=tmp_path / "data",
        database_url=f"sqlite:///{(tmp_path / 'data' / 'maint.db').as_posix()}",
    )


@pytest.fixture
def factory(settings: Settings) -> Iterator[sessionmaker[Session]]:
    engine = create_db_engine(settings)
    Base.metadata.create_all(engine)
    yield session_factory(settings, engine=engine)
    engine.dispose()


class Env:
    def __init__(self, settings: Settings, factory: sessionmaker[Session]) -> None:
        self.settings = settings
        self.factory = factory
        self.root = settings.data_root
        self.root.mkdir(parents=True, exist_ok=True)

    def put(self, relative: str, *, age: timedelta = timedelta(0), data: bytes = b"x") -> Path:
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        stamp = (NOW - age).timestamp()
        os.utime(path, (stamp, stamp))
        return path

    def exists(self, relative: str) -> bool:
        return (self.root / relative).exists()

    def source(
        self, *, status: SourceStatus = SourceStatus.INDEXED, embedded: bool = True
    ) -> uuid.UUID:
        identity = embedder_identity(self.settings)
        assert identity is not None
        model, version = identity
        with self.factory() as session:
            source = SourceVideo(
                platform=SourcePlatform.TIKTOK,
                platform_video_id=uuid.uuid4().hex[:16],
                import_status=status,
            )
            session.add(source)
            session.flush()
            source.file_path = f"raw/tiktok/{source.platform_video_id}/source.mp4"
            scene = Scene(
                source_video_id=source.id,
                start_ms=0,
                end_ms=1000,
                keyframes=[f"scenes/{source.id}/keyframe_01.webp"],
            )
            session.add(scene)
            session.flush()
            if embedded:
                session.add(
                    Embedding(
                        entity_type=EmbeddingEntityType.SCENE,
                        entity_id=scene.id,
                        model=model,
                        vector_ref=f"indexes/ns/vectors/{scene.id}.npy",
                        version=version,
                    )
                )
            session.commit()
            self.put(source.file_path, age=400 * DAY)
            return source.id

    def render(
        self,
        status: RenderStatus,
        *,
        age: timedelta = 400 * DAY,
        output_path: str | None = None,
    ) -> uuid.UUID:
        with self.factory() as session:
            concept = Concept(pillar=ContentPillar.FOOD_CRAVING, prompt_version="t", summary="t")
            session.add(concept)
            session.flush()
            script = Script(concept_id=concept.id, version=1, hook="h", body="b", caption="c")
            session.add(script)
            session.flush()
            timeline = Timeline(script_id=script.id, schema_version="1", data={})
            session.add(timeline)
            session.flush()
            render = RenderJob(
                timeline_id=timeline.id,
                status=status,
                status_changed_at=NOW - age,
                output_path=output_path,
            )
            session.add(render)
            session.commit()
            return render.id

    def run(self, *, dry_run: bool, now: datetime = NOW) -> maintenance.CleanupReport:
        return cleanup(self.settings, self.factory, dry_run=dry_run, now=now)


@pytest.fixture
def env(settings: Settings, factory: sessionmaker[Session]) -> Env:
    return Env(settings, factory)


def listed(report: maintenance.CleanupReport) -> set[tuple[str, str]]:
    return {(c.category, c.path) for c in report.candidates if c.category != "embedding_row"}


# ----------------------------------------------------------------------- dry run is exact


def _seed_everything_expired(env: Env) -> tuple[set[tuple[str, str]], dict[str, uuid.UUID]]:
    source = env.source()
    rejected = env.render(RenderStatus.REJECTED)
    env.put(f"proxies/{source}/analysis.mp4", age=30 * DAY, data=b"p" * 10)
    env.put(f"renders/{rejected}/draft.mp4", age=40 * DAY, data=b"d" * 20)
    env.put(f"renders/{rejected}/qc/frame_01.webp", age=40 * DAY)
    env.put(f"renders/{rejected}/.final.mp4.abc.tmp.mp4", age=40 * DAY)  # temp inside: one entry
    env.put("indexes/ns/vectors/" + uuid.uuid4().hex + ".npy", age=3 * DAY)  # orphan
    env.put("inbox/video/" + uuid.uuid4().hex + ".mp4", age=10 * DAY)
    env.put("inbox/video/.upload-" + uuid.uuid4().hex + ".part", age=3 * DAY)
    env.put("tts/asset/.voiceover.mp3.zz.tmp", age=3 * DAY)
    expected = {
        ("proxy", f"proxies/{source}/analysis.mp4"),
        ("rejected_render", f"renders/{rejected}/draft.mp4"),
        ("rejected_render", f"renders/{rejected}/qc/frame_01.webp"),
        ("rejected_render", f"renders/{rejected}/.final.mp4.abc.tmp.mp4"),
    }
    for path in env.root.rglob("*"):
        rel = path.relative_to(env.root).as_posix()
        if path.is_file() and rel.startswith(("indexes/ns/vectors/", "inbox/", "tts/")):
            category = {"indexes": "orphan_vector", "tts": "temp"}.get(rel.split("/")[0], "inbox")
            if rel.startswith("inbox/") and "/." in rel:
                category = "temp"
            expected.add((category, rel))
    return expected, {"source": source, "rejected": rejected}


def test_dry_run_returns_the_exact_candidate_list_and_deletes_nothing(env: Env) -> None:
    expected, _ = _seed_everything_expired(env)
    before = sorted(p.relative_to(env.root).as_posix() for p in env.root.rglob("*") if p.is_file())

    report = env.run(dry_run=True)

    assert report.dry_run is True
    assert listed(report) == expected
    assert report.deleted == []
    after = sorted(p.relative_to(env.root).as_posix() for p in env.root.rglob("*") if p.is_file())
    assert after == before
    assert report.candidates == sorted(
        report.candidates, key=lambda c: (c.category, c.path, c.row_id or "")
    )
    assert all(isinstance(c, Candidate) and c.reason for c in report.candidates)
    # the same call again gives the same list (it is a pure function of the stored state)
    assert listed(env.run(dry_run=True)) == expected


def test_apply_deletes_exactly_what_the_dry_run_listed(env: Env) -> None:
    expected, ids = _seed_everything_expired(env)
    dry = env.run(dry_run=True)
    sizes = {c.path: c.size for c in dry.candidates}

    report = env.run(dry_run=False)

    assert report.dry_run is False
    assert {(c.category, c.path) for c in report.deleted} == expected
    assert report.bytes_freed == sum(sizes.values())
    for _, rel in expected:
        assert not env.exists(rel)
    # emptied directories are pruned, but the top-level derived directories stay
    assert not env.exists(f"proxies/{ids['source']}")
    assert not env.exists(f"renders/{ids['rejected']}")
    assert env.exists("proxies") and env.exists("renders")
    assert env.exists(f"raw/tiktok/{_platform_id(env, ids['source'])}/source.mp4")
    assert env.run(dry_run=False).deleted == []


def _platform_id(env: Env, source_id: uuid.UUID) -> str:
    with env.factory() as session:
        row = session.get(SourceVideo, source_id)
        assert row is not None and row.platform_video_id is not None
        return row.platform_video_id


# ----------------------------------------------------------------------- retention boundary


def test_proxy_retention_boundary(env: Env) -> None:
    days = env.settings.retention_proxy_days
    source = env.source()
    keep = env.put(f"proxies/{source}/keep.mp4", age=days * DAY)  # exactly at the limit
    go = env.put(f"proxies/{source}/go.mp4", age=days * DAY + timedelta(seconds=1))
    report = env.run(dry_run=False)
    assert listed(report) == {("proxy", f"proxies/{source}/go.mp4")}
    assert keep.exists() and not go.exists()


def test_temp_retention_boundary(env: Env) -> None:
    hours = env.settings.retention_temp_hours
    keep = env.put("proxies/.a.tmp", age=timedelta(hours=hours))
    go = env.put("proxies/.b.tmp", age=timedelta(hours=hours, seconds=1))
    assert listed(env.run(dry_run=False)) == {("temp", "proxies/.b.tmp")}
    assert keep.exists() and not go.exists()


def test_inbox_retention_boundary(env: Env) -> None:
    days = env.settings.retention_inbox_days
    young = uuid.uuid4().hex
    old = uuid.uuid4().hex
    keep = env.put(f"inbox/music/{young}.mp3", age=days * DAY)
    go = env.put(f"inbox/music/{old}.mp3", age=days * DAY + timedelta(seconds=1))
    assert listed(env.run(dry_run=False)) == {("inbox", f"inbox/music/{old}.mp3")}
    assert keep.exists() and not go.exists()


def test_rejected_render_retention_boundary(env: Env) -> None:
    days = env.settings.retention_rejected_render_days
    young = env.render(RenderStatus.REJECTED, age=days * DAY)
    old = env.render(RenderStatus.REJECTED, age=days * DAY + timedelta(seconds=1))
    keep = env.put(f"renders/{young}/final.mp4")
    go = env.put(f"renders/{old}/final.mp4")
    assert listed(env.run(dry_run=False)) == {("rejected_render", f"renders/{old}/final.mp4")}
    assert keep.exists() and not go.exists()


def test_orphan_vector_and_dangling_row_grace_boundary(env: Env) -> None:
    hours = env.settings.retention_orphan_hours
    keep = env.put("indexes/ns/vectors/keep.npy", age=timedelta(hours=hours))
    go = env.put("indexes/ns/vectors/go.npy", age=timedelta(hours=hours, seconds=1))
    assert listed(env.run(dry_run=False)) == {("orphan_vector", "indexes/ns/vectors/go.npy")}
    assert keep.exists() and not go.exists()


# ----------------------------------------------------------------------- never deleted


def test_things_that_must_never_be_deleted_survive(
    env: Env, factory: sessionmaker[Session]
) -> None:
    old = 400 * DAY
    source = env.source()
    keep: list[str] = []

    def protect(relative: str, **kw: object) -> None:
        env.put(relative, age=old, **kw)  # type: ignore[arg-type]
        keep.append(relative)

    # raw / original sources, approved exports, other trees, the database file, unknown names
    protect(f"raw/tiktok/{_platform_id(env, source)}/.copy-1.tmp")
    protect("originals/abcdef/source.mp4")
    protect("exports/approved/render-1.mp4")
    protect("exports/approved/.render-2.mp4.tmp")
    protect("brand/snapshots/s1/page.html")
    protect("music/track.mp3")
    protect("scenes/s1/keyframe_01.webp")
    protect("notes.txt")
    protect("proxies/not-a-source/analysis.mp4")
    protect(f"proxies/{uuid.uuid4()}/analysis.mp4")  # unregistered source id
    protect("inbox/video/hand-dropped.mp4")  # not a server-generated upload name
    protect("indexes/ns/index.json")  # not a vector file
    with factory() as session:
        session.add(
            MusicAsset(
                title="t", file_path="inbox/music/library.mp3", hash="h" * 64, duration_ms=1000
            )
        )
        session.commit()
    protect("inbox/music/library.mp3")

    # renders in every active status keep everything, even temp leftovers
    for status in (
        RenderStatus.QUEUED,
        RenderStatus.RENDERING_PREVIEW,
        RenderStatus.TECHNICAL_QC,
        RenderStatus.RENDERING_REVIEW,
        RenderStatus.EDITORIAL_QC,
        RenderStatus.AWAITING_HUMAN_REVIEW,
        RenderStatus.APPROVED,
    ):
        render = env.render(status)
        protect(f"renders/{render}/final.mp4")
        protect(f"renders/{render}/.final.mp4.tok.tmp.mp4")
    # a render a person asked to revise, or that failed, is history we do not touch either
    for status in (RenderStatus.REVISION_REQUESTED, RenderStatus.FAILED):
        protect(f"renders/{env.render(status)}/final.mp4")

    # sources that are busy or still waiting for their embedding keep their proxy
    busy = env.source(status=SourceStatus.ANALYZING)
    protect(f"proxies/{busy}/analysis.mp4")
    pending = env.source(embedded=False)
    protect(f"proxies/{pending}/analysis.mp4")
    active_source = env.source()
    protect(f"proxies/{active_source}/analysis.mp4")
    queued_upload = uuid.uuid4().hex
    protect(f"inbox/video/{queued_upload}.mp4")
    JobService(factory).enqueue(
        JobKind.SOURCE_ANALYZE, {"source_id": str(active_source)}, f"analyze:{active_source}"
    )
    JobService(factory).enqueue(
        JobKind.SOURCE_IMPORT,
        {"path": f"inbox/video/{queued_upload}.mp4"},
        f"import:{queued_upload}",
    )
    # an active job also pins its own leftovers and orphan vectors (an index may be mid-write)
    protect("indexes/ns/vectors/inflight.npy")

    for dry in (True, False):
        report = env.run(dry_run=dry)
        assert listed(report) == set(), [c.path for c in report.candidates]
    missing = [relative for relative in keep if not env.exists(relative)]
    assert missing == []


def test_files_of_a_running_job_are_kept(env: Env, factory: sessionmaker[Session]) -> None:
    upload = uuid.uuid4().hex
    path = env.put(f"inbox/video/{upload}.mp4", age=400 * DAY)
    service = JobService(factory)
    service.enqueue(
        JobKind.SOURCE_IMPORT, {"path": f"inbox/video/{upload}.mp4"}, f"import:{upload}"
    )
    assert service.claim("host:1") is not None  # now running, not just queued
    assert env.run(dry_run=False).deleted == []
    assert path.exists()
    # once the job is finished the upload still counts as used by a job, so it is kept
    with factory() as session:
        for job in session.scalars(select(Job)):
            job.status = JobStatus.SUCCEEDED
        session.commit()
    assert listed(env.run(dry_run=True)) == set()


def test_registered_files_are_protected_even_inside_derived_directories(
    env: Env, factory: sessionmaker[Session]
) -> None:
    with factory() as session:
        session.add(
            MusicAsset(title="t", file_path="inbox/music/kept.mp3", hash="a" * 64, duration_ms=1000)
        )
        session.commit()
    kept = env.put("inbox/music/kept.mp3", age=400 * DAY)
    named = uuid.uuid4().hex
    named_path = env.put(f"inbox/music/{named}.mp3", age=400 * DAY)
    with factory() as session:
        session.add(
            MusicAsset(
                title="n", file_path=f"inbox/music/{named}.mp3", hash="b" * 64, duration_ms=1000
            )
        )
        session.commit()
    assert env.run(dry_run=False).deleted == []
    assert kept.exists() and named_path.exists()


# ----------------------------------------------------------------------- outside data_root


def test_registered_paths_that_escape_the_data_root_are_refused(env: Env, tmp_path: Path) -> None:
    outside = tmp_path / "outside.mp4"
    outside.write_bytes(b"precious")
    stamp = (NOW - 400 * DAY).timestamp()
    os.utime(outside, (stamp, stamp))
    traversal = env.render(RenderStatus.REJECTED, output_path="../outside.mp4")
    absolute = env.render(RenderStatus.REJECTED, output_path=str(outside))
    inside = env.put(f"renders/{traversal}/draft.mp4", age=400 * DAY)
    env.put(f"renders/{absolute}/draft.mp4", age=400 * DAY)

    for dry in (True, False):
        report = env.run(dry_run=dry)
        reasons = {(r.path, r.reason) for r in report.refused}
        assert ("../outside.mp4", "path escapes the data root") in reasons
        assert (str(outside), "path escapes the data root") in reasons
        assert not any("outside" in c.path for c in report.candidates)
    assert outside.read_bytes() == b"precious"
    assert not inside.exists()  # the render's own file was still cleaned


def _make_link(link: Path, target: Path) -> None:
    try:
        os.symlink(target, link, target_is_directory=target.is_dir())
        return
    except (OSError, NotImplementedError):
        pass
    if sys.platform == "win32" and target.is_dir():
        done = subprocess.run(
            ["cmd", "/c", "mklink", "/J", str(link), str(target)], capture_output=True
        )
        if done.returncode == 0:
            return
    pytest.skip("cannot create a symlink or junction here")


def test_a_directory_link_that_leads_outside_the_data_root_is_never_followed(
    env: Env, tmp_path: Path
) -> None:
    outside_dir = tmp_path / "elsewhere"
    outside_dir.mkdir()
    victim = outside_dir / "victim.mp4"
    victim.write_bytes(b"precious")
    render = env.render(RenderStatus.REJECTED)
    directory = env.root / "renders" / str(render)
    directory.mkdir(parents=True)
    _make_link(directory / "linked", outside_dir)
    env.put(f"renders/{render}/draft.mp4", age=400 * DAY)

    for dry in (True, False):
        report = env.run(dry_run=dry)
        assert listed(report) == {("rejected_render", f"renders/{render}/draft.mp4")}
        assert any(r.reason == "symlink or junction" for r in report.refused)
    assert victim.read_bytes() == b"precious"


def test_a_render_directory_that_is_itself_a_link_outside_is_refused(
    env: Env, tmp_path: Path
) -> None:
    outside_dir = tmp_path / "elsewhere2"
    outside_dir.mkdir()
    victim = outside_dir / "draft.mp4"
    victim.write_bytes(b"precious")
    stamp = (NOW - 400 * DAY).timestamp()
    os.utime(victim, (stamp, stamp))
    render = env.render(RenderStatus.REJECTED)
    (env.root / "renders").mkdir(parents=True)
    _make_link(env.root / "renders" / str(render), outside_dir)

    report = env.run(dry_run=False)
    assert report.deleted == []
    assert victim.read_bytes() == b"precious"
    assert any(r.reason == "symlink or junction" for r in report.refused)


def test_a_file_symlink_is_refused_not_deleted(env: Env, tmp_path: Path) -> None:
    target = tmp_path / "target.bin"
    target.write_bytes(b"precious")
    stamp = (NOW - 400 * DAY).timestamp()
    os.utime(target, (stamp, stamp))
    (env.root / "proxies").mkdir(parents=True)
    link = env.root / "proxies" / ".leftover.tmp"
    try:
        os.symlink(target, link)
    except (OSError, NotImplementedError):
        pytest.skip("cannot create a file symlink here")
    report = env.run(dry_run=False)
    assert report.deleted == []
    assert target.read_bytes() == b"precious"
    assert [r.path for r in report.refused] == ["proxies/.leftover.tmp"]


def _between_plan_and_delete(monkeypatch: pytest.MonkeyPatch, change: Callable[[], None]) -> None:
    """Run `change` (real DB / file changes) after planning and before the first delete."""
    real = maintenance._Cleanup._execute

    def swapped(self: maintenance._Cleanup, rows: object) -> None:
        change()
        real(self, rows)  # type: ignore[arg-type]

    monkeypatch.setattr(maintenance._Cleanup, "_execute", swapped)


def test_an_active_job_started_after_planning_protects_the_file(
    env: Env, factory: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
) -> None:
    upload = uuid.uuid4().hex
    path = env.put(f"inbox/video/{upload}.mp4", age=400 * DAY)
    source = env.source()
    proxy = env.put(f"proxies/{source}/analysis.mp4", age=400 * DAY)

    def start_jobs() -> None:
        service = JobService(factory)
        service.enqueue(
            JobKind.SOURCE_IMPORT, {"path": f"inbox/video/{upload}.mp4"}, f"import:{upload}"
        )
        service.enqueue(JobKind.SOURCE_ANALYZE, {"source_id": str(source)}, f"analyze:{source}")

    _between_plan_and_delete(monkeypatch, start_jobs)
    report = env.run(dry_run=False)
    assert {c.path for c in report.candidates} >= {
        f"inbox/video/{upload}.mp4",
        f"proxies/{source}/analysis.mp4",
    }
    assert report.deleted == []
    assert path.exists() and proxy.exists()
    assert {r.path for r in report.refused} == {
        f"inbox/video/{upload}.mp4",
        f"proxies/{source}/analysis.mp4",
    }


def test_a_file_touched_after_planning_survives(env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    proxy_source = env.source()
    proxy = env.put(f"proxies/{proxy_source}/analysis.mp4", age=400 * DAY)
    temp = env.put("renders/.x.tmp", age=5 * DAY)
    vector = env.put("indexes/ns/vectors/loose.npy", age=5 * DAY)
    upload = env.put(f"inbox/music/{uuid.uuid4().hex}.mp3", age=400 * DAY)

    def touch() -> None:  # a worker rewrote them right after the listing was made
        for path in (proxy, temp, vector, upload):
            os.utime(path, (NOW.timestamp(), NOW.timestamp()))

    _between_plan_and_delete(monkeypatch, touch)
    report = env.run(dry_run=False)
    assert len(report.candidates) == 4
    assert report.deleted == []
    assert all(p.exists() for p in (proxy, temp, vector, upload))


def test_a_render_that_leaves_rejected_after_planning_keeps_its_files(
    env: Env, factory: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
) -> None:
    render = env.render(RenderStatus.REJECTED)
    path = env.put(f"renders/{render}/final.mp4", age=400 * DAY)

    def revive() -> None:
        with factory() as session:
            row = session.get(RenderJob, render)
            assert row is not None
            row.status = RenderStatus.QUEUED
            session.commit()

    _between_plan_and_delete(monkeypatch, revive)
    report = env.run(dry_run=False)
    assert report.deleted == [] and path.exists()


def test_a_directory_replaced_by_a_link_after_planning_is_not_followed(
    env: Env, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    victim_dir = tmp_path / "victim"
    victim_dir.mkdir()
    victim = victim_dir / ".deep.tmp"
    victim.write_bytes(b"precious")
    stamp = (NOW - 400 * DAY).timestamp()
    os.utime(victim, (stamp, stamp))
    source = env.source()
    env.put(f"proxies/{source}/.old.tmp", age=400 * DAY)
    env.put(f"proxies/{source}/sub/.deep.tmp", age=400 * DAY)

    def swap() -> None:
        shutil.rmtree(env.root / "proxies" / str(source) / "sub")
        _make_link(env.root / "proxies" / str(source) / "sub", victim_dir)

    _between_plan_and_delete(monkeypatch, swap)
    report = env.run(dry_run=False)
    assert victim.read_bytes() == b"precious"
    assert {c.path for c in report.deleted} == {f"proxies/{source}/.old.tmp"}


def test_cleanup_needs_an_aware_now(env: Env) -> None:
    with pytest.raises(ValueError, match="aware"):
        cleanup(env.settings, env.factory, dry_run=True, now=datetime(2026, 10, 29, 12, 0))


# ----------------------------------------------------------------------- embeddings


def test_deleting_a_scene_leaves_no_embedding_row_or_vector_behind(
    env: Env, factory: sessionmaker[Session]
) -> None:
    source = env.source()
    with factory() as session:
        scene_id = session.scalars(select(Scene.id).where(Scene.source_video_id == source)).one()
    vector = f"indexes/ns/vectors/{scene_id}.npy"
    env.put(vector, age=30 * DAY)
    # a live scene with a vector: nothing to do
    assert env.run(dry_run=True).candidates == []

    with factory() as session:  # the scene goes away, the embeddings row has no foreign key
        session.execute(delete(Scene).where(Scene.id == scene_id))
        row = session.scalars(select(Embedding)).one()
        row.updated_at = NOW - 30 * DAY
        session.commit()
    dry = env.run(dry_run=True)
    assert {(c.category, c.path) for c in dry.candidates} == {
        ("embedding_row", vector),
        ("orphan_vector", vector),
    }
    assert env.exists(vector)

    report = env.run(dry_run=False)
    assert {c.category for c in report.deleted} == {"embedding_row", "orphan_vector"}
    assert not env.exists(vector)
    with factory() as session:
        assert session.scalar(select(Embedding.id)) is None


def test_a_young_dangling_embedding_row_and_its_vector_wait_out_the_grace_period(
    env: Env, factory: sessionmaker[Session]
) -> None:
    ref = f"indexes/ns/vectors/{uuid.uuid4()}.npy"
    with factory() as session:
        session.add(
            Embedding(
                entity_type=EmbeddingEntityType.SCENE,
                entity_id=uuid.uuid4(),
                model="m",
                vector_ref=ref,
                version="v1",
            )
        )
        session.commit()
    path = env.put(ref, age=timedelta(hours=1))
    now = datetime.now(UTC)  # the row was written just now
    report = env.run(dry_run=False, now=now)
    assert report.candidates == [] and path.exists()
    later = env.run(
        dry_run=False, now=now + timedelta(hours=env.settings.retention_orphan_hours + 1)
    )
    assert {c.category for c in later.deleted} == {"embedding_row", "orphan_vector"}


def test_a_vector_still_referenced_by_a_live_row_is_kept_while_a_dangling_twin_goes(
    env: Env, factory: sessionmaker[Session]
) -> None:
    source = env.source()
    with factory() as session:
        scene_id = session.scalars(select(Scene.id).where(Scene.source_video_id == source)).one()
        session.add(  # a stale row of another model that points at the same file
            Embedding(
                entity_type=EmbeddingEntityType.SCENE,
                entity_id=uuid.uuid4(),
                model="other",
                vector_ref=f"indexes/ns/vectors/{scene_id}.npy",
                version="v0",
            )
        )
        session.commit()
        stale = session.scalars(select(Embedding).where(Embedding.model == "other")).one()
        stale.updated_at = NOW - 30 * DAY
        session.commit()
    path = env.put(f"indexes/ns/vectors/{scene_id}.npy", age=30 * DAY)
    report = env.run(dry_run=False)
    assert [c.category for c in report.deleted] == ["embedding_row"]
    assert path.exists()


def test_a_menu_item_embedding_of_an_existing_item_is_not_dangling(
    env: Env, factory: sessionmaker[Session]
) -> None:
    from vian_studio.domain.enums import BrandSnapshotStatus
    from vian_studio.models import BrandSnapshot, MenuItem

    with factory() as session:
        snapshot = BrandSnapshot(
            source_url="https://nhahangvian.com/x",
            fetched_at=NOW,
            content_hash="c" * 64,
            status=BrandSnapshotStatus.STAGED,
        )
        session.add(snapshot)
        session.flush()
        item = MenuItem(snapshot_id=snapshot.id, canonical_name="cá kho")
        session.add(item)
        session.flush()
        session.add(
            Embedding(
                entity_type=EmbeddingEntityType.MENU_ITEM,
                entity_id=item.id,
                model="m",
                vector_ref=f"indexes/ns/menu/{item.id}.npy",
                version="v1",
            )
        )
        session.commit()
    assert env.run(dry_run=False, now=NOW + 30 * DAY).candidates == []


# ----------------------------------------------------------------------- handler, CLI, worker


def test_cli_dry_run_prints_the_candidates_and_deletes_nothing(
    env: Env, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    stale = env.put("proxies/.old.tmp", age=400 * DAY)
    monkeypatch.setattr(maintenance, "get_settings", lambda: env.settings)
    assert maintenance.main(["--dry-run"]) == 0
    out = capsys.readouterr().out
    assert "temp\t1\tproxies/.old.tmp" in out
    assert "would remove 1 item(s)" in out
    assert stale.exists()
    assert maintenance.main([]) == 0  # dry run is the default
    assert stale.exists()
    assert maintenance.main(["--apply"]) == 0
    assert not stale.exists()
    assert "removed 1 item(s)" in capsys.readouterr().out


# ----------------------------------------------------------------------- review fixes


def test_voiceover_recordings_of_a_timeline_are_never_deleted(env: Env) -> None:
    render = env.render(RenderStatus.FAILED)
    with env.factory() as session:
        timeline_id = session.scalars(
            select(RenderJob.timeline_id).where(RenderJob.id == render)
        ).one()
    recording = env.put(f"inbox/voiceover/{timeline_id}/{uuid.uuid4().hex}.wav", age=400 * DAY)
    other = env.put(f"inbox/voiceover/{uuid.uuid4()}/{uuid.uuid4().hex}.mp3", age=400 * DAY)
    for dry in (True, False):
        assert listed(env.run(dry_run=dry)) == set()
    assert recording.exists() and other.exists()


def test_an_upload_that_any_job_ever_referenced_is_not_a_never_imported_upload(
    env: Env, factory: sessionmaker[Session]
) -> None:
    used = uuid.uuid4().hex
    never = uuid.uuid4().hex
    kept = env.put(f"inbox/video/{used}.mp4", age=400 * DAY)
    gone = env.put(f"inbox/video/{never}.mp4", age=400 * DAY)
    service = JobService(factory)
    job = service.enqueue(
        JobKind.SOURCE_IMPORT, {"path": f"inbox/video/{used}.mp4"}, f"import:{used}"
    )
    claimed = service.claim("host:1")
    assert claimed is not None and claimed.id == job.id
    service.fail(job.id, "host:1", "boom", retry_at=None)  # terminal, no longer active
    assert listed(env.run(dry_run=False)) == {("inbox", f"inbox/video/{never}.mp4")}
    assert kept.exists() and not gone.exists()


def test_proxies_needed_by_a_pending_reindex_are_kept_after_a_model_change(env: Env) -> None:
    source = env.source()  # fully embedded with the CURRENT embedder
    proxy = env.put(f"proxies/{source}/analysis.mp4", age=400 * DAY)
    assert listed(env.run(dry_run=True)) == {("proxy", f"proxies/{source}/analysis.mp4")}

    changed = env.settings.model_copy(update={"embedder_version": "oc-next-version"})
    report = cleanup(changed, env.factory, dry_run=False, now=NOW)
    assert report.deleted == [] and proxy.exists()

    off = env.settings.model_copy(update={"embedder_provider": "none"})
    assert listed(cleanup(off, env.factory, dry_run=True, now=NOW)) == {
        ("proxy", f"proxies/{source}/analysis.mp4")
    }


def test_proxy_of_a_source_whose_only_scenes_are_blocked_can_be_cleaned(
    env: Env, factory: sessionmaker[Session]
) -> None:
    source = env.source(embedded=False)
    with factory() as session:
        for scene in session.scalars(select(Scene).where(Scene.source_video_id == source)):
            scene.quality_scores = {"blocked": True, "reasons": ["dark"]}
        session.commit()
    env.put(f"proxies/{source}/analysis.mp4", age=400 * DAY)
    assert listed(env.run(dry_run=True)) == {("proxy", f"proxies/{source}/analysis.mp4")}


def test_emptied_inbox_directories_are_kept_so_a_concurrent_upload_cannot_fail(env: Env) -> None:
    upload = uuid.uuid4().hex
    env.put(f"inbox/video/{upload}.mp4", age=400 * DAY)
    env.run(dry_run=False)
    assert env.exists("inbox/video") and not env.exists(f"inbox/video/{upload}.mp4")


# ----------------------------------------------------------------------- re-review fixes


def test_a_cleanup_jobs_own_result_does_not_pin_the_files_it_listed(
    env: Env, factory: sessionmaker[Session]
) -> None:
    """Old `cleanup` rows (from the removed scheduler) list files in their result: ignore them."""
    upload = uuid.uuid4().hex
    path = env.put(f"inbox/video/{upload}.mp4", age=400 * DAY)
    job = JobService(factory).enqueue(JobKind.CLEANUP, {"dry_run": True}, "cleanup:dry")
    with factory() as session:
        row = session.get(Job, job.id)
        assert row is not None
        row.status = JobStatus.SUCCEEDED
        row.result = {"candidates": [{"path": f"inbox/video/{upload}.mp4"}]}
        session.commit()
    assert listed(env.run(dry_run=False)) == {("inbox", f"inbox/video/{upload}.mp4")}
    assert not path.exists()


def test_the_voiceover_exclusion_ignores_letter_case(env: Env) -> None:
    kept = env.put(f"inbox/VoiceOver/{uuid.uuid4()}/{uuid.uuid4().hex}.wav", age=400 * DAY)
    assert listed(env.run(dry_run=False)) == set()
    assert kept.exists()


def test_a_junction_in_a_middle_directory_to_another_derived_folder_is_not_followed(
    env: Env, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = env.source()
    env.put(f"proxies/{source}/sub/analysis.mp4", age=400 * DAY)
    other = env.put("tts/other/analysis.mp4", age=400 * DAY)  # old, unregistered, would pass veto

    def swap() -> None:
        shutil.rmtree(env.root / "proxies" / str(source) / "sub")
        _make_link(env.root / "proxies" / str(source) / "sub", env.root / "tts" / "other")

    _between_plan_and_delete(monkeypatch, swap)
    report = env.run(dry_run=False)
    assert other.exists()
    assert not any(c.path.startswith("proxies/") for c in report.deleted)


def test_proxies_kept_for_a_pending_reindex_are_reported(env: Env) -> None:
    source = env.source()
    env.put(f"proxies/{source}/analysis.mp4", age=400 * DAY)
    changed = env.settings.model_copy(update={"embedder_version": "oc-next-version"})
    report = cleanup(changed, env.factory, dry_run=True, now=NOW)
    assert report.candidates == []
    assert [(k.path, k.reason) for k in report.kept] == [
        (f"proxies/{source}/analysis.mp4", "the source still needs its proxy for indexing")
    ]
    assert report.to_json()["kept_count"] == 1
    young = env.source()
    env.put(f"proxies/{young}/analysis.mp4", age=timedelta(days=1))
    assert len(cleanup(changed, env.factory, dry_run=True, now=NOW).kept) == 1  # only old ones
