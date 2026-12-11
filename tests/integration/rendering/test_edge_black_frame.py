"""Real FFmpeg: a source whose first or last frames are black (some phone clips are) must not
put a black frame on the screen where a clip reads from the start, or up to the end, of the file.

Found by the K2 gate (video 2b, a hard cut at 14.6 s): a scene that starts at 0 gets no edge
guard (no neighbouring shot), so the clip's first frame was the file's black frame: one all-black
frame between two shots. `leading_black_ms` / `trailing_black_ms` measure how long a file opens /
ends on black and `scene_read_bounds(..., lead_black_ms=, tail_black_ms=)` keeps the readable
window clear of it; the nearest good frame is held for the missing span (length and place on the
timeline never change)."""

import re
import shutil
import subprocess
from pathlib import Path

import pytest
from tests.helpers.media_factory import ffmpeg_binary
from tests.helpers.planning import make_bounds
from tests.helpers.timelines import make_draft

from vian_studio.config import Settings
from vian_studio.rendering.edge_black import leading_black_ms, trailing_black_ms
from vian_studio.rendering.filtergraph import (
    ClipAsset,
    FilterGraphBuilder,
    RenderAssets,
    RenderQuality,
    scene_read_bounds,
)
from vian_studio.rendering.subtitles import find_font

FPS = 30
BLACK_RE = re.compile(r"black_start:(?P<start>[\d.]+)\s+black_end:(?P<end>[\d.]+)")


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    settings = Settings(_env_file=None, data_root=tmp_path / "data", render_fps=FPS)
    if find_font(settings) is None:
        pytest.skip("no system font with Vietnamese support")
    return settings


def source_with_black(path: Path, *, first: int = 0, last_from: int | None = None) -> Path:
    """8 s (240 frames) at 30 fps of the moving `testsrc2` pattern with a sine tone; the first
    `first` frames are painted black, and so are the frames `last_from`..238 (the very last
    frame, 239, stays picture, as in the clip that failed the K2 gate); none: a normal file."""
    vf = "format=yuv420p"
    if first:
        vf = f"drawbox=x=0:y=0:w=iw:h=ih:color=black:t=fill:enable='lt(n,{first})',{vf}"
    if last_from is not None:
        enable = f"between(n,{last_from},238)"
        vf = f"drawbox=x=0:y=0:w=iw:h=ih:color=black:t=fill:enable='{enable}',{vf}"
    subprocess.run(
        [
            ffmpeg_binary(), "-nostdin", "-hide_banner", "-loglevel", "error", "-y",
            "-f", "lavfi", "-i", "testsrc2=s=160x120:r=30:d=8",
            "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=44100:duration=8",
            "-vf", vf, "-c:v", "libx264", "-preset", "ultrafast", "-g", "30",
            "-c:a", "aac", "-b:a", "64k", str(path),
        ],
        check=True,
        capture_output=True,
        timeout=60,
    )  # fmt: skip
    return path


def black_segments(video: Path, *, min_s: float = 0.03) -> list[tuple[float, float]]:
    """Black segments of `video` as the (fixed) technical QC finds them."""
    result = subprocess.run(
        [
            ffmpeg_binary(), "-nostdin", "-hide_banner", "-i", str(video), "-an",
            "-vf", f"blackdetect=d={min_s}:pix_th=0.10:pic_th=0.90", "-f", "null", "-",
        ],
        capture_output=True,
        timeout=60,
        check=True,
    )  # fmt: skip
    text = result.stderr.decode("utf-8", "replace")
    return [(float(m["start"]), float(m["end"])) for m in BLACK_RE.finditer(text)]


@pytest.mark.parametrize(("frames", "expected_ms"), [(0, 0), (1, 33), (2, 66)])
def test_leading_black_ms_measures_how_long_the_file_opens_on_black(
    tmp_path: Path, frames: int, expected_ms: int
) -> None:
    source = source_with_black(tmp_path / "s.mp4", first=frames)
    assert leading_black_ms(ffmpeg_binary(), source) == expected_ms


