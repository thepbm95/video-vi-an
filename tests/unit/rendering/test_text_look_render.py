"""Text overlays drawn as a look (`TextOverlay.look`, setting `render_text_looks`): one
transparent PNG per overlay (`text_looks`), read as an image input and overlaid where the text
block sits, turned in the picture by its placement, with a small motion (none, fade, pop, up).
Off, or with no look anywhere, the graph is exactly the old one. The box of the picture is what
the stickers, tags, checklist, pip and polaroid keep clear of."""

import hashlib
import io
import re
from pathlib import Path
from typing import Any

import pytest
from PIL import Image
from tests.helpers.planning import make_bounds
from tests.helpers.timelines import make_draft, make_effect_draft
from tests.unit.rendering.test_filtergraph import LEGACY_CUT_FILTER_GRAPH_SHA256, legacy_fixture

from vian_studio.config import Settings
from vian_studio.planning.schemas import Placement, TimelineDraft
from vian_studio.rendering.filtergraph import (
    ClipAsset,
    FfmpegPlan,
    FilterGraphBuilder,
    RenderAssets,
    RenderQuality,
    _text_windows,
)
from vian_studio.rendering.look_layout import DEFAULT_FONT_PACK, LookText, look_text
from vian_studio.rendering.sticker import corner_rects
from vian_studio.rendering.subtitles import (
    REF_HEIGHT,
    REF_WIDTH,
    SAFE_ZONE,
    ApproxMeasure,
    TextLayouter,
)
from vian_studio.rendering.text_looks import LookRequest, look_png, turned_look_png

SOURCE = Path("C:/data/source.mp4")
FONT = Path("C:/Windows/Fonts/arial.ttf")
LAYOUTER = TextLayouter(ApproxMeasure())
BOUNDS = make_bounds(20)


def builder(looks: bool = True) -> FilterGraphBuilder:
    return FilterGraphBuilder(
        Settings(_env_file=None, render_fps=30, render_text_looks=looks), LAYOUTER
    )


def build(
    draft: TimelineDraft, looks: bool = True, quality: RenderQuality = RenderQuality.REVIEW
) -> FfmpegPlan:
    assets = RenderAssets(clips={s: ClipAsset(SOURCE, True) for s in BOUNDS}, font=FONT)
    return builder(looks).build(
        draft, assets, quality=quality, ffmpeg="ffmpeg", output=Path("out.mp4")
    )


def plain() -> TimelineDraft:
    """food_craving: 7 clips (28 s); overlay 0 = the hook (0-2 s, top), 1 = the cta (end)."""
    return make_draft(BOUNDS)


def styled(
    draft: TimelineDraft, font_pack: str | None = None, **overlays: dict[str, Any]
) -> TimelineDraft:
    """`draft` with overlay fields changed (`o0={...}`, `o1={...}`): look, accent, placement
    and font_pack are code-only (never asked of the planner), so they are set on the model."""
    changed = draft.model_copy(deep=True)
    text = changed.timeline.tracks.text
    for key, update in overlays.items():
        index = int(key[1:])
        text[index] = text[index].model_copy(update=update)
    if font_pack is not None:
        changed.timeline = changed.timeline.model_copy(update={"font_pack": font_pack})
    return changed


def staged(plan: FfmpegPlan, prefix: str = "look_") -> list[Any]:
    return [item for item in plan.staged if item.name.startswith(prefix)]


def chain(plan: FfmpegPlan, needle: str) -> str:
    found = [c for c in plan.filter_graph.split(";") if needle in c]
    assert len(found) == 1, (needle, found)
    return found[0]


def layer(plan: FfmpegPlan, index: int = 0) -> str:
    return chain(plan, f"/TB[lk{index}]")


def picture(data: bytes) -> Image.Image:
    return Image.open(io.BytesIO(data))


# ---------------------------------------------------------------- nothing moves without a look
def test_off_a_look_changes_nothing() -> None:
    base = build(plain(), looks=False)
    looked = build(styled(plain(), "p3", o0={"look": "1"}, o1={"look": "7"}), looks=False)
    assert looked.filter_graph == base.filter_graph
    assert looked.argv == base.argv and looked.staged == base.staged
    assert looked.layouts == base.layouts and looked.warnings == base.warnings


