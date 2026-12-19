"""3D (Three.js) layers in the filter graph (task J2, rendering/threejs/graph.py).

What must hold: with `render_threejs` off (or with nothing rendered) a timeline carrying the new
code-only fields builds exactly the graph it builds without them, and the stored timeline JSON
does not change either; with it on, a rendered 3D transition takes the window of a custom
transition (same length, same planned starts, same sound crossfade) and reads its file through
SAFE_INPUT_ARGS, an overlay lands on its clip's own stream, and a site without room (or without
the fire / steam its scene must show) is left out with a `threejs_skipped` warning."""

import hashlib
import json
from dataclasses import replace
from pathlib import Path

import pytest
from tests.unit.rendering.test_filtergraph import build as build_plan
from tests.unit.rendering.test_filtergraph import draft_and_assets

from vian_studio.config import Settings
from vian_studio.media.ffmpeg import SAFE_INPUT_ARGS
from vian_studio.planning.schemas import TimelineDraft, VideoClip, json_schema_for
from vian_studio.rendering.filtergraph import (
    THREEJS_TRANSITIONS,
    FilterGraphBuilder,
    RenderAssets,
)
from vian_studio.rendering.subtitles import ApproxMeasure, TextLayouter
from vian_studio.rendering.threejs.effects import APPROVED_EFFECTS
from vian_studio.rendering.threejs.graph import (
    OVERLAYS_3D,
    STEAM3_LOOK,
    SWIRL_OVER,
    TRANSITIONS_3D,
    SceneCues,
    Site,
    ThreeJsLayer,
    cover_point,
    logo_height,
    overlay_chains,
    page_params,
    scene_cues,
)

FPS = 30
LAYER = Path("C:/work dir/3d/layer.mp4")


def builder(**overrides: object) -> FilterGraphBuilder:
    settings = Settings(_env_file=None, render_fps=FPS, render_steam=True)  # type: ignore[call-arg]
    return FilterGraphBuilder(settings.model_copy(update=overrides), TextLayouter(ApproxMeasure()))


def with_3d(draft: TimelineDraft, **fields: dict[str, str]) -> TimelineDraft:
    """`fields`: field name -> {clip index (as str): value}, set after validation as code does."""
    changed = draft.model_copy(deep=True)
    clips = changed.timeline.tracks.video
    for name, values in fields.items():
        for index, value in values.items():
            clips[int(index)] = clips[int(index)].model_copy(update={name: value})
    return changed


def layers_for(sites: list[Site]) -> tuple[ThreeJsLayer, ...]:
    return tuple(
        ThreeJsLayer(s, LAYER.with_name(f"{s.kind}-{s.clip}{APPROVED_EFFECTS[s.effect].suffix}"))
        for s in sites
    )


def digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


# ------------------------------------------------------------------ the fields
def test_the_fields_match_the_approved_effects_and_are_code_only() -> None:
    assert set(TRANSITIONS_3D) | set(OVERLAYS_3D) == set(APPROVED_EFFECTS)
    assert set(THREEJS_TRANSITIONS) == set(TRANSITIONS_3D)
    props = json_schema_for(VideoClip)["properties"]
    assert "transition_3d" not in props and "overlay_3d" not in props  # never asked of the LLM


def test_a_timeline_without_3d_dumps_exactly_as_before() -> None:
    draft, _ = draft_and_assets()
    dumped = draft.timeline.model_dump(mode="json")
    assert all(
        "transition_3d" not in clip and "overlay_3d" not in clip
        for clip in dumped["tracks"]["video"]
    )
    marked = with_3d(draft, transition_3d={"2": "swirl"}, overlay_3d={"4": "logo3d"})
    video = marked.timeline.model_dump(mode="json")["tracks"]["video"]
    assert video[2]["transition_3d"] == "swirl" and video[4]["overlay_3d"] == "logo3d"
    assert "overlay_3d" not in video[2] and "transition_3d" not in video[4]


