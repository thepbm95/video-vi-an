import hashlib
from pathlib import Path

import pytest
from tests.helpers.planning import make_bounds
from tests.helpers.timelines import make_draft

from vian_studio.config import Settings
from vian_studio.planning.schemas import TimelineDraft
from vian_studio.rendering.filtergraph import (
    ClipAsset,
    FfmpegPlan,
    FilterGraphBuilder,
    FilterGraphError,
    MusicInput,
    RenderAssets,
    RenderQuality,
    VoiceoverAsset,
)
from vian_studio.rendering.subtitles import ApproxMeasure, TextLayouter

SOURCE = Path("C:/data with spaces/it's/source.mp4")  # hostile on purpose; only ever an argv item
FONT = Path("C:/Windows/Fonts/arial.ttf")
VOICE = {
    "enabled": True,
    "script": "Cơm nóng, canh ngọt.",
    "voice_profile_id": None,
    "start_ms": 1000,
    "max_duration_ms": 8000,
}


@pytest.fixture
def settings() -> Settings:
    return Settings(_env_file=None, render_fps=30, render_long_dissolve_ms=300)


@pytest.fixture
def builder(settings: Settings) -> FilterGraphBuilder:
    return FilterGraphBuilder(settings, TextLayouter(ApproxMeasure()))


def draft_and_assets(
    *, has_audio: bool = True, voice: bool = False, music: bool = False, **kwargs: object
) -> tuple[TimelineDraft, RenderAssets]:
    bounds = make_bounds(7)
    draft = make_draft(bounds, **kwargs)  # type: ignore[arg-type]
    assets = RenderAssets(
        clips={scene_id: ClipAsset(SOURCE, has_audio) for scene_id in bounds},
        voiceover=VoiceoverAsset(Path("vo.mp3"), 4000) if voice else None,
        music=MusicInput(Path("music.mp3"), 60_000) if music else None,
        font=FONT,
    )
    return draft, assets


def build(
    builder: FilterGraphBuilder,
    draft: TimelineDraft,
    assets: RenderAssets,
    quality: RenderQuality = RenderQuality.REVIEW,
) -> FfmpegPlan:
    return builder.build(draft, assets, quality=quality, ffmpeg="ffmpeg", output=Path("out.mp4"))


def test_the_plan_is_an_argument_list_with_one_seek_per_clip(builder: FilterGraphBuilder) -> None:
    draft, assets = draft_and_assets()
    plan = build(builder, draft, assets)

    assert isinstance(plan.argv, tuple) and all(isinstance(part, str) for part in plan.argv)
    assert plan.argv[0] == "ffmpeg" and plan.argv[-1] == "out.mp4"
    clips = draft.timeline.tracks.video
    assert plan.argv.count("-i") == len(clips)
    first = plan.argv.index("-i")
    assert (
        plan.argv[first - 4 : first + 2]
        == (
            "-ss",
            f"{clips[0].source_in_ms / 1000:.3f}",
            "-t",
            f"{clips[0].duration_ms / 1000:.3f}",
            "-i",
            str(SOURCE),
        )[:6]
    )
    assert plan.argv[plan.argv.index("-map") + 1] == "[vout]"
    assert "libx264" in plan.argv and "aac" in plan.argv and "yuv420p" in plan.argv


def test_hard_cut_is_the_default_and_joins_everything_with_one_concat(
    builder: FilterGraphBuilder,
) -> None:
    draft, assets = draft_and_assets()
    plan = build(builder, draft, assets)
    assert "concat=n=7:v=1:a=1" in plan.filter_graph
    assert "xfade" not in plan.filter_graph and "acrossfade" not in plan.filter_graph
    assert plan.expected_duration_ms == draft.timeline.duration_ms == 28_000
    assert len(plan.time_points) == 7
    assert plan.time_points[0] == 1_000 and plan.time_points == tuple(sorted(plan.time_points))


