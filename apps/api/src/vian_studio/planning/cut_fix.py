"""Cut fixes after the AI has written the timeline (cat-ghep T4 edge, T5, T6), by code.

The planner picks scenes, source windows and transitions without knowing what the render will do
with them. Four rules run (in this order) from `effects.apply_house_rules`, one pass over the clips,
each fix recorded as `<code>:clip_<i>` (like the other house rules; nothing is rejected):

0. `snap_cuts` - the plug for a `CutSnapper` the caller passes: it moves a clip's window to a
   better cut point (`cut_snapped`). `apply_house_rules` plugs `profile_snapper` (T4-safe): a clip
   whose `source_out` falls inside an ACTION segment of the scene's cut profile
   (`scenes.cut_profile`: `segments`, `peaks_ms`) before its last peak + `PEAK_SETTLE_MS` is
   slid, length kept, at most `MAX_SNAP_SHIFT_MS` either way, so that it ends after the action or
   before it, inside the guard,
   the render's read bounds and the file's dark edges (`SceneCutFacts.slide_bounds`). It never
   reads `good_out_ms` / `good_in_ms` (experimental, T2). A window that cannot be moved is told
   at the end by `mid_action_warnings` (`cut_mid_action`, a warning, after the dark and footage
   slides, which can put an end back inside an action). Clips whose transition a person just
   chose (`keep_transitions`) are not snapped.
1. `slide_out_of_dark` (T4 edge) - a clip whose window reads the dark run a source file opens or
   ends on (`extracted_meta["edge_dark"]`, `rendering/edge_black.py`) is SLID, keeping its length,
   out of that run when the scene has room (`edge_dark_slid`); what cannot be slid out stays as
   the render reads it (HARD held, SOFT read as it is) and is told (`edge_dark_kept`, a warning).
2. `continuous_cuts` (T6) - two clips of the same source that follow each other within
   `CONTINUOUS_GAP_MS` are one camera shot going on: a cut, never a dissolve (`continuous_cut`).
   `luma_jump_rule` (T6) - a cut between scenes whose brightness differs by more than
   `LUMA_JUMP` only WARNS (`luma_jump`). It changes the transition to a dissolve only when
   `LUMA_JUMP_MAY_DISSOLVE` is on, which waits for the real edge luma of the cut profile (the
   brightness of the whole scene is too rough to change a person's or the AI's cut on).
3. `fit_transition_footage` (T5) - a transition needs the footage after the outgoing clip's
   `source_out` for its overlap. The window of that clip is slid EARLIER by what is missing when the
   scene has room (`transition_footage_slid`); when it cannot, the render would draw a silent hard
   cut, so the timeline says so: `transition_out` becomes `cut` (`transition_no_footage`, a
   warning).

The editor runs the same rules (`keep_transitions`: the clips whose transition the person just
chose). Sliding a window (dark edge, footage) never changes what the person chose, so it runs on
every clip; the rules that CHANGE a transition (`continuous_cuts`, the cut of
`transition_no_footage`, a dissolve of the luma rule) leave a kept clip as it is and only warn
(`..._kept` codes).
4. `jump_cut_warnings` (T6) - the same source cut to again within `JUMP_CUT_GAP_MS`.

WAITS for the cut profile (scenes.cut_profile, T2): snapping to `good_out_ms`, `shot_size`
(`SceneCutFacts.shot_size`: a different size is no jump cut), the scene edge luma
(`SceneCutFacts.luma_in/luma_out`: now the scene's mean brightness) and every rule on segments or
peaks (the strong transition on a still ending), and `LUMA_JUMP_MAY_DISSOLVE`. Their places here are
named above.
"""

import uuid
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Protocol

from sqlalchemy import select
from sqlalchemy.orm import Session

from vian_studio.domain.enums import SourceOrigin
from vian_studio.intelligence.cut_profile import CUT_PROFILE_VERSION
from vian_studio.models import Scene, SourceVideo
from vian_studio.rendering.edge_black import HARD_MAX_MS, edge_dark_bounds
from vian_studio.rendering.filtergraph import (
    DEFAULT_LONG_DISSOLVE_MS,
    SCENE_EDGE_GUARD_MS,
    THREEJS_TRANSITIONS,
    TransitionJoin,
    scene_read_bounds,
    transition_joins,
)

if TYPE_CHECKING:
    from vian_studio.planning.formats import VideoFormat
    from vian_studio.planning.schemas import AudioPlan, Beat, TextOverlay, Timeline, VideoClip

CONTINUOUS_GAP_MS = 1_000  # B starts less than this after A ends, in the same source: one shot
JUMP_CUT_GAP_MS = 3_000  # the same source cut to again within this: a jump cut
LUMA_JUMP = 40.0  # a cut between scenes this far apart in mean luma (0-255) is a flash
# Whether the luma rule may turn the flash's cut into a dissolve. OFF: it only warns. Switch on
# only when `SceneCutFacts.luma_in/luma_out` are the real edge luma of the cut profile (T3b/T4);
# until then they are the scene's mean brightness, too rough to change a transition on.
LUMA_JUMP_MAY_DISSOLVE = False
CUT_LIKE = ("cut", "match_cut")  # the hard cuts

# How far inside a scene's recorded boundaries every slide keeps the clip's window AND the footage a
# transition reads after `source_out`. The scene boundaries come from a 24 fps proxy and the shot
# detector may place a cut a few frames late (the render's own guard, `SCENE_EDGE_GUARD_MS`, is two
# frames of the 30 fps file), so a window or a transition overlap that touches the recorded
# boundary can show a frame of the neighbouring shot. 100 ms = 3 frames at 30 fps. It only
# applies at a boundary with a neighbour: no start guard for a scene that starts the file, no end
# guard for one that ends it (`scene_read_bounds`).
SCENE_CUT_GUARD_MS = 100

