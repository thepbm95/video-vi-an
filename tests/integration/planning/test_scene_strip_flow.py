"""The pictures the planner attaches (cut-and-join T3a): a 4-frame strip per scene in place of the
middle keyframe, the same scenes in the same order, the same count, and the keyframe whenever the
strip cannot be made."""

from pathlib import Path

import pytest
from sqlalchemy.orm import Session, sessionmaker
from tests.fakes.claude import FakeClaudeClient
from tests.fakes.intelligence import FakeEmbedder
from tests.helpers.scenes import keyframe, make_factory, make_settings
from tests.integration.planning.test_planning_flow import (
    World,
    concepts_for,
    timeline_for,
)

from vian_studio.config import Settings
from vian_studio.domain.enums import ContentPillar
from vian_studio.media.ffmpeg import MediaToolNotFoundError
from vian_studio.planning import service as planning_service
from vian_studio.planning.prompts import ShortlistScene


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return make_settings(tmp_path, planning_seed=7, claude_max_images=12, planning_scene_strip=True)


@pytest.fixture
def factory(settings: Settings) -> sessionmaker[Session]:
    return make_factory(settings)


@pytest.fixture
def world(settings: Settings, factory: sessionmaker[Session]) -> World:
    return World(settings, factory, FakeEmbedder())


def _draft(world: World) -> FakeClaudeClient:
    client = FakeClaudeClient(concepts_for, timeline_for)
    world.service(client).create_draft(ContentPillar.FOOD_CRAVING)
    return client


class FakeStrip:
    """An `ensure_strip` that writes a small file for every scene (or only for the asks whose
    place, counted from 1, is in `only`) and returns None for the rest."""

    def __init__(self, only: set[int] | None = None) -> None:
        self.only = only
        self.asked: list[Path] = []

    def __call__(
        self,
        _tools: object,
        proxy: Path,
        scene_dir: Path,
        start_ms: int,
        end_ms: int,
        *,
        long_side: int,
    ) -> Path | None:
        self.asked.append(scene_dir)
        assert proxy.name == "analysis.mp4" and long_side in (384, 768)
        if self.only is not None and len(self.asked) not in self.only:
            return None
        scene_dir.mkdir(parents=True, exist_ok=True)
        path = scene_dir / f"strip-v1-{start_ms}-{end_ms}.webp"
        path.write_bytes(b"fake strip")
        return path


