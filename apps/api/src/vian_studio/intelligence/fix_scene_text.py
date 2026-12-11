"""Repair misread diacritics in scene text from a list a human approved.

`python -m vian_studio.intelligence.fix_scene_text --file fixes.json [--apply]`

Each item corrects one scene's OCR span or transcript: `old` -> `new`, where the two differ only in
diacritics ("Nem rẩn" -> "Nem rán"). The tool never changes a word. Once all the items of a scene
are applied in memory, the scene's clip text (`scene_clip_text`) must make every listed `dish`
verified by the planner's own measure (`claims.verified_dishes`, with staff's Báo sai removals);
a fix that does not make the dish provable is refused.

Dry run by default. `--apply` is all or nothing: if any item is refused nothing is written;
otherwise the changed scenes and one `scene.text_fix` audit row per applied item are written in
one transaction. An item already in place is reported "already applied" and writes nothing, so a
repeated run is harmless. Runs against the database from `Settings` (or `--db-url`).
"""

import argparse
import copy
import json
import sys
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session, sessionmaker

from vian_studio.brand.evidence import EvidenceResolver
from vian_studio.config import Settings, get_settings
from vian_studio.db import create_db_engine, session_factory
from vian_studio.domain.enums import EvidenceStatus
from vian_studio.intelligence.corrections import load_corrections
from vian_studio.intelligence.text import fold_diacritics
from vian_studio.models import AuditEvent, Scene
from vian_studio.planning.claims import MenuNames, scene_clip_text, verified_dishes
from vian_studio.repositories import BrandSnapshotRepository

ACTION = "scene.text_fix"
SUBJECT_TYPE = "scene"
FIELDS = ("ocr", "transcript")
REQUIRED_KEYS = ("scene_id", "field", "old", "new", "dish", "reviewed_by")
MAX_REVIEWER_CHARS = 120  # AuditEvent.actor_name
# This is a command, not a signed-in reviewer: the audit actor is the nil UUID and the
# reviewer's name goes in actor_name.
CLI_ACTOR_ID = str(uuid.UUID(int=0))


@dataclass
class _Item:
    position: int
    scene_label: str
    scene_id: uuid.UUID | None = None
    field_name: str = ""
    old: str = ""
    new: str = ""
    dish: str = ""
    reviewed_by: str = ""
    note: str = ""
    reasons: list[str] = field(default_factory=list)
    already_applied: bool = False

    @property
    def label(self) -> str:
        return f"{self.scene_label} {self.field_name} {self.old} -> {self.new} [{self.dish}]"

    @property
    def status(self) -> str:
        if self.reasons:
            return "REFUSED: " + "; ".join(self.reasons)
        if self.already_applied:
            return "already applied"
        return "ok"


@dataclass
class _Scene:
    scene_id: uuid.UUID
    transcript: str | None
    ocr: list[Any] | None
    removed: tuple[str, ...]
    work_transcript: str | None = None
    work_ocr: list[Any] | None = None
    dishes: set[str] = field(default_factory=set)
    before: frozenset[str] = frozenset()
    after: frozenset[str] = frozenset()


@dataclass
class FixPlan:
    items: list[_Item]
    scenes: dict[uuid.UUID, _Scene]

    @property
    def refused(self) -> bool:
        return any(item.reasons for item in self.items)


def _text(value: Any) -> str:
    return value if isinstance(value, str) else ""


