"""Nạp kiến thức Vị An + khớp nhãn món theo hash nội dung (hoặc tên file)."""

import json
import shutil
import uuid
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker
from tests.helpers.scenes import add_scene, make_factory, make_settings

from vian_studio.brand.restaurant import load_restaurant_info
from vian_studio.config import Settings
from vian_studio.domain.enums import FeedbackEffect, SourcePlatform, SourceStatus
from vian_studio.models import (
    AuditEvent,
    BrandSnapshot,
    DishLabel,
    FeedbackItem,
    FeedbackScene,
    MenuItem,
    Scene,
    SceneTag,
    SourceVideo,
)
from vian_studio.tools.import_vian_knowledge import (
    KNOWLEDGE_FOLDER,
    KnowledgeError,
    Report,
    load_knowledge,
    main,
    pick_scene,
    run,
)

SHA_A = "a" * 64
SHA_B = "b" * 64
SHA_C = "c" * 64


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return make_settings(tmp_path)


@pytest.fixture
def factory(settings: Settings) -> sessionmaker[Session]:
    return make_factory(settings)


def add_clip(
    factory: sessionmaker[Session], sha: str, caption: str, *, original: str | None = None
) -> uuid.UUID:
    with factory() as session:
        source = SourceVideo(
            platform=SourcePlatform.MANUAL,
            caption=caption,
            hash=sha,
            file_path=f"originals/{sha}/source.mp4",
            import_status=SourceStatus.INDEXED,
            extracted_meta={"original_filename": original or f"{caption}.mp4"},
        )
        session.add(source)
        session.commit()
        return source.id


def write_knowledge(root: Path, **files: Any) -> Path:
    """A knowledge folder with the real menu and the given JSON files."""
    (root / "menu").mkdir(parents=True)
    shutil.copy(KNOWLEDGE_FOLDER / "menu" / "vian-menu.json", root / "menu" / "vian-menu.json")
    (root / "catalog").mkdir()
    for name, data in files.items():
        target = root / name.replace("__", "/")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return root


def labels_file(*labels: dict[str, Any]) -> dict[str, Any]:
    return {"schema": 1, "labels": list(labels)}


def clip_label(sha: str, name: str, dishes: list[str], **extra: Any) -> dict[str, Any]:
    return {
        "level": "clip",
        "clip": name,
        "sha256": sha,
        "dishes": dishes,
        "overrode_text": False,
        "confirmed_at": "2026-11-11T09:14:06.839916Z",
        **extra,
    }


def scene_label(
    sha: str, name: str, start: int, end: int, dishes: list[str], **extra: Any
) -> dict[str, Any]:
    return {
        **clip_label(sha, name, dishes, **extra),
        "level": "scene",
        "start_ms": start,
        "end_ms": end,
    }


def do_run(
    settings: Settings,
    factory: sessionmaker[Session],
    root: Path,
    stage: str = "all",
    *,
    dry_run: bool = False,
) -> Report:
    return run(settings, factory, load_knowledge(root), stage=stage, dry_run=dry_run)


# ---------------------------------------------------------------- the shipped knowledge


def test_the_shipped_knowledge_folder_is_valid_and_complete() -> None:
    knowledge = load_knowledge(KNOWLEDGE_FOLDER)
    assert knowledge.restaurant is not None and knowledge.restaurant["display_name"]
    assert len(knowledge.clip_index) == 135
    assert len(knowledge.labels) == 703 and len(knowledge.lessons) == 3
    assert knowledge.catalog is not None and len(knowledge.catalog["clips"]) == 136
    assert knowledge.house_rules
    # Every label points at a clip of the index by hash AND by name, and nobody is named.
    index = {item["sha256"]: item["clip"] for item in knowledge.clip_index}
    assert all(index.get(label["sha256"]) == label["clip"] for label in knowledge.labels)
    assert all(lesson["created_by"] == "nhân viên" for lesson in knowledge.lessons)


