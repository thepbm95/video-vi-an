"""On-disk vector storage and the per-embedder scene index (`data/indexes/<namespace>/`).

Namespace: `<version>-<model_key>` where `model_key` is the first 8 hex chars of
SHA-256(`model_id`) (model_id already names the pretrained weights). A new embedder version
or a different model with the same version label therefore never shares a directory or a file
with another one; old namespaces are left untouched. The index file also records model,
version and backend, and `load` refuses a file written for another identity.

Layout (all paths relative to `data_root`, validated by `resolve_under_data_root`):
- `indexes/<ns>/vectors/<scene_id>.npy` - one float32 vector per scene. The DB mapping is an
  `embeddings` row (entity_type=scene, entity_id, model, version, vector_ref=that path);
  vectors are never stored in SQLite.
- `indexes/<ns>/index.npz` - the searchable index, one file holding ids, the vector matrix
  and metadata (model, version, backend, fingerprint). Written to a temp file and `os.replace`d
  (retried briefly on Windows sharing violations), so readers always see a complete old or new
  index.

Freshness: `scene_index_fingerprint` hashes the namespace's DB mapping (scene id, vector_ref,
row `updated_at` of every embedding row whose scene still exists). Each rebuild stores the
fingerprint of the snapshot it was built from, and search rebuilds when the stored one no
longer matches, so a slower rebuild from an older snapshot that lands last heals on the next
search instead of hiding scenes forever. Search-triggered rebuilds are single-flight per
namespace within a process (`rebuild_lock` + a fingerprint re-check inside the lock).
Rebuilds write only eligible scenes
(`eligible_scene_clause`); eligibility changes are not part of the fingerprint because search
filters eligibility at query time anyway.

Search is an exact cosine search (one matrix-vector product over unit vectors). A restaurant
library is thousands of scenes, which exact search handles in milliseconds with no native
dependency and no approximation. The file records backend `numpy`, which `load` still checks.
"""

import hashlib
import logging
import os
import re
import threading
import time
import uuid
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import IO, Any

import numpy as np
import numpy.typing as npt
from sqlalchemy import select
from sqlalchemy.orm import Session

from vian_studio.config import Settings, resolve_under_data_root
from vian_studio.domain.enums import EmbeddingEntityType
from vian_studio.intelligence.eligibility import eligible_scene_clause
from vian_studio.intelligence.protocols import Vector, normalize_vector
from vian_studio.models import Embedding, Scene, SourceVideo

logger = logging.getLogger(__name__)

INDEX_FILENAME = "index.npz"
BACKEND = "numpy"  # recorded in the file; existing index files carry it, so keep it
REPLACE_ATTEMPTS = 5
REPLACE_BACKOFF_S = 0.05
_VERSION = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")
# Windows device names are reserved with or without an extension (e.g. "aux.v1").
_RESERVED = frozenset(
    {"con", "prn", "aux", "nul"}
    | {f"com{i}" for i in range(1, 10)}
    | {f"lpt{i}" for i in range(1, 10)}
)

Matrix = npt.NDArray[np.float32]


def _validate_version(version: str) -> None:
    if (
        not _VERSION.fullmatch(version)
        or ".." in version
        or version.endswith(".")
        or version.split(".", 1)[0].casefold() in _RESERVED
    ):
        raise ValueError(f"invalid embedding version for an index namespace: {version!r}")


def model_key(model: str) -> str:
    return hashlib.sha256(model.encode("utf-8")).hexdigest()[:8]


def index_namespace(version: str, model: str) -> str:
    """`indexes/<version>-<model_key>`; `version` must be one safe path segment."""
    _validate_version(version)
    return f"indexes/{version}-{model_key(model)}"


def vector_ref(version: str, model: str, scene_id: uuid.UUID) -> str:
    return f"{index_namespace(version, model)}/vectors/{scene_id}.npy"


def retry_on_sharing_violation[T](operation: Callable[[], T]) -> T:
    """Run `operation`, retrying briefly while Windows reports the file as in use
    (`PermissionError`): `REPLACE_ATTEMPTS` tries, `REPLACE_BACKOFF_S * attempt` apart."""
    for attempt in range(1, REPLACE_ATTEMPTS + 1):
        try:
            return operation()
        except PermissionError:
            if attempt == REPLACE_ATTEMPTS:
                raise
            time.sleep(REPLACE_BACKOFF_S * attempt)
    raise AssertionError("unreachable")


def replace_with_retry(source: Path, target: Path) -> None:
    """`os.replace`, retried a few times when Windows reports the target as in use."""
    retry_on_sharing_violation(lambda: os.replace(source, target))


def atomic_write(target: Path, write: Callable[[IO[bytes]], Any]) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    temp = target.with_name(f".{target.name}.{uuid.uuid4().hex}.tmp")
    try:
        with temp.open("wb") as handle:
            write(handle)
            handle.flush()
            os.fsync(handle.fileno())
        replace_with_retry(temp, target)
    finally:
        temp.unlink(missing_ok=True)


def save_vector(ref: str, vector: Vector, *, settings: Settings) -> Path:
    target = resolve_under_data_root(ref, settings=settings)
    array = normalize_vector(vector)
    atomic_write(target, lambda handle: np.save(handle, array, allow_pickle=False))
    return target


def load_vector(ref: str, *, settings: Settings) -> Vector:
    path = resolve_under_data_root(ref, settings=settings)
    return normalize_vector(np.load(path, allow_pickle=False))


def _top_k(
    ids: list[uuid.UUID], scores: npt.NDArray[np.float32], k: int
) -> list[tuple[uuid.UUID, float]]:
    pairs = [(ids[i], float(scores[i])) for i in range(len(ids))]
    pairs.sort(key=lambda pair: (-pair[1], str(pair[0])))
    return pairs[: max(0, k)]


