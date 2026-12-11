"""Staff read the same transition words on the web as the catalog defines (phase B, U6).

The words are the owner's list (dieu-phoi/giai-doan-b/nhan-B.md, section C): name, level
(Nhẹ = a soft transition of planning/effects.py, Mạnh = a strong one) and a short description.
The web copy is `TRANSITION_LABELS` and `TRANSITION_DESCRIPTIONS` in apps/web/src/lib/labels.ts.
When the editing route (planning/timeline_edit.py) is on the branch, its own
`TRANSITION_LABELS` must say the same words."""

import re
from pathlib import Path

import pytest

from vian_studio.planning.effects import MAX_STRONG_TRANSITIONS, SOFT_TRANSITIONS
from vian_studio.planning.prompts import TRANSITION_TEXT

LABELS = Path(__file__).resolve().parents[3] / "apps" / "web" / "src" / "lib" / "labels.ts"

# id: (name, level, description). Soft ones first, as the owner's list orders them (the
# planner's own catalog order differs, so only the set of ids is compared with it).
GLOSSARY: dict[str, tuple[str, str, str]] = {
    "cut": ("Cắt thẳng", "Nhẹ", "Chuyển sang cảnh sau ngay, không có hiệu ứng."),
    "match_cut": ("Cắt nối nhịp", "Nhẹ", "Nối liền hai cảnh có dáng hoặc động tác giống nhau."),
    "dissolve": ("Mờ chồng", "Nhẹ", "Cảnh trước mờ dần hoà vào cảnh sau."),
    "fade_black": ("Tối dần rồi sáng", "Nhẹ", "Hình tối xuống nền đen rồi mở sang cảnh mới."),
    "blur": ("Nhoè rồi rõ", "Nhẹ", "Cảnh mờ nhoè nhẹ rồi rõ dần sang cảnh sau."),
    "slide": ("Trượt ngang", "Mạnh", "Cảnh mới trượt ngang qua để thay cảnh cũ."),
    "zoom": ("Phóng chuyển cảnh", "Mạnh", "Phóng to nhanh vào khung hình để sang cảnh mới."),
    "slide_right": ("Trượt sang phải", "Mạnh", "Cảnh mới trượt sang phải để thế chỗ cảnh cũ."),
    "slide_up": ("Trượt lên trên", "Mạnh", "Cảnh mới đẩy từ dưới lên thay cảnh cũ."),
    "slide_down": ("Trượt xuống dưới", "Mạnh", "Cảnh mới trượt từ trên xuống thay cảnh cũ."),
    "wipe_left": ("Quét sang trái", "Mạnh", "Đường quét chạy sang trái, lộ dần cảnh mới."),
    "wipe_right": ("Quét sang phải", "Mạnh", "Đường quét chạy sang phải, lộ dần cảnh mới."),
    "circle_open": ("Mở vòng tròn", "Mạnh", "Vòng tròn mở rộng từ giữa, lộ ra cảnh mới."),
    "circle_close": ("Đóng vòng tròn", "Mạnh", "Vòng tròn thu nhỏ vào giữa rồi sang cảnh mới."),
    "fade_white": ("Loé trắng chuyển", "Mạnh", "Màn hình sáng trắng nhẹ rồi hiện cảnh mới."),
    "radial": ("Quét xoay tròn", "Mạnh", "Cảnh mới quét theo vòng tròn như kim đồng hồ."),
    "pixelize": ("Vỡ hạt chuyển", "Mạnh", "Hình vỡ thành các ô vuông nhỏ rồi ghép cảnh mới."),
    "whip": ("Vụt ngang nhoè", "Mạnh", "Cảnh vụt ngang, nhoè nhanh sang cảnh kế."),
    "zoom_through": ("Phóng xuyên cảnh", "Mạnh", "Hình phóng sâu rồi mở ra cảnh kế."),
    "flash_hit": ("Loé sáng ấm", "Mạnh", "Ánh ấm loé lên đúng lúc đổi cảnh."),
    "spin": ("Xoay tròn cảnh", "Mạnh", "Khung hình xoay tròn để lộ cảnh tiếp theo."),
    "cube_flip": ("Lật khối", "Mạnh", "Cảnh trước lật như mặt khối sang cảnh sau."),
    "light_leak": ("Vệt nắng quét", "Mạnh", "Một vệt sáng ấm quét ngang toàn khung hình."),
    "lens_warp": ("Phồng rồi bung", "Mạnh", "Hình phồng cong ở giữa rồi bung sang cảnh mới."),
    "split_curtain": ("Tách rèm đôi", "Mạnh", "Cảnh trước tách đôi sang hai bên, lộ cảnh sau."),
}


def block(text: str, name: str) -> str:
    match = re.search(rf"export const {name}[^=]*= \{{(?P<body>.*?)\n\}};", text, re.S)
    assert match, f"{name} not found in labels.ts"
    return match.group("body")


def entries(body: str) -> list[tuple[str, str]]:
    return re.findall(r'^  (\w+): "([^"]+)",$', body, re.M)


def test_the_glossary_covers_the_whole_catalog() -> None:
    assert set(GLOSSARY) == set(TRANSITION_TEXT)
    assert len(GLOSSARY) == 25


def test_level_in_the_glossary_is_the_soft_list_of_the_house_rules() -> None:
    soft = {key for key, (_, level, _) in GLOSSARY.items() if level == "Nhẹ"}
    assert soft == set(SOFT_TRANSITIONS)
    # The web shows "x/2" from the server's max_strong; it keeps no copy of the number.
    assert MAX_STRONG_TRANSITIONS == 2


def test_web_names_and_descriptions_match_the_glossary() -> None:
    text = LABELS.read_text(encoding="utf-8")
    names = entries(block(text, "TRANSITION_LABELS"))
    descriptions = entries(block(text, "TRANSITION_DESCRIPTIONS"))
    assert dict(names) == {key: name for key, (name, _, _) in GLOSSARY.items()}
    assert dict(descriptions) == {key: description for key, (_, _, description) in GLOSSARY.items()}
    assert len(names) == len(descriptions) == len(GLOSSARY)  # no id twice


def test_a_description_is_at_most_twelve_words_and_never_a_raw_value() -> None:
    for key, (name, _, description) in GLOSSARY.items():
        assert len(description.split()) <= 12, key
        assert key not in name and key not in description, key


def test_the_editing_route_says_the_same_words_as_the_web() -> None:
    timeline_edit = pytest.importorskip("vian_studio.planning.timeline_edit")
    assert dict(timeline_edit.TRANSITION_LABELS) == {
        key: name for key, (name, _, _) in GLOSSARY.items()
    }
