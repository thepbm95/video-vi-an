from pathlib import Path

import pytest
from tests.fakes.tts import make_wav
from tests.helpers.media_factory import ffmpeg_binary, no_audio

from vian_studio.media.ffmpeg import FfmpegTools
from vian_studio.speech.audio import FfmpegAudioProcessor
from vian_studio.speech.protocols import InvalidAudioError


@pytest.fixture
def processor() -> FfmpegAudioProcessor:
    import shutil

    ffmpeg = ffmpeg_binary()
    ffprobe = shutil.which("ffprobe")
    assert ffprobe is not None
    return FfmpegAudioProcessor(FfmpegTools(ffmpeg=ffmpeg, ffprobe=ffprobe))


def test_inspect_reports_duration_codec_and_layout(
    processor: FfmpegAudioProcessor, tmp_path: Path
) -> None:
    info = processor.inspect(make_wav(tmp_path / "a.wav", 1_500))
    assert abs(info.duration_ms - 1_500) <= 60
    assert info.codec == "pcm_s16le"
    assert info.sample_rate == 24_000
    assert info.channels == 1


def test_normalize_writes_mono_mp3_and_leaves_the_source(
    processor: FfmpegAudioProcessor, tmp_path: Path
) -> None:
    source = make_wav(tmp_path / "a.wav", 2_000)
    target = tmp_path / "out" / "voice.mp3"
    info = processor.normalize(source, target)
    assert source.is_file() and target.is_file()
    assert info.codec == "mp3"
    assert info.channels == 1
    assert info.sample_rate == 44_100
    assert abs(info.duration_ms - 2_000) <= 150


def test_normalize_applies_speed(processor: FfmpegAudioProcessor, tmp_path: Path) -> None:
    source = make_wav(tmp_path / "a.wav", 2_000)
    info = processor.normalize(source, tmp_path / "fast.mp3", speed=2.0)
    assert abs(info.duration_ms - 1_000) <= 150


def test_normalize_strips_source_metadata(processor: FfmpegAudioProcessor, tmp_path: Path) -> None:
    source = make_wav(tmp_path / "a.wav", 1_000)
    target = tmp_path / "voice.mp3"
    processor.normalize(source, target)
    import subprocess

    out = subprocess.run(
        [processor.tools.ffprobe, "-v", "error", "-show_entries", "format_tags", str(target)],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    assert "title" not in out.lower() and "artist" not in out.lower()


def test_truncated_wav_is_invalid(processor: FfmpegAudioProcessor, tmp_path: Path) -> None:
    good = make_wav(tmp_path / "a.wav", 3_000)
    cut = tmp_path / "cut.wav"
    cut.write_bytes(good.read_bytes()[:30_000])
    with pytest.raises(InvalidAudioError):
        processor.inspect(cut)


def test_truncated_mp3_is_invalid(processor: FfmpegAudioProcessor, tmp_path: Path) -> None:
    mp3 = tmp_path / "a.mp3"
    processor.normalize(make_wav(tmp_path / "a.wav", 3_000), mp3)
    cut = tmp_path / "cut.mp3"
    cut.write_bytes(mp3.read_bytes()[: mp3.stat().st_size // 3])
    with pytest.raises(InvalidAudioError):
        processor.inspect(cut)


@pytest.mark.parametrize("content", [b"", b"RIFF", b"this is not audio" * 100])
def test_empty_or_garbage_is_invalid(
    processor: FfmpegAudioProcessor, tmp_path: Path, content: bytes
) -> None:
    path = tmp_path / "x.wav"
    path.write_bytes(content)
    with pytest.raises(InvalidAudioError):
        processor.inspect(path)


def test_missing_file_is_invalid(processor: FfmpegAudioProcessor, tmp_path: Path) -> None:
    with pytest.raises(InvalidAudioError):
        processor.inspect(tmp_path / "missing.wav")


def test_digital_silence_is_invalid(processor: FfmpegAudioProcessor, tmp_path: Path) -> None:
    silent = make_wav(tmp_path / "silent.wav", 1_000, amplitude=0.0)
    with pytest.raises(InvalidAudioError, match="silent"):
        processor.inspect(silent)


def test_a_file_without_an_audio_stream_is_invalid(
    processor: FfmpegAudioProcessor, tmp_path: Path
) -> None:
    video = no_audio(tmp_path / "v.mp4", seconds=1.0)
    with pytest.raises(InvalidAudioError):
        processor.inspect(video)


def test_too_short_clip_is_invalid(processor: FfmpegAudioProcessor, tmp_path: Path) -> None:
    with pytest.raises(InvalidAudioError, match="short"):
        processor.inspect(make_wav(tmp_path / "blip.wav", 50))


def test_failed_normalize_leaves_no_target(processor: FfmpegAudioProcessor, tmp_path: Path) -> None:
    bad = tmp_path / "bad.wav"
    bad.write_bytes(b"nope" * 50)
    target = tmp_path / "voice.mp3"
    with pytest.raises(InvalidAudioError):
        processor.normalize(bad, target)
    assert not target.exists()
    assert [p.name for p in tmp_path.iterdir() if p.suffix == ".mp3"] == []
