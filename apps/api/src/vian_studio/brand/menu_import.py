"""Strict schema and parser for the owner-approved menu file (`menu/vian-menu.json`).

The restaurant site publishes its menu as images only, so the owner supplies a transcription of
the menu photos. `parse_menu_file(raw_bytes)` validates it and returns an `OwnerMenu`; it never
touches the database. Rules:
- the file must carry `needs_owner_review: false`, a non-blank `owner_approved_on` date and an
  empty `aliases_to_confirm`, otherwise `MenuImportRefused` (the owner has not signed it off);
- unknown or missing fields, negative/non-integer prices, empty names, a dish with both a single
  and a Vừa/Nhỏ price (or only one size), and duplicate names/aliases are `MenuImportError`
  (duplicates are compared by `name_key`: case, punctuation and spacing ignored, diacritics kept);
- an alias that only differs from its own dish name by case/punctuation/spacing is dropped;
- names and aliases are stored NFC with single spaces; matching tolerance (diacritic folding,
  near spelling) stays in `EvidenceResolver`.
Error messages name the field, never echo file values.
"""

import json
from dataclasses import dataclass, field
from datetime import date
from typing import Annotated, Any, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    StrictInt,
    ValidationError,
    field_validator,
    model_validator,
)

from vian_studio.domain.errors import MenuImportError, MenuImportRefused
from vian_studio.intelligence.text import normalize_text, tokens

MAX_NAME_LENGTH = 255  # menu_items.canonical_name
MAX_MENU_BYTES = 2 * 1024 * 1024

Price = Annotated[StrictInt, Field(ge=0)]
Page = Annotated[StrictInt, Field(ge=1)]


def name_key(name: str) -> str:
    """Identity of a dish name for de-duplication: case, punctuation and spacing ignored."""
    return " ".join(tokens(name))


def _clean(value: str) -> str:
    text = normalize_text(value)
    if not text:
        raise ValueError("must not be blank")
    if len(text) > MAX_NAME_LENGTH:
        raise ValueError(f"must be at most {MAX_NAME_LENGTH} characters")
    return text


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class MenuItemRow(_Strict):
    category: str
    name: str
    page: Page
    price: Price | None = None
    price_vua: Price | None = None
    price_nho: Price | None = None
    signature: StrictBool = False
    note: str | None = None
    aliases: list[str] = Field(default_factory=list)

    @field_validator("category", "name")
    @classmethod
    def _text(cls, value: str) -> str:
        return _clean(value)

    @field_validator("aliases")
    @classmethod
    def _aliases(cls, value: list[str]) -> list[str]:
        return [_clean(alias) for alias in value]

    @model_validator(mode="after")
    def _drop_redundant_aliases(self) -> "MenuItemRow":
        # "Bắp cải luộc chấm trứng" for "Bắp cải luộc (chấm trứng)": same dish name, no alias.
        own = name_key(self.name)
        self.aliases = [alias for alias in self.aliases if name_key(alias) != own]
        return self

    @model_validator(mode="after")
    def _prices(self) -> "MenuItemRow":
        sized = (self.price_vua is not None, self.price_nho is not None)
        if self.price is None and sized != (True, True):
            raise ValueError("needs either price or both price_vua and price_nho")
        if self.price is not None and any(sized):
            raise ValueError("price cannot be combined with price_vua/price_nho")
        return self


class MenuSetRow(_Strict):
    name: str
    page: Page
    price: Price
    serves: Annotated[StrictInt, Field(ge=1)]
    dishes: Annotated[list[str], Field(min_length=1)]

    @field_validator("name")
    @classmethod
    def _name(cls, value: str) -> str:
        return _clean(value)

    @field_validator("dishes")
    @classmethod
    def _dishes(cls, value: list[str]) -> list[str]:
        return [_clean(dish) for dish in value]


@dataclass(frozen=True)
class MenuEntry:
    """One nameable thing on the menu: a dish or a set."""

    kind: Literal["item", "set"]
    name: str
    aliases: list[str]
    category: str
    page: int
    # Prices, signature flag, set contents: kept as snapshot metadata, never put in names.
    details: dict[str, Any] = field(default_factory=dict)


class OwnerMenu(_Strict):
    restaurant: str
    source: str
    currency_unit: str
    vat_included: StrictBool
    notes: list[str]
    needs_owner_review: StrictBool
    owner_approved_on: str
    aliases_to_confirm: list[str]
    extras: list[str]
    items: Annotated[list[MenuItemRow], Field(min_length=1)]
    sets: list[MenuSetRow]

    @field_validator("owner_approved_on")
    @classmethod
    def _approval_date(cls, value: str) -> str:
        try:
            return date.fromisoformat(value.strip()).isoformat()
        except ValueError:
            raise ValueError("must be an ISO date (YYYY-MM-DD)") from None

    @model_validator(mode="after")
    def _unique_names(self) -> "OwnerMenu":
        owners: dict[str, str] = {}
        for entry in self.entries:
            for text in (entry.name, *entry.aliases):
                key = name_key(text)
                if key in owners:
                    raise ValueError("trùng tên món hoặc tên gọi trong tệp thực đơn")
                owners[key] = entry.name
        return self

    @property
    def entries(self) -> list[MenuEntry]:
        result = [
            MenuEntry(
                kind="item",
                name=row.name,
                aliases=list(row.aliases),
                category=row.category,
                page=row.page,
                details=row.model_dump(
                    mode="json", exclude={"name", "aliases", "category", "page"}, exclude_none=True
                ),
            )
            for row in self.items
        ]
        result.extend(
            MenuEntry(
                kind="set",
                name=row.name,
                aliases=[],
                category="set",
                page=row.page,
                details=row.model_dump(mode="json", exclude={"name", "page"}),
            )
            for row in self.sets
        )
        return result


def _describe(error: ValidationError) -> str:
    parts = []
    for item in error.errors(include_input=False, include_url=False):
        where = ".".join(str(p) for p in item["loc"]) or "file"
        parts.append(f"{where}: {item['msg']}")
    return "; ".join(parts[:8])


def _require_owner_approval(data: dict[str, Any]) -> None:
    if data.get("needs_owner_review") is not False:
        raise MenuImportRefused("Không nhập thực đơn: tệp chưa được chủ quán duyệt xong.")
    approved = data.get("owner_approved_on")
    if not isinstance(approved, str) or not approved.strip():
        raise MenuImportRefused("Không nhập thực đơn: tệp thiếu ngày chủ quán duyệt")
    if data.get("aliases_to_confirm"):
        raise MenuImportRefused("Không nhập thực đơn: còn tên gọi chưa xác nhận trong tệp")


def parse_menu_file(raw: bytes) -> OwnerMenu:
    if len(raw) > MAX_MENU_BYTES:
        raise MenuImportError(f"Tệp thực đơn lớn hơn {MAX_MENU_BYTES} byte")
    try:
        data = json.loads(raw.decode("utf-8-sig"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise MenuImportError("Tệp thực đơn không phải JSON UTF-8 hợp lệ") from exc
    if not isinstance(data, dict):
        raise MenuImportError("Tệp thực đơn phải là một đối tượng JSON")
    _require_owner_approval(data)
    try:
        return OwnerMenu.model_validate(data)
    except ValidationError as exc:
        raise MenuImportError(f"Tệp thực đơn không hợp lệ: {_describe(exc)}") from exc
