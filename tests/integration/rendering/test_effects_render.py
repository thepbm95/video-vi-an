"""Real FFmpeg draws every effect (spec 2026-11-07): the command runs, the file lasts as planned,
and the picture changes where the effect says (compared with the same render without it)."""

import statistics
import subprocess
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from tests.helpers.media_factory import ffmpeg_binary
from tests.helpers.planning import dish_claims, make_bounds
from tests.helpers.timelines import make_effect_draft
from tests.integration.rendering.test_transitions_render import FRAME_MS, gray_frame, render

from vian_studio.config import Settings
from vian_studio.media.ffmpeg import resolve_tools
from vian_studio.media.probe import MediaProbe
from vian_studio.planning.effects import END_CARD_MS
from vian_studio.planning.formats import FORMATS
from vian_studio.planning.schemas import TimelineDraft
from vian_studio.qc.technical import TechnicalQcService
from vian_studio.rendering.end_card import EndCardContent
from vian_studio.rendering.filtergraph import (
    ZOOM_GAIN,
    ClipAsset,
    FilterGraphBuilder,
    RenderAssets,
    RenderQuality,
    profile_for,
)
from vian_studio.rendering.subtitles import find_font

FPS = 30
BOUNDS = make_bounds(12, start_ms=1_000, length_ms=6_000)
W, H = 54, 96  # gray_frame size


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    settings = Settings(_env_file=None, data_root=tmp_path / "data", render_fps=FPS)
    if find_font(settings) is None:
        pytest.skip("no system font with Vietnamese support")
    return settings


def assets(media_sources: list[Path], settings: Settings, **kwargs: Any) -> RenderAssets:
    return RenderAssets(
        clips={
            scene_id: ClipAsset(media_sources[i % len(media_sources)], i % 3 == 0)
            for i, scene_id in enumerate(BOUNDS)
        },
        font=find_font(settings),
        **kwargs,
    )


def run(
    tmp_path: Path, name: str, settings: Settings, draft: TimelineDraft, inputs: RenderAssets
) -> Path:
    """Render `draft` (preview size) and check the file lasts exactly as planned."""
    output = tmp_path / f"{name}.mp4"
    plan = render(settings, draft, inputs, tmp_path / f"work_{name}", output)
    info = MediaProbe(resolve_tools(settings)).probe(output)
    assert abs(info.duration_ms - plan.expected_duration_ms) <= FRAME_MS + 1, name
    return output


def difference(a: bytes, b: bytes, top: float = 0.0, bottom: float = 1.0) -> float:
    """Mean absolute grey difference of two frames between `top` and `bottom` (0-1 of height)."""
    lo, hi = int(top * H) * W, int(bottom * H) * W
    return sum(abs(x - y) for x, y in zip(a[lo:hi], b[lo:hi], strict=True)) / (hi - lo)


def text(raw: dict[str, Any], index: int) -> dict[str, Any]:
    result: dict[str, Any] = raw["timeline"]["tracks"]["text"][index]
    return result


def test_pop_and_fade_change_only_the_first_frames_of_their_text(
    tmp_path: Path, media_sources: list[Path], settings: Settings
) -> None:
    def edit(raw: dict[str, Any]) -> None:
        text(raw, 0)["animation"] = "pop"
        text(raw, 1)["animation"] = "fade"

    inputs = assets(media_sources, settings)
    fx = run(tmp_path, "fx", settings, make_effect_draft(BOUNDS, edit), inputs)
    base = run(tmp_path, "base", settings, make_effect_draft(BOUNDS, lambda raw: None), inputs)
    early = difference(gray_frame(fx, 34), gray_frame(base, 34), 0.1, 0.4)
    late = difference(gray_frame(fx, 1_000), gray_frame(base, 1_000), 0.1, 0.4)
    assert early > late + 1, (early, late)


