import json
import uuid
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker
from tests.helpers.brand import seed_snapshot
from tests.helpers.scenes import add_source, make_factory, make_settings, quality

from vian_studio.brand.evidence import EvidenceResolver
from vian_studio.config import Settings
from vian_studio.domain.enums import EvidenceStatus
from vian_studio.intelligence.fix_scene_text import main
from vian_studio.models import AuditEvent, Scene
from vian_studio.planning.claims import MenuNames, scene_clip_text, verified_dishes
from vian_studio.repositories import BrandSnapshotRepository

MENU = [("Nem rán", []), ("Cà muối", [])]

OTHER_SPAN = {
    "text": "Cá kho tộ",
    "confidence": 0.93,
    "keyframe": 1,
    "box": [10, 20, 300, 60],
    "model": "paddleocr",
}


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return make_settings(tmp_path)


@pytest.fixture
def factory(settings: Settings) -> sessionmaker[Session]:
    return make_factory(settings)


@pytest.fixture
def source_id(settings: Settings, factory: sessionmaker[Session]) -> uuid.UUID:
    seed_snapshot(factory, MENU)
    return add_source(settings, factory)


def _scene(
    factory: sessionmaker[Session],
    source_id: uuid.UUID,
    *,
    start_ms: int,
    transcript: str | None = None,
    ocr: list[dict[str, Any]] | None = None,
) -> uuid.UUID:
    scene_id = uuid.uuid4()
    with factory() as session:
        session.add(
            Scene(
                id=scene_id,
                source_video_id=source_id,
                start_ms=start_ms,
                end_ms=start_ms + 1000,
                keyframes=[],
                transcript=transcript,
                ocr=ocr,
                quality_scores=quality(),
                analysis_version="media-v1",
            )
        )
        session.commit()
    return scene_id


def _misread_span(text: str) -> dict[str, Any]:
    return {
        "text": text,
        "confidence": 0.88,
        "keyframe": 2,
        "box": [1, 2, 3, 4],
        "model": "paddleocr",
    }


def _row(factory: sessionmaker[Session], scene_id: uuid.UUID) -> tuple[str | None, Any]:
    with factory() as session:
        scene = session.get(Scene, scene_id)
        assert scene is not None
        return scene.transcript, json.loads(json.dumps(scene.ocr))


def _audits(factory: sessionmaker[Session]) -> list[AuditEvent]:
    with factory() as session:
        return list(
            session.scalars(select(AuditEvent).where(AuditEvent.action == "scene.text_fix"))
        )


def _verified(
    settings: Settings, factory: sessionmaker[Session], scene_id: uuid.UUID
) -> frozenset[str]:
    """The planner's measure: `verified_dishes` of the scene's clip text, with the approved menu."""
    with factory() as session:
        scene = session.get(Scene, scene_id)
        assert scene is not None
        items = BrandSnapshotRepository(session).approved_menu_items()
        names = MenuNames(
            (i.canonical_name, list(i.aliases))
            for i in items
            if i.status is EvidenceStatus.VERIFIED
        )
        text = scene_clip_text(scene.transcript, scene.ocr)
    return verified_dishes(EvidenceResolver(settings, factory), text, names)


def _fixes(tmp_path: Path, items: list[dict[str, Any]]) -> Path:
    path = tmp_path / "fixes.json"
    path.write_text(json.dumps(items, ensure_ascii=False), encoding="utf-8")
    return path


def _item(scene_id: uuid.UUID, **overrides: Any) -> dict[str, Any]:
    item: dict[str, Any] = {
        "scene_id": str(scene_id),
        "field": "ocr",
        "old": "Nem rẩn to",
        "new": "Nem rán to",
        "dish": "Nem rán",
        "reviewed_by": "owner",
        "note": "xem ảnh món",
    }
    item.update(overrides)
    return item


def _run(
    settings: Settings, path: Path, *, apply: bool = False, capsys: pytest.CaptureFixture[str]
) -> tuple[int, str]:
    argv = ["--file", str(path), "--db-url", settings.database_url]
    if apply:
        argv.append("--apply")
    code = main(argv)
    return code, capsys.readouterr().out


