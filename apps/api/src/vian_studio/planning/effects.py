"""Video effects (spec 2026-11-07 "Hiệu ứng video"): the values a timeline may carry.

Claude picks effects in the SAME timeline call as transitions (no extra call) and the FFmpeg
renderer draws them (deterministic). Every field has a "nothing" default (`none`, `single`, no
panels, `end_card` unset); a timeline that carries only defaults dumps, is stored and renders
exactly as before effects existed. Which values a video format may use lives in
`planning/formats.py` (the schema and the timeline prompt both read it).
"""

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, Literal, get_args

from vian_studio.intelligence.text import tokens
from vian_studio.planning.formats import effective_position
from vian_studio.rendering.overlays import GLASS_MIN_CLIP_MS, GLASS_MIN_CLIP_WITH_NUMERAL_MS

if TYPE_CHECKING:
    from vian_studio.planning.cut_fix import SceneCutFacts
    from vian_studio.planning.formats import VideoFormat
    from vian_studio.planning.schemas import Beat, TextOverlay, Timeline, VideoClip

TextAnimation = Literal[
    "none",
    "pop",
    "fade",
    "typewriter",
    "highlight",
    "wave",
    "bounce",
    "slide_in",
    "shake_text",
    "color_shift",
    "karaoke",
    "slam",
    "marker",
    "punch",
]
Motion = Literal[
    "none",
    "zoom_in",
    "zoom_out",
    "push_in",
    "spotlight",
    "pan_left",
    "pan_right",
    "pan_up",
    "pan_down",
    "swing",
    "shake",
    "freeze_push",
    "speed_ramp",
    "boomerang",
    "rack_focus",
    "letterbox",
    "shutter",
]
Look = Literal["none", "warm", "vivid", "bw_reveal", "fade_in_color", "warm_bloom"]
# A small emoji picture that pops up in a corner of a clip (rendering/stickers/*.png).
Sticker = Literal["none", "yum", "drool", "fire", "heart", "sparkle", "wow", "ok", "star_eyes"]
Layout = Literal["single", "split2", "split3", "grid4", "side2", "pip", "polaroid"]

TEXT_ANIMATIONS: tuple[str, ...] = get_args(TextAnimation)
# What staff read for each reveal of a text (web labels.ts TEXT_ANIMATION_LABELS carries the same
# words; tests/unit/planning/test_overlay_animation.py keeps them equal). "none" has its own word.
TEXT_ANIMATION_LABELS: dict[str, str] = {
    "pop": "Bật lên",
    "fade": "Hiện dần",
    "typewriter": "Gõ chữ",
    "highlight": "Tô nổi",
    "wave": "Nổi sóng",
    "bounce": "Rơi nảy",
    "slide_in": "Trượt vào",
    "shake_text": "Rung chữ",
    "color_shift": "Đổi màu",
    "karaoke": "Sáng từng từ",
    "slam": "Chữ dập",
    "marker": "Khối màu quét",
    "punch": "Mở đầu phóng mạnh",
}
NO_ANIMATION_LABEL = "Hiện ngay"
MOTIONS: tuple[str, ...] = get_args(Motion)
LOOKS: tuple[str, ...] = get_args(Look)
STICKERS: tuple[str, ...] = get_args(Sticker)
LAYOUTS: tuple[str, ...] = get_args(Layout)
# Extra scenes (panels) a layout shows below the clip's own scene.
PANELS_PER_LAYOUT: dict[str, int] = {
    "single": 0,
    "split2": 1,
    "split3": 2,
    "grid4": 3,
    "side2": 1,
    "pip": 1,
}
# Layouts that take a RANGE of panels (min, max) instead of one exact number.
PANEL_RANGES: dict[str, tuple[int, int]] = {"polaroid": (2, 3)}
# layouts whose panels may carry a label (grid4, side2, pip and polaroid are drawn without labels)
LABEL_LAYOUTS: frozenset[str] = frozenset({"split2", "split3"})


def panel_range(layout: str) -> tuple[int, int]:
    """(fewest, most) panels `layout` takes."""
    if layout in PANEL_RANGES:
        return PANEL_RANGES[layout]
    return PANELS_PER_LAYOUT[layout], PANELS_PER_LAYOUT[layout]


END_CARD_MS = 2_500
SPOTLIGHT_WINDOW_MS = 10_000  # guideline: at most one spotlight per 10 s (a warning)
MAX_LABEL_CHARS = 40
MAX_HIGHLIGHT_CHARS = 60


def rendered_duration_ms(body_ms: int, end_card: bool) -> int:
    """Length of the rendered file: the script (`body_ms`) plus the end card when one is drawn."""
    return body_ms + (END_CARD_MS if end_card else 0)


def stored_scene_ids(data: Mapping[str, Any]) -> list[str]:
    """Scenes a stored timeline (`Timeline.data`) shows: each clip, then its panels; once each."""
    tracks = data.get("tracks")
    video = tracks.get("video") if isinstance(tracks, Mapping) else None
    found: list[str] = []
    for clip in video if isinstance(video, list) else []:
        if not isinstance(clip, Mapping):
            continue
        if "scene_id" in clip:
            found.append(str(clip["scene_id"]))
        panels = clip.get("panels")
        for panel in panels if isinstance(panels, list) else []:
            if isinstance(panel, Mapping) and "scene_id" in panel:
                found.append(str(panel["scene_id"]))
    return list(dict.fromkeys(found))


