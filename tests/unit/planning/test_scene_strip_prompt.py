"""What the prompt tells the AI about the strip pictures (cut-and-join T3a), and the socket for the
pace field `nhip` (T3b, waiting for the blind check of T2)."""

from pathlib import Path

from tests.unit.planning.test_prompt_budget import (
    fixed_request,
    fixed_storyboard_request,
)

from vian_studio.planning.prompts import (
    ShortlistScene,
    render_storyboard_prompt,
    render_timeline_prompt,
)


def _text(prompt: str) -> str:
    return prompt.split("\n\n")[-1]


def test_the_timeline_prompt_says_each_picture_is_four_moments_in_time_order() -> None:
    text = _text(render_timeline_prompt(fixed_request()))
    assert "ảnh N = cảnh S" in text  # the mapping the repair and the checker rely on
    assert "2x2" in text and "4 thời điểm" in text
    assert "trái" in text and "trên" in text  # the reading order
    assert "1–4" in text  # the small number in each cell


def test_the_storyboard_prompt_says_the_same_and_keeps_keyframe_n() -> None:
    text = _text(render_storyboard_prompt(fixed_storyboard_request()))
    assert "ảnh N = cảnh S" in text and "keyframe_n" in text
    assert "2x2" in text and "4 thời điểm" in text


def test_no_pictures_no_strip_sentence() -> None:
    request = fixed_request()
    bare = type(request)(**{**request.__dict__, "images": ()})
    assert "2x2" not in render_timeline_prompt(bare)


def test_the_pace_field_has_a_socket_and_is_absent_until_it_is_given() -> None:
    plain = ShortlistScene("s1", "v1", 0, 3000, 0.5, keyframe=Path("k.webp"))
    assert "nhip" not in plain.to_prompt()
    pace = {"doan": [[0, 1200, "dong"], [1200, 3000, "yen"]], "cat_tot": [2600], "co": "can"}
    given = ShortlistScene("s1", "v1", 0, 3000, 0.5, nhip=pace)
    assert given.to_prompt()["nhip"] == pace
