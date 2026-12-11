"""G4: a plain (drawtext) overlay with a placement. Unturned it is drawn where the placement puts
it (centred on its x); turned, it is drawn on its own box, turned on a transparent canvas
(`rotate`) and overlaid centred where the block sits ("the layer path"). A turned overlay keeps
none, fade and pop; any per-word animation is drawn as fade (`text_animation_simplified`).
Without a placement the graph is exactly the old one."""

import hashlib
import math
import re

import pytest
from tests.unit.rendering.test_filtergraph import LEGACY_CUT_FILTER_GRAPH_SHA256, legacy_fixture
from tests.unit.rendering.test_text_look_render import build, builder, chain, plain, styled

from vian_studio.planning.schemas import Placement, TimelineDraft
from vian_studio.rendering.filtergraph import TURNED_LINE_ROOM, RenderQuality
from vian_studio.rendering.subtitles import BOX_PADDING, TextLayout

TURN = -20.0
SPOT = Placement(x=0.5, y=0.3, rotation=TURN)
WORD_ANIMATIONS = [
    "typewriter",
    "wave",
    "bounce",
    "slide_in",
    "shake_text",
    "color_shift",
    "karaoke",
    "slam",
    "marker",
]


def turned(animation: str = "none", spot: Placement = SPOT, **more: object) -> TimelineDraft:
    return styled(plain(), o0={"placement": spot, "animation": animation, **more})


def canvas(box: TextLayout, scale: float) -> tuple[int, int]:
    """The transparent canvas a turned overlay is drawn on (G4fix): the block's box widened by
    one padding each side, and as high as the block or TURNED_LINE_ROOM font heights a line."""
    pad = max(1, round(BOX_PADDING * scale))
    font = max(8, round(box.font_size * scale))
    wide = max(2, round(box.width * scale) + 2 * pad)
    high = max(
        2, round(box.height * scale), round(len(box.lines) * TURNED_LINE_ROOM * font) + 2 * pad
    )
    return wide, high


def layer(plan_graph: str, index: int = 0) -> str:
    found = [c for c in plan_graph.split(";") if c.endswith(f"[tt{index}]")]
    assert len(found) == 1, found
    return found[0]


# ---------------------------------------------------------------- nothing moves without a placement
@pytest.mark.parametrize("looks", [False, True])
def test_without_a_placement_the_old_timeline_keeps_its_exact_graph(looks: bool) -> None:
    draft, assets = legacy_fixture()
    plan = builder(looks).build(draft, assets, ffmpeg="ffmpeg")
    digest = hashlib.sha256(plan.filter_graph.encode("utf-8")).hexdigest()
    assert digest == LEGACY_CUT_FILTER_GRAPH_SHA256
    assert "rotate=" not in plan.filter_graph and "[tt" not in plan.filter_graph


def test_a_centred_unturned_placement_keeps_the_frame_centred_drawtext() -> None:
    plan = build(styled(plain(), o0={"placement": Placement(x=0.5, y=0.3)}))
    text = re.search(r"drawtext=[^;,]*?textfile=overlay_00\.txt[^;,]*", plan.filter_graph)
    assert text is not None and ":x=(w-text_w)/2:" in text.group(0)
    assert "rotate=" not in plan.filter_graph and "[tt0]" not in plan.filter_graph


# ---------------------------------------------------------------- moved sideways, not turned
@pytest.mark.parametrize(
    ("quality", "scale"), [(RenderQuality.REVIEW, 1.0), (RenderQuality.PREVIEW, 0.5)]
)
def test_an_unturned_placement_moves_the_drawtext_to_its_centre(
    quality: RenderQuality, scale: float
) -> None:
    spot = Placement(x=0.45, y=0.3, scale=0.8)  # the hook, narrower, left of the middle
    plan = build(styled(plain(), o0={"placement": spot}), quality=quality)
    box = plan.layouts[0]
    assert box.rotation == 0 and box.center_x == pytest.approx(486)
    text = re.search(r"drawtext=[^;,]*?textfile=overlay_00\.txt[^;,]*", plan.filter_graph)
    assert text is not None
    assert f":x={round(486 * scale)}-text_w/2:" in text.group(0)
    assert "rotate=" not in plan.filter_graph and "[tt0]" not in plan.filter_graph
    assert not [w for w in plan.warnings if w.startswith("text_animation_simplified")]