# ---------------------------------------------------------------------- effect floor
# Owner 2026-11-07 ("chưa thấy ốp hiệu ứng"): a draft must SHOW its format's effects. Claude
# picks them; what it leaves plain gets the format's gentle default here (deterministic, no
# extra call). Only values the format declares are used, so the draft keeps its format rules.

MIN_MOTION_MS = 800  # a zoom on a shorter shot is not seen
MIN_MOVING_CLIPS = 3
MOVING_SHARE = 0.35  # about a third of the single-scene clips move
# Only values that need nothing beyond the clip or the text itself. Left to Claude: spotlight
# (needs a focus), swing and shake (need a reason in the content), highlight (a phrase),
# karaoke and color_shift (a short line), shake_text (a punch line). Looks, layouts and
# transitions have no floor: plain is fine.
# punch first: the opening hook where the format allows it (plan 2026-11-11, B3); a long hook
# that cannot be framed falls back to pop at render time.
_HOOK_ANIMATIONS = ("punch", "pop", "typewriter", "fade", "bounce")
_TEXT_ANIMATIONS = ("fade", "pop", "typewriter", "slide_in", "wave")
_MOTIONS = (
    "zoom_in",
    "push_in",
    "zoom_out",
    "pan_right",
    "pan_left",
    "pan_up",
    "pan_down",
)


def _first_allowed(preference: tuple[str, ...], allowed: frozenset[str]) -> str | None:
    return next((value for value in preference if value in allowed), None)


def _allowed(preference: tuple[str, ...], allowed: frozenset[str]) -> tuple[str, ...]:
    return tuple(value for value in preference if value in allowed)


def apply_effect_floor(timeline: "Timeline", fmt: "VideoFormat") -> "Timeline":
    """`timeline` with an animation on every plain text and a motion on about a third of its
    plain single-scene clips (the longest first, at least MIN_MOVING_CLIPS when there are),
    using only the effects `fmt` declares. Claude's own choices are never changed.

    What it fills in rotates so drafts do not all look alike (deterministic, no randomness):
    plain hooks keep the first allowed hook animation; the other plain texts, in timeline
    order, take the format's allowed `_TEXT_ANIMATIONS` in turn; the chosen clips, in timeline
    order, take the format's allowed `_MOTIONS` in turn. Effects Claude chose do not advance
    a rotation. A format that allows one value gets it everywhere."""
    body_animations = _allowed(_TEXT_ANIMATIONS, fmt.text_animations)
    body_turn = 0
    texts = []
    for overlay in timeline.tracks.text:
        if overlay.animation == "none":
            chosen: str | None = None
            if overlay.style == "hook_primary":
                chosen = _first_allowed(_HOOK_ANIMATIONS, fmt.text_animations)
            elif body_animations:
                chosen = body_animations[body_turn % len(body_animations)]
                body_turn += 1
            if chosen is not None:
                overlay = overlay.model_copy(update={"animation": chosen})
        texts.append(overlay)
    clips = list(timeline.tracks.video)
    motions = _allowed(_MOTIONS, fmt.motions)
    if motions:
        single = [c for c in clips if c.layout == "single"]
        target = max(MIN_MOVING_CLIPS, round(len(single) * MOVING_SHARE))
        moving = sum(1 for c in single if c.motion != "none")
        candidates = sorted(
            (
                index
                for index, clip in enumerate(clips)
                if clip.layout == "single"
                and clip.motion == "none"
                and clip.duration_ms >= MIN_MOTION_MS
            ),
            key=lambda index: (-clips[index].duration_ms, index),
        )
        chosen_clips = sorted(candidates[: max(0, target - moving)])  # timeline order
        for turn, index in enumerate(chosen_clips):
            clips[index] = clips[index].model_copy(update={"motion": motions[turn % len(motions)]})
    tracks = timeline.tracks.model_copy(update={"text": texts, "video": clips})
    return timeline.model_copy(update={"tracks": tracks})


# ---------------------------------------------------------------------- house rules
# The editing limits the timeline prompt asks Claude to keep (quy chuẩn đợt 1). The planner is
# only asked; `apply_house_rules` keeps them once the answer is valid. It trims and records what
# it changed; it never rejects an answer.
MAX_SHAKES = 2
MAX_BW_REVEALS = 1
MAX_POLAROIDS = 1
MAX_FREEZE_PUSHES = 1
MAX_SPEED_RAMPS = 1
MAX_BOOMERANGS = 1
MAX_SHUTTERS = 1
MAX_MARKERS = 2  # marker texts per video (plan 2026-11-11, B2); a later one becomes a highlight
MAX_GLASS_TAGS = 2  # clips with a glass tag per video
# A clip shorter than this gets no glass tag; with a numeral on the same clip (Top 3) the tag waits
# for it, so the minimum is longer. Both come from the renderer's own constants (overlays.py).
GLASS_TAG_MIN_CLIP_MS = GLASS_MIN_CLIP_MS
GLASS_TAG_NUMERAL_MIN_CLIP_MS = GLASS_MIN_CLIP_WITH_NUMERAL_MS
MAX_STEAMS = 2  # clips with steam per video
STEAM_MIN_CLIP_MS = 1_500  # a clip shorter than this gets no steam (rendering/overlays.py)
STEAM_MIN_AFTER_OPEN_MS = 800  # a lid moment with less of the clip left than this: no steam
STEAM_NEEDS_LID_TIME = "steam_needs_lid_time"  # the fix / warning code (planning/steam_lid.py)
MAX_STICKERS = 2  # stickers per video
STICKER_GAP_MS = 8_000  # two stickers start this far apart (the kept ones)
BIG_EFFECT_GAP_MS = 5_000  # two big effects (collage, shake, bw reveal...) start this far apart
# The motions that count as a big effect (one motion per clip, so a clip has at most one of them).
BIG_MOTIONS: tuple[str, ...] = ("shake", "freeze_push", "speed_ramp", "boomerang", "shutter")
# Transitions (planning/formats.py `Transition`) that are soft: a cut, a match cut and the gentle
# fades. Every other transition is strong, and a video keeps at most MAX_STRONG_TRANSITIONS.
SOFT_TRANSITIONS: tuple[str, ...] = ("cut", "match_cut", "dissolve", "fade_black", "blur")
MAX_STRONG_TRANSITIONS = 2