def test_typewriter_reveals_words_and_highlight_recolours_them(
    tmp_path: Path, media_sources: list[Path], settings: Settings
) -> None:
    def edit(raw: dict[str, Any]) -> None:
        text(raw, 0)["animation"] = "typewriter"
        text(raw, 1).update(animation="highlight", highlight_text="món nào")

    effects = make_effect_draft(BOUNDS, edit, video_format="kitchen")
    plain = make_effect_draft(BOUNDS, lambda raw: None, video_format="kitchen")
    inputs = assets(media_sources, settings)
    fx = run(tmp_path, "fx", settings, effects, inputs)
    base = run(tmp_path, "base", settings, plain, inputs)
    early = difference(gray_frame(fx, 100), gray_frame(base, 100), 0.1, 0.4)
    late = difference(gray_frame(fx, 1_500), gray_frame(base, 1_500), 0.1, 0.4)
    assert early > late + 1, (early, late)
    cta = effects.timeline.tracks.text[1]
    at = (cta.start_ms + cta.end_ms) // 2
    assert difference(gray_frame(fx, at), gray_frame(base, at), 0.55, 0.8) > 0.5


def clip(raw: dict[str, Any], index: int) -> dict[str, Any]:
    result: dict[str, Any] = raw["timeline"]["tracks"]["video"][index]
    return result


def mean(frame: bytes, rows: range, cols: range) -> float:
    values = [frame[r * W + c] for r in rows for c in cols]
    return sum(values) / len(values)


def test_zoom_in_starts_like_the_plain_clip_and_ends_closer(
    tmp_path: Path, media_sources: list[Path], settings: Settings
) -> None:
    effects = make_effect_draft(BOUNDS, lambda raw: clip(raw, 1).update(motion="zoom_in"))
    plain = make_effect_draft(BOUNDS, lambda raw: None)
    inputs = assets(media_sources, settings)
    fx = run(tmp_path, "fx", settings, effects, inputs)
    base = run(tmp_path, "base", settings, plain, inputs)
    second = effects.timeline.tracks.video[1]
    start = second.timeline_in_ms + 17  # first frame of the clip: zoom 1.0
    end = second.timeline_in_ms + second.duration_ms - 50  # last frames: zoom ~1.1
    at_start = difference(gray_frame(fx, start), gray_frame(base, start), 0.45, 0.6)
    at_end = difference(gray_frame(fx, end), gray_frame(base, end), 0.45, 0.6)
    assert at_end > at_start + 1, (at_start, at_end)


def test_a_zoom_aimed_at_a_corner_ends_on_another_picture_than_the_centred_zoom(
    tmp_path: Path, media_sources: list[Path], settings: Settings
) -> None:
    """Real FFmpeg accepts the clamped-centre corner expressions (`clip()` inside `perspective`
    with `eval=frame`): same size and length as planned, the first frame is practically the same
    picture as the centred zoom, and the last frames show a different part of the scene than the
    centred zoom."""
    aimed = make_effect_draft(
        BOUNDS,
        lambda raw: clip(raw, 1).update(motion="zoom_in", focus={"x": 0.2, "y": 0.2}),
    )
    centred = make_effect_draft(BOUNDS, lambda raw: clip(raw, 1).update(motion="zoom_in"))
    inputs = assets(media_sources, settings)
    fx = run(tmp_path, "aimed", settings, aimed, inputs)
    base = run(tmp_path, "centred", settings, centred, inputs)
    second = aimed.timeline.tracks.video[1]
    start = second.timeline_in_ms + 17
    end = second.timeline_in_ms + second.duration_ms - 50
    start_gap = difference(gray_frame(fx, start), gray_frame(base, start), 0.45, 0.6)
    end_gap = difference(gray_frame(fx, end), gray_frame(base, end))
    # the focused zoom gains 0.3 (FOCUS_ZOOM_GAIN): its first frame is a sub-pixel off centre
    assert start_gap < 2
    assert end_gap > 1
    assert end_gap > 4 * start_gap


DOT = (270, 480)  # a blurred bright dot on a flat frame (1080x1920), a quarter in from the corner
WINDOW = (120, 330, 300, 300)  # x, y, w, h: the dot stays inside it at 100-110 %