@pytest.mark.parametrize(("last_from", "expected_ms"), [(None, 0), (235, 167), (237, 100)])
def test_trailing_black_ms_measures_how_long_the_file_ends_on_black(
    tmp_path: Path, last_from: int | None, expected_ms: int
) -> None:
    source = source_with_black(tmp_path / "s.mp4", last_from=last_from)
    assert trailing_black_ms(ffmpeg_binary(), source, 8_000) == expected_ms


def test_black_inside_the_file_is_not_an_edge_black(tmp_path: Path) -> None:
    source = source_with_black(tmp_path / "s.mp4", first=0)
    assert leading_black_ms(ffmpeg_binary(), source) == 0
    assert trailing_black_ms(ffmpeg_binary(), source, 8_000) == 0
    assert leading_black_ms(ffmpeg_binary(), tmp_path / "nope.mp4") == 0
    assert trailing_black_ms(ffmpeg_binary(), tmp_path / "nope.mp4", 8_000) == 0


def test_scene_read_bounds_keeps_clear_of_the_black_only_at_the_file_edges() -> None:
    assert scene_read_bounds(0, 6_000, 21_000, lead_black_ms=33) == (33, 5_933)
    assert scene_read_bounds(0, 6_000, 21_000) == (0, 5_933)  # unchanged without it
    assert scene_read_bounds(10_000, 16_000, 21_000, lead_black_ms=33) == (10_067, 15_933)
    # a scene that ends with the file stops before the black the file ends on
    assert scene_read_bounds(15_000, 21_000, 21_000, tail_black_ms=167) == (15_067, 20_833)
    assert scene_read_bounds(15_000, 21_000, 21_000) == (15_067, 21_000)
    # ... but one that ends before it is untouched
    assert scene_read_bounds(10_000, 16_000, 21_000, tail_black_ms=167) == (10_067, 15_933)


def render_clip(
    settings: Settings, source: Path, tmp_path: Path, name: str, *, start_ms: int, guard: bool
) -> Path:
    """The first clip (2 s, reading `start_ms`.. of `source`, 8 s long; scenes cover the whole
    file) rendered with the black of the file's edges kept out (`guard`) or not (as before the
    fix)."""
    bounds = make_bounds(7, start_ms=0, length_ms=8_000)
    draft = make_draft(bounds).model_copy(deep=True)
    first = draft.timeline.tracks.video[0]
    assert first.duration_ms == 2_000
    draft.timeline.tracks.video[0] = first.model_copy(
        update={"source_in_ms": start_ms, "source_out_ms": start_ms + 2_000}
    )
    lead = leading_black_ms(ffmpeg_binary(), source) if guard else 0
    tail = trailing_black_ms(ffmpeg_binary(), source, 8_000) if guard else 0
    clips: dict[str, ClipAsset] = {}
    for scene_id, scene in bounds.items():
        from_ms, until_ms = scene_read_bounds(scene.start_ms, scene.end_ms, 8_000, lead, tail)
        clips[scene_id] = ClipAsset(source, True, until_ms, from_ms)
    assets = RenderAssets(clips=clips, font=find_font(settings))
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


@pytest.mark.parametrize("frames", [1, 2])
def test_a_black_first_frame_of_the_source_is_not_on_screen(
    tmp_path: Path, settings: Settings, frames: int
) -> None:
    source = source_with_black(tmp_path / "black_first.mp4", first=frames)
    plain = render_clip(settings, source, tmp_path, "plain", start_ms=0, guard=False)
    assert black_segments(plain)[:1] == [(0.0, pytest.approx(frames / FPS, abs=0.01))]  # control

    guarded = render_clip(settings, source, tmp_path, "guarded", start_ms=0, guard=True)
    assert black_segments(guarded) == []


def test_black_last_frames_of_the_source_are_not_on_screen(
    tmp_path: Path, settings: Settings
) -> None:
    """The first clip reads 6000..8000 ms: to the end of the file (frames 235..238 black)."""
    source = source_with_black(tmp_path / "black_last.mp4", last_from=235)
    plain = render_clip(settings, source, tmp_path, "plain", start_ms=6_000, guard=False)
    control = black_segments(plain)
    assert control and control[0][0] == pytest.approx(1.833, abs=0.01)  # 7.833 s - 6 s

    guarded = render_clip(settings, source, tmp_path, "guarded", start_ms=6_000, guard=True)
    assert black_segments(guarded) == []