# T4-safe (cut profile): a shot must not END inside an action, before its last peak has settled
PEAK_SETTLE_MS = 150  # the end is at least this long after the last peak of the action it is in
MAX_SNAP_SHIFT_MS = 400  # the most a window is slid either way to end outside an action

# T4-safe (b'): when a slide out of a file's dark edge is blocked, the clip is TRIMMED instead: its
# source_out stays, its source_in goes to the end of the dark: the clip is shorter by at most this
MAX_TRIM_MS = 400

SNAPPED = "cut_snapped"
EDGE_TRIMMED = "edge_dark_trimmed"  # warning: the clip is shorter, what follows moved up
MID_ACTION = "cut_mid_action"  # warning
# v2a: a shot that ends / begins inside the guard of a boundary with a neighbouring shot is
# pulled out of it (the detector may be late): slid if the scene has room, else cut shorter by
# at most this (the shortening of edge_dark_trimmed, every track after it moves up)
MAX_GUARD_TRIM_MS = 100
END_GUARDED = "cut_end_guarded"
START_GUARDED = "cut_start_guarded"
GUARD_TRIMMED = "cut_guard_trimmed"  # warning: the clip is shorter, what follows moved up
EDGE_SLID = "edge_dark_slid"
EDGE_KEPT = "edge_dark_kept"  # warning
CONTINUOUS = "continuous_cut"
CONTINUOUS_KEPT = "continuous_cut_kept"  # warning: the person's transition is left as it is
LUMA_DISSOLVE = "luma_jump_dissolve"
LUMA_WARN = "luma_jump"  # warning
FOOTAGE_SLID = "transition_footage_slid"
NO_FOOTAGE = "transition_no_footage"  # warning
NO_FOOTAGE_KEPT = "transition_no_footage_kept"  # warning: the person's transition is left
JUMP_CUT = "jump_cut"  # warning
# the codes that tell staff something to look at (planning/text_timing.is_warning)
WARNING_CODES = frozenset(
    {EDGE_KEPT, EDGE_TRIMMED, LUMA_WARN, NO_FOOTAGE, NO_FOOTAGE_KEPT, CONTINUOUS_KEPT}
    | {JUMP_CUT, MID_ACTION, GUARD_TRIMMED}
)
CUT_CODES = frozenset(
    {SNAPPED, EDGE_SLID, EDGE_KEPT, CONTINUOUS, CONTINUOUS_KEPT, LUMA_DISSOLVE, LUMA_WARN}
    | {FOOTAGE_SLID, NO_FOOTAGE, NO_FOOTAGE_KEPT, JUMP_CUT, MID_ACTION, EDGE_TRIMMED}
    | {END_GUARDED, START_GUARDED, GUARD_TRIMMED}
)
NO_KEEP: frozenset[int] = frozenset()  # no clip's transition was just chosen by a person


@dataclass(frozen=True)
class SceneCutFacts:
    """What the cut fixes know of one scene (loaded by `load_scene_cut_facts`).

    `head_dark_ms` / `tail_dark_ms`: the dark run the source file opens / ends on, the larger of
    its HARD and SOFT runs (and, when given, `rendering/edge_black.py`'s blackdetect); it only
    counts for a scene that starts at 0 / ends with the file. `luma_in` / `luma_out`: mean luma
    (0-255) where the scene opens / ends. `shot_size`: `can` / `trung` / `toan` or None."""

    source_id: str
    start_ms: int
    end_ms: int
    file_end_ms: int | None = None
    head_dark_ms: int = 0
    tail_dark_ms: int = 0
    animated: bool = False
    luma_in: float | None = None
    luma_out: float | None = None
    shot_size: str | None = None
    # The cut profile (`scenes.cut_profile`), times in ms from the START of the scene: [start, end,
    # kind] with kind still / action / camera, the peak of each action, and how far the scene was
    # measured (its first 15 s). Empty / 0: no profile.
    segments: tuple[tuple[int, int, str], ...] = ()
    peaks_ms: tuple[int, ...] = ()
    analysed_ms: int = 0

    @property
    def at_end(self) -> bool:
        """The scene ends with its file (no neighbouring shot after it), as the render reads it."""
        return (
            self.file_end_ms is not None and self.end_ms >= self.file_end_ms - SCENE_EDGE_GUARD_MS
        )

    def clear_from_ms(self) -> int:
        """Where the clear picture begins, past the file's opening dark run (the scene's own start
        when it does not open the file, or when the run is no more than a held stray frame)."""
        if self.start_ms == 0 and self.head_dark_ms > HARD_MAX_MS:
            return self.head_dark_ms
        return self.start_ms

    def clear_until_ms(self) -> int:
        """Where the clear picture ends, before the file's ending dark run (the scene's own end
        when it does not end the file, or when the run is no more than a held stray frame)."""
        if self.at_end and self.file_end_ms is not None and self.tail_dark_ms > HARD_MAX_MS:
            return min(self.end_ms, self.file_end_ms - self.tail_dark_ms)
        return self.end_ms

    def guard_bounds(self) -> tuple[int, int]:
        """`(from, until)` ms: the scene less `SCENE_CUT_GUARD_MS` at each boundary that has a
        neighbouring shot (not at the start or the end of the file)."""
        low = self.start_ms + SCENE_CUT_GUARD_MS if self.start_ms > 0 else self.start_ms
        high = self.end_ms if self.at_end else self.end_ms - SCENE_CUT_GUARD_MS
        return low, high

    def slide_bounds(self) -> tuple[int, int]:
        """`(from, until)` ms every slide keeps the window and the footage a transition reads
        after it inside: `read_bounds` (the render's bounds, the whole dark run unreadable) and
        `guard_bounds`."""
        (read_low, read_high), (guard_low, guard_high) = self.read_bounds(), self.guard_bounds()
        return max(read_low, guard_low), min(read_high, guard_high)

    def read_bounds(self) -> tuple[int, int]:
        """`(from, until)` ms the clip may read without a hold: the render's `scene_read_bounds`
        with the whole dark run (not only the part it holds) counted as unreadable."""
        return scene_read_bounds(
            self.start_ms, self.end_ms, self.file_end_ms, self.head_dark_ms, self.tail_dark_ms
        )


