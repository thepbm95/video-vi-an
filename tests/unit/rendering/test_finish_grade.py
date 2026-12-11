"""Finish grade (flag `render_finish_grade`, off by default): every picture cell of every clip ends
in one fixed YUV chain (sharper, glossier, warmer, white kept off the clip level) and nothing else
moves. With the flag off the graph is exactly what it was; with it on the polaroid backdrop and
whatever is drawn after the join (text, numeral, sticker, end card) are left alone."""

from pathlib import Path
from typing import Any

import pytest
from tests.helpers.timelines import make_effect_draft
from tests.unit.rendering.test_collage_layouts import (
    BOUNDS,
    FONT,
    IDS,
    LAYOUTER,
    SOURCE,
    TOP3_CLAIMS,
    clip,
    grid4_timeline,
    panel,
    side2_timeline,
    split3_timeline,
)
from tests.unit.rendering.test_looks import CARD, single
from tests.unit.rendering.test_pip_layout import pip_draft
from tests.unit.rendering.test_polaroid_layout import polaroid_draft

from vian_studio.config import Settings
from vian_studio.planning.schemas import TimelineDraft
from vian_studio.rendering.filtergraph import (
    FINISH_SHOULDER,
    ClipAsset,
    FfmpegPlan,
    FilterGraphBuilder,
    RenderAssets,
    RenderQuality,
    finish_grade,
)

ON = Settings(_env_file=None, render_fps=30, render_finish_grade=True)
OFF = Settings(_env_file=None, render_fps=30)


def build(draft: TimelineDraft, settings: Settings = ON, **kwargs: Any) -> FfmpegPlan:
    assets = RenderAssets(clips={s: ClipAsset(SOURCE, True) for s in BOUNDS}, font=FONT, **kwargs)
    return FilterGraphBuilder(settings, LAYOUTER).build(
        draft, assets, quality=RenderQuality.REVIEW, ffmpeg="ffmpeg", output=Path("out.mp4")
    )


def chain(plan: FfmpegPlan, label: str) -> str:
    return next(c for c in plan.filter_graph.split(";") if c.endswith(f"[{label}]"))


def cells(draft: TimelineDraft) -> int:
    """How many picture cells the timeline has: a clip's own scene plus its panels."""
    return sum(1 + len(item.panels) for item in draft.timeline.tracks.video)


def test_the_flag_is_off_by_default() -> None:
    assert Settings(_env_file=None).render_finish_grade is False


def test_the_grade_is_the_yuv_chain_of_the_spike_with_the_highlight_shoulder() -> None:
    grade = finish_grade()
    assert grade.startswith(",unsharp=lx=5:ly=5:la=1.0:cx=3:cy=3:ca=0.0")
    assert "lutyuv=y='clip(" in grade
    assert f"gt((val-11.0*sin(2*PI*(val-16)/219)),{FINISH_SHOULDER})" in grade
    assert "*0.72" in grade  # above the shoulder the slope drops: white does not clip
    assert FINISH_SHOULDER == 176
    assert "u='clip(val-2,16,240)'" in grade
    assert "v='clip(val+2,16,240)'" in grade
    assert grade.endswith(",eq=saturation=1.22,format=yuv420p")
    assert "format=gbrp" not in grade and "curves" not in grade  # YUV only: no RGB round trip


def test_the_grade_has_only_numbers_and_fixed_filter_names() -> None:
    grade = finish_grade()
    assert ";" not in grade and "[" not in grade and "drawtext" not in grade
    assert "'" in grade and grade.count("'") % 2 == 0


@pytest.mark.parametrize(
    "make",
    [
        lambda: single(None),
        lambda: single("warm", motion="zoom_in"),
        split3_timeline,
        grid4_timeline,
        side2_timeline,
        pip_draft,
        polaroid_draft,
    ],
    ids=["single", "motion+look", "split3", "grid4", "side2", "pip", "polaroid"],
)
def test_flag_off_builds_the_graph_of_a_build_that_knows_nothing_of_the_grade(make: Any) -> None:
    plan = build(make(), OFF)
    assert "unsharp" not in plan.filter_graph
    assert "lanczos" not in plan.filter_graph
    assert "lutyuv=y='clip(if(" not in plan.filter_graph
    assert plan.filter_graph == build(make(), Settings(_env_file=None, render_fps=30)).filter_graph


def test_a_single_clip_ends_in_the_grade_once_before_its_label() -> None:
    plan = build(single(None))
    text = chain(plan, "v1")
    assert text.endswith(finish_grade() + "[v1]")
    assert text.count(finish_grade()) == 1
    assert "scale=" in text and ":flags=lanczos" not in text.split("scale=", 1)[0]


def test_the_picture_is_scaled_with_lanczos_only_when_the_grade_is_on() -> None:
    on, off = chain(build(single(None)), "v1"), chain(build(single(None), OFF), "v1")
    assert "force_original_aspect_ratio=increase:flags=lanczos,crop=" in on
    assert "flags=lanczos" not in off


def test_the_grade_comes_after_the_motion_and_the_look() -> None:
    draft = single("warm", motion="zoom_in")
    on, off = chain(build(draft), "v1"), chain(build(draft, OFF), "v1")
    assert on.index(",perspective=") < on.index("saturation=1.22:contrast=1.08")
    assert on.index("colorbalance=rm=0.09") < on.index(",unsharp=")
    assert on.endswith(finish_grade() + "[v1]")
    assert off.endswith("format=yuv420p[v1]") and ",unsharp=" not in off


