"""Intro motions (rack_focus, letterbox, shutter): each acts on the first moments of a clip and
keeps its slot. rack_focus starts very soft and focuses within 0.73 s (a chain of gblur with a
frame window each, no sendcmd) with a 6 % zoom that settles; letterbox opens two black bars from
28 % of the height each, holds 0.1 s and slides off within 0.85 s (ease-out); shutter flashes
white for five frames, freezes the picture (zoom 105 -> 100 %, white photo border) for 0.65 s and
then plays on, the same number of frames as
before. A clip too short for the effect is drawn without motion (warning, never an error); a
shutter clip's own sound is silence (its picture is paused), the sound of the others is not
touched."""

import re
from pathlib import Path
from typing import Any

import pytest
from tests.helpers.planning import make_bounds
from tests.helpers.timelines import make_effect_draft

from vian_studio.config import Settings
from vian_studio.planning.schemas import TimelineDraft
from vian_studio.rendering.filtergraph import (
    LETTERBOX_MIN_MS,
    LETTERBOX_OPEN,
    RACK_MIN_MS,
    RACK_STEPS,
    SHUTTER_FLASH,
    SHUTTER_MIN_MS,
    ClipAsset,
    FfmpegPlan,
    FilterGraphBuilder,
    RenderAssets,
    RenderQuality,
    letterbox_frames,
    letterbox_hold_frames,
    rack_sigma,
    rack_windows,
    shutter_plan,
)
from vian_studio.rendering.subtitles import ApproxMeasure, TextLayouter

BOUNDS = make_bounds(20)
SOURCE = Path("C:/data/source.mp4")
FONT = Path("C:/Windows/Fonts/arial.ttf")
LAYOUTER = TextLayouter(ApproxMeasure())
FPS = 30
SAFE_CHARS = re.compile(r"^[A-Za-z0-9_\[\]=:,.()*/'+@\- ]+$")
INTRO = ("rack_focus", "letterbox", "shutter")
# the words (filter names, options, pads, constants) the three motions add to a clip's chain
ALLOWED_WORDS = {
    "gblur", "sigma", "steps", "enable", "between", "n", "perspective", "x", "y", "on", "W", "H",
    "w", "h", "interpolation", "cubic", "eval", "frame", "setsar", "clip", "max", "pow", "loop",
    "size", "start", "trim", "duration", "setpts", "PTS", "STARTPTS", "drawbox", "iw", "ih",
    "color", "white", "t", "fill", "lt", "overlay", "shortest", "black", "s", "r", "format",
    "yuv", "p", "lb", "o", "b", "c", "d", "eof_action", "pass",
}  # fmt: skip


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


def build(
    draft: TimelineDraft,
    *,
    has_audio: bool = True,
    quality: RenderQuality = RenderQuality.REVIEW,
) -> FfmpegPlan:
    builder = FilterGraphBuilder(Settings(_env_file=None, render_fps=FPS), LAYOUTER)
    assets = RenderAssets(clips={s: ClipAsset(SOURCE, has_audio) for s in BOUNDS}, font=FONT)
    return builder.build(draft, assets, quality=quality, ffmpeg="ffmpeg", output=Path("out.mp4"))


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


def warnings_of(plan: FfmpegPlan) -> list[str]:
    return [w for w in plan.warnings if w.startswith("motion_simplified")]


# ---------------------------------------------------------------- constants and plans


def test_the_minimum_slots() -> None:
    assert (RACK_MIN_MS, LETTERBOX_MIN_MS, SHUTTER_MIN_MS) == (1000, 1000, 1200)
    assert RACK_STEPS == 11
    assert LETTERBOX_OPEN == 0.44
    assert SHUTTER_FLASH == (1.0, 1.0, 0.7, 0.4, 0.18)


@pytest.mark.parametrize("fps", [24, 25, 30, 60])
def test_the_rack_windows_are_consecutive_and_cover_0_73_seconds(fps: int) -> None:
    windows = rack_windows(fps)
    total = round(0.73 * fps)
    assert windows[0][0] == 0 and windows[-1][1] == total - 1
    for (_, last), (first, _) in zip(windows, windows[1:], strict=False):
        assert first == last + 1  # no frame is blurred twice and none is skipped
    assert all(first <= last for first, last in windows)
    assert len(windows) <= RACK_STEPS


def test_the_rack_windows_at_30_fps_are_two_frames_each() -> None:
    assert rack_windows(30) == [(2 * i, 2 * i + 1) for i in range(11)]


