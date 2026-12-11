"""Technical QC of a rendered draft (Spec §17.1), from ffprobe plus one FFmpeg analysis pass.

`TechnicalQcService.check(path, timeline)` never raises for a bad file: an unreadable or
undecodable render is a failed report (`unplayable`). Error codes (each blocks the draft):

- `unplayable`, `container`, `video_codec` (H.264), `pixel_format` (yuv420p), `audio_codec`
  (AAC), `audio_missing` (waived for an explicit silent export), `rotation`, `resolution`
  (1080x1920 review / 540x960 preview), `frame_rate` (the configured FPS), `duration`
  (the window applies to the script: the end card, `end_card_ms`, is subtracted;
  `duration_mismatch` compares with the expected length, card included),
  `duration_mismatch`, `av_desync`;
- `black_edge` (a black band of at least 30 % of the height along the top or bottom of the
  picture while the rest is lit: `qc/black_edge.py`; along a side it is only a warning);
- `black_frames` (a `blackdetect` segment of at least `qc_black_min_ms`, about one frame; the
  dip of a deliberate `fade_black` transition is not one: `_dip_windows`), `audio_clipped`
  (peak at 0 dBFS), `audio_silent` (a silent track; only a warning for an explicit silent export,
  `Settings.render_allow_silent`, of a render with no source audio, music or voice-over);
- `text_overflow` (an overlay no longer fits the safe zone, or runs past the video; the layout
  is the one the renderer used), `tts_cut_off` / `tts_too_long` (the voice-over does not fit
  between its start and the end of the script, i.e. the video without its end card, or
  exceeds its budget).

Warnings never block: long silent gaps (`silence_gap`), unusual loudness (`loudness`).
"""

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from vian_studio.config import Settings
from vian_studio.domain.enums import QcStatus
from vian_studio.domain.errors import InvalidMediaError
from vian_studio.media.ffmpeg import (
    SAFE_INPUT_ARGS,
    FfmpegTools,
    MediaCommandError,
    MediaToolTimeoutError,
    run_tool,
)
from vian_studio.media.probe import MediaInfo, parse_probe_output
from vian_studio.planning.schemas import Timeline
from vian_studio.qc.black_edge import HEIGHT, SAMPLE_FPS, WIDTH, black_edges
from vian_studio.rendering.audio_policy import silent_export_allowed
from vian_studio.rendering.filtergraph import RenderQuality, profile_for
from vian_studio.rendering.look_layout import text_box
from vian_studio.rendering.subtitles import (
    ApproxMeasure,
    PillowMeasure,
    TextLayouter,
    find_font,
)

PROBE_TIMEOUT = 60.0
DURATION_TOLERANCE_MS = 750
AV_DESYNC_MS = 700
FPS_TOLERANCE = 0.5
CLIP_PEAK_DB = -0.1
SILENT_MEAN_DB = -70.0
LOUDNESS_RANGE_LUFS = (-26.0, -9.0)
BLACK_PIXEL_THRESHOLD = 0.10
DIP_SLACK_MS = 100  # around a fade_black window: encoder/frame rounding
SILENCE_NOISE_DB = -50

_BLACK = re.compile(r"black_start:(?P<start>[\d.]+)\s+black_end:(?P<end>[\d.]+)")
_SILENCE_END = re.compile(
    r"silence_end:\s*(?P<end>[\d.]+)\s*\|\s*silence_duration:\s*(?P<d>[\d.]+)"
)
_MEAN = re.compile(r"mean_volume:\s*(?P<v>-?[\d.]+|-?inf)\s*dB")
_MAX = re.compile(r"max_volume:\s*(?P<v>-?[\d.]+|-?inf)\s*dB")
_HIST0 = re.compile(r"histogram_0db:\s*(?P<n>\d+)")
_LUFS = re.compile(r"I:\s*(?P<v>-?[\d.]+|-?inf)\s*LUFS")

Severity = Literal["error", "warning"]


def _inside_any(segment: dict[str, int], windows: list[tuple[int, int]]) -> bool:
    return any(lo <= segment["start_ms"] and segment["end_ms"] <= hi for lo, hi in windows)


