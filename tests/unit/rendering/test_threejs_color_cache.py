"""J2-fix: a 3D site on a source that is not BT.709 limited is left out (with the reason), and a
rendered 3D layer is cached by what makes it (page params, the frames cut, the size, the page
version), so the preview and the review render it once and a second render reads it back."""

from collections.abc import Sequence
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from tests.unit.rendering.test_filtergraph import draft_and_assets
from tests.unit.rendering.test_threejs_graph import FPS, builder, with_3d

from vian_studio.config import Settings
from vian_studio.media.probe import MediaInfo, parse_probe_output
from vian_studio.rendering.filtergraph import RenderQuality
from vian_studio.rendering.threejs.graph import NOT_BT709, SceneCues, color_issue
from vian_studio.rendering.threejs.layers import layer_cache_dir, page_version, render_layers
from vian_studio.rendering.threejs.stage import StageJob, StageRenderError, StageResult

STANDARD = {"pix_fmt": "yuv420p", "color_range": "tv", "color_space": "bt709",
            "color_transfer": "bt709", "color_primaries": "bt709"}  # fmt: skip


def info(**tags: str) -> MediaInfo:
    stream = {"codec_type": "video", "codec_name": "h264", "width": 1080, "height": 1920,
              "r_frame_rate": "30/1", "avg_frame_rate": "30/1", "duration": "5.0",
              **tags}  # fmt: skip
    return parse_probe_output({"streams": [stream], "format": {"duration": "5.0"}}, "clip.mp4")


# ------------------------------------------------------------------ (1) colour
def test_the_probe_keeps_the_colour_tags_and_none_when_absent() -> None:
    tagged = info(**STANDARD)
    assert (tagged.pix_fmt, tagged.color_range, tagged.color_space) == ("yuv420p", "tv", "bt709")
    assert (tagged.color_transfer, tagged.color_primaries) == ("bt709", "bt709")
    bare = info()
    assert bare.pix_fmt is None and bare.color_primaries is None and bare.color_range is None


def test_only_a_bt709_limited_source_is_fit_for_3d() -> None:
    assert color_issue(info(**STANDARD)) is None  # the studio's clips
    assert color_issue(info(pix_fmt="yuv420p")) is None  # untagged, as they are: taken as BT.709
    assert color_issue(info(pix_fmt="yuv420p", color_space="unknown")) is None
    # Display P3 primaries (3 clips of the library): allowed, the render never converts primaries
    assert color_issue(info(**{**STANDARD, "color_primaries": "smpte432"})) is None
    matrix = color_issue(info(**{**STANDARD, "color_space": "bt2020nc"}))
    assert matrix is not None and matrix.startswith(NOT_BT709) and "bt2020nc" in matrix
    jpeg = color_issue(
        info(pix_fmt="yuvj444p", color_range="pc", color_space="bt470bg",
             color_transfer="smpte170m", color_primaries="bt470bg")
    )  # fmt: skip
    assert jpeg is not None and "bt470bg" in jpeg and "pc" in jpeg
    hdr = color_issue(info(**{**STANDARD, "color_transfer": "arib-std-b67"}))
    assert hdr is not None and "arib-std-b67" in hdr
    # tags unknown and the picture unlike the studio's clips: not taken as BT.709
    odd = color_issue(info(pix_fmt="yuv422p10le"))
    assert odd is not None and "yuv422p10le" in odd
    assert NOT_BT709 == "Nguồn không phải BT.709"


