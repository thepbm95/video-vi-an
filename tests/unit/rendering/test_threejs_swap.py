"""J2-fix (a)(b)(c): with a 3D transition drawn, the next clip's text waits until the new picture
covers more than half the frame (its end never moves; when what is left is too short to read, it
keeps its start and the render warns); curl and particles are timed like the approved spike;
swirl twists the incoming picture less and shows it sooner (the page defaults stay the spike's)."""

from dataclasses import replace
from pathlib import Path

from tests.unit.rendering.test_filtergraph import build as build_plan
from tests.unit.rendering.test_filtergraph import draft_and_assets
from tests.unit.rendering.test_threejs_graph import builder, layers_for, with_3d

from vian_studio.planning.schemas import TextOverlay, TimelineDraft
from vian_studio.rendering.filtergraph import RenderAssets
from vian_studio.rendering.threejs.graph import (
    SWIRL_OCR,
    TRANSITION_TIMING,
    Site,
    page_params,
    particle_times,
    swap_frame,
)

FPS = 30
TOOLS = Path(__file__).resolve().parents[3] / "tools" / "threejs"


def site(effect: str, lead: int = 4, overlap: int = 36, settle: int = 4) -> Site:
    return Site("transition", effect, 2, 146, lead + overlap + settle, lead, overlap, settle)


# ------------------------------------------------------------------ (b) spike timing
def test_curl_spans_the_spike_length_and_eases_evenly() -> None:
    timing = TRANSITION_TIMING["curl"]
    assert (timing.overlap_ms * FPS + 500) // 1000 == 46  # the spike's t0..t1 (24..70)
    params = page_params(site("curl", overlap=46), FPS, None)
    assert params["t1"] - params["t0"] == 46 and params["ease"] == "smooth"


def test_particles_sweep_in_a_second_and_never_leave_an_empty_frame() -> None:
    timing = TRANSITION_TIMING["particles"]
    overlap = (timing.overlap_ms * FPS + 500) // 1000
    settle = (timing.settle_ms * FPS + 500) // 1000
    t = particle_times(site("particles", overlap=overlap, settle=settle), FPS)
    launch0, launch1, arrive0, arrive1 = t
    # K4-3d: a soft sweep crosses the picture in 22 frames, the last dot is gone 32 frames in (~1 s)
    assert launch0 == 4 and arrive1 - launch0 == 32 and arrive1 <= 4 + overlap + settle
    assert launch1 - launch0 == 22 and arrive0 - launch0 == 10  # the dots live 10 frames or more
    # the page blends A into B itself (no cells): no frame without a picture whatever the dots do
    params = page_params(site("particles", overlap=overlap, settle=settle), FPS, None)
    assert params["t"] == list(t) and "size" not in params and "roundIn" not in params
    # a shortened window (little footage) keeps the proportions inside it
    short = particle_times(site("particles", overlap=15, settle=9), FPS)
    assert short[3] - short[0] == 24 and short[1] - short[0] == 16 and short[2] - short[0] == 8


def test_swirl_twists_the_incoming_picture_less_and_shows_it_sooner() -> None:
    over = page_params(site("swirl"), FPS, None)["over"]
    assert over["strength"] == "0.38" and over["radius"] == "0.75"  # the approved swirl
    assert float(over["inTwist"]) < 1.0
    assert float(over["revealFrom"]) < 0.3 and float(over["revealTo"]) < 0.7


def test_the_pages_keep_the_spike_defaults() -> None:
    swirl = (TOOLS / "assets" / "gl-transitions" / "Swirl.glsl").read_text("utf-8")
    for line in ("uniform float inTwist; // = 1.0", "uniform float revealFrom; // = 0.3",
                 "uniform float revealTo; // = 0.7"):  # fmt: skip
        assert line in swirl
    curl = (TOOLS / "page" / "effects" / "curl.js").read_text("utf-8")
    assert "ease[p.ease] || ease.inOut" in curl


