"""Cut fixes after the AI wrote the timeline (cat-ghep T4 edge, T5, T6): pure functions on clips and
what the library knows of their scenes (planning/cut_fix.py), checked against the render's own
read of the same windows (`_read_window`, `effective_overlaps`)."""

import uuid
from functools import partial
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy.orm import Session, sessionmaker
from tests.helpers.scenes import add_scene, add_source, make_factory, make_settings, quality

from vian_studio.models import Scene, SourceVideo
from vian_studio.planning import cut_fix
from vian_studio.planning.cut_fix import (
    SceneCutFacts,
    continuous_cuts,
    dark_slide,
    fit_transition_footage,
    fix_cuts,
    is_cut_warning,
    jump_cut_warnings,
    load_scene_cut_facts,
    luma_jump_rule,
    slide_out_of_dark,
    snap_cuts,
)
from vian_studio.planning.effects import apply_house_rules
from vian_studio.planning.formats import FORMATS
from vian_studio.planning.schemas import VideoClip
from vian_studio.planning.text_timing import is_warning
from vian_studio.rendering.edge_black import HARD_MAX_MS, EdgeDark, edge_dark_meta
from vian_studio.rendering.filtergraph import (
    CUSTOM_TRANSITIONS,
    ClipAsset,
    _read_window,
    clip_overlaps,
    effective_overlaps,
    transition_joins,
)

DISSOLVE = 300
FPS = 30
# These tests pin the mechanics of a 300 ms overlap (what a dissolve was): the long dissolve has
# its own tests (tests/unit/rendering/test_long_dissolve.py).
fix_cuts = partial(fix_cuts, long_dissolve_ms=DISSOLVE)
fit_transition_footage = partial(fit_transition_footage, long_dissolve_ms=DISSOLVE)
effective_overlaps = partial(effective_overlaps, long_dissolve_ms=DISSOLVE)
clip_overlaps = partial(clip_overlaps, long_dissolve_ms=DISSOLVE)
transition_joins = partial(transition_joins, long_dissolve_ms=DISSOLVE)
FORMAT_TRANSITIONS = ("cut", "dissolve", "fade_black")
FILE = 30_000


def clip(
    scene: str,
    start: int,
    end: int,
    transition: str = "cut",
    *,
    layout: str = "single",
    t3d: str | None = None,
) -> VideoClip:
    """A clip with only the fields the cut fixes read (no planning context is needed)."""
    return VideoClip.model_construct(
        scene_id=scene,
        source_in_ms=start,
        source_out_ms=end,
        transition_out=transition,
        transition_3d=t3d,
        layout=layout,
    )


def scene(  # noqa: PLR0913
    start: int = 4_000,
    end: int = 12_000,
    *,
    source: str = "src",
    file_end: int | None = FILE,
    head: int = 0,
    tail: int = 0,
    **extra: Any,
) -> SceneCutFacts:
    """A scene in the middle of its file unless `start` is 0 / `end` is the file's end."""
    return SceneCutFacts(source, start, end, file_end, head, tail, **extra)


def windows(clips: list[VideoClip]) -> list[tuple[int, int]]:
    return [(c.source_in_ms, c.source_out_ms) for c in clips]


def asset(facts: SceneCutFacts) -> ClipAsset:
    """The asset the render builds for the scene (the dark run counted as unreadable)."""
    low, high = facts.read_bounds()
    return ClipAsset(Path("x.mp4"), True, high, low)


# ------------------------------------------------------------------ T4: the dark edges of a file
def test_a_window_in_the_opening_dark_slides_out_keeping_its_length() -> None:
    facts = scene(0, 6_000, head=600)
    clips = [clip("a", 0, 2_000)]
    assert slide_out_of_dark(clips, {"a": facts}) == ["edge_dark_slid:clip_0"]
    assert windows(clips) == [(600, 2_600)]


def test_a_window_in_the_ending_dark_slides_back() -> None:
    facts = scene(24_000, FILE, tail=467)
    clips = [clip("a", 28_000, FILE)]
    assert slide_out_of_dark(clips, {"a": facts}) == ["edge_dark_slid:clip_0"]
    assert windows(clips) == [(28_000 - 467, FILE - 467)]


def test_a_clear_window_and_a_stray_frame_are_left_alone() -> None:
    clips = [clip("a", 1_000, 3_000), clip("b", 0, 2_000)]
    facts = {"a": scene(0, 6_000, head=600), "b": scene(0, 6_000, head=HARD_MAX_MS)}
    assert slide_out_of_dark(clips, facts) == []
    assert windows(clips) == [(1_000, 3_000), (0, 2_000)]


def test_the_dark_of_a_file_does_not_count_for_a_scene_in_its_middle() -> None:
    clips = [clip("a", 4_000, 6_000, "cut")]
    assert slide_out_of_dark(clips, {"a": scene(4_000, 12_000, head=600, tail=600)}) == []


def test_a_scene_that_is_too_short_to_slide_keeps_its_window_and_says_so() -> None:
    clips = [clip("a", 0, 400)]
    assert slide_out_of_dark(clips, {"a": scene(0, 400, head=600)}) == ["edge_dark_kept:clip_0"]
    assert windows(clips) == [(0, 400)]
    assert is_cut_warning("edge_dark_kept:clip_0")


def test_a_window_that_slides_only_part_of_the_way_says_what_is_left() -> None:
    clips = [clip("a", 0, 600)]
    fixes = slide_out_of_dark(clips, {"a": scene(0, 1_500, head=1_000)})
    assert fixes == ["edge_dark_slid:clip_0", "edge_dark_kept:clip_0"]
    assert windows(clips) == [(800, 1_400)]  # up to the guard before the scene's end, no further


def test_a_window_in_both_dark_runs_is_not_moved() -> None:
    facts = scene(0, 2_000, file_end=2_000, head=500, tail=500)
    assert dark_slide(clip("a", 0, 2_000), facts) == (0, 2_000, 1_000)


# What the render read of each of the seven edges found held still or dark
# on real files: (edge, HARD, SOFT, blackdetect) in ms.
EDGES = [
    pytest.param("head", 0, 600, 366, id="2e81879e-opening"),
    pytest.param("tail", 0, 467, 200, id="2e81879e-ending"),
    pytest.param("head", 0, 466, 166, id="3c0f353a-opening"),
    pytest.param("tail", 0, 567, 300, id="3c0f353a-ending"),
    pytest.param("head", 0, 466, 200, id="3458b101-opening"),
    pytest.param("tail", 0, 534, 234, id="3458b101-ending"),
    pytest.param("tail", 0, 304, 204, id="13d36158-ending"),
]


@pytest.mark.parametrize(("edge", "hard", "soft", "pure"), EDGES)
def test_the_seven_edges_read_no_held_frame_and_no_dark_after_the_slide(
    edge: str, hard: int, soft: int, pure: int
) -> None:
    dark = max(hard, soft, pure)
    if edge == "head":
        facts, planned = scene(0, 6_000, head=dark), clip("a", 0, 2_500)
    else:
        facts, planned = scene(24_000, FILE, tail=dark), clip("a", FILE - 2_500, FILE)
    hold = max(hard, pure)  # what the render holds of the file's edge (`EdgeReading.hold_ms`)

    def read(c: VideoClip) -> Any:
        """The render's window: its bounds (only the HELD part of the dark skipped), no extra."""
        low, high = scene_bounds_as_rendered(facts, hold, edge)
        return _read_window(
            c.source_in_ms, c.duration_ms, 0, ClipAsset(Path("x.mp4"), True, high, low)
        )

    before = read(planned)
    assert before.head_ms + before.tail_ms == hold  # the bug: the frame is held for the black

    clips = [planned]
    fixes = slide_out_of_dark(clips, {"a": facts})
    assert fixes == ["edge_dark_slid:clip_0"]
    after = read(clips[0])
    assert (after.head_ms, after.tail_ms) == (0, 0)  # 0 held frames
    low, high = facts.clear_from_ms(), facts.clear_until_ms()
    assert low <= clips[0].source_in_ms and clips[0].source_out_ms <= high  # 0 dark frames
    assert clips[0].duration_ms == planned.duration_ms
    assert facts.start_ms <= clips[0].source_in_ms and clips[0].source_out_ms <= facts.end_ms


def scene_bounds_as_rendered(facts: SceneCutFacts, hold: int, edge: str) -> tuple[int, int]:
    """`rendering/service.py`: `scene_read_bounds` with the held black as lead / tail."""
    from vian_studio.rendering.filtergraph import scene_read_bounds

    lead, tail = (hold, 0) if edge == "head" else (0, hold)
    return scene_read_bounds(facts.start_ms, facts.end_ms, facts.file_end_ms, lead, tail)


# ------------------------------------------------------------------ the guard at a scene's boundary
def test_the_guard_is_100_ms_and_only_at_a_boundary_with_a_neighbour() -> None:
    assert cut_fix.SCENE_CUT_GUARD_MS == 100  # 3 frames at 30 fps
    assert scene(4_000, 12_000).guard_bounds() == (4_100, 11_900)
    assert scene(0, 12_000).guard_bounds() == (0, 11_900)  # a file's start has no shot before it
    assert scene(4_000, FILE).guard_bounds() == (4_100, FILE)  # nor its end a shot after it
    low, high = scene(4_000, 12_000, head=0).slide_bounds()
    assert (low, high) == (4_100, 11_900)  # inside the render's 4 067-11 933 too
    assert scene(0, 12_000, head=600).slide_bounds() == (600, 11_900)  # the dark run still counts


