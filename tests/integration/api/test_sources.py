"""Source intake, analysis and scene search endpoints; the source_sync / source_import jobs."""

import uuid
from typing import Any

import pytest
from sqlalchemy import select
from tests.helpers.scenes import add_scene, add_source
from tests.integration.api.conftest import ApiEnv, ApiEnvBuilder

from vian_studio.api.dependencies import get_scene_search
from vian_studio.domain.enums import JobKind, JobStatus, SourcePlatform, SourceStatus
from vian_studio.intelligence.scene_search import SceneFilters, SceneHit
from vian_studio.jobs.runner import JobRunner
from vian_studio.models import Job, SourceVideo
from vian_studio.sources.jobs import make_source_import_handler, make_source_sync_handler
from vian_studio.sources.schemas import SyncSummary

MP4 = b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 64


def _jobs(env: ApiEnv, kind: JobKind) -> list[Job]:
    with env.factory() as session:
        rows = list(session.scalars(select(Job).where(Job.kind == kind)))
        session.expunge_all()
        return rows


def test_sync_queues_a_job_for_the_configured_channel(env: ApiEnv) -> None:
    response = env.client.post("/api/sources/sync", headers=env.headers)
    assert response.status_code == 202
    body = response.json()
    assert body["kind"] == "source_sync"
    assert body["status"] == "queued"
    again = env.client.post("/api/sources/sync", headers=env.headers)
    assert again.json()["id"] == body["id"]  # one active sync at a time
    [job] = _jobs(env, JobKind.SOURCE_SYNC)
    assert job.payload == {"channel_url": env.settings.tiktok_channel_url}


def test_sync_ignores_any_url_in_the_request(env: ApiEnv) -> None:
    response = env.client.post(
        "/api/sources/sync?channel_url=http://evil.example/x",
        headers=env.headers,
        json={"channel_url": "http://evil.example/y"},
    )
    assert response.status_code == 202
    [job] = _jobs(env, JobKind.SOURCE_SYNC)
    assert job.payload["channel_url"] == env.settings.tiktok_channel_url


def test_upload_stores_a_generated_name_and_queues_the_import(env: ApiEnv) -> None:
    response = env.client.post(
        "/api/sources/import?caption=Mam%20com",
        content=MP4,
        headers={
            **env.headers,
            "Content-Type": "video/mp4",
            "Content-Disposition": 'attachment; filename="../../evil.mp4"',
        },
    )
    assert response.status_code == 202
    [job] = _jobs(env, JobKind.SOURCE_IMPORT)
    relative = job.payload["upload"]
    assert relative.startswith("inbox/video/")
    assert "evil" not in relative
    stored = env.settings.data_root / relative
    assert stored.read_bytes() == MP4
    assert job.payload["caption"] == "Mam com"


@pytest.mark.parametrize(
    ("content_type", "body", "status"),
    [
        ("text/plain", MP4, 415),
        ("application/octet-stream", MP4, 415),
        ("video/mp4", b"this is not a video at all", 415),
        ("video/mp4", b"", 400),
    ],
)
def test_upload_rejects_wrong_types_and_empty_bodies(
    env: ApiEnv, content_type: str, body: bytes, status: int
) -> None:
    response = env.client.post(
        "/api/sources/import", content=body, headers={**env.headers, "Content-Type": content_type}
    )
    assert response.status_code == status
    assert not _jobs(env, JobKind.SOURCE_IMPORT)
    inbox = env.settings.data_root / "inbox" / "video"
    assert not inbox.exists() or not any(inbox.iterdir())


def test_oversized_uploads_are_refused_and_leave_nothing(build_env: ApiEnvBuilder) -> None:
    api = build_env(upload_max_video_bytes=100)
    api.login()
    big = MP4 + b"x" * 200
    response = api.client.post(
        "/api/sources/import", content=big, headers={**api.headers, "Content-Type": "video/mp4"}
    )
    assert response.status_code == 413
    inbox = api.settings.data_root / "inbox" / "video"
    assert not inbox.exists() or not any(inbox.iterdir())


def test_upload_requires_the_csrf_token(env: ApiEnv) -> None:
    response = env.client.post(
        "/api/sources/import", content=MP4, headers={"Content-Type": "video/mp4"}
    )
    assert response.status_code == 403


