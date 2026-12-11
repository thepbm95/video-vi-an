"""Real FFmpeg draws the `pip` and `polaroid` layouts: planned size and length, and the picture is
where the layout says (read from the colour of a region: every scene is one steady colour)."""

import subprocess
from pathlib import Path
from typing import Any

import pytest
from tests.helpers.media_factory import ffmpeg_binary, flat
from tests.helpers.planning import make_bounds
from tests.helpers.timelines import make_effect_draft
from tests.integration.rendering.test_transitions_render import FRAME_MS, render

from vian_studio.config import Settings
from vian_studio.media.ffmpeg import resolve_tools
from vian_studio.media.probe import MediaProbe
from vian_studio.planning.schemas import TimelineDraft
from vian_studio.rendering.filtergraph import ClipAsset, RenderAssets
from vian_studio.rendering.subtitles import find_font

FPS = 30
BOUNDS = make_bounds(12, start_ms=1_000, length_ms=6_000)
IDS = list(BOUNDS)
W, H = 540, 960  # the preview frame
Rgb = tuple[int, int, int]
MAIN, PANEL = "scene-3", "scene-10"  # clip 2 of the story plan shows scene-3; its panel scene-10
COLOURS = {  # red scene; green, yellow and cyan panels
    MAIN: "0xD02020",
    PANEL: "0x20C020",
    "scene-11": "0xD0D020",
    "scene-12": "0x20D0D0",
}
OTHER = "0x2020D0"  # every other scene is blue


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    settings = Settings(_env_file=None, data_root=tmp_path / "data", render_fps=FPS)
    if find_font(settings) is None:
        pytest.skip("no system font with Vietnamese support")
    return settings


@pytest.fixture(scope="module")
def colour_sources(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Path]:
    root = tmp_path_factory.mktemp("colours")
    ffmpeg_binary()
    return {
        scene: flat(root / f"{scene}.mp4", COLOURS.get(scene, OTHER), seconds=21.0)
        for scene in BOUNDS
    }


def assets(sources: dict[str, Path], settings: Settings) -> RenderAssets:
    return RenderAssets(
        clips={scene: ClipAsset(path, False) for scene, path in sources.items()},
        font=find_font(settings),
    )


def run(
    tmp_path: Path, name: str, settings: Settings, draft: TimelineDraft, inputs: RenderAssets
) -> Path:
    """Render `draft` (preview size) and check the file lasts exactly as planned."""
    output = tmp_path / f"{name}.mp4"
    plan = render(settings, draft, inputs, tmp_path / f"work_{name}", output)
    info = MediaProbe(resolve_tools(settings)).probe(output)
    assert (info.width, info.height) == (W, H), name
    assert abs(info.duration_ms - plan.expected_duration_ms) <= FRAME_MS + 1, name
    return output


def frame(video: Path, at_ms: int) -> bytes:
    """One full preview-size RGB frame of `video` at `at_ms` (raw bytes)."""
    result = subprocess.run(
        [
            ffmpeg_binary(), "-nostdin", "-loglevel", "error",
            "-ss", f"{at_ms / 1000:.3f}", "-i", str(video),
            "-frames:v", "1", "-pix_fmt", "rgb24", "-f", "rawvideo", "-",
        ],
        capture_output=True,
        timeout=60,
        check=True,
    )  # fmt: skip
    assert len(result.stdout) == W * H * 3
    return result.stdout


def pixel(data: bytes, x: int, y: int) -> Rgb:
    offset = (y * W + x) * 3
    return data[offset], data[offset + 1], data[offset + 2]


def is_red(p: Rgb) -> bool:
    return p[0] > 150 and p[1] < 90 and p[2] < 90


def is_green(p: Rgb) -> bool:
    return p[1] > 150 and p[0] < 90 and p[2] < 90


def is_white(p: Rgb) -> bool:
    return min(p) > 215


def clip(raw: dict[str, Any], index: int) -> dict[str, Any]:
    result: dict[str, Any] = raw["timeline"]["tracks"]["video"][index]
    return result


def panel(raw: dict[str, Any], index: int, scene: str) -> dict[str, Any]:
    video = clip(raw, index)
    length = video["source_out_ms"] - video["source_in_ms"]
    start = BOUNDS[scene].start_ms
    return {"scene_id": scene, "source_in_ms": start, "source_out_ms": start + length}


def pip_edit(raw: dict[str, Any]) -> None:
    clip(raw, 2).update(layout="pip", panels=[panel(raw, 2, PANEL)])


MIDDLE = 8_500  # the middle of clip 2 (6000-11000 ms) in the story plan


# ------------------------------------------------------------------ pip
def test_a_pip_clip_shows_its_panel_in_the_top_right_corner_over_the_main_scene(
    tmp_path: Path, colour_sources: dict[str, Path], settings: Settings
) -> None:
    draft = make_effect_draft(BOUNDS, pip_edit, video_format="story")
    output = run(tmp_path, "pip", settings, draft, assets(colour_sources, settings))
    shot = frame(output, MIDDLE)
    assert is_green(pixel(shot, 380, 270))  # inside the inset (x 283-476, y 103-446)
    assert is_red(pixel(shot, 100, 700))  # the opposite (bottom-left) corner: the main scene
    assert is_red(pixel(shot, 270, 270))  # just left of the inset: the main scene
    assert is_red(pixel(shot, 380, 700))  # below the inset: the main scene