def test_a_slide_for_the_dark_reads_the_transition_overlap_inside_the_guard_too() -> None:
    # 300 ms of a dissolve are read after the window: the window may end 300 ms before the guard
    facts = {"a": scene(0, 3_000, head=600), "b": scene(source="other")}
    clips = [clip("a", 0, 2_000, "dissolve"), clip("b", 5_000, 7_000)]
    fixed, fixes = fix_cuts(
        clips, facts, transitions=FORMAT_TRANSITIONS, dissolve_ms=DISSOLVE, fps=FPS
    )
    assert fixes == ["edge_dark_slid:clip_0"]
    assert windows(fixed)[0] == (600, 2_600)  # 2 600 + 300 = 2 900, the guard
    facts = {"a": scene(0, 2_800, head=600), "b": scene(source="other")}
    fixed, fixes = fix_cuts(
        [clip("a", 0, 2_000, "dissolve"), clip("b", 5_000, 7_000)],
        facts,
        transitions=FORMAT_TRANSITIONS,
        dissolve_ms=DISSOLVE,
        fps=FPS,
    )
    assert windows(fixed)[0] == (400, 2_400)  # no further: 2 400 + 300 = 2 700, the guard
    assert fixes[:2] == ["edge_dark_slid:clip_0", "edge_dark_kept:clip_0"]


def test_a_slide_never_takes_a_window_further_into_the_guard_than_it_was() -> None:
    # the window already ends at the scene's end (inside the guard): a slide forward stays put
    facts = scene(0, 3_000, head=600)
    assert dark_slide(clip("a", 1_000, 3_000), facts) == (1_000, 3_000, 0)
    assert dark_slide(clip("a", 0, 3_000), facts) == (0, 3_000, 600)  # cannot move: told
    # at the other end: a window ending the file is slid back, not past the guard after the start
    tail = scene(4_000, FILE, tail=500)
    assert dark_slide(clip("a", 4_150, FILE), tail) == (4_100, FILE - 50, 450)  # 50 ms of room
    assert dark_slide(clip("a", 4_100, FILE), tail) == (4_100, FILE, 500)  # none: told


@pytest.mark.parametrize(
    ("window", "accepted"),
    [
        pytest.param((5_000, 7_000), True, id="inside"),
        pytest.param((4_100, 11_900), True, id="touching-the-guard"),
        pytest.param((4_050, 7_000), False, id="into-the-start-guard"),
        pytest.param((5_000, 11_950), False, id="into-the-end-guard"),
    ],
)
def test_a_snapper_cannot_take_a_window_into_the_guard(
    window: tuple[int, int], accepted: bool
) -> None:
    clips = [clip("a", 6_000, 8_000)]
    fixes = snap_cuts(clips, {"a": scene()}, lambda i, c, f, o: window)
    assert (fixes != []) is accepted
    assert windows(clips) == [window if accepted else (6_000, 8_000)]
    # a window that was already in the guard may be snapped without going further into it
    already = [clip("a", 4_050, 8_000)]
    assert snap_cuts(already, {"a": scene()}, lambda i, c, f, o: (4_060, 8_000)) == [
        "cut_snapped:clip_0"
    ]
    assert snap_cuts(already, {"a": scene()}, lambda i, c, f, o: (4_040, 8_000)) == []


# 5e92708f #10 (blind before/after comparison): the clip of scene 34d08525 (file d85750fc) was slid from
# 0-2 000 to 366-2 366 out of the file's opening fade. The source has a dissolve baked in at about
# 1 750-2 200 ms (one dish -> the whole table) INSIDE that one scene (the detector sees no cut
# there: scene 0-4 333), so the slide's 366 ms more tail showed the next picture. The guard of
# the scene's boundaries cannot see it; only a profile of the footage (T4-safe) can.
SCENE_34D0 = {"head": 366, "tail": 200}


def test_5e92708f_clip_10_stays_inside_the_scene_guard_after_the_slide() -> None:
    facts = scene(0, 4_333, file_end=32_433, source="d85750fc", **{"head": 366, "tail": 200})
    clips = [clip("a", 0, 2_000), clip("b", 21_042, 23_042)]
    other = scene(14_542, 23_042, file_end=40_600, source="b965043e")
    assert slide_out_of_dark(clips, {"a": facts, "b": other}) == ["edge_dark_slid:clip_0"]
    low, high = facts.guard_bounds()
    assert windows(clips)[0] == (366, 2_366)
    assert low <= 366 and 2_366 <= high


# ------------------------------------------------------------------ T4-safe: the cut profile
# The profile of scene 34d08525 of file d85750fc (5e92708f #10), made by compute_cut_profile on the
# file's own frames (first 4.3 s): a dish still, action, the file's baked-in dissolve (read as
# "camera"), the whole table in action, still.
PROFILE_34D0: dict[str, Any] = {
    "segments": ((0, 900, "still"), (900, 1900, "action"), (1900, 2300, "camera"))
    + ((2300, 3100, "action"), (3100, 4300, "still")),
    "peaks_ms": (1300, 1800, 2300, 3000),
    "analysed_ms": 4300,
}
# A small profile: action 0-1200 with its peak at 800, then still. (ms from the scene's start)
ACTION_THEN_STILL: dict[str, Any] = {
    "segments": ((0, 1200, "action"), (1200, 3000, "still")),
    "peaks_ms": (800,),
    "analysed_ms": 3000,
}


def profiled(profile: dict[str, Any], start: int = 4_000, end: int = 12_000, **kw: Any) -> Any:
    return scene(start, end, **profile, **kw)


@pytest.mark.parametrize(
    ("here", "mid"),
    [
        pytest.param(0, False, id="at-the-scene-start"),
        pytest.param(900, False, id="at-the-start-of-an-action"),
        pytest.param(1000, True, id="inside-an-action-before-its-last-peak"),
        pytest.param(1900, False, id="where-it-ends"),
        pytest.param(2000, False, id="in-the-camera-stretch"),
        pytest.param(2300, False, id="where-the-next-action-starts"),
        pytest.param(2366, True, id="the-5e92708f-10-end"),
        pytest.param(3050, True, id="last-peak-3000-not-settled"),
        pytest.param(3100, False, id="the-end-of-the-last-action"),
        pytest.param(4301, False, id="past-what-was-measured"),
    ],
)
def test_an_end_inside_an_action_before_its_last_peak_has_settled_is_mid_action(
    here: int, mid: bool
) -> None:
    facts = profiled(PROFILE_34D0, 0, 4_333, file_end=32_433)
    assert (cut_fix.mid_action_span(facts, here) is not None) is mid


def test_an_end_after_the_peak_has_settled_inside_a_long_action_is_not_mid_action() -> None:
    facts = profiled(
        {"segments": ((0, 2_000, "action"),), "peaks_ms": (500,), "analysed_ms": 2_000}
    )
    assert cut_fix.mid_action_span(facts, 4_600) is not None  # 600 < 500 + 150
    assert cut_fix.mid_action_span(facts, 4_700) is None  # 700 >= 650
    no_peak = profiled({"segments": ((0, 2_000, "action"),), "peaks_ms": (), "analysed_ms": 2_000})
    assert cut_fix.mid_action_span(no_peak, 4_600) is None  # an action with no peak: not judged
    assert cut_fix.mid_action_span(scene(), 5_000) is None  # no profile: nothing is said


def snap(clips: list[VideoClip], facts: dict[str, SceneCutFacts], **kw: Any) -> list[str]:
    """The fix codes of the whole rule set with the profile snapper (`clips` updated)."""
    fixed, fixes = fix_cuts(
        clips,
        facts,
        transitions=FORMAT_TRANSITIONS,
        dissolve_ms=DISSOLVE,
        fps=FPS,
        snapper=cut_fix.profile_snapper,
        **kw,
    )
    clips[:] = fixed
    return fixes


def test_a_window_ending_mid_action_slides_to_end_after_it_keeping_its_length() -> None:
    facts = {"a": profiled(ACTION_THEN_STILL)}  # the action ends at 5 200 in the file
    clips = [clip("a", 4_300, 4_900)]  # ends at 900 < 800 + 150
    fixed, fixes = fix_cuts(
        clips,
        facts,
        transitions=FORMAT_TRANSITIONS,
        dissolve_ms=DISSOLVE,
        fps=FPS,
        snapper=cut_fix.profile_snapper,
    )
    assert fixes == ["cut_snapped:clip_0"]
    assert windows(fixed) == [(4_600, 5_200)]  # 300 ms later, the same 600 ms


def test_the_fewer_ms_slide_wins_and_may_end_the_window_before_the_action() -> None:
    profile: dict[str, Any] = {
        "segments": ((0, 1_000, "still"), (1_000, 2_000, "action"), (2_000, 3_000, "still")),
        "peaks_ms": (1_500,),
        "analysed_ms": 3_000,
    }
    facts = {"a": profiled(profile)}
    clips = [clip("a", 4_500, 5_100)]  # ends 100 ms into the action; its end is 900 ms away
    assert snap(clips, facts) == ["cut_snapped:clip_0"]
    assert windows(clips) == [(4_400, 5_000)]  # 100 ms earlier: ends where the action starts


