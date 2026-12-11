"""Hand edits of where texts and effects sit and how texts look (phase B, task G3).

`PATCH /timelines/{id}/overlays` (api/routes/timelines_edit.py) takes the changes below, applies
them to a copy of the stored script, checks the safe zone, and lets the planning schema judge the
result. This module is the part that needs no database: the request shapes, the changes with the
before/after of each one (as `PlannedEvent`s for the feedback log), the safe-zone rules and the
plain Vietnamese words for a block of text that does not fit.

A value left out of a request stays as it is; an explicit `null` takes it away (back to the style's
or the renderer's own default), and a stored script that has none of these fields keeps its bytes.
"""

import copy
import math
import re
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Annotated, Any, Self

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from vian_studio.planning.effects import (
    CHECKLIST_MIN_DISHES,
    MAX_HIGHLIGHT_CHARS,
    NO_ANIMATION_LABEL,
    TEXT_ANIMATION_LABELS,
    TextAnimation,
    dish_names_by_clip,
)
from vian_studio.planning.formats import (
    AccentId,
    EffectSlot,
    FontPackId,
    LookId,
    TextPosition,
    VideoFormat,
)
from vian_studio.planning.schemas import (
    MAX_ANNOTATIONS,
    Annotation,
    Placement,
    Timeline,
    VideoClip,
)
from vian_studio.planning.timeline_edit import EditProblem, PlannedEvent, tag_new_events
from vian_studio.rendering.annotations import ink_in_safe_zone, ink_rect, resolve
from vian_studio.rendering.filtergraph import LOOK_MOTIONS, TURNED_MOTIONS, numeral_ink_rect
from vian_studio.rendering.look_layout import DEFAULT_FONT_PACK, text_box
from vian_studio.rendering.look_motion import GENERIC_CHOICES, OWN_MOTION
from vian_studio.rendering.overlays import STEAM_H, STEAM_W, fit_checklist, fit_glass_text
from vian_studio.rendering.sticker import STICKER_SIZE
from vian_studio.rendering.subtitles import (
    PLACEMENT_MIN_HOOK_SIZE,
    PLACEMENT_MIN_SIZE,
    REF_HEIGHT,
    REF_WIDTH,
    SAFE_ZONE,
    STYLES,
    TextLayout,
    TextLayouter,
    TextMeasure,
)

MAX_PATCHES = 40
MAX_STEAM_OPEN_MS = 600_000  # a sanity bound; the clip's own length binds (_patch_steam_open)
TextStyle = Annotated[str, Field(pattern="^(hook_primary|body|cta)$")]

EFFECT_LABELS: dict[str, str] = {
    "sticker": "hình dán",
    "glass_tag": "thẻ tên món",
    "steam": "hơi nóng",
    "numeral": "số lớn",
}


# ---------------------------------------------------------------------- request


