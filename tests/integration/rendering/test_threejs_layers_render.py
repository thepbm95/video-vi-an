"""Real FFmpeg: the 3D taps cut the right frames from the clips' own chains, and the render reads
rendered layers in the right place (task J2). The browser is not needed: every layer here is an
"identity" effect made by FFmpeg from the tapped frames themselves (a transition that is A's
lead-in then B's frames, a logo layer that is the clip's own frames, a black screen layer, a
transparent alpha layer). With those the render must be, frame for frame, the same video with
hard cuts and no overlay: any frame the taps cut one too early or late, or a layer placed off its
window, shows up as a moving-pattern mismatch."""

import subprocess
from pathlib import Path

import pytest
from tests.helpers.media_factory import ffmpeg_binary
from tests.helpers.planning import make_bounds
from tests.helpers.timelines import make_draft
from tests.integration.rendering.test_transitions_render import (
    gray_frames,
    mean_difference,
    render,
)

from vian_studio.config import Settings
from vian_studio.planning.schemas import TimelineDraft
from vian_studio.rendering.filtergraph import (
    ClipAsset,
    FilterGraphBuilder,
    RenderAssets,
    RenderQuality,
)
from vian_studio.rendering.subtitles import find_font
from vian_studio.rendering.threejs.graph import TAP_VIDEO, SceneCues, Site, TapPlan, ThreeJsLayer
from vian_studio.rendering.threejs.stage import _OPAQUE_FILTER

FPS = 30
SIZE = "540x960"  # the preview profile
# what the stage does with jpeg frames (rendering/threejs/stage.py): BT.601 full -> BT.709 limited
OPAQUE = _OPAQUE_FILTER
TAGS = (
    "-colorspace",
    "bt709",
    "-color_primaries",
    "bt709",
    "-color_trc",
    "bt709",
    "-color_range",
    "tv",
)


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    settings = Settings(  # type: ignore[call-arg]
        _env_file=None,
        data_root=tmp_path / "data",
        render_fps=FPS,
        render_threejs=True,
        render_steam=True,
    )
    if find_font(settings) is None:
        pytest.skip("no system font with Vietnamese support")
    return settings


def bt709_source(path: Path, hz: int, *, negate: bool = False) -> Path:
    """21 s of the moving `testsrc2` pattern with a tone, tagged BT.709 limited range like the
    library's phone clips (137 of 138 sources): the 3D layers are encoded BT.709 too."""
    pattern = f"testsrc2=s=160x120:r={FPS}:d=21" + (",negate" if negate else "")
    run([
        ffmpeg_binary(), "-nostdin", "-hide_banner", "-loglevel", "error", "-y",
        "-f", "lavfi", "-i", pattern,
        "-f", "lavfi", "-i", f"sine=frequency={hz}:sample_rate=44100:duration=21",
        "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-g", str(FPS),
        "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709",
        "-color_range", "tv", "-c:a", "aac", "-b:a", "64k", "-shortest", str(path),
    ])  # fmt: skip
    return path


def run(args: list[str], cwd: Path | None = None) -> None:
    result = subprocess.run(args, cwd=cwd, capture_output=True, timeout=120)
    assert result.returncode == 0, result.stderr.decode("utf-8", "replace")[-2000:]


def count_frames(path: Path) -> int:
    result = subprocess.run(
        [ffmpeg_binary(), "-nostdin", "-i", str(path), "-map", "0:v:0", "-f", "null", "-"],
        capture_output=True,
        timeout=60,
        check=True,
    )
    text = result.stderr.decode("utf-8", "replace")
    return int(text.rsplit("frame=", 1)[1].split()[0])


def encode(pattern: str, out: Path, *extra: str) -> Path:
    ff = ffmpeg_binary()
    run([ff, "-nostdin", "-loglevel", "error", "-y", *extra, "-framerate", str(FPS), "-i", pattern,
         "-vf", OPAQUE, "-c:v", "libx264", "-crf", "12", "-pix_fmt", "yuv420p", *TAGS,
         str(out)])  # fmt: skip
    return out


