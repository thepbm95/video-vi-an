"""Safe cleanup of derived files: `cleanup(settings, factory, dry_run=..., now=...)`.

What may go (each only past its retention, and only when nothing active needs it):

- `proxy`: `proxies/<source_id>/*` of a registered source that is not being downloaded or
  analyzed and has no eligible scene still pending for the CONFIGURED embedder (a model or
  version change makes scenes pending again, and the index sweep then needs the proxy);
- `rejected_render`: files of `renders/<render_id>/` for a render a person REJECTED;
- `temp`: leftovers of interrupted atomic writes (`.name.<token>.tmp*`, `.upload-*.part`) under
  `proxies/ renders/ indexes/ tts/ scenes/ inbox/`;
- `inbox`: server-named uploads (`<32 hex>.<ext>`) under `inbox/` that NO job ever referenced
  (never imported). `inbox/voiceover/` is never touched: renders re-read those recordings;
- `embedding_row`: `embeddings` rows whose scene/keyframe/menu item no longer exists (the table
  has no foreign key on `entity_id`), and `orphan_vector`: `indexes/*/vectors/*.npy` files no
  embedding row references.

What never goes: anything outside `data_root` (checked on the resolved path, so `..`, symlinks
and junctions that lead out are refused), symlinks and junctions themselves, anything outside the
directories above (`raw/`, `originals/`, `exports/`, `brand/`, `music/`, the database...), files
registered as sources, music, voice or TTS assets, files of renders in an active status (which
includes `approved`) and anything an active job's payload mentions.

Planning and deleting use the same per-category rules (`_guard`). Right before deleting, the
database state is re-read and each file is re-checked (age, owner, jobs, links), so anything that
became active, was rewritten or was swapped for a link after the listing is kept and reported as
refused.

`dry_run=True` returns the exact candidate list and changes nothing. Everything is re-checked
right before it is deleted. CLI: `python -m vian_studio.jobs.maintenance [--dry-run|--apply]`.
"""

import argparse
import json
import logging
import os
import re
import stat
import uuid
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from sqlalchemy import and_, delete, exists, or_, select
from sqlalchemy.orm import Session, sessionmaker

from vian_studio.config import Settings, get_settings, resolve_under_data_root
from vian_studio.db import create_db_engine, session_factory
from vian_studio.domain.enums import (
    ACTIVE_JOB_STATUSES,
    EmbeddingEntityType,
    JobKind,
    RenderStatus,
    SourceStatus,
)
from vian_studio.domain.errors import UnsafePathError
from vian_studio.intelligence.indexing import embedder_identity, pending_scenes
from vian_studio.models import (
    Embedding,
    Job,
    MenuItem,
    MusicAsset,
    RenderJob,
    Scene,
    SourceVideo,
    TtsAsset,
    VoiceProfile,
)
from vian_studio.models.base import utcnow
from vian_studio.rendering.service import ACTIVE_RENDER_STATUSES

logger = logging.getLogger(__name__)

# The only top-level directories cleanup ever looks into.
DERIVED_ROOTS: tuple[str, ...] = ("proxies", "renders", "indexes", "tts", "scenes", "inbox")
_ID_LIKE = re.compile(r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}|[0-9a-fA-F]{32}")
_UPLOAD_NAME = re.compile(r"[0-9a-f]{32}\.[a-z0-9]{2,5}")
_BUSY_SOURCES = frozenset(
    {SourceStatus.DOWNLOADING, SourceStatus.DOWNLOADED, SourceStatus.ANALYZING}
)
_INDEX_JOB_KINDS = frozenset({JobKind.SOURCE_INDEX, JobKind.SOURCE_ANALYZE})
_MAX_LISTED = 200
_PENDING_INDEX = "the source still needs its proxy for indexing"
# Owner voice-over recordings: renders read them again later, so they are never "unused".
_KEEP_INBOX = "inbox/voiceover/"  # compared case-folded


