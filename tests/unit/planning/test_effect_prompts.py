"""The timeline prompt names exactly the effects the format's validator accepts (one source:
planning/formats.py), and the rules that keep effects honest."""

from typing import get_args

import pytest
from tests.helpers.planning import concept

from vian_studio.planning.effects import SOFT_TRANSITIONS
from vian_studio.planning.formats import FORMATS
from vian_studio.planning.prompts import (
    ANIMATION_TEXT,
    EDITORIAL_RULES,
    EFFECT_RULES,
    LAYOUT_TEXT,
    LOOK_TEXT,
    MOTION_TEXT,
    TIMELINE_PROMPT_VERSION,
    TRANSITION_TEXT,
    EditorialQcRequest,
    TimelineRequest,
    effects_text,
    format_rules_text,
    render_qc_prompt,
    render_timeline_prompt,
)
from vian_studio.planning.schemas import ConceptDraft
from vian_studio.rendering.filtergraph import FOCUS_ZOOM_GAIN, ZOOM_GAIN


def request(video_format: str | None) -> TimelineRequest:
    return TimelineRequest(
        concept_id="c-1",
        concept=ConceptDraft.model_validate(concept("food_craving")),
        shortlist=(),
        voiceover_allowed=False,
        video_format=video_format,
    )


@pytest.mark.parametrize("key", sorted(FORMATS))
def test_the_effect_lines_name_exactly_what_the_format_allows(key: str) -> None:
    fmt = FORMATS[key]
    text = effects_text(fmt)
    for name, words in ANIMATION_TEXT.items():
        assert (words in text) == (name in fmt.text_animations), (key, name)
    for name, words in MOTION_TEXT.items():
        assert (words in text) == (name in fmt.motions), (key, name)
    for name, words in LAYOUT_TEXT.items():
        assert (words in text) == (name in fmt.layouts), (key, name)
    default = "true" if fmt.end_card_default else "false"
    assert f"end_card mặc định của kiểu này: {default}" in text
    assert "tiếng" not in text  # no format relies on sound


def test_multi_panel_limits_follow_the_catalog() -> None:
    assert "tối đa 1 clip nhiều ô" in effects_text(FORMATS["top3"])
    assert "tối đa 2 clip nhiều ô" in effects_text(FORMATS["story"])
    assert "tối đa 1 clip nhiều ô" in effects_text(FORMATS["kitchen"])  # side2 since grid4/side2


def test_the_timeline_prompt_carries_the_effects_of_its_format() -> None:
    prompt = render_timeline_prompt(request("top3"))
    assert EFFECT_RULES in prompt
    assert effects_text(FORMATS["top3"]) in prompt
    legacy = render_timeline_prompt(request(None))  # old path: the pillar's legacy format
    assert effects_text(FORMATS["story"]) in legacy


def test_the_rules_keep_dish_evidence_and_restaurant_info_out_of_claude_hands() -> None:
    assert "scene_text của chính cảnh trong ô" in EFFECT_RULES
    assert "không viết tên quán, địa chỉ, hotline" in EFFECT_RULES
    assert "2,5 giây" in EFFECT_RULES


def test_format_rules_and_the_qc_prompt_do_not_change() -> None:
    assert "zoom" not in format_rules_text(FORMATS["story"])
    qc = render_qc_prompt(EditorialQcRequest(timeline={}, beats=(), pillar="food_craving"))
    assert EFFECT_RULES not in qc


def test_the_timeline_prompt_version_was_bumped_for_effects() -> None:
    assert TIMELINE_PROMPT_VERSION == "timeline-v18"


def test_a_dish_named_in_a_panel_may_cite_that_panel_scene() -> None:
    """EFFECT_RULES asks a panel label's dish to cite THAT panel's scene: the general evidence
    rule must allow a panel scene too, or the two rules contradict each other."""
    assert "một clip hoặc ô (panel) đã dùng trong tracks.video" in EDITORIAL_RULES
    assert "scene_id của một clip đã dùng" not in EDITORIAL_RULES
    assert "trích scene_text của chính cảnh trong ô đó" in EFFECT_RULES


