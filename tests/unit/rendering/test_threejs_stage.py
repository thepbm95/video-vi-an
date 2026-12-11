"""Three.js stage service (rendering/threejs): the approved 3D effects are rendered by a headless
browser (tools/threejs) to numbered frames, then encoded to ONE file the filter graph can read.
These tests use a fake runner (no Node, no browser, no ffmpeg); the last test renders for real
when `VIAN_THREEJS_REAL=1` is set."""

import json
import re
import shutil
import subprocess
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest

from vian_studio.config import Settings
from vian_studio.media.ffmpeg import MediaCommandError, MediaToolTimeoutError, run_tool
from vian_studio.rendering.threejs import (
    APPROVED_EFFECTS,
    DEFAULT_TOOLS_DIR,
    InvalidStageJobError,
    StageJob,
    StageRenderError,
    StageTimeoutError,
    ThreeJsDisabledError,
    ThreeJsStage,
    ThreeJsUnavailableError,
    analyse_motion,
    extract_frames,
    work_url,
)

NODE = "C:/node/node.exe"
FFMPEG = "C:/ff/ffmpeg.exe"
APPROVED = {
    "shatter", "curl", "particles", "ink-bleed", "swirl",
    "logo3d", "carousel", "sparks2", "steam3",
}  # fmt: skip


class FakeRunner:
    """Stands in for `run_tool`: the node call writes frames and prints the report line, the
    ffmpeg call writes the output file."""

    def __init__(
        self,
        *,
        frames: int | None = None,
        software: bool = False,
        node_error: Exception | None = None,
        ffmpeg_error: Exception | None = None,
    ) -> None:
        self.calls: list[list[str]] = []
        self.timeouts: list[float] = []
        self.specs: list[dict[str, Any]] = []
        self.frames = frames
        self.software = software
        self.node_error = node_error
        self.ffmpeg_error = ffmpeg_error

    def __call__(
        self,
        args: Sequence[str],
        *,
        timeout: float,
        paths: Sequence[Path] = (),
        cwd: Path | None = None,
    ) -> bytes:
        self.calls.append(list(args))
        self.timeouts.append(timeout)
        if args[0] == NODE:
            if self.node_error is not None:
                raise self.node_error
            spec = json.loads(Path(args[2]).read_text("utf-8"))
            self.specs.append(spec)
            frames_dir = Path(spec["framesDir"])
            frames_dir.mkdir(parents=True, exist_ok=True)
            ext = "png" if spec["format"] == "png" else "jpg"
            count = spec["frames"] if self.frames is None else self.frames
            for k in range(count):
                (frames_dir / f"f{k + 1:04d}.{ext}").write_bytes(b"frame")
            line = {"ok": True, "frames": count, "software": self.software, "renderer": "fake"}
            return b"[page] noise\n" + json.dumps(line).encode() + b"\n"
        if self.ffmpeg_error is not None:
            raise self.ffmpeg_error
        if args[0] == FFMPEG and not any(a.endswith("f%04d.jpg") for a in args[-1:]):
            Path(args[-1]).write_bytes(b"layer")
        return b""


@pytest.fixture
def tools_dir(tmp_path: Path) -> Path:
    root = tmp_path / "tools" / "threejs"
    (root / "node_modules" / "three").mkdir(parents=True)
    (root / "node_modules" / "playwright-core").mkdir(parents=True)
    (root / "render.mjs").write_text("// fake", "utf-8")
    (root / "assets" / "fonts").mkdir(parents=True)
    (root / "assets" / "fonts" / "BeVietnamPro-ExtraBold.ttf").write_bytes(b"")
    return root


def make_stage(tools_dir: Path, runner: FakeRunner, **settings: Any) -> ThreeJsStage:
    cfg = Settings(render_threejs=True, threejs_tools_dir=tools_dir, **settings)
    return ThreeJsStage(cfg, runner=runner, node=NODE, ffmpeg=FFMPEG)


