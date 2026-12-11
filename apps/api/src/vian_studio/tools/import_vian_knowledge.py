"""Nạp kiến thức Vị An (thư mục `vi-an/`) vào cơ sở dữ liệu của studio.

`python -m vian_studio.tools.import_vian_knowledge [--stage base|match|all] [--dry-run]`

Hai chặng, đều chạy lại được nhiều lần (không nhân đôi, không đè quyết định của người dùng):

- `base`: thực đơn đã duyệt (`vi-an/menu/vian-menu.json`, qua `BrandSyncService`) và thông tin
  nhà hàng (`vi-an/restaurant.json`, chỉ khi chưa có ai lưu).
- `match`: cần clip đã nhập vào kho. Khớp clip theo HASH nội dung (ưu tiên) rồi theo TÊN file
  gốc; rồi (1) đặt lại tên hiển thị clip theo danh mục để thẻ mô tả khớp, (2) nạp nhãn món đã xác
  nhận (`vi-an/dish-labels.json`; nhãn cảnh khớp theo mốc thời gian), (3) nạp bài học Báo sai
  (`vi-an/bai-hoc-bao-sai.json`), (4) gắn mô tả danh mục (`vi-an/catalog/clips.json`) vào cảnh.
  Clip nào chưa có trong kho thì nhãn/bài học của nó ĐƯỢC GIỮ CHỜ: nhập clip rồi chạy lại.

Luật nhà (`vi-an/luat-nha.json`) nằm trong mã (planning/effects.py...), không có gì để nạp vào
cơ sở dữ liệu; lệnh chỉ đọc và in ra để người dùng biết.
"""

import argparse
import json
import sys
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session, sessionmaker

from vian_studio.brand.menu_import import parse_menu_file
from vian_studio.brand.restaurant import (
    RestaurantDetails,
    RestaurantInfo,
    load_restaurant_info,
    save_restaurant_info,
)
from vian_studio.brand.service import BrandSyncService
from vian_studio.config import REPO_ROOT, Settings, get_settings
from vian_studio.db import create_db_engine, session_factory
from vian_studio.domain.enums import FeedbackEffect, FeedbackKind
from vian_studio.domain.errors import MenuImportError
from vian_studio.intelligence.dish_labels import MenuIndex
from vian_studio.intelligence.import_catalog import import_catalog_tags
from vian_studio.models import (
    AuditEvent,
    DishLabel,
    FeedbackItem,
    FeedbackScene,
    Scene,
    SourceVideo,
)
from vian_studio.models.base import utcnow
from vian_studio.repositories import BrandSnapshotRepository

KNOWLEDGE_FOLDER = REPO_ROOT / "vi-an"
SCHEMA = 1
STAFF = "nhân viên"  # nobody's name is stored: every decision is attributed to "staff"
IMPORTER = "Vị An Studio (nạp kiến thức)"
NIL_ACTOR = str(uuid.UUID(int=0))
MIN_SCENE_OVERLAP = 0.5  # of the shorter of the two spans, when the exact span is not found
AUDIT_ACTION = "knowledge.import"


class KnowledgeError(ValueError):
    """A knowledge file is missing or does not have the expected shape."""


@dataclass
class Knowledge:
    root: Path
    menu_file: Path
    restaurant: dict[str, Any] | None = None
    labels: list[dict[str, Any]] = field(default_factory=list)
    lessons: list[dict[str, Any]] = field(default_factory=list)
    clip_index: list[dict[str, Any]] = field(default_factory=list)
    catalog: dict[str, Any] | None = None
    house_rules: list[dict[str, Any]] = field(default_factory=list)


def _read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except OSError as exc:
        raise KnowledgeError(f"không đọc được {path.name}") from exc
    except ValueError as exc:
        raise KnowledgeError(f"{path.name} không phải JSON hợp lệ") from exc


def _optional(path: Path) -> Any | None:
    return _read_json(path) if path.is_file() else None