def _parse_item(position: int, raw: Any) -> _Item:
    """Shape rule 1: every problem of one item is collected, not only the first."""
    if not isinstance(raw, dict):
        item = _Item(position=position, scene_label="?")
        item.reasons.append("item is not an object")
        return item
    item = _Item(position=position, scene_label=str(raw.get("scene_id", "?"))[:8])
    reasons = item.reasons
    missing = [key for key in REQUIRED_KEYS if key not in raw]
    if missing:
        reasons.append(f"missing key(s): {', '.join(missing)}")
    if any(
        key in raw and not isinstance(raw[key], str) for key in REQUIRED_KEYS if key != "scene_id"
    ):
        reasons.append("field, old, new, dish and reviewed_by must be text")
    try:
        item.scene_id = uuid.UUID(_text(raw.get("scene_id")))
        item.scene_label = str(item.scene_id)[:8]
    except ValueError:
        reasons.append("scene_id is not a uuid")
    item.field_name = _text(raw.get("field"))
    item.old = _text(raw.get("old"))
    item.new = _text(raw.get("new"))
    item.dish = _text(raw.get("dish"))
    item.reviewed_by = _text(raw.get("reviewed_by"))
    item.note = _text(raw.get("note"))
    if item.field_name not in FIELDS:
        reasons.append("field must be 'ocr' or 'transcript'")
    if not item.old.strip() or not item.new.strip():
        reasons.append("old and new must not be blank")
    elif item.old == item.new:
        reasons.append("old equals new (nothing to fix)")
    if not item.dish.strip():
        reasons.append("dish must not be blank")
    if not item.reviewed_by.strip():
        reasons.append("reviewed_by must not be blank")
    elif len(item.reviewed_by) > MAX_REVIEWER_CHARS:
        reasons.append(f"reviewed_by is longer than {MAX_REVIEWER_CHARS} characters")
    return item


def _fold(text: str) -> str:
    return fold_diacritics(text.casefold())


def _menu_names(session: Session) -> MenuNames:
    """The approved menu as `planning.claims` reads it: the VERIFIED items of the one approved
    snapshot (the planner's `PlanningService._menu` does the same filter)."""
    items = BrandSnapshotRepository(session).approved_menu_items()
    return MenuNames(
        (item.canonical_name, [a for a in item.aliases if isinstance(a, str)])
        for item in items
        if item.status is EvidenceStatus.VERIFIED
    )


def _apply_in_memory(item: _Item, scene: _Scene) -> None:
    """Rules 3 and 4 for one item that has no reason to refuse: change the scene's working copy
    (or find it already applied). Sets `item.already_applied` or refuses it."""
    old, new = item.old, item.new
    if item.field_name == "transcript":
        text = scene.work_transcript or ""
        if old in text:
            scene.work_transcript = text.replace(old, new)
        elif new in text:
            item.already_applied = True
        else:
            item.reasons.append("old text not found")
        return
    spans = scene.work_ocr or []
    hits = [
        span
        for span in spans
        if isinstance(span, dict) and isinstance(span.get("text"), str) and old in span["text"]
    ]
    if not hits:
        if any(
            isinstance(span, dict) and isinstance(span.get("text"), str) and new in span["text"]
            for span in spans
        ):
            item.already_applied = True
        else:
            item.reasons.append("old text not found")
        return
    for span in hits:
        before = span["text"]
        span["text"] = before.replace(old, new)
        span.setdefault("corrected_from", before)
        span["reviewed_by"] = item.reviewed_by


def plan_fixes(factory: sessionmaker[Session], resolver: EvidenceResolver, raw: Any) -> FixPlan:
    """Check every item and the evidence of every touched scene; nothing is written here."""
    if not isinstance(raw, list):
        raise ValueError("the fix file must hold a JSON list of items")
    items = [_parse_item(position, entry) for position, entry in enumerate(raw)]
    wanted = {item.scene_id for item in items if item.scene_id is not None}
    scenes: dict[uuid.UUID, _Scene] = {}
    with factory() as session:
        names = _menu_names(session)
        corrections = load_corrections(session, wanted) if wanted else {}
        for scene_id in wanted:
            row = session.get(Scene, scene_id)
            if row is None:
                continue
            correction = corrections.get(scene_id)
            scenes[scene_id] = _Scene(
                scene_id=scene_id,
                transcript=row.transcript,
                ocr=copy.deepcopy(row.ocr),
                removed=tuple(correction.removed_terms) if correction else (),
                work_transcript=row.transcript,
                work_ocr=copy.deepcopy(row.ocr),
            )
        for item in items:
            if item.scene_id is None or item.reasons:
                continue
            scene = scenes.get(item.scene_id)
            if scene is None:
                item.reasons.append("scene not found")
                continue
            if _fold(item.old) != _fold(item.new):
                item.reasons.append(
                    "only diacritics may be repaired: "
                    f"'{item.old}' and '{item.new}' differ in letters"
                )
                continue
            _apply_in_memory(item, scene)

        for scene in scenes.values():
            scene.before = verified_dishes(
                resolver, scene_clip_text(scene.transcript, scene.ocr), names, scene.removed
            )
            scene.after = verified_dishes(
                resolver,
                scene_clip_text(scene.work_transcript, scene.work_ocr),
                names,
                scene.removed,
            )
        # Every dish listed for a scene must be provable from the scene's clip text once all its
        # items are applied (a refused item's dish counts too). A scene that fails refuses each of
        # its items that is not refused already.
        for item in items:
            if item.scene_id in scenes and item.dish.strip():
                scenes[item.scene_id].dishes.add(item.dish)
        for scene in scenes.values():
            missing = sorted(scene.dishes - scene.after)
            if not missing:
                continue
            for item in items:
                if item.scene_id == scene.scene_id and not item.reasons:
                    item.reasons.append(f"still not verified: {', '.join(missing)}")
    return FixPlan(items=items, scenes=scenes)


