"""Cut profile of a scene (intelligence/cut_profile.py): the pure maths on fake frames and the stage
over a temp DB with a fake decoder. No ffmpeg, no model."""

import ast
import json
import uuid
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from numpy.typing import NDArray
from sqlalchemy.orm import Session, sessionmaker
from tests.helpers.scenes import add_scene, add_source, make_factory, make_settings, quality

from vian_studio.config import Settings
from vian_studio.intelligence import cut_profile as cp
from vian_studio.intelligence.scene_motion import HEIGHT, WIDTH, _luma
from vian_studio.models import Scene

Frames = NDArray[np.uint8]
_RNG = np.random.default_rng(7)
BACKGROUND = _RNG.integers(40, 120, (HEIGHT, WIDTH), dtype=np.uint8)  # a static textured table
NOISE = _RNG.integers(0, 255, (HEIGHT, WIDTH * 3), dtype=np.uint8)  # texture for a pan
PATCH = (slice(40, 150), slice(20, 80))  # where the subject changes: over half the measured area


def _rgb(gray: NDArray[np.uint8]) -> NDArray[np.uint8]:
    return np.repeat(gray[:, :, None], 3, axis=2)


def _still(count: int) -> list[NDArray[np.uint8]]:
    return [_rgb(BACKGROUND) for _ in range(count)]


def _action_frames(amplitudes: list[float], seed: int = 1) -> list[NDArray[np.uint8]]:
    """The subject changes: the patch of the table is redrawn with noise of the given strength
    every frame (a stir, a pour) while the rest of the picture and the camera stay put."""
    rng = np.random.default_rng(seed)
    frames: list[NDArray[np.uint8]] = []
    for amplitude in amplitudes:
        gray = BACKGROUND.astype(np.float32)
        gray[PATCH] += rng.normal(0, amplitude, gray[PATCH].shape)
        frames.append(_rgb(np.clip(gray, 0, 255).astype(np.uint8)))
    return frames


def _ramp_frames(count: int, step: float) -> list[NDArray[np.uint8]]:
    """A slow change: the patch gets `step` levels brighter every frame."""
    frames: list[NDArray[np.uint8]] = []
    for k in range(count):
        gray = BACKGROUND.astype(np.float32)
        gray[PATCH] += step * k
        frames.append(_rgb(np.clip(gray, 0, 255).astype(np.uint8)))
    return frames


def _pan_frames(count: int, per_frame: int, texture: NDArray[np.uint8] = NOISE) -> Frames:
    return np.stack([_rgb(texture[:, per_frame * k : per_frame * k + WIDTH]) for k in range(count)])


def _stack(*parts: list[NDArray[np.uint8]]) -> Frames:
    return np.stack([frame for part in parts for frame in part])


def _action_amplitudes() -> list[float]:
    return [30, 35, 45, 60, 45, 35, 30, 40, 55, 40, 30, 35, 40, 50, 40, 35, 30, 35, 40, 35]


def _kinds(profile: dict[str, Any]) -> list[str]:
    return [kind for _start, _end, kind in profile["segments"]]


# ---------------------------------------------------------------------- pure maths


def test_a_static_scene_is_one_still_stretch_with_cut_points_inside_it() -> None:
    profile = cp.compute_cut_profile(_stack(_still(20)))
    assert profile is not None
    assert profile["segments"] == [[0, 2000, "still"]]
    assert profile["peaks_ms"] == []
    assert profile["good_in_ms"] == [0]
    assert profile["good_out_ms"] == [250, 750, 1250, 1750]
    assert max(profile["motion"]) < 1 and max(profile["camera"]) < 1
    assert profile["version"] == cp.CUT_PROFILE_VERSION == "cut-profile-v2"
    assert profile["analysed_ms"] == 2000


