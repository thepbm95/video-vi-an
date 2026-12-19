"""Steam in the render (`VideoClip.steam`): rising hot vapour above the clip's focus, made by code
(no asset file) and laid over the picture, the numeral and the sticker, under the text. A clip
that cannot carry it draws none and warns, never an error; a video without steam keeps its graph."""

import re
from pathlib import Path
from typing import Any

import pytest
from tests.helpers.drawexpr import evaluate
from tests.helpers.planning import make_bounds
from tests.helpers.timelines import make_effect_draft

from vian_studio.config import Settings
from vian_studio.planning.schemas import TimelineDraft
from vian_studio.rendering.filtergraph import (
    ClipAsset,
    FfmpegPlan,
    FilterGraphBuilder,
    RenderAssets,
    RenderQuality,
)
from vian_studio.rendering.overlays import (
    STEAM_DEFAULT_FOOT,
    STEAM_DELAY_MS,
    STEAM_FOOT,
    STEAM_H,
    STEAM_MAX_MS,
    STEAM_MIN_MS,
    STEAM_W,
    STEAM_WORK,
    steam_rect,
    steam_timing,
    steam_work_size,
)
from vian_studio.rendering.subtitles import REF_HEIGHT, REF_WIDTH, ApproxMeasure, TextLayouter

BOUNDS = make_bounds(20)
SOURCE = Path("C:/data/source.mp4")
FONT = Path("C:/Windows/Fonts/arial.ttf")
LAYOUTER = TextLayouter(ApproxMeasure())
# Story clips: index -> (start, duration) in ms
CLIPS = {0: (0, 2000), 1: (2000, 4000), 2: (6000, 5000), 3: (11000, 5000), 4: (16000, 4000)}


def clip(raw: dict[str, Any], index: int) -> dict[str, Any]:
    result: dict[str, Any] = raw["timeline"]["tracks"]["video"][index]
    return result


def draft_with(index: int = 3, **clip_fields: Any) -> TimelineDraft:
    def edit(raw: dict[str, Any]) -> None:
        clip(raw, index).update(steam=True, **clip_fields)

    return make_effect_draft(BOUNDS, edit, video_format="story")


def build(draft: TimelineDraft, quality: RenderQuality = RenderQuality.REVIEW) -> FfmpegPlan:
    builder = FilterGraphBuilder(
        Settings(_env_file=None, render_fps=30, render_steam=True), LAYOUTER
    )
    assets = RenderAssets(clips={s: ClipAsset(SOURCE, True) for s in BOUNDS}, font=FONT)
    return builder.build(draft, assets, quality=quality, ffmpeg="ffmpeg", output=Path("out.mp4"))


def chains_of(plan: FfmpegPlan, number: int = 3) -> list[str]:
    """The steam chains of clip `number`: every chain that writes or reads a `st*<number>` label."""
    found = [c for c in plan.filter_graph.split(";") if re.search(rf"st[a-z]*{number}[x]?\]", c)]
    assert found, plan.filter_graph
    return found


# ---------------------------------------------------------------- the pure parts
def test_constants() -> None:
    assert (STEAM_W, STEAM_H, STEAM_MIN_MS, STEAM_DELAY_MS, STEAM_MAX_MS) == (
        520,
        480,
        1500,
        100,
        4000,
    )


def test_no_focus_puts_the_vapour_in_the_upper_middle_of_the_frame() -> None:
    rect = steam_rect(None)
    assert (rect.w, rect.h) == (STEAM_W, STEAM_H)
    assert rect.x + rect.w / 2 == REF_WIDTH / 2
    assert rect.y + rect.h == STEAM_DEFAULT_FOOT
    assert rect.y + rect.h / 2 < REF_HEIGHT / 2  # the upper half


def test_the_vapour_rises_from_just_above_the_focus() -> None:
    rect = steam_rect((0.3, 0.6))
    assert rect.x + rect.w / 2 == pytest.approx(0.3 * REF_WIDTH, abs=1)
    assert rect.y + rect.h == round(0.6 * REF_HEIGHT - STEAM_FOOT)  # the foot; the rest is above


@pytest.mark.parametrize("focus", [(0, 0), (1, 1), (0, 1), (1, 0), (0.5, 0.05), (0.5, 0.99)])
def test_the_region_never_leaves_the_frame(focus: tuple[float, float]) -> None:
    rect = steam_rect(focus)
    assert rect.x >= 0 and rect.y >= 0
    assert rect.x + rect.w <= REF_WIDTH and rect.y + rect.h <= REF_HEIGHT


def test_it_starts_100_ms_in_and_lives_4_s_at_most_or_what_is_left() -> None:
    assert steam_timing(11000, 5000) == (11100, 4000)
    assert steam_timing(0, 2000) == (100, 1900)
    assert steam_timing(0, 1500) == (100, 1400)
    assert steam_timing(0, 1499) is None


