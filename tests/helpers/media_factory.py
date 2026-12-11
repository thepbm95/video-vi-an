"""Deterministic tiny MP4 fixtures generated with FFmpeg at test time (never committed).

Every clip is 160x120 (or rotated), 1-3 s, built from lavfi test sources so runs are
reproducible and fast. Each function writes `path` and returns it.
"""

import shutil
import subprocess
from pathlib import Path

import pytest

_TIMEOUT = 60
WIDTH, HEIGHT = 160, 120
FPS = 24
_SIZE = f"{WIDTH}x{HEIGHT}"
_X264 = ["-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-g", str(FPS)]
_AAC = ["-c:a", "aac", "-b:a", "64k"]


def ffmpeg_binary() -> str:
    found = shutil.which("ffmpeg")
    if found is None:
        pytest.skip("ffmpeg is not on PATH")
    return found


def _run(args: list[str]) -> None:
    cmd = [ffmpeg_binary(), "-nostdin", "-hide_banner", "-loglevel", "error", "-y", *args]
    subprocess.run(cmd, check=True, capture_output=True, timeout=_TIMEOUT)


def two_scenes_with_audio(path: Path, *, seconds_each: float = 1.5) -> Path:
    """Scene 1: `testsrc2` pattern; scene 2: SMPTE bars. A hard cut in between, sine audio."""
    total = seconds_each * 2
    _run(
        [
            "-f", "lavfi", "-i", f"testsrc2=s={_SIZE}:r={FPS}:d={seconds_each}",
            "-f", "lavfi", "-i", f"smptehdbars=s={_SIZE}:r={FPS}:d={seconds_each}",
            "-f", "lavfi", "-i", f"sine=frequency=440:sample_rate=44100:duration={total}",
            "-filter_complex", "[0:v][1:v]concat=n=2:v=1:a=0[v]",
            "-map", "[v]", "-map", "2:a", *_X264, *_AAC, "-shortest", str(path),
        ]
    )  # fmt: skip
    return path


def no_audio(path: Path, *, seconds: float = 1.0) -> Path:
    _run(["-f", "lavfi", "-i", f"testsrc2=s={_SIZE}:r={FPS}:d={seconds}", *_X264, "-an", str(path)])
    return path


def rotated(path: Path, *, rotation: int = 90, seconds: float = 1.0) -> Path:
    """A landscape clip carrying a display-matrix rotation (stream copy, no re-encode)."""
    plain = path.with_name(f"{path.stem}.plain.mp4")
    no_audio(plain, seconds=seconds)
    _run(["-display_rotation:v:0", str(rotation), "-i", str(plain), "-c", "copy", str(path)])
    plain.unlink()
    return path


def vfr_like(path: Path, *, seconds: float = 1.0) -> Path:
    """Irregular frame timestamps: every odd frame is delayed by 15 ms (still monotonic)."""
    _run(
        [
            "-f", "lavfi", "-i", f"testsrc2=s={_SIZE}:r={FPS}:d={seconds}",
            "-vf", "settb=1/90000,setpts='PTS+if(mod(N,2),0.015/TB,0)'",
            "-fps_mode", "vfr", "-enc_time_base", "1/90000",
            *_X264, "-an", str(path),
        ]
    )  # fmt: skip
    return path


def flat(path: Path, colour: str, *, seconds: float = 21.0) -> Path:
    """One steady colour (an FFmpeg colour name or 0xRRGGBB), no audio: collage tests read which
    panel is where from the colour of a region."""
    _run(
        ["-f", "lavfi", "-i", f"color=c={colour}:s={_SIZE}:r={FPS}:d={seconds}", *_X264, "-an",
         str(path)]
    )  # fmt: skip
    return path


def dark(path: Path, *, seconds: float = 1.0) -> Path:
    """Near-black clip: every frame should be judged severely dark."""
    _run(
        ["-f", "lavfi", "-i", f"color=c=0x050505:s={_SIZE}:r={FPS}:d={seconds}", *_X264, str(path)]
    )
    return path


def corrupt(path: Path) -> Path:
    """Bytes that look like an MP4 `ftyp` box followed by garbage: no decodable stream."""
    path.write_bytes(b"\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00mp42isom" + bytes(range(256)) * 8)
    return path


def mismatched_audio(path: Path, *, video_seconds: float, audio_seconds: float) -> Path:
    """Video and audio of different lengths; the container comes from `path`'s suffix.

    In `.mkv` ffprobe reports no per-stream duration (N/A) and the container duration is the
    longest stream, which is exactly the case the analysis must not confuse.
    """
    _run(
        [
            "-f", "lavfi", "-i", f"testsrc2=s={_SIZE}:r={FPS}:d={video_seconds}",
            "-f", "lavfi", "-i", f"sine=frequency=440:sample_rate=44100:duration={audio_seconds}",
            "-map", "0:v", "-map", "1:a", *_X264, *_AAC, str(path),
        ]
    )  # fmt: skip
    return path


def short_audio(path: Path) -> Path:
    """3 s video with 1 s audio (common on phone/TikTok clips)."""
    return mismatched_audio(path, video_seconds=3.0, audio_seconds=1.0)


def long_audio(path: Path) -> Path:
    """3 s video with 5 s audio (e.g. yt-dlp merges): the container reports 5 s."""
    return mismatched_audio(path, video_seconds=3.0, audio_seconds=5.0)


def mean_volume_db(path: Path) -> float:
    """Mean audio volume of `path` in dB via ffmpeg `volumedetect` (-91 dB is digital silence)."""
    cmd = [
        ffmpeg_binary(), "-nostdin", "-hide_banner", "-i", str(path),
        "-map", "0:a:0", "-af", "volumedetect", "-f", "null", "-",
    ]  # fmt: skip
    done = subprocess.run(cmd, check=True, capture_output=True, timeout=_TIMEOUT)
    for line in done.stderr.decode("utf-8", errors="replace").splitlines():
        if "mean_volume:" in line:
            return float(line.split("mean_volume:")[1].split()[0])
    raise AssertionError("volumedetect reported no mean_volume")