def _no_shake(clip: "VideoClip") -> "VideoClip":
    return clip.model_copy(update={"motion": "none"})


def _no_freeze_push(clip: "VideoClip") -> "VideoClip":
    return clip.model_copy(update={"motion": "none"})


def _no_time_motion(clip: "VideoClip") -> "VideoClip":
    return clip.model_copy(update={"motion": "none"})


def _no_bw_reveal(clip: "VideoClip") -> "VideoClip":
    return clip.model_copy(update={"look": "none"})


def _one_scene(clip: "VideoClip") -> "VideoClip":
    return clip.model_copy(update={"layout": "single", "panels": [], "label": None})


def _is_big(clip: "VideoClip") -> bool:
    return clip.layout != "single" or clip.motion in BIG_MOTIONS or clip.look == "bw_reveal"


def _big_effect_count(clip: "VideoClip") -> int:
    return (
        int(clip.layout != "single")
        + int(clip.motion in BIG_MOTIONS)
        + int(clip.look == "bw_reveal")
    )


def _without_big_effects(clip: "VideoClip") -> "VideoClip":
    if clip.motion == "shake":
        clip = _no_shake(clip)
    if clip.motion == "freeze_push":
        clip = _no_freeze_push(clip)
    if clip.motion in ("speed_ramp", "boomerang", "shutter"):
        clip = _no_time_motion(clip)
    if clip.look == "bw_reveal":
        clip = _no_bw_reveal(clip)
    if clip.layout != "single":
        clip = _one_scene(clip)
    return clip


def _sticker_rules(clips: list["VideoClip"], fmt: "VideoFormat") -> list[str]:
    """Stickers that may not stay are removed from `clips` (in place); returns the fix codes.

    The clips are walked in time order and each sticker is decided in this order: (1) the format
    does not allow stickers (`sticker_not_in_format`); (2) the clip is a collage
    (`sticker_on_collage`); (3) it starts less than STICKER_GAP_MS after the last KEPT sticker
    (`sticker_too_close`); (4) MAX_STICKERS are already kept (`sticker_removed`). A stripped
    sticker uses no slot and does not move the window. A sticker is not a big effect."""
    fixes: list[str] = []
    kept = 0
    last: int | None = None
    order = sorted(range(len(clips)), key=lambda i: (clips[i].timeline_in_ms, i))
    for index in order:
        clip = clips[index]
        if clip.sticker == "none":
            continue
        if not fmt.stickers:
            code = "sticker_not_in_format"
        elif clip.layout != "single":
            code = "sticker_on_collage"
        elif last is not None and clip.timeline_in_ms - last < STICKER_GAP_MS:
            code = "sticker_too_close"
        elif kept >= MAX_STICKERS:
            code = "sticker_removed"
        else:
            kept += 1
            last = clip.timeline_in_ms
            continue
        clips[index] = clip.model_copy(update={"sticker": "none"})
        fixes.append(f"{code}:clip_{index}")
    return fixes


def dish_names_by_clip(timeline: "Timeline") -> dict[int, str]:
    """Clip index -> the name of the dish VERIFIED for that clip, for the clips that have one.

    The strict dish-name rule: a name is only ever shown over a clip when a `dish_name` claim of
    the timeline that is not flagged for human review cites that clip's scene text (the claim was
    checked against the approved menu, the clip text and the owner's dish labels when the
    timeline was planned, and again when it is rendered). The first such claim names the clip."""
    names: dict[int, str] = {}
    for index, clip in enumerate(timeline.tracks.video):
        for claim in timeline.claims:
            name = " ".join((claim.dish_name or "").split())
            if (
                claim.kind == "dish_name"
                and name
                and not claim.human_review
                and any(c.kind == "scene_text" and c.ref == clip.scene_id for c in claim.evidence)
            ):
                names[index] = name
                break
    return names