# ---------------------------------------------------------------- turned: the layer path
def test_a_turned_overlay_is_drawn_on_its_box_turned_and_overlaid_at_its_centre() -> None:
    plan = build(turned())
    box = plan.layouts[0]
    assert box.rotation == TURN and box.fits
    drawn = layer(plan.filter_graph)
    width, height = canvas(box, 1.0)
    # G4fix: a transparent canvas with room to spare; drawtext's own box (opaque, then 40 %) hugs
    # the text, so the padding above and below, left and right, is BOX_PADDING (18 px) round it
    assert drawn.startswith(f"color=c=black@0:s={width}x{height}:r=30:d=2.000,format=rgba,")
    assert "drawtext=fontfile=font.ttf:textfile=overlay_00.txt:expansion=none:" in drawn
    assert f"fontsize={box.font_size}:" in drawn and "x=(w-text_w)/2:y=(h-text_h)/2" in drawn
    assert drawn.count("drawtext=") == 2 and "enable=" not in drawn  # the box pass, the text pass
    box_pass, text_pass = drawn.split(",colorchannelmixer=aa=0.4,")
    assert box_pass.endswith("fontcolor=black@0:box=1:boxcolor=black@1:boxborderw=18")
    assert "borderw=3" not in box_pass and "box=1" not in text_pass
    assert "fontcolor=white:borderw=3:bordercolor=black@0.94," in text_pass
    radians = math.radians(TURN)
    turned_w = math.ceil(width * math.cos(abs(radians)) + height * math.sin(abs(radians)))
    turned_h = math.ceil(width * math.sin(abs(radians)) + height * math.cos(abs(radians)))
    turned_w, turned_h = turned_w + turned_w % 2, turned_h + turned_h % 2
    assert f",rotate=a={radians:.6f}:ow={turned_w}:oh={turned_h}:c=black@0," in drawn
    assert drawn.endswith("setpts=PTS+0.000/TB[tt0]")
    over = chain(plan, "[tt0]overlay=")
    cx, cy = box.center_x, box.top + box.height / 2
    assert over == (
        f"[vjoin][tt0]overlay=x='{cx:g}-overlay_w/2':y='{cy:g}-overlay_h/2':"
        "eof_action=pass:format=auto,format=yuv420p[vtt0]"
    )
    # the text file holds the wrapped lines; the hook's drawtext is gone from the final chain
    (item,) = [s for s in plan.staged if s.name == "overlay_00.txt"]
    assert item.text == box.file_text
    assert plan.filter_graph.count("textfile=overlay_00.txt") == 2  # the box pass, the text pass
    assert not plan.warnings or not [w for w in plan.warnings if "overlay 0" in w]


def test_the_preview_draws_the_turned_layer_at_its_scale() -> None:
    plan = build(turned(), quality=RenderQuality.PREVIEW)
    box = plan.layouts[0]
    drawn = layer(plan.filter_graph)
    width, height = canvas(box, 0.5)
    assert f"s={width}x{height}:" in drawn and "boxborderw=9," in drawn
    assert f"fontsize={max(8, round(box.font_size * 0.5))}:" in drawn
    over = chain(plan, "[tt0]overlay=")
    assert f"x='{box.center_x * 0.5:g}-overlay_w/2'" in over


def test_turned_motions_fade_pop_none() -> None:
    fade = layer(build(turned("fade")).filter_graph)
    assert "fade=t=in:st=0:d=0.300:alpha=1,fade=t=out:st=1.700:d=0.300:alpha=1," in fade
    pop = layer(build(turned("pop")).filter_graph)
    assert ":eval=frame:flags=lanczos," in pop and "0.6+0.4*(1-pow(1-clip(t/0.300,0,1),3))" in pop
    assert "fade=t=in:st=0:d=0.300:alpha=1," in pop and "fade=t=out" not in pop
    still = layer(build(turned("none")).filter_graph)
    assert "fade=" not in still and "eval=frame" not in still


def test_a_turned_layer_keeps_overlay_order() -> None:
    """Overlay 0 turned, overlay 1 plain: the cta's drawtext is drawn on the turned layer."""
    plan = build(turned())
    final = next(c for c in plan.filter_graph.split(";") if c.endswith("[vout]"))
    assert final.startswith("[vtt0]drawtext=") and "textfile=overlay_01.txt" in final
    # overlay 1 turned after a plain overlay 0: the run of drawtext closes before the layer
    later = build(styled(plain(), o1={"placement": Placement(x=0.5, y=0.55, rotation=12)}))
    closed = next(c for c in later.filter_graph.split(";") if c.endswith("[vtx1]"))
    assert closed.startswith("[vjoin]drawtext=") and "textfile=overlay_00.txt" in closed
    assert chain(later, "[tt1]overlay=").startswith("[vtx1][tt1]overlay=")
    final = next(c for c in later.filter_graph.split(";") if c.endswith("[vout]"))
    assert final == "[vtt1]format=yuv420p[vout]"