# ------------------------------------------------------------------ off: the graph never changes
@pytest.mark.parametrize("flag", [False, True])
def test_without_rendered_layers_the_graph_is_the_one_without_3d(flag: bool) -> None:
    draft, assets = draft_and_assets()
    marked = with_3d(
        draft,
        transition_3d={"2": "swirl", "4": "shatter"},
        overlay_3d={"1": "logo3d", "5": "sparks2"},
    )
    plain = build_plan(builder(), draft, assets)
    fake = layers_for([Site("transition", "swirl", 2, 146, 44, 4, 36, 4)])
    # flag off: even rendered layers are never read; flag on: no layer, nothing changes
    plan = build_plan(
        builder(render_threejs=flag),
        marked,
        RenderAssets(
            **{
                **assets.__dict__,
                "threejs": () if flag else fake,
            }
        ),
    )
    assert digest(plan.filter_graph) == digest(plain.filter_graph)
    assert plan.argv == plain.argv and plan.warnings == plain.warnings


def test_flag_off_plans_no_site_and_no_tap() -> None:
    draft, assets = draft_and_assets()
    marked = with_3d(draft, transition_3d={"2": "swirl"}, overlay_3d={"4": "logo3d"})
    assert builder().threejs_sites(marked, assets, FPS) == ([], [])
    assert builder().threejs_taps(marked, assets) == ([], [])


# ------------------------------------------------------------------ on: sites
def test_sites_fit_the_clips_windows() -> None:
    draft, assets = draft_and_assets()  # clips 2000/4000/5000/5000/4000/5000/3000 ms, cuts
    marked = with_3d(
        draft, transition_3d={"2": "swirl"}, overlay_3d={"3": "carousel", "4": "logo3d"}
    )
    sites, warnings = builder(render_threejs=True).threejs_sites(marked, assets, FPS)
    assert warnings == []
    swirl, carousel, logo = sites
    # 1200 ms overlap (36 frames), 133 ms lead/settle (4); B (clip 3) starts at frame 150 of A
    assert swirl == Site("transition", "swirl", 2, 146, 44, 4, 36, 4)
    # clip 3: its first 40 frames are under the transition; the carousel starts there (96)
    assert carousel == Site("overlay", "carousel", 3, 40, 96)
    # clip 4 (4000 ms, a cut out): the logo ends with the clip
    # clip 4 (4000 ms, a cut out): the logo ends with the clip, in the upper third (no text there)
    assert logo == Site("overlay", "logo3d", 4, 120 - 84, 84, y=360)


def test_the_logo_keeps_off_the_text_burned_into_its_clip() -> None:
    draft, assets = draft_and_assets()
    marked = with_3d(draft, overlay_3d={"4": "logo3d"})
    cues = {"scene-5": SceneCues(text_rows=((560, 720),))}  # the clip's own caption, up top
    sites, _ = builder(render_threejs=True).threejs_sites(
        marked, replace(assets, scene_cues=cues), FPS
    )
    assert [site.y for site in sites] == [620]  # the band above the caption


def test_the_logo_stands_where_no_text_on_screen_meets_it() -> None:
    assert logo_height([]) == 360  # the approved height: the upper third
    assert logo_height([(520.0, 700.0)]) == 620  # a caption there: the band above it
    assert logo_height([(300.0, 700.0)]) == -280  # a tall caption: low
    assert logo_height([(300.0, 700.0), (1150.0, 1250.0)]) == 0  # all taken but the middle
    assert logo_height([(0.0, 1920.0)]) is None
    for y in (360, 620, -280, 0):  # every height keeps the logo inside the safe zone
        assert 200 <= 960 - y - 120 and 960 - y + 120 <= 1920 - 480
    up = Site("overlay", "logo3d", 4, 36, 84, y=360)
    assert page_params(up, FPS, None) == {"aDir": "/work/a", "aCount": 84, "push": 0, "y": 360}
    # away from the top: no top shade, narrower (Neon J2)
    low = Site("overlay", "logo3d", 4, 36, 84, y=-280)
    assert page_params(low, FPS, None) == {
        "aDir": "/work/a", "aCount": 84, "push": 0, "y": -280, "shade": 0, "width": 560,
    }  # fmt: skip


