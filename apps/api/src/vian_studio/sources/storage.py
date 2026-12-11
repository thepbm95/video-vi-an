"""Filesystem layout for stored sources. Every path is resolved under `data_root` first.

Layout (paths in the database are relative to `data_root`, POSIX-style):
- `raw/tiktok/<video_id>/source.<ext>` + `info.json`   platform copies
- `originals/<sha256>/source.<ext>`                     manual originals, content-addressed

A stored `source.<ext>` is immutable: nothing here overwrites or deletes one.
"""

import hashlib
import os
import re
import shutil
import uuid
from pathlib import Path

from vian_studio.config import Settings, resolve_under_data_root
from vian_studio.domain.errors import UnsafePathError

VIDEO_EXTENSIONS = frozenset({"mp4", "mov", "m4v", "mkv", "webm"})
SOURCE_STEM = "source"
INBOX_VIDEO = "inbox/video"  # uploaded videos wait here (data-root-relative) until imported
# TikTok video ids are numeric; digits only also rules out Windows reserved names (CON, NUL).
_VIDEO_ID = re.compile(r"[0-9]{1,32}")
_SHA256 = re.compile(r"[0-9a-f]{64}")
_CHUNK = 1024 * 1024


def is_safe_video_id(video_id: str) -> bool:
    return _VIDEO_ID.fullmatch(video_id) is not None


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(_CHUNK):
            digest.update(chunk)
    return digest.hexdigest()


def relative_to_root(path: Path, settings: Settings) -> str:
    """POSIX path of `path` relative to `data_root` (the form stored in `file_path`)."""
    return path.resolve().relative_to(settings.data_root.resolve()).as_posix()


def user_path_to_relative(path: Path, settings: Settings) -> str:
    """Express a user-supplied path as data_root-relative, or raise `UnsafePathError`.

    Absolute paths must already lie inside `data_root`; relative ones are taken relative to it.
    """
    if path.is_absolute():
        try:
            return path.resolve().relative_to(settings.data_root.resolve()).as_posix()
        except ValueError as exc:
            raise UnsafePathError(f"Path escapes data root: {str(path)!r}") from exc
    return path.as_posix()


def tiktok_dir(settings: Settings, video_id: str) -> Path:
    if not is_safe_video_id(video_id):
        raise UnsafePathError(f"Unsafe platform video id: {video_id!r}")
    return resolve_under_data_root(f"raw/tiktok/{video_id}", settings=settings)


def original_dir(settings: Settings, digest: str) -> Path:
    if _SHA256.fullmatch(digest) is None:
        raise UnsafePathError(f"Not a SHA-256 digest: {digest!r}")
    return resolve_under_data_root(f"originals/{digest}", settings=settings)


def find_source_file(directory: Path) -> Path | None:
    """The completed `source.<ext>` in `directory`, ignoring partial/temporary files."""
    if not directory.is_dir():
        return None
    for ext in sorted(VIDEO_EXTENSIONS):
        candidate = directory / f"{SOURCE_STEM}.{ext}"
        if candidate.is_file():
            return candidate
    return None


def store_original(settings: Settings, source: Path, digest: str, extension: str) -> Path:
    """Copy `source` to `originals/<digest>/source.<ext>` via a temp file and atomic rename.

    An existing destination is never replaced: when one is present it must already hold the
    same bytes (a crashed earlier import), otherwise this raises.
    """
    directory = original_dir(settings, digest)
    target = directory / f"{SOURCE_STEM}.{extension}"
    if target.exists():
        if sha256_file(target) != digest:
            raise FileExistsError(f"{target} exists with different content")
        return target
    directory.mkdir(parents=True, exist_ok=True)
    temp = directory / f".copy-{uuid.uuid4().hex}.tmp"
    try:
        shutil.copyfile(source, temp)
        if sha256_file(temp) != digest:
            raise OSError("source changed while it was being copied")
        os.replace(temp, target)
    finally:
        temp.unlink(missing_ok=True)
    return target


def write_if_absent(path: Path, content: str) -> None:
    """Atomically create `path` with `content`; leave an existing file alone."""
    if path.exists():
        return
    temp = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        temp.write_text(content, encoding="utf-8")
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def remove_created_download(directory: Path) -> None:
    """Remove a just-downloaded, never-recorded source directory (duplicate content)."""
    shutil.rmtree(directory, ignore_errors=True)