def test_the_rack_sigma_starts_strong_and_eases_out_to_nothing() -> None:
    sigmas = [rack_sigma(i, 1080) for i in range(RACK_STEPS)]
    assert sigmas[0] > 50  # Neon: the first frames must be very soft
    assert sigmas == sorted(sigmas, reverse=True) and len(set(sigmas)) == RACK_STEPS
    assert sigmas[-1] < 1.5
    # ease-out: the sigma has dropped by half before the middle of the 0.73 s
    assert sigmas[4] < sigmas[0] / 2


def test_the_rack_sigma_scales_with_the_width() -> None:
    assert rack_sigma(0, 540) == pytest.approx(rack_sigma(0, 1080) / 2)


@pytest.mark.parametrize(
    ("duration", "expected"),
    [
        (1200, (10, 20, 8)),  # 0.35 s live, 0.65 s held (20 frames), push over 0.25 s
        (4000, (10, 20, 8)),
        (1199, None),
        (800, None),
        (0, None),
    ],
)
def test_the_shutter_plan_is_live_hold_and_push_frames(
    duration: int, expected: tuple[int, int, int] | None
) -> None:
    assert shutter_plan(duration, FPS) == expected


@pytest.mark.parametrize("fps", [24, 25, 30, 60])
def test_the_shutter_fits_in_its_slot(fps: int) -> None:
    plan = shutter_plan(1200, fps)
    assert plan is not None
    live, hold, push = plan
    assert live + hold <= round(1.2 * fps)
    assert hold >= len(SHUTTER_FLASH) + 3 and 1 <= push <= hold


@pytest.mark.parametrize("fps", [24, 30, 60])
def test_the_letterbox_holds_0_1_seconds_then_slides_off_in_0_85_seconds(fps: int) -> None:
    assert letterbox_hold_frames(fps) == round(0.1 * fps)
    assert letterbox_frames(fps) == round(0.85 * fps)


# ---------------------------------------------------------------- rack_focus


def test_rack_focus_is_a_chain_of_eleven_timed_gblur_and_no_sendcmd() -> None:
    text = clip_chain(build(draft_with("rack_focus")))
    assert "sendcmd" not in text and "zmq" not in text
    blurs = re.findall(r"gblur=sigma=([\d.]+):steps=3:enable='between\(n,(\d+),(\d+)\)'", text)
    assert len(blurs) == 11
    sigmas = [float(s) for s, _, _ in blurs]
    assert sigmas == sorted(sigmas, reverse=True)
    assert sigmas[0] == pytest.approx(rack_sigma(0, 1080), abs=0.01)  # the default profile is 1080
    assert [(int(a), int(b)) for _, a, b in blurs] == rack_windows(FPS)
    assert text.count("gblur") == 11


def test_rack_focus_zooms_6_percent_and_settles() -> None:
    text = clip_chain(build(draft_with("rack_focus")))
    assert "perspective=" in text
    assert "1+0.06*pow(1-clip(max(on-1,0)/28,0,1),2)" in text  # 0.93 s at 30 fps


def test_rack_focus_changes_nothing_before_its_chain() -> None:
    plain = clip_chain(build(draft_with("none")))
    rack = clip_chain(build(draft_with("rack_focus")))
    assert rack.startswith(plain.removesuffix("[v1]"))


def test_rack_focus_has_no_focus_field_so_the_window_stays_centred() -> None:
    text = clip_chain(build(draft_with("rack_focus")))
    assert "perspective=x0='W/2-W/2/(" in text  # centred, no clip() toward a focus


def test_rack_focus_and_a_look_make_one_valid_chain() -> None:
    text = clip_chain(build(draft_with("rack_focus", look="warm")))
    assert text.endswith(
        ",setsar=1,eq=saturation=1.22:contrast=1.08,"
        "colorbalance=rm=0.09:gm=0.02:bm=-0.08,format=yuv420p[v1]"
    )


def test_rack_focus_on_the_preview_profile_blurs_half_as_much() -> None:
    graph = build(draft_with("rack_focus"), quality=RenderQuality.PREVIEW).filter_graph
    first = re.search(r"gblur=sigma=([\d.]+)", graph)
    assert first is not None
    assert float(first.group(1)) == pytest.approx(rack_sigma(0, 540), abs=0.01)


# ---------------------------------------------------------------- letterbox