@pytest.fixture
def work(tmp_path: Path) -> Path:
    root = tmp_path / "work"
    for sub in ("A", "B"):
        (root / sub).mkdir(parents=True)
    (root / "motion.json").write_text("{}", "utf-8")
    return root


def transition_job(work: Path, tmp_path: Path, effect: str = "shatter", **extra: Any) -> StageJob:
    params = {"aDir": "/work/A", "aCount": 70, "bDir": "/work/B", "bCount": 70}
    return StageJob(
        effect=effect, work_dir=work, out=tmp_path / "out" / f"{effect}.mp4", params=params, **extra
    )


# --------------------------------------------------------------------------- registry
def test_registry_is_exactly_the_approved_set() -> None:
    assert set(APPROVED_EFFECTS) == APPROVED
    for effect_id, spec in APPROVED_EFFECTS.items():
        assert spec.id == effect_id
        assert re.fullmatch(r"[a-z0-9-]+", effect_id)
        assert re.fullmatch(r"[a-z0-9-]+", spec.module)
        assert spec.mode in {"opaque", "screen", "alpha"}


def test_registry_modules_exist_in_the_tools_dir() -> None:
    for spec in APPROVED_EFFECTS.values():
        assert (DEFAULT_TOOLS_DIR / "page" / "effects" / f"{spec.module}.js").is_file()


def test_gl_transitions_are_pinned_to_their_shader() -> None:
    assert APPROVED_EFFECTS["ink-bleed"].fixed["name"] == "InkBleed"
    assert APPROVED_EFFECTS["swirl"].fixed["name"] == "Swirl"
    for name in ("InkBleed", "Swirl"):
        assert (DEFAULT_TOOLS_DIR / "assets" / "gl-transitions" / f"{name}.glsl").is_file()
    assert not (DEFAULT_TOOLS_DIR / "assets" / "gl-transitions" / "Ripple.glsl").exists()


def test_overlay_modes() -> None:
    assert APPROVED_EFFECTS["steam3"].mode == "alpha"
    assert APPROVED_EFFECTS["sparks2"].mode == "screen"
    for effect_id in ("shatter", "curl", "particles", "ink-bleed", "swirl", "logo3d", "carousel"):
        assert APPROVED_EFFECTS[effect_id].mode == "opaque"


# --------------------------------------------------------------------------- flag and tools
def test_flag_defaults_off_and_blocks_every_call(
    tmp_path: Path, work: Path, tools_dir: Path
) -> None:
    assert Settings().render_threejs is False
    runner = FakeRunner()
    stage = ThreeJsStage(
        Settings(threejs_tools_dir=tools_dir), runner=runner, node=NODE, ffmpeg=FFMPEG
    )
    with pytest.raises(ThreeJsDisabledError):
        stage.render(transition_job(work, tmp_path))
    assert runner.calls == []


def test_missing_tools_are_reported_before_any_process(tmp_path: Path, work: Path) -> None:
    runner = FakeRunner()
    stage = make_stage(tmp_path / "nowhere", runner)
    with pytest.raises(ThreeJsUnavailableError):
        stage.render(transition_job(work, tmp_path))
    assert runner.calls == []


# --------------------------------------------------------------------------- job validation
@pytest.mark.parametrize(
    "effect",
    ["Ripple", "ripple", "swirl-on-stir", "../shatter", "shatter.js", "a b", "", "SHATTER"],
)
def test_unknown_or_unsafe_effect_names_never_reach_a_process(
    effect: str, tmp_path: Path, work: Path, tools_dir: Path
) -> None:
    runner = FakeRunner()
    with pytest.raises(InvalidStageJobError):
        make_stage(tools_dir, runner).render(transition_job(work, tmp_path, effect))
    assert runner.calls == []


