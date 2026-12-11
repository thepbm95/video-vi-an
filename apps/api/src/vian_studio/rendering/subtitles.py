"""On-screen text: safe-zone layout done in Python, drawn from files (Spec §9.3, §17.1).

Text overlays are untrusted (they come from Claude and from the transcripts it saw), so no
overlay text ever reaches a command line or a filtergraph: `TextLayouter.layout` wraps it to
lines and the renderer writes `TextLayout.file_text` to a UTF-8 file that `drawtext` reads
with `textfile=` (and `expansion=none`, so `%{...}` in the text stays text).

Layout is computed in the 1080x1920 reference frame. The safe zone keeps text clear of the
TikTok interface (status bar on top, caption/buttons at the bottom, button column on the
right); text is centred, so the usable width is symmetric around the frame centre. A style
shrinks its font in steps down to a minimum before the text is called an overflow; an
overflow (a word wider than the zone, too many lines, a block leaving the zone) is reported
both by the timeline validator and by technical QC.
"""

import re
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Protocol

from PIL import ImageFont

from vian_studio.config import Settings

REF_WIDTH = 1080
REF_HEIGHT = 1920
BOX_PADDING = 18  # px around the text block (drawtext boxborderw)
LINE_HEIGHT = 1.2  # multiple of the font size
SIZE_STEP = 4
# `body` and `cta` text is not shrunk below this many px while one more line would do (a phone
# screen: smaller text is hard to read); see `TextLayouter._fit`.
MIN_READABLE_SIZE = 48
READABLE_STYLES = ("body", "cta")
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_WINDOWS_FONTS = ("arialbd.ttf", "arial.ttf", "segoeui.ttf", "tahoma.ttf", "calibrib.ttf")
_SYSTEM_FONTS = (
    *(Path("C:/Windows/Fonts") / name for name in _WINDOWS_FONTS),
    Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
    Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"),
    Path("/System/Library/Fonts/Supplemental/Arial Bold.ttf"),
)


@dataclass(frozen=True)
class SafeZone:
    left: int
    right: int
    top: int
    bottom: int


SAFE_ZONE = SafeZone(left=60, right=120, top=200, bottom=480)

# position -> (anchor, y) in the 1080x1920 frame; "center": y is the middle of the block.
POSITION_ANCHORS: dict[str, tuple[str, int]] = {
    "top": ("top", 300),
    "middle": ("center", 960),
    "bottom": ("bottom", 1340),
}


@dataclass(frozen=True)
class StyleSpec:
    font_size: int
    min_font_size: int
    max_lines: int
    anchor: str  # "top" | "center" | "bottom": what y is (top edge, middle, bottom edge)
    y: int


STYLES: dict[str, StyleSpec] = {
    "hook_primary": StyleSpec(72, 52, 4, "top", 300),
    "body": StyleSpec(56, 44, 3, "bottom", 1340),
    "cta": StyleSpec(60, 46, 3, "bottom", 1400),
    "panel_label": StyleSpec(48, 36, 1, "top", 0),  # inside a split2/split3 panel
    # End card lines (rendering/end_card.py); placed with `layout_at`.
    "card_name": StyleSpec(72, 52, 2, "top", 0),
    "card_body": StyleSpec(44, 34, 3, "top", 0),
    "card_invite": StyleSpec(52, 40, 2, "top", 0),
}

PANEL_LABEL_GAP = 24  # px between a panel's top edge (or the safe zone's) and its label


