"""The motion of the text looks that have one of their own (T11e): geq wipes and sheens cut to
their window and followed by the still picture, stamp, split, elastic, pieces; the cap on the looks
that cost render time; labels only over a verified dish; text placed away from the dish."""

import re
from pathlib import Path
from typing import Any

import pytest
from tests.helpers.planning import dish_claims, make_bounds
from tests.helpers.timelines import make_draft, make_effect_draft

from vian_studio.config import Settings
from vian_studio.planning.schemas import Placement, TimelineDraft
from vian_studio.rendering.dish_place import dish_point, place_by_dish, side_for
from vian_studio.rendering.filtergraph import (
    ClipAsset,
    FfmpegPlan,
    FilterGraphBuilder,
    RenderAssets,
    RenderQuality,
)
from vian_studio.rendering.look_layout import unverified_labels
from vian_studio.rendering.look_motion import (
    HOLD_SHARE,
    MAX_PIECES,
    OWN_MOTION,
    SHINES,
    WIPES,
    beats,
    capped_indices,
    capped_overlays,
    fitted,
    layer_chains,
    piece_chains,
    shine_geq,
    wipe_geq,
)
from vian_studio.rendering.subtitles import ApproxMeasure, TextLayouter
from vian_studio.rendering.text_looks import (
    EXPENSIVE_LOOKS,
    MORE_LOOKS,
    LookRequest,
)
from vian_studio.rendering.text_looks_more import look_pieces

SOURCE = Path("C:/data/source.mp4")
FONT = Path("C:/Windows/Fonts/arial.ttf")
BOUNDS = make_bounds(20)
LAYOUTER = TextLayouter(ApproxMeasure())


def build(
    draft: TimelineDraft,
    assets: RenderAssets | None = None,
    quality: RenderQuality = RenderQuality.REVIEW,
    **settings: Any,
) -> FfmpegPlan:
    config = Settings(_env_file=None, render_fps=30, **{"render_text_looks": True, **settings})
    given = assets or RenderAssets(clips={s: ClipAsset(SOURCE, True) for s in BOUNDS}, font=FONT)
    return FilterGraphBuilder(config, LAYOUTER).build(
        draft, given, quality=quality, ffmpeg="ffmpeg", output=Path("out.mp4")
    )


def plain() -> TimelineDraft:
    """overlay 0 = the hook (0-2 s, top), 1 = the cta (25.5-28 s)."""
    return make_draft(BOUNDS)


def styled(draft: TimelineDraft, **overlays: dict[str, Any]) -> TimelineDraft:
    changed = draft.model_copy(deep=True)
    for key, update in overlays.items():
        index = int(key[1:])
        changed.timeline.tracks.text[index] = changed.timeline.tracks.text[index].model_copy(
            update=update
        )
    return changed


def chains(plan: FfmpegPlan, needle: str) -> list[str]:
    return [c for c in plan.filter_graph.split(";") if needle in c]


def starting(plan: FfmpegPlan, prefix: str) -> str:
    (found,) = [c for c in plan.filter_graph.split(";") if c.startswith(prefix)]
    return found


def geq_chains(plan: FfmpegPlan) -> list[str]:
    return chains(plan, "geq=")


def warned(plan: FfmpegPlan, code: str) -> list[str]:
    return [w for w in plan.warnings if w.startswith(code)]


# ---------------------------------------------------------------- the tables
def test_every_look_that_is_drawn_has_a_motion_and_the_costly_ones_a_geq() -> None:
    assert set(OWN_MOTION) == set(MORE_LOOKS)
    assert set(WIPES) | set(SHINES) == EXPENSIVE_LOOKS  # the costly looks are the geq ones
    assert not set(WIPES) & set(SHINES)


def test_a_motion_shrinks_with_a_short_overlay_and_keeps_to_its_share() -> None:
    assert fitted(150, 900, 3000) == (150, 900)  # room to spare: as designed
    at, dur = fitted(150, 900, 600)
    assert 0 < at and 0 < dur and at + dur <= HOLD_SHARE * 600 + 1


def test_the_beats_of_pieces_fit_the_overlay() -> None:
    for look, text in (
        ("9", ("a b c d e f g h",)),
        ("27", ("a b c d e f g h",)),
        ("10", ("abcdefgh",)),
    ):
        pieces = look_pieces(LookRequest(look, text))
        for life in (3000, 1200, 500):
            timing = beats(look, pieces, life)
            assert max(b.at_ms + b.dur_ms for b in timing) <= HOLD_SHARE * life + len(pieces)
            assert [b.at_ms for b in timing] == sorted(b.at_ms for b in timing)
    count = look_pieces(LookRequest("30", ("3 món",)))
    timing = beats("30", count, 3000)
    counts = [b for p, b in zip(count, timing, strict=True) if p.kind == "count"]
    assert all(b.hold_ms for b in counts)  # a number counted through does not stay
    final = next(b for p, b in zip(count, timing, strict=True) if p.kind == "final")
    assert all(b.at_ms < final.at_ms for b in counts)  # they come before the last one