def glass_tag_min_clip_ms(clip: "VideoClip", *, has_numeral: bool) -> int:
    """The shortest clip that keeps a glass tag: GLASS_TAG_NUMERAL_MIN_CLIP_MS when the clip has a
    numeral the renderer will draw (`has_numeral`: its format has numerals and the clip is single
    with a numeral 1-9), else GLASS_TAG_MIN_CLIP_MS."""
    if (
        has_numeral
        and clip.layout == "single"
        and clip.numeral is not None
        and 1 <= clip.numeral <= 9
    ):
        return GLASS_TAG_NUMERAL_MIN_CLIP_MS
    return GLASS_TAG_MIN_CLIP_MS


def _glass_tag_rules(
    clips: list["VideoClip"], fmt: "VideoFormat", names: dict[int, str]
) -> list[str]:
    """Glass tags that may not stay are removed from `clips` (in place); returns the fix codes.

    The clips are walked in time order and each tag is decided in this order: (1) the format does
    not offer it (`glass_tag_not_in_format`); (2) the clip is a collage (`glass_tag_on_collage`);
    (3) no dish is verified for the clip (`glass_tag_unverified`: a tag never shows a name the
    timeline did not verify); (4) the clip is under glass_tag_min_clip_ms (`glass_tag_too_short`);
    (5) MAX_GLASS_TAGS are already kept (`glass_tag_removed`). A stripped tag uses no slot."""
    fixes: list[str] = []
    kept = 0
    order = sorted(range(len(clips)), key=lambda i: (clips[i].timeline_in_ms, i))
    for index in order:
        clip = clips[index]
        if not clip.glass_tag:
            continue
        if not fmt.glass_tags:
            code = "glass_tag_not_in_format"
        elif clip.layout != "single":
            code = "glass_tag_on_collage"
        elif index not in names:
            code = "glass_tag_unverified"
        elif clip.duration_ms < glass_tag_min_clip_ms(clip, has_numeral=fmt.numerals):
            code = "glass_tag_too_short"
        elif kept >= MAX_GLASS_TAGS:
            code = "glass_tag_removed"
        else:
            kept += 1
            continue
        clips[index] = clip.model_copy(update={"glass_tag": False})
        fixes.append(f"{code}:clip_{index}")
    return fixes


def _steam_rules(
    clips: list["VideoClip"], fmt: "VideoFormat", lid_scenes: frozenset[str] = frozenset()
) -> list[str]:
    """Steam that may not stay is removed from `clips` (in place); returns the fix codes.

    The clips are walked in time order and each steam is decided in this order: (1) the format does
    not offer it (`steam_not_in_format`); (2) the clip is a collage (`steam_on_collage`); (3) the
    clip is under STEAM_MIN_CLIP_MS (`steam_too_short`); (3b) the scene is one of `lid_scenes`
    (a pot or wok the lid detector could not vouch for) and the clip has no `steam_open_ms`
    (`steam_needs_lid_time`); (3c) the lid moment leaves less than STEAM_MIN_AFTER_OPEN_MS of the
    clip (`steam_open_too_late`); (4) MAX_STEAMS are already kept (`steam_removed`). A stripped
    steam uses no slot. Steam is not a big effect."""
    fixes: list[str] = []
    kept = 0
    order = sorted(range(len(clips)), key=lambda i: (clips[i].timeline_in_ms, i))
    for index in order:
        clip = clips[index]
        if not clip.steam:
            continue
        if not fmt.steam:
            code = "steam_not_in_format"
        elif clip.layout != "single":
            code = "steam_on_collage"
        elif clip.duration_ms < STEAM_MIN_CLIP_MS:
            code = "steam_too_short"
        elif clip.steam_open_ms is None and clip.scene_id in lid_scenes:
            code = STEAM_NEEDS_LID_TIME
        elif (
            clip.steam_open_ms is not None
            and clip.duration_ms - clip.steam_open_ms < STEAM_MIN_AFTER_OPEN_MS
        ):
            code = "steam_open_too_late"
        elif kept >= MAX_STEAMS:
            code = "steam_removed"
        else:
            kept += 1
            continue
        clips[index] = clip.model_copy(update={"steam": False})
        fixes.append(f"{code}:clip_{index}")
    return fixes


def _plain_animation(fmt: "VideoFormat") -> str:
    """What a text falls back to when its own animation may not stay: pop or fade where the
    format allows one (kitchen allows neither), else none."""
    return _first_allowed(("pop", "fade"), fmt.text_animations) or "none"


def _punch_hook_index(overlays: list["TextOverlay"]) -> int | None:
    """The one overlay that may keep `punch`: the first hook_primary at 0 ms."""
    return next(
        (
            index
            for index, overlay in enumerate(overlays)
            if overlay.style == "hook_primary" and overlay.start_ms == 0
        ),
        None,
    )