def test_a_slide_over_400_ms_or_out_of_the_guard_is_not_made_and_is_warned_about() -> None:
    far = {"a": profiled(ACTION_THEN_STILL)}
    clips = [clip("a", 4_400, 4_900)]  # 1 200 is 300 ms away, but 4 000 is 900 away: ok after
    assert snap(clips, far) == ["cut_snapped:clip_0"]
    wide: dict[str, Any] = {
        "segments": ((0, 2_000, "action"), (2_000, 3_000, "still")),
        "peaks_ms": (1_900,),
        "analysed_ms": 3_000,
    }
    clips = [clip("a", 4_500, 5_000)]  # the action ends 1 000 ms away, its start 1 000 before
    assert snap(clips, {"a": profiled(wide)}) == ["cut_mid_action:clip_0"]
    assert windows(clips) == [(4_500, 5_000)]  # nothing changed
    assert is_cut_warning("cut_mid_action:clip_0") and is_warning("cut_mid_action:clip_0")
    # at the guard: 100 ms after the scene's start, the way before the action is shut
    near = {"a": profiled(ACTION_THEN_STILL)}
    clips = [clip("a", 4_100, 4_900)]
    assert snap(clips, near) == ["cut_snapped:clip_0"]  # after: 4 900 -> 5 200 is within 400
    only_before: dict[str, Any] = {
        "segments": ((0, 1_000, "still"), (1_000, 3_000, "action")),
        "peaks_ms": (2_900,),
        "analysed_ms": 3_000,
    }
    clips = [clip("a", 4_100, 5_300)]  # 300 ms into the action; before: 4 000 < the guard 4 100
    assert snap(clips, {"a": profiled(only_before)}) == ["cut_mid_action:clip_0"]


def test_a_transition_overlap_after_the_end_stays_inside_the_guard_when_snapping() -> None:
    facts = {"a": profiled(ACTION_THEN_STILL, 4_000, 5_000), "b": scene(source="other")}
    clips = [clip("a", 4_300, 4_900, "dissolve"), clip("b", 5_000, 7_000)]
    # a snap to 4 950 or 5 200 would have the 300 ms of dissolve read to 5 250 or more, past the
    # guard (4 900) and past what the clip read already: not made
    fixes = snap(clips, facts)
    assert "cut_snapped:clip_0" not in fixes and "cut_mid_action:clip_0" in fixes
    assert windows(clips)[0][1] < 4_900  # (the footage rule slid it back: it has 200 ms of room)


def test_a_clip_whose_transition_a_person_just_chose_is_not_snapped_or_warned_about() -> None:
    facts = {"a": profiled(ACTION_THEN_STILL)}
    clips = [clip("a", 4_300, 4_900)]
    assert snap(clips, facts, keep_transitions={0}) == []
    assert windows(clips) == [(4_300, 4_900)]


def test_the_dark_edge_wins_over_a_snap_and_runs_after_it() -> None:
    profile: dict[str, Any] = {
        "segments": ((0, 1_500, "still"), (1_500, 2_500, "action"), (2_500, 6_000, "still")),
        "peaks_ms": (2_000,),
        "analysed_ms": 6_000,
    }
    clips = [clip("a", 100, 2_100)]  # ends in the action; starts in the file's opening fade
    fixes = snap(clips, {"a": scene(0, 6_000, head=600, **profile)})
    assert fixes == ["cut_snapped:clip_0", "edge_dark_slid:clip_0"]
    assert windows(clips) == [(600, 2_600)]  # 400 ms later by the snap, 100 more out of the dark


def trim_all(min_shot_ms: int = 800) -> cut_fix.TrimRules:
    return cut_fix.TrimRules(min_shot_ms, lambda candidate: True)


def facts_34d0() -> dict[str, SceneCutFacts]:
    return {"a": profiled(PROFILE_34D0, 0, 4_333, file_end=32_433, head=366, tail=200)}


def test_5e92708f_10_without_a_trim_the_slide_is_not_made_and_the_fade_is_read() -> None:
    clips = [clip("a", 0, 2_000)]  # ends in the dissolve: not in an action, nothing to snap
    assert cut_fix.mid_action_span(facts_34d0()["a"], 2_000) is None
    fixes = snap(clips, facts_34d0())
    # the slide to 366-2 366 would end in the action of the table (2 300-3 100): not made
    assert fixes == ["edge_dark_kept:clip_0"]
    assert windows(clips) == [(0, 2_000)]


def test_5e92708f_10_is_trimmed_at_its_start_and_reads_no_other_picture() -> None:
    clips = [clip("a", 0, 2_000)]
    fixes = snap(clips, facts_34d0(), trim=trim_all())
    assert fixes == ["edge_dark_trimmed:clip_0"]
    assert windows(clips) == [(366, 2_000)]  # the end stays: no frame of the table comes in
    assert is_cut_warning("edge_dark_trimmed:clip_0") and is_warning("edge_dark_trimmed:clip_0")
    low, _ = facts_34d0()["a"].slide_bounds()
    assert clips[0].source_in_ms >= low  # no frame of the fade, nor held


def test_a_trim_is_the_fallback_only_when_the_slide_is_blocked() -> None:
    free = [clip("a", 500, 1_900)]  # out of the fade already, ends where an action ends
    assert snap(free, facts_34d0(), trim=trim_all()) == []
    plain = {"a": scene(0, 6_000, head=600)}  # no profile: the slide is made as ever
    clips = [clip("a", 0, 2_000)]
    assert snap(clips, plain, trim=trim_all()) == ["edge_dark_slid:clip_0"]
    assert windows(clips) == [(600, 2_600)]
    # a slide that the guard stops 200 ms short of the end of the dark: trimmed instead
    short = {"a": scene(0, 700, head=300)}
    clips = [clip("a", 0, 500)]
    assert snap(clips, short, trim=trim_all(100)) == ["edge_dark_trimmed:clip_0"]
    assert windows(clips) == [(300, 500)]
    clips = [clip("a", 0, 500)]
    assert snap(clips, short) == ["edge_dark_slid:clip_0", "edge_dark_kept:clip_0"]  # no rules
    assert windows(clips) == [(100, 600)]


def test_a_clip_that_would_be_too_short_falls_back_to_no_slide_and_a_warning() -> None:
    clips = [clip("a", 0, 2_000)]  # 366 less is 1 634, under the 1 700 ms the format asks
    assert snap(clips, facts_34d0(), trim=trim_all(1_700)) == ["edge_dark_kept:clip_0"]
    assert windows(clips) == [(0, 2_000)]
    over = [clip("a", 0, 2_000)]  # 366 ms is within MAX_TRIM_MS ...
    assert snap(over, facts_34d0(), trim=trim_all(800)) == ["edge_dark_trimmed:clip_0"]
    far = {"a": profiled(PROFILE_34D0, 0, 4_333, file_end=32_433, head=500)}
    long_dark = [clip("a", 0, 2_000)]  # ... but 500 ms of dark is more than MAX_TRIM_MS
    assert snap(long_dark, far, trim=trim_all()) == ["edge_dark_kept:clip_0"]
    assert windows(long_dark) == [(0, 2_000)]
    refused = cut_fix.TrimRules(800, lambda candidate: False)  # the other tracks cannot follow
    clips = [clip("a", 0, 2_000)]
    assert snap(clips, facts_34d0(), trim=refused) == ["edge_dark_kept:clip_0"]
    assert windows(clips) == [(0, 2_000)]


def test_a_clip_whose_transition_a_person_just_chose_is_never_trimmed() -> None:
    clips = [clip("a", 0, 2_000)]
    fixes = snap(clips, facts_34d0(), trim=trim_all(), keep_transitions={0})
    assert "edge_dark_trimmed:clip_0" not in fixes
    assert windows(clips) == [(366, 2_366)]  # slid as for any clip a person chose a transition for


def test_a_drawn_card_is_never_trimmed() -> None:
    facts = {"a": profiled(PROFILE_34D0, 0, 4_333, file_end=32_433, head=366, animated=True)}
    clips = [clip("a", 0, 2_000)]
    assert snap(clips, facts, trim=trim_all()) == ["edge_dark_kept:clip_0"]


def test_the_profile_of_a_scene_loads_into_its_facts(
    tmp_path: Path, factory: sessionmaker[Session]
) -> None:
    from vian_studio.intelligence.cut_profile import CUT_PROFILE_VERSION

    settings = make_settings(tmp_path)
    source = add_source(settings, factory)
    profile: dict[str, Any] = {
        "version": CUT_PROFILE_VERSION,
        "segments": [[0, 900, "still"], [900, 1900, "action"]],
    }
    profile |= {"peaks_ms": [1300], "analysed_ms": 1900, "good_out_ms": [250]}
    ids = [
        add_scene(settings, factory, source, start_ms=i * 2_000, end_ms=i * 2_000 + 1_900)
        for i in range(3)
    ]
    with factory() as session:
        rows = [session.get(Scene, scene_id) for scene_id in ids]
        assert all(rows)
        rows[0].cut_profile = profile  # type: ignore[union-attr]
        rows[1].cut_profile = {**profile, "version": "cut-profile-v1"}  # type: ignore[union-attr]
        broken = {"version": CUT_PROFILE_VERSION, "segments": "x"}
        rows[2].cut_profile = broken  # type: ignore[union-attr]
        session.commit()
    with factory() as session:
        found = load_scene_cut_facts(session, [str(i) for i in ids])
    first, other_version, bad = (found[str(i)] for i in ids)
    assert first.segments == ((0, 900, "still"), (900, 1900, "action"))
    assert (first.peaks_ms, first.analysed_ms) == ((1300,), 1900)
    for bare in (other_version, bad):
        assert (bare.segments, bare.peaks_ms, bare.analysed_ms) == ((), (), 0)


