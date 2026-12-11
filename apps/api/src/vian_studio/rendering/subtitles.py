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

import math
import re
import unicodedata
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING, Protocol

from PIL import ImageFont

from vian_studio.config import Settings
from vian_studio.rendering.font_packs import FontSpec, font_file, load_face

if TYPE_CHECKING:  # planning.schemas imports the renderer (planning.effects): no cycle at run time
    from vian_studio.planning.schemas import Placement

REF_WIDTH = 1080
REF_HEIGHT = 1920
BOX_PADDING = 18  # px around the text block (drawtext boxborderw)
LINE_HEIGHT = 1.2  # multiple of the font size
SIZE_STEP = 4
# `body` and `cta` text is not shrunk below this many px while one more line would do (a phone
# screen: smaller text is hard to read); see `TextLayouter._fit`.
MIN_READABLE_SIZE = 48
READABLE_STYLES = ("body", "cta")
# A placed text (the editor's move/scale/turn) is never drawn smaller than this after scaling:
# 48 px, and 52 px for the hook (its own minimum).
PLACEMENT_MIN_SIZE = MIN_READABLE_SIZE
PLACEMENT_MIN_HOOK_SIZE = 52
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
# Positions only the renderer gives a text (never stored on a timeline, so not in the API's
# `TextPosition`): "top_edge", the top edge of the safe zone (`dish_place.TOP_EDGE`).
RENDER_POSITIONS: dict[str, tuple[str, int]] = {"top_edge": ("top", SAFE_ZONE.top)}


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
    """Real glyph widths of the font that drawtext will use.

    `axes` are the variable-axis values by name (`{"weight": 800}`), as in a font pack; without
    them the font is measured at its default, exactly as before.
    """

    def __init__(self, font: Path, axes: Mapping[str, float] | None = None) -> None:
        self._font = font
        self._axes = dict(axes) if axes else None
        self._cache: dict[int, ImageFont.FreeTypeFont] = {}

    @classmethod
    def for_spec(cls, spec: FontSpec) -> "PillowMeasure":
        """Measure a font pack's font (headline or secondary) at its axes."""
        return cls(font_file(spec.file), dict(spec.axes))

    def width(self, text: str, size: int) -> float:
        face = self._cache.get(size)
        if face is None:
            face = self._cache[size] = load_face(self._font, size, self._axes)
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
    # Set only by a placement (the editor): the box above (left, top, width, height) is the block
    # BEFORE the turn, centred on (center_x, top + height / 2), and turned by `rotation` degrees
    # about that centre. Without a placement the block is centred on the frame, unturned.
    rotation: float = 0.0
    center_x: float = REF_WIDTH / 2

    @property
    def fits(self) -> bool:
        return not self.problems

    @property
    def bounds(self) -> tuple[int, int, int, int]:
        """(left, top, right, bottom) of the smallest upright box around the block once turned
        (the block itself when it is not turned)."""
        return _bounds(self.left, self.top, self.width, self.height, self.rotation, self.center_x)

    @property
    def file_text(self) -> str:
        """What goes into the `textfile=` file: the wrapped lines, nothing else."""
        return "\n".join(self.lines)


