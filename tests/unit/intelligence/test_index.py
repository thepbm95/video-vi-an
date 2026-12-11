import os
import uuid
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from vian_studio.config import Settings
from vian_studio.domain.errors import IntelligenceDependencyError, UnsafePathError
from vian_studio.intelligence import embedder, ocr, transcriber
from vian_studio.intelligence import index as index_module
from vian_studio.intelligence.index import (
    VectorIndexStore,
    index_namespace,
    load_vector,
    model_key,
    save_vector,
    vector_ref,
)
from vian_studio.intelligence.scene_search import ScoreWeights, combine_score, scene_quality
from vian_studio.intelligence.text import fold_diacritics, normalize_text, tokens


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(_env_file=None, data_root=tmp_path / "data")


def _unit(*values: float) -> np.ndarray[Any, np.dtype[np.float32]]:
    vector = np.asarray(values, dtype=np.float32)
    return vector / np.linalg.norm(vector)


# --------------------------------------------------------------------------- text


def test_normalize_text_composes_vietnamese_and_collapses_whitespace() -> None:
    decomposed = "  Cá   kho tộ\n​ngon  "

    normalized = normalize_text(decomposed)

    assert normalized == "Cá kho tộ ngon"
    assert normalized == normalize_text(normalized)  # idempotent
    assert "́" not in normalized


def test_fold_is_only_a_matching_form() -> None:
    assert fold_diacritics("Đậu hũ CƯỜI") == "dau hu cuoi"
    assert tokens("Múc canh, và  mâm cơm!") == ["múc", "canh", "và", "mâm", "cơm"]


# --------------------------------------------------------------------------- index


def test_index_namespace_is_per_version_and_model(settings: Settings) -> None:
    v1 = index_namespace("clip-v1", "open_clip/A/laion")
    assert v1 == f"indexes/clip-v1-{model_key('open_clip/A/laion')}"
    assert len(model_key("open_clip/A/laion")) == 8
    assert index_namespace("clip-v2", "open_clip/A/laion") != v1
    assert index_namespace("clip-v1", "open_clip/A/other") != v1  # same version, other weights


@pytest.mark.parametrize(
    "bad",
    [
        "../escape",
        "a/b",
        "",
        ".hidden",
        "x" * 65,
        "trailing.",
        "CON",
        "con",
        "Nul",
        "aux.v1",
        "COM1",
        "lpt9",
        "prn",
    ],
)
def test_unsafe_or_reserved_versions_are_rejected(bad: str) -> None:
    with pytest.raises(ValueError):
        index_namespace(bad, "m")


def test_lookalike_versions_are_allowed() -> None:
    for good in ("console-v1", "com10", "lpt0", "v1.2", "nul_x"):
        assert index_namespace(good, "m").startswith(f"indexes/{good}-")


def test_rebuild_writes_one_file_atomically_and_search_ranks_by_cosine(settings: Settings) -> None:
    store = VectorIndexStore(settings, model="m", version="clip-v1", dimension=3)
    a, b, c = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()

    store.rebuild([(a, _unit(1, 0, 0)), (b, _unit(0, 1, 0)), (c, _unit(1, 1, 0))], "fp-1")

    directory = settings.data_root / index_namespace("clip-v1", "m")
    assert store.path == directory / "index.npz"
    assert [p.name for p in directory.iterdir()] == ["index.npz"]  # no temp leftovers
    loaded = store.load()
    assert loaded is not None
    assert len(loaded) == 3
    assert loaded.fingerprint == "fp-1"
    hits = loaded.search(_unit(1, 0.1, 0), k=2)
    assert [scene_id for scene_id, _ in hits] == [a, c]
    assert hits[0][1] == pytest.approx(float(_unit(1, 0.1, 0) @ _unit(1, 0, 0)), rel=1e-5)


def test_new_embedding_version_uses_a_new_namespace_and_keeps_the_old_one(
    settings: Settings,
) -> None:
    scene = uuid.uuid4()
    old = VectorIndexStore(settings, model="m", version="clip-v1", dimension=2)
    old.rebuild([(scene, _unit(1, 0))], "fp")

    new = VectorIndexStore(settings, model="m", version="clip-v2", dimension=2)
    assert new.load() is None  # nothing built for v2 yet
    new.rebuild([], "fp")

    assert new.path.parent != old.path.parent
    assert new.path.parent.name.startswith("clip-v2-")
    old_loaded, new_loaded = old.load(), new.load()
    assert old_loaded is not None and len(old_loaded) == 1
    assert new_loaded is not None and len(new_loaded) == 0
    assert new_loaded.search(_unit(1, 0), k=5) == []


