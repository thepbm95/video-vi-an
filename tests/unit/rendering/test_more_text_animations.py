"""Six more text animations (wave, bounce, slide_in, shake_text, color_shift, karaoke): the planner
accepts them only where their format declares them, the prompt names them (by what is seen), and
the renderer draws every word from its own staged file at a place computed from `word_boxes`,
never leaving the overlay's block (plus 12 px) nor the safe zone, with the block's box fixed."""

import hashlib
import math
import re
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError
from tests.helpers.planning import make_bounds
from tests.helpers.timelines import make_effect_draft

from vian_studio.config import Settings
from vian_studio.planning.effects import TEXT_ANIMATIONS
from vian_studio.planning.formats import FORMATS
from vian_studio.planning.prompts import ANIMATION_TEXT, EFFECT_RULES, effects_text
from vian_studio.planning.schemas import TimelineDraft
from vian_studio.rendering.filtergraph import (
    ACCENT_COLOR,
    BOUNCE_MS,
    BOUNCE_STEP_MS,
    COLOR_SHIFT_PERIOD_S,
    SHAKE_TEXT_MS,
    SHAKE_TEXT_X,
    SHAKE_TEXT_Y,
    SLIDE_MS,
    SLIDE_STEP_MS,
    TWO_LAYER_MAX_WORDS,
    WAVE_AMPLITUDE,
    WAVE_PERIOD_S,
    ClipAsset,
    FfmpegPlan,
    FilterGraphBuilder,
    RenderAssets,
    RenderQuality,
)
from vian_studio.rendering.subtitles import (
    REF_HEIGHT,
    SAFE_ZONE,
    ApproxMeasure,
    TextLayout,
    TextLayouter,
    word_boxes,
)

BOUNDS = make_bounds(20)
SOURCE = Path("C:/data/source.mp4")
FONT = Path("C:/Windows/Fonts/arial.ttf")
MEASURE = ApproxMeasure()
LAYOUTER = TextLayouter(MEASURE)
NEW = ("wave", "bounce", "slide_in", "shake_text", "color_shift", "karaoke")
# A format that declares each one (all of them are in `story` except shake_text).
FORMAT_FOR = {name: "story" for name in NEW} | {"shake_text": "kitchen"}
# The formats' text animations before this change; every one keeps them all.
BEFORE = {
    "story": {"pop", "fade", "highlight"},
    "top3": {"pop", "highlight"},
    "slow_closeup": {"fade"},
    "kitchen": {"typewriter", "highlight"},
    "guest_pov": {"fade"},
    "space": {"fade"},
    "fast_montage": {"pop"},
}
ADDED = {
    "story": {"wave", "color_shift", "bounce", "slide_in", "karaoke", "slam", "marker", "punch"},
    "top3": {"bounce", "shake_text", "slide_in", "karaoke", "slam", "marker", "punch"},
    "slow_closeup": {"wave", "color_shift"},
    "kitchen": {"bounce", "shake_text", "slide_in", "karaoke", "slam", "marker", "punch"},
    "guest_pov": {"wave", "color_shift", "slide_in", "punch"},
    "space": {"wave", "color_shift", "punch"},
    "fast_montage": {"bounce", "shake_text", "slide_in", "slam", "punch"},
}
HOOK = "Bún chả Hà Nội thơm lừng khói than hoa ngon quá"  # three lines at the hook's size
CTA = "Ghé quán ăn thử ngay hôm nay"  # one line


def text(raw: dict[str, Any], index: int) -> dict[str, Any]:
    result: dict[str, Any] = raw["timeline"]["tracks"]["text"][index]
    return result


def draft_with(animation: str, *, hook: str = HOOK, cta: str = CTA) -> TimelineDraft:
    def edit(raw: dict[str, Any]) -> None:
        text(raw, 0).update(animation=animation, text=hook)
        text(raw, 1).update(animation=animation, text=cta)

    return make_effect_draft(BOUNDS, edit, video_format=FORMAT_FOR.get(animation, "story"))


def build(draft: TimelineDraft, quality: RenderQuality = RenderQuality.REVIEW) -> FfmpegPlan:
    builder = FilterGraphBuilder(Settings(_env_file=None, render_fps=30), LAYOUTER)
    assets = RenderAssets(clips={s: ClipAsset(SOURCE, True) for s in BOUNDS}, font=FONT)
    return builder.build(draft, assets, quality=quality, ffmpeg="ffmpeg", output=Path("out.mp4"))


