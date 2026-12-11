"""Licensed music library (Spec §9.3: music only from an internal library with usage rights).

`MusicLibrary.import_asset(path, rights_note, approved_by)` is the only way music enters the
system: the file is hashed (SHA-256, the identity: importing the same bytes again returns the
same asset), probed for duration and codec, copied to `music/<asset_id>/track.<ext>` under the
data root and stored `active` together with the rights note and the reviewer. Without a
non-blank rights note and a reviewer nothing is stored. The renderer reaches a track only
through `approved(asset_id)`, which refuses anything that is not active with rights evidence.
"""

import json
import os
import shutil
import uuid
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from vian_studio.config import Settings, resolve_under_data_root
from vian_studio.domain.enums import MusicAssetStatus
from vian_studio.domain.errors import InvalidMediaError, MusicRightsError, NotFoundError
from vian_studio.media.ffmpeg import FfmpegTools, MediaCommandError, run_tool
from vian_studio.models import MusicAsset
from vian_studio.models.base import utcnow
from vian_studio.sources.storage import sha256_file

AUDIO_EXTENSIONS = frozenset({"mp3", "wav", "m4a", "aac", "ogg", "flac", "opus"})
_MAX_MUSIC_BYTES = 200 * 1024 * 1024
_PROBE_TIMEOUT = 60.0


def _probe_music(tools: FfmpegTools, path: Path) -> tuple[int, str]:
    """(duration_ms, audio codec) or `InvalidMediaError` when `path` has no audio stream."""
    args = [
        tools.ffprobe, "-v", "error", "-print_format", "json",
        "-show_format", "-show_streams", str(path),
    ]  # fmt: skip
    try:
        stdout = run_tool(args, timeout=_PROBE_TIMEOUT, paths=(path,))
        data: Any = json.loads(stdout.decode("utf-8", errors="replace"))
    except (MediaCommandError, json.JSONDecodeError) as exc:
        raise InvalidMediaError(f"{path.name}: not readable audio") from exc
    streams = data.get("streams") if isinstance(data, dict) else None
    audio = next(
        (s for s in streams or [] if isinstance(s, dict) and s.get("codec_type") == "audio"), None
    )
    if audio is None:
        raise InvalidMediaError(f"{path.name}: no audio stream")
    fmt = data.get("format") or {}
    for raw in (fmt.get("duration"), audio.get("duration")):
        try:
            seconds = float(str(raw))
        except (TypeError, ValueError):
            continue
        if seconds > 0:
            return round(seconds * 1000), str(audio.get("codec_name") or "unknown")
    raise InvalidMediaError(f"{path.name}: audio has no duration")


def is_usable(asset: MusicAsset) -> bool:
    """Active with a non-blank rights note and reviewer (the same rule as the DB check)."""
    return (
        asset.status is MusicAssetStatus.ACTIVE
        and bool((asset.rights_note or "").strip())
        and bool((asset.approved_by or "").strip())
    )


