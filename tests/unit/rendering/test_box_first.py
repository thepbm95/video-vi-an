"""Box first (K3): a text drawn word by word keeps its background box in step with its words.

The block's 40 % box was one `drawbox` that showed from the overlay's first millisecond, so a text
that types, bounces, slides or slams in showed an empty dark box before (and, for typewriter, around
the few words that were there). The box now grows with the words that are on screen and, where the
first word fades in (bounce, slide_in), fades in with it in four steps. Text that is not drawn word
by word (none, fade, pop, wave, ...) is drawn as before (pinned by test_more_text_animations)."""

import re
from pathlib import Path
from typing import Any, NamedTuple

import pytest
from tests.helpers.drawexpr import argument, drawtexts, evaluate
from tests.helpers.planning import make_bounds
from tests.helpers.timelines import make_effect_draft

from vian_studio.config import Settings
from vian_studio.planning.schemas import TimelineDraft
from vian_studio.rendering.filtergraph import (
    BOUNCE_ALPHA_MS,
    BOX_OPEN,
    BOX_READABLE,
    SLAM_MS,
    SLIDE_MS,
    ClipAsset,
    FfmpegPlan,
    FilterGraphBuilder,
    RenderAssets,
    RenderQuality,
)
from vian_studio.rendering.subtitles import (
    BOX_PADDING,
    LINE_HEIGHT,
    ApproxMeasure,
    TextLayouter,
    word_boxes,
)

BOUNDS = make_bounds(20)
SOURCE = Path("C:/data/source.mp4")
FONT = Path("C:/Windows/Fonts/arial.ttf")
MEASURE = ApproxMeasure()
LAYOUTER = TextLayouter(MEASURE)
HOOK = "Bún chả Hà Nội thơm lừng khói than hoa ngon quá"  # ten words, three lines
CTA = "Ghé quán ăn thử ngay hôm nay"  # six words
FORMAT_FOR = {"typewriter": "kitchen", "bounce": "story", "slide_in": "story", "slam": "story"}
RAMP_MS = {"typewriter": 0, "bounce": BOUNCE_ALPHA_MS, "slide_in": SLIDE_MS, "slam": 0}
# how long after a word starts the box has settled on it (it holds the word from BOX_READABLE of
# the way through its fade), with some room
SETTLE_MS = {
    "typewriter": 0,
    "slam": SLAM_MS,
    "bounce": round(BOX_READABLE * BOUNCE_ALPHA_MS) + 40,
    "slide_in": round(BOX_READABLE * SLIDE_MS) + 40,
}
OPEN_MS = {a: round(BOX_OPEN * RAMP_MS[a]) for a in RAMP_MS}
FPS = 30
FRAME_MS = 1000 / FPS
BOX_ALPHA = 0.4
BOX = re.compile(
    r"drawbox=x=(\d+):y=(\d+):w=(\d+):h=(\d+):color=black@([\d.]+):t=fill:enable='([^']*)'"
)


def draft_with(
    animation: str, *, hook: str = HOOK, cta: str = CTA, video_format: str | None = None
) -> TimelineDraft:
    def edit(raw: dict[str, Any]) -> None:
        for number, words in enumerate((hook, cta)):
            raw["timeline"]["tracks"]["text"][number].update(animation=animation, text=words)

    return make_effect_draft(
        BOUNDS, edit, video_format=video_format or FORMAT_FOR.get(animation, "story")
    )


def build(draft: TimelineDraft) -> FfmpegPlan:
    builder = FilterGraphBuilder(Settings(_env_file=None, render_fps=FPS), LAYOUTER)
    assets = RenderAssets(clips={s: ClipAsset(SOURCE, True) for s in BOUNDS}, font=FONT)
    return builder.build(
        draft, assets, quality=RenderQuality.REVIEW, ffmpeg="ffmpeg", output=Path("out.mp4")
    )


class Box(NamedTuple):
    left: int
    top: int
    width: int
    height: int
    alpha: float
    enable: str

    def on(self, t: float) -> bool:
        return evaluate(self.enable, t=t) > 0


