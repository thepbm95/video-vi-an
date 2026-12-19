"""The checklist in the render (`VideoClip.tick`): the verified dish names one per line, a line
ticked 400 ms after its clip starts. The pictures (pills, rings, ticks) are drawn with Pillow and
staged, the names are `drawtext` of staged files at least 48 px; the block takes the first place
that no text, numeral or panel label meets, above the tags and the steam, below the text.
Whatever cannot be drawn is left out with a warning, never an error."""

import hashlib
import io
import re
from pathlib import Path
from typing import Any

import pytest
from PIL import Image
from tests.helpers.planning import dish_claims, make_bounds
from tests.helpers.timelines import make_effect_draft

from vian_studio.config import Settings
from vian_studio.planning.schemas import TimelineDraft
from vian_studio.rendering import filtergraph as filtergraph_module
from vian_studio.rendering.collage import Rect
from vian_studio.rendering.filtergraph import (
    ClipAsset,
    FfmpegPlan,
    FilterGraphBuilder,
    RenderAssets,
    RenderQuality,
    numeral_ink_rect,
)
from vian_studio.rendering.overlays import (
    CHECK_FADE_MS,
    CHECK_FONT_SIZES,
    CHECK_GAP,
    CHECK_HOLD_MS,
    CHECK_ROW,
    CHECK_TICK_DELAY_MS,
    CHECK_TOP,
    ChecklistPlan,
    ChecklistRow,
    checklist_candidates,
    checklist_pixels,
    checklist_png,
    checklist_tick_time,
    fit_checklist,
    rects_meet,
)
from vian_studio.rendering.subtitles import (
    MIN_READABLE_SIZE,
    REF_HEIGHT,
    REF_WIDTH,
    SAFE_ZONE,
    ApproxMeasure,
    TextLayouter,
)

BOUNDS = make_bounds(20)
SOURCE = Path("C:/data/source.mp4")
FONT = Path("C:/Windows/Fonts/arial.ttf")
LAYOUTER = TextLayouter(ApproxMeasure())
MEASURE = ApproxMeasure()
NAMES = ("Cá kho tộ", "Thịt kho tàu", "Canh chua")
# Story clip i shows scene-(i+1); clips start at 0, 2000, 6000, 11000, 16000, 20000, 25000 ms.
CLAIMS = dish_claims([("scene-2", NAMES[0]), ("scene-4", NAMES[1]), ("scene-6", NAMES[2])])
TICKED = {1: 1, 3: 2, 5: 3}  # clip index -> line


def clip(raw: dict[str, Any], index: int) -> dict[str, Any]:
    result: dict[str, Any] = raw["timeline"]["tracks"]["video"][index]
    return result


def draft_with(
    ticks: dict[int, int] | None = None,
    claims: Any = CLAIMS,
    top_text: tuple[int, int] | None = None,
    **extra: Any,
) -> TimelineDraft:
    """A story draft (any format would do: the renderer reads the ticks and the claims)."""

    def edit(raw: dict[str, Any]) -> None:
        for index, line in (TICKED if ticks is None else ticks).items():
            clip(raw, index).update(tick=line)
        for index, fields in extra.items():
            clip(raw, int(index.removeprefix("clip_"))).update(fields)
        if top_text is not None:
            raw["timeline"]["tracks"]["text"].append(
                {
                    "text": "Mâm cơm này thơm quá trời ơi",
                    "start_ms": top_text[0],
                    "end_ms": top_text[1],
                    "style": "body",
                    "position": "top",
                }
            )

    return make_effect_draft(BOUNDS, edit, video_format="story", claims=list(claims))


def build(draft: TimelineDraft, quality: RenderQuality = RenderQuality.REVIEW) -> FfmpegPlan:
    builder = FilterGraphBuilder(
        Settings(_env_file=None, render_fps=30, render_steam=True), LAYOUTER
    )
    assets = RenderAssets(clips={s: ClipAsset(SOURCE, True) for s in BOUNDS}, font=FONT)
    return builder.build(draft, assets, quality=quality, ffmpeg="ffmpeg", output=Path("out.mp4"))


def staged(plan: FfmpegPlan, name: str) -> Any:
    found = [s for s in plan.staged if s.name == name]
    assert len(found) == 1, [s.name for s in plan.staged]
    return found[0]