@dataclass(frozen=True)
class QcFinding:
    code: str
    severity: Severity
    message: str
    at_ms: int | None = None

    def to_json(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "severity": self.severity,
            "message": self.message,
            "at_ms": self.at_ms,
        }


@dataclass(frozen=True)
class VoiceoverExpectation:
    """The voice-over that was mixed in: where it starts and how long the asset really is."""

    start_ms: int
    duration_ms: int
    max_duration_ms: int


@dataclass(frozen=True)
class TechnicalQcReport:
    findings: tuple[QcFinding, ...] = ()
    metrics: dict[str, Any] = field(default_factory=dict)

    @property
    def errors(self) -> tuple[QcFinding, ...]:
        return tuple(f for f in self.findings if f.severity == "error")

    @property
    def warnings(self) -> tuple[QcFinding, ...]:
        return tuple(f for f in self.findings if f.severity == "warning")

    @property
    def passed(self) -> bool:
        return not self.errors

    @property
    def status(self) -> QcStatus:
        return QcStatus.PASSED if self.passed else QcStatus.FAILED

    def to_json(self) -> dict[str, Any]:
        return {
            "status": self.status.value,
            "findings": [finding.to_json() for finding in self.findings],
            "metrics": self.metrics,
        }

    def summary(self) -> str:
        return "; ".join(f"{f.code}: {f.message}" for f in self.errors) or "passed"


def _db(raw: str) -> float:
    return float("-inf") if "inf" in raw else float(raw)


def _ms(seconds: str) -> int:
    return round(float(seconds) * 1000)