# ------------------------------------------------------------------ (a) the swap
def test_the_swap_is_where_the_new_picture_covers_half_the_frame() -> None:
    # measured on rendered frames (J2-fix round 4): the first frame from which no more than a third
    # of the text box is covered by the 3D layer (A, shards, particles), for good
    assert swap_frame(site("curl", overlap=46), FPS) == 4 + 29  # measured 33 of 54
    assert swap_frame(site("ink-bleed", overlap=30), FPS) == 4 + 10  # measured 14 of 38
    assert swap_frame(site("swirl", overlap=30), FPS) == 4 + 25  # measured 29 of 38
    assert swap_frame(site("ink-bleed"), FPS) == 4 + 12  # a longer window: in proportion
    assert swap_frame(site("swirl"), FPS) == 4 + 30
    p = site("particles", overlap=36, settle=18)
    assert particle_times(p, FPS)[3] == 4 + 32 and swap_frame(p, FPS) == 4 + 13  # 17 of 58
    shatter = site("shatter", overlap=18, settle=30)
    assert swap_frame(shatter, FPS) == 30  # 22 frames after the impact (frame 8), of 43


def with_texts(draft: TimelineDraft, texts: list[TextOverlay]) -> TimelineDraft:
    changed = draft.model_copy(deep=True)
    changed.timeline.tracks.text[:] = texts
    return changed


def plan_with_swirl(texts: list[TextOverlay]) -> tuple[str, list[str], str]:
    draft, assets = draft_and_assets()  # clips 2000/4000/5000/5000/...: clip 3 starts at 11000
    marked = with_texts(with_3d(draft, transition_3d={"2": "swirl"}), texts)
    on = builder(render_threejs=True)
    sites, _ = on.threejs_sites(marked, assets, FPS)
    with_layer = RenderAssets(**{**assets.__dict__, "threejs": layers_for(sites)})
    plan = build_plan(on, marked, with_layer)
    plain = build_plan(builder(render_threejs=True), marked, assets)  # no layer drawn
    return plan.filter_graph, list(plan.warnings), plain.filter_graph


def test_the_next_clips_text_waits_for_the_swap_and_keeps_its_end() -> None:
    # swirl window: frames 326-370 (lead 4 before clip 3 at frame 330); swap at 326 + 34 = 360
    texts = [
        TextOverlay(text="Gắp chả", start_ms=9000, end_ms=11000, style="body"),
        TextOverlay(text="Thêm rau thì là, trộn đều", start_ms=11000, end_ms=14000, style="body"),
    ]
    graph, warnings, plain = plan_with_swirl(texts)
    assert "between(t,11.000,14.000)" in plain
    assert "between(t,12.000,14.000)" in graph and "between(t,11.000,14.000)" not in graph
    assert "between(t,9.000,11.000)" in graph  # the outgoing clip's text is untouched
    assert not any(w.startswith("threejs_text_kept") for w in warnings)


def test_a_text_too_short_to_read_after_the_swap_keeps_its_start_with_a_warning() -> None:
    # 5 words need 1500 ms; from the swap (12000) to its end (12800) there are 800 ms
    texts = [
        TextOverlay(text="Thêm chanh thêm đồ chấm", start_ms=11000, end_ms=12800, style="body")
    ]
    graph, warnings, _ = plan_with_swirl(texts)
    assert "between(t,11.000,12.800)" in graph
    kept = [w for w in warnings if w.startswith("threejs_text_kept")]
    assert len(kept) == 1 and "1500" in kept[0] and "800 ms" in kept[0]


def test_swirl_is_not_drawn_on_a_scene_with_text_burned_in() -> None:
    draft, assets = draft_and_assets()
    marked = with_3d(draft, transition_3d={"1": "swirl", "4": "swirl", "2": "curl"})
    ocr = frozenset({"scene-6"})  # clip 5: B of the swirl out of clip 4
    on = builder(render_threejs=True)
    sites, warnings = on.threejs_sites(marked, replace(assets, ocr_scenes=ocr), FPS)
    assert [(s.effect, s.clip) for s in sites] == [("swirl", 1), ("curl", 2)]
    assert warnings == [f"threejs_skipped: clip 4 swirl: {SWIRL_OCR}; drawn without it"]
    # the curl into or out of such a scene is drawn
    again, none = on.threejs_sites(
        with_3d(draft, transition_3d={"4": "curl"}), replace(assets, ocr_scenes=ocr), FPS
    )
    assert none == [] and [s.effect for s in again] == ["curl"]
