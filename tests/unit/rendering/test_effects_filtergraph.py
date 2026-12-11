"""Each effect adds its own filters and nothing else; the planned length never moves; a
timeline without effects keeps its exact filters (the golden hashes live in test_filtergraph)."""

import hashlib
import re
from pathlib import Path
from typing import Any

import pytest
from tests.helpers.planning import dish_claims, make_bounds
from tests.helpers.timelines import make_effect_draft

from vian_studio.config import Settings
from vian_studio.planning.schemas import TimelineDraft
from vian_studio.rendering.filtergraph import (
    ACCENT_COLOR,
    ClipAsset,
    FfmpegPlan,
    FilterGraphBuilder,
    FilterGraphError,
    MusicInput,
    RenderAssets,
    RenderQuality,
    VoiceoverAsset,
)
from vian_studio.rendering.subtitles import (
    BOX_PADDING,
    LINE_HEIGHT,
    REF_WIDTH,
    ApproxMeasure,
    TextLayouter,
    highlighted_words,
    panel_label_top,
    word_boxes,
)

SOURCE = Path("C:/data/source.mp4")
FONT = Path("C:/Windows/Fonts/arial.ttf")
BOUNDS = make_bounds(20)
LAYOUTER = TextLayouter(ApproxMeasure())


@pytest.fixture
def builder() -> FilterGraphBuilder:
    return FilterGraphBuilder(Settings(_env_file=None, render_fps=30), LAYOUTER)


def assets(**kwargs: Any) -> RenderAssets:
    return RenderAssets(clips={s: ClipAsset(SOURCE, True) for s in BOUNDS}, font=FONT, **kwargs)


def build(
    builder: FilterGraphBuilder,
    draft: TimelineDraft,
    quality: RenderQuality = RenderQuality.REVIEW,
    **kwargs: Any,
) -> FfmpegPlan:
    return builder.build(
        draft, assets(**kwargs), quality=quality, ffmpeg="ffmpeg", output=Path("out.mp4")
    )


def drawtext(plan: FfmpegPlan, file: str) -> str:
    """The whole drawtext filter that reads `file`."""
    match = re.search(
        rf"drawtext=fontfile=font\.ttf:textfile={re.escape(file)}:.*?enable='[^']*'",
        plan.filter_graph,
    )
    assert match, file
    return match.group(0)


def appears_at(filters: str) -> float:
    """Start (s) of a drawtext's `enable='between(t,START,END)'` window."""
    match = re.search(r"enable='between\(t,([0-9.]+),", filters)
    assert match, filters
    return float(match.group(1))


def text(raw: dict[str, Any], index: int) -> dict[str, Any]:
    result: dict[str, Any] = raw["timeline"]["tracks"]["text"][index]
    return result


# ---------------------------------------------------------------- text animations (Task 3)


def test_pop_grows_and_fades_in_its_text_only(builder: FilterGraphBuilder) -> None:
    plain = build(builder, make_effect_draft(BOUNDS, lambda raw: None))
    draft = make_effect_draft(BOUNDS, lambda raw: text(raw, 0).update(animation="pop"))
    plan = build(builder, draft)
    size = plan.layouts[0].font_size
    hook = drawtext(plan, "overlay_00.txt")
    ramp = "clip((t-0.000)/0.300,0,1)"
    assert f"fontsize='max(8,round({size}*(0.6+0.4*{ramp})))'" in hook
    assert f"alpha='{ramp}'" in hook
    assert drawtext(plan, "overlay_01.txt") == drawtext(plain, "overlay_01.txt")
    assert plan.layouts == plain.layouts  # layout uses the final size
    assert plan.expected_duration_ms == plain.expected_duration_ms == 28_000


def test_fade_ramps_in_and_out_over_300_ms(builder: FilterGraphBuilder) -> None:
    draft = make_effect_draft(BOUNDS, lambda raw: text(raw, 1).update(animation="fade"))
    cta = draft.timeline.tracks.text[1]
    start, end = f"{cta.start_ms / 1000:.3f}", f"{cta.end_ms / 1000:.3f}"
    filters = drawtext(build(builder, draft), "overlay_01.txt")
    assert f"alpha='clip(min((t-{start})/0.300,({end}-t)/0.300),0,1)'" in filters