def test_an_action_has_a_peak_and_may_be_cut_only_after_it_settles() -> None:
    frames = _stack(_still(15), _action_frames(_action_amplitudes()), _still(15))
    profile = cp.compute_cut_profile(frames)
    assert profile is not None
    assert _kinds(profile) == ["still", "action", "still"]
    (_, still_end, _), (action_start, action_end, _), _last = profile["segments"]
    assert still_end == action_start
    assert 1300 <= action_start <= 1700  # the patch starts changing at 1500 ms
    assert 3300 <= action_end <= 3900  # and stops at 3500 ms
    peaks = profile["peaks_ms"]
    assert peaks and all(action_start <= p < action_end for p in peaks)
    out = profile["good_out_ms"]
    assert not any(action_start < ms < action_end for ms in out), "never inside the action"
    assert any(ms >= action_end and ms >= max(peaks) + cp.GOOD_OUT_AFTER_PEAK_MS for ms in out)
    assert any(ms < action_start for ms in out), "and inside the still stretch before it"
    # a shot may start 200 ms before the action starts, in the still stretch, never inside it
    assert action_start - cp.GOOD_IN_LEAD_MS in profile["good_in_ms"]
    assert not any(action_start < ms < action_end for ms in profile["good_in_ms"])
    assert max(profile["camera"]) < cp.CAMERA_SHIFT_LEVEL, "a still camera is not a pan"


def test_an_action_that_runs_to_the_end_never_settles() -> None:
    profile = cp.compute_cut_profile(_stack(_still(10), _action_frames(_action_amplitudes())))
    assert profile is not None
    assert _kinds(profile) == ["still", "action"]
    assert not any(ms > profile["segments"][1][0] for ms in profile["good_out_ms"])


def test_a_pan_is_camera_motion_with_no_cut_points() -> None:
    profile = cp.compute_cut_profile(_pan_frames(20, 3))
    assert profile is not None
    assert _kinds(profile) == ["camera"]
    assert profile["good_out_ms"] == [] and profile["good_in_ms"] == []
    assert min(profile["camera"][1:]) >= 2.5  # the phase correlation finds the 3 px a frame


def test_a_pan_over_a_nearly_flat_background_is_still_a_pan() -> None:
    flat = np.full((HEIGHT, WIDTH * 3), 90, np.uint8)
    flat[60:100, 30:60] = 200  # one plate on a plain table: no texture, little to correlate
    flat[120:150, 150:200] = 30
    profile = cp.compute_cut_profile(_pan_frames(20, 3, flat))
    assert profile is not None
    assert _kinds(profile) == ["camera"]
    assert max(profile["residual"]) < cp.CAMERA_RESIDUAL_LEVEL, "the shift explains the change"


def test_the_shift_between_frames_is_found_with_its_direction() -> None:
    texture = NOISE
    frames = np.stack([np.roll(texture[:, :WIDTH], (2 * k, -3 * k), axis=(0, 1)) for k in range(6)])
    shifts, peaks = cp.estimate_shifts(frames.astype(np.float32))
    assert shifts[0].tolist() == [0.0, 0.0] and peaks[0] == 0
    for i in range(1, 6):
        assert abs(shifts[i, 0] - 2) < 0.3 and abs(shifts[i, 1] + 3) < 0.3
        assert peaks[i] >= cp.PHASE_MIN_PEAK
    flat = np.zeros((4, HEIGHT, WIDTH), np.float32)  # nothing to correlate: no shift
    assert not cp.estimate_shifts(flat)[0].any()


def test_a_moving_subject_does_not_move_the_camera() -> None:
    """The camera is the shift of the whole frame; a patch that changes (a hand, a ladle) does not
    shift it, and its change is what is left once the shift is taken out."""
    luma = _luma(_stack(_still(5), _action_frames([60] * 10)))
    motion = cp.motion_series(luma, cp.measuring_mask(None, HEIGHT, WIDTH))
    assert float(motion.camera.max()) < cp.CAMERA_SHIFT_LEVEL
    assert float(motion.subject[8:].min()) > cp.ACTION_LEVEL
    assert float(motion.subject[:3].max()) == 0.0


