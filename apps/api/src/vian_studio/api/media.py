"""Registered media: opaque asset ids -> files under the data root, and HTTP byte ranges.

An asset id names a database row, never a path. Grammar (anything else is "not found"):

    source-<uuid>                  the imported source video
    render-<uuid>-preview|review   draft.mp4 / final.mp4 of a render
    tts-<uuid>                     a stored voice-over
    music-<uuid>                   a music library track
    keyframe-<scene uuid>-<n>      the n-th keyframe (1-based) of a scene
    sample-<voice profile uuid>    a voice profile's listening sample
    map-<uuid>                     the saved restaurant map (Cài đặt > Thông tin nhà hàng)

The row supplies a data-root-relative path; it is re-resolved with `resolve_under_data_root`
(which follows symlinks and refuses anything outside the root) and must be a regular file with a
known media extension.
"""

import re
import uuid
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy.orm import Session, sessionmaker

from vian_studio.brand.restaurant import MAP_DIR, load_restaurant_info
from vian_studio.config import Settings, resolve_under_data_root
from vian_studio.domain.errors import UnsafePathError
from vian_studio.models import MusicAsset, RenderJob, Scene, SourceVideo, TtsAsset, VoiceProfile

_UUID = r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
_ASSET_ID = re.compile(
    rf"(source|render|tts|music|keyframe|sample|map)-({_UUID})(?:-([a-z0-9]{{1,8}}))?"
)

CONTENT_TYPES: dict[str, str] = {
    ".mp4": "video/mp4",
    ".m4v": "video/mp4",
    ".mov": "video/quicktime",
    ".webm": "video/webm",
    ".mkv": "video/x-matroska",
    ".webp": "image/webp",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".mp3": "audio/mpeg",
    ".wav": "audio/wav",
    ".m4a": "audio/mp4",
    ".aac": "audio/aac",
    ".ogg": "audio/ogg",
    ".opus": "audio/ogg",
    ".flac": "audio/flac",
}
_RENDER_FILES = {"preview": "draft.mp4", "review": "final.mp4"}


@dataclass(frozen=True)
class MediaFile:
    path: Path
    content_type: str
    size: int
    mtime_ns: int

    @property
    def etag(self) -> str:
        return f'"{self.size:x}-{self.mtime_ns:x}"'


def _relative_path(session: Session, kind: str, key: uuid.UUID, variant: str | None) -> str | None:
    if kind == "source":
        row = session.get(SourceVideo, key)
        return row.file_path if row is not None and variant is None else None
    if kind == "render":
        if variant not in _RENDER_FILES or session.get(RenderJob, key) is None:
            return None
        return f"renders/{key}/{_RENDER_FILES[variant]}"
    if kind == "tts":
        tts = session.get(TtsAsset, key)
        return tts.audio_path if tts is not None and variant is None else None
    if kind == "music":
        music = session.get(MusicAsset, key)
        return music.file_path if music is not None and variant is None else None
    if kind == "sample":
        profile = session.get(VoiceProfile, key)
        return profile.approved_sample_path if profile is not None and variant is None else None
    if kind == "map":
        info = load_restaurant_info(session)
        if info is None or variant is not None or info.map_upload_id != key.hex:
            return None  # only the map that is saved now
        return f"{MAP_DIR}/{key.hex}.png"
    scene = session.get(Scene, key)  # keyframe
    if scene is None or variant is None or not _ascii_digits(variant):
        return None
    index = int(variant)
    keyframes = list(scene.keyframes or [])
    return str(keyframes[index - 1]) if 1 <= index <= len(keyframes) else None


def resolve_asset(
    factory: sessionmaker[Session], settings: Settings, asset_id: str
) -> MediaFile | None:
    """The file behind `asset_id`, or None when it is unknown, unsafe or missing."""
    match = _ASSET_ID.fullmatch(asset_id)
    if match is None:
        return None
    kind, raw_key, variant = match.groups()
    with factory() as session:
        relative = _relative_path(session, kind, uuid.UUID(raw_key), variant)
    if not relative:
        return None
    try:
        path = resolve_under_data_root(relative, settings=settings)
        content_type = CONTENT_TYPES.get(path.suffix.lower())
        if content_type is None or not path.is_file():
            return None
        stat = path.stat()
    except (UnsafePathError, OSError, ValueError):
        return None
    return MediaFile(path, content_type, stat.st_size, stat.st_mtime_ns)


def media_url(kind: str, key: uuid.UUID | str, variant: str | int | None = None) -> str:
    """The URL of a registered asset (what responses hand to the frontend)."""
    suffix = f"-{variant}" if variant is not None else ""
    return f"/api/media/{kind}-{key}{suffix}"


def _ascii_digits(text: str) -> bool:
    """`str.isdigit` accepts superscripts and other scripts that `int()` then rejects."""
    return text.isascii() and text.isdigit()


class RangeNotSatisfiable(Exception):
    """The Range header is malformed, multi-range, or lies outside the file (HTTP 416)."""


def parse_range(header: str | None, size: int) -> tuple[int, int] | None:
    """Inclusive byte range for a `Range` header, or None to serve the whole file.

    Supports one range: `a-b`, `a-` and the suffix form `-n`. A unit other than `bytes` is
    ignored (RFC 9110). Malformed values, several ranges and unsatisfiable ranges raise
    `RangeNotSatisfiable`; the end is clamped to the file."""
    if header is None:
        return None
    unit, _, spec = header.partition("=")
    if unit.strip().lower() != "bytes":
        return None
    spec = spec.strip()
    if "," in spec:
        raise RangeNotSatisfiable("multiple ranges are not supported")
    first, dash, last = spec.partition("-")
    first, last = first.strip(), last.strip()
    if not dash or not (first or last) or not _ascii_digits(first + last):
        raise RangeNotSatisfiable("malformed range")
    if not first:  # suffix: the last n bytes
        count = int(last)
        if count == 0 or size == 0:
            raise RangeNotSatisfiable("empty suffix range")
        return max(0, size - count), size - 1
    start = int(first)
    end = int(last) if last else size - 1
    if start >= size or end < start:
        raise RangeNotSatisfiable("range outside the file")
    return start, min(end, size - 1)
