"""Colour looks per clip: each look is one filter after the clip's motion, a split clip colours
only its own panel, and the joined picture, the text and the end card never change."""

import re
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from tests.helpers.planning import dish_claims, make_bounds
from tests.helpers.timelines import make_effect_draft

from vian_studio.config import Settings
from vian_studio.planning.formats import FORMATS
from vian_studio.planning.schemas import TimelineDraft
from vian_studio.rendering.end_card import EndCardContent
from vian_studio.rendering.filtergraph import (
    BLOOM_STRENGTH,
    ClipAsset,
    FfmpegPlan,
    FilterGraphBuilder,
    RenderAssets,
    RenderQuality,
    _look,
    bloom_strength,
)
from vian_studio.rendering.service import RenderService
from vian_studio.rendering.subtitles import ApproxMeasure, TextLayouter

SOURCE = Path("C:/data/source.mp4")
FONT = Path("C:/Windows/Fonts/arial.ttf")
MAP = Path("C:/data/brand/map/0123456789abcdef0123456789abcdef.png")
BOUNDS = make_bounds(20)  # 6 s scenes "scene-1".."scene-20"
IDS = list(BOUNDS)
SETTINGS = Settings(_env_file=None, render_fps=30)
LAYOUTER = TextLayouter(ApproxMeasure())
CARD = EndCardContent(
    name="Nhà hàng Vị An",
    branches=(("Cơ sở 1", "12 Phố Huế, Hai Bà Trưng, Hà Nội"),),
    hotline="0912 345 678",
    invite="Ghé Vị An ăn cơm nhà nhé!",
    map_path=MAP,
)
# a format that allows each look (bw_reveal is not in space; fade_in_color is not in story)
FORMAT_FOR = {
    "warm": "space",
    "vivid": "space",
    "bw_reveal": "story",
    "fade_in_color": "space",
    "warm_bloom": "story",
}
# warm_bloom is not one filter in one chain: it splits the picture and blends a glow back in
STRAIGHT_LOOKS = sorted(set(FORMAT_FOR) - {"warm_bloom"})
TOP3_CLAIMS = dish_claims([(IDS[1], "Cá kho tộ"), (IDS[3], "Thịt kho tàu"), (IDS[5], "Canh chua")])


def clip(raw: dict[str, Any], index: int) -> dict[str, Any]:
    result: dict[str, Any] = raw["timeline"]["tracks"]["video"][index]
    return result


def panel(raw: dict[str, Any], index: int, scene: str) -> dict[str, Any]:
    video = clip(raw, index)
    length = video["source_out_ms"] - video["source_in_ms"]
    start = BOUNDS[scene].start_ms
    return {"scene_id": scene, "source_in_ms": start, "source_out_ms": start + length}


def build(draft: TimelineDraft, asset: ClipAsset | None = None, **kwargs: Any) -> FfmpegPlan:
    asset = asset or ClipAsset(SOURCE, True)
    assets = RenderAssets(clips={s: asset for s in BOUNDS}, font=FONT, **kwargs)
    return FilterGraphBuilder(SETTINGS, LAYOUTER).build(
        draft, assets, quality=RenderQuality.REVIEW, ffmpeg="ffmpeg", output=Path("out.mp4")
    )


def video_chain(plan: FfmpegPlan, label: str) -> str:
    return next(c for c in plan.filter_graph.split(";") if c.endswith(f"[{label}]"))


def single(look: str | None, motion: str = "none", video_format: str = "story") -> TimelineDraft:
    """Clip 1 (a single-layout clip, 4 s) with `look` and `motion`; it ends in a hard cut, so its
    length is exactly its planned duration."""

    def edit(raw: dict[str, Any]) -> None:
        fields: dict[str, Any] = {"motion": motion, "transition_out": "cut"}
        if look is not None:
            fields["look"] = look
        clip(raw, 1).update(**fields)

    return make_effect_draft(
        BOUNDS,
        edit,
        pillar=FORMATS[video_format].pillars[0],
        video_format=video_format,
    )


def look_filter(draft: TimelineDraft, index: int) -> str:
    """The filter `_look` gives the clip's own look (`none` gives '')."""
    item = draft.timeline.tracks.video[index]
    return _look(item, item.duration_ms)


@pytest.mark.parametrize("look", STRAIGHT_LOOKS)
def test_each_look_is_one_filter_in_the_chain_of_its_clip(look: str) -> None:
    draft = single(look, video_format=FORMAT_FOR[look])
    chain = video_chain(build(draft), "v1")
    expected = look_filter(draft, 1)
    assert expected, look
    assert expected in chain
    assert chain.endswith(expected + "[v1]")


def test_look_none_builds_exactly_the_graph_of_a_timeline_without_the_field() -> None:
    with_none = build(single("none"))
    without = build(single(None))
    assert with_none.filter_graph == without.filter_graph
    assert with_none.argv == without.argv


