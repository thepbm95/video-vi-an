"""Seed brand snapshots/menu items directly for evidence tests."""

import uuid
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from vian_studio.domain.enums import BrandSnapshotStatus, EvidenceStatus
from vian_studio.models import BrandSnapshot, MenuItem
from vian_studio.repositories import BrandSnapshotRepository

MenuSpec = tuple[str, list[str]]


def seed_snapshot(
    factory: sessionmaker[Session],
    items: list[MenuSpec],
    *,
    status: BrandSnapshotStatus = BrandSnapshotStatus.APPROVED,
    source_url: str = "https://nhahangvian.com/thuc-don/",
    content_hash: str | None = None,
    replace_approved: bool = False,
) -> tuple[uuid.UUID, dict[str, uuid.UUID]]:
    """Insert a snapshot with `items` (canonical name, aliases); returns ids by canonical name."""
    approved = status is BrandSnapshotStatus.APPROVED
    with factory() as session:
        if approved and replace_approved:  # what BrandSyncService.approve does
            for old in session.scalars(
                select(BrandSnapshot).where(BrandSnapshot.status == BrandSnapshotStatus.APPROVED)
            ):
                old.status = BrandSnapshotStatus.SUPERSEDED
        snapshot = BrandSnapshot(
            source_url=source_url,
            fetched_at=datetime.now(UTC),
            content_hash=content_hash or uuid.uuid4().hex + uuid.uuid4().hex,
            status=status,
            approved_by="reviewer-1" if approved else None,
            approved_at=datetime.now(UTC) if approved else None,
        )
        session.add(snapshot)
        session.flush()
        ids: dict[str, uuid.UUID] = {}
        for name, aliases in items:
            item = MenuItem(
                snapshot_id=snapshot.id,
                canonical_name=name,
                aliases=aliases,
                status=EvidenceStatus.VERIFIED if approved else EvidenceStatus.PROVISIONAL,
            )
            session.add(item)
            session.flush()
            ids[name] = item.id
        session.commit()
        return snapshot.id, ids


def active_snapshot_id(factory: sessionmaker[Session]) -> uuid.UUID | None:
    """The single approved snapshot, or None when there is none (or more than one)."""
    with factory() as session:
        approved = BrandSnapshotRepository(session).list_approved()
        return approved[0].id if len(approved) == 1 else None


def active_menu_names(factory: sessionmaker[Session]) -> set[str]:
    """Canonical names of the verified items of the approved snapshot (what planning reads)."""
    with factory() as session:
        items = BrandSnapshotRepository(session).approved_menu_items()
        return {i.canonical_name for i in items if i.status is EvidenceStatus.VERIFIED}
