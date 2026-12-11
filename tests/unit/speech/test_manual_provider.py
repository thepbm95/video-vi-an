import shutil
from pathlib import Path

import pytest
from tests.fakes.tts import FakeAudioProcessor, fake_audio, make_wav
from tests.helpers.media_factory import ffmpeg_binary
from tests.helpers.scenes import make_settings

from vian_studio.config import Settings
from vian_studio.jobs.schemas import JobError
from vian_studio.media.ffmpeg import FfmpegTools
from vian_studio.speech.audio import FfmpegAudioProcessor
from vian_studio.speech.manual import MANUAL_PROVIDER, ManualUploadProvider
from vian_studio.speech.protocols import InvalidAudioError, TtsRequest, TtsValidationError


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return make_settings(tmp_path, tts_provider="manual")


def request(source: Path | None, **overrides: object) -> TtsRequest:
    values: dict[str, object] = {
        "text": "Bữa cơm nào cũng có người chờ bạn về.",
        "provider": MANUAL_PROVIDER,
        "voice": "gemini-studio",
        "video_duration_ms": 30_000,
        "source_audio": source,
    }
    values.update(overrides)
    return TtsRequest(**values)  # type: ignore[arg-type]


def upload(settings: Settings, name: str, content: bytes) -> Path:
    path = settings.data_root / "tts" / "uploads" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    return path


def test_manual_provider_is_named_manual(settings: Settings) -> None:
    assert ManualUploadProvider(settings, FakeAudioProcessor()).name == "manual"


def test_returns_the_uploaded_bytes_with_probed_metadata(settings: Settings) -> None:
    path = upload(settings, "take1.wav", fake_audio(2_500))
    result = ManualUploadProvider(settings, FakeAudioProcessor()).synthesize(request(path))
    assert result.audio == fake_audio(2_500)
    assert result.audio_format == "wav"
    assert result.provider_voice_id == "gemini-studio"
    assert result.speed_applied is True  # a recording is never re-timed by the provider
    assert result.provider_meta["upload_name"] == "take1.wav"
    assert result.provider_meta["source_duration_ms"] == 2_500


def test_relative_upload_path_is_taken_relative_to_the_data_root(settings: Settings) -> None:
    upload(settings, "take1.wav", fake_audio(1_000))
    result = ManualUploadProvider(settings, FakeAudioProcessor()).synthesize(
        request(Path("tts/uploads/take1.wav"))
    )
    assert result.audio == fake_audio(1_000)


def test_missing_upload_is_a_terminal_validation_error(settings: Settings) -> None:
    with pytest.raises(TtsValidationError, match="upload") as raised:
        ManualUploadProvider(settings, FakeAudioProcessor()).synthesize(request(None))
    assert isinstance(raised.value, JobError)


def test_nonexistent_upload_is_terminal(settings: Settings) -> None:
    with pytest.raises(InvalidAudioError):
        ManualUploadProvider(settings, FakeAudioProcessor()).synthesize(
            request(settings.data_root / "tts" / "uploads" / "nope.wav")
        )


@pytest.mark.parametrize("target", ["../outside.wav", "tts/../../outside.wav"])
def test_upload_outside_the_data_root_is_refused(
    settings: Settings, tmp_path: Path, target: str
) -> None:
    (tmp_path / "outside.wav").write_bytes(fake_audio(1_000))
    settings.data_root.mkdir(parents=True, exist_ok=True)
    with pytest.raises(TtsValidationError):
        ManualUploadProvider(settings, FakeAudioProcessor()).synthesize(request(Path(target)))


def test_absolute_path_outside_the_data_root_is_refused(settings: Settings, tmp_path: Path) -> None:
    outside = tmp_path / "outside.wav"
    outside.write_bytes(fake_audio(1_000))
    with pytest.raises(TtsValidationError):
        ManualUploadProvider(settings, FakeAudioProcessor()).synthesize(request(outside))


def test_oversized_upload_is_refused_without_reading_it(tmp_path: Path) -> None:
    settings = make_settings(tmp_path, tts_max_upload_bytes=100)
    path = upload(settings, "big.wav", fake_audio(1_000) + b"0" * 200)
    audio = FakeAudioProcessor()
    with pytest.raises(TtsValidationError, match="large"):
        ManualUploadProvider(settings, audio).synthesize(request(path))
    assert audio.inspected == []


def test_unsupported_extension_is_refused(settings: Settings) -> None:
    path = upload(settings, "take.exe", fake_audio(1_000))
    with pytest.raises(TtsValidationError, match="extension"):
        ManualUploadProvider(settings, FakeAudioProcessor()).synthesize(request(path))


def test_undecodable_upload_is_terminal(settings: Settings) -> None:
    path = upload(settings, "junk.mp3", b"definitely not audio")
    with pytest.raises(InvalidAudioError):
        ManualUploadProvider(settings, FakeAudioProcessor()).synthesize(request(path))


def test_upload_is_never_modified_or_deleted(settings: Settings) -> None:
    path = upload(settings, "take1.wav", fake_audio(1_000))
    ManualUploadProvider(settings, FakeAudioProcessor()).synthesize(request(path))
    assert path.read_bytes() == fake_audio(1_000)


# ---- with the real media tools ---------------------------------------------------------------


@pytest.fixture
def real_audio() -> FfmpegAudioProcessor:
    ffmpeg = ffmpeg_binary()
    ffprobe = shutil.which("ffprobe")
    assert ffprobe is not None
    return FfmpegAudioProcessor(FfmpegTools(ffmpeg=ffmpeg, ffprobe=ffprobe))


def test_real_wav_upload_is_accepted(settings: Settings, real_audio: FfmpegAudioProcessor) -> None:
    path = make_wav(settings.data_root / "tts" / "uploads" / "take.wav", 2_000)
    result = ManualUploadProvider(settings, real_audio).synthesize(request(path))
    assert result.audio == path.read_bytes()
    assert abs(int(result.provider_meta["source_duration_ms"]) - 2_000) <= 60


def test_real_truncated_upload_is_terminal(
    settings: Settings, real_audio: FfmpegAudioProcessor
) -> None:
    good = make_wav(settings.data_root / "tts" / "uploads" / "take.wav", 3_000)
    cut = upload(settings, "cut.wav", good.read_bytes()[:20_000])
    with pytest.raises(InvalidAudioError):
        ManualUploadProvider(settings, real_audio).synthesize(request(cut))
