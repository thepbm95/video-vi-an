"""Read-only probe of the cut profile (T2): prints `compute_cut_profile` as JSON for a window of a
proxy video and, with `--strip`, draws a PNG of the frames with the segments, the motion curves and
the cut points on it, so a person can judge "is this mark just after the action ended?".

    uv run python tools/cut_profile_probe.py PROXY.mp4 --start-ms 12000 --end-ms 15500 \
        [--regions regions.json] [--strip out.png] [--step 2] [--scale 2] [--ffmpeg ffmpeg]

PROXY is any video: the 108x192 frames are decoded from it at the profile's FPS, like the import
job does from `proxies/<source>/analysis.mp4`. `--regions` is a JSON file with a scene's
`regions` (only its `boxes` are read). Nothing is written except the PNG given with `--strip`;
times in the JSON and on the picture are ms from `--start-ms`.

Picture: the frames (every `--step`-th), a bar of the segments (grey still, orange action,
blue camera), the curves (orange `motion` = subject between neighbouring frames, light green
`slow` = subject over 0.5 s, blue `camera` = shift of the whole frame; each is drawn in units of
its own threshold, so all three cross the one dotted line when they reach it), and vertical lines:
green = good_out_ms, blue = good_in_ms, red = peaks_ms. The profile `version` is in the JSON.
"""

import argparse
import json
import sys
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageDraw

from vian_studio.intelligence import cut_profile as cp
from vian_studio.intelligence.scene_motion import HEIGHT, WIDTH, decode_window
from vian_studio.media.ffmpeg import run_tool

KIND_COLORS = {
    cp.KIND_STILL: (150, 150, 150),
    cp.KIND_ACTION: (240, 150, 40),
    cp.KIND_CAMERA: (70, 130, 230),
}
BAR_H, PLOT_H, AXIS_H = 18, 90, 14


def draw_strip(
    frames: np.ndarray, profile: dict[str, Any], *, step: int, scale: int, curve_max: float
) -> Image.Image:
    """Frames, segment bar, motion curves and cut marks of one scene on one image."""
    tile_w, tile_h = WIDTH * scale, HEIGHT * scale
    per_frame = tile_w / step  # pixels per frame on the time axis
    width = max(1, round(len(frames) * per_frame))
    height = tile_h + BAR_H + PLOT_H + AXIS_H
    image = Image.new("RGB", (width, height), (24, 24, 24))
    for column, index in enumerate(range(0, len(frames), step)):
        tile = Image.fromarray(frames[index]).resize((tile_w, tile_h), Image.Resampling.BILINEAR)
        image.paste(tile, (column * tile_w, 0))
    draw = ImageDraw.Draw(image)

    def x_of(ms: float) -> float:
        return ms / 1000 * cp.FPS * per_frame

    for start, end, kind in profile["segments"]:
        draw.rectangle(
            [x_of(start), tile_h, x_of(end) - 1, tile_h + BAR_H - 1], fill=KIND_COLORS[kind]
        )
    top = tile_h + BAR_H
    threshold_y = top + PLOT_H - min(1.0 / curve_max, 1.0) * PLOT_H  # 1.0 = a threshold reached
    for x in range(0, width, 6):
        draw.line([x, threshold_y, x + 2, threshold_y], fill=(230, 230, 230))
    levels = {
        "camera": cp.CAMERA_SHIFT_LEVEL,
        "slow": cp.SLOW_ACTION_LEVEL,
        "motion": cp.ACTION_LEVEL,
    }
    for key, color in (
        ("camera", (70, 130, 230)),
        ("slow", (170, 220, 120)),
        ("motion", (240, 150, 40)),
    ):
        points = [
            (x_of(i * 1000 / cp.FPS), top + PLOT_H - min(v / levels[key] / curve_max, 1.0) * PLOT_H)
            for i, v in enumerate(profile[key])
        ]
        draw.line(points, fill=color, width=2)
    for ms in range(0, profile["analysed_ms"] + 1, 500):
        draw.text((x_of(ms) + 2, top + PLOT_H + 1), f"{ms}", fill=(200, 200, 200))
    for key, color in (
        ("good_in_ms", (80, 160, 255)),
        ("good_out_ms", (60, 220, 90)),
        ("peaks_ms", (240, 60, 60)),
    ):
        for ms in profile[key]:
            draw.line([x_of(ms), 0, x_of(ms), height - AXIS_H], fill=color, width=2)
    return image


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Print the cut profile of a window of a video.")
    parser.add_argument("video", type=Path)
    parser.add_argument("--start-ms", type=int, default=0)
    parser.add_argument("--end-ms", type=int, help="default: the first MAX_PROFILE_S seconds")
    parser.add_argument("--regions", type=Path, help="JSON file with the scene's regions")
    parser.add_argument("--strip", type=Path, help="write a PNG of frames, curves and marks")
    parser.add_argument("--step", type=int, default=2, help="every n-th frame in the PNG")
    parser.add_argument("--scale", type=int, default=2, help="PNG size factor over 108x192")
    parser.add_argument("--ffmpeg", default="ffmpeg")
    parser.add_argument("--brief", action="store_true", help="leave the per-frame curves out")
    args = parser.parse_args(argv)
    if not args.video.is_file():
        parser.error(f"not a file: {args.video}")
    duration_s = cp.MAX_PROFILE_S
    if args.end_ms is not None:
        if args.end_ms <= args.start_ms:
            parser.error("--end-ms must be after --start-ms")
        duration_s = min((args.end_ms - args.start_ms) / 1000, cp.MAX_PROFILE_S)
    regions = json.loads(args.regions.read_text(encoding="utf-8")) if args.regions else None

    frames = decode_window(
        run_tool, args.ffmpeg, args.video, args.start_ms / 1000, duration_s, float(cp.FPS)
    )
    profile = cp.compute_cut_profile(frames, regions)
    if profile is None:
        print(f"too few frames ({len(frames)}): no profile", file=sys.stderr)
        return 1
    if args.strip:
        top = 2.0  # the plot spans twice the threshold
        draw_strip(
            frames, profile, step=max(1, args.step), scale=max(1, args.scale), curve_max=top
        ).save(args.strip)
    shown = {k: v for k, v in profile.items() if not (args.brief and k in ("motion", "camera"))}
    print(json.dumps(shown, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
