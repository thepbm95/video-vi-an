"""Streamed uploads: size and type limits, generated names, stored under the data root.

The client's file name is never used (nor read): the file lands at
`<directory>/<32 hex id>.<extension chosen from the declared content type>` after its first
bytes agree with that type. Uploads are raw request bodies (`Content-Type: video/mp4` ...), so
no multipart parser is involved. Routes hand the returned id (never a path) back to the client.
"""

import re
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path

from fastapi import Request
from starlette.concurrency import run_in_threadpool

from vian_studio.api.errors import ApiError
from vian_studio.config import Settings, resolve_under_data_root

VIDEO_TYPES: Mapping[str, str] = {
    "video/mp4": "mp4",
    "video/quicktime": "mov",
    "video/x-m4v": "m4v",
    "video/webm": "webm",
    "video/x-matroska": "mkv",
}
AUDIO_TYPES: Mapping[str, str] = {
    "audio/mpeg": "mp3",
    "audio/mp3": "mp3",
    "audio/wav": "wav",
    "audio/x-wav": "wav",
    "audio/wave": "wav",
    "audio/mp4": "m4a",
    "audio/x-m4a": "m4a",
    "audio/aac": "aac",
    "audio/ogg": "ogg",
    "audio/flac": "flac",
    "audio/webm": "webm",
}
JSON_TYPES: Mapping[str, str] = {"application/json": "json"}

# Music: what `MusicLibrary` can import (no webm). Voice recordings keep `AUDIO_TYPES`.
MUSIC_TYPES: Mapping[str, str] = {k: v for k, v in AUDIO_TYPES.items() if v != "webm"}

_UPLOAD_ID = re.compile(r"[0-9a-f]{32}")
# QuickTime files may begin with these atoms instead of `ftyp`.
_MOV_ATOMS = (b"moov", b"mdat", b"wide", b"free", b"skip", b"pnot")
_EBML = b"\x1a\x45\xdf\xa3"


def looks_like_video(head: bytes) -> bool:
    """MP4/MOV (`ftyp`, or an old QuickTime atom) or Matroska/WebM (EBML)."""
    return head[4:8] == b"ftyp" or head[4:8] in _MOV_ATOMS or head[:4] == _EBML


def looks_like_audio(head: bytes) -> bool:
    return (
        head[:3] == b"ID3"
        or (len(head) > 1 and head[0] == 0xFF and head[1] & 0xE0 == 0xE0)
        or (head[:4] == b"RIFF" and head[8:12] == b"WAVE")
        or head[:4] in (b"OggS", b"fLaC", _EBML)
        or head[4:8] == b"ftyp"
    )


def looks_like_json(head: bytes) -> bool:
    return head.lstrip()[:1] == b"{"


@dataclass(frozen=True)
class StoredUpload:
    upload_id: str
    relative: str  # data-root-relative, POSIX
    extension: str
    size: int


def _unlink(path: Path) -> None:
    path.unlink(missing_ok=True)


async def store_upload(
    request: Request,
    settings: Settings,
    *,
    directory: str,
    types: Mapping[str, str],
    max_bytes: int,
    sniff: Callable[[bytes], bool],
) -> StoredUpload:
    """Stream the request body into `directory` (relative to the data root)."""
    declared = request.headers.get("content-type", "").split(";")[0].strip().lower()
    extension = types.get(declared)
    if extension is None:
        raise ApiError(
            415,
            "unsupported_media_type",
            f"Loại tệp không được hỗ trợ. Chấp nhận: {', '.join(sorted(types))}.",
        )
    length = request.headers.get("content-length")
    if length is not None and length.isdigit() and int(length) > max_bytes:
        raise ApiError(413, "upload_too_large", f"Tệp lớn hơn giới hạn {max_bytes} byte.")
    target_dir = resolve_under_data_root(directory, settings=settings)
    target_dir.mkdir(parents=True, exist_ok=True)
    upload_id = uuid.uuid4().hex
    partial = target_dir / f".upload-{upload_id}.part"
    final = target_dir / f"{upload_id}.{extension}"
    size = 0
    head = b""
    try:
        with partial.open("wb") as handle:
            async for chunk in request.stream():
                if not chunk:
                    continue
                size += len(chunk)
                if size > max_bytes:
                    raise ApiError(
                        413, "upload_too_large", f"Tệp lớn hơn giới hạn {max_bytes} byte."
                    )
                if len(head) < 16:
                    head += chunk[: 16 - len(head)]
                await run_in_threadpool(handle.write, chunk)
        if size == 0:
            raise ApiError(400, "empty_upload", "Tệp tải lên trống.")
        if not sniff(head):
            raise ApiError(
                415, "unsupported_media_type", "Nội dung tệp không khớp loại đã khai báo."
            )
        partial.replace(final)
    except BaseException:
        _unlink(partial)
        raise
    return StoredUpload(upload_id, f"{directory}/{final.name}", extension, size)


def locate_upload(
    settings: Settings, directory: str, upload_id: str, extensions: Mapping[str, str]
) -> Path | None:
    """The stored file of `upload_id`, or None. Only a generated id is accepted."""
    if _UPLOAD_ID.fullmatch(upload_id) is None:
        return None
    for extension in sorted(set(extensions.values())):
        path = resolve_under_data_root(f"{directory}/{upload_id}.{extension}", settings=settings)
        if path.is_file():
            return path
    return None


def latest_upload(settings: Settings, directory: str, extensions: Mapping[str, str]) -> Path | None:
    """The most recently stored upload in `directory`, or None."""
    folder = resolve_under_data_root(directory, settings=settings)
    if not folder.is_dir():
        return None
    allowed = {f".{ext}" for ext in extensions.values()}
    files = [
        p
        for p in folder.iterdir()
        if p.is_file() and not p.name.startswith(".") and p.suffix in allowed
    ]
    return max(files, key=lambda p: (p.stat().st_mtime_ns, p.name), default=None)


def relative_to_root(settings: Settings, path: Path) -> str:
    return path.resolve().relative_to(settings.data_root.resolve()).as_posix()
