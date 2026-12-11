"""J2-fix (e): the 3D layer cache keeps at most `threejs_cache_max_bytes` (2 GB by default),
dropping the least recently used layers first; a layer read back counts as used, and a layer the
render in progress reads is never dropped."""

import os
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from tests.unit.rendering.test_filtergraph import draft_and_assets
from tests.unit.rendering.test_threejs_graph import builder, with_3d

from vian_studio.config import Settings
from vian_studio.planning.schemas import TimelineDraft
from vian_studio.rendering.filtergraph import RenderAssets
from vian_studio.rendering.threejs.layers import LayerReport, layer_cache_dir, render_layers
from vian_studio.rendering.threejs.stage import StageJob, StageResult

SIZE = 100  # bytes of every fake layer


class SizedStage:
    def __init__(self, tools: Path) -> None:
        self.tools_dir = tools
        self.jobs: list[StageJob] = []

    def render(self, job: StageJob) -> StageResult:
        self.jobs.append(job)
        job.out.write_bytes(b"x" * SIZE)
        return StageResult(job.out, "opaque", job.frames or 0, job.fps, job.width, job.height,
                           software=False, render_ms=5)  # fmt: skip


def runner(
    args: Sequence[str], *, timeout: float, paths: Any = (), cwd: Path | None = None
) -> bytes:  # noqa: E501
    return b""


def settings_for(tmp_path: Path, cap: int | None = None) -> Settings:
    extra: dict[str, Any] = {} if cap is None else {"threejs_cache_max_bytes": cap}
    return Settings(  # type: ignore[call-arg]
        _env_file=None, render_fps=30, render_threejs=True, data_root=tmp_path / "data", **extra
    )


def render(
    settings: Settings, draft: TimelineDraft, assets: RenderAssets, work: Path, stage: SizedStage
) -> LayerReport:
    return render_layers(
        settings, builder(render_threejs=True), draft, assets, work, ffmpeg="ffmpeg",
        stage=stage, runner=runner,  # type: ignore[arg-type]
    )  # fmt: skip


def test_the_default_cap_is_two_gigabytes() -> None:
    assert Settings(_env_file=None).threejs_cache_max_bytes == 2 * 1024**3  # type: ignore[call-arg]


def test_the_least_recently_used_layer_goes_first(tmp_path: Path) -> None:
    settings = settings_for(tmp_path, cap=2 * SIZE + SIZE // 2)  # room for two layers
    draft, assets = draft_and_assets()
    tools = tmp_path / "tools"
    first = with_3d(draft, transition_3d={"2": "curl"}, overlay_3d={"4": "logo3d"})
    render(settings, first, assets, tmp_path / "w1", SizedStage(tools))
    cache = layer_cache_dir(settings)
    stored = {p.name: p.stat().st_mtime_ns for p in cache.iterdir()}
    assert len(stored) == 2
    # age both, so the order is the one the next render makes
    for number, path in enumerate(sorted(cache.iterdir())):
        os.utime(path, ns=(1_000_000_000 + number, 1_000_000_000 + number))
    second = with_3d(draft, transition_3d={"1": "curl"}, overlay_3d={"4": "logo3d"})
    report = render(settings, second, assets, tmp_path / "w2", SizedStage(tools))
    assert report.cached == [("logo3d", 4)]  # read back: now the most recently used
    names = {p.name for p in cache.iterdir()}
    assert len(names) == 2 and len(names & set(stored)) == 1  # the first curl (LRU) is gone
    logo = next(layer.path for layer in report.layers if layer.site.effect == "logo3d")
    assert logo.name in names and logo.is_file()
    assert not any(p.name.endswith(".tmp") for p in cache.iterdir())


def test_a_layer_the_render_reads_is_never_dropped(tmp_path: Path) -> None:
    draft, assets = draft_and_assets()
    tools = tmp_path / "tools"
    marked = with_3d(draft, transition_3d={"2": "curl"}, overlay_3d={"4": "logo3d"})
    roomy = settings_for(tmp_path)
    render(roomy, marked, assets, tmp_path / "w1", SizedStage(tools))
    tight = settings_for(tmp_path, cap=SIZE // 2)  # not even one layer fits
    report = render(tight, marked, assets, tmp_path / "w2", SizedStage(tools))
    assert len(report.cached) == 2 and all(layer.path.is_file() for layer in report.layers)


def test_a_cap_of_zero_keeps_nothing(tmp_path: Path) -> None:
    settings = settings_for(tmp_path, cap=0)
    draft, assets = draft_and_assets()
    marked = with_3d(draft, transition_3d={"2": "curl"})
    stage = SizedStage(tmp_path / "tools")
    for work in ("w1", "w2"):
        report = render(settings, marked, assets, tmp_path / work, stage)
        assert len(report.layers) == 1 and report.cached == []
    assert len(stage.jobs) == 2
    cache = layer_cache_dir(settings)
    assert not cache.exists() or not any(cache.iterdir())
