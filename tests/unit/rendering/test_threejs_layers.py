"""render_layers (rendering/threejs/layers.py): each 3D site gets its own folder, its tap, the
motion analysis when it needs one, and one stage render; a site that fails is left out with a
warning and the others go on. No browser: the stage and the tools are fakes."""

from collections.abc import Sequence
from pathlib import Path
from typing import Any

from tests.unit.rendering.test_filtergraph import draft_and_assets
from tests.unit.rendering.test_threejs_graph import builder, with_3d

from vian_studio.config import Settings
from vian_studio.rendering.filtergraph import RenderAssets
from vian_studio.rendering.threejs.graph import SceneCues
from vian_studio.rendering.threejs.layers import has_3d, render_layers
from vian_studio.rendering.threejs.stage import StageJob, StageRenderError, StageResult


class FakeStage:
    tools_dir = Path("C:/tools/threejs")

    def __init__(self, fail: set[str]) -> None:
        self.fail = fail
        self.jobs: list[StageJob] = []

    def render(self, job: StageJob) -> StageResult:
        self.jobs.append(job)
        if job.effect in self.fail:
            raise StageRenderError("Dựng hiệu ứng 3D không thành công (render): hỏng")
        job.out.write_bytes(b"layer")
        return StageResult(job.out, "opaque", job.frames or 0, job.fps, job.width, job.height,
                           software=False, render_ms=5)  # fmt: skip


def test_each_site_is_tapped_analysed_and_rendered_and_a_failure_is_only_a_warning(
    tmp_path: Path,
) -> None:
    draft, assets = draft_and_assets()
    marked = with_3d(
        draft, transition_3d={"2": "swirl"}, overlay_3d={"4": "logo3d", "5": "sparks2"}
    )
    assets = RenderAssets(**{**assets.__dict__, "scene_cues": {"scene-6": SceneCues(fire=True)}})
    calls: list[tuple[Sequence[str], Path | None]] = []

    def runner(
        args: Sequence[str], *, timeout: float, paths: Any = (), cwd: Path | None = None
    ) -> bytes:
        calls.append((list(args), cwd))
        if args[-1] == "clip.mp4" and cwd is not None:
            (cwd / "clip.mp4").write_bytes(b"v")
        return b""

    stage = FakeStage(fail={"logo3d"})
    settings = Settings(  # type: ignore[call-arg]
        _env_file=None, render_fps=30, render_threejs=True, data_root=tmp_path / "data"
    )
    report = render_layers(
        settings, builder(render_threejs=True), marked, assets, tmp_path / "3d",
        ffmpeg="ffmpeg", stage=stage, runner=runner,  # type: ignore[arg-type]
    )  # fmt: skip
    assert [job.effect for job in stage.jobs] == ["swirl", "logo3d", "sparks2"]
    assert [layer.site.effect for layer in report.layers] == ["swirl", "sparks2"]
    assert report.warnings == [
        "threejs_skipped: clip 4 logo3d: not rendered (StageRenderError); drawn without it"
    ]
    swirl = stage.jobs[0]
    assert swirl.work_dir == tmp_path / "3d" / "site0" and (swirl.work_dir / "a").is_dir()
    assert swirl.params["aCount"] == 40 and swirl.frames == 44
    assert (swirl.width, swirl.height, swirl.fps) == (1080, 1920, 30)
    assert stage.jobs[2].params == {"motion": "/work/motion.json"}
    motion = [args for args, _ in calls if any(str(a).endswith("motion.py") for a in args)]
    assert len(motion) == 1 and "clip.mp4" in motion[0][3]
    assert all(cwd is not None for args, cwd in calls if args[0] == "ffmpeg")
    assert len(report.timings) == 3


def test_nothing_runs_without_the_flag_or_without_3d(tmp_path: Path) -> None:
    draft, assets = draft_and_assets()
    marked = with_3d(draft, transition_3d={"2": "swirl"})
    assert not has_3d(draft) and has_3d(marked)

    def runner(*_: object, **__: object) -> bytes:
        raise AssertionError("nothing may run")

    off = Settings(_env_file=None, render_fps=30, data_root=tmp_path / "data")  # type: ignore[call-arg]
    report = render_layers(
        off, builder(), marked, assets, tmp_path, ffmpeg="ffmpeg",
        runner=runner,
    )  # fmt: skip
    assert report.layers == () and report.warnings == []
    assert not list(tmp_path.iterdir())
