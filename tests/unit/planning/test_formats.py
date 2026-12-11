"""The format catalog: one place for the rules of every kind of video (spec phần 2 §A)."""

import pytest

from vian_studio.planning.formats import (
    FORMAT_KEYS,
    FORMATS,
    PILLAR_FORMATS,
    Step,
    effective_position,
    format_of,
    get_format,
    match_steps,
    rank_candidates,
    resolve_format,
    sequence_text,
)

ALL = frozenset(FORMAT_KEYS)


def test_catalog_has_the_seven_formats_of_the_spec_with_their_vietnamese_names() -> None:
    assert FORMAT_KEYS == (
        "story", "top3", "slow_closeup", "kitchen", "guest_pov", "space", "fast_montage",
    )  # fmt: skip
    assert {key: FORMATS[key].name for key in FORMAT_KEYS} == {
        "story": "Kể chuyện món",
        "top3": "Top 3 món",
        "slow_closeup": "Cận cảnh chậm",
        "kitchen": "Hậu trường bếp",
        "guest_pov": "Góc nhìn khách",
        "space": "Không gian nhà hàng",
        "fast_montage": "Nhanh dồn dập",
    }
    assert all(FORMATS[key].description.endswith(".") for key in FORMAT_KEYS)


def test_every_format_can_cut_and_stays_inside_the_timeline_contract() -> None:
    for fmt in FORMATS.values():
        assert "cut" in fmt.transitions
        assert 15_000 <= fmt.duration_ms[0] < fmt.duration_ms[1] <= 60_000
        assert 0 < fmt.shot_ms[0] < fmt.shot_ms[1]
        assert set(fmt.pillars) <= {"food_craving", "brand_story"}
        assert fmt.key in PILLAR_FORMATS[fmt.pillars[0]]


def test_story_and_space_are_todays_two_formulas() -> None:
    assert FORMATS["story"].legacy and FORMATS["story"].pillars == ("food_craving",)
    assert FORMATS["space"].legacy and FORMATS["space"].pillars == ("brand_story",)
    assert FORMATS["story"].shot_ms == (600, 2_500)
    assert not any(FORMATS[key].legacy for key in FORMAT_KEYS if key not in ("story", "space"))


def test_fast_montage_is_short_and_quick_and_top3_needs_three_dishes() -> None:
    montage = FORMATS["fast_montage"]
    assert montage.duration_ms == (15_000, 20_000) and montage.shot_ms == (400, 1_000)
    assert montage.min_scenes == 16
    assert FORMATS["top3"].min_dishes == 3
    assert FORMATS["slow_closeup"].max_body_overlays == 2
    assert FORMATS["guest_pov"].no_quotes


def test_old_timelines_without_a_format_are_read_as_the_formula_of_their_pillar() -> None:
    assert resolve_format(None, "food_craving") is FORMATS["story"]
    assert resolve_format(None, "brand_story") is FORMATS["space"]
    assert resolve_format("top3", "food_craving") is FORMATS["top3"]
    assert resolve_format("dance", "brand_story") is FORMATS["space"]
    assert resolve_format(None, "trend") is None
    assert get_format("kitchen") is FORMATS["kitchen"] and get_format(3) is None


def test_format_of_reads_the_stored_value_then_the_pillar() -> None:
    assert format_of({"format": "kitchen"}, "brand_story") == "kitchen"
    assert format_of({"beats": []}, "food_craving") == "story"
    assert format_of(None, "brand_story") == "space"
    assert format_of({"format": "bogus"}, "food_craving") == "story"
    assert format_of({}, None) is None


def test_steps_are_matched_in_order_with_their_counts() -> None:
    top3 = FORMATS["top3"].steps
    assert match_steps(["hook", "item", "item", "item", "cta"], top3)
    assert not match_steps(["hook", "item", "item", "cta"], top3)  # only two dishes
    assert not match_steps(["hook", "cta", "item", "item", "item"], top3)  # wrong order
    guest = FORMATS["guest_pov"].steps
    assert match_steps(["arrival", "table", "food", "interaction"], guest)
    assert match_steps(["arrival", "table", "food", "reaction", "interaction"], guest)
    assert not match_steps(["table", "arrival", "food", "reaction"], guest)
    optional = (Step(("a",)), Step(("b",), 0, 1), Step(("c",)))
    assert match_steps(["a", "c"], optional) and match_steps(["a", "b", "c"], optional)
    assert sequence_text(FORMATS["top3"]) == "hook -> item x3-3 -> cta|interaction"