class CutSnapper(Protocol):
    """The plug for a better `(source_in_ms, source_out_ms)` for clip `index` (inside its scene and
    its guard), or None to leave it. `overlap_ms`: what the clip's transition reads after its end
    (planned), which must stay inside the scene's guard too. `profile_snapper` is the one
    plugged."""

    def __call__(
        self, index: int, clip: "VideoClip", facts: SceneCutFacts, overlap_ms: int, /
    ) -> tuple[int, int] | None: ...


def _tag(index: int) -> str:
    return f"clip_{index}"


def _moved(clip: "VideoClip", source_in_ms: int, source_out_ms: int) -> "VideoClip":
    return clip.model_copy(update={"source_in_ms": source_in_ms, "source_out_ms": source_out_ms})


def _as_cut(clip: "VideoClip") -> "VideoClip":
    return clip.model_copy(update={"transition_out": "cut", "transition_3d": None})


# ---------------------------------------------------------------------------- 0: the cut profile
def snap_cuts(
    clips: list["VideoClip"],
    facts: Mapping[str, SceneCutFacts],
    snapper: CutSnapper,
    overlaps: Sequence[int] = (),
    keep: Collection[int] = NO_KEEP,
) -> list[str]:
    """Move each clip to the window `snapper` proposes (inside its scene and its guard, `a < b`,
    not further into the guard than the clip already was); in place. A clip in `keep` (its
    transition just chosen by a person) is not asked."""
    fixes: list[str] = []
    for index, clip in enumerate(clips):
        scene = facts.get(clip.scene_id)
        if scene is None or index in keep:
            continue
        found = snapper(index, clip, scene, overlaps[index] if index < len(overlaps) else 0)
        if found is None or found == (clip.source_in_ms, clip.source_out_ms):
            continue
        start, end = found
        low, high = scene.guard_bounds()
        if not (scene.start_ms <= start < end <= scene.end_ms):
            continue
        if start < min(low, clip.source_in_ms) or end > max(high, clip.source_out_ms):
            continue  # not further into the neighbour's guard than the clip already was
        clips[index] = _moved(clip, start, end)
        fixes.append(f"{SNAPPED}:{_tag(index)}")
    return fixes


def mid_action_span(scene: SceneCutFacts, end_ms: int) -> tuple[int, int] | None:
    """`(start, end)` (ms of the file) of the action a shot ending at `end_ms` is cut in the middle
    of, or None. Cut in the middle: `end_ms` is inside an action segment of the cut profile that has
    a peak, and before the last peak of that action + `PEAK_SETTLE_MS`. Nothing is said of an end
    outside the measured part of the scene (`analysed_ms`), of an action without a peak, or of a
    scene without a profile."""
    here = end_ms - scene.start_ms
    length = scene.end_ms - scene.start_ms
    # The profile's times are rounded up to whole frames (100 ms): an action that runs to the end
    # of the scene may be written as ending after it. Nothing counts past the scene's own end, so a
    # shot ending at the scene's end is never "in the middle" of anything.
    if not scene.segments or not 0 < here <= min(scene.analysed_ms, length):
        return None
    for first, end, kind in scene.segments:
        last = min(end, length)
        if kind != "action" or not first < here < last:
            continue
        peaks = [p for p in scene.peaks_ms if first <= p < last]
        if peaks and here < min(last, max(peaks) + PEAK_SETTLE_MS):
            return scene.start_ms + first, scene.start_ms + last
    return None


def profile_snapper(
    index: int, clip: "VideoClip", scene: SceneCutFacts, overlap_ms: int
) -> tuple[int, int] | None:
    """T4-safe: the window of a clip that ends in the middle of an action (`mid_action_span`) slid,
    length kept, by the fewest ms (at most `MAX_SNAP_SHIFT_MS`) that put its end AFTER the action's
    end or AT its start (else just after its last peak has settled), where it is not in the middle
    of another action either, with the window and the `overlap_ms` read after it inside
    `SceneCutFacts.slide_bounds` (a window already further out than that is not taken further),
    and the end inside the measured part of the scene. None: nothing to do, or no such slide
    (`mid_action_warnings` then tells)."""
    span = mid_action_span(scene, clip.source_out_ms)
    if span is None:
        return None
    low, high = scene.slide_bounds()
    low = min(low, clip.source_in_ms)
    high = max(high, clip.source_out_ms + overlap_ms)
    first, last = span[0] - scene.start_ms, span[1] - scene.start_ms
    peaks = [p for p in scene.peaks_ms if first <= p < last]
    # after the action or before it, the fewest ms first; when neither is within reach or inside
    # the guard (an action that runs to the scene's end), just after its last peak has settled
    ways = sorted((span[1], span[0]), key=lambda way: (abs(way - clip.source_out_ms), -way))
    ways.append(scene.start_ms + max(peaks) + PEAK_SETTLE_MS)
    options = [way - clip.source_out_ms for way in ways]
    for shift in options:
        start, end = clip.source_in_ms + shift, clip.source_out_ms + shift
        if abs(shift) > MAX_SNAP_SHIFT_MS or start < low or end + overlap_ms > high:
            continue
        if end - scene.start_ms > scene.analysed_ms or mid_action_span(scene, end) is not None:
            continue
        return start, end
    return None


def mid_action_warnings(
    clips: Sequence["VideoClip"],
    facts: Mapping[str, SceneCutFacts],
    keep: Collection[int] = NO_KEEP,
) -> list[str]:
    """`cut_mid_action` for every clip that still ends in the middle of an action once all the
    slides are done (not those in `keep`: a person's own)."""
    return [
        f"{MID_ACTION}:{_tag(index)}"
        for index, clip in enumerate(clips)
        if index not in keep
        and (scene := facts.get(clip.scene_id)) is not None
        and mid_action_span(scene, clip.source_out_ms) is not None
    ]