def test_a_site_without_room_is_left_out_with_a_warning() -> None:
    draft, assets = draft_and_assets()
    marked = with_3d(
        draft,
        transition_3d={"0": "shatter", "6": "curl"},
        overlay_3d={"0": "logo3d", "6": "carousel"},  # 60 frames; 90 frames
    )
    clips = dict(assets.clips)  # clip 0's scene has 200 ms left after it: under shatter's 360
    clips["scene-1"] = replace(clips["scene-1"], readable_until_ms=12_200)
    sites, warnings = builder(render_threejs=True).threejs_sites(
        marked, replace(assets, clips=clips), FPS
    )
    assert sites == []  # the last clip's transition_3d is never drawn
    assert len(warnings) == 3
    assert all(w.startswith("threejs_skipped: clip ") for w in warnings)
    assert "clip 0 shatter: no room" in warnings[0]
    assert "clip 0 logo3d" in warnings[1] and "clip 6 carousel" in warnings[2]


def test_sparks_need_fire_and_steam_needs_a_place_and_the_lid_off() -> None:
    draft, assets = draft_and_assets()
    marked = with_3d(draft, overlay_3d={"4": "sparks2", "5": "steam3", "2": "steam3"})
    cues = {
        "scene-5": SceneCues(fire=True, fire_span_ms=(10_500, 13_000)),
        "scene-6": SceneCues(steam_at=(0.5, 0.6), steam_from_ms=11_000),  # 1 s into the clip
        "scene-3": SceneCues(steam_at=(0.5, 0.6), steam_from_ms=14_600),  # 12 frames before the end
    }
    on = builder(render_threejs=True)
    sites, warnings = on.threejs_sites(
        marked, RenderAssets(**{**assets.__dict__, "scene_cues": cues}), FPS
    )
    assert sites == [
        Site("overlay", "sparks2", 4, 0, 120),
        Site("overlay", "steam3", 5, 30, 120),
    ]
    assert warnings == [
        "threejs_skipped: clip 2 steam3: the clip has 12 frames for it, it needs 30; "
        "drawn without it"
    ]
    none, why = on.threejs_sites(marked, assets, FPS)
    assert none == [] and len(why) == 3
    assert "no fire was found" in why[1] and "steam_ok" in why[0]


def test_steam3_of_an_old_draft_is_left_out_while_steam_is_off() -> None:
    """Steam is off by default: a stored steam3 is not drawn, with a warning."""
    draft, assets = draft_and_assets()
    marked = with_3d(draft, overlay_3d={"5": "steam3"})
    cue = SceneCues(steam_at=(0.5, 0.6))
    with_cue = RenderAssets(**{**assets.__dict__, "scene_cues": {"scene-6": cue}})
    sites, warnings = builder(render_threejs=True).threejs_sites(marked, with_cue, FPS)
    assert [s.effect for s in sites] == ["steam3"] and warnings == []  # render_steam=True here
    off = builder(render_threejs=True, render_steam=False)
    sites, warnings = off.threejs_sites(marked, with_cue, FPS)
    assert sites == []
    assert len(warnings) == 1 and "steam3" in warnings[0] and "steam is turned off" in warnings[0]


