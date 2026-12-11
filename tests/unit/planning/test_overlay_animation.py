"""Hand edit of the reveal (`animation`) of a text (phase B, task E-anim): the plain Vietnamese
words for every reveal, and the rule that says when the renderer draws a reveal as fade."""

import re

import pytest

from vian_studio.planning.display_text import find_banned_words
from vian_studio.planning.effects import (
    NO_ANIMATION_LABEL,
    TEXT_ANIMATION_LABELS,
    TEXT_ANIMATIONS,
)
from vian_studio.planning.overlay_edit import animation_label, drawn_as_fade

LABELS_TS = "apps/web/src/lib/labels.ts"
PLAIN_LOOK = "1"  # a text look without a motion of its own (look_motion.OWN_MOTION)


def test_every_reveal_has_one_staff_word_and_none_is_told_apart() -> None:
    assert set(TEXT_ANIMATION_LABELS) == set(TEXT_ANIMATIONS) - {"none"}
    words = [*TEXT_ANIMATION_LABELS.values(), NO_ANIMATION_LABEL]
    assert len(set(words)) == len(words)
    for word in words:
        assert word.strip() == word and word
        assert not find_banned_words(word)
        assert not re.search(r"[a-z]+_[a-z]+", word)
    assert animation_label("none") == NO_ANIMATION_LABEL
    assert animation_label("wave") == TEXT_ANIMATION_LABELS["wave"]


def test_python_words_are_the_web_words() -> None:
    from pathlib import Path

    text = (Path(__file__).resolve().parents[3] / LABELS_TS).read_text(encoding="utf-8")
    body = re.search(r"export const TEXT_ANIMATION_LABELS[^=]*= \{(?P<b>.*?)\n\};", text, re.S)
    assert body is not None
    for key, word in TEXT_ANIMATION_LABELS.items():
        assert f'{key}: "{word}"' in body.group("b"), key


@pytest.mark.parametrize("animation", ["none", "fade", "pop"])
def test_a_turned_text_keeps_none_fade_and_pop(animation: str) -> None:
    assert drawn_as_fade(animation, None, 12.0, looks=True) is None


@pytest.mark.parametrize("animation", ["wave", "typewriter", "slide_in", "karaoke", "punch"])
def test_a_turned_text_draws_the_other_reveals_as_fade(animation: str) -> None:
    assert drawn_as_fade(animation, None, -12.0, looks=False) == "turned"
    assert drawn_as_fade(animation, None, 0.0, looks=False) is None


def test_a_text_look_moves_as_one_picture() -> None:
    from vian_studio.rendering.look_motion import OWN_MOTION

    assert PLAIN_LOOK not in OWN_MOTION
    # none, fade, pop and slide_in (rises) are drawn; the rest are drawn as fade
    for kept in ("none", "fade", "pop", "slide_in"):
        assert drawn_as_fade(kept, PLAIN_LOOK, 0.0, looks=True) is None
    assert drawn_as_fade("wave", PLAIN_LOOK, 0.0, looks=True) == "look"
    assert drawn_as_fade("wave", PLAIN_LOOK, 0.0, looks=False) is None  # looks off: plain text


def test_a_look_with_its_own_motion_ignores_the_reveal_without_a_note() -> None:
    from vian_studio.rendering.look_motion import OWN_MOTION

    own = next(iter(OWN_MOTION))
    assert drawn_as_fade("wave", own, 0.0, looks=True) is None