def test_base_stage_imports_the_approved_menu_and_restaurant_once(
    settings: Settings, factory: sessionmaker[Session]
) -> None:
    first = run(settings, factory, load_knowledge(KNOWLEDGE_FOLDER), stage="base")
    again = run(settings, factory, load_knowledge(KNOWLEDGE_FOLDER), stage="base")
    with factory() as session:
        snapshots = session.scalars(select(BrandSnapshot)).all()
        assert len(snapshots) == 1 and snapshots[0].approved_by == "Vị An Studio (nạp kiến thức)"
        assert len(session.scalars(select(MenuItem)).all()) == 116
        info = load_restaurant_info(session)
        assert info is not None and info.display_name and len(info.branches) == 2
    assert any("Thông tin nhà hàng: đã lưu" in line for line in first.lines)
    assert any("giữ nguyên" in line for line in again.lines)


def test_restaurant_details_saved_by_a_person_are_never_overwritten(
    settings: Settings, factory: sessionmaker[Session], tmp_path: Path
) -> None:
    root = write_knowledge(
        tmp_path / "k",
        **{
            "restaurant.json": {
                "display_name": "Quán A",
                "branches": [{"name": "Cơ sở 1", "address": "1 Phố B"}],
                "hotline": None,
                "invite": None,
            }
        },
    )
    run(settings, factory, load_knowledge(root), stage="base")
    with factory() as session:
        info = load_restaurant_info(session)
        assert info is not None and info.display_name == "Quán A"
    other = write_knowledge(
        tmp_path / "k2",
        **{
            "restaurant.json": {
                "display_name": "Quán B",
                "branches": [{"name": "Cơ sở 1", "address": "2 Phố C"}],
                "hotline": None,
                "invite": None,
            }
        },
    )
    run(settings, factory, load_knowledge(other), stage="base")
    with factory() as session:
        saved = load_restaurant_info(session)
        assert saved is not None and saved.display_name == "Quán A"


# ---------------------------------------------------------------- matching by hash, then name


def test_labels_match_by_hash_even_when_the_file_was_renamed(
    settings: Settings, factory: sessionmaker[Session], tmp_path: Path
) -> None:
    clip = add_clip(factory, SHA_A, "ten-moi-tren-may-nay")
    scene = add_scene(settings, factory, clip, start_ms=0, end_ms=3000)
    near = add_scene(settings, factory, clip, start_ms=3000, end_ms=6100)
    root = write_knowledge(
        tmp_path / "k",
        **{
            "dish-labels.json": labels_file(
                clip_label(
                    SHA_A, "95.mp4", ["Gỏi cuốn tôm"]
                ),  # an alias: stored as the canonical name
                scene_label(SHA_A, "95.mp4", 0, 3000, ["Cơm trắng", "Thịt kho trứng cút"]),
                scene_label(
                    SHA_A, "95.mp4", 3000, 6000, []
                ),  # span 100 ms off: still the same scene
            )
        },
    )

    report = do_run(settings, factory, root)

    with factory() as session:
        rows = {(r.source_video_id, r.scene_id): r for r in session.scalars(select(DishLabel))}
        assert len(rows) == 3
        assert rows[(clip, None)].dishes == ["Gỏi cuốn tôm thịt"]
        assert rows[(None, scene)].dishes == ["Cơm trắng", "Thịt kho trứng cút"]
        assert rows[(None, near)].dishes == []  # "không phải món ăn" is a decision too
        first = rows[(clip, None)]
        assert first.confirmed_by == "nhân viên" and first.confirmed_by_id == str(uuid.UUID(int=0))
        assert first.confirmed_at.year == 2026 and first.menu_snapshot_id is not None
    assert any("đã nạp 3, đã có 0, chờ clip/cảnh 0" in line for line in report.lines)


