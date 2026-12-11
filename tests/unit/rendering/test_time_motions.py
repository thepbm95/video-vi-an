"""Time motions (`speed_ramp`, `boomerang`): the clip's own stream is re-timed INSIDE its slot, so
a clip keeps its planned length and the frames it reads (the slot, plus the overlap of a soft
transition). speed_ramp runs the first part 2x, the next part 0.5x (the only place `minterpolate`
is used) and the rest at 1x; boomerang plays a short part forward, backward and forward again. A
clip too short for the effect is drawn without motion (warning, never an error); the sound of a
re-timed clip is replaced by silence of the same length and no other clip's sound changes."""

import re
from pathlib import Path
from typing import Any

import pytest
from tests.helpers.planning import make_bounds
from tests.helpers.timelines import make_effect_draft

from vian_studio.config import Settings
from vian_studio.planning.schemas import TimelineDraft
from vian_studio.rendering.filtergraph import (
    BOOMERANG_MAX_REVERSE_MS,
    BOOMERANG_MIN_MS,
    RAMP_MIN_MS,
    RAMP_PAD_FRAMES,
    RAMP_SLOW_MAX_MS,
    RAMP_SLOW_MIN_MS,
    ClipAsset,
    FfmpegPlan,
    FilterGraphBuilder,
    RenderAssets,
    boomerang_plan,
    ramp_plan,
)
from vian_studio.rendering.subtitles import ApproxMeasure, TextLayouter

BOUNDS = make_bounds(20)
SOURCE = Path("C:/data/source.mp4")
FONT = Path("C:/Windows/Fonts/arial.ttf")
LAYOUTER = TextLayouter(ApproxMeasure())
FPS = 30
# a motion chain holds words and numbers only
SAFE_CHARS = re.compile(r"^[A-Za-z0-9_\[\]=:,.()*/'+\- ]+$")


def clip(raw: dict[str, Any], index: int) -> dict[str, Any]:
    result: dict[str, Any] = raw["timeline"]["tracks"]["video"][index]
    return result


def draft_with(motion: str, video_format: str = "story", **fields: Any) -> TimelineDraft:
    """A draft whose clip 1 has `motion`."""
    return make_effect_draft(
        BOUNDS,
        lambda raw: clip(raw, 1).update(motion=motion, **fields),
        video_format=video_format,
    )


def build(draft: TimelineDraft, *, has_audio: bool = True) -> FfmpegPlan:
    builder = FilterGraphBuilder(Settings(_env_file=None, render_fps=FPS), LAYOUTER)
    assets = RenderAssets(clips={s: ClipAsset(SOURCE, has_audio) for s in BOUNDS}, font=FONT)
    return builder.build(draft, assets, ffmpeg="ffmpeg", output=Path("out.mp4"))


def chains(plan: FfmpegPlan, index: int, prefix: str) -> list[str]:
    """The chains of clip `index` that this effect made (pad names start with `prefix`)."""
    return [c for c in plan.filter_graph.split(";") if re.search(rf"\[{prefix}{index}\w\]", c)]


def clip_chain(plan: FfmpegPlan, index: int = 1) -> str:
    """Every chain from the clip's input to its `[v<index>]` pad, joined with ';'."""
    parts = plan.filter_graph.split(";")
    start = next(i for i, c in enumerate(parts) if c.startswith(f"[{index}:v:0]"))
    stop = next(i for i, c in enumerate(parts) if c.endswith(f"[v{index}]"))
    return ";".join(parts[start : stop + 1])


def shortened(draft: TimelineDraft, duration_ms: int) -> TimelineDraft:
    copy = draft.model_copy(deep=True)
    video = copy.timeline.tracks.video
    video[1] = video[1].model_copy(update={"source_out_ms": video[1].source_in_ms + duration_ms})
    return copy


def frames(ms: int) -> int:
    return round(ms * FPS / 1000)


def numbers(text: str, key: str) -> list[int]:
    return [int(n) for n in re.findall(rf"{key}=(\d+)", text)]


# ---------------------------------------------------------------- the constants and the plans


def test_constants() -> None:
    assert (RAMP_MIN_MS, RAMP_SLOW_MIN_MS, RAMP_SLOW_MAX_MS) == (1200, 800, 1200)
    assert (BOOMERANG_MIN_MS, BOOMERANG_MAX_REVERSE_MS) == (900, 1500)