class MusicLibrary:
    def __init__(
        self, settings: Settings, factory: sessionmaker[Session], tools: FfmpegTools
    ) -> None:
        self.settings = settings
        self.factory = factory
        self.tools = tools

    def import_asset(
        self,
        path: Path,
        rights_note: str,
        approved_by: uuid.UUID,
        *,
        title: str | None = None,
    ) -> MusicAsset:
        """Import and activate a track. `approved_by` is stored as `str(uuid)`."""
        if not (rights_note or "").strip():
            raise MusicRightsError("a music asset needs a rights note")
        if not isinstance(approved_by, uuid.UUID):
            raise MusicRightsError("a music asset needs the reviewer who approved its licence")
        extension = path.suffix.lower().lstrip(".")
        if extension not in AUDIO_EXTENSIONS:
            raise InvalidMediaError(f"{path.name}: unsupported music file type {extension!r}")
        if not path.is_file():
            raise InvalidMediaError(f"{path.name}: file not found")
        if path.stat().st_size > _MAX_MUSIC_BYTES:
            raise InvalidMediaError(f"{path.name}: music file is too large")
        duration_ms, _codec = _probe_music(self.tools, path)
        digest = sha256_file(path)

        existing = self._by_hash(digest)
        if existing is not None and existing.status is MusicAssetStatus.ACTIVE:
            return existing
        asset_id = existing.id if existing is not None else uuid.uuid4()
        relative = (
            existing.file_path if existing is not None else f"music/{asset_id}/track.{extension}"
        )
        target = resolve_under_data_root(relative, settings=self.settings)
        created_dir = not target.parent.exists()
        self._copy(path, target, digest)
        try:
            return self._store(
                existing,
                asset_id,
                relative,
                digest,
                duration_ms,
                rights_note.strip(),
                str(approved_by),
                title or path.stem,
            )
        except BaseException:
            if existing is None:
                target.unlink(missing_ok=True)
                if created_dir:
                    shutil.rmtree(target.parent, ignore_errors=True)
            raise

    def approved(self, asset_id: str) -> MusicAsset:
        """The active, licensed asset `asset_id`; raises when unknown or not usable."""
        try:
            key = uuid.UUID(str(asset_id))
        except ValueError as exc:
            raise NotFoundError(f"music asset {asset_id!r} not found") from exc
        with self.factory() as session:
            asset = session.get(MusicAsset, key)
            if asset is None:
                raise NotFoundError(f"music asset {asset_id!r} not found")
            if not is_usable(asset):
                raise MusicRightsError(
                    f"music asset {asset_id!r} is not an approved licensed track"
                )
            session.expunge(asset)
            return asset

    def active_ids(self) -> frozenset[str]:
        with self.factory() as session:
            rows = session.scalars(
                select(MusicAsset).where(MusicAsset.status == MusicAssetStatus.ACTIVE)
            )
            return frozenset(str(a.id) for a in rows if is_usable(a))

    def retire(self, asset_id: uuid.UUID) -> None:
        with self.factory() as session:
            asset = session.get(MusicAsset, asset_id)
            if asset is None:
                raise NotFoundError(f"music asset {asset_id!r} not found")
            asset.status = MusicAssetStatus.RETIRED
            session.commit()

    def audio_file(self, asset: MusicAsset) -> Path:
        return resolve_under_data_root(asset.file_path, settings=self.settings)

    # ------------------------------------------------------------------ internals
    def _by_hash(self, digest: str) -> MusicAsset | None:
        with self.factory() as session:
            asset = session.scalars(select(MusicAsset).where(MusicAsset.hash == digest)).first()
            if asset is not None:
                session.expunge(asset)
            return asset

    @staticmethod
    def _copy(source: Path, target: Path, digest: str) -> None:
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.is_file() and sha256_file(target) == digest:
            return
        temp = target.with_name(f".{target.name}.{uuid.uuid4().hex}.tmp")
        try:
            shutil.copyfile(source, temp)
            if sha256_file(temp) != digest:
                raise OSError("music file changed while it was being copied")
            os.replace(temp, target)
        finally:
            temp.unlink(missing_ok=True)

    def _store(
        self,
        existing: MusicAsset | None,
        asset_id: uuid.UUID,
        relative: str,
        digest: str,
        duration_ms: int,
        rights_note: str,
        approved_by: str,
        title: str,
    ) -> MusicAsset:
        with self.factory() as session:
            asset = session.get(MusicAsset, asset_id) if existing is not None else None
            if asset is None:
                asset = MusicAsset(id=asset_id, title=title[:255], file_path=relative, hash=digest)
                session.add(asset)
            asset.duration_ms = duration_ms
            asset.rights_note = rights_note
            asset.approved_by = approved_by
            asset.approved_at = utcnow()
            asset.status = MusicAssetStatus.ACTIVE
            try:
                session.commit()
            except IntegrityError:
                session.rollback()
                winner = self._by_hash(digest)
                if winner is None:
                    raise
                return winner
            session.refresh(asset)
            session.expunge(asset)
            return asset