def test_the_inset_has_an_even_white_border_all_round(
    tmp_path: Path, colour_sources: dict[str, Path], settings: Settings
) -> None:
    draft = make_effect_draft(BOUNDS, pip_edit, video_format="story")
    shot = frame(run(tmp_path, "pip", settings, draft, assets(colour_sources, settings)), MIDDLE)
    # outer rectangle at preview size: x 280-479, y 100-449, 3 px border
    for x, y in ((281, 270), (478, 270), (380, 101), (380, 448)):
        assert is_white(pixel(shot, x, y)), (x, y, pixel(shot, x, y))
    for x, y in ((278, 270), (481, 270), (380, 98), (380, 451)):
        assert is_red(pixel(shot, x, y)), (x, y, pixel(shot, x, y))


def test_the_inset_moves_to_the_bottom_right_when_a_hook_sits_at_the_top(
    tmp_path: Path, colour_sources: dict[str, Path], settings: Settings
) -> None:
    def edit(raw: dict[str, Any]) -> None:
        pip_edit(raw)
        raw["timeline"]["tracks"]["text"] += [
            {
                "text": "Mâm cơm này khiến bạn muốn tan làm sớm",
                "start_ms": 6_500,
                "end_ms": 9_000,
                "style": "hook_primary",
                "position": "top",
            }
        ]

    draft = make_effect_draft(BOUNDS, edit, video_format="story")
    shot = frame(run(tmp_path, "pip", settings, draft, assets(colour_sources, settings)), MIDDLE)
    assert is_green(pixel(shot, 380, 540))  # the bottom-right inset (y 368-715)
    assert is_red(pixel(shot, 380, 330))  # the top-right corner is the main scene again


def test_a_pip_clip_between_soft_transitions_keeps_the_planned_length(
    tmp_path: Path, colour_sources: dict[str, Path], settings: Settings
) -> None:
    def edit(raw: dict[str, Any]) -> None:
        clip(raw, 1)["transition_out"] = "dissolve"
        pip_edit(raw)
        clip(raw, 2)["transition_out"] = "slide"

    draft = make_effect_draft(BOUNDS, edit, video_format="story")
    run(tmp_path, "soft", settings, draft, assets(colour_sources, settings))  # checks the length


# ------------------------------------------------------------------ polaroid
def polaroid_edit(count: int, **fields: Any) -> Any:
    def edit(raw: dict[str, Any]) -> None:
        panels = [panel(raw, 2, f"scene-{10 + n}") for n in range(count)]
        clip(raw, 2).update(layout="polaroid", panels=panels, **fields)

    return edit


def is_yellow(p: Rgb) -> bool:
    return p[0] > 150 and p[1] > 150 and p[2] < 100


def is_cyan(p: Rgb) -> bool:
    return p[1] > 150 and p[2] > 150 and p[0] < 100


# the middle of each 3-card photo at preview size (centres 310,480  715,825  300,1170 in 1080x1920)
CARD_PIXELS = {
    1: ((155, 240), is_green),
    2: ((357, 412), is_yellow),
    3: ((150, 585), is_cyan),
}


@pytest.mark.parametrize("count", [2, 3])
def test_a_polaroid_renders_at_its_planned_size_and_length(
    tmp_path: Path, colour_sources: dict[str, Path], settings: Settings, count: int
) -> None:
    draft = make_effect_draft(BOUNDS, polaroid_edit(count), video_format="story")
    run(tmp_path, f"polaroid{count}", settings, draft, assets(colour_sources, settings))


def test_the_cards_show_their_own_footage_and_come_in_one_after_another(
    tmp_path: Path, colour_sources: dict[str, Path], settings: Settings
) -> None:
    draft = make_effect_draft(BOUNDS, polaroid_edit(3), video_format="story")
    output = run(tmp_path, "polaroid", settings, draft, assets(colour_sources, settings))
    before = frame(output, 6_100)  # clip 2 starts at 6000 ms; the first card comes in at 6250
    after = frame(output, 8_500)  # every card is in (last one at 6750 + 200 ms)
    for number, ((x, y), is_colour) in CARD_PIXELS.items():
        assert is_colour(pixel(after, x, y)), (number, pixel(after, x, y))
        assert not is_colour(pixel(before, x, y)), (number, pixel(before, x, y))
    # one after another: at 6.5 s card 1 is in, card 3 (7.0 s) is not yet
    middle = frame(output, 6_600)
    assert CARD_PIXELS[1][1](pixel(middle, *CARD_PIXELS[1][0]))
    assert not CARD_PIXELS[3][1](pixel(middle, *CARD_PIXELS[3][0]))


