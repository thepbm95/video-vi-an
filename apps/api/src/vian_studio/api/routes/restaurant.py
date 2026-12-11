"""Cài đặt > Thông tin nhà hàng: the end card's only source (spec 2026-11-07 §4).

`PUT` refuses details the end card cannot hold (422 `end_card_too_long`), so staff learn it
when saving, not when a video comes out without its card. Details that fit only without the map
are saved (200) with `note = "end_card_map_dropped"`: the card will go without the map. The map
is a separate raw-body upload (PNG/JPEG <= 5 MB), re-encoded by `brand/restaurant.normalize_map`;
it is used only once a `PUT` names its id. Both calls are audited.
"""

import uuid
from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from vian_studio.api.dependencies import AuditDep, FactoryDep, PrincipalDep, SettingsDep
from vian_studio.api.errors import ApiError
from vian_studio.api.media import media_url
from vian_studio.api.routes.music import UploadOut
from vian_studio.api.uploads import store_upload
from vian_studio.brand.restaurant import (
    MAP_DIR,
    MAP_INBOX,
    MAP_TYPES,
    MAX_MAP_BYTES,
    RESTAURANT_INFO_KEY,
    Branch,
    InvalidImageError,
    RestaurantDetails,
    RestaurantInfo,
    load_restaurant_info,
    looks_like_image,
    map_file,
    normalize_map,
    save_restaurant_info,
)
from vian_studio.config import Settings, resolve_under_data_root
from vian_studio.models.base import utcnow
from vian_studio.rendering.end_card import MAX_CARD_BRANCHES, content_from_info, plan_end_card
from vian_studio.rendering.subtitles import ApproxMeasure, PillowMeasure, TextLayouter, find_font

router = APIRouter(tags=["restaurant"])


class RestaurantInfoView(BaseModel):
    saved: bool
    display_name: str = ""
    branches: list[Branch] = Field(default_factory=list)
    hotline: str | None = None
    invite: str | None = None
    map_upload_id: str | None = None
    map_url: str | None = None
    updated_by: str | None = None
    updated_at: datetime | None = None
    max_card_branches: int = MAX_CARD_BRANCHES
    # Set by PUT only: the saved details fit the end card only without the map.
    note: Literal["end_card_map_dropped"] | None = None


def _view(
    settings: Settings,
    info: RestaurantInfo | None,
    note: Literal["end_card_map_dropped"] | None = None,
) -> RestaurantInfoView:
    if info is None:
        return RestaurantInfoView(saved=False)
    found = map_file(settings, info.map_upload_id)
    return RestaurantInfoView(
        saved=True,
        display_name=info.display_name,
        branches=info.branches,
        hotline=info.hotline,
        invite=info.invite,
        map_upload_id=info.map_upload_id if found is not None else None,
        map_url=media_url("map", uuid.UUID(info.map_upload_id))
        if found is not None and info.map_upload_id
        else None,
        updated_by=info.updated_by,
        updated_at=info.updated_at,
        note=note,
    )


def _layouter(settings: Settings) -> TextLayouter:
    font = find_font(settings)
    return TextLayouter(PillowMeasure(font) if font is not None else ApproxMeasure())


@router.get("/restaurant-info", response_model=RestaurantInfoView)
def get_restaurant_info(settings: SettingsDep, factory: FactoryDep) -> RestaurantInfoView:
    with factory() as session:
        info = load_restaurant_info(session)
    return _view(settings, info)


@router.put("/restaurant-info", response_model=RestaurantInfoView)
def save_restaurant_details(
    body: RestaurantDetails,
    settings: SettingsDep,
    factory: FactoryDep,
    audit: AuditDep,
    who: PrincipalDep,
) -> RestaurantInfoView:
    found = map_file(settings, body.map_upload_id)
    if body.map_upload_id is not None and found is None:
        raise ApiError(422, "map_not_found", "Ảnh bản đồ chưa được tải lên. Chọn lại ảnh.")
    layout = plan_end_card(content_from_info(body, found, None), _layouter(settings))
    if not layout.fits:
        raise ApiError(
            422,
            "end_card_too_long",
            "Thông tin quá dài, không vừa thẻ kết thúc. Hãy viết ngắn lại.",
            details=[{"message": problem} for problem in layout.problems],
        )
    info = RestaurantInfo(**body.model_dump(), updated_by=who.display_name, updated_at=utcnow())
    with factory() as session:
        save_restaurant_info(session, info)
        audit.record(
            who,
            "restaurant.update",
            "settings",
            RESTAURANT_INFO_KEY,
            {"branches": len(info.branches), "map": info.map_upload_id is not None},
            session=session,
        )
        session.commit()
    return _view(settings, info, "end_card_map_dropped" if layout.map_dropped else None)


@router.post(
    "/restaurant-info/map",
    response_model=UploadOut,
    status_code=201,
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {t: {"schema": {"type": "string", "format": "binary"}} for t in MAP_TYPES},
        }
    },
)
async def upload_restaurant_map(
    request: Request, settings: SettingsDep, audit: AuditDep, who: PrincipalDep
) -> UploadOut:
    """Store a map picture (raw PNG/JPEG body). It is used only once `PUT` names its id."""
    stored = await store_upload(
        request,
        settings,
        directory=MAP_INBOX,
        types=MAP_TYPES,
        max_bytes=MAX_MAP_BYTES,
        sniff=looks_like_image,
    )
    source = resolve_under_data_root(stored.relative, settings=settings)
    target = resolve_under_data_root(f"{MAP_DIR}/{stored.upload_id}.png", settings=settings)
    try:
        await run_in_threadpool(normalize_map, source, target)
    except InvalidImageError as exc:
        raise ApiError(
            415, "invalid_image", "Ảnh bản đồ phải là ảnh PNG hoặc JPG mở được."
        ) from exc
    finally:
        source.unlink(missing_ok=True)
    audit.record(who, "restaurant.map_upload", "upload", stored.upload_id, {"size": stored.size})
    return UploadOut(upload_id=stored.upload_id, size=stored.size)