def block_xy(plan: FfmpegPlan) -> tuple[int, int]:
    found = re.search(r"\[chall\]overlay=x=(\d+):y=(\d+):", plan.filter_graph)
    assert found, plan.filter_graph
    return int(found.group(1)), int(found.group(2))


def chains_of(plan: FfmpegPlan) -> list[str]:
    return [c for c in plan.filter_graph.split(";") if re.search(r"chs\d|chall|chv|vcl", c)]


# ---------------------------------------------------------------- the pure parts
def test_the_names_are_at_least_48_px_inside_the_safe_width() -> None:
    assert CHECK_FONT_SIZES[0] > CHECK_FONT_SIZES[-1] == MIN_READABLE_SIZE == 48
    size, width, height = fit_checklist(NAMES, MEASURE) or (0, 0, 0)
    assert size == CHECK_FONT_SIZES[0]
    assert width % 2 == 0 and width <= REF_WIDTH - 2 * max(SAFE_ZONE.left, SAFE_ZONE.right)
    assert height == 3 * CHECK_ROW + 2 * CHECK_GAP


def test_a_longer_name_takes_a_smaller_size_and_one_too_long_has_no_list() -> None:
    long = ("Cá kho riềng nấu trứng cút", "Thịt kho", "Canh")  # 26 characters: not 52 px
    fit = fit_checklist(long, MEASURE)
    assert fit is not None and MIN_READABLE_SIZE <= fit[0] < CHECK_FONT_SIZES[0]
    assert (
        fit_checklist(("Thịt kho trứng cút nấu riềng mẻ ngon lắm đó nha", "a", "b"), MEASURE)
        is None
    )
    assert fit_checklist((), MEASURE) is None and fit_checklist(("a", " "), MEASURE) is None


def test_the_candidates_are_the_top_then_the_foot_of_the_safe_zone() -> None:
    top, foot = checklist_candidates(600, 238)
    margin = max(SAFE_ZONE.left, SAFE_ZONE.right)
    assert (top.x, top.y) == (margin, CHECK_TOP) and top.y >= SAFE_ZONE.top
    assert foot.y + foot.h == REF_HEIGHT - SAFE_ZONE.bottom and foot.x == margin
    for rect in (top, foot):
        assert rect.x + rect.w <= REF_WIDTH - margin


def test_a_line_is_ticked_400_ms_into_its_clip_or_halfway_in_a_short_one() -> None:
    assert CHECK_TICK_DELAY_MS == 400
    assert checklist_tick_time(2000, 4000) == 2400
    assert checklist_tick_time(2000, 600) == 2300


def test_the_block_holds_whole_even_pixels_at_every_scale() -> None:
    plan = ChecklistPlan(
        tuple(ChecklistRow(i, n, 1000 * i) for i, n in enumerate(NAMES, 1)),
        52,
        Rect(120, 208, 600, 238),
        0,
        5000,
    )
    full, half = checklist_pixels(plan, 1.0), checklist_pixels(plan, 0.5)
    assert (full.width, full.height, full.row, full.gap) == (600, 238, 74, 8)
    assert half.width % 2 == 0 and half.x % 2 == 0 and half.y % 2 == 0
    assert half.height == 3 * half.row + 2 * half.gap


# ---------------------------------------------------------------- the pictures
ARGS = (3, 1, 600, 266, 82, 10, 18, 52)


def test_a_picture_is_a_transparent_png_of_the_block_with_no_text() -> None:
    data = checklist_png(*ARGS)
    image = Image.open(io.BytesIO(data))
    assert image.format == "PNG" and image.mode == "RGBA" and image.size == (600, 266)
    alpha = image.getchannel("A")
    assert alpha.getpixel((300, 82 + 5)) == 0  # the gap between two lines is transparent
    assert alpha.getpixel((300, 40)) > 150  # a pill is dense
    assert alpha.getextrema()[0] == 0


def test_the_same_arguments_give_the_same_bytes_and_are_cached() -> None:
    first, again = checklist_png(*ARGS), checklist_png(*ARGS)
    assert first is again  # cached by its parameters
    assert (
        hashlib.sha256(first).hexdigest()
        == hashlib.sha256(checklist_png.__wrapped__(*ARGS)).hexdigest()
    )


