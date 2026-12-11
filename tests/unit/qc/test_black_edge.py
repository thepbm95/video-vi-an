"""A black band along an edge of the picture (qc/black_edge.py), on synthetic grey frames."""

from vian_studio.qc.black_edge import HEIGHT, MIN_SHARE, WIDTH, black_edges, frame_band
from vian_studio.rendering.filtergraph import LETTERBOX_OPEN

LIT = 120
BLACK = 16  # video black
TEXT = 235


def frame(
    *,
    top: int = 0,
    bottom: int = 0,
    left: int = 0,
    right: int = 0,
    lit: int = LIT,
    text_rows: tuple[int, int] | None = None,
) -> bytes:
    """A grey frame of `lit` with black bands (rows or columns counted from the edge) and, when
    asked, a block of text (bright pixels inside the middle of the rows) in the rows `text_rows`."""
    rows = []
    for y in range(HEIGHT):
        row = [lit] * WIDTH
        for x in range(WIDTH):
            if x < left or x >= WIDTH - right:
                row[x] = BLACK
        if y < top or y >= HEIGHT - bottom:
            row = [BLACK] * WIDTH
        if text_rows is not None and text_rows[0] <= y < text_rows[1]:
            for x in range(10, WIDTH - 10):
                row[x] = TEXT if x % 2 else BLACK
        rows.append(bytes(row))
    return b"".join(rows)


def test_a_lit_frame_has_no_band() -> None:
    assert frame_band(frame()) is None


def test_the_v3_first_frame_a_black_half_with_a_thin_picture_is_found() -> None:
    # the picture between rows 41 % and 59 %, black above and below it
    found = frame_band(frame(top=int(HEIGHT * 0.41), bottom=int(HEIGHT * 0.41)))
    assert found is not None
    edge, share = found
    assert edge in ("top", "bottom") and share >= 0.40


def test_a_band_of_the_threshold_share_counts_one_a_little_under_does_not() -> None:
    assert frame_band(frame(bottom=int(HEIGHT * MIN_SHARE) + 1)) is not None
    assert frame_band(frame(bottom=int(HEIGHT * MIN_SHARE) - 2)) is None


def test_the_bars_of_a_20_percent_letterbox_are_not_a_band() -> None:
    assert frame_band(frame(top=int(HEIGHT * 0.20), bottom=int(HEIGHT * 0.20))) is None


def test_the_letterbox_first_frame_with_28_percent_bars_is_not_a_band() -> None:
    # LETTERBOX_OPEN 0.44: each bar is (1 - 0.44) / 2 = 28 % of the height, 27 of the 96 rows, a
    # little under MIN_SHARE; the picture shows through the middle, so it is no black edge
    bars = round((1 - LETTERBOX_OPEN) / 2 * HEIGHT)
    assert bars / HEIGHT < MIN_SHARE - 0.01
    assert frame_band(frame(top=bars, bottom=bars)) is None


def test_text_inside_the_band_does_not_break_it() -> None:
    # the hook sits on the black top band (V3): its rows are lit in the middle only
    found = frame_band(frame(top=int(HEIGHT * 0.41), text_rows=(14, 26)))
    assert found is not None and found[0] == "top"


def test_a_band_on_the_left_is_found() -> None:
    found = frame_band(frame(left=int(WIDTH * 0.4)))
    assert found is not None and found[0] == "left"


def test_a_dark_frame_is_not_a_band_but_a_black_frame() -> None:
    assert frame_band(frame(lit=BLACK)) is None
    assert frame_band(frame(lit=30)) is None  # a dark card: margins dark, nothing lit


def test_a_vignette_that_fades_out_is_not_a_band() -> None:
    # dark shot: the rows darken gradually towards the top (no hard edge) and little is lit
    rows = []
    for y in range(HEIGHT):
        level = min(120, 16 + y * 4)
        rows.append(bytes([level] * WIDTH))
    assert frame_band(b"".join(rows)) is None


def test_a_dark_picture_between_bars_is_not_a_band() -> None:
    assert frame_band(frame(top=int(HEIGHT * 0.45), lit=40)) is None


def test_runs_of_frames_are_joined_with_their_times() -> None:
    bad = frame(top=int(HEIGHT * 0.45))
    good = frame()
    runs = black_edges(bad * 3 + good * 2 + bad, fps=10)
    assert [(r.start_ms, r.end_ms) for r in runs] == [(0, 300), (500, 600)]
    assert runs[0].edge == "top" and runs[0].share >= 0.40
    assert runs[0].to_json()["start_ms"] == 0


def test_no_frames_no_runs() -> None:
    assert black_edges(b"") == []
