"""Menu snapshots: import the owner's menu file and approve it (Spec §8.2).

Flow:
1. `import_menu_file(path, reviewer=...)` validates the owner-approved menu file and stores its
   bytes as evidence under `brand/snapshots/<id>/vian-menu.json`.
2. The snapshot is keyed by `(owner-menu:vian-menu.json, sha256 of the file bytes)`: importing the
   same bytes again returns the existing snapshot (any status) and writes nothing; a lost
   creation race (UNIQUE violation) also returns the winner.
3. New content is `staged` and inactive; its menu items are `provisional`.
4. `approve(snapshot_id, reviewer_id)` is one transaction: the current `approved` snapshot (if
   any) becomes `superseded`, the target becomes `approved` (recording `approved_by` and
   `approved_at`) and its items become `verified`. If anything fails nothing changes. Only
   `staged` (or a previously `superseded`) snapshots can be approved; re-approving an approved
   one is a no-op. `import_menu_file` always ends with `approve`.
5. Only the `approved` snapshot supplies active menu items
   (`BrandSnapshotRepository.approved_menu_items`).

`reviewer_id` may be a UUID (as the API passes it) or a string; it is stored as `str(...)` in
the TEXT column `approved_by` and must be non-blank and at most 120 characters.
"""

import hashlib
import logging
import os
import shutil
import uuid
from collections.abc import Callable
from pathlib import Path

from sqlalchemy import update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from vian_studio.brand.menu_import import MAX_MENU_BYTES, MenuEntry, OwnerMenu, parse_menu_file
from vian_studio.config import Settings, resolve_under_data_root
from vian_studio.domain.enums import BrandSnapshotStatus, EvidenceStatus
from vian_studio.domain.errors import BrandSnapshotStateError, MenuImportError
from vian_studio.models import BrandSnapshot, MenuItem
from vian_studio.models.base import utcnow
from vian_studio.repositories import BrandSnapshotRepository, MenuItemRepository

logger = logging.getLogger(__name__)

MAX_REVIEWER_LENGTH = 120  # brand_snapshots.approved_by
_SNAPSHOT_DIR = "brand/snapshots"
OWNER_MENU_FILENAME = "vian-menu.json"  # stored copy name and the evidence_ref label
OWNER_MENU_SOURCE = f"owner-menu:{OWNER_MENU_FILENAME}"  # BrandSnapshot.source_url


def _reviewer_text(reviewer_id: uuid.UUID | str) -> str:
    text = str(reviewer_id).strip()
    if not text:
        raise ValueError("reviewer id must not be blank")
    if len(text) > MAX_REVIEWER_LENGTH:
        raise ValueError(f"reviewer id must be at most {MAX_REVIEWER_LENGTH} characters")
    return text