def test_same_version_with_another_model_never_shares_files(settings: Settings) -> None:
    scene = uuid.uuid4()
    first = VectorIndexStore(settings, model="open_clip/A/x", version="v1", dimension=2)
    second = VectorIndexStore(settings, model="open_clip/B/x", version="v1", dimension=2)
    first.rebuild([(scene, _unit(1, 0))], "fp")
    save_vector(vector_ref("v1", "open_clip/A/x", scene), _unit(1, 0), settings=settings)

    second.rebuild([], "fp")
    save_vector(vector_ref("v1", "open_clip/B/x", scene), _unit(0, 1), settings=settings)

    assert first.path != second.path
    assert vector_ref("v1", "open_clip/A/x", scene) != vector_ref("v1", "open_clip/B/x", scene)
    first_loaded = first.load()
    assert first_loaded is not None and first_loaded.ids == [scene]
    np.testing.assert_allclose(
        load_vector(vector_ref("v1", "open_clip/A/x", scene), settings=settings), _unit(1, 0)
    )


def test_index_with_other_model_or_dimension_is_treated_as_missing(settings: Settings) -> None:
    store = VectorIndexStore(settings, model="m1", version="v1", dimension=2)
    store.rebuild([(uuid.uuid4(), _unit(1, 0))], "fp")
    # Same file read under another identity (e.g. a hand-copied namespace) is refused.
    other = VectorIndexStore(settings, model="m2", version="v1", dimension=2)
    other.path = store.path

    assert other.load() is None
    assert VectorIndexStore(settings, model="m1", version="v1", dimension=3).load() is None


def test_rebuild_rejects_vectors_of_the_wrong_dimension(settings: Settings) -> None:
    store = VectorIndexStore(settings, model="m", version="v1", dimension=2)
    with pytest.raises(ValueError):
        store.rebuild([(uuid.uuid4(), _unit(1, 0, 0))], "fp")
    assert store.load() is None


def test_vectors_live_on_disk_under_data_root(settings: Settings) -> None:
    scene = uuid.uuid4()
    ref = vector_ref("clip-v1", "m", scene)
    assert ref == f"{index_namespace('clip-v1', 'm')}/vectors/{scene}.npy"

    save_vector(ref, _unit(3, 4), settings=settings)

    assert (settings.data_root / ref).is_file()
    assert not list((settings.data_root / "indexes").rglob("*.tmp*"))
    np.testing.assert_allclose(load_vector(ref, settings=settings), _unit(3, 4))
    with pytest.raises(UnsafePathError):
        load_vector("../outside.npy", settings=settings)
    with pytest.raises(UnsafePathError):
        save_vector("../outside.npy", _unit(1, 0), settings=settings)