# ---------------------------------------------------------------- byte-identical pins
# sha256 of the filter graph plus the staged text files, captured at cac170f (before this change)
# for a draft whose two overlays both use the animation (`none`, `pop`, `fade` in story;
# `typewriter`, `highlight` in kitchen; highlight_text = the overlay's last word).
PINS = {
    "none": ("story", "a7d1928f7352710c03534e7375dd2c33962184f70cd8402262ec9a89a09b4f14"),
    "pop": ("story", "b015902e68e648b0595cec96a242483f8c6973c20ab9ea1248b513409ed40094"),
    "fade": ("story", "b49a2b3f517639beae010c7c8cd7e9bc7507b0a438bd5f790f615bb7a7564867"),
    # typewriter: re-pinned in K3 (box first): only its background box changed (it grows with the
    # typed words); the words' drawtexts are as before. The old pin was 148b971a4a15...e4bd1400.
    "typewriter": ("kitchen", "4fcde080cb618bed7460ff6718db0b842215664bab6ef7e969abd7d4e7808e60"),
    "highlight": ("kitchen", "2b6a7c0f192fccea38328c4f257cfdc6bab3a8489600d7123a6f26aa80817d34"),
}


@pytest.mark.parametrize("animation", sorted(PINS))
def test_the_existing_animations_keep_their_exact_filters(animation: str) -> None:
    video_format, digest = PINS[animation]

    def edit(raw: dict[str, Any]) -> None:
        for overlay in raw["timeline"]["tracks"]["text"]:
            overlay["animation"] = animation
            if animation == "highlight":
                overlay["highlight_text"] = overlay["text"].split()[-1].strip("?!.,")

    plan = build(make_effect_draft(BOUNDS, edit, video_format=video_format))
    staged = "\n".join(f"{f.name}={f.text!r}" for f in plan.staged if f.text is not None)
    blob = plan.filter_graph + "\n" + staged
    assert hashlib.sha256(blob.encode()).hexdigest() == digest


# ---------------------------------------------------------------- planner (formats, schema, prompt)


def test_the_enumeration_has_the_new_values_after_the_old_ones() -> None:
    assert TEXT_ANIMATIONS == (
        "none",
        "pop",
        "fade",
        "typewriter",
        "highlight",
        *NEW,
        "slam",
        "marker",
        "punch",
    )


@pytest.mark.parametrize("key", sorted(FORMATS))
def test_each_format_keeps_its_animations_and_gains_exactly_the_new_ones(key: str) -> None:
    animations = FORMATS[key].text_animations
    assert animations == frozenset(BEFORE[key] | ADDED[key])
    assert BEFORE[key] <= animations


@pytest.mark.parametrize("animation", NEW)
def test_a_new_animation_is_accepted_where_its_format_declares_it(animation: str) -> None:
    draft = draft_with(animation)
    assert {o.animation for o in draft.timeline.tracks.text} == {animation}


@pytest.mark.parametrize("animation", NEW)
def test_a_new_animation_is_refused_by_a_format_that_does_not_declare_it(animation: str) -> None:
    video_format = next(
        k for k, fmt in sorted(FORMATS.items()) if animation not in fmt.text_animations
    )

    def edit(raw: dict[str, Any]) -> None:
        text(raw, 0)["animation"] = animation

    pillar = FORMATS[video_format].pillars[0]
    with pytest.raises(ValidationError) as excinfo:
        make_effect_draft(BOUNDS, edit, video_format=video_format, pillar=pillar)
    assert f"animation '{animation}'" in " | ".join(str(e["msg"]) for e in excinfo.value.errors())


EXPECTED_PROMPT = {
    "wave": "wave (chữ nhấp nhô như sóng suốt lúc hiện)",
    "bounce": "bounce (từng từ rơi xuống rồi nảy nhẹ)",
    "slide_in": "slide_in (từng từ trượt vào từ bên trái)",
    "shake_text": "shake_text (cả dòng rung mạnh 0,6 giây đầu rồi đứng yên)",
    "color_shift": "color_shift (chữ chuyển qua lại giữa trắng và màu nhấn; hợp dòng ngắn)",
    "karaoke": ("karaoke (từng từ đổi sang màu nhấn lần lượt; hợp dòng ngắn, bước làm, đếm số)"),
}