def test_steam3_follows_the_same_lid_rule_as_the_2d_steam() -> None:
    draft, assets = draft_and_assets()
    marked = with_3d(draft, overlay_3d={"5": "steam3"})
    cue = SceneCues(steam_at=(0.5, 0.6))  # a pot the detector could not vouch for, place given
    base = {**assets.__dict__, "scene_cues": {"scene-6": cue}}
    on = builder(render_threejs=True)
    # a pot without a moment: no 3D steam, the code the 2D steam warns with
    waiting = RenderAssets(**{**base, "lid_time_scenes": frozenset({"scene-6"})})
    sites, warnings = on.threejs_sites(marked, waiting, FPS)
    assert sites == []
    assert len(warnings) == 1 and "steam3" in warnings[0] and "steam_needs_lid_time" in warnings[0]
    # with the moment: from then (ms from the start of the clip) to the end of the clip
    given = with_3d(marked, steam_open_ms={"5": 1_500})
    sites, warnings = on.threejs_sites(given, waiting, FPS)
    assert warnings == []
    [site] = sites
    assert site.start == 45 and site.start + site.frames == 150
    # a moment too close to the end of the clip: nothing left to draw, warned
    late = with_3d(marked, steam_open_ms={"5": 4_900})
    sites, warnings = on.threejs_sites(late, waiting, FPS)
    assert sites == [] and "after the lid comes off" in warnings[0]
    # a scene with no lid rule (a bowl) and no moment: as before
    sites, warnings = on.threejs_sites(marked, RenderAssets(**base), FPS)
    assert warnings == [] and sites[0].start == 0


def test_the_page_gets_the_window_and_timing() -> None:
    swirl = page_params(Site("transition", "swirl", 2, 146, 44, 4, 36, 4), FPS, None)
    assert swirl == {
        "aDir": "/work/a", "aCount": 40, "bDir": "/work/b", "bCount": 40, "bOffset": 4,
        "t0": 4, "t1": 40, "over": dict(SWIRL_OVER),
    }  # fmt: skip
    shatter = page_params(Site("transition", "shatter", 0, 0, 76, 4, 18, 54), FPS, None)
    assert shatter["tImpact"] == 8 and shatter["bCount"] == 72
    particles = page_params(Site("transition", "particles", 0, 0, 49, 4, 36, 9), FPS, None)
    assert particles["t"][0] == 4 and particles["t"][-1] == 4 + 32  # the sweep's 32 frames (K4-3d)
    steam = page_params(Site("overlay", "steam3", 5, 30, 120), FPS, SceneCues(steam_at=(0.3, 0.6)))
    assert steam == {"motion": "/work/motion.json", "ex": -0.2, "ey": 0.6, **STEAM3_LOOK}


# ------------------------------------------------------------------ on: taps
def test_taps_cut_the_frames_from_the_clips_own_chains() -> None:
    draft, assets = draft_and_assets()
    marked = with_3d(draft, transition_3d={"2": "swirl"}, overlay_3d={"4": "logo3d"})
    on = builder(render_threejs=True)
    taps, warnings = on.threejs_taps(marked, assets, ffmpeg="ffmpeg")
    assert warnings == [] and [t.site.kind for t in taps] == ["transition", "overlay"]
    swirl, logo = taps
    argv = swirl.argv
    assert argv.count("-i") == 2 and swirl.dirs == ("a", "b")
    first = argv.index("-i")
    assert argv[first - 8 : first - 4] == SAFE_INPUT_ARGS
    graph = argv[argv.index("-filter_complex") + 1]
    assert "trim=start_frame=146:end_frame=186" in graph  # A: lead + overlap from the cut
    assert "fps=30,tpad=stop=40:stop_mode=clone,trim=start_frame=0:end_frame=40" in graph  # B
    assert "format=yuvj420p" in graph and argv[-1] == "b/f%04d.jpg"
    # the clip chain is the render's own (same crop/trim), only its input number differs
    plan = build_plan(
        on,
        marked,
        RenderAssets(**{**assets.__dict__, "threejs": layers_for([t.site for t in taps])}),
    )
    render_chain = next(c for c in plan.filter_graph.split(";") if c.startswith("[2:v:0]"))
    assert render_chain.replace("[2:v:0]", "[0:v:0]").rsplit("[", 1)[0] in graph
    assert (
        logo.dirs == ("a",)
        and "trim=start_frame=36:end_frame=120" in logo.argv[logo.argv.index("-filter_complex") + 1]
    )


