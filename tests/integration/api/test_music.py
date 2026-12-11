"""Licensed music: upload, import job, approval with a rights note, listing."""

import uuid
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import select
from tests.integration.api.conftest import ApiEnv, ApiEnvBuilder

from vian_studio.domain.enums import JobKind, JobStatus, MusicAssetStatus
from vian_studio.jobs.runner import JobRunner
from vian_studio.models import AuditEvent, Job, MusicAsset
from vian_studio.rendering.music_jobs import make_music_import_handler

MP3 = b"ID3\x03\x00\x00\x00\x00\x00\x00" + b"\x00" * 200


def _user_id(env: ApiEnv) -> str:
    return str(env.client.get("/api/session").json()["user_id"])


def _upload(env: ApiEnv, body: bytes = MP3, content_type: str = "audio/mpeg") -> Any:
    return env.client.post(
        "/api/music/uploads", content=body, headers={**env.headers, "Content-Type": content_type}
    )


def _add_asset(env: ApiEnv, **fields: Any) -> uuid.UUID:
    with env.factory() as session:
        asset = MusicAsset(
            title=fields.pop("title", "Track"),
            file_path=f"music/{uuid.uuid4().hex}/track.mp3",
            hash=uuid.uuid4().hex + uuid.uuid4().hex,
            duration_ms=60_000,
            **fields,
        )
        session.add(asset)
        session.commit()
        return asset.id


def test_upload_stores_a_generated_name(env: ApiEnv) -> None:
    response = _upload(env)
    assert response.status_code == 201
    upload_id = response.json()["upload_id"]
    assert len(upload_id) == 32
    assert (env.settings.data_root / "inbox" / "music" / f"{upload_id}.mp3").read_bytes() == MP3


@pytest.mark.parametrize(
    ("body", "content_type", "status"),
    [
        (MP3, "video/mp4", 415),
        (b"plain text, not audio", "audio/mpeg", 415),
        (b"", "audio/mpeg", 400),
    ],
)
def test_upload_rejects_wrong_types(
    env: ApiEnv, body: bytes, content_type: str, status: int
) -> None:
    assert _upload(env, body, content_type).status_code == status


def test_upload_size_limit(build_env: ApiEnvBuilder) -> None:
    api = build_env(upload_max_music_bytes=100)
    api.login()
    assert _upload(api, MP3 + b"x" * 500).status_code == 413
    inbox = api.settings.data_root / "inbox" / "music"
    assert not inbox.exists() or not any(inbox.iterdir())


def test_import_needs_a_rights_note_and_a_real_upload(env: ApiEnv) -> None:
    upload_id = _upload(env).json()["upload_id"]
    for note in ("", "   ", "x"):
        response = env.client.post(
            "/api/music", headers=env.headers, json={"upload_id": upload_id, "rights_note": note}
        )
        assert response.status_code == 422
    unknown = env.client.post(
        "/api/music",
        headers=env.headers,
        json={"upload_id": "f" * 32, "rights_note": "Tự sáng tác, chủ nhà hàng sở hữu"},
    )
    assert unknown.status_code == 404
    hostile = env.client.post(
        "/api/music",
        headers=env.headers,
        json={"upload_id": "../../vian", "rights_note": "Tự sáng tác, chủ nhà hàng sở hữu"},
    )
    assert hostile.status_code == 404


def test_import_queues_a_job_carrying_the_reviewer(env: ApiEnv) -> None:
    upload_id = _upload(env).json()["upload_id"]
    response = env.client.post(
        "/api/music",
        headers=env.headers,
        json={
            "upload_id": upload_id,
            "title": "Nền ấm",
            "rights_note": "Tự sáng tác, chủ nhà hàng sở hữu",
        },
    )
    assert response.status_code == 202
    assert response.json()["kind"] == "music_import"
    with env.factory() as session:
        job = session.scalars(select(Job).where(Job.kind == JobKind.MUSIC_IMPORT)).one()
        actions = {a.action for a in session.scalars(select(AuditEvent))}
    assert job.payload["approved_by"] == _user_id(env)
    assert job.payload["rights_note"].startswith("Tự sáng tác")
    assert job.payload["upload"] == f"inbox/music/{upload_id}.mp3"
    assert "music.import" in actions


class _StubLibrary:
    def __init__(self) -> None:
        self.calls: list[tuple[Path, str, uuid.UUID, str | None]] = []

    def import_asset(
        self, path: Path, rights_note: str, approved_by: uuid.UUID, *, title: str | None = None
    ) -> Any:
        self.calls.append((path, rights_note, approved_by, title))
        return SimpleNamespace(id=uuid.uuid4(), status=MusicAssetStatus.ACTIVE)