def test_on_without_a_look_the_old_timeline_keeps_its_exact_graph() -> None:
    draft, assets = legacy_fixture()
    plan = builder(True).build(draft, assets, ffmpeg="ffmpeg", output=Path("out.mp4"))
    assert hashlib.sha256(plan.filter_graph.encode("utf-8")).hexdigest() == (
        LEGACY_CUT_FILTER_GRAPH_SHA256
    )
    assert build(plain()).filter_graph == build(plain(), looks=False).filter_graph


# ---------------------------------------------------------------- the picture in the graph
def test_a_look_is_a_staged_png_read_as_png_pipe_instead_of_drawtext() -> None:
    plan = build(styled(plain(), o0={"look": "1"}))
    (item,) = staged(plan)
    assert re.fullmatch(r"look_[0-9a-f]{16}\.png", item.name)
    assert item.data is not None and item.text is None and item.data.startswith(b"\x89PNG")
    at = plan.argv.index(item.name)
    assert plan.argv[at - 1] == "-i" and plan.argv[at - 3 : at - 1] == ("-f", "png_pipe")
    assert "textfile=overlay_00.txt" not in plan.filter_graph  # the hook is the picture
    assert "textfile=overlay_01.txt" in plan.filter_graph  # the cta is still drawtext
    assert not [s for s in plan.staged if s.name == "overlay_00.txt"]
    number = plan.argv[: at + 1].count("-i") - 1
    drawn = layer(plan)
    assert drawn.startswith(f"[{number}:v:0]format=rgba,loop=loop=")
    assert "trim=duration=2.000" in drawn and drawn.endswith("setpts=PTS+0.000/TB[lk0]")


def test_the_box_is_the_picture_where_the_block_was() -> None:
    plan = build(styled(plain(), o0={"look": "1"}))
    box = plan.layouts[0]
    image = picture(staged(plan)[0].data)
    assert image.mode == "RGBA" and (box.width, box.height) == image.size
    assert box.top == 300  # the hook's top edge, as for plain text
    assert abs(box.left + box.width / 2 - REF_WIDTH / 2) <= 1 and box.rotation == 0
    assert box.fits and box.font_size >= 52
    overlay = chain(plan, "[lk0]overlay=")
    assert f"x='{REF_WIDTH / 2:g}-overlay_w/2'" in overlay
    assert f"y='{box.top + box.height / 2:g}-overlay_h/2'" in overlay
    assert "eof_action=pass" in overlay


def test_a_bottom_block_keeps_its_bottom_edge_and_stays_in_the_safe_zone() -> None:
    plan = build(styled(plain(), o1={"look": "3"}))
    box = plan.layouts[1]
    drawn = LAYOUTER.layout(plain().timeline.tracks.text[1].text, "cta")
    assert box.top + box.height == drawn.top + drawn.height
    left, top, right, bottom = box.bounds
    margin = max(SAFE_ZONE.left, SAFE_ZONE.right)
    assert margin <= left and right <= REF_WIDTH - margin
    assert SAFE_ZONE.top <= top and bottom <= REF_HEIGHT - SAFE_ZONE.bottom


def test_the_preview_scales_the_picture_once() -> None:
    plan = build(styled(plain(), o0={"look": "1"}), quality=RenderQuality.PREVIEW)
    image = picture(staged(plan)[0].data)
    w, h = round(image.width * 0.5), round(image.height * 0.5)
    assert f",scale={w}:{h}:flags=lanczos," in layer(plan)
    assert "x='270-overlay_w/2'" in chain(plan, "[lk0]overlay=")
    assert ",scale=" not in layer(plan).replace(f",scale={w}:{h}:", "")
    full = build(styled(plain(), o0={"look": "1"}))
    assert ",scale=" not in layer(full)  # drawn at the review size already


def test_the_font_pack_of_the_timeline_draws_the_picture() -> None:
    house = staged(build(styled(plain(), o0={"look": "1"})))[0]
    other = staged(build(styled(plain(), "p3", o0={"look": "1"})))[0]
    assert house.name != other.name and house.data != other.data
    assert DEFAULT_FONT_PACK == "vi_an"