def _check_schema(data: Any, name: str) -> dict[str, Any]:
    if not isinstance(data, dict) or data.get("schema") != SCHEMA:
        raise KnowledgeError(f'{name}: cần một đối tượng JSON có "schema": {SCHEMA}')
    return data


def _check_ref(item: Any, where: str, *, scene: bool) -> dict[str, Any]:
    if not isinstance(item, dict):
        raise KnowledgeError(f"{where}: mỗi mục phải là một đối tượng")
    sha = item.get("sha256")
    if not isinstance(sha, str) or len(sha) != 64:
        raise KnowledgeError(f"{where}: thiếu sha256 (64 ký tự) của clip")
    if not isinstance(item.get("clip"), str) or not item["clip"]:
        raise KnowledgeError(f"{where}: thiếu tên file gốc của clip")
    if scene:
        start, end = item.get("start_ms"), item.get("end_ms")
        if not (isinstance(start, int) and isinstance(end, int) and 0 <= start < end):
            raise KnowledgeError(f"{where}: mốc start_ms/end_ms không hợp lệ")
    return item


def load_knowledge(root: Path) -> Knowledge:
    """Read and validate the files of `root` (`vi-an/`); the menu file is required."""
    menu_file = root / "menu" / "vian-menu.json"
    if not menu_file.is_file():
        raise KnowledgeError(f"thiếu {menu_file.name} trong {root.name}/menu")
    knowledge = Knowledge(root=root, menu_file=menu_file)

    restaurant = _optional(root / "restaurant.json")
    if restaurant is not None:
        try:
            knowledge.restaurant = RestaurantDetails.model_validate(restaurant).model_dump()
        except ValueError as exc:
            raise KnowledgeError("restaurant.json không hợp lệ") from exc

    labels = _optional(root / "dish-labels.json")
    if labels is not None:
        data = _check_schema(labels, "dish-labels.json")
        for number, item in enumerate(data.get("labels", []), 1):
            where = f"dish-labels.json mục {number}"
            level = item.get("level") if isinstance(item, dict) else None
            if level not in ("clip", "scene"):
                raise KnowledgeError(f"{where}: level phải là clip hoặc scene")
            _check_ref(item, where, scene=level == "scene")
            dishes = item.get("dishes")
            if not isinstance(dishes, list) or not all(isinstance(d, str) for d in dishes):
                raise KnowledgeError(f"{where}: dishes phải là danh sách tên món")
            knowledge.labels.append(item)

    lessons = _optional(root / "bai-hoc-bao-sai.json")
    if lessons is not None:
        data = _check_schema(lessons, "bai-hoc-bao-sai.json")
        for number, item in enumerate(data.get("lessons", []), 1):
            where = f"bai-hoc-bao-sai.json mục {number}"
            try:
                FeedbackKind(item["kind"])
                reason = str(item["reason"])
                scenes = list(item.get("scenes", []))
            except (KeyError, ValueError, TypeError) as exc:
                raise KnowledgeError(f"{where}: thiếu hoặc sai kind/reason") from exc
            if not 1 <= len(reason) <= 1000:
                raise KnowledgeError(f"{where}: lý do phải dài 1-1000 ký tự")
            for scene in scenes:
                _check_ref(scene, where, scene=True)
                FeedbackEffect(scene.get("effect"))
            knowledge.lessons.append(item)

    index = _optional(root / "catalog" / "clip-index.json")
    if index is not None:
        data = _check_schema(index, "clip-index.json")
        knowledge.clip_index = [
            _check_ref(item, "clip-index.json", scene=False) for item in data.get("clips", [])
        ]
    knowledge.catalog = _optional(root / "catalog" / "clips.json")
    rules = _optional(root / "luat-nha.json")
    if rules is not None:
        knowledge.house_rules = list(_check_schema(rules, "luat-nha.json").get("rules", []))
    return knowledge


def _moment(text: Any) -> datetime | None:
    if not isinstance(text, str) or not text:
        return None
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=utcnow().tzinfo)


