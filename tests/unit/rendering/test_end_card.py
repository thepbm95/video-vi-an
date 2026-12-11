"""The end card says only what was saved, inside the safe zone, for 2.5 s after the script;
the expected length and QC count it; without a card the graph is exactly the old one."""

from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from tests.helpers.planning import make_bounds
from tests.helpers.timelines import make_draft, make_effect_draft

from vian_studio.config import Settings
from vian_studio.media.ffmpeg import IMAGE_INPUT_ARGS
from vian_studio.planning.effects import END_CARD_MS
from vian_studio.planning.schemas import TimelineDraft
from vian_studio.rendering.end_card import (
    CARD_BACKGROUND,
    INVITE_COLOR,
    EndCardContent,
    plan_end_card,
)
from vian_studio.rendering.filtergraph import (
    ClipAsset,
    FfmpegPlan,
    FilterGraphBuilder,
    MusicInput,
    RenderAssets,
    VoiceoverAsset,
)
from vian_studio.rendering.subtitles import REF_HEIGHT, SAFE_ZONE, ApproxMeasure, TextLayouter

BOUNDS = make_bounds(7)
LAYOUTER = TextLayouter(ApproxMeasure())
SOURCE = Path("C:/data/source.mp4")
FONT = Path("C:/Windows/Fonts/arial.ttf")
MAP = Path("C:/data/brand/map/0123456789abcdef0123456789abcdef.png")
CONTENT = EndCardContent(
    name="Nhà hàng Vị An",
    branches=(
        ("Cơ sở 1", "12 Phố Huế, Hai Bà Trưng, Hà Nội"),
        ("Cơ sở 2", "45 Láng Hạ, Đống Đa, Hà Nội"),
        ("Cơ sở 3", "9 Trần Duy Hưng, Cầu Giấy"),
    ),
    hotline="0912 345 678",
    invite="Ghé Vị An ăn cơm nhà nhé!",
    map_path=MAP,
)


@pytest.fixture
def builder() -> FilterGraphBuilder:
    return FilterGraphBuilder(Settings(_env_file=None, render_fps=30), LAYOUTER)


def build(builder: FilterGraphBuilder, draft: TimelineDraft, **kwargs: Any) -> FfmpegPlan:
    assets = RenderAssets(clips={s: ClipAsset(SOURCE, True) for s in BOUNDS}, font=FONT, **kwargs)
    return builder.build(draft, assets, ffmpeg="ffmpeg", output=Path("out.mp4"))


def with_card(value: bool | None) -> TimelineDraft:
    def edit(raw: dict[str, Any]) -> None:
        if value is not None:
            raw["timeline"]["end_card"] = value

    return make_effect_draft(BOUNDS, edit)


def flat(layout_text: str) -> str:
    return layout_text.replace("\n", " ")


def test_the_card_says_only_what_was_saved_inside_the_safe_zone() -> None:
    layout = plan_end_card(CONTENT, LAYOUTER)
    assert layout.fits, layout.problems
    assert [flat(t.layout.file_text) for t in layout.texts] == [
        "Nhà hàng Vị An",
        "Cơ sở 1: 12 Phố Huế, Hai Bà Trưng, Hà Nội",
        "Cơ sở 2: 45 Láng Hạ, Đống Đa, Hà Nội",  # at most 2 branches
        "Hotline: 0912 345 678",
        "Ghé Vị An ăn cơm nhà nhé!",
    ]
    assert layout.texts[-1].color == INVITE_COLOR
    tops = [t.layout.top for t in layout.texts]
    assert tops == sorted(tops) and tops[0] >= SAFE_ZONE.top
    bottom = REF_HEIGHT - SAFE_ZONE.bottom
    assert all(t.layout.top + t.layout.height <= bottom for t in layout.texts)
    image = layout.image
    assert image is not None and tops[3] < image.top < tops[4]
    assert image.top + image.height <= bottom


def test_missing_optional_fields_leave_their_lines_out() -> None:
    layout = plan_end_card(EndCardContent("Vị An", (("CS1", "1 Phố Huế"),)), LAYOUTER)
    assert [flat(t.layout.file_text) for t in layout.texts] == ["Vị An", "CS1: 1 Phố Huế"]
    assert layout.image is None and layout.fits


def test_the_map_goes_first_when_space_runs_out() -> None:
    long_invite = replace(CONTENT, invite="Ghé Vị An ăn bữa cơm nhà ấm áp cùng gia đình nhé")
    layout = plan_end_card(long_invite, LAYOUTER)
    assert layout.fits and layout.image is None
    assert flat(layout.texts[-1].layout.file_text) == long_invite.invite
    assert layout.map_dropped
    assert not plan_end_card(CONTENT, LAYOUTER).map_dropped
    assert not plan_end_card(replace(long_invite, map_path=None), LAYOUTER).map_dropped