def test_a_look_comes_after_the_motion_of_its_clip() -> None:
    motion_only = build(single(None, motion="zoom_in"))
    both = build(single("warm", motion="zoom_in"))
    draft = single("warm", motion="zoom_in")
    motion_chain = video_chain(motion_only, "v1")
    chain = video_chain(both, "v1")
    assert ",perspective=" in chain
    assert chain == motion_chain[: -len("[v1]")] + look_filter(draft, 1) + "[v1]"


def split3(look: str | None) -> TimelineDraft:
    """top3 whose last clip (index 6, 2.5 s) shows three dishes at once; its own scene is
    coloured by `look` and its two panels are not."""

    def edit(raw: dict[str, Any]) -> None:
        fields: dict[str, Any] = {
            "layout": "split3",
            "panels": [panel(raw, 6, IDS[10]), panel(raw, 6, IDS[11])],
        }
        if look is not None:
            fields["look"] = look
        clip(raw, 6).update(**fields)

    return make_effect_draft(BOUNDS, edit, video_format="top3", claims=TOP3_CLAIMS)


def test_a_look_on_a_split_clip_colours_its_own_panel_only() -> None:
    draft = split3("warm")
    plan = build(draft)
    look = look_filter(draft, 6)
    assert look in video_chain(plan, "v6p0")
    assert look not in video_chain(plan, "v6p1")
    assert look not in video_chain(plan, "v6p2")
    others = [c for c in plan.filter_graph.split(";") if not c.endswith("[v6p0]")]
    assert all(look not in c for c in others)


def tail_after_join(plan: FfmpegPlan) -> str:
    """Everything the graph does after the clips are joined (`[vjoin]`): text and end card."""
    return plan.filter_graph.split("[vjoin]", 1)[1]


@pytest.mark.parametrize("look", sorted(FORMAT_FOR))
def test_a_look_leaves_the_joined_picture_the_text_and_the_end_card_as_they_are(
    look: str,
) -> None:
    def card_draft(value: str | None) -> TimelineDraft:
        def edit(raw: dict[str, Any]) -> None:
            raw["timeline"]["end_card"] = True
            if value is not None:
                clip(raw, 1)["look"] = value

        return make_effect_draft(
            BOUNDS,
            edit,
            pillar=FORMATS[FORMAT_FOR[look]].pillars[0],
            video_format=FORMAT_FOR[look],
        )

    with_look = build(card_draft(look), end_card=CARD)
    without = build(card_draft(None), end_card=CARD)
    assert "[vcard]" in tail_after_join(without)
    assert "drawtext=" in tail_after_join(without)
    assert with_look.filter_graph != without.filter_graph
    assert tail_after_join(with_look) == tail_after_join(without)


def look_text(look: str, length_ms: int) -> str:
    """`_look` of the clip `single(look)` with a length of `length_ms`."""
    item = single(look, video_format=FORMAT_FOR[look]).timeline.tracks.video[1]
    return _look(item, length_ms)


def test_bw_reveal_blooms_into_colour_in_1_point_4_seconds_on_a_long_clip() -> None:
    assert "t/1.400" in look_text("bw_reveal", 4000)


def test_bw_reveal_on_a_short_clip_reaches_full_colour_within_its_length() -> None:
    assert "t/0.600" in look_text("bw_reveal", 1000)


def test_fade_in_color_starts_at_30_percent_and_grows_to_120_percent() -> None:
    assert "0.3+0.9*min(1,t/" in look_text("fade_in_color", 4000)


def test_warm_pushes_saturation_and_red_midtones() -> None:
    warm = look_text("warm", 4000)
    assert "saturation=1.22" in warm
    assert "rm=0.09" in warm


def test_vivid_pushes_saturation() -> None:
    assert "saturation=1.35" in look_text("vivid", 4000)


# ---------------------------------------------------------------- warm_bloom (task T5)
def bloom_chains(plan: FfmpegPlan, index: int) -> list[str]:
    """The chains of the graph that carry the glow of clip `index` (labels `wb<index>...`)."""
    return [c for c in plan.filter_graph.split(";") if f"wb{index}" in c]


def test_warm_bloom_is_a_split_and_a_screen_blend_ending_in_the_clip_label() -> None:
    plan = build(single("warm_bloom"))
    chains = bloom_chains(plan, 1)
    text = ";".join(chains)
    assert "split=2[wb1x][wb1y]" in text
    assert "lutyuv=y='clip((val-95)*2.4,0,255)'" in text  # only light areas glow
    assert "eq=saturation=0.5" in text  # a pale glow, no orange flare
    assert "gblur=sigma=22:steps=2" in text
    assert "lutyuv=y='clip(val*1.4,0,255)'" in text
    assert "blend=all_mode=screen:all_opacity=0.9" in text
    assert chains[-1].endswith("format=yuv420p[v1]")
    assert chains[-1].startswith("[wb1g][wb1b]blend=")


