"""Thông tin nhà hàng (Cài đặt): what the end card may say, as the owner saved it.

Stored as ONE row of the existing `settings` table (key `restaurant_info`, JSON value): no
migration, and `api/app_settings.EDITABLE` does not list the key, so the generic settings API
neither shows nor accepts it. The map image is re-encoded on upload (Pillow: decoded, RGB, at most
960x960, PNG, metadata dropped) into `brand/map/<id>.png` under the data root, so the renderer
only ever reads a PNG this code wrote; it is found by its generated id, never by a client path.
"""

import re
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

from PIL import Image, UnidentifiedImageError
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator
from sqlalchemy.orm import Session

from vian_studio.config import Settings, resolve_under_data_root
from vian_studio.domain.errors import UnsafePathError
from vian_studio.repositories import SettingRepository

RESTAURANT_INFO_KEY = "restaurant_info"
MAP_DIR = "brand/map"
MAP_INBOX = "inbox/map"
MAX_MAP_BYTES = 5 * 1024 * 1024
MAX_MAP_PIXELS = 40_000_000  # refuse decompression bombs before decoding
MAP_SIZE = (960, 960)
MAP_TYPES: dict[str, str] = {"image/png": "png", "image/jpeg": "jpg"}
_MAP_ID = re.compile(r"[0-9a-f]{32}")
_NUMBERED_BRANCH = re.compile(r"(cơ sở|chi nhánh)\s*(\d+)", re.IGNORECASE)


def short_branch_name(name: str) -> str:
    """A branch named "Cơ Sở 1" next to "Cơ sở 2" reads as a slip on a card that stays up for
    seconds: the numbered names are written alike ("Cơ sở 1"). Any other name is left as saved."""
    match = _NUMBERED_BRANCH.fullmatch(name.strip())
    if match is None:
        return name
    kind = "Cơ sở" if match.group(1).casefold() == "cơ sở" else "Chi nhánh"
    return f"{kind} {match.group(2)}"


class InvalidImageError(ValueError):
    """The uploaded map is not a PNG/JPEG Pillow can decode (or is absurdly large)."""


class Branch(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    name: str = Field(min_length=1, max_length=40)  # short name, e.g. "Cơ sở 1"
    address: str = Field(min_length=1, max_length=160)


class RestaurantDetails(BaseModel):
    """What the owner types (also the PUT body)."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    display_name: str = Field(min_length=1, max_length=60)
    branches: list[Branch] = Field(min_length=1, max_length=5)  # the card shows the first 2
    hotline: str | None = Field(default=None, max_length=20, pattern=r"^[0-9 +().-]{6,20}$")
    invite: str | None = Field(default=None, max_length=120)
    map_upload_id: str | None = Field(default=None, pattern=r"^[0-9a-f]{32}$")

    @field_validator("hotline", "invite", "map_upload_id", mode="before")
    @classmethod
    def _blank_is_none(cls, value: Any) -> Any:
        return None if isinstance(value, str) and not value.strip() else value


class RestaurantInfo(RestaurantDetails):
    updated_by: str | None = Field(default=None, max_length=120)
    updated_at: datetime | None = None


def looks_like_image(head: bytes) -> bool:
    """PNG or JPEG magic bytes (the upload sniff; decoding is checked by `normalize_map`)."""
    return head.startswith(b"\x89PNG\r\n\x1a\n") or head.startswith(b"\xff\xd8\xff")


def load_restaurant_info(session: Session) -> RestaurantInfo | None:
    """The saved info, or None when nothing (or nothing valid) is saved."""
    raw = SettingRepository(session).get_value(RESTAURANT_INFO_KEY)
    if not isinstance(raw, dict):
        return None
    try:
        return RestaurantInfo.model_validate(raw)
    except ValidationError:
        return None


def save_restaurant_info(session: Session, info: RestaurantInfo) -> None:
    SettingRepository(session).set(RESTAURANT_INFO_KEY, info.model_dump(mode="json"))


def map_file(settings: Settings, upload_id: str | None) -> Path | None:
    """The stored map PNG of `upload_id` (a generated id only), or None."""
    if upload_id is None or _MAP_ID.fullmatch(upload_id) is None:
        return None
    try:
        path = resolve_under_data_root(f"{MAP_DIR}/{upload_id}.png", settings=settings)
    except UnsafePathError:
        return None
    return path if path.is_file() else None


def normalize_map(source: Path, target: Path) -> None:
    """Decode `source` (PNG/JPEG), drop metadata and alpha, fit it in `MAP_SIZE` and write a
    PNG to `target` atomically. `InvalidImageError` when it is not a usable image."""
    try:
        with Image.open(source) as image:
            # "MPO": a JPEG with extra pictures (many phone cameras); the first one is used
            if image.format not in {"PNG", "JPEG", "MPO"}:
                raise InvalidImageError(f"not a PNG/JPEG image: {image.format}")
            width, height = image.size
            if width * height > MAX_MAP_PIXELS:
                raise InvalidImageError("the image is too large")
            image.load()
            picture = image.convert("RGB")
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as exc:
        raise InvalidImageError("the image cannot be decoded") from exc
    picture.thumbnail(MAP_SIZE)
    target.parent.mkdir(parents=True, exist_ok=True)
    temp = target.with_name(f".{target.name}.{uuid.uuid4().hex}.tmp")
    try:
        picture.save(temp, format="PNG")
        temp.replace(target)
    finally:
        temp.unlink(missing_ok=True)