def test_a_card_that_drops_its_map_says_so(builder: FilterGraphBuilder) -> None:
    long_invite = replace(CONTENT, invite="Ghé Vị An ăn bữa cơm nhà ấm áp cùng gia đình nhé")
    plan = build(builder, with_card(True), end_card=long_invite)
    assert plan.end_card_ms == END_CARD_MS and str(MAP) not in plan.argv
    dropped = [w for w in plan.warnings if w.startswith("end_card_map_dropped")]
    assert len(dropped) == 1
    assert not [w for w in plan.warnings if w.startswith(("end_card_skipped", "end_card_invite"))]
    fine = build(builder, with_card(True), end_card=CONTENT)
    assert not [w for w in fine.warnings if w.startswith("end_card_")]


def test_info_that_cannot_fit_is_reported() -> None:
    too_long = replace(CONTENT, branches=(("Cơ sở 1", "Số 1 " * 32),), map_path=None)
    assert not plan_end_card(too_long, LAYOUTER).fits


def test_no_card_means_the_exact_old_command(builder: FilterGraphBuilder) -> None:
    old = build(builder, make_draft(BOUNDS))
    for value in (None, False):
        plan = build(builder, with_card(value), end_card=CONTENT)
        assert (plan.filter_graph, plan.argv) == (old.filter_graph, old.argv)
    unsaved = build(builder, with_card(True))  # card asked for, nothing saved: no card
    assert (unsaved.filter_graph, unsaved.argv) == (old.filter_graph, old.argv)
    assert old.end_card_ms == 0


def test_the_card_follows_the_script_for_two_and_a_half_seconds(
    builder: FilterGraphBuilder,
) -> None:
    plan = build(
        builder,
        with_card(True),
        end_card=CONTENT,
        voiceover=VoiceoverAsset(Path("vo.mp3"), 4000),
        music=MusicInput(Path("music.mp3"), 60_000),
    )
    graph = plan.filter_graph
    assert plan.expected_duration_ms == 28_000 + END_CARD_MS == 30_500
    assert plan.end_card_ms == END_CARD_MS
    assert plan.argv[plan.argv.index("-ar") + 4 : plan.argv.index("-ar") + 6] == ("-t", "30.500")
    assert f"color=c={CARD_BACKGROUND}:s=1080x1920:r=30:d=2.500,format=yuv420p,setsar=1" in graph
    assert "format=yuv420p[vmain]" in graph and "[vmain][vcard]concat=n=2:v=1:a=0[vout]" in graph
    assert "enable='between(t,25.500,28.000)'" in graph  # the CTA stays in the script
    # the map: the last input (7 clips, voice-over, music), read as a PNG and nothing else
    index = plan.argv.index(str(MAP))
    assert plan.argv[index - 1 - len(IMAGE_INPUT_ARGS) : index - 1] == IMAGE_INPUT_ARGS
    assert "image2" not in plan.argv
    assert "[9:v:0]scale=" in graph and "overlay=x=(W-w)/2:" in graph
    assert "eof_action=repeat" in graph
    # the sound lasts to the end of the card and the music fades out over it
    bed = next(chain for chain in graph.split(";") if chain.endswith("[bed]"))
    assert bed.startswith("[ajoin]") and bed.endswith(",apad=whole_dur=30.500[bed]")
    assert "afade=t=out:st=29.000:d=1.5" in graph
    # editorial QC judges the script only: no storyboard frame on the card
    assert len(plan.time_points) == 7 and max(plan.time_points) < 28_000
    card = [f for f in plan.staged if f.name.startswith("card_")]
    expected = [t.layout.file_text for t in plan_end_card(CONTENT, LAYOUTER).texts]
    assert [f.text for f in card] == expected
    assert any(f.name == "font.ttf" for f in plan.staged)


def test_a_card_without_a_map_has_no_image_input(builder: FilterGraphBuilder) -> None:
    plan = build(builder, with_card(True), end_card=replace(CONTENT, map_path=None))
    assert "png_pipe" not in plan.argv and "[vcard]" in plan.filter_graph
    assert "overlay=" not in plan.filter_graph


