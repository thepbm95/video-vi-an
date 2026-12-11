"""One rulebook for 3D sites (K2fix-2e): the renderer and the 3D suggestions decide alike.

A 3D transition the suggestions offer must be drawn by the render ("threejs_skipped" never follows
a Dùng), and every reason the render can leave a site out for is listed in
`rendering/threejs/feasibility.py` (`RENDERER_SKIPS`) and says whether the suggestions can know
it."""

import itertools
from dataclasses import replace
from typing import Any

from tests.fakes.claude import FakeClaudeClient
from tests.unit.rendering.test_filtergraph import draft_and_assets
from tests.unit.rendering.test_threejs_graph import builder

from vian_studio.planning.schemas import TimelineDraft
from vian_studio.planning.suggest_3d import (
    EFFECTS,
    Footage,
    PlanAssets,
    PlanClip,
    SceneFacts,
    refusal,
    site_plan,
    suggest_3d,
)
from vian_studio.rendering.filtergraph import RenderAssets, plan_threejs_sites, text_windows_of
from vian_studio.rendering.subtitles import ApproxMeasure, TextLayouter
from vian_studio.rendering.threejs.feasibility import (
    COLOUR,
    LOGO_TEXT,
    NO_ROOM,
    RENDERER_SKIP_CODES,
    RENDERER_SKIPS,
    STEAM_CAMERA,
    custom_room,
    planned_overlap_ms,
    skip,
)
from vian_studio.rendering.threejs.graph import (
    TRANSITION_TIMING,
    TRANSITIONS_3D,
    SceneCues,
)

FPS = 30
DISSOLVE = 300
FIRE = {"fire_center": [0.5, 0.5], "boxes": []}


def with_clips(
    draft: TimelineDraft, durations: tuple[int, ...], **marks: dict[int, str]
) -> TimelineDraft:
    """The draft with its first clips as long as `durations` and the 3D fields of `marks`."""
    changed = draft.model_copy(deep=True)
    clips = changed.timeline.tracks.video
    for index, duration in enumerate(durations):
        clips[index] = clips[index].model_copy(
            update={"source_out_ms": clips[index].source_in_ms + duration}
        )
    for name, values in marks.items():
        for index, value in values.items():
            clips[index] = clips[index].model_copy(update={name: value})
    return changed


def stored(draft: TimelineDraft) -> list[dict[str, Any]]:
    return [c.model_dump(mode="json") for c in draft.timeline.tracks.video]


def regions_of(assets: RenderAssets, draft: TimelineDraft) -> dict[str, SceneFacts]:
    return {
        c.scene_id: SceneFacts(start_ms=c.source_in_ms, regions=FIRE)
        for c in draft.timeline.tracks.video
    }


DURATIONS = (900, 1267, 1500, 2000, 2600, 4000)


def test_what_the_suggestions_offer_the_render_draws() -> None:
    """A grid of clip lengths x existing 3D transitions x every effect x every clip: whatever
    `refusal` lets through, `threejs_sites` draws, with no warning, and every 3D effect already
    on the video is still drawn."""
    base, assets = draft_and_assets()
    render = builder(render_threejs=True)
    offered = refused = 0
    for durations in itertools.product(DURATIONS, repeat=3):
        for existing in ({}, {0: "ink-bleed"}, {1: "shatter"}):
            draft = with_clips(base, durations, transition_3d=existing)
            clips = stored(draft)
            facts = regions_of(assets, draft)
            cues = {c.scene_id: SceneCues(fire=True) for c in draft.timeline.tracks.video}
            for effect in EFFECTS:
                for index in range(3):
                    why = refusal(effect, index, clips, facts, fps=FPS, dissolve_ms=DISSOLVE)
                    if why is not None:
                        refused += 1
                        continue
                    offered += 1
                    field = "transition_3d" if effect in TRANSITIONS_3D else "overlay_3d"
                    marked = with_clips(draft, durations, **{field: {index: effect}})
                    full = RenderAssets(**{**assets.__dict__, "scene_cues": cues})
                    sites, warnings = render.threejs_sites(marked, full, FPS)
                    base_sites, base_warnings = render.threejs_sites(draft, full, FPS)
                    drawn = {(s.clip, s.effect) for s in sites}
                    # the proposal is drawn, nothing is pushed out, nothing new is warned about
                    # (an effect that was already left out for want of room stays so)
                    assert (index, effect) in drawn, (durations, existing, effect, index)
                    assert {(s.clip, s.effect) for s in base_sites} <= drawn
                    left_out = {w.split(": ")[1] for w in warnings}  # "clip 1 shatter"
                    assert left_out == {w.split(": ")[1] for w in base_warnings}, (
                        durations, existing, effect, index
                    )  # fmt: skip
    assert offered > 200 and refused > 200  # the grid is neither all yes nor all no


