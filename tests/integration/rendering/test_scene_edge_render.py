"""Real FFmpeg: a clip that runs to its scene's recorded end, or starts at its recorded start,
shows no frame of the neighbouring shot.

The scene bounds come from a 24 fps proxy, the source is 30 fps: here the real cut between two
shots sits 20 ms before the recorded end of the first scene, and 40 ms after the recorded start
of the second one. Without the guard one source frame of the other shot (solid red) lands in the
clip; with the bounds `scene_read_bounds` gives, none does and the length is unchanged."""

import shutil
import subprocess
from pathlib import Path

import pytest
from tests.helpers.media_factory import ffmpeg_binary
from tests.helpers.planning import make_bounds
from tests.helpers.timelines import make_draft

from vian_studio.config import Settings
from vian_studio.media.ffmpeg import resolve_tools
from vian_studio.media.probe import MediaProbe
from vian_studio.planning.schemas import SceneBounds, TimelineDraft
from vian_studio.rendering.filtergraph import (
    ClipAsset,
    FilterGraphBuilder,
    RenderAssets,
    RenderQuality,
    scene_read_bounds,
)
from vian_studio.rendering.subtitles import find_font

FPS = 30
FRAME_MS = 1000 / FPS
CUT_MS = 8_000  # the real cut in both sources
SIZE = (16, 28)


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    settings = Settings(_env_file=None, data_root=tmp_path / "data", render_fps=FPS)
    if find_font(settings) is None:
        pytest.skip("no system font with Vietnamese support")
    return settings


def two_shots(path: Path, *, red_first: bool) -> Path:
    """16 s at 30 fps: 8 s of the moving `testsrc2` pattern and 8 s of solid red, one cut at
    8.000 s (red first when `red_first`), with a sine tone."""
    pattern = "testsrc2=s=160x120:r=30:d=8"
    red = "color=c=0xFF0000:s=160x120:r=30:d=8"
    first, second = (red, pattern) if red_first else (pattern, red)
    subprocess.run(
        [
            ffmpeg_binary(), "-nostdin", "-hide_banner", "-loglevel", "error", "-y",
            "-f", "lavfi", "-i", first, "-f", "lavfi", "-i", second,
            "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=44100:duration=16",
            "-filter_complex", "[0:v][1:v]concat=n=2:v=1:a=0,format=yuv420p[v]",
            "-map", "[v]", "-map", "2:a", "-c:v", "libx264", "-preset", "ultrafast",
            "-g", "30", "-c:a", "aac", "-b:a", "64k", str(path),
        ],
        check=True,
        capture_output=True,
        timeout=60,
    )  # fmt: skip
    return path


def red_frames(video: Path, until_ms: int) -> list[int]:
    """Indexes of the frames of `video` (first `until_ms`) that are (nearly) all solid red."""
    result = subprocess.run(
        [
            ffmpeg_binary(), "-nostdin", "-loglevel", "error", "-i", str(video),
            "-t", f"{until_ms / 1000:.3f}", "-vf", f"scale={SIZE[0]}:{SIZE[1]}",
            "-pix_fmt", "rgb24", "-f", "rawvideo", "-",
        ],
        capture_output=True,
        timeout=60,
        check=True,
    )  # fmt: skip
    size = SIZE[0] * SIZE[1] * 3
    data = result.stdout
    assert len(data) % size == 0 and data
    found: list[int] = []
    for index in range(len(data) // size):
        frame = data[index * size : (index + 1) * size]
        pixels = [frame[i : i + 3] for i in range(0, size, 3)]
        red = sum(1 for r, g, b in pixels if r > 180 and g < 90 and b < 90)
        if red > 0.9 * len(pixels):
            found.append(index)
    return found


def edge_draft() -> tuple[TimelineDraft, dict[str, SceneBounds]]:
    """Clip 0 runs to the recorded end of scene 1 (real cut 20 ms earlier); clip 1 starts at the
    recorded start of scene 2 (real cut 40 ms later)."""
    bounds = make_bounds(7, start_ms=1_000, length_ms=6_000)
    bounds["scene-1"] = SceneBounds(1_000, CUT_MS + 20, "source-1")
    bounds["scene-2"] = SceneBounds(CUT_MS - 40, CUT_MS + 5_960, "source-2")
    draft = make_draft(bounds).model_copy(deep=True)
    first = draft.timeline.tracks.video[0]
    assert first.duration_ms == 2_000
    draft.timeline.tracks.video[0] = first.model_copy(
        update={"source_in_ms": CUT_MS + 20 - 2_000, "source_out_ms": CUT_MS + 20}
    )
    second = draft.timeline.tracks.video[1]
    assert second.source_in_ms == CUT_MS - 40
    return draft, bounds


def render(
    settings: Settings, draft: TimelineDraft, assets: RenderAssets, tmp_path: Path, name: str
) -> Path:
    plan = FilterGraphBuilder(settings).build(
        draft,
        assets,
        quality=RenderQuality.PREVIEW,
        ffmpeg=ffmpeg_binary(),
        output=tmp_path / f"{name}.mp4",
    )
    work = tmp_path / f"work_{name}"
    work.mkdir()
    for staged in plan.staged:
        if staged.text is not None:
            (work / staged.name).write_text(staged.text, encoding="utf-8", newline="\n")
        elif staged.data is not None:
            (work / staged.name).write_bytes(staged.data)
        elif staged.copy_from is not None:
            shutil.copyfile(staged.copy_from, work / staged.name)
    result = subprocess.run(plan.argv, cwd=work, capture_output=True, timeout=300)
    assert result.returncode == 0, result.stderr.decode("utf-8", "replace")[-2000:]
    return plan.output


def test_no_frame_of_the_neighbouring_shot_at_the_clip_edges(
    tmp_path: Path, settings: Settings
) -> None:
    after_pattern = two_shots(tmp_path / "pattern_then_red.mp4", red_first=False)
    after_red = two_shots(tmp_path / "red_then_pattern.mp4", red_first=True)
    draft, bounds = edge_draft()
    planned = draft.timeline.duration_ms
    window_ms = draft.timeline.tracks.video[0].duration_ms + 500  # clip 0 and the start of clip 1

    def assets(guard: bool) -> RenderAssets:
        clips: dict[str, ClipAsset] = {}
        for i, (scene_id, scene) in enumerate(bounds.items()):
            source = after_red if scene_id == "scene-2" else after_pattern
            if guard:
                from_ms, until_ms = scene_read_bounds(scene.start_ms, scene.end_ms, 16_000)
                clips[scene_id] = ClipAsset(source, i % 2 == 0, until_ms, from_ms)
            else:
                clips[scene_id] = ClipAsset(source, i % 2 == 0)
        return RenderAssets(clips=clips, font=find_font(settings))

    # control: the recorded bounds as they were let one red frame into each edge
    plain = render(settings, draft, assets(False), tmp_path, "plain")
    flash = red_frames(plain, window_ms)
    assert any(index < 60 for index in flash), flash  # the last frames of clip 0 (0-2 s)
    assert any(60 <= index < 75 for index in flash), flash  # the first frames of clip 1

    guarded = render(settings, draft, assets(True), tmp_path, "guarded")
    assert red_frames(guarded, window_ms) == []
    info = MediaProbe(resolve_tools(settings)).probe(guarded)
    assert info.video_duration_ms is not None
    assert abs(info.video_duration_ms - planned) <= FRAME_MS + 1
    assert info.audio_duration_ms is not None
    assert abs(info.audio_duration_ms - planned) <= FRAME_MS + 1
