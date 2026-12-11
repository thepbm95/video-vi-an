"""Technical QC against real (tiny, synthetic) MP4 files made with FFmpeg lavfi sources."""

from pathlib import Path

import pytest
from tests.helpers.media_factory import _run, ffmpeg_binary
from tests.helpers.planning import make_bounds
from tests.helpers.timelines import make_draft

from vian_studio.config import Settings
from vian_studio.domain.enums import QcStatus
from vian_studio.media.ffmpeg import resolve_tools
from vian_studio.planning.schemas import Timeline
from vian_studio.qc.technical import (
    TechnicalQcReport,
    TechnicalQcService,
    VoiceoverExpectation,
)
from vian_studio.rendering.filtergraph import RenderQuality
from vian_studio.rendering.subtitles import ApproxMeasure, TextLayouter

SECONDS = 15
PLAN = (
    ("hook", 2000),
    ("preparation", 3000),
    ("food", 3000),
    ("experience", 4000),
    ("interaction", 3000),
)
VIDEO = ["-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-g", "60"]
AUDIO = ["-c:a", "aac", "-b:a", "96k", "-ar", "48000", "-ac", "2"]


@pytest.fixture(scope="module")
def timeline() -> Timeline:
    return make_draft(make_bounds(5), plan=PLAN).timeline


@pytest.fixture
def service() -> TechnicalQcService:
    ffmpeg_binary()
    settings = Settings(_env_file=None, render_fps=30)
    return TechnicalQcService(settings, resolve_tools(settings), TextLayouter(ApproxMeasure()))


def make_video(
    path: Path,
    *,
    size: str = "1080x1920",
    fps: int = 30,
    seconds: float = SECONDS,
    vf: str | None = None,
    video: list[str] | None = None,
    audio: str | None = "sine=frequency=330:sample_rate=48000",
    audio_args: list[str] | None = None,
    af: str | None = "volume=0.3",
) -> Path:
    args = ["-f", "lavfi", "-t", str(seconds), "-i", f"testsrc2=s={size}:r={fps}"]
    if audio is not None:
        args += ["-f", "lavfi", "-t", str(seconds), "-i", audio]
    if vf:
        args += ["-vf", vf]
    args += video or VIDEO
    if audio is None:
        args += ["-an"]
    else:
        if af:
            args += ["-af", af]
        args += audio_args or AUDIO
    args += [str(path)]
    _run(args)
    return path


@pytest.fixture(scope="module")
def clean_file(tmp_path_factory: pytest.TempPathFactory) -> Path:
    ffmpeg_binary()
    return make_video(tmp_path_factory.mktemp("qc") / "clean.mp4")


def codes(report: TechnicalQcReport) -> set[str]:
    return {finding.code for finding in report.errors}


def test_a_clean_fixture_passes(
    service: TechnicalQcService, timeline: Timeline, clean_file: Path
) -> None:
    report = service.check(clean_file, timeline)
    assert report.status is QcStatus.PASSED and report.passed, report.errors
    assert report.errors == ()
    assert report.metrics["width"] == 1080 and report.metrics["height"] == 1920
    assert report.metrics["video_codec"] == "h264" and report.metrics["audio_codec"] == "aac"
    assert report.metrics["pix_fmt"] == "yuv420p"
    assert abs(report.metrics["duration_ms"] - 15_000) < 300
    assert report.metrics["black_segments"] == []
    assert report.metrics["max_volume_db"] < -0.5
    assert report.to_json()["status"] == "passed"


def test_a_black_frame_burst_fails(
    service: TechnicalQcService, timeline: Timeline, tmp_path: Path
) -> None:
    path = make_video(
        tmp_path / "black.mp4",
        vf="drawbox=x=0:y=0:w=iw:h=ih:color=black:t=fill:enable='between(t,10,11.5)'",
    )
    report = service.check(path, timeline)
    assert report.status is QcStatus.FAILED
    assert "black_frames" in codes(report)
    finding = next(f for f in report.errors if f.code == "black_frames")
    assert finding.at_ms is not None and 9_500 <= finding.at_ms <= 10_500
    assert report.metrics["black_segments"]


@pytest.mark.parametrize("gain", ["volume=12.0", "volume=40.0"])
def test_clipped_audio_fails(
    service: TechnicalQcService, timeline: Timeline, tmp_path: Path, gain: str
) -> None:
    path = make_video(tmp_path / "clip.mp4", af=gain)  # peaks at 0 dBFS, hard clipped
    report = service.check(path, timeline)
    assert "audio_clipped" in codes(report)
    assert report.status is QcStatus.FAILED


