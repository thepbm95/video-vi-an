"""What a clip that is not real footage says about itself (phase B, W2).

`source_videos.origin` is NULL for real footage and a `SourceOrigin` for a clip an AI or an
animation made. One label and the warnings staff read are kept here for every kind, so the clip
list, the import result and a later animation step say the same words. The words are Vietnamese
and pass the banned-word filter (a test pins that).
"""

from vian_studio.domain.enums import SourceOrigin

__all__ = [
    "AI_NOT_EVIDENCE",
    "ANIMATED_NOTE",
    "ORIGIN_LABELS",
    "VEO_MARK_WARNING",
    "origin_label",
    "origin_warnings",
]

VEO_MARK_WARNING = (
    'Clip từ Flow có chữ nhỏ mờ "Veo" ở góc dưới bên phải: hãy xem kỹ trước khi dùng, '
    "vì chữ này sẽ hiện trong video."
)
AUDIO_REMOVED = "Tiếng của clip đã được cắt khi nhập vào kho."
ANIMATED_NOTE = "Cảnh này do máy tự dựng từ thực đơn và thông tin quán, không phải cảnh quay thật."
AI_NOT_EVIDENCE = "Đây không phải cảnh thật của quán: không dùng để nói về món hay lời hứa nào."

ORIGIN_LABELS: dict[str, str] = {
    SourceOrigin.FLOW.value: "Cảnh do AI tạo",
    SourceOrigin.ANIMATED.value: "Cảnh hoạt hoạ do máy dựng",
}
_WARNINGS: dict[str, tuple[str, ...]] = {
    SourceOrigin.FLOW.value: (VEO_MARK_WARNING, AUDIO_REMOVED, AI_NOT_EVIDENCE),
    SourceOrigin.ANIMATED.value: (ANIMATED_NOTE, AI_NOT_EVIDENCE),
}


def origin_label(origin: str | None) -> str | None:
    """The label shown on a clip that is not real footage; None for real footage."""
    return ORIGIN_LABELS.get(origin) if origin else None


def origin_warnings(origin: str | None) -> list[str]:
    """What staff must know about such a clip before using it (empty for real footage)."""
    return list(_WARNINGS.get(origin, ())) if origin else []