@pytest.mark.parametrize(
    ("duration", "expected"),
    [
        (1200, 12),  # slow part 0.8 s out = 24 frames = 12 source frames; 3 x 12 = the whole clip
        (2000, 12),
        (3000, 14),  # slow part 0.9 s (30 % of the clip): 27 frames out, 14 in
        (4000, 18),  # capped at 1.2 s out
        (9000, 18),
        (1199, None),
        (800, None),
        (0, None),
    ],
)
def test_ramp_plan_is_the_source_frames_of_the_slow_part(
    duration: int, expected: int | None
) -> None:
    assert ramp_plan(duration, FPS) == expected


@pytest.mark.parametrize("fps", [24, 25, 30, 60])
@pytest.mark.parametrize("duration", [1200, 1700, 3000, 8000])
def test_the_ramp_never_reads_more_than_the_slot(duration: int, fps: int) -> None:
    slow = ramp_plan(duration, fps)
    assert slow is not None
    assert 3 * slow <= round(duration * fps / 1000)  # 2s fast + s slow <= the planned frames
    assert slow >= 1


@pytest.mark.parametrize(
    ("duration", "expected"),
    [
        (900, (5, 6)),  # 27 frames: 6 forward, 4 back, 6 forward = 16, 5 before and 6 after
        (2230, (12, 15)),  # the spike clip: 67 frames
        (4000, (22, 26)),
        (8000, (53, 45)),  # the reverse part is 1.5 s at most
        (899, None),
        (500, None),
        (0, None),
    ],
)
def test_boomerang_plan_is_frames_before_and_frames_of_the_swing(
    duration: int, expected: tuple[int, int] | None
) -> None:
    assert boomerang_plan(duration, FPS) == expected


@pytest.mark.parametrize("fps", [24, 30, 60])
@pytest.mark.parametrize("duration", [900, 1000, 2500, 6000, 20000])
def test_the_boomerang_fits_in_its_slot_and_its_reverse_part_is_short(
    duration: int, fps: int
) -> None:
    plan = boomerang_plan(duration, fps)
    assert plan is not None
    before, swing = plan
    assert before >= 1 and swing >= 4
    assert swing <= round(1.5 * fps)
    assert before + (3 * swing - 2) <= round(duration * fps / 1000)


# ---------------------------------------------------------------- speed_ramp: the graph


def test_speed_ramp_splits_the_clip_into_three_parts_with_unique_pads() -> None:
    plan = build(draft_with("speed_ramp"))
    text = clip_chain(plan)
    slow = ramp_plan(4000, FPS) or 0
    assert ",split=3[sr1a][sr1b][sr1c];" in text
    assert text.endswith("[sr1f][sr1s][sr1r]concat=n=3:v=1:a=0,fps=30[v1]")
    fast, mid, rest = (c for c in text.split(";") if re.search(r"^\[sr1[abc]\]", c))
    # fast: the first 2s frames, every other one, at the normal rate
    assert numbers(fast, "end_frame") == [2 * slow]
    assert "select='not(mod(n,2))'" in fast and fast.endswith("[sr1f]")
    # slow: the next s frames, stretched to twice their length, blended
    assert numbers(mid, "start_frame") == [2 * slow] and numbers(mid, "end_frame")[0] == 3 * slow
    assert "setpts=2*(PTS-STARTPTS)" in mid
    assert f"minterpolate=fps={FPS}:mi_mode=blend" in mid
    assert f"tpad=stop_mode=clone:stop={RAMP_PAD_FRAMES}," in mid  # minterpolate comes out short
    assert f"trim=end_frame={2 * slow}" in mid  # exactly 2s frames come out
    # the rest: from frame 3s on, as it is, to the end of the stream (the overlap included)
    assert numbers(rest, "start_frame") == [3 * slow] and "end_frame" not in rest


def test_speed_ramp_reads_exactly_the_frames_it_writes() -> None:
    """2s frames in -> s out (2x), s in -> 2s out (0.5x), the rest 1:1: the totals are equal."""
    plan = build(draft_with("speed_ramp"))
    text = clip_chain(plan)
    slow = ramp_plan(4000, FPS) or 0
    fast_in, fast_out = 2 * slow, slow
    slow_in, slow_out = slow, 2 * slow
    assert fast_in + slow_in == 3 * slow
    assert fast_out + slow_out == 3 * slow
    assert numbers(text, "end_frame") == [fast_in, 3 * slow, slow_out]
    assert text.count("minterpolate") == 1  # only the slow part


def test_speed_ramp_changes_nothing_before_its_split() -> None:
    plain = clip_chain(build(draft_with("none")))
    ramp = clip_chain(build(draft_with("speed_ramp")))
    assert ramp.startswith(plain.removesuffix("[v1]"))