def test_letterbox_is_two_black_bars_that_slide_off_with_their_own_pads() -> None:
    text = clip_chain(build(draft_with("letterbox")))
    assert text.count("color=c=black:s=") == 2
    assert "[lb1p];" in text and "[lb1t]" in text and "[lb1b]" in text and "[lb1o]" in text
    assert text.count("overlay=") == 2 and text.count(":eval=frame:eof_action=pass") == 2
    frames = letterbox_frames(FPS)
    # each bar lasts the 0.1 s hold (3 frames at 30 fps) + the 0.85 s slide + 2 frames, then the
    # picture passes as it is (nothing is made for the rest of the clip)
    seconds = f"{(3 + frames + 2) / FPS:.3f}"
    assert text.count(f":r={FPS}:d={seconds},format=yuv420p[") == 2
    assert "shortest" not in text
    assert text.endswith("[v1]")


def test_letterbox_starts_with_bars_of_28_percent_each_not_a_black_half() -> None:
    text = clip_chain(build(draft_with("letterbox")))
    top = re.search(r"overlay=x=0:y='([^']+)'", text)
    assert top is not None
    expr = top.group(1)
    assert "0.44" in expr
    # the bars sit 44 % open for the first 0.1 s (3 frames at 30 fps): each covers
    # (1 - 0.44) / 2 = 28 % of the height, under the 30 % the QC calls a black edge (K4 V3 opened
    # on a black half; K4 Neon: 20 % bars were a thin rule, 28 % keeps the cinema frame)
    assert (1 - LETTERBOX_OPEN) / 2 < 0.30
    # the slide starts after the hold: clip((n-3)/26) = 26 frames of 0.85 s at 30 fps
    assert "clip((n-3)/26,0,1)" in expr
    # ease-out cubic 1-(1-t)^3 (not the smoothstep of K4): a fast start, a soft landing
    assert "(1-(1-clip((n-3)/26,0,1))*(1-clip((n-3)/26,0,1))*(1-clip((n-3)/26,0,1)))" in expr
    assert "smoothstep" not in expr  # numbers and operators only


def test_letterbox_bars_are_half_the_frame_tall() -> None:
    plan = build(draft_with("letterbox"))
    text = clip_chain(plan)
    heights = {int(h) for _, h in re.findall(r"s=(\d+)x(\d+)", text)}
    widths = {int(w) for w, _ in re.findall(r"s=(\d+)x(\d+)", text)}
    assert len(heights) == 1 and len(widths) == 1
    assert 2 * heights.pop() == 1920 and widths.pop() == 1080


def test_letterbox_changes_nothing_before_its_pads() -> None:
    plain = clip_chain(build(draft_with("none")))
    box = clip_chain(build(draft_with("letterbox")))
    assert box.startswith(plain.removesuffix("[v1]"))


def test_letterbox_and_a_look_make_one_valid_chain() -> None:
    text = clip_chain(build(draft_with("letterbox", look="warm")))
    assert text.endswith(
        ",eq=saturation=1.22:contrast=1.08,colorbalance=rm=0.09:gm=0.02:bm=-0.08,format=yuv420p[v1]"
    )


# ---------------------------------------------------------------- shutter


def test_shutter_holds_one_frame_then_the_clip_plays_on_cut_to_the_slot() -> None:
    text = clip_chain(build(draft_with("shutter")))
    live, hold, push = shutter_plan(4000, FPS) or (0, 0, 0)
    # frame `live` is the held one: loop repeats the frame before `start`
    assert f",loop=loop={hold - 1}:size=1:start={live + 1}," in text
    assert "trim=duration=4.000,setpts=PTS-STARTPTS" in text.split(",loop=")[1]


def test_shutter_flashes_five_frames_with_the_spike_opacities() -> None:
    text = clip_chain(build(draft_with("shutter")))
    live, _, _ = shutter_plan(4000, FPS) or (0, 0, 0)
    flashes = re.findall(
        r"drawbox=x=0:y=0:w=iw:h=ih:color=white@([\d.]+):t=fill:enable='between\(n,(\d+),(\d+)\)'",
        text,
    )
    assert [float(a) for a, _, _ in flashes] == list(SHUTTER_FLASH)
    assert [(int(a), int(b)) for _, a, b in flashes] == [(live + k, live + k) for k in range(5)]


def test_shutter_border_is_28_px_from_the_third_held_frame_to_the_last() -> None:
    text = clip_chain(build(draft_with("shutter")))
    live, hold, _ = shutter_plan(4000, FPS) or (0, 0, 0)
    box = "drawbox=x=0:y=0:w=iw:h=ih:color=white:t=28:"
    assert f"{box}enable='between(n,{live + 2},{live + hold - 1})'" in text
    # the flashes are drawn after the border, so they cover it
    assert text.index("color=white:t=28") < text.index("color=white@1")


