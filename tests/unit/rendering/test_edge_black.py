"""The edge dark of a source file: its black (held when it is a stray frame), and its fades and
outros (measured and recorded, never held), judged by the mean luma of each frame.

The pure functions take the luma of each frame of a probed window (ms from its start); the probes
themselves are covered by tests/integration/rendering/test_edge_black_frame.py, and the intake /
backfill record by tests/integration/media/test_analysis_pipeline.py."""

from types import SimpleNamespace

from vian_studio.intelligence.edge_dark_backfill import needs_edge_dark
from vian_studio.rendering.edge_black import (
    EDGE_DARK_VERSION,
    HARD_MAX_MS,
    SOFT_MS,
    EdgeDark,
    _parse_luma,
    dark_read_warning,
    edge_dark_bounds,
    edge_dark_from_meta,
    edge_dark_meta,
    edge_use_warnings,
    head_levels,
    held_warning,
    tail_levels,
)

STEP = 33  # ms, a 30 fps source
WINDOW = 1500  # ms, what the probe reads at each edge (MEASURE_MS)


def frames(luma, length: int = WINDOW) -> list[tuple[int, float]]:  # type: ignore[no-untyped-def]
    """(ms, mean luma) per frame of a window `length` ms long, `luma` a function of the time."""
    return [(t, float(luma(t))) for t in range(0, length, STEP)]


BRIGHT = frames(lambda t: 120)


def test_a_file_that_opens_on_picture_has_no_edge_dark() -> None:
    assert head_levels(BRIGHT) == (0, 0)
    assert tail_levels(BRIGHT, WINDOW) == (0, 0)


def test_a_black_first_frame_is_a_hard_stray_that_is_held() -> None:
    samples = [(0, 16.0)] + [(t, 100.0) for t, _ in BRIGHT[1:]]
    assert head_levels(samples) == (33, 33)


def test_a_black_last_frame_is_a_hard_stray_that_is_held() -> None:
    # the last frame (1485 ms) is black; the window ends 33 ms after it
    samples = frames(lambda t: 16 if t >= 1485 else 100, length=1518)
    assert tail_levels(samples, 1518) == (33, 33)


def test_a_dim_picture_that_stays_dim_is_not_dark() -> None:
    assert head_levels(frames(lambda t: 25)) == (0, 0)


def test_a_grey_box_on_black_to_99_ms_is_a_hard_stray_still_held() -> None:
    # the first picture frame is at 99 ms: a stray below HARD_MAX_MS, held
    samples = frames(lambda t: 22 if t < 99 else 91)
    assert head_levels(samples) == (99, 99)


def test_a_grey_box_on_black_to_300_ms_is_too_long_for_hard_and_only_soft() -> None:
    # HARD would be 330 ms: above HARD_MAX_MS, so no stray frame; SOFT records the run
    samples = frames(lambda t: 25 if t < 300 else 127)
    assert head_levels(samples) == (0, 330)


def test_a_fade_of_600_ms_is_soft_not_hard() -> None:
    # a linear fade from black to picture over 600 ms: HARD (luma under 50) is far above 130 ms;
    # SOFT (luma under 72) ends at the first 33 ms frame at 495 ms (the fade is 91 at 600 ms)
    samples = frames(lambda t: min(91.0, 91 * t / 600))
    assert head_levels(samples) == (0, 495)


def test_a_fade_to_72_then_picture_at_600_ms_is_soft_600_on_the_frame_grid() -> None:
    # the first frame of the grid at or after 600 ms is picture (627 ms on a 33 ms grid)
    samples = frames(lambda t: 72 * t / 600 if t < 600 else 91)
    assert head_levels(samples) == (0, 627)


def test_a_camera_pan_into_a_darker_place_is_not_dark_at_either_edge() -> None:
    # 120 for a second, then the camera pans down to 85: neither level reads dark
    samples = frames(lambda t: 120 if t < 1000 else 120 - 35 * (t - 1000) / 500)
    assert head_levels(samples) == (0, 0)
    assert tail_levels(samples, WINDOW) == (0, 0)


def test_a_dark_opening_is_capped_at_each_level() -> None:
    # no picture within the windows: HARD and SOFT are cut where their windows end
    assert head_levels(frames(lambda t: 10)) == (0, SOFT_MS)  # HARD 500 ms > HARD_MAX_MS