# ---------------------------------------------------------------------------- 1: T4, the dark edges
def dark_slide(
    clip: "VideoClip", scene: SceneCutFacts, overlap_ms: int = 0
) -> tuple[int, int, int]:
    """`(source_in, source_out, dark_left_ms)`: the clip's window slid, length kept, out of the dark
    run its scene opens or ends the file on, as far as the scene allows; `dark_left_ms` is how much
    of that run it still reads. A run of no more than `HARD_MAX_MS` is a stray frame the render
    holds, left alone. A window in both runs is not moved.

    The slide never takes the window, nor the `overlap_ms` a transition reads after it, further
    into the `SCENE_CUT_GUARD_MS` of a neighbouring shot (`SceneCutFacts.slide_bounds`) than the
    window already was: what cannot be slid out without that stays and is told."""
    low, high = scene.clear_from_ms(), scene.clear_until_ms()
    guard_low, guard_high = scene.slide_bounds()
    start, end = clip.source_in_ms, clip.source_out_ms
    forward_room = max(0, guard_high - (end + overlap_ms))
    back_room = max(0, start - guard_low)
    shift = 0
    if start < low:
        shift = max(0, min(low - start, high - end, forward_room))
    elif end > high:
        shift = -max(0, min(end - high, start - low, back_room))
    start, end = start + shift, end + shift
    return start, end, max(0, low - start) + max(0, end - high)


def dark_trim(clip: "VideoClip", scene: SceneCutFacts) -> tuple[int, int] | None:
    """`(source_in, source_out)` of the clip trimmed to the clear picture of its file's dark edge: a
    start inside the opening dark moves to where the dark ends, an end inside the ending dark to
    where it starts; the other end stays. None: nothing to trim, or more than `MAX_TRIM_MS` to
    take off in all, or nothing left."""
    low, high = scene.clear_from_ms(), scene.clear_until_ms()
    start, end = max(clip.source_in_ms, low), min(clip.source_out_ms, high)
    cut = (start - clip.source_in_ms) + (clip.source_out_ms - end)
    if cut == 0 or cut > MAX_TRIM_MS or end <= start:
        return None
    return start, end


def _trimmed(clip: "VideoClip", start: int, end: int) -> "VideoClip":
    """`clip` with the window `start`-`end` inside its own: what the clip's own clock counted from
    the start (the lid moment of the steam) moves up with the start."""
    update: dict[str, Any] = {"source_in_ms": start, "source_out_ms": end}
    if clip.steam_open_ms is not None:
        update["steam_open_ms"] = max(0, clip.steam_open_ms - (start - clip.source_in_ms))
    return clip.model_copy(update=update)


@dataclass(frozen=True)
class TrimRules:
    """What lets a clip be made shorter (T4-safe b'): `min_shot_ms` the shortest a clip of the
    format may be, `allows(clips)` whether the whole timeline stays valid with these clips (the
    other tracks can follow the shorter clips: `trim_rules`)."""

    min_shot_ms: int
    allows: Callable[[Sequence["VideoClip"]], bool]


def slide_out_of_dark(  # noqa: PLR0913
    clips: list["VideoClip"],
    facts: Mapping[str, SceneCutFacts],
    overlaps: Sequence[int] = (),
    trim: TrimRules | None = None,
    keep: Collection[int] = NO_KEEP,
    profile: bool = False,
) -> list[str]:
    """T4 (edge): every clip's window out of its file's dark opening / ending (`dark_slide`), in
    place; `overlaps`: what each clip's transition reads after its end (planned, by clip).

    With `trim` (T4-safe b'; not for a clip in `keep`, nor a drawn card): when the slide is blocked,
    because it would still read the dark (guard), or - with the cut profile in use (`profile`) -
    because it would end in the middle of an action, the clip is TRIMMED instead (`dark_trim`, at
    most `MAX_TRIM_MS`, never under `trim.min_shot_ms`, only when `trim.allows` the shorter
    timeline): its end stays, so no other picture comes in, and it begins where the dark ends
    (`edge_dark_trimmed`). Priority: no dark > no other picture > the length. If it cannot be
    trimmed either: a slide that would end mid-action is not made at all (the fade is read as it
    is); the picture it cannot be slid out of is told (`edge_dark_kept`)."""
    fixes: list[str] = []
    for index, clip in enumerate(clips):
        scene = facts.get(clip.scene_id)
        if scene is None:
            continue
        start, end, left = dark_slide(clip, scene, overlaps[index] if index < len(overlaps) else 0)
        moved = (start, end) != (clip.source_in_ms, clip.source_out_ms)
        mid = profile and moved and mid_action_span(scene, end) is not None
        if (left > HARD_MAX_MS or mid) and trim is not None and index not in keep:
            cut = None if scene.animated else dark_trim(clip, scene)
            if cut is not None and cut[1] - cut[0] >= trim.min_shot_ms:
                candidate = [*clips[:index], _trimmed(clip, *cut), *clips[index + 1 :]]
                if trim.allows(candidate):
                    clips[index] = candidate[index]
                    fixes.append(f"{EDGE_TRIMMED}:{_tag(index)}")
                    continue
        if mid and index not in keep:  # not slid into another picture: the fade is read as it is
            moved = False
            low, high = scene.clear_from_ms(), scene.clear_until_ms()
            left = max(0, low - clip.source_in_ms) + max(0, clip.source_out_ms - high)
        if moved:
            clips[index] = _moved(clip, start, end)
            fixes.append(f"{EDGE_SLID}:{_tag(index)}")
        if left > HARD_MAX_MS:
            fixes.append(f"{EDGE_KEPT}:{_tag(index)}")
    return fixes


