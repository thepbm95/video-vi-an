"""Source ingestion: owned TikTok channel sync and manual local imports.

Design rules:
- A failed discovery never touches existing rows; it is reported in `SyncSummary`.
- `file_path`/`hash` are write-once, so a TikTok row is inserted `discovered` (no file) and gets
  its file and hash exactly once after the download; a manual row is hashed and copied BEFORE
  the insert.
- Stored files are immutable and identical content is never stored twice (SHA-256).
- The extractor's download archive is advisory: `mark_archived` runs only AFTER the source
  row and file are durably committed, so a failed placement stays retryable.
- `sync_channel` never raises for a per-video problem (extractor, filesystem, path or DB
  errors are recorded in the summary and the loop continues).
- Each short DB transaction is committed before `JobService.enqueue` runs (it opens its own
  session), so this module never holds a SQLite write lock across the call.
"""

import json
import logging
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Protocol

from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from vian_studio.config import Settings, resolve_under_data_root
from vian_studio.domain.enums import (
    JobKind,
    SourceOrigin,
    SourcePlatform,
    SourceQuality,
    SourceStatus,
)
from vian_studio.domain.errors import VianError
from vian_studio.jobs.service import JobService
from vian_studio.media.ffmpeg import resolve_tools, strip_audio
from vian_studio.models import SourceVideo
from vian_studio.repositories import SourceVideoRepository
from vian_studio.sources.schemas import DiscoveredVideo, DownloadResult, ManualImport, SyncSummary
from vian_studio.sources.storage import (
    INBOX_VIDEO,
    VIDEO_EXTENSIONS,
    find_source_file,
    is_safe_video_id,
    relative_to_root,
    remove_created_download,
    sha256_file,
    store_original,
    tiktok_dir,
    user_path_to_relative,
    write_if_absent,
)
from vian_studio.sources.yt_dlp_client import UnsupportedVideoTypeError, YtDlpError, sanitize_text

logger = logging.getLogger(__name__)

_DOWNLOADABLE = frozenset({SourceStatus.DISCOVERED, SourceStatus.DOWNLOADING, SourceStatus.FAILED})
_MAX_URL_CHARS = 2048
# `extracted_meta` key set when a download failed for a reason a retry cannot change.
_HOPELESS_KEY = "download_failed_permanently"


class SourceImportError(VianError):
    """A local file cannot be imported (missing, empty or not a supported video type)."""


class SourceExtractor(Protocol):
    def discover(self, channel_url: str) -> list[DiscoveredVideo]: ...

    def download(self, video: DiscoveredVideo, destination: Path) -> DownloadResult: ...

    def mark_archived(self, video_id: str) -> None: ...


