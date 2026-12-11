"""`name_key` is how the menu file's duplicate dish names and aliases are detected: case,
punctuation and spacing are ignored, diacritics are kept."""

import pytest

from vian_studio.brand.menu_import import name_key


@pytest.mark.parametrize(
    ("name", "key"),
    [
        ("Cá kho tộ", "cá kho tộ"),
        ("  CÁ  KHO, TỘ!! ", "cá kho tộ"),
        ("Bắp cải luộc (chấm trứng)", "bắp cải luộc chấm trứng"),
        ("Bắp cải luộc chấm trứng", "bắp cải luộc chấm trứng"),
        ("Gỏi cuốn-tôm 2", "gỏi cuốn tôm 2"),
        ("Phở bò", "phở bò"),
        ("Cá kho tô", "cá kho tô"),
        ("ca kho to", "ca kho to"),
        ("---", ""),
        ("", ""),
    ],
)
def test_name_key_ignores_case_punctuation_and_spacing(name: str, key: str) -> None:
    assert name_key(name) == key


def test_name_key_keeps_diacritics_so_different_dishes_stay_apart() -> None:
    assert name_key("Cá kho tộ") != name_key("Cá kho tô")
    assert name_key("Cá kho tộ") != name_key("ca kho to")