@pytest.mark.parametrize(
    "bad",
    [
        {"aDir": "http://example.com/A"},
        {"aDir": "/work/../secret"},
        {"aDir": "file:///C:/x"},
        {"aDir": "A"},
        {"aDir": "/three/x"},
        {"aDir": "/work/A", "bDir": "//evil/B"},
        {"aDir": "/work/missing"},
        {"aCount": "70"},
        {"seed": float("nan")},
        {"seed": object()},
    ],
)
def test_params_are_data_and_paths_stay_in_the_work_dir(
    bad: dict[str, Any], tmp_path: Path, work: Path, tools_dir: Path
) -> None:
    runner = FakeRunner()
    job = transition_job(work, tmp_path)
    job = StageJob(effect=job.effect, work_dir=work, out=job.out, params={**job.params, **bad})
    with pytest.raises(InvalidStageJobError):
        make_stage(tools_dir, runner).render(job)
    assert runner.calls == []


def test_required_params_and_bounds(tmp_path: Path, work: Path, tools_dir: Path) -> None:
    runner = FakeRunner()
    stage = make_stage(tools_dir, runner)
    out = tmp_path / "o" / "x.mp4"
    with pytest.raises(InvalidStageJobError):  # a transition needs both frame folders
        stage.render(
            StageJob(effect="curl", work_dir=work, out=out, params={"aDir": "/work/A", "aCount": 5})
        )
    base = transition_job(work, tmp_path)
    for override in (
        {"frames": 0},
        {"frames": 100_000},
        {"width": 0},
        {"width": 9000},
        {"fps": 0},
        {"fps": 240},
    ):
        job = StageJob(
            effect=base.effect, work_dir=work, out=base.out, params=base.params, **override
        )
        with pytest.raises(InvalidStageJobError):
            stage.render(job)
    wrong_ext = StageJob(
        effect="shatter", work_dir=work, out=tmp_path / "o" / "x.mov", params=base.params
    )
    with pytest.raises(InvalidStageJobError):
        stage.render(wrong_ext)
    alpha_ext = StageJob(
        effect="steam3", work_dir=work, out=tmp_path / "o" / "s.mp4",
        params={"motion": "/work/motion.json", "ex": 0.0, "ey": 0.5},
    )  # fmt: skip
    with pytest.raises(InvalidStageJobError):
        stage.render(alpha_ext)
    assert runner.calls == []


def test_steam3_needs_the_pot_position(tmp_path: Path, work: Path, tools_dir: Path) -> None:
    job = StageJob(
        effect="steam3",
        work_dir=work,
        out=tmp_path / "s.mov",
        params={"motion": "/work/motion.json"},
    )
    with pytest.raises(InvalidStageJobError):
        make_stage(tools_dir, FakeRunner()).render(job)


# --------------------------------------------------------------------------- the happy paths
def test_opaque_transition_renders_frames_then_one_mp4(
    tmp_path: Path, work: Path, tools_dir: Path
) -> None:
    runner = FakeRunner()
    result = make_stage(tools_dir, runner).render(transition_job(work, tmp_path, "curl"))

    node_call, ff_call = runner.calls
    assert node_call[0] == NODE
    assert node_call[1] == str(tools_dir / "render.mjs")
    assert len(node_call) == 3  # node, script, spec file: nothing else, never a shell string
    spec = runner.specs[0]
    assert spec["effect"] == "curl"
    assert (spec["width"], spec["height"], spec["frames"], spec["format"]) == (
        1080,
        1920,
        90,
        "jpeg",
    )
    assert spec["mode"] == "auto"
    assert Path(spec["workDir"]) == work
    p = spec["params"]
    assert p["aDir"] == "/work/A" and p["aCount"] == 70 and p["bOffset"] == 20  # approved default
    assert p["angle"] == 18 and p["t0"] == 24 and p["t1"] == 70

    assert ff_call[0] == FFMPEG
    assert ["-protocol_whitelist", "file"] == ff_call[ff_call.index("-protocol_whitelist") :][:2]
    assert "-nostdin" in ff_call
    assert ff_call[ff_call.index("-framerate") + 1] == "30"
    assert ff_call[ff_call.index("-c:v") + 1] == "libx264"
    assert ff_call[ff_call.index("-pix_fmt") + 1] == "yuv420p"
    assert ff_call[ff_call.index("-i") + 1].endswith("f%04d.jpg")
    assert "-an" in ff_call

    assert result.path == tmp_path / "out" / "curl.mp4"
    assert result.path.read_bytes() == b"layer"
    assert (result.mode, result.frames, result.fps, result.software) == ("opaque", 90, 30, False)
    assert sorted(p.name for p in (tmp_path / "out").iterdir()) == [
        "curl.mp4"
    ]  # no frames, no .part
    assert runner.timeouts[0] == Settings().threejs_timeout_s


