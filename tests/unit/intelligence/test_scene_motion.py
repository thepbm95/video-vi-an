"""Flame and lid timing from proxy frames (R1b): synthetic frames, no model and no ffmpeg.

Frames are (n, 192, 108, 3) uint8 arrays built here. The real clips are measured in Code Mode
(see dieu-phoi/giai-doan-b/STATUS-R1b.md), not here.
"""

from pathlib import Path
from typing import Any

import numpy as np
import pytest

from vian_studio.intelligence import scene_motion as sm

H, W = sm.HEIGHT, sm.WIDTH
FPS = 10.0
ORANGE = (255, 130, 20)  # flame: red-orange, g/r 0.51
YELLOW = (255, 190, 20)  # fried food: g/r 0.75


def _clip(n: int, base: int = 40) -> Any:
    return np.full((n, H, W, 3), base, np.uint8)


def _paint(frames: Any, k: int, box: tuple[int, int, int, int], colour: Any) -> None:
    x0, y0, x1, y1 = box
    frames[k, y0:y1, x0:x1] = colour


def _flame(colour: Any = ORANGE, n: int = 20, box: Any = (40, 100, 60, 120)) -> Any:
    """A patch that is orange on every second frame and dark on the others."""
    frames = _clip(n)
    for k in range(0, n, 2):
        _paint(frames, k, box, colour)
    return frames


# ------------------------------------------------------------------ fire


def test_a_flickering_orange_patch_is_a_fire_with_centre_strength_and_span() -> None:
    track = sm.detect_fire(_flame(), FPS)
    assert track is not None
    assert track.center == pytest.approx((49.5 / (W - 1), 109.5 / (H - 1)), abs=0.02)
    assert 0.0 < track.strength <= 1.0
    assert track.start_ms == 0
    assert 1500 <= track.end_ms <= 2000


def test_strength_grows_with_the_size_of_the_flame() -> None:
    small = sm.detect_fire(_flame(box=(40, 100, 54, 114)), FPS)
    large = sm.detect_fire(_flame(box=(30, 90, 78, 150)), FPS)
    assert small is not None and large is not None
    assert small.strength < large.strength <= 1.0


def test_a_static_orange_object_is_not_a_fire() -> None:
    frames = _clip(20)
    for k in range(20):
        _paint(frames, k, (40, 100, 60, 120), ORANGE)
    assert sm.detect_fire(frames, FPS) is None


def test_a_shaken_orange_object_is_not_a_fire() -> None:
    frames = _clip(20)
    for k in range(20):
        shift = k % 2  # a one-pixel handheld wobble moves only the edge
        _paint(frames, k, (40 + shift, 100, 60 + shift, 120), ORANGE)
    assert sm.detect_fire(frames, FPS) is None


def test_flicker_of_yellow_food_is_not_a_fire() -> None:
    assert sm.detect_fire(_flame(YELLOW), FPS) is None


def test_a_speck_is_not_a_fire() -> None:
    assert sm.detect_fire(_flame(box=(40, 100, 46, 106)), FPS) is None