def boxes_of(plan: FfmpegPlan, start: float, end: float) -> list[Box]:
    """The drawboxes of the graph whose window lies inside [start, end] (one overlay's)."""
    found = []
    for match in BOX.finditer(plan.filter_graph):
        x, y, w, h, alpha, enable = match.groups()
        box = Box(int(x), int(y), int(w), int(h), float(alpha), enable)
        times = [float(n) for n in re.findall(r"\d+\.\d+", box.enable)]
        if times and start - 1e-6 <= min(times) and max(times) <= end + 1e-6:
            found.append(box)
    return found


def word_windows(plan: FfmpegPlan, index: int) -> list[float]:
    """When each word of overlay `index` starts to be drawn, in word order, in seconds."""
    drawn = drawtexts(plan.filter_graph, f"overlay_{index:02d}_w")
    by_word: dict[int, float] = {}
    for filters in drawn:
        number = int(re.search(r"_w(\d+)\.txt", argument("textfile", filters)).group(1))  # type: ignore[union-attr]
        low = float(re.search(r"between\(t,([0-9.]+),", filters).group(1))  # type: ignore[union-attr]
        by_word[number] = low
    return [by_word[n] for n in sorted(by_word)]


ANIMATIONS = sorted(FORMAT_FOR)


@pytest.mark.parametrize("animation", ANIMATIONS)
def test_the_box_never_shows_before_the_first_word(animation: str) -> None:
    draft = draft_with(animation)
    plan = build(draft)
    for index, overlay in enumerate(draft.timeline.tracks.text):
        start, end = overlay.start_ms / 1000, overlay.end_ms / 1000
        first = word_windows(plan, index)[0]
        boxes = boxes_of(plan, start, end)
        assert boxes
        for ms in range(round(start * 1000), round(end * 1000), 5):
            if ms / 1000 < first - 1e-6:
                assert not any(box.on(ms / 1000) for box in boxes), (animation, ms)


@pytest.mark.parametrize("animation", ANIMATIONS)
def test_one_box_at_a_time_so_the_alpha_never_stacks(animation: str) -> None:
    draft = draft_with(animation)
    plan = build(draft)
    for overlay in draft.timeline.tracks.text:
        start, end = overlay.start_ms / 1000, overlay.end_ms / 1000
        boxes = boxes_of(plan, start, end)
        for ms in range(round(start * 1000), round(end * 1000) + 1, 5):
            assert sum(box.on(ms / 1000) for box in boxes) <= 1, (animation, ms)


@pytest.mark.parametrize("animation", ANIMATIONS)
def test_the_box_covers_every_word_that_is_on_screen(animation: str) -> None:
    draft = draft_with(animation)
    plan = build(draft)
    for index, overlay in enumerate(draft.timeline.tracks.text):
        layout = plan.layouts[index]
        start, end = overlay.start_ms / 1000, overlay.end_ms / 1000
        boxes = boxes_of(plan, start, end)
        full = max(boxes, key=lambda b: b.width * b.height)
        scale = full.width / layout.width
        line = round(layout.font_size * LINE_HEIGHT)
        words = word_boxes(layout, MEASURE)
        for word, on in zip(words, word_windows(plan, index), strict=True):
            t = min(end - 0.001, on + SETTLE_MS[animation] / 1000)
            here = [box for box in boxes if box.on(t)]
            assert len(here) == 1, (animation, index, word.text, t)
            box = here[0]
            right = word.x + MEASURE.width(word.text, layout.font_size)
            assert box.left <= word.x * scale + 1.5
            assert box.left + box.width >= right * scale - 1.5
            assert box.top <= word.y * scale + 1.5
            assert box.top + box.height >= (word.y + line) * scale - 1.5


@pytest.mark.parametrize("animation", ANIMATIONS)
def test_the_whole_block_box_is_what_it_always_was_once_every_word_is_on(animation: str) -> None:
    draft = draft_with(animation)
    plan = build(draft)
    for index, overlay in enumerate(draft.timeline.tracks.text):
        layout = plan.layouts[index]
        start, end = overlay.start_ms / 1000, overlay.end_ms / 1000
        boxes = boxes_of(plan, start, end)
        last = max(word_windows(plan, index)) + SETTLE_MS[animation] / 1000
        final = [box for box in boxes if box.on(min(end - 0.001, last + 0.2))]
        assert len(final) == 1
        box = final[0]
        # the same rectangle and alpha as the one fixed box (scale 1 at REVIEW: see drawbox of
        # the other animations); and it lasts to the overlay's last moment
        scale = box.width / layout.width
        assert box.left == round(layout.left * scale)
        assert box.top == round(layout.top * scale)
        assert box.height == round(layout.height * scale)
        assert box.alpha == BOX_ALPHA
        assert box.on(end)