def test_replace_retries_a_briefly_locked_target(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    real_replace = os.replace
    failures = {"left": 2}
    sleeps: list[float] = []

    def flaky(src: Any, dst: Any) -> None:
        if failures["left"]:
            failures["left"] -= 1
            raise PermissionError(13, "The process cannot access the file", str(dst))
        real_replace(src, dst)

    monkeypatch.setattr(index_module.os, "replace", flaky)
    monkeypatch.setattr(index_module.time, "sleep", sleeps.append)
    store = VectorIndexStore(settings, model="m", version="v1", dimension=2)

    store.rebuild([(uuid.uuid4(), _unit(1, 0))], "fp")

    assert failures["left"] == 0
    assert len(sleeps) == 2 and sleeps[1] > sleeps[0]
    assert store.load() is not None
    assert not list(store.path.parent.glob("*.tmp"))


def test_replace_gives_up_after_bounded_retries(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[Any] = []

    def locked(src: Any, dst: Any) -> None:
        calls.append(dst)
        raise PermissionError(13, "locked", str(dst))

    monkeypatch.setattr(index_module.os, "replace", locked)
    monkeypatch.setattr(index_module.time, "sleep", lambda _s: None)
    store = VectorIndexStore(settings, model="m", version="v1", dimension=2)

    with pytest.raises(PermissionError):
        store.rebuild([], "fp")
    assert len(calls) == index_module.REPLACE_ATTEMPTS
    assert not list(store.path.parent.glob("*.tmp"))


def test_the_index_file_format_is_unchanged_and_an_existing_numpy_file_loads(
    settings: Settings,
) -> None:
    """Files already on disk (backend "numpy", no extra arrays) keep loading."""
    scene = uuid.uuid4()
    store = VectorIndexStore(settings, model="m", version="v1", dimension=3)
    store.path.parent.mkdir(parents=True, exist_ok=True)
    np.savez(
        store.path,
        ids=np.asarray([str(scene)], dtype="<U36"),
        vectors=_unit(1, 0, 0).reshape(1, 3),
        model=np.asarray("m"),
        version=np.asarray("v1"),
        backend=np.asarray("numpy"),
        fingerprint=np.asarray("fp"),
    )
    loaded = store.load()
    assert loaded is not None
    assert [i for i, _ in loaded.search(_unit(1, 0.1, 0), k=1)] == [scene]
    store.rebuild([(scene, _unit(1, 0, 0))], "fp")
    with np.load(store.path, allow_pickle=False) as data:
        assert sorted(data.files) == [
            "backend",
            "fingerprint",
            "ids",
            "model",
            "vectors",
            "version",
        ]
        assert str(data["backend"]) == "numpy"


def test_a_leftover_vector_index_backend_line_in_the_env_file_is_ignored(tmp_path: Path) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text("VIAN_VECTOR_INDEX_BACKEND=numpy" + chr(10), encoding="utf-8")
    Settings(_env_file=env_file)  # the FAISS backend was removed; an old .env must still load


# --------------------------------------------------------------------------- score


def test_score_function_rewards_similarity_quality_recency_and_penalizes_reuse() -> None:
    weights = ScoreWeights(similarity=0.6, lexical=0.25, quality=0.1, recency=0.05, reuse=0.2)
    base: dict[str, float] = {
        "similarity": 0.5,
        "lexical": 0.5,
        "quality": 0.5,
        "recency": 0.5,
        "reuse": 0.5,
    }
    reference = combine_score(**base, weights=weights)
    assert reference == pytest.approx(0.6 * 0.5 + 0.25 * 0.5 + 0.1 * 0.5 + 0.05 * 0.5 - 0.2 * 0.5)
    for factor in ("similarity", "lexical", "quality", "recency"):
        assert combine_score(**{**base, factor: 0.9}, weights=weights) > reference
    assert combine_score(**{**base, "reuse": 0.9}, weights=weights) < reference


def test_scene_quality_prefers_sharp_well_exposed_frames() -> None:
    good = scene_quality({"sharpness": 0.9, "brightness": 0.5})
    blurry = scene_quality({"sharpness": 0.2, "brightness": 0.5})
    dark = scene_quality({"sharpness": 0.9, "brightness": 0.1})
    assert good > blurry and good > dark
    assert scene_quality(None) == 0.0
    assert 0.0 <= scene_quality({"sharpness": 5, "brightness": -1}) <= 1.0


# --------------------------------------------------------------------------- adapters


def test_none_providers_build_no_adapter(settings: Settings) -> None:
    off = settings.model_copy(
        update={"transcriber_provider": "none", "ocr_provider": "none", "embedder_provider": "none"}
    )
    assert transcriber.build_transcriber(off) is None
    assert ocr.build_ocr_engine(off) is None
    assert embedder.build_embedder(off) is None


@pytest.mark.parametrize(
    ("module", "build", "package"),
    [
        (transcriber, "build_transcriber", "faster_whisper"),
        (ocr, "build_ocr_engine", "easyocr"),
        (embedder, "build_embedder", "open_clip"),
    ],
)
def test_missing_ml_package_raises_a_clear_error(
    settings: Settings, monkeypatch: pytest.MonkeyPatch, module: Any, build: str, package: str
) -> None:
    def missing(name: str) -> Any:
        raise ModuleNotFoundError(f"No module named {name!r}")

    monkeypatch.setattr(module, "import_module", missing)

    with pytest.raises(IntelligenceDependencyError, match=r"uv sync --extra ml") as info:
        getattr(module, build)(settings)
    assert package in str(info.value)
    assert "Thiếu gói phân tích hình ảnh/giọng nói" in str(info.value)
    assert r"scripts\build.ps1 -WithMl" in str(info.value)
    assert "\x08" not in str(info.value)


def test_load_retries_a_briefly_locked_index_file(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = VectorIndexStore(settings, model="m", version="v1", dimension=2)
    store.rebuild([(uuid.uuid4(), _unit(1, 0))], "fp")
    real_load = np.load
    failures = {"left": 2}

    def flaky(*args: Any, **kwargs: Any) -> Any:
        if failures["left"]:
            failures["left"] -= 1
            raise PermissionError(13, "The process cannot access the file")
        return real_load(*args, **kwargs)

    monkeypatch.setattr(index_module.np, "load", flaky)
    monkeypatch.setattr(index_module.time, "sleep", lambda _s: None)

    loaded = store.load()

    assert loaded is not None and loaded.fingerprint == "fp"
    assert failures["left"] == 0