def test_a_dissolve_overlaps_the_two_clips_and_keeps_the_planned_length(
    builder: FilterGraphBuilder,
) -> None:
    draft, assets = draft_and_assets()
    clips = draft.timeline.tracks.video
    changed = draft.model_copy(deep=True)
    changed.timeline.tracks.video[2] = clips[2].model_copy(update={"transition_out": "dissolve"})
    plan = build(builder, changed, assets)
    assert "xfade=transition=fade:duration=0.300" in plan.filter_graph
    assert "acrossfade=d=0.300" in plan.filter_graph
    assert plan.expected_duration_ms == 28_000  # the outgoing clip is 300 ms longer instead


def test_output_size_follows_the_quality(builder: FilterGraphBuilder) -> None:
    draft, assets = draft_and_assets()
    review = build(builder, draft, assets, RenderQuality.REVIEW)
    preview = build(builder, draft, assets, RenderQuality.PREVIEW)
    assert (
        "scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920" in review.filter_graph
    )
    assert "scale=540:960:force_original_aspect_ratio=increase,crop=540:960" in preview.filter_graph
    assert "-crf" in preview.argv and preview.argv[preview.argv.index("-crf") + 1] == "30"
    assert review.argv[review.argv.index("-r") + 1] == "30"


def test_a_source_without_audio_gets_silence_instead_of_a_missing_input(
    builder: FilterGraphBuilder,
) -> None:
    draft, assets = draft_and_assets(has_audio=False)
    plan = build(builder, draft, assets)
    assert plan.filter_graph.count("anullsrc=") == 7
    assert ":a:0]" not in plan.filter_graph  # no audio stream is ever referenced


def test_source_audio_can_be_switched_off_by_the_plan(builder: FilterGraphBuilder) -> None:
    draft, assets = draft_and_assets()
    muted = draft.model_copy(deep=True)
    muted.timeline.tracks.audio.keep_source_audio = False
    graph = build(builder, muted, assets).filter_graph
    assert graph.count("anullsrc=") == 1 and "[ajoin]" not in graph and ":a:0]" not in graph


def test_optional_voiceover_ducks_the_source_audio_when_the_plan_asks(
    builder: FilterGraphBuilder,
) -> None:
    draft, assets = draft_and_assets(voice=True, voiceover=VOICE)
    plan = build(builder, draft, assets)
    assert plan.has_voiceover and plan.ducking
    assert "adelay=1000|1000" in plan.filter_graph
    assert "sidechaincompress" in plan.filter_graph
    assert "amix=inputs=2" in plan.filter_graph
    assert "vo.mp3" in plan.argv

    not_ducked = draft.model_copy(deep=True)
    not_ducked.timeline.tracks.audio.ducking = False
    plain = build(builder, not_ducked, assets)
    assert plain.has_voiceover and not plain.ducking
    assert "sidechaincompress" not in plain.filter_graph

    without = build(builder, draft, RenderAssets(assets.clips, None, None, FONT))
    assert not without.has_voiceover and "adelay" not in without.filter_graph
    assert "amix" not in without.filter_graph


def test_music_is_looped_quiet_and_ducked_under_the_voiceover(
    builder: FilterGraphBuilder,
) -> None:
    draft, assets = draft_and_assets(voice=True, music=True, voiceover=VOICE)
    plan = build(builder, draft, assets)
    assert plan.has_music
    index = plan.argv.index("music.mp3")
    assert plan.argv[index - 3 : index] == ("-stream_loop", "-1", "-i")
    assert "loudnorm=I=-28" in plan.filter_graph  # well under the -16 LUFS source/voice
    assert plan.filter_graph.count("sidechaincompress") == 2  # source bed and music
    assert "amix=inputs=3" in plan.filter_graph
    assert "alimiter" in plan.filter_graph  # no clipping at the end of the chain


@pytest.fixture
def muting() -> FilterGraphBuilder:
    return FilterGraphBuilder(
        Settings(
            _env_file=None, render_fps=30, render_source_audio="mute", render_long_dissolve_ms=300
        ),
        TextLayouter(ApproxMeasure()),
    )