def guard_excess(clip: "VideoClip", scene: SceneCutFacts, overlap_ms: int) -> tuple[int, int]:
    """`(excess_in, excess_out)` ms the window takes from the guard of a neighbouring shot
    (`SceneCutFacts.guard_bounds`: none at a file's start or end). The start: how far it begins
    before the guard ends. The end: how far it, and the `overlap_ms` a transition reads after it,
    go past the guard, only for a window that ENDS inside the guard (a window whose overlap alone
    crosses it is the transition's own business, `fit_transition_footage`)."""
    low, high = scene.guard_bounds()
    excess_in = max(0, low - clip.source_in_ms)
    excess_out = max(0, clip.source_out_ms + overlap_ms - high) if clip.source_out_ms > high else 0
    return excess_in, excess_out


def guard_cuts(  # noqa: PLR0913
    clips: list["VideoClip"],
    facts: Mapping[str, SceneCutFacts],
    overlaps: Sequence[int] = (),
    trim: TrimRules | None = None,
    keep: Collection[int] = NO_KEEP,
) -> list[str]:
    """T4-safe v2a: a clip that ends (or begins) inside `SCENE_CUT_GUARD_MS` of a boundary of its
    scene with a neighbouring shot is pulled out of it, because the detector may be a few frames
    late and its next shot's first frames (the previous one's last) would show. The window is SLID
    by the excess (length kept) when the scene has room (inside `SceneCutFacts.slide_bounds`, the
    `overlap_ms` a transition reads after the end counted); else, when each excess is at most
    `MAX_GUARD_TRIM_MS`, the clip is made shorter by it (the end/start moves, the other stays) if
    `trim` allows it (the format's shortest shot, the other tracks following): `cut_end_guarded`
    / `cut_start_guarded`, and `cut_guard_trimmed` when it is shorter. Not for a clip in `keep`
    (its transition just chosen by a person) nor a drawn card. What neither can mend stays."""
    fixes: list[str] = []
    for index, clip in enumerate(clips):
        scene = facts.get(clip.scene_id)
        if scene is None or scene.animated or index in keep:
            continue
        overlap = overlaps[index] if index < len(overlaps) else 0
        excess_in, excess_out = guard_excess(clip, scene, overlap)
        if not excess_in and not excess_out:
            continue
        codes = ([END_GUARDED] if excess_out else []) + ([START_GUARDED] if excess_in else [])
        low, high = scene.slide_bounds()
        start, end = clip.source_in_ms, clip.source_out_ms
        if excess_out and not excess_in and start - excess_out >= min(low, start):
            clips[index] = _moved(clip, start - excess_out, end - excess_out)
        elif excess_in and not excess_out and end + excess_in + overlap <= max(high, end + overlap):
            clips[index] = _moved(clip, start + excess_in, end + excess_in)
        else:
            if trim is None or max(excess_in, excess_out) > MAX_GUARD_TRIM_MS:
                continue
            if end - start - excess_in - excess_out < trim.min_shot_ms:
                continue
            candidate = [
                *clips[:index],
                _trimmed(clip, start + excess_in, end - excess_out),
                *clips[index + 1 :],
            ]
            if not trim.allows(candidate):
                continue
            clips[index] = candidate[index]
            codes.append(GUARD_TRIMMED)
        fixes += [f"{code}:{_tag(index)}" for code in codes]
    return fixes


# ---------------------------------------------------------------------------- 2: T6
def _pair(
    clips: Sequence["VideoClip"], facts: Mapping[str, SceneCutFacts], index: int
) -> tuple[SceneCutFacts, SceneCutFacts] | None:
    """The facts of clips `index` and `index + 1`, when both are one-picture clips we know."""
    first, second = clips[index], clips[index + 1]
    if first.layout != "single" or second.layout != "single":
        return None
    a, b = facts.get(first.scene_id), facts.get(second.scene_id)
    return None if a is None or b is None else (a, b)


def continuous_cuts(
    clips: list["VideoClip"],
    facts: Mapping[str, SceneCutFacts],
    keep: Collection[int] = NO_KEEP,
) -> list[str]:
    """T6: clip `i + 1` of the same source that begins 0 to `CONTINUOUS_GAP_MS` after clip `i` ends
    continues one camera shot: the join is a cut (a dissolve between two angles of one pan was
    marked a flaw). A clip in `keep` (its transition just chosen by a person) is not changed:
    only `continuous_cut_kept` says so. In place."""
    fixes: list[str] = []
    for index in range(len(clips) - 1):
        pair = _pair(clips, facts, index)
        clip = clips[index]
        if pair is None or pair[0].source_id != pair[1].source_id:
            continue
        gap = clips[index + 1].source_in_ms - clip.source_out_ms
        if not 0 <= gap < CONTINUOUS_GAP_MS:
            continue
        if clip.transition_out in CUT_LIKE and clip.transition_3d is None:
            continue
        if index in keep:
            fixes.append(f"{CONTINUOUS_KEPT}:{_tag(index)}")
            continue
        clips[index] = _as_cut(clip)
        fixes.append(f"{CONTINUOUS}:{_tag(index)}")
    return fixes


def luma_jump_rule(  # noqa: PLR0913
    clips: list["VideoClip"],
    facts: Mapping[str, SceneCutFacts],
    transitions: Collection[str],
    *,
    may_dissolve: bool = False,
    keep: Collection[int] = NO_KEEP,
) -> list[str]:
    """T6: a plain `cut` from a scene to one whose brightness differs by more than `LUMA_JUMP`
    flashes: `luma_jump`, a warning. With `may_dissolve` (`LUMA_JUMP_MAY_DISSOLVE`, off) the cut
    becomes a `dissolve` when `transitions` (the format's) has one, except for a scene the studio
    drew (an animated card: where its dark ground comes from is for the owner to decide) and a
    clip in `keep` (its transition just chosen by a person). A scene without a measured luma is
    skipped. In place."""
    fixes: list[str] = []
    for index in range(len(clips) - 1):
        pair = _pair(clips, facts, index)
        clip = clips[index]
        if pair is None or clip.transition_out != "cut" or clip.transition_3d is not None:
            continue
        out, into = pair[0].luma_out, pair[1].luma_in
        if out is None or into is None or abs(out - into) <= LUMA_JUMP:
            continue
        if (
            may_dissolve
            and "dissolve" in transitions
            and index not in keep
            and not (pair[0].animated or pair[1].animated)
        ):
            clips[index] = clip.model_copy(update={"transition_out": "dissolve"})
            fixes.append(f"{LUMA_DISSOLVE}:{_tag(index)}")
        else:
            fixes.append(f"{LUMA_WARN}:{_tag(index)}")
    return fixes