def test_the_house_rules_plug_the_profile_snapper() -> None:
    from tests.helpers.planning import make_bounds
    from tests.helpers.timelines import make_effect_draft

    draft = make_effect_draft(
        make_bounds(40, length_ms=6000), lambda raw: None, video_format="story"
    )
    first = draft.timeline.tracks.video[0]  # scene-1, 10 000-12 000 ms
    ids = [c.scene_id for c in draft.timeline.tracks.video]
    plain = {sid: SceneCutFacts(f"src-{sid}", 10_000, 16_000, 100_000) for sid in ids}
    action: dict[str, Any] = {
        "segments": ((0, 2_200, "action"),),
        "peaks_ms": (1_900,),
        "analysed_ms": 6_000,
    }
    facts = {**plain, ids[0]: SceneCutFacts("src-0", 10_000, 16_000, 100_000, **action)}
    fixed, fixes = apply_house_rules(draft.timeline, FORMATS["story"], scene_facts=facts)
    assert first.source_out_ms == 12_000
    moved = fixed.tracks.video[0]
    assert (moved.source_in_ms, moved.source_out_ms) == (10_200, 12_200)
    assert "cut_snapped:clip_0" in fixes
    again, more = apply_house_rules(fixed, FORMATS["story"], scene_facts=facts)
    assert not any(code.startswith("cut_") for code in more)  # steady


# ------------------------------------------------------------------ the plug for the cut profile
def test_a_snapper_moves_a_window_inside_its_scene_and_the_dark_still_wins() -> None:
    facts = scene(0, 6_000, head=600)
    clips = [clip("a", 800, 2_800), clip("b", 4_000, 6_000)]
    asked: list[int] = []

    def snapper(index: int, c: VideoClip, f: SceneCutFacts, o: int) -> tuple[int, int] | None:
        asked.append(index)
        return (100, 2_100) if index == 0 else (3_000, 99_000)  # the second is outside the scene

    fixed, fixes = fix_cuts(
        clips,
        {"a": facts, "b": scene(0, 6_000)},
        transitions=FORMAT_TRANSITIONS,
        dissolve_ms=DISSOLVE,
        fps=FPS,
        snapper=snapper,
    )
    assert asked == [0, 1]
    assert fixes[:2] == ["cut_snapped:clip_0", "edge_dark_slid:clip_0"]
    # clip b ends at its scene's end, which has a neighbour after it: 100 ms back (v2a)
    assert windows(fixed) == [(600, 2_600), (3_900, 5_900)]
    assert "cut_end_guarded:clip_1" in fixes
    assert snap_cuts([clip("a", 0, 1_000)], {}, snapper) == []  # no facts: nothing asked


# ------------------------------------------------------------------ T6: the same shot, the flash
def test_a_dissolve_between_two_clips_of_one_shot_becomes_a_cut() -> None:
    clips = [clip("a", 1_000, 3_000, "dissolve"), clip("b", 3_400, 5_000)]
    facts = {"a": scene(source="one"), "b": scene(source="one")}
    assert continuous_cuts(clips, facts) == ["continuous_cut:clip_0"]
    assert clips[0].transition_out == "cut"


@pytest.mark.parametrize(
    ("second", "other"),
    [
        pytest.param((4_000, 5_000), False, id="a-second-later"),
        pytest.param((2_500, 3_500), False, id="before-the-end-is-a-repeat"),
        pytest.param((3_000, 4_000), True, id="another-file"),
    ],
)
def test_other_joins_keep_their_dissolve(second: tuple[int, int], other: bool) -> None:
    clips = [clip("a", 1_000, 3_000, "dissolve"), clip("b", *second)]
    facts = {"a": scene(source="one"), "b": scene(source="two" if other else "one")}
    assert continuous_cuts(clips, facts) == []
    assert clips[0].transition_out == "dissolve"


def test_a_continuing_shot_drops_a_3d_transition_too_and_a_cut_is_left_alone() -> None:
    clips = [clip("a", 1_000, 3_000, "dissolve", t3d="swirl"), clip("b", 3_000, 5_000, "cut")]
    facts = {"a": scene(source="one"), "b": scene(source="one")}
    assert continuous_cuts(clips, facts) == ["continuous_cut:clip_0"]
    assert (clips[0].transition_out, clips[0].transition_3d) == ("cut", None)
    assert continuous_cuts(clips, facts) == []  # steady


def flash() -> tuple[list[VideoClip], dict[str, SceneCutFacts]]:
    clips = [clip("a", 5_000, 7_000), clip("b", 5_000, 7_000)]
    facts = {
        "a": scene(source="one", luma_out=40.0, luma_in=40.0),
        "b": scene(source="two", luma_in=160.0, luma_out=160.0),
    }
    return clips, facts


def test_a_cut_between_very_different_scenes_only_warns() -> None:
    clips, facts = flash()
    assert luma_jump_rule(clips, facts, FORMAT_TRANSITIONS) == ["luma_jump:clip_0"]
    assert clips[0].transition_out == "cut"  # the transition is not changed
    assert is_cut_warning("luma_jump:clip_0")
    assert cut_fix.LUMA_JUMP_MAY_DISSOLVE is False  # waits for the cut profile's edge luma


def test_the_whole_rule_set_leaves_a_flash_a_cut_while_the_dissolve_flag_is_off() -> None:
    clips, facts = flash()
    fixed, fixes = fix_cuts(
        clips, facts, transitions=FORMAT_TRANSITIONS, dissolve_ms=DISSOLVE, fps=FPS
    )
    assert fixes == ["luma_jump:clip_0"]
    assert [c.transition_out for c in fixed] == ["cut", "cut"]


