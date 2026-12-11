"""Real FFmpeg draws placed plain text (G4): the hook turned -20 degrees by the layer path
(drawn on its box, `rotate`, overlaid at its centre) and the cta moved left of the middle, a 2 s
clip of the planned length, each where its placement puts it."""

import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest
from PIL import Image, ImageChops
from tests.helpers.media_factory import ffmpeg_binary
from tests.integration.rendering.test_text_look_ffmpeg import (
    BOUNDS,
    H,
    W,
    settings_for,
    two_seconds,
)
from tests.integration.rendering.test_transitions_render import FRAME_MS, gray_frame, render

from vian_studio.config import Settings
from vian_studio.media.ffmpeg import resolve_tools
from vian_studio.media.probe import MediaProbe
from vian_studio.planning.schemas import Placement
from vian_studio.rendering.filtergraph import (
    ClipAsset,
    FilterGraphBuilder,
    RenderAssets,
    RenderQuality,
)
from vian_studio.rendering.subtitles import find_font

TEXTS: list[dict[str, Any]] = [
    {
        "animation": "typewriter",  # turned: drawn as fade
        "start_ms": 0,
        "end_ms": 2_000,
        "placement": Placement(x=0.5, y=0.3, rotation=-20),
    },
    {
        "animation": "fade",
        "start_ms": 300,
        "end_ms": 2_000,
        "placement": Placement(x=0.42, y=0.6),
    },
]


def changed(a: bytes, b: bytes, rows: range, columns: range) -> list[tuple[int, int]]:
    """(x, y) of the 54x96 grey pixels that differ by more than 40 between `a` and `b`."""
    return [(x, y) for y in rows for x in columns if abs(a[y * W + x] - b[y * W + x]) > 40]


def test_a_turned_and_a_moved_plain_text_render_where_they_are_placed(
    tmp_path: Path, media_sources: list[Path]
) -> None:
    settings = settings_for(tmp_path, False)
    inputs = RenderAssets(
        clips={s: ClipAsset(media_sources[0], True) for s in BOUNDS}, font=find_font(settings)
    )
    output = tmp_path / "placed.mp4"
    plan = render(settings, two_seconds(TEXTS), inputs, tmp_path / "work", output)
    assert plan.expected_duration_ms == 2_000
    assert "rotate=a=-0.349066" in plan.filter_graph and "[tt0]" in plan.filter_graph
    assert any(w.startswith("text_animation_simplified: overlay 0") for w in plan.warnings)
    info = MediaProbe(resolve_tools(settings)).probe(output)
    assert abs(info.duration_ms - 2_000) <= FRAME_MS + 1

    bare = tmp_path / "bare.mp4"
    render(settings, two_seconds([]), inputs, tmp_path / "work_bare", bare)
    at = gray_frame(output, 1_200), gray_frame(bare, 1_200)
    hook, cta = plan.layouts
    # the hook: turned counter-clockwise, its left end lower than its right end
    top, bottom = hook.bounds[1] * H // 1920, -(-hook.bounds[3] * H // 1920)
    left_half = changed(*at, range(top, bottom), range(8, 22))
    right_half = changed(*at, range(top, bottom), range(32, 46))
    assert left_half and right_half
    mean_y = [sum(y for _, y in side) / len(side) for side in (left_half, right_half)]
    assert mean_y[0] > mean_y[1] + 2, mean_y
    # the cta: centred at 42 % of the width, so its right edge is well left of the frame's
    rows = range(cta.top * H // 1920 + 1, (cta.top + cta.height) * H // 1920)
    right_edge = (cta.left + cta.width) * W // 1080
    assert changed(*at, rows, range(cta.left * W // 1080 + 1, right_edge - 1))
    assert not changed(*at, rows, range(right_edge + 2, W))


# ---------------------------------------------------------------- G4fix: the box hugs the text
HOOK_TEXT = "Mâm cơm nghiêng nhẹ cho vui mắt"  # accents on the first line, none under the last


def _turned_box_padding(
    settings: Settings, tmp_path: Path, rotation: float, quality: RenderQuality
) -> tuple[int, int, int, int]:
    """Draw the turned layer of one hook with real FFmpeg, turn it back, and measure the black
    box and the white letters in it: (above, below, left, right) padding of the letters, px."""
    draft = two_seconds(
        [
            {
                "text": HOOK_TEXT,
                "animation": "none",
                "start_ms": 0,
                "end_ms": 2_000,
                "placement": Placement(x=0.5, y=0.3, rotation=rotation),
            }
        ]
    )
    font = find_font(settings)
    assets = RenderAssets(clips={s: ClipAsset(Path("in.mp4"), True) for s in BOUNDS}, font=font)
    plan = FilterGraphBuilder(settings).build(
        draft, assets, quality=quality, ffmpeg=ffmpeg_binary(), output=Path("out.mp4")
    )
    work = tmp_path / f"layer_{rotation:g}_{quality.name}"
    work.mkdir()
    for staged in plan.staged:
        if staged.text is not None:
            (work / staged.name).write_text(staged.text, encoding="utf-8", newline="\n")
        elif staged.copy_from is not None:
            shutil.copyfile(staged.copy_from, work / staged.name)
    layer = next(c for c in plan.filter_graph.split(";") if c.endswith("[tt0]"))
    layer = layer.split(",setpts=")[0]  # the picture itself, the first frame
    subprocess.run(
        [ffmpeg_binary(), "-nostdin", "-loglevel", "error", "-y", "-f", "lavfi", "-i", layer]
        + ["-frames:v", "1", "layer.png"],
        cwd=work,
        check=True,
        timeout=60,
    )
    upright = Image.open(work / "layer.png").convert("RGBA").rotate(rotation, Image.BICUBIC)
    alpha = upright.getchannel("A")
    box = alpha.point(lambda v: 255 if v > 40 else 0).getbbox()
    letters = ImageChops.darker(
        upright.getchannel("R").point(lambda v: 255 if v > 200 else 0),
        alpha.point(lambda v: 255 if v > 200 else 0),
    ).getbbox()
    assert box is not None and letters is not None
    return (
        letters[1] - box[1],
        box[3] - letters[3],
        letters[0] - box[0],
        box[2] - letters[2],
    )


@pytest.mark.parametrize("rotation", [-20.0, 20.0])
@pytest.mark.parametrize("quality", [RenderQuality.REVIEW, RenderQuality.PREVIEW])
def test_the_turned_box_hugs_the_text_the_same_above_and_below_left_and_right(
    tmp_path: Path, rotation: float, quality: RenderQuality
) -> None:
    """G4fix: the black box of a turned text, turned back, has the same padding over the first
    line as under the last (at most 4 px apart), the same on its left as on its right, and it is
    the drawtext box's 18 px (9 in the preview) plus what the font keeps free round its letters,
    not the layouter's loose line boxes (which left about twice that)."""
    settings = settings_for(tmp_path, False)
    scale = 1.0 if quality is RenderQuality.REVIEW else 0.5
    above, below, left, right = _turned_box_padding(settings, tmp_path, rotation, quality)
    assert abs(above - below) <= 4, (above, below)
    assert abs(left - right) <= 4, (left, right)
    assert 18 * scale - 2 <= min(above, below) <= 30 * scale, (above, below)
