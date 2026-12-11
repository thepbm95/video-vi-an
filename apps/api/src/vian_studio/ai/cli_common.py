"""What the Codex and agy adapters share: an allowlisted environment, one process run with a
timeout that kills the whole tree, quick version/login probes, TOML strings for `codex -c`, and
the reading of limit reset times ("try again in 2 hours 5 minutes", "reset after 3h12m45s").

The Claude adapter keeps its own copies (it predates this module and its tests patch its names).
Nothing here talks to a model.
"""

import logging
import re
import subprocess
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta, tzinfo
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, UnidentifiedImageError

from vian_studio.ai.base import LIMIT_FALLBACK_WAIT
from vian_studio.ai.claude_cli import (
    _ENV_ALLOW,
    LIMIT_POLL_WAIT,
    LIMIT_RESET_MARGIN,
    _kill_tree,
    _parse_json_text,
    prepare_images,
)
from vian_studio.jobs.runner import sanitize_error

__all__ = [
    "BASE_ENV_ALLOW",
    "CliRun",
    "ContactSheet",
    "CliTimeoutError",
    "build_contact_sheets",
    "build_env",
    "contact_sheet_listing",
    "limit_retry_at",
    "machine_zone",
    "parse_duration",
    "parse_json_text",
    "prepare_images",
    "quick_run",
    "run_cli",
    "tail_of",
    "toml_string",
]

logger = logging.getLogger(__name__)

TAIL_CHARS = 500
KILL_WAIT_S = 5.0

parse_json_text = _parse_json_text

# The system, profile and proxy variables every CLI needs, WITHOUT the Claude login variables.
# Nothing like OPENAI_API_KEY, CODEX_API_KEY, GEMINI_API_KEY or GOOGLE_API_KEY is on the list: with
# one of them set the tool could bill an API instead of the subscription.
BASE_ENV_ALLOW = frozenset(name for name in _ENV_ALLOW if not name.startswith("CLAUDE"))


def build_env(parent: Mapping[str, str], extra_allow: Sequence[str] = ()) -> dict[str, str]:
    """Allowlisted copy of `parent` (names compared case-insensitively, as on Windows)."""
    allowed = BASE_ENV_ALLOW | {name.upper() for name in extra_allow}
    return {key: value for key, value in parent.items() if key.upper() in allowed}


class CliTimeoutError(Exception):
    """The process did not finish in time; its tree was killed."""


@dataclass(frozen=True)
class CliRun:
    stdout: str
    stderr: str
    returncode: int
    latency_ms: int


def _decode(data: bytes) -> str:
    return data.decode("utf-8", errors="replace")


def run_cli(
    argv: Sequence[str],
    stdin: bytes | None,
    cwd: Path,
    env: Mapping[str, str],
    timeout: float,
) -> CliRun:
    """Run `argv` (no shell) in `cwd` with `stdin` (None = closed) and kill the whole process
    tree after `timeout` seconds (`CliTimeoutError`). `OSError` when it cannot start."""
    started = time.monotonic()
    process = subprocess.Popen(
        list(argv),
        stdin=subprocess.PIPE if stdin is not None else subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        cwd=cwd,
        env=dict(env),
    )
    try:
        stdout, stderr = process.communicate(stdin, timeout=timeout)
    except subprocess.TimeoutExpired:
        _kill_tree(process)
        process.communicate()
        raise CliTimeoutError from None
    except BaseException:
        _kill_tree(process)
        raise
    return CliRun(
        _decode(stdout),
        _decode(stderr),
        process.returncode,
        int((time.monotonic() - started) * 1000),
    )


def quick_run(argv: Sequence[str], env: Mapping[str, str], timeout: float) -> CliRun:
    """A probe (`--version`, `login status`): no stdin, no model call. `CliTimeoutError` and
    `OSError` as in `run_cli`."""
    started = time.monotonic()
    try:
        done = subprocess.run(
            list(argv),
            capture_output=True,
            stdin=subprocess.DEVNULL,
            timeout=timeout,
            env=dict(env),
            check=False,
        )
    except subprocess.TimeoutExpired:
        raise CliTimeoutError from None
    return CliRun(
        _decode(done.stdout),
        _decode(done.stderr),
        done.returncode,
        int((time.monotonic() - started) * 1000),
    )


def tail_of(text: str) -> str:
    """The last few hundred characters of a CLI's error text, sanitized (never the prompt)."""
    return sanitize_error(text.strip()[-TAIL_CHARS:])


def toml_string(value: str) -> str:
    """`value` as a TOML string for `-c key=<value>`: the literal form `'...'` (backslashes need no
    escaping; the form the CLI was tried with) unless it holds a quote or a line break."""
    if "'" in value or "\n" in value or "\r" in value:
        escaped = value.replace("\\", "\\\\").replace('"', '\\"')
        return '"' + escaped.replace("\n", "\\n").replace("\r", "\\r") + '"'
    return f"'{value}'"


# ---------------------------------------------------------------------- limit reset times

_UNIT_SECONDS = {"d": 86_400, "h": 3_600, "m": 60, "s": 1}
_DURATION_PART = re.compile(
    r"(\d+)\s*(days?|d|hours?|hrs?|h|minutes?|mins?|m|seconds?|secs?|s)(?![^\W\d_])", re.I
)
_DURATION_RUN = re.compile(
    r"(?:\d+\s*(?:days?|d|hours?|hrs?|h|minutes?|mins?|m|seconds?|secs?|s)(?![^\W\d_])[\s,]*(?:and\s+)?)+",
    re.I,
)


