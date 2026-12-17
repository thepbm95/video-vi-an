"""The pace of a scene in the prompt (cut-and-join T3b): `nhip`, from `scenes.cut_profile`.

Only the action stretches and the shot size go in. The peaks and the cut points of the profile
(good_out_ms / good_in_ms: experimental, right ~30 % of the time on the blind check) never do.
"""

import json
from pathlib import Path

from tests.unit.planning.test_prompt_budget import fixed_request, fixed_storyboard_request

from vian_studio.intelligence.cut_profile import MAX_PACE_STRETCHES, prompt_pace
from vian_studio.planning.prompts import (
    EDITORIAL_RULES,
    ShortlistScene,
    render_storyboard_prompt,
    render_timeline_prompt,
)

PROFILE = {
    "version": "cut-profile-v2",
    "analysed_ms": 4200,
    "segments": [
        [0, 800, "still"],
        [800, 2100, "action"],
        [2100, 3000, "camera"],
        [3000, 4200, "action"],
    ],
    "peaks_ms": [1500, 3600],
    "good_out_ms": [2250, 4100],
    "good_in_ms": [600, 2800],
    "shot_size": "can",
    "luma_in": 90.5,
}


def test_the_pace_is_the_action_stretches_and_the_shot_size() -> None:
    assert prompt_pace(PROFILE) == {"dong": ["800-2100", "3000-4200"], "co": "can"}


def test_no_profile_no_pace() -> None:
    assert prompt_pace(None) is None
    assert prompt_pace({}) is None


def test_a_scene_without_an_action_stretch_has_no_pace_even_with_a_size() -> None:
    still = {"segments": [[0, 3000, "still"]], "peaks_ms": [], "good_out_ms": [250]}
    assert prompt_pace(still) is None
    assert prompt_pace({**still, "shot_size": "toan"}) is None
    pan = {"segments": [[0, 3000, "camera"]], "shot_size": "trung"}  # a pan is not an action
    assert prompt_pace(pan) is None
    assert prompt_pace({"segments": [], "shot_size": "can"}) is None


def test_a_scene_without_a_size_still_tells_its_action() -> None:
    assert prompt_pace({"segments": [[0, 900, "action"]]}) == {"dong": ["0-900"]}


def test_a_busy_scene_keeps_its_three_longest_stretches_in_time_order() -> None:
    assert MAX_PACE_STRETCHES == 3
    segments = [
        [0, 500, "action"],  # 500
        [600, 1900, "action"],  # 1300  kept
        [2000, 2300, "still"],
        [2300, 2900, "action"],  # 600
        [3000, 4100, "action"],  # 1100 kept
        [4200, 5000, "action"],  # 800  kept
    ]
    pace = prompt_pace({"segments": segments, "shot_size": "trung"})
    assert pace == {"dong": ["600-1900", "3000-4100", "4200-5000"], "co": "trung"}


def test_equal_lengths_keep_the_earlier_stretch() -> None:
    segments = [[n * 1000, n * 1000 + 500, "action"] for n in range(MAX_PACE_STRETCHES + 2)]
    pace = prompt_pace({"segments": segments})
    assert pace is not None and pace["dong"] == ["0-500", "1000-1500", "2000-2500"]


def test_peaks_and_cut_points_never_reach_the_pace_or_the_prompt() -> None:
    pace = prompt_pace(PROFILE)
    assert pace is not None
    scene = ShortlistScene("s1", "v1", 0, 4200, 0.5, keyframe=Path("k.webp"), nhip=pace)
    text = json.dumps(scene.to_prompt(), ensure_ascii=False)
    for forbidden in ("peaks", "good_out", "good_in", "1500", "3600", "2250", "4100", "luma"):
        assert forbidden not in text, forbidden
    assert '"dong": ["800-2100", "3000-4200"]' in text


def test_the_timeline_prompt_carries_the_pace_and_the_rule() -> None:
    request = fixed_request()
    pace = prompt_pace(PROFILE)
    first = ShortlistScene(**{**request.shortlist[0].__dict__, "nhip": pace})
    with_pace = type(request)(**{**request.__dict__, "shortlist": (first, *request.shortlist[1:])})
    prompt = render_timeline_prompt(with_pace)
    assert '"dong": ["800-2100", "3000-4200"]' in prompt
    assert "không đặt source_out_ms bên trong một đoạn dong" in prompt
    assert "trừ khi cảnh sau nối tiếp đúng động tác đó" in prompt
    assert "good_out" not in prompt and "peaks" not in prompt


def test_the_rule_is_one_bullet_and_the_old_rules_are_all_still_there() -> None:
    bullets = [line for line in EDITORIAL_RULES.splitlines() if "source_out_ms bên trong" in line]
    assert len(bullets) == 1
    for old in ("nằm trong start_ms–end_ms của cảnh", "Hook tối đa", "CTA ưu tiên", "claim dạng"):
        assert old in EDITORIAL_RULES


def test_the_storyboard_prompt_does_not_carry_the_pace() -> None:
    request = fixed_storyboard_request()
    first = ShortlistScene(**{**request.shortlist[0].__dict__, "nhip": prompt_pace(PROFILE)})
    board = type(request)(**{**request.__dict__, "shortlist": (first, *request.shortlist[1:])})
    assert '"nhip"' not in render_storyboard_prompt(board)


# ---- the real size with a pace on every scene ---------------------------------------------------

FULL_PACE = {"dong": ["600-1900", "3000-4100", "4200-5000"], "co": "can"}
# Not a budget: the budget test measures the fixed request without any pace. This is the size of
# the same request when all 60 scenes carry the biggest pace (3 stretches + the size), measured
# 2026-12-17; the ceiling is far above it and only catches a runaway (e.g. peaks or cut points
# written into every scene), not a few words.
FULL_PACE_CEILING = 46_000
CHARS_PER_TOKEN = 3.5  # the rough Vietnamese + JSON rate used when no counter is at hand


def test_the_prompt_size_with_a_full_pace_on_all_60_scenes() -> None:
    from tests.unit.planning.test_prompt_budget import whole_prompt_length

    request = fixed_request()
    assert len(request.shortlist) == 60
    paced = tuple(ShortlistScene(**{**s.__dict__, "nhip": FULL_PACE}) for s in request.shortlist)
    with_pace = type(request)(**{**request.__dict__, "shortlist": paced})
    before, after = whole_prompt_length(request), whole_prompt_length(with_pace)
    per_scene = (after - before) / 60
    print(
        f"PACE-SIZE chars before={before} after={after} added={after - before} "
        f"per_scene={per_scene:.1f} tokens~{before / CHARS_PER_TOKEN:.0f}->"
        f"{after / CHARS_PER_TOKEN:.0f} (+{(after - before) / CHARS_PER_TOKEN:.0f})"
    )
    assert after > before
    assert after <= FULL_PACE_CEILING, after