def test_a_site_on_a_source_that_is_not_bt709_is_left_out_with_the_reason() -> None:
    draft, assets = draft_and_assets()
    marked = with_3d(
        draft,
        transition_3d={"1": "curl", "2": "swirl", "4": "particles"},
        overlay_3d={"1": "logo3d", "3": "carousel", "5": "sparks2"},
    )
    why = f"{NOT_BT709} (color_space=bt2020nc)"
    off = {"scene-3": why, "scene-6": why}  # clip 2 (A of swirl, B of curl), clip 5
    cues = {"scene-6": SceneCues(fire=True)}
    on = builder(render_threejs=True)
    sites, warnings = on.threejs_sites(marked, replace(assets, color_off=off, scene_cues=cues), FPS)
    assert [(s.effect, s.clip) for s in sites] == [("logo3d", 1), ("carousel", 3)]
    assert warnings == [
        f"threejs_skipped: clip 1 curl: {why}; drawn without it",
        f"threejs_skipped: clip 2 swirl: {why}; drawn without it",
        f"threejs_skipped: clip 4 particles: {why}; drawn without it",
        f"threejs_skipped: clip 5 sparks2: {why}; drawn without it",
    ]
    # the carousel's cards are never cut from such a source either
    taps, _ = on.threejs_taps(marked, replace(assets, color_off=off, scene_cues=cues))
    carousel = next(t for t in taps if t.site.effect == "carousel")
    plain_taps, _ = on.threejs_taps(marked, replace(assets, scene_cues=cues))
    plain = next(t for t in plain_taps if t.site.effect == "carousel")
    assert carousel.argv != plain.argv
    # nothing marked: the same timeline plans the sites again
    planned, _ = on.threejs_sites(marked, replace(assets, scene_cues=cues), FPS)
    assert {(s.effect, s.clip) for s in planned} > {("logo3d", 1), ("carousel", 3)}


# ------------------------------------------------------------------ (2) cache
class CountingStage:
    def __init__(self, tools: Path, fail: set[str] = frozenset()) -> None:  # type: ignore[assignment]
        self.tools_dir = tools
        self.fail = fail
        self.jobs: list[StageJob] = []

    def render(self, job: StageJob) -> StageResult:
        self.jobs.append(job)
        if job.effect in self.fail:
            raise StageRenderError("Dựng hiệu ứng 3D không thành công (render): hỏng")
        job.out.write_bytes(f"layer {job.effect} {job.params}".encode())
        return StageResult(job.out, "opaque", job.frames or 0, job.fps, job.width, job.height,
                           software=False, render_ms=5)  # fmt: skip


def page(tmp_path: Path) -> Path:
    tools = tmp_path / "tools"
    (tools / "page" / "effects").mkdir(parents=True)
    (tools / "render.mjs").write_text("// driver", "utf-8")
    (tools / "page" / "effects" / "curl.js").write_text("// curl v1", "utf-8")
    (tools / "motion.py").write_text("# motion", "utf-8")
    return tools


def run_twice_setup(tmp_path: Path) -> tuple[Settings, Any, Any, list[Sequence[str]]]:
    draft, assets = draft_and_assets()
    marked = with_3d(draft, transition_3d={"2": "curl"}, overlay_3d={"4": "logo3d"})
    settings = Settings(  # type: ignore[call-arg]
        _env_file=None, render_fps=30, render_threejs=True, data_root=tmp_path / "data"
    )
    calls: list[Sequence[str]] = []
    return settings, marked, assets, calls


def test_a_rendered_layer_is_read_back_from_the_cache_without_rendering_again(
    tmp_path: Path,
) -> None:
    settings, marked, assets, calls = run_twice_setup(tmp_path)
    tools = page(tmp_path)

    def runner(
        args: Sequence[str], *, timeout: float, paths: Any = (), cwd: Path | None = None
    ) -> bytes:
        calls.append(list(args))
        return b""

    first = CountingStage(tools)
    one = render_layers(
        settings, builder(render_threejs=True), marked, assets, tmp_path / "w1",
        ffmpeg="ffmpeg", stage=first, runner=runner,  # type: ignore[arg-type]
    )  # fmt: skip
    assert [j.effect for j in first.jobs] == ["curl", "logo3d"] and len(calls) == 2
    assert one.cached == []
    cache = layer_cache_dir(settings)
    stored = sorted(p.name for p in cache.iterdir())
    assert len(stored) == 2 and all(name.endswith(".mp4") for name in stored)

    calls.clear()
    second = CountingStage(tools)
    two = render_layers(  # the next render (the review after the preview): nothing is drawn
        settings, builder(render_threejs=True), marked, assets, tmp_path / "w2",
        ffmpeg="ffmpeg", stage=second, runner=runner,  # type: ignore[arg-type]
    )  # fmt: skip
    assert second.jobs == [] and calls == []  # no tap, no page
    assert [layer.site for layer in two.layers] == [layer.site for layer in one.layers]
    assert all(layer.path.parent == cache for layer in two.layers)
    assert [layer.path.read_bytes() for layer in two.layers] == [
        layer.path.read_bytes() for layer in one.layers
    ]
    assert two.cached == [("curl", 2), ("logo3d", 4)] and two.warnings == []
    assert not (tmp_path / "w2").exists() or not any((tmp_path / "w2").iterdir())


