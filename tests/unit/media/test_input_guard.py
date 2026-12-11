"""Every ffmpeg/ffprobe call reads local files only and only well-known media containers (m-5).

The commands are recorded from the real calls (the real tools still run), so a new call site that
forgets the guard fails here.
"""

import shutil
import subprocess
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from tests.fakes.tts import make_wav
from tests.helpers import media_factory
from tests.helpers.planning import make_bounds
from tests.helpers.timelines import make_draft

from vian_studio.config import Settings
from vian_studio.media.ffmpeg import (
    ALLOWED_INPUT_FORMATS,
    SAFE_INPUT_ARGS,
    FfmpegTools,
    build_proxy,
    extract_frame_png,
    resolve_tools,
)
from vian_studio.media.probe import InvalidMediaError, MediaProbe
from vian_studio.qc.technical import TechnicalQcService
from vian_studio.rendering.filtergraph import (
    ClipAsset,
    FilterGraphBuilder,
    MusicInput,
    RenderAssets,
    RenderQuality,
    VoiceoverAsset,
)
from vian_studio.rendering.subtitles import ApproxMeasure, TextLayouter
from vian_studio.speech.audio import FfmpegAudioProcessor


@pytest.fixture
def tools(tmp_path: Path) -> FfmpegTools:
    media_factory.ffmpeg_binary()
    return resolve_tools(Settings(_env_file=None, data_root=tmp_path))


@pytest.fixture
def recorded(monkeypatch: pytest.MonkeyPatch) -> list[list[str]]:
    calls: list[list[str]] = []
    real = subprocess.run

    def spy(args: Any, *a: Any, **kw: Any) -> Any:
        calls.append([str(part) for part in args])
        return real(args, *a, **kw)

    monkeypatch.setattr(subprocess, "run", spy)
    return calls


def input_groups(argv: list[str] | tuple[str, ...]) -> Iterator[list[str]]:
    """The options in front of each `-i` (not counting earlier inputs), lavfi inputs skipped."""
    start = 1
    for index, part in enumerate(argv):
        if part == "-i":
            group = list(argv[start:index])
            start = index + 2
            if "lavfi" not in group:
                yield group


def assert_guarded(argv: list[str] | tuple[str, ...]) -> None:
    tool = Path(argv[0]).stem
    if tool == "ffprobe":
        assert _has_guard(list(argv)), argv
        return
    groups = list(input_groups(argv))
    assert groups, argv
    for group in groups:
        assert _has_guard(group), (group, argv)


def _has_guard(options: list[str]) -> bool:
    flags = {options[i]: options[i + 1] for i in range(len(options) - 1)}
    return (
        flags.get("-protocol_whitelist") == "file"
        and flags.get("-format_whitelist") == ALLOWED_INPUT_FORMATS
    )


def test_the_guard_is_file_only_with_a_container_allow_list() -> None:
    assert SAFE_INPUT_ARGS[:2] == ("-protocol_whitelist", "file")
    formats = set(ALLOWED_INPUT_FORMATS.split(","))
    # what the app accepts: mp4/mov, mkv/webm, avi, and the audio containers
    assert {"mov", "mp4", "matroska", "webm", "avi", "mp3", "wav", "flac", "ogg", "aac"} <= formats
    # demuxers that read other files or the network by themselves
    assert not formats & {"concat", "hls", "dash", "sdp", "rtsp", "ffconcat", "image2", "lavfi"}


def test_probe_and_proxy_and_frame_calls_are_guarded(
    tools: FfmpegTools, tmp_path: Path, recorded: list[list[str]]
) -> None:
    clip = media_factory.two_scenes_with_audio(tmp_path / "a.mp4")
    silent = media_factory.no_audio(tmp_path / "silent.mp4")
    mkv = media_factory.long_audio(tmp_path / "long.mkv")
    recorded.clear()

    probe = MediaProbe(tools)
    probe.probe(clip)
    probe.probe(mkv)  # mkv has no stream duration: the packet scan runs too
    build_proxy(tools, clip, tmp_path / "p1.mp4", has_audio=True, duration_ms=None)
    build_proxy(tools, silent, tmp_path / "p2.mp4", has_audio=False, duration_ms=None)
    assert extract_frame_png(tools, clip, 500)

    assert len(recorded) >= 6
    for argv in recorded:
        assert_guarded(argv)


def test_audio_calls_are_guarded(
    tools: FfmpegTools, tmp_path: Path, recorded: list[list[str]]
) -> None:
    ffprobe = shutil.which("ffprobe")
    assert ffprobe is not None
    processor = FfmpegAudioProcessor(FfmpegTools(ffmpeg=tools.ffmpeg, ffprobe=ffprobe))
    source = make_wav(tmp_path / "a.wav", 1_000)
    recorded.clear()

    processor.inspect(source)
    processor.normalize(source, tmp_path / "out.mp3")

    assert {Path(argv[0]).stem for argv in recorded} == {"ffmpeg", "ffprobe"}
    for argv in recorded:
        assert_guarded(argv)


def test_technical_qc_calls_are_guarded(
    tools: FfmpegTools, tmp_path: Path, recorded: list[list[str]]
) -> None:
    video = media_factory.two_scenes_with_audio(tmp_path / "qc.mp4")
    plan = (
        ("hook", 2000),
        ("preparation", 3000),
        ("food", 3000),
        ("experience", 4000),
        ("interaction", 3000),
    )
    timeline = make_draft(make_bounds(5), plan=plan).timeline
    settings = Settings(_env_file=None, render_fps=30)
    service = TechnicalQcService(settings, tools, TextLayouter(ApproxMeasure()))
    recorded.clear()

    service.check(video, timeline)

    assert {Path(argv[0]).stem for argv in recorded} == {"ffmpeg", "ffprobe"}
    for argv in recorded:
        assert_guarded(argv)


def test_render_command_guards_every_file_input() -> None:
    bounds = make_bounds(7)
    draft = make_draft(bounds)
    assets = RenderAssets(
        clips={sid: ClipAsset(Path("C:/data/source.mp4"), True) for sid in bounds},
        voiceover=VoiceoverAsset(Path("vo.mp3"), 4000),
        music=MusicInput(Path("music.mp3"), 60_000),
        font=Path("C:/Windows/Fonts/arial.ttf"),
    )
    builder = FilterGraphBuilder(
        Settings(_env_file=None, render_fps=30), TextLayouter(ApproxMeasure())
    )
    plan = builder.build(
        draft, assets, quality=RenderQuality.REVIEW, ffmpeg="ffmpeg", output=Path("out.mp4")
    )

    groups = list(input_groups(plan.argv))
    assert len(groups) == plan.argv.count("-i") >= 9  # clips + voice-over + music
    for group in groups:
        assert _has_guard(group), group


def test_a_concat_script_is_not_treated_as_media(tools: FfmpegTools, tmp_path: Path) -> None:
    """ffconcat/m3u8 style scripts can make ffmpeg open other local files: refuse the demuxer."""
    clip = media_factory.two_scenes_with_audio(tmp_path / "a.mp4")
    script = tmp_path / "evil.mp4"  # hostile: a script posing as a video
    script.write_text(f"ffconcat version 1.0\nfile '{clip.name}'\n", encoding="utf-8")

    probe: Callable[[Path], Any] = MediaProbe(tools).probe
    assert probe(clip).has_audio
    with pytest.raises(InvalidMediaError):
        probe(script)
