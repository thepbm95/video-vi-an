"""When a text may come up and when it must be gone, against the scene changes around it
(phase B, K2fix-textedge). A house rule that runs LAST in `effects.apply_house_rules`, after the
rules that lengthen a text, and by code only (no AI call).

Two faults Neon saw on the real renders:
1. The text of the next scene came up half-faded WHILE the scene change was still running (an
   xfade, a soft join or a 3D transition). A text that starts inside a change moves to
   `TEXT_AFTER_MARGIN_MS` after the change has ended (`text_after_transition`). The length of the
   change is the renderer's own (`filtergraph.transition_joins`, the footage left unknown so the
   PLANNED overlap, never shorter than what is drawn; for a 3D transition also the frame its
   picture covers half the frame, `threejs.graph.swap_frame`, when that is later).
2. A last text, stretched by the "short text" rule, ran over the cut into an animated or card
   scene. A text that crosses the cut into one ends `CUT_MARGIN_MS` before it
   (`text_before_cut`). Into an ordinary scene a text may stay at most half the next join's
   overlap past the cut (the same code).

A text must keep the time it takes to read (`min(reading_ms, what it had)`): the end is pulled
later (inside the limits above, the video and the next text in the same place) before the start
moves; when that is not enough the old start stays and a code ending in `_kept` says so. A text a
person made or touched (`origin == "user"`) is never moved, only warned about with the same `_kept`
codes. Every code is `<name>:overlay_<N>`. A timeline that none of this touches comes back as it
was.
"""

import uuid
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from vian_studio.config import Settings
from vian_studio.domain.enums import SourceOrigin
from vian_studio.models import Scene, SourceVideo
from vian_studio.planning.cut_fix import WARNING_CODES as CUT_WARNING_CODES
from vian_studio.planning.effects import reading_ms
from vian_studio.rendering.filtergraph import THREEJS_TRANSITIONS, ReadAsset, transition_joins
from vian_studio.rendering.threejs.graph import Site, frames_at, swap_frame

if TYPE_CHECKING:
    from vian_studio.planning.formats import VideoFormat
    from vian_studio.planning.schemas import TextOverlay, Timeline, VideoClip

TEXT_AFTER_MARGIN_MS = 100  # a text comes up this long after a scene change has ended
TEXT_GAP_MS = TEXT_AFTER_MARGIN_MS  # two texts on screen leave at least this gap between them
CUT_MARGIN_MS = 250  # a text is gone this long before a cut into an animated or card scene
MIN_SHOWN_MS = 1000  # the least a text is left on screen when a hard cut ends it before it is read
CUT_SHORT = "text_cut_short"  # a text ended before the cut though that is less than it needs
AFTER_TRANSITION = "text_after_transition"
BEFORE_CUT = "text_before_cut"
OVERLAP_TRIMMED = "text_overlap_trimmed"  # the planner's own code for the same fix
OVERLAP_MOVED = "text_overlap_moved"
OVERLAP = "text_overlap"
# the codes this module owns in a video's `house_fixes` (a later edit replaces them)
TIMING_CODES = (AFTER_TRANSITION, BEFORE_CUT, CUT_SHORT, OVERLAP_TRIMMED, OVERLAP_MOVED, OVERLAP)
KEPT = "_kept"  # added to a code: the rule wanted to act and could not (a warning, no change)
# What a run without settings uses: the studio's own defaults (config.Settings)
DEFAULT_DISSOLVE_MS: int = Settings.model_fields["render_dissolve_ms"].default
DEFAULT_LONG_DISSOLVE_MS: int = Settings.model_fields["render_long_dissolve_ms"].default
DEFAULT_FPS: int = Settings.model_fields["render_fps"].default


class _Unmeasured:
    """Footage left after a clip is unknown here: the join is the planned one."""

    readable_until_ms: int | None = None


@dataclass(frozen=True)
class _Join:
    """The scene change into clip `index + 1`: the next clip starts at `at`; the change shows
    from `lo` (a 3D lead-in begins before `at`) and a text may come up from `hi`."""

    index: int
    at: int
    lo: int
    hi: int
    overlap: int