def _text_animation_rules(
    overlays: list["TextOverlay"], fmt: "VideoFormat"
) -> tuple[list["TextOverlay"], list[str]]:
    """The limits of the two text effects marker and punch (plan 2026-11-11, B2 and B3).

    A marker without a phrase is drawn as plain text (`marker_without_phrase`). Of the markers
    with a phrase, the first MAX_MARKERS in time order stay; a later one becomes a highlight of
    the same phrase (`marker_softened`), or plain text when the phrase is not in its text (a
    highlight must quote its text). A punch on any overlay other than the opening hook becomes
    plain text (`punch_moved`). Nothing is rejected."""
    texts = list(overlays)
    fixes: list[str] = []
    for index, overlay in enumerate(overlays):
        if overlay.animation == "marker" and overlay.highlight_text is None:
            texts[index] = overlay.model_copy(update={"animation": _plain_animation(fmt)})
            fixes.append(f"marker_without_phrase:overlay_{index}")
    phrased = sorted(
        (
            index
            for index, overlay in enumerate(overlays)
            if overlay.animation == "marker" and overlay.highlight_text is not None
        ),
        key=lambda index: (overlays[index].start_ms, index),
    )
    for index in phrased[MAX_MARKERS:]:
        overlay = overlays[index]
        phrase = overlay.highlight_text or ""
        if phrase and phrase in overlay.text:
            texts[index] = overlay.model_copy(update={"animation": "highlight"})
        else:
            texts[index] = overlay.model_copy(
                update={"animation": _plain_animation(fmt), "highlight_text": None}
            )
        fixes.append(f"marker_softened:overlay_{index}")
    hook = _punch_hook_index(overlays)
    for index, overlay in enumerate(overlays):
        if overlay.animation == "punch" and index != hook:
            texts[index] = overlay.model_copy(update={"animation": _plain_animation(fmt)})
            fixes.append(f"punch_moved:overlay_{index}")
    return texts, fixes


def _strong_to_keep(strong: list[int], preferred: frozenset[int]) -> set[int]:
    """Which of the strong transitions (clip indexes, in time order) stay when there are more than
    MAX_STRONG_TRANSITIONS. Nothing preferred: the first ones in time. Otherwise the preferred ones
    (the first MAX of them in time order) come first, and the free slots go to the other strong
    transitions nearest to a kept one (the earlier one on a tie), so the farthest, then the later
    one, is lowered."""
    kept = [index for index in strong if index in preferred][:MAX_STRONG_TRANSITIONS]
    others = [index for index in strong if index not in kept]
    others.sort(key=lambda index: (min((abs(index - k) for k in kept), default=0), index))
    return {*kept, *others[: MAX_STRONG_TRANSITIONS - len(kept)]}