@pytest.mark.parametrize("animation", ["bounce", "slide_in"])
def test_where_the_first_word_fades_in_the_box_fades_in_with_it(animation: str) -> None:
    draft = draft_with(animation)
    plan = build(draft)
    overlay = draft.timeline.tracks.text[0]
    start, end = overlay.start_ms / 1000, overlay.end_ms / 1000
    first = word_windows(plan, 0)[0]
    ramp = RAMP_MS[animation] / 1000
    boxes = boxes_of(plan, start, end)
    alphas = []
    for ms in range(round(first * 1000), round((first + ramp) * 1000) + 40):
        shown = [box for box in boxes if box.on(ms / 1000)]
        alphas.append(shown[0].alpha if shown else 0.0)
        word_alpha = min(1.0, (ms / 1000 - first) / ramp)
        assert alphas[-1] <= BOX_ALPHA * word_alpha + 1e-3, (ms, alphas[-1])
    assert alphas == sorted(alphas) and alphas[0] == 0.0 and alphas[-1] == BOX_ALPHA
    assert len(set(alphas)) >= 4  # one level a frame, not a jump


@pytest.mark.parametrize("animation", ANIMATIONS)
def test_the_box_grows_with_the_words_and_ends_as_wide_as_the_block(animation: str) -> None:
    draft = draft_with(animation)
    plan = build(draft)
    overlay = draft.timeline.tracks.text[0]
    start, end = overlay.start_ms / 1000, overlay.end_ms / 1000
    boxes = boxes_of(plan, start, end)
    first = word_windows(plan, 0)[0]
    early = next(box for box in boxes if box.on(first + 0.07))
    late = next(box for box in boxes if box.on(end - 0.001))
    assert early.width < late.width and early.height < late.height
    assert early.left >= late.left and early.left + early.width <= late.left + late.width


def test_a_text_without_a_per_word_effect_keeps_its_one_box_from_the_first_ms() -> None:
    for animation in ("wave", "karaoke", "shake_text", "color_shift"):
        draft = draft_with(
            animation, video_format="kitchen" if animation == "shake_text" else "story"
        )
        plan = build(draft)
        for overlay in draft.timeline.tracks.text:
            start, end = overlay.start_ms / 1000, overlay.end_ms / 1000
            boxes = boxes_of(plan, start, end)
            assert len(boxes) == 1 and boxes[0].alpha == BOX_ALPHA
            assert boxes[0].enable == f"between(t,{start:.3f},{end:.3f})"


@pytest.mark.parametrize("animation", ["bounce", "slide_in"])
def test_the_box_opens_early_but_never_ahead_of_a_word_that_has_barely_started(
    animation: str,
) -> None:
    draft = draft_with(animation)
    plan = build(draft)
    for index, overlay in enumerate(draft.timeline.tracks.text):
        layout = plan.layouts[index]
        start, end = overlay.start_ms / 1000, overlay.end_ms / 1000
        boxes = boxes_of(plan, start, end)
        scale = max(boxes, key=lambda b: b.width).width / layout.width
        line = round(layout.font_size * LINE_HEIGHT)
        words = word_boxes(layout, MEASURE)
        ons = word_windows(plan, index)
        for ms in range(round(start * 1000), round(end * 1000), 3):
            here = [box for box in boxes if box.on(ms / 1000)]
            if not here:
                continue
            # a word can move the box from BOX_OPEN of its fade (a sample is drawn for its end)
            seen = [
                w
                for w, on in zip(words, ons, strict=True)
                if on + OPEN_MS[animation] / 1000 <= (ms + FRAME_MS + 1) / 1000
            ]
            assert seen, (animation, ms)  # no box before a word has begun to show
            box = here[0]
            right = max(w.x + MEASURE.width(w.text, layout.font_size) for w in seen) + BOX_PADDING
            bottom = layout.top + 2 * BOX_PADDING + (max(w.line for w in seen) + 1) * line
            assert box.left + box.width <= min(layout.left + layout.width, right) * scale + 1.5
            assert box.top + box.height <= min(layout.top + layout.height, bottom) * scale + 1.5