def test_a_ticked_line_has_a_green_disc_and_an_unticked_one_a_ring() -> None:
    image = Image.open(io.BytesIO(checklist_png(*ARGS))).convert("RGBA")
    on = image.getpixel((18 + 6, 41))  # inside the disc of line 0, clear of the tick
    assert on[1] > on[0] + 80 and on[1] > on[2] + 40 and on[3] == 255  # green
    ring = image.getpixel((18 + 2, 92 + 41))  # the ring of line 1
    assert ring[0] > 200 and ring[1] > 200 and ring[2] > 200 and ring[3] > 200  # white
    hollow = image.getpixel((18 + 26, 92 + 41))  # the middle of the ring: the dark pill
    assert max(hollow[:3]) < 40 and 150 < hollow[3] < 230


def test_a_picture_with_no_line_ticked_has_no_green() -> None:
    image = Image.open(io.BytesIO(checklist_png(3, 0, 600, 266, 82, 10, 18, 52))).convert("RGBA")
    pixels = (
        list(image.get_flattened_data())
        if hasattr(image, "get_flattened_data")
        else list(image.getdata())
    )
    assert not any(g > r + 80 and a > 200 for r, g, b, a in pixels)


# ---------------------------------------------------------------- the graph
def test_a_video_without_ticks_has_no_checklist() -> None:
    plan = build(draft_with({}))
    assert not chains_of(plan) and not [s for s in plan.staged if s.name.startswith("check_")]
    assert not [w for w in plan.warnings if "checklist" in w]


def test_the_pictures_are_staged_drawn_bytes_read_as_png_pipe_by_relative_name() -> None:
    plan = build(draft_with())
    for state in range(4):
        picture = staged(plan, f"check_{state}.png")
        assert picture.data is not None and picture.text is None and picture.copy_from is None
        assert picture.data.startswith(b"\x89PNG")
        index = plan.argv.index(f"check_{state}.png")
        assert plan.argv[index - 1] == "-i" and plan.argv[index - 3 : index - 1] == (
            "-f",
            "png_pipe",
        )
    states = [s.name for s in plan.staged if s.name.endswith(".png")]
    assert states == [f"check_{n}.png" for n in range(4)]


def test_the_names_are_staged_files_never_in_the_graph() -> None:
    plan = build(draft_with())
    for line, name in enumerate(NAMES):
        assert staged(plan, f"check_{line:02d}.txt").text == name
        assert name not in plan.filter_graph
    assert any(s.name == "font.ttf" for s in plan.staged)
    assert all(ord(ch) < 128 for ch in ";".join(chains_of(plan)))


def test_each_state_lives_from_one_tick_to_the_next_in_one_joined_stream() -> None:
    graph = build(draft_with()).filter_graph
    lives = re.findall(r"trim=duration=([\d.]+),fps=30,setpts=PTS-STARTPTS\[chs\d\]", graph)
    # up at 2 s, ticks at 2.4, 11.4 and 20.4 s, down at 25 s (the last clip's end)
    assert [round(float(v), 3) for v in lives] == [0.4, 9.0, 9.0, 4.6]
    joined = re.search(
        r"\[chs0\]\[chs1\]\[chs2\]\[chs3\]concat=n=4:v=1:a=0,([^;]*)\[chall\]", graph
    )
    assert joined, graph
    text = joined.group(1)
    assert (
        text.count("fade=t=in") == 1 and text.count("fade=t=out") == 1
    )  # the block fades as a whole
    assert "fade=t=in:st=0:d=0.300:alpha=1" in text and "fade=t=out:st=22.7:d=0.300:alpha=1" in text
    assert "setpts=PTS+2.000/TB" in text  # shifted to where the block comes on


def test_the_joined_pictures_are_one_overlay_above_the_picture_and_the_text_comes_after() -> None:
    graph = build(draft_with()).filter_graph
    overlay = re.search(r"\[vjoin\]\[chall\]overlay=([^;]*)\[chv\]", graph)
    assert overlay and "eof_action=pass" in overlay.group(1) and "format=auto" in overlay.group(1)
    assert graph.count("[chall]overlay=") == 1  # not one overlay per state
    assert re.search(r"\[chv\]drawtext=.*\[vcl\];", graph)
    assert re.search(r"\[vcl\]drawtext=.*format=yuv420p\[vout\]", graph)  # the text on top


def test_it_is_above_the_steam_and_the_tags_and_below_the_text() -> None:
    draft = draft_with(clip_3={"steam": True, "glass_tag": True})
    graph = build(draft).filter_graph
    assert graph.index("[vg3]") < graph.index("[vg3][chall]overlay=")
    assert graph.index("[vm3]") < graph.index("[vm3]split=2[gb3][gs3]")
    assert "[vcl]drawtext" in graph


