"""Adapter interfaces and value types for local transcription, OCR and embeddings.

Times are integer milliseconds on the source timeline. Vectors are 1-D float32 arrays,
L2-normalized by every embedder so a dot product is a cosine similarity.
"""

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType
from typing import Any, Protocol

import numpy as np
import numpy.typing as npt

from vian_studio.domain.errors import IntelligenceDependencyError

Vector = npt.NDArray[np.float32]
Point = tuple[float, float]


@dataclass(frozen=True)
class TranscriptWord:
    start_ms: int
    end_ms: int
    text: str
    probability: float | None = None

    def to_json(self) -> dict[str, Any]:
        return {
            "start_ms": self.start_ms,
            "end_ms": self.end_ms,
            "text": self.text,
            "probability": None if self.probability is None else round(self.probability, 4),
        }


@dataclass(frozen=True)
class TranscriptSegment:
    start_ms: int
    end_ms: int
    text: str
    words: tuple[TranscriptWord, ...] = ()


@dataclass(frozen=True)
class Transcript:
    language: str
    model: str
    segments: tuple[TranscriptSegment, ...] = ()

    @property
    def words(self) -> list[TranscriptWord]:
        return [word for segment in self.segments for word in segment.words]


@dataclass(frozen=True)
class OcrSpan:
    text: str
    confidence: float
    # Four corner points in image pixels, clockwise from top-left.
    box: tuple[Point, ...] = ()


class Transcriber(Protocol):
    model_id: str

    def transcribe(self, audio: Path, language: str = "vi") -> Transcript: ...


class OcrEngine(Protocol):
    model_id: str

    def read(self, image: Path) -> list[OcrSpan]: ...


class Embedder(Protocol):
    """Image and text towers of one pinned model; `version` names the index namespace."""

    model_id: str
    version: str
    dimension: int

    def embed_images(self, paths: Sequence[Path]) -> list[Vector]: ...

    def embed_text(self, text: str) -> Vector: ...


def require_package(module: str, package: str, importer: Callable[[str], ModuleType]) -> Any:
    """Import an optional ML module via `importer` or raise `IntelligenceDependencyError`."""
    try:
        return importer(module)
    except ModuleNotFoundError as exc:
        raise IntelligenceDependencyError(
            f"Thiếu gói phân tích hình ảnh/giọng nói ({package}, module {module!r}): "
            r"chạy scripts\build.ps1 -WithMl (hoặc `uv sync --extra ml`) rồi bấm Thử lại"
        ) from exc


def normalize_vector(vector: npt.ArrayLike) -> Vector:
    """Float32 copy with unit L2 norm; raises ValueError for empty, non-1-D or zero vectors."""
    array = np.asarray(vector, dtype=np.float32)
    if array.ndim != 1 or array.size == 0:
        raise ValueError("embedding must be a non-empty 1-D vector")
    norm = float(np.linalg.norm(array))
    if not np.isfinite(norm) or norm == 0.0:
        raise ValueError("embedding has zero or non-finite norm")
    normalized: Vector = (array / norm).astype(np.float32)
    return normalized
