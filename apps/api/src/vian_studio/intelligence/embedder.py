"""OpenCLIP image/text embeddings for keyframes and queries (Spec §8.3 step 8).

One pinned model per `Settings.embedder_version`: architecture `embedder_model`, weights
`embedder_pretrained` (default: multilingual XLM-RoBERTa text tower + ViT-B/32, LAION-5B, so
Vietnamese queries share a space with keyframes). The adapter records `model_id`
(`open_clip/<model>/<pretrained>`), `version` and `dimension`; vectors are L2-normalized.
`open_clip_torch`/`torch` are in the optional `ml` extra and imported only here.
"""

from collections.abc import Sequence
from importlib import import_module
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

from vian_studio.config import Settings
from vian_studio.intelligence.protocols import (
    Embedder,
    Vector,
    normalize_vector,
    require_package,
)


def open_clip_model_id(model: str, pretrained: str) -> str:
    """The `embeddings.model` value recorded for an OpenCLIP model + weights."""
    return f"open_clip/{model}/{pretrained}"


class OpenClipEmbedder:
    def __init__(
        self,
        *,
        model: str,
        pretrained: str,
        version: str,
        device: str = "auto",
        batch_size: int = 16,
    ) -> None:
        open_clip: Any = require_package("open_clip", "open_clip_torch", import_module)
        torch: Any = require_package("torch", "torch", import_module)
        if device == "auto":
            device = "cuda" if torch.cuda.is_available() else "cpu"
        self._torch = torch
        self._device = device
        self.batch_size = max(1, batch_size)
        self.model_id = open_clip_model_id(model, pretrained)
        self.version = version
        self._model, _, self._preprocess = open_clip.create_model_and_transforms(
            model, pretrained=pretrained, device=device
        )
        self._model.eval()
        self._tokenizer = open_clip.get_tokenizer(model)
        self.dimension = int(self.embed_text("kiểm tra").shape[0])

    def _to_vectors(self, features: Any) -> list[Vector]:
        array = np.asarray(features.float().cpu().numpy(), dtype=np.float32)
        return [normalize_vector(row) for row in array]

    def embed_images(self, paths: Sequence[Path]) -> list[Vector]:
        vectors: list[Vector] = []
        for start in range(0, len(paths), self.batch_size):
            batch = []
            for path in paths[start : start + self.batch_size]:
                with Image.open(path) as image:
                    batch.append(self._preprocess(image.convert("RGB")))
            with self._torch.no_grad():
                tensor = self._torch.stack(batch).to(self._device)
                vectors.extend(self._to_vectors(self._model.encode_image(tensor)))
        return vectors

    def embed_text(self, text: str) -> Vector:
        with self._torch.no_grad():
            tokens = self._tokenizer([text]).to(self._device)
            return self._to_vectors(self._model.encode_text(tokens))[0]


def build_embedder(settings: Settings) -> Embedder | None:
    if settings.embedder_provider == "none":
        return None
    return OpenClipEmbedder(
        model=settings.embedder_model,
        pretrained=settings.embedder_pretrained,
        version=settings.embedder_version,
        device=settings.embedder_device,
        batch_size=settings.embedder_batch_size,
    )