def test_carousel_cards_come_from_the_videos_own_clips() -> None:
    draft, assets = draft_and_assets()
    marked = with_3d(draft, overlay_3d={"3": "carousel"})
    (tap,), _ = builder(render_threejs=True).threejs_taps(marked, assets)
    assert tap.dirs == ("cards",)
    names = [part for part in tap.argv if part.startswith("cards/")]
    assert names == [f"cards/card{n}.jpg" for n in (1, 2, 3, 4)]
    assert tap.argv.count("-i") == 4
    graph = tap.argv[tap.argv.index("-filter_complex") + 1]
    # cards 1-3: the middle of clips 0, 1, 2 (other scenes); card 4: clip 3 after the carousel
    for frame in (30, 60, 75, 96):
        assert f"trim=start_frame={frame}:end_frame={frame + 1}" in graph


# ------------------------------------------------------------------ on: the render graph
def test_a_rendered_transition_replaces_the_custom_window_and_keeps_every_time() -> None:
    draft, assets = draft_and_assets()
    marked = with_3d(draft, transition_3d={"2": "swirl"})
    on = builder(render_threejs=True)
    sites, _ = on.threejs_sites(marked, assets, FPS)
    plan = build_plan(on, marked, RenderAssets(**{**assets.__dict__, "threejs": layers_for(sites)}))
    dissolve = draft.model_copy(deep=True)
    clip = dissolve.timeline.tracks.video[2]
    dissolve.timeline.tracks.video[2] = clip.model_copy(update={"transition_out": "dissolve"})
    xfade = build_plan(builder(render_dissolve_ms=1200), dissolve, assets)
    assert plan.expected_duration_ms == xfade.expected_duration_ms
    assert plan.time_points == xfade.time_points
    graph = plan.filter_graph
    layer = plan.argv.index(str(LAYER.with_name("transition-2.mp4")))
    assert plan.argv[layer - 5 : layer - 1] == SAFE_INPUT_ARGS
    source = plan.argv[: layer + 1].count("-i") - 1
    assert f"[{source}:v:0]setpts=PTS-STARTPTS,fps=30" in graph
    assert "trim=end_frame=44,setpts=N/(30*TB)[tt3_t]" in graph
    assert "trim=end_frame=326,setpts=PTS-STARTPTS[tt3_pre]" in graph  # frame 330 - lead 4
    assert "[v3]fps=30,trim=start_frame=40,setpts=PTS-STARTPTS[tt3_post]" in graph
    assert "acrossfade=d=1.200" in graph and "xfade" not in graph
    assert plan.warnings == ()


@pytest.mark.parametrize(
    ("effect", "mode", "start", "frames"),
    [
        ("logo3d", "opaque", 36, 84),
        ("carousel", "opaque", 20, 96),
        ("sparks2", "screen", 0, 120),
        ("steam3", "alpha", 30, 90),
    ],
)
def test_an_overlay_lands_on_its_clips_own_stream(
    effect: str, mode: str, start: int, frames: int
) -> None:
    """The layer starts at its frame of the clip's stream, the clip passes through after it, and
    the stream keeps its own length (the layer never decides it)."""
    site = Site("overlay", effect, 4, start, frames)
    text = ";".join(overlay_chains(site, mode, 9, "td4_v", "v4", FPS, (1080, 1920)))
    assert text.endswith("[v4]") and "[9:v:0]setpts=PTS-STARTPTS,fps=30" in text
    assert f"trim=end_frame={frames}," in text and f"tpad=start={start}:start_mode=add" in text
    assert "concat" not in text and "shortest" not in text
    if mode == "screen":
        assert "[td4_m][td4_l]blend=all_mode=screen:eof_action=pass" in text
    else:
        assert "[td4_v][td4_l]overlay=0:0:format=auto:eof_action=pass" in text
        assert ("format=yuva420p" in text) is (mode == "opaque")
        # the logo dissolves back into the clip over its last 300 ms (9 frames)
        fades = "fade=t=out:st=2.500:d=0.300:alpha=1" in text
        assert fades is (effect == "logo3d")