def panel_label_top(panel: int, rows: int) -> int:
    """Top of panel `panel`'s label (0 = the clip's own, top panel) in a stack of `rows`
    panels: near the top of its panel, never above the safe zone."""
    return max(panel * (REF_HEIGHT // rows) + PANEL_LABEL_GAP, SAFE_ZONE.top + PANEL_LABEL_GAP)


class TextMeasure(Protocol):
    def width(self, text: str, size: int) -> float: ...


class ApproxMeasure:
    """Deterministic fallback when no font file is available (and in unit tests)."""

    def width(self, text: str, size: int) -> float:
        return 0.56 * size * len(text)


class PillowMeasure:
    """Real glyph widths of the font that drawtext will use."""

    def __init__(self, font: Path) -> None:
        self._font = font
        self._cache: dict[int, ImageFont.FreeTypeFont] = {}

    def width(self, text: str, size: int) -> float:
        face = self._cache.get(size)
        if face is None:
            face = self._cache[size] = ImageFont.truetype(str(self._font), size)
        return float(face.getlength(text))


def find_font(settings: Settings) -> Path | None:
    """The configured font if it exists, else the first usual system font, else None."""
    configured = settings.render_font_path
    if configured is not None and configured.is_file():
        return configured
    return next((path for path in _SYSTEM_FONTS if path.is_file()), None)


@dataclass(frozen=True)
class TextLayout:
    style: str
    lines: tuple[str, ...]
    font_size: int
    width: int
    height: int
    left: int
    top: int
    problems: tuple[str, ...]
    anchor: str = "top"  # how the renderer places it: "top", "center" or "bottom"

    @property
    def fits(self) -> bool:
        return not self.problems

    @property
    def file_text(self) -> str:
        """What goes into the `textfile=` file: the wrapped lines, nothing else."""
        return "\n".join(self.lines)


def clean_text(text: str) -> str:
    """NFC, control characters removed, runs of spaces collapsed per line, blank lines dropped."""
    normalized = unicodedata.normalize("NFC", _CONTROL.sub("", text.replace("\r\n", "\n")))
    lines = (" ".join(line.split()) for line in normalized.replace("\r", "\n").split("\n"))
    return "\n".join(line for line in lines if line)


@dataclass(frozen=True)
class WordBox:
    """One word of a laid-out text block, where drawtext must put it (1080x1920 frame)."""

    text: str
    x: float  # left edge
    y: float  # top of its line's font box (drawtext `y_align=font`)
    line: int
    start: int  # offset in the block's lines joined by single spaces
    end: int


def word_boxes(layout: TextLayout, measure: TextMeasure) -> tuple[WordBox, ...]:
    """Each word of `layout` at its place in the centred block: typewriter and highlight draw
    word by word, and must put every word exactly where the whole line would have put it."""
    boxes: list[WordBox] = []
    line_px = round(layout.font_size * LINE_HEIGHT)
    top = layout.top + BOX_PADDING
    offset = 0
    for number, line in enumerate(layout.lines):
        left = (REF_WIDTH - measure.width(line, layout.font_size)) / 2
        position = 0
        for word in line.split(" "):
            x = left + measure.width(line[:position], layout.font_size)
            start = offset + position
            boxes.append(WordBox(word, x, top + number * line_px, number, start, start + len(word)))
            position += len(word) + 1
        offset += len(line) + 1
    return tuple(boxes)


def highlighted_words(
    layout: TextLayout, boxes: Sequence[WordBox], phrase: str | None
) -> frozenset[int]:
    """Indexes of the words `phrase` touches (it may cross a line break); none if absent."""
    if not phrase:
        return frozenset()
    wanted = clean_text(phrase).replace("\n", " ")
    at = " ".join(layout.lines).find(wanted) if wanted else -1
    if at < 0:
        return frozenset()
    stop = at + len(wanted)
    return frozenset(i for i, box in enumerate(boxes) if box.start < stop and box.end > at)


def slam_chunks(count: int) -> list[int]:
    """How `count` words are split into slam chunks of at most 3: as few chunks as possible
    (ceil(count / 3)), as even as possible, the bigger ones first (5 -> [3, 2], 7 -> [3, 2, 2])."""
    if count <= 0:
        return []
    chunks = -(-count // 3)
    base, extra = divmod(count, chunks)
    return [base + 1 if number < extra else base for number in range(chunks)]


SLAM_REACH = 12  # px a slam chunk may leave its block by (the block has 18 px of padding)


def slam_peak(
    rect: tuple[float, float, float, float], layout: TextLayout, zone: SafeZone, limit: float
) -> float:
    """The largest scale (at most `limit`, at least 1) a chunk occupying `rect` (left, top,
    right, bottom, 1080x1920 frame) may start at when it grows about its own centre: no side may
    pass the block's edge + SLAM_REACH px, nor the safe zone. A chunk that fills its line gets
    only the block's padding, a short chunk in a wide block the full `limit`."""
    left, top, right, bottom = rect
    margin = max(zone.left, zone.right)
    bounds = (
        max(layout.left - SLAM_REACH, margin),
        max(layout.top - SLAM_REACH, zone.top),
        min(layout.left + layout.width + SLAM_REACH, REF_WIDTH - margin),
        min(layout.top + layout.height + SLAM_REACH, REF_HEIGHT - zone.bottom),
    )
    centre_x, centre_y = (left + right) / 2, (top + bottom) / 2
    rooms_and_distances = (
        (left - bounds[0], centre_x - left),
        (top - bounds[1], centre_y - top),
        (bounds[2] - right, right - centre_x),
        (bounds[3] - bottom, bottom - centre_y),
    )
    peak = limit
    for room, distance in rooms_and_distances:
        if distance > 0:
            peak = min(peak, 1 + max(0.0, room) / distance)
    return max(1.0, peak)


def punch_peak(layout: TextLayout, zone: SafeZone, pad: int, limit: float) -> float:
    """The scale (at most `limit`) a hook block may start at when it grows about its centre and
    stays inside the safe zone: `pad` px of padding do not scale (the box is drawn with a fixed
    `boxborderw`), the text between them does. At most 1 for a block that already touches the
    zone; the caller draws such a hook another way."""
    zone_width = REF_WIDTH - 2 * max(zone.left, zone.right)
    fit_width = (zone_width - 2 * pad) / max(1, layout.width - 2 * pad)
    centre = layout.top + layout.height / 2
    half_room = min(centre - zone.top, REF_HEIGHT - zone.bottom - centre)
    fit_height = 2 * (half_room - pad) / max(1, layout.height - 2 * pad)
    return min(limit, fit_width, fit_height)


class TextLayouter:
    def __init__(self, measure: TextMeasure, zone: SafeZone = SAFE_ZONE) -> None:
        self.measure = measure
        self.zone = zone
        margin = max(zone.left, zone.right)  # centred text: the wider margin binds both sides
        self.max_box_width = REF_WIDTH - 2 * margin
        self.max_line_width = self.max_box_width - 2 * BOX_PADDING

    def layout(self, text: str, style: str, position: str | None = None) -> TextLayout:
        spec = STYLES[style]
        if position is not None:
            anchor, y = POSITION_ANCHORS[position]
            spec = replace(spec, anchor=anchor, y=y)
        return self._fit(text, style, spec)

    def layout_at(self, text: str, style: str, top: int) -> TextLayout:
        """`style`'s font and line rules with the block's top edge at `top` (panel labels, end
        card lines); the safe-zone checks are the same as for overlays."""
        return self._fit(text, style, replace(STYLES[style], anchor="top", y=top))

    def _fit(self, text: str, style: str, spec: StyleSpec) -> TextLayout:
        cleaned = clean_text(text)
        if not cleaned:
            return self._build(style, spec, (), spec.font_size, ("text is empty",))
        size = spec.font_size
        while True:
            lines, problems = self._wrap(cleaned, size)
            if len(lines) > spec.max_lines:
                problems = [*problems, f"needs {len(lines)} lines; at most {spec.max_lines}"]
            if not problems:
                return self._build(style, spec, tuple(lines), size, ())
            if style in READABLE_STYLES and size - SIZE_STEP < MIN_READABLE_SIZE <= size:
                # the last size at 48 px or more: one more line before going smaller
                extra = self._with_extra_line(style, spec, lines, size)
                if extra is not None:
                    return extra
            if size - SIZE_STEP < spec.min_font_size:
                return self._build(style, spec, tuple(lines), size, tuple(problems))
            size -= SIZE_STEP

    def _with_extra_line(
        self, style: str, spec: StyleSpec, lines: list[str], size: int
    ) -> TextLayout | None:
        """`lines` wrapped at `size` (the last size at 48 px or more) with ONE line more than
        the style allows, if nothing else is wrong with them (no word wider than the zone) and the
        block then fits the safe zone; None otherwise (the font goes smaller, as it always did)."""
        if len(lines) > spec.max_lines + 1 or any(
            self.measure.width(word, size) > self.max_line_width
            for line in lines
            for word in line.split(" ")
        ):
            return None
        layout = self._build(style, spec, tuple(lines), size, ())
        return layout if layout.fits else None

    def _wrap(self, text: str, size: int) -> tuple[list[str], list[str]]:
        lines: list[str] = []
        problems: list[str] = []
        for paragraph in text.split("\n"):
            current = ""
            for word in paragraph.split(" "):
                if self.measure.width(word, size) > self.max_line_width:
                    problems.append(f"word {word[:24]!r} is wider than the safe zone")
                candidate = word if not current else f"{current} {word}"
                if current and self.measure.width(candidate, size) > self.max_line_width:
                    lines.append(current)
                    current = word
                else:
                    current = candidate
            lines.append(current)
        return lines, list(dict.fromkeys(problems))

    def _build(
        self,
        style: str,
        spec: StyleSpec,
        lines: tuple[str, ...],
        size: int,
        problems: tuple[str, ...],
    ) -> TextLayout:
        line_height = round(size * LINE_HEIGHT)
        widest = max((self.measure.width(line, size) for line in lines), default=0.0)
        width = min(round(widest) + 2 * BOX_PADDING, REF_WIDTH)
        height = len(lines) * line_height + 2 * BOX_PADDING
        left = (REF_WIDTH - width) // 2
        if spec.anchor == "top":
            top = spec.y
        elif spec.anchor == "center":
            top = spec.y - height // 2
        else:
            top = spec.y - height
        found = list(problems)
        if top < self.zone.top or top + height > REF_HEIGHT - self.zone.bottom:
            found.append("the text block leaves the safe zone vertically")
        if left < max(self.zone.left, self.zone.right) or (
            left + width > REF_WIDTH - max(self.zone.left, self.zone.right)
        ):
            found.append("the text block is wider than the safe zone")
        return TextLayout(
            style=style,
            lines=lines,
            font_size=size,
            width=width,
            height=height,
            left=left,
            top=top,
            problems=tuple(dict.fromkeys(found)),
            anchor=spec.anchor,
        )