def test_the_taps_are_cut_at_the_review_size_whatever_the_render(tmp_path: Path) -> None:
    """The layer is drawn at 1080x1920 for both renders: the frames it is drawn from are cut at
    the review size, so the preview and the review make the same layer (one cache entry)."""
    settings, marked, assets, calls = run_twice_setup(tmp_path)
    taps, _ = builder(render_threejs=True).threejs_taps(
        marked, assets, quality=RenderQuality.REVIEW, ffmpeg="ffmpeg"
    )

    def runner(
        args: Sequence[str], *, timeout: float, paths: Any = (), cwd: Path | None = None
    ) -> bytes:
        calls.append(list(args))
        return b""

    render_layers(
        settings, builder(render_threejs=True), marked, assets, tmp_path / "w",
        ffmpeg="ffmpeg", stage=CountingStage(page(tmp_path)), runner=runner,  # type: ignore[arg-type]
    )  # fmt: skip
    assert calls == [list(t.argv) for t in taps]


def test_a_change_to_the_page_params_or_frames_renders_again(tmp_path: Path) -> None:
    settings, marked, assets, _ = run_twice_setup(tmp_path)
    tools = page(tmp_path)

    def runner(*_: object, **__: object) -> bytes:
        return b""

    def render(draft: Any, stage: CountingStage, work: str) -> Any:
        return render_layers(
            settings, builder(render_threejs=True), draft, assets, tmp_path / work,
            ffmpeg="ffmpeg", stage=stage, runner=runner,  # type: ignore[arg-type]
        )  # fmt: skip

    render(marked, CountingStage(tools), "w0")
    version = page_version(tools)
    (tools / "page" / "effects" / "curl.js").write_text("// curl v2", "utf-8")  # a new page
    assert page_version(tools) != version
    again = CountingStage(tools)
    render(marked, again, "w1")
    assert [j.effect for j in again.jobs] == ["curl", "logo3d"]
    # another clip under the transition (other frames cut): a new layer; the logo is cached
    moved = with_3d(marked, transition_3d={"2": None, "3": "curl"})  # type: ignore[dict-item]
    third = CountingStage(tools)
    render(moved, third, "w2")
    assert [j.effect for j in third.jobs] == ["curl"]


def test_a_failed_site_is_never_cached(tmp_path: Path) -> None:
    settings, marked, assets, _ = run_twice_setup(tmp_path)
    tools = page(tmp_path)

    def runner(*_: object, **__: object) -> bytes:
        return b""

    for _ in range(2):
        stage = CountingStage(tools, fail={"logo3d"})
        report = render_layers(
            settings, builder(render_threejs=True), marked, assets, tmp_path / "w",
            ffmpeg="ffmpeg", stage=stage, runner=runner,  # type: ignore[arg-type]
        )  # fmt: skip
        assert [layer.site.effect for layer in report.layers] == ["curl"]
    assert [j.effect for j in stage.jobs] == ["logo3d"]  # tried again, curl read back
    assert len(list(layer_cache_dir(settings).iterdir())) == 1


def test_without_the_flag_no_cache_folder_is_made(tmp_path: Path) -> None:
    settings, marked, assets, _ = run_twice_setup(tmp_path)
    off = settings.model_copy(update={"render_threejs": False})

    def runner(*_: object, **__: object) -> bytes:
        raise AssertionError("nothing may run")

    report = render_layers(
        off, builder(), marked, assets, tmp_path / "w", ffmpeg="ffmpeg", runner=runner,
    )  # fmt: skip
    assert report.layers == () and not layer_cache_dir(off).exists()


@pytest.mark.parametrize("name", ["render.mjs", "motion.py"])
def test_the_page_version_covers_the_driver_and_the_motion_analysis(
    tmp_path: Path, name: str
) -> None:
    tools = page(tmp_path)
    before = page_version(tools)
    (tools / name).write_text("changed", "utf-8")
    assert page_version(tools) != before
    assert page_version(tmp_path / "missing") == page_version(tmp_path / "missing")