def apply_house_rules(
    timeline: "Timeline",
    fmt: "VideoFormat",
    *,
    opening_motion: bool = True,
    keep_strong: frozenset[int] = frozenset(),
    lid_scenes: frozenset[str] = frozenset(),
    animated_scenes: frozenset[str] = frozenset(),
    dissolve_ms: int | None = None,
    long_dissolve_ms: int | None = None,
    fps: int | None = None,
    scene_facts: "Mapping[str, SceneCutFacts] | None" = None,
    keep_transitions: frozenset[int] = frozenset(),
) -> tuple["Timeline", list[str]]:
    """`timeline` with the house rules applied, and the list of what changed (`code:clip_<i>`,
    clips by their index in the video track). Nothing to change: the same timeline and [].

    One pass over the clips in time order. A clip with a big effect (collage, shake, bw reveal)
    is decided in this order: (1) too close: it starts less than BIG_EFFECT_GAP_MS after the last
    KEPT big effect, so every big effect it has is stripped (`big_effect_too_close`); (2) over
    the per-video cap of its kind (MAX_SHAKES, MAX_BW_REVEALS, MAX_POLAROIDS, MAX_FREEZE_PUSHES,
    MAX_SPEED_RAMPS, MAX_BOOMERANGS, MAX_SHUTTERS, counting kept ones only), that effect is
    stripped (`shake_removed`, `bw_reveal_removed`, `polaroid_removed`, `freeze_push_removed`,
    `speed_ramp_removed`, `boomerang_removed`, `shutter_removed`);
    (3) otherwise it is kept and counted. A stripped effect uses no slot and does not move the
    window. Then, in time order, the first MAX_STRONG_TRANSITIONS strong transitions stay and
    later ones become `dissolve` (or `cut` where the format has no dissolve). The last clip ends
    with a cut; a plain opening clip gets the format's first gentle motion (never a shake), unless
    the opening hook punches. `lid_scenes`: scenes whose pot the lid detector could not vouch for
    (planning/steam_lid.py); steam there stays only with a lid moment. Marker and punch texts are
    limited first (`_text_animation_rules`).
    A sticker that may not stay is removed in a step of its own after the big effects
    (`_sticker_rules`), steam and glass tags that may not stay in the next ones (`_steam_rules`,
    `_glass_tag_rules`). Texts drawn in the same place at the same time are trimmed
    (`text_overlap_trimmed`), then
    short texts are lengthened, and last the texts are fitted to the scene changes around them
    (`planning/text_timing.py`: a text does not come up inside a change, nor run over the cut into
    one of `animated_scenes`, the scenes cut from an animated clip; `dissolve_ms` / `fps` are the
    renderer's settings, the studio's defaults when not given).
    `scene_facts` (planning/cut_fix.py: what the library knows of each scene's edges, source and
    brightness): the cut fixes run before the text rules, as the clips stand: windows slid out of
    the dark a source opens or ends on, transitions that have the footage they overlap (else a cut,
    said so), a cut where two clips go on in one source shot, a warning for a flash between very
    different scenes. Without them none run. `keep_transitions` (clip indexes; the editor passes the
    clips whose transition the person just chose): their windows are still slid (nothing the person
    chose changes) but their transition is never changed, the rules only warn (`..._kept`).

    `opening_motion=False` skips the gentle motion given to a plain opening clip: the editor
    (planning/timeline_edit.py) passes it so a person who set the first clip still is not
    overruled; the planner's own call keeps the default.

    `keep_strong` (clip indexes, the editor passes the transitions the person just set): when more
    than MAX_STRONG_TRANSITIONS strong transitions are left, these stay and the other strong ones
    (the farthest from them first) are the ones softened, instead of the later ones in time."""
    fixes: list[str] = []
    total = timeline.duration_ms  # the length of the clips; a trim of the cut fixes shortens it
    texts, animation_fixes = _text_animation_rules(timeline.tracks.text, fmt)
    hook = _punch_hook_index(texts)
    punch_opens = hook is not None and texts[hook].animation == "punch"
    clips = list(timeline.tracks.video)
    kept_shakes = kept_bw_reveals = kept_polaroids = kept_freeze_pushes = 0
    kept_speed_ramps = kept_boomerangs = kept_shutters = 0
    kept_big_at: int | None = None  # start of the last clip whose big effect was kept
    for index, clip in enumerate(clips):
        if not _is_big(clip):
            continue
        tag = f"clip_{index}"
        if kept_big_at is not None and clip.timeline_in_ms - kept_big_at < BIG_EFFECT_GAP_MS:
            for _ in range(_big_effect_count(clip)):
                fixes.append(f"big_effect_too_close:{tag}")
            clips[index] = _without_big_effects(clip)
            continue
        kept = False
        if clip.motion == "shake":
            if kept_shakes < MAX_SHAKES:
                kept_shakes += 1
                kept = True
            else:
                clip = _no_shake(clip)
                fixes.append(f"shake_removed:{tag}")
        if clip.motion == "freeze_push":
            if kept_freeze_pushes < MAX_FREEZE_PUSHES:
                kept_freeze_pushes += 1
                kept = True
            else:
                clip = _no_freeze_push(clip)
                fixes.append(f"freeze_push_removed:{tag}")
        if clip.motion == "speed_ramp":
            if kept_speed_ramps < MAX_SPEED_RAMPS:
                kept_speed_ramps += 1
                kept = True
            else:
                clip = _no_time_motion(clip)
                fixes.append(f"speed_ramp_removed:{tag}")
        if clip.motion == "boomerang":
            if kept_boomerangs < MAX_BOOMERANGS:
                kept_boomerangs += 1
                kept = True
            else:
                clip = _no_time_motion(clip)
                fixes.append(f"boomerang_removed:{tag}")
        if clip.motion == "shutter":
            if kept_shutters < MAX_SHUTTERS:
                kept_shutters += 1
                kept = True
            else:
                clip = _no_time_motion(clip)
                fixes.append(f"shutter_removed:{tag}")
        if clip.look == "bw_reveal":
            if kept_bw_reveals < MAX_BW_REVEALS:
                kept_bw_reveals += 1
                kept = True
            else:
                clip = _no_bw_reveal(clip)
                fixes.append(f"bw_reveal_removed:{tag}")
        if clip.layout == "polaroid":
            if kept_polaroids < MAX_POLAROIDS:
                kept_polaroids += 1
                kept = True
            else:
                clip = _one_scene(clip)
                fixes.append(f"polaroid_removed:{tag}")
        elif clip.layout != "single":
            kept = True  # other collages have no cap here (the schema caps them per video)
        if kept:
            kept_big_at = clip.timeline_in_ms
        clips[index] = clip
    fixes += _sticker_rules(clips, fmt)
    fixes += _steam_rules(clips, fmt, lid_scenes)
    fixes += _glass_tag_rules(clips, fmt, dish_names_by_clip(timeline))
    # the last clip's transition is handled below
    strong = [
        index
        for index, clip in enumerate(clips[:-1])
        if clip.transition_out not in SOFT_TRANSITIONS
    ]
    if len(strong) > MAX_STRONG_TRANSITIONS:
        stay = _strong_to_keep(strong, keep_strong)
        softer = "dissolve" if "dissolve" in fmt.transitions else "cut"
        for index in strong:
            if index not in stay:
                clips[index] = clips[index].model_copy(update={"transition_out": softer})
                fixes.append(f"strong_transition_softened:clip_{index}")
    if clips and clips[-1].transition_out != "cut":
        clips[-1] = clips[-1].model_copy(update={"transition_out": "cut"})
        fixes.append(f"last_cut:clip_{len(clips) - 1}")
    if clips and opening_motion:
        first = clips[0]
        motion = _first_allowed(_MOTIONS, fmt.motions)  # never a shake or a spotlight
        if (
            motion is not None
            and not punch_opens  # the hook's punch pulls the picture in (planning B3)
            and first.layout == "single"
            and first.motion == "none"
            and first.duration_ms >= MIN_MOTION_MS
        ):
            clips[0] = first.model_copy(update={"motion": motion})
            fixes.append("first_clip_motion:clip_0")
    if scene_facts is not None and clips:
        # imported here: cut_fix needs the renderer, which imports this module
        from vian_studio.planning.cut_fix import (
            fix_cuts,
            profile_snapper,
            shortened_timeline,
            trim_rules,
        )
        from vian_studio.planning.text_timing import (
            DEFAULT_DISSOLVE_MS,
            DEFAULT_FPS,
            DEFAULT_LONG_DISSOLVE_MS,
        )

        before_cuts = list(clips)
        clips, cut_fixes = fix_cuts(
            clips,
            scene_facts,
            transitions=fmt.transitions,
            dissolve_ms=DEFAULT_DISSOLVE_MS if dissolve_ms is None else dissolve_ms,
            long_dissolve_ms=(
                DEFAULT_LONG_DISSOLVE_MS if long_dissolve_ms is None else long_dissolve_ms
            ),
            fps=DEFAULT_FPS if fps is None else fps,
            keep_transitions=keep_transitions,
            snapper=profile_snapper,  # T4-safe: segments + peaks of the cut profile, not good_out
            trim=trim_rules(before_cuts, texts, timeline, fmt),
        )
        fixes += cut_fixes
        shorter = shortened_timeline(before_cuts, clips, texts, timeline)
        if shorter is not None:  # a clip was trimmed: every track moves up with it
            clips, texts, total = shorter.clips, shorter.texts, shorter.total_ms
            timeline = timeline.model_copy(
                update={
                    "target_duration_ms": shorter.target_duration_ms,
                    "tracks": timeline.tracks.model_copy(update={"audio": shorter.audio}),
                }
            )
    fixes += animation_fixes
    texts, overlap_fixes = _trim_overlapping_texts(texts, fmt)
    texts, text_fixes = _lengthen_short_texts(texts, fmt, total)
    fixes += overlap_fixes + text_fixes
    # last: it reads the clips and the texts as the rules above leave them (imported here:
    # text_timing needs the renderer, which imports this module)
    from vian_studio.planning.text_timing import (
        DEFAULT_DISSOLVE_MS,
        DEFAULT_FPS,
        DEFAULT_LONG_DISSOLVE_MS,
        retime_texts,
    )

    texts, timing_fixes = retime_texts(
        clips,
        texts,
        fmt,
        animated_scenes=animated_scenes,
        end_card=timeline.end_card is True,
        dissolve_ms=DEFAULT_DISSOLVE_MS if dissolve_ms is None else dissolve_ms,
        long_dissolve_ms=(
            DEFAULT_LONG_DISSOLVE_MS if long_dissolve_ms is None else long_dissolve_ms
        ),
        fps=DEFAULT_FPS if fps is None else fps,
    )
    fixes += [code for code in timing_fixes if code not in fixes]
    if not fixes:
        return timeline, []
    tracks = timeline.tracks.model_copy(update={"video": clips, "text": texts})
    return timeline.model_copy(update={"tracks": tracks}), fixes