def test_the_overlay_is_drawn_before_the_join_in_the_render() -> None:
    draft, assets = draft_and_assets()
    marked = with_3d(draft, overlay_3d={"4": "logo3d"})
    on = builder(render_threejs=True)
    sites, _ = on.threejs_sites(marked, assets, FPS)
    plan = build_plan(on, marked, RenderAssets(**{**assets.__dict__, "threejs": layers_for(sites)}))
    graph = plan.filter_graph
    assert "tpad=start=36:start_mode=add:color=black@0[td4_l]" in graph
    assert "[td4_v][td4_l]overlay=0:0:format=auto:eof_action=pass,format=yuv420p[v4]" in graph
    assert graph.index("[v4]") < graph.index("concat=n=7")
    assert plan.expected_duration_ms == draft.timeline.duration_ms


def test_a_layer_whose_window_changed_is_left_out() -> None:
    draft, assets = draft_and_assets()
    marked = with_3d(draft, transition_3d={"2": "swirl"})
    stale = layers_for([Site("transition", "swirl", 2, 140, 50, 4, 42, 4)])
    plan = build_plan(
        builder(render_threejs=True), marked, RenderAssets(**{**assets.__dict__, "threejs": stale})
    )
    assert "tt3_" not in plan.filter_graph
    assert plan.warnings == ("threejs_skipped: clip 2 swirl: its window changed; drawn without it",)


# ------------------------------------------------------------------ regions -> cues
def test_cover_point_follows_the_centre_crop() -> None:
    assert cover_point(0.5, 0.5, 1920, 1080) == (0.5, 0.5)
    x, y = cover_point(0.6, 0.2, 1920, 1080) or (0, 0)
    assert y == 0.2 and round(x, 4) == round((0.6 - (1 - 0.31640625) / 2) / 0.31640625, 4)
    assert cover_point(0.05, 0.5, 1920, 1080) is None  # cut off by the crop
    assert cover_point(0.3, 0.4, 1080, 1920) == (0.3, 0.4)


def test_scene_cues_come_only_from_what_the_regions_measured() -> None:
    bowl = {"label": "bowl", "box": [0.2, 0.4, 0.6, 0.8], "score": 0.7, "steam_ok": True}
    pot = {"label": "pot", "box": [0.1, 0.3, 0.9, 0.9], "score": 0.9, "steam_ok": True}
    closed = {**pot, "steam_ok": False}
    regions = {
        "version": "r1c",
        "keyframe": "k.jpg",
        "boxes": [bowl, closed],
        "fire_center": [0.5, 0.7],
        "fire_span_ms": [200, 900],
    }
    cues = scene_cues(regions, 1080, 1920, 5000)
    assert cues == SceneCues(True, (5200, 5900), (0.4, 0.5), None)
    with_lid = scene_cues({**regions, "boxes": [bowl, pot], "lid_open_ms": 1500}, 1080, 1920, 5000)
    assert (
        with_lid is not None and with_lid.steam_from_ms == 6500 and with_lid.steam_at == (0.5, 0.45)
    )
    no_lid_seen = scene_cues({"version": "x", "keyframe": "k", "boxes": [pot]}, 1080, 1920, 0)
    assert no_lid_seen is None  # a pot whose lid was never seen coming off: no steam
    assert scene_cues(None, 1080, 1920, 0) is None
    # a person gave the moment the lid comes off: a pot the detector could not vouch for may steam
    # from then, never from the detector's moment
    given = scene_cues(
        {**regions, "boxes": [closed], "lid_open_ms": 900}, 1080, 1920, 0, lid_given=True
    )
    assert given is not None and given.steam_at == (0.5, 0.45) and given.steam_from_ms is None
    assert scene_cues({**regions, "boxes": [closed]}, 1080, 1920, 0) == SceneCues(
        True, (200, 900), None, None
    )
    assert json.dumps(regions)  # stays plain data
