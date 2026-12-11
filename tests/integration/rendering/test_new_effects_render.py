"""Real FFmpeg draws the new effects (plan 2026-11-11): slam, marker, hook punch, freeze-push and
the big numeral. Each test renders at preview size (540x960) over a flat or synthetic clip and
looks at pixels: where the effect is at its start, at rest, and that it stays where it may."""

import subprocess
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from PIL import Image
from tests.helpers import media_factory
from tests.helpers.media_factory import ffmpeg_binary
from tests.helpers.planning import make_bounds
from tests.helpers.timelines import make_effect_draft
from tests.integration.rendering.test_transitions_render import render

from vian_studio.config import Settings
from vian_studio.planning.schemas import TimelineDraft
from vian_studio.rendering.filtergraph import (
    MARKER_PAD,
    ClipAsset,
    FfmpegPlan,
    RenderAssets,
    freeze_plan,
)
from vian_studio.rendering.subtitles import (
    REF_HEIGHT,
    REF_WIDTH,
    PillowMeasure,
    find_font,
    highlighted_words,
    word_boxes,
)

FPS = 30
WIDTH, HEIGHT = 540, 960  # preview size
SCALE = 0.5
BOUNDS = make_bounds(12, start_ms=1_000, length_ms=6_000)


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    settings = Settings(_env_file=None, data_root=tmp_path / "data", render_fps=FPS)
    if find_font(settings) is None:
        pytest.skip("no system font with Vietnamese support")
    return settings


def flat_assets(tmp_path: Path, settings: Settings, colour: str = "black") -> RenderAssets:
    source = media_factory.flat(tmp_path / f"{colour}.mp4", colour)
    return RenderAssets(
        clips={scene_id: ClipAsset(source, False) for scene_id in BOUNDS},
        font=find_font(settings),
    )


def draw(
    tmp_path: Path,
    settings: Settings,
    draft: TimelineDraft,
    assets: RenderAssets,
    name: str = "fx",
) -> tuple[Path, FfmpegPlan]:
    output = tmp_path / f"{name}.mp4"
    plan = render(settings, draft, assets, tmp_path / f"work_{name}", output)
    return output, plan


def frame(video: Path, at_ms: int) -> np.ndarray:
    """The preview frame at `at_ms` as an RGB array (540x960x3)."""
    result = subprocess.run(
        [
            ffmpeg_binary(),
            "-nostdin",
            "-loglevel",
            "error",
            "-ss",
            f"{at_ms / 1000:.3f}",
            "-i",
            str(video),
            "-frames:v",
            "1",
            "-f",
            "rawvideo",
            "-pix_fmt",
            "rgb24",
            "-",
        ],  # fmt: skip
        capture_output=True,
        timeout=60,
        check=True,
    )
    assert len(result.stdout) == WIDTH * HEIGHT * 3
    return np.frombuffer(result.stdout, dtype=np.uint8).reshape(HEIGHT, WIDTH, 3)


def bbox(mask: np.ndarray) -> tuple[int, int, int, int] | None:
    """(left, top, right, bottom) of the True pixels, right/bottom exclusive; None if none."""
    rows, cols = np.where(mask)
    if len(rows) == 0:
        return None
    return int(cols.min()), int(rows.min()), int(cols.max()) + 1, int(rows.max()) + 1


def white(picture: np.ndarray) -> np.ndarray:
    return np.asarray(picture.min(axis=2) > 200)


def text(raw: dict[str, Any], index: int) -> dict[str, Any]:
    result: dict[str, Any] = raw["timeline"]["tracks"]["text"][index]
    return result


def clip(raw: dict[str, Any], index: int) -> dict[str, Any]:
    result: dict[str, Any] = raw["timeline"]["tracks"]["video"][index]
    return result


# ---------------------------------------------------------------- slam