def test_fixed_params_cannot_be_overridden_but_defaults_can(
    tmp_path: Path, work: Path, tools_dir: Path
) -> None:
    runner = FakeRunner()
    job = transition_job(work, tmp_path, "swirl", frames=60)
    job = StageJob(
        effect="swirl", work_dir=work, out=job.out, frames=60,
        params={**job.params, "name": "Ripple", "t0": 10},
    )  # fmt: skip
    make_stage(tools_dir, runner).render(job)
    p = runner.specs[0]["params"]
    assert runner.specs[0]["effect"] == "gltrans"
    assert p["name"] == "Swirl"  # the shader is pinned by the effect
    assert p["t0"] == 10 and p["t1"] == 66  # caller value wins, the other default stays
    assert p["over"] == {"strength": "0.38", "radius": "0.75"}
    assert runner.specs[0]["frames"] == 60


def test_carousel_gets_its_frame_count(tmp_path: Path, work: Path, tools_dir: Path) -> None:
    (work / "cards").mkdir()
    runner = FakeRunner()
    job = StageJob(
        effect="carousel",
        work_dir=work,
        out=tmp_path / "c.mp4",
        params={"dir": "/work/cards"},
        frames=96,
    )
    make_stage(tools_dir, runner).render(job)
    assert runner.specs[0]["params"]["frames"] == 96


def test_logo3d_uses_the_shipped_font(tmp_path: Path, work: Path, tools_dir: Path) -> None:
    runner = FakeRunner()
    job = StageJob(
        effect="logo3d", work_dir=work, out=tmp_path / "l.mp4",
        params={"aDir": "/work/A", "aCount": 84},
    )  # fmt: skip
    make_stage(tools_dir, runner).render(job)
    font = runner.specs[0]["params"]["font"]
    assert (DEFAULT_TOOLS_DIR / font.removeprefix("/")).is_file()


def test_screen_overlay_is_an_mp4_on_black(tmp_path: Path, work: Path, tools_dir: Path) -> None:
    runner = FakeRunner()
    job = StageJob(
        effect="sparks2",
        work_dir=work,
        out=tmp_path / "s.mp4",
        params={"motion": "/work/motion.json"},
    )
    result = make_stage(tools_dir, runner).render(job)
    assert result.mode == "screen"
    assert runner.specs[0]["format"] == "jpeg"
    assert runner.calls[1][runner.calls[1].index("-c:v") + 1] == "libx264"


def test_alpha_overlay_is_one_mov_with_transparency(
    tmp_path: Path, work: Path, tools_dir: Path
) -> None:
    runner = FakeRunner()
    job = StageJob(
        effect="steam3", work_dir=work, out=tmp_path / "steam.mov",
        params={"motion": "/work/motion.json", "ex": 0.0, "ey": 0.53},
    )  # fmt: skip
    result = make_stage(tools_dir, runner).render(job)
    assert runner.specs[0]["format"] == "png"
    ff = runner.calls[1]
    assert ff[ff.index("-i") + 1].endswith("f%04d.png")
    assert ff[ff.index("-c:v") + 1] == "qtrle"
    assert ff[ff.index("-pix_fmt") + 1] == "argb"
    assert "gblur=sigma=2.8" in ff[ff.index("-vf") + 1]  # the approved soft layer
    assert result.path.suffix == ".mov" and result.mode == "alpha"