def test_warm_bloom_keeps_the_chain_before_it_and_the_graph_a_single_stream_per_label() -> None:
    plain = build(single(None))
    bloom = build(single("warm_bloom"))
    before = video_chain(plain, "v1")[: -len("[v1]")]
    first = next(c for c in bloom.filter_graph.split(";") if "[wb1x]" in c and "split=2" in c)
    assert first.startswith(before + ",split=2")
    for label in ("wb1x", "wb1y", "wb1g", "wb1b"):
        assert bloom.filter_graph.count(f"[{label}]") == 2, label  # made once, used once


def test_warm_bloom_glow_is_blurred_at_a_size_that_follows_the_frame() -> None:
    import re

    plan = build(single("warm_bloom"))
    text = ";".join(bloom_chains(plan, 1))
    (small_w, small_h) = re.search(r"scale=(\d+):(\d+):flags=area", text).groups()  # type: ignore[union-attr]
    (full_w, full_h) = re.search(r"scale=(\d+):(\d+):flags=bicubic", text).groups()  # type: ignore[union-attr]
    assert int(small_w) == round(int(full_w) * 288 / 1080)
    assert int(small_h) == round(int(full_h) * 288 / 1080)
    assert int(full_h) > int(full_w)


def test_warm_bloom_fades_in_within_a_short_clip() -> None:
    import re

    item = single("warm_bloom").timeline.tracks.video[1]
    short = _look(item, 800, index=1)
    long = _look(item, 4000, index=1)
    assert "fade=t=in:st=0.2:d=1.000" in long
    (duration,) = re.findall(r"fade=t=in:st=0.2:d=([\d.]+)", short)
    assert 0 < float(duration) <= 0.6 * 0.8 + 1e-6


def test_warm_bloom_graph_has_numbers_and_fixed_names_only() -> None:
    plan = build(single("warm_bloom"))
    text = ";".join(bloom_chains(plan, 1))
    assert "tiếng" not in text
    assert "drawtext" not in text and "textfile" not in text


def test_two_warm_bloom_clips_use_labels_of_their_own() -> None:
    def edit(raw: dict[str, Any]) -> None:
        for index in (1, 3):
            clip(raw, index).update(look="warm_bloom", transition_out="cut")

    draft = make_effect_draft(BOUNDS, edit, video_format="story")
    plan = build(draft)
    assert bloom_chains(plan, 1) and bloom_chains(plan, 3)
    assert not bloom_chains(plan, 2)
    for label in ("wb1x", "wb3x"):
        assert plan.filter_graph.count(f"[{label}]") == 2, label


def test_warm_bloom_on_a_split_clip_glows_its_own_panel_only() -> None:
    plan = build(split3("warm_bloom"))
    chains = bloom_chains(plan, 6)
    assert chains and chains[0].startswith("[6:v:0]")
    assert "[v6p0]" in chains[-1]
    assert not any(
        "wb6" in c for c in plan.filter_graph.split(";") if c.endswith(("[v6p1]", "[v6p2]"))
    )


def test_warm_bloom_is_unchanged_for_the_looks_that_exist() -> None:
    # the signature grew two optional arguments: a plain look is still its one filter
    item = single("warm").timeline.tracks.video[1]
    assert _look(item, 4000) == _look(item, 4000, index=9)
    assert "split" not in _look(item, 4000)


# ------------------------------------------------ warm_bloom fades with the brightness of the scene
def bright(mean: float | None, clipped: float | None = None) -> ClipAsset:
    return ClipAsset(SOURCE, True, mean_luma=mean, clipped_share=clipped)


def opacity(plan: FfmpegPlan) -> str:
    match = re.search(r"all_mode=screen:all_opacity=([0-9.]+)", plan.filter_graph)
    assert match
    return match.group(1)


def skipped(plan: FfmpegPlan) -> bool:
    return any(w.startswith("warm_bloom_skipped_bright: clip 1 ") for w in plan.warnings)


@pytest.mark.parametrize(
    ("luma", "expected"),
    [(0.0, 0.9), (90.0, 0.9), (100.0, 0.9), (130.0, 0.45), (145.0, 0.225), (None, 0.9)],
)
def test_the_bloom_strength_falls_linearly_from_luma_100_to_160(
    luma: float | None, expected: float
) -> None:
    assert bloom_strength(bright(luma)) == pytest.approx(expected)


@pytest.mark.parametrize("luma", [150.0, 155.0, 160.0, 170.0, 250.0])
def test_a_bloom_at_or_below_0_15_is_dropped(luma: float) -> None:
    assert bloom_strength(bright(luma)) == 0.0


def test_the_bloom_stays_just_above_the_0_15_limit() -> None:
    assert bloom_strength(bright(149.0)) > 0.15


