"""T11g: a person's own text may use the second costly look of a video (TextOverlay.origin)."""

from typing import Any

from vian_studio.planning.schemas import TextOverlay
from vian_studio.rendering.look_motion import capped_overlays, expensive_limit


def text(look: str, origin: str | None = None, **fields: Any) -> TextOverlay:
    return TextOverlay.model_validate(
        {
            "text": "Nóng hổi",
            "start_ms": 0,
            "end_ms": 2000,
            "style": "body",
            "look": look,
            "origin": origin,
            **fields,
        }
    )


def test_texts_of_the_ai_keep_one_costly_look_as_before() -> None:
    texts = [text("11"), text("20"), text("25")]
    assert capped_overlays(texts, None, 1) == {1, 2}
    assert expensive_limit(texts, 1) == 1


def test_a_text_of_a_person_brings_the_video_to_two() -> None:
    texts = [text("11"), text("20", "user"), text("25")]
    assert capped_overlays(texts, None, 1) == {2}  # the person's one and the AI's first
    assert expensive_limit(texts, 1) == 2


def test_the_people_are_served_first_and_never_more_than_two_in_all() -> None:
    texts = [text("11"), text("20", "user"), text("25", "user"), text("23", "user")]
    assert capped_overlays(texts, None, 1) == {0, 3}  # two of theirs, none of the AI's
    assert capped_overlays([text("11", "ai"), text("20", "ai")], None, 1) == {1}  # ai = as before


def test_a_person_does_not_get_more_than_a_cap_of_zero_allows() -> None:
    texts = [text("11", "user"), text("20")]
    assert capped_overlays(texts, None, 0) == {0, 1}
    assert expensive_limit(texts, 0) == 0


def test_a_person_with_a_cheap_look_changes_nothing() -> None:
    texts = [text("11"), text("20"), text("1", "user")]
    assert capped_overlays(texts, None, 1) == {1}
    assert expensive_limit(texts, 1) == 1


def test_a_higher_setting_is_kept() -> None:
    texts = [text("11"), text("20"), text("25"), text("23", "user")]
    assert expensive_limit(texts, 3) == 3
    assert capped_overlays(texts, None, 3) == {2}  # the person's, then the AI's first two