def jump_cut_warnings(
    clips: Sequence["VideoClip"], facts: Mapping[str, SceneCutFacts]
) -> list[str]:
    """T6: two neighbouring clips of the same source whose windows are less than
    `JUMP_CUT_GAP_MS` apart (or overlap), but that are not one shot going on (`continuous_cuts`),
    look alike: a jump cut. Not when both sizes are known and differ (`shot_size`)."""
    fixes: list[str] = []
    for index in range(len(clips) - 1):
        pair = _pair(clips, facts, index)
        if pair is None or pair[0].source_id != pair[1].source_id:
            continue
        first, second = clips[index], clips[index + 1]
        forward = second.source_in_ms - first.source_out_ms
        if forward >= 0:
            gap = forward
            if gap < CONTINUOUS_GAP_MS:
                continue  # the shot goes on
        else:
            gap = max(0, first.source_in_ms - second.source_out_ms)  # B first, or a repeat
        sizes = {pair[0].shot_size, pair[1].shot_size}
        if gap < JUMP_CUT_GAP_MS and not (None not in sizes and len(sizes) == 2):
            fixes.append(f"{JUMP_CUT}:{_tag(index)}")
    return fixes


# ---------------------------------------------------------------------------- 3: T5
class _Footage:
    """A scene's footage as `transition_joins` reads it: readable up to `readable_until_ms`."""

    def __init__(self, readable_until_ms: int | None) -> None:
        self.readable_until_ms = readable_until_ms


def _joins(
    clips: Sequence["VideoClip"],
    footage: Mapping[str, _Footage],
    dissolve_ms: int,
    fps: int,
    long_dissolve_ms: int,
) -> list[TransitionJoin]:
    """How the render joins each clip to the next one: the 3D transitions that do not fit are
    dropped for the clip's own (the loop of `filtergraph.plan_threejs_sites`)."""
    wanted = {
        index: THREEJS_TRANSITIONS[clip.transition_3d]
        for index, clip in enumerate(clips[:-1])
        if clip.transition_3d is not None
        and clip.transition_3d in THREEJS_TRANSITIONS
        and clip.layout == "single"
        and clips[index + 1].layout == "single"
    }
    while True:
        joins = transition_joins(clips, dissolve_ms, footage, fps, wanted or None, long_dissolve_ms)
        failed = [i for i in wanted if joins[i].custom is not wanted[i]]
        if not failed:
            return joins
        for i in failed:
            del wanted[i]


def _short_of(planned: TransitionJoin, drawn: TransitionJoin) -> bool:
    """The join is drawn with less than was planned (shorter, or as another kind)."""
    return drawn.overlap_ms < planned.overlap_ms or (
        planned.custom is not None and drawn.custom is not planned.custom
    )


def planned_overlaps(
    clips: Sequence["VideoClip"],
    dissolve_ms: int,
    fps: int,
    long_dissolve_ms: int = DEFAULT_LONG_DISSOLVE_MS,
) -> list[int]:
    """What each clip's transition would read after its `source_out` (the planned overlap, the
    footage taken as unknown); 0 for a cut and for the last clip."""
    footage = {c.scene_id: _Footage(None) for c in clips}
    return [join.overlap_ms for join in _joins(clips, footage, dissolve_ms, fps, long_dissolve_ms)]


def fit_transition_footage(
    clips: list["VideoClip"],
    facts: Mapping[str, SceneCutFacts],
    dissolve_ms: int,
    fps: int,
    keep: Collection[int] = NO_KEEP,
    long_dissolve_ms: int = DEFAULT_LONG_DISSOLVE_MS,
) -> list[str]:
    """T5: each transition has the footage it overlaps. Left to right: where the outgoing clip's
    scene has less footage after `source_out` than the planned overlap, its window is slid earlier
    by what is missing (as far as the scene allows, `transition_footage_slid`); if the join is
    still a hard cut that the plan did not mean, the timeline says it
    (`transition_out` = cut, `transition_no_footage`); a clip in `keep` (its transition just chosen
    by a person) keeps its transition and only `transition_no_footage_kept` says what the render
    will draw. A join drawn shorter but not as a cut is left to the render (which shortens it). In
    place."""
    fixes: list[str] = []
    planned = _joins(
        clips, {c.scene_id: _Footage(None) for c in clips}, dissolve_ms, fps, long_dissolve_ms
    )

    def drawn_joins() -> list[TransitionJoin]:
        known = {
            c.scene_id: _Footage(facts[c.scene_id].slide_bounds()[1])
            if c.scene_id in facts
            else _Footage(None)
            for c in clips
        }
        return _joins(clips, known, dissolve_ms, fps, long_dissolve_ms)

    for index in range(len(clips) - 1):
        clip, scene = clips[index], facts.get(clips[index].scene_id)
        if scene is None or planned[index].overlap_ms == 0:
            continue
        drawn = drawn_joins()[index]
        if not _short_of(planned[index], drawn):
            continue
        low, high = scene.slide_bounds()  # the overlap is read inside the guard too
        shortfall = planned[index].overlap_ms - max(0, high - clip.source_out_ms)
        shift = min(shortfall, max(0, clip.source_in_ms - low))
        if shift > 0:
            clip = _moved(clip, clip.source_in_ms - shift, clip.source_out_ms - shift)
            clips[index] = clip
            fixes.append(f"{FOOTAGE_SLID}:{_tag(index)}")
            drawn = drawn_joins()[index]
        if _short_of(planned[index], drawn) and drawn.overlap_ms == 0:
            if index in keep:
                fixes.append(f"{NO_FOOTAGE_KEPT}:{_tag(index)}")
                continue
            clips[index] = _as_cut(clip)
            fixes.append(f"{NO_FOOTAGE}:{_tag(index)}")
            planned = _joins(
                clips,
                {c.scene_id: _Footage(None) for c in clips},
                dissolve_ms,
                fps,
                long_dissolve_ms,
            )  # the next join's room counted the 3D lead-in of this one
    return fixes