def test_a_slow_change_is_an_action_although_neighbouring_frames_hardly_differ(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    frames = _stack(_still(8), _ramp_frames(24, 6.0))  # 6 levels a frame, 30 over half a second
    profile = cp.compute_cut_profile(frames)
    assert profile is not None
    assert max(profile["motion"]) < cp.ACTION_LEVEL, "between two frames it is small ..."
    assert max(profile["slow"]) >= cp.SLOW_ACTION_LEVEL, "... over half a second it is not"
    assert "action" in _kinds(profile)
    monkeypatch.setattr(cp, "SLOW_ACTION_LEVEL", 1e9)  # without the slow signal it is still
    without = cp.compute_cut_profile(frames)
    assert without is not None and _kinds(without) == ["still"]


def test_the_measured_area_is_the_wide_middle_and_every_dish_box() -> None:
    plain = cp.measuring_mask(None, HEIGHT, WIDTH)
    assert plain[HEIGHT // 2, WIDTH // 2] and not plain[2, 2] and not plain[HEIGHT - 2, WIDTH - 2]
    assert plain[int(0.12 * HEIGHT) + 1, int(0.10 * WIDTH) + 1] and not plain[5, WIDTH // 2]
    boxes = {
        "boxes": [
            {"label": "bowl", "box": [0.0, 0.0, 0.3, 0.08], "score": 0.5},  # top left, outside
            {"label": "pot", "box": [0.7, 0.9, 1.0, 1.0], "score": 0.5},  # bottom right, outside
            {"label": "face", "box": [0.4, 0.0, 0.6, 0.05], "score": 0.9},  # not a dish
        ]
    }
    mask = cp.measuring_mask(boxes, HEIGHT, WIDTH)
    assert mask[3, 5] and mask[HEIGHT - 3, WIDTH - 5] and mask[HEIGHT // 2, WIDTH // 2]
    assert not mask[3, WIDTH // 2], "a face is not a dish"
    assert mask.sum() > plain.sum()


def test_motion_over_a_dish_outside_the_wide_middle_counts_only_with_its_box(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(cp, "region_statistic", lambda v: float(v.max()) if v.size else 0.0)
    rng = np.random.default_rng(3)
    frames = []
    for _ in range(12):  # the top strip changes, the middle does not
        gray = BACKGROUND.copy()
        gray[0:18, :] = rng.integers(0, 255, gray[0:18, :].shape, dtype=np.uint8)
        frames.append(_rgb(gray))
    stack = _stack(frames)
    elsewhere = cp.compute_cut_profile(stack)
    with_dish = cp.compute_cut_profile(
        stack, {"boxes": [{"label": "bowl", "box": [0.0, 0.0, 1.0, 0.09], "score": 0.6}]}
    )
    assert elsewhere is not None and with_dish is not None
    assert _kinds(elsewhere) == ["still"] and elsewhere["region"] == "wide"
    assert "action" in _kinds(with_dish) and with_dish["region"] == "dish+wide"
    assert with_dish["with_regions"] is True and elsewhere["with_regions"] is False


def test_the_subject_is_the_85th_percentile_of_the_change() -> None:
    few = np.zeros(1000, np.float32)
    few[:100] = 200.0  # a speck: 10 % of the area
    many = np.zeros(1000, np.float32)
    many[:300] = 200.0
    assert cp.SUBJECT_PERCENTILE == 85.0
    assert cp.region_statistic(few) == 0.0
    assert cp.region_statistic(many) == 200.0
    assert cp.region_statistic(np.zeros(0, np.float32)) == 0.0


@pytest.mark.parametrize(
    ("box", "size"),
    [
        ([0.05, 0.2, 0.95, 0.9], "can"),  # 0.63 of the frame
        ([0.2, 0.3, 0.8, 0.6], "trung"),  # 0.18
        ([0.4, 0.4, 0.6, 0.55], "toan"),  # 0.03
    ],
)
def test_shot_size_comes_from_the_biggest_dish_box(box: list[float], size: str) -> None:
    regions = {
        "boxes": [
            {"label": "plate", "box": box, "score": 0.5},
            {"label": "face", "box": [0, 0, 1, 1], "score": 0.9},  # not a dish: ignored
            {"label": "bowl", "box": [0.0, 0.0, 0.05, 0.05], "score": 0.9},  # smaller
        ]
    }
    profile = cp.compute_cut_profile(_stack(_still(10)), regions)
    assert profile is not None and profile["shot_size"] == size


@pytest.mark.parametrize(
    "regions",
    [None, {}, {"boxes": []}, {"boxes": [{"label": "face", "box": [0, 0, 1, 1]}]}, {"boxes": [{}]}],
)
def test_no_dish_box_means_no_shot_size_and_no_guess(regions: Any) -> None:
    profile = cp.compute_cut_profile(_stack(_still(10)), regions)
    assert profile is not None
    assert "shot_size" not in profile and profile["with_regions"] is False


def test_edge_luma_and_hue_cover_the_first_and_last_tenths_of_a_second() -> None:
    dark = [np.full((HEIGHT, WIDTH, 3), 20, np.uint8)] * 3
    red = [np.full((HEIGHT, WIDTH, 3), (200, 20, 20), np.uint8)] * 5
    green = [np.full((HEIGHT, WIDTH, 3), (20, 200, 20), np.uint8)] * 3
    profile = cp.compute_cut_profile(_stack(dark, red, green))
    assert profile is not None
    assert profile["luma_in"] == 20.0
    assert "hue_in" not in profile, "grey has no hue to compare"
    assert profile["hue_out"] == 120.0
    assert 70 < profile["luma_out"] < 140
    reddish = cp.compute_cut_profile(_stack(red + red))
    assert reddish is not None and reddish["hue_in"] == reddish["hue_out"] == 0.0


def test_a_hard_cut_inside_the_scene_is_listed_and_is_not_motion() -> None:
    frames = _stack(
        [np.full((HEIGHT, WIDTH, 3), 30, np.uint8)] * 10,
        [np.full((HEIGHT, WIDTH, 3), 200, np.uint8)] * 10,
    )
    profile = cp.compute_cut_profile(frames)
    assert profile is not None
    assert profile["inner_cuts_ms"] == [1000]
    assert _kinds(profile) == ["still"]
    assert max(profile["motion"]) == 0 and max(profile["camera"]) == 0
    assert max(profile["slow"]) == 0 and max(profile["residual"]) == 0


def test_too_few_frames_give_no_profile() -> None:
    assert cp.compute_cut_profile(_stack(_still(cp.MIN_FRAMES - 1))) is None
    assert cp.compute_cut_profile(np.zeros((0, HEIGHT, WIDTH, 3), np.uint8)) is None


def test_the_profile_is_plain_json_and_small() -> None:
    frames = _stack(_still(15), _action_frames(_action_amplitudes()), _still(15))
    profile = cp.compute_cut_profile(
        frames, {"boxes": [{"label": "pot", "box": [0.1, 0.2, 0.9, 0.9]}]}
    )
    assert profile is not None
    text = json.dumps(profile)
    assert json.loads(text) == profile
    assert len(text) < 4500  # a 5 s scene: 4 series of 50 numbers


def test_short_stretches_merge_into_the_longer_neighbour() -> None:
    labels = ["still"] * 2 + ["action"] * 10  # 0.2 s of still: noise
    assert cp.segment_frames(labels) == [(0, 12, "action")]
    labels = ["action"] * 10 + ["still"] * 2 + ["action"] * 6  # a short pause inside an action
    assert cp.segment_frames(labels) == [(0, 18, "action")]
    labels = ["still"] * 3 + ["action"] * 3 + ["still"] * 3  # all too short: one stretch is left
    assert len(cp.segment_frames(labels)) == 1
    labels = ["still"] * 8 + ["action"] * 8
    assert cp.segment_frames(labels) == [(0, 8, "still"), (8, 16, "action")]


def test_peaks_need_height_and_distance() -> None:
    subject = np.zeros(40, np.float32)
    subject[10:30] = 9.0
    for centre, height in ((12, 10.0), (15, 8.0), (24, 9.0), (28, 1.0)):
        subject[centre - 1 : centre + 2] += [height / 2, height, height / 2]
    segments = [(0, 10, "still"), (10, 30, "action"), (30, 40, "still")]
    # 15 is too close to the higher 12; 28 is too low (under 60% of the top)
    assert cp.find_peaks(subject, segments) == [12, 24]
    # an action with no clear local maximum still gets its highest frame
    flat = np.full(20, 9.0, np.float32)
    assert len(cp.find_peaks(flat, [(0, 20, "action")])) >= 1


def test_no_peak_in_the_first_two_frames_unless_the_action_really_starts_there() -> None:
    # frame 0 only repeats frame 1: a flat start is no peak, the bump at frame 6 is
    subject = np.full(20, 10.0, np.float32)
    subject[5:8] += [5.0, 15.0, 5.0]
    assert cp.find_peaks(subject, [(0, 20, "action")]) == [6]
    # an action that starts at frame 0 and falls from there does peak there (frame 0 repeats 1)
    falling = np.array([30, 30, 12, 12, 12, 12, 12, 12, 12, 12], np.float32)
    assert cp.find_peaks(falling, [(0, 10, "action")]) == [1]  # reported on frame 1 (100 ms)
    # with nothing but the edge to choose from, the highest frame after it is the peak
    rising = np.array([10, 10, 10, 10, 12, 14, 16, 18, 20, 22], np.float32)
    assert cp.find_peaks(rising, [(0, 10, "action")]) == [9]


def test_good_out_points_follow_the_action_and_the_still_stretches() -> None:
    segments = [(0, 10, "action"), (10, 30, "still")]
    assert cp.good_out_points(segments, [3], 30) == [1000, 1250, 1750, 2250, 2750]
    # the peak is late: the point waits 150 ms after it
    assert cp.good_out_points([(0, 10, "action"), (10, 20, "still")], [9], 20) == [1050, 1250, 1750]
    # the action runs to the end of the scene: it never settles
    assert cp.good_out_points([(0, 10, "still"), (10, 20, "action")], [15], 20) == [250, 750]
    # a still stretch under 400 ms offers nothing, a pan neither
    assert cp.good_out_points([(0, 3, "still"), (3, 12, "camera")], [], 12) == []


def test_no_out_point_where_an_action_borders_a_pan() -> None:
    """The action is not over when the camera moves on: the point at the border was wrong 16 times
    in 19 on the 40 calibration scenes."""
    segments = [(0, 10, "action"), (10, 20, "camera"), (20, 30, "still")]
    out = cp.good_out_points(segments, [5], 30)
    assert 1000 not in out and 1050 not in out
    assert out == [2250, 2750]  # only inside the pause after the pan
    assert cp.good_out_points([(0, 10, "action"), (10, 20, "camera")], [5], 20) == []


def test_a_short_still_between_two_actions_is_not_a_pause() -> None:
    short = [(0, 10, "action"), (10, 16, "still"), (16, 26, "action")]  # 0.6 s
    assert cp.good_out_points(short, [5, 20], 26) == []
    long = [(0, 10, "action"), (10, 20, "still"), (20, 30, "action")]  # 1.0 s
    assert cp.MIN_PAUSE_BETWEEN_ACTIONS_MS == 800
    assert cp.good_out_points(long, [5, 25], 30) == [1000, 1250, 1750]
    # at the start or the end of the scene the same stretch is a pause at once
    assert cp.good_out_points([(0, 5, "still"), (5, 15, "action")], [10], 15) == [250]
    assert cp.good_out_points([(0, 10, "action"), (10, 16, "still")], [5], 16) == [1000, 1250]


def test_the_first_cut_point_of_a_still_stretch_is_250_ms_into_it() -> None:
    assert cp.STILL_OUT_MARGIN_MS == 250
    assert cp.good_out_points([(0, 20, "still")], [], 20)[0] == 250


def test_good_in_points_never_start_inside_an_action() -> None:
    assert cp.good_in_points([(0, 20, "still"), (20, 30, "action")]) == [0, 1800]
    assert cp.good_in_points([(0, 10, "camera"), (10, 20, "action")]) == [1000]
    assert cp.good_in_points([(0, 10, "action"), (10, 20, "still")]) == [0, 1000]
    assert cp.good_in_points([(0, 10, "still"), (10, 11, "action")]) == [
        0,
        800,
    ]  # lead from the end


def test_the_cut_points_are_labelled_experimental_in_the_json() -> None:
    profile = cp.compute_cut_profile(_stack(_still(10)))
    assert profile is not None
    assert profile["experimental"] == ["good_out_ms", "good_in_ms"]
    assert "experimental" in profile["experimental_note"] and "30 %" in profile["experimental_note"]
    assert "do not use for snapping or prompts" in (cp.good_out_points.__doc__ or "")
    assert "do not use for snapping or prompts" in (cp.good_in_points.__doc__ or "")


def test_nothing_reads_the_experimental_cut_points() -> None:
    """Blind eval 2026-12-17: good_out_ms / good_in_ms were right ~30 % of the time. They stay in
    the database, but no code may use them to slide a cut or to write a prompt: no module outside
    intelligence/cut_profile.py names the keys as a string. (The scene's `nhip` of the prompt IS
    filled since T3b, from `prompt_pace`: the action stretches and the shot size only;
    tests/unit/planning/test_scene_pace.py keeps the peaks and the cut points out of it.)

    A `snapper=` is NOT blocked any more: the cut fixes plug
    `cut_fix.profile_snapper`, which reads only the `segments` and `peaks_ms` of the profile, never
    the experimental keys; the first condition above is what keeps it from using them."""
    root = Path(cp.__file__).resolve().parents[1]
    offenders: list[str] = []
    for path in sorted(root.rglob("*.py")):
        if path.name == "cut_profile.py":
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            named = isinstance(node, ast.Constant) and node.value in cp.EXPERIMENTAL_KEYS
            if named:
                offenders.append(f"{path.relative_to(root)}:{node.lineno}")  # type: ignore[attr-defined]
    assert offenders == []


# ---------------------------------------------------------------------- stage over a temp DB


class FakeDecode:
    def __init__(self, count: int = 12) -> None:
        self.count = count
        self.calls: list[tuple[str, float, float]] = []
        self.error: Exception | None = None

    def __call__(self, video: Path, start_s: float, duration_s: float) -> Frames:
        self.calls.append((video.parent.name, start_s, duration_s))
        if self.error is not None:
            raise self.error
        return _stack(_still(self.count))


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return make_settings(tmp_path)


@pytest.fixture
def factory(settings: Settings) -> sessionmaker[Session]:
    return make_factory(settings)


def _profile(factory: sessionmaker[Session], scene_id: uuid.UUID) -> Any:
    with factory() as session:
        return session.get_one(Scene, scene_id).cut_profile


def _set(factory: sessionmaker[Session], scene_id: uuid.UUID, **values: Any) -> None:
    with factory() as session:
        scene = session.get_one(Scene, scene_id)
        for key, value in values.items():
            setattr(scene, key, value)
        session.commit()


def test_the_stage_profiles_a_scene_from_its_window_of_the_proxy(
    settings: Settings, factory: sessionmaker[Session]
) -> None:
    source_id = add_source(settings, factory)
    scene_id = add_scene(settings, factory, source_id, start_ms=2000, end_ms=5000)
    decode = FakeDecode()
    stage = cp.CutProfileStage(settings, factory, decode)

    result = stage.run_source(source_id)

    assert result == cp.CutProfileResult(scenes=1, profiled=1, skipped=0, failed=0)
    assert decode.calls == [(str(source_id), 2.0, 3.0)]
    saved = _profile(factory, scene_id)
    assert saved["version"] == cp.CUT_PROFILE_VERSION and saved["segments"] == [[0, 1200, "still"]]
    assert stage.run_source(source_id).scenes == 0, "a rerun leaves a measured scene alone"
    assert len(decode.calls) == 1


def test_a_long_scene_is_profiled_over_its_first_seconds(
    settings: Settings, factory: sessionmaker[Session]
) -> None:
    source_id = add_source(settings, factory)
    add_scene(settings, factory, source_id, start_ms=0, end_ms=70_000)
    decode = FakeDecode()
    cp.CutProfileStage(settings, factory, decode).run_source(source_id)
    assert decode.calls[0][2] == cp.MAX_PROFILE_S


def test_a_scene_without_a_proxy_or_with_too_few_frames_is_skipped(
    settings: Settings, factory: sessionmaker[Session]
) -> None:
    no_proxy = add_source(settings, factory, proxy=False)
    short = add_source(settings, factory)
    lone = add_scene(settings, factory, no_proxy, start_ms=0)
    tiny = add_scene(settings, factory, short, start_ms=0)
    decode = FakeDecode(count=2)

    stage = cp.CutProfileStage(settings, factory, decode)
    first = stage.run_targets(cp.select_targets(factory))

    assert (first.profiled, first.skipped, first.failed) == (0, 2, 0)
    assert _profile(factory, lone) is None and _profile(factory, tiny) is None
    assert [call[0] for call in decode.calls] == [str(short)]  # no decode without a proxy


def test_a_failed_decode_is_counted_and_leaves_the_scene_alone(
    settings: Settings, factory: sessionmaker[Session]
) -> None:
    source_id = add_source(settings, factory)
    first = add_scene(settings, factory, source_id, start_ms=0)
    second = add_scene(settings, factory, source_id, start_ms=1000)
    decode = FakeDecode()
    decode.error = RuntimeError("ffmpeg died")
    stage = cp.CutProfileStage(settings, factory, decode)

    result = stage.run_source(source_id)

    assert (result.profiled, result.failed) == (0, 2)
    assert _profile(factory, first) is None and _profile(factory, second) is None
    decode.error = None
    assert stage.run_source(source_id).profiled == 2, "the next pass tries again"


def test_blocked_scenes_are_not_selected(
    settings: Settings, factory: sessionmaker[Session]
) -> None:
    source_id = add_source(settings, factory)
    add_scene(settings, factory, source_id, start_ms=0, scores=quality(blocked=True))
    ok = add_scene(settings, factory, source_id, start_ms=1000)
    assert [t.scene_id for t in cp.select_targets(factory)] == [ok]


def test_a_profile_made_before_the_regions_existed_is_made_again(
    settings: Settings, factory: sessionmaker[Session]
) -> None:
    source_id = add_source(settings, factory)
    scene_id = add_scene(settings, factory, source_id, start_ms=0)
    stage = cp.CutProfileStage(settings, factory, FakeDecode())
    stage.run_source(source_id)
    assert _profile(factory, scene_id)["with_regions"] is False
    assert cp.select_targets(factory) == []  # no regions yet: nothing more to learn

    regions = {
        "version": "v",
        "boxes": [{"label": "bowl", "box": [0.1, 0.3, 0.9, 0.9], "score": 0.5}],
    }
    _set(factory, scene_id, regions=regions)
    (target,) = cp.select_targets(factory)
    assert target.regions == regions

    stage.run_source(source_id)
    assert _profile(factory, scene_id)["shot_size"] == "can"
    assert cp.select_targets(factory) == []


def test_another_version_or_no_only_missing_selects_measured_scenes(
    settings: Settings, factory: sessionmaker[Session]
) -> None:
    source_id = add_source(settings, factory)
    scene_id = add_scene(settings, factory, source_id, start_ms=0)
    cp.CutProfileStage(settings, factory, FakeDecode()).run_source(source_id)
    assert cp.select_targets(factory) == []
    assert [t.scene_id for t in cp.select_targets(factory, version="cut-profile-v3")] == [scene_id]
    assert [t.scene_id for t in cp.select_targets(factory, only_missing=False)] == [scene_id]
    assert cp.select_targets(factory, only_missing=False, limit=0) == []


# ---------------------------------------------------------------------- hand-run pass


def test_backfill_dry_run_writes_nothing_and_a_run_fills_the_library(
    settings: Settings, factory: sessionmaker[Session]
) -> None:
    source_id = add_source(settings, factory)
    scene_id = add_scene(settings, factory, source_id, start_ms=0)
    lines: list[str] = []
    exploding: Any = lambda _s, _f: (_ for _ in ()).throw(AssertionError("must not build"))  # noqa: E731

    assert (
        cp.run_backfill(
            settings, factory=factory, dry_run=True, stage_factory=exploding, report=lines.append
        )
        == 0
    )
    assert "1 cảnh" in "\n".join(lines) and _profile(factory, scene_id) is None

    code = cp.run_backfill(
        settings,
        factory=factory,
        stage_factory=lambda s, f: cp.CutProfileStage(s, f, FakeDecode()),
        report=lines.append,
    )
    assert code == 0 and _profile(factory, scene_id) is not None
    assert "đo 1 cảnh" in lines[-1]
    nothing = cp.run_backfill(
        settings, factory=factory, stage_factory=exploding, report=lines.append
    )
    assert nothing == 0 and "Không có cảnh nào" in lines[-1]


def test_backfill_cannot_start_without_ffmpeg(
    settings: Settings, factory: sessionmaker[Session]
) -> None:
    source_id = add_source(settings, factory)
    add_scene(settings, factory, source_id, start_ms=0)

    def no_ffmpeg(_s: Settings, _f: sessionmaker[Session]) -> cp.CutProfileStage:
        raise FileNotFoundError("ffmpeg")

    lines: list[str] = []
    assert (
        cp.run_backfill(settings, factory=factory, stage_factory=no_ffmpeg, report=lines.append)
        == 2
    )
    assert "Không chạy được" in lines[-1]


def test_quet_lai_kho_runs_the_cut_profile_step_alone_or_last(
    settings: Settings, factory: sessionmaker[Session]
) -> None:
    from vian_studio.intelligence.rescan_library import run_rescan

    source_id = add_source(settings, factory)
    scene_id = add_scene(settings, factory, source_id, start_ms=0)
    code = run_rescan(
        settings,
        factory=factory,
        only="cut_profile",
        cut_profile_factory=lambda s, f: cp.CutProfileStage(s, f, FakeDecode()),
        ocr_factory=lambda _s: (_ for _ in ()).throw(AssertionError("ocr skipped")),
        regions_factory=lambda _s, _f: (_ for _ in ()).throw(AssertionError("regions skipped")),
        log_file=settings.data_root / "logs" / "t.log",
        report=lambda _l: None,
    )
    assert code == 0
    assert _profile(factory, scene_id)["version"] == cp.CUT_PROFILE_VERSION