def test_a_loud_limited_mix_with_many_samples_near_full_scale_is_not_clipping(
    service: TechnicalQcService, timeline: Timeline, tmp_path: Path
) -> None:
    # A sine peaking at -1 dBFS (about -0.8 dB after AAC): most peaks sit in volumedetect's
    # "0 dB" bin (within 1 dB of full scale) but nothing reaches it, like the -1 dBFS limiter.
    path = make_video(tmp_path / "loud.mp4", af="volume=10.08")
    report = service.check(path, timeline)
    assert report.metrics["near_full_scale_samples"] > 1000
    assert -1.2 < report.metrics["max_volume_db"] < -0.1
    assert "audio_clipped" not in codes(report), report.summary()


def test_missing_audio_fails(
    service: TechnicalQcService, timeline: Timeline, tmp_path: Path
) -> None:
    report = service.check(make_video(tmp_path / "mute.mp4", audio=None), timeline)
    assert "audio_missing" in codes(report)


def qc_with(**settings: object) -> TechnicalQcService:
    ffmpeg_binary()
    config = Settings(_env_file=None, render_fps=30, **settings)  # type: ignore[arg-type]
    return TechnicalQcService(config, resolve_tools(config), TextLayouter(ApproxMeasure()))


def test_a_silent_track_fails_when_the_render_should_have_sound(
    service: TechnicalQcService, timeline: Timeline, tmp_path: Path
) -> None:
    path = make_video(tmp_path / "silent.mp4", audio="anullsrc=r=48000:cl=stereo")
    assert "audio_silent" in codes(service.check(path, timeline))  # source audio is kept


def test_nothing_audible_is_an_error_unless_a_silent_export_was_asked_for(
    timeline: Timeline, tmp_path: Path
) -> None:
    quiet = timeline.model_copy(deep=True)
    quiet.tracks.audio.keep_source_audio = False
    quiet.tracks.audio.music_asset_id = None
    path = make_video(tmp_path / "silent.mp4", audio="anullsrc=r=48000:cl=stereo")

    assert "audio_silent" in codes(qc_with().check(path, quiet))
    explicit = qc_with(render_allow_silent=True).check(path, quiet)
    assert "audio_silent" not in codes(explicit)
    assert any(f.code == "audio_silent" for f in explicit.warnings)


def test_the_muting_policy_makes_a_silent_render_an_error_even_if_the_plan_keeps_audio(
    timeline: Timeline, tmp_path: Path
) -> None:
    path = make_video(tmp_path / "silent.mp4", audio="anullsrc=r=48000:cl=stereo")
    assert "audio_silent" in codes(qc_with(render_source_audio="mute").check(path, timeline))
    allowed = qc_with(render_source_audio="mute", render_allow_silent=True)
    assert "audio_silent" not in codes(allowed.check(path, timeline))


def test_a_muted_render_with_a_music_bed_or_voiceover_is_not_flagged(
    timeline: Timeline, clean_file: Path
) -> None:
    muted = qc_with(render_source_audio="mute", render_music_asset_id="house-track")
    report = muted.check(clean_file, timeline)
    assert report.passed, report.errors
    voice = VoiceoverExpectation(start_ms=1000, duration_ms=3000, max_duration_ms=4800)
    plain = qc_with(render_source_audio="mute").check(clean_file, timeline, voiceover=voice)
    assert not {"audio_missing", "audio_silent"} & codes(plain)


def test_a_file_without_an_audio_track_is_flagged_unless_a_silent_export_was_asked_for(
    timeline: Timeline, tmp_path: Path
) -> None:
    path = make_video(tmp_path / "mute.mp4", audio=None)
    assert "audio_missing" in codes(qc_with(render_source_audio="mute").check(path, timeline))
    assert "audio_missing" in codes(qc_with(render_music_asset_id="m").check(path, timeline))
    allowed = qc_with(render_source_audio="mute", render_allow_silent=True)
    assert "audio_missing" not in codes(allowed.check(path, timeline))


@pytest.mark.parametrize(
    ("kwargs", "expected"),
    [
        ({"size": "720x1280"}, "resolution"),
        ({"fps": 24}, "frame_rate"),
        ({"video": ["-c:v", "mpeg4"]}, "video_codec"),
        ({"video": [*VIDEO[:-2], "-pix_fmt", "yuv444p"]}, "pixel_format"),
        ({"audio_args": ["-c:a", "libmp3lame"]}, "audio_codec"),
        ({"seconds": 8}, "duration"),
    ],
)
def test_wrong_format_is_reported_with_a_code(
    service: TechnicalQcService,
    timeline: Timeline,
    tmp_path: Path,
    kwargs: dict[str, object],
    expected: str,
) -> None:
    path = make_video(tmp_path / "x.mp4", **kwargs)  # type: ignore[arg-type]
    assert expected in codes(service.check(path, timeline))