# ---------------------------------------------------------------- the cap
def test_the_first_costly_looks_stay_and_the_rest_are_capped() -> None:
    assert capped_indices(["11", "20", None, "14", "1"], 1) == {1, 3}
    assert capped_indices(["11", "20", "14"], 2) == {2}
    assert capped_indices(["11", "20", "14"], 3) == frozenset()
    assert capped_indices(["11", "20"], 0) == {0, 1}
    assert capped_indices(["1", "9", "13", None], 1) == frozenset()  # these cost nothing


def test_only_a_look_that_is_drawn_with_its_own_motion_takes_a_place() -> None:
    # 30 counts up to a number the text starts with: without one it is not drawn
    draft = styled(plain(), o0={"look": "30"}, o1={"look": "11"})
    assert capped_overlays(draft.timeline.tracks.text, None, 1) == frozenset()
    draft = styled(plain(), o0={"look": "11", "animation": "fade"}, o1={"look": "20"})
    assert capped_overlays(draft.timeline.tracks.text, None, 1) == frozenset()  # fade: cheap
    draft = styled(plain(), o0={"look": "11"}, o1={"look": "20"})
    assert capped_overlays(draft.timeline.tracks.text, None, 1) == {1}


def test_a_second_costly_look_is_drawn_with_a_fade_and_a_warning() -> None:
    plan = build(styled(plain(), o0={"look": "11"}, o1={"look": "20"}))
    (message,) = warned(plan, "look_cost_capped")
    assert "overlay 1" in message and "look 20" in message and "at most 1" in message
    assert len(geq_chains(plan)) == 1  # the first keeps its wipe, the second has none
    second = chains(plan, "[lk1]")[0]
    assert "fade=t=in" in second and "fade=t=out" in second and "[sh1]" not in plan.filter_graph


def test_the_cap_is_a_setting_and_a_look_asked_to_fade_is_never_capped() -> None:
    both = styled(plain(), o0={"look": "11"}, o1={"look": "20"})
    two = build(both, render_expensive_looks=2)
    assert not warned(two, "look_cost_capped") and len(geq_chains(two)) == 2
    none = build(both, render_expensive_looks=0)
    assert len(warned(none, "look_cost_capped")) == 2 and not geq_chains(none)
    asked = build(styled(plain(), o0={"look": "11"}, o1={"look": "20", "animation": "fade"}))
    assert not warned(asked, "look_cost_capped") and len(geq_chains(asked)) == 1


# ---------------------------------------------------------------- geq inside its window only
def test_a_wipe_runs_geq_on_a_stream_cut_to_its_window_and_then_holds_the_picture() -> None:
    plan = build(styled(plain(), o0={"look": "11"}))
    (geq,) = geq_chains(plan)
    assert geq.startswith("[wa0]trim=start=0.150:duration=0.900,setpts=PTS-STARTPTS,geq=")
    assert geq.endswith("setpts=PTS+0.150/TB[wp0]")
    hold = starting(plan, "[wb0]")
    assert hold == "[wb0]trim=start=1.050,setpts=PTS+0.000/TB[wh0]"  # no geq after the window
    source = chains(plan, "split=2[wa0][wb0]")[0]
    assert "geq" not in source and "trim=duration=2.000" in source  # the whole life, then split
    assert "fade=t=out" in source  # the picture fades away at the end of the overlay
    assert chains(plan, "[wp0]overlay")[0].endswith("[wo0]")
    assert chains(plan, "[wh0]overlay")[0].endswith("format=yuv420p[vlk0]")


def test_the_window_of_a_short_overlay_is_shorter_so_the_picture_is_held() -> None:
    plan = build(styled(plain(), o0={"look": "11", "end_ms": 600}))
    (geq,) = geq_chains(plan)
    found = re.search(r"trim=start=([\d.]+):duration=([\d.]+),setpts", geq)
    assert found is not None
    start, duration = float(found.group(1)), float(found.group(2))
    assert 0 < duration < 0.9 and start + duration <= 0.6 * HOLD_SHARE + 0.002
    assert f"trim=start={start + duration:.3f}" in starting(plan, "[wb0]")