def test_typewriter_draws_each_word_in_place_within_one_second(
    builder: FilterGraphBuilder,
) -> None:
    draft = make_effect_draft(
        BOUNDS, lambda raw: text(raw, 0).update(animation="typewriter"), video_format="kitchen"
    )
    plan = build(builder, draft)
    words = draft.timeline.tracks.text[0].text.split()
    names = [f.name for f in plan.staged if f.name.startswith("overlay_00_w")]
    assert names == [f"overlay_00_w{n:02d}.txt" for n in range(len(words))]
    assert "overlay_00.txt" not in {f.name for f in plan.staged}
    assert [f.text for f in plan.staged if f.name in names] == words
    appear = [appears_at(drawtext(plan, name)) for name in names]
    assert appear == sorted(appear) and appear[0] == 0.0 and appear[-1] <= 1.0
    # the box grows with the typed words (test_box_first) and is the whole block's box to the end
    assert plan.filter_graph.count("drawbox=") > 1
    assert "drawbox=" in plan.filter_graph and ",2.000)'" in plan.filter_graph
    assert all("y_align=font" in drawtext(plan, name) for name in names)


def test_highlight_colours_exactly_the_words_of_the_phrase(builder: FilterGraphBuilder) -> None:
    draft = make_effect_draft(
        BOUNDS,
        lambda raw: text(raw, 1).update(animation="highlight", highlight_text="món nào"),
        video_format="kitchen",
    )
    plan = build(builder, draft)
    colours = [
        "accent" if f"fontcolor={ACCENT_COLOR}" in drawtext(plan, f.name) else "white"
        for f in plan.staged
        if f.name.startswith("overlay_01_w")
    ]
    assert colours == ["white", "white", "accent", "accent"]  # Bạn chọn | món nào?
    cta = draft.timeline.tracks.text[1]
    window = f"between(t,{cta.start_ms / 1000:.3f},{cta.end_ms / 1000:.3f})"
    assert all(window in drawtext(plan, f"overlay_01_w{n:02d}.txt") for n in range(4))


def test_word_boxes_follow_the_centred_lines_of_the_layout() -> None:
    measure = ApproxMeasure()
    layout = LAYOUTER.layout("Một hai ba bốn năm sáu bảy tám chín mười mười một mười hai", "body")
    assert len(layout.lines) >= 2
    boxes = word_boxes(layout, measure)
    assert [b.text for b in boxes] == " ".join(layout.lines).split(" ")
    first = layout.lines[0]
    assert boxes[0].x == pytest.approx((REF_WIDTH - measure.width(first, layout.font_size)) / 2)
    second = next(b for b in boxes if b.line == 1)
    assert second.y - boxes[0].y == round(layout.font_size * LINE_HEIGHT)
    in_line = [b.x for b in boxes if b.line == 0]
    assert in_line == sorted(in_line)
    # a phrase may cross the line break: every word it touches is marked
    phrase = f"{layout.lines[0].split(' ')[-1]} {layout.lines[1].split(' ')[0]}"
    marked = highlighted_words(layout, boxes, phrase)
    last_of_first = sum(1 for b in boxes if b.line == 0) - 1
    assert marked == {last_of_first, last_of_first + 1}
    assert highlighted_words(layout, boxes, None) == frozenset()
    assert highlighted_words(layout, boxes, "không có") == frozenset()


# ---------------------------------------------------------------- motion (Task 4)


def clip(raw: dict[str, Any], index: int) -> dict[str, Any]:
    result: dict[str, Any] = raw["timeline"]["tracks"]["video"][index]
    return result


def video_chain(plan: FfmpegPlan, label: str) -> str:
    chain = next(c for c in plan.filter_graph.split(";") if c.endswith(f"[{label}]"))
    return chain


