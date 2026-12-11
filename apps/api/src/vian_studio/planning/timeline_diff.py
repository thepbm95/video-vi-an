"""What a rewrite or a redo changed against the version it came from (phase B, E3).

Pure comparison of two stored scripts (`Timeline.data`): scenes (added, taken out, moved, cut
elsewhere), texts (added, taken out, reworded, retimed), the transition after each kept scene and
the effects of each kept scene. Every change carries a sentence in Vietnamese; the raw values stay
next to it so the screen can show its own labels. Scenes are matched by id, so a scene that only
shifted because another was removed is not reported as moved.
"""

from collections.abc import Callable, Mapping, Sequence
from typing import Any, Literal

from pydantic import BaseModel

from vian_studio.planning.timeline_edit import TRANSITION_LABELS

# Effect fields of a clip that a rewrite may change, with their default (what "none" stores as).
EFFECT_FIELDS: dict[str, tuple[str, Any]] = {
    "motion": ("chuyển động", "none"),
    "look": ("màu phim", "none"),
    "focus": ("điểm nhấn của hình", None),
    "layout": ("cách chia khung", "single"),
    "sticker": ("hình dán", "none"),
    "steam": ("hơi nóng", False),
    "glass_tag": ("thẻ tên món", False),
}
_FIELD_TITLES = {name: label.capitalize() for name, (label, _) in EFFECT_FIELDS.items()}
STYLE_NAMES = {"hook_primary": "chữ mở đầu", "body": "chữ nội dung", "cta": "chữ kêu gọi"}
COPY_FIELDS = {"title": "Tiêu đề", "hook": "Chữ mở đầu", "caption": "Chú thích"}


class SourceSpan(BaseModel):
    start_ms: int
    end_ms: int


class SceneChange(BaseModel):
    change: Literal["added", "removed", "moved", "trimmed"]
    scene_id: str
    # Places in the version before / the new one, counted from 0 (None where the scene is not).
    old_index: int | None = None
    new_index: int | None = None
    old_span: SourceSpan | None = None
    new_span: SourceSpan | None = None
    keyframe_url: str | None = None
    message: str
    # Why the AI changed a scene the owner did not mark (a batch rewrite); None when not recorded.
    reason: str | None = None


class TransitionChange(BaseModel):
    scene_id: str
    old_index: int
    new_index: int
    before: str
    after: str
    before_label: str
    after_label: str
    message: str


class EffectChange(BaseModel):
    scene_id: str
    old_index: int
    new_index: int
    field: str
    field_label: str
    before: Any = None
    after: Any = None
    message: str


class TextState(BaseModel):
    text: str
    start_ms: int
    end_ms: int


class TextChange(BaseModel):
    change: Literal["added", "removed", "edited", "retimed"]
    style: str
    before: TextState | None = None
    after: TextState | None = None
    message: str


class FieldChange(BaseModel):
    field: str
    field_label: str
    before: str | None = None
    after: str | None = None
    message: str


class TimelineDiff(BaseModel):
    scenes: list[SceneChange] = []
    texts: list[TextChange] = []
    transitions: list[TransitionChange] = []
    effects: list[EffectChange] = []
    fields: list[FieldChange] = []

    @property
    def total(self) -> int:
        return (
            len(self.scenes)
            + len(self.texts)
            + len(self.transitions)
            + len(self.effects)
            + len(self.fields)
        )


def _video(data: Mapping[str, Any]) -> list[dict[str, Any]]:
    tracks = data.get("tracks")
    clips = tracks.get("video") if isinstance(tracks, dict) else None
    return [c for c in clips or [] if isinstance(c, dict)]


def _texts(data: Mapping[str, Any]) -> list[dict[str, Any]]:
    tracks = data.get("tracks")
    texts = tracks.get("text") if isinstance(tracks, dict) else None
    return [t for t in texts or [] if isinstance(t, dict)]


def _span(clip: Mapping[str, Any]) -> SourceSpan:
    return SourceSpan(
        start_ms=int(clip.get("source_in_ms", 0)), end_ms=int(clip.get("source_out_ms", 0))
    )


def _pairs(old: Sequence[dict[str, Any]], new: Sequence[dict[str, Any]]) -> list[tuple[int, int]]:
    """(old index, new index) of the clips both versions use; the k-th use of a scene in one
    version pairs with the k-th use in the other."""
    unused: dict[str, list[int]] = {}
    for index, clip in enumerate(old):
        unused.setdefault(str(clip.get("scene_id")), []).append(index)
    pairs: list[tuple[int, int]] = []
    for index, clip in enumerate(new):
        waiting = unused.get(str(clip.get("scene_id")))
        if waiting:
            pairs.append((waiting.pop(0), index))
    return pairs


