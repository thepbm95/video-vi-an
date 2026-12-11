"""K4-3d: the three 3D effects Neon marked down (shatter, particles, steam3) after the look Neon
set (ket-qua-3D-huong.md): thin sharp cracks and thin dark glass edges, a soft diagonal sweep with
round particles instead of a square grid, and steam that bends in a shared S-wind from a fixed
camera. The other 3D effects and the approved rules (the text waits for the 3D layer, steam keeps
the lid moment, little camera movement) are untouched."""

import re
from pathlib import Path

from vian_studio.rendering.threejs.effects import APPROVED_EFFECTS
from vian_studio.rendering.threejs.graph import (
    PARTICLE_FLIGHT,
    PARTICLE_LAUNCH,
    PARTICLE_SPAN,
    SHATTER_LOOK,
    STEAM3_LOOK,
    TRANSITION_TIMING,
    Site,
    page_params,
    particle_times,
)

FPS = 30
PAGES = Path(__file__).resolve().parents[3] / "tools" / "threejs" / "page" / "effects"


def page(name: str) -> str:
    return (PAGES / f"{name}.js").read_text("utf-8")


def number(source: str, pattern: str) -> float:
    found = re.search(pattern, source)
    assert found, pattern
    return float(found.group(1))


# ------------------------------------------------------------------ shatter
def test_shatter_is_thin_cold_glass_with_sharp_short_cracks() -> None:
    js = page("shatter")
    assert number(js, r"const T = (\d+);") <= 7  # slab thickness: a thin edge (was 16)
    assert number(js, r"shininess: (\d+), toneMapped") == 240  # the front pane
    # round 2 (Neon): the glass edge is a lighter cold grey with a faint glow, not near-black
    assert "color: 0x4a5e6b, emissive: 0x1e2c36, emissiveIntensity: 0.35" in js
    assert "specular: 0xdde8f0, shininess: 180, transparent: true, opacity: 0.24" in js
    assert "0.90 + 0.10 * clamp01(gone * 1.2)" in js  # B never drops below 90 % behind the shards
    assert "Math.pow(rnd(), 1.6)" in js and "k < 10; k++" in js  # a looser crack centre
    assert "0xa9dcec" not in js  # not the dull blue-grey
    assert "(rnd() - 0.5) * 0.22" in js  # normals tilt at most +-0.11: no milky patches
    assert "color: 0xfff6e8" in js  # thin warm-white crack line
    assert "tCrack: p.tImpact + d * 4" in js and "tRelease: p.tImpact + 3 + d * 8 + rnd() * 2" in js
    assert "vxy: 140 + rnd() * 340" in js
    assert "0.02" in js  # the front specular stays at most this while it cracks
    assert "clamp01((p.tEnd - 1 - i) / 8)" in js  # shrinks away over the last 8 frames


def test_shatter_flies_wide_and_short_and_the_tail_is_cut() -> None:
    assert SHATTER_LOOK == {"maxPx": 320, "zScale": 0.45}
    assert 650 <= TRANSITION_TIMING["shatter"].settle_ms <= 750
    params = page_params(Site("transition", "shatter", 7, 100, 44, 4, 18, 22), FPS, None)
    assert params["tImpact"] == 8 and params["maxPx"] == 320 and params["tEnd"] == 44


# ------------------------------------------------------------------ particles
def test_particles_sweep_a_soft_diagonal_edge_not_a_square_grid() -> None:
    js = page("particles")
    for old in ("COLS", "ROWS", "cellOf", "uGrid", "sq,", "- 260", "bgm"):
        assert old not in js, old
    assert "fbm(uv * 5.0)" in js and "0.5 * uv.x + 0.5 * uv.y" in js
    assert "smoothstep(p - 0.10, p + 0.10, edge)" in js  # soft edge, ~10 % of the frame
    assert "smoothstep(0.5, 0.20, length(q))" in js  # round dots all their life
    assert "vec3(1.0, 0.92, 0.78), 0.50" in js and "vec3(0.28, 0.22, 0.16)" in js
    assert "mix(0.65, 0.85, aSeed.y)" in js  # dots are clearly there (round 2)
    assert "4.5 + 3.0 * aSeed.x, 8.0 + 5.0 * aSeed.x, step(0.55, aSeed.y)" in js  # 4.5-13 px
    assert "pow(1.0 - fc, 1.4)" in js
    assert "ctx.cam.position.z = ctx.cz;" in js  # the camera does not zoom
    count = number(js, r"const COUNT = (\d+);")
    assert count == 5000  # round 2: dense enough to read as dust, still not 20,736 cells


def test_particles_sweep_in_about_a_second() -> None:
    assert PARTICLE_SPAN * 1000 / FPS <= 1100
    assert PARTICLE_LAUNCH / FPS <= 0.85  # the sweep crosses the picture in under 0.85 s
    assert 8 <= PARTICLE_FLIGHT <= 14  # a dot lives 10-14 frames
    assert PARTICLE_LAUNCH + PARTICLE_FLIGHT == PARTICLE_SPAN
    timing = TRANSITION_TIMING["particles"]
    window = (timing.overlap_ms + timing.settle_ms) * FPS // 1000
    site = Site("transition", "particles", 0, 0, 4 + window, 4, timing.overlap_ms * FPS // 1000, 18)
    t = particle_times(site, FPS)
    assert t[3] - t[0] == PARTICLE_SPAN and t[2] - t[0] == PARTICLE_FLIGHT
    assert 1000 * (t[3] - t[0]) / FPS <= 1100


# ------------------------------------------------------------------ steam3
def test_steam3_bends_in_a_shared_s_wind_from_a_still_camera() -> None:
    js = page("steam3")
    assert "sin(uFrame * 0.045 - age * 4.8 + lane * 0.55)" in js  # the shared S-wind
    assert "(75.0 + 165.0 * age)" in js and "(110.0 + 60.0 * aS2.w) * age * age" in js
    # three lanes a little out of phase: 0 / 0.55 / 1.1 rad (120 degrees apart cancelled out)
    assert "lane * 0.55" in js and "floor(aS2.y * 3.0)" in js and "lane * 2.1" not in js
    assert "0.55 + 1.15 * age" in js and "65 + rnd() * 75" in js  # narrower sprites
    assert "1.45 * (0.25 + vUv.y)" in js
    assert "(rnd() + rnd() - 1.0) * 0.5" in js  # centre-heavy spread
    assert "ctx.cam.position.x = 0" in js and "Math.sin(i * 0.03) * 70" not in js
    assert "/ 14)" in js  # fades in over 14 frames after the lid
    assert "float L = 65.0 + 25.0 * aS2.x;" in js
    # round 3 (Neon): strands are born sooner after the lid and keep their body longer
    assert "uOpen + aS.x * L * 0.50" in js and "smoothstep(0.50, 1.0, age)" in js


def test_steam3_is_thinner_and_the_blur_keeps_the_strands() -> None:
    assert STEAM3_LOOK == {"gain": 0.32, "rise": 0.19, "count": 70}  # round 3: gain 0.21 -> 0.32
    spec = APPROVED_EFFECTS["steam3"]
    assert spec.defaults["spread"] == 230
    assert spec.layer_filter == "gblur=sigma=2.8"
