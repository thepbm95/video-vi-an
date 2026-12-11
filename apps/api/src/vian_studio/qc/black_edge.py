"""A black band along an edge of the picture (K4 V3: the first frame was a thin slice of the clip
between two black bars, a black half). `blackdetect` only sees a frame that is black whole; this
sees a frame whose top or bottom third (or more) is black while the rest is not.

The video is read at `SAMPLE_FPS` frames a second, shrunk to `WIDTH` x `HEIGHT` grey pixels (each
the mean of a block, so the check is cheap). A row is black when the two side margins of the row
(`MARGIN_PX` pixels each) are video black: text is drawn inside the safe zone, so a line of text
or a caption box on a black band does not make the row look lit. The black rows that run from the
top (or bottom) edge without a break are the band. A band is a defect when it is at least
`MIN_SHARE` of the height, ends in a hard edge (the next row is lit; a vignette or a dark card
fades out), and the picture between the bands is mostly lit. A frame that is dark altogether is
`blackdetect`'s, and a dark card or a dark shot is not a defect of the picture. Columns are read
the same way from the left and the right edge, through the top and bottom margins.
"""

from dataclasses import dataclass

SAMPLE_FPS = 10
WIDTH = 54
HEIGHT = 96
MARGIN_PX = 4  # the side margins of a row (about 7 % of the width, outside the text's safe zone)
MARGIN_ROWS = 6  # the top and bottom margins of a column (about 6 % of the height)
BLACK_LOW = 0  # a margin pixel of a black bar is between these grey levels (video black is 16,
BLACK_HIGH = 24  # or 0-2 once the decoder has widened the range)
EDGE_LIT = 55  # the first row (column) past the band has margins at least this bright: a hard edge
LIT = 60  # a pixel brighter than this belongs to the picture
MIN_LIT_SHARE = 0.35  # of the pixels between the bands, at least this share is lit picture
MIN_SHARE = 0.30  # a band this share of the height (or width) or more is a defect


@dataclass(frozen=True)
class EdgeBlack:
    """A run of sampled frames with a black band along an edge."""

    start_ms: int
    end_ms: int
    share: float  # the widest band seen, 0-1 of the picture's height or width
    edge: str  # "top", "bottom", "left" or "right"

    def to_json(self) -> dict[str, object]:
        return {
            "start_ms": self.start_ms,
            "end_ms": self.end_ms,
            "share": round(self.share, 2),
            "edge": self.edge,
        }


def _run(dark: list[bool]) -> int:
    """How many entries from the start are dark, without a break."""
    count = 0
    for value in dark:
        if not value:
            break
        count += 1
    return count


def _black(pixels: bytes) -> bool:
    return all(BLACK_LOW <= value <= BLACK_HIGH for value in pixels)


def frame_band(frame: bytes) -> tuple[str, float] | None:
    """The widest black band along an edge of one grey frame (`WIDTH` x `HEIGHT` bytes), as
    (edge, share of the height or width); None when there is none that counts. A band is video
    black along the margins, ends in a hard edge (the next row is lit, not a vignette fading out)
    and leaves a picture that is mostly lit (a dark card or a dark shot has no such picture)."""
    rows = [frame[y * WIDTH : (y + 1) * WIDTH] for y in range(HEIGHT)]
    margin = [row[:MARGIN_PX] + row[-MARGIN_PX:] for row in rows]
    black_rows = [_black(m) for m in margin]
    top = _run(black_rows)
    bottom = _run(black_rows[::-1])
    top_cols = rows[:MARGIN_ROWS]
    bottom_cols = rows[-MARGIN_ROWS:]
    edge_cols = [
        bytes(row[x] for row in top_cols) + bytes(row[x] for row in bottom_cols)
        for x in range(WIDTH)
    ]
    black_cols = [_black(c) for c in edge_cols]
    left = _run(black_cols)
    right = _run(black_cols[::-1])
    found: dict[str, float] = {}
    if top + bottom < HEIGHT:  # the picture between the bars
        inner = rows[top : HEIGHT - bottom]
        lit = sum(1 for row in inner for value in row if value > LIT) / (len(inner) * WIDTH)
        after_top = max(margin[top]) if top and top < HEIGHT else 0
        after_bottom = max(margin[HEIGHT - 1 - bottom]) if bottom else 0
        if lit >= MIN_LIT_SHARE:
            if top and after_top >= EDGE_LIT:
                found["top"] = top / HEIGHT
            if bottom and after_bottom >= EDGE_LIT:
                found["bottom"] = bottom / HEIGHT
    if left + right < WIDTH:
        inner_cols = range(left, WIDTH - right)
        lit = sum(1 for row in rows for x in inner_cols if row[x] > LIT) / (
            len(inner_cols) * HEIGHT
        )
        if lit >= MIN_LIT_SHARE:
            if left and max(edge_cols[left]) >= EDGE_LIT:
                found["left"] = left / WIDTH
            if right and max(edge_cols[WIDTH - 1 - right]) >= EDGE_LIT:
                found["right"] = right / WIDTH
    if not found:
        return None
    edge, share = max(found.items(), key=lambda item: item[1])
    return (edge, share) if share >= MIN_SHARE else None


def black_edges(frames: bytes, *, fps: int = SAMPLE_FPS) -> list[EdgeBlack]:
    """The runs of frames of `frames` (grey, `WIDTH` x `HEIGHT`, `fps` a second) with a black
    band along an edge. A run is the frames in a row that have one; its end is the end of the
    last of them."""
    size = WIDTH * HEIGHT
    step = round(1000 / fps)
    runs: list[EdgeBlack] = []
    open_run: EdgeBlack | None = None
    for number in range(len(frames) // size):
        band = frame_band(frames[number * size : (number + 1) * size])
        at = number * step
        if band is None:
            if open_run is not None:
                runs.append(open_run)
                open_run = None
            continue
        edge, share = band
        if open_run is None:
            open_run = EdgeBlack(at, at + step, share, edge)
        else:
            wider = share > open_run.share
            open_run = EdgeBlack(
                open_run.start_ms,
                at + step,
                share if wider else open_run.share,
                edge if wider else open_run.edge,
            )
    if open_run is not None:
        runs.append(open_run)
    return runs