class TechnicalQcService:
    def __init__(
        self,
        settings: Settings,
        tools: FfmpegTools,
        layouter: TextLayouter | None = None,
    ) -> None:
        self.settings = settings
        self.tools = tools
        if layouter is None:
            font = find_font(settings)
            layouter = TextLayouter(
                PillowMeasure(font) if font is not None else ApproxMeasure(),
                balance=settings.render_text_looks,
            )
        self.layouter = layouter

    def check(
        self,
        path: Path,
        timeline: Timeline,
        *,
        quality: RenderQuality = RenderQuality.REVIEW,
        voiceover: VoiceoverExpectation | None = None,
        expected_duration_ms: int | None = None,
        end_card_ms: int = 0,
    ) -> TechnicalQcReport:
        found: list[QcFinding] = []
        metrics: dict[str, Any] = {"quality": quality.value}
        probed = self._probe(path, found)
        if probed is None:
            return TechnicalQcReport(tuple(found), metrics)
        info, raw = probed
        expected = (
            expected_duration_ms if expected_duration_ms is not None else timeline.duration_ms
        )
        # Sound is expected (a missing or silent track is an error) unless the owner explicitly
        # asked for a silent export AND the render has no source audio, music or voice-over.
        silent_ok = silent_export_allowed(
            timeline.tracks.audio, self.settings, voiceover=voiceover is not None
        )
        self._format(found, metrics, info, raw, quality, expected, silent_ok, end_card_ms)
        self._text(found, timeline, info.duration_ms)
        if voiceover is not None:
            # the voice-over belongs to the script: it must end before the end card starts
            self._voiceover(found, voiceover, info.duration_ms - end_card_ms)
        self._analysis(found, metrics, path, info, silent_ok, timeline)
        self._black_edge(found, metrics, path)
        return TechnicalQcReport(tuple(found), metrics)

    # ------------------------------------------------------------------ probe
    def _probe(self, path: Path, found: list[QcFinding]) -> tuple[MediaInfo, dict[str, Any]] | None:
        if not path.is_file():
            found.append(QcFinding("unplayable", "error", f"{path.name}: the file does not exist"))
            return None
        args = [
            self.tools.ffprobe, "-v", "error", *SAFE_INPUT_ARGS, "-print_format", "json",
            "-show_format", "-show_streams", str(path),
        ]  # fmt: skip
        try:
            stdout = run_tool(args, timeout=PROBE_TIMEOUT, paths=(path,))
            data = json.loads(stdout.decode("utf-8", errors="replace"))
            if not isinstance(data, dict):
                raise InvalidMediaError("unreadable ffprobe output")
            info = parse_probe_output(data, path.name)
        except (MediaCommandError, InvalidMediaError, json.JSONDecodeError) as exc:
            found.append(QcFinding("unplayable", "error", f"{path.name}: {exc}"[:300]))
            return None
        return info, data

    # ------------------------------------------------------------------ format
    def _format(
        self,
        found: list[QcFinding],
        metrics: dict[str, Any],
        info: MediaInfo,
        raw: dict[str, Any],
        quality: RenderQuality,
        expected_ms: int,
        silent_ok: bool,
        end_card_ms: int,
    ) -> None:
        profile = profile_for(quality, self.settings)
        video = next((s for s in raw["streams"] if s.get("codec_type") == "video"), None)
        if video is None:
            found.append(QcFinding("unplayable", "error", "the file has no video stream"))
            return
        container = str((raw.get("format") or {}).get("format_name") or "")
        pix_fmt = str(video.get("pix_fmt") or "")
        metrics.update(
            width=info.display_width,
            height=info.display_height,
            fps=round(info.fps, 3),
            duration_ms=info.duration_ms,
            video_codec=info.video_codec,
            audio_codec=info.audio_codec,
            pix_fmt=pix_fmt,
            container=container,
            rotation=info.rotation,
            expected_duration_ms=expected_ms,
            end_card_ms=end_card_ms,
        )

        def error(code: str, message: str) -> None:
            found.append(QcFinding(code, "error", message))

        if "mp4" not in container:
            error("container", f"the container is {container!r}, not MP4")
        if info.video_codec != "h264":
            error("video_codec", f"the video codec is {info.video_codec}, not h264")
        if pix_fmt != "yuv420p":
            error("pixel_format", f"the pixel format is {pix_fmt or 'unknown'}, not yuv420p")
        if not info.has_audio:
            if not silent_ok:
                error("audio_missing", "the file has no audio track")
        elif info.audio_codec != "aac":
            error("audio_codec", f"the audio codec is {info.audio_codec}, not aac")
        if info.rotation:
            error("rotation", f"the file carries a display rotation of {info.rotation} degrees")
        if (info.display_width, info.display_height) != (profile.width, profile.height):
            error(
                "resolution",
                f"the size is {info.display_width}x{info.display_height}, expected "
                f"{profile.width}x{profile.height}",
            )
        if abs(info.fps - self.settings.render_fps) > FPS_TOLERANCE:
            error(
                "frame_rate",
                f"the frame rate is {info.fps:.2f}, expected {self.settings.render_fps}",
            )
        low, high = self.settings.qc_min_duration_ms, self.settings.qc_max_duration_ms
        script_ms = info.duration_ms - end_card_ms  # the window is for the script itself
        if not low <= script_ms <= high:
            card = f" ({end_card_ms} ms of it the end card)" if end_card_ms else ""
            error(
                "duration",
                f"the duration is {info.duration_ms} ms{card}, allowed {low}-{high} ms",
            )
        if abs(info.duration_ms - expected_ms) > DURATION_TOLERANCE_MS:
            error(
                "duration_mismatch",
                f"the duration is {info.duration_ms} ms but the plan lasts {expected_ms} ms",
            )
        if (
            info.has_audio
            and info.audio_duration_ms is not None
            and info.video_duration_ms is not None
            and abs(info.audio_duration_ms - info.video_duration_ms) > AV_DESYNC_MS
        ):
            error(
                "av_desync",
                f"audio lasts {info.audio_duration_ms} ms but video {info.video_duration_ms} ms",
            )

    # ------------------------------------------------------------------ text, voice-over
    def _text(self, found: list[QcFinding], timeline: Timeline, duration_ms: int) -> None:
        # Overlapping transitions (dissolve, slide, zoom...) make the rendered video shorter
        # than the planned timeline, and the renderer clamps text to the rendered end. Text is
        # only late when it runs past the planned timeline (or past the file, whichever is longer).
        limit_ms = max(duration_ms, timeline.duration_ms)
        looks = self.settings.render_text_looks  # a drawn look: its picture's box
        for index, overlay in enumerate(timeline.tracks.text):
            layout = text_box(overlay, timeline.font_pack, looks, self.layouter)
            if not layout.fits:
                found.append(
                    QcFinding(
                        "text_overflow",
                        "error",
                        f"overlay {index} does not fit the safe zone: {'; '.join(layout.problems)}",
                        overlay.start_ms,
                    )
                )
            elif overlay.end_ms > limit_ms + DURATION_TOLERANCE_MS:
                found.append(
                    QcFinding(
                        "text_overflow",
                        "error",
                        f"overlay {index} ends at {overlay.end_ms} ms, after the video "
                        f"({duration_ms} ms)",
                        overlay.start_ms,
                    )
                )

    @staticmethod
    def _voiceover(found: list[QcFinding], voice: VoiceoverExpectation, duration_ms: int) -> None:
        if voice.duration_ms > voice.max_duration_ms:
            found.append(
                QcFinding(
                    "tts_too_long",
                    "error",
                    f"the voice-over lasts {voice.duration_ms} ms, over its budget of "
                    f"{voice.max_duration_ms} ms",
                    voice.start_ms,
                )
            )
        if voice.start_ms + voice.duration_ms > duration_ms + 100:
            found.append(
                QcFinding(
                    "tts_cut_off",
                    "error",
                    f"the voice-over ({voice.start_ms} ms + {voice.duration_ms} ms) is cut off "
                    f"by the end of the script ({duration_ms} ms)",
                    voice.start_ms,
                )
            )

    # ------------------------------------------------------------------ black band along an edge
    def _black_edge(self, found: list[QcFinding], metrics: dict[str, Any], path: Path) -> None:
        """A frame with a black band (30 % or more) along an edge and the rest lit: the first frame
        of a clip that opens on a black half, a picture that did not fill its slot. A file that
        cannot be read again is left to `_analysis`, which has already said so."""
        args = [
            self.tools.ffmpeg, "-nostdin", "-hide_banner", "-v", "error",
            *SAFE_INPUT_ARGS, "-i", str(path), "-an",
            "-vf", f"fps={SAMPLE_FPS},scale={WIDTH}:{HEIGHT}:flags=area,format=gray",
            "-f", "rawvideo", "-",
        ]  # fmt: skip
        try:
            frames = run_tool(args, timeout=self.settings.render_timeout_s, paths=(path,))
        except (MediaCommandError, MediaToolTimeoutError):
            return
        bands = black_edges(frames)
        metrics["black_edges"] = [band.to_json() for band in bands]
        # A band along the top or bottom is a picture that did not fill its slot (an error). One
        # along a side only warns: a 3D scene on a dark stage (the flying pictures) has them.
        for severity, wanted in (("error", ("top", "bottom")), ("warning", ("left", "right"))):
            mine = [band for band in bands if band.edge in wanted]
            if mine:
                first = mine[0]
                found.append(
                    QcFinding(
                        "black_edge",
                        "error" if severity == "error" else "warning",
                        f"{len(mine)} frame run(s) with a black band along the {first.edge} edge "
                        f"({round(first.share * 100)} % of the picture); the first spans "
                        f"{first.start_ms}-{first.end_ms} ms",
                        first.start_ms,
                    )
                )

    # ------------------------------------------------------------------ analysis pass
    def _dip_windows(self, timeline: Timeline | None) -> list[tuple[int, int]]:
        """Where a deliberate `fade_black` transition may be fully black: from just before the
        boundary with the next clip to its (at most `render_dissolve_ms`) overlap and a little
        more. A black segment inside one is the dip, not a defect; anywhere else it is."""
        if timeline is None:
            return []
        clips = timeline.tracks.video
        return [
            (
                clip.timeline_in_ms + clip.duration_ms - DIP_SLACK_MS,
                clip.timeline_in_ms
                + clip.duration_ms
                + self.settings.render_dissolve_ms
                + DIP_SLACK_MS,
            )
            for clip in clips[:-1]
            if clip.transition_out == "fade_black"
        ]

    def _analysis(
        self,
        found: list[QcFinding],
        metrics: dict[str, Any],
        path: Path,
        info: MediaInfo,
        silent_ok: bool,
        timeline: Timeline | None = None,
    ) -> None:
        args = [
            self.tools.ffmpeg, "-nostdin", "-hide_banner", "-v", "info",
            *SAFE_INPUT_ARGS, "-i", str(path),
            "-vf", f"blackdetect=d={self.settings.qc_black_min_ms / 1000:.3f}:"
            f"pix_th={BLACK_PIXEL_THRESHOLD}",
        ]  # fmt: skip
        if info.has_audio:
            args += [
                "-af",
                f"volumedetect,silencedetect=n={SILENCE_NOISE_DB}dB:"
                f"d={self.settings.qc_silence_min_ms / 1000:.3f},ebur128=framelog=quiet",
            ]
        args += ["-f", "null", "-"]
        try:
            text = run_tool(
                args,
                timeout=self.settings.render_timeout_s,
                paths=(path,),
                capture_stderr=True,
            ).decode("utf-8", errors="replace")
        except (MediaCommandError, MediaToolTimeoutError) as exc:
            found.append(
                QcFinding("unplayable", "error", f"the file cannot be decoded: {exc}"[:300])
            )
            return

        segments = [
            {"start_ms": _ms(m["start"]), "end_ms": _ms(m["end"])} for m in _BLACK.finditer(text)
        ]
        windows = self._dip_windows(timeline)
        blacks = [s for s in segments if not _inside_any(s, windows)]
        metrics["black_segments"] = blacks
        metrics["black_dips"] = [s for s in segments if _inside_any(s, windows)]
        if blacks:
            first = blacks[0]
            found.append(
                QcFinding(
                    "black_frames",
                    "error",
                    f"{len(blacks)} black segment(s); the first spans {first['start_ms']}-"
                    f"{first['end_ms']} ms",
                    first["start_ms"],
                )
            )
        if not info.has_audio:
            return
        mean_match, max_match = _MEAN.search(text), _MAX.search(text)
        mean_db = _db(mean_match["v"]) if mean_match else float("-inf")
        max_db = _db(max_match["v"]) if max_match else float("-inf")
        zero_db = _HIST0.search(text)
        lufs_match = _LUFS.search(text)
        lufs = _db(lufs_match["v"]) if lufs_match else None
        silences = [_ms(m["end"]) - _ms(m["d"]) for m in _SILENCE_END.finditer(text)]
        metrics.update(
            mean_volume_db=mean_db,
            max_volume_db=max_db,
            integrated_lufs=lufs,
            silence_segments=silences,
            near_full_scale_samples=int(zero_db["n"]) if zero_db else 0,
        )
        # Clipping is a PEAK at full scale. `histogram_0db` counts samples within 1 dB of it (a
        # limited, loud mix has many); it is reported but never decides.
        if max_db >= CLIP_PEAK_DB:
            found.append(
                QcFinding("audio_clipped", "error", f"the audio peaks at {max_db} dBFS (clipping)")
            )
        if mean_db <= SILENT_MEAN_DB:
            found.append(
                QcFinding(
                    "audio_silent",
                    "warning" if silent_ok else "error",
                    "the audio track is silent",
                )
            )
        elif silences:
            found.append(
                QcFinding(
                    "silence_gap",
                    "warning",
                    f"{len(silences)} silent gap(s) of at least "
                    f"{self.settings.qc_silence_min_ms} ms",
                    silences[0],
                )
            )
        if lufs is not None and mean_db > SILENT_MEAN_DB:
            low, high = LOUDNESS_RANGE_LUFS
            if not low <= lufs <= high:
                found.append(
                    QcFinding(
                        "loudness",
                        "warning",
                        f"integrated loudness {lufs} LUFS is outside {low}..{high}",
                    )
                )
