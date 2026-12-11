"""J2-fix round 3: shatter keeps the spike's look with no shard grown past a size or up to the
lens and a cut tail; swirl keeps little motion blur on the incoming picture and is only blocked by
enough burned-in text; steam (steam3 and the 2D steam) is only drawn on a still enough shot, and
steam3 is thinner and shorter. The page defaults stay the approved spike's."""

from dataclasses import replace
from pathlib import Path

import numpy as np
from tests.unit.rendering.test_filtergraph import draft_and_assets
from tests.unit.rendering.test_threejs_graph import builder, with_3d

from vian_studio.intelligence.scene_motion import HEIGHT, WIDTH, window_camera_motion
from vian_studio.rendering.filtergraph import FilterGraphBuilder
from vian_studio.rendering.overlays import STEAM_MAX_CAMERA_MOTION
from vian_studio.rendering.threejs.graph import (
    SWIRL_TEXT_SHARE,
    TRANSITION_TIMING,
    SceneCues,
    Site,
    heavy_text,
    page_params,
)

FPS = 30
TOOLS = Path(__file__).resolve().parents[3] / "tools" / "threejs"


# ------------------------------------------------------------------ shatter
def test_shatter_caps_its_shards_and_cuts_its_tail() -> None:
    assert TRANSITION_TIMING["shatter"].settle_ms <= 1000
    site = Site("transition", "shatter", 7, 100, 52, 4, 18, 30)
    params = page_params(site, FPS, None)
    assert params["tImpact"] == 8 and params["tEnd"] == 52
    assert 0 < params["maxPx"] <= 540 and 0 < params["zScale"] < 1
    page = (TOOLS / "page" / "effects" / "shatter.js").read_text("utf-8")
    assert "p.zScale ?? 1" in page and "if (p.maxPx)" in page and "if (p.tEnd)" in page


# ------------------------------------------------------------------ swirl
def test_swirl_keeps_little_blur_on_the_incoming_picture() -> None:
    over = page_params(Site("transition", "swirl", 2, 146, 44, 4, 36, 4), FPS, None)["over"]
    assert float(over["inBlur"]) < 0.5
    glsl = (TOOLS / "assets" / "gl-transitions" / "Swirl.glsl").read_text("utf-8")
    assert "uniform float inBlur; // = 1.0" in glsl


def box(x0: float, y0: float, x1: float, y1: float) -> list[list[float]]:
    return [[x0, y0], [x1, y0], [x1, y1], [x0, y1]]


def test_only_enough_burned_in_text_blocks_swirl() -> None:
    sizes = {"k1.webp": (1080, 1920), "k2.webp": (1080, 1920)}
    size_of = sizes.get
    shirt = [{"text": "Chuot", "keyframe": "k1.webp", "box": box(49, 118, 181, 160)}]
    assert not heavy_text(shirt, size_of)  # one small word on a T-shirt
    line = [{"text": "Nhất định phải", "keyframe": "k1.webp", "box": box(0, 0, 10, 10)}]
    assert heavy_text(line, size_of)  # a line of three words
    # two words, but big: 1.5 % of the frame between two boxes of the same keyframe
    share = SWIRL_TEXT_SHARE * 1080 * 1920 / 2
    side = share**0.5
    big = [
        {"text": "VỊ AN", "keyframe": "k2.webp", "box": box(0, 0, side, side)},
        {"text": "AN", "keyframe": "k2.webp", "box": box(0, 400, side, 400 + side + 1)},
    ]
    assert heavy_text(big, size_of)
    assert not heavy_text(big[:1], size_of)
    # unknown keyframe size: only the words count; nothing read: never
    assert not heavy_text([{**big[0], "keyframe": "gone.webp"}], size_of)
    assert not heavy_text([], size_of) and not heavy_text(None, size_of)
    assert not heavy_text([{"text": "  ", "keyframe": "k1.webp"}], size_of)


# ------------------------------------------------------------------ steam: still shots only
def test_2d_steam_is_left_out_on_a_moving_shot_and_kept_when_not_measured() -> None:
    draft, _ = draft_and_assets()
    clips = [
        c.model_copy(update={"steam": i in (1, 2, 3)})
        for i, c in enumerate(draft.timeline.tracks.video)
    ]
    warnings: list[str] = []
    placed = FilterGraphBuilder._place_steam(
        clips, warnings, motions={1: STEAM_MAX_CAMERA_MOTION + 0.1, 2: STEAM_MAX_CAMERA_MOTION}
    )
    assert [p.clip for p in placed] == [2, 3]  # 2: still enough; 3: not measured (as before)
    assert len(warnings) == 1 and warnings[0].startswith("steam_skipped: clip 1 the camera moves")
    unmeasured: list[str] = []
    before = FilterGraphBuilder._place_steam(clips, unmeasured)
    assert [p.clip for p in before] == [1, 2, 3] and unmeasured == []


def test_steam3_is_left_out_on_a_moving_shot() -> None:
    draft, assets = draft_and_assets()
    marked = with_3d(draft, overlay_3d={"4": "steam3"})
    cues = {"scene-5": SceneCues(steam_at=(0.5, 0.6))}
    on = builder(render_threejs=True)
    sites, none = on.threejs_sites(marked, replace(assets, scene_cues=cues), FPS)
    assert [s.effect for s in sites] == ["steam3"] and none == []
    moving = replace(assets, scene_cues=cues, steam_motion={4: 15.5})
    sites, warnings = on.threejs_sites(marked, moving, FPS)
    assert sites == [] and "clip 4 steam3: the camera moves (motion 15.5 > 10)" in warnings[0]


def test_steam3_is_thinner_and_shorter_than_the_page_default() -> None:
    site = Site("overlay", "steam3", 4, 10, 60)
    params = page_params(site, FPS, SceneCues(steam_at=(0.5, 0.6)))
    assert params["gain"] < 0.36 and params["rise"] < 0.2 and params["count"] < 110


def test_the_camera_motion_of_a_window_is_the_frame_to_frame_change() -> None:
    still = np.full((5, HEIGHT, WIDTH, 3), 90, np.uint8)
    pan = np.stack([np.full((HEIGHT, WIDTH, 3), 40 + 20 * k, np.uint8) for k in range(5)])
    seen: list[list[str]] = []

    def runner(frames: np.ndarray):  # type: ignore[no-untyped-def]
        def run(args, *, timeout, paths=(), cwd=None):  # type: ignore[no-untyped-def]
            seen.append(list(args))
            return frames.tobytes()

        return run

    video = Path("clip.mp4")
    assert window_camera_motion(runner(still), "ffmpeg", video, 1.0, 2.0, 10) == 0.0
    assert window_camera_motion(runner(pan), "ffmpeg", video, 1.0, 2.0, 10) == 20.0
    assert "fps=10,scale=108:192" in seen[0][seen[0].index("-vf") + 1]