def test_labels_are_not_duplicated_and_never_overwrite_a_newer_decision(
    settings: Settings, factory: sessionmaker[Session], tmp_path: Path
) -> None:
    clip = add_clip(factory, SHA_A, "95")
    root = write_knowledge(
        tmp_path / "k",
        **{
            "dish-labels.json": labels_file(
                clip_label(SHA_A, "95.mp4", ["Cơm trắng"]),
            )
        },
    )
    do_run(settings, factory, root)
    with factory() as session:  # the owner changes their mind afterwards
        row = session.scalars(select(DishLabel)).one()
        row.dishes = ["Thịt kho trứng cút"]
        session.commit()

    report = do_run(settings, factory, root)

    with factory() as session:
        row = session.scalars(select(DishLabel)).one()
        assert row.source_video_id == clip and row.dishes == ["Thịt kho trứng cút"]
    assert any("đã nạp 0, đã có 1" in line for line in report.lines)


def test_the_file_name_is_the_fallback_when_the_hash_is_unknown(
    settings: Settings, factory: sessionmaker[Session], tmp_path: Path
) -> None:
    add_clip(factory, SHA_B, "95")  # re-encoded clip: another hash, same name
    root = write_knowledge(
        tmp_path / "k",
        **{
            "dish-labels.json": labels_file(
                clip_label(SHA_A, "95.mp4", ["Cơm trắng"]),
            )
        },
    )

    report = do_run(settings, factory, root)

    with factory() as session:
        assert len(session.scalars(select(DishLabel)).all()) == 1
    assert any("khớp theo tên file: 1" in line for line in report.lines)


def test_a_name_shared_by_two_clips_is_not_a_match(
    settings: Settings, factory: sessionmaker[Session], tmp_path: Path
) -> None:
    add_clip(factory, SHA_B, "95")
    add_clip(factory, SHA_C, "95")
    root = write_knowledge(
        tmp_path / "k",
        **{
            "dish-labels.json": labels_file(
                clip_label(SHA_A, "95.mp4", ["Cơm trắng"]),
            )
        },
    )
    report = do_run(settings, factory, root)
    with factory() as session:
        assert session.scalars(select(DishLabel)).all() == []
    assert any("chờ clip/cảnh 1" in line for line in report.lines)


def test_labels_wait_for_clips_and_scenes_that_are_not_here_yet(
    settings: Settings, factory: sessionmaker[Session], tmp_path: Path
) -> None:
    root = write_knowledge(
        tmp_path / "k",
        **{
            "dish-labels.json": labels_file(
                clip_label(SHA_A, "95.mp4", ["Cơm trắng"]),
                scene_label(SHA_A, "95.mp4", 0, 3000, ["Cơm trắng"]),
                scene_label(SHA_B, "96.mp4", 0, 3000, ["Cơm trắng"]),
            )
        },
    )
    waiting = do_run(settings, factory, root)
    assert any("đã nạp 0, đã có 0, chờ clip/cảnh 3" in line for line in waiting.lines)

    clip = add_clip(factory, SHA_A, "95")  # the clip arrives, its scene analysis not yet
    partial = do_run(settings, factory, root)
    assert any("đã nạp 1, đã có 0, chờ clip/cảnh 2" in line for line in partial.lines)

    add_scene(settings, factory, clip, start_ms=0, end_ms=3000)  # now the scene exists
    done = do_run(settings, factory, root)
    assert any("đã nạp 1, đã có 1, chờ clip/cảnh 1" in line for line in done.lines)
    with factory() as session:
        assert len(session.scalars(select(DishLabel)).all()) == 2


def test_a_dish_that_is_not_on_the_menu_voids_the_label(
    settings: Settings, factory: sessionmaker[Session], tmp_path: Path
) -> None:
    add_clip(factory, SHA_A, "95")
    root = write_knowledge(
        tmp_path / "k",
        **{
            "dish-labels.json": labels_file(
                clip_label(SHA_A, "95.mp4", ["Cơm trắng", "Món không có trên thực đơn"]),
            )
        },
    )
    report = do_run(settings, factory, root)
    with factory() as session:
        assert session.scalars(select(DishLabel)).all() == []
    assert any("không còn trên thực đơn 1" in line for line in report.lines)


