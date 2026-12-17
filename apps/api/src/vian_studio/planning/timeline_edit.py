"""Editing a stored script by hand (phase B, task E1): the operations of
`PATCH /timelines/{id}/edit`, applied to the stored JSON before anything is saved.

The route (api/routes/timelines_edit.py) owns the database: it loads the draft, calls
`apply_ops` here, then checks the result with the planning schema, applies the house rules
(planning/effects.py, so the server stays the one place of the editing limits: at most two strong
transitions, a closing cut, ...) and saves the draft, one feedback event per operation and the
audit row in one transaction.

What this module keeps true after every operation:
- clip start times are running totals, `target_duration_ms` is their sum, a new clip gets the
  default crop (`derive` does the same for the planner's answer);
- beats follow the clips: every clip keeps the beat it was in, a new clip joins the beat before it
  (the one after it at the start), and clips of one beat that stay side by side stay one beat;
- text overlays after the edit point move with the end of the video (never past it);
- a dish claim keeps only clips that are still in the video; a dish named for an inserted scene is
  claimed only when the same check as at planning calls it verified (nothing is invented).

Nothing here raises for a rule of the format: those are found by the schema check that follows
and come back as one "edit_invalid" refusal. `EditProblem` is for a request that makes no sense
(an index outside the video, a scene that is not usable).
"""

import copy
import re
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from vian_studio.brand.evidence import EvidenceDecision
from vian_studio.domain.enums import EvidenceStatus
from vian_studio.planning.effects import (
    MAX_STRONG_TRANSITIONS,
    SOFT_TRANSITIONS,
    Look,
    Motion,
    Sticker,
    TextAnimation,
)
from vian_studio.planning.formats import TextPosition, Transition, VideoFormat
from vian_studio.planning.schemas import FOCUS_MOTIONS, MAX_VIDEO_CLIPS, Focus

MAX_OPS = 20
DEFAULT_INSERT_MS = 2_500  # a new clip lasts about this long (kept inside the format's shot range)
MIN_CLIP_MS = 500
MAX_CLAIMS = 10  # Timeline.claims
DEFAULT_CROP_MODE = "smart_9_16"  # what planning/derive.py gives a clip

# What staff read for each transition: the owner's names (dieu-phoi/giai-doan-b/nhan-B.md, section
# C; the web has the same in apps/web/src/lib/labels.ts). `strong` is "not soft"
# (planning/effects.py), the kinds a video keeps at most MAX_STRONG_TRANSITIONS of.
TRANSITION_LABELS: dict[str, str] = {
    "cut": "Cắt thẳng",
    "match_cut": "Cắt nối nhịp",
    "dissolve": "Mờ chồng",
    "fade_black": "Tối dần rồi sáng",
    "blur": "Nhoè rồi rõ",
    "slide": "Trượt ngang",
    "zoom": "Phóng chuyển cảnh",
    "slide_right": "Trượt sang phải",
    "slide_up": "Trượt lên trên",
    "slide_down": "Trượt xuống dưới",
    "wipe_left": "Quét sang trái",
    "wipe_right": "Quét sang phải",
    "circle_open": "Mở vòng tròn",
    "circle_close": "Đóng vòng tròn",
    "fade_white": "Loé trắng chuyển",
    "radial": "Quét xoay tròn",
    "pixelize": "Vỡ hạt chuyển",
    "whip": "Vụt ngang nhoè",
    "zoom_through": "Phóng xuyên cảnh",
    "flash_hit": "Loé sáng ấm",
    "spin": "Xoay tròn cảnh",
    "cube_flip": "Lật khối",
    "light_leak": "Vệt nắng quét",
    "lens_warp": "Phồng rồi bung",
    "split_curtain": "Tách rèm đôi",
}


def is_strong(transition: str) -> bool:
    return transition not in SOFT_TRANSITIONS


# ---------------------------------------------------------------------- request


