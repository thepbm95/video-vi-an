import json
import uuid
from pathlib import Path

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker
from tests.fakes.intelligence import FakeEmbedder, FakeOcr, FakeTranscriber
from tests.helpers.scenes import (
    add_scene,
    add_source,
    keyframe,
    make_factory,
    make_settings,
    quality,
)

from vian_studio.config import Settings
from vian_studio.domain.enums import EmbeddingEntityType, SourceStatus
from vian_studio.intelligence.index import VectorIndexStore, index_namespace, vector_ref
from vian_studio.intelligence.indexing import SceneIndexer
from vian_studio.models import Embedding, Scene, SourceVideo


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return make_settings(tmp_path)


@pytest.fixture
def factory(settings: Settings) -> sessionmaker[Session]:
    return make_factory(settings)


def _scene(factory: sessionmaker[Session], scene_id: uuid.UUID) -> Scene:
    with factory() as session:
        return session.get_one(Scene, scene_id)


def _embeddings(factory: sessionmaker[Session]) -> list[Embedding]:
    with factory() as session:
        return list(session.scalars(select(Embedding).order_by(Embedding.version)))


def test_word_timestamps_are_split_per_scene_and_persisted(
    settings: Settings, factory: sessionmaker[Session]
) -> None:
    source = add_source(settings, factory)
    first = add_scene(settings, factory, source, start_ms=0, end_ms=1500)
    second = add_scene(settings, factory, source, start_ms=1500, end_ms=3000)
    words = [
        (100, 400, " Múc"),  # decomposed accent, leading space like faster-whisper
        (420, 800, "canh"),
        (1400, 1700, "nóng"),  # midpoint 1550 -> second scene
        (2000, 2400, "hổi"),
    ]
    transcriber = FakeTranscriber(words)
    indexer = SceneIndexer(settings, factory, embedder=FakeEmbedder(), transcriber=transcriber)

    result = indexer.index_source(source)

    assert transcriber.calls == [
        (settings.data_root / "proxies" / str(source) / "analysis.mp4", "vi")
    ]
    assert result.transcribed == 2
    assert _scene(factory, first).transcript == "Múc canh"
    assert _scene(factory, second).transcript == "nóng hổi"
    stored = json.loads(
        (settings.data_root / "scenes" / str(first) / "transcript.json").read_text("utf-8")
    )
    assert stored["model"] == "fake-whisper"
    assert stored["language"] == "vi"
    assert stored["words"] == [
        {"start_ms": 100, "end_ms": 400, "text": "Múc", "probability": 0.9},
        {"start_ms": 420, "end_ms": 800, "text": "canh", "probability": 0.9},
    ]
    assert not list(settings.data_root.rglob("*.tmp*"))


def test_ocr_text_is_normalized_and_keeps_vietnamese_diacritics(
    settings: Settings, factory: sessionmaker[Session]
) -> None:
    source = add_source(settings, factory)
    scene = add_scene(settings, factory, source, start_ms=0, keyframes=2)
    engine = FakeOcr()
    engine.register(keyframe(settings, scene, 1), ("  Cá   kho tộ ", 0.95), ("??", 0.1))
    engine.register(keyframe(settings, scene, 2), ("Cá kho tộ", 0.9), ("Vị  An", 0.8))
    indexer = SceneIndexer(settings, factory, embedder=FakeEmbedder(), ocr=engine)

    indexer.index_source(source)
    indexer.index_source(source)  # rerun: same spans, no duplicates

    spans = _scene(factory, scene).ocr
    assert spans is not None
    assert [span["text"] for span in spans] == ["Cá kho tộ", "Vị An"]
    assert spans[0]["confidence"] == pytest.approx(0.95)
    assert spans[0]["keyframe"] == f"scenes/{scene}/keyframe_01.webp"


def test_embeddings_are_idempotent_on_disk_and_skip_ineligible_scenes(
    settings: Settings, factory: sessionmaker[Session]
) -> None:
    source = add_source(settings, factory)
    good = add_scene(settings, factory, source, start_ms=0, keyframes=3)
    blocked = add_scene(settings, factory, source, start_ms=2000, scores=quality(blocked=True))
    embedder = FakeEmbedder()
    indexer = SceneIndexer(settings, factory, embedder=embedder)

    first = indexer.index_source(source)
    second = indexer.index_source(source)

    assert first.embedded == second.embedded == 1
    rows = _embeddings(factory)
    assert [(r.entity_type, r.entity_id, r.model, r.version) for r in rows] == [
        (EmbeddingEntityType.SCENE, good, "fake-concepts", "fake-v1")
    ]
    assert rows[0].vector_ref == vector_ref("fake-v1", "fake-concepts", good)
    assert (settings.data_root / rows[0].vector_ref).is_file()
    assert blocked not in {r.entity_id for r in rows}
    store = VectorIndexStore(settings, model="fake-concepts", version="fake-v1", dimension=8)
    loaded = store.load()
    assert loaded is not None and loaded.ids == [good]
    with factory() as session:  # Task 5 status is untouched: `indexed` stays `indexed`
        assert session.get_one(SourceVideo, source).import_status is SourceStatus.INDEXED


def test_embedder_version_change_creates_a_new_namespace_and_rows(
    settings: Settings, factory: sessionmaker[Session]
) -> None:
    source = add_source(settings, factory)
    scene = add_scene(settings, factory, source, start_ms=0)
    SceneIndexer(settings, factory, embedder=FakeEmbedder(version="fake-v1")).index_source(source)

    SceneIndexer(settings, factory, embedder=FakeEmbedder(version="fake-v2")).index_source(source)

    rows = _embeddings(factory)
    assert [(r.entity_id, r.version) for r in rows] == [(scene, "fake-v1"), (scene, "fake-v2")]
    indexes = settings.data_root / "indexes"
    namespaces = [index_namespace(v, "fake-concepts") for v in ("fake-v1", "fake-v2")]
    assert sorted(f"indexes/{p.name}" for p in indexes.iterdir()) == sorted(namespaces)
    for namespace in namespaces:
        assert (settings.data_root / namespace / "index.npz").is_file()
        assert (settings.data_root / namespace / "vectors" / f"{scene}.npy").is_file()


def test_missing_keyframe_file_is_a_transient_os_error(
    settings: Settings, factory: sessionmaker[Session]
) -> None:
    source = add_source(settings, factory)
    scene = add_scene(settings, factory, source, start_ms=0)
    keyframe(settings, scene).unlink()

    with pytest.raises(OSError):
        SceneIndexer(settings, factory, embedder=FakeEmbedder()).index_source(source)
    assert _embeddings(factory) == []


def test_keyframe_paths_must_stay_under_data_root(
    settings: Settings, factory: sessionmaker[Session]
) -> None:
    from vian_studio.domain.errors import UnsafePathError

    source = add_source(settings, factory)
    scene = add_scene(settings, factory, source, start_ms=0)
    with factory() as session:
        session.get_one(Scene, scene).keyframes = ["../../outside.webp"]
        session.commit()

    with pytest.raises(UnsafePathError):
        SceneIndexer(settings, factory, embedder=FakeEmbedder()).index_source(source)
