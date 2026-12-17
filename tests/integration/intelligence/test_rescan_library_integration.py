"""Integration test for `vian_studio.intelligence.rescan_library` with temp DB + fake ML."""

import uuid
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image
from sqlalchemy.orm import Session, sessionmaker
from tests.helpers.scenes import add_scene, add_source, make_factory, make_settings

from vian_studio.intelligence.cut_profile import CutProfileStage
from vian_studio.intelligence.protocols import OcrEngine, OcrSpan
from vian_studio.intelligence.regions import RegionBox, RegionsStage
from vian_studio.intelligence.rescan_library import main as rescan_main
from vian_studio.models import Scene
from vian_studio.rendering.source_text import keyframe_size
from vian_studio.rendering.threejs.graph import heavy_text


class _StubOcr(OcrEngine):
    model_id = "easyocr/vi+en"

    def read(self, image: Path) -> list[OcrSpan]:
        if image.name == "f002.png":
            return [
                OcrSpan(
                    "3 năm liên tiếp đạt michelin",
                    0.62,
                    ((20.0, 400.0), (540.0, 400.0), (540.0, 460.0), (20.0, 460.0)),
                )
            ]
        return []


class _StubDetector:
    version = "owlv2-test"
    model_id = "fake/owlv2"

    def detect(self, image: Path, prompts: Any) -> list[RegionBox]:
        return [RegionBox(label="plate", box=(0.15, 0.35, 0.85, 0.85), score=0.6)]


def test_rescan_cli_runs_both_stages_writes_log_and_updates_heavy_text(
    tmp_path: Path, monkeypatch: Any, capsys: Any
) -> None:
    settings = make_settings(tmp_path, regions_version="owlv2-test")
    factory: sessionmaker[Session] = make_factory(settings)
    source_id = add_source(settings, factory)
    scene_id = add_scene(settings, factory, source_id, start_ms=3167, end_ms=4750, keyframes=3)
    for idx in range(1, 4):
        kf = settings.data_root / f"scenes/{scene_id}/keyframe_0{idx}.webp"
        Image.new("RGB", (270, 480)).save(kf)

    with factory() as session:
        scene_before = session.get_one(Scene, scene_id)
        assert not heavy_text(scene_before.ocr, lambda rel: keyframe_size(rel, settings))

    def fake_extract(
        _video: Path,
        _start_ms: int,
        _end_ms: int,
        timestamps_ms: Sequence[int],
        work_dir: Path,
    ) -> list[tuple[int, Path, tuple[int, int]]]:
        out: list[tuple[int, Path, tuple[int, int]]] = []
        for idx, ts in enumerate(timestamps_ms, start=1):
            p = work_dir / f"f{idx:03d}.png"
            Image.new("RGB", (576, 1024)).save(p)
            out.append((ts, p, (576, 1024)))
        return out

    monkeypatch.setattr(
        "vian_studio.intelligence.rescan_library.get_settings",
        lambda: settings,
    )
    monkeypatch.setattr(
        "vian_studio.intelligence.rescan_library.build_ocr_engine",
        lambda _s: _StubOcr(),
    )
    monkeypatch.setattr(
        "vian_studio.intelligence.rescan_library._default_frame_extractor",
        lambda _s: fake_extract,
    )
    monkeypatch.setattr(
        "vian_studio.intelligence.rescan_library.build_regions_stage",
        lambda s, f: RegionsStage(s, f, _StubDetector(), motion=lambda *_a, **_k: None),
    )

    monkeypatch.setattr(
        "vian_studio.intelligence.rescan_library.build_cut_profile_stage",
        lambda s, f: CutProfileStage(s, f, lambda *_a: np.zeros((20, 192, 108, 3), np.uint8)),
    )

    log_path = tmp_path / "custom.log"
    code = rescan_main(
        [
            "--db-url",
            settings.database_url,
            "--data-root",
            str(settings.data_root),
            "--source",
            str(source_id),
            "--log-file",
            str(log_path),
        ]
    )
    assert code == 0

    stdout = capsys.readouterr().out
    assert "[OCR 1/1]" in stdout
    assert "cảnh/giây" in stdout
    assert "còn khoảng" in stdout
    assert "[1/1]" in stdout
    assert log_path.is_file()
    assert "[OCR 1/1]" in log_path.read_text(encoding="utf-8")

    with factory() as session:
        scene_after = session.get_one(Scene, uuid.UUID(str(scene_id)))
        assert scene_after.ocr is not None and len(scene_after.ocr) == 1
        assert scene_after.ocr[0]["text"] == "3 năm liên tiếp đạt michelin"
        assert scene_after.ocr[0]["frame_size"] == [576, 1024]
        assert heavy_text(scene_after.ocr, lambda rel: keyframe_size(rel, settings))
        assert scene_after.regions is not None
        assert scene_after.regions["version"] == "owlv2-test"
        assert scene_after.cut_profile is not None
        assert scene_after.cut_profile["version"] == "cut-profile-v2"
