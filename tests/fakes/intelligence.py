"""Deterministic stand-ins for the local ML adapters: no models, no downloads, no network.

`FakeEmbedder` is NOT a model and says nothing about retrieval quality. It projects text onto a
fixed set of hand-written concept axes (a keyword/phrase lexicon over NFC, case-folded tokens,
diacritics kept) plus a small bias axis, then L2-normalizes. Synonyms share an axis ("súp" and
"canh" both land on `soup`), which is just enough "semantics" for tests to prove that the
pipeline ranks by vector similarity, filters ineligible scenes and combines score factors. An
"image" is embedded through the caption the test registers for its path.
"""

import unicodedata
from collections.abc import Sequence
from pathlib import Path

import numpy as np

from vian_studio.intelligence.protocols import (
    OcrSpan,
    Transcript,
    TranscriptSegment,
    TranscriptWord,
    Vector,
)

CONCEPTS: dict[str, tuple[str, ...]] = {
    "soup": ("múc canh", "canh", "súp", "muôi", "nồi canh", "bát canh"),
    "family_meal": ("mâm cơm", "gia đình", "bữa cơm", "cả nhà", "quây quần"),
    "guest_joy": ("khách", "thực khách", "cười", "vui vẻ", "niềm vui"),
    "wood_green": ("không gian", "gỗ", "cây", "cây xanh", "nội thất"),
    "braise": ("kho", "kho tộ", "nước màu", "niêu", "thịt kho", "cá kho"),
    "grill": ("nướng", "than hoa", "khói"),
    "drink": ("trà", "nước uống", "ly"),
}
BIAS = 0.05


def _tokens(text: str) -> list[str]:
    return unicodedata.normalize("NFC", text).casefold().split()


def concept_vector(text: str) -> Vector:
    tokens = _tokens(text)
    values: list[float] = []
    for phrases in CONCEPTS.values():
        hits = 0
        for phrase in phrases:
            words = _tokens(phrase)
            size = len(words)
            hits += sum(1 for i in range(len(tokens) - size + 1) if tokens[i : i + size] == words)
        values.append(float(hits))
    values.append(BIAS)
    vector = np.asarray(values, dtype=np.float32)
    norm = float(np.linalg.norm(vector))
    return vector / norm


class FakeEmbedder:
    """Concept-axis embedder (see module docstring). Captions are keyed by resolved path."""

    def __init__(self, *, model_id: str = "fake-concepts", version: str = "fake-v1") -> None:
        self.model_id = model_id
        self.version = version
        self.dimension = len(CONCEPTS) + 1
        self.captions: dict[Path, str] = {}
        self.image_calls = 0

    def caption(self, path: Path, text: str) -> None:
        self.captions[path.resolve()] = text

    def embed_images(self, paths: Sequence[Path]) -> list[Vector]:
        self.image_calls += 1
        vectors: list[Vector] = []
        for path in paths:
            if not path.is_file():
                raise FileNotFoundError(path)
            vectors.append(concept_vector(self.captions.get(path.resolve(), "")))
        return vectors

    def embed_text(self, text: str) -> Vector:
        return concept_vector(text)


class FakeTranscriber:
    """Returns the registered words for any audio file (times are source milliseconds)."""

    def __init__(self, words: Sequence[tuple[int, int, str]], *, language: str = "vi") -> None:
        self.model_id = "fake-whisper"
        self.words = [TranscriptWord(start, end, text, 0.9) for start, end, text in words]
        self.language = language
        self.calls: list[tuple[Path, str]] = []

    def transcribe(self, audio: Path, language: str = "vi") -> Transcript:
        if not audio.is_file():
            raise FileNotFoundError(audio)
        self.calls.append((audio, language))
        segment = TranscriptSegment(
            start_ms=self.words[0].start_ms if self.words else 0,
            end_ms=self.words[-1].end_ms if self.words else 0,
            text=" ".join(word.text for word in self.words),
            words=tuple(self.words),
        )
        return Transcript(
            language=language,
            model=self.model_id,
            segments=(segment,) if self.words else (),
        )


class FakeOcr:
    """Returns the registered spans for a keyframe path (resolved), else nothing."""

    def __init__(self) -> None:
        self.model_id = "fake-ocr"
        self.spans: dict[Path, list[OcrSpan]] = {}

    def register(self, path: Path, *spans: tuple[str, float]) -> None:
        box = ((0.0, 0.0), (10.0, 0.0), (10.0, 5.0), (0.0, 5.0))
        self.spans[path.resolve()] = [OcrSpan(text, confidence, box) for text, confidence in spans]

    def read(self, image: Path) -> list[OcrSpan]:
        if not image.is_file():
            raise FileNotFoundError(image)
        return list(self.spans.get(image.resolve(), []))