def test_list_and_detail_expose_sources_scenes_and_media_urls(env: ApiEnv) -> None:
    source_id = add_source(env.settings, env.factory)
    with env.factory() as session:
        row = session.get(SourceVideo, source_id)
        assert row is not None
        row.file_path = "raw/tiktok/1/source.mp4"
        session.commit()
    scene_id = add_scene(env.settings, env.factory, source_id, start_ms=0, keyframes=2)

    listing = env.client.get("/api/sources").json()
    assert listing["total"] == 1
    item = listing["items"][0]
    assert item["id"] == str(source_id)
    assert item["scene_count"] == 1
    assert item["media_url"] == f"/api/media/source-{source_id}"

    detail = env.client.get(f"/api/sources/{source_id}").json()
    [scene] = detail["scenes"]
    assert scene["id"] == str(scene_id)
    assert scene["keyframe_urls"] == [
        f"/api/media/keyframe-{scene_id}-1",
        f"/api/media/keyframe-{scene_id}-2",
    ]
    filtered = env.client.get("/api/sources?status=blocked").json()
    assert filtered["total"] == 0
    assert env.client.get("/api/sources?status=bogus").status_code == 422
    assert env.client.get(f"/api/sources/{uuid.uuid4()}").status_code == 404
    assert env.client.get("/api/sources/not-a-uuid").status_code == 422


def test_analyze_queues_one_job_per_source(env: ApiEnv) -> None:
    source_id = add_source(env.settings, env.factory, status=SourceStatus.DOWNLOADED)
    with env.factory() as session:
        row = session.get(SourceVideo, source_id)
        assert row is not None
        row.file_path = "raw/tiktok/1/source.mp4"
        session.commit()
    first = env.client.post(f"/api/sources/{source_id}/analyze", headers=env.headers)
    assert first.status_code == 202
    assert first.json()["kind"] == "source_analyze"
    second = env.client.post(f"/api/sources/{source_id}/analyze", headers=env.headers)
    assert second.json()["id"] == first.json()["id"]
    [job] = _jobs(env, JobKind.SOURCE_ANALYZE)
    assert job.dedupe_key == f"source_analyze:{source_id}"
    assert job.payload == {"source_id": str(source_id)}


def test_analyze_refuses_sources_without_a_file_or_that_are_unknown(env: ApiEnv) -> None:
    no_file = add_source(env.settings, env.factory, status=SourceStatus.DISCOVERED)
    assert (
        env.client.post(f"/api/sources/{no_file}/analyze", headers=env.headers).status_code == 409
    )
    assert (
        env.client.post(f"/api/sources/{uuid.uuid4()}/analyze", headers=env.headers).status_code
        == 404
    )


class _FakeSearch:
    def __init__(self, hits: list[SceneHit]) -> None:
        self.hits = hits
        self.calls: list[tuple[str, int]] = []

    def search(
        self, query: str, limit: int = 20, filters: SceneFilters | None = None
    ) -> list[SceneHit]:
        self.calls.append((query, limit))
        return self.hits[:limit]


def test_scene_search_returns_scored_hits(env: ApiEnv) -> None:
    source_id = add_source(env.settings, env.factory)
    scene_id = add_scene(env.settings, env.factory, source_id, start_ms=0, transcript="múc canh")
    hit = SceneHit(
        scene_id=scene_id,
        source_video_id=source_id,
        start_ms=0,
        end_ms=1000,
        keyframes=[f"scenes/{scene_id}/keyframe_01.webp"],
        transcript="múc canh",
        score=0.9,
        similarity=0.8,
        lexical=1.0,
        quality=0.7,
        recency=0.5,
        recent_uses=0,
    )
    fake = _FakeSearch([hit])
    env.app.dependency_overrides[get_scene_search] = lambda: fake
    response = env.client.get("/api/scenes/search", params={"q": "múc canh", "limit": 5})
    assert response.status_code == 200
    [item] = response.json()
    assert item["scene_id"] == str(scene_id)
    assert item["source_id"] == str(source_id)
    assert item["score"] == pytest.approx(0.9)
    assert item["keyframe_urls"] == [f"/api/media/keyframe-{scene_id}-1"]
    assert fake.calls == [("múc canh", 5)]
    assert env.client.get("/api/scenes/search").status_code == 422
    assert env.client.get("/api/scenes/search", params={"q": "x", "limit": 500}).status_code == 422


def test_scene_search_is_503_without_an_embedder(build_env: ApiEnvBuilder) -> None:
    api = build_env(embedder_provider="none")
    api.login()
    response = api.client.get("/api/scenes/search", params={"q": "canh"})
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "search_unavailable"


# ------------------------------------------------------------------------------ job handlers


