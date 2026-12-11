"""`/api/media/{asset_id}`: registered media only, byte ranges, no path from the client."""

import os
import uuid
from pathlib import Path

import pytest
from tests.helpers.scenes import add_scene, add_source
from tests.integration.api.conftest import ApiEnv, ApiEnvBuilder

from vian_studio.domain.enums import SourcePlatform, SourceStatus
from vian_studio.models import (
    Concept,
    MusicAsset,
    RenderJob,
    Script,
    SourceVideo,
    Timeline,
    TtsAsset,
    VoiceProfile,
)

BODY = bytes(range(256)) * 40  # 10240 bytes


def _seed_source(api: ApiEnv, name: str = "source.mp4", body: bytes = BODY) -> str:
    path = api.settings.data_root / "raw" / "tiktok" / "1" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(body)
    with api.factory() as session:
        row = SourceVideo(
            platform=SourcePlatform.TIKTOK,
            platform_video_id=uuid.uuid4().hex[:12].translate(str.maketrans("abcdef", "123456")),
            import_status=SourceStatus.INDEXED,
            file_path=f"raw/tiktok/1/{name}",
        )
        session.add(row)
        session.commit()
        return f"source-{row.id}"


@pytest.fixture
def asset(env: ApiEnv) -> str:
    return _seed_source(env)


def test_unauthenticated_media_requests_are_refused(build_env: ApiEnvBuilder, asset: str) -> None:
    anonymous = build_env()
    assert anonymous.client.get(f"/api/media/{asset}").status_code == 401
    assert anonymous.client.get(f"/api/media/source-{uuid.uuid4()}").status_code == 401


def test_whole_file_is_served_with_range_support_headers(env: ApiEnv, asset: str) -> None:
    response = env.client.get(f"/api/media/{asset}")
    assert response.status_code == 200
    assert response.content == BODY
    assert response.headers["accept-ranges"] == "bytes"
    assert response.headers["content-length"] == str(len(BODY))
    assert response.headers["content-type"] == "video/mp4"
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["etag"]


def test_head_has_headers_without_a_body(env: ApiEnv, asset: str) -> None:
    response = env.client.head(f"/api/media/{asset}")
    assert response.status_code == 200
    assert response.content == b""
    assert response.headers["content-length"] == str(len(BODY))


@pytest.mark.parametrize(
    ("header", "start", "end"),
    [
        ("bytes=0-99", 0, 99),
        ("bytes=100-", 100, len(BODY) - 1),
        ("bytes=-500", len(BODY) - 500, len(BODY) - 1),  # suffix range
        ("bytes=10000-99999", 10000, len(BODY) - 1),  # end clamped to the file
        ("bytes=0-0", 0, 0),
        ("bytes=-99999", 0, len(BODY) - 1),  # suffix longer than the file
    ],
)
def test_single_ranges_return_206(
    env: ApiEnv, asset: str, header: str, start: int, end: int
) -> None:
    response = env.client.get(f"/api/media/{asset}", headers={"Range": header})
    assert response.status_code == 206
    assert response.content == BODY[start : end + 1]
    assert response.headers["content-range"] == f"bytes {start}-{end}/{len(BODY)}"
    assert response.headers["content-length"] == str(end - start + 1)


@pytest.mark.parametrize(
    "header",
    [
        "bytes=99999-",
        "bytes=10240-10250",
        "bytes=50-10",
        "bytes=-0",
        "bytes=abc",
        "bytes=",
        "bytes=-",
    ],
)
def test_bad_ranges_return_416(env: ApiEnv, asset: str, header: str) -> None:
    response = env.client.get(f"/api/media/{asset}", headers={"Range": header})
    assert response.status_code == 416
    assert response.headers["content-range"] == f"bytes */{len(BODY)}"


def test_multiple_ranges_are_refused(env: ApiEnv, asset: str) -> None:
    response = env.client.get(f"/api/media/{asset}", headers={"Range": "bytes=0-1,5-9"})
    assert response.status_code == 416


def test_non_byte_range_units_are_ignored(env: ApiEnv, asset: str) -> None:
    response = env.client.get(f"/api/media/{asset}", headers={"Range": "items=0-4"})
    assert response.status_code == 200
    assert response.content == BODY