def test_a_grey_box_on_black_from_a_phone_clip_is_soft_only() -> None:
    # the opening of d85750 (library sample, 1.5 s): a grey box that rises to 126 over ~0.4 s
    samples = [
        (0, 25.1),
        (33, 25.1),
        (66, 25.2),
        (100, 25.2),
        (133, 25.3),
        (166, 25.4),
        (200, 29),
        (233, 35.8),
        (266, 43.4),
        (300, 52.6),
        (333, 63.5),
        (366, 73.9),
        (400, 84.7),
        (433, 95),
        (466, 106),
        (500, 116.4),
        (533, 126.8),
        (566, 126.7),
        (600, 126.8),
        (633, 126.6),
        (666, 126.9),
        (700, 126.8),
        (733, 126.9),
        (766, 126.6),
        (800, 126.9),
        (833, 126.9),
        (866, 126.9),
        (900, 126.7),
        (933, 126.9),
        (966, 126.9),
        (1000, 126.9),
        (1033, 126.6),
        (1066, 126.9),
        (1100, 126.8),
        (1133, 126.8),
        (1166, 126.6),
        (1200, 126.7),
        (1233, 126.7),
        (1266, 126.6),
        (1300, 126.4),
        (1333, 126.6),
        (1366, 126.6),
        (1400, 126.6),
        (1433, 126.3),
        (1466, 126.6),
    ]
    assert head_levels(samples) == (0, 366)


def test_a_fade_out_at_the_end_of_a_phone_clip_is_a_hard_stray_and_a_soft_run() -> None:
    # the ending of d85750 (library sample, 1.5 s): the picture fades to 30 over ~0.4 s
    samples = [
        (0, 126.7),
        (33, 126.4),
        (66, 126.4),
        (100, 126.6),
        (133, 126.6),
        (166, 126.4),
        (200, 126.4),
        (233, 126.5),
        (266, 126.5),
        (300, 126.2),
        (333, 126.3),
        (366, 126.4),
        (400, 126.4),
        (433, 126.2),
        (466, 126.3),
        (500, 126.4),
        (533, 126.4),
        (566, 126.2),
        (600, 126.2),
        (633, 126.4),
        (666, 126.4),
        (700, 126.2),
        (733, 126.2),
        (766, 126.4),
        (800, 126.4),
        (833, 126.2),
        (866, 126.2),
        (900, 126.4),
        (933, 126.4),
        (966, 126.2),
        (1000, 126.2),
        (1033, 119.6),
        (1066, 113.2),
        (1100, 106.2),
        (1133, 99.5),
        (1166, 92.2),
        (1200, 85.8),
        (1233, 78.8),
        (1266, 72),
        (1300, 64.6),
        (1333, 57.8),
        (1366, 51.2),
        (1400, 43.9),
        (1433, 36.9),
        (1466, 30),
    ]
    assert tail_levels(samples, WINDOW) == (100, 200)


def test_no_samples_or_no_reference_means_no_dark() -> None:
    assert head_levels([]) == (0, 0)
    assert head_levels([(0, 16.0), (33, 100.0)]) == (0, 0)  # too short for the SOFT reference
    assert tail_levels([], WINDOW) == (0, 0)


def test_held_black_is_warned_only_above_100_ms() -> None:
    assert held_warning("clip 3", "opening", 100) is None
    message = held_warning("clip 3", "opening", 101)
    assert message is not None
    assert message.startswith("edge_black_held: clip 3 opening is black for 101 ms")


def test_a_soft_run_the_clip_reads_is_warned_only_above_the_hard_limit() -> None:
    assert dark_read_warning("sc1", "opening", HARD_MAX_MS, HARD_MAX_MS) is None
    assert dark_read_warning("sc1", "opening", 300, 0) is None  # the clip reads none of it
    assert dark_read_warning("sc1", "opening", 300, 300) == "edge_dark_read: sc1 opening 300"
    assert dark_read_warning("sc2", "ending", 366, 166) == "edge_dark_read: sc2 ending 366"


def test_extracted_meta_round_trips_the_edge_dark_record() -> None:
    dark = EdgeDark(head_hard_ms=33, tail_hard_ms=0, head_soft_ms=366, tail_soft_ms=200)
    meta = edge_dark_meta(dark)
    assert meta == {
        "version": EDGE_DARK_VERSION,
        "head_hard_ms": 33,
        "tail_hard_ms": 0,
        "head_soft_ms": 366,
        "tail_soft_ms": 200,
    }
    source = SimpleNamespace(extracted_meta={"animated": {}, "edge_dark": meta})
    assert edge_dark_bounds(source) == dark
    assert edge_dark_bounds(SimpleNamespace(extracted_meta=None)) is None
    assert edge_dark_bounds(SimpleNamespace(extracted_meta={})) is None


