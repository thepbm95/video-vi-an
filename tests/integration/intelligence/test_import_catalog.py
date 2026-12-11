from pathlib import Path

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker
from tests.helpers.scenes import add_scene, add_source, make_factory, make_settings

from vian_studio.config import Settings
from vian_studio.intelligence.import_catalog import (
    CATALOG_SOURCE_MODEL,
    import_catalog_tags,
    matching_catalog_scenes,
    scene_tags,
)
from vian_studio.intelligence.scene_search import lexical_overlap
from vian_studio.models import SceneTag, SourceVideo


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return make_settings(tmp_path)


@pytest.fixture
def factory(settings: Settings) -> sessionmaker[Session]:
    return make_factory(settings)


CATALOG = {
    "generated": "2026-10-30",
    "clips": [
        {
            "clip": "7.mp4",
            "scenes": [
                {
                    "start_s": 0,
                    "end_s": 3,
                    "visual_vi": "Cận cảnh thái hành và ớt trên thớt gỗ, dao thái đều tay",
                    "shot": "cận cảnh",
                    "dish": None,
                    "dish_confidence": None,
                    "cooking_method": "thái",
                },
                {
                    "start_s": 3,
                    "end_s": 6,
                    "visual_vi": "Niêu đất thịt kho trứng cút sôi lăn tăn",
                    "shot": "trung cảnh",
                    "dish": "Thịt kho trứng cút",
                    "dish_confidence": "high",
                    "cooking_method": "kho",
                },
            ],
        },
        {"clip": "99.mp4", "scenes": []},
    ],
}


def _caption(factory: sessionmaker[Session], source_id, caption: str) -> None:
    with factory() as session:
        source = session.get(SourceVideo, source_id)
        assert source is not None
        source.caption = caption
        session.commit()


def test_scene_tags_carry_dish_method_shot_and_the_description_words() -> None:
    tags = dict(scene_tags(CATALOG["clips"][0]["scenes"][1]))
    assert tags["Thịt kho trứng cút"] == 0.95
    assert "kho" in tags and "trung cảnh" in tags
    assert any("niêu đất" in tag.casefold() for tag in tags)
    # A scene with no dish and the placeholder method adds neither.
    plain = dict(scene_tags({"visual_vi": "Mặt tiền", "cooking_method": "n/a", "dish": None}))
    assert set(plain) == {"Mặt tiền"}


def test_an_analysed_scene_takes_the_catalog_scene_it_overlaps() -> None:
    scenes = CATALOG["clips"][0]["scenes"]
    assert [s["cooking_method"] for s in matching_catalog_scenes(0, 2500, scenes)] == ["thái"]
    assert [s["cooking_method"] for s in matching_catalog_scenes(3200, 5800, scenes)] == ["kho"]
    # Straddling both takes both; a scene outside the catalog takes none.
    assert len(matching_catalog_scenes(2000, 4000, scenes)) == 2
    assert matching_catalog_scenes(20000, 21000, scenes) == []


def test_import_tags_scenes_by_caption_and_is_idempotent(
    settings: Settings, factory: sessionmaker[Session]
) -> None:
    source = add_source(settings, factory)
    _caption(factory, source, "7")
    chop = add_scene(settings, factory, source, start_ms=0, end_ms=3000)
    stew = add_scene(settings, factory, source, start_ms=3000, end_ms=6000)
    other = add_source(settings, factory)
    _caption(factory, other, "8")
    untouched = add_scene(settings, factory, other, start_ms=0, end_ms=3000)

    first = import_catalog_tags(factory, CATALOG)
    assert first.sources_matched == 1 and first.scenes_tagged == 2
    assert first.unmatched_clips == ["99.mp4"]
    second = import_catalog_tags(factory, CATALOG)  # replaces, does not duplicate
    assert second.tags_written == first.tags_written

    with factory() as session:
        tags = session.scalars(select(SceneTag)).all()
        by_scene: dict = {}
        for tag in tags:
            assert tag.source_model == CATALOG_SOURCE_MODEL
            by_scene.setdefault(tag.scene_id, []).append(tag.tag)
        assert untouched not in by_scene
        assert "thái" in by_scene[chop] and "Thịt kho trứng cút" in by_scene[stew]
        assert len(tags) == first.tags_written


def test_dry_run_writes_nothing_and_a_clip_matching_two_sources_is_skipped(
    settings: Settings, factory: sessionmaker[Session]
) -> None:
    first, second = add_source(settings, factory), add_source(settings, factory)
    _caption(factory, first, "7")
    _caption(factory, second, "7")
    add_scene(settings, factory, first, start_ms=0, end_ms=3000)
    stats = import_catalog_tags(factory, CATALOG, dry_run=True)
    assert stats.ambiguous_clips == ["7.mp4"] and stats.tags_written == 0
    with factory() as session:
        assert session.scalars(select(SceneTag)).all() == []


def test_the_query_thai_rau_now_prefers_the_scene_the_catalog_describes_as_chopping(
    settings: Settings, factory: sessionmaker[Session]
) -> None:
    source = add_source(settings, factory)
    _caption(factory, source, "7")
    chop = add_scene(settings, factory, source, start_ms=0, end_ms=3000)
    stew = add_scene(settings, factory, source, start_ms=3000, end_ms=6000)
    import_catalog_tags(factory, {**CATALOG, "clips": [CATALOG["clips"][0]]})

    with factory() as session:
        texts = {
            scene_id: [t.tag for t in session.scalars(select(SceneTag).where(SceneTag.scene_id == scene_id))]
            for scene_id in (chop, stew)
        }
    assert lexical_overlap("thái hành", texts[chop]) > lexical_overlap("thái hành", texts[stew])
    assert lexical_overlap("thịt kho", texts[stew]) > lexical_overlap("thịt kho", texts[chop])