def _run(env: ApiEnv, kind: JobKind, handler: Any) -> JobRunner:
    runner = JobRunner(env.settings, env.factory)
    runner.register(kind, handler)
    runner.run_pending()
    return runner


class _StubService:
    def __init__(self, summary: SyncSummary) -> None:
        self.summary = summary
        self.urls: list[str] = []

    def sync_channel(self, url: str) -> SyncSummary:
        self.urls.append(url)
        return self.summary


def _enqueue(env: ApiEnv, kind: JobKind, payload: dict[str, Any]) -> uuid.UUID:
    from vian_studio.jobs.service import JobService

    return JobService(env.factory).enqueue(kind, payload, f"{kind.value}:test").id


def test_sync_handler_runs_the_channel_sync(env: ApiEnv) -> None:
    stub = _StubService(SyncSummary(discovered=3, created=3, downloaded=3))
    job_id = _enqueue(env, JobKind.SOURCE_SYNC, {"channel_url": "https://www.tiktok.com/@x"})
    _run(env, JobKind.SOURCE_SYNC, make_source_sync_handler(lambda _ctx: stub))  # type: ignore[arg-type,return-value]
    with env.factory() as session:
        job = session.get(Job, job_id)
        assert job is not None
        assert job.status is JobStatus.SUCCEEDED
        assert job.result is not None and job.result["downloaded"] == 3
    assert stub.urls == ["https://www.tiktok.com/@x"]


@pytest.mark.parametrize(
    ("retryable", "status"), [(True, JobStatus.QUEUED), (False, JobStatus.FAILED)]
)
def test_sync_handler_classifies_discovery_errors(
    env: ApiEnv, retryable: bool, status: JobStatus
) -> None:
    stub = _StubService(SyncSummary(error="rate limited token=abc123", retryable=retryable))
    job_id = _enqueue(env, JobKind.SOURCE_SYNC, {"channel_url": "https://www.tiktok.com/@x"})
    _run(env, JobKind.SOURCE_SYNC, make_source_sync_handler(lambda _ctx: stub))  # type: ignore[arg-type,return-value]
    with env.factory() as session:
        job = session.get(Job, job_id)
        assert job is not None
        assert job.status is status
        assert "abc123" not in (job.last_error or "")


def test_import_handler_imports_the_inbox_file_and_removes_it(env: ApiEnv) -> None:
    inbox = env.settings.data_root / "inbox" / "video"
    inbox.mkdir(parents=True)
    (inbox / ("a" * 32 + ".mp4")).write_bytes(MP4 + b"unique")
    job_id = _enqueue(
        env, JobKind.SOURCE_IMPORT, {"upload": f"inbox/video/{'a' * 32}.mp4", "caption": "C"}
    )
    _run(env, JobKind.SOURCE_IMPORT, make_source_import_handler())
    with env.factory() as session:
        job = session.get(Job, job_id)
        assert job is not None and job.status is JobStatus.SUCCEEDED
        source = session.scalars(select(SourceVideo)).one()
        assert source.platform is SourcePlatform.MANUAL
        assert source.caption == "C"
    assert not (inbox / ("a" * 32 + ".mp4")).exists()
    assert (env.settings.data_root / "originals").is_dir()
    analyze = _jobs(env, JobKind.SOURCE_ANALYZE)
    assert len(analyze) == 1


@pytest.mark.parametrize(
    "upload", ["raw/tiktok/1/source.mp4", "inbox/video/../../vian.db", "/etc/passwd", ""]
)
def test_import_handler_refuses_paths_outside_the_upload_inbox(env: ApiEnv, upload: str) -> None:
    job_id = _enqueue(env, JobKind.SOURCE_IMPORT, {"upload": upload})
    _run(env, JobKind.SOURCE_IMPORT, make_source_import_handler())
    with env.factory() as session:
        job = session.get(Job, job_id)
        assert job is not None and job.status is JobStatus.FAILED
        assert not list(session.scalars(select(SourceVideo)))


def test_the_download_archive_lives_under_the_data_root_outside_the_video_folders(
    env: ApiEnv,
) -> None:
    from vian_studio.jobs.schemas import JobContext
    from vian_studio.sources.jobs import build_import_service, tiktok_archive_path

    path = tiktok_archive_path(env.settings)
    root = env.settings.data_root.resolve()
    assert path.is_relative_to(root)
    assert not path.is_relative_to(root / "raw" / "tiktok")
    service = build_import_service(JobContext(uuid.uuid4(), 1, env.settings, env.factory))
    assert service._extractor._archive_file == path  # type: ignore[attr-defined]