def test_a_soft_transition_does_not_move_the_ramp_and_the_rest_runs_to_the_end() -> None:
    soft = clip_chain(build(draft_with("speed_ramp", transition_out="dissolve")))
    cut = clip_chain(build(draft_with("speed_ramp")))
    assert numbers(soft, "end_frame") == numbers(cut, "end_frame")
    assert numbers(soft, "start_frame") == numbers(cut, "start_frame")
    rest = next(c for c in soft.split(";") if c.startswith("[sr1c]"))
    assert "end_frame" not in rest  # the overlap tail is the stream's own end, played as it is


def test_the_ramp_and_a_look_make_one_valid_chain() -> None:
    text = clip_chain(build(draft_with("speed_ramp", look="warm")))
    assert text.endswith(
        "concat=n=3:v=1:a=0,fps=30,eq=saturation=1.22:contrast=1.08,"
        + "colorbalance=rm=0.09:gm=0.02:bm=-0.08,format=yuv420p[v1]"
    )


def test_two_ramps_in_one_video_have_their_own_pads() -> None:
    def edit(raw: dict[str, Any]) -> None:
        clip(raw, 1).update(motion="speed_ramp")
        clip(raw, 3).update(motion="speed_ramp")

    plan = build(make_effect_draft(BOUNDS, edit, video_format="story"))
    pads = re.findall(r"\[(sr\d\w)\]", plan.filter_graph)
    assert sorted(set(pads)) == sorted(f"sr{i}{c}" for i in (1, 3) for c in "abcfsr")
    for pad in set(pads):
        assert pads.count(pad) == 2  # made once, used once


@pytest.mark.parametrize("duration", [1199, 1000, 800])
def test_a_clip_too_short_for_speed_ramp_is_drawn_without_motion_with_a_warning(
    duration: int,
) -> None:
    short = shortened(draft_with("speed_ramp"), duration)
    plan = build(short)
    none = shortened(draft_with("none"), duration)
    assert clip_chain(plan) == clip_chain(build(none))
    assert "minterpolate" not in plan.filter_graph
    found = [w for w in plan.warnings if w.startswith("motion_simplified:")]
    assert found == ["motion_simplified: clip 1 is too short for speed_ramp; drawn without motion"]


def test_a_1200_ms_clip_is_ramped_without_a_warning() -> None:
    plan = build(shortened(draft_with("speed_ramp"), 1200))
    assert "minterpolate" in plan.filter_graph
    assert not [w for w in plan.warnings if w.startswith("motion_simplified:")]


# ---------------------------------------------------------------- boomerang: the graph


def boomerang_draft(**fields: Any) -> TimelineDraft:
    return draft_with("boomerang", "kitchen", **fields)


def test_boomerang_plays_forward_backward_forward_without_repeating_the_turn_frames() -> None:
    plan = build(boomerang_draft())
    text = clip_chain(plan)
    duration = boomerang_draft().timeline.tracks.video[1].duration_ms
    before, swing = boomerang_plan(duration, FPS) or (0, 0)
    assert ",split=3[bm1a][bm1b][bm1c];" in text
    chain_of = {c.split("]")[0] + "]": c for c in text.split(";") if c.startswith("[bm1")}
    pre, mid, post = chain_of["[bm1a]"], chain_of["[bm1b]"], chain_of["[bm1c]"]
    assert pre.endswith("[bm1p]") and post.endswith("[bm1t]")
    assert numbers(pre, "end_frame") == [before]
    assert numbers(mid, "start_frame") == [before] and numbers(mid, "end_frame") == [before + swing]
    assert ",split=3[bm1f1][bm1r0][bm1f2]" in mid
    assert numbers(post, "start_frame") == [before + swing] and "end_frame" not in post
    reverse = next(c for c in text.split(";") if c.startswith("[bm1r0]"))
    assert reverse.endswith("[bm1v]") and reverse.count("reverse") == 1
    assert numbers(reverse, "start_frame") == [1] and numbers(reverse, "end_frame") == [swing - 1]


def test_boomerang_is_cut_back_to_the_clips_length_so_the_slot_never_changes() -> None:
    plan = build(boomerang_draft())
    text = clip_chain(plan)
    duration = boomerang_draft().timeline.tracks.video[1].duration_ms
    last = text.split(";")[-1]
    assert last.startswith("[bm1p][bm1f1][bm1v][bm1f2][bm1t]concat=n=5:v=1:a=0")
    assert numbers(last, "end_frame") == [frames(duration)]  # a cut clip: length == its slot
    assert last.endswith(f"trim=end_frame={frames(duration)},setpts=PTS-STARTPTS,fps=30[v1]")


