"""Real FFmpeg draws the whip graph (rendering/cgi_transitions.py) over a white A and a black B and
every frame has A's right edge where the graph's position table puts it for that frame: the frame
counter of an overlay starts at 1 (every other filter's at 0), so the table is looked up at n - 1.
Read at a bare n the whole whip would run one frame early."""

import re
import subprocess

from tests.helpers.media_factory import ffmpeg_binary

from vian_studio.rendering.cgi_transitions import CGI_TRANSITIONS

FPS = 30
WIDTH, HEIGHT = 540, 960
TOLERANCE = 3  # pixels: the motion blur and the integer overlay position


def render() -> tuple[str, int, list[bytes]]:
    spec = CGI_TRANSITIONS["whip"]
    lead, overlap, settle = (
        round(ms * FPS / 1000) for ms in (spec.lead_ms, spec.overlap_ms, spec.settle_ms)
    )
    m = lead + overlap + settle
    graph = spec.builder(
        ta="ta", tb="tb", out="out", lead=lead, overlap=overlap, settle=settle,
        width=WIDTH, height=HEIGHT, fps=FPS,
    )  # fmt: skip
    chains = (
        f"color=c=white:s={WIDTH}x{HEIGHT}:r={FPS},format=yuv420p,trim=end_frame={m}[ta];"
        f"color=c=black:s={WIDTH}x{HEIGHT}:r={FPS},format=yuv420p,trim=end_frame={m}[tb];"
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
    assert len(result.stdout) == m * size
    return graph, m, [result.stdout[i * size : (i + 1) * size] for i in range(m)]


def a_positions(graph: str, m: int) -> list[float]:
    """The x of A (the last overlay of the strip) at every frame, read off the graph's table."""
    expression = re.findall(r"overlay=x='([^']*)'", graph)[-1]
    values = [float(v) for v in re.findall(r"lt\(n(?:-1)?,[\d.]+\),(-?[\d.]+),", expression)]
    values.append(float(re.search(r",(-?[\d.]+)\)+$", expression).group(1)))  # type: ignore[union-attr]
    assert len(values) == m
    return values


def right_edge(frame: bytes) -> int:
    """Where the white of A ends on the middle row (the width when the row is all white)."""
    row = frame[(HEIGHT // 2) * WIDTH : (HEIGHT // 2 + 1) * WIDTH]
    return next((x for x, luma in enumerate(row) if luma < 128), WIDTH)


def test_every_frame_of_the_whip_has_its_own_table_entry_not_the_next() -> None:
    graph, m, frames = render()
    xs = a_positions(graph, m)
    assert xs[0] == 0 and xs[1] < 0  # the table itself: A still at 0 on frame 0, then it leaves
    assert right_edge(frames[0]) == WIDTH  # frame 0 is A, untouched (table[0], not table[1])
    for i, frame in enumerate(frames):
        expected = min(max(WIDTH + xs[i], 0), WIDTH)
        assert abs(right_edge(frame) - expected) <= TOLERANCE, (i, right_edge(frame), expected)
    # the table is not read one frame early: the fastest frame would be far off
    fastest = max(range(1, m), key=lambda i: abs(xs[i] - xs[i - 1]))
    early = min(max(WIDTH + xs[fastest + 1], 0), WIDTH)
    assert abs(right_edge(frames[fastest]) - early) > 4 * TOLERANCE