@pytest.mark.parametrize("animation", ["bounce", "slide_in"])
def test_the_box_is_never_smaller_than_any_word_that_can_be_read(animation: str) -> None:
    """The hard floor: at every sampled t (every ms), the box holds the box of every word whose
    fade has passed 0.45, read back from the drawtext's own alpha/x/y expressions."""
    draft = draft_with(animation)
    plan = build(draft)
    for index, overlay in enumerate(draft.timeline.tracks.text):
        layout = plan.layouts[index]
        start, end = overlay.start_ms / 1000, overlay.end_ms / 1000
        boxes = boxes_of(plan, start, end)
        scale = max(boxes, key=lambda b: b.width).width / layout.width
        drawn = drawtexts(plan.filter_graph, f"overlay_{index:02d}_w")
        staged = {f.name: f.text for f in plan.staged if f.text is not None}
        line = round(layout.font_size * LINE_HEIGHT) * scale
        words = []
        for filters in drawn:
            file = argument("textfile", filters)
            width = MEASURE.width(staged[file], layout.font_size) * scale
            words.append((filters, width))
        checked = 0
        for ms in range(round(start * 1000), round((start + 1.4) * 1000)):
            t = ms / 1000
            here = [box for box in boxes if box.on(t)]
            for filters, width in words:
                low, high = (
                    float(v)
                    for v in re.search(r"between\(t,([0-9.]+),([0-9.]+)\)", filters).groups()
                )  # type: ignore[union-attr]
                if not low <= t <= high:
                    continue
                if evaluate(argument("alpha", filters), t=t) < BOX_READABLE:
                    continue
                x = evaluate(argument("x", filters), t=t)
                y = evaluate(argument("y", filters), t=t)
                assert len(here) == 1, (animation, ms)
                box = here[0]
                checked += 1
                assert box.left <= x + 0.5, (animation, ms, box, x)
                assert box.left + box.width >= x + width - 0.5, (animation, ms, box, x, width)
                assert box.top <= y + 0.5 and box.top + box.height >= y + line - 0.5, (ms, box, y)
        assert checked > 1000


@pytest.mark.parametrize("animation", ["bounce", "slide_in"])
def test_the_box_is_sampled_once_a_frame_of_the_render_fps(animation: str) -> None:
    for fps in (24, 30, 60):
        builder = FilterGraphBuilder(Settings(_env_file=None, render_fps=fps), LAYOUTER)
        draft = draft_with(animation)
        assets = RenderAssets(clips={s: ClipAsset(SOURCE, True) for s in BOUNDS}, font=FONT)
        plan = builder.build(
            draft, assets, quality=RenderQuality.REVIEW, ffmpeg="ffmpeg", output=Path("out.mp4")
        )
        overlay = draft.timeline.tracks.text[0]
        boxes = boxes_of(plan, overlay.start_ms / 1000, overlay.end_ms / 1000)
        edges = sorted(float(n) for b in boxes[:-1] for n in re.findall(r"\d+\.\d+", b.enable))
        gaps = {round(b - a, 3) for a, b in zip(edges, edges[1:], strict=False) if b - a > 0.001}
        assert gaps and max(gaps) <= 1.0 / fps + 0.0011, (fps, gaps)  # one window a frame


def test_a_slam_box_swells_with_its_word_at_the_punch_frame() -> None:
    draft = draft_with("slam")
    plan = build(draft)
    overlay = draft.timeline.tracks.text[0]
    start, end = overlay.start_ms / 1000, overlay.end_ms / 1000
    boxes = boxes_of(plan, start, end)
    first = word_windows(plan, 0)[0]
    early = next(box for box in boxes if box.on(first + 0.002))
    settled = next(box for box in boxes if box.on(first + SLAM_MS / 1000 + 0.02))
    assert early.width > settled.width and early.height > settled.height
