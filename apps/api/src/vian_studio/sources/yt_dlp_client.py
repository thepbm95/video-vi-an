"""Thin subprocess adapter around yt-dlp for owned-channel discovery and download.

yt-dlp is always invoked with an argument list (never a shell string), an explicit timeout and
`--ignore-config`. Failures become `YtDlpError` carrying a sanitized message and a `retryable`
flag; stderr is redacted (cookies, tokens, URL query values) before it can reach a log, a job
or a database row.
"""

import json
import os
import re
import shutil
import subprocess
import sys
import uuid
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from vian_studio.domain.errors import VianError
from vian_studio.jobs.runner import sanitize_error
from vian_studio.sources.schemas import DiscoveredVideo, DownloadResult
from vian_studio.sources.storage import SOURCE_STEM, VIDEO_EXTENSIONS

DEFAULT_COMMAND: tuple[str, ...] = (sys.executable, "-m", "yt_dlp")
DEFAULT_DISCOVER_TIMEOUT = 120.0
DEFAULT_DOWNLOAD_TIMEOUT = 900.0
_TEMP_PREFIX = ".dl-"
_MAX_STDERR_CHARS = 1500
_META_KEYS = ("title", "uploader", "view_count", "like_count", "comment_count", "repost_count")

Runner = Callable[..., "subprocess.CompletedProcess[str]"]

_COOKIE_REDACTION = re.compile(
    r"\b(cookie|set-cookie|sessionid|sid_tt|sid_guard|mstoken|tt_chain_token|ttwid)\b"
    r"(\s*[=:]\s*)[^\r\n;]*",
    re.IGNORECASE,
)


def sanitize_text(message: str) -> str:
    """Redact cookie-like pairs, then everything `jobs.runner.sanitize_error` redacts."""
    return sanitize_error(_COOKIE_REDACTION.sub(r"\1\2***", message))


class YtDlpError(VianError):
    """Extractor failure. `retryable` is True for transient causes (rate limit, timeout,
    changed output) and False for configuration problems (missing binary, bad URL)."""

    def __init__(self, message: str, *, retryable: bool) -> None:
        super().__init__(sanitize_text(message))
        self.retryable = retryable


class UnsupportedVideoTypeError(YtDlpError):
    """yt-dlp produced a file the studio cannot use (e.g. `.flv`). Downloading again would give
    the same file, so the importer fails the source once instead of retrying on every sync."""

    def __init__(self, extension: str) -> None:
        super().__init__(f"unsupported video type: .{extension}", retryable=False)
        self.extension = extension


def _require_http_url(url: str) -> None:
    if urlparse(url).scheme not in {"http", "https"}:
        raise YtDlpError("only http(s) URLs are accepted", retryable=False)