# ---------------------------------------------------------------- per-word animations: fade
@pytest.mark.parametrize("animation", WORD_ANIMATIONS)
def test_a_turned_per_word_animation_is_drawn_as_fade_with_a_warning(animation: str) -> None:
    more: dict[str, object] = {}
    if animation == "marker":
        text = plain().timeline.tracks.text[0].text
        more = {"highlight_text": text.split()[0]}
    plan = build(turned(animation, **more))
    drawn = layer(plan.filter_graph)
    assert "fade=t=in:st=0:d=0.300:alpha=1,fade=t=out:" in drawn
    assert "overlay_00_w" not in plan.filter_graph  # no word-by-word drawtext
    simplified = [w for w in plan.warnings if w.startswith("text_animation_simplified")]
    assert simplified == [
        f"text_animation_simplified: overlay 0 is turned {TURN:g} degrees; "
        f"{animation} is drawn as fade"
    ]


def test_a_turned_highlight_is_drawn_as_fade_with_a_warning() -> None:
    text = plain().timeline.tracks.text[0].text
    plan = build(turned("highlight", highlight_text=text.split()[0]))
    assert "fade=t=out" in layer(plan.filter_graph)
    assert [w for w in plan.warnings if w.startswith("text_animation_simplified")] == [
        f"text_animation_simplified: overlay 0 is turned {TURN:g} degrees; "
        "highlight is drawn as fade"
    ]


def test_a_turned_punch_is_a_pop_without_a_warning() -> None:
    plan = build(turned("punch"))
    assert "eval=frame" in layer(plan.filter_graph)
    assert not [w for w in plan.warnings if w.startswith("text_animation_simplified")]


@pytest.mark.parametrize("animation", ["none", "fade", "pop"])
def test_kept_motions_warn_nothing(animation: str) -> None:
    plan = build(turned(animation))
    assert not [w for w in plan.warnings if w.startswith("text_animation_simplified")]


# ---------------------------------------------------------------- with looks
def test_a_turned_look_stays_a_picture_and_an_undrawn_look_turns_as_text() -> None:
    looked = build(turned(look="1"))
    assert "[lk0]" in looked.filter_graph and "[tt0]" not in looked.filter_graph
    skipped = build(turned(look="30"))  # 30 counts to a number: the hook has none, not drawn
    assert "[tt0]" in skipped.filter_graph
    assert any(w.startswith("text_look_skipped: overlay 0") for w in skipped.warnings)
    off = build(turned(look="1"), looks=False)
    assert "[tt0]" in off.filter_graph and "[lk0]" not in off.filter_graph


# ---------------------------------------------------------------- deterministic, pinned
def test_the_same_timeline_builds_the_same_turned_graph() -> None:
    assert build(turned("pop")).filter_graph == build(turned("pop")).filter_graph


# sha256 of the graphs below, pinned when the layer path was written and again when G4fix gave
# its box the text's own size (the layer path is the only part that moved). No picture sizes in
# them: only the layouter's boxes, so they move only when the layout or the graph changes.
SNAPSHOTS: dict[str, str] = {
    "turned_hook_fade_and_moved_cta": (
        "ca89d837a8682146e6b4ee88ccafad1bd3a5b793d34e044a85d67bebca331e3d"
    ),
    "turned_cta_pop_preview": "46e59d950f9f3f2843ffd5040dd2758c2d9af5f80b3fc8febc9ae13cc3eb840c",
}


def _snapshot_cases() -> dict[str, tuple[TimelineDraft, RenderQuality]]:
    return {
        "turned_hook_fade_and_moved_cta": (
            styled(
                plain(),
                o0={"placement": SPOT, "animation": "typewriter"},
                o1={"placement": Placement(x=0.42, y=0.6)},
            ),
            RenderQuality.REVIEW,
        ),
        "turned_cta_pop_preview": (
            styled(
                plain(),
                o1={
                    "placement": Placement(x=0.55, y=0.6, scale=1.1, rotation=14),
                    "animation": "pop",
                },
            ),
            RenderQuality.PREVIEW,
        ),
    }


@pytest.mark.parametrize("name", list(SNAPSHOTS))
def test_graph_snapshots(name: str) -> None:
    draft, quality = _snapshot_cases()[name]
    plan = build(draft, looks=False, quality=quality)
    digest = hashlib.sha256(plan.filter_graph.encode("utf-8")).hexdigest()
    assert digest == SNAPSHOTS[name], (name, digest, plan.filter_graph[-1500:])