@pytest.mark.parametrize("animation", NEW)
def test_the_prompt_describes_each_new_animation_by_what_is_seen(animation: str) -> None:
    assert ANIMATION_TEXT[animation] == EXPECTED_PROMPT[animation]
    assert "tiếng" not in ANIMATION_TEXT[animation]
    for key, fmt in FORMATS.items():
        assert (ANIMATION_TEXT[animation] in effects_text(fmt)) == (
            animation in fmt.text_animations
        ), (key, animation)


def test_the_prompt_gives_the_rules_for_choosing_among_animations() -> None:
    # Task X6 rewrote the sentence: the choices by mood, then the restraint rules; same rules.
    assert "hook dùng kiểu mạnh nhất" in EFFECT_RULES
    assert "không dùng cùng một animation cho quá ba chữ liên tiếp" in EFFECT_RULES
    assert "chữ wave" in EFFECT_RULES.split("Êm, chậm, gợi thèm")[1].split("\n")[0]
    assert "chữ bounce, slide_in, shake_text (câu chốt mạnh)" in EFFECT_RULES
    assert "Danh sách, các bước, đếm số: chữ karaoke" in EFFECT_RULES
    assert "color_shift, karaoke chỉ cho câu tối đa 14 từ" in EFFECT_RULES


# ---------------------------------------------------------------- renderer: expressions