def test_labels_need_the_menu_first(
    settings: Settings, factory: sessionmaker[Session], tmp_path: Path
) -> None:
    add_clip(factory, SHA_A, "95")
    root = write_knowledge(
        tmp_path / "k",
        **{
            "dish-labels.json": labels_file(
                clip_label(SHA_A, "95.mp4", ["Cơm trắng"]),
            )
        },
    )
    report = do_run(settings, factory, root, stage="match")
    assert any("chưa có thực đơn đã duyệt" in line for line in report.lines)


# ---------------------------------------------------------------- lessons, captions, catalog


def test_lessons_are_anonymous_and_their_scenes_attach_when_the_clip_arrives(
    settings: Settings, factory: sessionmaker[Session], tmp_path: Path
) -> None:
    lesson = {
        "created_by": "nhân viên",
        "kind": "bad_cut",
        "reason": "cảnh ghép 3 grid bị nhầm món",
        "active": True,
        "created_at": "2026-11-11T02:44:51.414375Z",
        "scenes": [
            {
                "clip": "95.mp4",
                "sha256": SHA_A,
                "start_ms": 0,
                "end_ms": 3000,
                "wrong_dish": None,
                "right_dish": None,
                "effect": "demote",
            }
        ],
    }
    root = write_knowledge(
        tmp_path / "k", **{"bai-hoc-bao-sai.json": {"schema": 1, "lessons": [lesson]}}
    )

    first = do_run(settings, factory, root)
    with factory() as session:
        item = session.scalars(select(FeedbackItem)).one()
        assert item.created_by == "nhân viên" and item.active and item.timeline_id is None
        assert item.created_at.year == 2026 and item.scenes == []
    assert any("chờ clip/cảnh 1" in line for line in first.lines)

    clip = add_clip(factory, SHA_A, "95")
    scene = add_scene(settings, factory, clip, start_ms=0, end_ms=3000)
    do_run(settings, factory, root)
    do_run(settings, factory, root)  # twice: no duplicates
    with factory() as session:
        assert len(session.scalars(select(FeedbackItem)).all()) == 1
        (row,) = session.scalars(select(FeedbackScene)).all()
        assert row.scene_id == scene and row.effect is FeedbackEffect.DEMOTE


def test_captions_follow_the_catalog_names_so_descriptions_find_the_clip(
    settings: Settings, factory: sessionmaker[Session], tmp_path: Path
) -> None:
    clip = add_clip(factory, SHA_A, "clip-doi-ten", original="clip-doi-ten.mp4")
    add_scene(settings, factory, clip, start_ms=0, end_ms=3000)
    catalog = {
        "generated": "2026-11-05",
        "clips": [
            {
                "clip": "7.mp4",
                "scenes": [
                    {
                        "start_s": 0,
                        "end_s": 3,
                        "visual_vi": "Cận cảnh thái hành",
                        "shot": "cận cảnh",
                        "dish": None,
                        "dish_confidence": None,
                        "cooking_method": "thái",
                    }
                ],
            }
        ],
    }
    root = write_knowledge(
        tmp_path / "k",
        **{
            "catalog__clips.json": catalog,
            "catalog__clip-index.json": {
                "schema": 1,
                "clips": [{"clip": "7.mp4", "sha256": SHA_A, "duration_ms": 3000}],
            },
        },
    )

    report = do_run(settings, factory, root)

    with factory() as session:
        assert session.get(SourceVideo, clip).caption == "7"  # type: ignore[union-attr]
        tags = [t.tag for t in session.scalars(select(SceneTag))]
        assert "thái" in tags and "cận cảnh" in tags
    assert any("1 clip được đặt lại tên" in line for line in report.lines)