def test_the_backdrop_is_the_clips_scene_but_darker_than_the_same_scene_plain(
    tmp_path: Path, colour_sources: dict[str, Path], settings: Settings
) -> None:
    fx = make_effect_draft(BOUNDS, polaroid_edit(3), video_format="story")
    plain = make_effect_draft(BOUNDS, lambda raw: None, video_format="story")
    inputs = assets(colour_sources, settings)
    fx_shot = frame(run(tmp_path, "fx", settings, fx, inputs), 8_500)
    plain_shot = frame(run(tmp_path, "plain", settings, plain, inputs), 8_500)
    x, y = 30, 60  # top-left corner: no card there
    backdrop, single = pixel(fx_shot, x, y), pixel(plain_shot, x, y)
    assert is_red(single)
    assert backdrop[0] > 100 and backdrop[1] < 90 and backdrop[2] < 90  # still the red scene
    assert sum(backdrop) < sum(single) - 20, (backdrop, single)  # but clearly dimmer


def test_the_cards_stay_inside_the_frame_with_clean_corners(
    tmp_path: Path, colour_sources: dict[str, Path], settings: Settings
) -> None:
    from vian_studio.rendering.collage import card_bounds, polaroid_cards

    draft = make_effect_draft(BOUNDS, polaroid_edit(3), video_format="story")
    shot = frame(
        run(tmp_path, "polaroid", settings, draft, assets(colour_sources, settings)), 8_500
    )
    for edge_x in (2, W - 3):  # nothing white or black reaches the frame's left and right edges
        for y in range(0, H, 40):
            r, g, b = pixel(shot, edge_x, y)
            assert max(r, g, b) < 235 and sum((r, g, b)) > 60, (edge_x, y, (r, g, b))
    for card in polaroid_cards(3):
        box = card_bounds(card)  # REF coordinates; the preview is half size
        for cx, cy in (  # just inside each corner of the rotated card's box
            (box.x + 4, box.y + 4),
            (box.x + box.w - 5, box.y + 4),
            (box.x + 4, box.y + box.h - 5),
            (box.x + box.w - 5, box.y + box.h - 5),
        ):
            r, g, b = pixel(shot, cx // 2, cy // 2)
            assert sum((r, g, b)) > 90, ("black corner", card.angle, (cx, cy), (r, g, b))


def test_a_polaroid_between_soft_transitions_keeps_the_planned_length(
    tmp_path: Path, colour_sources: dict[str, Path], settings: Settings
) -> None:
    def edit(raw: dict[str, Any]) -> None:
        clip(raw, 1)["transition_out"] = "dissolve"
        polaroid_edit(3, transition_out="slide")(raw)

    draft = make_effect_draft(BOUNDS, edit, video_format="story")
    run(tmp_path, "soft", settings, draft, assets(colour_sources, settings))  # checks the length


def test_a_look_on_a_polaroid_clip_renders(
    tmp_path: Path, colour_sources: dict[str, Path], settings: Settings
) -> None:
    draft = make_effect_draft(BOUNDS, polaroid_edit(2, look="vivid"), video_format="story")
    run(tmp_path, "look", settings, draft, assets(colour_sources, settings))


@pytest.mark.parametrize("count", [2, 3])
def test_a_two_line_hook_at_the_top_stays_clear_of_the_cards(
    tmp_path: Path, colour_sources: dict[str, Path], settings: Settings, count: int
) -> None:
    """The hook (2 lines, y 300-508 of 1920) and the cards share the clip's time: the cards are
    laid out below it, so no card colour shows in the hook's rows and each card is still in."""
    from vian_studio.rendering.filtergraph import place_polaroids
    from vian_studio.rendering.subtitles import ApproxMeasure, TextLayouter

    hook = "Mâm cơm này khiến bạn muốn tan làm"

    def edit(raw: dict[str, Any]) -> None:
        polaroid_edit(count)(raw)
        raw["timeline"]["tracks"]["text"] += [
            {
                "text": hook,
                "start_ms": 6_500,
                "end_ms": 9_000,
                "style": "hook_primary",
                "position": "top",
            }
        ]

    draft = make_effect_draft(BOUNDS, edit, video_format="story")
    output = run(
        tmp_path, f"polaroid_hook{count}", settings, draft, assets(colour_sources, settings)
    )
    layouter = TextLayouter(ApproxMeasure())
    (placed,) = place_polaroids(draft.timeline, layouter, settings.render_dissolve_ms)
    assert not placed.over_text
    shot = frame(output, 8_500)  # every card is in, the hook is on until 9000 ms
    text_rows = range(300 // 2, 510 // 2)  # the hook's rows at preview size
    cards = (is_green, is_yellow, is_cyan)[:count]
    for y in text_rows:
        for x in range(0, W, 3):
            colour = pixel(shot, x, y)
            assert not any(is_card(colour) for is_card in (is_green, is_yellow, is_cyan)), (
                x,
                y,
                colour,
            )
    for card, is_colour in zip(placed.cards, cards, strict=True):
        assert is_colour(pixel(shot, card.x // 2, card.y // 2)), (card, "card is in its place")
