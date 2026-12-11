"""What the person marked in the editor, sent to the AI in one go (phase B, E2a).

`POST /timelines/{id}/revise-batch` takes the verdicts on scenes (Hợp / Đổi / Bỏ with reasons,
or only a note on a scene not judged), the wordings typed for texts, the notes at a second of the
video and a note on the whole video. This module checks them against the stored script and turns
them into (1) the batch the rewrite job carries and (2) one feedback event per item; the route
queues the job and writes the events in one transaction. Nothing here changes the stored script:
the AI writes a new version.
"""

import copy
import re
import unicodedata
import uuid
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator
from sqlalchemy import select, update
from sqlalchemy.orm import Session, sessionmaker

from vian_studio.feedback_events.schemas import (
    MAX_REASON_TEXT_CHARS,
    FeedbackVerdict,
)
from vian_studio.models import FeedbackEvent
from vian_studio.planning.display_text import is_display_safe
from vian_studio.planning.effects import reading_ms
from vian_studio.planning.schemas import (
    _CLIP_DEFAULTS,
    DURATION_TOLERANCE_MS,
    Placement,
    PlanningContext,
    SceneBounds,
    TextOverlay,
    Timeline,
    VideoClip,
    validate_output,
)
from vian_studio.planning.timeline_edit import is_strong

MAX_SCENE_REVIEWS = 30
MAX_TEXT_EDITS = 20
MAX_MARKS = 50
MAX_TEXT_CHARS = 120  # the longest text of a script (TextOverlay.text)


def _strip(value: str | None) -> str | None:
    if value is None:
        return None
    return value.strip() or None


class _In(BaseModel):
    model_config = ConfigDict(extra="forbid")


class SceneReviewIn(_In):
    """The person's verdict on one scene of the video (`clip_index`: its place in the video).

    `verdict` may be left out (null) for a scene the person has not judged but wrote a note on:
    that is a note for the AI about the scene, not "Hợp" (no pin) and not "Đổi"/"Bỏ"."""

    clip_index: int = Field(ge=0)
    verdict: FeedbackVerdict | None = None
    reason_codes: list[str] = Field(default_factory=list, max_length=20)
    note: str | None = Field(default=None, max_length=MAX_REASON_TEXT_CHARS)

    @field_validator("note")
    @classmethod
    def _note(cls, value: str | None) -> str | None:
        return _strip(value)

    @field_validator("reason_codes")
    @classmethod
    def _codes(cls, value: list[str]) -> list[str]:
        codes = [code.strip() for code in value]
        if any(not code or len(code) > 64 for code in codes):
            raise ValueError("mã lý do phải có 1 đến 64 ký tự")
        return codes

    @model_validator(mode="after")
    def _verdict_or_note(self) -> "SceneReviewIn":
        if self.verdict is None and not self.note:
            raise ValueError("cảnh chưa đánh giá thì phải có ghi chú")
        return self


class TextEditIn(_In):
    """The wording the person typed for a text of the video (`index`: its place in the texts)."""

    index: int = Field(ge=0)
    text: str = Field(min_length=1, max_length=MAX_TEXT_CHARS)
    note: str | None = Field(default=None, max_length=MAX_REASON_TEXT_CHARS)

    @field_validator("text")
    @classmethod
    def _text(cls, value: str) -> str:
        text = value.strip()
        if not text:
            raise ValueError("chữ không được để trống")
        return text

    @field_validator("note")
    @classmethod
    def _note(cls, value: str | None) -> str | None:
        return _strip(value)


class MarkIn(_In):
    """A note at a second of the video. `clip_index` is found from the second when left out."""

    at_ms: int = Field(ge=0)
    clip_index: int | None = Field(default=None, ge=0)
    text: str = Field(min_length=1, max_length=MAX_REASON_TEXT_CHARS)

    @field_validator("text")
    @classmethod
    def _text(cls, value: str) -> str:
        text = value.strip()
        if not text:
            raise ValueError("ghi chú không được để trống")
        return text


class ReviseBatchIn(_In):
    scene_reviews: list[SceneReviewIn] = Field(default_factory=list, max_length=MAX_SCENE_REVIEWS)
    text_edits: list[TextEditIn] = Field(default_factory=list, max_length=MAX_TEXT_EDITS)
    marks: list[MarkIn] = Field(default_factory=list, max_length=MAX_MARKS)
    whole_note: str | None = Field(default=None, max_length=MAX_REASON_TEXT_CHARS)

    @field_validator("whole_note")
    @classmethod
    def _whole(cls, value: str | None) -> str | None:
        return _strip(value)


