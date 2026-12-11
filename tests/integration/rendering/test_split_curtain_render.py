"""Real FFmpeg draws the split_curtain graph (rendering/cgi_transitions.py) over a white A and a
black B: the halves stay still for the lead-in, the middle of the picture opens on the very first
frame of the opening (the frame counter of an overlay is looked up right), and the last frame is B
alone."""

import subprocess

import pytest
from tests.helpers.media_factory import ffmpeg_binary

from vian_studio.rendering.cgi_transitions import CGI_TRANSITIONS

FPS = 30
WIDTH, HEIGHT = 540, 960


def frames(fps: int = FPS) -> tuple[int, int, int, list[bytes]]:
    spec = CGI_TRANSITIONS["split_curtain"]
    lead, overlap, settle = (
        round(ms * fps / 1000) for ms in (spec.lead_ms, spec.overlap_ms, spec.settle_ms)
    )
    m = lead + overlap + settle
    graph = spec.builder(
        ta="ta", tb="tb", out="out", lead=lead, overlap=overlap, settle=settle,
        width=WIDTH, height=HEIGHT, fps=fps,
    )  # fmt: skip
    chains = (
        f"color=c=white:s={WIDTH}x{HEIGHT}:r={fps},format=yuv420p,trim=end_frame={m}[ta];"
        f"color=c=black:s={WIDTH}x{HEIGHT}:r={fps},format=yuv420p,trim=end_frame={m}[tb];"
    )
    result = subprocess.run(
        [
            ffmpeg_binary(), "-nostdin", "-hide_banner", "-loglevel", "error",
            "-filter_complex", chains + graph, "-map", "[out]",
            "-pix_fmt", "gray", "-f", "rawvideo", "-",
        ],
        capture_output=True,
        timeout=120,
    )  # fmt: skip
    assert result.returncode == 0, result.stderr.decode("utf-8", "replace")[-2000:]
    size = WIDTH * HEIGHT
    assert len(result.stdout) == m * size  # exactly the planned number of frames
    return lead, overlap, settle, [result.stdout[i * size : (i + 1) * size] for i in range(m)]


def middle(frame: bytes) -> int:
    """The luma in the middle of the picture."""
    return frame[(HEIGHT // 2) * WIDTH + WIDTH // 2]


@pytest.mark.parametrize("fps", [30, 24])
def test_the_halves_wait_open_on_time_and_leave_b_alone(fps: int) -> None:
    lead, overlap, settle, all_frames = frames(fps)
    assert len(all_frames) == lead + overlap + settle
    for i in range(lead + 1):  # lead-in, and the first frame of the opening: A as it was
        assert middle(all_frames[i]) > 240, i
        assert all_frames[i][:4] == bytes([all_frames[i][0]]) * 4
    assert middle(all_frames[lead + 1]) < 40  # opened: B (and the shadow on it) in the middle
    last = all_frames[-1]
    assert max(last) < 40 and min(last) < 40  # A is gone, B alone (black)