class _Op(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class SetTransitionOp(_Op):
    """The transition after clip `clip_index` (into the next clip)."""

    op: Literal["set_transition"]
    clip_index: int = Field(ge=0)
    transition: Transition


class SetEffectsOp(_Op):
    """Effects of one clip; a field left out stays as it is."""

    op: Literal["set_effects"]
    clip_index: int = Field(ge=0)
    motion: Motion | None = None
    look: Look | None = None
    sticker: Sticker | None = None
    steam: bool | None = None
    glass_tag: bool | None = None
    focus: Focus | None = None

    @model_validator(mode="after")
    def _something(self) -> "SetEffectsOp":
        if not self.effect_fields():
            raise ValueError("Cần chọn ít nhất một hiệu ứng để đổi.")
        return self

    def effect_fields(self) -> dict[str, Any]:
        """The fields that were given, as stored on the clip."""
        given = {
            "motion": self.motion,
            "look": self.look,
            "sticker": self.sticker,
            "steam": self.steam,
            "glass_tag": self.glass_tag,
        }
        found: dict[str, Any] = {k: v for k, v in given.items() if v is not None}
        if self.focus is not None:
            found["focus"] = self.focus.model_dump()
        return found


class InsertSceneOp(_Op):
    """Put a scene of the library (Kho) in the video at position `index` (0 = first)."""

    op: Literal["insert_scene"]
    scene_id: Annotated[str, Field(min_length=1, max_length=64)]
    index: int = Field(ge=0)
    # The part of the scene to show; both left out = the start of the scene, a usual shot long.
    source_in_ms: int | None = Field(default=None, ge=0)
    source_out_ms: int | None = Field(default=None, gt=0)
    transition_out: Transition | None = None
    # The dish this scene shows, claimed only if the clip text verifies it.
    dish_name: Annotated[str, Field(min_length=1, max_length=120)] | None = None

    @model_validator(mode="after")
    def _range(self) -> "InsertSceneOp":
        if (self.source_in_ms is None) != (self.source_out_ms is None):
            raise ValueError("Cần cho cả điểm vào và điểm ra của cảnh, hoặc bỏ cả hai.")
        return self


class RemoveSceneOp(_Op):
    op: Literal["remove_scene"]
    clip_index: int = Field(ge=0)


class MoveSceneOp(_Op):
    op: Literal["move_scene"]
    from_index: int = Field(ge=0)
    to_index: int = Field(ge=0)


class AddTextOp(_Op):
    op: Literal["add_text"]
    text: Annotated[str, Field(min_length=1, max_length=120)]
    start_ms: int = Field(ge=0)
    end_ms: int = Field(gt=0)
    style: Literal["body", "cta"] = "body"
    position: TextPosition | None = None
    animation: TextAnimation = "none"
    highlight_text: Annotated[str, Field(min_length=1, max_length=60)] | None = None


class RemoveTextOp(_Op):
    op: Literal["remove_text"]
    text_index: int = Field(ge=0)


class SetEndCardOp(_Op):
    """Turn the end card (restaurant name, address, booking line; 2.5 s after the script) of this
    video on or off. The route refuses to turn it on while no restaurant details are saved."""

    op: Literal["set_end_card"]
    enabled: bool


class RevertEventOp(_Op):
    """Undo a change of this script: put back what the feedback event `event_id` replaced
    (supported for transition and effect changes; the route turns it into a `RestoreOp`)."""

    op: Literal["revert_event"]
    event_id: uuid.UUID


EditOp = Annotated[
    SetTransitionOp
    | SetEffectsOp
    | InsertSceneOp
    | RemoveSceneOp
    | MoveSceneOp
    | AddTextOp
    | RemoveTextOp
    | SetEndCardOp
    | RevertEventOp,
    Field(discriminator="op"),
]


class TimelineEditIn(BaseModel):
    """Operations are applied in order, each one on the result of the one before (indexes count
    the video as it is at that point). All of them are saved, or none."""

    model_config = ConfigDict(extra="forbid")

    ops: Annotated[list[EditOp], Field(min_length=1, max_length=MAX_OPS)]
    # Why the person changed it (goes to every feedback event of this request).
    reason_text: Annotated[str, Field(max_length=1000)] | None = None
    reason_codes: Annotated[
        list[Annotated[str, Field(min_length=1, max_length=64)]], Field(max_length=20)
    ] = Field(default_factory=list)

    @field_validator("reason_text")
    @classmethod
    def _blank_is_none(cls, value: str | None) -> str | None:
        return (value.strip() or None) if value else None


# ---------------------------------------------------------------------- results


class EditProblem(Exception):
    """A request that cannot be applied; the route answers it with this status, code and message."""

    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message


@dataclass(frozen=True)
class SceneInfo:
    """What the library says about a scene an operation inserts."""

    start_ms: int
    end_ms: int
    usable: bool = True
    source_duration_ms: int | None = None
    animated_min_ms: int = 0


@dataclass
class PlannedEvent:
    """One feedback event: the route adds who, when and the ids."""

    kind: str
    clip_index: int | None = None
    scene_ref: str | None = None
    target_ref: str | None = None
    before: dict[str, Any] | None = None
    after: dict[str, Any] | None = None
    at_ms: int | None = None  # a text's start time (overlay changes)
    # An undo: the event it takes back (the route marks that one as no longer in force).
    reverts: uuid.UUID | None = None
    # The operation (its position in the request) that made this event; set by apply_ops.
    op_index: int | None = None


# What an undo can take back (the kind of the stored event).
REVERTIBLE_KINDS = ("transition_change", "effect_change")


@dataclass(frozen=True)
class RestoreOp:
    """`RevertEventOp` resolved against the stored event: the scene it was about, its kind, the
    fields it replaced (`before`) and the transitions the server lowered because of it."""

    event_id: uuid.UUID
    kind: str
    scene_id: str
    before: Mapping[str, Any]
    softened: Sequence[Mapping[str, Any]] = ()


@dataclass
class EditState:
    """The stored script while operations are applied: the timeline JSON, the beats and, for each
    clip, the index of the beat it belongs to."""

    data: dict[str, Any]
    beats: list[dict[str, Any]]
    beat_of: list[int]
    events: list[PlannedEvent] = field(default_factory=list)
    # (scene id, dish name) asked for by insert operations, judged once the video is final.
    dish_requests: list[tuple[str, str]] = field(default_factory=list)

    @property
    def clips(self) -> list[dict[str, Any]]:
        clips: list[dict[str, Any]] = self.data["tracks"]["video"]
        return clips

    @property
    def texts(self) -> list[dict[str, Any]]:
        texts: list[dict[str, Any]] = self.data["tracks"]["text"]
        return texts


def start_state(data: Mapping[str, Any], beats: Sequence[Mapping[str, Any]]) -> EditState:
    """A working copy of a stored script (the stored one is never touched)."""
    working = copy.deepcopy(dict(data))
    meta = [copy.deepcopy(dict(beat)) for beat in beats]
    owner: dict[str, int] = {}
    for number, beat in enumerate(meta):
        for scene_id in beat.get("scene_ids") or []:
            owner.setdefault(str(scene_id), number)
    video = working["tracks"]["video"]
    beat_of: list[int] = []
    for clip in video:
        beat_of.append(owner.get(str(clip["scene_id"]), beat_of[-1] if beat_of else 0))
    return EditState(working, meta, beat_of)


# ---------------------------------------------------------------------- the operations


def _out_of_range(what: str, index: int, count: int) -> EditProblem:
    return EditProblem(
        422,
        "clip_out_of_range",
        f"{what} số {index + 1} không có: video đang có {count} cảnh.",
    )


def _clip(state: EditState, index: int) -> dict[str, Any]:
    if index >= len(state.clips):
        raise _out_of_range("Cảnh", index, len(state.clips))
    return state.clips[index]


def _renumber(state: EditState) -> int:
    """Running start times and the total; `target_duration_ms` follows the total."""
    at = 0
    for clip in state.clips:
        clip["timeline_in_ms"] = at
        at += int(clip["source_out_ms"]) - int(clip["source_in_ms"])
    state.data["target_duration_ms"] = at
    return at


def _duration(clip: Mapping[str, Any]) -> int:
    return int(clip["source_out_ms"]) - int(clip["source_in_ms"])


def apply_ops(
    data: Mapping[str, Any],
    beats: Sequence[Mapping[str, Any]],
    ops: Sequence[Any],
    *,
    fmt: VideoFormat | None,
    scenes: Mapping[str, SceneInfo],
) -> EditState:
    """Apply `ops` in order to a copy of the stored script; raises `EditProblem`. The
    result is not checked against the planning schema yet (the route does that)."""
    state = start_state(data, beats)
    for index, op in enumerate(ops):
        first = len(state.events)
        _apply_one(state, op, fmt, scenes)
        tag_new_events(state.events, first, index)
    _clamp_texts(state)
    state.beats = regroup_beats(state)
    return state


def _apply_one(
    state: EditState, op: Any, fmt: VideoFormat | None, scenes: Mapping[str, SceneInfo]
) -> None:
    if isinstance(op, SetTransitionOp):
        _set_transition(state, op, fmt)
    elif isinstance(op, SetEffectsOp):
        _set_effects(state, op, fmt)
    elif isinstance(op, InsertSceneOp):
        _insert_scene(state, op, fmt, scenes)
    elif isinstance(op, RemoveSceneOp):
        _remove_scene(state, op)
    elif isinstance(op, MoveSceneOp):
        _move_scene(state, op)
    elif isinstance(op, AddTextOp):
        _add_text(state, op)
    elif isinstance(op, RemoveTextOp):
        _remove_text(state, op)
    elif isinstance(op, SetEndCardOp):
        _set_end_card(state, op)
    elif isinstance(op, RestoreOp):
        _restore(state, op, fmt)
    else:  # a RevertEventOp the route did not resolve
        raise EditProblem(422, "undo_not_resolved", "Chưa hoàn tác được thay đổi này.")


def tag_new_events(events: list[PlannedEvent], first: int, op_index: int) -> None:
    """The events from `first` on were made by the operation at `op_index` of the request."""
    for planned in events[first:]:
        planned.op_index = op_index


def _set_transition(state: EditState, op: SetTransitionOp, fmt: VideoFormat | None) -> None:
    clip = _clip(state, op.clip_index)
    if fmt is not None and op.transition not in fmt.transitions:
        raise EditProblem(
            422,
            "transition_not_in_format",
            f"Kiểu video “{fmt.name}” không dùng chuyển cảnh “{TRANSITION_LABELS[op.transition]}”.",
        )
    old = clip["transition_out"]
    if old == op.transition:
        return
    clip["transition_out"] = op.transition
    state.events.append(
        PlannedEvent(
            "transition_change",
            clip_index=op.clip_index,
            scene_ref=str(clip["scene_id"]),
            target_ref=f"transition:{op.clip_index}",
            before={"transition_out": old},
            after={"transition_out": op.transition},
        )
    )


_EFFECT_DEFAULTS: dict[str, Any] = {
    "motion": "none",
    "look": "none",
    "sticker": "none",
    "steam": False,
    "glass_tag": False,
    "focus": None,
}


def _write_effects(
    clip: dict[str, Any], wanted: Mapping[str, Any]
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Put the effect values of `wanted` on `clip`; the old and the new values of what changed."""
    before: dict[str, Any] = {}
    after: dict[str, Any] = {}
    for name, value in wanted.items():
        old = clip.get(name, _EFFECT_DEFAULTS[name])
        if old == value:
            continue
        before[name] = old
        after[name] = value
        if value == _EFFECT_DEFAULTS[name]:
            clip.pop(name, None)  # defaults stay out of the stored JSON
        else:
            clip[name] = value
    return before, after


def _set_effects(state: EditState, op: SetEffectsOp, fmt: VideoFormat | None) -> None:
    clip = _clip(state, op.clip_index)
    wanted = op.effect_fields()
    if fmt is not None:
        _check_effects_in_format(wanted, fmt)
    # A zoom's focus is meaningless once the motion is one that does not use it.
    if "motion" in wanted and wanted["motion"] not in FOCUS_MOTIONS and "focus" not in wanted:
        if clip.get("focus") is not None:
            wanted["focus"] = None
    before, after = _write_effects(clip, wanted)
    if not after:
        return
    state.events.append(
        PlannedEvent(
            "effect_change",
            clip_index=op.clip_index,
            scene_ref=str(clip["scene_id"]),
            target_ref=f"clip:{op.clip_index}",
            before=before,
            after=after,
        )
    )


END_CARD_REF = "end_card"


def _set_end_card(state: EditState, op: SetEndCardOp) -> None:
    """`end_card` is stored as a plain true / false (a video that had none stored counts as off).
    One `effect_change` event for the whole video: no clip, no scene (an undo by scene cannot
    reach it)."""
    old = state.data.get("end_card") is True
    if old == op.enabled:
        return
    state.data["end_card"] = op.enabled
    state.events.append(
        PlannedEvent(
            "effect_change",
            target_ref=END_CARD_REF,
            before={"end_card": old},
            after={"end_card": op.enabled},
        )
    )


def _clip_of_scene(state: EditState, scene_id: str) -> tuple[int, dict[str, Any]]:
    for index, clip in enumerate(state.clips):
        if str(clip["scene_id"]) == scene_id:
            return index, clip
    raise EditProblem(
        409, "undo_scene_gone", "Không hoàn tác được: cảnh này không còn trong video."
    )


def _restore(state: EditState, op: RestoreOp, fmt: VideoFormat | None) -> None:
    """Undo one stored change: the clip of its scene gets the values the change had replaced. The
    undo is one event of its own (kind `undo`) that links to the change it takes back."""
    index, clip = _clip_of_scene(state, op.scene_id)
    before: dict[str, Any] = {}
    after: dict[str, Any] = {}
    if op.kind == "transition_change":
        wanted = op.before.get("transition_out")
        if wanted not in TRANSITION_LABELS:
            raise EditProblem(422, "undo_not_supported", "Chưa hoàn tác được thay đổi này.")
        if fmt is not None and wanted not in fmt.transitions:
            raise EditProblem(
                422,
                "transition_not_in_format",
                f"Kiểu video “{fmt.name}” không dùng chuyển cảnh “{TRANSITION_LABELS[wanted]}”.",
            )
        if clip["transition_out"] != wanted:
            before["transition_out"], after["transition_out"] = clip["transition_out"], wanted
            clip["transition_out"] = wanted
        before_lowered: list[dict[str, Any]] = []
        after_lowered: list[dict[str, Any]] = []
        for lowered in op.softened:  # what the server lowered for that change comes back too
            other_index, other = _clip_of_scene(state, str(lowered["scene_ref"]))
            old = str(lowered["transition_out"])
            if other["transition_out"] == old or (fmt is not None and old not in fmt.transitions):
                continue
            key = {"clip_index": other_index, "scene_ref": str(lowered["scene_ref"])}
            before_lowered.append({**key, "transition_out": other["transition_out"]})
            after_lowered.append({**key, "transition_out": old})
            other["transition_out"] = old
        if after_lowered:
            before["softened"], after["softened"] = before_lowered, after_lowered
        target = f"transition:{index}"
    elif op.kind == "effect_change":
        wanted_effects = {k: v for k, v in op.before.items() if k in _EFFECT_DEFAULTS}
        before, after = _write_effects(clip, wanted_effects)
        target = f"clip:{index}"
    else:
        raise EditProblem(422, "undo_not_supported", "Chưa hoàn tác được loại thay đổi này.")
    if not after:
        return  # it is already as it was
    after["reverted_event_id"] = str(op.event_id)
    state.events.append(
        PlannedEvent(
            "undo",
            clip_index=index,
            scene_ref=op.scene_id,
            target_ref=target,
            before=before,
            after=after,
            reverts=op.event_id,
        )
    )


def _check_effects_in_format(wanted: Mapping[str, Any], fmt: VideoFormat) -> None:
    allowed = {"motion": fmt.allowed_motions, "look": fmt.allowed_looks}
    names = {"motion": "chuyển động", "look": "màu"}
    for key, values in allowed.items():
        if key in wanted and wanted[key] not in values:
            raise EditProblem(
                422,
                "effect_not_in_format",
                f"Kiểu video “{fmt.name}” không dùng {names[key]} này; hãy chọn một giá trị khác.",
            )
    for key, label in (
        ("sticker", "hình dán"),
        ("steam", "hơi nóng"),
        ("glass_tag", "thẻ kính mờ"),
    ):
        enabled = {"sticker": fmt.stickers, "steam": fmt.steam, "glass_tag": fmt.glass_tags}[key]
        if key in wanted and wanted[key] not in (_EFFECT_DEFAULTS[key],) and not enabled:
            raise EditProblem(
                422,
                "effect_not_in_format",
                f"Kiểu video “{fmt.name}” không dùng {label}.",
            )


def default_insert_ms(fmt: VideoFormat | None, scene_ms: int, *, min_ms: int = 0) -> int:
    """How long a new clip lasts when the person gives no range: about DEFAULT_INSERT_MS, inside
    the format's usual shot range (never below an animated card's `min_ms`), never longer than the
    scene."""
    low, high = fmt.shot_ms if fmt is not None else (MIN_CLIP_MS, DEFAULT_INSERT_MS)
    target = max(low, min(high, DEFAULT_INSERT_MS))
    if min_ms > 0:
        target = max(target, min_ms)
    return max(1, min(scene_ms, target))


def _insert_scene(
    state: EditState,
    op: InsertSceneOp,
    fmt: VideoFormat | None,
    scenes: Mapping[str, SceneInfo],
) -> None:
    if len(state.clips) >= MAX_VIDEO_CLIPS:
        raise EditProblem(
            422, "too_many_scenes", f"Video đã có {MAX_VIDEO_CLIPS} cảnh, không thêm được nữa."
        )
    if op.index > len(state.clips):
        raise EditProblem(
            422,
            "clip_out_of_range",
            f"Không thêm được vào vị trí {op.index + 1}: video đang có {len(state.clips)} cảnh.",
        )
    info = scenes.get(op.scene_id)
    if info is None:
        raise EditProblem(422, "scene_not_found", "Cảnh này không có trong kho.")
    if not info.usable:
        raise EditProblem(
            422,
            "scene_unavailable",
            "Cảnh này đang bị chặn hoặc đã được thay bằng bản phân tích mới.",
        )
    used = {
        str(scene)
        for clip in state.clips
        for scene in (clip["scene_id"], *(p["scene_id"] for p in clip.get("panels") or []))
    }
    if op.scene_id in used:
        raise EditProblem(409, "scene_already_used", "Cảnh này đã có trong video.")
    if op.source_in_ms is None or op.source_out_ms is None:
        start = info.start_ms
        stop = start + default_insert_ms(
            fmt, info.end_ms - info.start_ms, min_ms=info.animated_min_ms
        )
    else:
        start, stop = op.source_in_ms, op.source_out_ms
    if stop <= start or start < info.start_ms or stop > info.end_ms:
        raise EditProblem(
            422,
            "scene_range",
            f"Đoạn {start}-{stop} ms nằm ngoài cảnh (cảnh chạy từ {info.start_ms} đến "
            f"{info.end_ms} ms).",
        )
    if info.source_duration_ms is not None and stop > info.source_duration_ms:
        raise EditProblem(
            422, "scene_range", "Đoạn chọn dài hơn tệp clip gốc; hãy chọn đoạn sớm hơn."
        )
    at = (
        state.clips[op.index]["timeline_in_ms"] if op.index < len(state.clips) else _renumber(state)
    )
    clip: dict[str, Any] = {
        "scene_id": op.scene_id,
        "source_in_ms": start,
        "source_out_ms": stop,
        "timeline_in_ms": at,
        "crop_mode": DEFAULT_CROP_MODE,
        "transition_out": op.transition_out or "cut",
    }
    if fmt is not None and clip["transition_out"] not in fmt.transitions:
        raise EditProblem(
            422,
            "transition_not_in_format",
            f"Kiểu video “{fmt.name}” không dùng chuyển cảnh “"
            f"{TRANSITION_LABELS[clip['transition_out']]}”.",
        )
    owner = (
        state.beat_of[op.index - 1] if op.index > 0 else (state.beat_of[0] if state.beat_of else 0)
    )
    state.clips.insert(op.index, clip)
    state.beat_of.insert(op.index, owner)
    _retime_texts(state, at, stop - start)
    _renumber(state)
    if op.dish_name:
        state.dish_requests.append((op.scene_id, op.dish_name))
    state.events.append(
        PlannedEvent(
            "scene_insert",
            clip_index=op.index,
            scene_ref=op.scene_id,
            target_ref=f"clip:{op.index}",
            after={"scene_id": op.scene_id, "source_in_ms": start, "source_out_ms": stop},
        )
    )


def _remove_scene(state: EditState, op: RemoveSceneOp) -> None:
    clip = _clip(state, op.clip_index)
    if len(state.clips) == 1:
        raise EditProblem(422, "last_scene", "Video cần ít nhất một cảnh.")
    at, length = int(clip["timeline_in_ms"]), _duration(clip)
    state.clips.pop(op.clip_index)
    state.beat_of.pop(op.clip_index)
    _retime_texts(state, at, -length)
    _renumber(state)
    state.events.append(
        PlannedEvent(
            "scene_remove",
            clip_index=op.clip_index,
            scene_ref=str(clip["scene_id"]),
            target_ref=f"clip:{op.clip_index}",
            before={
                "scene_id": str(clip["scene_id"]),
                "source_in_ms": int(clip["source_in_ms"]),
                "source_out_ms": int(clip["source_out_ms"]),
            },
        )
    )


def _move_scene(state: EditState, op: MoveSceneOp) -> None:
    clip = _clip(state, op.from_index)
    if op.to_index >= len(state.clips):
        raise _out_of_range("Vị trí", op.to_index, len(state.clips))
    if op.from_index == op.to_index:
        return
    state.clips.pop(op.from_index)
    state.beat_of.pop(op.from_index)
    state.clips.insert(op.to_index, clip)
    # The moved clip joins the beat of the clip now before it (the one after it at the start).
    if op.to_index > 0:
        owner = state.beat_of[op.to_index - 1]
    else:
        owner = state.beat_of[0] if state.beat_of else 0
    state.beat_of.insert(op.to_index, owner)
    _renumber(state)
    state.events.append(
        PlannedEvent(
            "scene_reorder",
            clip_index=op.to_index,
            scene_ref=str(clip["scene_id"]),
            target_ref=f"clip:{op.to_index}",
            before={"index": op.from_index},
            after={"index": op.to_index},
        )
    )


def _add_text(state: EditState, op: AddTextOp) -> None:
    total = sum(_duration(clip) for clip in state.clips)
    if op.end_ms <= op.start_ms or op.end_ms > total:
        raise EditProblem(
            422,
            "text_timing",
            f"Chữ phải hiện trong khoảng video (0 đến {total} ms) và kết thúc sau lúc bắt đầu.",
        )
    overlay: dict[str, Any] = {
        "text": op.text,
        "start_ms": op.start_ms,
        "end_ms": op.end_ms,
        "style": op.style,
    }
    if op.position is not None:
        overlay["position"] = op.position
    if op.animation != "none":
        overlay["animation"] = op.animation
    if op.highlight_text is not None:
        overlay["highlight_text"] = op.highlight_text
    state.texts.append(overlay)
    index = len(state.texts) - 1
    state.events.append(
        PlannedEvent("text_edit", target_ref=f"overlay:{index}", after=copy.deepcopy(overlay))
    )


def _remove_text(state: EditState, op: RemoveTextOp) -> None:
    if op.text_index >= len(state.texts):
        raise _out_of_range("Chữ", op.text_index, len(state.texts))
    overlay = state.texts[op.text_index]
    if overlay.get("style") == "hook_primary" and int(overlay.get("start_ms", 0)) == 0:
        raise EditProblem(
            422,
            "hook_text_required",
            "Chữ mở đầu phải còn; hãy sửa nội dung thay vì xoá.",
        )
    state.texts.pop(op.text_index)
    state.events.append(
        PlannedEvent(
            "text_edit", target_ref=f"overlay:{op.text_index}", before=copy.deepcopy(overlay)
        )
    )


# ---------------------------------------------------------------------- texts and beats


def _retime_texts(state: EditState, at_ms: int, delta: int) -> None:
    """A clip of `delta` ms (negative = removed) starts at `at_ms`: texts that start after
    it move with it, a text across it keeps its start (and its end when the clip was added). The
    opening hook stays at 0."""
    kept: list[dict[str, Any]] = []
    for overlay in state.texts:
        start, end = int(overlay["start_ms"]), int(overlay["end_ms"])
        opening = overlay.get("style") == "hook_primary" and start == 0
        if not opening:
            if delta >= 0:
                if start >= at_ms:
                    start, end = start + delta, end + delta
            else:
                cut = -delta
                start = start if start < at_ms else max(at_ms, start - cut)
                end = end if end <= at_ms else max(at_ms, end - cut)
        if end <= start and not opening:
            continue  # it was shown only in the part that was cut away
        overlay["start_ms"], overlay["end_ms"] = start, end
        kept.append(overlay)
    state.data["tracks"]["text"] = kept


def _clamp_texts(state: EditState) -> None:
    """No text runs past the end of the video; one that would start after it is dropped (the opening
    hook always stays)."""
    total = sum(_duration(clip) for clip in state.clips)
    kept: list[dict[str, Any]] = []
    for overlay in state.texts:
        opening = overlay.get("style") == "hook_primary" and int(overlay["start_ms"]) == 0
        if int(overlay["end_ms"]) > total:
            overlay["end_ms"] = total
        if int(overlay["end_ms"]) <= int(overlay["start_ms"]) and not opening:
            continue
        kept.append(overlay)
    state.data["tracks"]["text"] = kept


def regroup_beats(state: EditState) -> list[dict[str, Any]]:
    """Beats over the current clips: clips side by side that came from the same beat are one beat
    again, with that beat's role and description and the real start and end."""
    grouped: list[dict[str, Any]] = []
    previous = -1
    for clip, number in zip(state.clips, state.beat_of, strict=True):
        start = int(clip["timeline_in_ms"])
        end = start + _duration(clip)
        if grouped and number == previous:
            grouped[-1]["end_ms"] = end
            grouped[-1]["scene_ids"].append(str(clip["scene_id"]))
            continue
        source = state.beats[number] if 0 <= number < len(state.beats) else {}
        grouped.append(
            {
                "role": source.get("role", "food"),
                "start_ms": start,
                "end_ms": end,
                "description": source.get("description", "Cảnh thêm vào"),
                "scene_ids": [str(clip["scene_id"])],
            }
        )
        previous = number
    return grouped


# ---------------------------------------------------------------------- claims


@dataclass(frozen=True)
class ClaimChange:
    action: Literal["added", "not_added", "removed", "trimmed"]
    message: str
    dish_name: str | None = None


def reconcile_claims(
    claims: Sequence[Mapping[str, Any]], clip_scene_ids: set[str]
) -> tuple[list[dict[str, Any]], dict[int, int], list[ClaimChange]]:
    """Claims that cite the clip text of a scene no longer in the video lose that citation; a claim
    left with none is dropped (the render gate refuses a claim citing a scene that is not shown).
    Returns the claims, old index -> new index of the kept ones, and what changed."""
    kept: list[dict[str, Any]] = []
    index_map: dict[int, int] = {}
    changes: list[ClaimChange] = []
    for old, claim in enumerate(claims):
        evidence = [dict(item) for item in claim.get("evidence") or [] if isinstance(item, Mapping)]
        shown = [
            item
            for item in evidence
            if not (item.get("kind") == "scene_text" and str(item.get("ref")) not in clip_scene_ids)
        ]
        name = claim.get("dish_name")
        label = f"“{name}”" if name else "một thông tin"
        if not shown:
            changes.append(
                ClaimChange(
                    "removed",
                    f"Đã bỏ xác nhận {label} vì cảnh làm bằng chứng không còn trong video.",
                    name if isinstance(name, str) else None,
                )
            )
            continue
        updated = dict(claim)
        if len(shown) != len(evidence):
            updated["evidence"] = shown
            changes.append(
                ClaimChange(
                    "trimmed",
                    f"Đã bỏ bớt một cảnh không còn trong video khỏi phần xác nhận {label}.",
                    name if isinstance(name, str) else None,
                )
            )
        index_map[old] = len(kept)
        kept.append(updated)
    return kept, index_map, changes


def verified_dish_claim(
    check: Callable[[str, list[str]], EvidenceDecision], scene_id: str, dish_name: str
) -> tuple[dict[str, Any] | None, ClaimChange]:
    """The claim for `dish_name` shown by `scene_id` when the planning check calls it verified;
    otherwise no claim and the reason (the scene is still in the video)."""
    decision = check(dish_name, [scene_id])
    if decision.status is not EvidenceStatus.VERIFIED:
        return None, ClaimChange(
            "not_added",
            f"Chưa xác nhận được món “{dish_name}” cho cảnh vừa thêm: chữ trong clip không "
            "cho thấy món này, nên không ghi tên món cho cảnh. Bạn có thể nhờ chủ xác nhận món "
            "cho cảnh rồi thêm lại.",
            dish_name,
        )
    name = decision.canonical_name or dish_name
    claim = {
        "text": name,
        "kind": "dish_name",
        "dish_name": name,
        "evidence": [{"kind": "scene_text", "ref": scene_id}],
        "human_review": False,
    }
    return claim, ClaimChange("added", f"Đã ghi nhận món “{name}” cho cảnh vừa thêm.", name)


# ---------------------------------------------------------------------- messages


_CLIP_NAMES = {
    "shake": "Rung",
    "freeze_push": "Đứng hình rồi phóng",
    "speed_ramp": "Tua nhanh rồi hãm chậm",
    "boomerang": "Lặp xuôi ngược",
    "shutter": "Chớp màn trập",
    "bw_reveal": "Đen trắng rồi hiện màu",
    "polaroid": "Thẻ ảnh nghiêng",
    "sticker": "Hình dán",
    "steam": "Hơi nóng",
    "glass_tag": "Thẻ tên món",
}
_REASONS = {
    "too_close": "vì quá gần hiệu ứng trước",
    "too_short": "vì cảnh quá ngắn",
    "on_collage": "vì cảnh đang chia nhiều ô",
    "not_in_format": "vì kiểu video này không dùng",
    "unverified": "vì tên món chưa được xác nhận cho cảnh",
    "needs_lid_time": "vì cảnh có nồi mà chưa biết lúc mở vung: hãy nhập lúc mở vung rồi bật lại",
    "open_too_late": "vì lúc mở vung quá sát cuối cảnh",
}
_GENERIC_FIX = "Hệ thống đã tự chỉnh một chỗ cho đúng luật dựng."


def fix_target(code: str) -> tuple[str, int | None, int | None]:
    """(plain code, clip index, text index) of a fix like `last_cut:clip_6`."""
    name, _, target = code.partition(":")
    match = re.fullmatch(r"(clip|overlay)_(\d+)", target)
    if match is None:
        return name, None, None
    number = int(match.group(2))
    return (name, number, None) if match.group(1) == "clip" else (name, None, number)


def fix_message(code: str, kept_transitions: Sequence[int] = ()) -> str:
    """What the house rules did, in words staff read (never the raw code). `kept_transitions`: the
    clips whose strong transition the person just chose and the rules left alone."""
    name, clip, text = fix_target(code)
    scene = f"cảnh {clip + 1}" if clip is not None else "một cảnh"
    phrase = f"chữ số {text + 1}" if text is not None else "một chữ"
    if name == "strong_transition_softened" and kept_transitions and clip not in kept_transitions:
        stayed = " và ".join(f"cảnh {index + 1}" for index in sorted(kept_transitions))
        return (
            f"Đã giữ chuyển cảnh bạn vừa chọn sau {stayed}; chuyển cảnh sau {scene} đã đổi "
            f"thành mờ chồng vì mỗi video chỉ giữ tối đa {MAX_STRONG_TRANSITIONS} chuyển cảnh mạnh."
        )
    if name == "strong_transition_softened":
        return (
            f"Chuyển cảnh sau {scene} đã đổi thành mờ chồng: "
            f"mỗi video chỉ giữ tối đa {MAX_STRONG_TRANSITIONS} chuyển cảnh mạnh."
        )
    if name == "last_cut":
        return f"Chuyển cảnh sau {scene} đã đổi thành cắt thẳng vì đó là cảnh cuối."
    if name == "cut_snapped":
        return f"Điểm cắt của {scene} được chỉnh cho rơi đúng chỗ xong động tác."
    if name == "cut_mid_action":
        return (
            f"{scene.capitalize()} bị cắt ngang lúc động tác chưa xong và chưa dời được: "
            "hãy chọn đoạn khác của cảnh hoặc cắt sớm/muộn hơn."
        )
    if name == "cut_end_guarded":
        return (
            f"Điểm kết thúc của {scene} được lùi khỏi sát biên cảnh gốc để khỏi lẹm sang cảnh sau."
        )
    if name == "cut_start_guarded":
        return f"Điểm bắt đầu của {scene} được dời khỏi sát biên cảnh gốc để khỏi lẹm cảnh trước."
    if name == "cut_guard_trimmed":
        return (
            f"{scene.capitalize()} được cắt ngắn một chút ở sát biên cảnh gốc; "
            "các cảnh sau dời lên theo."
        )
    if name == "edge_dark_trimmed":
        return (
            f"{scene.capitalize()} được cắt ngắn bớt phần tối ở đầu hoặc cuối file gốc "
            "(không dời được mà không lẹm sang hình khác); các cảnh sau dời lên theo."
        )
    if name == "edge_dark_slid":
        return f"Đoạn lấy của {scene} được dời ra khỏi phần tối ở đầu hoặc cuối file gốc."
    if name == "edge_dark_kept":
        return (
            f"{scene.capitalize()} vẫn còn lấy vào phần tối ở đầu hoặc cuối file gốc "
            "vì cảnh quá ngắn để dời: hãy chọn cảnh khác hoặc đoạn khác."
        )
    if name == "continuous_cut":
        return f"Chuyển cảnh sau {scene} đổi thành cắt thẳng vì hai cảnh liền nhau là một cú máy."
    if name == "continuous_cut_kept":
        return (
            f"Hai cảnh quanh chỗ chuyển sau {scene} là một cú máy liền nhau: chuyển cảnh bạn chọn "
            "được giữ, nhưng cắt thẳng sẽ mượt hơn."
        )
    if name == "transition_no_footage_kept":
        return (
            f"Chuyển cảnh sau {scene} được giữ theo ý bạn, nhưng cảnh gốc không còn đủ hình để "
            "chồng sang cảnh kế nên khi dựng sẽ thành cắt thẳng."
        )
    if name == "luma_jump_dissolve":
        return f"Chuyển cảnh sau {scene} đổi thành mờ chồng vì hai cảnh sáng tối chênh nhau nhiều."
    if name == "luma_jump":
        return (
            f"Hai cảnh quanh chỗ cắt sau {scene} sáng tối chênh nhau nhiều, dễ giật: "
            "hãy đổi chuyển cảnh hoặc cảnh liền kề."
        )
    if name == "transition_footage_slid":
        return f"Đoạn lấy của {scene} được dời sớm hơn để đủ hình cho chuyển cảnh."
    if name == "transition_no_footage":
        return (
            f"Chuyển cảnh sau {scene} đổi thành cắt thẳng vì cảnh gốc không còn đủ hình "
            "để chồng sang cảnh kế."
        )
    if name == "jump_cut":
        return (
            f"{scene.capitalize()} và cảnh kế lấy từ cùng một file, gần nhau trong thời gian: "
            "dễ thành nhảy cảnh, hãy đổi một trong hai."
        )
    if name == "first_clip_motion":
        return "Cảnh đầu được thêm chuyển động nhẹ cho đỡ tĩnh."
    if name == "big_effect_too_close":
        return f"Hiệu ứng lớn ở {scene} đã bỏ vì quá gần một hiệu ứng lớn khác."
    if name == "text_overlap_trimmed":
        return f"Hai chữ trùng vị trí và thời gian nên {phrase} được rút ngắn."
    if name == "text_extended":
        return f"{phrase.capitalize()} được kéo dài cho đủ thời gian đọc."
    if name == "text_after_transition":
        return f"{phrase.capitalize()} được dời đến sau lúc chuyển cảnh để không hiện nửa chừng."
    if name == "text_before_cut":
        return f"{phrase.capitalize()} được cho tắt sớm hơn một chút, trước khi sang cảnh kế."
    if name == "text_cut_short":
        return (
            f"{phrase.capitalize()} bị cho tắt trước thẻ hoạt hoạ hoặc thẻ kết, nên hiện ngắn hơn "
            "thời gian đọc: hãy rút chữ cho gọn hoặc kéo dài cảnh trước thẻ."
        )
    if name == "text_overlap_moved":
        return f"{phrase.capitalize()} bắt đầu muộn hơn một chút để không hiện chồng lên chữ trước."
    if name == "text_overlap_kept":
        return (
            f"{phrase.capitalize()} đang hiện chồng lên chữ khác: "
            "hãy dời hoặc rút ngắn một trong hai."
        )
    if name == "text_after_transition_kept":
        return f"{phrase.capitalize()} đang hiện ngay lúc chuyển cảnh: hãy dời lại nếu thấy bị mờ."
    if name == "text_before_cut_kept":
        return f"{phrase.capitalize()} đang chạy qua chỗ sang cảnh kế: hãy rút ngắn nếu thấy vướng."
    if name in ("marker_softened", "marker_without_phrase", "punch_moved"):
        return f"Cách hiện của {phrase} được đổi sang kiểu nhẹ hơn cho đúng luật dựng."
    if name in ("numeral_added", "numeral_removed"):
        return "Số lớn được cập nhật lại theo thứ tự các món."
    if name in ("tick_added", "tick_removed"):
        return "Danh sách tích món được cập nhật lại theo các cảnh hiện có."
    for effect, label in _CLIP_NAMES.items():
        if name.startswith(effect + "_"):
            reason = name[len(effect) + 1 :]
            why = _REASONS.get(reason)
            if reason == "removed":
                return f"{label} ở {scene} đã bỏ vì vượt số lần cho phép trong một video."
            if why:
                return f"{label} ở {scene} đã bỏ {why}."
    return _GENERIC_FIX


_TRANSLATIONS: tuple[tuple[re.Pattern[str], Callable[[re.Match[str]], str]], ...] = (
    (
        re.compile(r"dish name '(.+?)' appears in"),
        lambda m: (
            f"Tên món “{m.group(1)}” xuất hiện trong chữ hoặc lời đọc nhưng chưa có "
            "xác nhận món cho cảnh nào trong video."
        ),
    ),
    (
        re.compile(r"scene '.+?' is used more than once"),
        lambda m: "Một cảnh bị dùng hai lần trong video.",
    ),
    (
        re.compile(r"voice-over runs past the end"),
        lambda m: "Lời đọc chạy quá cuối video sau khi sửa.",
    ),
    (
        re.compile(r"text overlay '(.+?)' ends at"),
        lambda m: f"Chữ “{m.group(1)}” chạy quá cuối video.",
    ),
    (
        re.compile(r"overlays '(.+?)' and '(.+?)' overlap"),
        lambda m: f"Hai chữ “{m.group(1)}” và “{m.group(2)}” trùng vị trí và thời gian.",
    ),
    (
        re.compile(r"target_duration_ms|timeline lasts"),
        lambda m: "Độ dài video sau khi sửa nằm ngoài khoảng cho phép (15 đến 60 giây).",
    ),
    (
        re.compile(r"animated clip of scene '.+?' lasts \d+ ms \(needs at least (\d+) ms"),
        lambda m: (
            f"Thẻ hoạt hoạ cần ít nhất {f'{int(m.group(1)) / 1000:g}'.replace('.', ',')} giây "
            "để người xem đọc kịp chữ."
        ),
    ),
    (
        re.compile(r"must open with|must end with|beats must follow|needs at least|needs a '"),
        lambda m: "Thứ tự các phần của kịch bản không còn đúng với kiểu video này.",
    ),
    (
        re.compile(r"shots last|shot of scene"),
        lambda m: "Có cảnh dài hoặc ngắn hơn mức kiểu video này cho phép.",
    ),
    (
        re.compile(r"not used in"),
        lambda m: "Có hiệu ứng hoặc chuyển cảnh mà kiểu video này không dùng.",
    ),
)
_GENERIC_INVALID = "Sửa này làm kịch bản không còn đúng luật dựng."


def plain_problems(problems: Sequence[str]) -> list[str]:
    """The schema's English findings as plain Vietnamese sentences (one for each kind found)."""
    found: list[str] = []
    for problem in problems:
        for pattern, build in _TRANSLATIONS:
            match = pattern.search(problem)
            if match is not None:
                sentence = build(match)
                break
        else:
            sentence = _GENERIC_INVALID
        if sentence not in found:
            found.append(sentence)
    return found or [_GENERIC_INVALID]


def new_batch_id(count: int) -> uuid.UUID | None:
    """A batch id when one request holds several operations."""
    return uuid.uuid4() if count > 1 else None
