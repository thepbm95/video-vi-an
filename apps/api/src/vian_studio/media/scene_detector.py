"""Shot detection on the analysis proxy with PySceneDetect (Spec §8.3 steps 3-4).

Rule: run `AdaptiveDetector` first. When it yields at most one scene for a clip long enough to
hold two (`duration >= 2 * min_scene_len`), run `ContentDetector` and keep its result only if it
finds more scenes. Spans are contiguous, cover the whole clip and are at least `min_scene_len`
long (PySceneDetect merges shorter shots into a neighbour).
"""

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from scenedetect import (  # type: ignore[import-untyped]
    AdaptiveDetector,
    ContentDetector,
    SceneManager,
    open_video,
)

from vian_studio.config import Settings
from vian_studio.domain.errors import InvalidMediaError

DETECTOR_ADAPTIVE = "adaptive"
DETECTOR_CONTENT = "content"
DETECTOR_WHOLE = "whole"


@dataclass(frozen=True, order=True)
class SceneSpan:
    start_ms: int
    end_ms: int
    detector: str = field(default=DETECTOR_ADAPTIVE, compare=False)

    def __post_init__(self) -> None:
        if self.start_ms < 0 or self.end_ms <= self.start_ms:
            raise ValueError(f"invalid scene span {self.start_ms}-{self.end_ms} ms")

    @property
    def duration_ms(self) -> int:
        return self.end_ms - self.start_ms


class SceneDetector:
    def __init__(
        self,
        *,
        adaptive_threshold: float = 3.0,
        content_threshold: float = 27.0,
        min_scene_len_ms: int = 500,
    ) -> None:
        self.adaptive_threshold = adaptive_threshold
        self.content_threshold = content_threshold
        self.min_scene_len_ms = min_scene_len_ms

    @classmethod
    def from_settings(cls, settings: Settings) -> "SceneDetector":
        return cls(
            adaptive_threshold=settings.scene_adaptive_threshold,
            content_threshold=settings.scene_content_threshold,
            min_scene_len_ms=settings.scene_min_length_ms,
        )

    def detect(self, proxy: Path) -> list[SceneSpan]:
        try:
            video = open_video(str(proxy))
            fps = float(video.frame_rate)
            duration_ms = round(video.duration.seconds * 1000)
        except OSError:
            raise  # transient (busy/locked file, disk): the job handler retries it
        except Exception as exc:  # PySceneDetect/OpenCV raise assorted types on bad input
            raise InvalidMediaError(f"{proxy.name}: cannot open for scene detection") from exc
        if fps <= 0 or duration_ms <= 0:
            raise InvalidMediaError(f"{proxy.name}: no frames for scene detection")
        min_frames = max(1, round(self.min_scene_len_ms * fps / 1000))

        spans = self._run(
            video,
            AdaptiveDetector(adaptive_threshold=self.adaptive_threshold, min_scene_len=min_frames),
            DETECTOR_ADAPTIVE,
        )
        if len(spans) <= 1 and duration_ms >= 2 * self.min_scene_len_ms:
            video.reset()
            fallback = self._run(
                video,
                ContentDetector(threshold=self.content_threshold, min_scene_len=min_frames),
                DETECTOR_CONTENT,
            )
            if len(fallback) > len(spans):
                spans = fallback
        if not spans:
            spans = [SceneSpan(0, duration_ms, DETECTOR_WHOLE)]
        return spans

    @staticmethod
    def _run(video: Any, detector: Any, name: str) -> list[SceneSpan]:
        manager = SceneManager()
        manager.add_detector(detector)
        try:
            manager.detect_scenes(video=video, show_progress=False)
            scenes = manager.get_scene_list(start_in_scene=True)
        except OSError:
            raise
        except Exception as exc:
            raise InvalidMediaError(f"scene detection failed while decoding ({name})") from exc
        spans: list[SceneSpan] = []
        for start, end in scenes:
            start_ms = round(start.seconds * 1000)
            end_ms = round(end.seconds * 1000)
            if end_ms > start_ms:
                spans.append(SceneSpan(start_ms, end_ms, name))
        return spans
