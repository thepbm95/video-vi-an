"""Bookkeeping that code computes so the planner does not have to write it.

The planner's answer is a `TimelineDraft` (beats + timeline). Some of its fields follow from
others: clip start times are running totals, `target_duration_ms` is the total, a beat's times
and scene ids are those of the clips it covers, `concept_id`/`pillar` are the request's. A model
writes these wrongly about half the time, so `fill_derived` computes them BEFORE validation.

It accepts two shapes of beat and turns both into the stored one:
- the full form (`start_ms`, `end_ms`, `scene_ids` on every beat): left as the model wrote it;
- the compact form (`role`, `clips`, `description`): `clips` is how many consecutive clips of
  `tracks.video` the beat covers, from the first clip not yet used.

It never raises and never adds a reason to reject an answer: every ambiguity is resolved by a
fixed rule and recorded as a short English note (reused in the repair prompt).
"""

import copy
from typing import Any, TypeGuard

from vian_studio.planning.schemas import (
    DURATION_TOLERANCE_MS,
    MAX_VIDEO_CLIPS,
    PlanningContext,
    TimelineDraft,
    json_schema_for,
)

# Fields the planner no longer writes (`json_schema_extra={"derived": True}` on the models),
# named "Model.field": the same names `start_ms`/`end_ms` also exist on text overlays.
DERIVED_FIELDS: frozenset[str] = frozenset(
    {
        "Timeline.schema_version",
        "Timeline.concept_id",
        "Timeline.pillar",
        "Timeline.target_duration_ms",
        "VideoClip.timeline_in_ms",
        "VideoClip.crop_mode",
        "Beat.start_ms",
        "Beat.end_ms",
        "Beat.scene_ids",
    }
)

_SCHEMA_VERSION = "1.0"
_CROP_MODES = frozenset({"smart_9_16", "center_9_16"})
_DEFAULT_CROP_MODE = "smart_9_16"


CLIPS_DESCRIPTION = (
    "number of consecutive clips of tracks.video in this beat, from the first unused clip; "
    "the counts of all beats add up to the number of clips"
)


def timeline_answer_schema() -> dict[str, Any]:
    """The schema of the compact answer the planner writes: `TimelineDraft` without the derived
    fields, and a beat is `role`, `clips` (a count) and `description`."""
    schema = json_schema_for(TimelineDraft, hide_derived=True)
    beat = schema["properties"]["beats"]["items"]
    shown = beat["properties"]
    beat["properties"] = {
        "role": shown["role"],
        "clips": {
            "type": "integer",
            "minimum": 1,
            "maximum": MAX_VIDEO_CLIPS,
            "description": CLIPS_DESCRIPTION,
        },
        "description": shown["description"],
    }
    beat["required"] = ["role", "clips", "description"]
    return schema


def _real_int(value: Any) -> TypeGuard[int]:
    return isinstance(value, int) and not isinstance(value, bool)


def _clip_count(value: Any) -> int | None:
    """A usable beat clip count (an int, an integral float or a digit string, at least 1)."""
    count: int | None = None
    if _real_int(value):
        count = value
    elif isinstance(value, float) and value.is_integer():
        count = int(value)
    elif isinstance(value, str) and value.strip().isascii() and value.strip().isdigit():
        count = int(value.strip())
    if count is None or count < 1:
        return None
    return count


def _duration(first: Any, last: Any) -> int:
    """A clip's length; 0 when the bounds are unreadable (Pydantic then reports the clip)."""
    if _real_int(first) and _real_int(last) and last > first:
        return last - first
    return 0


def _role(beat: dict[str, Any]) -> str:
    role = beat.get("role")
    return role if isinstance(role, str) else "?"


def fill_derived(data: Any, ctx: PlanningContext) -> tuple[Any, list[str]]:
    """Expand the planner's answer into the stored shape; returns (copy, notes). Never raises."""
    result = copy.deepcopy(data)
    notes: list[str] = []
    try:
        _fill(result, ctx, notes)
    except Exception:  # healing must never be the reason an answer is lost
        return copy.deepcopy(data), []
    return result, notes


def _fill(data: Any, ctx: PlanningContext, notes: list[str]) -> None:
    if not isinstance(data, dict):
        return
    timeline = data.get("timeline")
    tracks = timeline.get("tracks") if isinstance(timeline, dict) else None
    video = tracks.get("video") if isinstance(tracks, dict) else None
    if not isinstance(timeline, dict) or not isinstance(video, list) or not video:
        return
    starts, ends, ids, total = _fill_clips(video, notes)
    _fill_top_level(timeline, ctx, total, notes)
    _fill_beats(data, starts, ends, ids, notes)