@dataclass(frozen=True)
class Candidate:
    """One thing cleanup would remove. `path` is relative to the data root (POSIX); for an
    `embedding_row` it is the row's vector reference and `row_id` is the row."""

    category: str
    path: str
    size: int
    reason: str
    row_id: str | None = None
    # The render (rejected_render) or source (proxy) the file belongs to; used to re-check it.
    owner: str | None = None

    def to_json(self) -> dict[str, Any]:
        return {
            "category": self.category,
            "path": self.path,
            "size": self.size,
            "reason": self.reason,
            "row_id": self.row_id,
        }


@dataclass(frozen=True)
class Refusal:
    path: str
    reason: str

    def to_json(self) -> dict[str, str]:
        return {"path": self.path, "reason": self.reason}


@dataclass
class CleanupReport:
    dry_run: bool
    candidates: list[Candidate] = field(default_factory=list)
    deleted: list[Candidate] = field(default_factory=list)
    refused: list[Refusal] = field(default_factory=list)
    # Files that are past retention but deliberately kept (e.g. a proxy a reindex still needs).
    kept: list[Refusal] = field(default_factory=list)

    @property
    def bytes_freed(self) -> int:
        return sum(item.size for item in self.deleted if item.category != "embedding_row")

    def to_json(self, *, limit: int = _MAX_LISTED) -> dict[str, Any]:
        return {
            "dry_run": self.dry_run,
            "candidate_count": len(self.candidates),
            "deleted_count": len(self.deleted),
            "refused_count": len(self.refused),
            "kept_count": len(self.kept),
            "bytes_freed": self.bytes_freed,
            "candidates": [item.to_json() for item in self.candidates[:limit]],
            "refused": [item.to_json() for item in self.refused[:limit]],
            "kept": [item.to_json() for item in self.kept[:limit]],
        }


def _is_junction(path: Path) -> bool:
    return os.path.isjunction(path)


def cleanup(
    settings: Settings,
    factory: sessionmaker[Session],
    *,
    dry_run: bool,
    now: datetime,
) -> CleanupReport:
    return _Cleanup(settings, factory, now).run(dry_run=dry_run)