def test_the_rules_ask_for_visible_effects_and_named_side_items() -> None:
    """Owner 2026-11-07: effects were barely visible, and a cut to bún / mắm tôm / nước chấm had
    no text. Effects are expected, not optional; a side item on screen gets a short text."""
    assert "tuỳ chọn" not in EFFECT_RULES
    assert "Mọi chữ đều có animation" in EFFECT_RULES
    assert "món kèm, đồ chấm" in EFFECT_RULES
    assert "gọi chung" in EFFECT_RULES  # unsure what is in the bowl: no guessed dish name
    # a menu name the clip does not show (bún) is never written: a generic word instead (the
    # dish-name evidence rule has no staff override without clip text)
    assert "dùng từ chung KHÔNG chứa tên món" in EFFECT_RULES


def test_the_zoom_wording_follows_the_renderer_constant() -> None:
    top = round(100 * (1 + ZOOM_GAIN))
    assert f"100→{top}%" in MOTION_TEXT["zoom_in"]
    assert f"{top}→100%" in MOTION_TEXT["zoom_out"]
    assert "110" not in MOTION_TEXT["zoom_in"] + MOTION_TEXT["zoom_out"]


def test_the_zoom_wording_gives_the_focused_zoom_its_own_percentage() -> None:
    focus_top = f"{round(100 * (1 + FOCUS_ZOOM_GAIN))}%"
    assert focus_top in MOTION_TEXT["zoom_in"]
    assert focus_top in MOTION_TEXT["zoom_out"]


def test_the_prompt_says_focus_aims_zooms_and_spotlights_and_null_is_the_centre() -> None:
    assert "zoom_in, zoom_out, push_in" in EFFECT_RULES
    assert "spotlight" in EFFECT_RULES and "null = giữa khung" in EFFECT_RULES
    assert "lệch khỏi giữa khung" in EFFECT_RULES  # give it when the dish is off-centre
    for name in ("zoom_in", "zoom_out", "push_in"):
        assert "focus" in MOTION_TEXT[name], name


# ---------------------------------------------------------------- choosing guidance (task X6)
def _bullet(start: str) -> str:
    """The line of EFFECT_RULES that begins with `- {start}`."""
    (line,) = [ln for ln in EFFECT_RULES.split("\n") if ln.startswith(f"- {start}")]
    return line


MOOD_CHOICES = {
    "Êm, chậm, gợi thèm": [
        "dissolve",
        "fade_white",
        "blur",
        "circle_open",
        "pan_left",
        "pan_right",
        "pan_up",
        "pan_down",
        "swing",
        "wave",
        "warm",
        "fade_in_color",
        "warm_bloom",
        "light_leak",
        "rack_focus",
        "steam",
    ],
    "Nhanh, vui, dồn dập": [
        "slide",
        "slide_right",
        "slide_up",
        "slide_down",
        "wipe_left",
        "wipe_right",
        "radial",
        "pixelize",
        "shake",
        "bounce",
        "slide_in",
        "shake_text",
        "vivid",
        "whip",
        "flash_hit",
        "spin",
        "zoom_through",
        "speed_ramp",
        "boomerang",
        "shutter",
    ],
    "Khoe món hoàn chỉnh": [
        "bw_reveal",
        "circle_open",
        "spotlight",
        "zoom_in",
        "focus",
        "warm_bloom",
        "shutter",
        "glass_tag",
        "letterbox",
    ],
    "Chuyển phân đoạn": ["split_curtain", "cube_flip", "lens_warp"],
    "So sánh hai thứ": ["side2", "karaoke", "grid4", "pip", "polaroid"],
}


def test_the_rules_open_with_what_effects_are_for_and_one_style() -> None:
    first = EFFECT_RULES.split("\n")[0]
    assert "phục vụ tâm trạng của kịch bản và mắt người xem" in first
    assert "MỘT phong cách thống nhất" in first
    assert "buổi trình diễn mọi hiệu ứng" in first
    assert "Hiệu ứng không đổi thời lượng" in first


@pytest.mark.parametrize("mood", sorted(MOOD_CHOICES))
def test_each_mood_names_the_effects_that_suit_it(mood: str) -> None:
    line = _bullet(mood)
    for name in MOOD_CHOICES[mood]:
        assert name in line, (mood, name)