def test_more_than_a_quarter_clipped_pixels_drop_the_bloom_whatever_the_luma() -> None:
    assert bloom_strength(bright(60.0, 0.26)) == 0.0
    assert bloom_strength(bright(None, 0.26)) == 0.0
    assert bloom_strength(bright(60.0, 0.25)) == pytest.approx(BLOOM_STRENGTH)


def test_warm_bloom_on_a_dark_scene_has_the_old_opacity_and_the_old_graph() -> None:
    plan = build(single("warm_bloom"), bright(90.0, 0.04))
    assert opacity(plan) == "0.9"
    assert not any("warm_bloom_skipped_bright" in w for w in plan.warnings)
    assert plan.filter_graph == build(single("warm_bloom")).filter_graph


def test_warm_bloom_stays_with_the_old_graph_when_the_brightness_is_unknown() -> None:
    plan = build(single("warm_bloom"), bright(None, None))
    assert opacity(plan) == "0.9"
    assert not any("warm_bloom_skipped_bright" in w for w in plan.warnings)
    assert plan.filter_graph == build(single("warm_bloom")).filter_graph


def test_warm_bloom_on_a_mid_bright_scene_only_changes_the_opacity_number() -> None:
    base = build(single("warm_bloom")).filter_graph
    plan = build(single("warm_bloom"), bright(130.0, 0.0))
    assert opacity(plan) == "0.45"
    assert plan.filter_graph == base.replace("all_opacity=0.9", "all_opacity=0.45")
    assert not any("warm_bloom_skipped_bright" in w for w in plan.warnings)


def test_warm_bloom_on_a_split_clip_uses_the_same_reduced_opacity() -> None:
    for item in (single("warm_bloom"), split3("warm_bloom")):
        assert opacity(build(item, bright(130.0, 0.0))) == "0.45"


@pytest.mark.parametrize("luma", [150.0, 170.0, 190.0])
def test_warm_bloom_too_faint_or_too_bright_is_drawn_as_look_none_with_a_warning(
    luma: float,
) -> None:
    plan = build(single("warm_bloom"), bright(luma, 0.05))
    assert not bloom_chains(plan, 1)
    assert plan.filter_graph == build(single("none")).filter_graph
    assert skipped(plan)


def test_warm_bloom_is_skipped_when_many_pixels_are_clipped_white() -> None:
    plan = build(single("warm_bloom"), bright(90.0, 0.3))
    assert not bloom_chains(plan, 1)
    assert skipped(plan)


def test_a_bright_scene_loses_nothing_but_the_bloom_of_its_own_clip() -> None:
    def edit(raw: dict[str, Any]) -> None:
        for index in (1, 3):
            clip(raw, index).update(look="warm_bloom", transition_out="cut")

    draft = make_effect_draft(BOUNDS, edit, video_format="story")
    assets = RenderAssets(
        clips={s: bright(200.0, 0.1) if s == IDS[1] else bright(90.0, 0.0) for s in BOUNDS},
        font=FONT,
    )
    plan = FilterGraphBuilder(SETTINGS, LAYOUTER).build(
        draft, assets, quality=RenderQuality.REVIEW, ffmpeg="ffmpeg", output=Path("out.mp4")
    )
    assert not bloom_chains(plan, 1) and bloom_chains(plan, 3)
    assert opacity(plan) == "0.9"  # the clip that kept its bloom is not reduced
    assert sum("warm_bloom_skipped_bright" in w for w in plan.warnings) == 1


def test_the_service_measures_the_keyframes_of_a_scene_and_falls_back_to_the_stored_value(
    tmp_path: Path,
) -> None:
    from PIL import Image

    frame = tmp_path / "scenes" / "s" / "keyframe_01.webp"
    frame.parent.mkdir(parents=True)
    Image.new("RGB", (32, 32), (250, 250, 250)).save(frame, format="WEBP", quality=95)
    service = SimpleNamespace(settings=Settings(_env_file=None, data_root=tmp_path))
    measure = RenderService._scene_luma

    seen = SimpleNamespace(keyframes=["scenes/s/keyframe_01.webp"], quality_scores={})
    mean, clipped = measure(service, seen)  # type: ignore[arg-type]
    assert mean is not None and mean > 240
    assert clipped == 1.0

    unread = SimpleNamespace(keyframes=["scenes/s/gone.webp"], quality_scores={"brightness": 0.5})
    assert measure(service, unread) == (127.5, None)  # type: ignore[arg-type]
    escaping = SimpleNamespace(keyframes=["../outside.webp"], quality_scores=None)
    assert measure(service, escaping) == (None, None)  # type: ignore[arg-type]
    assert measure(service, SimpleNamespace(keyframes=None, quality_scores=None)) == (None, None)  # type: ignore[arg-type]
