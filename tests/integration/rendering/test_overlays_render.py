"""Real FFmpeg draws the code-made overlays (steam, glass tag, checklist): each keeps the planned
length (the same number of frames as the plain render of the same draft), changes nothing outside
its own region and outside its own time, and looks as planned in the frames."""

import subprocess
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from tests.helpers.media_factory import ffmpeg_binary
from tests.helpers.planning import dish_claims, make_bounds
from tests.helpers.timelines import make_effect_draft
from tests.integration.rendering.test_new_effects_render import SMALL, all_frames, gap
from tests.integration.rendering.test_transitions_render import render

from vian_studio.config import Settings
from vian_studio.planning.schemas import TimelineDraft
from vian_studio.rendering.collage import Rect
from vian_studio.rendering.filtergraph import ClipAsset, RenderAssets
from vian_studio.rendering.overlays import (
    GLASS_DELAY_MS,
    GLASS_LIFE_MS,
    ChecklistPlan,
    ChecklistRow,
    checklist_pixels,
    steam_rect,
)
from vian_studio.rendering.subtitles import find_font

FPS = 30
BOUNDS = make_bounds(12, start_ms=1_000, length_ms=6_000)


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    settings = Settings(
        _env_file=None, data_root=tmp_path / "data", render_fps=FPS, render_steam=True
    )
    if find_font(settings) is None:
        pytest.skip("no system font with Vietnamese support")
    return settings


def dark_source(path: Path) -> Path:
    """21 s of a flat dark grey picture with a quiet sine: vapour (white) shows on it plainly."""
    subprocess.run(
        [
            ffmpeg_binary(), "-nostdin", "-hide_banner", "-loglevel", "error", "-y",
            "-f", "lavfi", "-i", f"color=c=0x202020:s=540x960:r={FPS}:d=21",
            "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=44100:duration=21",
            "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-g", "30",
            "-c:a", "aac", "-b:a", "96k", str(path),
        ],
        check=True,
        capture_output=True,
        timeout=120,
    )  # fmt: skip
    return path


@pytest.fixture
def assets(tmp_path: Path, settings: Settings) -> RenderAssets:
    source = dark_source(tmp_path / "dark.mp4")
    return RenderAssets(
        clips={scene_id: ClipAsset(source, True) for scene_id in BOUNDS}, font=find_font(settings)
    )


def clip(raw: dict[str, Any], index: int) -> dict[str, Any]:
    result: dict[str, Any] = raw["timeline"]["tracks"]["video"][index]
    return result


def draft_with(video_format: str = "story", **clip_fields: Any) -> TimelineDraft:
    return make_effect_draft(
        BOUNDS, lambda raw: clip(raw, 1).update(**clip_fields), video_format=video_format
    )


def region(frame: np.ndarray, x: int, y: int, w: int, h: int) -> np.ndarray:
    """A reference-px rectangle of a small frame."""
    k = SMALL[0] / 1080
    return frame[round(y * k) : round((y + h) * k), round(x * k) : round((x + w) * k)]


# Story clip 1 lasts 4000 ms from 2000 ms: 30 fps -> frames 60..179; its steam starts at frame 63.
START, END = 60, 180


def test_steam_whitens_its_region_while_it_lives_and_nothing_else(
    tmp_path: Path, settings: Settings, assets: RenderAssets
) -> None:
    out, plain_out = tmp_path / "steam.mp4", tmp_path / "plain.mp4"
    render(settings, draft_with(steam=True), assets, tmp_path / "w1", out)
    render(settings, draft_with(), assets, tmp_path / "w2", plain_out)
    a, b = all_frames(out), all_frames(plain_out)
    assert len(a) == len(b)  # the planned length
    rect = steam_rect(None)
    for n in (START - 2, 61, END + 2, END + 20):  # before it starts, and after the clip
        assert gap(a[n], b[n]) < 0.5, n
    lit = [
        float(
            region(a[n], *rect.__dict__.values()).mean()
            - region(b[n], *rect.__dict__.values()).mean()
        )
        for n in range(START + 40, END - 20, 5)
    ]
    assert max(lit) > 2.0, lit  # the wisps are plainly there ...
    assert max(lit) < 90  # ... but it is vapour, not a white slab
    # outside the region (below the vapour) the picture is the plain one
    for n in (START + 60, START + 90):
        bottom = a[n][int(SMALL[1] * 0.62) :], b[n][int(SMALL[1] * 0.62) :]
        assert gap(*bottom) < 0.5
    # the vapour moves: two frames a quarter of a second apart differ inside the region
    same = (
        region(a[START + 60], *rect.__dict__.values()),
        region(a[START + 68], *rect.__dict__.values()),
    )
    assert gap(*same) > 0.5