def _fill_clips(video: list[Any], notes: list[str]) -> tuple[list[int], list[int], list[str], int]:
    """Set each clip's start (running total) and crop mode; the starts, ends and ids, total."""
    starts: list[int] = []
    ends: list[int] = []
    ids: list[str] = []
    at = 0
    for index, clip in enumerate(video):
        starts.append(at)
        if not isinstance(clip, dict):
            ends.append(at)
            ids.append("")
            continue
        if "timeline_in_ms" in clip and clip["timeline_in_ms"] != at:
            notes.append(f"timeline_in_ms of clip {index} was recomputed")
        clip["timeline_in_ms"] = at
        if clip.get("crop_mode") not in _CROP_MODES:
            if "crop_mode" in clip:
                notes.append(f"crop_mode of clip {index} was reset to {_DEFAULT_CROP_MODE}")
            clip["crop_mode"] = _DEFAULT_CROP_MODE
        first, last = clip.get("source_in_ms"), clip.get("source_out_ms")
        duration = _duration(first, last)
        at += duration
        ends.append(at)
        scene_id = clip.get("scene_id")
        ids.append(scene_id if isinstance(scene_id, str) else "")
    return starts, ends, ids, at


def _fill_top_level(
    timeline: dict[str, Any], ctx: PlanningContext, total: int, notes: list[str]
) -> None:
    def put(key: str, value: Any) -> None:
        if key in timeline and timeline[key] != value:
            notes.append(f"{key} was set to {value!r}")
        timeline[key] = value

    put("schema_version", _SCHEMA_VERSION)
    put("pillar", ctx.pillar)
    if ctx.concept_id is not None:
        put("concept_id", ctx.concept_id)
    target = timeline.get("target_duration_ms")
    if _real_int(target) and abs(target - total) <= DURATION_TOLERANCE_MS:
        return
    if "target_duration_ms" in timeline:
        notes.append(f"target_duration_ms was recomputed as the sum of the clips ({total} ms)")
    timeline["target_duration_ms"] = total


def _fill_beats(
    data: dict[str, Any], starts: list[int], ends: list[int], ids: list[str], notes: list[str]
) -> None:
    beats = data.get("beats")
    if not isinstance(beats, list) or not beats or not all(isinstance(b, dict) for b in beats):
        return
    if not any("clips" in b for b in beats) and all(
        isinstance(b.get("scene_ids"), list) for b in beats
    ):
        return  # the full form: validated as written
    clip_total = len(ids)
    counts = _beat_counts(beats, ids, notes)
    if len(beats) > clip_total:  # R2
        dropped = len(beats) - clip_total
        notes.append(f"{dropped} trailing beats dropped: more beats than clips")
        del beats[clip_total:]
        del counts[clip_total:]
    _balance(beats, counts, clip_total, notes)  # R3
    first = 0
    for beat, count in zip(beats, counts, strict=True):  # R4, R5
        last = first + count - 1
        beat.pop("clips", None)
        beat["start_ms"] = starts[first]
        beat["end_ms"] = ends[last]
        beat["scene_ids"] = ids[first : last + 1]
        first = last + 1


def _beat_counts(beats: list[dict[str, Any]], ids: list[str], notes: list[str]) -> list[int]:
    """R1: the count each beat asked for; an unusable one is counted from its ids, else 1."""
    counts: list[int] = []
    for index, beat in enumerate(beats):
        count = _clip_count(beat.get("clips"))
        if count is None:
            listed = beat.get("scene_ids")
            count = 1
            if isinstance(listed, list):
                count = max(1, sum(1 for item in listed if item in ids))
            notes.append(f"beat {index} ({_role(beat)}) had no usable clips; counted as {count}")
        counts.append(count)
    return counts


def _balance(
    beats: list[dict[str, Any]], counts: list[int], clip_total: int, notes: list[str]
) -> None:
    """R3: make the counts add up to the number of clips by adjusting the largest beat(s)."""
    asked = sum(counts)
    delta = clip_total - asked
    if delta == 0:
        return
    head = f"beat clips added up to {asked} but tracks.video has {clip_total} clips; beat "
    if delta > 0:
        index = counts.index(max(counts))
        counts[index] += delta
        notes.append(f"{head}'{_role(beats[index])}' ({index}) adjusted by +{delta}")
        return
    excess = -delta
    while excess > 0:
        index = counts.index(max(counts))  # the largest beat, ties to the earliest
        take = min(excess, counts[index] - 1)
        if take <= 0:  # unreachable: there are never more beats than clips here
            return
        counts[index] -= take
        excess -= take
        notes.append(f"{head}'{_role(beats[index])}' ({index}) adjusted by -{take}")