def test_if_range_with_a_stale_validator_serves_the_whole_file(env: ApiEnv, asset: str) -> None:
    first = env.client.get(f"/api/media/{asset}")
    etag = first.headers["etag"]
    fresh = env.client.get(f"/api/media/{asset}", headers={"Range": "bytes=0-9", "If-Range": etag})
    assert fresh.status_code == 206
    stale = env.client.get(
        f"/api/media/{asset}", headers={"Range": "bytes=0-9", "If-Range": '"other"'}
    )
    assert stale.status_code == 200
    assert len(stale.content) == len(BODY)


def test_large_files_stream_in_chunks(env: ApiEnv) -> None:
    big = os.urandom(300_000)
    asset = _seed_source(env, "big.mp4", big)
    response = env.client.get(f"/api/media/{asset}", headers={"Range": "bytes=100000-250000"})
    assert response.status_code == 206
    assert response.content == big[100000:250001]


@pytest.mark.parametrize(
    "asset_id",
    [
        "../../etc/passwd",
        "..%2f..%2fvian.db",
        "source-../../vian.db",
        "source-" + "0" * 36,
        "source-not-a-uuid",
        "raw/tiktok/1/source.mp4",
        "C:\\Windows\\win.ini",
        "unknown-" + str(uuid.uuid4()),
        "render-" + str(uuid.uuid4()) + "-review",
        "keyframe-" + str(uuid.uuid4()) + "-1",
        "tts-" + str(uuid.uuid4()),
        "music-" + str(uuid.uuid4()),
        "sample-" + str(uuid.uuid4()),
        "source-" + str(uuid.uuid4()),
    ],
)
def test_unknown_or_hostile_ids_are_404(env: ApiEnv, asset_id: str) -> None:
    response = env.client.get(f"/api/media/{asset_id}")
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "not_found"


def test_a_file_path_is_never_accepted_as_an_id(env: ApiEnv, asset: str) -> None:
    for candidate in ("raw/tiktok/1/source.mp4", "raw%2Ftiktok%2F1%2Fsource.mp4", "vian.db"):
        assert env.client.get(f"/api/media/{candidate}").status_code == 404
    assert env.client.get("/api/media/").status_code == 404
    # a query string path is ignored: only the id picks the file
    other = env.settings.data_root / "secret.txt"
    other.write_text("top secret")
    leaked = env.client.get(f"/api/media/{asset}?path={other}")
    assert leaked.content == BODY


def test_a_row_pointing_outside_the_data_root_is_not_served(env: ApiEnv, tmp_path: Path) -> None:
    outside = tmp_path / "outside.mp4"
    outside.write_bytes(b"outside the data root")
    with env.factory() as session:
        row = SourceVideo(
            platform=SourcePlatform.TIKTOK,
            platform_video_id="99",
            import_status=SourceStatus.INDEXED,
            file_path="../outside.mp4",
        )
        session.add(row)
        session.commit()
        asset_id = f"source-{row.id}"
    assert env.client.get(f"/api/media/{asset_id}").status_code == 404


def test_a_symlink_escaping_the_data_root_is_not_served(env: ApiEnv, tmp_path: Path) -> None:
    secret = tmp_path / "secret.mp4"
    secret.write_bytes(b"secret")
    link = env.settings.data_root / "raw" / "tiktok" / "7" / "source.mp4"
    link.parent.mkdir(parents=True, exist_ok=True)
    try:
        link.symlink_to(secret)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks are not available")
    with env.factory() as session:
        row = SourceVideo(
            platform=SourcePlatform.TIKTOK,
            platform_video_id="7",
            import_status=SourceStatus.INDEXED,
            file_path="raw/tiktok/7/source.mp4",
        )
        session.add(row)
        session.commit()
        asset_id = f"source-{row.id}"
    assert env.client.get(f"/api/media/{asset_id}").status_code == 404


def test_missing_file_behind_a_registered_row_is_404(env: ApiEnv, asset: str) -> None:
    for path in (env.settings.data_root / "raw").rglob("source.mp4"):
        path.unlink()
    assert env.client.get(f"/api/media/{asset}").status_code == 404