def _stay_in_order(pairs: Sequence[tuple[int, int]]) -> set[int]:
    """The old indices of the longest run of pairs whose order did not change; the other kept
    scenes are the ones that moved. `pairs` come in the order of the new version."""
    best: list[list[int]] = []
    for position, (old_index, _) in enumerate(pairs):
        chain = [old_index]
        for earlier in range(position):
            if pairs[earlier][0] < old_index and len(best[earlier]) + 1 > len(chain):
                chain = [*best[earlier], old_index]
        best.append(chain)
    longest: list[int] = max(best, key=lambda chain: len(chain), default=[])
    return set(longest)


def diff_timelines(
    old: Mapping[str, Any],
    new: Mapping[str, Any],
    keyframe_url: Callable[[str], str | None] = lambda _scene: None,
    reasons: Mapping[str, str] | None = None,
) -> TimelineDiff:
    """Everything that differs between the stored script `old` and its rewrite `new`.
    `reasons`: scene id -> why the AI changed it (`validation_report["revision_scene_reasons"]`),
    set on the scene changes that name it."""
    old_clips, new_clips = _video(old), _video(new)
    pairs = _pairs(old_clips, new_clips)
    out = TimelineDiff()
    out.scenes = _scene_changes(old_clips, new_clips, pairs, keyframe_url)
    for change in out.scenes:
        if reasons and change.change in ("removed", "added") and change.scene_id in reasons:
            change.reason = reasons[change.scene_id]
    for old_index, new_index in pairs:
        before, after = old_clips[old_index], new_clips[new_index]
        scene = str(after.get("scene_id"))
        out.transitions += _transition_change(scene, old_index, new_index, before, after)
        out.effects += _effect_changes(scene, old_index, new_index, before, after)
    out.texts = _text_changes(_texts(old), _texts(new))
    for field, title in COPY_FIELDS.items():
        was, now = old.get(field), new.get(field)
        if was != now:
            out.fields.append(
                FieldChange(
                    field=field,
                    field_label=title,
                    before=str(was) if was is not None else None,
                    after=str(now) if now is not None else None,
                    message=f"{title} đã đổi.",
                )
            )
    return out


def _scene_changes(
    old: Sequence[dict[str, Any]],
    new: Sequence[dict[str, Any]],
    pairs: Sequence[tuple[int, int]],
    keyframe_url: Callable[[str], str | None],
) -> list[SceneChange]:
    changes: list[tuple[int, int, SceneChange]] = []  # sorted by place in the new video
    matched_old = {o for o, _ in pairs}
    matched_new = {n for _, n in pairs}
    for index, clip in enumerate(old):
        if index not in matched_old:
            scene = str(clip.get("scene_id"))
            changes.append(
                (
                    index,
                    0,
                    SceneChange(
                        change="removed",
                        scene_id=scene,
                        old_index=index,
                        old_span=_span(clip),
                        keyframe_url=keyframe_url(scene),
                        message=f"Cảnh {index + 1} của bản trước đã được bỏ.",
                    ),
                )
            )
    for index, clip in enumerate(new):
        if index not in matched_new:
            scene = str(clip.get("scene_id"))
            changes.append(
                (
                    index,
                    1,
                    SceneChange(
                        change="added",
                        scene_id=scene,
                        new_index=index,
                        new_span=_span(clip),
                        keyframe_url=keyframe_url(scene),
                        message=f"Cảnh {index + 1} là cảnh mới, bản trước không có.",
                    ),
                )
            )
    in_order = _stay_in_order(pairs)
    for old_index, new_index in pairs:
        before, after = old[old_index], new[new_index]
        scene = str(after.get("scene_id"))
        if old_index not in in_order:
            changes.append(
                (
                    new_index,
                    2,
                    SceneChange(
                        change="moved",
                        scene_id=scene,
                        old_index=old_index,
                        new_index=new_index,
                        keyframe_url=keyframe_url(scene),
                        message=(
                            f"Cảnh {old_index + 1} của bản trước nay đứng ở vị trí {new_index + 1}."
                        ),
                    ),
                )
            )
        if _span(before) != _span(after):
            changes.append(
                (
                    new_index,
                    3,
                    SceneChange(
                        change="trimmed",
                        scene_id=scene,
                        old_index=old_index,
                        new_index=new_index,
                        old_span=_span(before),
                        new_span=_span(after),
                        keyframe_url=keyframe_url(scene),
                        message=f"Cảnh {new_index + 1} được cắt đoạn khác của clip gốc.",
                    ),
                )
            )
    changes.sort(key=lambda item: (item[0], item[1]))
    return [change for _, _, change in changes]