def test_muting_source_audio_leaves_no_source_audio_in_the_graph(
    muting: FilterGraphBuilder,
) -> None:
    draft, assets = draft_and_assets(music=True)  # the plan itself says keep_source_audio=True
    assert draft.timeline.tracks.audio.keep_source_audio
    plan = muting.build(draft, assets, ffmpeg="ffmpeg", output=Path("out.mp4"))
    graph = plan.filter_graph
    assert ":a:0]" not in graph.replace("[7:a:0]", "")  # only the music input is ever read
    assert "[7:a:0]" in graph
    assert "anullsrc" not in graph and "[ajoin]" not in graph and "[bed" not in graph
    assert "concat=n=7:v=1:a=0" in graph
    assert graph.count("loudnorm") == 1  # the music only, never the source
    assert plan.has_music and not plan.has_voiceover and not plan.ducking
    assert "amix" not in graph


def test_muted_music_on_its_own_is_louder_than_a_bed_under_speech(
    muting: FilterGraphBuilder,
) -> None:
    draft, assets = draft_and_assets(music=True)
    alone = muting.build(draft, assets, ffmpeg="ffmpeg", output=Path("o.mp4")).filter_graph
    assert "loudnorm=I=-18" in alone
    draft, assets = draft_and_assets(music=True, voice=True, voiceover=VOICE)
    with_voice = muting.build(draft, assets, ffmpeg="ffmpeg", output=Path("o.mp4")).filter_graph
    assert "loudnorm=I=-22" in with_voice


def test_muted_with_nothing_else_renders_a_silent_track_of_the_right_length(
    muting: FilterGraphBuilder,
) -> None:
    draft, assets = draft_and_assets(has_audio=False)
    plan = muting.build(draft, assets, ffmpeg="ffmpeg", output=Path("o.mp4"))
    assert plan.filter_graph.count("anullsrc=") == 1
    assert "d=28.000" in plan.filter_graph and "[aout]" in plan.filter_graph
    assert "loudnorm" not in plan.filter_graph


def test_muted_voiceover_alone_is_not_ducked_and_music_plus_voice_ducks_only_the_music(
    muting: FilterGraphBuilder,
) -> None:
    draft, assets = draft_and_assets(voice=True, voiceover=VOICE)
    only_voice = muting.build(draft, assets, ffmpeg="ffmpeg", output=Path("o.mp4"))
    assert only_voice.has_voiceover and not only_voice.ducking
    assert "sidechaincompress" not in only_voice.filter_graph
    assert "adelay=1000|1000" in only_voice.filter_graph

    draft, assets = draft_and_assets(music=True, voice=True, voiceover=VOICE)
    both = muting.build(draft, assets, ffmpeg="ffmpeg", output=Path("o.mp4"))
    assert both.ducking and both.filter_graph.count("sidechaincompress") == 1
    assert "amix=inputs=2" in both.filter_graph
    assert "[bed" not in both.filter_graph


def test_muted_dissolve_crossfades_the_picture_only(muting: FilterGraphBuilder) -> None:
    draft, assets = draft_and_assets(music=True)
    clips = draft.timeline.tracks.video
    changed = draft.model_copy(deep=True)
    changed.timeline.tracks.video[2] = clips[2].model_copy(update={"transition_out": "dissolve"})
    plan = muting.build(changed, assets, ffmpeg="ffmpeg", output=Path("o.mp4"))
    assert "xfade=transition=fade" in plan.filter_graph
    assert "acrossfade" not in plan.filter_graph
    assert plan.expected_duration_ms == 28_000


def test_the_default_policy_still_keeps_source_audio(builder: FilterGraphBuilder) -> None:
    draft, assets = draft_and_assets(music=True)
    plan = build(builder, draft, assets)
    assert "concat=n=7:v=1:a=1" in plan.filter_graph and "[bed]" in plan.filter_graph


def test_untrusted_overlay_text_never_reaches_the_command_or_the_graph(
    builder: FilterGraphBuilder,
) -> None:
    hostile = "100% %{metadata:x} it's ;[a], \\ $(rm)"
    draft, assets = draft_and_assets()
    changed = draft.model_copy(deep=True)
    changed.timeline.tracks.text[1] = changed.timeline.tracks.text[1].model_copy(
        update={"text": hostile}
    )
    plan = build(builder, changed, assets)
    everything = " ".join(plan.argv) + plan.filter_graph
    for piece in ("%{metadata:x}", "it's ;[a]", "$(rm)", "100%"):
        assert piece not in everything
    staged = {item.name: item for item in plan.staged}
    assert staged["overlay_01.txt"].text == "\n".join(plan.layouts[1].lines)
    assert "%{metadata:x}" in (staged["overlay_01.txt"].text or "")
    assert "textfile=overlay_01.txt" in plan.filter_graph
    assert "expansion=none" in plan.filter_graph
    assert staged["font.ttf"].copy_from == FONT
    # only bare, fixed file names appear in the graph: no path, no drive colon, no backslash
    assert "\\" not in plan.filter_graph and ":/" not in plan.filter_graph