# ---------------------------------------------------------------------- numerals
NUMERALS_PER_VIDEO = 3  # Top 3: the first three item beats get the numerals 1, 2 and 3


def apply_numerals(
    timeline: "Timeline", beats: list["Beat"], fmt: "VideoFormat"
) -> tuple["Timeline", list[str]]:
    """`timeline` with the code-only numerals ("Số lớn") set, and the list of what changed.

    Only a format that declares `numerals` (Top 3) gets them; in any other format a numeral is
    removed. For item number i (1..NUMERALS_PER_VIDEO, in beat order) the numeral i goes to the
    first single-layout clip, by start time, whose scene is one of the beat's scenes and which
    no earlier numeral took. An item with no such clip is skipped (`numeral_skipped:item_<i>`).
    The rules run first, so a collage the rules made single is eligible. A clip whose numeral
    is already right is not touched: running it again changes nothing and returns the same
    timeline object with []. A clip with a glass tag that is too short for the tag to wait for its
    numeral loses the tag (`glass_tag_too_short:clip_<i>`, as in the house rules)."""
    skipped: list[str] = []
    wanted: dict[int, int] = {}  # clip index -> numeral
    if fmt.numerals:
        items = [beat for beat in beats if beat.role == "item"][:NUMERALS_PER_VIDEO]
        order = sorted(
            range(len(timeline.tracks.video)), key=lambda i: timeline.tracks.video[i].timeline_in_ms
        )
        for number, beat in enumerate(items, start=1):
            scenes = set(beat.scene_ids)
            candidates = [
                index
                for index in order
                if timeline.tracks.video[index].scene_id in scenes
                and timeline.tracks.video[index].layout == "single"
                and index not in wanted
            ]
            if candidates:
                wanted[candidates[0]] = number
            else:
                skipped.append(f"numeral_skipped:item_{number}")
    changes: list[str] = []
    clips = list(timeline.tracks.video)
    for index, clip in enumerate(clips):
        new = wanted.get(index)
        if clip.numeral != new:
            clip = clip.model_copy(update={"numeral": new})
            clips[index] = clip
            changes.append(
                f"numeral_added:clip_{index}"
                if new is not None
                else f"numeral_removed:clip_{index}"
            )
        # The tag of a clip waits for its numeral: one the clip is now too short for is dropped
        # (the renderer would skip it), like the house rules do for a numeral they can see.
        if clip.glass_tag and clip.duration_ms < glass_tag_min_clip_ms(
            clip, has_numeral=fmt.numerals
        ):
            clips[index] = clip.model_copy(update={"glass_tag": False})
            changes.append(f"glass_tag_too_short:clip_{index}")
    if not changes:
        return timeline, skipped
    tracks = timeline.tracks.model_copy(update={"video": clips})
    return timeline.model_copy(update={"tracks": tracks}), skipped + changes


