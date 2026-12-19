"""Real FFmpeg draws steam only AFTER the moment the lid comes off (phase B, task R1e): the frames
before `steam_open_ms` are the plain picture, the frames after it show the wisps; a pot scene
without the moment draws none at all."""

from pathlib import Path

import pytest
from tests.helpers.planning import make_bounds
from tests.integration.rendering.test_new_effects_render import all_frames, gap
from tests.integration.rendering.test_overlays_render import (
    FPS,
    START,
    dark_source,
    draft_with,
    region,
)
from tests.integration.rendering.test_transitions_render import render

from vian_studio.config import Settings
from vian_studio.rendering.filtergraph import ClipAsset, RenderAssets
from vian_studio.rendering.overlays import steam_rect
from vian_studio.rendering.subtitles import find_font

OPEN_MS = 2_000  # story clip 1 lasts 4000 ms from frame 60: the lid comes off at frame 120
OPEN_FRAME = START + OPEN_MS * FPS // 1000


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    settings = Settings(
        _env_file=None, data_root=tmp_path / "data", render_fps=FPS, render_steam=True
    )
    if find_font(settings) is None:
        pytest.skip("no system font with Vietnamese support")
    return settings


@pytest.fixture
def assets(tmp_path: Path, settings: Settings) -> RenderAssets:
    source = dark_source(tmp_path / "dark.mp4")
    return RenderAssets(
        clips={
            s: ClipAsset(source, True) for s in make_bounds(12, start_ms=1_000, length_ms=6_000)
        },
        font=find_font(settings),
    )


def lit(a: object, b: object, frames: range) -> float:
    rect = steam_rect(None)
    return max(
        float(
            region(a[n], rect.x, rect.y, rect.w, rect.h).mean()  # type: ignore[index]
            - region(b[n], rect.x, rect.y, rect.w, rect.h).mean()  # type: ignore[index]
        )
        for n in frames
    )


def test_the_vapour_is_absent_before_the_lid_moment_and_there_after_it(
    tmp_path: Path, settings: Settings, assets: RenderAssets
) -> None:
    out, plain_out = tmp_path / "steam.mp4", tmp_path / "plain.mp4"
    render(settings, draft_with(steam=True, steam_open_ms=OPEN_MS), assets, tmp_path / "w1", out)
    render(settings, draft_with(), assets, tmp_path / "w2", plain_out)
    a, b = all_frames(out), all_frames(plain_out)
    assert len(a) == len(b)  # the planned length
    for n in range(START, OPEN_FRAME):  # every frame before the lid comes off is the plain one
        assert gap(a[n], b[n]) < 0.5, n
    assert lit(a, b, range(OPEN_FRAME + 20, OPEN_FRAME + 55)) > 2.0  # the wisps come after


def test_a_pot_scene_without_the_moment_draws_no_steam_at_all(
    tmp_path: Path, settings: Settings, assets: RenderAssets
) -> None:
    draft = draft_with(steam=True)
    scene = draft.timeline.tracks.video[1].scene_id
    pot = RenderAssets(clips=assets.clips, font=assets.font, lid_time_scenes=frozenset({scene}))
    out, plain_out = tmp_path / "pot.mp4", tmp_path / "plain.mp4"
    plan = render(settings, draft, pot, tmp_path / "w1", out)
    render(settings, draft_with(), assets, tmp_path / "w2", plain_out)
    assert any("steam_needs_lid_time" in w for w in plan.warnings)
    a, b = all_frames(out), all_frames(plain_out)
    assert len(a) == len(b)
    assert all(gap(a[n], b[n]) < 0.5 for n in range(len(a)))