def test_a_steam_over_a_focus_rises_above_it(
    tmp_path: Path, settings: Settings, assets: RenderAssets
) -> None:
    out, plain_out = tmp_path / "steam.mp4", tmp_path / "plain.mp4"
    focus = {"x": 0.25, "y": 0.7}
    render(
        settings,
        draft_with(steam=True, motion="zoom_in", focus=focus),
        assets,
        tmp_path / "w1",
        out,
    )
    render(settings, draft_with(motion="zoom_in", focus=focus), assets, tmp_path / "w2", plain_out)
    a, b = all_frames(out), all_frames(plain_out)
    rect = steam_rect((0.25, 0.7))
    inside = max(
        float(
            region(a[n], rect.x, rect.y, rect.w, rect.h).mean()
            - region(b[n], rect.x, rect.y, rect.w, rect.h).mean()
        )
        for n in range(START + 40, END - 20, 5)
    )
    far = max(
        float(region(a[n], 700, 1200, 300, 200).mean() - region(b[n], 700, 1200, 300, 200).mean())
        for n in range(START + 40, END - 20, 5)
    )
    assert inside > 2.0 and abs(far) < 0.5


# ---------------------------------------------------------------- glass tag
def pattern_source(path: Path) -> Path:
    """9 s of frame-wide noise at the preview size (edges everywhere: a blur shows)."""
    subprocess.run(
        [
            ffmpeg_binary(), "-nostdin", "-hide_banner", "-loglevel", "error", "-y",
            "-f", "lavfi",
            "-i",
            f"nullsrc=s=540x960:r={FPS}:d=9,format=gray,geq=lum='random(1)*255',format=yuv420p",
            "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=44100:duration=9",
            "-c:v", "libx264", "-preset", "ultrafast", "-crf", "30", "-pix_fmt", "yuv420p",
            "-g", "30", "-c:a", "aac", "-b:a", "96k", str(path),
        ],
        check=True,
        capture_output=True,
        timeout=120,
    )  # fmt: skip
    return path


def frame_at(video: Path, seconds: float) -> np.ndarray:
    """One grey frame of `video` at its own size: [row, column]."""
    done = subprocess.run(
        [
            ffmpeg_binary(), "-nostdin", "-loglevel", "error", "-ss", f"{seconds:.3f}",
            "-i", str(video), "-frames:v", "1", "-pix_fmt", "gray", "-f", "rawvideo", "-",
        ],
        check=True,
        capture_output=True,
        timeout=60,
    )  # fmt: skip
    return np.frombuffer(done.stdout, dtype=np.uint8).reshape(960, 540)


CLAIMS = dish_claims([("scene-2", "Cá kho tộ")])


def tagged(video_format: str = "story") -> TimelineDraft:
    return make_effect_draft(
        BOUNDS,
        lambda raw: clip(raw, 1).update(glass_tag=True),
        video_format=video_format,
        claims=list(CLAIMS),
    )


def plain_twin(video_format: str = "story") -> TimelineDraft:
    return make_effect_draft(
        BOUNDS, lambda raw: None, video_format=video_format, claims=list(CLAIMS)
    )


def box_of(plan: Any) -> tuple[int, int, int, int]:
    import re

    found = re.search(r"\[gs1\]crop=(\d+):(\d+):(\d+):(\d+),", plan.filter_graph)
    assert found, plan.filter_graph
    w, h, x, y = (int(g) for g in found.groups())
    return x, y, w, h