def test_slam_starts_bigger_than_it_rests_and_stays_inside_its_block(
    tmp_path: Path, settings: Settings
) -> None:
    """Three words are one chunk: at its onset the white ink is clearly bigger than at rest
    (at least 1.05x), never leaves the laid-out block (+12 px, preview scale), and from
    onset + 0.3 s on it is the same picture."""
    draft = make_effect_draft(
        BOUNDS, lambda raw: text(raw, 1).update(animation="slam", text="Ngon quá trời"),
    )  # fmt: skip
    video, plan = draw(tmp_path, settings, draft, flat_assets(tmp_path, settings))
    overlay = draft.timeline.tracks.text[1]
    onset = overlay.start_ms
    layout = plan.layouts[1]
    start = bbox(white(frame(video, onset)))
    rest = bbox(white(frame(video, onset + 300)))
    later = bbox(white(frame(video, onset + 600)))
    assert start is not None and rest is not None
    assert rest == later  # settled
    width = lambda box: box[2] - box[0]  # noqa: E731
    assert width(start) >= 1.05 * width(rest), (start, rest)
    slack = 12 * SCALE + 2
    for box in (start, rest):
        assert box[0] >= layout.left * SCALE - slack
        assert box[2] <= (layout.left + layout.width) * SCALE + slack
        assert box[1] >= layout.top * SCALE - slack
        assert box[3] <= (layout.top + layout.height) * SCALE + slack


# ---------------------------------------------------------------- marker

YELLOW = (255, 213, 74)  # ACCENT_COLOR 0xFFD54A


def yellow(picture: np.ndarray) -> np.ndarray:
    distance = np.abs(picture.astype(int) - np.array(YELLOW)).max(axis=2)
    return np.asarray(distance < 40)