def test_software_fallback_is_reported(tmp_path: Path, work: Path, tools_dir: Path) -> None:
    result = make_stage(tools_dir, FakeRunner(software=True)).render(transition_job(work, tmp_path))
    assert result.software is True


def test_settings_choose_the_gpu_mode_and_browser(
    tmp_path: Path, work: Path, tools_dir: Path
) -> None:
    browser = tmp_path / "chrome.exe"
    browser.write_bytes(b"")
    runner = FakeRunner()
    make_stage(
        tools_dir,
        runner,
        threejs_mode="software",
        threejs_browser_path=browser,
        threejs_timeout_s=7.0,
    ).render(transition_job(work, tmp_path))
    assert runner.specs[0]["mode"] == "software"
    assert runner.specs[0]["browserPath"] == str(browser)
    assert runner.timeouts[0] == 7.0


# ------------------------------------------------------------------- failures leave nothing behind
def test_render_timeout_is_a_stage_timeout_and_cleans_up(
    tmp_path: Path, work: Path, tools_dir: Path
) -> None:
    runner = FakeRunner(node_error=MediaToolTimeoutError("node timed out after 5s"))
    job = transition_job(work, tmp_path)
    with pytest.raises(StageTimeoutError):
        make_stage(tools_dir, runner).render(job)
    assert not job.out.exists()
    assert list(job.out.parent.glob("*")) == []


def test_node_failure_is_a_stage_error(tmp_path: Path, work: Path, tools_dir: Path) -> None:
    runner = FakeRunner(node_error=MediaCommandError("node", 1, "render failed: boom"))
    job = transition_job(work, tmp_path)
    with pytest.raises(StageRenderError, match="boom"):
        make_stage(tools_dir, runner).render(job)
    assert list(job.out.parent.glob("*")) == []


def test_too_few_frames_is_an_error(tmp_path: Path, work: Path, tools_dir: Path) -> None:
    runner = FakeRunner(frames=10)
    job = transition_job(work, tmp_path)
    with pytest.raises(StageRenderError):
        make_stage(tools_dir, runner).render(job)
    assert len(runner.calls) == 1  # never encodes a short sequence
    assert list(job.out.parent.glob("*")) == []


def test_encode_failure_leaves_no_partial_file(tmp_path: Path, work: Path, tools_dir: Path) -> None:
    runner = FakeRunner(ffmpeg_error=MediaCommandError("ffmpeg", 1, "bad"))
    job = transition_job(work, tmp_path)
    with pytest.raises(StageRenderError):
        make_stage(tools_dir, runner).render(job)
    assert list(job.out.parent.glob("*")) == []


# --------------------------------------------------------------------------- helpers
def test_analyse_motion_runs_the_shipped_script(tmp_path: Path) -> None:
    runner = FakeRunner()
    analyse_motion(
        runner,
        FFMPEG,
        DEFAULT_TOOLS_DIR,
        tmp_path / "c.mp4",
        6.7,
        3.0,
        30,
        tmp_path / "m.json",
        mouth=(0.5, 0.62, 0.28, 0.07),
    )
    (call,) = runner.calls
    assert call[1] == "-I"  # isolated mode: nothing from the folder or PYTHON* env is imported
    assert call[2] == str(DEFAULT_TOOLS_DIR / "motion.py")
    assert call[call.index("--ffmpeg") + 1] == FFMPEG
    assert call[call.index("--mouth") + 1 :] == ["0.5000", "0.6200", "0.2800", "0.0700"]


def test_work_url(tmp_path: Path, work: Path) -> None:
    assert work_url(work, work / "A") == "/work/A"
    assert work_url(work, work / "cards" / "motion.json") == "/work/cards/motion.json"
    with pytest.raises(InvalidStageJobError):
        work_url(work, tmp_path / "elsewhere")
    with pytest.raises(InvalidStageJobError):
        work_url(work, work / ".." / "elsewhere")