# ---------------------------------------------------------------------------- finding the clip


@dataclass
class ClipLookup:
    """The clips of the database by content hash and by file name (names only when unambiguous)."""

    by_hash: dict[str, uuid.UUID]
    by_name: dict[str, uuid.UUID]

    def find(self, sha256: str, clip_name: str) -> tuple[uuid.UUID | None, str | None]:
        """(source id, "hash" | "name"): the hash wins; the file name is the fallback."""
        found = self.by_hash.get(sha256.lower())
        if found is not None:
            return found, "hash"
        found = self.by_name.get(_stem(clip_name))
        return (found, "name") if found is not None else (None, None)


def _stem(name: str) -> str:
    base = name.replace("\\", "/").rsplit("/", 1)[-1]
    return (base.rsplit(".", 1)[0] if "." in base else base).strip().casefold()


def clip_lookup(session: Session) -> ClipLookup:
    by_hash: dict[str, uuid.UUID] = {}
    names: dict[str, set[uuid.UUID]] = {}
    for source in session.scalars(select(SourceVideo)):
        if source.hash:
            by_hash[source.hash.lower()] = source.id
        labels = [source.caption or ""]
        meta = source.extracted_meta or {}
        labels.append(str(meta.get("original_filename") or ""))
        for label in labels:
            if label.strip():
                names.setdefault(_stem(label), set()).add(source.id)
    by_name = {name: next(iter(ids)) for name, ids in names.items() if len(ids) == 1}
    return ClipLookup(by_hash, by_name)


def pick_scene(scenes: Sequence[Scene], start_ms: int, end_ms: int) -> Scene | None:
    """The scene with exactly this span, else the one overlapping it most (at least half of the
    shorter span); None when nothing is close enough or two scenes tie."""
    for scene in scenes:
        if scene.start_ms == start_ms and scene.end_ms == end_ms:
            return scene
    scored: list[tuple[int, Scene]] = []
    for scene in scenes:
        overlap = min(scene.end_ms, end_ms) - max(scene.start_ms, start_ms)
        shorter = min(scene.end_ms - scene.start_ms, end_ms - start_ms)
        if overlap > 0 and overlap >= MIN_SCENE_OVERLAP * shorter:
            scored.append((overlap, scene))
    if not scored:
        return None
    scored.sort(key=lambda item: -item[0])
    if len(scored) > 1 and scored[0][0] == scored[1][0]:
        return None
    return scored[0][1]


# ---------------------------------------------------------------------------- stages


@dataclass
class Report:
    lines: list[str] = field(default_factory=list)
    counts: dict[str, int] = field(default_factory=dict)

    def add(self, line: str) -> None:
        self.lines.append(line)

    def count(self, key: str, amount: int = 1) -> None:
        self.counts[key] = self.counts.get(key, 0) + amount


def import_base(
    settings: Settings,
    factory: sessionmaker[Session],
    knowledge: Knowledge,
    report: Report,
    *,
    dry_run: bool,
) -> None:
    """The approved menu, then the restaurant details when nobody saved any yet."""
    try:
        menu = parse_menu_file(knowledge.menu_file.read_bytes())
    except OSError as exc:
        raise KnowledgeError("không đọc được vian-menu.json") from exc
    except MenuImportError as exc:
        raise KnowledgeError(f"thực đơn bị từ chối: {exc}") from exc
    dishes = len(menu.items)
    sets = len(menu.sets)
    if dry_run:
        report.add(f"[chạy khô] thực đơn hợp lệ: {dishes} món, {sets} set")
    else:
        snapshot = BrandSyncService(settings, factory).import_menu_file(
            knowledge.menu_file, reviewer=IMPORTER
        )
        report.add(f"Thực đơn: {dishes} món, {sets} set (bản chụp {snapshot.id}).")
    report.count("menu_items", dishes + sets)

    if knowledge.restaurant is None:
        return
    with factory() as session:
        saved = load_restaurant_info(session)
        if saved is not None:
            report.add("Thông tin nhà hàng: đã có người lưu, giữ nguyên.")
            return
        if dry_run:
            report.add("[chạy khô] sẽ lưu thông tin nhà hàng (tên, cơ sở, hotline).")
            return
        info = RestaurantInfo(**knowledge.restaurant, updated_by=IMPORTER, updated_at=utcnow())
        save_restaurant_info(session, info)
        session.commit()
    report.add("Thông tin nhà hàng: đã lưu (tên, cơ sở, hotline công khai).")
    report.count("restaurant", 1)