def test_the_same_request_twice_is_staged_once_and_read_twice() -> None:
    draft = styled(
        plain(),
        o0={"look": "1"},
        o1={
            "look": "1",
            "text": plain().timeline.tracks.text[0].text,
            "style": "hook_primary",
            "position": "bottom",
        },
    )
    plan = build(draft)
    names = [item.name for item in staged(plan)]
    assert len(names) == len(set(names))
    assert "[lk0]" in plan.filter_graph and "[lk1]" in plan.filter_graph


# ---------------------------------------------------------------- the turn
def test_a_placement_turns_the_picture_clockwise_in_the_png() -> None:
    turned = styled(plain(), o0={"look": "1", "placement": Placement(x=0.5, y=0.3, rotation=15)})
    flat = styled(plain(), o0={"look": "1", "placement": Placement(x=0.5, y=0.3)})
    tilted = build(turned)
    drawn = look_text(turned.timeline.tracks.text[0], DEFAULT_FONT_PACK)
    assert isinstance(drawn, LookText) and drawn.rotation == 15
    big, small = picture(staged(tilted)[0].data), picture(look_png(drawn.request).png)
    assert big.width > small.width and big.height > small.height
    assert staged(build(flat))[0].name != staged(tilted)[0].name
    box = tilted.layouts[0]
    assert (box.width, box.height) == big.size and box.rotation == 0
    assert abs(box.top + box.height / 2 - 0.3 * REF_HEIGHT) <= 1
    alpha = big.getchannel("A")
    assert alpha.getpixel((0, 0)) == 0 and alpha.getpixel((big.width - 1, big.height - 1)) == 0
    # clockwise: the ink in the left half sits higher than the ink in the right half
    left = alpha.crop((0, 0, big.width // 4, big.height)).getbbox()
    right = alpha.crop((3 * big.width // 4, 0, big.width, big.height)).getbbox()
    assert left is not None and right is not None
    assert (left[1] + left[3]) / 2 < (right[1] + right[3]) / 2
    assert "rotate=" not in layer(tilted)


def test_a_turned_picture_is_deterministic_and_cached() -> None:
    request = LookRequest("7", ("Nóng hổi", "vừa thổi vừa ăn"))
    first, again = turned_look_png(request, 15.0), turned_look_png(request, 15.0)
    assert first is again and first.key != request.key
    fresh = turned_look_png.__wrapped__(request, 15.0)
    assert hashlib.sha256(fresh.png).hexdigest() == hashlib.sha256(first.png).hexdigest()
    assert turned_look_png(request, 0.0) == look_png(request)
    assert turned_look_png(request, -15.0).key != first.key


# ---------------------------------------------------------------- motion
@pytest.mark.parametrize(
    ("animation", "present", "absent"),
    [
        ("none", [], ["fade=", "eval=frame", "(t-"]),
        (
            "fade",
            ["fade=t=in:st=0:d=0.300:alpha=1", "fade=t=out:st=1.700:d=0.300:alpha=1"],
            ["eval=frame"],
        ),
        ("pop", ["eval=frame", "fade=t=in:st=0:d=0.300:alpha=1"], ["fade=t=out"]),
        (
            "slide_in",
            ["fade=t=in:st=0:d=0.300:alpha=1", "(t-0.000)/0.450"],
            ["eval=frame", "fade=t=out"],
        ),
    ],
)
def test_the_four_motions(animation: str, present: list[str], absent: list[str]) -> None:
    plan = build(styled(plain(), o0={"look": "1", "animation": animation}))
    drawn = layer(plan) + ";" + chain(plan, "[lk0]overlay=")
    for part in present:
        assert part in drawn, (animation, part, drawn)
    for part in absent:
        assert part not in drawn, (animation, part, drawn)
    assert not [w for w in plan.warnings if "text_animation_simplified" in w]


@pytest.mark.parametrize("animation", ["wave", "typewriter", "slam", "karaoke", "punch"])
def test_another_motion_on_a_look_is_drawn_as_fade_with_a_warning(animation: str) -> None:
    extra = {"highlight_text": None}
    plan = build(styled(plain(), o0={"look": "1", "animation": animation, **extra}))
    assert "fade=t=out" in layer(plan)
    (warning,) = [w for w in plan.warnings if w.startswith("text_animation_simplified")]
    assert "overlay 0" in warning and animation in warning
    if animation == "punch":  # the picture is not pulled back for a hook drawn as a look
        assert (
            plan.filter_graph
            == build(styled(plain(), o0={"look": "1", "animation": "fade"})).filter_graph
        )


def test_a_look_not_drawn_yet_stays_plain_text_with_a_warning() -> None:
    plan = build(styled(plain(), o0={"look": "30"}))  # 30 counts to a number: the hook has none
    assert not staged(plan) and "textfile=overlay_00.txt" in plan.filter_graph
    (warning,) = [w for w in plan.warnings if w.startswith("text_look_skipped")]
    assert "overlay 0" in warning
    assert plan.filter_graph == build(plain()).filter_graph


# ---------------------------------------------------------------- layers
def test_text_layers_keep_the_overlay_order_on_top_of_everything_but_the_end_card() -> None:
    first = build(styled(plain(), o0={"look": "1"}))
    graph = first.filter_graph.split(";")
    at = next(i for i, c in enumerate(graph) if "[lk0]overlay=" in c)
    assert graph[at].endswith("[vlk0]")
    final = next(c for c in graph if c.endswith("[vout]") and "format=yuv420p" in c)
    assert final.startswith("[vlk0]drawtext=") and "textfile=overlay_01.txt" in final
    second = build(styled(plain(), o1={"look": "3"}))
    parts = second.filter_graph.split(";")
    text = next(c for c in parts if "textfile=overlay_00.txt" in c)
    assert text.endswith("[vtx1]")
    assert chain(second, "[lk1]overlay=").startswith("[vtx1][lk1]overlay=")
    assert "[vlk1]format=yuv420p[vout]" in second.filter_graph


def test_the_picture_goes_above_the_sticker() -> None:
    def edit(raw: dict[str, Any]) -> None:
        raw["timeline"]["tracks"]["video"][3]["sticker"] = "yum"
        raw["timeline"]["tracks"]["text"].append(
            {"text": "Thơm quá", "start_ms": 11_000, "end_ms": 15_000, "style": "body"}
        )

    draft = styled(make_effect_draft(BOUNDS, edit, video_format="story"), o2={"look": "1"})
    plan = build(draft)
    assert "[stk3]overlay=" in plan.filter_graph
    overlay = chain(plan, "[lk2]overlay=")
    assert overlay.startswith("[vtx2][lk2]overlay=")  # after the hook's drawtext ...
    text = next(c for c in plan.filter_graph.split(";") if c.endswith("[vtx2]"))
    assert text.startswith("[vs3]drawtext=")  # ... which is drawn on top of the sticker


# ---------------------------------------------------------------- keeping clear of the picture
def test_the_text_windows_give_the_picture_box_with_looks_on() -> None:
    draft = styled(plain(), o0={"look": "6"})
    plan = build(draft)
    on = _text_windows(draft.timeline, LAYOUTER, looks=True)
    off = _text_windows(draft.timeline, LAYOUTER)
    assert on[0][2] == plan.layouts[0] and on[1][2] == plan.layouts[1]
    assert off[0][2] == LAYOUTER.layout(draft.timeline.tracks.text[0].text, "hook_primary")
    drawn = look_text(draft.timeline.tracks.text[0], DEFAULT_FONT_PACK)
    assert isinstance(drawn, LookText) and drawn.layout == plan.layouts[0]


def test_a_sticker_keeps_clear_of_a_look_in_its_corner() -> None:
    """A look placed over the bottom-right corner (the sticker's first choice): the sticker goes
    to the next corner, as it does for plain text."""
    corner = corner_rects()["bottom_right"]
    spot = Placement(
        x=(corner.x + corner.w / 2) / REF_WIDTH, y=(corner.y + corner.h / 2) / REF_HEIGHT
    )

    def edit(raw: dict[str, Any]) -> None:
        raw["timeline"]["tracks"]["video"][3]["sticker"] = "yum"
        raw["timeline"]["tracks"]["text"].append(
            {"text": "Ngon", "start_ms": 11_000, "end_ms": 16_000, "style": "body"}
        )

    base = make_effect_draft(BOUNDS, edit, video_format="story")
    free = build(base)
    centre = re.search(r"\[stk3\]overlay=x='(\d+)-overlay_w/2':y='(\d+)-", free.filter_graph)
    assert centre and (int(centre[1]), int(centre[2])) == (
        round(corner.x + corner.w / 2),
        round(corner.y + corner.h / 2),
    )
    looked = build(styled(base, o2={"look": "1", "placement": spot}))
    box = looked.layouts[2]
    moved = re.search(r"\[stk3\]overlay=x='(\d+)-overlay_w/2':y='(\d+)-", looked.filter_graph)
    assert moved and (int(moved[1]), int(moved[2])) != (int(centre[1]), int(centre[2]))
    assert box.left < corner.x + corner.w and corner.x < box.left + box.width


# ---------------------------------------------------------------- deterministic, pinned
def test_the_same_timeline_builds_the_same_graph_and_bytes() -> None:
    draft = styled(plain(), o0={"look": "5", "animation": "pop"}, o1={"look": "24"})
    one, two = build(draft), build(draft)
    assert one.filter_graph == two.filter_graph and one.staged == two.staged
    pack = DEFAULT_FONT_PACK
    keys = [look_text(o, pack) for o in draft.timeline.tracks.text]
    assert [item.name for item in staged(one)] == [
        f"look_{k.picture.key[:16]}.png" for k in keys if isinstance(k, LookText)
    ]


# sha256 of the graphs below, pinned when the look path was written (re-pinned by T11-fix: the
# look text now wraps in balanced lines, so the pictures changed; the legacy graphs did not).
# T11-polish: the cta of pop_and_turned_up_preview is now drawn in the pack's secondary font (a
# look under the hook wears it), so its picture is another size and that one digest was
# re-pinned. hook_look_1 and pack_p3_fade_middle keep their digests byte for byte (the graph holds
# no picture size for a centred look); the p3 case's cta text is now 3 words, because a stamp
# (look 22) of more words is drawn as plain text.
# The graphs hold the pictures' sizes (Pillow + FreeType draw them): a new Pillow, or a
# LOOKS_VERSION bump, may move them.
SNAPSHOTS: dict[str, str] = {
    "hook_look_1": "5dc21e3f4b4480b2e97828f4ecfdff5ce1001dfd1fa4924dd3a7d53f32a50807",
    "pop_and_turned_up_preview": "a27cfafc01803923d4c40a7e9d4043db325f10b4dfc4e2b9b1424e426e05f926",
    "pack_p3_fade_middle": "f0dc2f1bc55cfc1d3eaa33a422704c101349eeb7ae75a81d0cbf8192234ccf8e",
}


def _snapshot_cases() -> dict[str, tuple[TimelineDraft, RenderQuality]]:
    return {
        "hook_look_1": (styled(plain(), o0={"look": "1"}), RenderQuality.REVIEW),
        "pop_and_turned_up_preview": (
            styled(
                plain(),
                o0={"look": "7", "animation": "pop"},
                o1={
                    "look": "3",
                    "animation": "slide_in",
                    "placement": Placement(x=0.5, y=0.62, rotation=15),
                },
            ),
            RenderQuality.PREVIEW,
        ),
        "pack_p3_fade_middle": (
            styled(
                plain(),
                "p3",
                o1={
                    "look": "22",
                    "animation": "fade",
                    "position": "middle",
                    "text": "Đặt bàn ngay",
                },
            ),
            RenderQuality.REVIEW,
        ),
    }


@pytest.mark.parametrize(
    "name", ["hook_look_1", "pop_and_turned_up_preview", "pack_p3_fade_middle"]
)
def test_graph_snapshots(name: str) -> None:
    draft, quality = _snapshot_cases()[name]
    plan = build(draft, quality=quality)
    digest = hashlib.sha256(plan.filter_graph.encode("utf-8")).hexdigest()
    assert digest == SNAPSHOTS[name], (name, digest, plan.filter_graph[-1500:])