class BatchProblem(Exception):
    """The send cannot be used as it is; `message` is in words staff read."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass
class BatchEvent:
    """One feedback event the send writes (the route adds the ids, the actor and the batch)."""

    kind: str
    clip_index: int | None = None
    at_ms: int | None = None
    scene_ref: str | None = None
    target_ref: str | None = None
    verdict: str | None = None
    reason_codes: list[str] = field(default_factory=list)
    reason_text: str | None = None
    before: dict[str, Any] | None = None
    after: dict[str, Any] | None = None


@dataclass
class BatchPlan:
    """`batch` goes into the payload of the rewrite job (the AI reads it); `events` are rows."""

    batch: dict[str, Any]
    events: list[BatchEvent]


def _video_clips(data: dict[str, Any]) -> list[dict[str, Any]]:
    tracks = data.get("tracks")
    video = tracks.get("video") if isinstance(tracks, dict) else None
    return [clip for clip in video or [] if isinstance(clip, dict)]


def _clip_spans(clips: list[dict[str, Any]]) -> list[tuple[int, int]]:
    spans: list[tuple[int, int]] = []
    for clip in clips:
        start = int(clip.get("timeline_in_ms", 0))
        length = max(0, int(clip.get("source_out_ms", 0)) - int(clip.get("source_in_ms", 0)))
        spans.append((start, start + length))
    return spans


def plan_batch(body: ReviseBatchIn, data: dict[str, Any], batch_id: uuid.UUID) -> BatchPlan:
    """Check the send against the stored script and lay out the batch and its events."""
    if not (body.scene_reviews or body.text_edits or body.marks or body.whole_note):
        raise BatchProblem("batch_empty", "Chưa có góp ý nào để gửi. Hãy ghi ít nhất một ý.")
    # A scene without a verdict carries a note, so it is something for the AI to read: only
    # verdicts that are all "Hợp" leave nothing to fix.
    if not (body.text_edits or body.marks or body.whole_note) and all(
        review.verdict == "hop" for review in body.scene_reviews
    ):
        raise BatchProblem(
            "batch_nothing_to_fix",
            "Mọi cảnh bạn đánh dấu đều là “Hợp”, chưa có chỗ nào để AI sửa. Hãy chọn “Đổi” hoặc "
            "“Bỏ” cho một cảnh, hoặc ghi thêm góp ý.",
        )
    clips = _video_clips(data)
    spans = _clip_spans(clips)
    raw_tracks = data.get("tracks")
    tracks: dict[str, Any] = raw_tracks if isinstance(raw_tracks, dict) else {}
    texts = [t for t in tracks.get("text") or [] if isinstance(t, dict)]
    total = spans[-1][1] if spans else 0

    def scene_of(index: int) -> str | None:
        raw = clips[index].get("scene_id")
        return str(raw) if raw else None

    events: list[BatchEvent] = []
    reviews: list[dict[str, Any]] = []
    seen_clips: set[int] = set()
    for review in body.scene_reviews:
        if review.clip_index >= len(clips):
            raise BatchProblem(
                "batch_invalid",
                f"Video chỉ có {len(clips)} cảnh, không có cảnh số {review.clip_index + 1}.",
            )
        if review.clip_index in seen_clips:
            raise BatchProblem(
                "batch_invalid", f"Cảnh số {review.clip_index + 1} bị đánh dấu hai lần."
            )
        seen_clips.add(review.clip_index)
        scene = scene_of(review.clip_index)
        reviews.append(
            {
                "clip_index": review.clip_index,
                "scene_id": scene,
                "verdict": review.verdict,
                "reason_codes": review.reason_codes,
                "note": review.note,
            }
        )
        events.append(
            BatchEvent(
                kind="scene_verdict" if review.verdict else "scene_note",
                clip_index=review.clip_index,
                at_ms=spans[review.clip_index][0],
                scene_ref=scene,
                verdict=review.verdict,
                reason_codes=review.reason_codes,
                reason_text=review.note,
                before={"scene_id": scene},
                after={"verdict": review.verdict} if review.verdict else {"note": review.note},
            )
        )

    edits: list[dict[str, Any]] = []
    seen_texts: set[int] = set()
    for edit in body.text_edits:
        if edit.index >= len(texts):
            raise BatchProblem("batch_invalid", f"Video không có chữ số {edit.index + 1} để sửa.")
        if edit.index in seen_texts:
            raise BatchProblem("batch_invalid", f"Chữ số {edit.index + 1} bị sửa hai lần.")
        seen_texts.add(edit.index)
        current = str(texts[edit.index].get("text", ""))
        edits.append({"index": edit.index, "before": current, "text": edit.text, "note": edit.note})
        start = texts[edit.index].get("start_ms")
        events.append(
            BatchEvent(
                kind="text_edit",
                at_ms=int(start) if isinstance(start, int) else None,
                target_ref=f"overlay:{edit.index}",
                reason_text=edit.note,
                before={"text": current},
                after={"text": edit.text},
            )
        )

    notes: list[dict[str, Any]] = []
    for mark in sorted(body.marks, key=lambda m: m.at_ms):
        index = mark.clip_index
        if index is None:
            index = next((i for i, (a, b) in enumerate(spans) if a <= mark.at_ms < b), None)
            if index is None:
                raise BatchProblem(
                    "batch_invalid",
                    f"Mốc {mark.at_ms // 1000} giây nằm ngoài video "
                    f"(video dài {total // 1000} giây).",
                )
        elif index >= len(clips):
            raise BatchProblem(
                "batch_invalid", f"Video chỉ có {len(clips)} cảnh, không có cảnh số {index + 1}."
            )
        scene = scene_of(index)
        notes.append(
            {"at_ms": mark.at_ms, "clip_index": index, "scene_id": scene, "text": mark.text}
        )
        events.append(
            BatchEvent(
                kind="timed_note",
                clip_index=index,
                at_ms=mark.at_ms,
                scene_ref=scene,
                reason_text=mark.text,
                before={"scene_id": scene},
                after={"note": mark.text},
            )
        )

    if body.whole_note:
        events.append(
            BatchEvent(
                kind="whole_note",
                reason_text=body.whole_note,
                after={"note": body.whole_note},
            )
        )
    batch = {
        "batch_id": str(batch_id),
        "scene_reviews": reviews,
        "text_edits": edits,
        "marks": notes,
        "whole_note": body.whole_note,
    }
    return BatchPlan(batch, events)


# ------------------------------------------------------------------ the rewrite reads the batch


@dataclass(frozen=True)
class BatchRevision:
    """What the rewrite job takes from the batch it carries (`payload["revision_batch"]`).

    `pinned`: every scene of the old version except the ones marked "Đổi" or "Bỏ" and the ones
    with only a note, put first in the shortlist (a scene the owner did not mark is kept without
    saying so). `excluded`: scenes marked "Đổi" or "Bỏ", never in the shortlist. A scene with a
    note and no verdict is neither. `prompt`: the compact marks the AI reads
    (prompts.SCENE_REVIEW_RULE); its `keep_scene_ids` are the scenes that must stay: "Hợp" ones
    and, unless the batch has a note on the whole video, the ones not marked."""

    pinned: tuple[uuid.UUID, ...]
    excluded: frozenset[uuid.UUID]
    prompt: dict[str, Any]


def batch_of_payload(payload: Mapping[str, Any]) -> Mapping[str, Any] | None:
    """The batch a revision job carries, or None (a plain "Yêu cầu sửa" or QC revision)."""
    raw = payload.get("revision_batch")
    return raw if isinstance(raw, dict) and raw else None


def _uuid_or_none(raw: object) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(raw)) if raw else None
    except ValueError:
        return None


def _clock(at_ms: int) -> str:
    return f"{at_ms // 60_000:02d}:{at_ms // 1000 % 60:02d}"


def _int(raw: object) -> int | None:
    return raw if isinstance(raw, int) and not isinstance(raw, bool) else None


def _clip_ms(clip: Mapping[str, Any]) -> int:
    first, last = _int(clip.get("source_in_ms")), _int(clip.get("source_out_ms"))
    return max(0, last - first) if first is not None and last is not None else 0


def revision_from_batch(
    batch: Mapping[str, Any],
    previous_clips: Sequence[Mapping[str, Any]],
    *,
    floor_ms: int | None = None,
) -> BatchRevision:
    """Pins, exclusions and the compact prompt data of one batch. `previous_clips`: the clips of
    the version being fixed (their lengths tell how much a "Bỏ" takes off). `floor_ms`: the
    shortest total the video format allows; the duration asked for never goes under it."""
    lengths = {str(c.get("scene_id")): _clip_ms(c) for c in previous_clips if c.get("scene_id")}
    hop: list[uuid.UUID] = []
    excluded: set[uuid.UUID] = set()
    marked: set[uuid.UUID] = set()  # scenes the owner wrote anything on
    removed = 0
    reviews: list[dict[str, Any]] = []
    for item in batch.get("scene_reviews") or []:
        if not isinstance(item, Mapping):
            continue
        verdict = item.get("verdict")
        verdict = verdict if verdict in ("hop", "doi", "bo") else None
        raw_note = item.get("note")
        note = raw_note.strip() if isinstance(raw_note, str) else ""
        if verdict is None and not note:
            continue
        scene = _uuid_or_none(item.get("scene_id"))
        if scene is not None:
            marked.add(scene)
        if scene is not None and verdict == "hop":
            hop.append(scene)
        elif scene is not None and verdict in ("doi", "bo"):
            excluded.add(scene)
            if verdict == "bo":
                removed += lengths.get(str(scene), 0)
        codes = [c for c in item.get("reason_codes") or [] if isinstance(c, str)]
        reviews.append(
            {
                "clip_index": _int(item.get("clip_index")),
                "scene_id": str(scene) if scene is not None else None,
                "verdict": verdict,
                **({"reason_codes": codes} if codes else {}),
                **({"note": note} if note else {}),
            }
        )
    whole = batch.get("whole_note")
    whole = whole.strip() if isinstance(whole, str) else ""
    # Every scene of the old version stays, except the ones to change or take out; a note alone
    # does not pin. Held hard (keep_scene_ids): "Hợp", and the unmarked ones unless the owner
    # wrote a note on the whole video (then the AI may change them, with a reason).
    older = [s for c in previous_clips if (s := _uuid_or_none(c.get("scene_id"))) is not None]
    unmarked = [s for s in older if s not in marked]
    pinned = tuple(
        dict.fromkeys(
            s for s in [*older, *hop] if s not in excluded and (s in hop or s not in marked)
        )
    )
    keep = [s for s in pinned if s in hop or (not whole and s in unmarked)]
    prompt: dict[str, Any] = {}
    if reviews:
        prompt["scene_reviews"] = reviews
    if keep:
        prompt["keep_scene_ids"] = [str(s) for s in keep]
    edits = [
        {
            "index": e["index"],
            **({"before": e["before"]} if isinstance(e.get("before"), str) else {}),
            "text": e["text"],
            **({"note": e["note"]} if e.get("note") else {}),
        }
        for e in batch.get("text_edits") or []
        if isinstance(e, Mapping)
        and _int(e.get("index")) is not None
        and isinstance(e.get("text"), str)
    ]
    if edits:
        prompt["text_edits"] = edits
    marks = [
        {
            "at": _clock(at),
            "clip_index": _int(m.get("clip_index")),
            "scene_id": m.get("scene_id"),
            "text": m["text"],
        }
        for m in batch.get("marks") or []
        if isinstance(m, Mapping)
        and (at := _int(m.get("at_ms"))) is not None
        and isinstance(m.get("text"), str)
    ]
    if marks:
        prompt["marks"] = marks
    if whole:
        prompt["whole_note"] = whole
    if removed:
        total = sum(lengths.values())
        target = max(total - removed, floor_ms or 0)
        prompt["duration"] = {
            "previous_ms": total,
            "removed_ms": removed,
            "target_ms": target,
            "tolerance_ms": DURATION_TOLERANCE_MS,
            # Under the shortest length of the video format after the "Bỏ": scenes may be added.
            **({"add_ms": target - (total - removed)} if target > total - removed else {}),
        }
    return BatchRevision(pinned, frozenset(excluded), prompt)


COMPENSATION_REASON = "Thêm cảnh để đủ thời lượng tối thiểu sau khi bỏ cảnh."


def kept_scene_problems(
    prompt: Mapping[str, Any], scene_ids: Sequence[str], *, available: Collection[str]
) -> list[str]:
    """Problems of an answer that dropped a scene the batch holds (`keep_scene_ids`): the repair
    asks for them back, once. A held scene that is no longer in the shortlist (`available`) is
    not demanded."""
    shown = set(scene_ids)
    lost = [
        s
        for s in prompt.get("keep_scene_ids") or []
        if isinstance(s, str) and s in available and s not in shown
    ]
    if not lost:
        return []
    return [
        "scene_reviews: scenes the editor kept are missing from the timeline ("
        + ", ".join(lost)
        + "); put them back (scene_reviews.keep_scene_ids). Only scenes outside that list may be "
        "replaced; a scene added to make up the length must not replace a kept one"
    ]


def scene_change_reasons(
    prompt: Mapping[str, Any],
    previous_clips: Sequence[Mapping[str, Any]],
    new_scene_ids: Sequence[str],
    editor_notes: Sequence[Any],
) -> dict[str, str]:
    """A reason, in words staff read, for each scene the AI changed that the owner did not mark
    "Đổi" or "Bỏ": a scene of the old version that is gone (the model's own note about it when it
    names the scene, else what the owner wrote: the note on the scene or on the whole video) and,
    after a "Bỏ" that left the video under its shortest length, the scenes added to make it up."""
    reviews = {
        str(item["scene_id"]): item
        for item in prompt.get("scene_reviews") or []
        if isinstance(item, Mapping) and item.get("scene_id")
    }
    notes = [n.strip() for n in editor_notes if isinstance(n, str) and is_display_safe(n)]
    whole = prompt.get("whole_note")
    present = set(new_scene_ids)
    reasons: dict[str, str] = {}
    for index, clip in enumerate(previous_clips):
        scene = str(clip.get("scene_id"))
        review = reviews.get(scene) or {}
        if scene in present or scene in reasons or review.get("verdict") in ("hop", "doi", "bo"):
            continue
        number = re.compile(rf"cảnh\s*{index + 1}(?!\d)", re.IGNORECASE)
        own = next((n for n in notes if number.search(n)), None)
        note = review.get("note")
        if own is not None:
            reasons[scene] = own
        elif isinstance(note, str) and note.strip() and is_display_safe(note):
            reasons[scene] = note.strip()
        elif isinstance(whole, str) and whole.strip() and is_display_safe(whole):
            reasons[scene] = f"Theo góp ý chung của bạn: “{whole.strip()}”."
        elif isinstance(whole, str) and whole.strip():
            reasons[scene] = "Theo góp ý chung của bạn."
        else:
            reasons[scene] = notes[0] if notes else "AI đã đổi cảnh này khi viết lại."
    duration = prompt.get("duration")
    if isinstance(duration, Mapping) and duration.get("add_ms"):
        old = {str(c.get("scene_id")) for c in previous_clips}
        for scene in new_scene_ids:
            if scene not in old:
                reasons.setdefault(scene, COMPENSATION_REASON)
    return reasons


# ---------------------------------------- what the person set stays after the rewrite (K2fix-2b)

# Stable codes of what the merge below could not keep, or of a note the house rules undid. Each is
# shown to staff as a Vietnamese sentence (RevisionWarning.message), never as the code.
WARN_USER_TEXT_NOT_KEPT = "user_text_not_kept"
WARN_CLIP_EDITS_NOT_KEPT = "clip_edits_not_kept"
WARN_CLIP_EDITS_NOT_RESTORED = "clip_edits_not_restored"
WARN_FEEDBACK_OVERRIDDEN = "feedback_overridden_by_house_rule"

# The effect fields of a held scene that the rewrite gives back as the person left them, in groups
# that are checked together (a focus needs its motion). Not here: the layout, the panels and the
# labels (they bring other scenes along), `numeral` and `tick` (set again by code from the beats)
# and the transitions (put back apart, only for a pair of scenes that did not change).
_RESTORED_CLIP_FIELDS: tuple[tuple[str, ...], ...] = (
    ("motion", "focus"),
    ("look",),
    ("sticker",),
    ("steam",),
    ("glass_tag",),
    ("placements",),
    ("steam_open_ms",),
    ("annotations",),
    ("overlay_3d",),
)
TEXT_MATCH_WINDOW_MS = 3000  # a text with the same role this close in time is "the same text"
_TEXT_KEPT_FIELDS = ("placement", "look", "accent", "origin")


@dataclass(frozen=True)
class RevisionWarning:
    """Something staff should know about a rewrite: `code` is stable, `message` is Vietnamese.
    `event_kind` and `at_ms` tell which feedback event a "not applied" is about."""

    code: str
    message: str
    clip_index: int | None = None
    at_ms: int | None = None
    event_kind: str | None = None
    target_ref: str | None = None

    def to_json(self) -> dict[str, Any]:
        data: dict[str, Any] = {"code": self.code, "message": self.message}
        for key in ("clip_index", "at_ms", "event_kind", "target_ref"):
            value = getattr(self, key)
            if value is not None:
                data[key] = value
        return data


@dataclass(frozen=True)
class BatchKeep:
    """What a batch rewrite keeps of the version it fixes: its stored data, the scenes held
    (`BatchRevision.pinned`, as text), the wordings the batch asked for (text index -> wording) and
    the notes at a second (at_ms, text)."""

    previous: Mapping[str, Any]
    pinned: frozenset[str]
    text_edits: tuple[tuple[int, str], ...] = ()
    marks: tuple[tuple[int, str], ...] = ()
    # Texts whose edit carries a note: the note may ask for another look or place, so the old look
    # and place are not given back (the batch decides; a wording alone keeps them).
    noted_edits: frozenset[int] = frozenset()
    # Scenes whose transition the person changed by hand in the old version (`hand_transitions`).
    hand_transitions: frozenset[str] = frozenset()


def keep_from_batch(
    batch: Mapping[str, Any],
    previous: Mapping[str, Any],
    pinned: Collection[uuid.UUID],
    by_hand: Collection[str] = (),
) -> BatchKeep:
    """The `BatchKeep` of one batch; damaged items are skipped, as in `revision_from_batch`."""
    edits = tuple(
        (index, e["text"])
        for e in batch.get("text_edits") or []
        if isinstance(e, Mapping)
        and (index := _int(e.get("index"))) is not None
        and isinstance(e.get("text"), str)
    )
    marks = tuple(
        (at, m["text"])
        for m in batch.get("marks") or []
        if isinstance(m, Mapping)
        and (at := _int(m.get("at_ms"))) is not None
        and isinstance(m.get("text"), str)
    )
    noted = frozenset(
        index
        for e in batch.get("text_edits") or []
        if isinstance(e, Mapping)
        and (index := _int(e.get("index"))) is not None
        and isinstance(e.get("note"), str)
        and e["note"].strip()
    )
    return BatchKeep(
        previous, frozenset(str(s) for s in pinned), edits, marks, noted, frozenset(by_hand)
    )


def _plain(text: str) -> str:
    """`text` as compared for "the same wording": folded case, one space, no edge marks."""
    folded = unicodedata.normalize("NFC", text).casefold()
    return " ".join(folded.split()).strip(' .,!?…"“”')


def _dicts(raw: object) -> list[dict[str, Any]]:
    return [item for item in raw or [] if isinstance(item, dict)] if isinstance(raw, list) else []


def _shown(text: str) -> str:
    """`“text”` when staff may read it, else a plain stand-in."""
    return f"“{text}”" if is_display_safe(text) else "một chữ"


def _is_user_text(raw: Mapping[str, Any]) -> bool:
    return raw.get("origin") == "user" or any(raw.get(k) is not None for k in _TEXT_KEPT_FIELDS)


_UNMATCHED = 10**9


def _assign(cost: list[list[int]]) -> list[int]:
    """Cheapest one-to-one pairing of rows with columns (Hungarian method, rows <= columns):
    the column of each row."""
    rows, cols = len(cost), len(cost[0]) if cost else 0
    inf = float("inf")
    u, v = [0] * (rows + 1), [0] * (cols + 1)
    owner, way = [0] * (cols + 1), [0] * (cols + 1)
    for row in range(1, rows + 1):
        owner[0] = row
        col0 = 0
        low = [inf] * (cols + 1)
        used = [False] * (cols + 1)
        while True:
            used[col0] = True
            r0, delta, col1 = owner[col0], inf, 0
            for col in range(1, cols + 1):
                if used[col]:
                    continue
                here = cost[r0 - 1][col - 1] - u[r0] - v[col]
                if here < low[col]:
                    low[col], way[col] = here, col0
                if low[col] < delta:
                    delta, col1 = low[col], col
            for col in range(cols + 1):
                if used[col]:
                    u[owner[col]] += int(delta)
                    v[col] -= int(delta)
                else:
                    low[col] -= delta
            col0 = col1
            if owner[col0] == 0:
                break
        while col0:
            owner[col0] = owner[way[col0]]
            col0 = way[col0]
    answer = [0] * rows
    for col in range(1, cols + 1):
        if owner[col]:
            answer[owner[col] - 1] = col - 1
    return answer


def _match_texts(
    old: Sequence[Mapping[str, Any]],
    new: Sequence[TextOverlay],
    wanted: Collection[int],
    wordings: Mapping[int, str],
) -> dict[int, int]:
    """Old text index -> index of the same text in the new version, for the `wanted` ones. One
    pairing for all of them together (not one text after the other): the same wording and role
    first, then the same wording, then the same role at about the same time (within
    TEXT_MATCH_WINDOW_MS); among equals the nearest in time. A new text is the match of one old
    text only, so two texts with the same wording or role are never swapped."""
    rows = sorted(i for i in wanted if 0 <= i < len(old))
    if not rows or not new:
        return {}

    def start(item: Mapping[str, Any]) -> int:
        raw = item.get("start_ms")
        return raw if isinstance(raw, int) else 0

    def price(index: int, n: int) -> int:
        same_words = _plain(new[n].text) == _plain(
            wordings.get(index) or str(old[index].get("text", ""))
        )
        same_role = new[n].style == old[index].get("style")
        gap = abs(new[n].start_ms - start(old[index]))
        if same_words and same_role:
            return min(gap, 99_999)
        if same_words:
            return 100_000 + min(gap, 99_999)
        if same_role and gap <= TEXT_MATCH_WINDOW_MS:
            return 200_000 + gap
        return _UNMATCHED

    # Every row may stay unmatched: one spare column each, at the price of "no match".
    cost = [[price(i, n) for n in range(len(new))] + [_UNMATCHED] * len(rows) for i in rows]
    picked = _assign(cost)
    return {
        i: n
        for i, n in zip(rows, picked, strict=True)
        if n < len(new) and cost[rows.index(i)][n] < _UNMATCHED
    }


def _bounds(clip: VideoClip) -> dict[str, SceneBounds]:
    spans: dict[str, tuple[int, int]] = {}
    for scene, first, last in (
        (clip.scene_id, clip.source_in_ms, clip.source_out_ms),
        *((p.scene_id, p.source_in_ms, p.source_out_ms) for p in clip.panels),
    ):
        low, high = spans.get(scene, (first, last))
        spans[scene] = (min(low, first), max(high, last))
    return {scene: SceneBounds(low, high, "") for scene, (low, high) in spans.items()}


def _restore_clip(
    clip: VideoClip,
    old: Mapping[str, Any],
    text_map: Mapping[int, int],
) -> tuple[VideoClip, list[str]]:
    """`clip` with the effects `old` (the same scene in the version being fixed) had. Each group
    of fields is put back only when the clip stays valid with it. Returns the clip and the names of
    the fields that could not be given back although they were set."""
    context = PlanningContext(pillar="", scenes=_bounds(clip))
    current = clip
    lost: list[str] = []
    for group in _RESTORED_CLIP_FIELDS:
        values: dict[str, Any] = {}
        broken = False
        for name in group:
            value = copy.deepcopy(old.get(name, _CLIP_DEFAULTS[name]))
            if name == "annotations" and isinstance(value, list):
                kept: list[Any] = []
                for annotation in value:
                    ref = annotation.get("text_ref") if isinstance(annotation, dict) else None
                    if ref is None:
                        kept.append(annotation)
                    elif ref in text_map:
                        kept.append({**annotation, "text_ref": text_map[ref]})
                    else:
                        broken = True
                value = kept
            values[name] = value
        try:
            current = validate_output(
                VideoClip, {**current.model_dump(mode="json"), **values}, context
            )
        except ValidationError:
            broken = True
        if broken and any(old.get(name) not in (None, _CLIP_DEFAULTS[name]) for name in group):
            lost.append(group[0])
    return current, lost


def _restore_transition(clip: VideoClip, old: Mapping[str, Any]) -> VideoClip | None:
    """`clip` with the transitions into the next scene that `old` had; None when the clip would
    not stay valid with them."""
    values = {
        "transition_out": old.get("transition_out", clip.transition_out),
        "transition_3d": old.get("transition_3d"),
    }
    try:
        return validate_output(
            VideoClip,
            {**clip.model_dump(mode="json"), **values},
            PlanningContext(pillar="", scenes=_bounds(clip)),
        )
    except ValidationError:
        return None


def hand_transitions(factory: sessionmaker[Session], timeline_id: uuid.UUID) -> frozenset[str]:
    """The scenes whose transition the person changed by hand in this script (a `transition_change`
    event that is applied and not taken back by an `undo`)."""
    with factory() as session:
        events = session.scalars(
            select(FeedbackEvent).where(
                FeedbackEvent.timeline_id == timeline_id,
                FeedbackEvent.kind.in_(("transition_change", "undo")),
            )
        ).all()
        undone = {str((e.after or {}).get("reverted_event_id")) for e in events if e.kind == "undo"}
        return frozenset(
            e.scene_ref
            for e in events
            if e.kind == "transition_change"
            and e.status == "applied"
            and e.scene_ref
            and str(e.id) not in undone
        )


def _visible_at(old_texts: Sequence[Mapping[str, Any]], at_ms: int) -> list[int]:
    """Indexes of the texts of the old version that show at `at_ms`."""
    return [
        n
        for n, item in enumerate(old_texts)
        if isinstance(item.get("start_ms"), int)
        and isinstance(item.get("end_ms"), int)
        and item["start_ms"] <= at_ms < item["end_ms"]
    ]


def restore_user_edits(
    timeline: Timeline, keep: BatchKeep
) -> tuple[Timeline, list[RevisionWarning], dict[int, int], frozenset[int]]:
    """`timeline` (the AI's answer to a batch) with what the person set kept, by code, after the
    answer, whatever the AI wrote. (1) A held scene: the effects, placements and annotations the
    scene had. (2) A text with a placement, look, accent or the mark "typed by a person" (or one an
    annotation points at): found in the answer by the same wording (or the wording the batch asked
    for) or the same role at about the same time, and given back those fields; the wording the AI
    or the batch gave is never touched. What cannot be matched or fitted is reported, never
    dropped silently. A scene or text the batch asked to change (Đổi, Bỏ, a note, a typed wording)
    is not a held scene: the batch decides there; so is a text whose edit carries a note (it may ask
    for another look or place).

    The third value is the pairing of the old texts with the new ones (old index -> new index), for
    the texts above and for the ones the batch is about (an edited text, the texts showing at the
    second of a note): `feedback_overridden` reads it."""
    raw_tracks = keep.previous.get("tracks")
    tracks: Mapping[str, Any] = raw_tracks if isinstance(raw_tracks, dict) else {}
    old_clips = _dicts(tracks.get("video"))
    old_texts = _dicts(tracks.get("text"))
    warnings: list[RevisionWarning] = []
    new_clips = list(timeline.tracks.video)
    index_of = {clip.scene_id: n for n, clip in enumerate(new_clips)}
    held = [(n, old) for n, old in enumerate(old_clips) if str(old.get("scene_id")) in keep.pinned]

    wanted = {n for n, old in enumerate(old_texts) if _is_user_text(old)}
    for _, old in held:
        if str(old.get("scene_id")) in index_of:
            wanted |= {
                a["text_ref"]
                for a in _dicts(old.get("annotations"))
                if isinstance(a.get("text_ref"), int) and a["text_ref"] < len(old_texts)
            }
    about = {index for index, _ in keep.text_edits}
    for at_ms, _note in keep.marks:
        about |= set(_visible_at(old_texts, at_ms))
    text_map = _match_texts(old_texts, timeline.tracks.text, wanted | about, dict(keep.text_edits))

    texts = list(timeline.tracks.text)
    for n, old in enumerate(old_texts):
        if not _is_user_text(old):
            continue
        if n not in text_map:
            warnings.append(
                RevisionWarning(
                    WARN_USER_TEXT_NOT_KEPT,
                    f"Chữ {_shown(str(old.get('text', '')))} bạn đã đặt vị trí hoặc kiểu không còn "
                    "trong bản AI viết lại, nên chưa giữ được. Hãy thêm lại chữ này nếu cần.",
                )
            )
            continue
        if n in keep.noted_edits:  # the person's note on this text decides its look and place
            continue
        update: dict[str, Any] = {}
        for name in _TEXT_KEPT_FIELDS:
            value = old.get(name)
            if value is None:
                continue
            try:
                update[name] = Placement.model_validate(value) if name == "placement" else value
            except ValidationError:
                continue
        texts[text_map[n]] = texts[text_map[n]].model_copy(update=update)

    clips = list(new_clips)
    for n, old in held:
        scene = str(old.get("scene_id"))
        if scene not in index_of:
            if old.get("annotations") or old.get("placements"):
                warnings.append(
                    RevisionWarning(
                        WARN_CLIP_EDITS_NOT_KEPT,
                        f"Chú thích hoặc vị trí hiệu ứng bạn đặt ở cảnh {n + 1} không còn vì AI "
                        "đã thay cảnh này khi viết lại.",
                    )
                )
            continue
        at = index_of[scene]
        restored, lost = _restore_clip(new_clips[at], old, text_map)
        clips[at] = restored
        if lost:
            warnings.append(
                RevisionWarning(
                    WARN_CLIP_EDITS_NOT_RESTORED,
                    f"Không giữ lại được một số hiệu ứng, vị trí hoặc chú thích bạn đã đặt ở cảnh "
                    f"{at + 1}: cảnh này được cắt khác so với trước hoặc chữ mà chú thích chỉ "
                    "vào không còn.",
                    clip_index=at,
                )
            )

    # The transition into the next scene: put back for a pair that did not change (both scenes held
    # and the second still right after the first), and for one the person changed by hand whenever
    # the pair is still there. A pair with a scene that was changed, taken out or added is the AI's.
    kept_strong: set[int] = set()
    for n, old in enumerate(old_clips[:-1]):
        scene, after = str(old.get("scene_id")), str(old_clips[n + 1].get("scene_id"))
        pos = index_of.get(scene)
        if pos is None or pos + 1 >= len(new_clips) or new_clips[pos + 1].scene_id != after:
            continue
        by_hand = scene in keep.hand_transitions
        if not (by_hand or (scene in keep.pinned and after in keep.pinned)):
            continue
        restored_pair = _restore_transition(clips[pos], old)
        if restored_pair is None:
            continue
        clips[pos] = restored_pair
        if by_hand and is_strong(restored_pair.transition_out):
            kept_strong.add(pos)

    if clips == new_clips and texts == list(timeline.tracks.text):
        return timeline, warnings, text_map, frozenset(kept_strong)
    changed_timeline = timeline.model_copy(
        update={"tracks": timeline.tracks.model_copy(update={"video": clips, "text": texts})}
    )
    return changed_timeline, warnings, text_map, frozenset(kept_strong)


def _why(name: str, text: str) -> str:
    """What the house rule did to a text, in words staff read."""
    if name == "text_extended":
        needed = f"{reading_ms(text) / 1000:g}".replace(".", ",")
        return f"chữ phải hiện tối thiểu {needed} giây để kịp đọc"
    if name == "text_after_transition":
        return "chữ được dời đến sau lúc chuyển cảnh để không hiện nửa chừng"
    if name == "text_overlap_moved":
        return "chữ bắt đầu muộn hơn để không hiện chồng lên chữ trước"
    if name in ("text_before_cut", "text_cut_short"):
        return "chữ được cho tắt sớm hơn trước khi sang cảnh kế"
    if name == "text_overlap_trimmed":
        return "hai chữ không được trùng vị trí và thời gian, nên một chữ bị rút ngắn"
    if name in ("marker_without_phrase", "marker_softened", "punch_moved"):
        return "cách hiện của chữ được đổi sang kiểu nhẹ hơn cho đúng luật dựng"
    return "hệ thống đã tự chỉnh chữ này cho đúng luật dựng"


def feedback_overridden(
    answer: Timeline,
    final: Timeline,
    fixes: Sequence[str],
    keep: BatchKeep,
    text_map: Mapping[int, int],
) -> list[RevisionWarning]:
    """The events of a batch whose text the house rules changed back. `answer` is what the AI
    wrote, `final` what is stored after the rules (`fixes`: their codes; any code that acts on
    `overlay_N` counts), `text_map` the pairing of the old texts with the new ones. The text a
    note is about is the one showing at its second in the OLD version, found again in the new one;
    an edit of a text (`target_ref` overlay:N) is undone only when a rule changed that text's
    wording. One warning per event; the event stays unresolved."""
    changed: dict[int, str] = {}
    for code in fixes:
        name, _, target = code.partition(":")
        match = re.fullmatch(r"overlay_(\d+)", target)
        if name.endswith("_kept"):  # a warning: the rule left the text as it was
            continue
        if match is not None and int(match.group(1)) < len(final.tracks.text):
            changed.setdefault(int(match.group(1)), name)
    raw_tracks = keep.previous.get("tracks")
    old_texts = _dicts(raw_tracks.get("text")) if isinstance(raw_tracks, dict) else []
    asked: list[tuple[str, int | None, str | None, list[int], str]] = [
        ("timed_note", at_ms, None, _visible_at(old_texts, at_ms), "Góp ý lúc {s} giây")
        for at_ms, _note in keep.marks
    ] + [
        ("text_edit", None, f"overlay:{index}", [index], f"Góp ý về chữ số {index + 1}")
        for index, _wording in keep.text_edits
    ]
    found: list[RevisionWarning] = []
    for kind, at_ms, target_ref, olds, opening in asked:
        if kind == "text_edit":
            # The edit asked for a wording: only a house fix that changes the wording undoes it
            # (one that moves the time, the look or the place leaves it done).
            hit = text_map.get(olds[0])
            if hit is None or hit >= min(len(answer.tracks.text), len(final.tracks.text)):
                continue
            if answer.tracks.text[hit].text == final.tracks.text[hit].text:
                continue
            why = "hệ thống đã sửa lại câu chữ của chữ này cho đúng luật dựng"
        else:
            hit = next((text_map[i] for i in olds if text_map.get(i) in changed), None)
            if hit is None or hit >= len(answer.tracks.text):
                continue
            why = _why(changed[hit], final.tracks.text[hit].text)
        seconds = f"{(at_ms or 0) / 1000:g}".replace(".", ",")
        found.append(
            RevisionWarning(
                WARN_FEEDBACK_OVERRIDDEN,
                f"{opening.format(s=seconds)} chưa áp được: {why}.",
                at_ms=at_ms,
                event_kind=kind,
                target_ref=target_ref,
            )
        )
    return found


def settle_batch(
    factory: sessionmaker[Session],
    batch_id: object,
    status: str,
    result_timeline_id: uuid.UUID | None = None,
    not_applied: Sequence[RevisionWarning] = (),
) -> int:
    """Move the still-`sent` events of one batch to `resolved` (with the new script) or `failed`;
    the number of rows moved. Rows in any other state are left as they are, so a second call
    (a retried job) changes nothing.

    `not_applied`: notes the house rules undid in the new script (feedback_overridden). Their
    events are not "resolved": they go back to `pending` (noted, not done; the table has no CHECK on
    the status) with the new script and the reason in `after`."""
    batch = _uuid_or_none(batch_id)
    if batch is None:
        return 0
    held = 0
    with factory() as session:
        if status == "resolved":
            for item in not_applied:
                query = select(FeedbackEvent).where(
                    FeedbackEvent.batch_id == batch,
                    FeedbackEvent.status == "sent",
                    FeedbackEvent.kind == item.event_kind,
                )
                if item.target_ref is not None:
                    query = query.where(FeedbackEvent.target_ref == item.target_ref)
                else:
                    query = query.where(FeedbackEvent.at_ms == item.at_ms)
                rows = session.scalars(query).all()
                for row in rows:
                    row.status = "pending"
                    row.result_timeline_id = result_timeline_id
                    row.after = {**(row.after or {}), "not_applied": item.code}
                    held += 1
            session.flush()
        moved = session.execute(
            update(FeedbackEvent)
            .where(FeedbackEvent.batch_id == batch, FeedbackEvent.status == "sent")
            .values(status=status, result_timeline_id=result_timeline_id)
        )
        session.commit()
        return held + int(moved.rowcount or 0)  # type: ignore[attr-defined]