# ---------------------------------------------------------------------------- all of it
def fix_cuts(
    clips: Sequence["VideoClip"],
    facts: Mapping[str, SceneCutFacts],
    *,
    transitions: Collection[str],
    dissolve_ms: int,
    fps: int,
    keep_transitions: Collection[int] = NO_KEEP,
    snapper: CutSnapper | None = None,
    trim: TrimRules | None = None,
    long_dissolve_ms: int = DEFAULT_LONG_DISSOLVE_MS,
) -> tuple[list["VideoClip"], list[str]]:
    """`clips` with the cut fixes applied (the module's rules, in their order) and the fix codes.
    `keep_transitions`: the clips whose transition a person just chose (the editor): windows are
    still slid for them, their transition is never changed, and they are never trimmed. `trim`: the
    rules for the clips the dark slide may shorten (`slide_out_of_dark`)."""
    fixed = list(clips)
    fixes: list[str] = []
    overlaps = planned_overlaps(fixed, dissolve_ms, fps, long_dissolve_ms)
    if snapper is not None:  # before the dark slide: a dark edge wins over a snap
        fixes += snap_cuts(fixed, facts, snapper, overlaps, keep_transitions)
    fixes += slide_out_of_dark(
        fixed, facts, overlaps, trim, keep_transitions, profile=snapper is not None
    )
    fixes += guard_cuts(fixed, facts, overlaps, trim, keep_transitions)
    fixes += continuous_cuts(fixed, facts, keep_transitions)
    fixes += luma_jump_rule(
        fixed,
        facts,
        transitions,
        may_dissolve=LUMA_JUMP_MAY_DISSOLVE,
        keep=keep_transitions,
    )
    fixes += fit_transition_footage(
        fixed, facts, dissolve_ms, fps, keep_transitions, long_dissolve_ms
    )
    fixes += jump_cut_warnings(fixed, facts)
    if snapper is not None:  # the cut profile is in use: tell what no slide could mend
        fixes += mid_action_warnings(fixed, facts, keep_transitions)
    return fixed, fixes


def is_cut_warning(code: str) -> bool:
    """A cut-fix code that tells staff something to look at (not only what the rule did)."""
    return code.partition(":")[0] in WARNING_CODES


# ---------------------------------------------------------------------------- shorter clips
def time_map(before: Sequence["VideoClip"], after: Sequence["VideoClip"]) -> Callable[[int], int]:
    """Where a moment of the timeline of `before` is in the timeline of `after`, whose clips are
    the same ones, some SHORTER: a clip that lost `d` ms lost them at its tail, so what comes
    after moves `d` up, and a moment inside the cut part goes to where the cut begins."""
    cuts: list[tuple[int, int]] = []
    at = 0
    for old, new in zip(before, after, strict=True):
        at += old.duration_ms
        lost = max(0, old.duration_ms - new.duration_ms)
        if lost:
            cuts.append((at - lost, lost))

    def moved(ms: int) -> int:
        return ms - sum(min(max(ms - begin, 0), lost) for begin, lost in cuts)

    return moved


def shifted_texts(
    texts: Sequence["TextOverlay"], moved: Callable[[int], int]
) -> list["TextOverlay"] | None:
    """`texts` on the new timeline; None when one would be left with no time (a text is never
    dropped here: annotations and fix codes refer to its index). The opening hook keeps 0."""
    found: list[TextOverlay] = []
    for text in texts:
        start = 0 if text.start_ms == 0 else moved(text.start_ms)
        end = moved(text.end_ms)
        if end <= start:
            return None
        found.append(text.model_copy(update={"start_ms": start, "end_ms": end}))
    return found


def _voiceover_ok(timeline: "Timeline", moved: Callable[[int], int], total: int) -> bool:
    from vian_studio.planning.schemas import MAX_VOICEOVER_SHARE

    voice = timeline.tracks.audio.voiceover
    if not voice.enabled or voice.start_ms is None:
        return True
    limit = int(
        min(timeline.target_duration_ms - (timeline.duration_ms - total), total)
        * MAX_VOICEOVER_SHARE
    )
    return moved(voice.start_ms) + voice.max_duration_ms <= total and voice.max_duration_ms <= limit


def _can_be_shorter(clip: "VideoClip", fmt: "VideoFormat") -> bool:
    """A clip of one picture whose effects still fit in its new length."""
    from vian_studio.planning.effects import STEAM_MIN_CLIP_MS, glass_tag_min_clip_ms

    if clip.layout != "single" or clip.panels or clip.annotations:
        return False
    if clip.steam and clip.duration_ms < STEAM_MIN_CLIP_MS:
        return False
    return not (
        clip.glass_tag and clip.duration_ms < glass_tag_min_clip_ms(clip, has_numeral=fmt.numerals)
    )