class _In(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class TextPatch(_In):
    """One text of the video (by its index in the text track). A field that is left out stays;
    `placement`, `look` and `accent` set to null go back to the style's own. `animation` (how the
    text appears) is one of the format's own (`fmt.allowed_animations`); null or left out keeps it.
    `highlight_text` is the phrase "highlight" (or "marker") colours."""

    index: int = Field(ge=0)
    text: Annotated[str, Field(min_length=1, max_length=120)] | None = None
    placement: Placement | None = None
    look: LookId | None = None
    accent: AccentId | None = None
    animation: TextAnimation | None = None
    highlight_text: Annotated[str, Field(min_length=1, max_length=MAX_HIGHLIGHT_CHARS)] | None = (
        None
    )


class ClipPlacementsPatch(_In):
    """Where the effects of one clip sit (a slot set to null goes back to the renderer's own) and
    when its lid comes off. `steam_open_ms` is ms from the start of the clip, 0 up to its length;
    null takes it away. A field that is left out stays."""

    clip_index: int = Field(ge=0)
    placements: Annotated[dict[EffectSlot, Placement | None], Field(min_length=1)] | None = None
    steam_open_ms: Annotated[int, Field(ge=0, le=MAX_STEAM_OPEN_MS)] | None = None

    @model_validator(mode="after")
    def _something(self) -> Self:
        if self.placements is None and "steam_open_ms" not in self.model_fields_set:
            raise ValueError("Cần chọn vị trí hiệu ứng hoặc lúc mở vung của cảnh.")
        return self


class ClipAnnotationsPatch(_In):
    """The rings and arrows of one clip, replaced as a whole (at most two); an empty list takes
    them all away."""

    clip_index: int = Field(ge=0)
    annotations: Annotated[list[Annotation], Field(max_length=MAX_ANNOTATIONS)]


class OverlaysPatchIn(_In):
    # The version of the script this edit was made on (TimelineDetail.updated_at): another save
    # in between makes the request a conflict instead of overwriting it.
    updated_at: datetime
    texts: Annotated[list[TextPatch], Field(max_length=MAX_PATCHES)] = Field(default_factory=list)
    clips: Annotated[list[ClipPlacementsPatch], Field(max_length=MAX_PATCHES)] = Field(
        default_factory=list
    )
    annotations: Annotated[list[ClipAnnotationsPatch], Field(max_length=MAX_PATCHES)] = Field(
        default_factory=list
    )
    font_pack: FontPackId | None = None
    checklist_at: Placement | None = None
    reason_text: Annotated[str, Field(max_length=1000)] | None = None
    reason_codes: Annotated[
        list[Annotated[str, Field(min_length=1, max_length=64)]], Field(max_length=20)
    ] = Field(default_factory=list)

    @field_validator("reason_text")
    @classmethod
    def _blank_is_none(cls, value: str | None) -> str | None:
        return (value.strip() or None) if value else None

    @model_validator(mode="after")
    def _something(self) -> Self:
        given = self.model_fields_set & {"texts", "clips", "font_pack", "checklist_at"}
        if not (
            self.texts or self.clips or self.annotations or given & {"font_pack", "checklist_at"}
        ):
            raise ValueError("Cần chọn ít nhất một chỗ để chỉnh.")
        return self


class LayoutQuery(_In):
    """A block of text to lay out: a stored text (`overlay_index`, the other fields then replace
    what it has) or a free one (`text` and `style` are both needed)."""

    overlay_index: int | None = Field(default=None, ge=0)
    text: Annotated[str, Field(min_length=1, max_length=120)] | None = None
    style: TextStyle | None = None
    position: TextPosition | None = None
    placement: Placement | None = None

    @model_validator(mode="after")
    def _complete(self) -> Self:
        if self.overlay_index is None and (self.text is None or self.style is None):
            raise ValueError("Cần cho chữ và kiểu chữ, hoặc số thứ tự của chữ trong video.")
        return self


class OverlayLayoutIn(_In):
    items: Annotated[list[LayoutQuery], Field(min_length=1, max_length=MAX_PATCHES)]


# ---------------------------------------------------------------------- the safe zone


def safe_rect() -> tuple[int, int, int, int]:
    """(left, top, right, bottom) of the safe zone in the 1080x1920 frame."""
    margin = max(SAFE_ZONE.left, SAFE_ZONE.right)  # centred things: the wider margin binds both
    return margin, SAFE_ZONE.top, REF_WIDTH - margin, REF_HEIGHT - SAFE_ZONE.bottom


def centre_in_safe_zone(placement: Placement) -> bool:
    """The quick first test of an effect or the checklist: its centre lies in the safe zone. The
    whole box is tested after the script is validated (`check_effect_boxes`)."""
    left, top, right, bottom = safe_rect()
    return left <= placement.x * REF_WIDTH <= right and top <= placement.y * REF_HEIGHT <= bottom


_EDGE = 1e-6  # a box that touches the edge of the safe zone is inside it


def placed_extent(width: float, height: float, placement: Placement) -> tuple[float, float]:
    """Half the width and half the height (px) of the box a `width` x `height` layer takes once
    drawn at the placement's scale and turned by its rotation (the bounds of the turned box)."""
    radians = math.radians(placement.rotation)
    cos, sin = abs(math.cos(radians)), abs(math.sin(radians))
    w, h = width * placement.scale, height * placement.scale
    return (w * cos + h * sin) / 2, (w * sin + h * cos) / 2


def box_in_safe_zone(width: float, height: float, placement: Placement) -> bool:
    """The whole box of a layer, put as `placement` says, lies in the safe zone."""
    left, top, right, bottom = safe_rect()
    half_w, half_h = placed_extent(width, height, placement)
    centre_x, centre_y = placement.x * REF_WIDTH, placement.y * REF_HEIGHT
    return (
        left - _EDGE <= centre_x - half_w
        and centre_x + half_w <= right + _EDGE
        and top - _EDGE <= centre_y - half_h
        and centre_y + half_h <= bottom + _EDGE
    )


def box_fits_somewhere(width: float, height: float, placement: Placement) -> bool:
    """The turned, scaled box is not bigger than the safe zone itself (so a centre can exist)."""
    left, top, right, bottom = safe_rect()
    half_w, half_h = placed_extent(width, height, placement)
    return 2 * half_w <= right - left + _EDGE and 2 * half_h <= bottom - top + _EDGE


def effect_size(
    slot: str,
    clip: VideoClip,
    name: str | None,
    measure: TextMeasure,
) -> tuple[float, float] | None:
    """(width, height) in reference px of what the renderer draws for `slot` of `clip` at scale 1,
    unturned: the sticker's picture, the steam's region, the glass tag's box for the verified dish
    `name`, the numeral's digit. None when nothing is drawn (the renderer leaves it out), so
    there is no box to keep inside."""
    if slot == "sticker":
        return STICKER_SIZE, STICKER_SIZE
    if slot == "steam":
        return STEAM_W, STEAM_H
    if clip.layout != "single":
        return None  # a glass tag and a numeral are drawn on single clips only
    if slot == "glass_tag":
        fit = fit_glass_text(name, measure) if name else None
        return (fit[2], fit[3]) if fit is not None else None
    if slot == "numeral" and clip.numeral is not None and 1 <= clip.numeral <= 9:
        ink = numeral_ink_rect(measure, clip.numeral)
        return ink.w, ink.h
    return None


def checklist_size(timeline: Timeline, measure: TextMeasure) -> tuple[float, float] | None:
    """(width, height) of the checklist block the renderer draws for this script, at scale 1; None
    when it draws none (fewer than three ticked dishes, a clip without a verified name, no fit)."""
    clips = timeline.tracks.video
    ticked = [index for index, clip in enumerate(clips) if clip.tick is not None]
    names = dish_names_by_clip(timeline)
    if len(ticked) < CHECKLIST_MIN_DISHES or any(
        index not in names or clips[index].layout != "single" for index in ticked
    ):
        return None
    fit = fit_checklist([names[index] for index in ticked], measure)
    return (fit[1], fit[2]) if fit is not None else None


@dataclass(frozen=True)
class LayoutProblem:
    code: str
    message: str


_TOO_SMALL = re.compile(r"would be (\d+) px after scaling, smaller than the (\d+) px floor")
_TOO_MANY_LINES = re.compile(r"needs (\d+) lines; at most (\d+)")


def layout_problems(problems: Sequence[str]) -> list[LayoutProblem]:
    """The layouter's English findings as plain Vietnamese ones (each distinct sentence once)."""
    found: list[LayoutProblem] = []
    for problem in problems:
        if (small := _TOO_SMALL.search(problem)) is not None:
            item = LayoutProblem(
                "text_too_small",
                f"Cỡ chữ sau khi thu nhỏ chỉ còn {small.group(1)} px, nhỏ hơn mức tối thiểu đọc "
                f"được là {small.group(2)} px: hãy tăng cỡ lên.",
            )
        elif (lines := _TOO_MANY_LINES.search(problem)) is not None:
            item = LayoutProblem(
                "too_many_lines",
                f"Chữ cần {lines.group(1)} dòng, tối đa {lines.group(2)} dòng: hãy rút ngắn chữ.",
            )
        elif problem.startswith("word "):
            item = LayoutProblem(
                "word_too_wide", "Có từ quá dài, không vừa chiều ngang vùng an toàn: hãy rút ngắn."
            )
        elif "vertically" in problem:
            item = LayoutProblem(
                "outside_safe_zone",
                "Khối chữ ra ngoài vùng an toàn theo chiều dọc (có thể bị nút bấm hoặc thanh trên "
                "cùng che): hãy dời vào trong.",
            )
        elif "wider than the safe zone" in problem:
            item = LayoutProblem(
                "outside_safe_zone",
                "Khối chữ rộng quá vùng an toàn: hãy dời vào giữa, thu nhỏ hoặc rút ngắn chữ.",
            )
        elif problem.startswith("scale "):
            item = LayoutProblem("scale_range", "Tỉ lệ phóng chữ phải từ 0,5 đến 2 lần.")
        elif "turn of" in problem:
            item = LayoutProblem("rotation_range", "Chữ chỉ xoay được tối đa 30 độ mỗi bên.")
        elif problem == "text is empty":
            item = LayoutProblem("text_empty", "Chưa có chữ để hiện.")
        else:
            item = LayoutProblem("layout_problem", "Khối chữ này chưa đặt được vào khung hình.")
        if item not in found:
            found.append(item)
    return found


def min_font_size(style: str, placed: bool) -> int:
    """The smallest font a text may end up with: a placed one never goes under the reading floor."""
    if placed:
        return PLACEMENT_MIN_HOOK_SIZE if style == "hook_primary" else PLACEMENT_MIN_SIZE
    return STYLES[style].min_font_size


# ---------------------------------------------------------------------- applying


@dataclass
class OverlayState:
    """The script while the changes are applied: the JSON, the feedback events (before/after of
    each change) and what the checks that follow need to look at."""

    data: dict[str, Any]
    events: list[PlannedEvent] = field(default_factory=list)
    changed_texts: list[int] = field(default_factory=list)
    # The effects whose placement this request set (clip index, slot) and whether it set the
    # checklist's: their whole box is tested once the script is valid (`check_effect_boxes`).
    moved_effects: list[tuple[int, str]] = field(default_factory=list)
    moved_checklist: bool = False
    # The clips whose rings and arrows this request set: tested whole once the script is valid.
    moved_annotations: list[int] = field(default_factory=list)
    # The texts whose reveal (`animation`) this request changed: the route tells whether the
    # renderer will draw it as fade (`drawn_as_fade`).
    changed_animations: list[int] = field(default_factory=list)

    @property
    def texts(self) -> list[dict[str, Any]]:
        texts: list[dict[str, Any]] = self.data["tracks"]["text"]
        return texts

    @property
    def clips(self) -> list[dict[str, Any]]:
        clips: list[dict[str, Any]] = self.data["tracks"]["video"]
        return clips


def _dump(placement: Placement | None) -> dict[str, Any] | None:
    return placement.model_dump(mode="json") if placement is not None else None


def _outside(what: str) -> EditProblem:
    return EditProblem(
        422,
        "placement_safe_zone",
        f"{what.capitalize()} đặt ngoài vùng an toàn của khung hình (có thể bị nút bấm hoặc thanh "
        "trên cùng che): hãy dời vào trong.",
    )


def _slot_in_use(clip: Mapping[str, Any], slot: str) -> bool:
    if slot == "sticker":
        return bool(clip.get("sticker", "none") != "none")
    if slot == "numeral":
        return clip.get("numeral") is not None
    return bool(clip.get(slot, False))


def apply_overlay_patch(
    data: Mapping[str, Any],
    body: OverlaysPatchIn,
    lid_scenes: Collection[str] = frozenset(),
    fmt: VideoFormat | None = None,
) -> OverlayState:
    """`body` applied to a copy of the stored script. Raises `EditProblem` for a request that makes
    no sense (a text or clip that is not there, an effect the clip does not have, the hook's words,
    a centre outside the safe zone, a lid moment outside the clip or taken away from steam over a
    pot of `lid_scenes`, a reveal the video format does not use); the text blocks are measured later
    (`check_text_layouts`). `fmt` None: no format to hold the reveals to."""
    state = OverlayState(copy.deepcopy(dict(data)))
    for index, patch in enumerate(body.texts):
        first = len(state.events)
        _patch_text(state, patch, fmt)
        tag_new_events(state.events, first, index)
    for position, clip_patch in enumerate(body.clips, start=len(body.texts)):
        first = len(state.events)
        _patch_clip(state, clip_patch, lid_scenes)
        tag_new_events(state.events, first, position)
    for position, mark_patch in enumerate(
        body.annotations, start=len(body.texts) + len(body.clips)
    ):
        first = len(state.events)
        _patch_annotations(state, mark_patch)
        tag_new_events(state.events, first, position)
    given = body.model_fields_set
    if "font_pack" in given:
        old = state.data.get("font_pack")
        if old != body.font_pack:
            if body.font_pack is None:
                state.data.pop("font_pack", None)
            else:
                state.data["font_pack"] = body.font_pack
            state.events.append(
                PlannedEvent(
                    "overlay_style",
                    target_ref="font_pack",
                    before={"font_pack": old},
                    after={"font_pack": body.font_pack},
                )
            )
    if "checklist_at" in given:
        old_at = state.data.get("checklist_at")
        new_at = _dump(body.checklist_at)
        if old_at != new_at:
            if body.checklist_at is not None and not centre_in_safe_zone(body.checklist_at):
                raise _outside("danh sách tích món")
            if new_at is None:
                state.data.pop("checklist_at", None)
            else:
                state.data["checklist_at"] = new_at
            if new_at is not None:
                state.moved_checklist = True
            state.events.append(
                PlannedEvent(
                    "overlay_move",
                    target_ref="checklist",
                    before={"placement": old_at},
                    after={"placement": new_at},
                )
            )
    return state


def _patch_text(state: OverlayState, patch: TextPatch, fmt: VideoFormat | None = None) -> None:
    if patch.index >= len(state.texts):
        raise EditProblem(
            422,
            "text_out_of_range",
            f"Chữ số {patch.index + 1} không có: video đang có {len(state.texts)} chữ.",
        )
    overlay = state.texts[patch.index]
    target = f"overlay:{patch.index}"
    at_ms = int(overlay["start_ms"])
    given = patch.model_fields_set
    changed = False
    if patch.text is not None and patch.text != overlay["text"]:
        if overlay["style"] == "hook_primary" and overlay["start_ms"] == 0:
            raise EditProblem(
                422,
                "hook_text_elsewhere",
                "Chữ mở đầu chỉ sửa ở ô Chữ mở đầu của kịch bản, không sửa ở đây.",
            )
        phrase = overlay.get("highlight_text")
        if overlay.get("animation") == "highlight" and (
            not isinstance(phrase, str) or phrase not in patch.text
        ):
            raise EditProblem(
                422,
                "highlight_phrase_lost",
                f"Cụm chữ được nhấn “{phrase}” không còn trong chữ mới: hãy giữ cụm đó "
                "hoặc bỏ nhấn trước.",
            )
        state.events.append(
            PlannedEvent(
                "text_edit",
                target_ref=target,
                at_ms=at_ms,
                before={"text": overlay["text"]},
                after={"text": patch.text},
            )
        )
        overlay["text"] = patch.text
        changed = True
    if "placement" in given:
        old = overlay.get("placement")
        new = _dump(patch.placement)
        if old != new:
            if new is None:
                overlay.pop("placement", None)
            else:
                overlay["placement"] = new
            state.events.append(
                PlannedEvent(
                    "overlay_move",
                    target_ref=target,
                    at_ms=at_ms,
                    before={"placement": old},
                    after={"placement": new},
                )
            )
            changed = True
    before: dict[str, Any] = {}
    after: dict[str, Any] = {}
    for name in ("look", "accent"):
        if name not in given:
            continue
        value = getattr(patch, name)
        old_value = overlay.get(name)
        if old_value == value:
            continue
        before[name], after[name] = old_value, value
        if value is None:
            overlay.pop(name, None)
        else:
            overlay[name] = value
    if patch.animation is not None or patch.highlight_text is not None:
        if _set_animation(state, overlay, patch, fmt, before, after):
            state.changed_animations.append(patch.index)
    if after:
        state.events.append(
            PlannedEvent(
                "overlay_style", target_ref=target, at_ms=at_ms, before=before, after=after
            )
        )
        changed = True
    if changed:
        overlay["origin"] = "user"  # a person's own text: it may use the second costly look
        state.changed_texts.append(patch.index)


def animation_label(animation: str) -> str:
    """What staff read for a reveal (never the raw value)."""
    return NO_ANIMATION_LABEL if animation == "none" else TEXT_ANIMATION_LABELS.get(animation, "")


def _set_animation(
    state: OverlayState,
    overlay: dict[str, Any],
    patch: TextPatch,
    fmt: VideoFormat | None,
    before: dict[str, Any],
    after: dict[str, Any],
) -> bool:
    """Set the reveal (and the phrase it colours) of one text; the change goes into `before` and
    `after` of the style event. True when the reveal itself changed."""
    old = str(overlay.get("animation", "none"))
    wanted = patch.animation if patch.animation is not None else old
    if patch.animation is not None and fmt is not None and wanted not in fmt.allowed_animations:
        usable = ", ".join(
            f"“{animation_label(a)}”" for a in sorted(fmt.allowed_animations, key=_reveal_order)
        )
        raise EditProblem(
            422,
            "animation_not_allowed",
            f"Kiểu video “{fmt.name}” không dùng kiểu hiện “{animation_label(wanted)}”: "
            f"hãy chọn một trong {usable}.",
        )
    old_phrase = overlay.get("highlight_text")
    phrase = patch.highlight_text if patch.highlight_text is not None else old_phrase
    if wanted not in ("highlight", "marker"):
        if patch.highlight_text is not None:
            raise EditProblem(
                422,
                "highlight_phrase_unused",
                "Cụm chữ được nhấn chỉ dùng với kiểu hiện “Tô nổi” hoặc “Khối màu quét”.",
            )
        phrase = None
    elif wanted == "highlight" and (
        not isinstance(phrase, str) or str(phrase) not in str(overlay["text"])
    ):
        raise EditProblem(
            422,
            "highlight_phrase_needed",
            "Kiểu hiện “Tô nổi” cần một cụm chữ có trong dòng chữ để nhấn: hãy chọn cụm đó.",
        )
    elif patch.highlight_text is not None and patch.highlight_text not in str(overlay["text"]):
        raise EditProblem(
            422, "highlight_phrase_needed", "Cụm chữ được nhấn phải là một phần của dòng chữ."
        )
    if wanted != old:
        before["animation"], after["animation"] = old, wanted
        if wanted == "none":
            overlay.pop("animation", None)
        else:
            overlay["animation"] = wanted
    if phrase != old_phrase:
        before["highlight_text"], after["highlight_text"] = old_phrase, phrase
        if phrase is None:
            overlay.pop("highlight_text", None)
        else:
            overlay["highlight_text"] = phrase
    return wanted != old


def _reveal_order(animation: str) -> int:
    return 0 if animation == "none" else 1 + list(TEXT_ANIMATION_LABELS).index(animation)


def drawn_as_fade(animation: str, look: str | None, rotation: float, *, looks: bool) -> str | None:
    """Why the renderer draws `animation` as fade, else None: "look" (a text in a look moves as one
    picture: only none, fade, pop and slide_in; a look with a motion of its own ignores the reveal
    and is not told) or "turned" (a turned text: only none, fade and pop). The same rules as
    rendering/filtergraph.py (`text_animation_simplified`); `looks` is the `render_text_looks`
    flag."""
    if looks and look is not None:
        if look in OWN_MOTION and animation not in GENERIC_CHOICES:
            return None
        return None if animation in LOOK_MOTIONS else "look"
    if rotation != 0 and animation not in TURNED_MOTIONS:
        return "turned"
    return None


def animation_notes(timeline: Timeline, state: OverlayState, *, looks: bool) -> list[str]:
    """A plain Vietnamese note for each text whose reveal this request changed and which the
    renderer will draw as fade (the stored reveal stays as asked). It never stops the save."""
    notes: list[str] = []
    for index in dict.fromkeys(state.changed_animations):
        overlay = timeline.tracks.text[index]
        rotation = overlay.placement.rotation if overlay.placement is not None else 0.0
        why = drawn_as_fade(overlay.animation, overlay.look, rotation, looks=looks)
        if why is None:
            continue
        label = animation_label(overlay.animation)
        fade = animation_label("fade")
        reason = "có kiểu chữ riêng" if why == "look" else f"đang xoay {abs(rotation):g} độ"
        notes.append(
            f"Chữ số {index + 1}: chữ {reason} nên kiểu hiện “{label}” không dựng được, "
            f"video sẽ dùng kiểu “{fade}”."
        )
    return notes


def _patch_clip(
    state: OverlayState, patch: ClipPlacementsPatch, lid_scenes: Collection[str] = frozenset()
) -> None:
    if patch.clip_index >= len(state.clips):
        raise EditProblem(
            422,
            "clip_out_of_range",
            f"Cảnh số {patch.clip_index + 1} không có: video đang có {len(state.clips)} cảnh.",
        )
    clip = state.clips[patch.clip_index]
    if "steam_open_ms" in patch.model_fields_set:
        _patch_steam_open(state, patch, clip, lid_scenes)
    placements = dict(clip.get("placements") or {})
    for slot, new_placement in (patch.placements or {}).items():
        label = EFFECT_LABELS[slot]
        if new_placement is not None and not _slot_in_use(clip, slot):
            raise EditProblem(
                422,
                "effect_not_in_clip",
                f"Cảnh {patch.clip_index + 1} không có {label} để đặt vị trí.",
            )
        old = placements.get(slot)
        new = _dump(new_placement)
        if old == new:
            continue
        if new_placement is not None and not centre_in_safe_zone(new_placement):
            raise _outside(f"{label} của cảnh {patch.clip_index + 1}")
        if new is None:
            placements.pop(slot)
        else:
            placements[slot] = new
            state.moved_effects.append((patch.clip_index, slot))
        state.events.append(
            PlannedEvent(
                "overlay_move",
                clip_index=patch.clip_index,
                scene_ref=str(clip["scene_id"]),
                target_ref=f"{slot}:clip{patch.clip_index}",
                before={"placement": old},
                after={"placement": new},
            )
        )
    if placements:
        clip["placements"] = placements
    else:
        clip.pop("placements", None)  # an empty dict is the same as none: keep it out of the JSON


def _patch_steam_open(
    state: OverlayState,
    patch: ClipPlacementsPatch,
    clip: dict[str, Any],
    lid_scenes: Collection[str],
) -> None:
    """Set or take away the moment the lid comes off in one clip (one `overlay_style` event with
    the before and after). The moment lies inside the clip; it may not be taken away while the clip
    has steam over a pot that has no other way to be vouched for."""
    number = patch.clip_index + 1
    new = patch.steam_open_ms
    length = int(clip["source_out_ms"]) - int(clip["source_in_ms"])
    if new is not None and new >= length:
        raise EditProblem(
            422,
            "steam_open_out_of_range",
            f"Lúc mở vung của cảnh {number} phải nằm trong cảnh: từ 0 đến dưới {length} ms.",
        )
    if new is None and clip.get("steam") and str(clip.get("scene_id")) in lid_scenes:
        raise EditProblem(
            422,
            "steam_needs_lid_time",
            f"Cảnh {number} có nồi và đang bật hơi nóng nên cần lúc mở vung: hãy tắt hơi nóng "
            "trước khi bỏ lúc mở vung.",
        )
    old = clip.get("steam_open_ms")
    if old == new:
        return
    if new is None:
        clip.pop("steam_open_ms", None)
    else:
        clip["steam_open_ms"] = new
    state.events.append(
        PlannedEvent(
            "overlay_style",
            clip_index=patch.clip_index,
            scene_ref=str(clip["scene_id"]),
            target_ref=f"steam_open:clip{patch.clip_index}",
            before={"steam_open_ms": old},
            after={"steam_open_ms": new},
        )
    )


def _patch_annotations(state: OverlayState, patch: ClipAnnotationsPatch) -> None:
    if patch.clip_index >= len(state.clips):
        raise EditProblem(
            422,
            "clip_out_of_range",
            f"Cảnh số {patch.clip_index + 1} không có: video đang có {len(state.clips)} cảnh.",
        )
    clip = state.clips[patch.clip_index]
    if patch.annotations and clip.get("layout", "single") != "single":
        raise EditProblem(
            422,
            "annotation_layout",
            f"Cảnh {patch.clip_index + 1} chia nhiều khung hình nên không vẽ được vòng khoanh "
            "hay mũi tên: hãy dùng cảnh một khung.",
        )
    for number, mark in enumerate(patch.annotations):
        if mark.text_ref is not None and mark.text_ref >= len(state.texts):
            raise EditProblem(
                422,
                "text_out_of_range",
                f"Mũi tên {number + 1} của cảnh {patch.clip_index + 1} chỉ vào chữ số "
                f"{mark.text_ref + 1}, nhưng video chỉ có {len(state.texts)} chữ.",
            )
    old = clip.get("annotations")
    new = [mark.model_dump(mode="json") for mark in patch.annotations] or None
    if old == new:
        return
    if new is None:
        clip.pop("annotations", None)  # an empty list is the same as none: keep it out of the JSON
    else:
        clip["annotations"] = new
        state.moved_annotations.append(patch.clip_index)
    state.events.append(
        PlannedEvent(
            "overlay_move",
            clip_index=patch.clip_index,
            scene_ref=str(clip["scene_id"]),
            target_ref=f"annotation:clip{patch.clip_index}",
            before={"annotations": old},
            after={"annotations": new},
        )
    )


def check_text_layouts(state: OverlayState, layouter: TextLayouter) -> None:
    """Every text this request touched must still fit the safe zone at its size (a placed text
    never under 48 px, the hook 52)."""
    for index in dict.fromkeys(state.changed_texts):
        overlay = state.texts[index]
        placement = (
            Placement.model_validate(overlay["placement"])
            if overlay.get("placement") is not None
            else None
        )
        layout = layouter.layout(
            str(overlay["text"]),
            str(overlay["style"]),
            overlay.get("position")
            if overlay.get("position") in ("top", "middle", "bottom")
            else None,
            placement,
        )
        if layout.fits:
            continue
        problems = layout_problems(layout.problems)
        first = problems[0]
        short = str(overlay["text"])[:30]
        raise EditProblem(
            422,
            "text_too_small" if first.code == "text_too_small" else "text_safe_zone",
            f"Chữ số {index + 1} (“{short}”): {first.message}",
        )


def check_effect_boxes(state: OverlayState, timeline: Timeline, measure: TextMeasure) -> None:
    """Every effect (and the checklist) this request placed must lie WHOLE in the safe zone: its
    centre plus or minus half its size, after the placement's scale and rotation, with the size the
    renderer gives that layer (a sticker's picture, the steam's region, the glass tag's box for its
    dish name, the numeral's digit, the checklist block). A layer the renderer would not draw (no
    verified dish name, not a single clip, ...) has no box: its centre was tested already.
    `timeline` is the script as validated; `state` says what the request moved."""
    clips = timeline.tracks.video
    names = dish_names_by_clip(timeline)
    for index, slot in dict.fromkeys(state.moved_effects):
        if index >= len(clips):
            continue
        clip = clips[index]
        placement = (clip.placements or {}).get(slot)  # type: ignore[call-overload]
        if placement is None:
            continue
        size = effect_size(slot, clip, names.get(index), measure)
        if size is not None:
            _check_box(size, placement, f"{EFFECT_LABELS[slot]} của cảnh {index + 1}")
    if state.moved_checklist and timeline.checklist_at is not None:
        size = checklist_size(timeline, measure)
        if size is not None:
            _check_box(size, timeline.checklist_at, "danh sách tích món")


def check_annotation_boxes(
    state: OverlayState, timeline: Timeline, layouter: TextLayouter, looks: bool
) -> None:
    """The rings and arrows this request set must be drawable and lie WHOLE in the safe zone (the
    strokes, not the picture's margin). An arrow that starts at a text takes that text's box as the
    renderer draws it."""
    pack = timeline.font_pack or DEFAULT_FONT_PACK
    clips = timeline.tracks.video
    texts = timeline.tracks.text
    for index in dict.fromkeys(state.moved_annotations):
        if index >= len(clips):
            continue
        for number, mark in enumerate(clips[index].annotations or []):
            box: tuple[float, float, float, float] | None = None
            if mark.text_ref is not None:
                layout = text_box(texts[mark.text_ref], pack, looks, layouter)
                if layout.fits:
                    left, top, right, bottom = layout.bounds
                    box = (float(left), float(top), float(right), float(bottom))
            spec = resolve(mark, box)
            what = "vòng khoanh" if mark.kind == "ring" else "mũi tên"
            where = f"{what.capitalize()} {number + 1} của cảnh {index + 1}"
            if isinstance(spec, str):
                raise EditProblem(
                    422,
                    "annotation_unplaceable",
                    f"{where} chưa vẽ được: {_ARROW_REASONS.get(spec, 'chỗ đặt chưa hợp lý')}.",
                )
            if not ink_in_safe_zone(ink_rect(spec)):
                raise EditProblem(
                    422,
                    "placement_safe_zone",
                    f"{where} có nét vẽ nằm ngoài vùng an toàn của khung hình (có thể bị nút bấm "
                    "hoặc thanh trên cùng che): hãy dời vào trong hoặc thu nhỏ.",
                )


_ARROW_REASONS = {
    "the text of the arrow is not drawn": "chữ mà mũi tên xuất phát chưa hiện được",
    "the target is inside the text box": "điểm chỉ tới nằm ngay trong khung chữ",
    "the arrow would be too short": "mũi tên quá ngắn, hãy kéo điểm chỉ tới ra xa hơn",
}


def _check_box(size: tuple[float, float], placement: Placement, what: str) -> None:
    width, height = size
    if box_in_safe_zone(width, height, placement):
        return
    if not box_fits_somewhere(width, height, placement):
        raise EditProblem(
            422,
            "placement_safe_zone",
            f"{what.capitalize()} quá lớn so với vùng an toàn của khung hình ở cỡ và độ xoay này: "
            "hãy thu nhỏ hoặc giảm độ xoay.",
        )
    raise EditProblem(
        422,
        "placement_safe_zone",
        f"{what.capitalize()} có phần nằm ngoài vùng an toàn của khung hình (có thể bị nút bấm "
        "hoặc thanh trên cùng che) ở vị trí, cỡ và độ xoay này: hãy dời vào trong hoặc thu nhỏ.",
    )


def layout_box(layout: TextLayout) -> dict[str, int]:
    return {"left": layout.left, "top": layout.top, "width": layout.width, "height": layout.height}