def test_extract_frames_reads_the_clip_through_the_safe_input_guard(tmp_path: Path) -> None:
    runner = FakeRunner()
    clip = tmp_path / "clip one.mp4"
    out_dir = tmp_path / "work" / "A"
    extract_frames(runner, FFMPEG, clip, 14.0, 70, out_dir)
    (call,) = runner.calls
    assert call[0] == FFMPEG
    assert ["-protocol_whitelist", "file"] == call[call.index("-protocol_whitelist") :][:2]
    assert "-format_whitelist" in call
    assert call[call.index("-ss") + 1] == "14.000"
    assert call[call.index("-i") + 1] == str(clip)
    assert call[call.index("-frames:v") + 1] == "70"
    assert "scale=1080:1920" in call[call.index("-vf") + 1]
    assert call[-1] == str(out_dir / "f%04d.jpg")
    assert out_dir.is_dir()


# --------------------------------------------------------------------------- node side
NODE_BIN = shutil.which("node")


@pytest.mark.skipif(NODE_BIN is None, reason="node is not installed")
@pytest.mark.parametrize("effect", ["Ripple", "../shatter", "swirl-on-stir", "ripple"])
def test_node_side_refuses_names_outside_the_effect_folder(effect: str, tmp_path: Path) -> None:
    assert NODE_BIN is not None
    spec = {
        "effect": effect, "params": {}, "frames": 1, "width": 64, "height": 64, "format": "jpeg",
        "workDir": str(tmp_path), "framesDir": str(tmp_path / "f"), "mode": "software",
    }  # fmt: skip
    spec_file = tmp_path / "spec.json"
    spec_file.write_text(json.dumps(spec), "utf-8")
    done = subprocess.run(
        [NODE_BIN, str(DEFAULT_TOOLS_DIR / "render.mjs"), str(spec_file)],
        capture_output=True, text=True, timeout=30, check=False,
    )  # fmt: skip
    assert done.returncode == 1
    assert "effect" in done.stderr
    assert not (tmp_path / "f").exists()  # rejected before the browser or the page


# --------------------------------------------------------------------------- one real render
@pytest.mark.skipif(
    __import__("os").environ.get("VIAN_THREEJS_REAL") != "1",
    reason="set VIAN_THREEJS_REAL=1 to render with the real browser (GPU or software)",
)
def test_real_render_shatter(tmp_path: Path) -> None:
    work = tmp_path / "work"
    runner_cfg = Settings(render_threejs=True, threejs_timeout_s=600.0)
    stage = ThreeJsStage(runner_cfg)
    ffmpeg = shutil.which("ffmpeg")
    assert ffmpeg is not None
    ffprobe = shutil.which("ffprobe")
    assert ffprobe is not None

    for sub, source in (
        ("A", "testsrc2=size=540x960:rate=30"),
        ("B", "smptebars=size=540x960:rate=30"),
    ):
        (work / sub).mkdir(parents=True)
        run_tool(
            [ffmpeg, "-v", "error", "-y", "-f", "lavfi", "-i", source, "-frames:v", "70",
             "-vf", "scale=1080:1920", "-q:v", "2", str(work / sub / "f%04d.jpg")],
            timeout=120,
        )  # fmt: skip
    job = StageJob(
        effect="shatter", work_dir=work, out=tmp_path / "shatter.mp4", frames=36,
        params={"aDir": "/work/A", "aCount": 70, "bDir": "/work/B", "bCount": 70, "tImpact": 10},
    )  # fmt: skip
    result = stage.render(job)
    assert result.path.stat().st_size > 10_000
    probe = run_tool(
        [ffprobe, "-v", "error", "-count_frames", "-select_streams", "v:0",
         "-show_entries", "stream=nb_read_frames,width,height", "-of", "csv=p=0", str(result.path)],
        timeout=60,
    ).decode().strip()  # fmt: skip
    assert probe.rstrip(",") == "1080,1920,36"