def test_the_suggestions_and_the_render_share_the_room_of_a_transition() -> None:
    """The render's own room check, run through the shared function, agrees with its warning."""
    for effect in TRANSITIONS_3D:
        timing = TRANSITION_TIMING[effect]
        for a_ms, b_ms in itertools.product(DURATIONS, repeat=2):
            planned = planned_overlap_ms(timing.overlap_ms, a_ms, b_ms)
            room = custom_room(
                planned, None, lead_ms=timing.lead_ms, settle_ms=timing.settle_ms,
                min_overlap_ms=timing.min_overlap_ms, a_ms=a_ms, b_ms=b_ms, head=0, fps=FPS,
            )  # fmt: skip
            clips = [
                {
                    "scene_id": "s0",
                    "source_in_ms": 0,
                    "source_out_ms": a_ms,
                    "transition_out": "cut",
                },
                {
                    "scene_id": "s1",
                    "source_in_ms": 0,
                    "source_out_ms": b_ms,
                    "transition_out": "cut",
                },
                {
                    "scene_id": "s2",
                    "source_in_ms": 0,
                    "source_out_ms": 4000,
                    "transition_out": "cut",
                },
            ]
            offered = refusal(effect, 0, clips, {}) is None
            assert offered == (room.reason is None), (effect, a_ms, b_ms, room)


# ------------------------------------------------------------------ every skip of the render
def plan_clip(scene: str, ms: int, **fields: Any) -> PlanClip:
    base: dict[str, Any] = {
        "scene_id": scene, "source_in_ms": 0, "duration_ms": ms, "transition_out": "cut",
        "layout": "single", "transition_3d": None, "overlay_3d": None, "steam_open_ms": None,
    }  # fmt: skip
    return PlanClip(**{**base, **fields})


def codes(clips: list[PlanClip], assets: PlanAssets, logo_clear: Any = None) -> set[str]:
    assets = replace(assets, clips={c.scene_id: Footage(None) for c in clips})
    plan = plan_threejs_sites(clips, assets, FPS, DISSOLVE, logo_clear)
    return {item.why.code for item in plan.skipped}