def test_a_sheen_is_a_second_stream_over_a_picture_with_its_own_motion() -> None:
    plan = build(styled(plain(), o0={"look": "31", "end_ms": 3000}))
    (geq,) = geq_chains(plan)
    assert geq.startswith("[ha0]trim=start=0.900:duration=0.900,setpts=PTS-STARTPTS,geq=r='255'")
    assert geq.endswith("setpts=PTS+0.900/TB[sh0]")
    base = starting(plan, "[hb0]")
    assert "geq" not in base and "fade=t=in:st=0:d=0.450:alpha=1" in base  # it rises (up)
    assert base.endswith("setpts=PTS+0.000/TB[lk0]")
    gold = build(styled(plain(), o0={"look": "20", "end_ms": 3000}))
    base = starting(gold, "[hb0]")
    assert "scale=w='max(2,round(" in base and "eval=frame" in base  # it zooms in


def test_a_preview_scales_the_edge_of_the_wipe_with_the_frame() -> None:
    review = geq_chains(build(styled(plain(), o0={"look": "11"})))[0]
    preview = geq_chains(build(styled(plain(), o0={"look": "11"}), quality=RenderQuality.PREVIEW))[
        0
    ]
    assert "W+70+" in review and "W+35+" in preview
    assert (
        "scale="
        in chains(
            build(styled(plain(), o0={"look": "11"}), quality=RenderQuality.PREVIEW), "[wa0]"
        )[0]
    )


def test_wipe_and_shine_expressions() -> None:
    slanted = wipe_geq(WIPES["14"], 1.0, 900, 30)
    assert "0.35*H" in slanted and "0.35*Y" in slanted and slanted.count("alpha(X,Y)") == 1
    down = wipe_geq(WIPES["23"], 1.0, 1200, 30)
    assert "-Y)/70" in down and "X+" not in down
    assert "T/0.867" in wipe_geq(WIPES["11"], 1.0, 900, 30)  # reaches 1 on its last frame
    shine = shine_geq(SHINES["20"], 0.5, 1000, 30)
    assert "r='255':g='252':b='235'" in shine and "/55," in shine  # band 110 px at half size


# ---------------------------------------------------------------- the other motions
def test_stamp_split_and_elastic_have_no_geq() -> None:
    stamp = build(styled(plain(), o0={"look": "13"}))
    assert not geq_chains(stamp)
    first = chains(stamp, "[lk0]")[0]
    assert "pow(1-clip((t-0)/0.42,0,1),6)" in first and "eval=frame" in first
    split = build(styled(plain(), o0={"look": "28"}))
    assert not geq_chains(split)
    assert "split=3[sa0][sb0][sc0]" in split.filter_graph and "crop=iw:" in split.filter_graph
    assert "[spa0]" in split.filter_graph and "[spb0]" in split.filter_graph
    elastic = build(styled(plain(), o0={"look": "29"}))
    assert "sin((clip((t-0)/0.9,0,1)*10-0.75)*2.0944)" in chains(elastic, "[lk0]")[0]


def test_a_person_who_asks_for_fade_pop_or_slide_gets_that_motion() -> None:
    for animation, needle in (
        ("fade", "fade=t=out"),
        ("pop", "eval=frame"),
        ("slide_in", "pow(1-"),
    ):
        plan = build(styled(plain(), o0={"look": "11", "animation": animation}))
        assert not geq_chains(plan)
        assert needle in plan.filter_graph and not warned(plan, "look_cost_capped")
    other = build(styled(plain(), o0={"look": "11", "animation": "typewriter"}))
    assert len(geq_chains(other)) == 1  # another animation: the look's own, nothing simplified
    assert not warned(other, "text_animation_simplified")


def test_looks_that_move_like_up_and_pop_use_the_generic_path() -> None:
    for look in ("8", "16b"):  # up (label 16b needs a verified dish: see below)
        plan = build(styled(plain(), o0={"look": look}))
        assert "[sh0]" not in plan.filter_graph and not geq_chains(plan)
    assert "[lk0]" in build(styled(plain(), o0={"look": "17"})).filter_graph


def test_off_the_flag_nothing_changes_for_a_new_look() -> None:
    base = build(plain(), render_text_looks=False)
    looked = build(styled(plain(), o0={"look": "11"}, o1={"look": "30"}), render_text_looks=False)
    assert looked.filter_graph == base.filter_graph and looked.argv == base.argv


# ---------------------------------------------------------------- pieces
def inputs_of(plan: FfmpegPlan, prefix: str = "look_") -> list[str]:
    return [a for a in plan.argv if a.startswith(prefix)]