@pytest.mark.parametrize("scale", [1.0, 0.5, 0.25])
def test_the_work_size_is_a_third_of_an_even_region(scale: float) -> None:
    ws, hs = steam_work_size(scale)
    assert ws >= 2 and hs >= 2
    assert (ws * STEAM_WORK) % 2 == 0 and (hs * STEAM_WORK) % 2 == 0
    assert abs(ws * STEAM_WORK - STEAM_W * scale) <= 2 * STEAM_WORK
    assert abs(hs * STEAM_WORK - STEAM_H * scale) <= 2 * STEAM_WORK


# ---------------------------------------------------------------- the graph
def test_a_video_without_steam_has_no_steam_chain() -> None:
    plan = build(make_effect_draft(BOUNDS, lambda raw: None, video_format="story"))
    assert not re.search(r"\[st[a-z]*\d", plan.filter_graph)
    assert not [w for w in plan.warnings if "steam" in w]


def test_the_steam_is_overlaid_above_the_picture_and_the_text_comes_after() -> None:
    plan = build(draft_with())
    graph = plan.filter_graph
    overlay = re.search(r"\[vjoin\]\[stm3\]overlay=([^;]*)\[vm3\]", graph)
    assert overlay, graph
    assert "eof_action=pass" in overlay.group(1) and "format=auto" in overlay.group(1)
    assert re.search(r"\[vm3\]drawtext=.*format=yuv420p\[vout\]", graph)


def test_it_is_a_source_of_its_own_bounded_in_time_and_shifted_to_its_onset() -> None:
    plan = build(draft_with())
    text = ";".join(chains_of(plan))
    assert "trim=duration=4.000" in text  # the noise and the envelope live as long as the layer
    assert "color=c=0xFFF7E6:s=" in text and "d=4.000" in text
    assert "setpts=PTS+11.100/TB" in text
    assert "fade=t=in:st=0.1:d=0.8" in text and "fade=t=out:st=3.6:d=0.4" in text
    assert "alphamerge" in text  # the wisps are the alpha of a warm white layer


def test_the_graph_never_reads_the_picture_to_make_the_vapour() -> None:
    """No split of the joined picture: a layer that waited for the picture would queue every frame
    before its onset."""
    plan = build(draft_with())
    assert "[vjoin]split" not in plan.filter_graph
    assert plan.filter_graph.count("[vjoin]") == 2  # where the join writes it, and the one overlay


def test_the_steam_chains_hold_only_numbers_and_fixed_names() -> None:
    plan = build(draft_with())
    text = ";".join(chains_of(plan))
    assert "textfile" not in text and "fontfile" not in text and ".txt" not in text
    assert all(ord(ch) < 128 for ch in text)
    names = set(re.findall(r"[A-Za-z_]{3,}", text))
    allowed = {
        "nullsrc",
        "format",
        "gray",
        "geq",
        "lum",
        "sin",
        "floor",
        "trim",
        "end_frame",
        "scale",
        "flags",
        "bicubic",
        "gblur",
        "sigma",
        "steps",
        "loop",
        "size",
        "start",
        "setpts",
        "split",
        "crop",
        "exact",
        "hflip",
        "blend",
        "all_mode",
        "average",
        "multiply",
        "lutyuv",
        "clip",
        "val",
        "pow",
        "fade",
        "color",
        "rgb24",
        "alphamerge",
        "rgba",
        "overlay",
        "eof_action",
        "pass",
        "auto",
        "yuv420p",
        "duration",
        "stx",
        "ste",
        "sta",
        "stb",
        "stc",
        "std",
        "stw",
        "stm",
        "stp",
        "vjoin",
        "vm",
        "PTS",
        "TB",
        "PI",
        "ld",
        "st",
        "FFF",
        "alpha",
        "vout",
        "xFFF",
        "stax",
        "out",
        "rgb",
        "yuv",
    }
    assert names <= allowed, names - allowed


def test_the_label_of_each_steam_is_unique_to_its_clip() -> None:
    def edit(raw: dict[str, Any]) -> None:
        clip(raw, 1).update(steam=True)
        clip(raw, 3).update(steam=True)

    plan = build(make_effect_draft(BOUNDS, edit, video_format="story"))
    graph = plan.filter_graph
    assert "[stm1]" in graph and "[stm3]" in graph and "[vm1]" in graph and "[vm3]" in graph
    outputs = re.findall(r"\[([a-z0-9]+)\](?=;)", graph)
    assert len(outputs) == len(set(outputs))  # every label is written once
    assert graph.index("[vm1]") < graph.index("[vm3]")  # in time order, the second on the first
    assert "[vm1][stm3]overlay=" in graph