def animated_scene_ids(session: Session, scene_ids: Iterable[str]) -> frozenset[str]:
    """The ids (as given) among `scene_ids` of scenes cut from an animated clip (a name card
    the studio drew, `source_videos.origin = "animated"`). An id that is not a scene of the
    library is left out."""
    keys: dict[uuid.UUID, str] = {}
    for raw in scene_ids:
        try:
            keys[uuid.UUID(str(raw))] = str(raw)
        except ValueError:
            continue
    if not keys:
        return frozenset()
    rows = session.execute(
        select(Scene.id)
        .join(SourceVideo, SourceVideo.id == Scene.source_video_id)
        .where(Scene.id.in_(list(keys)), SourceVideo.origin == SourceOrigin.ANIMATED.value)
    )
    return frozenset(keys[scene_id] for (scene_id,) in rows)


def scene_joins(
    clips: Sequence["VideoClip"],
    dissolve_ms: int = DEFAULT_DISSOLVE_MS,
    fps: int = DEFAULT_FPS,
    long_dissolve_ms: int = DEFAULT_LONG_DISSOLVE_MS,
) -> list[_Join]:
    """The scene change after every clip but the last, as the renderer draws it. A 3D transition
    that has no room (or a clip that is not a one-picture one) is left out and the clip's own
    `transition_out` is drawn, the same loop as `filtergraph.plan_threejs_sites`."""
    unknown: dict[str, ReadAsset] = {clip.scene_id: _Unmeasured() for clip in clips}
    wanted = {
        index: THREEJS_TRANSITIONS[clip.transition_3d]
        for index, clip in enumerate(clips[:-1])
        if clip.transition_3d is not None
        and clip.transition_3d in THREEJS_TRANSITIONS
        and clip.layout == "single"
        and clips[index + 1].layout == "single"
    }
    while True:
        joins = transition_joins(clips, dissolve_ms, unknown, fps, wanted or None, long_dissolve_ms)
        failed = [i for i in wanted if joins[i].custom is not wanted[i]]
        if not failed:
            break
        for i in failed:
            del wanted[i]
    starts = [0]
    for clip in clips:
        starts.append(starts[-1] + clip.duration_ms)
    found: list[_Join] = []
    for index, join in enumerate(joins[:-1]):
        at = starts[index + 1]
        lo, hi = at, at + join.overlap_ms
        if index in wanted:  # a 3D transition: from its lead-in until its picture covers the text
            effect = clips[index].transition_3d or ""
            site = Site(
                "transition",
                effect,
                index,
                0,
                join.lead + join.frames + join.settle,
                lead=join.lead,
                overlap=join.frames,
                settle=join.settle,
            )
            first = frames_at(at, fps) - join.lead
            swap_ms = -(-(first + swap_frame(site, fps)) * 1000 // fps)
            lo, hi = first * 1000 // fps, max(hi, swap_ms)
        found.append(_Join(index, at, lo, hi, join.overlap_ms))
    return found


def is_warning(code: str) -> bool:
    """A timing code that tells staff something to look at, not only what the rule did: a rule that
    wanted to act and could not (`_kept`), a text cut shorter than its reading time, or a cut
    that needs a look (planning/cut_fix.py)."""
    name = code.partition(":")[0]
    return name.endswith(KEPT) or name == CUT_SHORT or name in CUT_WARNING_CODES


def _latest_end(
    cuts: Sequence[tuple[int, int, bool]],
    total: int,
    end_card: bool,
    from_ms: int,
    to_ms: int,
    *,
    hard_only: bool = False,
) -> int | None:
    """The latest end a text up from `from_ms` and down at `to_ms` may have, None: no limit.
    `cuts`: (ms of the cut, overlap of the join, the next scene is animated). A text running over
    a cut into an animated scene (or the end card) ends before it; one ending inside the join into
    an ordinary scene stays at most half its overlap past the cut. `hard_only`: only the first
    kind of cut counts (a text drawn on an animated card or the end card is never wanted)."""
    found: list[int] = []
    for at, overlap, hard in cuts:
        if not from_ms < at < to_ms:
            continue
        if hard:
            found.append(at - CUT_MARGIN_MS)
        elif not hard_only and at + overlap // 2 < to_ms <= at + overlap:
            found.append(at + overlap // 2)
    if end_card and to_ms > total:
        found.append(total - CUT_MARGIN_MS)
    cap = min(found) if found else None
    return cap if cap is not None and cap < to_ms else None


def retime_texts(  # noqa: PLR0913
    clips: Sequence["VideoClip"],
    texts: Sequence["TextOverlay"],
    fmt: "VideoFormat | None",
    *,
    animated_scenes: Collection[str] = frozenset(),
    end_card: bool = False,
    dissolve_ms: int = DEFAULT_DISSOLVE_MS,
    fps: int = DEFAULT_FPS,
    long_dissolve_ms: int = DEFAULT_LONG_DISSOLVE_MS,
) -> tuple[list["TextOverlay"], list[str]]:
    """`texts` with the times fitted to the scene changes of `clips`, and the codes of what
    changed or could not (module docstring). Nothing to do: the same texts and []."""
    result = list(texts)
    fixes: list[str] = []
    joins = scene_joins(clips, dissolve_ms, fps, long_dissolve_ms)
    total = sum(clip.duration_ms for clip in clips)
    ends = [join.at for join in joins[1:]] + [total]  # where the clip after each join ends
    cuts = [
        (join.at, join.overlap, clips[join.index + 1].scene_id in animated_scenes) for join in joins
    ]
    for index, text in enumerate(texts):
        start, end = text.start_ms, text.end_ms
        needed = min(reading_ms(text.text), end - start)  # never more than it had
        # 1. a text that starts inside a scene change comes up when it has ended
        new_start, clip_end = start, total
        for join, end_of_clip in zip(joins, ends, strict=True):
            if join.lo <= new_start < join.hi:  # the text belongs to the clip after this change
                new_start, clip_end = join.hi + TEXT_AFTER_MARGIN_MS, end_of_clip
                break
        if text.origin == "user":  # a person's own text: never moved, only warned about
            if new_start != start:
                fixes.append(f"{AFTER_TRANSITION}{KEPT}:overlay_{index}")
            if _latest_end(cuts, total, end_card, start, end) is not None:
                fixes.append(f"{BEFORE_CUT}{KEPT}:overlay_{index}")
            continue
        changed = False
        if new_start != start:
            later = [
                other.start_ms - TEXT_GAP_MS
                for position, other in enumerate(result)
                if position != index
                and other.start_ms > start  # one that starts between the old and the new start too
            ]
            top = min([total, *later])
            # the CANDIDATE end first: pulled later to keep the reading time, then held by every
            # limit (the video, the next text in the place, the cut ahead)
            candidate = min(max(end, new_start + needed), top)
            cap = _latest_end(cuts, total, end_card, new_start, candidate)
            if cap is not None:
                candidate = min(candidate, cap)
            if new_start < clip_end and candidate > new_start and candidate - new_start >= needed:
                start, end, changed = new_start, candidate, True
                fixes.append(f"{AFTER_TRANSITION}:overlay_{index}")
                if cap is not None and candidate < text.end_ms:
                    fixes.append(f"{BEFORE_CUT}:overlay_{index}")
            else:  # not both: the start AND the end stay as they were
                fixes.append(f"{AFTER_TRANSITION}{KEPT}:overlay_{index}")
        # 2. a text that runs over a cut ends before it
        cap = _latest_end(cuts, total, end_card, start, end)
        if cap is not None:
            hard = _latest_end(cuts, total, end_card, start, end, hard_only=True)
            if cap > start and cap - start >= needed:
                end, changed = cap, True
                fixes.append(f"{BEFORE_CUT}:overlay_{index}")
            elif hard == cap and cap - start >= MIN_SHOWN_MS:
                # a text is never drawn on an animated card (it has its own words) or the end
                # card: gone before the cut even when that is less than it needs, and said so
                end, changed = cap, True
                fixes += [f"{BEFORE_CUT}:overlay_{index}", f"{CUT_SHORT}:overlay_{index}"]
            else:
                fixes.append(f"{BEFORE_CUT}{KEPT}:overlay_{index}")
        if changed:
            result[index] = text.model_copy(update={"start_ms": start, "end_ms": end})
    fixes += _separate(result, total, cuts=cuts, end_card=end_card)
    return result, fixes


def _separate(
    result: list["TextOverlay"],
    total: int,
    *,
    cuts: Sequence[tuple[int, int, bool]] = (),
    end_card: bool = False,
) -> list[str]:
    """No two texts on screen at the same time regardless of position (K4c-3): the earlier text
    must end at least `TEXT_GAP_MS` before the later one starts. The earlier text is trimmed when it
    keeps its reading time (`min(reading_ms, what it had)`); else the later one starts after it
    (its end pulled out to keep its own reading time, inside the video, any cut into an animated
    scene/end card, and the next text); else a `text_overlap_kept` warning (never deleted). A
    person's own text (`origin == "user"`) is never changed."""
    codes: list[str] = []

    def note(code: str) -> None:
        if code not in codes:
            codes.append(code)

    for _ in range(3):  # a fix can meet a third text: look again, a few times
        moved = False
        order = sorted(range(len(result)), key=lambda i: (result[i].start_ms, i))
        for rank, later in enumerate(order):
            for earlier in order[:rank]:
                first, second = result[earlier], result[later]
                if first.end_ms <= second.start_ms - TEXT_GAP_MS:
                    continue
                need_first = min(reading_ms(first.text), first.end_ms - first.start_ms)
                target_end = second.start_ms - TEXT_GAP_MS
                if first.origin != "user" and target_end - first.start_ms >= need_first:
                    result[earlier] = first.model_copy(update={"end_ms": target_end})
                    note(f"{OVERLAP_TRIMMED}:overlay_{earlier}")
                    moved = True
                    continue
                start = first.end_ms + TEXT_GAP_MS
                need_second = min(reading_ms(second.text), second.end_ms - second.start_ms)
                after = [
                    other.start_ms - TEXT_GAP_MS
                    for position, other in enumerate(result)
                    if position != later and other.start_ms > second.start_ms
                ]
                top = min([total, *after])
                end = max(second.end_ms, min(start + need_second, top))
                cap = _latest_end(cuts, total, end_card, start, end)
                if cap is not None:
                    end = min(end, cap)
                if second.origin != "user" and end - start >= need_second and start < end:
                    result[later] = second.model_copy(update={"start_ms": start, "end_ms": end})
                    note(f"{OVERLAP_MOVED}:overlay_{later}")
                    moved = True
        if not moved:
            break
    order = sorted(range(len(result)), key=lambda i: (result[i].start_ms, i))
    for rank, later in enumerate(order):
        for earlier in order[:rank]:
            if result[earlier].end_ms > result[later].start_ms - TEXT_GAP_MS:
                note(f"{OVERLAP}{KEPT}:overlay_{later}")
    return codes


def with_timing_fixes(report: Mapping[str, Any] | None, fixes: Sequence[str]) -> dict[str, Any]:
    """`report` with the text-timing codes of its `house_fixes` replaced by `fixes` (the codes of
    the other house rules stay): what a later reading of the video shows its staff. Nothing left:
    no `house_fixes` key."""
    found = dict(report or {})
    kept = [
        code
        for code in found.get("house_fixes") or []
        if code.partition(":")[0].removesuffix("_kept") not in TIMING_CODES
    ]
    merged = [
        *kept,
        *(c for c in fixes if c.partition(":")[0].removesuffix("_kept") in TIMING_CODES),
    ]
    if merged:
        found["house_fixes"] = merged
    else:
        found.pop("house_fixes", None)
    return found


def apply_text_timing(
    timeline: "Timeline",
    fmt: "VideoFormat | None",
    *,
    animated_scenes: Collection[str] = frozenset(),
    dissolve_ms: int = DEFAULT_DISSOLVE_MS,
    fps: int = DEFAULT_FPS,
    long_dissolve_ms: int = DEFAULT_LONG_DISSOLVE_MS,
) -> tuple["Timeline", list[str]]:
    """`timeline` with its texts fitted to the scene changes (`retime_texts`), and the codes.
    Nothing changes: the same timeline object."""
    texts, fixes = retime_texts(
        timeline.tracks.video,
        timeline.tracks.text,
        fmt,
        animated_scenes=animated_scenes,
        end_card=timeline.end_card is True,
        dissolve_ms=dissolve_ms,
        fps=fps,
        long_dissolve_ms=long_dissolve_ms,
    )
    if texts == list(timeline.tracks.text):
        return timeline, fixes
    tracks = timeline.tracks.model_copy(update={"text": texts})
    return timeline.model_copy(update={"tracks": tracks}), fixes