def test_a_word_look_is_one_input_and_one_overlay_per_word() -> None:
    plan = build(styled(plain(), o0={"look": "9", "text": "Nóng hổi vừa thổi vừa ăn"}))
    names = [s.name for s in plan.staged if s.name.startswith("look_")]
    assert len(names) == 6 and all(name in plan.argv for name in names)  # one picture per word
    assert (
        all(f"[pc0_{i}]" in plan.filter_graph for i in range(6)) and "[vlk0]" in plan.filter_graph
    )
    assert not geq_chains(plan)


def test_look_30_without_a_number_is_plain_text_with_a_warning() -> None:
    plan = build(styled(plain(), o0={"look": "30", "text": "Phải thử ngay"}))
    assert not inputs_of(plan) and "textfile=overlay_00.txt" in plan.filter_graph
    (message,) = warned(plan, "text_look_skipped")
    assert "number" in message


def test_look_30_counts_to_the_number_in_the_text() -> None:
    plan = build(styled(plain(), o0={"look": "30", "text": "3 món"}))
    assert len(inputs_of(plan)) == 5  # 0, 1, 2, the 3 and the text
    assert not warned(plan, "text_look_skipped")
    assert "fade=t=in:st=0:d=0.05:alpha=1" in plan.filter_graph  # a number counted through


def test_turned_pieces_or_too_many_pieces_fade_instead() -> None:
    turned = build(
        styled(plain(), o0={"look": "9", "placement": Placement(x=0.5, y=0.5, rotation=10)})
    )
    (message,) = warned(turned, "text_animation_simplified")
    assert "overlay 0" in message and "turned" in message
    assert "[lk0]" in turned.filter_graph and "pc0_" not in turned.filter_graph
    long = "Nóng hổi thơm ngon quá trời mâm cơm nhà làm"
    assert len(long.replace(" ", "")) > MAX_PIECES
    many = build(styled(plain(), o0={"look": "10", "text": long}))
    assert any("too many parts" in w for w in many.warnings) and "pc0_" not in many.filter_graph


def test_the_piece_chains_are_one_per_piece_and_end_on_the_look_label() -> None:
    pieces = look_pieces(LookRequest("27", ("Nóng hổi",)))
    built, head = piece_chains(
        number=0, sources=[3, 4], pieces=pieces, look="27", union=(600, 200),
        centre=(540, 400), scale=1.0, fps=30, head="vmain", life_ms=2000, start_ms=0,
    )  # fmt: skip
    assert head == "vlk0" and len(built) == 4  # a chain and an overlay for each of the two words
    assert "perspective=" in built[0] and "pad=w=" in built[0] and "in/30/0.7," in built[0]
    assert built[-1].endswith("format=yuv420p[vlk0]") and built[1].startswith("[vmain][pc0_0]")


def test_the_layer_chain_of_a_wipe_ends_on_the_look_label() -> None:
    built, head = layer_chains(
        number=2, source=5, ref=(800, 300), centre=(540, 400), scale=0.5, fps=30, head="vx",
        life_ms=2000, start_ms=1000, motion="wipe", wipe=WIPES["25"], shine=None,
    )  # fmt: skip
    assert head == "vlk2" and built[0].startswith("[5:v:0]format=rgba,loop=loop=")
    assert "scale=400:150:flags=lanczos" in built[0]
    assert built[1].endswith("setpts=PTS+1.250/TB[wp2]")  # start 1000 + 250 (300 fitted to 2 s)


# ---------------------------------------------------------------- labels need a verified dish
def labelled(claims: Any, look: str = "16b", at: tuple[int, int] = (2_500, 5_000)) -> TimelineDraft:
    def edit(raw: dict[str, Any]) -> None:
        raw["timeline"]["tracks"]["text"].append(
            {"text": "Đặc biệt", "start_ms": at[0], "end_ms": at[1], "style": "body"}
        )

    draft = make_effect_draft(BOUNDS, edit, claims=claims)
    last = len(draft.timeline.tracks.text) - 1
    return styled(draft, **{f"o{last}": {"look": look}})


VERIFIED = dish_claims([("scene-2", "Cá kho tộ")])  # scene-2 is the clip at 2000-6000 ms


def test_a_label_over_a_clip_with_a_verified_dish_is_drawn() -> None:
    draft = labelled(VERIFIED)
    assert unverified_labels(draft.timeline) == ()
    plan = build(draft)
    assert any(s.name.startswith("look_") for s in plan.staged)
    assert not warned(plan, "label_look_skipped")