def test_every_reason_the_render_has_is_listed_and_provoked() -> None:
    """A scenario for each rule of `RENDERER_SKIPS`: the render skips for that code (and a code
    outside the list cannot be made at all); the rules the suggestions know are refused by them
    on the same clips."""
    long = [plan_clip(f"s{i}", 4000) for i in range(3)]
    marked = lambda i, **f: [  # noqa: E731
        c if n != i else plan_clip(c.scene_id, c.duration_ms, **f) for n, c in enumerate(long)
    ]
    scenarios: dict[str, set[str]] = {
        "layout": codes(marked(0, transition_3d="curl") + [], PlanAssets())
        | codes(
            [plan_clip("s0", 4000, transition_3d="curl"), plan_clip("s1", 4000, layout="split2")],
            PlanAssets(),
        ),
        "swirl_text": codes(
            marked(0, transition_3d="swirl"), PlanAssets(ocr_scenes=frozenset({"s1"}))
        ),
        "no_room": codes([plan_clip("s0", 1267, transition_3d="swirl"), long[1]], PlanAssets()),
        "colour": codes(marked(0, transition_3d="curl"), PlanAssets(color_off={"s0": "not BT.709"}))
        | codes(marked(0, overlay_3d="logo3d"), PlanAssets(color_off={"s0": "not BT.709"})),
        "steam_lid": codes(
            marked(0, overlay_3d="steam3"),
            PlanAssets(
                lid_time_scenes=frozenset({"s0"}), scene_cues={"s0": SceneCues(steam_at=(0.5, 0.5))}
            ),
        ),
        "steam_camera": codes(
            marked(0, overlay_3d="steam3"),
            PlanAssets(steam_motion={0: 99.0}, scene_cues={"s0": SceneCues(steam_at=(0.5, 0.5))}),
        ),
        "steam_after_lid": codes(
            marked(0, overlay_3d="steam3", steam_open_ms=3900),
            PlanAssets(scene_cues={"s0": SceneCues(steam_at=(0.5, 0.5))}),
        ),
        "overlay_window": codes(marked(0, overlay_3d="sparks2"), PlanAssets()),
        "logo_text": codes(
            marked(0, overlay_3d="logo3d"), PlanAssets(), lambda site: "text everywhere"
        ),
    }
    assert set(scenarios) == RENDERER_SKIP_CODES == {rule.code for rule in RENDERER_SKIPS}
    for code, found in scenarios.items():
        assert code in found, code


def test_a_code_outside_the_list_cannot_be_made() -> None:
    try:
        skip("something_new", "a new way to leave a site out")
    except AssertionError:
        return
    raise AssertionError("an unlisted rule was accepted")


def test_the_rules_only_a_render_can_know_are_the_ones_listed_as_such() -> None:
    render_only = {rule.code for rule in RENDERER_SKIPS if rule.known == "render"}
    assert render_only == {COLOUR, STEAM_CAMERA, LOGO_TEXT}
    assert NO_ROOM not in render_only
    assert all(rule.sites in ("transition", "overlay") and rule.note for rule in RENDERER_SKIPS)


def test_the_suggestions_refuse_what_the_render_skips_when_they_can_know_it() -> None:
    def video(*durations: int, **per: dict[str, Any]) -> list[dict[str, Any]]:
        return [
            {
                "scene_id": f"scene-{i}", "source_in_ms": 0, "source_out_ms": d,
                "transition_out": "cut", **per.get(f"c{i}", {}),
            }
            for i, d in enumerate(durations)
        ]  # fmt: skip

    clips = video(4000, 4000, 4000, 4000)
    assert (
        refusal("curl", 1, video(4000, 4000, 4000, c2={"layout": "split2"}), {}) is not None
    )  # layout
    texty = {"scene-1": SceneFacts(has_text=True)}
    assert refusal("swirl", 0, clips, texty) is not None  # swirl_text
    assert refusal("swirl", 0, video(1267, 4000, 4000), {}) is not None  # no_room
    pot = {
        "scene-0": SceneFacts(
            regions={
                "boxes": [
                    {"label": "pot", "box": [0.2, 0.4, 0.8, 0.9], "score": 0.9, "steam_ok": False}
                ]
            },
            needs_lid_time=True,
        )
    }
    assert refusal("steam3", 0, clips, pot) is not None  # steam_lid
    late = video(4000, 4000, 4000, c0={"steam_open_ms": 3900})
    assert refusal("steam3", 0, late, pot) is not None  # steam_after_lid
    assert refusal("sparks2", 0, clips, {}) is not None  # overlay_window (no fire)
    plan = site_plan(clips, {})
    assert plan.sites == [] and plan.skipped == []


