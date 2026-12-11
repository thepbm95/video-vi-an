"""Voice profiles, listening samples and the manual voice-over recording of a draft."""

import uuid
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from sqlalchemy import select
from tests.integration.api.conftest import ApiEnv
from tests.integration.api.seeds import seed_draft

from vian_studio.domain.enums import JobKind, JobStatus
from vian_studio.jobs.runner import JobRunner
from vian_studio.jobs.service import JobService
from vian_studio.models import AuditEvent, Job, VoiceProfile
from vian_studio.speech.jobs import make_voice_sample_handler

MP3 = b"ID3\x03\x00\x00\x00\x00\x00\x00" + b"\x00" * 200
VOICE = {
    "enabled": True,
    "script": "Cơm nóng, canh ngọt.",
    "voice_profile_id": None,
    "start_ms": 1000,
    "max_duration_ms": 6000,
}


def _user_id(env: ApiEnv) -> str:
    return str(env.client.get("/api/session").json()["user_id"])


def _register(env: ApiEnv, provider: str = "manual", voice: str = "kore") -> dict[str, Any]:
    response = env.client.post(
        "/api/voices",
        headers=env.headers,
        json={"provider": provider, "voice": voice, "display_name": "Giọng Kore"},
    )
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


def _give_sample(env: ApiEnv, profile_id: str) -> None:
    with env.factory() as session:
        profile = session.get(VoiceProfile, uuid.UUID(profile_id))
        assert profile is not None
        profile.approved_sample_path = f"tts/samples/{profile_id}/sample.mp3"
        session.commit()
    path = env.settings.data_root / "tts" / "samples" / profile_id / "sample.mp3"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(MP3)


def test_register_is_get_or_create_for_every_provider(env: ApiEnv) -> None:
    for provider in ("manual", "gemini"):
        first = _register(env, provider, "v1")
        again = _register(env, provider, "v1")
        assert first["id"] == again["id"]
        assert first["provider"] == provider
        assert first["active"] is False
    for removed in ("elevenlabs", "edge"):
        assert (
            env.client.post(
                "/api/voices",
                headers=env.headers,
                json={"provider": removed, "voice": "x", "display_name": "x"},
            ).status_code
            == 422
        )
    assert len(env.client.get("/api/voices").json()) == 2


def test_activation_needs_a_listened_sample(env: ApiEnv) -> None:
    profile = _register(env)
    refused = env.client.post(f"/api/voices/{profile['id']}/activate", headers=env.headers)
    assert refused.status_code == 409
    _give_sample(env, profile["id"])
    ok = env.client.post(f"/api/voices/{profile['id']}/activate", headers=env.headers)
    assert ok.status_code == 200
    assert ok.json()["active"] is True
    assert ok.json()["sample_url"] == f"/api/media/sample-{profile['id']}"
    with env.factory() as session:
        [event] = [a for a in session.scalars(select(AuditEvent)) if a.action == "voice.activate"]
    assert event.actor_id == _user_id(env)
    assert event.subject_id == profile["id"]


def test_sample_listing_shows_only_active_voices_with_a_sample(env: ApiEnv) -> None:
    active = _register(env, voice="a")
    _register(env, voice="b")
    _give_sample(env, active["id"])
    env.client.post(f"/api/voices/{active['id']}/activate", headers=env.headers)
    samples = env.client.get("/api/voices/samples").json()
    assert [s["id"] for s in samples] == [active["id"]]
    assert samples[0]["sample_url"] == f"/api/media/sample-{active['id']}"
    env.client.post(f"/api/voices/{active['id']}/deactivate", headers=env.headers)
    assert env.client.get("/api/voices/samples").json() == []


def test_unknown_voice_profiles_are_404(env: ApiEnv) -> None:
    ghost = uuid.uuid4()
    for path in ("activate", "deactivate"):
        assert (
            env.client.post(f"/api/voices/{ghost}/{path}", headers=env.headers).status_code == 404
        )
    assert (
        env.client.post(
            f"/api/voices/{ghost}/sample",
            content=MP3,
            headers={**env.headers, "Content-Type": "audio/mpeg"},
        ).status_code
        == 404
    )


def test_sample_upload_queues_the_normalization_job(env: ApiEnv) -> None:
    profile = _register(env)
    response = env.client.post(
        f"/api/voices/{profile['id']}/sample",
        content=MP3,
        headers={**env.headers, "Content-Type": "audio/mpeg"},
    )
    assert response.status_code == 202
    assert response.json()["kind"] == "voice_sample"
    with env.factory() as session:
        job = session.scalars(select(Job).where(Job.kind == JobKind.VOICE_SAMPLE)).one()
    assert job.payload["profile_id"] == profile["id"]
    assert job.payload["upload"].startswith("inbox/voice/")
    assert (env.settings.data_root / job.payload["upload"]).read_bytes() == MP3
    bad = env.client.post(
        f"/api/voices/{profile['id']}/sample",
        content=b"not audio",
        headers={**env.headers, "Content-Type": "audio/mpeg"},
    )
    assert bad.status_code == 415