def test_a_warm_bloom_clip_is_graded_after_the_glow_blend() -> None:
    plan = build(single("warm_bloom"))
    last = chain(plan, "v1")
    assert last.startswith("[wb1g][wb1b]blend=")
    assert last.endswith("format=yuv420p" + finish_grade() + "[v1]")
    assert plan.filter_graph.count(finish_grade()) == cells(single("warm_bloom"))


def test_every_cell_of_a_timeline_is_graded_exactly_once() -> None:
    drafts = [single(None), split3_timeline(), grid4_timeline(), side2_timeline(), pip_draft()]
    for draft in drafts:
        plan = build(draft)
        assert plan.filter_graph.count(finish_grade()) == cells(draft)


def test_split_cells_each_end_in_their_own_grade() -> None:
    plan = build(split3_timeline())
    for label in ("v6p0", "v6p1", "v6p2"):
        assert chain(plan, label).endswith(finish_grade() + f"[{label}]"), label
        assert chain(plan, label).count(finish_grade()) == 1


def test_a_look_still_colours_only_the_own_cell_and_the_grade_follows_it() -> None:
    def edit(raw: dict[str, Any]) -> None:
        clip(raw, 6).update(
            layout="split3",
            look="vivid",
            panels=[panel(raw, 6, IDS[10]), panel(raw, 6, IDS[11])],
        )

    draft = make_effect_draft(BOUNDS, edit, video_format="top3", claims=TOP3_CLAIMS)
    plan = build(draft)
    assert "saturation=1.35" in chain(plan, "v6p0")
    assert chain(plan, "v6p0").endswith(
        "saturation=1.35:contrast=1.1,format=yuv420p" + finish_grade() + "[v6p0]"
    )
    assert "saturation=1.35" not in chain(plan, "v6p1")


def test_grid4_and_side2_grade_every_cell_and_join_them_after() -> None:
    for make, count in ((grid4_timeline, 4), (side2_timeline, 2)):
        draft = make()
        plan = build(draft)
        index = 6 if make is grid4_timeline else 2
        cell_chains = [chain(plan, f"v{index}p{n}") for n in range(count)]
        assert all(c.endswith(finish_grade() + c[c.rindex("[") :]) for c in cell_chains)
        join = next(c for c in plan.filter_graph.split(";") if c.endswith(f"[v{index}]"))
        assert "unsharp" not in join


def test_pip_grades_the_scene_and_the_inset_but_not_its_white_border() -> None:
    plan = build(pip_draft())
    scene, inset = chain(plan, "v2p0"), chain(plan, "v2p1")
    assert scene.endswith(finish_grade() + "[v2p0]")
    assert inset.count(finish_grade()) == 1
    graded, border = inset.split(finish_grade())
    assert border.startswith(",pad=") and border.endswith(":color=white,setsar=1[v2p1]")
    assert "unsharp" not in graded
    overlay = next(c for c in plan.filter_graph.split(";") if c.endswith("[v2]"))
    assert "unsharp" not in overlay


def test_polaroid_cards_are_graded_but_the_blurred_backdrop_is_not() -> None:
    for count in (2, 3):
        plan = build(polaroid_draft(count))
        backdrop = chain(plan, "v2p0")
        assert "unsharp" not in backdrop and "lanczos" not in backdrop
        assert "gblur=" in backdrop
        for number in range(1, count + 1):
            card = chain(plan, f"v2p{number}")
            assert card.count(finish_grade()) == 1
            graded, border = card.split(finish_grade())
            assert border.startswith(",pad=") and border.endswith(
                f":color=white,setsar=1[v2p{number}]"
            )
        # the cards of the polaroid clip are the only graded cells of it
        graded_chains = [c for c in plan.filter_graph.split(";") if finish_grade() in c]
        assert len(graded_chains) == cells(polaroid_draft(count)) - 1


def test_a_polaroid_look_colours_the_backdrop_and_the_backdrop_stays_ungraded() -> None:
    plan = build(polaroid_draft(3, look="warm"))
    backdrop = chain(plan, "v2p0")
    assert "colorbalance=rm=0.09" in backdrop
    assert backdrop.endswith("format=yuv420p[v2p0]")


def card_draft() -> TimelineDraft:
    def edit(raw: dict[str, Any]) -> None:
        raw["timeline"]["end_card"] = True

    return make_effect_draft(BOUNDS, edit, video_format="story")


def after_join(plan: FfmpegPlan) -> str:
    return plan.filter_graph.split("[vjoin]", 1)[1]


def test_text_numeral_and_end_card_are_drawn_after_the_join_and_stay_as_they_were() -> None:
    draft = card_draft()
    on, off = build(draft, ON, end_card=CARD), build(draft, OFF, end_card=CARD)
    assert "drawtext=" in after_join(off) and "[vcard]" in after_join(off)
    assert after_join(on) == after_join(off)
    assert finish_grade() not in after_join(on)
    top3 = split3_timeline()
    assert after_join(build(top3, ON)) == after_join(build(top3, OFF))


def test_the_slots_do_not_change_only_the_grade_and_the_scale_flag_are_added() -> None:
    draft = split3_timeline()
    on, off = build(draft, ON), build(draft, OFF)
    stripped = on.filter_graph.replace(finish_grade(), "").replace(":flags=lanczos", "")
    assert stripped == off.filter_graph
    plain = tuple(a.replace(finish_grade(), "").replace(":flags=lanczos", "") for a in on.argv)
    assert plain == off.argv  # the same command: the graph only differs by the grade
    assert on.expected_duration_ms == off.expected_duration_ms