class ExactCosineIndex:
    def __init__(self, ids: list[uuid.UUID], matrix: Matrix, fingerprint: str = "") -> None:
        self.ids = ids
        self.matrix = matrix
        self.dimension = int(matrix.shape[1])
        self.fingerprint = fingerprint

    def __len__(self) -> int:
        return len(self.ids)

    def search(self, query: Vector, k: int) -> list[tuple[uuid.UUID, float]]:
        """Top-`k` (id, cosine) pairs, best first; ties broken by id for determinism."""
        if not self.ids or k <= 0:
            return []
        scores: npt.NDArray[np.float32] = self.matrix @ normalize_vector(query)
        return _top_k(self.ids, scores, k)


class VectorIndexStore:
    """The index file of one (model, version) namespace."""

    def __init__(self, settings: Settings, *, model: str, version: str, dimension: int) -> None:
        self.settings = settings
        self.model = model
        self.version = version
        self.dimension = dimension
        self.backend = BACKEND
        self.namespace = index_namespace(version, model)
        self.path = resolve_under_data_root(f"{self.namespace}/{INDEX_FILENAME}", settings=settings)

    def rebuild(
        self, entries: Sequence[tuple[uuid.UUID, Vector]], fingerprint: str = ""
    ) -> ExactCosineIndex:
        """Replace the index with exactly `entries` (atomic). Raises ValueError on bad vectors."""
        ids = [scene_id for scene_id, _ in entries]
        matrix = np.zeros((len(entries), self.dimension), dtype=np.float32)
        for row, (scene_id, vector) in enumerate(entries):
            normalized = normalize_vector(vector)
            if normalized.shape[0] != self.dimension:
                raise ValueError(
                    f"vector for {scene_id} has dimension {normalized.shape[0]}, "
                    f"index expects {self.dimension}"
                )
            matrix[row] = normalized
        arrays: dict[str, Any] = {
            "ids": np.asarray([str(i) for i in ids], dtype="<U36"),
            "vectors": matrix,
            "model": np.asarray(self.model),
            "version": np.asarray(self.version),
            "backend": np.asarray(self.backend),
            "fingerprint": np.asarray(fingerprint),
        }
        index = ExactCosineIndex(ids, matrix, fingerprint)
        atomic_write(self.path, lambda handle: np.savez(handle, **arrays))
        return index

    def load(self) -> ExactCosineIndex | None:
        """The current index, or None if missing or built for another model/dimension/backend."""
        if not self.path.is_file():
            return None
        opened = retry_on_sharing_violation(lambda: np.load(self.path, allow_pickle=False))
        with opened as data:
            if (
                str(data["model"]) != self.model
                or str(data["version"]) != self.version
                or str(data["backend"]) != self.backend
            ):
                logger.warning("index %s was built for another embedder; ignored", self.path)
                return None
            matrix = np.asarray(data["vectors"], dtype=np.float32)
            if matrix.ndim != 2 or matrix.shape[1] != self.dimension:
                return None
            ids = [uuid.UUID(str(value)) for value in data["ids"]]
            fingerprint = str(data["fingerprint"]) if "fingerprint" in data else ""
        return ExactCosineIndex(ids, matrix, fingerprint)


_REBUILD_LOCKS: dict[Path, threading.Lock] = {}
_REBUILD_LOCKS_GUARD = threading.Lock()


def rebuild_lock(store: VectorIndexStore) -> threading.Lock:
    """The in-process lock serializing rebuilds of one namespace (single-flight)."""
    with _REBUILD_LOCKS_GUARD:
        return _REBUILD_LOCKS.setdefault(store.path, threading.Lock())


def _mapping_filter(store: VectorIndexStore) -> tuple[Any, ...]:
    return (
        Embedding.entity_type == EmbeddingEntityType.SCENE,
        Embedding.model == store.model,
        Embedding.version == store.version,
    )


def scene_index_fingerprint(store: VectorIndexStore, session: Session) -> str:
    """SHA-256 of the namespace's DB mapping over live scenes (see module docstring)."""
    rows = session.execute(
        select(Embedding.entity_id, Embedding.vector_ref, Embedding.updated_at)
        .join(Scene, Scene.id == Embedding.entity_id)
        .where(*_mapping_filter(store))
        .order_by(Embedding.entity_id)
    ).all()
    digest = hashlib.sha256()
    for scene_id, ref, updated_at in rows:
        digest.update(f"{scene_id}|{ref}|{updated_at.isoformat()}\n".encode())
    return digest.hexdigest()


def rebuild_scene_index(store: VectorIndexStore, session: Session) -> ExactCosineIndex:
    """Rebuild `store` from the DB mapping: scene embedding rows of its model/version whose
    scene still exists and is eligible (rows are not FK-bound, so dangling ones are skipped
    here and search joins hits back to live scenes again). Missing vector files are skipped
    with a warning. The stored fingerprint is taken before the rows are read, so a concurrent
    change makes it stale (and the next search rebuilds) rather than falsely current."""
    fingerprint = scene_index_fingerprint(store, session)
    rows = session.execute(
        select(Embedding.entity_id, Embedding.vector_ref)
        .join(Scene, Scene.id == Embedding.entity_id)
        .join(SourceVideo, Scene.source_video_id == SourceVideo.id)
        .where(*_mapping_filter(store), eligible_scene_clause())
        .order_by(Embedding.entity_id)
    ).all()
    entries: list[tuple[uuid.UUID, Vector]] = []
    for scene_id, ref in rows:
        try:
            entries.append((scene_id, load_vector(ref, settings=store.settings)))
        except FileNotFoundError:
            logger.warning("vector file %s for scene %s is missing; skipped", ref, scene_id)
    return store.rebuild(entries, fingerprint)
