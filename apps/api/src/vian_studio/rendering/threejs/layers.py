"""Renders a timeline's 3D layers before its main render (task J2, rendering/threejs/graph.py).

`render_layers` asks the builder for the sites that fit and their tap commands
(`FilterGraphBuilder.threejs_taps`), then for each site, in its own folder under the render's
scratch folder: runs the tap (frames cut from the clips' own chains), the motion analysis for
sparks2 / steam3 (`motion.py` on the tapped window), and `ThreeJsStage.render`. A site that
fails (no Node, no browser, a timeout, a bad frame count) is left out with a `threejs_skipped`
warning: the clip is then drawn as without it, and the render goes on. The scratch files live in
the render's scratch folder, which the render deletes.

A rendered layer is kept in a cache under the data root (`cache/threejs`, J2-fix), named by the hash
of what makes it: the effect and its page params, the tap command (the frames it is drawn from:
source, read window, crop, motion, look), its size and rate, the browser mode and the page's
version (the files of tools/threejs and the three.js release). The taps are always cut at the
review size (the layer is drawn at 1080x1920 for every render), so the preview and the review make
the same layer: the second render, and any later one of the same timeline, reads it back without a
tap, a browser or an encode. A site that fails is never cached.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import shutil
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from vian_studio.config import Settings
from vian_studio.media.ffmpeg import MediaCommandError, MediaToolTimeoutError, run_tool
from vian_studio.planning.schemas import TimelineDraft
from vian_studio.rendering.filtergraph import FilterGraphBuilder, RenderAssets, RenderQuality
from vian_studio.rendering.subtitles import REF_HEIGHT, REF_WIDTH
from vian_studio.rendering.threejs.effects import APPROVED_EFFECTS
from vian_studio.rendering.threejs.graph import (
    MOTION_FILE,
    TAP_VIDEO,
    Site,
    TapPlan,
    ThreeJsLayer,
    needs_motion,
    page_params,
    site_warning,
)
from vian_studio.rendering.threejs.stage import (
    StageJob,
    ThreeJsError,
    ThreeJsStage,
    ToolRunner,
    analyse_motion,
)

logger = logging.getLogger(__name__)

CACHE_VERSION = 1  # bump when what a layer is made from changes outside the hashed inputs
# What of tools/threejs makes the pages draw what they draw (node_modules: only three's release).
PAGE_PARTS = ("render.mjs", "motion.py", "package-lock.json", "lib", "page", "assets")


@dataclass
class LayerReport:
    layers: tuple[ThreeJsLayer, ...] = ()
    warnings: list[str] = field(default_factory=list)
    # per site: (effect, clip, ms spent on it: tap + motion + page + encode, drawn in software)
    timings: list[tuple[str, int, int, bool]] = field(default_factory=list)
    # the sites read back from the cache: (effect, clip)
    cached: list[tuple[str, int]] = field(default_factory=list)


def layer_cache_dir(settings: Settings) -> Path:
    """Where rendered 3D layers are kept between renders (under the data root)."""
    return settings.data_root / "cache" / "threejs"


def page_version(tools: Path) -> str:
    """A hash of the page files under `tools` (PAGE_PARTS) and of the three.js release: a
    change to any of them makes every layer render again. A missing folder hashes as empty."""
    digest = hashlib.sha256()
    for part in PAGE_PARTS:
        root = tools / part
        if root.is_file():
            files = [root]
        elif root.is_dir():
            files = sorted(p for p in root.rglob("*") if p.is_file())
        else:
            continue
        for path in files:
            digest.update(path.relative_to(tools).as_posix().encode("utf-8") + b"\0")
            digest.update(path.read_bytes() + b"\0")
    three = tools / "node_modules" / "three" / "package.json"
    if three.is_file():
        digest.update(three.read_bytes())
    return digest.hexdigest()


def layer_key(  # noqa: PLR0913
    site: Site, tap: TapPlan, params: dict[str, Any], fps: int, mode: str, version: str
) -> str:
    """The cache name of a layer: everything it is drawn from (not where in the timeline)."""
    payload = {
        "v": CACHE_VERSION,
        "kind": site.kind,
        "effect": site.effect,
        "frames": site.frames,
        "params": params,
        "tap": list(tap.argv),
        "size": [REF_WIDTH, REF_HEIGHT],
        "fps": fps,
        "mode": mode,
        "page": version,
    }
    text = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _store(rendered: Path, cached: Path) -> None:
    """Copy a fresh layer into the cache (whole or not at all); a failure is only logged."""
    part = cached.with_name(f".{cached.stem}.{uuid.uuid4().hex[:8]}.tmp")
    try:
        cached.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(rendered, part)
        os.replace(part, cached)
    except OSError as exc:
        logger.warning("3D layer not cached: %s", exc)
    finally:
        part.unlink(missing_ok=True)


def _touch(path: Path) -> None:
    """Mark a cached layer as just used (the cache drops the least recently used first)."""
    try:
        os.utime(path)
    except OSError as exc:
        logger.warning("3D layer cache: %s", exc)


def prune_cache(cache: Path, cap: int, keep: set[Path]) -> None:
    """Drop the least recently used layers (oldest modification time first) until the cache holds
    at most `cap` bytes; the layers in `keep` (read by the render in progress) stay."""
    try:
        entries = [
            (entry.stat().st_mtime_ns, entry.stat().st_size, entry)
            for entry in cache.iterdir()
            if entry.is_file() and not entry.name.startswith(".")
        ]
    except OSError:
        return
    total = sum(size for _, size, _ in entries)
    for _, size, entry in sorted(entries, key=lambda e: e[0]):
        if total <= cap:
            break
        if entry in keep:
            continue
        try:
            entry.unlink()
        except OSError as exc:
            logger.warning("3D layer cache: %s", exc)
            continue
        total -= size


def has_3d(draft: TimelineDraft) -> bool:
    return any(
        clip.transition_3d is not None or clip.overlay_3d is not None
        for clip in draft.timeline.tracks.video
    )


def render_layers(  # noqa: PLR0913
    settings: Settings,
    builder: FilterGraphBuilder,
    draft: TimelineDraft,
    assets: RenderAssets,
    work: Path,
    *,
    ffmpeg: str,
    stage: ThreeJsStage | None = None,
    runner: ToolRunner | None = None,
) -> LayerReport:
    """The rendered 3D layers of `draft` (none with `render_threejs` off or no 3D field), each
    read back from the cache when it was rendered before (the preview's for the review)."""
    report = LayerReport()
    if not settings.render_threejs or not has_3d(draft):
        return report
    run = runner or run_tool
    stage = stage or ThreeJsStage(settings, runner=run, ffmpeg=ffmpeg)
    # cut at the review size whatever the render: the layer is drawn at 1080x1920 either way
    taps, report.warnings = builder.threejs_taps(
        draft, assets, quality=RenderQuality.REVIEW, ffmpeg=ffmpeg
    )
    fps = settings.render_fps
    clips = draft.timeline.tracks.video
    layers: list[ThreeJsLayer] = []
    version = page_version(stage.tools_dir) if taps else ""
    cache = layer_cache_dir(settings)
    cap = settings.threejs_cache_max_bytes  # 0: no cache
    keep: set[Path] = set()
    for number, tap in enumerate(taps):
        site = tap.site
        cues = assets.scene_cues.get(clips[site.clip].scene_id)
        params = page_params(site, fps, cues)
        suffix = APPROVED_EFFECTS[site.effect].suffix
        key = layer_key(site, tap, params, fps, settings.threejs_mode, version)
        cached = cache / f"{key}{suffix}"
        if cap > 0 and cached.is_file() and cached.stat().st_size > 0:
            _touch(cached)
            keep.add(cached)
            layers.append(ThreeJsLayer(site, cached))
            report.cached.append((site.effect, site.clip))
            continue
        folder = work / f"site{number}"
        began = time.monotonic()
        software = False
        try:
            folder.mkdir(parents=True, exist_ok=True)
            for name in tap.dirs:
                (folder / name).mkdir(exist_ok=True)
            run(tap.argv, timeout=settings.threejs_timeout_s, paths=(folder,), cwd=folder)
            if needs_motion(site):
                analyse_motion(
                    run, ffmpeg, stage.tools_dir, folder / TAP_VIDEO, 0.0, site.frames / fps,
                    fps, folder / MOTION_FILE,
                )  # fmt: skip
            out = work / f"layer{number}{suffix}"
            result = stage.render(
                StageJob(
                    effect=site.effect,
                    work_dir=folder,
                    out=out,
                    params=params,
                    frames=site.frames,
                    # the pages place things in pixels of 1080x1920 (logo3d: 820 px wide, at
                    # y 360): every layer is drawn at that size, the graph scales it down
                    width=REF_WIDTH,
                    height=REF_HEIGHT,
                    fps=fps,
                )
            )
            software = result.software
            layers.append(ThreeJsLayer(site, result.path))
            if cap > 0:
                _store(result.path, cached)
        except (ThreeJsError, MediaCommandError, MediaToolTimeoutError, OSError) as exc:
            message = site_warning(site.effect, site.clip, f"not rendered ({type(exc).__name__})")
            logger.warning("%s: %s", message, exc)
            report.warnings.append(message)
        spent = int((time.monotonic() - began) * 1000)
        report.timings.append((site.effect, site.clip, spent, software))
    report.layers = tuple(layers)
    if taps and cache.is_dir():
        prune_cache(cache, cap, keep)
    return report