def test_marker_wipes_accent_colour_behind_the_phrase_and_the_words_turn_dark(
    tmp_path: Path, settings: Settings
) -> None:
    """Before the wipe there is no accent colour; half way there is part of it; after it the
    accent block covers exactly the phrase's rectangle (+-3 px), the white words on it are gone
    (dark ink instead) and nothing leaves the overlay's block."""
    phrase = "ăn thử"

    def edit(raw: dict[str, Any]) -> None:
        text(raw, 1).update(
            animation="marker", text="Ghé quán ăn thử ngay hôm nay", highlight_text=phrase
        )

    draft = make_effect_draft(BOUNDS, edit, video_format="kitchen")
    video, plan = draw(tmp_path, settings, draft, flat_assets(tmp_path, settings))
    overlay = draft.timeline.tracks.text[1]
    layout = plan.layouts[1]
    measure = PillowMeasure(find_font(settings))  # type: ignore[arg-type]
    boxes = word_boxes(layout, measure)
    marked = sorted(highlighted_words(layout, boxes, phrase))
    first, last = boxes[marked[0]], boxes[marked[-1]]
    left = (first.x - MARKER_PAD) * SCALE
    right = (last.x + measure.width(last.text, layout.font_size) + MARKER_PAD) * SCALE
    top, bottom = first.y * SCALE, (first.y + round(layout.font_size * 1.2)) * SCALE
    span = overlay.end_ms - overlay.start_ms
    on = overlay.start_ms + min(250, span // 4)
    dur = min(200, span // 4)
    before = yellow(frame(video, on - 40))
    during = yellow(frame(video, on + dur // 2 + 10))
    after = frame(video, on + dur + 200)
    done = yellow(after)
    assert before.sum() == 0
    assert 0 < during.sum() < done.sum()
    got = bbox(done)
    assert got is not None
    for value, wanted in zip(got, (left, top, right, bottom), strict=True):
        assert abs(value - wanted) <= 3, (got, (left, top, right, bottom))
    inside = after[int(top) + 2 : int(bottom) - 2, int(left) + 2 : int(right) - 2]
    assert not white(inside).any()  # no white word left on the block
    assert (inside.max(axis=2) < 90).any()  # dark ink is there


# ---------------------------------------------------------------- hook punch


def synthetic_assets(tmp_path: Path, settings: Settings) -> RenderAssets:
    """A high-contrast moving test pattern (the same file under every scene)."""
    source = media_factory.no_audio(tmp_path / "pattern.mp4", seconds=21)
    return RenderAssets(
        clips={scene_id: ClipAsset(source, False) for scene_id in BOUNDS},
        font=find_font(settings),
    )


def mean_difference(a: np.ndarray, b: np.ndarray, rows: slice) -> float:
    return float(np.abs(a[rows].astype(int) - b[rows].astype(int)).mean())


def test_the_hook_punches_in_and_the_picture_is_pulled_back_with_it(
    tmp_path: Path, settings: Settings
) -> None:
    """On a black clip the hook's white ink is at least 1.3x as big at 0.05 s as at rest and
    inside the safe zone. On a test pattern, the first frame is the plain one zoomed to 124 %
    (centre crop, upscaled), and after 0.8 s the picture is the plain render's."""
    hook = "Thèm chưa?"

    def punch(raw: dict[str, Any]) -> None:
        text(raw, 0).update(animation="punch", text=hook)

    def plain(raw: dict[str, Any]) -> None:
        text(raw, 0).update(animation="none", text=hook)

    black = flat_assets(tmp_path, settings)
    video, plan = draw(tmp_path, settings, make_effect_draft(BOUNDS, punch), black, "black_fx")
    early = bbox(white(frame(video, 50)))
    rest = bbox(white(frame(video, 1_000)))
    assert early is not None and rest is not None
    assert (early[2] - early[0]) >= 1.3 * (rest[2] - rest[0]), (early, rest)
    assert early[0] >= 120 * SCALE - 2 and early[2] <= (REF_WIDTH - 120) * SCALE + 2
    assert early[1] >= 200 * SCALE - 2 and early[3] <= (REF_HEIGHT - 480) * SCALE + 2
    assert bbox(white(frame(video, 900))) == rest  # settled

    pattern = synthetic_assets(tmp_path, settings)
    fx, _ = draw(tmp_path, settings, make_effect_draft(BOUNDS, punch), pattern, "fx")
    base, _ = draw(tmp_path, settings, make_effect_draft(BOUNDS, plain), pattern, "base")
    rows = slice(int(HEIGHT * 0.55), int(HEIGHT * 0.9))  # clear of the hook's block
    first, plain_first = frame(fx, 0), frame(base, 0)
    zoom = 1.24
    crop = Image.fromarray(plain_first).crop(
        (
            WIDTH * (1 - 1 / zoom) / 2,
            HEIGHT * (1 - 1 / zoom) / 2,
            WIDTH * (1 + 1 / zoom) / 2,
            HEIGHT * (1 + 1 / zoom) / 2,
        )
    )
    expected = np.asarray(crop.resize((WIDTH, HEIGHT), Image.Resampling.BICUBIC))
    pulled = mean_difference(first, expected, rows)
    unpulled = mean_difference(first, plain_first, rows)
    assert pulled < 6 and pulled < unpulled / 4, (pulled, unpulled)
    for at_ms in (800, 1_000, 1_800):
        assert mean_difference(frame(fx, at_ms), frame(base, at_ms), rows) < 2.5, at_ms


# ---------------------------------------------------------------- freeze and push

SMALL = (135, 240)  # frames are compared at a quarter of the preview size


def all_frames(video: Path) -> np.ndarray:
    """Every frame of `video` as grey 135x240: an array [frame, row, column]."""
    result = subprocess.run(
        [
            ffmpeg_binary(),
            "-nostdin",
            "-loglevel",
            "error",
            "-i",
            str(video),
            "-vf",
            f"scale={SMALL[0]}:{SMALL[1]}",
            "-pix_fmt",
            "gray",
            "-f",
            "rawvideo",
            "-",
        ],  # fmt: skip
        capture_output=True,
        timeout=120,
        check=True,
    )
    return np.frombuffer(result.stdout, dtype=np.uint8).reshape(-1, SMALL[1], SMALL[0])


def zoomed(picture: np.ndarray, zoom: float) -> np.ndarray:
    """`picture` centre-cropped to 1/zoom of its size and scaled back up."""
    width, height = SMALL
    crop = Image.fromarray(picture).crop(
        (
            width * (1 - 1 / zoom) / 2,
            height * (1 - 1 / zoom) / 2,
            width * (1 + 1 / zoom) / 2,
            height * (1 + 1 / zoom) / 2,
        )
    )
    return np.asarray(crop.resize(SMALL, Image.Resampling.BICUBIC))


def gap(a: np.ndarray, b: np.ndarray) -> float:
    return float(np.abs(a.astype(int) - b.astype(int)).mean())


def test_freeze_push_holds_one_frame_and_pushes_in_while_the_plain_clip_keeps_moving(
    tmp_path: Path, settings: Settings
) -> None:
    """Pins `loop`'s off-by-one against real FFmpeg: the second clip plays normally for F0
    frames; from frame F0 on, every frame is the plain render's frame F0 (not F0 - 1 or F0 + 1)
    centre-cropped by 1/zoom and scaled up; the length is the planned one."""
    pattern = synthetic_assets(tmp_path, settings)
    fx = make_effect_draft(
        BOUNDS, lambda raw: clip(raw, 1).update(motion="freeze_push"), video_format="story"
    )
    plain = make_effect_draft(
        BOUNDS, lambda raw: clip(raw, 1).update(motion="none"), video_format="story"
    )
    pushed, pushed_plan = draw(tmp_path, settings, fx, pattern, "freeze")
    base, base_plan = draw(tmp_path, settings, plain, pattern, "plain")
    second = fx.timeline.tracks.video[1]
    held, travel = freeze_plan(second.duration_ms, FPS) or (0, 0)
    assert travel > 0
    slot = second.duration_ms * FPS // 1000  # frames in the clip's slot
    a, b = all_frames(pushed), all_frames(base)
    assert len(a) == len(b)  # the planned number of frames
    assert pushed_plan.expected_duration_ms == base_plan.expected_duration_ms
    start = second.timeline_in_ms * FPS // 1000  # the second clip's first output frame
    # before the held frame the clip is the plain one
    for n in (0, start - 1, start, start + 10, start + held - 1):
        assert gap(a[n], b[n]) < 1.5, n
    # the held frame: the plain render's frame F0, at zoom 1
    anchor = b[start + held]
    assert gap(a[start + held], anchor) < 1.5
    # the plain clip keeps changing while the frozen one only pushes in
    assert gap(b[start + held + 5], anchor) > 6
    for step in (1, 5, 20, travel - 1, slot - held - 1):
        n = start + held + step
        p = min(step / travel, 1)
        zoom = 1 + 0.3 * (1 - (1 - p) ** 3)
        right = gap(a[n], zoomed(anchor, zoom))
        wrong = [gap(a[n], zoomed(b[start + held + shift], zoom)) for shift in (-1, 1)]
        assert right < 3.5, (step, right)
        if step >= 5:
            assert right < min(wrong), (step, right, wrong)  # frame F0, not F0 - 1 or F0 + 1
    # the next clip starts on time, as in the plain render
    assert gap(a[start + slot + 3], b[start + slot + 3]) < 1.5


# ---------------------------------------------------------------- big numeral


def lit(picture: np.ndarray, threshold: int = 20) -> np.ndarray:
    """Pixels with colour on a black picture (the digit is yellow, everything else black)."""
    return np.asarray(picture[..., 0] > threshold)


def edge_sharpness(picture: np.ndarray) -> float:
    """The steepest horizontal step between neighbouring pixels, as a share of the brightest."""
    red = picture[..., 0].astype(float)
    return float(np.abs(np.diff(red, axis=1)).max() / max(1.0, red.max()))


def test_the_numeral_shrinks_in_sharpens_and_is_gone_after_1200_ms(
    tmp_path: Path, settings: Settings
) -> None:
    """On a black clip the digit starts at the clip's first frame (a safe-zone-sized canvas
    centred at y = 820): at 0.05 s it is at least 1.3x as tall as at 0.95 s, blurred (soft edges)
    where later it is sharp, inside the safe-zone box all the time, and after 1.2 s nothing of it
    is left."""

    def edit(raw: dict[str, Any]) -> None:
        clip(raw, 1).update(numeral=2)

    draft = make_effect_draft(BOUNDS, edit, video_format="story")
    video, _ = draw(tmp_path, settings, draft, flat_assets(tmp_path, settings))
    start = draft.timeline.tracks.video[1].timeline_in_ms
    before = frame(video, start - 40)
    early = frame(video, start + 50)
    rest = frame(video, start + 950)
    gone = frame(video, start + 1_400)
    assert not lit(before)[250:700].any()  # nothing in the middle (only the hook up top)
    early_box, rest_box = bbox(lit(early)), bbox(lit(rest))
    assert early_box is not None and rest_box is not None
    assert (early_box[3] - early_box[1]) >= 1.3 * (rest_box[3] - rest_box[1]), (early_box, rest_box)
    zone = (120 * SCALE, 200 * SCALE, (REF_WIDTH - 120) * SCALE, (REF_HEIGHT - 480) * SCALE)
    for box in (early_box, rest_box):
        assert box[0] >= zone[0] - 1 and box[1] >= zone[1] - 1
        assert box[2] <= zone[2] + 1 and box[3] <= zone[3] + 1
    centre = (rest_box[1] + rest_box[3]) / 2
    assert abs(centre - 820 * SCALE) <= 30, centre
    assert edge_sharpness(early) < 0.5 * edge_sharpness(rest)  # blurred, then sharp
    assert not lit(gone).any()
    solid = frame(video, start + 600)  # fully opaque, close to its size
    ink = solid[lit(solid, 200)]
    assert abs(float(ink[:, 0].mean()) - 255) <= 12 and abs(float(ink[:, 1].mean()) - 213) <= 20
    assert abs(float(ink[:, 2].mean()) - 74) <= 40


# ---------------------------------------------------------------- sticker


def changed(a: np.ndarray, b: np.ndarray, threshold: int = 14) -> np.ndarray:
    """Pixels where two frames differ by more than `threshold` in any channel."""
    return np.asarray(np.abs(a.astype(int) - b.astype(int)).max(axis=2) > threshold)


def test_a_sticker_pops_up_in_its_corner_for_its_time_and_nothing_else_changes(
    tmp_path: Path, settings: Settings
) -> None:
    """Pins the FFmpeg form: a one-frame PNG looped, rotated on a transparent canvas, scaled per
    frame (`eval=frame`), faded on its alpha channel and overlaid centred. Against the same
    render without the sticker: no pixel differs before it appears or after it leaves; while it
    is up it differs only inside its corner rectangle, small at first (half size), full size at
    rest, and the colours of the emoji are there."""
    from vian_studio.rendering.sticker import corner_rects, sticker_extent, sticker_timing

    def with_sticker(raw: dict[str, Any]) -> None:
        clip(raw, 3).update(sticker="yum")

    draft = make_effect_draft(BOUNDS, with_sticker, video_format="story")
    plain = make_effect_draft(BOUNDS, lambda raw: None, video_format="story")
    assets = flat_assets(tmp_path, settings, "0x303030")
    video, plan = draw(tmp_path, settings, draft, assets, "stk")
    base, _ = draw(tmp_path, settings, plain, assets, "plain")
    assert not [w for w in plan.warnings if "sticker" in w]
    chosen = draft.timeline.tracks.video[3]
    timing = sticker_timing(chosen.timeline_in_ms, chosen.duration_ms)
    assert timing is not None
    on, off = timing.on_ms, timing.on_ms + timing.life_ms
    rect = corner_rects()["bottom_right"]
    zone = (rect.x * SCALE, rect.y * SCALE, (rect.x + rect.w) * SCALE, (rect.y + rect.h) * SCALE)

    for at in (on - 100, on - 34, off + 120, off + 1_000):  # not on screen
        assert not changed(frame(video, at), frame(base, at)).any(), at
    boxes: dict[str, tuple[int, int, int, int]] = {}
    for name, at in (
        ("start", on + 1),
        ("peak", on + 250),
        ("rest", on + 900),
        ("leaving", off - 70),
    ):
        mask = changed(frame(video, at), frame(base, at))
        found = bbox(mask)
        assert found is not None, name
        assert found[0] >= zone[0] - 2 and found[1] >= zone[1] - 2, (name, found, zone)
        assert found[2] <= zone[2] + 2 and found[3] <= zone[3] + 2, (name, found, zone)
        boxes[name] = found
    width = {k: v[2] - v[0] for k, v in boxes.items()}
    # pops from about half size (the picture is also tilted 18 degrees at that moment, which
    # widens its bounds, and the first frame is 17 ms in)
    assert width["start"] < 0.8 * width["rest"]
    assert width["peak"] >= width["rest"] - 2  # the overshoot
    assert width["leaving"] < width["rest"]  # shrinking out
    assert abs(width["rest"] - 240 * SCALE) <= 14  # 240 px at the reference size, half here
    centre = ((boxes["rest"][0] + boxes["rest"][2]) / 2, (boxes["rest"][1] + boxes["rest"][3]) / 2)
    assert abs(centre[0] - (rect.x + rect.w / 2) * SCALE) <= 4
    assert abs(centre[1] - (rect.y + rect.h / 2) * SCALE) <= 4
    # the emoji's own colours (a yellow face) are drawn, not a flat mask
    rest = frame(video, on + 900)
    inside = rest[boxes["rest"][1] : boxes["rest"][3], boxes["rest"][0] : boxes["rest"][2]]
    assert yellow(inside).sum() > 300
    assert sticker_extent() > 240  # (the square the picture reaches while it moves)