def test_the_hook_overlay_is_timed_and_positioned_inside_the_frame(
    builder: FilterGraphBuilder,
) -> None:
    draft, assets = draft_and_assets()
    plan = build(builder, draft, assets)
    assert "enable='between(t,0.000,2.000)'" in plan.filter_graph
    assert "x=(w-text_w)/2" in plan.filter_graph
    assert "-text_h" in plan.filter_graph  # the cta is anchored to a bottom edge


def test_both_crop_modes_are_the_same_centre_crop_and_neither_warns(
    builder: FilterGraphBuilder, caplog: pytest.LogCaptureFixture
) -> None:
    draft, assets = draft_and_assets()
    assert {c.crop_mode for c in draft.timeline.tracks.video} == {"smart_9_16"}
    with caplog.at_level("WARNING"):
        plan = build(builder, draft, assets)
    assert plan.warnings == ()
    assert not any("smart_9_16" in record.getMessage() for record in caplog.records)

    centre = draft.model_copy(deep=True)
    centre.timeline.tracks.video = [
        clip.model_copy(update={"crop_mode": "center_9_16"})
        for clip in centre.timeline.tracks.video
    ]
    other = build(builder, centre, assets)
    assert other.warnings == ()
    assert other.filter_graph == plan.filter_graph


def test_a_missing_source_or_font_is_a_plan_error_not_a_bad_command(
    builder: FilterGraphBuilder,
) -> None:
    draft, assets = draft_and_assets()
    clips = dict(assets.clips)
    clips.pop("scene-3")
    with pytest.raises(FilterGraphError, match="scene-3"):
        build(builder, draft, RenderAssets(clips, None, None, FONT))
    with pytest.raises(FilterGraphError, match="font"):
        build(builder, draft, RenderAssets(assets.clips, None, None, None))


def test_text_that_cannot_fit_the_safe_zone_is_refused(builder: FilterGraphBuilder) -> None:
    draft, assets = draft_and_assets()
    changed = draft.model_copy(deep=True)
    changed.timeline.tracks.text[1] = changed.timeline.tracks.text[1].model_copy(
        update={"text": "x" * 90}
    )
    with pytest.raises(FilterGraphError, match="safe zone"):
        build(builder, changed, assets)


def test_the_plan_is_deterministic(builder: FilterGraphBuilder) -> None:
    draft, assets = draft_and_assets(voice=True, music=True, voiceover=VOICE)
    assert build(builder, draft, assets) == build(builder, draft, assets)


@pytest.mark.parametrize(
    ("transition", "xfade"),
    [("dissolve", "fade"), ("fade_black", "fadeblack"), ("slide", "slideleft"), ("zoom", "zoomin")],
)
def test_each_soft_transition_is_an_ffmpeg_xfade(
    builder: FilterGraphBuilder, transition: str, xfade: str
) -> None:
    draft, assets = draft_and_assets()
    changed = draft.model_copy(deep=True)
    clips = changed.timeline.tracks.video
    clips[2] = clips[2].model_copy(update={"transition_out": transition})
    plan = build(builder, changed, assets)
    assert f"xfade=transition={xfade}:duration=0.300" in plan.filter_graph
    assert plan.expected_duration_ms == 28_000


def test_a_match_cut_stays_a_hard_cut(builder: FilterGraphBuilder) -> None:
    draft, assets = draft_and_assets()
    changed = draft.model_copy(deep=True)
    clips = changed.timeline.tracks.video
    clips[2] = clips[2].model_copy(update={"transition_out": "match_cut"})
    plan = build(builder, changed, assets)
    assert "xfade" not in plan.filter_graph and plan.expected_duration_ms == 28_000