def parse_duration(text: str) -> timedelta | None:
    """The first run of "3 days 4 hours 5 minutes" / "3h12m45s" in `text`, else None."""
    run = _DURATION_RUN.search(text)
    if run is None:
        return None
    seconds = sum(
        int(number) * _UNIT_SECONDS[unit[0].lower()]
        for number, unit in _DURATION_PART.findall(run.group(0))
    )
    return timedelta(seconds=seconds) if seconds else None


def limit_retry_at(reset: datetime | None, *, now: datetime | None = None) -> datetime:
    """When to try again after a usage limit: the stated `reset` plus `LIMIT_RESET_MARGIN`, but at
    most `LIMIT_POLL_WAIT` from now (the owner may switch to another account meanwhile; a call on
    a limited account fails fast). No readable reset: `LIMIT_FALLBACK_WAIT`."""
    now = now or datetime.now(UTC)
    if reset is None:
        return now + LIMIT_FALLBACK_WAIT
    return min(max(reset, now) + LIMIT_RESET_MARGIN, now + LIMIT_POLL_WAIT)


def machine_zone() -> tzinfo:
    """The zone of this PC (a CLI prints a clock time in it)."""
    return datetime.now().astimezone().tzinfo or UTC


# ---------------------------------------------------------------------- contact sheets

SHEET_COLUMNS = 4
_SHEET_GAP = 4
_SHEET_BACKGROUND = (24, 24, 24)
_BADGE_FILL = (255, 224, 0)  # a yellow tag with black digits: readable on any frame
_BADGE_TEXT = (0, 0, 0)


@dataclass(frozen=True)
class ContactSheet:
    """One grid image: its file and the numbers of the keyframes on it, in cell order."""

    path: Path
    numbers: tuple[int, ...]


def _badge_font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    try:
        return ImageFont.load_default(size=size)
    except (OSError, TypeError):  # no FreeType: the small built-in font still shows the number
        return ImageFont.load_default()


def build_contact_sheets(
    paths: Sequence[Path], workdir: Path, *, cell_px: int, per_sheet: int
) -> list[ContactSheet]:
    """Join the keyframes into grid sheets (`keyframe_sheet_NN.jpg` in `workdir`), `per_sheet`
    cells each, `SHEET_COLUMNS` per row. Every cell carries the number of its image (its place in
    `paths`, from 1) as a big tag in the top-left corner, so a listing "ảnh N = cảnh S" still
    holds; an unreadable image is skipped (logged) and leaves a gap in the numbers."""
    cells: list[tuple[int, Image.Image]] = []
    for number, source in enumerate(paths, 1):
        try:
            with Image.open(source) as image:
                frame = image.convert("RGB")
        except (OSError, UnidentifiedImageError, ValueError) as exc:
            logger.warning("skipping keyframe %d for the sheet: %s", number, type(exc).__name__)
            continue
        frame.thumbnail((cell_px, cell_px))
        cells.append((number, frame))
    font = _badge_font(max(12, cell_px // 5))
    sheets: list[ContactSheet] = []
    for start in range(0, len(cells), per_sheet):
        chunk = cells[start : start + per_sheet]
        columns = min(SHEET_COLUMNS, len(chunk))
        rows = -(-len(chunk) // columns)
        width = columns * cell_px + (columns + 1) * _SHEET_GAP
        height = rows * cell_px + (rows + 1) * _SHEET_GAP
        sheet = Image.new("RGB", (width, height), _SHEET_BACKGROUND)
        draw = ImageDraw.Draw(sheet)
        for position, (number, frame) in enumerate(chunk):
            row, column = divmod(position, columns)
            left = _SHEET_GAP + column * (cell_px + _SHEET_GAP)
            top = _SHEET_GAP + row * (cell_px + _SHEET_GAP)
            left += (cell_px - frame.width) // 2  # the tag sits on the picture, not in the margin
            top += (cell_px - frame.height) // 2
            sheet.paste(frame, (left, top))
            text = str(number)
            box = draw.textbbox((0, 0), text, font=font)
            pad = max(4, cell_px // 40)
            draw.rectangle(
                (left, top, left + box[2] - box[0] + 2 * pad, top + box[3] - box[1] + 2 * pad),
                fill=_BADGE_FILL,
            )
            draw.text((left + pad - box[0], top + pad - box[1]), text, font=font, fill=_BADGE_TEXT)
        target = workdir / f"keyframe_sheet_{len(sheets) + 1:02d}.jpg"
        sheet.save(target, "JPEG", quality=85)
        sheets.append(ContactSheet(target, tuple(number for number, _ in chunk)))
    return sheets


def contact_sheet_listing(sheets: Sequence[ContactSheet], scene_ids: Sequence[str] = ()) -> str:
    """What the prompt says about the sheets: where each one is and which images it holds, then one
    line "ảnh N = cảnh S" per image (the cell numbered N). Without scene ids: just "ảnh N"."""
    lines = [
        "Các ảnh keyframe được ghép thành ảnh lưới: mỗi ô có số ảnh in lớn ở góc trên trái. "
        "Mở từng ảnh lưới theo đường dẫn:"
    ]
    for index, sheet in enumerate(sheets, 1):
        first, last = sheet.numbers[0], sheet.numbers[-1]
        lines.append(f"lưới {index} (ảnh {first}–{last}): {sheet.path}")
    lines.append("")
    for sheet in sheets:
        for number in sheet.numbers:
            scene = scene_ids[number - 1] if number <= len(scene_ids) else None
            lines.append(f"ảnh {number} = cảnh {scene}" if scene else f"ảnh {number}")
    return "\n".join(lines)