class _StubCatalog:
    def __init__(self) -> None:
        self.calls: list[tuple[uuid.UUID, Path]] = []

    def attach_sample(self, profile_id: uuid.UUID, source: Path) -> Any:
        self.calls.append((profile_id, source))
        return SimpleNamespace(id=profile_id, active=False)


def test_voice_sample_job_attaches_the_sample_and_clears_the_inbox(env: ApiEnv) -> None:
    profile = _register(env)
    env.client.post(
        f"/api/voices/{profile['id']}/sample",
        content=MP3,
        headers={**env.headers, "Content-Type": "audio/mpeg"},
    )
    stub = _StubCatalog()
    runner = JobRunner(env.settings, env.factory)
    runner.register(JobKind.VOICE_SAMPLE, make_voice_sample_handler(lambda _ctx: stub))  # type: ignore[arg-type,return-value]
    runner.run_pending()
    [(profile_id, source)] = stub.calls
    assert str(profile_id) == profile["id"]
    assert source.name.endswith(".mp3") and not source.exists()
    with env.factory() as session:
        job = session.scalars(select(Job).where(Job.kind == JobKind.VOICE_SAMPLE)).one()
    assert job.status is JobStatus.SUCCEEDED


def test_voice_sample_job_refuses_paths_outside_the_inbox(env: ApiEnv) -> None:
    JobService(env.factory).enqueue(
        JobKind.VOICE_SAMPLE,
        {"profile_id": str(uuid.uuid4()), "upload": "raw/tiktok/1/source.mp4"},
        "voice_sample:x",
    )
    stub = _StubCatalog()
    runner = JobRunner(env.settings, env.factory)
    runner.register(JobKind.VOICE_SAMPLE, make_voice_sample_handler(lambda _ctx: stub))  # type: ignore[arg-type,return-value]
    runner.run_pending()
    assert stub.calls == []


# ------------------------------------------------------------------------------ per draft


def test_voiceover_recording_is_stored_per_draft(env: ApiEnv) -> None:
    draft = seed_draft(env, voiceover=VOICE)
    response = env.client.post(
        f"/api/timelines/{draft.timeline_id}/voiceover",
        content=MP3,
        headers={**env.headers, "Content-Type": "audio/mpeg"},
    )
    assert response.status_code == 201
    upload_id = response.json()["upload_id"]
    stored = env.settings.data_root / "inbox" / "voiceover" / str(draft.timeline_id)
    assert (stored / f"{upload_id}.mp3").read_bytes() == MP3


def test_voiceover_upload_needs_a_planned_voiceover_and_a_known_draft(env: ApiEnv) -> None:
    silent = seed_draft(env)
    refused = env.client.post(
        f"/api/timelines/{silent.timeline_id}/voiceover",
        content=MP3,
        headers={**env.headers, "Content-Type": "audio/mpeg"},
    )
    assert refused.status_code == 409
    assert refused.json()["error"]["code"] == "voiceover_not_planned"
    assert (
        env.client.post(
            f"/api/timelines/{uuid.uuid4()}/voiceover",
            content=MP3,
            headers={**env.headers, "Content-Type": "audio/mpeg"},
        ).status_code
        == 404
    )


def test_render_passes_the_uploaded_recording_by_server_path_only(env: ApiEnv) -> None:
    draft = seed_draft(env, voiceover=VOICE)
    upload_id = env.client.post(
        f"/api/timelines/{draft.timeline_id}/voiceover",
        content=MP3,
        headers={**env.headers, "Content-Type": "audio/mpeg"},
    ).json()["upload_id"]
    queued = env.client.post(
        f"/api/scripts/{draft.script_id}/render",
        headers=env.headers,
        json={"voiceover_upload_id": upload_id},
    )
    assert queued.status_code == 202
    with env.factory() as session:
        job = session.scalars(select(Job).where(Job.kind == JobKind.RENDER_PREVIEW)).one()
    assert job.payload["voiceover_audio"] == (
        f"inbox/voiceover/{draft.timeline_id}/{upload_id}.mp3"
    )


def test_render_without_an_id_uses_the_latest_recording(env: ApiEnv) -> None:
    draft = seed_draft(env, voiceover=VOICE)
    upload_id = env.client.post(
        f"/api/timelines/{draft.timeline_id}/voiceover",
        content=MP3,
        headers={**env.headers, "Content-Type": "audio/mpeg"},
    ).json()["upload_id"]
    env.client.post(f"/api/scripts/{draft.script_id}/render", headers=env.headers, json={})
    with env.factory() as session:
        job = session.scalars(select(Job).where(Job.kind == JobKind.RENDER_PREVIEW)).one()
    assert job.payload["voiceover_audio"].endswith(f"{upload_id}.mp3")


def test_render_rejects_unknown_or_hostile_upload_ids(env: ApiEnv) -> None:
    draft = seed_draft(env, voiceover=VOICE)
    for bad in ("f" * 32, "../../../vian", "inbox/voiceover/x", "a" * 31):
        response = env.client.post(
            f"/api/scripts/{draft.script_id}/render",
            headers=env.headers,
            json={"voiceover_upload_id": bad},
        )
        assert response.status_code == 404, bad
    with env.factory() as session:
        assert not list(session.scalars(select(Job).where(Job.kind == JobKind.RENDER_PREVIEW)))