CROP = "scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,setsar=1,"
# motion -> (a format that allows it, its pillar); clip 1 lasts 4 s (120 frames) in story/space.
FORMAT_FOR = {
    "zoom_in": ("story", "food_craving"),
    "zoom_out": ("space", "brand_story"),
    "push_in": ("kitchen", "food_craving"),
}


@pytest.mark.parametrize(
    ("motion", "zoom"),
    [
        ("zoom_in", "1+0.15*on/119"),
        ("zoom_out", "1+0.15*(1-min(max(on-1,0)/119,1))"),
        ("push_in", "1+0.15*min(on/18,1)"),  # 600 ms = 18 frames, then hold
    ],
)
def test_zooms_run_after_the_crop_and_keep_size_and_length(
    builder: FilterGraphBuilder, motion: str, zoom: str
) -> None:
    video_format, pillar = FORMAT_FOR[motion]
    plain = build(
        builder,
        make_effect_draft(BOUNDS, lambda raw: None, video_format=video_format, pillar=pillar),
    )
    draft = make_effect_draft(
        BOUNDS,
        lambda raw: clip(raw, 1).update(motion=motion),
        video_format=video_format,
        pillar=pillar,
    )
    plan = build(builder, draft)
    chain = video_chain(plan, "v1")
    # the 9:16 scale/crop prefix is untouched (a scene with crop_safe=false keeps its crop)
    assert CROP in chain and chain.index(CROP) < chain.index("perspective=")
    # a centred window 1/zoom of the frame, sampled sub-pixel each frame (zoompan snapped it to
    # whole pixels: visible stepping); the output keeps the cropped frame's size
    w, h = f"W/2/({zoom})", f"H/2/({zoom})"
    assert chain.endswith(
        f",perspective=x0='W/2-{w}':y0='H/2-{h}':x1='W/2+{w}':y1='H/2-{h}':"
        f"x2='W/2-{w}':y2='H/2+{h}':x3='W/2+{w}':y3='H/2+{h}':"
        "interpolation=cubic:eval=frame,setsar=1[v1]"
    )
    assert "zoompan" not in plan.filter_graph
    assert video_chain(plan, "v0") == video_chain(plain, "v0")  # other clips untouched
    assert plan.expected_duration_ms == plain.expected_duration_ms


# sha256 of the whole clip-1 chain (crop + zoom) of the three zooms WITHOUT a focus, recorded
# before zooms could aim: a clip with focus None must keep rendering exactly as it always did.
CENTRED_CHAIN_HASH = {
    "zoom_in": "77a8b73a2a472fe6",
    "zoom_out": "ba94009be5a29668",
    "push_in": "9b5fd4ed8fa015b3",
}


def zoom_chain(builder: FilterGraphBuilder, motion: str, focus: dict[str, float] | None) -> str:
    video_format, pillar = FORMAT_FOR[motion]
    draft = make_effect_draft(
        BOUNDS,
        lambda raw: clip(raw, 1).update(motion=motion, focus=focus),
        video_format=video_format,
        pillar=pillar,
    )
    return video_chain(build(builder, draft), "v1")


@pytest.mark.parametrize("motion", sorted(FORMAT_FOR))
def test_a_zoom_without_a_focus_keeps_its_exact_filters(
    builder: FilterGraphBuilder, motion: str
) -> None:
    chain = zoom_chain(builder, motion, None)
    assert hashlib.sha256(chain.encode()).hexdigest()[:16] == CENTRED_CHAIN_HASH[motion]
    assert "clip(" not in chain


def test_a_zoom_in_literally_keeps_the_centred_window(builder: FilterGraphBuilder) -> None:
    assert zoom_chain(builder, "zoom_in", None).endswith(
        ",perspective=x0='W/2-W/2/(1+0.15*on/119)':y0='H/2-H/2/(1+0.15*on/119)':"
        "x1='W/2+W/2/(1+0.15*on/119)':y1='H/2-H/2/(1+0.15*on/119)':"
        "x2='W/2-W/2/(1+0.15*on/119)':y2='H/2+H/2/(1+0.15*on/119)':"
        "x3='W/2+W/2/(1+0.15*on/119)':y3='H/2+H/2/(1+0.15*on/119)':"
        "interpolation=cubic:eval=frame,setsar=1[v1]"
    )