def test_music_import_job_activates_the_track_and_clears_the_inbox(env: ApiEnv) -> None:
    upload_id = _upload(env).json()["upload_id"]
    env.client.post(
        "/api/music",
        headers=env.headers,
        json={"upload_id": upload_id, "rights_note": "Tự sáng tác, chủ nhà hàng sở hữu"},
    )
    stub = _StubLibrary()
    runner = JobRunner(env.settings, env.factory)
    runner.register(JobKind.MUSIC_IMPORT, make_music_import_handler(lambda _ctx: stub))  # type: ignore[arg-type,return-value]
    runner.run_pending()
    [(path, note, approver, _title)] = stub.calls
    assert path == env.settings.data_root.resolve() / "inbox" / "music" / f"{upload_id}.mp3"
    assert note.startswith("Tự sáng tác")
    assert str(approver) == _user_id(env)
    assert not path.exists()
    with env.factory() as session:
        job = session.scalars(select(Job).where(Job.kind == JobKind.MUSIC_IMPORT)).one()
    assert job.status is JobStatus.SUCCEEDED


def test_music_import_job_refuses_paths_outside_the_inbox(env: ApiEnv) -> None:
    from vian_studio.jobs.service import JobService

    job = JobService(env.factory).enqueue(
        JobKind.MUSIC_IMPORT,
        {
            "upload": "raw/tiktok/1/source.mp4",
            "rights_note": "Tự sáng tác",
            "approved_by": str(uuid.uuid4()),
        },
        "music_import:x",
    )
    stub = _StubLibrary()
    runner = JobRunner(env.settings, env.factory)
    runner.register(JobKind.MUSIC_IMPORT, make_music_import_handler(lambda _ctx: stub))  # type: ignore[arg-type,return-value]
    runner.run_pending()
    assert stub.calls == []
    with env.factory() as session:
        row = session.get(Job, job.id)
        assert row is not None and row.status is JobStatus.FAILED


def test_list_shows_status_rights_and_media(env: ApiEnv) -> None:
    active = _add_asset(
        env,
        status=MusicAssetStatus.ACTIVE,
        rights_note="Tự sáng tác",
        approved_by=str(uuid.uuid4()),
    )
    pending = _add_asset(env, status=MusicAssetStatus.PENDING)
    items = {i["id"]: i for i in env.client.get("/api/music").json()}
    assert items[str(active)]["status"] == "active"
    assert items[str(active)]["rights_note"] == "Tự sáng tác"
    assert items[str(active)]["media_url"] == f"/api/media/music-{active}"
    assert items[str(pending)]["status"] == "pending"
    only = env.client.get("/api/music", params={"status": "active"}).json()
    assert [i["id"] for i in only] == [str(active)]


def test_approve_needs_a_rights_note_and_records_the_reviewer(env: ApiEnv) -> None:
    pending = _add_asset(env, status=MusicAssetStatus.PENDING)
    missing = env.client.post(
        f"/api/music/{pending}/approve", headers=env.headers, json={"rights_note": "  "}
    )
    assert missing.status_code == 422
    ok = env.client.post(
        f"/api/music/{pending}/approve",
        headers=env.headers,
        json={"rights_note": "Giấy phép số 123 (Epidemic)"},
    )
    assert ok.status_code == 200
    body = ok.json()
    assert body["status"] == "active"
    assert body["approved_by"] == _user_id(env)
    assert body["rights_note"] == "Giấy phép số 123 (Epidemic)"
    with env.factory() as session:
        actions = {a.action for a in session.scalars(select(AuditEvent))}
    assert "music.approve" in actions
    again = env.client.post(
        f"/api/music/{pending}/approve", headers=env.headers, json={"rights_note": "Giấy phép"}
    )
    assert again.status_code == 409
    assert (
        env.client.post(
            f"/api/music/{uuid.uuid4()}/approve", headers=env.headers, json={"rights_note": "abc"}
        ).status_code
        == 404
    )


def test_retire_stops_a_track_and_can_be_re_approved(env: ApiEnv) -> None:
    active = _add_asset(
        env, status=MusicAssetStatus.ACTIVE, rights_note="ok", approved_by=str(uuid.uuid4())
    )
    retired = env.client.post(f"/api/music/{active}/retire", headers=env.headers)
    assert retired.status_code == 200
    assert retired.json()["status"] == "retired"
    back = env.client.post(
        f"/api/music/{active}/approve", headers=env.headers, json={"rights_note": "Cấp phép lại"}
    )
    assert back.json()["status"] == "active"
    with env.factory() as session:
        actions = [a.action for a in session.scalars(select(AuditEvent))]
    assert "music.retire" in actions


def test_music_mutations_need_csrf(env: ApiEnv) -> None:
    pending = _add_asset(env, status=MusicAssetStatus.PENDING)
    assert (
        env.client.post(
            f"/api/music/{pending}/approve", json={"rights_note": "Giấy phép"}
        ).status_code
        == 403
    )
    assert (
        env.client.post(
            "/api/music/uploads", content=MP3, headers={"Content-Type": "audio/mpeg"}
        ).status_code
        == 403
    )
