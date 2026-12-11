"""Three.js stage service: renders one approved 3D effect to ONE file the filter graph can read.

Flow of `ThreeJsStage.render(job)`:
  1. refuse when the `render_threejs` flag is off (no process, no browser) or the tools are missing;
  2. validate the job (effects.py): an approved effect id only, data-only parameters, file
     references only below the job's work folder;
  3. `node tools/threejs/render.mjs spec.json` draws the numbered frames in headless Chromium
     (GPU first, software fallback when the machine has none; slower, `StageResult.software`);
  4. ffmpeg encodes the frames to a single file: mp4 for opaque and screen layers, a mov with
     transparency (qtrle) for alpha layers. The graph reads it like any clip.

Every process is started with an argument list (never a shell) and a timeout; a failed or timed out
job leaves nothing in the output folder. The runner is injectable so tests need no browser.
"""

from __future__ import annotations

import json
import os
import shutil
import sys
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

from vian_studio.config import Settings
from vian_studio.domain.errors import VianError
from vian_studio.media.ffmpeg import (
    SAFE_INPUT_ARGS,
    MediaCommandError,
    MediaToolNotFoundError,
    MediaToolTimeoutError,
    resolve_tools,
    run_tool,
)
from vian_studio.rendering.threejs.effects import (
    FRAME_FILE,
    EffectSpec,
    InvalidStageJobError,
    build_params,
    effect_spec,
)

DEFAULT_TOOLS_DIR = Path(__file__).resolve().parents[6] / "tools" / "threejs"
MAX_FRAMES = 900  # 30 s at 30 fps
MIN_SIZE, MAX_SIZE = 16, 4096
MAX_FPS = 60
ENCODE_TIMEOUT_S = 300.0
EXTRACT_TIMEOUT_S = 120.0
MOTION_TIMEOUT_S = 120.0
_COLOR_TAGS = ("-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709")
# jpeg frames are full range bt601; the studio's mp4s are limited range bt709
_OPAQUE_FILTER = (
    "scale=in_color_matrix=bt601:in_range=full:out_color_matrix=bt709:out_range=tv,format=yuv420p"
)


class ThreeJsError(VianError):
    """Base of the stage's errors."""


class ThreeJsDisabledError(ThreeJsError):
    """`render_threejs` is off."""


class ThreeJsUnavailableError(ThreeJsError):
    """Node, the tool folder or its packages, or ffmpeg is missing."""


class StageRenderError(ThreeJsError):
    """The render or the encode failed."""


class StageTimeoutError(ThreeJsError):
    """The render or the encode ran past its timeout and was killed."""


class ToolRunner(Protocol):
    """`media.ffmpeg.run_tool`: runs an argument list, returns stdout, raises on failure."""

    def __call__(
        self,
        args: Sequence[str],
        *,
        timeout: float,
        paths: Sequence[Path] = (),
        cwd: Path | None = None,
    ) -> bytes: ...


@dataclass(frozen=True)
class StageJob:
    """One layer to render. `work_dir` holds the inputs (frame folders, motion.json) and is the
    only folder the page can read (as `/work/...`); `out` is the encoded file (.mp4, or .mov for
    an alpha effect). `frames` None means the effect's approved length."""

    effect: str
    work_dir: Path
    out: Path
    params: Mapping[str, Any] = field(default_factory=dict)
    frames: int | None = None
    width: int = 1080
    height: int = 1920
    fps: int = 30
    timeout_s: float | None = None


@dataclass(frozen=True)
class StageResult:
    path: Path
    mode: str
    frames: int
    fps: int
    width: int
    height: int
    software: bool  # drawn by the software renderer (no usable GPU): slower
    render_ms: int


def work_url(work_dir: Path, path: Path) -> str:
    """The `/work/...` address of `path` (inside `work_dir`) as the page sees it."""
    root = work_dir.resolve()
    try:
        rel = path.resolve().relative_to(root)
    except ValueError as exc:
        raise InvalidStageJobError("Tệp đầu vào phải nằm trong thư mục làm việc.") from exc
    return "/work" + ("/" + rel.as_posix() if rel.parts else "")