def test_the_preview_is_judged_by_the_preview_size(
    service: TechnicalQcService, timeline: Timeline, tmp_path: Path
) -> None:
    preview = make_video(tmp_path / "p.mp4", size="540x960")
    assert service.check(preview, timeline, quality=RenderQuality.PREVIEW).passed
    assert "resolution" in codes(service.check(preview, timeline, quality=RenderQuality.REVIEW))


def test_subtitle_overflow_fails(
    service: TechnicalQcService, timeline: Timeline, clean_file: Path
) -> None:
    overflowing = timeline.model_copy(deep=True)
    overflowing.tracks.text[1] = overflowing.tracks.text[1].model_copy(update={"text": "y" * 100})
    report = service.check(clean_file, overflowing)
    assert "text_overflow" in codes(report)

    late = timeline.model_copy(deep=True)
    late.tracks.text[1] = late.tracks.text[1].model_copy(update={"end_ms": 40_000})
    assert "text_overflow" in codes(service.check(clean_file, late))


def test_text_ending_at_the_planned_end_passes_when_transitions_shorten_the_video(
    service: TechnicalQcService, timeline: Timeline, tmp_path: Path
) -> None:
    """Dissolve/slide/zoom transitions overlap clips, so the rendered video is shorter than the
    planned timeline; the renderer clamps on-screen text to the rendered end. Text that ends at
    the planned end is therefore fine (owner's render of 2026-11-06 was refused for this)."""
    planned = timeline.duration_ms
    assert timeline.tracks.text[-1].end_ms <= planned
    shortened = make_video(tmp_path / "short.mp4", seconds=(planned - 900) / 1000)
    report = service.check(shortened, timeline, expected_duration_ms=planned - 900)
    assert "text_overflow" not in codes(report), report.errors

    late = timeline.model_copy(deep=True)
    late.tracks.text[1] = late.tracks.text[1].model_copy(update={"end_ms": planned + 5_000})
    assert "text_overflow" in codes(
        service.check(shortened, late, expected_duration_ms=planned - 900)
    )


def test_a_voiceover_that_would_be_cut_off_fails(
    service: TechnicalQcService, timeline: Timeline, clean_file: Path
) -> None:
    fits = VoiceoverExpectation(start_ms=1_000, duration_ms=4_000, max_duration_ms=4_500)
    assert service.check(clean_file, timeline, voiceover=fits).passed

    cut = VoiceoverExpectation(start_ms=13_000, duration_ms=4_000, max_duration_ms=4_500)
    assert "tts_cut_off" in codes(service.check(clean_file, timeline, voiceover=cut))

    long = VoiceoverExpectation(start_ms=1_000, duration_ms=5_000, max_duration_ms=4_500)
    assert "tts_too_long" in codes(service.check(clean_file, timeline, voiceover=long))


def test_a_voiceover_must_end_with_the_script_not_the_end_card(
    service: TechnicalQcService, timeline: Timeline, clean_file: Path
) -> None:
    """The end card follows the script: a voice-over that runs into the card is cut off."""
    voice = VoiceoverExpectation(start_ms=9_000, duration_ms=4_000, max_duration_ms=4_500)
    assert "tts_cut_off" not in codes(service.check(clean_file, timeline, voiceover=voice))
    with_card = service.check(clean_file, timeline, voiceover=voice, end_card_ms=2_500)
    assert "tts_cut_off" in codes(with_card)  # 9 s + 4 s > 15 s - 2.5 s


def test_an_unplayable_file_fails_without_raising(
    service: TechnicalQcService, timeline: Timeline, tmp_path: Path
) -> None:
    garbage = tmp_path / "garbage.mp4"
    garbage.write_bytes(b"\x00\x00\x00\x18ftypmp42" + bytes(range(200)))
    report = service.check(garbage, timeline)
    assert codes(report) == {"unplayable"}
    missing = service.check(tmp_path / "nope.mp4", timeline)
    assert codes(missing) == {"unplayable"}


def test_the_expected_duration_follows_the_plan(
    service: TechnicalQcService, timeline: Timeline, clean_file: Path
) -> None:
    assert service.check(clean_file, timeline, expected_duration_ms=15_000).passed
    report = service.check(clean_file, timeline, expected_duration_ms=13_000)
    assert "duration_mismatch" in codes(report)
