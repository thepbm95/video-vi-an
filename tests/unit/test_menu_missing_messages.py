"""Every "no approved menu" message is Vietnamese and says exactly how to fix it."""

import pytest

from vian_studio.domain.menu_messages import MENU_MISSING_MESSAGE
from vian_studio.planning.service import MenuNotApprovedError
from vian_studio.speech.protocols import BrandMenuMissingError


def _is_actionable(text: str) -> None:
    assert "vian_studio.brand.import_menu" in text
    assert "--file" in text and "--reviewer" in text
    assert "thực đơn" in text
    assert "duyệt" in text
    for english in ("approve the menu", "brand step", "no approved menu"):
        assert english not in text


def test_shared_message_is_actionable() -> None:
    _is_actionable(MENU_MISSING_MESSAGE)


def test_tts_error_is_actionable() -> None:
    _is_actionable(str(BrandMenuMissingError()))


def test_planner_error_is_actionable() -> None:
    assert issubclass(MenuNotApprovedError, Exception)
    _is_actionable(str(MenuNotApprovedError(MENU_MISSING_MESSAGE)))


@pytest.mark.parametrize("word", ["vian-menu.json", "POST /api/brand/menu"])
def test_message_names_both_ways_to_load_the_menu(word: str) -> None:
    assert word in MENU_MISSING_MESSAGE