def test_shutter_pushes_105_to_100_percent_only_while_held() -> None:
    text = clip_chain(build(draft_with("shutter")))
    live, hold, push = shutter_plan(4000, FPS) or (0, 0, 0)
    assert (
        f"1+0.05*pow(1-clip((max(on-1,0)-{live})/{push},0,1),2)"
        f"*between(max(on-1,0),{live},{live + hold - 1})"
    ) in text


def test_shutter_reads_no_more_of_the_source_than_the_plain_clip() -> None:
    plain = clip_chain(build(draft_with("none")))
    shutter = clip_chain(build(draft_with("shutter")))
    assert shutter.startswith(plain.removesuffix("[v1]"))
    assert shutter.count("trim=") == plain.count("trim=") + 1  # the cut back to the slot
    assert "-t" not in shutter


def test_shutter_has_no_extra_input_and_no_text() -> None:
    plan = build(draft_with("shutter"))
    plain = build(draft_with("none"))
    assert plan.argv.count("-i") == plain.argv.count("-i")


def test_shutter_scales_its_border_with_the_width() -> None:
    assert "t=28:" in clip_chain(build(draft_with("shutter")))  # 1080 px wide: 28 px
    preview = build(draft_with("shutter"), quality=RenderQuality.PREVIEW)
    assert "t=14:" in clip_chain(preview)  # 540 px wide: 14 px


# ---------------------------------------------------------------- too short, warnings


@pytest.mark.parametrize(
    ("motion", "minimum"),
    [("rack_focus", RACK_MIN_MS), ("letterbox", LETTERBOX_MIN_MS), ("shutter", SHUTTER_MIN_MS)],
)
def test_a_clip_under_the_minimum_is_drawn_without_motion_with_a_warning(
    motion: str, minimum: int
) -> None:
    base = draft_with(motion)
    short = build(shortened(base, minimum - 1))
    plain = build(shortened(draft_with("none"), minimum - 1))
    assert clip_chain(short) == clip_chain(plain)
    assert warnings_of(short) == [
        f"motion_simplified: clip 1 is too short for {motion}; drawn without motion"
    ]
    ok = build(shortened(base, minimum))
    assert warnings_of(ok) == []
    assert clip_chain(ok) != clip_chain(plain)


@pytest.mark.parametrize("motion", INTRO)
def test_a_short_clip_keeps_its_own_sound(motion: str) -> None:
    short = build(shortened(draft_with(motion), 500))
    plain = build(shortened(draft_with("none"), 500))
    assert short.filter_graph == plain.filter_graph


# ---------------------------------------------------------------- sound


def audio_chain(plan: FfmpegPlan, index: int) -> str:
    return next(c for c in plan.filter_graph.split(";") if c.endswith(f"[a{index}]"))


def test_a_shutter_clip_has_silence_instead_of_its_own_sound() -> None:
    plan = build(draft_with("shutter"))
    assert "anullsrc" in audio_chain(plan, 1)
    assert "anullsrc" not in audio_chain(plan, 0)


@pytest.mark.parametrize("motion", ["rack_focus", "letterbox"])
def test_the_other_intro_motions_keep_the_clips_sound(motion: str) -> None:
    plan = build(draft_with(motion))
    plain = build(draft_with("none"))
    assert audio_chain(plan, 1) == audio_chain(plain, 1)


# ---------------------------------------------------------------- graph safety and the old graphs


@pytest.mark.parametrize("motion", INTRO)
def test_the_graph_holds_only_numbers_and_fixed_words(motion: str) -> None:
    text = clip_chain(build(draft_with(motion)))
    assert SAFE_CHARS.match(text.replace(";", ",")), text
    plain = clip_chain(build(draft_with("none")))
    words = set(re.findall(r"[A-Za-z_]+", text)) - set(re.findall(r"[A-Za-z_]+", plain))
    assert words <= ALLOWED_WORDS, words - ALLOWED_WORDS


@pytest.mark.parametrize("motion", INTRO)
def test_two_clips_with_the_same_motion_have_their_own_pads(motion: str) -> None:
    def edit(raw: dict[str, Any]) -> None:
        clip(raw, 1).update(motion=motion)
        clip(raw, 3).update(motion=motion)

    plan = build(make_effect_draft(BOUNDS, edit, video_format="story"))
    pads = re.findall(r"\[(lb\d\w)\]", plan.filter_graph)
    if motion == "letterbox":
        assert sorted(set(pads)) == sorted(f"lb{i}{c}" for i in (1, 3) for c in "ptbo")
        for pad in set(pads):
            assert pads.count(pad) == 2
    else:
        assert not pads