def test_with_the_dissolve_flag_on_a_flash_becomes_a_dissolve_but_not_a_kept_one(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clips, facts = flash()
    assert luma_jump_rule(clips, facts, FORMAT_TRANSITIONS, may_dissolve=True) == [
        "luma_jump_dissolve:clip_0"
    ]
    assert clips[0].transition_out == "dissolve"
    clips, facts = flash()
    assert luma_jump_rule(clips, facts, FORMAT_TRANSITIONS, may_dissolve=True, keep={0}) == [
        "luma_jump:clip_0"
    ]
    assert clips[0].transition_out == "cut"  # the person's own transition stays
    monkeypatch.setattr(cut_fix, "LUMA_JUMP_MAY_DISSOLVE", True)  # what fix_cuts reads
    clips, facts = flash()
    _, fixes = fix_cuts(clips, facts, transitions=FORMAT_TRANSITIONS, dissolve_ms=DISSOLVE, fps=FPS)
    assert fixes == ["luma_jump_dissolve:clip_0"]


def test_a_flash_in_a_format_without_dissolve_or_with_a_drawn_card_only_warns() -> None:
    clips, facts = flash()
    assert luma_jump_rule(clips, facts, ("cut", "fade_black"), may_dissolve=True) == [
        "luma_jump:clip_0"
    ]
    assert clips[0].transition_out == "cut"
    card = {"a": facts["a"], "b": scene(luma_in=160.0, luma_out=160.0, animated=True)}
    assert luma_jump_rule(clips, card, FORMAT_TRANSITIONS, may_dissolve=True) == [
        "luma_jump:clip_0"
    ]
    assert clips[0].transition_out == "cut"  # the owner decides where a drawn card's dark is made


def test_a_small_step_an_unmeasured_scene_and_a_soft_join_are_no_flash() -> None:
    near = {"a": scene(luma_out=100.0, luma_in=100.0), "b": scene(luma_in=139.0, luma_out=139.0)}
    unknown = {"a": scene(), "b": scene(luma_in=200.0)}
    for facts in (near, unknown):
        clips = [clip("a", 1_000, 3_000), clip("b", 1_000, 3_000)]
        assert luma_jump_rule(clips, facts, FORMAT_TRANSITIONS) == []
    clips = [clip("a", 1_000, 3_000, "fade_black"), clip("b", 1_000, 3_000)]
    far = {"a": scene(luma_out=10.0), "b": scene(luma_in=200.0)}
    assert luma_jump_rule(clips, far, FORMAT_TRANSITIONS) == []


def test_a_jump_cut_is_the_same_source_cut_to_again_within_three_seconds() -> None:
    facts = {"a": scene(source="one"), "b": scene(source="one"), "c": scene(source="two")}
    near = [clip("a", 1_000, 3_000), clip("b", 4_500, 6_000)]
    assert jump_cut_warnings(near, facts) == ["jump_cut:clip_0"]
    assert is_cut_warning("jump_cut:clip_0")
    assert jump_cut_warnings([clip("a", 1_000, 3_000), clip("b", 3_400, 5_000)], facts) == []
    assert jump_cut_warnings([clip("a", 1_000, 3_000), clip("b", 6_100, 7_000)], facts) == []
    assert jump_cut_warnings([clip("a", 1_000, 3_000), clip("c", 4_500, 6_000)], facts) == []
    assert jump_cut_warnings([clip("a", 5_000, 7_000), clip("b", 1_000, 3_000)], facts) == [
        "jump_cut:clip_0"
    ]  # the same stretch again, backwards


def test_a_known_change_of_shot_size_is_no_jump_cut() -> None:
    clips = [clip("a", 1_000, 3_000), clip("b", 4_500, 6_000)]
    sized = {"a": scene(source="one", shot_size="can"), "b": scene(source="one", shot_size="toan")}
    assert jump_cut_warnings(clips, sized) == []
    same = {"a": scene(source="one", shot_size="can"), "b": scene(source="one", shot_size="can")}
    assert jump_cut_warnings(clips, same) == ["jump_cut:clip_0"]


def test_a_continuing_shot_the_person_just_chose_a_transition_for_is_only_warned_about() -> None:
    clips = [clip("a", 1_000, 3_000, "dissolve"), clip("b", 3_400, 5_000, "dissolve")]
    facts = {"a": scene(source="one"), "b": scene(source="one")}
    assert continuous_cuts(clips, facts, keep={0}) == ["continuous_cut_kept:clip_0"]
    assert [c.transition_out for c in clips] == ["dissolve", "dissolve"]
    assert is_cut_warning("continuous_cut_kept:clip_0")
    assert is_warning("continuous_cut_kept:clip_0")
    assert continuous_cuts(clips, facts, keep={1}) == ["continuous_cut:clip_0"]  # not this clip's
    assert clips[0].transition_out == "cut"


# ------------------------------------------------------------------ T5: a transition has footage
def overlaps(clips: list[VideoClip], facts: dict[str, SceneCutFacts]) -> list[int]:
    """What the render draws (`effective_overlaps`)."""
    return effective_overlaps(clips, DISSOLVE, {k: asset(v) for k, v in facts.items()}, FPS)


def test_the_window_slides_back_for_the_footage_a_dissolve_needs() -> None:
    facts = {"a": scene(), "b": scene()}  # readable 4067-11933, inside the guard 4100-11900
    clips = [clip("a", 9_000, 11_800, "dissolve"), clip("b", 5_000, 7_000)]
    assert overlaps(clips, facts) == [133, 0]  # the render shortens it to what it may read
    assert fit_transition_footage(clips, facts, DISSOLVE, FPS) == ["transition_footage_slid:clip_0"]
    assert windows(clips)[0] == (8_800, 11_600)  # the same 2 800 ms, 200 ms earlier: 300 ms read
    # after it end exactly at the guard (11 900)
    assert clips[0].transition_out == "dissolve"
    assert overlaps(clips, facts) == [DISSOLVE, 0]  # the planned overlap
    assert fit_transition_footage(clips, facts, DISSOLVE, FPS) == []  # steady


def test_no_room_to_slide_makes_the_cut_the_timeline_already_is() -> None:
    facts = {"a": scene(), "b": scene()}
    clips = [clip("a", 4_067, 11_900, "dissolve"), clip("b", 5_000, 7_000)]
    assert overlaps(clips, facts) == [0, 0]  # the render drew a silent hard cut
    assert fit_transition_footage(clips, facts, DISSOLVE, FPS) == ["transition_no_footage:clip_0"]
    assert (clips[0].transition_out, windows(clips)[0]) == ("cut", (4_067, 11_900))
    assert is_cut_warning("transition_no_footage:clip_0")
    assert overlaps(clips, facts) == clip_overlaps(clips, DISSOLVE) == [0, 0]  # timeline = video


def test_a_transition_the_person_chose_is_slid_for_but_never_made_a_cut() -> None:
    facts = {"a": scene(), "b": scene()}
    sliding = [clip("a", 9_000, 11_800, "dissolve"), clip("b", 5_000, 7_000)]
    assert fit_transition_footage(sliding, facts, DISSOLVE, FPS, keep={0}) == [
        "transition_footage_slid:clip_0"
    ]  # the window moves, the transition is the person's
    assert sliding[0].transition_out == "dissolve"
    tight = [clip("a", 4_067, 11_900, "dissolve"), clip("b", 5_000, 7_000)]
    assert fit_transition_footage(tight, facts, DISSOLVE, FPS, keep={0}) == [
        "transition_no_footage_kept:clip_0"
    ]
    assert (tight[0].transition_out, windows(tight)[0]) == ("dissolve", (4_067, 11_900))
    assert is_warning("transition_no_footage_kept:clip_0")
    assert is_cut_warning("transition_no_footage_kept:clip_0")


def test_a_join_that_slides_part_of_the_way_stays_a_shortened_transition() -> None:
    facts = {"a": scene(), "b": scene()}
    clips = [clip("a", 4_300, 11_900, "dissolve"), clip("b", 5_000, 7_000)]
    assert fit_transition_footage(clips, facts, DISSOLVE, FPS) == ["transition_footage_slid:clip_0"]
    assert clips[0].transition_out == "dissolve"
    assert windows(clips)[0] == (4_100, 11_700)  # as far back as the guard after the scene's start
    # the render may read to 11 933, the guard stops the plan at 11 900: 200 ms it can count on
    assert overlaps(clips, facts) == [233, 0]  # the render shortens it, no silent cut


def test_a_scene_with_enough_footage_a_cut_and_the_last_clip_are_untouched() -> None:
    facts = {"a": scene(), "b": scene()}
    clips = [clip("a", 5_000, 7_000, "dissolve"), clip("b", 11_900, 11_950, "dissolve")]
    before = list(clips)
    assert fit_transition_footage(clips, facts, DISSOLVE, FPS) == []
    cuts = [clip("a", 9_000, 11_990, "cut"), clip("b", 5_000, 7_000)]
    assert fit_transition_footage(cuts, facts, DISSOLVE, FPS) == []
    assert clips == before


def test_a_scene_at_the_end_of_a_file_slides_clear_of_the_ending_dark_for_the_overlap() -> None:
    facts = {"a": scene(24_000, FILE, tail=500), "b": scene()}
    clips = [clip("a", 26_000, 29_000, "dissolve"), clip("b", 5_000, 7_000)]
    # 29 000 + 300 stays clear of the ending dark (29 500 on): nothing to do
    assert fit_transition_footage(clips, facts, DISSOLVE, FPS) == []
    late = [clip("a", 26_800, 29_700, "dissolve"), clip("b", 5_000, 7_000)]
    assert fix_cuts(late, facts, transitions=FORMAT_TRANSITIONS, dissolve_ms=DISSOLVE, fps=FPS)[
        1
    ] == ["edge_dark_slid:clip_0", "transition_footage_slid:clip_0"]


@pytest.mark.parametrize("name", sorted(CUSTOM_TRANSITIONS))
def test_a_custom_transition_gets_the_footage_it_is_planned_with(name: str) -> None:
    facts = {"a": scene(), "b": scene()}  # readable 4067-11933
    clips = [clip("a", 8_883, 11_883, name), clip("b", 5_000, 8_000)]  # 50 ms left after the window
    unknown = {k: ClipAsset(Path("x"), True) for k in facts}
    known = {k: asset(v) for k, v in facts.items()}
    planned = transition_joins(clips, DISSOLVE, unknown, FPS)[0]
    assert planned.custom is not None
    short = transition_joins(clips, DISSOLVE, known, FPS)[0]
    assert short.custom is None  # the render would draw its fallback or a cut
    assert fit_transition_footage(clips, facts, DISSOLVE, FPS) == ["transition_footage_slid:clip_0"]
    assert clips[0].transition_out == name
    joins = transition_joins(clips, DISSOLVE, known, FPS)
    assert (joins[0].custom, joins[0].overlap_ms) == (planned.custom, planned.overlap_ms)
    assert joins[0].warning is None
    assert (
        clips[0].source_out_ms == 11_900 - planned.overlap_ms
    )  # what it overlaps ends at the guard


# The 4 transitions of timeline ad76568d (render ad76568d, seam audit): #3 dissolve, #6 blur,
# #7 circle_open, #10 dissolve each lay on a scene used from start to end, so the render drew
# hard cuts the timeline did not say. (scene, source file, window, scene bounds, file length)
AD76 = [
    ("a0", "f1", (2_042, 4_083), "cut", (2_042, 4_083), 58_867),
    ("a1", "f2", (16_125, 17_833), "cut", (16_125, 17_833), 62_267),
    ("a2", "f3", (1_917, 4_250), "dissolve", (1_917, 4_250), 54_567),
    ("a3", "f1", (22_000, 23_875), "cut", (22_000, 23_875), 58_867),
    ("a4", "f4", (25_167, 27_292), "cut", (25_167, 27_292), 40_083),
    ("a5", "f1", (38_667, 40_667), "blur", (38_667, 40_667), 58_867),
    ("a6", "f3", (9_333, 11_542), "circle_open", (9_333, 11_542), 54_567),
    ("a7", "f5", (19_792, 22_792), "cut", (19_792, 22_917), 53_833),
    ("a8", "f6", (20_000, 23_000), "cut", (18_750, 28_167), 28_200),
    ("a9", "f7", (34_000, 35_917), "dissolve", (34_000, 35_917), 48_767),
    ("a10", "f8", (15_708, 17_958), "cut", (15_708, 17_958), 18_194),
    ("a11", "f9", (51_417, 53_042), "cut", (51_417, 53_042), 80_633),
]


def ad76_timeline() -> tuple[list[VideoClip], dict[str, SceneCutFacts]]:
    clips = [clip(sid, *win, transition) for sid, _, win, transition, _, _ in AD76]
    facts = {sid: scene(*bounds, source=src, file_end=end) for sid, src, _, _, bounds, end in AD76}
    return clips, facts


def test_the_four_silent_cuts_of_ad76568d_are_cuts_in_the_timeline_too() -> None:
    clips, facts = ad76_timeline()
    drawn = overlaps(clips, facts)
    planned = clip_overlaps(clips, DISSOLVE)
    silent = [i for i, (a, b) in enumerate(zip(planned, drawn, strict=True)) if a != b]
    assert silent == [2, 5, 6, 9]  # clips 3, 6, 7, 10 of the audit (counted from 1)
    # the render says so now
    joins = transition_joins(clips, DISSOLVE, {k: asset(v) for k, v in facts.items()}, FPS)
    said = [i for i, j in enumerate(joins) if j.warning and "transition_no_footage" in j.warning]
    assert said == silent

    fixed, fixes = fix_cuts(
        clips, facts, transitions=FORMAT_TRANSITIONS, dissolve_ms=DISSOLVE, fps=FPS
    )
    assert fixes == [f"transition_no_footage:clip_{i}" for i in silent]
    assert [c.transition_out for c in fixed if c.transition_out != "cut"] == []
    assert windows(fixed) == windows(clips)  # a whole scene has no room to slide
    assert overlaps(fixed, facts) == clip_overlaps(fixed, DISSOLVE)  # timeline = video
    assert [
        j.warning
        for j in transition_joins(fixed, DISSOLVE, {k: asset(v) for k, v in facts.items()}, FPS)
    ] == [None] * 12


# ------------------------------------------------------------------ the house rules and the library
def test_the_house_rules_run_the_cut_fixes_only_with_scene_facts() -> None:
    from tests.helpers.planning import make_bounds
    from tests.helpers.timelines import make_effect_draft

    bounds = make_bounds(40, length_ms=6000)  # scenes run 10 000-16 000 ms of their source

    def edit(raw: dict[str, Any]) -> None:
        video = raw["timeline"]["tracks"]["video"]
        video[0].update(motion="zoom_in", transition_out="dissolve")  # scene-1, 10 000-12 000 ms

    draft = make_effect_draft(bounds, edit, video_format="story")
    ids = [c.scene_id for c in draft.timeline.tracks.video]
    # (the scenes run 1 s further each way than the clips use: no clip touches a guard)
    roomy = {sid: SceneCutFacts(f"src-{sid}", 9_000, 17_000, 100_000) for sid in ids}
    # scene-1 is only the 2 s the clip uses: the dissolve into clip 1 has nothing to overlap
    tight = {**roomy, ids[0]: SceneCutFacts("src-0", 10_000, 12_000, 100_000)}

    plain, plain_fixes = apply_house_rules(draft.timeline, FORMATS["story"])
    assert plain.tracks.video[0].transition_out == "dissolve"
    assert not any(code.endswith(":clip_0") for code in plain_fixes)  # (only a text is lengthened)

    same, same_fixes = apply_house_rules(draft.timeline, FORMATS["story"], scene_facts=roomy)
    assert same == plain and same_fixes == plain_fixes

    fixed, fixes = apply_house_rules(draft.timeline, FORMATS["story"], scene_facts=tight)
    assert [code for code in fixes if code not in plain_fixes] == ["transition_no_footage:clip_0"]
    assert fixed.tracks.video[0].transition_out == "cut"
    assert fixed.tracks.video[0].duration_ms == plain.tracks.video[0].duration_ms
    assert fixed.tracks.video[1:] == plain.tracks.video[1:]
    assert is_warning("transition_no_footage:clip_0") and not is_warning("continuous_cut:clip_0")


@pytest.fixture
def factory(tmp_path: Path) -> sessionmaker[Session]:
    return make_factory(make_settings(tmp_path))


def test_the_facts_of_a_scene_come_from_its_source_and_its_stored_dark(
    tmp_path: Path, factory: sessionmaker[Session]
) -> None:
    settings = make_settings(tmp_path)
    source = add_source(settings, factory)
    dark = EdgeDark(head_hard_ms=0, tail_hard_ms=34, head_soft_ms=600, tail_soft_ms=467)
    with factory() as session:
        row = session.get(SourceVideo, source)
        assert row is not None
        row.duration_ms = 20_000
        row.origin = "animated"
        row.extracted_meta = {"edge_dark": edge_dark_meta(dark)}
        session.commit()
    inside = add_scene(
        settings, factory, source, start_ms=0, end_ms=5_000, scores=quality(brightness=0.5)
    )
    bare = add_source(settings, factory)
    other = add_scene(settings, factory, bare, start_ms=1_000, end_ms=2_000, scores={})
    with factory() as session:
        found = load_scene_cut_facts(
            session, [str(inside), str(other), "not-an-id", str(uuid.uuid4())]
        )
    assert sorted(found) == sorted([str(inside), str(other)])
    facts = found[str(inside)]
    assert (facts.start_ms, facts.end_ms, facts.file_end_ms) == (0, 5_000, 20_000)
    assert (facts.head_dark_ms, facts.tail_dark_ms) == (600, 467)
    assert facts.animated is True
    assert facts.luma_in == facts.luma_out == pytest.approx(127.5)
    assert facts.source_id == str(source)
    unmeasured = found[str(other)]
    assert (unmeasured.head_dark_ms, unmeasured.tail_dark_ms) == (0, 0)
    assert (unmeasured.luma_in, unmeasured.animated) == (None, False)
    assert cut_fix.CUT_CODES >= {"edge_dark_slid", "jump_cut"}


def test_every_cut_code_has_its_own_words_for_staff() -> None:
    from vian_studio.planning.timeline_edit import fix_message

    generic = fix_message("no_such_code:clip_2")
    for code in sorted(cut_fix.CUT_CODES):
        message = fix_message(f"{code}:clip_2")
        assert message != generic, code
        assert "cảnh 3" in message.lower(), code


# ------------------------------------------------------------------ T4-safe b': the clip is shorter
VOICE = {
    "enabled": True,
    "script": "Cơm nóng, canh ngọt.",
    "voice_profile_id": None,
    "start_ms": 5_000,
    "max_duration_ms": 8_000,
}


def trimmed_story(**kw: Any) -> tuple[Any, dict[str, SceneCutFacts], Any]:
    """A story draft whose clip 0 (scene-1, 0-2 000 of its file) opens on a 366 ms fade and whose
    slide would end in an action: the numbers of 5e92708f #10."""
    from tests.helpers.planning import make_bounds
    from tests.helpers.timelines import make_effect_draft

    bounds = make_bounds(40, start_ms=0, length_ms=6_000)
    draft = make_effect_draft(bounds, lambda raw: None, video_format="story", **kw)
    ids = [c.scene_id for c in draft.timeline.tracks.video]
    facts = {sid: SceneCutFacts(f"src-{sid}", 0, 6_000, 100_000) for sid in ids}
    facts[ids[0]] = SceneCutFacts("src-0", 0, 6_000, 100_000, head_dark_ms=366, **PROFILE_34D0)
    return draft, facts, bounds


def context_for(bounds: Any) -> Any:
    from tests.helpers.timelines import NEUTRAL_MENU_TERMS, verified_checker

    from vian_studio.planning.schemas import PlanningContext

    return PlanningContext(
        pillar="food_craving",
        concept_id="concept-1",
        scenes=bounds,
        evidence_refs=frozenset(f"scene_text:{scene_id}" for scene_id in bounds),
        dish_checker=verified_checker,
        menu_terms=NEUTRAL_MENU_TERMS,
        voiceover_allowed=True,
        video_format="story",
    )


def test_a_trimmed_clip_moves_every_track_after_it_and_the_whole_still_validates() -> None:
    from vian_studio.planning.schemas import TimelineDraft, validate_output

    draft, facts, bounds = trimmed_story(voiceover=VOICE)
    old = draft.timeline
    assert old.tracks.video[0].duration_ms == 2_000 and old.duration_ms == 28_000
    new, fixes = apply_house_rules(old, FORMATS["story"], scene_facts=facts)
    assert "edge_dark_trimmed:clip_0" in fixes
    first = new.tracks.video[0]
    assert (first.source_in_ms, first.source_out_ms) == (366, 2_000)
    assert new.duration_ms == old.duration_ms - 366 == 27_634  # exactly the cut
    assert new.target_duration_ms == old.target_duration_ms - 366
    starts = [c.timeline_in_ms for c in new.tracks.video]
    assert starts == [0, 1_634] + [s - 366 for s in (6_000, 11_000, 16_000, 20_000, 25_000)]
    assert all(0 <= t.start_ms < t.end_ms <= new.duration_ms for t in new.tracks.text)
    assert new.tracks.audio.voiceover.start_ms == 5_000 - 366  # after the cut: moves up
    # the beats follow, and the whole answer is still valid (clips contiguous, beats, texts, vo)
    beats = cut_fix.retimed_beats(draft.beats, old, new)
    assert (beats[0].start_ms, beats[-1].end_ms) == (0, new.duration_ms)
    answer = {
        "beats": [b.model_dump(mode="json") for b in beats],
        "timeline": new.model_dump(mode="json"),
    }
    validate_output(TimelineDraft, answer, context_for(bounds))


def test_a_text_after_the_trimmed_clip_moves_up_with_it() -> None:
    draft, facts, _ = trimmed_story()
    old = draft.timeline
    text = old.tracks.text[-1].model_copy(update={"start_ms": 20_000, "end_ms": 23_000})
    old = old.model_copy(update={"tracks": old.tracks.model_copy(update={"text": [text]})})
    moved = cut_fix.time_map(
        old.tracks.video,
        [
            c if i else c.model_copy(update={"source_in_ms": 366})
            for i, c in enumerate(old.tracks.video)
        ],
    )
    assert (moved(1_000), moved(1_634), moved(2_000), moved(2_100), moved(23_000)) == (
        1_000,
        1_634,
        1_634,
        1_734,
        22_634,
    )  # inside the cut part: where the cut begins; after it: 366 earlier
    shifted = cut_fix.shifted_texts([text], moved)
    assert shifted is not None and (shifted[0].start_ms, shifted[0].end_ms) == (19_634, 22_634)


def test_a_trim_the_voice_over_could_not_follow_is_not_made() -> None:
    draft, _, _ = trimmed_story(voiceover=VOICE)
    old = draft.timeline
    video = [
        *old.tracks.video[:-1],
        old.tracks.video[-1].model_copy(
            update={"source_out_ms": old.tracks.video[-1].source_out_ms - 1_200}
        ),
    ]
    tight = old.model_copy(
        update={
            "target_duration_ms": 26_800,
            "tracks": old.tracks.model_copy(update={"video": video}),
        }
    )
    assert tight.duration_ms == 26_800  # 30 % is 8 040: the 8 000 ms of voice-over fit
    rules = cut_fix.trim_rules(video, tight.tracks.text, tight, FORMATS["story"])

    def cut(ms: int) -> list[VideoClip]:
        return [video[0].model_copy(update={"source_in_ms": ms}), *video[1:]]

    assert rules.allows(cut(100))  # 26 700 ms: 30 % is 8 010
    assert rules.allows(cut(366)) is False  # 26 434 ms: 30 % is 7 930, under 8 000
    # at the level of the house rules: no trim, so no slide into the action either
    draft, facts, _ = trimmed_story(voiceover={**VOICE, "max_duration_ms": 8_000})
    plain, plain_fixes = apply_house_rules(draft.timeline, FORMATS["story"], scene_facts=facts)
    assert "edge_dark_trimmed:clip_0" in plain_fixes  # 28 000 ms: 8 400 is the limit: it fits


def test_a_trim_that_leaves_a_text_no_time_is_not_made() -> None:
    from vian_studio.planning.schemas import TextOverlay

    draft, facts, _ = trimmed_story()
    old = draft.timeline
    inside = TextOverlay(text="Món nóng", start_ms=1_700, end_ms=1_900, style="body")
    rules = cut_fix.trim_rules(old.tracks.video, [inside], old, FORMATS["story"])
    after = [old.tracks.video[0].model_copy(update={"source_in_ms": 366}), *old.tracks.video[1:]]
    assert rules.allows(after) is False  # the text lay in the 366 ms that go
    elsewhere = TextOverlay(text="Món nóng", start_ms=3_000, end_ms=5_000, style="body")
    assert cut_fix.trim_rules(old.tracks.video, [elsewhere], old, FORMATS["story"]).allows(after)


def test_a_trim_may_not_take_the_video_under_the_formats_shortest_length() -> None:
    draft, _, _ = trimmed_story()
    old = draft.timeline

    def video_of(total: int) -> list[VideoClip]:
        """The clips of the draft with the second one as long as makes `total` ms."""
        clips = list(old.tracks.video)
        rest = total - clips[0].duration_ms - sum(c.duration_ms for c in clips[2:])
        clips[1] = clips[1].model_copy(update={"source_out_ms": clips[1].source_in_ms + rest})
        return clips

    for total, allowed in ((15_200, False), (15_400, True), (14_000, True)):
        video = video_of(total)
        timeline = old.model_copy(
            update={
                "target_duration_ms": total,
                "tracks": old.tracks.model_copy(update={"video": video}),
            }
        )
        rules = cut_fix.trim_rules(video, [], timeline, FORMATS["story"])
        trimmed = [video[0].model_copy(update={"source_in_ms": 366}), *video[1:]]
        # 15 000 ms is the shortest story: 15 200 - 366 is under it, 15 400 - 366 is not, and
        # a video that was under it already is not made worse by a rule that cannot mend it
        assert rules.allows(trimmed) is allowed, total


def test_a_clip_with_effects_that_need_its_length_is_not_trimmed() -> None:
    draft, facts, _ = trimmed_story()
    old = draft.timeline
    steam = old.tracks.video[0].model_copy(update={"steam": True})  # 2 000 ms: steam needs 1 500
    after = [steam.model_copy(update={"source_in_ms": 366 + 500}), *old.tracks.video[1:]]
    rules = cut_fix.trim_rules(
        [steam, *old.tracks.video[1:]], old.tracks.text, old, FORMATS["story"]
    )
    assert rules.allows(after) is False  # 1 134 ms left
    ok = [steam.model_copy(update={"source_in_ms": 366}), *old.tracks.video[1:]]
    assert rules.allows(ok)  # 1 634 ms
    collage = old.tracks.video[0].model_copy(update={"layout": "split2"})
    cut = [collage.model_copy(update={"source_in_ms": 366}), *old.tracks.video[1:]]
    assert (
        cut_fix.trim_rules([collage, *old.tracks.video[1:]], [], old, FORMATS["story"]).allows(cut)
        is False
    )


# ------------------------------------------------------------------ T4-safe v2a
# A-new clip 10 and B-new clip 0 of a new-script test: the AI cut at the very end of the scene, and the
# profile (rounded up to whole 100 ms frames) said the action went on past it.
END_OF_SCENE_A = {  # scene 2 583 ms long, action 0-2 600, last peak 2 200
    "segments": ((0, 2_600, "action"),),
    "peaks_ms": (2_200,),
    "analysed_ms": 2_600,
}
END_OF_SCENE_B = {  # scene 1 750 ms long, action 1 200-1 800, peak 1 700
    "segments": ((0, 1_200, "still"), (1_200, 1_800, "action")),
    "peaks_ms": (1_700,),
    "analysed_ms": 1_800,
}


def test_a_cut_at_the_very_end_of_the_scene_is_not_in_the_middle_of_its_action() -> None:
    a = profiled(END_OF_SCENE_A, 4_000, 4_000 + 2_583)
    b = profiled(END_OF_SCENE_B, 4_000, 4_000 + 1_750)
    assert cut_fix.mid_action_span(a, 4_000 + 2_583) is None  # the end of the scene
    assert cut_fix.mid_action_span(b, 4_000 + 1_750) is None
    assert cut_fix.mid_action_span(b, 4_000 + 1_800) is None  # (past the end: no such cut)
    # a real one is still told: 100 ms before the end of B, its peak 1 700 + 150 not yet settled
    assert cut_fix.mid_action_span(b, 4_000 + 1_650) == (5_200, 5_750)  # the action, as clamped
    assert cut_fix.mid_action_span(b, 4_000 + 1_740) == (5_200, 5_750)
    assert cut_fix.mid_action_span(a, 4_000 + 2_100) == (4_000, 6_583)  # before the peak 2 200


def test_the_cut_fixes_do_not_warn_of_the_end_of_the_scene_but_still_of_a_real_one() -> None:
    a = profiled(END_OF_SCENE_A, 4_000, 4_000 + 2_583, file_end=40_000)
    clips = [clip("a", 4_000 + 1_583, 4_000 + 2_583)]
    fixes = snap(clips, {"a": a}, trim=trim_all(300))
    # pulled 100 ms out of the guard (v2a); 2 483 is past the peak 2 200 + 150: no warning
    assert fixes == ["cut_end_guarded:clip_0"]
    assert windows(clips) == [(5_483, 6_483)]
    real = [clip("a", 4_000 + 1_100, 4_000 + 2_300)]  # before the peak settled: slid ...
    assert snap(real, {"a": a}, trim=trim_all(300)) == ["cut_snapped:clip_0"]
    # to where the peak has settled (2 200 + 150), not to the scene's end, which is in the guard
    assert windows(real) == [(5_150, 6_350)]
    late = [clip("a", 4_000 + 1_400, 4_000 + 2_450)]  # already past the peak + 150: as it is
    assert snap(late, {"a": a}, trim=trim_all(300)) == []
    stuck = [clip("a", 4_000 + 900, 4_000 + 1_100)]  # 1 250 ms from the settled peak: too far
    assert snap(stuck, {"a": a}, trim=trim_all(100)) == ["cut_mid_action:clip_0"]
    far = profiled(END_OF_SCENE_A, 4_000, 4_000 + 2_583, file_end=40_000)
    only = [clip("a", 4_000, 4_000 + 1_000)]
    assert "cut_mid_action:clip_0" in snap(only, {"a": far}, trim=trim_all(300))  # 1 000: in it


def test_a_clip_ending_inside_the_guard_of_a_neighbouring_shot_is_slid_back() -> None:
    facts = {"a": scene(4_000, 12_000)}  # the file goes on after 12 000: a shot follows
    clips = [clip("a", 9_900, 12_000)]
    assert cut_fix.guard_cuts(clips, facts) == ["cut_end_guarded:clip_0"]
    assert windows(clips) == [(9_800, 11_900)]  # the same 2 100 ms, 100 ms earlier
    assert cut_fix.guard_cuts(clips, facts) == []  # steady
    edge = [clip("a", 9_000, 11_900)]
    assert cut_fix.guard_cuts(edge, facts) == []  # on the guard itself: nothing
    at_file_end = {"a": scene(4_000, FILE)}  # no shot after the scene: nothing to guard
    last = [clip("a", 20_000, FILE)]
    assert cut_fix.guard_cuts(last, at_file_end) == []


def test_the_transition_overlap_read_after_the_end_counts_for_the_guard() -> None:
    facts = {"a": scene(4_000, 12_000), "b": scene(source="other")}
    clips = [clip("a", 9_000, 11_950, "dissolve"), clip("b", 5_000, 7_000)]
    overlaps = cut_fix.planned_overlaps(clips, DISSOLVE, FPS, DISSOLVE)
    assert overlaps[0] == 300
    assert cut_fix.guard_cuts(clips, facts, overlaps) == ["cut_end_guarded:clip_0"]
    assert windows(clips)[0] == (8_650, 11_600)  # 11 600 + 300 = the guard 11 900
    clean = [clip("a", 9_000, 11_500, "dissolve"), clip("b", 5_000, 7_000)]
    assert cut_fix.guard_cuts(clean, facts, overlaps) == []  # its end is out of the guard


def test_no_room_to_slide_makes_the_clip_shorter_by_at_most_100_ms() -> None:
    facts = {"a": scene(4_000, 12_000)}
    full = [clip("a", 4_100, 12_000)]  # starts at the guard: no way back
    assert cut_fix.guard_cuts(list(full), facts) == []  # without trim rules: left
    clips = list(full)
    fixes = cut_fix.guard_cuts(clips, facts, trim=trim_all())
    assert fixes == ["cut_end_guarded:clip_0", "cut_guard_trimmed:clip_0"]
    assert windows(clips) == [(4_100, 11_900)]  # the start stays, the end moves 100 ms
    assert is_cut_warning("cut_guard_trimmed:clip_0")
    short = list(full)
    assert cut_fix.guard_cuts(short, facts, trim=trim_all(7_900)) == []  # under the shortest shot
    refused = cut_fix.TrimRules(800, lambda candidate: False)
    assert cut_fix.guard_cuts(list(full), facts, trim=refused) == []
    slid_dissolve = [clip("a", 4_100, 11_950, "dissolve")]  # 350 ms to take: more than 100
    assert cut_fix.guard_cuts(slid_dissolve, facts, [300], trim_all()) == []


def test_a_clip_beginning_inside_the_guard_of_the_shot_before_is_slid_forward() -> None:
    facts = {"a": scene(4_000, 12_000)}
    clips = [clip("a", 4_000, 6_000)]
    assert cut_fix.guard_cuts(clips, facts) == ["cut_start_guarded:clip_0"]
    assert windows(clips) == [(4_100, 6_100)]
    first = {"a": scene(0, 12_000)}  # the file's own start: no shot before it
    assert cut_fix.guard_cuts([clip("a", 0, 2_000)], first) == []
    whole = [clip("a", 4_000, 12_000)]  # both ends: nothing to slide, 100 ms to take at each
    fixes = cut_fix.guard_cuts(whole, facts, trim=trim_all())
    assert fixes == [
        "cut_end_guarded:clip_0",
        "cut_start_guarded:clip_0",
        "cut_guard_trimmed:clip_0",
    ]
    assert windows(whole) == [(4_100, 11_900)]


def test_a_kept_clip_and_a_drawn_card_are_not_guarded() -> None:
    clips = [clip("a", 9_900, 12_000)]
    assert cut_fix.guard_cuts(clips, {"a": scene(4_000, 12_000)}, keep={0}) == []
    assert cut_fix.guard_cuts(clips, {"a": scene(4_000, 12_000, animated=True)}) == []
    assert windows(clips) == [(9_900, 12_000)]


def test_the_guard_trim_moves_every_track_after_the_clip_like_the_dark_trim() -> None:
    from tests.helpers.planning import make_bounds
    from tests.helpers.timelines import make_effect_draft

    from vian_studio.planning.schemas import TimelineDraft, validate_output

    bounds = make_bounds(40, length_ms=6_000)  # scenes 10 000-16 000; the clips start at 10 000
    draft = make_effect_draft(bounds, lambda raw: None, video_format="story")
    old = draft.timeline
    ids = [c.scene_id for c in old.tracks.video]
    facts = {sid: SceneCutFacts(f"src-{sid}", 9_000, 17_000, 100_000) for sid in ids}
    first = old.tracks.video[0]  # 10 000-12 000: the scene is exactly that
    facts[ids[0]] = SceneCutFacts("src-0", first.source_in_ms, first.source_out_ms, 100_000)
    new, fixes = apply_house_rules(old, FORMATS["story"], scene_facts=facts)
    assert {
        "cut_start_guarded:clip_0",
        "cut_end_guarded:clip_0",
        "cut_guard_trimmed:clip_0",
    } <= set(fixes)
    moved = new.tracks.video[0]
    assert (moved.source_in_ms, moved.source_out_ms) == (10_100, 11_900)
    assert new.duration_ms == old.duration_ms - 200
    assert new.target_duration_ms == old.target_duration_ms - 200
    assert new.tracks.video[1].timeline_in_ms == 1_800
    beats = cut_fix.retimed_beats(draft.beats, old, new)
    answer = {
        "beats": [b.model_dump(mode="json") for b in beats],
        "timeline": new.model_dump(mode="json"),
    }
    validate_output(TimelineDraft, answer, context_for(bounds))


def test_the_renders_edge_guard_and_the_cut_guard_do_not_add_up() -> None:
    """The render keeps a clip `SCENE_EDGE_GUARD_MS` (67 ms) inside a scene's recorded boundary
    (`scene_read_bounds`), the cut fixes `SCENE_CUT_GUARD_MS` (100 ms): the same boundary, so the
    larger one holds and a clip the fixes moved 100 ms in is not moved again by the render."""
    from vian_studio.rendering.filtergraph import SCENE_EDGE_GUARD_MS, scene_read_bounds

    assert SCENE_EDGE_GUARD_MS == 67 < cut_fix.SCENE_CUT_GUARD_MS == 100
    facts = scene(4_000, 12_000)
    assert scene_read_bounds(4_000, 12_000, FILE) == (4_067, 11_933)  # what the render reads
    assert facts.guard_bounds() == (4_100, 11_900)  # the cut fixes' own
    assert facts.slide_bounds() == (4_100, 11_900)  # the intersection, not 4 167 / 11 833
    asset = ClipAsset(Path("x.mp4"), True, 11_933, 4_067)
    for first, last, transition in ((4_000, 6_000, "cut"), (9_000, 12_000, "cut")):
        clips = [clip("a", first, last, transition)]
        assert cut_fix.guard_cuts(clips, {"a": facts}) != []
        start, end = windows(clips)[0]
        window = _read_window(start, end - start, 0, asset)
        assert (window.seek_ms, window.read_ms, window.head_ms, window.tail_ms) == (
            start,
            end - start,
            0,
            0,
        )  # all of it read as planned: no frame held, none cut off by the render's own guard
    clips = [clip("a", 9_000, 11_950, "dissolve"), clip("b", 5_000, 7_000)]
    overlaps = cut_fix.planned_overlaps(clips, DISSOLVE, FPS)
    cut_fix.guard_cuts(clips, {"a": facts, "b": scene(source="other")}, overlaps)
    start, end = windows(clips)[0]
    window = _read_window(start, end - start, overlaps[0], asset)
    assert (window.head_ms, window.tail_ms) == (0, 0)  # the transition's overlap is read whole too
    assert window.read_ms == end - start + overlaps[0]


def test_building_the_render_of_a_stored_draft_changes_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A draft whose clips begin on the first frame of their scenes (the rules would move them) is
    rendered as it is: the render reads it, it does not run the cut fixes."""
    from tests.helpers.planning import make_bounds
    from tests.helpers.timelines import make_effect_draft

    from vian_studio.config import Settings
    from vian_studio.planning import effects
    from vian_studio.rendering.filtergraph import (
        FilterGraphBuilder,
        RenderAssets,
        scene_read_bounds,
    )
    from vian_studio.rendering.subtitles import ApproxMeasure, TextLayouter

    def boom(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("the cut fixes ran in the render")

    monkeypatch.setattr(cut_fix, "fix_cuts", boom)
    monkeypatch.setattr(effects, "apply_house_rules", boom)
    bounds = make_bounds(20)
    draft = make_effect_draft(bounds, lambda raw: None)
    before = draft.model_dump(mode="json")
    clips = {}
    for scene_id, b in bounds.items():
        low, high = scene_read_bounds(b.start_ms, b.end_ms, FILE)
        clips[scene_id] = ClipAsset(Path("C:/data/source.mp4"), True, high, low)
    assets = RenderAssets(
        clips=clips, voiceover=None, music=None, font=Path("C:/Windows/Fonts/arial.ttf")
    )
    builder = FilterGraphBuilder(
        Settings(_env_file=None, render_fps=30), TextLayouter(ApproxMeasure())
    )
    plan = builder.build(draft, assets, ffmpeg="ffmpeg", output=Path("out.mp4"))
    assert plan.argv
    assert draft.model_dump(mode="json") == before  # the draft the render read is as it was
    assert (
        draft.timeline.tracks.video[0].source_in_ms
        == bounds[draft.timeline.tracks.video[0].scene_id].start_ms
    )