def test_a_soft_transition_lengthens_the_boomerang_cut_by_the_overlap_only() -> None:
    soft = clip_chain(build(boomerang_draft(transition_out="slide")))
    cut = clip_chain(build(boomerang_draft()))
    duration = boomerang_draft().timeline.tracks.video[1].duration_ms
    (end,) = numbers(soft.split(";")[-1], "end_frame")
    assert end > frames(duration)  # the planned slot plus the overlap
    # the swing itself sits on the PLANNED part: the same frames as without the transition
    assert numbers(soft, "start_frame") == numbers(cut, "start_frame")
    assert soft.count("reverse") == 1


def test_the_boomerang_reverse_part_holds_at_most_1500_ms_of_frames() -> None:
    long = shortened(boomerang_draft(), 9000)
    plan = build(long)
    text = clip_chain(plan)
    reverse = next(c for c in text.split(";") if c.startswith("[bm1r0]"))
    (stop,) = numbers(reverse, "end_frame")
    assert stop + 1 <= frames(1500)


def test_two_boomerangs_have_their_own_pads() -> None:
    def edit(raw: dict[str, Any]) -> None:
        clip(raw, 1).update(motion="boomerang")
        clip(raw, 3).update(motion="boomerang")

    plan = build(make_effect_draft(BOUNDS, edit, video_format="kitchen"))
    pads = re.findall(r"\[(bm\d\w+)\]", plan.filter_graph)
    for pad in set(pads):
        assert pads.count(pad) == 2
    assert plan.filter_graph.count("reverse") == 2


@pytest.mark.parametrize("duration", [899, 700])
def test_a_clip_too_short_for_boomerang_is_drawn_without_motion_with_a_warning(
    duration: int,
) -> None:
    plan = build(shortened(boomerang_draft(), duration))
    plain = build(shortened(draft_with("none", "kitchen"), duration))
    assert clip_chain(plan) == clip_chain(plain)
    assert "reverse" not in plan.filter_graph
    found = [w for w in plan.warnings if w.startswith("motion_simplified:")]
    assert found == ["motion_simplified: clip 1 is too short for boomerang; drawn without motion"]


def test_a_900_ms_clip_still_swings_and_has_no_warning() -> None:
    plan = build(shortened(boomerang_draft(), 900))
    assert "reverse" in plan.filter_graph
    assert not [w for w in plan.warnings if w.startswith("motion_simplified:")]


# ---------------------------------------------------------------- the sound of a re-timed clip


@pytest.mark.parametrize(
    ("motion", "video_format"), [("speed_ramp", "story"), ("boomerang", "kitchen")]
)
def test_the_sound_of_a_retimed_clip_is_silence_of_its_length_and_the_others_keep_theirs(
    motion: str, video_format: str
) -> None:
    draft = draft_with(motion, video_format)
    plan = build(draft)
    graph = plan.filter_graph
    length = draft.timeline.tracks.video[1].duration_ms
    assert "[1:a:0]" not in graph  # clip 1's own sound is not read
    assert f"anullsrc=r=48000:cl=stereo:d={length / 1000:.3f},aformat=sample_fmts=fltp," in graph
    for other in (0, 2, 3):
        assert f"[{other}:a:0]aresample=" in graph
    silent = next(c for c in graph.split(";") if c.endswith("[a1]"))
    assert silent.startswith("anullsrc=")


def test_a_clip_whose_motion_was_dropped_keeps_its_sound() -> None:
    plan = build(shortened(draft_with("speed_ramp"), 1000))
    assert "[1:a:0]aresample=" in plan.filter_graph


def test_without_source_sound_nothing_changes_for_the_audio_chains() -> None:
    plan = build(draft_with("speed_ramp"), has_audio=False)
    plain = build(draft_with("none"), has_audio=False)

    def audio(p: FfmpegPlan) -> list[str]:
        return [c for c in p.filter_graph.split(";") if c.endswith("]") and "[a" in c]

    assert audio(plan) == audio(plain)


# ---------------------------------------------------------------- safety of the graph text


@pytest.mark.parametrize(
    ("motion", "video_format"), [("speed_ramp", "story"), ("boomerang", "kitchen")]
)
def test_the_motion_chains_hold_only_words_and_numbers(motion: str, video_format: str) -> None:
    prefix = "sr" if motion == "speed_ramp" else "bm"
    plan = build(draft_with(motion, video_format))
    made = chains(plan, 1, prefix)
    assert made
    for text in made:
        assert SAFE_CHARS.match(text), text


@pytest.mark.parametrize("motion", ["none", "zoom_in", "freeze_push"])
def test_the_other_motions_make_no_time_chains(motion: str) -> None:
    graph = build(draft_with(motion)).filter_graph
    assert "reverse" not in graph and "minterpolate" not in graph
    assert "[sr1" not in graph and "[bm1" not in graph