# ---------------------------------------------------------------------- checklist
CHECKLIST_MIN_DISHES = 3  # a checklist lists at least this many different verified dishes ...
CHECKLIST_MAX_DISHES = 4  # ... and at most this many (more: a list that cuts the video off)


def apply_checklist(timeline: "Timeline", fmt: "VideoFormat") -> tuple["Timeline", list[str]]:
    """`timeline` with the code-only checklist ticks ("Danh sách tích món") set, and what changed.

    Only a format that declares `checklist` gets one, and only when the clips show
    CHECKLIST_MIN_DISHES to CHECKLIST_MAX_DISHES different VERIFIED dishes (`dish_names_by_clip`;
    names told apart without case): fewer or more is `checklist_skipped:not_enough_dishes` /
    `checklist_skipped:too_many_dishes`. The dishes are listed in the order they first come on, a
    dish by the first single-layout clip (in time) that shows it; that clip's `tick` is the number
    of the dish's line (1, 2, ...), the renderer ticks the line when the clip starts. A dish whose
    clips are all collages is not listed. In any other format a tick is removed. A clip whose tick
    is already right is not touched: running it again changes nothing and returns the same
    timeline object with []."""
    skipped: list[str] = []
    wanted: dict[int, int] = {}  # clip index -> line number
    if fmt.checklist:
        names = dish_names_by_clip(timeline)
        seen: dict[str, int] = {}
        order = sorted(
            range(len(timeline.tracks.video)), key=lambda i: timeline.tracks.video[i].timeline_in_ms
        )
        for index in order:
            name = names.get(index)
            if name is None or timeline.tracks.video[index].layout != "single":
                continue
            key = name.casefold()
            if key not in seen:
                seen[key] = index
        if len(seen) < CHECKLIST_MIN_DISHES:
            skipped.append("checklist_skipped:not_enough_dishes")
        elif len(seen) > CHECKLIST_MAX_DISHES:
            skipped.append("checklist_skipped:too_many_dishes")
        else:
            wanted = {index: number for number, index in enumerate(seen.values(), start=1)}
    changes: list[str] = []
    clips = list(timeline.tracks.video)
    for index, clip in enumerate(clips):
        new = wanted.get(index)
        if clip.tick == new:
            continue
        clips[index] = clip.model_copy(update={"tick": new})
        code = "tick_added" if new is not None else "tick_removed"
        changes.append(f"{code}:clip_{index}")
    if not changes:
        return timeline, skipped
    tracks = timeline.tracks.model_copy(update={"video": clips})
    return timeline.model_copy(update={"tracks": tracks}), skipped + changes


# Time to read a text on screen: READ_MS_PER_WORD per word, at least READ_MIN_MS.
READ_MS_PER_WORD = 300
READ_MIN_MS = 1_000


def reading_ms(text: str) -> int:
    """How long `text` must stay on screen to be read."""
    return max(READ_MIN_MS, READ_MS_PER_WORD * len(tokens(text)))


def _trim_overlapping_texts(
    overlays: list["TextOverlay"], fmt: "VideoFormat"
) -> tuple[list["TextOverlay"], list[str]]:
    """Two texts drawn in the same place at the same time: the earlier one ends where the later
    one starts. Pairs are taken in time order (ties: lower index first), against the times as
    already trimmed, so a chain A/B/C ends A at B's start and B at C's start. Texts that start at
    the same moment are left as they are; no start is moved and no text is deleted."""
    trimmed = list(overlays)
    fixes: list[str] = []
    where = [effective_position(overlay.style, overlay.position, fmt) for overlay in overlays]
    order = sorted(range(len(overlays)), key=lambda index: (overlays[index].start_ms, index))
    for rank, later in enumerate(order):
        starts = overlays[later].start_ms
        for earlier in order[:rank]:
            first = trimmed[earlier]
            if where[earlier] != where[later] or first.start_ms == starts:
                continue
            if first.end_ms > starts:
                trimmed[earlier] = first.model_copy(update={"end_ms": starts})
                fixes.append(f"text_overlap_trimmed:overlay_{earlier}")
    return trimmed, fixes


def _lengthen_short_texts(
    overlays: list["TextOverlay"], fmt: "VideoFormat", total_ms: int
) -> tuple[list["TextOverlay"], list[str]]:
    """Each text too short to read ends later, but never past the end of the video or the start
    of the next text in the same place (no text over text). Starts are never changed, and no
    text is shortened. A text that still cannot reach its time is left for a warning."""
    lengthened = list(overlays)
    fixes: list[str] = []
    for index, overlay in enumerate(overlays):
        needed = reading_ms(overlay.text)
        if overlay.end_ms - overlay.start_ms >= needed:
            continue
        where = effective_position(overlay.style, overlay.position, fmt)
        starts_after = [
            other.start_ms
            for position, other in enumerate(overlays)
            if position != index
            and other.start_ms >= overlay.start_ms
            and effective_position(other.style, other.position, fmt) == where
        ]
        end = min([overlay.start_ms + needed, total_ms, *starts_after])
        if end > overlay.end_ms:
            lengthened[index] = overlay.model_copy(update={"end_ms": end})
            fixes.append(f"text_extended:overlay_{index}")
    return lengthened, fixes