class _Cleanup:
    def __init__(self, settings: Settings, factory: sessionmaker[Session], now: datetime) -> None:
        if now.tzinfo is None:
            raise ValueError("cleanup needs an aware `now`")
        self.settings = settings
        self.factory = factory
        self.now = now
        self.root = settings.data_root.resolve()
        self.report = CleanupReport(dry_run=True)
        self._seen: set[str] = set()
        self._refused: set[tuple[str, str]] = set()
        # Filled from the database by `_load_state`.
        self._job_blob = ""
        self._busy_ids: set[str] = set()
        self._protected_files: set[Path] = set()
        self._index_busy = False
        self._used_ids: set[str] = set()
        self._referenced: set[Path] | None = None

    # ------------------------------------------------------------------ driver

    def run(self, *, dry_run: bool) -> CleanupReport:
        self._load_state()
        self._plan_rejected_renders()
        self._plan_proxies()
        self._plan_orphan_vectors()
        self._plan_inbox()
        self._plan_temp()
        rows = self._plan_embedding_rows()
        self.report.candidates.sort(key=lambda item: (item.category, item.path, item.row_id or ""))
        self.report.dry_run = dry_run
        if not dry_run:
            self._execute(rows)
        return self.report

    # ------------------------------------------------------------------ database state

    def _load_state(self, *, history: bool = True) -> None:
        """(Re)read everything the safety rules depend on; run again right before deleting.
        `history` (the ids every earlier job mentioned) is scanned once per run: a job that
        starts after planning is an active job and is caught by the active-job state."""
        self._protected_files = set()
        self._referenced = None
        with self.factory() as session:
            if history:
                every = session.execute(
                    select(Job.payload, Job.result).where(Job.kind != JobKind.CLEANUP)
                ).all()
                blob = " ".join(
                    json.dumps(value, default=str) for pair in every for value in pair if value
                )
                self._used_ids = _ids_in(blob)
            jobs = session.execute(
                select(Job.kind, Job.payload).where(Job.status.in_(ACTIVE_JOB_STATUSES))
            ).all()
            self._job_blob = " ".join(json.dumps(payload, default=str) for _, payload in jobs)
            self._index_busy = any(kind in _INDEX_JOB_KINDS for kind, _ in jobs)
            active = session.execute(
                select(RenderJob.id, RenderJob.timeline_id).where(
                    RenderJob.status.in_(ACTIVE_RENDER_STATUSES)
                )
            ).all()
            self._busy_ids = {str(value) for pair in active for value in pair}
            self._busy_ids |= {str(i) for i in _ids_in(self._job_blob)}
            protected: list[str | None] = []
            protected += session.scalars(select(SourceVideo.file_path))
            protected += session.scalars(select(MusicAsset.file_path))
            protected += session.scalars(select(TtsAsset.audio_path))
            protected += session.scalars(select(VoiceProfile.approved_sample_path))
            for output, log in session.execute(
                select(RenderJob.output_path, RenderJob.log_path).where(
                    RenderJob.status.in_(ACTIVE_RENDER_STATUSES)
                )
            ):
                protected += [output, log]
        for relative in protected:
            if relative:
                try:
                    self._protected_files.add(self._resolve(relative))
                except UnsafePathError:
                    continue

    # ------------------------------------------------------------------ planning

    def _plan_rejected_renders(self) -> None:
        cutoff = self.now - timedelta(days=self.settings.retention_rejected_render_days)
        with self.factory() as session:
            rows = session.execute(
                select(
                    RenderJob.id,
                    RenderJob.output_path,
                    RenderJob.log_path,
                    RenderJob.status_changed_at,
                    RenderJob.updated_at,
                ).where(RenderJob.status == RenderStatus.REJECTED)
            ).all()
        for render_id, output, log, changed, updated in rows:
            if (changed or updated) >= cutoff or str(render_id) in self._busy_ids:
                continue
            base = f"renders/{render_id}"
            for relative in [output, log]:
                if relative and not relative.replace("\\", "/").startswith(f"{base}/"):
                    # A registered file that is not inside the render's own directory: it is
                    # only ever removed when it is still a derived file under renders/.
                    self._plan_registered(
                        relative, "rejected_render", "rejected render output", str(render_id)
                    )
            for path in self._files_under(base):
                self._add(
                    path, "rejected_render", f"render {render_id} was rejected", str(render_id)
                )

    def _plan_registered(self, relative: str, category: str, reason: str, owner: str) -> None:
        try:
            path = self._resolve(relative)
        except UnsafePathError:
            self._refuse(relative, "path escapes the data root")
            return
        if path.is_file():
            self._add(path, category, reason, owner)

    def _plan_proxies(self) -> None:
        for source_dir in self._subdirs("proxies"):
            try:
                source_id = uuid.UUID(source_dir.name)
            except ValueError:
                continue
            for path in self._files_under(self._rel(source_dir)):
                self._add(path, "proxy", f"analysis proxy of source {source_id}", str(source_id))

    def _has_pending_index(self, session: Session, source_id: uuid.UUID) -> bool:
        """True when a scene of the source still needs indexing with the CONFIGURED embedder
        (the index sweep then re-reads the proxy). A model/version change makes every eligible
        scene pending again; ineligible scenes never are."""
        identity = embedder_identity(self.settings)
        if identity is None:
            return False
        pending = pending_scenes(*identity).with_only_columns(Scene.id)
        stmt = select(Scene.id).where(Scene.id.in_(pending), Scene.source_video_id == source_id)
        return session.scalar(stmt.limit(1)) is not None

    def _plan_inbox(self) -> None:
        cutoff = self.now - timedelta(days=self.settings.retention_inbox_days)
        for path in self._files_under("inbox"):
            if _UPLOAD_NAME.fullmatch(path.name) and self._older_than(path, cutoff):
                self._add(path, "inbox", "upload that was never imported")

    def _plan_temp(self) -> None:
        cutoff = self.now - timedelta(hours=self.settings.retention_temp_hours)
        for top in DERIVED_ROOTS:
            for path in self._files_under(top):
                if _is_temp_name(path.name) and self._older_than(path, cutoff):
                    self._add(path, "temp", "leftover of an interrupted write")

    def _embedding_split(self) -> tuple[list[Embedding], set[Path]]:
        """(dangling rows past the grace period, resolved vector files still referenced)."""
        cutoff = self.now - timedelta(hours=self.settings.retention_orphan_hours)
        with self.factory() as session:
            rows = list(session.scalars(select(Embedding)))
            live_scene = {row for row in session.scalars(select(Scene.id))}
            live_menu = {row for row in session.scalars(select(MenuItem.id))}
            session.expunge_all()
        stale: list[Embedding] = []
        referenced: set[Path] = set()
        for row in rows:
            alive = row.entity_id in (
                live_menu if row.entity_type is EmbeddingEntityType.MENU_ITEM else live_scene
            )
            if not alive and row.updated_at < cutoff:
                stale.append(row)
                continue
            try:
                referenced.add(self._resolve(row.vector_ref))
            except UnsafePathError:
                continue
        return stale, referenced

    def _plan_orphan_vectors(self) -> None:
        if self._index_busy:
            return
        _, referenced = self._embedding_split()
        cutoff = self.now - timedelta(hours=self.settings.retention_orphan_hours)
        for path in self._files_under("indexes"):
            if (
                path.suffix == ".npy"
                and path.parent.name == "vectors"
                and path.resolve() not in referenced
                and self._older_than(path, cutoff)
            ):
                self._add(path, "orphan_vector", "no embedding row references this vector")

    def _plan_embedding_rows(self) -> list[Embedding]:
        if self._index_busy:
            return []
        stale, _ = self._embedding_split()
        for row in stale:
            self.report.candidates.append(
                Candidate(
                    "embedding_row",
                    row.vector_ref,
                    0,
                    f"{row.entity_type.value} {row.entity_id} no longer exists",
                    row_id=str(row.id),
                )
            )
        return stale

    # ------------------------------------------------------------------ path safety

    def _resolve(self, relative: str) -> Path:
        return resolve_under_data_root(relative, settings=self.settings)

    def _rel(self, path: Path) -> str:
        return path.resolve().relative_to(self.root).as_posix()

    def _refuse(self, path: str, reason: str) -> None:
        key = (path, reason)
        if key not in self._refused:
            self._refused.add(key)
            self.report.refused.append(Refusal(path, reason))

    def _subdirs(self, top: str) -> Iterator[Path]:
        base = self._safe_dir(top)
        if base is None:
            return
        for entry in sorted(os.scandir(base), key=lambda e: e.name):
            path = Path(entry.path)
            if entry.is_symlink() or _is_junction(path):
                self._refuse(self._display(path), "symlink or junction")
            elif entry.is_dir(follow_symlinks=False):
                yield path

    def _safe_dir(self, relative: str) -> Path | None:
        """The directory `relative` (under the data root), or None when absent or unsafe."""
        try:
            path = self._resolve(relative)
        except UnsafePathError:
            self._refuse(relative, "path escapes the data root")
            return None
        lexical = self.root.joinpath(*relative.split("/"))
        current = self.root
        for part in lexical.relative_to(self.root).parts:
            current = current / part
            if current.is_symlink() or _is_junction(current):
                self._refuse(relative, "symlink or junction")
                return None
        return path if path.is_dir() else None

    def _files_under(self, relative: str) -> Iterator[Path]:
        """Regular files below `relative`; symlinks and junctions are refused, never followed."""
        base = self._safe_dir(relative)
        if base is None:
            return
        stack = [base]
        while stack:
            directory = stack.pop()
            try:
                entries = sorted(os.scandir(directory), key=lambda e: e.name)
            except OSError:
                continue
            for entry in entries:
                path = Path(entry.path)
                if entry.is_symlink() or _is_junction(path):
                    self._refuse(self._display(path), "symlink or junction")
                elif entry.is_dir(follow_symlinks=False):
                    stack.append(path)
                elif entry.is_file(follow_symlinks=False):
                    yield path

    def _display(self, path: Path) -> str:
        try:
            return path.relative_to(self.root).as_posix()
        except ValueError:
            return str(path)

    def _older_than(self, path: Path, cutoff: datetime) -> bool:
        try:
            return path.stat().st_mtime < cutoff.timestamp()
        except OSError:
            return False

    def _veto(self, path: Path) -> str | None:
        """Why `path` must not be deleted, or None when it may be."""
        if path.is_symlink() or _is_junction(path):
            return "symlink or junction"
        resolved = path.resolve()
        if resolved == self.root or not resolved.is_relative_to(self.root):
            return "path escapes the data root"
        if os.path.normcase(str(resolved)) != os.path.normcase(str(path)):
            return "a folder on the way is a link"
        relative = resolved.relative_to(self.root)
        if relative.parts[0] not in DERIVED_ROOTS:
            return "not in a derived-file directory"
        if resolved in self._protected_files:
            return "registered as a source, music, voice, TTS or active render file"
        if relative.as_posix() in self._job_blob:
            return "referenced by an active job"
        for part in relative.parts[1:]:
            stem = part.split(".")[0] if _UPLOAD_NAME.fullmatch(part) else part
            if _ID_LIKE.fullmatch(stem) and (stem in self._busy_ids or stem in self._job_blob):
                return "belongs to an active job or render"
        return None

    def _add(self, path: Path, category: str, reason: str, owner: str | None = None) -> None:
        relative = self._display(path)
        if relative in self._seen:
            return
        veto = self._veto(path)
        if veto is not None:
            if veto != "belongs to an active job or render":
                self._refuse(relative, veto)
            return
        with self.factory() as session:
            blocked = self._guard(session, category, owner, path)
        if blocked is not None:
            if blocked == _PENDING_INDEX:
                self.report.kept.append(Refusal(relative, blocked))
            return
        self._seen.add(relative)
        try:
            size = path.stat().st_size
        except OSError:
            return
        self.report.candidates.append(Candidate(category, relative, size, reason, owner=owner))

    def _guard(self, session: Session, category: str, owner: str | None, path: Path) -> str | None:
        """Retention and state rules of `category`, judged on the CURRENT database and file
        (run when planning and again right before deleting). None means "may go"."""
        now = self.now
        if category == "rejected_render":
            render = session.get(RenderJob, uuid.UUID(owner)) if owner else None
            if render is None or render.status is not RenderStatus.REJECTED:
                return "the render is no longer rejected"
            cutoff = now - timedelta(days=self.settings.retention_rejected_render_days)
            if (render.status_changed_at or render.updated_at) >= cutoff:
                return "the render is within its retention"
            return None
        if category == "proxy":
            source = session.get(SourceVideo, uuid.UUID(owner)) if owner else None
            if source is None or source.import_status in _BUSY_SOURCES:
                return "the source is unknown or being processed"
            cutoff = now - timedelta(days=self.settings.retention_proxy_days)
            if not self._older_than(path, cutoff):
                return "within retention"
            if owner in self._busy_ids:
                return "the source is used by an active job"
            if self._has_pending_index(session, source.id):
                return _PENDING_INDEX
            return None
        if category == "temp":
            cutoff = now - timedelta(hours=self.settings.retention_temp_hours)
            if not _is_temp_name(path.name) or not self._older_than(path, cutoff):
                return "not an expired temp file"
            return None
        if category == "inbox":
            relative = self._display(path)
            cutoff = now - timedelta(days=self.settings.retention_inbox_days)
            if not _UPLOAD_NAME.fullmatch(path.name) or not self._older_than(path, cutoff):
                return "not an expired upload"
            if relative.casefold().startswith(_KEEP_INBOX):
                return "an owner voice-over recording"
            if path.stem in self._used_ids or path.stem in self._busy_ids:
                return "an upload a job used"
            return None
        if category == "orphan_vector":
            cutoff = now - timedelta(hours=self.settings.retention_orphan_hours)
            if self._index_busy or not self._older_than(path, cutoff):
                return "an index job is active or the file is recent"
            return self._referenced_vector(path)
        return "unknown category"

    # ------------------------------------------------------------------ deleting

    def _execute(self, rows: Sequence[Embedding]) -> None:
        # decide on the database as it is NOW, not as it was when planning
        self._load_state(history=False)
        self._delete_rows(rows)
        for item in self.report.candidates:
            if item.category == "embedding_row":
                continue
            path = self.root.joinpath(*item.path.split("/"))
            veto = self._veto(path)
            if veto is None:
                try:
                    if not stat.S_ISREG(path.lstat().st_mode):
                        veto = "not a regular file any more"
                except FileNotFoundError:
                    continue
                except OSError:
                    veto = "unreadable"
            if veto is None:
                with self.factory() as session:
                    changed = self._guard(session, item.category, item.owner, path)
                if changed is not None:
                    veto = f"changed since planning: {changed}"
            if veto is not None:
                self._refuse(item.path, veto)
                continue
            try:
                path.unlink()
            except FileNotFoundError:
                continue
            except OSError as exc:  # e.g. a Windows sharing violation: try again next run
                self._refuse(item.path, f"could not delete: {exc.__class__.__name__}")
                continue
            self.report.deleted.append(item)
            self._prune_empty_parents(path)

    def _referenced_vector(self, path: Path) -> str | None:
        """Why an orphan-looking vector must stay: a (non-dangling) embedding row points at it."""
        if self._referenced is None:
            self._referenced = self._embedding_split()[1]
        return (
            "an embedding row references this vector"
            if path.resolve() in self._referenced
            else None
        )

    def _delete_rows(self, rows: Sequence[Embedding]) -> None:
        wanted = {row.id for row in rows}
        if not wanted or self._index_busy:
            return
        cutoff = self.now - timedelta(hours=self.settings.retention_orphan_hours)
        with self.factory() as session:
            still_dangling = set(
                session.scalars(
                    select(Embedding.id).where(
                        Embedding.id.in_(wanted),
                        Embedding.updated_at < cutoff,
                        or_(
                            and_(
                                Embedding.entity_type.in_(
                                    [EmbeddingEntityType.SCENE, EmbeddingEntityType.KEYFRAME]
                                ),
                                ~exists().where(Scene.id == Embedding.entity_id),
                            ),
                            and_(
                                Embedding.entity_type == EmbeddingEntityType.MENU_ITEM,
                                ~exists().where(MenuItem.id == Embedding.entity_id),
                            ),
                        ),
                    )
                )
            )
            if still_dangling:
                session.execute(delete(Embedding).where(Embedding.id.in_(still_dangling)))
                session.commit()
        self._referenced = None
        done = {str(i) for i in still_dangling}
        self.report.deleted += [
            item
            for item in self.report.candidates
            if item.category == "embedding_row" and item.row_id in done
        ]

    def _prune_empty_parents(self, path: Path) -> None:
        # inbox/<kind>/ is left alone: an upload may be creating or filling it right now.
        if path.relative_to(self.root).parts[0] == "inbox":
            return
        directory = path.parent
        while directory != self.root and directory.parent != self.root:
            try:
                directory.rmdir()
            except OSError:
                return
            directory = directory.parent


def _ids_in(text: str) -> set[str]:
    return {match.group(0) for match in _ID_LIKE.finditer(text)}


def _is_temp_name(name: str) -> bool:
    return name.startswith(".") and (
        name.endswith(".tmp") or ".tmp." in name or name.endswith(".part")
    )


# ---------------------------------------------------------------------- CLI


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="vian_studio.jobs.maintenance", description="Safe cleanup of derived files"
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--dry-run", action="store_true", help="list what would be removed; delete nothing"
    )
    mode.add_argument("--apply", action="store_true", help="really delete the listed files")
    args = parser.parse_args(argv)
    settings = get_settings()
    engine = create_db_engine(settings)
    try:
        report = cleanup(
            settings,
            session_factory(settings, engine=engine),
            dry_run=not args.apply,
            now=utcnow(),
        )
    finally:
        engine.dispose()
    for item in report.candidates:
        print(f"{item.category}\t{item.size}\t{item.path}\t{item.reason}")
    for refusal in report.refused:
        print(f"refused\t{refusal.path}\t{refusal.reason}")
    verb = "would remove" if report.dry_run else "removed"
    count = len(report.candidates) if report.dry_run else len(report.deleted)
    print(f"{verb} {count} item(s); {len(report.refused)} refused")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