def test_a_name_is_near_white_until_ticked_and_white_after_with_two_windows() -> None:
    graph = build(draft_with()).filter_graph
    texts = re.findall(
        r"drawtext=fontfile=font\.ttf:textfile=check_01\.txt.*?enable='[^']*'", graph
    )
    assert len(texts) == 2
    off, on = texts
    assert "fontcolor=0xE6E6E6" in off and "fontcolor=white" in on
    assert "enable='between(t,2,11.4)'" in off and "enable='between(t,11.4,25)'" in on


@pytest.mark.parametrize(
    ("quality", "scale"), [(RenderQuality.REVIEW, 1.0), (RenderQuality.PREVIEW, 0.5)]
)
def test_the_names_are_at_least_48_px_at_the_render_scale(
    quality: RenderQuality, scale: float
) -> None:
    graph = build(draft_with(), quality).filter_graph
    sizes = {int(v) for v in re.findall(r"check_0\d\.txt:expansion=none:fontsize=(\d+)", graph)}
    assert len(sizes) == 1 and min(sizes) >= MIN_READABLE_SIZE * scale - 1


def test_the_block_is_inside_the_safe_zone_at_the_top_when_nothing_is_there() -> None:
    plan = build(draft_with())
    x, y = block_xy(plan)
    margin = max(SAFE_ZONE.left, SAFE_ZONE.right)
    picture = Image.open(io.BytesIO(staged(plan, "check_0.png").data))
    assert (x, y) == (margin, CHECK_TOP)
    assert x + picture.width <= REF_WIDTH - margin
    assert y >= SAFE_ZONE.top and y + picture.height <= REF_HEIGHT - SAFE_ZONE.bottom


def test_a_text_at_the_top_sends_the_block_to_the_foot_of_the_safe_zone() -> None:
    plan = build(draft_with(top_text=(3000, 9000)))
    x, y = block_xy(plan)
    picture = Image.open(io.BytesIO(staged(plan, "check_0.png").data))
    assert y + picture.height == REF_HEIGHT - SAFE_ZONE.bottom and y > CHECK_TOP
    layout = LAYOUTER.layout("Mâm cơm này thơm quá trời ơi", "body", "top")
    assert not rects_meet(
        Rect(x, y, picture.width, picture.height),
        Rect(layout.left, layout.top, layout.width, layout.height),
    )


def test_it_never_shares_the_picture_with_a_numeral() -> None:
    draft = draft_with(top_text=(3000, 9000), clip_1={"numeral": 1}, clip_3={"numeral": 2})
    plan = build(draft)
    x, y = block_xy(plan)
    picture = Image.open(io.BytesIO(staged(plan, "check_0.png").data))
    box = Rect(x, y, picture.width, picture.height)
    for digit in (1, 2, 3):
        ink = numeral_ink_rect(LAYOUTER.measure, digit)
        assert not rects_meet(box, ink)
        # nor the digit as it settles, 12 % bigger 0.3 s after it starts
        grown = Rect(
            ink.x - ink.w // 16, ink.y - ink.h // 16, ink.w + ink.w // 8, ink.h + ink.h // 8
        )
        assert not rects_meet(box, grown)


def test_a_tag_and_a_sticker_keep_clear_of_the_block() -> None:
    draft = draft_with(clip_1={"glass_tag": True, "sticker": "yum"})
    plan = build(draft)
    x, y = block_xy(plan)
    picture = Image.open(io.BytesIO(staged(plan, "check_0.png").data))
    box = Rect(x, y, picture.width, picture.height)
    found = re.search(r"\[gs1\]crop=(\d+):(\d+):(\d+):(\d+),", plan.filter_graph)
    assert found, plan.filter_graph
    w, h, tx, ty = (int(g) for g in found.groups())
    assert not rects_meet(box, Rect(tx, ty, w, h))
    assert (tx, ty) != (120, 330)  # the first place of a tag is under the block: it moved


def test_the_plan_keeps_its_length_and_time_points() -> None:
    plain = build(draft_with({}))
    listed = build(draft_with())
    assert listed.expected_duration_ms == plain.expected_duration_ms
    assert listed.time_points == plain.time_points