def test_an_invitation_that_cannot_fit_is_left_off_the_card(builder: FilterGraphBuilder) -> None:
    """The script's CTA may be the invitation; when it makes the card too long (even without
    the map), the card goes without it and keeps the rest (and the map, if it fits again)."""
    wordy = replace(CONTENT, invite=" ".join(["Ghé Vị An ăn cơm nhà nhé"] * 6))
    assert not plan_end_card(wordy, LAYOUTER).fits
    plan = build(builder, with_card(True), end_card=wordy)
    card = [f.text for f in plan.staged if f.name.startswith("card_")]
    without = plan_end_card(replace(CONTENT, invite=None), LAYOUTER)
    assert card == [t.layout.file_text for t in without.texts]
    assert all("Ghé" not in (text or "") for text in card)
    assert str(MAP) in plan.argv and "[vcard]" in plan.filter_graph
    assert plan.end_card_ms == END_CARD_MS
    assert not [w for w in plan.warnings if w.startswith("end_card_skipped")]
    # staff see why their invitation (or the script's CTA) is missing from the card
    dropped = [w for w in plan.warnings if w.startswith("end_card_invite_dropped")]
    assert len(dropped) == 1
    assert not [w for w in plan.warnings if w.startswith("end_card_map_dropped")]  # map is back


def test_a_card_that_cannot_fit_at_all_is_skipped_with_a_warning(
    builder: FilterGraphBuilder,
) -> None:
    too_long = replace(CONTENT, branches=(("Cơ sở 1", "Số 1 " * 32),))
    old = build(builder, make_draft(BOUNDS))
    plan = build(builder, with_card(True), end_card=too_long)  # never raises
    assert (plan.filter_graph, plan.argv) == (old.filter_graph, old.argv)
    assert plan.end_card_ms == 0 and plan.expected_duration_ms == 28_000
    skipped = [w for w in plan.warnings if w.startswith("end_card_skipped")]
    assert len(skipped) == 1 and "safe zone" in skipped[0]


def test_the_card_fades_in_over_300_ms_with_and_without_a_map(builder: FilterGraphBuilder) -> None:
    # from the card's own colour (not the filter's default black: a dark last shot plus a fade
    # from black could add up to a black stretch that technical QC flags)
    fade = f"fade=t=in:st=0:d=0.300:color={CARD_BACKGROUND}"
    with_map = build(builder, with_card(True), end_card=CONTENT)
    without = build(builder, with_card(True), end_card=replace(CONTENT, map_path=None))
    # with a map the fade comes after the overlay, so text and map fade in together
    overlay = next(c for c in with_map.filter_graph.split(";") if c.endswith("[vcard]"))
    assert "overlay=" in overlay and overlay.endswith(f",{fade}[vcard]")
    plain = next(c for c in without.filter_graph.split(";") if c.endswith("[vcard]"))
    assert "drawtext=" in plain and plain.endswith(f",{fade}[vcard]")
    for plan in (with_map, without):
        assert plan.filter_graph.count(fade) == 1
        assert plan.end_card_ms == END_CARD_MS and plan.expected_duration_ms == 30_500


def test_numbered_branch_names_are_normalized_on_the_end_card() -> None:
    mixed = replace(
        CONTENT,
        branches=(
            ("Cơ Sở 1", "145 Hoàng Cầu"),
            ("cơ sở 2", "37 Quang Trung"),
        ),
    )
    layout = plan_end_card(mixed, LAYOUTER)
    assert [flat(t.layout.file_text) for t in layout.texts[1:3]] == [
        "Cơ sở 1: 145 Hoàng Cầu",
        "Cơ sở 2: 37 Quang Trung",
    ]


def test_slow_closeup_at_35s_adds_end_card_after_vmain_without_trimming_body(
    builder: FilterGraphBuilder,
) -> None:
    bounds = make_bounds(9)
    plan_steps = (
        ("hook", 4000),
        *(("detail", 4000),) * 6,
        ("resolution", 3500),
        ("resolution", 3500),
    )
    draft = make_effect_draft(
        bounds,
        lambda raw: raw["timeline"].update(end_card=True),
        video_format="slow_closeup",
        plan=plan_steps,
    )
    assert draft.timeline.duration_ms == 35_000
    assets = RenderAssets(
        clips={s: ClipAsset(SOURCE, True) for s in bounds}, font=FONT, end_card=CONTENT
    )
    plan = builder.build(draft, assets, ffmpeg="ffmpeg", output=Path("out.mp4"))
    assert plan.end_card_ms == END_CARD_MS
    assert plan.expected_duration_ms == 37_500
    assert len(plan.time_points) == 9 and plan.time_points[-1] == 33_250
    assert "[vmain][vcard]concat=n=2:v=1:a=0[vout]" in plan.filter_graph
    vmain_chain = next(c for c in plan.filter_graph.split(";") if c.endswith("[vmain]"))
    vcard_chain = next(c for c in plan.filter_graph.split(";") if c.endswith("[vcard]"))
    assert "drawtext=" in vmain_chain
    assert "between(t,32.500,35.000)" in vmain_chain
    assert "Mâm cơm" not in vcard_chain and "Bạn chọn" not in vcard_chain