def trim_rules(
    clips: Sequence["VideoClip"],
    texts: Sequence["TextOverlay"],
    timeline: "Timeline",
    fmt: "VideoFormat",
) -> TrimRules:
    """The rules for shortening clips of `clips` (the video as it stands, with `texts`): a clip
    may not go under the format's shortest shot or lose the effects that need its length
    (`_can_be_shorter`), the video may not go under the format's shortest length (if it was not
    under it already), every text must keep some time and the voice-over its place and its 30 %.
    Everything after a shorter clip moves up (`shortened_timeline`)."""
    before = list(clips)
    old_total = sum(c.duration_ms for c in before)
    from vian_studio.planning.schemas import MIN_TARGET_DURATION_MS

    floor = max(fmt.duration_ms[0], MIN_TARGET_DURATION_MS)

    def allows(candidate: Sequence["VideoClip"]) -> bool:
        total = sum(c.duration_ms for c in candidate)
        if old_total >= floor > total:
            return False
        if any(
            new.duration_ms < old.duration_ms and not _can_be_shorter(new, fmt)
            for old, new in zip(before, candidate, strict=True)
        ):
            return False
        moved = time_map(before, candidate)
        return shifted_texts(texts, moved) is not None and _voiceover_ok(timeline, moved, total)

    return TrimRules(fmt.shot_ms[0], allows)


@dataclass(frozen=True)
class Shortened:
    """The timeline after clips were shortened: every track on the new clock."""

    clips: list["VideoClip"]
    texts: list["TextOverlay"]
    audio: "AudioPlan"
    target_duration_ms: int
    total_ms: int


def shortened_timeline(
    before: Sequence["VideoClip"],
    after: Sequence["VideoClip"],
    texts: Sequence["TextOverlay"],
    timeline: "Timeline",
) -> Shortened | None:
    """`after` (clips of `before`, some shorter) with the clip starts, the texts, the voice-over
    start and `target_duration_ms` moved up by what was cut; None when nothing is shorter. The
    end card follows the script and moves with it. Beats: `retimed_beats`."""
    total = sum(c.duration_ms for c in after)
    old_total = sum(c.duration_ms for c in before)
    if total == old_total:
        return None
    moved = time_map(before, after)
    new_texts = shifted_texts(texts, moved)
    if new_texts is None:
        raise ValueError("a text has no time left")  # `trim_rules` allows no such trim
    clips: list[VideoClip] = []
    at = 0
    for clip in after:
        clips.append(clip.model_copy(update={"timeline_in_ms": at}))
        at += clip.duration_ms
    audio = timeline.tracks.audio
    voice = audio.voiceover
    if voice.enabled and voice.start_ms is not None:
        audio = audio.model_copy(
            update={"voiceover": voice.model_copy(update={"start_ms": moved(voice.start_ms)})}
        )
    target = timeline.target_duration_ms - (old_total - total)
    return Shortened(clips, new_texts, audio, target, total)


def retimed_beats(beats: Sequence["Beat"], before: "Timeline", after: "Timeline") -> list["Beat"]:
    """`beats` on the clock of `after`, whose clips are those of `before` with some shorter."""
    moved = time_map(before.tracks.video, after.tracks.video)
    return [
        beat.model_copy(update={"start_ms": moved(beat.start_ms), "end_ms": moved(beat.end_ms)})
        for beat in beats
    ]


# ---------------------------------------------------------------------------- the library
def _luma(scores: Mapping[str, object] | None) -> float | None:
    """The scene's mean luma (0-255) from its stored brightness (0-1), None when unknown."""
    value = (scores or {}).get("brightness")
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value) * 255.0


def _profile_facts(
    profile: Mapping[str, Any] | None,
) -> tuple[tuple[tuple[int, int, str], ...], tuple[int, ...], int]:
    """`(segments, peaks_ms, analysed_ms)` of a scene's cut profile of the current version; empty
    when it has none, one of another version, or a malformed one."""
    if not isinstance(profile, Mapping) or profile.get("version") != CUT_PROFILE_VERSION:
        return (), (), 0
    try:
        segments = tuple((int(a), int(b), str(kind)) for a, b, kind in profile["segments"])
        peaks = tuple(int(p) for p in profile["peaks_ms"])
        return segments, peaks, int(profile["analysed_ms"])
    except (KeyError, TypeError, ValueError):
        return (), (), 0


def scene_cut_facts(scene: Scene, source: SourceVideo) -> SceneCutFacts:
    """The facts of one library scene and its source (the scene's mean brightness stands in for
    its edge luma until the cut profile measures it)."""
    dark = edge_dark_bounds(source)
    luma = _luma(scene.quality_scores)
    segments, peaks, analysed = _profile_facts(scene.cut_profile)
    return SceneCutFacts(
        source_id=str(source.id),
        start_ms=scene.start_ms,
        end_ms=scene.end_ms,
        file_end_ms=source.duration_ms,
        head_dark_ms=0 if dark is None else max(dark.head_hard_ms, dark.head_soft_ms),
        tail_dark_ms=0 if dark is None else max(dark.tail_hard_ms, dark.tail_soft_ms),
        animated=source.origin == SourceOrigin.ANIMATED.value,
        luma_in=luma,
        luma_out=luma,
        segments=segments,
        peaks_ms=peaks,
        analysed_ms=analysed,
    )


def load_scene_cut_facts(session: Session, scene_ids: Sequence[str]) -> dict[str, SceneCutFacts]:
    """The facts of the library scenes among `scene_ids` (keyed as given); an id that is not a
    scene of the library is left out. The scene's mean brightness stands in for its edge luma
    until the cut profile measures it."""
    keys: dict[uuid.UUID, str] = {}
    for raw in scene_ids:
        try:
            keys[uuid.UUID(str(raw))] = str(raw)
        except ValueError:
            continue
    if not keys:
        return {}
    rows = session.execute(
        select(Scene, SourceVideo)
        .join(SourceVideo, SourceVideo.id == Scene.source_video_id)
        .where(Scene.id.in_(list(keys)))
    )
    found: dict[str, SceneCutFacts] = {}
    for scene, source in rows:
        found[keys[scene.id]] = scene_cut_facts(scene, source)
    return found