def _write_atomic(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f"{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        temp.write_bytes(data)
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def _read_menu_file(path: Path) -> bytes:
    """Bytes of the owner menu file (bounded); errors never include the path."""
    try:
        if not path.is_file():
            raise MenuImportError("menu file not found or not a regular file")
        with path.open("rb") as handle:
            raw = handle.read(MAX_MENU_BYTES + 1)
    except OSError as exc:
        raise MenuImportError("menu file could not be read") from exc
    if len(raw) > MAX_MENU_BYTES:
        raise MenuImportError(f"menu file is larger than {MAX_MENU_BYTES} bytes")
    return raw


def _evidence_ref(entry: MenuEntry) -> str:
    return f"{OWNER_MENU_SOURCE}#page-{entry.page};category={entry.category}"


def _detach(session: Session, snapshot: BrandSnapshot) -> BrandSnapshot:
    session.refresh(snapshot)
    _ = snapshot.menu_items  # load before detaching
    session.expunge_all()
    return snapshot


class BrandSyncService:
    def __init__(self, settings: Settings, factory: sessionmaker[Session]) -> None:
        self._settings = settings
        self._factory = factory

    # ------------------------------------------------------------------ owner menu file
    def import_menu_file(
        self,
        path: Path,
        *,
        reviewer: uuid.UUID | str,
        on_commit: Callable[[Session], None] | None = None,
    ) -> BrandSnapshot:
        """Import the owner-approved menu file as the single approved snapshot.

        The file is validated first (`parse_menu_file`; unreviewed or malformed files raise
        `MenuImportError` and nothing is written). Every dish and set becomes a menu item, staged
        and then approved through `approve`, so the previous approved snapshot is superseded.
        Content is keyed by `(owner-menu:vian-menu.json, sha256 of the file bytes)`: importing
        the same bytes again returns the existing snapshot (re-approving it if it had been
        superseded), changed bytes create a new snapshot. Prices and flags stay in
        `extracted_data`; names, aliases and `evidence_ref` carry no prices or local paths.
        """
        approver = _reviewer_text(reviewer)
        raw = _read_menu_file(path)
        menu = parse_menu_file(raw)
        content_hash = hashlib.sha256(raw).hexdigest()

        with self._factory() as session:
            existing = BrandSnapshotRepository(session).find_by_content(
                OWNER_MENU_SOURCE, content_hash
            )
            existing_id = existing.id if existing is not None else None
        if existing_id is not None:
            logger.info("owner menu snapshot %s unchanged", existing_id)
            return self.approve(existing_id, approver, on_commit=on_commit)

        snapshot_id = uuid.uuid4()
        directory = resolve_under_data_root(
            f"{_SNAPSHOT_DIR}/{snapshot_id}", settings=self._settings
        )
        try:
            staged = self._create_owner_menu(snapshot_id, directory, raw, content_hash, menu)
        except IntegrityError:
            shutil.rmtree(directory, ignore_errors=True)
            with self._factory() as session:
                winner = BrandSnapshotRepository(session).find_by_content(
                    OWNER_MENU_SOURCE, content_hash
                )
                if winner is None:
                    raise
                logger.info("owner menu snapshot %s was created concurrently", winner.id)
                staged = _detach(session, winner)
        except BaseException:
            shutil.rmtree(directory, ignore_errors=True)
            raise
        return self.approve(staged.id, approver, on_commit=on_commit)

    def _create_owner_menu(
        self,
        snapshot_id: uuid.UUID,
        directory: Path,
        raw: bytes,
        content_hash: str,
        menu: OwnerMenu,
    ) -> BrandSnapshot:
        raw_ref = f"{_SNAPSHOT_DIR}/{snapshot_id}/{OWNER_MENU_FILENAME}"
        _write_atomic(directory / OWNER_MENU_FILENAME, raw)
        entries = menu.entries
        with self._factory() as session:
            snapshot = BrandSnapshot(
                id=snapshot_id,
                source_url=OWNER_MENU_SOURCE,
                fetched_at=utcnow(),
                content_hash=content_hash,
                raw_ref=raw_ref,
                extracted_data={
                    "source": "owner_menu_file",
                    "sha256": content_hash,
                    "restaurant": menu.restaurant,
                    "owner_approved_on": menu.owner_approved_on,
                    "currency_unit": menu.currency_unit,
                    "vat_included": menu.vat_included,
                    "extras": menu.extras,
                    "item_count": len(menu.items),
                    "set_count": len(menu.sets),
                    "entries": [
                        {
                            "name": e.name,
                            "kind": e.kind,
                            "category": e.category,
                            "page": e.page,
                            "details": e.details,
                        }
                        for e in entries
                    ],
                },
                status=BrandSnapshotStatus.STAGED,
            )
            session.add(snapshot)
            session.flush()
            for entry in entries:
                session.add(
                    MenuItem(
                        snapshot_id=snapshot_id,
                        canonical_name=entry.name,
                        aliases=list(entry.aliases),
                        evidence_ref=_evidence_ref(entry),
                        status=EvidenceStatus.PROVISIONAL,
                    )
                )
            session.commit()
            return _detach(session, snapshot)

    # ------------------------------------------------------------------ approval
    def approve(
        self,
        snapshot_id: uuid.UUID,
        reviewer_id: uuid.UUID | str,
        *,
        on_commit: Callable[[Session], None] | None = None,
    ) -> BrandSnapshot:
        """Make `snapshot_id` the single active snapshot, superseding the previous one.

        `on_commit(session)` runs inside the transaction just before it commits, so a caller
        (the API's audit trail) is recorded atomically with the approval."""
        approver = _reviewer_text(reviewer_id)
        with self._factory() as session:
            # The UPDATE is the first statement so the transaction takes SQLite's write lock
            # before reading anything; concurrent approvals therefore serialize.
            session.execute(
                update(BrandSnapshot)
                .where(
                    BrandSnapshot.status == BrandSnapshotStatus.APPROVED,
                    BrandSnapshot.id != snapshot_id,
                )
                .values(status=BrandSnapshotStatus.SUPERSEDED)
            )
            snapshot = BrandSnapshotRepository(session).require(snapshot_id)
            if snapshot.status is BrandSnapshotStatus.APPROVED:
                if on_commit is not None:
                    on_commit(session)
                session.commit()
                return _detach(session, snapshot)
            if snapshot.status not in (BrandSnapshotStatus.STAGED, BrandSnapshotStatus.SUPERSEDED):
                raise BrandSnapshotStateError(
                    f"a {snapshot.status.value} snapshot cannot be approved"
                )
            items = MenuItemRepository(session).list_for_snapshot(snapshot_id)
            if not items:
                # Approving nothing would supersede the real menu and switch the dish guard off.
                raise BrandSnapshotStateError(
                    "Bản chụp không có món nào; không thể duyệt (menu đang dùng được giữ nguyên)."
                )
            snapshot.status = BrandSnapshotStatus.APPROVED
            snapshot.approved_by = approver
            snapshot.approved_at = utcnow()
            for item in items:
                item.status = EvidenceStatus.VERIFIED
            if on_commit is not None:
                on_commit(session)
            session.commit()
            logger.info("brand snapshot %s approved", snapshot_id)
            return _detach(session, snapshot)