class YtDlpClient:
    def __init__(
        self,
        command: Sequence[str] = DEFAULT_COMMAND,
        *,
        runner: Runner = subprocess.run,
        timeout: float = DEFAULT_DISCOVER_TIMEOUT,
        download_timeout: float = DEFAULT_DOWNLOAD_TIMEOUT,
        archive_file: Path | None = None,
        cookies_file: Path | None = None,
        max_items: int | None = None,
    ) -> None:
        """`cookies_file` is optional and caller-supplied (Settings has no cookie field); its
        content is never read, logged or stored by this class.

        `archive_file` is a record of ids whose source is durably stored, in yt-dlp's
        `<extractor> <id>` line format. It is owned by this class and is NOT passed to
        yt-dlp (which would archive an id as soon as its own download ends, before the file
        is placed and committed, so a failed placement could never be retried). Callers
        add ids with `mark_archived` once the source is committed. The database (UNIQUE
        platform id) stays the dedupe authority, so the archive never hides a listing.
        """
        self._command = tuple(command)
        self._runner = runner
        self._timeout = timeout
        self._download_timeout = download_timeout
        self._archive_file = archive_file
        self._cookies_file = cookies_file
        self._max_items = max_items

    def discover(self, channel_url: str) -> list[DiscoveredVideo]:
        _require_http_url(channel_url)
        args = [
            *self._command,
            "--ignore-config",
            "--no-warnings",
            "--dump-single-json",
            "--flat-playlist",
            *self._common_args(),
        ]
        if self._max_items is not None:
            args += ["--playlist-end", str(self._max_items)]
        args += ["--", channel_url]
        return _parse_listing(self._run(args, self._timeout))

    def download(self, video: DiscoveredVideo, destination: Path) -> DownloadResult:
        """Download into `destination/source.<ext>`; never replaces a completed source.

        yt-dlp writes into a private `.dl-*` directory inside `destination`; only a finished
        file is moved into place with `os.replace`, and the private directory (with any partial
        files) is always removed afterwards.
        """
        if video.url is None:
            raise YtDlpError("video has no url", retryable=False)
        _require_http_url(video.url)
        for ext in VIDEO_EXTENSIONS:
            if (destination / f"{SOURCE_STEM}.{ext}").exists():
                raise YtDlpError("a completed source already exists", retryable=False)

        destination.mkdir(parents=True, exist_ok=True)
        for stale in destination.glob(f"{_TEMP_PREFIX}*"):
            shutil.rmtree(stale, ignore_errors=True)
        work = destination / f"{_TEMP_PREFIX}{uuid.uuid4().hex}"
        work.mkdir()
        try:
            args = [
                *self._command,
                "--ignore-config",
                "--no-warnings",
                "--no-playlist",
                "--no-progress",
                "-f",
                "best[ext=mp4]/best",
                "-o",
                str(work / f"{SOURCE_STEM}.%(ext)s"),
                *self._common_args(),
            ]
            args += ["--", video.url]
            self._run(args, self._download_timeout)

            produced = _find_output(work)
            if produced is None:
                unusable = _find_unsupported_output(work)
                if unusable is not None:
                    raise UnsupportedVideoTypeError(unusable.suffix.lstrip(".").lower())
                # Not clearly permanent (rate limit, unsupported extension, transient
                # extractor change), so let the next sync retry.
                raise YtDlpError(
                    "yt-dlp produced no output file (no usable video in its output)",
                    retryable=True,
                )
            extension = produced.suffix.lstrip(".").lower()
            final = destination / f"{SOURCE_STEM}.{extension}"
            if final.exists():
                raise YtDlpError("a completed source already exists", retryable=False)
            size = produced.stat().st_size
            try:
                os.replace(produced, final)
            except OSError as exc:  # e.g. a Windows antivirus lock; transient
                raise YtDlpError(f"could not place downloaded file: {exc}", retryable=True) from exc
            return DownloadResult(path=final, extension=extension, size_bytes=size)
        finally:
            shutil.rmtree(work, ignore_errors=True)
            if destination.is_dir() and not any(destination.iterdir()):
                destination.rmdir()

    def is_archived(self, video_id: str) -> bool:
        return self._archive_file is not None and _archive_line(video_id) in self._archived_lines()

    def mark_archived(self, video_id: str) -> None:
        """Record `video_id` as stored (append-only, idempotent). Call it only after the
        source row and file are durably committed."""
        if self._archive_file is None or self.is_archived(video_id):
            return
        self._archive_file.parent.mkdir(parents=True, exist_ok=True)
        with self._archive_file.open("a", encoding="utf-8", newline="\n") as handle:
            handle.write(_archive_line(video_id) + "\n")
            handle.flush()
            os.fsync(handle.fileno())

    def _archived_lines(self) -> set[str]:
        assert self._archive_file is not None
        try:
            text = self._archive_file.read_text(encoding="utf-8")
        except FileNotFoundError:
            return set()
        return {line.strip() for line in text.splitlines() if line.strip()}

    def _common_args(self) -> list[str]:
        return ["--cookies", str(self._cookies_file)] if self._cookies_file is not None else []

    def _run(self, args: list[str], timeout: float) -> str:
        try:
            completed = self._runner(
                args,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise YtDlpError(f"yt-dlp timed out after {timeout:g}s", retryable=True) from exc
        except FileNotFoundError as exc:
            raise YtDlpError("yt-dlp executable not found", retryable=False) from exc
        except OSError as exc:
            raise YtDlpError(f"could not start yt-dlp: {exc}", retryable=False) from exc
        if completed.returncode != 0:
            tail = _redacted_tail(completed.stderr or "", _MAX_STDERR_CHARS)
            raise YtDlpError(f"yt-dlp exited with {completed.returncode}: {tail}", retryable=True)
        return completed.stdout or ""


def _archive_line(video_id: str) -> str:
    return f"tiktok {video_id}"


def _redacted_tail(text: str, limit: int) -> str:
    """Redact secrets line by line over the FULL text, then keep the last `limit` chars,
    so a truncation boundary can never split a secret into an unredacted fragment."""
    redacted = "\n".join(sanitize_text(line) for line in text.strip().splitlines())
    return redacted[-limit:]


def _find_output(directory: Path) -> Path | None:
    for ext in sorted(VIDEO_EXTENSIONS):
        candidate = directory / f"{SOURCE_STEM}.{ext}"
        if candidate.is_file() and candidate.stat().st_size > 0:
            return candidate
    return None


# Containers yt-dlp can hand back that the studio does not accept (sidecars like .json or .jpg
# and partial files are not in this list: an unknown file may still be a transient problem).
_UNSUPPORTED_VIDEO_EXTENSIONS = frozenset(
    {"flv", "f4v", "avi", "wmv", "asf", "3gp", "ts", "m2ts", "mts", "mpg", "mpeg", "ogv", "vob"}
)


def _find_unsupported_output(directory: Path) -> Path | None:
    """A finished `source.<ext>` video in a container the studio does not accept."""
    for candidate in sorted(directory.glob(f"{SOURCE_STEM}.*")):
        extension = candidate.suffix.lstrip(".").lower()
        if (
            extension in _UNSUPPORTED_VIDEO_EXTENSIONS
            and candidate.is_file()
            and candidate.stat().st_size > 0
        ):
            return candidate
    return None


def _parse_listing(stdout: str) -> list[DiscoveredVideo]:
    try:
        data = json.loads(stdout)
    except json.JSONDecodeError as exc:
        raise YtDlpError(
            "extractor output was not JSON (extractor changed?)", retryable=True
        ) from exc
    entries = data.get("entries") if isinstance(data, dict) else None
    if not isinstance(entries, list):
        raise YtDlpError(
            "extractor output has no entries list (extractor changed?)", retryable=True
        )
    # A non-object entry becomes an empty video so the importer can report it as skipped.
    return [_parse_entry(e) if isinstance(e, dict) else DiscoveredVideo() for e in entries]


def _text(value: Any) -> str | None:
    return value if isinstance(value, str) and value.strip() else None


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def _parse_entry(entry: dict[str, Any]) -> DiscoveredVideo:
    raw_id = entry.get("id")
    video_id = str(raw_id) if isinstance(raw_id, (str, int)) and str(raw_id).strip() else None
    duration = _number(entry.get("duration"))
    timestamp = _number(entry.get("timestamp"))
    published_at: datetime | None = None
    if timestamp is not None:
        try:
            published_at = datetime.fromtimestamp(timestamp, UTC)
        except (OverflowError, OSError, ValueError):
            published_at = None
    meta = {k: entry[k] for k in _META_KEYS if isinstance(entry.get(k), (str, int, float))}
    return DiscoveredVideo(
        platform_video_id=video_id,
        url=_text(entry.get("url")) or _text(entry.get("webpage_url")),
        caption=_text(entry.get("description")) or _text(entry.get("title")),
        published_at=published_at,
        duration_ms=round(duration * 1000) if duration is not None else None,
        extracted_meta=meta,
    )