def align_captions(
    factory: sessionmaker[Session], knowledge: Knowledge, report: Report, *, dry_run: bool
) -> None:
    """A clip known by hash gets the name the catalog uses (`95` for `95.mp4`), so catalog
    descriptions find it even when the file was renamed on this machine."""
    wanted = {item["sha256"].lower(): _stem(item["clip"]) for item in knowledge.clip_index}
    renamed = 0
    with factory() as session:
        for source in session.scalars(select(SourceVideo)):
            target = wanted.get((source.hash or "").lower())
            if not target or _stem(source.caption or "") == target:
                continue
            name = next(
                item["clip"].rsplit(".", 1)[0]
                for item in knowledge.clip_index
                if _stem(item["clip"]) == target
            )
            renamed += 1
            if not dry_run:
                source.caption = name
        if not dry_run:
            session.commit()
    if knowledge.clip_index:
        report.add(f"Tên clip: {renamed} clip được đặt lại tên theo danh mục (khớp theo hash).")
    report.count("captions_aligned", renamed)


def _approved_menu(session: Session) -> tuple[MenuIndex | None, uuid.UUID | None]:
    repo = BrandSnapshotRepository(session)
    approved = repo.list_approved()
    if len(approved) != 1:
        return None, None
    items = repo.approved_menu_items()
    return MenuIndex((item.canonical_name, tuple(item.aliases or [])) for item in items), (
        approved[0].id
    )


def match_labels(
    factory: sessionmaker[Session], knowledge: Knowledge, report: Report, *, dry_run: bool
) -> None:
    """Owner-confirmed dishes: never overwrites a decision that already exists."""
    if not knowledge.labels:
        return
    created = existing = waiting = orphan = by_name = 0
    with factory() as session:
        menu, snapshot_id = _approved_menu(session)
        if menu is None or snapshot_id is None:
            report.add("Nhãn món: chưa có thực đơn đã duyệt, chạy chặng base trước.")
            return
        lookup = clip_lookup(session)
        scenes_of: dict[uuid.UUID, list[Scene]] = {}
        for label in knowledge.labels:
            source_id, how = lookup.find(label["sha256"], label["clip"])
            if source_id is None:
                waiting += 1
                continue
            names = [menu.canonical(name) for name in label["dishes"]]
            if any(name is None for name in names):
                orphan += 1  # a dish that is not on today's menu would void the whole decision
                continue
            canonical = [name for name in names if name is not None]
            target: dict[str, uuid.UUID] = {}
            if label["level"] == "clip":
                present = session.scalar(
                    select(DishLabel.id).where(DishLabel.source_video_id == source_id)
                )
                target["source_video_id"] = source_id
            else:
                if source_id not in scenes_of:
                    scenes_of[source_id] = list(
                        session.scalars(select(Scene).where(Scene.source_video_id == source_id))
                    )
                scene = pick_scene(scenes_of[source_id], label["start_ms"], label["end_ms"])
                if scene is None:
                    waiting += 1
                    continue
                present = session.scalar(select(DishLabel.id).where(DishLabel.scene_id == scene.id))
                target["scene_id"] = scene.id
            if present is not None:
                existing += 1
                continue
            created += 1
            by_name += how == "name"
            if not dry_run:
                session.add(
                    DishLabel(
                        **target,
                        dishes=canonical,
                        menu_snapshot_id=snapshot_id,
                        confirmed_by=STAFF,
                        confirmed_by_id=NIL_ACTOR,
                        confirmed_at=_moment(label.get("confirmed_at")) or utcnow(),
                        overrode_text=bool(label.get("overrode_text")),
                    )
                )
        if not dry_run:
            session.commit()
    verb = "sẽ nạp" if dry_run else "đã nạp"
    report.add(
        f"Nhãn món: {verb} {created}, đã có {existing}, chờ clip/cảnh {waiting}, "
        f"tên món không còn trên thực đơn {orphan} (khớp theo tên file: {by_name})."
    )
    report.count("labels_created", created)
    report.count("labels_existing", existing)
    report.count("labels_waiting", waiting)
    report.count("labels_orphan", orphan)


