import copy
import json
from typing import Any

import pytest

from vian_studio.brand.menu_import import parse_menu_file
from vian_studio.domain.errors import MenuImportError, MenuImportRefused


def _menu() -> dict[str, Any]:
    return {
        "restaurant": "Vị An",
        "source": "Ảnh menu",
        "currency_unit": "nghìn đồng",
        "vat_included": False,
        "notes": ["ghi chú"],
        "needs_owner_review": False,
        "owner_approved_on": "2026-10-29",
        "aliases_to_confirm": [],
        "extras": ["Trái cây tặng kèm"],
        "items": [
            {
                "category": "Khai vị",
                "name": "Gỏi cuốn tôm thịt",
                "price_vua": 170,
                "price_nho": 119,
                "signature": True,
                "page": 1,
                "aliases": ["Gỏi cuốn tôm"],
            },
            {"category": "Canh", "name": "Canh cua mồng tơi", "price": 99, "page": 3},
        ],
        "sets": [
            {
                "name": "Set Hồ Gươm",
                "price": 190,
                "serves": 1,
                "dishes": ["Rau muống luộc", "Cơm trắng"],
                "page": 6,
            }
        ],
    }


def _parse(data: dict[str, Any]) -> Any:
    return parse_menu_file(json.dumps(data, ensure_ascii=False).encode("utf-8"))


def _mutated(mutate: Any) -> dict[str, Any]:
    data = copy.deepcopy(_menu())
    mutate(data)
    return data


def test_valid_file_yields_item_and_set_entries() -> None:
    menu = _parse(_menu())

    assert [e.name for e in menu.entries] == [
        "Gỏi cuốn tôm thịt",
        "Canh cua mồng tơi",
        "Set Hồ Gươm",
    ]
    assert [e.kind for e in menu.entries] == ["item", "item", "set"]
    assert menu.entries[0].aliases == ["Gỏi cuốn tôm"]
    assert menu.entries[0].page == 1


def test_names_are_normalized_to_nfc_and_single_spaces() -> None:
    data = _mutated(lambda d: d["items"][1].update(name="  Canh   cua mồng tơi "))

    assert _parse(data).entries[1].name == "Canh cua mồng tơi"


@pytest.mark.parametrize("flag", [True, None, "no"])
def test_refuses_file_still_needing_owner_review(flag: Any) -> None:
    data = _mutated(lambda d: d.update(needs_owner_review=flag))

    with pytest.raises(MenuImportRefused, match="chưa được chủ quán duyệt"):
        _parse(data)


def test_refuses_file_without_review_flag() -> None:
    data = _mutated(lambda d: d.pop("needs_owner_review"))

    with pytest.raises(MenuImportRefused, match="chưa được chủ quán duyệt"):
        _parse(data)


@pytest.mark.parametrize("value", [None, "", "   "])
def test_refuses_missing_owner_approval_date(value: Any) -> None:
    data = _mutated(lambda d: d.update(owner_approved_on=value))
    with pytest.raises(MenuImportRefused, match="ngày chủ quán duyệt"):
        _parse(data)

    missing = _mutated(lambda d: d.pop("owner_approved_on"))
    with pytest.raises(MenuImportRefused, match="ngày chủ quán duyệt"):
        _parse(missing)


def test_refuses_unconfirmed_aliases() -> None:
    data = _mutated(lambda d: d.update(aliases_to_confirm=["Gỏi cuốn"]))

    with pytest.raises(MenuImportRefused, match="tên gọi chưa xác nhận"):
        _parse(data)


@pytest.mark.parametrize(
    "mutate",
    [
        lambda d: d.update(surprise=1),
        lambda d: d["items"][0].update(color="red"),
        lambda d: d["sets"][0].update(color="red"),
        lambda d: d["items"][0].pop("category"),
        lambda d: d["items"][0].pop("page"),
        lambda d: d["sets"][0].pop("dishes"),
        lambda d: d.pop("items"),
        lambda d: d["items"][0].update(name=""),
        lambda d: d["items"][0].update(name="   "),
        lambda d: d["items"][0].update(name="x" * 256),
        lambda d: d["items"][0].update(price_vua=-1),
        lambda d: d["items"][1].update(price=-5),
        lambda d: d["sets"][0].update(price=-1),
        lambda d: d["items"][1].update(price="99"),
        lambda d: d["items"][1].update(price=True),
        lambda d: d["items"][1].pop("price"),  # no price at all
        lambda d: d["items"][0].update(price=10),  # single and sized prices together
        lambda d: d["items"][0].pop("price_nho"),  # only one size
        lambda d: d["items"][0].update(page=0),
        lambda d: d["sets"][0].update(serves=0),
        lambda d: d["sets"][0].update(dishes=[]),
        lambda d: d["sets"][0].update(dishes=["Cơm", " "]),
        lambda d: d["items"][0].update(aliases=["ok", ""]),
        lambda d: d["items"][0].update(owner_approved_on="x"),
        lambda d: d.update(owner_approved_on="not-a-date"),
        lambda d: d.update(items=[]),
    ],
)
def test_invalid_structure_is_rejected(mutate: Any) -> None:
    with pytest.raises(MenuImportError):
        _parse(_mutated(mutate))


@pytest.mark.parametrize(
    "mutate",
    [
        # duplicate item names, ignoring case and diacritics-preserving punctuation/spacing
        lambda d: d["items"].append(dict(d["items"][1], name="CANH CUA  mồng tơi!")),
        # an item and a set sharing a name
        lambda d: d["sets"][0].update(name="Canh cua mồng tơi"),
        # alias equals another dish's name
        lambda d: d["items"][0].update(aliases=["canh cua mồng tơi"]),
        # the same alias on two dishes
        lambda d: d["items"][1].update(aliases=["gỏi cuốn tôm"]),
        # repeated alias on one dish
        lambda d: d["items"][0].update(aliases=["Gỏi cuốn tôm", "gỏi cuốn  tôm"]),
    ],
)
def test_duplicate_names_and_aliases_are_rejected(mutate: Any) -> None:
    with pytest.raises(MenuImportError, match="trùng tên món"):
        _parse(_mutated(mutate))


def test_alias_that_only_restates_its_own_name_is_dropped() -> None:
    data = _mutated(lambda d: d["items"][0].update(aliases=["gỏi cuốn tôm thịt!", "Gỏi cuốn tôm"]))

    assert _parse(data).entries[0].aliases == ["Gỏi cuốn tôm"]


@pytest.mark.parametrize("payload", [b"", b"not json", b"[]", b'"x"', b"\xff\xfe\x00"])
def test_non_object_or_undecodable_payload_is_rejected(payload: bytes) -> None:
    with pytest.raises(MenuImportError):
        parse_menu_file(payload)


def test_error_message_does_not_echo_file_content() -> None:
    data = _mutated(lambda d: d["items"][0].update(price_vua="SECRET-VALUE"))

    with pytest.raises(MenuImportError) as info:
        _parse(data)

    assert "SECRET-VALUE" not in str(info.value)