@pytest.mark.parametrize("look", ["16b", "16c"])
@pytest.mark.parametrize(
    "claims", [[], dish_claims([("scene-4", "Cá kho tộ")])], ids=["none", "other"]
)
def test_a_label_over_a_clip_with_no_verified_dish_is_not_drawn(look: str, claims: Any) -> None:
    draft = labelled(claims, look)  # no claim at all, or the dish of another clip
    index = len(draft.timeline.tracks.text) - 1
    assert unverified_labels(draft.timeline) == (index,)
    plan = build(draft)
    (message,) = warned(plan, "label_look_skipped")
    assert f"overlay {index}" in message and "verified" in message
    assert not warned(plan, "text_look_skipped")
    assert not any(s.name.startswith("look_") for s in plan.staged)
    assert len(plan.layouts) == len(draft.timeline.tracks.text)  # the index still lines up


def test_a_label_that_runs_over_into_a_clip_with_no_verified_dish_is_not_drawn() -> None:
    inside = labelled(VERIFIED, at=(2_500, 5_900))  # scene-2 runs to 6000 ms
    assert unverified_labels(inside.timeline) == ()
    spills = labelled(VERIFIED, at=(2_500, 6_100))  # 100 ms into scene-3, which has no dish
    index = len(spills.timeline.tracks.text) - 1
    assert unverified_labels(spills.timeline) == (index,)
    assert warned(build(spills), "label_look_skipped")


def test_only_the_label_looks_need_a_dish() -> None:
    draft = labelled([], "11")
    assert unverified_labels(draft.timeline) == ()


# ---------------------------------------------------------------- away from the dish
def with_focus(y: float | None, style: str = "hook_primary", **overlay: Any) -> TimelineDraft:
    def edit(raw: dict[str, Any]) -> None:
        if y is not None:
            video: dict[str, Any] = raw["timeline"]["tracks"]["video"][0]
            video.update(motion="zoom_in", focus={"x": 0.5, "y": y})

    draft = make_effect_draft(BOUNDS, edit)
    return styled(draft, o0={"look": "1", "style": style, **overlay})


def anchors(plan: FfmpegPlan) -> str:
    return plan.layouts[0].anchor


@pytest.mark.parametrize("style", ["hook_primary", "body", "cta"])
def test_a_look_keeps_off_the_dish_of_its_clip(style: str) -> None:
    none = anchors(build(with_focus(None, style)))
    assert anchors(build(with_focus(0.80, style))) == "top"  # dish low: text high
    assert anchors(build(with_focus(0.15, style))) == "bottom"  # dish high: text low
    assert anchors(build(with_focus(0.5, style))) == none  # in the middle: where it was


def test_a_scene_dish_centre_beats_the_clips_focus_and_the_flag_is_needed() -> None:
    draft = with_focus(0.8)
    assets = RenderAssets(
        clips={s: ClipAsset(SOURCE, True) for s in BOUNDS},
        font=FONT,
        dish_focus={"scene-1": (0.5, 0.1)},
    )
    assert anchors(build(draft, assets)) == "bottom"
    off = build(with_focus(0.15), render_text_looks=False)  # the flag off: no look, no dish rule
    assert (
        off.filter_graph == build(with_focus(0.15, look=None), render_text_looks=False).filter_graph
    )


def test_a_position_a_placement_or_plain_text_is_never_moved() -> None:
    assert anchors(build(with_focus(0.15, position="top"))) == "top"  # it was chosen
    placed = build(with_focus(0.15, placement=Placement(x=0.5, y=0.3)))
    assert placed.layouts[0].top < 960
    plain_text = with_focus(0.15)
    plain_text = styled(plain_text, o0={"look": None})  # no look: not the dish rule's business
    assert place_by_dish(plain_text.timeline, {}) == {}


def test_the_dish_rule_only_reads_a_clip_shown_alone() -> None:
    draft = with_focus(0.8)
    clip = draft.timeline.tracks.video[0].model_copy(update={"layout": "split2"})
    draft.timeline.tracks.video[0] = clip
    assert place_by_dish(draft.timeline, {"scene-1": (0.5, 0.9)}) == {}


def test_dish_points_and_sides() -> None:
    assert dish_point({"dish_center": [0.4, 0.7]}) == (0.4, 0.7)
    assert dish_point({"dish_center": [0.4]}) is None and dish_point({}) is None
    assert dish_point({"dish_center": [1.4, 0.7]}) is None and dish_point(None) is None
    assert dish_point({"dish_center": [True, 0.7]}) is None
    assert side_for(None) is None and side_for(0.5) is None
    assert side_for(0.55) == "top" and side_for(0.45) == "bottom"