def dot_track(
    tmp_path: Path, settings: Settings, motion: str, video_format: str, pillar: str
) -> Any:
    """The dot's centre (sub-pixel, intensity weighted) in every frame of clip 1, as drawn by
    the builder's own filters for that clip at full size (1080x1920), uncompressed."""
    from PIL import Image, ImageDraw, ImageFilter

    still = Image.new("L", (1080, 1920), 30)
    x, y = DOT
    ImageDraw.Draw(still).ellipse((x - 12, y - 12, x + 12, y + 12), fill=230)
    source = tmp_path / "dot.png"
    still.filter(ImageFilter.GaussianBlur(4)).convert("RGB").save(source)

    draft = make_effect_draft(
        BOUNDS,
        lambda raw: clip(raw, 1).update(motion=motion),
        video_format=video_format,
        pillar=pillar,
    )
    plan = FilterGraphBuilder(settings).build(
        draft, assets([source], settings), quality=RenderQuality.REVIEW, ffmpeg="ffmpeg"
    )
    chain = next(c for c in plan.filter_graph.split(";") if c.endswith("[v1]"))
    assert chain.startswith("[1:v:0]")
    length = draft.timeline.tracks.video[1].duration_ms
    wx, wy, ww, wh = WINDOW
    graph = f"[0:v:0]{chain[len('[1:v:0]') : -len('[v1]')]},format=gray,crop={ww}:{wh}:{wx}:{wy}[o]"
    result = subprocess.run(
        [
            ffmpeg_binary(), "-nostdin", "-loglevel", "error",
            "-loop", "1", "-framerate", str(FPS), "-t", f"{length / 1000 + 2:.3f}",
            "-i", str(source), "-filter_complex", graph, "-map", "[o]",
            "-f", "rawvideo", "-pix_fmt", "gray", "-",
        ],
        capture_output=True,
        timeout=300,
    )  # fmt: skip
    assert result.returncode == 0, result.stderr.decode("utf-8", "replace")[-2000:]
    frames = np.frombuffer(result.stdout, np.uint8).reshape(-1, wh, ww).astype(float) - 30
    frames[frames < 0] = 0
    rows, cols = np.mgrid[wy : wy + wh, wx : wx + ww]
    weight = frames.sum(axis=(1, 2))
    centres = np.stack(
        [(frames * cols).sum(axis=(1, 2)) / weight, (frames * rows).sum(axis=(1, 2)) / weight],
        axis=1,
    )
    assert len(centres) == round(length * FPS / 1000)
    return centres


@pytest.mark.parametrize(
    ("motion", "video_format", "pillar", "towards"),
    [("zoom_in", "story", "food_craving", -1), ("zoom_out", "space", "brand_story", 1)],
)
def test_zooms_move_smoothly_without_pixel_steps(
    tmp_path: Path, settings: Settings, motion: str, video_format: str, pillar: str, towards: int
) -> None:
    """A zoom moves every point at an even pace. Snapping the crop to whole (chroma) pixels made
    the dot jump back and forth by up to ~2 px from frame to frame (measured 2026-11-07: max
    frame-to-frame change of speed 2.42 px with the old `zoompan`, 0.05 px now)."""
    centres = dot_track(tmp_path, settings, motion, video_format, pillar)
    speed = np.diff(centres, axis=0)
    jerk = np.abs(np.diff(speed, axis=0)).max()
    assert jerk < 0.3, jerk
    # it moves the whole way (ZOOM_GAIN of the dot's distance from the centre), never backwards
    travel = (centres[-1] - centres[0]) * towards
    distance = np.array([540 - DOT[0], 960 - DOT[1]])
    assert np.all(np.abs(travel - ZOOM_GAIN * distance) < 1.5), travel
    assert np.all(speed * towards >= -0.05)