def identity_layer(tap: TapPlan, folder: Path) -> Path:
    """The layer a do-nothing effect would render from what the tap wrote."""
    site, ff = tap.site, ffmpeg_binary()
    if site.kind == "transition":  # A's lead-in, then B: a hard cut at B's planned start
        a, b = folder / "a", folder / "b"
        files = [*sorted(a.glob("f*.jpg"))[: site.lead], *sorted(b.glob("f*.jpg"))]
        joined = folder / "joined"
        joined.mkdir()
        for k, file in enumerate(files):
            (joined / f"f{k + 1:04d}.jpg").write_bytes(file.read_bytes())
        return encode(str(joined / "f%04d.jpg"), folder / "layer.mp4")
    if site.effect == "logo3d":  # the clip's own frames
        return encode(str(folder / "a" / "f%04d.jpg"), folder / "layer.mp4")
    seconds = f"{site.frames / FPS:.3f}"
    if site.effect == "sparks2":  # black: screen-blending it changes nothing
        out = folder / "layer.mp4"
        run([ff, "-nostdin", "-loglevel", "error", "-y", "-f", "lavfi",
             "-i", f"color=c=black:s={SIZE}:r={FPS}:d={seconds}",
             "-c:v", "libx264", "-pix_fmt", "yuv420p", *TAGS, str(out)])  # fmt: skip
        return out
    out = folder / "layer.mov"  # steam3: fully transparent
    run([ff, "-nostdin", "-loglevel", "error", "-y", "-f", "lavfi",
         "-i", f"color=c=black@0:s={SIZE}:r={FPS}:d={seconds},format=rgba",
         "-c:v", "qtrle", "-pix_fmt", "argb", str(out)])  # fmt: skip
    return out


def marked(draft: TimelineDraft) -> TimelineDraft:
    changed = draft.model_copy(deep=True)
    video = changed.timeline.tracks.video
    video[2] = video[2].model_copy(update={"transition_3d": "swirl"})
    video[4] = video[4].model_copy(update={"overlay_3d": "logo3d"})
    video[5] = video[5].model_copy(update={"overlay_3d": "sparks2"})
    video[1] = video[1].model_copy(update={"overlay_3d": "steam3"})
    return changed


def test_identity_layers_render_the_plain_video(tmp_path: Path, settings: Settings) -> None:
    one = bt709_source(tmp_path / "a.mp4", 440)
    two = bt709_source(tmp_path / "b.mp4", 660, negate=True)
    bounds = make_bounds(7)
    draft = make_draft(bounds)
    cues = {
        "scene-6": SceneCues(fire=True),
        "scene-2": SceneCues(steam_at=(0.5, 0.5)),
    }
    assets = RenderAssets(
        clips={s: ClipAsset(one if n % 2 else two, True) for n, s in enumerate(bounds)},
        font=find_font(settings),
        scene_cues=cues,
    )
    builder = FilterGraphBuilder(settings)
    taps, warnings = builder.threejs_taps(
        marked(draft), assets, quality=RenderQuality.PREVIEW, ffmpeg=ffmpeg_binary()
    )
    assert warnings == []
    assert [(t.site.kind, t.site.effect) for t in taps] == [
        ("transition", "swirl"),
        ("overlay", "steam3"),
        ("overlay", "logo3d"),
        ("overlay", "sparks2"),
    ]
    layers: list[ThreeJsLayer] = []
    for number, tap in enumerate(taps):
        folder = tmp_path / f"site{number}"
        folder.mkdir()
        for name in tap.dirs:
            (folder / name).mkdir()
        run(list(tap.argv), cwd=folder)
        site: Site = tap.site
        if site.kind == "transition":
            assert len(list((folder / "a").glob("f*.jpg"))) == site.lead + site.overlap
            assert len(list((folder / "b").glob("f*.jpg"))) == site.overlap + site.settle
        elif site.effect == "logo3d":
            assert len(list((folder / "a").glob("f*.jpg"))) == site.frames
        else:
            assert count_frames(folder / TAP_VIDEO) == site.frames
        layers.append(ThreeJsLayer(site, identity_layer(tap, folder)))

    with_3d = render(
        settings,
        marked(draft),
        RenderAssets(**{**assets.__dict__, "threejs": tuple(layers)}),
        tmp_path / "w1",
        tmp_path / "3d.mp4",
    )
    plain = render(settings, draft, assets, tmp_path / "w2", tmp_path / "plain.mp4")
    assert with_3d.warnings == () and "tt3_t" in with_3d.filter_graph
    assert with_3d.expected_duration_ms == plain.expected_duration_ms == 28_000
    count = 28_000 * FPS // 1000
    assert count_frames(tmp_path / "3d.mp4") == count_frames(tmp_path / "plain.mp4") == count
    ours, theirs = (
        gray_frames(tmp_path / "3d.mp4", 0, count),
        gray_frames(tmp_path / "plain.mp4", 0, count),
    )
    worst = max(
        (mean_difference(a, b), n) for n, (a, b) in enumerate(zip(ours, theirs, strict=True))
    )
    off = [
        n for n, (a, b) in enumerate(zip(ours, theirs, strict=True)) if mean_difference(a, b) >= 4
    ]
    assert worst[0] < 4.0, (worst, off[:40])  # jpeg round trip only; a frame slip is far above