def test_a_zoom_with_a_focus_moves_its_window_toward_it_inside_the_frame(
    builder: FilterGraphBuilder,
) -> None:
    chain = zoom_chain(builder, "zoom_in", {"x": 0.25, "y": 0.7})
    w, h = "W/2/(1+0.3*on/119)", "H/2/(1+0.3*on/119)"
    cx, cy = f"clip(0.250*W,{w},W-{w})", f"clip(0.700*H,{h},H-{h})"
    assert chain.endswith(
        f",perspective=x0='{cx}-{w}':y0='{cy}-{h}':x1='{cx}+{w}':y1='{cy}-{h}':"
        f"x2='{cx}-{w}':y2='{cy}+{h}':x3='{cx}+{w}':y3='{cy}+{h}':"
        "interpolation=cubic:eval=frame,setsar=1[v1]"
    )
    assert CROP in chain and chain.index(CROP) < chain.index("perspective=")


def test_a_zoom_in_with_a_focus_zooms_to_130_percent(builder: FilterGraphBuilder) -> None:
    assert "1+0.3*on/" in zoom_chain(builder, "zoom_in", {"x": 0.25, "y": 0.7})


def test_a_zoom_in_without_a_focus_keeps_the_115_percent_zoom(builder: FilterGraphBuilder) -> None:
    assert "1+0.15*on/" in zoom_chain(builder, "zoom_in", None)


def evaluate(expression: str, on: int) -> float:
    """An FFmpeg expression of the zoom window (W, H, on, min, max, clip) evaluated in Python."""

    def clip_(value: float, low: float, high: float) -> float:
        if low > high:
            raise ValueError(f"clip low > high: {low} > {high}")
        return max(low, min(high, value))

    scope = {"W": 1080, "H": 1920, "on": on, "min": min, "max": max, "clip": clip_}
    return float(eval(expression, {"__builtins__": {}}, scope))  # noqa: S307 - test-made numbers


@pytest.mark.parametrize("motion", sorted(FORMAT_FOR))
@pytest.mark.parametrize("focus", [(0.0, 0.0), (1.0, 1.0), (0.0, 1.0), (0.25, 0.7), (0.5, 0.5)])
def test_a_focused_zoom_never_leaves_the_frame(
    builder: FilterGraphBuilder, motion: str, focus: tuple[float, float]
) -> None:
    chain = zoom_chain(builder, motion, {"x": focus[0], "y": focus[1]})
    corners = dict(re.findall(r"([xy][0-3])='([^']*)'", chain.split("perspective=")[1]))
    assert sorted(corners) == ["x0", "x1", "x2", "x3", "y0", "y1", "y2", "y3"]
    last = 119  # 4 s at 30 fps
    for on in (0, last):
        values = {name: evaluate(expr, on) for name, expr in corners.items()}
        for name, value in values.items():
            limit = 1080 if name.startswith("x") else 1920
            assert -1e-6 <= value <= limit + 1e-6, (motion, focus, on, name, value)
        if on == 0 and motion != "zoom_out":  # zoom 1: the window is the whole frame
            assert (values["x0"], values["x1"]) == (0, 1080)
            assert (values["y0"], values["y2"]) == (0, 1920)
    # a corner focus really pulls the window to that corner once zoomed
    end = {
        name: evaluate(expr, last if motion != "zoom_out" else 0) for name, expr in corners.items()
    }
    if focus == (0.0, 0.0):
        assert end["x0"] == 0 and end["y0"] == 0 and end["x1"] < 1080
    if focus == (1.0, 1.0):
        assert end["x3"] == 1080 and end["y3"] == 1920 and end["x0"] > 0


