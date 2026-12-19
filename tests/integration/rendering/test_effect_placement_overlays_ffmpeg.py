"""Real FFmpeg draws the effects a person placed (G5 2/2): a steam turned and moved off its usual
region, a glass tag and the checklist in the middle of the frame. Each shows where it was put and
leaves the usual place and the rest of the picture alone."""

import re
from pathlib import Path

import pytest
from tests.helpers.planning import make_bounds
from tests.integration.rendering.test_new_effects_render import all_frames
from tests.integration.rendering.test_overlays_render import (
    FPS,
    START,
    box_of,
    dark_source,
    draft_with,
    frame_at,
    is_green,
    listed,
    plain_twin,
    region,
    rgb_at,
    tagged,
)
from tests.integration.rendering.test_transitions_render import render

from vian_studio.config import Settings
from vian_studio.planning.schemas import Placement
from vian_studio.rendering.collage import Rect
from vian_studio.rendering.filtergraph import ClipAsset, RenderAssets
from vian_studio.rendering.overlays import (
    GLASS_DELAY_MS,
    GLASS_LIFE_MS,
    ChecklistPlan,
    ChecklistRow,
    checklist_pixels,
    placed_steam_rect,
    steam_rect,
)
from vian_studio.rendering.subtitles import REF_HEIGHT, REF_WIDTH, find_font

END = 180
W, H = 540, 960  # the preview the test renders at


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


def test_a_placed_and_turned_steam_whitens_its_own_region_not_the_usual_one(
    tmp_path: Path, settings: Settings, assets: RenderAssets
) -> None:
    spot = Placement(x=0.7, y=0.62, scale=1.0, rotation=25)
    out, plain_out = tmp_path / "steam.mp4", tmp_path / "plain.mp4"
    render(
        settings, draft_with(steam=True, placements={"steam": spot}), assets, tmp_path / "w1", out
    )
    render(settings, draft_with(), assets, tmp_path / "w2", plain_out)
    a, b = all_frames(out), all_frames(plain_out)
    assert len(a) == len(b)  # the planned length
    here = placed_steam_rect(spot.x * REF_WIDTH, spot.y * REF_HEIGHT, 1.0)
    usual = steam_rect(None)

    def lit(rect: Rect) -> float:
        return max(
            float(
                region(a[n], rect.x, rect.y, rect.w, rect.h).mean()
                - region(b[n], rect.x, rect.y, rect.w, rect.h).mean()
            )
            for n in range(START + 40, END - 20, 5)
        )

    assert lit(here) > 1.0  # the wisps are plainly there ...
    assert abs(lit(usual)) < 0.5  # ... and not where the steam would have gone by itself


def test_a_placed_glass_tag_frosts_its_box_where_it_was_put(
    tmp_path: Path, settings: Settings, assets: RenderAssets
) -> None:
    draft = tagged()
    draft.timeline.tracks.video[1] = draft.timeline.tracks.video[1].model_copy(
        update={"placements": {"glass_tag": Placement(x=0.5, y=0.6, scale=1.0)}}
    )
    out, plain_out = tmp_path / "tag.mp4", tmp_path / "plain.mp4"
    plan = render(settings, draft, assets, tmp_path / "w1", out)
    render(settings, plain_twin(), assets, tmp_path / "w2", plain_out)
    assert not [w for w in plan.warnings if w.startswith("glass_tag_skipped")]
    x, y, w, h = box_of(plan)
    assert abs(y + h / 2 - 0.6 * H) <= 3 and abs(x + w / 2 - W / 2) <= 3  # centred where it was put
    mid = (2000 + GLASS_DELAY_MS + GLASS_LIFE_MS / 2) / 1000
    tag, plain = frame_at(out, mid), frame_at(plain_out, mid)
    box = (slice(y, y + h), slice(x, x + w))
    assert tag[box].max() > 230 and plain[box].max() < 100  # the white name is on the glass


def test_a_placed_checklist_ticks_its_lines_where_it_was_put(
    tmp_path: Path, settings: Settings, assets: RenderAssets
) -> None:
    draft = listed()
    draft.timeline = draft.timeline.model_copy(
        update={"checklist_at": Placement(x=0.5, y=0.5, scale=1.0)}
    )
    out = tmp_path / "list.mp4"
    plan = render(settings, draft, assets, tmp_path / "w1", out)
    found = re.search(r"\[chall\]overlay=x=(\d+):y=(\d+):", plan.filter_graph)
    assert found, plan.filter_graph
    x, y = int(found.group(1)), int(found.group(2))
    assert abs(x + 150 - W / 2) <= 150 and abs(y + 60 - H / 2) <= 80  # the middle
    stub = ChecklistPlan(
        tuple(ChecklistRow(n, "x", 0) for n in range(3)), 52, Rect(x, y, 600, 238), 0, 1
    )
    pix = checklist_pixels(stub, 0.5)
    step = pix.row + pix.gap

    def ticked(seconds: float) -> list[bool]:
        picture = rgb_at(out, seconds)
        return [
            is_green(picture[y + line * step + pix.row // 2, x + pix.pad + 3]) for line in range(3)
        ]

    assert ticked(3.0) == [True, False, False]
    assert ticked(22.0) == [True, True, True]
    # the usual place at the top of the safe zone has no list
    top = rgb_at(out, 22.0)[int(0.11 * H) : int(0.11 * H) + pix.row]
    assert not any(is_green(top[pix.row // 2, col]) for col in range(0, W, 4))