def match_lessons(
    factory: sessionmaker[Session], knowledge: Knowledge, report: Report, *, dry_run: bool
) -> None:
    """ "Báo sai" lessons: the text of a lesson is kept even while its scenes are not here yet."""
    if not knowledge.lessons:
        return
    created = existing = attached = waiting = 0
    with factory() as session:
        lookup = clip_lookup(session)
        scenes_of: dict[uuid.UUID, list[Scene]] = {}
        for lesson in knowledge.lessons:
            kind = FeedbackKind(lesson["kind"])
            item = session.scalars(
                select(FeedbackItem).where(
                    FeedbackItem.kind == kind,
                    FeedbackItem.reason == lesson["reason"],
                    FeedbackItem.created_by == STAFF,
                )
            ).first()
            if item is None:
                created += 1
                if dry_run:
                    item = None
                else:
                    when = _moment(lesson.get("created_at")) or utcnow()
                    item = FeedbackItem(
                        created_by=STAFF,
                        kind=kind,
                        reason=lesson["reason"],
                        active=bool(lesson.get("active", True)),
                        created_at=when,
                        updated_at=when,
                    )
                    session.add(item)
                    session.flush()
            else:
                existing += 1
            for entry in lesson.get("scenes", []):
                source_id, _how = lookup.find(entry["sha256"], entry["clip"])
                scene = None
                if source_id is not None:
                    if source_id not in scenes_of:
                        scenes_of[source_id] = list(
                            session.scalars(select(Scene).where(Scene.source_video_id == source_id))
                        )
                    scene = pick_scene(scenes_of[source_id], entry["start_ms"], entry["end_ms"])
                if scene is None:
                    waiting += 1
                    continue
                if item is not None:
                    taken = session.scalar(
                        select(FeedbackScene.id).where(
                            FeedbackScene.feedback_id == item.id,
                            FeedbackScene.scene_id == scene.id,
                        )
                    )
                    if taken is not None:
                        continue
                attached += 1
                if item is not None and not dry_run:
                    session.add(
                        FeedbackScene(
                            feedback_id=item.id,
                            scene_id=scene.id,
                            wrong_dish=entry.get("wrong_dish"),
                            right_dish=entry.get("right_dish"),
                            effect=FeedbackEffect(entry["effect"]),
                        )
                    )
        if not dry_run:
            session.commit()
    verb = "sẽ nạp" if dry_run else "đã nạp"
    report.add(
        f"Bài học Báo sai: {verb} {created}, đã có {existing}; gắn vào cảnh {attached}, "
        f"chờ clip/cảnh {waiting}."
    )
    report.count("lessons_created", created)
    report.count("lesson_scenes_attached", attached)
    report.count("lesson_scenes_waiting", waiting)


def match_catalog(
    factory: sessionmaker[Session], knowledge: Knowledge, report: Report, *, dry_run: bool
) -> None:
    if knowledge.catalog is None:
        return
    stats = import_catalog_tags(factory, knowledge.catalog, dry_run=dry_run)
    verb = "sẽ gắn" if dry_run else "đã gắn"
    report.add(
        f"Danh mục clip: {verb} {stats.tags_written} thẻ mô tả cho {stats.scenes_tagged} cảnh "
        f"({stats.sources_matched}/{stats.clips_in_catalog} clip khớp)."
    )
    report.count("catalog_tags", stats.tags_written)
    report.count("catalog_clips_matched", stats.sources_matched)