def _transition_change(
    scene: str, old_index: int, new_index: int, before: Mapping[str, Any], after: Mapping[str, Any]
) -> list[TransitionChange]:
    was = str(before.get("transition_out", "cut"))
    now = str(after.get("transition_out", "cut"))
    if was == now:
        return []
    was_label = TRANSITION_LABELS.get(was, "kiểu khác")
    now_label = TRANSITION_LABELS.get(now, "kiểu khác")
    return [
        TransitionChange(
            scene_id=scene,
            old_index=old_index,
            new_index=new_index,
            before=was,
            after=now,
            before_label=was_label,
            after_label=now_label,
            message=f"Chuyển cảnh sau cảnh {new_index + 1}: {was_label} đổi thành {now_label}.",
        )
    ]


def _effect_message(label: str, number: int, was: Any, now: Any, default: Any) -> str:
    if was == default:
        return f"Cảnh {number}: thêm {label}."
    if now == default:
        return f"Cảnh {number}: bỏ {label}."
    return f"Cảnh {number}: đổi {label}."


def _effect_changes(
    scene: str, old_index: int, new_index: int, before: Mapping[str, Any], after: Mapping[str, Any]
) -> list[EffectChange]:
    changes: list[EffectChange] = []
    for field, (label, default) in EFFECT_FIELDS.items():
        was, now = before.get(field, default), after.get(field, default)
        if was == now:
            continue
        changes.append(
            EffectChange(
                scene_id=scene,
                old_index=old_index,
                new_index=new_index,
                field=field,
                field_label=_FIELD_TITLES[field],
                before=was,
                after=now,
                message=_effect_message(label, new_index + 1, was, now, default),
            )
        )
    return changes


def _state(text: Mapping[str, Any]) -> TextState:
    return TextState(
        text=str(text.get("text", "")),
        start_ms=int(text.get("start_ms", 0)),
        end_ms=int(text.get("end_ms", 0)),
    )


def _text_changes(old: Sequence[dict[str, Any]], new: Sequence[dict[str, Any]]) -> list[TextChange]:
    """Texts that read the same pair up (a different time is "retimed"); of the rest, those of
    the same role pair up in order ("edited"); what is left is added or taken out."""
    changes: list[TextChange] = []
    left_old = list(range(len(old)))
    left_new = list(range(len(new)))
    for new_index in list(left_new):  # the same words in the same role
        for old_index in left_old:
            same = old[old_index].get("style") == new[new_index].get("style")
            if same and old[old_index].get("text") == new[new_index].get("text"):
                left_old.remove(old_index)
                left_new.remove(new_index)
                was, now = _state(old[old_index]), _state(new[new_index])
                if was != now:
                    name = STYLE_NAMES.get(str(new[new_index].get("style")), "chữ")
                    changes.append(
                        TextChange(
                            change="retimed",
                            style=str(new[new_index].get("style")),
                            before=was,
                            after=now,
                            message=f"{name.capitalize()} “{now.text}” đổi thời điểm hiện.",
                        )
                    )
                break
    for new_index in list(left_new):  # reworded: the next unpaired text of the same role
        style = new[new_index].get("style")
        partner = next((o for o in left_old if old[o].get("style") == style), None)
        if partner is None:
            continue
        left_old.remove(partner)
        left_new.remove(new_index)
        name = STYLE_NAMES.get(str(style), "chữ")
        changes.append(
            TextChange(
                change="edited",
                style=str(style),
                before=_state(old[partner]),
                after=_state(new[new_index]),
                message=f"{name.capitalize()} đã viết lại.",
            )
        )
    for new_index in left_new:
        style = str(new[new_index].get("style"))
        name = STYLE_NAMES.get(style, "chữ")
        changes.append(
            TextChange(
                change="added",
                style=style,
                after=_state(new[new_index]),
                message=f"Thêm {name} “{_state(new[new_index]).text}”.",
            )
        )
    for old_index in left_old:
        style = str(old[old_index].get("style"))
        name = STYLE_NAMES.get(style, "chữ")
        changes.append(
            TextChange(
                change="removed",
                style=style,
                before=_state(old[old_index]),
                message=f"Bỏ {name} “{_state(old[old_index]).text}”.",
            )
        )
    return changes