# ------------------------------------------------------------------ both ends of the live bug
def test_the_633_ms_case_is_not_proposed_and_the_render_leaves_it_out() -> None:
    """One fixture, both ends: the AI answers with the swirl that used to be proposed (clip 0 is
    1267 ms, so the overlap is 633 ms of the 700 a swirl needs); the suggestions drop it, and the
    render, given the very same swirl, warns `threejs_skipped` with the room it lacks."""
    base, assets = draft_and_assets()
    draft = with_clips(base, (1267, 4000, 4000))
    clips = stored(draft)
    answer = {
        "suggestions": [{"clip_index": 0, "effect": "swirl", "reason": "Xoáy sang món chính."}]
    }
    fake = FakeClaudeClient(answer)  # clip 0 can still take a shatter, so the AI is asked
    assert suggest_3d(fake, clips, {}, fps=FPS, dissolve_ms=DISSOLVE) == []
    assert len(fake.requests) == 1
    assert '"swirl"' not in fake.requests[0].prompt.split('"can"')[1].split("]")[0]
    marked = with_clips(draft, (1267, 4000, 4000), transition_3d={0: "swirl"})
    sites, warnings = builder(render_threejs=True).threejs_sites(marked, assets, FPS)
    assert sites == []
    assert len(warnings) == 1 and warnings[0].startswith("threejs_skipped: clip 0 swirl: no room")
    assert "633 ms of overlap left, it needs 700" in warnings[0]


def test_an_anchor_the_9_16_crop_cuts_off_is_judged_on_the_shape_of_the_picture() -> None:
    """A bowl on the far left of a 16:9 source is cut away by the render's crop: with the shape of
    the picture known no steam is proposed there; unknown, it is taken as 9:16 as before."""
    left_bowl = {
        "boxes": [{"label": "bowl", "box": [0.02, 0.4, 0.18, 0.9], "score": 0.9, "steam_ok": True}]
    }
    clips = [
        {
            "scene_id": f"scene-{i}",
            "source_in_ms": 0,
            "source_out_ms": 4000,
            "transition_out": "cut",
        }
        for i in range(4)
    ]
    wide = {"scene-1": SceneFacts(regions=left_bowl, frame=(1920, 1080))}
    tall = {"scene-1": SceneFacts(regions=left_bowl, frame=(1080, 1920))}
    unknown = {"scene-1": SceneFacts(regions=left_bowl)}
    assert refusal("steam3", 1, clips, wide) is not None
    assert refusal("steam3", 1, clips, tall) is None
    assert refusal("steam3", 1, clips, unknown) is None


def test_a_logo_is_placed_among_the_texts_as_the_render_places_it() -> None:
    """With the boxes the render draws the texts in, a logo is offered exactly where the render
    keeps it (a height clear of the text on screen); without them it is left to the render."""
    base, assets = draft_and_assets()
    timeline = base.timeline
    clips = stored(base)
    windows = text_windows_of(
        timeline.tracks.text,
        timeline.font_pack,
        sum(c.duration_ms for c in timeline.tracks.video),
        TextLayouter(ApproxMeasure()),
        False,
    )
    render = builder(render_threejs=True)
    decided: set[bool] = set()
    for index in range(len(clips)):
        marked = with_clips(base, (), overlay_3d={index: "logo3d"})
        _, warnings = render.threejs_sites(marked, assets, FPS)
        drawn = warnings == []
        offered = refusal("logo3d", index, clips, {}, text_windows=windows) is None
        assert offered == drawn, (index, warnings)
        decided.add(drawn)
    assert decided == {True, False}  # some clips take a logo, some do not
    # every height taken: refused with the boxes, left to the render without them
    blocked = [
        (0, 10**9, windows[0][2].__class__(**{**windows[0][2].__dict__, "top": 0, "height": 1920}))
    ]
    assert refusal("logo3d", 3, clips, {}, text_windows=blocked) is not None
    assert refusal("logo3d", 3, clips, {}) is None
