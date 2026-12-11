"""Brand / menu: owner menu file upload and the active menu (Spec §8.2, §16)."""

import uuid
from datetime import datetime

from fastapi import APIRouter, Request
from pydantic import BaseModel
from starlette.concurrency import run_in_threadpool

from vian_studio.api.dependencies import AuditDep, FactoryDep, PrincipalDep, SettingsDep
from vian_studio.api.errors import ApiError
from vian_studio.api.uploads import JSON_TYPES, looks_like_json, store_upload
from vian_studio.brand.menu_import import MAX_MENU_BYTES
from vian_studio.brand.service import BrandSyncService
from vian_studio.config import resolve_under_data_root
from vian_studio.domain.enums import BrandSnapshotStatus, EvidenceStatus
from vian_studio.domain.errors import MenuImportError, MenuImportRefused
from vian_studio.models import BrandSnapshot, MenuItem
from vian_studio.repositories import BrandSnapshotRepository

router = APIRouter(tags=["brand"])
INBOX_MENU = "inbox/menu"


class SnapshotOut(BaseModel):
    id: uuid.UUID
    source_url: str
    status: BrandSnapshotStatus
    fetched_at: datetime
    approved_by: str | None = None
    approved_at: datetime | None = None
    item_count: int
    created_at: datetime


class MenuItemOut(BaseModel):
    id: uuid.UUID
    canonical_name: str
    aliases: list[str]
    status: EvidenceStatus
    evidence_ref: str | None = None


def _snapshot_out(snapshot: BrandSnapshot, item_count: int) -> SnapshotOut:
    return SnapshotOut(
        id=snapshot.id,
        source_url=snapshot.source_url,
        status=snapshot.status,
        fetched_at=snapshot.fetched_at,
        approved_by=snapshot.approved_by,
        approved_at=snapshot.approved_at,
        item_count=item_count,
        created_at=snapshot.created_at,
    )


def _item(item: MenuItem) -> MenuItemOut:
    return MenuItemOut(
        id=item.id,
        canonical_name=item.canonical_name,
        aliases=[a for a in item.aliases if isinstance(a, str)],
        status=item.status,
        evidence_ref=item.evidence_ref,
    )


def _service(settings: SettingsDep, factory: FactoryDep) -> BrandSyncService:
    return BrandSyncService(settings, factory)


@router.post(
    "/brand/menu",
    response_model=SnapshotOut,
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {"application/json": {"schema": {"type": "object"}}},
        }
    },
)
async def import_owner_menu(
    request: Request,
    settings: SettingsDep,
    factory: FactoryDep,
    audit: AuditDep,
    who: PrincipalDep,
) -> SnapshotOut:
    """Import the owner-approved menu file (raw JSON body). The body is stored under a generated
    name in the upload inbox and imported from there; no path is ever taken from the client.
    The import approves the menu in the same step, recording the signed-in reviewer."""
    stored = await store_upload(
        request,
        settings,
        directory=INBOX_MENU,
        types=JSON_TYPES,
        max_bytes=MAX_MENU_BYTES,
        sniff=looks_like_json,
    )
    path = resolve_under_data_root(stored.relative, settings=settings)
    try:
        snapshot = await run_in_threadpool(
            lambda: _service(settings, factory).import_menu_file(
                path,
                reviewer=who.user_id,
                on_commit=lambda session: audit.record(
                    who,
                    "brand.import_menu",
                    "upload",
                    stored.upload_id,
                    {"size": stored.size},
                    session=session,
                ),
            )
        )
    except MenuImportRefused as exc:
        raise ApiError(409, "menu_refused", str(exc)) from exc
    except MenuImportError as exc:
        raise ApiError(422, "menu_invalid", str(exc)) from exc
    finally:
        path.unlink(missing_ok=True)
    return _snapshot_out(snapshot, len(snapshot.menu_items))


@router.get("/brand/menu-items", response_model=list[MenuItemOut])
def active_menu_items(factory: FactoryDep) -> list[MenuItemOut]:
    """The dishes of the approved snapshot: the only menu Claude and the validator may use."""
    with factory() as session:
        items = BrandSnapshotRepository(session).approved_menu_items()
        return [_item(i) for i in items if i.status is EvidenceStatus.VERIFIED]