def test_every_value_the_mood_guidance_names_is_a_real_value() -> None:
    import re

    from vian_studio.planning.effects import LAYOUTS, LOOKS, MOTIONS, TEXT_ANIMATIONS
    from vian_studio.planning.formats import Transition

    real = {*TEXT_ANIMATIONS, *MOTIONS, *LOOKS, *LAYOUTS, *get_args(Transition), "focus"}
    real |= {"steam", "glass_tag"}  # the clip's boolean overlays
    for names in MOOD_CHOICES.values():
        assert set(names) <= real, set(names) - real
    # no underscore-name in the guidance is a typo of a value
    mentioned = set(re.findall(r"\b[a-z]+(?:_[a-z0-9]+)+\b", EFFECT_RULES))
    fields = {
        "transition_out",
        "source_out_ms",
        "source_in_ms",
        "dish_name",
        "scene_text",
        "end_card",
    }
    assert mentioned - fields - real == set()


@pytest.mark.parametrize(
    "rule",
    [
        "không dùng cùng một kiểu quá hai lần liên tiếp",  # soft transitions
        "không dùng cùng một animation cho quá ba chữ liên tiếp",
        "khoảng một phần ba số clip một ô",
        "tối đa một cái trong mỗi 5 giây",
        "polaroid và bw_reveal mỗi video một lần",
        "shake tối đa hai lần",
        "spotlight tối đa một lần mỗi 10 giây",
        "color_shift, karaoke chỉ cho câu tối đa 14 từ",
        "label chỉ dùng cho layout split2/split3",
        "đừng đặt chữ hook hoặc cta",
        "Đa số mối nối là cắt thẳng",
        "hook dùng kiểu mạnh nhất",
        "none luôn hợp lệ",
        "chỉ đặt khi món rõ ràng lệch khỏi giữa khung",
        "marker tối đa 2 lần và chỉ cho tên món hoặc câu chốt",
        "punch chỉ cho hook",
        "freeze_push tối đa một lần, cho cảnh món hoàn chỉnh",
        "chữ slam cho hook và câu ngắn",
    ],
)
def test_each_restraint_rule_is_said_once_in_the_whole_prompt(rule: str) -> None:
    for key in ("story", "top3", "slow_closeup", "kitchen", "guest_pov", "space", "fast_montage"):
        assert render_timeline_prompt(request(key)).count(rule) == 1, (key, rule)


def test_the_format_rules_no_longer_repeat_the_soft_transition_sentence() -> None:
    text = format_rules_text(FORMATS["story"])
    assert "transition_out chỉ dùng:" in text  # the allowed transitions stay in the format rules
    assert "Đa số mối nối" not in text and "quá hai lần" not in text


def test_every_allowed_value_is_in_the_prompt_of_its_format() -> None:
    """The mood guidance may name a value the format lacks (the hard limit follows right after);
    what a format allows must always be named, with its description."""
    for key, fmt in FORMATS.items():
        prompt = render_timeline_prompt(request(key))
        for name in fmt.transitions:
            assert TRANSITION_TEXT[name] in prompt, (key, name)
        for values, words in (
            (fmt.text_animations, ANIMATION_TEXT),
            (fmt.motions, MOTION_TEXT),
            (fmt.looks, LOOK_TEXT),
            (fmt.layouts, LAYOUT_TEXT),
        ):
            for name in values:
                assert words[name] in prompt, (key, name)
        assert "Giới hạn cứng của kiểu này" in prompt


def test_the_hard_limit_comes_after_the_guidance_and_before_the_rest() -> None:
    prompt = render_timeline_prompt(request("top3"))
    rules = prompt.index(EFFECT_RULES)
    limits = prompt.index(effects_text(FORMATS["top3"]))
    assert rules < limits < prompt.index("Chính sách âm thanh")


def test_a_revision_prompt_carries_the_same_guidance() -> None:
    revised = TimelineRequest(
        concept_id="c-1",
        concept=ConceptDraft.model_validate(concept("food_craving")),
        shortlist=(),
        voiceover_allowed=False,
        video_format="story",
        revision={"notes": "thêm chữ", "qc_issues": [], "previous": {}},
    )
    prompt = render_timeline_prompt(revised)
    assert EFFECT_RULES in prompt and effects_text(FORMATS["story"]) in prompt
    assert "bản SỬA" in prompt