def _write(factory: sessionmaker[Session], plan: FixPlan) -> int:
    """One transaction: the changed scene rows and one audit row per applied item."""
    applied = [item for item in plan.items if item.status == "ok"]
    with factory() as session:
        for scene in plan.scenes.values():
            if scene.work_transcript == scene.transcript and scene.work_ocr == scene.ocr:
                continue
            row = session.get(Scene, scene.scene_id)
            assert row is not None
            if scene.work_transcript != scene.transcript:
                row.transcript = scene.work_transcript
            if scene.work_ocr != scene.ocr:
                row.ocr = scene.work_ocr
        for item in applied:
            session.add(
                AuditEvent(
                    actor_id=CLI_ACTOR_ID,
                    actor_name=item.reviewed_by,
                    action=ACTION,
                    subject_type=SUBJECT_TYPE,
                    subject_id=str(item.scene_id),
                    details={
                        "field": item.field_name,
                        "old": item.old,
                        "new": item.new,
                        "dish": item.dish,
                        "note": item.note,
                    },
                )
            )
        session.commit()
    return len(applied)


def _names(dishes: frozenset[str]) -> str:
    return ", ".join(sorted(dishes)) or "(none)"


def _report(plan: FixPlan) -> list[str]:
    lines = [f"{item.label}  {item.status}" for item in plan.items]
    for scene in plan.scenes.values():
        lines.append(
            f"scene {str(scene.scene_id)[:8]} verified before: {_names(scene.before)}"
            f" | after: {_names(scene.after)}"
        )
    return lines


def _utf8_streams() -> None:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            reconfigure(encoding="utf-8")


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="vian_studio.intelligence.fix_scene_text",
        description="Sửa dấu tiếng Việt bị đọc sai trong chữ của cảnh, theo danh sách đã duyệt",
    )
    parser.add_argument("--file", type=Path, required=True, help="đường dẫn danh sách sửa (JSON)")
    parser.add_argument("--apply", action="store_true", help="ghi thật; mặc định chỉ kiểm tra")
    parser.add_argument("--db-url", help="ghi đè VIAN_DATABASE_URL")
    parser.add_argument("--data-root", type=Path, help="ghi đè VIAN_DATA_ROOT")
    args = parser.parse_args(argv)
    _utf8_streams()

    try:
        raw = json.loads(args.file.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        print(f"Không đọc được danh sách sửa: {exc}", file=sys.stderr)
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
        factory = session_factory(settings, engine=engine)
        try:
            plan = plan_fixes(factory, EvidenceResolver(settings, factory), raw)
        except ValueError as exc:
            print(f"Danh sách sửa không hợp lệ: {exc}", file=sys.stderr)
            return 2
        for line in _report(plan):
            print(line)
        if plan.refused:
            print(
                f"Có {sum(1 for i in plan.items if i.reasons)} mục bị từ chối: không ghi gì."
                if args.apply
                else f"Có {sum(1 for i in plan.items if i.reasons)} mục bị từ chối."
            )
            return 1
        if not args.apply:
            print("Chạy thử (không --apply): không ghi gì.")
            return 0
        written = _write(factory, plan)
        print(f"Đã ghi {written} mục sửa.")
        return 0
    finally:
        engine.dispose()


if __name__ == "__main__":
    raise SystemExit(main())