def test_dry_run_changes_nothing_and_a_real_run_leaves_one_audit_row(
    settings: Settings, factory: sessionmaker[Session], tmp_path: Path
) -> None:
    add_clip(factory, SHA_A, "95")
    root = write_knowledge(
        tmp_path / "k",
        **{
            "dish-labels.json": labels_file(
                clip_label(SHA_A, "95.mp4", ["Cơm trắng"]),
            )
        },
    )
    dry = do_run(settings, factory, root, dry_run=True)
    with factory() as session:
        assert session.scalars(select(BrandSnapshot)).all() == []
        assert session.scalars(select(AuditEvent)).all() == []
    assert any("chạy khô" in line for line in dry.lines)

    do_run(settings, factory, root)
    with factory() as session:
        (event,) = session.scalars(select(AuditEvent)).all()
        assert event.action == "knowledge.import" and event.details["counts"]["labels_created"] == 1


# ---------------------------------------------------------------- scene picking, files, CLI


def _span(start_ms: int, end_ms: int) -> Scene:
    return Scene(source_video_id=uuid.uuid4(), start_ms=start_ms, end_ms=end_ms)


def test_pick_scene_prefers_the_exact_span_then_the_best_overlap() -> None:
    scenes = [_span(0, 3000), _span(3000, 6000), _span(6000, 9000)]
    assert pick_scene(scenes, 3000, 6000) is scenes[1]
    assert pick_scene(scenes, 3100, 6100) is scenes[1]
    assert pick_scene(scenes, 2950, 3300) is scenes[1]
    assert pick_scene([_span(0, 3000)], 2800, 6000) is None  # 200 ms: far from half of 3 s
    assert pick_scene(scenes, 20000, 21000) is None
    assert pick_scene(scenes, 2900, 3100) is None  # two scenes overlap equally: ambiguous


def test_a_broken_knowledge_file_is_refused_with_a_clear_message(tmp_path: Path) -> None:
    root = write_knowledge(tmp_path / "k", **{"dish-labels.json": {"schema": 2, "labels": []}})
    with pytest.raises(KnowledgeError, match="schema"):
        load_knowledge(root)
    bad = write_knowledge(
        tmp_path / "k2",
        **{
            "dish-labels.json": labels_file(
                {"level": "scene", "clip": "1.mp4", "sha256": SHA_A, "dishes": []}
            )
        },
    )
    with pytest.raises(KnowledgeError, match="start_ms"):
        load_knowledge(bad)
    with pytest.raises(KnowledgeError, match="vian-menu.json"):
        load_knowledge(tmp_path / "empty")


def test_cli_stage_base_then_match_and_exit_codes(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    settings = make_settings(tmp_path)
    factory = make_factory(settings)
    add_clip(factory, SHA_A, "95")
    root = write_knowledge(
        tmp_path / "k",
        **{
            "dish-labels.json": labels_file(
                clip_label(SHA_A, "95.mp4", ["Cơm trắng"]),
            )
        },
    )
    base = [
        "--knowledge-dir",
        str(root),
        "--db-url",
        settings.database_url,
        "--data-root",
        str(settings.data_root),
    ]

    assert main([*base, "--stage", "base"]) == 0
    assert "Thực đơn:" in capsys.readouterr().out
    assert main([*base, "--stage", "match"]) == 0
    assert "Nhãn món: đã nạp 1" in capsys.readouterr().out
    assert main(["--knowledge-dir", str(tmp_path / "none"), *base[2:]]) == 2
    assert "Không đọc được kiến thức" in capsys.readouterr().err


def test_cli_reports_missing_database_tables(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    settings = make_settings(tmp_path)  # no tables: the migrations were not run
    code = main(["--db-url", settings.database_url, "--data-root", str(settings.data_root)])
    assert code == 3 and "alembic" in capsys.readouterr().err
