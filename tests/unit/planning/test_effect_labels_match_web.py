"""Staff read the owner's words for every effect (spec "Giao diện"), never a raw value; the web
copy of the end card length matches the renderer's."""

import re
from pathlib import Path

from vian_studio.planning.effects import (
    END_CARD_MS,
    LAYOUTS,
    LOOKS,
    MOTIONS,
    STICKERS,
    TEXT_ANIMATIONS,
)

LABELS = Path(__file__).resolve().parents[3] / "apps" / "web" / "src" / "lib" / "labels.ts"
GLOSSARY = {  # the spec's words; "Lùi chậm" for zoom_out is the plan's decision 5
    "TEXT_ANIMATION_LABELS": {
        "pop": "Bật lên",
        "fade": "Hiện dần",
        "typewriter": "Gõ chữ",
        "highlight": "Tô nổi",
        "wave": "Nổi sóng",
        "bounce": "Rơi nảy",
        "slide_in": "Trượt vào",
        "shake_text": "Rung chữ",
        "color_shift": "Đổi màu",
        "karaoke": "Sáng từng từ",
        "slam": "Chữ dập",
        "marker": "Khối màu quét",
        "punch": "Mở đầu phóng mạnh",
    },
    "MOTION_LABELS": {
        "zoom_in": "Phóng chậm",
        "zoom_out": "Lùi chậm",
        "push_in": "Đẩy vào",
        "spotlight": "Soi chi tiết",
        "pan_left": "Lia trái",
        "pan_right": "Lia phải",
        "pan_up": "Lia lên",
        "pan_down": "Lia xuống",
        "swing": "Nghiêng nhẹ",
        "shake": "Rung",
        "freeze_push": "Đứng hình rồi phóng",
        "speed_ramp": "Tua nhanh rồi hãm chậm",
        "boomerang": "Lặp xuôi ngược",
        "rack_focus": "Mờ sang nét",
        "letterbox": "Mở rèm điện ảnh",
        "shutter": "Chớp màn trập",
    },
    "LOOK_LABELS": {
        "warm": "Màu ấm",
        "vivid": "Màu rực",
        "bw_reveal": "Đen trắng → màu",
        "fade_in_color": "Màu đậm dần",
        "warm_bloom": "Toả sáng ấm",
    },
    "LAYOUT_LABELS": {
        "split2": "Hai ô",
        "split3": "Ba ô",
        "grid4": "Lưới bốn ô",
        "side2": "Hai ô ngang",
        "pip": "Hình trong hình",
        "polaroid": "Thẻ ảnh nghiêng",
    },
    "STICKER_LABELS": {
        "yum": "Thèm ăn",
        "drool": "Chảy nước miếng",
        "fire": "Nóng hổi",
        "heart": "Tim",
        "sparkle": "Lấp lánh",
        "wow": "Ngạc nhiên",
        "ok": "Chuẩn",
        "star_eyes": "Mê tít",
    },
}
VALUES = {
    "TEXT_ANIMATION_LABELS": TEXT_ANIMATIONS,
    "MOTION_LABELS": MOTIONS,
    "LOOK_LABELS": LOOKS,
    "LAYOUT_LABELS": LAYOUTS,
    "STICKER_LABELS": STICKERS,
}


def block(text: str, name: str) -> str:
    match = re.search(rf"export const {name}[^=]*= \{{(?P<body>.*?)\n\}};", text, re.S)
    assert match, f"{name} not found in labels.ts"
    return match.group("body")


def test_every_effect_value_has_its_staff_word_on_the_web() -> None:
    text = LABELS.read_text(encoding="utf-8")
    for name, words in GLOSSARY.items():
        assert set(words) == set(VALUES[name]) - {"none", "single"}, name
        body = block(text, name)
        for key, word in words.items():
            assert f'{key}: "{word}"' in body, (name, key)
    assert 'export const END_CARD_LABEL = "Thẻ kết thúc";' in text
    assert f"export const END_CARD_MS = {END_CARD_MS};" in text


def test_the_overlay_chips_keep_the_staff_words_the_web_shows() -> None:
    """Steam, glass tag and checklist are booleans (not enum values), so their chips are single
    constants: the web carries the owner's words."""
    text = LABELS.read_text(encoding="utf-8")
    assert 'export const STEAM_LABEL = "Khói nóng";' in text
    assert 'export const GLASS_TAG_LABEL = "Nhãn tên món";' in text
    assert 'export const CHECKLIST_LABEL = "Tích món";' in text