# ---------------------------------------------------------------- what cannot be drawn
def test_fewer_than_three_lines_draw_nothing_and_warn() -> None:
    plan = build(draft_with({1: 1, 3: 2}))
    assert not chains_of(plan)
    assert "checklist_skipped: it has only 2 lines" in plan.warnings


def test_a_line_with_no_verified_name_draws_nothing_and_warns() -> None:
    claims = dish_claims([("scene-2", NAMES[0]), ("scene-4", NAMES[1])])
    plan = build(draft_with(claims=claims))
    assert not chains_of(plan) and not [s for s in plan.staged if s.name.startswith("check_")]
    assert "checklist_skipped: clip 5 has no verified dish name on a single clip" in plan.warnings


def test_a_dish_name_flagged_for_review_is_not_listed() -> None:
    claims = dish_claims([("scene-2", NAMES[0]), ("scene-4", NAMES[1]), ("scene-6", NAMES[2])])
    claims[1]["human_review"] = True
    plan = build(draft_with(claims=claims))
    assert not chains_of(plan)
    assert any(w.startswith("checklist_skipped: clip 3 has no verified") for w in plan.warnings)


def test_a_name_too_long_for_the_list_draws_nothing_and_warns() -> None:
    claims = dish_claims(
        [("scene-2", "Thịt kho trứng cút " * 5), ("scene-4", "b"), ("scene-6", "c")]
    )
    plan = build(draft_with(claims=claims))
    assert not chains_of(plan)
    assert "checklist_skipped: a dish name is too long for the list" in plan.warnings


def test_no_free_place_draws_nothing_and_warns(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(filtergraph_module, "checklist_candidates", lambda width, height: ())
    plan = build(draft_with())
    assert not chains_of(plan) and not [s for s in plan.staged if s.name.startswith("check_")]
    assert "checklist_skipped: no free place for the list" in plan.warnings


def test_when_text_takes_the_top_and_the_foot_alike_there_is_no_place() -> None:
    draft = draft_with(top_text=(3000, 25000))
    clips = draft.timeline.tracks.video
    overlay = draft.timeline.tracks.text[0].model_copy(
        update={"text": "Chữ ở chân", "start_ms": 3000, "end_ms": 25000, "style": "cta"}
    )
    tracks = draft.timeline.tracks.model_copy(
        update={"text": [*draft.timeline.tracks.text, overlay], "video": clips}
    )
    plan = build(
        draft.model_copy(update={"timeline": draft.timeline.model_copy(update={"tracks": tracks})})
    )
    assert not chains_of(plan)
    assert "checklist_skipped: no free place for the list" in plan.warnings


def test_the_block_stays_at_least_600_ms_after_the_last_tick() -> None:
    assert CHECK_HOLD_MS == 600 and CHECK_FADE_MS == 300
    draft = draft_with()
    clips = list(draft.timeline.tracks.video)
    clips[5] = clips[5].model_copy(update={"source_out_ms": clips[5].source_in_ms + 600})
    tracks = draft.timeline.tracks.model_copy(update={"video": clips})
    short = draft.model_copy(
        update={"timeline": draft.timeline.model_copy(update={"tracks": tracks})}
    )
    graph = build(short).filter_graph
    # the last clip lasts 600 ms from 20000: ticked at 20300, so the block stays until 20900
    assert "enable='between(t,20.3,20.9)'" in graph


# ---------------------------------------------------------------- the service stages the pictures
def test_the_render_service_writes_a_staged_picture_next_to_the_command(tmp_path: Path) -> None:
    import sys
    from types import SimpleNamespace

    from vian_studio.rendering.filtergraph import StagedFile
    from vian_studio.rendering.service import RenderService

    picture = checklist_png(*ARGS)
    plan = SimpleNamespace(
        staged=(StagedFile("check_1.png", data=picture), StagedFile("check_00.txt", text="Cá kho")),
        argv=(
            sys.executable,
            "-c",
            "import sys; sys.exit(0 if open('check_1.png','rb').read(4) == b'\\x89PNG' else 3)",
        ),
        output=tmp_path / "out.mp4",
    )
    service = SimpleNamespace(settings=SimpleNamespace(render_timeout_s=60))
    RenderService._run(service, plan, tmp_path / "work")  # type: ignore[arg-type]
    assert (tmp_path / "work" / "check_1.png").read_bytes() == picture
    assert (tmp_path / "work" / "check_00.txt").read_text(encoding="utf-8") == "Cá kho"