def test_two_steams_use_different_noise() -> None:
    def edit(raw: dict[str, Any]) -> None:
        clip(raw, 1).update(steam=True)
        clip(raw, 3).update(steam=True)

    graph = build(make_effect_draft(BOUNDS, edit, video_format="story")).filter_graph
    seeds = re.findall(r"Y\*78\.233\+(\d+)\)", graph)
    assert len(seeds) == 2 and seeds[0] != seeds[1]


@pytest.mark.parametrize(
    ("quality", "scale"), [(RenderQuality.REVIEW, 1.0), (RenderQuality.PREVIEW, 0.5)]
)
def test_the_overlay_sits_on_the_region_at_the_render_scale(
    quality: RenderQuality, scale: float
) -> None:
    plan = build(draft_with(focus={"x": 0.4, "y": 0.5}, motion="zoom_in"), quality)
    overlay = [c for c in plan.filter_graph.split(";") if "[stm3]overlay=" in c][0]
    rect = steam_rect((0.4, 0.5))
    x = int(re.search(r"overlay=x=(\d+)", overlay).group(1))  # type: ignore[union-attr]
    y = int(re.search(r":y=(\d+)", overlay).group(1))  # type: ignore[union-attr]
    assert (x, y) == (round(rect.x * scale) // 2 * 2, round(rect.y * scale) // 2 * 2)
    # the layer is exactly the work region enlarged: its size is in the colour source
    ws, hs = steam_work_size(scale)
    assert f"s={ws * STEAM_WORK}x{hs * STEAM_WORK}" in ";".join(chains_of(plan))


def test_the_crops_move_with_time_inside_their_texture() -> None:
    """Each crop's y is a speed times t that stays inside the texture for the whole life."""
    plan = build(draft_with())
    text = ";".join(chains_of(plan))
    ws, hs = steam_work_size(1.0)
    texture = re.search(r"scale=(\d+):(\d+):flags=bicubic,gblur=sigma=3:steps=2", text)
    assert texture
    tw, th = int(texture.group(1)), int(texture.group(2))
    for expression in re.findall(r"y='([^']*\*t[^']*)'", text):
        assert evaluate(expression, t=4.0) + hs <= th
    for expression in re.findall(r"x='([^']*sin[^']*)'", text):
        for t in (0, 0.5, 1.3, 4.0):
            x = evaluate(expression, t=t)
            assert 0 <= x and x + ws <= tw


# ---------------------------------------------------------------- what cannot be drawn
def test_a_short_clip_draws_no_steam_and_warns() -> None:
    draft = draft_with(index=3)
    clips = list(draft.timeline.tracks.video)
    clips[3] = clips[3].model_copy(update={"source_out_ms": clips[3].source_in_ms + 1_000})
    tracks = draft.timeline.tracks.model_copy(update={"video": clips})
    short = draft.model_copy(
        update={"timeline": draft.timeline.model_copy(update={"tracks": tracks})}
    )
    plan = build(short)
    assert not re.search(r"\[stm", plan.filter_graph)
    assert any(w.startswith("steam_skipped: clip 3 is too short") for w in plan.warnings)


def test_a_collage_clip_draws_no_steam_and_warns() -> None:
    draft = draft_with(
        index=1,
        layout="split2",
        panels=[{"scene_id": "scene-19", "source_in_ms": 10_000, "source_out_ms": 14_000}],
    )
    plan = build(draft)
    assert not re.search(r"\[stm", plan.filter_graph)
    assert any(w.startswith("steam_skipped: clip 1 is not a single clip") for w in plan.warnings)


def test_the_plan_still_has_the_planned_length() -> None:
    plain = build(make_effect_draft(BOUNDS, lambda raw: None, video_format="story"))
    assert build(draft_with()).expected_duration_ms == plain.expected_duration_ms


# ------------------------------------------------------- steam is off by default
def test_an_old_draft_with_steam_renders_without_it_and_says_so() -> None:
    """Steam was dropped: with the default settings a draft that still carries steam is
    rendered without any steam chain, with one warning per clip, never an error."""
    draft = draft_with(3)
    builder = FilterGraphBuilder(Settings(_env_file=None, render_fps=30), LAYOUTER)
    assert Settings(_env_file=None).render_steam is False
    assets = RenderAssets(clips={s: ClipAsset(SOURCE, True) for s in BOUNDS}, font=FONT)
    off = builder.build(draft, assets, ffmpeg="ffmpeg", output=Path("out.mp4"))
    assert not re.search(r"st[a-z]*3[x]?\]", off.filter_graph)
    assert off.warnings == ("steam_skipped: clip 3 steam is turned off",)
    on = build(draft)  # render_steam=True: the drawing code is still there
    assert re.search(r"st[a-z]*3[x]?\]", on.filter_graph) and on.warnings == ()