class SourceImportService:
    def __init__(
        self,
        settings: Settings,
        factory: sessionmaker[Session],
        jobs: JobService,
        extractor: SourceExtractor,
    ) -> None:
        self._settings = settings
        self._factory = factory
        self._jobs = jobs
        self._extractor = extractor

    # ------------------------------------------------------------------ TikTok sync

    def sync_channel(self, channel_url: str) -> SyncSummary:
        summary = SyncSummary()
        try:
            videos = self._extractor.discover(channel_url)
        except YtDlpError as exc:
            summary.error = sanitize_text(str(exc))
            summary.retryable = exc.retryable
            return summary

        summary.discovered = len(videos)
        seen: set[str] = set()
        for video in videos:
            video_id = video.platform_video_id
            reason = _skip_reason(video)
            if reason is not None or video_id is None:
                summary.skipped_missing_metadata += 1
                summary.skipped.append(f"{video_id or '<no id>'}: {reason}")
                continue
            if video_id in seen:
                summary.duplicates += 1
                continue
            seen.add(video_id)
            try:
                self._ingest(video_id, video, summary)
            except (VianError, SQLAlchemyError, OSError) as exc:
                # Safety net: one bad video must not abort the rest of the sync.
                self._record_failure(summary, video_id, exc)
        return summary

    @staticmethod
    def _record_failure(summary: SyncSummary, video_id: str, exc: Exception) -> str:
        message = sanitize_text(str(exc))
        summary.failed += 1
        summary.retryable = summary.retryable or _is_retryable(exc)
        summary.errors.append(f"{video_id}: {message}")
        return message

    def _ingest(self, video_id: str, video: DiscoveredVideo, summary: SyncSummary) -> None:
        row_id, status, has_file, created = self._get_or_create_discovered(video_id, video)
        if created:
            summary.created += 1
        else:
            summary.existing += 1
        if not has_file and status in _DOWNLOADABLE:
            if status is SourceStatus.FAILED and self._download_is_hopeless(row_id):
                return  # failed once for a reason a retry cannot change; not downloaded again
            self._download_one(row_id, video_id, video, summary)
        elif has_file and status is SourceStatus.DOWNLOADED:
            # Repairs a crash between commit and enqueue/archive; both calls are idempotent.
            self._enqueue_analyze(row_id)
            self._mark_archived(video_id, summary)

    def _get_or_create_discovered(
        self, video_id: str, video: DiscoveredVideo
    ) -> tuple[uuid.UUID, SourceStatus, bool, bool]:
        with self._factory() as session:
            repo = SourceVideoRepository(session)
            row = repo.get_by_platform_id(SourcePlatform.TIKTOK, video_id)
            created = False
            if row is None:
                try:
                    with session.begin_nested():
                        row = repo.add(
                            SourceVideo(
                                platform=SourcePlatform.TIKTOK,
                                platform_video_id=video_id,
                                url=video.url,
                                caption=video.caption,
                                published_at=video.published_at,
                                duration_ms=video.duration_ms,
                                extracted_meta=dict(video.extracted_meta),
                                import_status=SourceStatus.DISCOVERED,
                            )
                        )
                    created = True
                except IntegrityError:
                    row = repo.get_by_platform_id(SourcePlatform.TIKTOK, video_id)
                    if row is None:
                        raise
            session.commit()
            return row.id, row.import_status, row.file_path is not None, created

    def _download_one(
        self, row_id: uuid.UUID, video_id: str, video: DiscoveredVideo, summary: SyncSummary
    ) -> None:
        freshly_downloaded = False
        directory: Path | None = None
        try:
            directory = tiktok_dir(self._settings, video_id)
            self._set_status(row_id, SourceStatus.DOWNLOADING)
            path = find_source_file(directory)
            if path is None:
                result = self._extractor.download(video, directory)
                path = result.path
                freshly_downloaded = True
            relative = relative_to_root(path, self._settings)
            resolved = resolve_under_data_root(relative, settings=self._settings)
            digest = sha256_file(resolved)
            write_if_absent(directory / "info.json", _info_json(video_id, video))
            outcome = self._record_download(row_id, relative, digest)
        except (VianError, SQLAlchemyError, OSError, ValueError) as exc:
            # Status first: if that write fails too, the caller's safety net counts it once.
            self._set_status(row_id, SourceStatus.FAILED, error=sanitize_text(str(exc)))
            if isinstance(exc, UnsupportedVideoTypeError):
                self._mark_download_hopeless(row_id, str(exc))
            self._record_failure(summary, video_id, exc)
            return

        if outcome is None:
            summary.downloaded += 1
            # The row and file are committed: only now may the archive record the id.
            self._mark_archived(video_id, summary)
            self._enqueue_analyze(row_id)
        else:
            summary.duplicate_content += 1
            if freshly_downloaded:
                remove_created_download(directory)

    def _mark_archived(self, video_id: str, summary: SyncSummary) -> None:
        try:
            self._extractor.mark_archived(video_id)
        except (OSError, ValueError) as exc:
            # Advisory only: the database already holds the truth. A corrupt (non-UTF-8) archive
            # raises ValueError and must not end the sync on every run.
            message = sanitize_text(str(exc))
            logger.warning("download archive not updated for %s: %s", video_id, message)
            summary.errors.append(f"{video_id}: archive not updated: {message}")

    def _record_download(self, row_id: uuid.UUID, relative: str, digest: str) -> uuid.UUID | None:
        """Attach file and hash once. Returns the id of an existing source with identical
        content (the row is then blocked and linked, keeping no file), else None."""
        with self._factory() as session:
            repo = SourceVideoRepository(session)
            row = repo.require(row_id)
            clash = repo.get_by_hash(digest)
            if clash is not None and clash.id != row_id:
                # BLOCKED is reused here to mean 'duplicate content of source <id>': the row
                # keeps no file and is linked to the source that already holds these bytes.
                row.linked_source_id = clash.id
                repo.update_status(
                    row_id,
                    SourceStatus.BLOCKED,
                    error=f"duplicate content of source {clash.id}",
                )
                session.commit()
                return clash.id
            row.file_path = relative
            row.hash = digest
            repo.update_status(row_id, SourceStatus.DOWNLOADED)
            session.commit()
            return None

    def _mark_download_hopeless(self, row_id: uuid.UUID, reason: str) -> None:
        """Remember (in `extracted_meta`) that downloading this video can never succeed."""
        with self._factory() as session:
            row = SourceVideoRepository(session).require(row_id)
            row.extracted_meta = {**(row.extracted_meta or {}), _HOPELESS_KEY: reason}
            session.commit()

    def _download_is_hopeless(self, row_id: uuid.UUID) -> bool:
        with self._factory() as session:
            meta = SourceVideoRepository(session).require(row_id).extracted_meta or {}
            return bool(meta.get(_HOPELESS_KEY))

    def _set_status(
        self, row_id: uuid.UUID, status: SourceStatus, *, error: str | None = None
    ) -> None:
        with self._factory() as session:
            SourceVideoRepository(session).update_status(row_id, status, error=error)
            session.commit()

    # ------------------------------------------------------------------ manual import

    def import_local(self, path: Path, metadata: ManualImport) -> SourceVideo:
        """Import a local original; importing identical bytes again returns the same source."""
        relative = user_path_to_relative(path, self._settings)
        resolved = resolve_under_data_root(relative, settings=self._settings)
        if not resolved.is_file():
            raise SourceImportError(f"not a file: {relative}")
        extension = resolved.suffix.lstrip(".").lower()
        if extension not in VIDEO_EXTENSIONS:
            raise SourceImportError(f"unsupported video type: .{extension}")
        size = resolved.stat().st_size
        if size == 0:
            raise SourceImportError(f"empty file: {relative}")

        origin = metadata.origin.value if metadata.origin is not None else None
        with self._audio_free(resolved, extension, origin) as readable:
            digest = sha256_file(readable)
            with self._factory() as session:
                existing = SourceVideoRepository(session).get_by_hash(digest)
                if existing is not None:
                    row = self._same_kind(existing, origin)
                    self._note_again(row, origin, metadata.origin_ref)
                    return self._finish_existing(session, row)

            stored = store_original(self._settings, readable, digest, extension)
            meta: dict[str, Any] = {"original_filename": resolved.name, "size_bytes": size}
            if origin is not None:
                meta["audio_removed"] = True
                if metadata.origin_ref:
                    meta[origin] = dict(metadata.origin_ref)
                if metadata.animated_lines is not None:
                    meta["animated_lines"] = list(metadata.animated_lines)
            with self._factory() as session:
                repo = SourceVideoRepository(session)
                try:
                    with session.begin_nested():
                        row = repo.add(
                            SourceVideo(
                                platform=SourcePlatform.MANUAL,
                                caption=metadata.caption,
                                published_at=metadata.published_at,
                                duration_ms=metadata.duration_ms,
                                file_path=relative_to_root(stored, self._settings),
                                hash=digest,
                                source_quality=SourceQuality.ORIGINAL,
                                import_status=SourceStatus.DOWNLOADED,
                                origin=origin,
                                extracted_meta=meta,
                            )
                        )
                except IntegrityError:
                    winner = repo.get_by_hash(digest)
                    if winner is None:
                        raise
                    row = self._same_kind(winner, origin)
                    self._note_again(row, origin, metadata.origin_ref)
                    return self._finish_existing(session, row)
                return self._finish_existing(session, row)

    @contextmanager
    def _audio_free(self, path: Path, extension: str, origin: str | None) -> Iterator[Path]:
        """The file to hash and store: `path` itself for real footage; for a clip an AI made, a
        copy of its picture with the sound cut (removed again when done). Hashing the copy keeps
        the stored bytes and their hash in agreement."""
        if origin is None:
            yield path
            return
        directory = resolve_under_data_root(INBOX_VIDEO, settings=self._settings)
        clean = directory / f".strip-{uuid.uuid4().hex}.{extension}"
        try:
            strip_audio(resolve_tools(self._settings), path, clean)
            yield clean
        finally:
            clean.unlink(missing_ok=True)

    @staticmethod
    def _same_kind(row: SourceVideo, origin: str | None) -> SourceVideo:
        """The same bytes may come in again, but real footage is never relabelled as AI work (or
        the other way round): that would change what the clip may be trusted for."""
        if row.origin != origin:
            raise SourceImportError("Tệp này đã có trong kho với nhãn khác: không nhập lại.")
        return row

    @staticmethod
    def _note_again(row: SourceVideo, origin: str | None, ref: dict[str, Any] | None) -> None:
        """An animated clip drawn again (same bytes) for another idea or shot is still ONE clip:
        the new request is remembered next to the first (`extracted_meta["animated_for"]`) so
        the shot it names gets the clip too (`planning/animated_attach.py`)."""
        if origin != SourceOrigin.ANIMATED.value or not ref:
            return
        meta = dict(row.extracted_meta or {})
        later = meta.get("animated_for")
        known = [meta.get(origin), *(later if isinstance(later, list) else [])]
        if dict(ref) in known:
            return
        row.extracted_meta = {
            **meta,
            "animated_for": [*(later if isinstance(later, list) else []), dict(ref)],
        }

    def _finish_existing(self, session: Session, row: SourceVideo) -> SourceVideo:
        session.commit()
        source_id, needs_job = row.id, row.import_status is SourceStatus.DOWNLOADED
        session.refresh(row)
        session.expunge(row)
        if needs_job:
            self._enqueue_analyze(source_id)
        return row

    # ------------------------------------------------------------------ jobs

    def _enqueue_analyze(self, source_id: uuid.UUID) -> None:
        """Queue analysis once per source (dedupe key = kind + source id).

        Contract for the analyze handler (Task 5): it must move `import_status` off
        `DOWNLOADED` (to `analyzing`/`indexed`/`failed`). Syncs and re-imports only enqueue for
        `DOWNLOADED` sources, so a handler that leaves the status alone would be re-queued by
        every sync.
        """
        self._jobs.enqueue(
            JobKind.SOURCE_ANALYZE,
            {"source_id": str(source_id)},
            dedupe_key=f"{JobKind.SOURCE_ANALYZE.value}:{source_id}",
        )


def _skip_reason(video: DiscoveredVideo) -> str | None:
    if video.platform_video_id is None:
        return "missing platform_video_id"
    if not is_safe_video_id(video.platform_video_id):
        return "unsafe platform_video_id"
    if not video.url:
        return "missing url"
    if len(video.url) > _MAX_URL_CHARS:
        return "url too long"
    return None


def _is_retryable(exc: Exception) -> bool:
    """Transient causes retry; a path escape or other domain error would just repeat."""
    if isinstance(exc, YtDlpError):
        return exc.retryable
    return not isinstance(exc, VianError)


def _info_json(video_id: str, video: DiscoveredVideo) -> str:
    info: dict[str, Any] = {
        "platform_video_id": video_id,
        "url": video.url,
        "caption": video.caption,
        "published_at": video.published_at.isoformat() if video.published_at else None,
        "duration_ms": video.duration_ms,
        "extracted_meta": video.extracted_meta,
    }
    return json.dumps(info, ensure_ascii=False, indent=2)