def extract_frames(  # noqa: PLR0913
    runner: ToolRunner,
    ffmpeg: str,
    clip: Path,
    start_s: float,
    count: int,
    out_dir: Path,
    *,
    width: int = 1080,
    height: int = 1920,
    fps: int = 30,
    timeout: float = EXTRACT_TIMEOUT_S,
) -> None:
    """`count` frames of `clip` from `start_s`, scaled to the stage size, as f0001.jpg... in
    `out_dir`: the clip A / clip B inputs of a transition (the page cannot read a video)."""
    out_dir.mkdir(parents=True, exist_ok=True)
    scale = (
        f"fps={fps},scale={width}:{height}:flags=lanczos+accurate_rnd+full_chroma_int,format=rgb24,"
        "scale=out_color_matrix=bt601:out_range=pc,format=yuvj420p"
    )
    args = [
        ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "error", "-y",
        *SAFE_INPUT_ARGS, "-ss", f"{start_s:.3f}", "-i", str(clip),
        "-frames:v", str(count), "-an", "-vf", scale, "-q:v", "2",
        str(out_dir / f"{FRAME_FILE}.jpg"),
    ]  # fmt: skip
    _run(runner, args, timeout, (clip, out_dir), None, "ffmpeg")


def analyse_motion(  # noqa: PLR0913
    runner: ToolRunner,
    ffmpeg: str,
    tools_dir: Path,
    video: Path,
    start_s: float,
    duration_s: float,
    fps: int,
    out_json: Path,
    *,
    mouth: tuple[float, float, float, float] | None = None,
) -> None:
    """Motion centroid, energy, flame mask (and the pot lid opening when `mouth` is given) of a
    window of `video`, written to `out_json`: the input of the sparks2 and steam3 effects."""
    args = [
        sys.executable, "-I", str(tools_dir / "motion.py"),
        str(video), f"{start_s:.3f}", f"{duration_s:.3f}", str(fps), str(out_json),
        "--ffmpeg", ffmpeg,
    ]  # fmt: skip
    if mouth is not None:
        args += ["--mouth", *(f"{v:.4f}" for v in mouth)]
    _run(runner, args, MOTION_TIMEOUT_S, (video, out_json), None, "motion")


def _run(
    runner: ToolRunner,
    args: Sequence[str],
    timeout: float,
    paths: Sequence[Path],
    cwd: Path | None,
    what: str,
) -> bytes:
    try:
        return runner(args, timeout=timeout, paths=paths, cwd=cwd)
    except MediaToolTimeoutError as exc:
        raise StageTimeoutError(f"Dựng hiệu ứng 3D quá lâu ({what}), đã dừng.") from exc
    except MediaCommandError as exc:
        raise StageRenderError(f"Dựng hiệu ứng 3D không thành công ({what}): {exc.output}") from exc