def test_a_middle_overlay_is_centred_on_its_line(builder: FilterGraphBuilder) -> None:
    draft, assets = draft_and_assets()
    changed = draft.model_copy(deep=True)
    changed.timeline.tracks.text[1] = changed.timeline.tracks.text[1].model_copy(
        update={"position": "middle"}
    )
    plan = build(builder, changed, assets)
    assert plan.layouts[1].anchor == "center"
    assert ":y=960-text_h/2:" in plan.filter_graph


# sha256 of the filtergraph that the code BEFORE the xfade/position change built for the
# old-timeline fixture below (cut, match_cut; no overlay position). It must never move.
LEGACY_CUT_FILTER_GRAPH_SHA256 = "92836b5f2755e0341c0173553e3832b9478d65d05800dfb320bdcfe3aab162b8"
# The same fixture with two dissolves. Before the planned-length fix it hashed to
# d3dea827b65ce976763fabff3f3ab49e849557f71e067b9e0d2ccedecb8dec74 (a video 600 ms short of the
# plan); now the clip before each dissolve is 300 ms longer and nothing else moves.
LEGACY_DISSOLVE_FILTER_GRAPH_SHA256 = (
    "5f741c4c2d1264b0a82edbbce2bf070577382c4baa90f68640010c9f3037ca4b"
)


def legacy_fixture(*dissolves: int) -> tuple[TimelineDraft, RenderAssets]:
    draft, assets = draft_and_assets(voice=True, music=True)
    changed = draft.model_copy(deep=True)
    clips = changed.timeline.tracks.video
    changes = [(1, "match_cut"), *((index, "dissolve") for index in dissolves)]
    for index, transition in changes:
        clips[index] = clips[index].model_copy(update={"transition_out": transition})
    assert all(overlay.position is None for overlay in changed.timeline.tracks.text)
    return changed, assets


def test_an_old_timeline_renders_the_exact_same_filtergraph_as_before(
    builder: FilterGraphBuilder,
) -> None:
    plan = build(builder, *legacy_fixture())
    digest = hashlib.sha256(plan.filter_graph.encode("utf-8")).hexdigest()
    assert digest == LEGACY_CUT_FILTER_GRAPH_SHA256


def test_an_old_timeline_with_dissolves_changes_only_by_the_longer_outgoing_clips(
    builder: FilterGraphBuilder,
) -> None:
    draft, assets = legacy_fixture(2, 4)
    plan = build(builder, draft, assets)
    digest = hashlib.sha256(plan.filter_graph.encode("utf-8")).hexdigest()
    assert digest == LEGACY_DISSOLVE_FILTER_GRAPH_SHA256
    assert plan.expected_duration_ms == draft.timeline.duration_ms == 28_000


# ---------------------------------------------------------------- planned length (transitions)


def with_transitions(draft: TimelineDraft, transition: str, *indexes: int) -> TimelineDraft:
    changed = draft.model_copy(deep=True)
    clips = changed.timeline.tracks.video
    for index in indexes or range(len(clips) - 1):
        clips[index] = clips[index].model_copy(update={"transition_out": transition})
    return changed


def readable(assets: RenderAssets, until: dict[str, int] | int) -> RenderAssets:
    """The same assets, each scene readable up to `until` ms of its source."""
    limits = until if isinstance(until, dict) else dict.fromkeys(assets.clips, until)
    clips = {
        scene_id: ClipAsset(asset.source, asset.has_audio, limits.get(scene_id))
        for scene_id, asset in assets.clips.items()
    }
    return RenderAssets(clips, assets.voiceover, assets.music, assets.font)


def input_lengths(plan: FfmpegPlan) -> list[str]:
    """The `-t` of every clip input, in order."""
    return [plan.argv[i + 1] for i, part in enumerate(plan.argv) if part == "-t"][:-1]