def test_ai_choice_offers_the_formats_unused_for_longest_first() -> None:
    assert rank_candidates("food_craving", [], ALL) == ["story", "top3", "slow_closeup"]
    # never used formats lead, in the preference order of the pillar; the latest is left out
    assert rank_candidates("food_craving", ["story"], ALL) == ["top3", "slow_closeup", "kitchen"]
    used = ["slow_closeup", "top3", "kitchen", "guest_pov", "fast_montage", "story"]
    assert rank_candidates("food_craving", used, ALL) == ["story", "fast_montage", "guest_pov"]
    assert rank_candidates("brand_story", ["kitchen"], ALL) == ["space", "guest_pov"]
    # formats without the footage they need are not offered
    no_top3 = ALL - {"top3"}
    assert rank_candidates("food_craving", [], no_top3, limit=2) == ["story", "slow_closeup"]
    # the latest format is offered again only when it is the only one possible
    assert rank_candidates("brand_story", ["space"], {"space"}) == ["space"]
    assert rank_candidates("trend", [], ALL) == []


def test_ten_ai_choices_never_repeat_a_format_back_to_back() -> None:
    pillars = ["food_craving", "brand_story", "food_craving", "food_craving", "brand_story"] * 2
    history: list[str] = []
    for pillar in pillars:
        history.insert(0, rank_candidates(pillar, history, ALL)[0])
    picks = list(reversed(history))
    assert all(a != b for a, b in zip(picks, picks[1:], strict=False))
    assert len(set(picks)) >= 6


def test_effective_position_uses_overlay_then_format_then_style() -> None:
    kitchen = FORMATS["kitchen"]
    assert effective_position("body", "middle", kitchen) == "middle"
    assert effective_position("body", None, kitchen) == "top"
    assert effective_position("body", None, FORMATS["story"]) == "bottom"
    assert effective_position("hook_primary", None, kitchen) == "top"
    assert effective_position("cta", None, None) == "bottom"


# The new effects of the 2026-11-11 plan: exactly what each format gains (text, motion).
NEW_TEXT = {"slam", "marker", "punch"}
NEW_MOTION = {"freeze_push", "speed_ramp", "boomerang", "rack_focus", "letterbox", "shutter"}
PLAN_NEW_EFFECTS = {
    "story": (
        {"slam", "marker", "punch"},
        {"freeze_push", "speed_ramp", "rack_focus", "letterbox", "shutter"},
    ),
    "top3": ({"slam", "marker", "punch"}, {"freeze_push", "speed_ramp", "shutter"}),
    "kitchen": ({"slam", "marker", "punch"}, {"freeze_push", "speed_ramp", "boomerang"}),
    "guest_pov": ({"punch"}, {"boomerang", "rack_focus"}),
    "space": ({"punch"}, {"rack_focus", "letterbox"}),
    "fast_montage": ({"slam", "punch"}, {"speed_ramp", "boomerang"}),
    "slow_closeup": (set(), {"rack_focus", "letterbox"}),
}


@pytest.mark.parametrize("key", FORMAT_KEYS)
def test_each_format_gains_exactly_the_new_effects_the_plan_gives_it(key: str) -> None:
    texts, motions = PLAN_NEW_EFFECTS[key]
    assert FORMATS[key].text_animations & NEW_TEXT == texts
    assert FORMATS[key].motions & NEW_MOTION == motions


def test_only_top3_shows_numerals() -> None:
    assert [key for key in FORMAT_KEYS if FORMATS[key].numerals] == ["top3"]


@pytest.mark.parametrize("key", FORMAT_KEYS)
def test_no_format_relies_on_sound(key: str) -> None:
    text = FORMATS[key].beat_text.casefold()
    for word in ("tiếng sôi", "nghe tiếng", "âm thanh của"):
        assert word not in text
