"""Burned-in text OCR (Spec §8.3 step 7), provider selected by `Settings.ocr_provider`.

Default engine: EasyOCR. It ships a Vietnamese recognition model (`vi`, Latin script with
full tone marks), is pip-installable on Windows (wheels only, on the same torch the embedder
needs) and runs on CPU or CUDA. RapidOCR's stock ONNX models target Chinese/English and drop
Vietnamese diacritics, so it is not the default. The package lives in the optional `ml` extra.

Returned text is `normalize_text`-ed (NFC, whitespace collapsed); diacritics are kept.
"""

from importlib import import_module
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

from vian_studio.config import Settings
from vian_studio.intelligence.protocols import OcrEngine, OcrSpan, Point, require_package
from vian_studio.intelligence.text import normalize_text


def _use_gpu(device: str, importer: Any) -> bool:
    if device == "cpu":
        return False
    if device == "cuda":
        return True
    torch: Any = require_package("torch", "torch", importer)
    return bool(torch.cuda.is_available())


class EasyOcrEngine:
    def __init__(self, *, languages: list[str], device: str = "auto") -> None:
        easyocr: Any = require_package("easyocr", "easyocr", import_module)
        self.languages = list(languages)
        self.model_id = f"easyocr/{'+'.join(self.languages)}"
        self._reader = easyocr.Reader(self.languages, gpu=_use_gpu(device, import_module))

    def read(self, image: Path) -> list[OcrSpan]:
        with Image.open(image) as opened:  # decode via Pillow: WebP keyframes, unicode paths
            pixels = np.asarray(opened.convert("RGB"))
        spans: list[OcrSpan] = []
        for box, text, confidence in self._reader.readtext(pixels, detail=1):
            normalized = normalize_text(str(text))
            if not normalized:
                continue
            points: tuple[Point, ...] = tuple((float(x), float(y)) for x, y in box)
            spans.append(OcrSpan(normalized, float(confidence), points))
        return spans


def build_ocr_engine(settings: Settings) -> OcrEngine | None:
    if settings.ocr_provider == "none":
        return None
    return EasyOcrEngine(languages=settings.ocr_languages, device=settings.ocr_device)