def test_diacritics_guard_refuses_a_word_change_and_writes_nothing(
    settings: Settings,
    factory: sessionmaker[Session],
    source_id: uuid.UUID,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    span = _misread_span("Nem rán to")
    scene_id = _scene(factory, source_id, start_ms=0, ocr=[span])
    path = _fixes(tmp_path, [_item(scene_id, old="Nem rán", new="Chả rán", dish="Chả rán")])

    dry_code, dry_out = _run(settings, path, capsys=capsys)
    apply_code, apply_out = _run(settings, path, apply=True, capsys=capsys)

    assert dry_code == 1
    assert apply_code == 1
    assert "REFUSED" in dry_out and "Chả rán" in dry_out
    assert "REFUSED" in apply_out
    assert _row(factory, scene_id)[1] == [span]
    assert _audits(factory) == []


def test_old_text_not_found_is_refused(
    settings: Settings,
    factory: sessionmaker[Session],
    source_id: uuid.UUID,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    span = _misread_span("Cá kho tộ")
    scene_id = _scene(factory, source_id, start_ms=0, ocr=[span])
    path = _fixes(tmp_path, [_item(scene_id)])

    code, out = _run(settings, path, apply=True, capsys=capsys)

    assert code == 1
    assert "old text not found" in out
    assert _row(factory, scene_id)[1] == [span]
    assert _audits(factory) == []


def test_happy_path_ocr_makes_the_dish_provable_and_is_audited(
    settings: Settings,
    factory: sessionmaker[Session],
    source_id: uuid.UUID,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    misread = _misread_span("Nem rẩn to")
    other = dict(OTHER_SPAN)
    scene_id = _scene(factory, source_id, start_ms=0, ocr=[misread, other])
    other_scene = _scene(factory, source_id, start_ms=5000, ocr=[_misread_span("Nem rẩn to")])
    before_other_scene = _row(factory, other_scene)
    assert "Nem rán" not in _verified(settings, factory, scene_id)
    path = _fixes(tmp_path, [_item(scene_id)])

    code, out = _run(settings, path, apply=True, capsys=capsys)

    assert code == 0, out
    assert "ok" in out
    assert "Nem rán" in _verified(settings, factory, scene_id)
    _, ocr = _row(factory, scene_id)
    fixed, untouched = ocr
    assert fixed["text"] == "Nem rán to"
    assert fixed["corrected_from"] == "Nem rẩn to"
    assert fixed["reviewed_by"] == "owner"
    assert {
        k: v for k, v in fixed.items() if k not in ("text", "corrected_from", "reviewed_by")
    } == {k: v for k, v in misread.items() if k != "text"}
    assert untouched == other
    audits = _audits(factory)
    assert len(audits) == 1
    audit = audits[0]
    assert audit.subject_type == "scene"
    assert audit.subject_id == str(scene_id)
    assert audit.actor_name == "owner"
    assert audit.details == {
        "field": "ocr",
        "old": "Nem rẩn to",
        "new": "Nem rán to",
        "dish": "Nem rán",
        "note": "xem ảnh món",
    }
    assert _row(factory, other_scene) == before_other_scene


def test_happy_path_transcript_replaces_every_occurrence(
    settings: Settings,
    factory: sessionmaker[Session],
    source_id: uuid.UUID,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    scene_id = _scene(
        factory, source_id, start_ms=0, transcript="Hôm nay làm cá muối, cá muối ngon"
    )
    assert "Cà muối" not in _verified(settings, factory, scene_id)
    path = _fixes(
        tmp_path,
        [_item(scene_id, field="transcript", old="cá muối", new="cà muối", dish="Cà muối")],
    )

    code, out = _run(settings, path, apply=True, capsys=capsys)

    assert code == 0, out
    assert _row(factory, scene_id)[0] == "Hôm nay làm cà muối, cà muối ngon"
    assert "Cà muối" in _verified(settings, factory, scene_id)
    audits = _audits(factory)
    assert len(audits) == 1
    assert audits[0].details["field"] == "transcript"


def test_evidence_guard_refuses_a_fix_that_does_not_make_the_dish_provable(
    settings: Settings,
    factory: sessionmaker[Session],
    source_id: uuid.UUID,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    span = _misread_span("Nem rẩn to")
    scene_id = _scene(factory, source_id, start_ms=0, ocr=[span])
    # Diacritics-only (passes the guard), but "nem ràn" is not the menu name "Nem rán".
    path = _fixes(tmp_path, [_item(scene_id, old="rẩn", new="ràn", dish="Nem rán")])

    code, out = _run(settings, path, apply=True, capsys=capsys)

    assert code == 1
    assert "still not verified: Nem rán" in out
    assert _row(factory, scene_id)[1] == [span]
    assert _audits(factory) == []


def test_all_or_nothing_one_refused_item_writes_nothing(
    settings: Settings,
    factory: sessionmaker[Session],
    source_id: uuid.UUID,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    good_span = _misread_span("Nem rẩn to")
    good = _scene(factory, source_id, start_ms=0, ocr=[good_span])
    bad_span = _misread_span("Nem rẩn to")
    bad = _scene(factory, source_id, start_ms=5000, ocr=[bad_span])
    path = _fixes(
        tmp_path,
        [
            _item(good),
            _item(bad, old="Nem rẩn to", new="Chả rán to", dish="Chả rán"),
        ],
    )

    code, out = _run(settings, path, apply=True, capsys=capsys)

    assert code == 1
    assert "REFUSED" in out
    assert _row(factory, good)[1] == [good_span]
    assert _row(factory, bad)[1] == [bad_span]
    assert _audits(factory) == []


def test_dry_run_writes_nothing_even_when_every_item_is_ok(
    settings: Settings,
    factory: sessionmaker[Session],
    source_id: uuid.UUID,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    span = _misread_span("Nem rẩn to")
    scene_id = _scene(factory, source_id, start_ms=0, ocr=[span])
    path = _fixes(tmp_path, [_item(scene_id)])

    code, out = _run(settings, path, capsys=capsys)

    assert code == 0, out
    assert "ok" in out
    assert _row(factory, scene_id)[1] == [span]
    assert _audits(factory) == []


def test_rerunning_after_a_successful_apply_is_idempotent(
    settings: Settings,
    factory: sessionmaker[Session],
    source_id: uuid.UUID,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    scene_id = _scene(factory, source_id, start_ms=0, ocr=[_misread_span("Nem rẩn to")])
    path = _fixes(tmp_path, [_item(scene_id)])
    assert _run(settings, path, apply=True, capsys=capsys)[0] == 0
    after_first = _row(factory, scene_id)

    code, out = _run(settings, path, apply=True, capsys=capsys)

    assert code == 0, out
    assert "already applied" in out
    assert _row(factory, scene_id) == after_first
    assert len(_audits(factory)) == 1


def test_a_blank_reviewer_is_refused(
    settings: Settings,
    factory: sessionmaker[Session],
    source_id: uuid.UUID,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    span = _misread_span("Nem rẩn to")
    scene_id = _scene(factory, source_id, start_ms=0, ocr=[span])
    path = _fixes(tmp_path, [_item(scene_id, reviewed_by="   ")])

    code, out = _run(settings, path, apply=True, capsys=capsys)

    assert code == 1
    assert "REFUSED" in out
    assert _row(factory, scene_id)[1] == [span]


def test_an_unknown_scene_is_refused(
    settings: Settings,
    factory: sessionmaker[Session],
    source_id: uuid.UUID,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    path = _fixes(tmp_path, [_item(uuid.uuid4())])

    code, out = _run(settings, path, capsys=capsys)

    assert code == 1
    assert "scene not found" in out


def test_a_blank_old_text_is_refused_even_though_it_folds_to_the_new_one(
    settings: Settings,
    factory: sessionmaker[Session],
    source_id: uuid.UUID,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    span = _misread_span("Nem rẩn to")
    scene_id = _scene(factory, source_id, start_ms=0, ocr=[span])
    path = _fixes(tmp_path, [_item(scene_id, old=" ", new="")])

    code, out = _run(settings, path, apply=True, capsys=capsys)

    assert code == 1
    assert "REFUSED" in out
    assert _row(factory, scene_id)[1] == [span]


def test_a_missing_key_is_refused_with_its_name(
    settings: Settings,
    factory: sessionmaker[Session],
    source_id: uuid.UUID,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    scene_id = _scene(factory, source_id, start_ms=0, ocr=[_misread_span("Nem rẩn to")])
    item = _item(scene_id)
    del item["dish"]
    path = _fixes(tmp_path, [item])

    code, out = _run(settings, path, capsys=capsys)

    assert code == 1
    assert "dish" in out