def _clip(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def evaluate(expression: str, t: float) -> float:
    """An FFmpeg drawtext expression of `t` (numbers, + - * /, clip, min, max, sin, cos, exp,
    pow, lt, PI) evaluated in Python."""
    scope = {
        "t": t,
        "PI": math.pi,
        "min": min,
        "max": max,
        "clip": _clip,
        "sin": math.sin,
        "cos": math.cos,
        "exp": math.exp,
        "pow": math.pow,
        "lt": lambda a, b: 1.0 if a < b else 0.0,
    }
    return float(eval(expression.strip("'"), {"__builtins__": {}}, scope))  # noqa: S307 - own numbers


class Layer:
    """One drawtext of a word: its place and alpha as expressions of t, plus what it draws."""

    def __init__(self, filters: str) -> None:
        self.filters = filters
        self.file = _one(r"textfile=([^:]+):", filters)
        self.word = int(_one(r"_w(\d+)\.txt", self.file))
        self.overlay = int(_one(r"overlay_(\d+)_w", self.file))
        self.x = _one(r":x=('[^']*'|[^:]+):", filters)
        self.y = _one(r":y=('[^']*'|[^:]+):", filters)
        alpha = re.search(r":alpha=('[^']*'|[^:]+):", filters)
        self.alpha = alpha.group(1) if alpha else None
        self.accent = f"fontcolor={ACCENT_COLOR}" in filters
        self.border = "borderw=" in filters
        window = re.search(r"enable='between\(t,([0-9.]+),([0-9.]+)\)'", filters)
        assert window, filters
        self.on, self.off = float(window.group(1)), float(window.group(2))


def _one(pattern: str, where: str) -> str:
    match = re.search(pattern, where)
    assert match, (pattern, where)
    return match.group(1)


def layers(plan: FfmpegPlan, overlay: int) -> list[Layer]:
    found = re.findall(
        rf"drawtext=fontfile=font\.ttf:textfile=overlay_{overlay:02d}_w\d+\.txt:.*?enable='[^']*'",
        plan.filter_graph,
    )
    return [Layer(f) for f in found]


def geometry(layout: TextLayout) -> dict[str, float]:
    return {
        "left": layout.left,
        "right": layout.left + layout.width,
        "top": layout.top,
        "bottom": layout.top + layout.height,
        "line": round(layout.font_size * 1.2),
    }


def sample_times(start: float, end: float) -> list[float]:
    """Eight times across the overlay's life, dense in the first second where things move."""
    first = [start, start + 0.05, start + 0.17, start + 0.3, start + 0.6]
    return [*first, (start + end) / 2, end - 0.2, end]


@pytest.mark.parametrize("animation", NEW)
@pytest.mark.parametrize("quality", [RenderQuality.REVIEW, RenderQuality.PREVIEW])
def test_every_word_stays_in_its_block_and_the_safe_zone_at_every_sample(
    animation: str, quality: RenderQuality
) -> None:
    """Hard limit: each word's box stays within the overlay's laid-out block plus 12 px, never
    leaves the safe zone, at 8 sample times; the scale of the render shrinks all of it."""
    draft = draft_with(animation)
    plan = build(draft, quality)
    scale = 1.0 if quality is RenderQuality.REVIEW else 0.5
    slack = 12 * scale + 1.01  # 1 px: positions are rounded
    for index, overlay in enumerate(draft.timeline.tracks.text):
        layout = plan.layouts[index]
        box = geometry(layout)
        words = word_boxes(layout, MEASURE)
        drawn = layers(plan, index)
        assert drawn, animation
        for layer in drawn:
            word = words[layer.word]
            width = MEASURE.width(word.text, layout.font_size)
            for t in sample_times(overlay.start_ms / 1000, overlay.end_ms / 1000):
                x, y = evaluate(layer.x, t), evaluate(layer.y, t)
                assert x >= box["left"] * scale - slack, (animation, layer.file, t, x)
                assert x + width * scale <= box["right"] * scale + slack, (animation, t, x)
                assert y >= box["top"] * scale - slack, (animation, layer.file, t, y)
                assert y + box["line"] * scale <= box["bottom"] * scale + slack, (animation, t, y)
                assert y >= SAFE_ZONE.top * scale - 1.01, (animation, layer.file, t, y)
                low = (REF_HEIGHT - SAFE_ZONE.bottom) * scale
                assert y + box["line"] * scale <= low + 1.01, (animation, layer.file, t, y)


@pytest.mark.parametrize(
    "animation", ["bounce", "slide_in", "shake_text", "color_shift", "karaoke"]
)
def test_at_rest_every_word_sits_exactly_where_word_boxes_puts_it(animation: str) -> None:
    draft = draft_with(animation)
    plan = build(draft)
    for index, overlay in enumerate(draft.timeline.tracks.text):
        words = word_boxes(plan.layouts[index], MEASURE)
        end = overlay.end_ms / 1000
        for layer in layers(plan, index):
            for t in (end - 0.5, end):
                assert evaluate(layer.x, t) == pytest.approx(round(words[layer.word].x), abs=1e-6)
                assert evaluate(layer.y, t) == pytest.approx(round(words[layer.word].y), abs=1e-6)


def test_a_wave_word_starts_at_rest_and_bobs_around_its_place() -> None:
    draft = draft_with("wave")
    plan = build(draft)
    assert WAVE_AMPLITUDE == 8 and WAVE_PERIOD_S == 1.2
    for index, overlay in enumerate(draft.timeline.tracks.text):
        words = word_boxes(plan.layouts[index], MEASURE)
        start = overlay.start_ms / 1000
        for layer in layers(plan, index):
            home = round(words[layer.word].y)
            assert evaluate(layer.x, start) == pytest.approx(round(words[layer.word].x))
            assert evaluate(layer.y, start) == pytest.approx(home)  # mean position at t = start
            # past the ramp the word swings the full amplitude both ways, mean = its place
            swing = [
                evaluate(layer.y, start + 0.5 + WAVE_PERIOD_S * k / 64) - home for k in range(64)
            ]
            assert max(swing) == pytest.approx(WAVE_AMPLITUDE, abs=0.1)
            assert min(swing) == pytest.approx(-WAVE_AMPLITUDE, abs=0.1)
            assert sum(swing) / 64 == pytest.approx(0, abs=1e-6)


def test_wave_words_are_out_of_step_with_their_neighbours() -> None:
    plan = build(draft_with("wave"))
    first, second = layers(plan, 0)[:2]
    at = 1.0
    home = [round(w.y) for w in word_boxes(plan.layouts[0], MEASURE)[:2]]
    assert evaluate(first.y, at) - home[0] != pytest.approx(evaluate(second.y, at) - home[1])
    assert all(layer.alpha is None for layer in layers(plan, 0))


def test_bounce_drops_in_staggered_overshoots_a_little_and_rests() -> None:
    draft = draft_with("bounce")
    plan = build(draft)
    assert (BOUNCE_MS, BOUNCE_STEP_MS) == (450, 60)
    start = draft.timeline.tracks.text[1].start_ms / 1000
    drawn = layers(plan, 1)
    words = word_boxes(plan.layouts[1], MEASURE)
    appear = [layer.on for layer in drawn]
    assert appear == [pytest.approx(start + k * 0.06) for k in range(len(drawn))]
    for layer in drawn:
        home = round(words[layer.word].y)
        assert evaluate(layer.y, layer.on) < home - 12  # begins well above its place
        heights = [evaluate(layer.y, layer.on + k * 0.01) - home for k in range(46)]
        assert max(heights) > 0  # it dips below its place once (the bounce)
        assert max(heights) < 12
        assert evaluate(layer.y, layer.on + 0.45) == pytest.approx(home)
        assert layer.alpha is not None and evaluate(layer.alpha, layer.on) == 0
        assert evaluate(layer.alpha, layer.on + 0.45) == 1


def test_slide_in_comes_from_the_left_staggered_with_alpha() -> None:
    draft = draft_with("slide_in")
    plan = build(draft)
    assert (SLIDE_MS, SLIDE_STEP_MS) == (300, 50)
    start = draft.timeline.tracks.text[1].start_ms / 1000
    words = word_boxes(plan.layouts[1], MEASURE)
    drawn = layers(plan, 1)
    assert [layer.on for layer in drawn] == [
        pytest.approx(start + k * 0.05) for k in range(len(drawn))
    ]
    for layer in drawn:
        home = round(words[layer.word].x)
        assert evaluate(layer.x, layer.on) < home  # starts to the left
        xs = [evaluate(layer.x, layer.on + k * 0.01) for k in range(31)]
        assert xs == sorted(xs)  # only ever moves right
        assert evaluate(layer.y, layer.on) == pytest.approx(round(words[layer.word].y))
        assert layer.alpha is not None and evaluate(layer.alpha, layer.on) == 0
        assert evaluate(layer.alpha, layer.on + 0.3) == 1
    far = max(drawn, key=lambda layer: words[layer.word].x)
    assert evaluate(far.x, far.on) == pytest.approx(round(words[far.word].x) - 60)


def test_shake_text_jitters_the_whole_block_together_then_rests() -> None:
    draft = draft_with("shake_text")
    plan = build(draft)
    assert (SHAKE_TEXT_MS, SHAKE_TEXT_X, SHAKE_TEXT_Y) == (600, 18, 14)
    for index, overlay in enumerate(draft.timeline.tracks.text):
        start = overlay.start_ms / 1000
        words = word_boxes(plan.layouts[index], MEASURE)
        drawn = layers(plan, index)
        moved = 0.0
        for k in range(36):
            t = start + k * 0.01
            offsets = {
                (
                    round(evaluate(layer.x, t) - round(words[layer.word].x), 6),
                    round(evaluate(layer.y, t) - round(words[layer.word].y), 6),
                )
                for layer in drawn
            }
            assert len(offsets) == 1  # every word moves by the same amount
            dx, dy = next(iter(offsets))
            assert abs(dx) <= SHAKE_TEXT_X and abs(dy) <= SHAKE_TEXT_Y
            moved = max(moved, abs(dx), abs(dy))
        assert moved > 6  # a visible shake
        assert all(layer.on == start for layer in drawn)


def test_color_shift_crossfades_an_accent_layer_over_a_white_one() -> None:
    draft = draft_with("color_shift")
    plan = build(draft)
    assert COLOR_SHIFT_PERIOD_S == 1.6
    for index, overlay in enumerate(draft.timeline.tracks.text):
        start = overlay.start_ms / 1000
        drawn = layers(plan, index)
        count = len(word_boxes(plan.layouts[index], MEASURE))
        assert len(drawn) == 2 * count
        white = [layer for layer in drawn if not layer.accent]
        accent = [layer for layer in drawn if layer.accent]
        assert len(white) == len(accent) == count
        assert all(layer.alpha is None and layer.border for layer in white)
        assert all(layer.alpha is not None and not layer.border for layer in accent)
        for layer in accent:
            assert layer.alpha is not None
            assert evaluate(layer.alpha, start) == pytest.approx(0, abs=1e-9)  # starts white
            assert evaluate(layer.alpha, start + 0.8) == pytest.approx(1)  # accent halfway
            assert evaluate(layer.alpha, start + 1.6) == pytest.approx(0, abs=1e-9)  # and back
            ramp = [evaluate(layer.alpha, start + k * 0.05) for k in range(33)]
            assert min(ramp) >= -1e-9 and max(ramp) <= 1 + 1e-9


def test_karaoke_turns_the_words_accent_one_after_another_evenly() -> None:
    draft = draft_with("karaoke")
    plan = build(draft)
    for index, overlay in enumerate(draft.timeline.tracks.text):
        start, end = overlay.start_ms / 1000, overlay.end_ms / 1000
        drawn = layers(plan, index)
        count = len(word_boxes(plan.layouts[index], MEASURE))
        accent = sorted((layer for layer in drawn if layer.accent), key=lambda a: a.word)
        white = sorted((layer for layer in drawn if not layer.accent), key=lambda a: a.word)
        assert len(accent) == len(white) == count
        turns = [layer.on for layer in accent]
        assert turns == sorted(turns) and len(set(turns)) == count
        assert turns[0] > start and turns[-1] < end  # starts white, ends accent
        gaps = [b - a for a, b in zip(turns, turns[1:], strict=False)]
        assert max(gaps) - min(gaps) < 0.003  # even (rounded to ms)
        for before, after in zip(white, accent, strict=True):
            assert (before.on, before.off) == (start, after.on)  # white until its turn
            assert after.off == end
            assert before.x == after.x and before.y == after.y
            assert before.border and after.border


@pytest.mark.parametrize("animation", NEW)
def test_the_block_box_is_one_fixed_drawbox_and_every_word_is_read_from_its_own_file(
    animation: str,
) -> None:
    draft = draft_with(animation)
    plan = build(draft)
    staggered = animation in ("bounce", "slide_in")  # their box comes in with the words
    if not staggered:
        assert plan.filter_graph.count("drawbox=") == 2  # one per overlay
    for index, overlay in enumerate(draft.timeline.tracks.text):
        layout = plan.layouts[index]
        box = (
            f"drawbox=x={layout.left}:y={layout.top}:w={layout.width}:h={layout.height}:"
            f"color=black@0.4:t=fill:enable='between(t,{overlay.start_ms / 1000:.3f},"
            f"{overlay.end_ms / 1000:.3f})'"
        )
        if staggered:  # the whole block's box, from the last word's turn to the overlay's end
            box = box.split("enable=")[0]
        assert box in plan.filter_graph
    words = [w.text for w in word_boxes(plan.layouts[1], MEASURE)]
    staged = {f.name: f.text for f in plan.staged if f.name.startswith("overlay_01_w")}
    assert list(staged.values()) == words
    assert "overlay_01.txt" not in {f.name for f in plan.staged}
    for filters in re.findall(r"drawtext=[^;]*?enable='[^']*'", plan.filter_graph):
        assert "textfile=overlay_" in filters and "expansion=none" in filters
        assert not re.search(r"[:]text=", filters)  # never `text=...` inline
        assert "y_align=font" in filters
    assert not any(word in plan.filter_graph for word in words)


def test_a_text_that_looks_like_an_expression_stays_in_its_file_only() -> None:
    nasty = "Giảm 50% %{pid} 'a':b,c"
    plan = build(draft_with("karaoke", cta=nasty))
    staged = [f.text for f in plan.staged if f.name.startswith("overlay_01_w")]
    assert staged and "%{pid}" in staged
    assert "pid" not in plan.filter_graph and "Giảm" not in plan.filter_graph


# ---------------------------------------------------------------- renderer: cost guard


def short_words(count: int) -> str:
    return " ".join(f"ăn{n}" for n in range(count))


@pytest.mark.parametrize("animation", ["color_shift", "karaoke"])
def test_two_layer_animations_draw_two_filters_per_word_up_to_the_guard(animation: str) -> None:
    assert TWO_LAYER_MAX_WORDS == 14
    plan = build(draft_with(animation, cta=short_words(14)))
    assert len(layers(plan, 1)) == 28
    assert not [w for w in plan.warnings if "text_animation_simplified" in w]


@pytest.mark.parametrize("animation", ["color_shift", "karaoke"])
def test_a_longer_line_is_drawn_as_fade_with_a_warning(animation: str) -> None:
    draft = draft_with(animation, cta=short_words(15))
    plan = build(draft)
    cta = draft.timeline.tracks.text[1]
    assert layers(plan, 1) == []  # no per-word layers
    assert "overlay_01.txt" in {f.name for f in plan.staged}
    start, end = f"{cta.start_ms / 1000:.3f}", f"{cta.end_ms / 1000:.3f}"
    fade = f"alpha='clip(min((t-{start})/0.300,({end}-t)/0.300),0,1)'"
    assert fade in plan.filter_graph
    found = [w for w in plan.warnings if w.startswith("text_animation_simplified:")]
    assert len(found) == 1 and "overlay 1" in found[0] and animation in found[0]
    assert len(layers(plan, 0)) > 0  # the short overlay keeps its animation


@pytest.mark.parametrize("animation", ["wave", "bounce", "slide_in", "shake_text"])
def test_one_layer_animations_draw_one_filter_per_word(animation: str) -> None:
    plan = build(draft_with(animation))
    for index in (0, 1):
        assert len(layers(plan, index)) == len(word_boxes(plan.layouts[index], MEASURE))
