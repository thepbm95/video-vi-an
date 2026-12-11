"""Colour looks per clip: the planner accepts a look only where its format declares it, a clip
without a look is stored exactly as before, and the prompt names each look its format allows."""

from typing import Any

import pytest
from pydantic import ValidationError
from tests.helpers.planning import make_bounds
from tests.helpers.timelines import make_draft, make_effect_draft

from vian_studio.planning.effects import LOOKS
from vian_studio.planning.formats import FORMATS
from vian_studio.planning.prompts import EFFECT_RULES, LOOK_TEXT, effects_text

BOUNDS = make_bounds(20)  # 6 s scenes "scene-1".."scene-20"
LOOKS_OF_STORY = {"warm", "vivid", "bw_reveal", "warm_bloom"}
LOOKS_OF_SPACE = {"warm", "vivid", "fade_in_color", "warm_bloom"}


def clip(raw: dict[str, Any], index: int) -> dict[str, Any]:
    result: dict[str, Any] = raw["timeline"]["tracks"]["video"][index]
    return result


def errors(excinfo: pytest.ExceptionInfo[ValidationError]) -> str:
    return " | ".join(str(error["msg"]) for error in excinfo.value.errors())


def test_a_clip_without_a_look_has_none() -> None:
    draft = make_effect_draft(BOUNDS, lambda raw: None)
    assert all(item.look == "none" for item in draft.timeline.tracks.video)


@pytest.mark.parametrize(
    ("look", "video_format"),
    [
        ("warm", "story"),
        ("bw_reveal", "story"),
        ("fade_in_color", "space"),
        ("warm_bloom", "story"),
        ("warm_bloom", "space"),
    ],
)
def test_a_look_the_format_allows_is_accepted(look: str, video_format: str) -> None:
    draft = make_effect_draft(
        BOUNDS,
        lambda raw: clip(raw, 1).update(look=look),
        pillar=FORMATS[video_format].pillars[0],
        video_format=video_format,
    )
    assert draft.timeline.tracks.video[1].look == look


@pytest.mark.parametrize(
    ("look", "video_format"),
    [("bw_reveal", "space"), ("fade_in_color", "story")],
)
def test_a_look_the_format_does_not_allow_is_rejected_with_the_allowed_ones(
    look: str, video_format: str
) -> None:
    with pytest.raises(ValidationError) as excinfo:
        make_effect_draft(
            BOUNDS,
            lambda raw: clip(raw, 0).update(look=look),
            pillar=FORMATS[video_format].pillars[0],
            video_format=video_format,
        )
    message = errors(excinfo)
    assert f"look '{look}' of scene 'scene-1' is not used in {video_format}" in message
    assert f"use one of {sorted(FORMATS[video_format].allowed_looks)}" in message


def test_a_clip_with_no_look_dumps_without_the_key_and_a_look_is_kept() -> None:
    plain = make_draft(BOUNDS).timeline.model_dump(mode="json")
    assert all("look" not in item for item in plain["tracks"]["video"])
    draft = make_effect_draft(
        BOUNDS,
        lambda raw: clip(raw, 1).update(look="warm"),
        pillar=FORMATS["story"].pillars[0],
        video_format="story",
    )
    dump = draft.timeline.model_dump(mode="json")
    assert dump["tracks"]["video"][1]["look"] == "warm"
    assert "look" not in dump["tracks"]["video"][0]


def test_every_format_declares_only_known_looks() -> None:
    for fmt in FORMATS.values():
        assert fmt.looks <= set(LOOKS) - {"none"}, fmt.key
        assert fmt.allowed_looks == fmt.looks | {"none"}, fmt.key


def test_the_looks_of_each_format_follow_the_plan() -> None:
    for key in ("story", "top3", "kitchen", "fast_montage"):
        assert FORMATS[key].looks == frozenset(LOOKS_OF_STORY), key
    for key in ("slow_closeup", "guest_pov", "space"):
        assert FORMATS[key].looks == frozenset(LOOKS_OF_SPACE), key


def test_every_look_except_none_has_a_prompt_text() -> None:
    assert set(LOOK_TEXT) == set(LOOKS) - {"none"}
    for look, text in LOOK_TEXT.items():
        assert text.startswith(look + " ("), look


@pytest.mark.parametrize("key", sorted(FORMATS))
def test_the_look_line_names_exactly_the_looks_of_the_format(key: str) -> None:
    fmt = FORMATS[key]
    text = effects_text(fmt)
    assert "- look (màu) của clip chỉ dùng: " in text
    for name, words in LOOK_TEXT.items():
        assert (words in text) == (name in fmt.looks), (key, name)


def test_the_prompt_limits_bw_reveal_and_names_look_among_the_fields() -> None:
    # Task X6 rewrote the sentence into the restraint rules; same meaning, said once each.
    assert "polaroid và bw_reveal mỗi video một lần, bw_reveal chỉ để khoe món hoàn chỉnh" in (
        EFFECT_RULES
    )
    assert "warm hoặc vivid cho cận cảnh món, không đặt cho mọi clip" in EFFECT_RULES
    assert "none luôn hợp lệ và thường là lựa chọn đúng" in EFFECT_RULES
    assert "motion, look, focus, layout" in EFFECT_RULES
    assert "tiếng" not in EFFECT_RULES
    assert all("tiếng" not in words for words in LOOK_TEXT.values())