def import_match(
    factory: sessionmaker[Session], knowledge: Knowledge, report: Report, *, dry_run: bool
) -> None:
    align_captions(factory, knowledge, report, dry_run=dry_run)
    match_labels(factory, knowledge, report, dry_run=dry_run)
    match_lessons(factory, knowledge, report, dry_run=dry_run)
    match_catalog(factory, knowledge, report, dry_run=dry_run)


def describe_house_rules(knowledge: Knowledge, report: Report) -> None:
    if knowledge.house_rules:
        report.add(
            f"Luật nhà: {len(knowledge.house_rules)} luật nằm trong mã studio "
            "(xem vi-an/luat-nha.md), không cần nạp vào cơ sở dữ liệu."
        )


def record_audit(factory: sessionmaker[Session], report: Report, stage: str) -> None:
    with factory() as session:
        session.add(
            AuditEvent(
                actor_id=NIL_ACTOR,
                actor_name=IMPORTER,
                action=AUDIT_ACTION,
                subject_type="knowledge",
                subject_id=stage,
                details={"counts": report.counts},
            )
        )
        session.commit()


def run(
    settings: Settings,
    factory: sessionmaker[Session],
    knowledge: Knowledge,
    *,
    stage: str = "all",
    dry_run: bool = False,
) -> Report:
    report = Report()
    describe_house_rules(knowledge, report)
    if stage in ("base", "all"):
        import_base(settings, factory, knowledge, report, dry_run=dry_run)
    if stage in ("match", "all"):
        import_match(factory, knowledge, report, dry_run=dry_run)
    if not dry_run:
        record_audit(factory, report, stage)
    return report


def _utf8_streams() -> None:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            reconfigure(encoding="utf-8")


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="vian_studio.tools.import_vian_knowledge",
        description="Nạp kiến thức Vị An (thực đơn, nhãn món, bài học, danh mục) vào studio",
    )
    parser.add_argument("--knowledge-dir", type=Path, default=KNOWLEDGE_FOLDER)
    parser.add_argument(
        "--stage",
        choices=("base", "match", "all"),
        default="all",
        help="base = thực đơn + thông tin quán; match = nhãn/bài học/danh mục (cần clip đã nhập)",
    )
    parser.add_argument("--dry-run", action="store_true", help="chỉ đếm, không ghi")
    parser.add_argument("--db-url", help="ghi đè VIAN_DATABASE_URL")
    parser.add_argument("--data-root", type=Path, help="ghi đè VIAN_DATA_ROOT")
    args = parser.parse_args(argv)
    _utf8_streams()

    try:
        knowledge = load_knowledge(args.knowledge_dir)
    except KnowledgeError as exc:
        print(f"Không đọc được kiến thức: {exc}", file=sys.stderr)
        return 2

    settings: Settings = get_settings()
    overrides: dict[str, object] = {}
    if args.db_url:
        overrides["database_url"] = args.db_url
    if args.data_root:
        overrides["data_root"] = args.data_root
    if overrides:
        settings = settings.model_copy(update=overrides)

    engine = create_db_engine(settings)
    try:
        report = run(
            settings,
            session_factory(settings, engine=engine),
            knowledge,
            stage=args.stage,
            dry_run=args.dry_run,
        )
    except KnowledgeError as exc:
        print(f"Không nạp được: {exc}", file=sys.stderr)
        return 2
    except OperationalError:
        print(
            "Không mở được cơ sở dữ liệu hoặc chưa có bảng; chạy `alembic upgrade head` trước.",
            file=sys.stderr,
        )
        return 3
    finally:
        engine.dispose()
    for line in report.lines:
        print(line)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