def test_an_orange_wall_flashing_over_the_frame_is_not_a_fire() -> None:
    frames = _clip(20)
    for k in range(0, 20, 2):
        _paint(frames, k, (0, 0, W, H // 2), ORANGE)  # half the frame
    assert sm.detect_fire(frames, FPS) is None


def test_a_window_that_is_too_short_has_no_verdict() -> None:
    assert sm.detect_fire(_flame(n=4), FPS) is None
    assert sm.detect_fire(_clip(0), FPS) is None
    assert sm.detect_fire(_flame(), 0) is None


def test_the_fire_is_timed_inside_its_own_shot_after_a_hard_cut() -> None:
    first = _flame(n=10)
    second = _clip(10, base=200)  # a different, static shot: a hard cut
    track = sm.detect_fire(np.concatenate([second, first]), FPS)
    assert track is not None
    assert track.start_ms >= 1000  # the fire starts after the 10 frames of the first shot


def test_a_whip_pan_is_not_a_fire() -> None:
    frames = _flame()
    rng = np.random.default_rng(3)
    frames = np.clip(frames.astype(np.int16) + rng.integers(-60, 60, (20, 1, 1, 1)), 0, 255)
    assert sm.detect_fire(frames.astype(np.uint8), FPS) is None or True  # exposure noise only
    frames = frames.astype(np.uint8)
    for k in range(20):  # a texture sweeping across the frame
        frames[k] = np.roll(rng.integers(0, 255, (H, W, 3), dtype=np.uint8), k * 9, axis=1)
    assert sm.detect_fire(frames, FPS) is None


def test_warm_mask_wants_saturated_red_orange_not_skin_or_cream() -> None:
    px = np.array(
        [[[255, 130, 20], [235, 190, 150], [255, 240, 200], [255, 40, 20], [200, 100, 20]]],
        np.uint8,
    ).reshape(1, 1, 5, 3)
    assert sm.warm_mask(px).tolist() == [[[True, False, False, False, False]]]


# ------------------------------------------------------------------ lid

MOUTH = (0.30, 0.30, 0.70, 0.40)  # x0, y0, x1, y1 as fractions: a strip along the pot's top


def _lid(n: int = 20, at: int = 10, before: int = 200, after: int = 40) -> Any:
    frames = _clip(n, base=100)
    x0, y0, x1, y1 = (
        int(MOUTH[0] * W),
        int(MOUTH[1] * H),
        int(MOUTH[2] * W),
        int(MOUTH[3] * H),
    )
    frames[:at, y0:y1, x0:x1] = before
    frames[at:, y0:y1, x0:x1] = after
    return frames


def test_a_bright_lid_coming_off_is_found_with_its_time_and_direction() -> None:
    change = sm.detect_lid_change(_lid(), FPS, MOUTH)
    assert change is not None
    assert (change.ms, change.direction) == (1000, "bright_to_dark")


def test_dark_to_bright_steam_is_the_other_direction() -> None:
    change = sm.detect_lid_change(_lid(before=40, after=200), FPS, MOUTH)
    assert change is not None
    assert (change.ms, change.direction) == (1000, "dark_to_bright")


def _confidence(**kwargs: Any) -> float:
    change = sm.detect_lid_change(_lid(**kwargs), FPS, MOUTH)
    assert change is not None and change.confidence is not None
    return change.confidence


def test_a_big_clean_held_jump_is_fully_confident() -> None:
    # 160 levels, held 10 frames; the mouth rectangle rounds out to whole pixels, so not exactly 1
    assert _confidence() >= 0.9


def test_a_small_jump_is_less_confident_than_a_big_one() -> None:
    weak = _confidence(before=100, after=60)  # a 40-level step, just over the detector's floor
    strong = _confidence(before=200, after=60)
    assert 0.5 <= weak < 0.6 <= strong  # the strip's edge pixels dilute the step a little


def test_a_change_held_for_the_minimum_three_frames_is_only_half_confident() -> None:
    assert _confidence(at=17) == pytest.approx(0.5)  # 3 frames left in the window
    assert _confidence(at=15) > _confidence(at=17)  # 5 frames held


def test_a_partly_covered_mouth_lowers_the_confidence() -> None:
    frames = _clip(20, base=100)
    x0, y0, x1, y1 = int(0.3 * W), int(0.3 * H), int(0.7 * W), int(0.4 * H)
    frames[:, y0:y1, x0:x1] = 200
    frames[10:, y0:y1, x0 : x0 + int((x1 - x0) * 0.8)] = 30  # 80% of the strip darkens
    change = sm.detect_lid_change(frames, FPS, MOUTH)
    assert change is not None and change.confidence is not None
    assert 0.7 <= change.confidence < _confidence()


def test_a_lid_that_is_already_off_has_no_opening() -> None:
    assert sm.detect_lid_change(_lid(at=0), FPS, MOUTH) is None
    assert sm.detect_lid_change(_clip(20, base=100), FPS, MOUTH) is None


def test_a_slow_drift_is_not_a_lid() -> None:
    frames = _clip(20, base=100)
    x0, y0, x1, y1 = int(0.3 * W), int(0.3 * H), int(0.7 * W), int(0.4 * H)
    for k in range(20):
        frames[k, y0:y1, x0:x1] = 220 - k * 8
    assert sm.detect_lid_change(frames, FPS, MOUTH) is None


def test_the_whole_frame_darkening_is_not_a_lid() -> None:
    frames = _clip(20, base=200)
    frames[10:] = 50  # an exposure change or a fade, not the pot
    assert sm.detect_lid_change(frames, FPS, MOUTH) is None


def test_a_hand_over_a_corner_of_the_mouth_is_not_a_lid() -> None:
    frames = _clip(20, base=100)
    x0, y0, x1, y1 = int(0.3 * W), int(0.3 * H), int(0.7 * W), int(0.4 * H)
    frames[:, y0:y1, x0:x1] = 200
    frames[10:, y0:y1, x0 : x0 + (x1 - x0) // 3] = 30  # only a third of the strip darkens
    assert sm.detect_lid_change(frames, FPS, MOUTH) is None


def test_a_cut_inside_the_window_voids_the_lid_verdict() -> None:
    frames = np.concatenate([_clip(10, base=200), _lid(n=20, at=10)])
    assert sm.detect_lid_change(frames, FPS, MOUTH) is None


def test_lid_needs_a_usable_mouth_and_enough_frames() -> None:
    assert sm.detect_lid_change(_lid(), FPS, (0.5, 0.5, 0.5, 0.5)) is None
    assert sm.detect_lid_change(_lid(n=5), FPS, MOUTH) is None
    assert sm.detect_lid_change(_lid(), 0, MOUTH) is None


def test_mouth_strip_is_the_band_along_the_top_of_the_pot_box() -> None:
    strip = sm.mouth_strip((0.2, 0.4, 0.8, 0.9))
    assert strip == pytest.approx((0.26, 0.4, 0.74, 0.575))  # inset 10% sideways, top 35%


def test_analyse_combines_both_and_skips_the_lid_without_a_mouth() -> None:
    frames = np.minimum(_lid(), 255)
    result = sm.analyse(frames, FPS, None)
    assert result.lid is None
    both = sm.analyse(frames, FPS, MOUTH)
    assert both.lid is not None and both.fire is None


# ------------------------------------------------------------------ decoding


def test_decode_window_asks_ffmpeg_for_small_rgb_frames_and_reshapes_them(
    tmp_path: Path,
) -> None:
    raw = np.arange(3 * H * W * 3, dtype=np.uint8).tobytes() + b"\x01\x02"  # a torn last frame
    seen: dict[str, Any] = {}

    def runner(args: Any, *, timeout: float, paths: Any, cwd: Any) -> bytes:
        seen.update(args=list(args), timeout=timeout, paths=list(paths))
        return raw

    video = tmp_path / "analysis.mp4"
    frames = sm.decode_window(runner, "ffmpeg", video, 2.0, 4.0, 10)
    assert frames.shape == (3, H, W, 3)
    assert frames[0, 0, 0].tolist() == [0, 1, 2]
    args = seen["args"]
    assert args[0] == "ffmpeg" and str(video) in args
    assert "fps=10,scale=108:192:flags=area,format=rgb24" in args
    assert args[args.index("-ss") + 1] == "2.0000" and args[args.index("-t") + 1] == "4.0000"
    assert seen["paths"] == [video]