def test_a_malformed_or_other_version_edge_dark_record_is_not_read() -> None:
    good = edge_dark_meta(EdgeDark(0, 0, 0, 0))
    assert edge_dark_from_meta({**good, "version": 2}) is None
    assert edge_dark_from_meta({k: v for k, v in good.items() if k != "tail_soft_ms"}) is None
    assert edge_dark_from_meta({**good, "head_hard_ms": "x"}) is None
    assert edge_dark_from_meta(None) is None


def test_backfill_only_missing_skips_sources_with_a_record() -> None:
    recorded = SimpleNamespace(extracted_meta={"edge_dark": edge_dark_meta(EdgeDark(0, 0, 0, 0))})
    bare = SimpleNamespace(extracted_meta=None)
    assert needs_edge_dark(bare, only_missing=True)
    assert not needs_edge_dark(recorded, only_missing=True)
    assert needs_edge_dark(recorded, only_missing=False)


def test_parse_luma_reads_each_frame_time_and_mean_luma() -> None:
    text = (
        "[Parsed_metadata_1 @ 0x1] frame:0    pts:0       pts_time:0\n"
        "[Parsed_metadata_1 @ 0x1] lavfi.signalstats.YAVG=16.0\n"
        "[Parsed_metadata_1 @ 0x1] frame:1    pts:512     pts_time:0.0333333\n"
        "[Parsed_metadata_1 @ 0x1] lavfi.signalstats.YAVG=102.4\n"
        "[Parsed_metadata_1 @ 0x1] frame:2    pts:1024    pts_time:0.0666667\n"
        "[Parsed_metadata_1 @ 0x1] lavfi.signalstats.YAVG=99.0\n"
    )
    assert _parse_luma(text) == [(0, 16.0), (33, 102.4), (66, 99.0)]
    assert _parse_luma("nothing to see") == []


# ---------------------------------------------------------- the warnings by a clip's own window
def use_warnings(use_in: int, use_out: int, **kw: int) -> list[str]:
    """`edge_use_warnings` for a scene that opens a 30 s file with a 600 ms fade (nothing held
    unless said), read from `use_in` to `use_out`."""
    args: dict[str, int] = {
        "file_end": 30_000,
        "lead": 0,
        "tail": 0,
        "soft_head": 600,
        "soft_tail": 0,
    }
    args |= {"readable_from": 0, "readable_until": 30_000, **kw}
    return edge_use_warnings("sc1", "clip 2", use_in, use_out, **args)


def test_a_clip_that_starts_after_the_fade_warns_of_nothing() -> None:
    assert use_warnings(600, 3_000) == []
    assert use_warnings(900, 3_000, lead=366) == []  # the scene holds 366 ms, this clip none of it
    assert use_warnings(0, 3_000) == ["edge_dark_read: sc1 opening 600"]
    assert use_warnings(400, 3_000) == ["edge_dark_read: sc1 opening 600"]


def test_a_clip_that_starts_inside_the_held_black_warns_of_what_it_holds() -> None:
    [held, dark] = use_warnings(0, 3_000, lead=366, readable_from=366)
    assert held.startswith("edge_black_held: clip 2 opening is black for 366 ms")
    assert dark == "edge_dark_read: sc1 opening 600"
    [held, _] = use_warnings(100, 3_000, lead=366, readable_from=366)
    assert "is black for 266 ms" in held  # from where the clip starts, not the scene
    assert use_warnings(100, 3_000, lead=100, readable_from=100) == [
        "edge_dark_read: sc1 opening 600"
    ]  # a hold of 100 ms or less is not worth a warning


def test_the_ending_is_read_from_the_clips_own_end() -> None:
    ending = {"soft_head": 0, "soft_tail": 467, "readable_until": 29_800}
    assert use_warnings(26_000, 29_533, **ending) == []  # ends where the outro starts
    assert use_warnings(27_000, 30_000, **ending) == ["edge_dark_read: sc1 ending 467"]
    [held] = use_warnings(27_000, 30_000, tail=300, soft_tail=0, soft_head=0)
    assert "ending is black for 300 ms" in held
    assert use_warnings(26_000, 29_700, tail=300, soft_tail=0, soft_head=0) == []
    # a scene that does not end the file reads none of its ending: nothing is warned
    assert use_warnings(26_000, 29_999, soft_head=0) == []