def test_the_rules_cap_strong_transitions_at_two_and_name_the_soft_ones() -> None:
    names = ", ".join(SOFT_TRANSITIONS)  # built from the same tuple the house rules use
    assert (
        f"Mỗi video dùng tối đa 2 chuyển cảnh mạnh (mọi kiểu trừ {names}): đặt chúng ở hai chỗ "
        "đáng nhấn nhất"
    ) in EFFECT_RULES
    assert "Giữa hai chỗ đó vẫn dùng đều các hiệu ứng nhẹ (chữ chạy, phóng, lia)." in EFFECT_RULES


NEW_ANIMATIONS = ("slam", "marker", "punch")
TIME_MOTIONS = ("speed_ramp", "boomerang", "rack_focus", "letterbox", "shutter")


def test_the_intro_motion_lines_are_the_planned_wording() -> None:
    # Rewritten in timeline-v18 (a look, then when to use it): at most 20 words a line.
    assert MOTION_TEXT["rack_focus"].startswith("rack_focus (hình mờ rồi nét dần vào món;")
    assert MOTION_TEXT["letterbox"].startswith("letterbox (hai dải đen mở như rèm điện ảnh;")
    assert MOTION_TEXT["shutter"].startswith("shutter (chớp máy ảnh rồi đứng hình;")
    for name in ("rack_focus", "letterbox", "shutter"):
        assert len(MOTION_TEXT[name].split()) <= 20, name


def test_the_time_motion_lines_are_short_and_do_not_lean_on_sound() -> None:
    assert MOTION_TEXT["speed_ramp"].startswith(
        "speed_ramp (tua nhanh rồi hãm chậm ở đỉnh động tác;"
    )
    assert MOTION_TEXT["boomerang"].startswith("boomerang (đoạn ngắn chạy xuôi ngược xuôi;")
    for name in TIME_MOTIONS:
        assert "tiếng" not in MOTION_TEXT[name]
        assert len(MOTION_TEXT[name].split()) <= 20  # timeline-v18: one line, at most 20 words


@pytest.mark.parametrize("key", sorted(FORMATS))
def test_the_new_effects_are_named_exactly_where_the_format_allows_them(key: str) -> None:
    fmt = FORMATS[key]
    text = effects_text(fmt)
    for name in NEW_ANIMATIONS:
        assert (ANIMATION_TEXT[name] in text) == (name in fmt.text_animations), (key, name)
    assert (MOTION_TEXT["freeze_push"] in text) == ("freeze_push" in fmt.motions), key
    for name in TIME_MOTIONS:
        assert (MOTION_TEXT[name] in text) == (name in fmt.motions), (key, name)


def test_the_new_prompt_lines_are_the_planned_wording() -> None:
    assert ANIMATION_TEXT["slam"] == "slam (chữ đập vào theo cụm 2–3 từ; hợp câu ngắn, nhịp nhanh)"
    assert ANIMATION_TEXT["marker"] == (
        "marker (khối màu quét sau cụm highlight_text, chữ trên khối đổi mực tối; "
        "hợp tên món, câu chốt)"
    )
    assert ANIMATION_TEXT["punch"] == (
        "punch (chữ hook phóng to rồi thu về trong 0,6 giây, hình đầu kéo lùi theo; "
        "chỉ cho hook_primary ở 0 ms, hook khoảng 4 từ)"
    )
    assert MOTION_TEXT["freeze_push"] == (
        "freeze_push (cuối cảnh hình đứng lại và đẩy vào 130% tối đa 1,4 giây; "
        "cho cảnh món hoàn chỉnh dài từ 1,2 giây; có focus thì đẩy vào focus)"
    )
    assert "chữ slam cho hook và câu ngắn" in EFFECT_RULES


def test_the_cap_sits_next_to_the_transition_advice() -> None:
    lines = EFFECT_RULES.split("\n")
    advice = next(i for i, ln in enumerate(lines) if ln.startswith("- Đa số mối nối"))
    assert lines[advice + 1].startswith("- Mỗi video dùng tối đa 2 chuyển cảnh mạnh")
