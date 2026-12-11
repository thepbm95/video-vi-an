"""The editing route says each transition in the owner's words (phase B, task G3fix).

One source: dieu-phoi/giai-doan-b/nhan-B.md, section C (the web copy is `TRANSITION_LABELS` in
apps/web/src/lib/labels.ts, held to the same list by test_transition_labels_match_web.py)."""

from typing import get_args

from vian_studio.planning.formats import Transition
from vian_studio.planning.timeline_edit import TRANSITION_LABELS

OWNER_NAMES: dict[str, str] = {
    "cut": "Cắt thẳng",
    "match_cut": "Cắt nối nhịp",
    "dissolve": "Mờ chồng",
    "fade_black": "Tối dần rồi sáng",
    "blur": "Nhoè rồi rõ",
    "slide": "Trượt ngang",
    "zoom": "Phóng chuyển cảnh",
    "slide_right": "Trượt sang phải",
    "slide_up": "Trượt lên trên",
    "slide_down": "Trượt xuống dưới",
    "wipe_left": "Quét sang trái",
    "wipe_right": "Quét sang phải",
    "circle_open": "Mở vòng tròn",
    "circle_close": "Đóng vòng tròn",
    "fade_white": "Loé trắng chuyển",
    "radial": "Quét xoay tròn",
    "pixelize": "Vỡ hạt chuyển",
    "whip": "Vụt ngang nhoè",
    "zoom_through": "Phóng xuyên cảnh",
    "flash_hit": "Loé sáng ấm",
    "spin": "Xoay tròn cảnh",
    "cube_flip": "Lật khối",
    "light_leak": "Vệt nắng quét",
    "lens_warp": "Phồng rồi bung",
    "split_curtain": "Tách rèm đôi",
}


def test_the_editing_route_uses_the_owners_transition_names() -> None:
    assert dict(TRANSITION_LABELS) == OWNER_NAMES


def test_the_names_cover_every_transition_and_tell_them_apart() -> None:
    assert set(TRANSITION_LABELS) == set(get_args(Transition))
    assert len(TRANSITION_LABELS) == 25
    assert len(set(TRANSITION_LABELS.values())) == 25