def test_the_clip_before_a_soft_transition_reads_its_overlap_further_into_the_scene(
    builder: FilterGraphBuilder,
) -> None:
    draft, assets = draft_and_assets()
    changed = with_transitions(draft, "dissolve", 2)
    clips = changed.timeline.tracks.video
    assert clips[2].source_out_ms == 15_000  # the scene runs 10-16 s: 1 s left to read
    plan = build(builder, changed, readable(assets, 16_000))

    lengths = input_lengths(plan)
    assert lengths[2] == "5.300"
    assert lengths[:2] + lengths[3:] == [
        f"{c.duration_ms / 1000:.3f}" for c in clips if c != clips[2]
    ]
    assert "trim=duration=5.300,setpts" in plan.filter_graph
    # the picture is read, not frozen: every clip keeps the 1 s safety pad only
    assert plan.filter_graph.count("tpad=stop_mode=clone:stop_duration=1,") == 7
    # the next clip starts exactly where the plan puts it, so does the sound
    assert f"offset={clips[3].timeline_in_ms / 1000:.3f}" in plan.filter_graph
    assert "apad=whole_dur=5.300,atrim=duration=5.300" in plan.filter_graph
    assert plan.expected_duration_ms == 28_000
    assert plan.argv[plan.argv.index("-t", plan.argv.index("-filter_complex")) + 1] == "28.000"


def test_a_clip_at_the_end_of_its_scene_never_holds_its_last_frame(
    builder: FilterGraphBuilder,
) -> None:
    # Was: held its last frame for the 300 ms overlap (a visible freeze). Now the overlap is the
    # footage that is left (test_soft_transition_overlap.py has the full set of cases).
    draft, assets = draft_and_assets()
    changed = with_transitions(draft, "zoom", 2)
    end = changed.timeline.tracks.video[2].source_out_ms
    plan = build(builder, changed, readable(assets, end))  # nothing left after source_out
    assert input_lengths(plan)[2] == "5.000"  # never past the scene's end
    assert "stop_duration=1." not in plan.filter_graph  # nothing held: a hard cut
    assert "trim=duration=5.000,setpts" in plan.filter_graph
    assert "xfade" not in plan.filter_graph and "concat=n=7:v=1:a=1" in plan.filter_graph
    assert plan.expected_duration_ms == 28_000

    partly = build(builder, changed, readable(assets, end + 100))
    assert input_lengths(partly)[2] == "5.100"
    assert "stop_duration=1." not in partly.filter_graph
    assert "trim=duration=5.100,setpts" in partly.filter_graph
    assert "xfade=transition=zoomin:duration=0.100:offset=11.000" in partly.filter_graph
    assert partly.expected_duration_ms == 28_000


def test_without_known_bounds_the_overlap_is_a_held_frame(builder: FilterGraphBuilder) -> None:
    draft, assets = draft_and_assets()  # ClipAsset without readable_until_ms
    plan = build(builder, with_transitions(draft, "slide", 2), assets)
    assert input_lengths(plan)[2] == "5.000"
    assert "tpad=stop_mode=clone:stop_duration=1.300," in plan.filter_graph


def test_planned_text_times_and_storyboard_points_map_one_to_one_onto_the_render(
    builder: FilterGraphBuilder,
) -> None:
    draft, assets = draft_and_assets()
    changed = with_transitions(draft, "dissolve")
    plan = build(builder, changed, readable(assets, 16_000))
    clips = changed.timeline.tracks.video
    assert plan.time_points == tuple(c.timeline_in_ms + c.duration_ms // 2 for c in clips)
    for clip in clips[1:]:
        assert f"offset={clip.timeline_in_ms / 1000:.3f}" in plan.filter_graph
    cta = changed.timeline.tracks.text[-1]
    assert f"between(t,{cta.start_ms / 1000:.3f},{cta.end_ms / 1000:.3f})" in plan.filter_graph


def test_a_fast_montage_of_zooms_lasts_as_planned_and_keeps_its_cta(
    builder: FilterGraphBuilder,
) -> None:
    bounds = make_bounds(16)
    draft = with_transitions(make_draft(bounds, video_format="fast_montage"), "zoom")
    assets = RenderAssets({s: ClipAsset(SOURCE, True, 16_000) for s in bounds}, font=FONT)
    plan = build(builder, draft, assets)
    assert draft.timeline.duration_ms == 16_000
    assert plan.filter_graph.count("xfade=transition=zoomin") == 15
    assert plan.expected_duration_ms == 16_000  # was 11 500: under the 13.5 s QC minimum
    assert "between(t,13.500,16.000)" in plan.filter_graph  # was clamped to 11.500-11.500
    assert plan.time_points[-1] == 15_500