def test_media_kinds_have_matching_content_types(env: ApiEnv) -> None:
    root = env.settings.data_root
    source_id = add_source(env.settings, env.factory)
    scene_id = add_scene(env.settings, env.factory, source_id, start_ms=0)
    (root / "tts" / "a").mkdir(parents=True)
    (root / "tts" / "a" / "voiceover.mp3").write_bytes(b"ID3audio")
    (root / "music" / "m").mkdir(parents=True)
    (root / "music" / "m" / "track.wav").write_bytes(b"RIFFxxxxWAVE")
    (root / "renders" / "r").mkdir(parents=True)
    (root / "renders" / "r" / "draft.mp4").write_bytes(b"\x00\x00\x00\x18ftypmp42")
    (root / "renders" / "r" / "final.mp4").write_bytes(b"\x00\x00\x00\x18ftypmp42")
    (root / "tts" / "samples" / "p").mkdir(parents=True)
    (root / "tts" / "samples" / "p" / "sample.mp3").write_bytes(b"ID3sample")
    with env.factory() as session:
        concept = Concept(pillar="food_craving", prompt_version="v", summary="s")
        script = Script(concept=concept, version=1, hook="h", body="b", caption="c")
        timeline = Timeline(script=script, schema_version="1.0", data={})
        render = RenderJob(timeline=timeline, output_path="renders/r/final.mp4")
        profile = VoiceProfile(
            provider="manual",
            provider_voice_id="v",
            display_name="V",
            approved_sample_path="tts/samples/p/sample.mp3",
        )
        session.add_all([render, profile])
        session.flush()
        render_dir = root / "renders" / str(render.id)
        render_dir.parent.mkdir(parents=True, exist_ok=True)
        (root / "renders" / "r").rename(render_dir)
        voice = TtsAsset(
            text_hash="h",
            voice_profile_id=profile.id,
            audio_path="tts/a/voiceover.mp3",
            duration_ms=1000,
        )
        music = MusicAsset(
            title="t",
            file_path="music/m/track.wav",
            hash="h" * 64,
            duration_ms=1000,
        )
        session.add_all([voice, music])
        session.commit()
        ids = {
            f"keyframe-{scene_id}-1": "image/webp",
            f"tts-{voice.id}": "audio/mpeg",
            f"music-{music.id}": "audio/wav",
            f"render-{render.id}-preview": "video/mp4",
            f"render-{render.id}-review": "video/mp4",
            f"sample-{profile.id}": "audio/mpeg",
        }
    for asset_id, content_type in ids.items():
        response = env.client.get(f"/api/media/{asset_id}")
        assert response.status_code == 200, asset_id
        assert response.headers["content-type"] == content_type, asset_id


def test_range_requests_only_work_on_get_and_head(env: ApiEnv, asset: str) -> None:
    response = env.client.post(f"/api/media/{asset}", headers=env.headers)
    assert response.status_code == 405
    assert response.json()["error"]["code"] == "http_405"


def test_media_is_not_cached_publicly(env: ApiEnv, asset: str) -> None:
    cache = env.client.get(f"/api/media/{asset}").headers["cache-control"]
    assert "private" in cache
    assert "public" not in cache


def test_media_requires_a_session_even_in_local_mode(build_env: ApiEnvBuilder) -> None:
    api = build_env()
    assert api.client.get(f"/api/media/source-{uuid.uuid4()}").status_code == 401


@pytest.mark.parametrize(
    "header",
    [
        "bytes=²-³",
        "bytes=¹-",
        "bytes=-²",
    ],
)
def test_non_ascii_digits_in_a_range_are_416_not_a_500(
    env: ApiEnv, asset: str, header: str
) -> None:
    response = env.client.get(
        f"/api/media/{asset}",
        headers=[(b"range", header.encode("latin-1"))],  # type: ignore[arg-type]
    )
    assert response.status_code == 416


def test_media_may_be_embedded_by_the_same_site_dev_origin(env: ApiEnv, asset: str) -> None:
    response = env.client.get(f"/api/media/{asset}")
    assert response.headers["cross-origin-resource-policy"] == "same-site"
    assert env.client.get("/api/session").headers["cross-origin-resource-policy"] == "same-origin"


def test_parse_range_accepts_ascii_digits_only() -> None:
    from vian_studio.api.media import RangeNotSatisfiable, parse_range

    assert parse_range("bytes=1-2", 10) == (1, 2)
    for bad in ("bytes=١-٢", "bytes=²-", "bytes=-１"):
        with pytest.raises(RangeNotSatisfiable):
            parse_range(bad, 10)