def _bounds(
    left: int, top: int, width: int, height: int, rotation: float, center_x: float
) -> tuple[int, int, int, int]:
    if rotation == 0:
        return left, top, left + width, top + height
    radians = math.radians(abs(rotation))
    sin, cos = math.sin(radians), math.cos(radians)
    half_wide = (width * cos + height * sin) / 2
    half_high = (width * sin + height * cos) / 2
    centre_y = top + height / 2
    return (
        math.floor(center_x - half_wide),
        math.floor(centre_y - half_high),
        math.ceil(center_x + half_wide),
        math.ceil(centre_y + half_high),
    )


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
    word by word, and must put every word exactly where the whole line would have put it.
    Coordinates are those of the block before any turn (`layout.rotation`)."""
    boxes: list[WordBox] = []
    line_px = round(layout.font_size * LINE_HEIGHT)
    top = layout.top + BOX_PADDING
    offset = 0
    for number, line in enumerate(layout.lines):
        left = layout.center_x - measure.width(line, layout.font_size) / 2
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
    def __init__(
        self,
        measure: TextMeasure,
        zone: SafeZone = SAFE_ZONE,
        *,
        balance: bool = False,
    ) -> None:
        self.measure = measure
        self.zone = zone
        # Balanced line breaks (even lines, no lone last word). Off = the old greedy wrap that the
        # SHA-pinned drawtext graphs were made with. The sites that own a `Settings` pass
        # `render_text_looks` for it, so the studio as it runs today (flag off) keeps its breaks
        # byte for byte; the text look pictures (look_layout) always balance: they are new.
        self.balance = balance
        margin = max(zone.left, zone.right)  # centred text: the wider margin binds both sides
        self.max_box_width = REF_WIDTH - 2 * margin
        self.max_line_width = self.max_box_width - 2 * BOX_PADDING

    def layout(
        self,
        text: str,
        style: str,
        position: str | None = None,
        placement: "Placement | None" = None,
    ) -> TextLayout:
        """The block for `text`. With a `placement` its centre is the placement's point (x, y as
        fractions of the frame), its font is the style's times the placement's scale (never
        under 48 px, 52 for the hook; wrapping may still shrink it down to that floor) and it is
        turned by the placement's rotation; the safe zone is checked against the turned block.
        A placement wins over `position`; with neither the block is the style's own."""
        spec = STYLES[style]
        if placement is not None:
            return self._fit_placed(text, style, spec, placement)
        if position is not None:
            anchor, y = POSITION_ANCHORS.get(position) or RENDER_POSITIONS[position]
            spec = replace(spec, anchor=anchor, y=y)
        return self._fit(text, style, spec)

    def _fit_placed(
        self, text: str, style: str, spec: StyleSpec, placement: "Placement"
    ) -> TextLayout:
        from vian_studio.planning.schemas import (  # local: see the TYPE_CHECKING import
            PLACEMENT_MAX_ROTATION,
            PLACEMENT_MAX_SCALE,
            PLACEMENT_MIN_SCALE,
        )

        floor = PLACEMENT_MIN_HOOK_SIZE if style == "hook_primary" else PLACEMENT_MIN_SIZE
        size = round(spec.font_size * placement.scale)
        spec = replace(
            spec,
            font_size=size,
            min_font_size=min(size, floor),
            anchor="center",
            y=round(placement.y * REF_HEIGHT),
        )
        problems: list[str] = []
        if not PLACEMENT_MIN_SCALE <= placement.scale <= PLACEMENT_MAX_SCALE:
            problems.append(
                f"scale {placement.scale} is outside {PLACEMENT_MIN_SCALE}-{PLACEMENT_MAX_SCALE}"
            )
        if abs(placement.rotation) > PLACEMENT_MAX_ROTATION:
            problems.append(
                f"the turn of {placement.rotation} degrees is beyond {PLACEMENT_MAX_ROTATION:g}"
            )
        if size < floor:
            problems.append(
                f"the text would be {size} px after scaling, smaller than the {floor} px floor"
            )
        if problems:
            cleaned = clean_text(text)
            lines = tuple(self._wrap(cleaned, size, self.balance)[0]) if cleaned else ()
            return self._build(style, spec, lines, size, tuple(problems), placement)
        return self._fit(text, style, spec, placement)

    def layout_at(self, text: str, style: str, top: int) -> TextLayout:
        """`style`'s font and line rules with the block's top edge at `top` (panel labels, end
        card lines); the safe-zone checks are the same as for overlays."""
        return self._fit(text, style, replace(STYLES[style], anchor="top", y=top))

    def _fit(
        self, text: str, style: str, spec: StyleSpec, placement: "Placement | None" = None
    ) -> TextLayout:
        cleaned = clean_text(text)
        if not cleaned:
            return self._build(style, spec, (), spec.font_size, ("text is empty",), placement)
        size = spec.font_size
        while True:
            lines, problems = self._wrap(cleaned, size, self.balance)
            if len(lines) > spec.max_lines:
                problems = [*problems, f"needs {len(lines)} lines; at most {spec.max_lines}"]
            if not problems:
                built = self._build(style, spec, tuple(lines), size, (), placement)
                # a placed block that leaves the safe zone (turned, or scaled up) shrinks too
                if placement is None or built.fits or size - SIZE_STEP < spec.min_font_size:
                    return built
            elif style in READABLE_STYLES and size - SIZE_STEP < MIN_READABLE_SIZE <= size:
                # the last size at 48 px or more: one more line before going smaller
                extra = self._with_extra_line(style, spec, lines, size, placement)
                if extra is not None:
                    return extra
            if size - SIZE_STEP < spec.min_font_size:
                return self._build(style, spec, tuple(lines), size, tuple(problems), placement)
            size -= SIZE_STEP

    def _with_extra_line(
        self,
        style: str,
        spec: StyleSpec,
        lines: list[str],
        size: int,
        placement: "Placement | None" = None,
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
        layout = self._build(style, spec, tuple(lines), size, (), placement)
        return layout if layout.fits else None

    def _wrap(self, text: str, size: int, balance: bool = False) -> tuple[list[str], list[str]]:
        """`text` as lines no wider than the zone. `balance`: a paragraph that needs several lines
        gets the same number of lines but of even length (see `_balanced`)."""
        lines: list[str] = []
        problems: list[str] = []
        for paragraph in text.split("\n"):
            words = paragraph.split(" ")
            too_wide = [w for w in words if self.measure.width(w, size) > self.max_line_width]
            problems.extend(f"word {word[:24]!r} is wider than the safe zone" for word in too_wide)
            wrapped = self._greedy(words, size, self.max_line_width)
            if balance and len(wrapped) > 1 and not too_wide:
                wrapped = self._balanced(words, size, len(wrapped))
            lines.extend(wrapped)
        return lines, list(dict.fromkeys(problems))

    def _greedy(self, words: Sequence[str], size: int, limit: float) -> list[str]:
        """Fill each line with as many words as fit `limit` (a word alone may be wider)."""
        lines: list[str] = []
        current = ""
        for word in words:
            candidate = word if not current else f"{current} {word}"
            if current and self.measure.width(candidate, size) > limit:
                lines.append(current)
                current = word
            else:
                current = candidate
        lines.append(current)
        return lines

    def _balanced(self, words: Sequence[str], size: int, count: int) -> list[str]:
        """`words` in exactly `count` lines (the number the greedy wrap needs) with the widest
        line as narrow as it can be, and among those the lines as even as can be: the last line
        is never a lone word when another break exists. Words keep their order."""
        total = len(words)
        widths: dict[tuple[int, int], float] = {}

        def width(first: int, end: int) -> float:
            key = (first, end)
            if key not in widths:
                widths[key] = self.measure.width(" ".join(words[first:end]), size)
            return widths[key]

        low = max(width(i, i + 1) for i in range(total))
        high = float(self.max_line_width)
        for _ in range(24):  # the narrowest limit that still needs no more than `count` lines
            middle = (low + high) / 2
            if len(self._greedy(words, size, middle)) <= count:
                high = middle
            else:
                low = middle
        limit = high
        inf = math.inf
        # cost[k][j]: least sum of squared slack when the first j words fill k lines
        cost = [[inf] * (total + 1) for _ in range(count + 1)]
        cut = [[0] * (total + 1) for _ in range(count + 1)]
        cost[0][0] = 0.0
        for k in range(1, count + 1):
            for j in range(k, total + 1):
                for i in range(k - 1, j):
                    line = width(i, j)
                    if line > limit or cost[k - 1][i] == inf:
                        continue
                    candidate = cost[k - 1][i] + (limit - line) ** 2
                    if candidate < cost[k][j]:
                        cost[k][j], cut[k][j] = candidate, i
        if cost[count][total] == inf:  # not expected; keep the greedy lines
            return self._greedy(words, size, self.max_line_width)
        lines: list[str] = []
        end = total
        for k in range(count, 0, -1):
            first = cut[k][end]
            lines.append(" ".join(words[first:end]))
            end = first
        lines.reverse()
        return lines

    def _build(
        self,
        style: str,
        spec: StyleSpec,
        lines: tuple[str, ...],
        size: int,
        problems: tuple[str, ...],
        placement: "Placement | None" = None,
    ) -> TextLayout:
        line_height = round(size * LINE_HEIGHT)
        widest = max((self.measure.width(line, size) for line in lines), default=0.0)
        width = min(round(widest) + 2 * BOX_PADDING, REF_WIDTH)
        height = len(lines) * line_height + 2 * BOX_PADDING
        center_x = REF_WIDTH / 2
        rotation = 0.0
        left = (REF_WIDTH - width) // 2
        if placement is not None:
            center_x = placement.x * REF_WIDTH
            rotation = placement.rotation
            left = round(center_x - width / 2)
        if spec.anchor == "top":
            top = spec.y
        elif spec.anchor == "center":
            top = spec.y - height // 2
        else:
            top = spec.y - height
        found = list(problems)
        # the zone is checked against the box after the turn (the block itself when unturned)
        box_left, box_top, box_right, box_bottom = _bounds(
            left, top, width, height, rotation, center_x
        )
        if box_top < self.zone.top or box_bottom > REF_HEIGHT - self.zone.bottom:
            found.append("the text block leaves the safe zone vertically")
        if box_left < max(self.zone.left, self.zone.right) or (
            box_right > REF_WIDTH - max(self.zone.left, self.zone.right)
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
            rotation=rotation,
            center_x=center_x,
        )