@pytest.mark.parametrize(
    "focus",
    [None, (0.0, 0.5), (1.0, 0.5), (0.2, 0.7), (0.85, 0.25)],
)
def test_zoom_out_stays_at_or_above_full_frame_at_every_frame(
    builder: FilterGraphBuilder, focus: tuple[float, float] | None
) -> None:
    """FFmpeg `perspective` counts `on` from 1, so frame 0..last are `on` = 1..last+1 (and an
    extra padded/overlap frame can pass `last+1`). `zoom_out` must never drop below 1.0 or push
    any corner outside the cropped 1080x1920 frame, even with left/right region focus."""
    focus_dict = None if focus is None else {"x": focus[0], "y": focus[1]}
    chain = zoom_chain(builder, "zoom_out", focus_dict)
    corners = dict(re.findall(r"([xy][0-3])='([^']*)'", chain.split("perspective=")[1]))
    last = 119  # 4 s at 30 fps
    expected_top = 1.3 if focus is not None else 1.15
    for on in (0, 1, 2, last // 2, last, last + 1, last + 5):
        values = {name: evaluate(expr, on) for name, expr in corners.items()}
        for name, value in values.items():
            limit = 1080 if name.startswith("x") else 1920
            assert -1e-6 <= value <= limit + 1e-6, (focus, on, name, value)
        zoom_x = 1080 / (values["x1"] - values["x0"])
        zoom_y = 1920 / (values["y2"] - values["y0"])
        assert zoom_x >= 1.0 - 1e-9 and zoom_y >= 1.0 - 1e-9, (focus, on, zoom_x, zoom_y)
        if on in (0, 1):
            assert zoom_x == pytest.approx(expected_top)
        if on >= last + 1:
            assert zoom_x == pytest.approx(1.0)
            assert zoom_y == pytest.approx(1.0)


def test_spotlight_darkens_the_edges_around_its_focus(builder: FilterGraphBuilder) -> None:
    def edit(raw: dict[str, Any]) -> None:
        clip(raw, 1)["motion"] = "spotlight"
        clip(raw, 2).update(motion="spotlight", focus={"x": 0.25, "y": 0.7})

    plan = build(builder, make_effect_draft(BOUNDS, edit, video_format="slow_closeup"))
    assert video_chain(plan, "v1").endswith(",vignette=angle=PI/3:x0=w*0.500:y0=h*0.500[v1]")
    assert video_chain(plan, "v2").endswith(",vignette=angle=PI/3:x0=w*0.250:y0=h*0.700[v2]")
    assert "zoompan" not in plan.filter_graph and "perspective" not in plan.filter_graph


def test_preview_size_zooms_at_preview_size(builder: FilterGraphBuilder) -> None:
    draft = make_effect_draft(BOUNDS, lambda raw: clip(raw, 0).update(motion="zoom_in"))
    chain = video_chain(build(builder, draft, RenderQuality.PREVIEW), "v0")
    # the zoom works on the preview-size crop and keeps its size (W/H are the input's)
    assert "crop=540:960," in chain and chain.index("crop=540:960,") < chain.index("perspective=")
    assert "1080" not in chain and "1920" not in chain


# ---------------------------------------------------------------- panels (Task 5)

IDS = list(BOUNDS)
TOP3_CLAIMS = dish_claims([(IDS[1], "Cá kho tộ"), (IDS[3], "Thịt kho tàu"), (IDS[5], "Canh chua")])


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


def split3(*, labels: bool = False) -> TimelineDraft:
    """top3 whose last clip (index 6, 2.5 s) shows the three dishes at once."""

    def edit(raw: dict[str, Any]) -> None:
        clip(raw, 6).update(
            layout="split3",
            panels=[
                panel(raw, 6, IDS[10], "Món 2" if labels else None),
                panel(raw, 6, IDS[11], "Món 3" if labels else None),
            ],
        )
        if labels:
            clip(raw, 6)["label"] = "Món 1"

    return make_effect_draft(BOUNDS, edit, video_format="top3", claims=TOP3_CLAIMS)


def test_a_split3_clip_stacks_three_thirds_from_three_inputs(builder: FilterGraphBuilder) -> None:
    draft = split3()
    plan = build(builder, draft)
    inputs = [i for i, part in enumerate(plan.argv) if part == "-i"]
    assert len(inputs) == 7 + 2
    first_panel = draft.timeline.tracks.video[6].panels[0]
    assert plan.argv[inputs[7] - 4 : inputs[7]] == (
        "-ss", f"{first_panel.source_in_ms / 1000:.3f}", "-t", "2.500",
    )  # fmt: skip
    assert video_chain(plan, "v6p0").startswith("[6:v:0]fps=30,")
    assert "crop=1080:640" in video_chain(plan, "v6p0")
    assert video_chain(plan, "v6p1").startswith("[7:v:0]fps=30,")
    assert video_chain(plan, "v6p2").startswith("[8:v:0]fps=30,")
    assert video_chain(plan, "v6") == "[v6p0][v6p1][v6p2]vstack=inputs=3[v6]"
    assert plan.expected_duration_ms == draft.timeline.duration_ms


def test_preview_panels_are_a_third_of_the_preview_frame(builder: FilterGraphBuilder) -> None:
    plan = build(builder, split3(), RenderQuality.PREVIEW)
    assert "crop=540:320" in video_chain(plan, "v6p1")


def test_panel_labels_sit_near_the_top_of_their_own_panel(builder: FilterGraphBuilder) -> None:
    plan = build(builder, split3(labels=True))
    stack = video_chain(plan, "v6")
    assert stack.startswith("[v6p0][v6p1][v6p2]vstack=inputs=3,drawtext=")
    names = [f.name for f in plan.staged if f.name.startswith("label_06_")]
    # the bottom third is under the CTA here: its label is left out (test_panel_labels.py)
    assert names == ["label_06_0.txt", "label_06_1.txt"]
    assert [f.text for f in plan.staged if f.name in names] == ["Món 1", "Món 2"]
    for number in range(2):
        y = round(panel_label_top(number, 3) + BOX_PADDING)
        assert f"textfile=label_06_{number}.txt" in stack and f":y={y}" in stack
    assert panel_label_top(0, 3) >= 200 + 24  # never above the safe zone
    assert panel_label_top(2, 3) == 1280 + 24


def test_voice_and_music_inputs_move_after_the_panels(builder: FilterGraphBuilder) -> None:
    plan = build(
        builder,
        split3(),
        voiceover=VoiceoverAsset(Path("vo.mp3"), 4000),
        music=MusicInput(Path("music.mp3"), 60_000),
    )
    assert "[9:a:0]aresample" in plan.filter_graph  # 7 clips + 2 panels, then the voice-over
    assert "[10:a:0]aresample" in plan.filter_graph


def test_a_panel_without_a_resolved_source_is_refused(builder: FilterGraphBuilder) -> None:
    draft = split3()
    missing = RenderAssets(
        clips={s: ClipAsset(SOURCE, True) for s in BOUNDS if s != IDS[11]}, font=FONT
    )
    with pytest.raises(FilterGraphError, match="no source file was resolved"):
        builder.build(draft, missing, ffmpeg="ffmpeg", output=Path("out.mp4"))


def test_a_highlight_phrase_that_is_not_in_the_drawn_text_is_reported(
    builder: FilterGraphBuilder, caplog: pytest.LogCaptureFixture
) -> None:
    draft = make_effect_draft(
        BOUNDS,
        lambda raw: text(raw, 1).update(animation="highlight", highlight_text="món nào"),
        video_format="kitchen",
    )
    cta = draft.timeline.tracks.text[1]
    draft.timeline.tracks.text[1] = cta.model_copy(update={"highlight_text": "món gì"})
    with caplog.at_level("WARNING", logger="vian_studio.rendering.filtergraph"):
        plan = build(builder, draft)
    assert f"fontcolor={ACCENT_COLOR}" not in plan.filter_graph  # drawn plain
    found = [w for w in plan.warnings if "highlight" in w]
    assert len(found) == 1 and "món gì" in found[0]
    assert any("món gì" in record.getMessage() for record in caplog.records)
