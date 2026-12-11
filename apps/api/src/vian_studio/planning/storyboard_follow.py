"""The timeline follows the approved storyboard (phase B, S5): which scenes of the board the
script must keep, and a SOFT check of the script's answer against the board.

The check never rejects anything. A difference is written down as a code (`validation_report
["plan_deviations"]`); the model was told to explain every difference in `editor_notes`, so a
difference with no note at all becomes one warning for staff (`unexplained_warning`).
"""

import re
from collections.abc import Mapping, Sequence
from typing import Any

from vian_studio.planning.schemas import StoryboardDraft, Timeline

# A clip may be this much longer or shorter than its shot before it counts as another length: the
# source scene often cannot give the exact length and the editor trims to the target duration.
PLAN_DURATION_TOLERANCE_MS = 500

PLAN_WARNING_CODE = "plan_deviation"
PLAN_WARNING = (
    PLAN_WARNING_CODE
    + ": Kịch bản khác bảng phân cảnh đã duyệt ở {n} chỗ mà chưa ghi lý do. Xem lại trước khi dựng."
)


def board_scene_ids(board: StoryboardDraft) -> list[str]:
    """The library scenes of the board in shot order (a shot waiting for a scene has none)."""
    return [shot.scene_id for shot in board.shots if shot.scene_id is not None]


def _fold(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip().casefold()


def _texts(timeline: Timeline) -> list[str]:
    """Every text staff see on the video: the text overlays and the dish labels."""
    found = [overlay.text for overlay in timeline.tracks.text]
    found += [label for _, label in timeline.labels()]
    return [_fold(text) for text in found if text]


def plan_deviations(
    board: StoryboardDraft,
    timeline: Timeline,
    *,
    animated_mins: Mapping[str, int] | None = None,
) -> list[str]:
    """What the timeline did differently from the board, as codes in a stable order: `scene_dropped
    :shot_i`, `scene_added:<scene id>`, `scene_order`, then per shot `transition_changed`,
    `effect_changed`, `look_changed`, `duration_changed` and `text_changed` (`:shot_i`). A value
    the shot leaves empty is not compared; the last shot's transition is not compared (nothing
    follows it); a dropped scene is reported once, not again for its text or length."""
    clips = {clip.scene_id: clip for clip in timeline.tracks.video}
    shown = set(timeline.scene_ids)
    library = [(index, shot) for index, shot in enumerate(board.shots) if shot.scene_id is not None]
    wanted = {shot.scene_id for _, shot in library}
    found: list[str] = []
    for index, shot in library:
        if shot.scene_id not in shown:
            found.append(f"scene_dropped:shot_{index}")
    found += [f"scene_added:{scene_id}" for scene_id in clips if scene_id not in wanted]
    expected = [shot.scene_id for _, shot in library if shot.scene_id in clips]
    if expected != [scene_id for scene_id in clips if scene_id in wanted]:
        found.append("scene_order")
    texts = _texts(timeline)
    last = len(board.shots) - 1
    for index, shot in library:
        clip = clips.get(shot.scene_id or "")
        if clip is None:
            continue
        if shot.transition is not None and index != last and clip.transition_out != shot.transition:
            found.append(f"transition_changed:shot_{index}")
        if shot.effect is not None and clip.motion != shot.effect:
            found.append(f"effect_changed:shot_{index}")
        if shot.look is not None and clip.look != shot.look:
            found.append(f"look_changed:shot_{index}")
        expected_ms = shot.duration_ms
        if animated_mins and shot.scene_id is not None and shot.scene_id in animated_mins:
            expected_ms = max(expected_ms, animated_mins[shot.scene_id])
        if abs(clip.duration_ms - expected_ms) > PLAN_DURATION_TOLERANCE_MS:
            found.append(f"duration_changed:shot_{index}")
        wanted_text = _fold(shot.on_screen_text) if shot.on_screen_text else ""
        if wanted_text and not any(wanted_text in text or text in wanted_text for text in texts):
            found.append(f"text_changed:shot_{index}")
    return found


def unexplained_warning(deviations: Sequence[str], editor_notes: Sequence[Any]) -> str | None:
    """One warning when the script differs from the board and `editor_notes` says nothing."""
    if not deviations or any(str(note).strip() for note in editor_notes):
        return None
    return PLAN_WARNING.format(n=len(deviations))


def follow_report(
    board: StoryboardDraft,
    timeline: Timeline,
    *,
    animated_mins: Mapping[str, int] | None = None,
) -> dict[str, Any]:
    """The keys a followed board adds to `validation_report`: `plan_deviations` (always, even
    empty: the check ran) and `plan_warnings` (only when a difference is unexplained)."""
    deviations = plan_deviations(board, timeline, animated_mins=animated_mins)
    warning = unexplained_warning(deviations, timeline.editor_notes)
    return {"plan_deviations": deviations, **({"plan_warnings": [warning]} if warning else {})}
