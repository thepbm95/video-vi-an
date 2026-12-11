"""The server's banned-word filter is the web's list (labels.ts BANNED_WORDS / TECHNICAL_CODE): the
test reads the web file, so a word added on one side only fails here."""

import re
from pathlib import Path

import pytest

from vian_studio.planning.display_text import (
    BANNED_WORDS,
    TECHNICAL_CODE_PATTERN,
    display_text,
    find_banned_words,
    has_technical_code,
    is_display_safe,
)

LABELS = Path(__file__).resolve().parents[3] / "apps" / "web" / "src" / "lib" / "labels.ts"
ENTRY = re.compile(r'^\s*\["(?P<label>[^"]+)", /(?P<pattern>.+)/(?P<flags>[a-z]*)\],$')


def web_banned_words() -> list[tuple[str, str, str]]:
    text = LABELS.read_text(encoding="utf-8")
    block = re.search(r"export const BANNED_WORDS[^=]*= \[(?P<body>.*?)\n\];", text, re.S)
    assert block, "BANNED_WORDS not found in labels.ts"
    found = [ENTRY.match(line) for line in block.group("body").splitlines() if line.strip()]
    assert all(found), "a BANNED_WORDS line of labels.ts has a shape this test does not read"
    return [(m["label"], m["pattern"], m["flags"]) for m in found if m]


def test_the_banned_words_are_the_web_list_in_the_same_order() -> None:
    assert list(BANNED_WORDS) == web_banned_words()


def test_the_technical_code_pattern_is_the_web_one() -> None:
    text = LABELS.read_text(encoding="utf-8")
    match = re.search(r"export const TECHNICAL_CODE = /(?P<pattern>.+)/;", text)
    assert match, "TECHNICAL_CODE not found in labels.ts"
    assert match["pattern"] == TECHNICAL_CODE_PATTERN


@pytest.mark.parametrize(
    ("text", "labels"),
    [
        ("Cảnh quay cận tay cuốn", []),
        ("Giữ nguyên timeline này", ["timeline"]),
        ("Storyboards và concept", ["concept", "storyboard"]),
        ("lỗi trong JSON", ["JSON"]),
        ("mã tác vụ 12", ["mã tác vụ"]),
        ("MÃ BĂM của clip", ["mã băm"]),
        ("đặt [hook_text] vào đầu", ["[khoá]"]),
        ("mở ở 127.0.0.1", ["127.0.0.1"]),
        ("sha256", ["SHA-256"]),
        ("Kịch bản và bảng phân cảnh", []),
        ("jobless", []),  # a word that only starts with a banned one
        ("qc", []),  # QC is case-sensitive, as on the web
    ],
)
def test_find_banned_words(text: str, labels: list[str]) -> None:
    assert find_banned_words(text) == labels


def test_a_snake_case_code_is_a_technical_identifier() -> None:
    assert has_technical_code("đang ở keep_source_audio")
    assert not has_technical_code("Cảnh gói chả cá - cận cảnh")


def test_display_safety_and_the_fallback() -> None:
    assert is_display_safe("Cận cảnh đĩa chả cá") and is_display_safe(None)
    assert not is_display_safe("timeline lỗi") and not is_display_safe("food_close_up")
    assert display_text("  Cận cảnh  ", "Cảnh") == "Cận cảnh"
    assert display_text("timeline lỗi", "Cảnh") == "Cảnh"
    assert display_text("", "Cảnh") == "Cảnh" and display_text(None, "Cảnh") == "Cảnh"


def test_files_is_banned_as_well() -> None:
    """K3 vòng 3: "files" (số nhiều) cũng là từ cấm, như ở web."""
    from vian_studio.planning.display_text import find_banned_words as banned

    assert banned("Có 2 files trùng") == ["file"]