def test_spotlight_darkens_the_corners_but_not_the_focus(
    tmp_path: Path, media_sources: list[Path], settings: Settings
) -> None:
    effects = make_effect_draft(
        BOUNDS, lambda raw: clip(raw, 1).update(motion="spotlight"), video_format="slow_closeup"
    )
    plain = make_effect_draft(BOUNDS, lambda raw: None, video_format="slow_closeup")
    inputs = assets(media_sources, settings)
    fx = run(tmp_path, "fx", settings, effects, inputs)
    base = run(tmp_path, "base", settings, plain, inputs)
    second = effects.timeline.tracks.video[1]
    at = second.timeline_in_ms + second.duration_ms // 2
    lit, dark = gray_frame(fx, at), gray_frame(base, at)
    corner = (range(H - 12, H), range(0, 8))  # bottom-left: no text there
    assert mean(lit, *corner) < mean(dark, *corner) - 3
    centre = (range(H // 2 - 4, H // 2 + 4), range(W // 2 - 4, W // 2 + 4))
    assert abs(mean(lit, *centre) - mean(dark, *centre)) < 8


def panel(raw: dict[str, Any], index: int, scene: str, label: str | None = None) -> dict[str, Any]:
    video = clip(raw, index)
    length = video["source_out_ms"] - video["source_in_ms"]
    start = BOUNDS[scene].start_ms
    item: dict[str, Any] = {
        "scene_id": scene,
        "source_in_ms": start,
        "source_out_ms": start + length,
    }
    if label is not None:
        item["label"] = label
    return item


IDS = list(BOUNDS)
TOP3_CLAIMS = dish_claims([(IDS[1], "Cá kho tộ"), (IDS[3], "Thịt kho tàu"), (IDS[5], "Canh chua")])


def test_split3_shows_three_scenes_with_their_labels(
    tmp_path: Path, media_sources: list[Path], settings: Settings
) -> None:
    def edit(raw: dict[str, Any]) -> None:
        clip(raw, 6).update(
            layout="split3",
            label="Món 1",
            panels=[panel(raw, 6, IDS[10], "Món 2"), panel(raw, 6, IDS[11], "Món 3")],
        )

    effects = make_effect_draft(BOUNDS, edit, video_format="top3", claims=TOP3_CLAIMS)
    plain = make_effect_draft(BOUNDS, lambda raw: None, video_format="top3", claims=TOP3_CLAIMS)
    inputs = assets(media_sources, settings)
    fx = run(tmp_path, "fx", settings, effects, inputs)
    base = run(tmp_path, "base", settings, plain, inputs)
    last = effects.timeline.tracks.video[6]
    at = last.timeline_in_ms + last.duration_ms // 2
    split, whole = gray_frame(fx, at), gray_frame(base, at)
    assert difference(split, whole, 0.0, 0.33) > 1  # the top third is the clip, squeezed
    assert difference(split, whole, 0.34, 0.66) > 1  # the middle third is another scene
    assert difference(split, whole, 0.67, 1.0) > 1


def test_a_split3_clip_between_soft_transitions_keeps_the_planned_length(
    tmp_path: Path, media_sources: list[Path], settings: Settings
) -> None:
    """The outgoing clip is longer by the overlap: its panels hold their last frame for it."""

    def edit(raw: dict[str, Any]) -> None:
        clip(raw, 2)["transition_out"] = "zoom"
        clip(raw, 3).update(
            layout="split3",
            transition_out="slide",
            panels=[panel(raw, 3, IDS[10]), panel(raw, 3, IDS[11])],
        )

    draft = make_effect_draft(BOUNDS, edit, video_format="top3", claims=TOP3_CLAIMS)
    run(tmp_path, "fx", settings, draft, assets(media_sources, settings))  # checks the length


def write_map(path: Path) -> Path:
    from PIL import Image, ImageDraw

    image = Image.new("RGB", (400, 300), (255, 255, 255))
    ImageDraw.Draw(image).rectangle((50, 50, 350, 250), fill=(200, 30, 30))
    image.save(path, format="PNG")
    return path


def test_pop_zoom_split3_and_end_card_render_together(
    tmp_path: Path, media_sources: list[Path], settings: Settings
) -> None:
    """Spec "Kiểm tra": pop + zoom_in + split3 + end card -> the right length, and the card
    frame carries text (it differs from a flat background)."""

    def edit(raw: dict[str, Any]) -> None:
        text(raw, 0)["animation"] = "pop"
        clip(raw, 1)["motion"] = "zoom_in"
        clip(raw, 6).update(
            layout="split3",
            label="Món 1",
            panels=[panel(raw, 6, IDS[10], "Món 2"), panel(raw, 6, IDS[11], "Món 3")],
        )
        raw["timeline"]["end_card"] = True

    draft = make_effect_draft(BOUNDS, edit, video_format="top3", claims=TOP3_CLAIMS)
    content = EndCardContent(
        name="Nhà hàng Vị An",
        branches=(("Cơ sở 1", "12 Phố Huế, Hà Nội"),),
        hotline="0912 345 678",
        invite="Ghé Vị An nhé!",
        map_path=write_map(tmp_path / "map.png"),
    )
    output = run(
        tmp_path, "all", settings, draft, assets(media_sources, settings, end_card=content)
    )
    body = draft.timeline.duration_ms
    info = MediaProbe(resolve_tools(settings)).probe(output)
    assert abs(info.duration_ms - (body + END_CARD_MS)) <= FRAME_MS + 1
    card = gray_frame(output, body + END_CARD_MS // 2)
    assert statistics.pstdev(card) > 8  # name, details and map on the dark card

    qc = TechnicalQcService(settings, resolve_tools(settings))
    report = qc.check(
        output,
        draft.timeline,
        quality=RenderQuality.PREVIEW,
        expected_duration_ms=body + END_CARD_MS,
        end_card_ms=END_CARD_MS,
    )
    codes = {finding.code for finding in report.findings}
    assert not codes & {"duration", "duration_mismatch", "black_frames", "text_overflow"}, codes
    stricter = qc.check(
        output,
        draft.timeline,
        quality=RenderQuality.PREVIEW,
        expected_duration_ms=body + END_CARD_MS,
        end_card_ms=END_CARD_MS + 5_000,
    )
    assert "duration" in {finding.code for finding in stricter.errors}  # window = file - card


@pytest.mark.parametrize(
    ("motion", "video_format", "pillar"),
    [
        ("pan_left", "story", "food_craving"),
        ("pan_right", "story", "food_craving"),
        ("pan_up", "slow_closeup", "food_craving"),
        ("pan_down", "slow_closeup", "food_craving"),
        ("swing", "story", "food_craving"),
        ("shake", "kitchen", "food_craving"),
    ],
)
def test_the_new_motions_render_at_the_planned_size_and_length(
    tmp_path: Path,
    media_sources: list[Path],
    settings: Settings,
    motion: str,
    video_format: str,
    pillar: str,
) -> None:
    """Real FFmpeg runs each new motion: the file is the preview size and lasts as planned
    (`run` checks the length); a pan moves the picture from its first frame to its last."""
    draft = make_effect_draft(
        BOUNDS,
        lambda raw: clip(raw, 1).update(motion=motion),
        video_format=video_format,
        pillar=pillar,
    )
    output = run(tmp_path, motion, settings, draft, assets(media_sources, settings))
    info = MediaProbe(resolve_tools(settings)).probe(output)
    assert (info.width, info.height) == (540, 960), motion
    if motion == "pan_right":
        second = draft.timeline.tracks.video[1]
        first = gray_frame(output, second.timeline_in_ms + 17)
        last = gray_frame(output, second.timeline_in_ms + second.duration_ms - 50)
        assert difference(first, last) > 1


# ---------------------------------------------------------------- colour looks (per clip)

# a format that allows each look (bw_reveal is not in space; fade_in_color is not in story)
LOOK_FORMAT = {
    "warm": "story",
    "vivid": "story",
    "bw_reveal": "story",
    "fade_in_color": "space",
    "warm_bloom": "story",
}


def rgb_frame(video: Path, at_ms: int) -> bytes:
    """One 54x96 RGB frame of `video` at `at_ms` (raw bytes; `gray_frame` drops the colour)."""
    result = subprocess.run(
        [
            ffmpeg_binary(), "-nostdin", "-loglevel", "error",
            "-ss", f"{at_ms / 1000:.3f}", "-i", str(video),
            "-frames:v", "1", "-vf", "scale=54:96", "-pix_fmt", "rgb24",
            "-f", "rawvideo", "-",
        ],
        capture_output=True,
        timeout=60,
        check=True,
    )  # fmt: skip
    assert len(result.stdout) == W * H * 3
    return result.stdout


def colour_spread(frame: bytes) -> float:
    """Mean gap between the largest and the smallest of each pixel's red, green and blue (0 for
    a grey frame)."""
    pixels = [frame[i : i + 3] for i in range(0, len(frame), 3)]
    return sum(max(p) - min(p) for p in pixels) / len(pixels)


@pytest.mark.parametrize("look", sorted(LOOK_FORMAT))
def test_a_look_renders_the_planned_length_and_the_preview_size(
    tmp_path: Path, media_sources: list[Path], settings: Settings, look: str
) -> None:
    video_format = LOOK_FORMAT[look]
    draft = make_effect_draft(
        BOUNDS,
        lambda raw: clip(raw, 0).update(look=look),
        pillar=FORMATS[video_format].pillars[0],
        video_format=video_format,
    )
    output = run(tmp_path, look, settings, draft, assets(media_sources, settings))
    info = MediaProbe(resolve_tools(settings)).probe(output)
    profile = profile_for(RenderQuality.PREVIEW, settings)
    assert (info.display_width, info.display_height) == (profile.width, profile.height)


def test_bw_reveal_starts_grey_and_is_in_colour_after_a_second(
    tmp_path: Path, media_sources: list[Path], settings: Settings
) -> None:
    draft = make_effect_draft(
        BOUNDS,
        lambda raw: clip(raw, 0).update(look="bw_reveal"),
        pillar=FORMATS["story"].pillars[0],
        video_format="story",
    )
    output = run(tmp_path, "bw_reveal", settings, draft, assets(media_sources, settings))
    first = colour_spread(rgb_frame(output, 0))
    later = colour_spread(rgb_frame(output, 1_000))
    assert first < 6, first  # the first frame is grey
    assert later > 20, later  # and after a second the picture is in colour


def test_warm_bloom_renders_with_real_ffmpeg_and_lights_the_picture_up(
    tmp_path: Path, media_sources: list[Path], settings: Settings
) -> None:
    """The glow is a split and a screen blend inside one graph: it must build, keep the planned
    length (`run` checks it) and never darken the picture (a screen blend only adds light)."""

    def draft(look: str) -> TimelineDraft:
        return make_effect_draft(
            BOUNDS,
            lambda raw: clip(raw, 0).update(look=look),
            pillar=FORMATS["story"].pillars[0],
            video_format="story",
        )

    plain = run(tmp_path, "plain_look", settings, draft("none"), assets(media_sources, settings))
    bloom = run(
        tmp_path, "bloom_look", settings, draft("warm_bloom"), assets(media_sources, settings)
    )
    at = 1_500  # the glow has faded in by then
    plain_frame = full_frame(plain, at, "gray")
    bloom_frame = full_frame(bloom, at, "gray")
    assert len(plain_frame) == len(bloom_frame) == FULL_W * FULL_H
    mean_plain = sum(plain_frame) / len(plain_frame)
    mean_bloom = sum(bloom_frame) / len(bloom_frame)
    assert mean_bloom >= mean_plain - 0.5, (mean_plain, mean_bloom)


NEW_ANIMATIONS = {
    "wave": "story",
    "bounce": "story",
    "slide_in": "story",
    "shake_text": "kitchen",
    "color_shift": "story",
    "karaoke": "story",
}
FULL_W, FULL_H = 540, 960  # preview size
HOOK_ROWS = range(140, 350)  # the hook (top, 0-2 s) at preview size


def animated_draft(animation: str) -> TimelineDraft:
    def edit(raw: dict[str, Any]) -> None:
        text(raw, 0).update(animation=animation, text="Bún chả Hà Nội thơm lừng khói than hoa")
        text(raw, 1).update(animation=animation)

    return make_effect_draft(BOUNDS, edit, video_format=NEW_ANIMATIONS[animation])


def full_frame(video: Path, at_ms: int, pix_fmt: str) -> bytes:
    """One preview-size frame of `video` at `at_ms` (raw bytes)."""
    result = subprocess.run(
        [
            ffmpeg_binary(), "-nostdin", "-loglevel", "error",
            "-ss", f"{at_ms / 1000:.3f}", "-i", str(video),
            "-frames:v", "1", "-pix_fmt", pix_fmt, "-f", "rawvideo", "-",
        ],
        capture_output=True,
        timeout=60,
        check=True,
    )  # fmt: skip
    return result.stdout


@pytest.mark.parametrize("animation", sorted(NEW_ANIMATIONS))
def test_the_new_text_animations_render_at_the_planned_size_and_length(
    tmp_path: Path, media_sources: list[Path], settings: Settings, animation: str
) -> None:
    """Real FFmpeg runs every new animation (`run` checks the length): the command is accepted
    (x/y/alpha expressions of t with the text in a file, `y_align=font`), the file has the
    preview size, and the text region differs from the same render without the animation."""
    draft = animated_draft(animation)
    inputs = assets(media_sources, settings)
    output = run(tmp_path, animation, settings, draft, inputs)
    info = MediaProbe(resolve_tools(settings)).probe(output)
    assert (info.width, info.height) == (FULL_W, FULL_H), animation
    plain = make_effect_draft(BOUNDS, lambda raw: None, video_format=NEW_ANIMATIONS[animation])
    base = run(tmp_path, "plain", settings, plain, inputs)
    frames = [full_frame(output, at, "gray") for at in (250, 600, 1500)]
    refs = [full_frame(base, at, "gray") for at in (250, 600, 1500)]
    lo, hi = HOOK_ROWS.start * FULL_W, HOOK_ROWS.stop * FULL_W
    seen = [
        sum(abs(a - b) for a, b in zip(f[lo:hi], r[lo:hi], strict=True))
        for f, r in zip(frames, refs, strict=True)
    ]
    assert max(seen) > 0, animation  # the animation draws something the plain text does not


def test_wave_moves_its_text_between_two_frames_while_it_is_on_screen(
    tmp_path: Path, media_sources: list[Path], settings: Settings
) -> None:
    inputs = assets(media_sources, settings)
    wave = run(tmp_path, "wave", settings, animated_draft("wave"), inputs)
    plain = make_effect_draft(BOUNDS, lambda raw: None, video_format="story")
    base = run(tmp_path, "plain", settings, plain, inputs)
    lo, hi = HOOK_ROWS.start * FULL_W, HOOK_ROWS.stop * FULL_W

    def change(video: Path) -> int:
        a, b = (full_frame(video, at, "gray")[lo:hi] for at in (900, 1200))  # 0.3 s apart
        return sum(abs(x - y) for x, y in zip(a, b, strict=True))

    # the plain render's own change is the background moving; the wave adds its bobbing
    assert change(wave) > change(base) + 2_000, (change(wave), change(base))


def accent_pixels(frame: bytes) -> int:
    """Pixels of the hook region close to the accent yellow (255, 213, 74)."""
    count = 0
    for row in HOOK_ROWS:
        for col in range(FULL_W):
            r, g, b = frame[(row * FULL_W + col) * 3 : (row * FULL_W + col) * 3 + 3]
            if r > 220 and 170 < g < 245 and b < 130:
                count += 1
    return count


def test_karaoke_turns_a_growing_share_of_the_text_to_the_accent_colour(
    tmp_path: Path, media_sources: list[Path], settings: Settings
) -> None:
    inputs = assets(media_sources, settings)
    karaoke = run(tmp_path, "karaoke", settings, animated_draft("karaoke"), inputs)
    plain = make_effect_draft(BOUNDS, lambda raw: None, video_format="story")
    base = run(tmp_path, "plain", settings, plain, inputs)
    # the hook runs 0-2 s; the words turn at 1/(n+1), 2/(n+1) ... of it
    shares = []
    for at in (100, 700, 1300, 1900):
        lit = accent_pixels(full_frame(karaoke, at, "rgb24"))
        shares.append(lit - accent_pixels(full_frame(base, at, "rgb24")))
    assert shares == sorted(shares) and len(set(shares)) == 4, shares
    assert shares[-1] > shares[0] + 300, shares


def cell(frame: bytes, rows: range, cols: range) -> tuple[int, ...]:
    """The grey values of one rectangle of a 54x96 frame."""
    return tuple(frame[r * W + c] for r in rows for c in cols)


def cell_difference(a: tuple[int, ...], b: tuple[int, ...]) -> float:
    return sum(abs(x - y) for x, y in zip(a, b, strict=True)) / len(a)


def grid4_edit(raw: dict[str, Any]) -> None:
    clip(raw, 6).update(
        layout="grid4",
        panels=[panel(raw, 6, IDS[9]), panel(raw, 6, IDS[10]), panel(raw, 6, IDS[11])],
    )


def test_a_grid4_clip_renders_at_its_planned_length_and_size(
    tmp_path: Path, media_sources: list[Path], settings: Settings
) -> None:
    draft = make_effect_draft(BOUNDS, grid4_edit, video_format="top3", claims=TOP3_CLAIMS)
    output = run(tmp_path, "grid4", settings, draft, assets(media_sources, settings))
    info = MediaProbe(resolve_tools(settings)).probe(output)
    assert (info.width, info.height) == (540, 960)  # the preview frame
    last = draft.timeline.tracks.video[6]
    frame = gray_frame(output, last.timeline_in_ms + last.duration_ms // 2)
    quadrants = {
        cell(frame, range(0, H // 2), range(0, W // 2)),  # the clip's own scene
        cell(frame, range(0, H // 2), range(W // 2, W)),
        cell(frame, range(H // 2, H), range(0, W // 2)),
        cell(frame, range(H // 2, H), range(W // 2, W)),
    }
    assert len(quadrants) > 1, "the four quadrants show one and the same picture"


def test_a_side2_clip_renders_at_its_planned_length_and_size(
    tmp_path: Path, media_sources: list[Path], settings: Settings
) -> None:
    def edit(raw: dict[str, Any]) -> None:
        clip(raw, 2).update(layout="side2", panels=[panel(raw, 2, IDS[10])])

    draft = make_effect_draft(BOUNDS, edit, video_format="story")
    output = run(tmp_path, "side2", settings, draft, assets(media_sources, settings))
    info = MediaProbe(resolve_tools(settings)).probe(output)
    assert (info.width, info.height) == (540, 960)
    second = draft.timeline.tracks.video[2]
    frame = gray_frame(output, second.timeline_in_ms + second.duration_ms // 2)
    left = cell(frame, range(H), range(0, W // 2))
    right = cell(frame, range(H), range(W // 2, W))
    assert cell_difference(left, right) > 1, "the two halves show one and the same picture"


def test_zoom_out_with_focus_and_horizontal_source_has_no_black_edges(
    tmp_path: Path, settings: Settings
) -> None:
    """Horizontal 16:9 clip cropped to 9:16 with `zoom_out`, left/right region focus, and
    `dissolve` transition renders cleanly and produces no `black_edge` findings."""
    horiz = tmp_path / "horiz.mp4"
    subprocess.run(
        [
            ffmpeg_binary(), "-nostdin", "-hide_banner", "-loglevel", "error", "-y",
            "-f", "lavfi", "-i", "testsrc2=s=640x360:r=30:d=8",
            "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=44100:duration=8",
            "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "64k", str(horiz),
        ],
        check=True,
        capture_output=True,
        timeout=60,
    )  # fmt: skip

    def edit(raw: dict[str, Any]) -> None:
        clip(raw, 1).update(
            motion="zoom_out",
            focus={"x": 0.15, "y": 0.5},
            transition_out="dissolve",
        )
        clip(raw, 2).update(
            motion="zoom_out",
            focus={"x": 0.85, "y": 0.5},
            transition_out="cut",
        )

    draft = make_effect_draft(BOUNDS, edit, video_format="space", pillar="brand_story")
    output = run(tmp_path, "zoom_out_horiz", settings, draft, assets([horiz], settings))
    body = draft.timeline.duration_ms
    qc = TechnicalQcService(settings, resolve_tools(settings))
    report = qc.check(
        output,
        draft.timeline,
        quality=RenderQuality.PREVIEW,
        expected_duration_ms=body + END_CARD_MS,
        end_card_ms=END_CARD_MS,
    )
    assert report.metrics["black_edges"] == []
    assert "black_edge" not in {finding.code for finding in report.findings}
