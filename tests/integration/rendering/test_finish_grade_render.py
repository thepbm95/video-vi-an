"""Real FFmpeg renders with the finish grade on (`render_finish_grade`): the graph builds, every
layout renders to the planned size and length, the grade does not change the number of frames, the
white of a photo border stays white, and a bright highlight ends below the clip level."""

from pathlib import Path
from typing import Any

import pytest
from tests.helpers.media_factory import ffmpeg_binary, flat
from tests.helpers.timelines import make_effect_draft
from tests.integration.rendering.test_pip_polaroid_render import (
    BOUNDS,
    COLOURS,
    FPS,
    MIDDLE,
    OTHER,
    frame,
    is_red,
    is_white,
    pip_edit,
    pixel,
    polaroid_edit,
    run,
)
from tests.unit.rendering.test_collage_layouts import (
    BOUNDS as GRID_BOUNDS,
)
from tests.unit.rendering.test_collage_layouts import (
    grid4_timeline,
    side2_timeline,
    split2_timeline,
    split3_timeline,
)

from vian_studio.config import Settings
from vian_studio.rendering.filtergraph import ClipAsset, RenderAssets
from vian_studio.rendering.subtitles import find_font


def make_settings(tmp_path: Path, grade: bool) -> Settings:
    settings = Settings(
        _env_file=None, data_root=tmp_path / "data", render_fps=FPS, render_finish_grade=grade
    )
    if find_font(settings) is None:
        pytest.skip("no system font with Vietnamese support")
    return settings


def sources(root: Path, colours: dict[str, str]) -> dict[str, Path]:
    ffmpeg_binary()
    return {
        scene: flat(root / f"{scene}.mp4", colours.get(scene, OTHER), seconds=21.0)
        for scene in BOUNDS
    }


def assets(paths: dict[str, Path], settings: Settings) -> RenderAssets:
    return RenderAssets(
        clips={scene: ClipAsset(path, False) for scene, path in paths.items()},
        font=find_font(settings),
    )


def mean_luma(shot: bytes, x: int, y: int) -> float:
    r, g, b = pixel(shot, x, y)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def test_a_white_highlight_ends_below_the_clip_level_and_the_length_is_unchanged(
    tmp_path: Path,
) -> None:
    paths = sources(tmp_path, {scene: "0xFAFAFA" for scene in BOUNDS})
    draft = make_effect_draft(BOUNDS, lambda raw: None, video_format="story")
    outputs = {}
    for grade in (False, True):
        settings = make_settings(tmp_path, grade)
        outputs[grade] = run(tmp_path, f"white_{grade}", settings, draft, assets(paths, settings))
    plain, graded = frame(outputs[False], MIDDLE), frame(outputs[True], MIDDLE)
    assert mean_luma(plain, 270, 700) > 240  # the plain picture is near white
    assert mean_luma(graded, 270, 700) < mean_luma(plain, 270, 700) - 8  # the shoulder rolls it off
    assert mean_luma(graded, 270, 700) > 200  # but it stays a light picture, not grey


def test_a_pip_clip_renders_graded_and_the_inset_border_stays_white(tmp_path: Path) -> None:
    paths = sources(tmp_path, COLOURS)
    settings = make_settings(tmp_path, True)
    draft = make_effect_draft(BOUNDS, pip_edit, video_format="story")
    output = run(tmp_path, "pip_graded", settings, draft, assets(paths, settings))  # size, length
    shot = frame(output, MIDDLE)
    assert is_white(pixel(shot, 281, 270)) and is_white(pixel(shot, 478, 270))  # the border
    assert is_red(pixel(shot, 100, 700))  # the main scene, graded but still red


@pytest.mark.parametrize("count", [2, 3])
def test_a_polaroid_clip_renders_graded_with_the_planned_length(tmp_path: Path, count: int) -> None:
    paths = sources(tmp_path, COLOURS)
    settings = make_settings(tmp_path, True)
    draft = make_effect_draft(BOUNDS, polaroid_edit(count), video_format="story")
    run(tmp_path, f"polaroid_{count}", settings, draft, assets(paths, settings))


@pytest.mark.parametrize("make", [split2_timeline, split3_timeline, side2_timeline, grid4_timeline])
def test_a_split_side_and_grid_clip_render_graded_with_the_planned_length(
    tmp_path: Path, make: Any
) -> None:
    paths = {
        scene: flat(tmp_path / f"{scene}.mp4", "0x808060", seconds=21.0) for scene in GRID_BOUNDS
    }
    settings = make_settings(tmp_path, True)
    run(tmp_path, make.__name__, settings, make(), assets(paths, settings))