def test_a_glass_tag_frosts_its_box_with_the_name_on_it_and_leaves_the_rest_alone(
    tmp_path: Path, settings: Settings, assets: RenderAssets
) -> None:
    out, plain_out = tmp_path / "tag.mp4", tmp_path / "plain.mp4"
    plan = render(settings, tagged(), assets, tmp_path / "w1", out)
    render(settings, plain_twin(), assets, tmp_path / "w2", plain_out)
    a, b = all_frames(out), all_frames(plain_out)
    assert len(a) == len(b)  # the planned length
    on = (2000 + GLASS_DELAY_MS) / 1000
    off = on + GLASS_LIFE_MS / 1000
    for seconds in (on - 0.3, off + 0.3, off + 1.5):  # before it comes and after it has gone
        n = round(seconds * FPS)
        assert gap(a[n], b[n]) < 0.5, seconds
    x, y, w, h = box_of(plan)
    mid = (on + off) / 2
    tag, plain = frame_at(out, mid), frame_at(plain_out, mid)
    box = (slice(y, y + h), slice(x, x + w))
    assert tag[box].max() > 230 and plain[box].max() < 100  # the white name is on the glass
    margin = max(3, w // 16)  # a strip of the glass with no name on it: veil, no text
    strip = (slice(y + h // 3, y + 2 * h // 3), slice(x + 6, x + margin + 6))
    assert tag[strip].mean() > plain[strip].mean() + 8  # whitened
    # outside the box (a band under it and the whole bottom) the picture is the plain one
    assert gap(tag[y + h + 8 :], plain[y + h + 8 :]) < 0.5


def test_the_glass_is_blurred_where_the_picture_is_busy(tmp_path: Path, settings: Settings) -> None:
    source = pattern_source(tmp_path / "pattern.mp4")
    busy = RenderAssets(
        clips={scene_id: ClipAsset(source, True) for scene_id in BOUNDS}, font=find_font(settings)
    )
    out, plain_out = tmp_path / "tag.mp4", tmp_path / "plain.mp4"
    plan = render(settings, tagged(), busy, tmp_path / "w1", out)
    render(settings, plain_twin(), busy, tmp_path / "w2", plain_out)
    x, y, w, h = box_of(plan)
    mid = (2000 + GLASS_DELAY_MS + GLASS_LIFE_MS / 2) / 1000
    tag, plain = frame_at(out, mid), frame_at(plain_out, mid)
    strip = (slice(y + h // 3, y + 2 * h // 3), slice(x + 6, x + max(3, w // 16) + 6))

    def edges(picture: np.ndarray) -> float:
        patch = picture[strip].astype(int)
        return float(np.abs(np.diff(patch, axis=1)).mean() + np.abs(np.diff(patch, axis=0)).mean())

    assert edges(plain) > 20  # the noise is busy there ...
    assert edges(tag) < edges(plain) / 4  # ... and the glass is not


# ---------------------------------------------------------------- checklist
CHECK_CLAIMS = dish_claims(
    [("scene-2", "Cá kho tộ"), ("scene-4", "Thịt kho tàu"), ("scene-6", "Canh chua")]
)


def listed() -> TimelineDraft:
    """A story whose clips 1, 3 and 5 show three different verified dishes: they tick the lines
    1, 2 and 3 of the checklist when they start, at 2.4 s, 11.4 s and 20.4 s."""

    def edit(raw: dict[str, Any]) -> None:
        for index, line in ((1, 1), (3, 2), (5, 3)):
            clip(raw, index).update(tick=line)

    return make_effect_draft(BOUNDS, edit, video_format="story", claims=list(CHECK_CLAIMS))


def unlisted() -> TimelineDraft:
    return make_effect_draft(
        BOUNDS, lambda raw: None, video_format="story", claims=list(CHECK_CLAIMS)
    )


def rgb_at(video: Path, seconds: float) -> np.ndarray:
    done = subprocess.run(
        [
            ffmpeg_binary(), "-nostdin", "-loglevel", "error", "-ss", f"{seconds:.3f}",
            "-i", str(video), "-frames:v", "1", "-pix_fmt", "rgb24", "-f", "rawvideo", "-",
        ],
        check=True,
        capture_output=True,
        timeout=60,
    )  # fmt: skip
    return np.frombuffer(done.stdout, dtype=np.uint8).reshape(960, 540, 3)


def is_green(pixel: np.ndarray) -> bool:
    r, g, b = (int(v) for v in pixel)
    return g > r + 80 and g > b + 40


def test_the_checklist_ticks_each_line_when_its_dish_starts_and_leaves_the_rest_alone(
    tmp_path: Path, settings: Settings, assets: RenderAssets
) -> None:
    import re

    out, plain_out = tmp_path / "list.mp4", tmp_path / "plain.mp4"
    plan = render(settings, listed(), assets, tmp_path / "w1", out)
    render(settings, unlisted(), assets, tmp_path / "w2", plain_out)
    a, b = all_frames(out), all_frames(plain_out)
    assert len(a) == len(b)  # the planned length
    for seconds in (1.5, 26.5):  # before the list comes and after it has gone
        n = round(seconds * FPS)
        assert gap(a[n], b[n]) < 0.5, seconds
    found = re.search(r"\[chall\]overlay=x=(\d+):y=(\d+):", plan.filter_graph)
    assert found, plan.filter_graph
    x, y = int(found.group(1)), int(found.group(2))
    stub = ChecklistPlan(
        tuple(ChecklistRow(n, "x", 0) for n in range(3)), 52, Rect(x, y, 600, 238), 0, 1
    )
    pix = checklist_pixels(stub, 0.5)  # the preview scale: the pictures and the text share these
    pad, row, step = pix.pad, pix.row, pix.row + pix.gap

    def ticked(seconds: float) -> list[bool]:
        picture = rgb_at(out, seconds)
        return [is_green(picture[y + line * step + row // 2, x + pad + 3]) for line in range(3)]

    assert ticked(3.0) == [True, False, False]
    assert ticked(12.0) == [True, True, False]
    assert ticked(22.0) == [True, True, True]
    assert ticked(2.2) == [False, False, False]  # up, nothing ticked yet
    # an unticked name is near white on its dark pill: readable
    picture = rgb_at(out, 3.0)
    name = picture[y + step : y + step + row, x + pad + 40 : x + 240]
    assert name.max() > 200 and picture[y + step + row // 2, x + pad + 3].max() < 60
