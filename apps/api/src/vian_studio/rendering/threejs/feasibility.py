"""One rule book for "can the renderer draw this 3D site?" (K2fix-2e).

The renderer (rendering/filtergraph.py `plan_threejs_sites`, which `threejs_sites` calls) and the
3D suggestions (planning/suggest_3d.py) both decide with the functions and constants below, so
staff are never offered a place the render would leave out with a `threejs_skipped` warning. The
live case that made this one module: a swirl proposed into a clip that had room for 633 ms of
overlap where the render needs 700.

Everything here is pure and takes plain numbers and strings, never a timeline or a probe. What the
two sides share:
  - the room of a 3D transition (`custom_room`: the planned overlap, the footage left, the lead-in
    and settle, the clip before it; the same call `filtergraph._custom_join` makes);
  - the checks that come before the room (`transition_skip`, `overlay_skip`, `steam_skip`);
  - where an overlay may sit (`overlay_window`) and the rest (graph.py `overlay_site`).

`RENDERER_SKIPS` lists every reason the renderer can leave a site out for (the `code` of each
`Skip`), and whether the suggestions can know it. Three need what only a render has and cannot be
checked beforehand: the colours of the source file (`colour`), the camera motion measured over the
steam window (`steam_camera`) and the on-screen text boxes a logo must keep clear of
(`logo_text`). The suggestions leave those to the render, which warns as ever.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Literal, NamedTuple

from vian_studio.planning.effects import STEAM_NEEDS_LID_TIME
from vian_studio.rendering.overlays import STEAM_MAX_CAMERA_MOTION, steam_timing
from vian_studio.rendering.threejs.graph import SWIRL_OCR, frames_at

# A soft transition shortened to the footage its outgoing scene has left is a hard cut below this:
# a dissolve of 2-3 frames reads as a glitch, and `xfade` drops its second input entirely under
# about half a frame (measured with FFmpeg 9: 10 ms at 30 fps, 20 ms at 24 fps).
MIN_SOFT_OVERLAP_MS = 100

LAYOUT_TRANSITION = "only drawn between two one-picture clips"
LAYOUT_OVERLAY = "only on a one-picture clip"
LID_AFTER = "too little of the clip is left after the lid comes off"
LOGO_CLEAR = "no height of the frame is clear of the text on screen"

# The codes of RENDERER_SKIPS
LAYOUT = "layout"
COLOUR = "colour"
SWIRL_TEXT = "swirl_text"
NO_ROOM = "no_room"
STEAM_OFF = "steam_off"
STEAM_LID = "steam_lid"
STEAM_CAMERA = "steam_camera"
STEAM_AFTER_LID = "steam_after_lid"
OVERLAY_WINDOW = "overlay_window"
LOGO_TEXT = "logo_text"


class Skip(NamedTuple):
    """A 3D site the renderer leaves out: which rule (`code`, one of RENDERER_SKIPS) and the
    reason the `threejs_skipped` warning carries."""

    code: str
    reason: str


class SkipRule(NamedTuple):
    code: str
    sites: Literal["transition", "overlay"]
    # "checked": the suggestions decide it with the same function; "render": it needs data only a
    # render has (the file's colours, the measured motion, the drawn text boxes)
    known: Literal["checked", "render"]
    note: str


RENDERER_SKIPS: tuple[SkipRule, ...] = (
    SkipRule(LAYOUT, "transition", "checked", "a neighbour is not a one-picture clip"),
    SkipRule(COLOUR, "transition", "render", "the source is not BT.709 limited (needs ffprobe)"),
    SkipRule(SWIRL_TEXT, "transition", "checked", "swirl into or out of a scene with its own text"),
    SkipRule(NO_ROOM, "transition", "checked", "not enough overlap, lead-in or settle"),
    SkipRule(STEAM_OFF, "overlay", "checked", "steam is turned off (Settings.render_steam)"),
    SkipRule(STEAM_LID, "overlay", "checked", "steam over a pot nobody gave a lid moment for"),
    SkipRule(STEAM_CAMERA, "overlay", "render", "the shot moves (measured on the footage)"),
    SkipRule(STEAM_AFTER_LID, "overlay", "checked", "too little of the clip after the lid"),
    SkipRule(OVERLAY_WINDOW, "overlay", "checked", "free frames, fire, steam cues (overlay_site)"),
    SkipRule(LOGO_TEXT, "overlay", "render", "every logo height meets on-screen text"),
)
RENDERER_SKIP_CODES: frozenset[str] = frozenset(rule.code for rule in RENDERER_SKIPS)


def skip(code: str, reason: str) -> Skip:
    assert code in RENDERER_SKIP_CODES, f"{code!r} is not listed in RENDERER_SKIPS"
    return Skip(code, reason)


# ------------------------------------------------------------------ frames and overlaps
def frame_ms(frames: int, fps: int) -> int:
    """`frames` whole frames as ms (nearest; under half a ms off, far less than a frame)."""
    return (frames * 1000 + fps // 2) // fps


def planned_overlap_ms(cap_ms: int, a_ms: int, b_ms: int) -> int:
    """The overlap planned for two clips: `cap_ms` (a dissolve's or a custom transition's own),
    at most half of either clip."""
    return max(0, min(cap_ms, a_ms // 2, b_ms // 2))


def shortened_overlap(overlap: int, left: int | None) -> int:
    """`overlap` at most the `left` ms of footage (None: unknown, unchanged); under
    `MIN_SOFT_OVERLAP_MS` none (a hard cut)."""
    if not overlap or left is None or left >= overlap:
        return overlap
    return left if left >= MIN_SOFT_OVERLAP_MS else 0


class CustomRoom(NamedTuple):
    """A custom (or 3D) transition's window in whole frames: `overlap_ms` / `frames` (the overlap),
    `lead` and `settle`; `reason` set (and the rest to be ignored): why it cannot be drawn."""

    overlap_ms: int
    frames: int
    lead: int
    settle: int
    reason: str | None


def custom_room(  # noqa: PLR0913
    planned_ms: int,
    left_ms: int | None,
    *,
    lead_ms: int,
    settle_ms: int,
    min_overlap_ms: int,
    a_ms: int,
    b_ms: int,
    head: int,
    fps: int,
) -> CustomRoom:
    """Whether a custom transition fits between clip A (`a_ms` long, `head` frames of its slot
    taken by the transition into it) and clip B (`b_ms`), and its window. `planned_ms` is its
    planned overlap (`planned_overlap_ms`), `left_ms` the footage A's scene has after its end
    (None: unknown). One overlap serves the picture, the sound and the extra source read: whole
    frames (nearest, one less when that would be longer than allowed), so the acrossfade is as long
    as the picture overlaps."""
    overlap = shortened_overlap(planned_ms, left_ms)
    lead, settle = frames_at(lead_ms, fps), frames_at(settle_ms, fps)
    frames = frames_at(overlap, fps)
    if frame_ms(frames, fps) > overlap:
        frames -= 1
    overlap = frame_ms(frames, fps)
    room_a = frames_at(a_ms, fps) - head  # A's slot after the transition into it
    room_b = frames_at(b_ms, fps)
    reason: str | None = None
    if overlap < min_overlap_ms:
        reason = f"{overlap} ms of overlap left, it needs {min_overlap_ms}"
    elif lead >= room_a:
        reason = f"the clip has {room_a} free frames, its lead-in needs {lead + 1}"
    elif frames + settle >= room_b:
        reason = f"the next clip has {room_b} frames, it needs {frames + settle + 1}"
    return CustomRoom(overlap, frames, lead, settle, reason)


def no_room_reason(join_warning: str | None, transition_out: str) -> str:
    """The reason a 3D transition without room carries: what `custom_room` said (the text of the
    join's warning after the clip's own `transition_out`), up to the first ';'."""
    why = (join_warning or "").partition(f"{transition_out}: ")[2]
    return f"no room ({why.split(';')[0]})"


# ------------------------------------------------------------------ the checks before the room
def transition_skip(*, both_single: bool, colour: str | None, swirl_on_text: bool) -> Skip | None:
    """Why a 3D transition between two clips is left out before its room is looked at: a clip is
    not a one-picture one, a source in other colours, swirl over a scene with text of its own
    (`swirl_on_text`: the effect is swirl and either scene has it)."""
    if not both_single:
        return skip(LAYOUT, LAYOUT_TRANSITION)
    if colour is not None:
        return skip(COLOUR, colour)
    if swirl_on_text:
        return skip(SWIRL_TEXT, SWIRL_OCR)
    return None


def overlay_skip(*, single: bool, colour: str | None) -> Skip | None:
    """Why a 3D overlay is left out before its window is looked at."""
    if not single:
        return skip(LAYOUT, LAYOUT_OVERLAY)
    if colour is not None:
        return skip(COLOUR, colour)
    return None


def camera_moves(motions: Mapping[int, float] | None, index: int) -> str | None:
    """Why clip `index` gets no steam because its shot moves (None: still, or not measured)."""
    motion = None if motions is None else motions.get(index)
    if motion is None or motion <= STEAM_MAX_CAMERA_MOTION:
        return None
    return (
        f"the camera moves (motion {motion:.1f} > {STEAM_MAX_CAMERA_MOTION:g}): "
        "the steam would drift off the pot"
    )


def steam_skip(
    *,
    open_ms: int | None,
    duration_ms: int,
    needs_lid_time: bool,
    moving: str | None,
    off: bool = False,
) -> tuple[Skip | None, int | None]:
    """The rules steam3 shares with the 2D steam (`_place_steam`): a pot the lid detector could not
    vouch for waits for the moment a person gave (`open_ms`), a moving shot gets none, and what is
    left of the clip after the lid must be enough. Returns the skip, or the earliest ms of the clip
    the steam may start (None: no lid moment given, no limit). `off`: steam is turned off, none."""
    if off:
        return skip(STEAM_OFF, "steam is turned off"), None
    if open_ms is None and needs_lid_time:
        reason = f"{STEAM_NEEDS_LID_TIME}: a pot the lid detector could not vouch for"
        return skip(STEAM_LID, reason), None
    if moving is not None:
        return skip(STEAM_CAMERA, moving), None
    if open_ms is None:
        return None, None
    timing = steam_timing(0, duration_ms, open_ms)
    if timing is None:
        return skip(STEAM_AFTER_LID, LID_AFTER), None
    return None, timing[0]


# ------------------------------------------------------------------ where a site sits
def transition_cut(a_start_ms: int, b_start_ms: int, lead: int, fps: int) -> int:
    """The frame of A's own stream where a 3D transition out of it begins: B's first frame is
    due at `b_start_ms` of the timeline, A's clip starts at `a_start_ms`, the lead-in comes
    before."""
    return frames_at(b_start_ms, fps) - frames_at(a_start_ms, fps) - lead


def overlay_window(
    *,
    duration_ms: int,
    overlap_ms: int,
    into: tuple[int, int] | None,
    cut: int | None,
    fps: int,
) -> tuple[int, int]:
    """The frames `(lo, hi)` of a clip's stream (its overlap into the next clip included) an
    overlay may use: never inside a 3D transition into the clip (`into`: its overlap and settle
    frames) or out of it (`cut`: the frame it begins at)."""
    total = frames_at(duration_ms + overlap_ms, fps)
    lo = 0 if into is None else into[0] + into[1]
    return lo, total if cut is None else cut