def test_every_picture_is_a_strip_when_all_can_be_made(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    world.scenes(20)
    fake = FakeStrip()
    monkeypatch.setattr(planning_service, "ensure_strip", fake)
    monkeypatch.setattr(planning_service, "resolve_tools", lambda _settings: object())
    client = _draft(world)
    images = client.requests[1].images
    assert 0 < len(images) <= world.settings.claude_max_images
    assert all(path.name.startswith("strip-v1-") for path in images)
    assert len(client.requests[1].image_scenes) == len(images)
    assert len(fake.asked) == len(images)


def test_the_strips_replace_the_keyframes_one_for_one(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The same scenes in the same order and the same number of pictures: only the file changes."""
    world.scenes(20)
    shortlist = [
        ShortlistScene(
            scene_id=str(scene_id),
            source_video_id=str(world.sources[n % 4]),
            start_ms=n * 10_000,
            end_ms=n * 10_000 + 6000,
            score=1.0,
            keyframe=keyframe(world.settings, scene_id),
        )
        for n, scene_id in enumerate(world.scene_ids)
    ]
    service = world.service(FakeClaudeClient(concepts_for, timeline_for))
    monkeypatch.setattr(planning_service, "ensure_strip", FakeStrip())
    monkeypatch.setattr(planning_service, "resolve_tools", lambda _settings: object())
    after = service._images(shortlist)
    service.settings = world.settings.model_copy(update={"planning_scene_strip": False})
    before = service._images(shortlist)
    assert len(before) == 12 and all(p.name.startswith("keyframe_") for _, p in before)
    assert [s for s, _ in after] == [s for s, _ in before]  # same scenes, same order
    assert all(p.name.startswith("strip-v1-") for _, p in after)
    for (_, old), (_, new) in zip(before, after, strict=True):
        assert new.parent == old.parent  # the strip sits next to the keyframes of its scene


def test_a_scene_whose_strip_cannot_be_made_keeps_its_keyframe(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    world.scenes(20)
    monkeypatch.setattr(planning_service, "ensure_strip", FakeStrip(only={1, 3}))
    monkeypatch.setattr(planning_service, "resolve_tools", lambda _settings: object())
    client = _draft(world)
    names = [path.name.split("-")[0].split("_")[0] for path in client.requests[1].images]
    assert names.count("strip") == 2 and names.count("keyframe") == len(names) - 2


def test_without_ffmpeg_every_picture_is_the_keyframe(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    world.scenes(20)

    def missing(_settings: Settings) -> object:
        raise MediaToolNotFoundError("ffmpeg is not on PATH")

    monkeypatch.setattr(planning_service, "resolve_tools", missing)
    client = _draft(world)
    images = client.requests[1].images
    assert images and all(path.name.startswith("keyframe_") for path in images)


def test_the_switch_off_cuts_nothing(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    world.scenes(20)
    world.settings = world.settings.model_copy(update={"planning_scene_strip": False})
    fake = FakeStrip()
    monkeypatch.setattr(planning_service, "ensure_strip", fake)
    client = _draft(world)
    assert not fake.asked
    assert all(path.name.startswith("keyframe_") for path in client.requests[1].images)


# ---- when a strip is sent at all ---------------------------------------------------------------


def _shortlist(world: World, count: int = 20) -> list[ShortlistScene]:
    return [
        ShortlistScene(
            scene_id=str(scene_id),
            source_video_id=str(world.sources[n % 4]),
            start_ms=n * 10_000,
            end_ms=n * 10_000 + 6000,
            score=1.0,
            keyframe=keyframe(world.settings, scene_id),
        )
        for n, scene_id in enumerate(world.scene_ids[:count])
    ]


def _pictures(
    world: World,
    monkeypatch: pytest.MonkeyPatch,
    *,
    provider: str,
    count: int = 20,
    **settings: object,
) -> list[str]:
    """The file-name kinds ("strip" / "keyframe") `_images` picks for `provider`."""
    world.settings = world.settings.model_copy(update=settings)
    client = FakeClaudeClient(concepts_for, timeline_for)
    client.provider = provider
    monkeypatch.setattr(planning_service, "ensure_strip", FakeStrip())
    monkeypatch.setattr(planning_service, "resolve_tools", lambda _settings: object())
    images = world.service(client)._images(_shortlist(world, count))
    return [path.name.split("_")[0].split("-")[0] for _, path in images]


def test_a_provider_that_joins_pictures_into_sheets_keeps_the_middle_keyframes(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """agy puts the pictures in grid cells (agy_sheet_cell_px 384): a strip would shrink to ~100 px
    a frame, so the sheet carries the middle keyframes as before."""
    world.scenes(20)
    kinds = _pictures(world, monkeypatch, provider="agy_cli")
    assert kinds and set(kinds) == {"keyframe"}


def test_agy_with_the_sheets_off_sends_each_picture_alone_and_gets_the_strips(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    world.scenes(20)
    kinds = _pictures(world, monkeypatch, provider="agy_cli", agy_contact_sheet=False)
    assert kinds and set(kinds) == {"strip"}


def test_agy_with_one_picture_sends_it_alone_so_it_is_a_strip(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    world.scenes(20)
    assert _pictures(world, monkeypatch, provider="agy_cli", count=1) == ["strip"]


@pytest.mark.parametrize("provider", ["claude_cli", "codex_cli"])
def test_providers_that_send_each_picture_alone_get_strips_at_384_px_or_more(
    world: World, monkeypatch: pytest.MonkeyPatch, provider: str
) -> None:
    world.scenes(20)
    for max_px in (384, 768):
        kinds = _pictures(world, monkeypatch, provider=provider, claude_image_max_px=max_px)
        assert kinds and set(kinds) == {"strip"}, max_px


@pytest.mark.parametrize("provider", ["claude_cli", "codex_cli", "agy_cli"])
def test_a_resize_limit_under_384_px_keeps_the_middle_keyframes(
    world: World, monkeypatch: pytest.MonkeyPatch, provider: str
) -> None:
    world.scenes(20)
    kinds = _pictures(
        world, monkeypatch, provider=provider, claude_image_max_px=383, agy_contact_sheet=False
    )
    assert kinds and set(kinds) == {"keyframe"}
