"""Upload type and size rules, and chunked bodies."""

from collections.abc import Iterator

import pytest
from tests.integration.api.conftest import ApiEnv, ApiEnvBuilder

MP3 = b"ID3\x03\x00\x00\x00\x00\x00\x00" + b"\x00" * 200
MOV_MOOV = b"\x00\x00\x00\x08wide\x00\x00\x00\x20moov" + b"\x00" * 64
MOV_FTYP = b"\x00\x00\x00\x14ftypqt  \x00\x00\x00\x00" + b"\x00" * 64


def _chunks(total: int, size: int = 64) -> Iterator[bytes]:
    sent = 0
    first = True
    while sent < total:
        piece = b"\x00\x00\x00\x18ftypmp42" if first else b"x" * size
        first = False
        sent += len(piece)
        yield piece


def test_the_size_cap_applies_to_a_chunked_body_without_content_length(
    build_env: ApiEnvBuilder,
) -> None:
    api = build_env(upload_max_video_bytes=500)
    api.login()
    response = api.client.post(
        "/api/sources/import",
        content=_chunks(5000),
        headers={**api.headers, "Content-Type": "video/mp4"},
    )
    assert response.request.headers.get("content-length") is None  # really chunked
    assert response.request.headers["transfer-encoding"] == "chunked"
    assert response.status_code == 413
    inbox = api.settings.data_root / "inbox" / "video"
    assert not inbox.exists() or not any(inbox.iterdir())  # the partial file is removed


def test_a_chunked_body_under_the_cap_is_stored(env: ApiEnv) -> None:
    response = env.client.post(
        "/api/sources/import",
        content=_chunks(300),
        headers={**env.headers, "Content-Type": "video/mp4"},
    )
    assert response.status_code == 202


def test_music_uploads_refuse_webm_which_the_library_cannot_import(env: ApiEnv) -> None:
    webm = b"\x1a\x45\xdf\xa3" + b"\x00" * 64
    response = env.client.post(
        "/api/music/uploads", content=webm, headers={**env.headers, "Content-Type": "audio/webm"}
    )
    assert response.status_code == 415
    assert "audio/webm" not in response.json()["error"]["message"]


def test_voice_recordings_may_still_be_webm(env: ApiEnv) -> None:
    from tests.integration.api.seeds import seed_draft

    voice = {
        "enabled": True,
        "script": "Cơm nóng, canh ngọt.",
        "voice_profile_id": None,
        "start_ms": 1000,
        "max_duration_ms": 6000,
    }
    draft = seed_draft(env, voiceover=voice)
    response = env.client.post(
        f"/api/timelines/{draft.timeline_id}/voiceover",
        content=b"\x1a\x45\xdf\xa3" + b"\x00" * 64,
        headers={**env.headers, "Content-Type": "audio/webm"},
    )
    assert response.status_code == 201


@pytest.mark.parametrize("body", [MOV_MOOV, MOV_FTYP])
def test_quicktime_videos_are_accepted(env: ApiEnv, body: bytes) -> None:
    response = env.client.post(
        "/api/sources/import",
        content=body,
        headers={**env.headers, "Content-Type": "video/quicktime"},
    )
    assert response.status_code == 202


def test_quicktime_content_type_with_other_bytes_is_refused(env: ApiEnv) -> None:
    response = env.client.post(
        "/api/sources/import",
        content=b"definitely not a movie file",
        headers={**env.headers, "Content-Type": "video/quicktime"},
    )
    assert response.status_code == 415
