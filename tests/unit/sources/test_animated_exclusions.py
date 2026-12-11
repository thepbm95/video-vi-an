"""The per-template list of scenes taken out (sources/animated_exclusions.py)."""

import uuid
from pathlib import Path

from tests.helpers.scenes import make_factory, make_settings

from vian_studio.sources.animated_exclusions import (
    SCENE_TEMPLATES,
    exclude_scene,
    load_exclusions,
    restore_scene,
)


def test_the_list_is_read_whole_and_written_whole(tmp_path: Path) -> None:
    factory = make_factory(make_settings(tmp_path))
    first, second = uuid.uuid4(), uuid.uuid4()
    with factory() as session:
        assert load_exclusions(session) == {}
        assert exclude_scene(session, "dish_carousel", first) is True
        assert exclude_scene(session, "dish_carousel", first) is False  # already out
        assert exclude_scene(session, "dish_carousel", second) is True
        session.commit()
    with factory() as session:
        assert load_exclusions(session) == {"dish_carousel": frozenset({str(first), str(second)})}
        assert restore_scene(session, "dish_carousel", first) is True
        assert restore_scene(session, "dish_carousel", first) is False  # not out
        assert restore_scene(session, "other", second) is False
        session.commit()
    with factory() as session:
        assert load_exclusions(session) == {"dish_carousel": frozenset({str(second)})}


def test_only_the_carousel_is_made_of_library_scenes() -> None:
    assert SCENE_TEMPLATES == ("dish_carousel",)