class ThreeJsStage:
    def __init__(
        self,
        settings: Settings,
        *,
        runner: ToolRunner | None = None,
        node: str | None = None,
        ffmpeg: str | None = None,
    ) -> None:
        self._settings = settings
        self._runner: ToolRunner = runner or run_tool
        self._node = node
        self._ffmpeg = ffmpeg

    @property
    def tools_dir(self) -> Path:
        return self._settings.threejs_tools_dir or DEFAULT_TOOLS_DIR

    # ------------------------------------------------------------------ public
    def render(self, job: StageJob) -> StageResult:
        if not self._settings.render_threejs:
            raise ThreeJsDisabledError("Hiệu ứng 3D đang tắt (render_threejs).")
        tools = self.tools_dir
        self._check_tools(tools)
        spec = effect_spec(job.effect)
        frames = self._check_job(job, spec)
        params = build_params(
            spec, job.params, frames=frames, work_dir=job.work_dir, tools_dir=tools
        )
        node, ffmpeg = self._resolve_node(), self._resolve_ffmpeg()
        timeout = job.timeout_s or self._settings.threejs_timeout_s

        job.out.parent.mkdir(parents=True, exist_ok=True)
        tmp = job.out.parent / f".{job.out.stem}-{uuid.uuid4().hex[:8]}.tmp"
        frames_dir = tmp / "frames"
        try:
            frames_dir.mkdir(parents=True)
            report = self._draw(node, tools, tmp, frames_dir, job, spec, params, frames, timeout)
            part = tmp / f"layer{spec.suffix}"
            self._encode(ffmpeg, spec, frames_dir, part, job.fps)
            os.replace(part, job.out)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
        return StageResult(
            path=job.out,
            mode=spec.mode,
            frames=frames,
            fps=job.fps,
            width=job.width,
            height=job.height,
            software=bool(report.get("software")),
            render_ms=int(report.get("totalMs") or 0),
        )

    # ------------------------------------------------------------------ steps
    def _check_tools(self, tools: Path) -> None:
        needed = (
            tools / "render.mjs",
            tools / "node_modules" / "three",
            tools / "node_modules" / "playwright-core",
        )
        if not all(p.exists() for p in needed):
            raise ThreeJsUnavailableError(
                "Chưa cài bộ dựng hiệu ứng 3D (tools/threejs: chạy npm ci trong thư mục đó)."
            )

    def _check_job(self, job: StageJob, spec: EffectSpec) -> int:
        frames = spec.default_frames if job.frames is None else job.frames
        if not 1 <= frames <= MAX_FRAMES:
            raise InvalidStageJobError("Số khung hình của hiệu ứng 3D không hợp lệ.")
        for size in (job.width, job.height):
            if not MIN_SIZE <= size <= MAX_SIZE or size % 2:
                raise InvalidStageJobError("Kích thước khung hình 3D không hợp lệ.")
        if not 1 <= job.fps <= MAX_FPS:
            raise InvalidStageJobError("Tốc độ khung hình 3D không hợp lệ.")
        if job.out.suffix.lower() != spec.suffix:
            raise InvalidStageJobError(f"Tệp ra của hiệu ứng này phải là {spec.suffix}.")
        if not job.work_dir.is_dir():
            raise InvalidStageJobError("Thiếu thư mục làm việc của hiệu ứng 3D.")
        return frames

    def _resolve_node(self) -> str:
        if self._node:
            return self._node
        configured = self._settings.threejs_node_path
        if configured is not None:
            if not configured.is_file():
                raise ThreeJsUnavailableError("Không thấy Node đã cấu hình cho hiệu ứng 3D.")
            return str(configured)
        found = shutil.which("node")
        if found is None:
            raise ThreeJsUnavailableError("Chưa cài Node.js nên chưa dựng được hiệu ứng 3D.")
        return found

    def _resolve_ffmpeg(self) -> str:
        if self._ffmpeg:
            return self._ffmpeg
        try:
            return resolve_tools(self._settings).ffmpeg
        except MediaToolNotFoundError as exc:
            raise ThreeJsUnavailableError("Chưa có FFmpeg nên chưa dựng được hiệu ứng 3D.") from exc

    def _draw(  # noqa: PLR0913
        self,
        node: str,
        tools: Path,
        tmp: Path,
        frames_dir: Path,
        job: StageJob,
        spec: EffectSpec,
        params: dict[str, Any],
        frames: int,
        timeout: float,
    ) -> dict[str, Any]:
        spec_json: dict[str, Any] = {
            "effect": spec.module,
            "params": params,
            "frames": frames,
            "width": job.width,
            "height": job.height,
            "format": spec.frame_format,
            "workDir": str(job.work_dir),
            "framesDir": str(frames_dir),
            "mode": self._settings.threejs_mode,
        }
        if self._settings.threejs_browser_path is not None:
            spec_json["browserPath"] = str(self._settings.threejs_browser_path)
        spec_file = tmp / "spec.json"
        spec_file.write_text(json.dumps(spec_json), "utf-8")
        out = _run(
            self._runner,
            [node, str(tools / "render.mjs"), str(spec_file)],
            timeout,
            (job.work_dir, tmp, job.out.parent),
            tools,
            "render",
        )
        report = _last_report(out)
        ext = "png" if spec.frame_format == "png" else "jpg"
        written = sum(1 for _ in frames_dir.glob(f"f[0-9][0-9][0-9][0-9].{ext}"))
        if report is None or written != frames:
            raise StageRenderError(
                f"Dựng hiệu ứng 3D thiếu khung hình (có {written}/{frames}); không ghép tệp."
            )
        return report

    def _encode(
        self, ffmpeg: str, spec: EffectSpec, frames_dir: Path, part: Path, fps: int
    ) -> None:
        ext = "png" if spec.frame_format == "png" else "jpg"
        if spec.mode == "alpha":
            vf = "format=rgba" + (f",{spec.layer_filter}" if spec.layer_filter else "")
            codec = ["-c:v", "qtrle", "-pix_fmt", "argb"]
        else:
            vf = _OPAQUE_FILTER
            codec = [
                "-c:v", "libx264", "-preset", self._settings.render_preset, "-crf", "16",
                "-pix_fmt", "yuv420p", *_COLOR_TAGS, "-color_range", "tv",
                "-movflags", "+faststart",
            ]  # fmt: skip
        args = [
            ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "error", "-y",
            "-protocol_whitelist", "file", "-framerate", str(fps),
            "-i", str(frames_dir / f"{FRAME_FILE}.{ext}"),
            "-vf", vf, *codec, "-r", str(fps), "-an", str(part),
        ]  # fmt: skip
        _run(self._runner, args, ENCODE_TIMEOUT_S, (frames_dir, part), None, "encode")


def _last_report(stdout: bytes) -> dict[str, Any] | None:
    """The last JSON line render.mjs printed with `ok: true` (page warnings may precede it)."""
    for line in reversed(stdout.decode("utf-8", errors="replace").splitlines()):
        line = line.strip()
        if line.startswith("{"):
            try:
                data = json.loads(line)
            except ValueError:
                continue
            if isinstance(data, dict) and data.get("ok") is True:
                return data
    return None
