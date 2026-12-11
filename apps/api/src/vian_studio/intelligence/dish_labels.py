"""Owner-confirmed dishes ("Xác nhận món"): which menu dish the owner says a scene shows.

The owner looks at the pictures of a clip and confirms the menu dish (the clip's default for its
scenes) or, for one scene, a different answer. A confirmed label counts as evidence for NAMING
that dish. One row (`models.DishLabel`) is one decision for one target; an empty dish list is a
decision too ("không phải món ăn").

Resolution for one scene:

- the scene's own row wins, even an empty one; else the clip's row, but only a clip row that
  names at most one dish: a multi-dish clip is never inherited (its scenes need their own rows);
- stored names are matched by `dish_key` against the canonical names and aliases of TODAY's
  verified menu, never by menu item id (ids change with every approved snapshot). A name that
  matches nothing is "orphaned" and voids the WHOLE decision: the scene goes back to the text
  rules (the safe direction);
- a dish that staff removed from the scene with Báo sai AFTER the confirmation is "suspended":
  dropped from the set, while the decision stays in force (the owner's set is exclusive for the
  scene), so nothing else can be named there until the owner confirms again.

A clip an AI or an animation made (`source_videos.origin` set, phase B W2) can never be named
after a dish: its scenes always resolve to an EMPTY set ("none"), whatever the owner confirmed
and whatever the clip text says, so no claim, shortlist or library check takes it as evidence.

Everything is pure except `load_owner_labels` / `owner_dishes_by_ref` / `confirmation_times`,
the only database reads. The pure part imports nothing from `corrections` at run time (that
module imports this one to date its removals), the loaders import it inside the function.
"""

import uuid
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Literal

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from vian_studio.intelligence.text import dish_key
from vian_studio.models import DishLabel, Scene, SourceVideo

if TYPE_CHECKING:
    from vian_studio.intelligence.corrections import SceneCorrection

MenuItems = Iterable[tuple[str, Sequence[str]]]


@dataclass(frozen=True)
class LabelRow:
    """One stored owner decision, as the resolution needs it."""

    level: Literal["scene", "clip"]
    dishes: tuple[str, ...]  # as confirmed; empty = "không phải món ăn"
    confirmed_at: datetime
    confirmed_by: str = ""
    overrode_text: bool = False


class MenuIndex:
    """Today's verified menu by `dish_key`: canonical names first, then aliases (an alias shared
    by two items belongs to the first one)."""

    def __init__(self, items: MenuItems) -> None:
        entries = [(canonical, tuple(aliases)) for canonical, aliases in items]
        self._canonical: dict[str, str] = {}
        self._alias: dict[str, str] = {}
        for canonical, _ in entries:
            self._canonical.setdefault(dish_key(canonical), canonical)
        for canonical, aliases in entries:
            for alias in aliases:
                self._alias.setdefault(dish_key(alias), canonical)

    def canonical(self, name: str) -> str | None:
        key = dish_key(name)
        if not key:
            return None
        return self._canonical.get(key) or self._alias.get(key)


@dataclass(frozen=True)
class SceneLabel:
    """The owner's decision for one scene, resolved against today's menu and Báo sai."""

    row: LabelRow
    dishes: frozenset[str]  # CURRENT canonical names that may be named (suspended ones dropped)
    orphaned: tuple[str, ...]  # stored names that match nothing on today's menu
    suspended: tuple[str, ...]  # canonical names removed by Báo sai after the confirmation
    decision: bool  # in force: False only when a name is orphaned (the text rules apply)

    @property
    def origin(self) -> Literal["scene", "clip"]:
        return self.row.level

    @property
    def no_dish(self) -> bool:
        """The owner said "không phải món ăn"."""
        return self.decision and not self.row.dishes

    @property
    def needs_reconfirm(self) -> bool:
        return bool(self.orphaned or self.suspended)


def effective_row(scene_row: LabelRow | None, clip_row: LabelRow | None) -> LabelRow | None:
    """The row that decides a scene: its own (even an empty "không phải món ăn"), else the clip's
    when that names at most one dish."""
    if scene_row is not None:
        return scene_row
    if clip_row is not None and len(clip_row.dishes) <= 1:
        return clip_row
    return None


def _utc(moment: datetime) -> datetime:
    return moment if moment.tzinfo is not None else moment.replace(tzinfo=UTC)


def resolve_label(
    row: LabelRow,
    menu: MenuIndex | MenuItems,
    correction: "SceneCorrection | None" = None,
) -> SceneLabel:
    """`row` against today's verified `menu` ((canonical, aliases) pairs, or a `MenuIndex`) and the
    scene's Báo sai `correction` (see the module doc)."""
    index = menu if isinstance(menu, MenuIndex) else MenuIndex(menu)
    matched: set[str] = set()
    orphaned: list[str] = []
    for name in row.dishes:
        canonical = index.canonical(name)
        if canonical is None:
            orphaned.append(name)
        else:
            matched.add(canonical)
    if orphaned:
        return SceneLabel(row, frozenset(), tuple(orphaned), (), False)
    suspended: set[str] = set()
    if correction is not None:
        for canonical in matched:
            removed = correction.removed_at(canonical)
            if removed is not None and _utc(removed) > _utc(row.confirmed_at):
                suspended.add(canonical)
    return SceneLabel(row, frozenset(matched - suspended), (), tuple(sorted(suspended)), True)


class OwnerLabels:
    """All stored decisions plus what is needed to resolve them. `for_scene` answers one scene."""

    def __init__(
        self,
        scene_rows: Mapping[uuid.UUID, LabelRow],
        clip_rows: Mapping[uuid.UUID, LabelRow],
        menu: MenuIndex | MenuItems,
        corrections: "Mapping[uuid.UUID, SceneCorrection] | None" = None,
        ai_sources: Iterable[uuid.UUID] = (),
    ) -> None:
        self._scene_rows = dict(scene_rows)
        self._clip_rows = dict(clip_rows)
        self._ai_sources = frozenset(ai_sources)
        self._menu = menu if isinstance(menu, MenuIndex) else MenuIndex(menu)
        self._corrections = corrections or {}

    def __bool__(self) -> bool:
        return bool(self._scene_rows or self._clip_rows or self._ai_sources)

    def clip_row(self, source_id: uuid.UUID) -> LabelRow | None:
        """The clip's own stored decision (whether or not its scenes inherit it)."""
        return self._clip_rows.get(source_id)

    def scene_row(self, scene_id: uuid.UUID) -> LabelRow | None:
        """The scene's own stored decision."""
        return self._scene_rows.get(scene_id)

    def for_scene(self, scene_id: uuid.UUID, source_id: uuid.UUID | None) -> SceneLabel | None:
        """The resolved decision for the scene, or None when no row applies to it. A label with
        `decision=False` (orphaned) is returned so a caller can flag it; the text rules apply."""
        row = effective_row(
            self._scene_rows.get(scene_id),
            self._clip_rows.get(source_id) if source_id is not None else None,
        )
        if row is None:
            return None
        return resolve_label(row, self._menu, self._corrections.get(scene_id))

    def dishes_for(self, scene_id: uuid.UUID, source_id: uuid.UUID | None) -> frozenset[str] | None:
        """Dishes the scene may be NAMED by the owner's decision: None when no decision is in
        force (no row, or an orphaned one), an empty set for "không phải món ăn" and for any scene
        of a clip an AI made (never a dish, whatever the owner confirmed)."""
        if source_id is not None and source_id in self._ai_sources:
            return frozenset()
        label = self.for_scene(scene_id, source_id)
        return label.dishes if label is not None and label.decision else None


# ---------------------------------------------------------------------- database reads


def _row_of(label: DishLabel) -> LabelRow:
    return LabelRow(
        level="scene" if label.scene_id is not None else "clip",
        dishes=tuple(name for name in label.dishes if isinstance(name, str)),
        confirmed_at=label.confirmed_at,
        confirmed_by=label.confirmed_by,
        overrode_text=bool(label.overrode_text),
    )


def load_owner_labels(
    session: Session,
    corrections: "Mapping[uuid.UUID, SceneCorrection] | None" = None,
    *,
    scene_ids: Iterable[uuid.UUID] | None = None,
) -> OwnerLabels:
    """Every stored decision with today's verified menu. `corrections` (as already loaded by the
    caller) are loaded here when not given: for all scenes, or only `scene_ids`."""
    from vian_studio.intelligence.corrections import load_corrections, verified_menu

    scene_rows: dict[uuid.UUID, LabelRow] = {}
    clip_rows: dict[uuid.UUID, LabelRow] = {}
    ai_sources = frozenset(
        session.scalars(select(SourceVideo.id).where(SourceVideo.origin.is_not(None)))
    )
    for label in session.scalars(select(DishLabel)):
        if label.scene_id is not None:
            scene_rows[label.scene_id] = _row_of(label)
        elif label.source_video_id is not None:
            clip_rows[label.source_video_id] = _row_of(label)
    if not scene_rows and not clip_rows:
        # nothing to resolve: no menu or Báo sai read
        return OwnerLabels({}, {}, (), ai_sources=ai_sources)
    if corrections is None:
        corrections = load_corrections(session, scene_ids)
    return OwnerLabels(
        scene_rows, clip_rows, verified_menu(session), corrections, ai_sources=ai_sources
    )


def _scene_ids(refs: Iterable[str]) -> dict[uuid.UUID, str]:
    ids: dict[uuid.UUID, str] = {}
    for ref in refs:
        try:
            ids[uuid.UUID(str(ref))] = str(ref)
        except ValueError:
            continue
    return ids


def _sources_of(session: Session, scene_ids: Iterable[uuid.UUID]) -> dict[uuid.UUID, uuid.UUID]:
    wanted = list(set(scene_ids))
    if not wanted:
        return {}
    return {
        scene_id: source_id
        for scene_id, source_id in session.execute(
            select(Scene.id, Scene.source_video_id).where(Scene.id.in_(wanted))
        )
    }


class SourceNotRealError(ValueError):
    """A dish label was asked for a scene or clip that an AI or an animation made. Refused in
    the write itself (`routes.dish_labels` turns it into a 422 with the same code)."""

    code = "source_not_real"
    message = "Cảnh do AI tạo không gắn tên món được."

    def __init__(self) -> None:
        super().__init__(self.message)


def require_real_footage(
    session: Session, *, source_id: uuid.UUID | None = None, scene_id: uuid.UUID | None = None
) -> None:
    """Raise SourceNotRealError when the clip (or the clip of the scene) is not real footage."""
    stmt = select(SourceVideo.origin)
    if scene_id is not None:
        stmt = stmt.join(Scene, Scene.source_video_id == SourceVideo.id).where(Scene.id == scene_id)
    else:
        stmt = stmt.where(SourceVideo.id == source_id)
    if session.scalar(stmt) is not None:
        raise SourceNotRealError()


def owner_dishes_by_ref(session: Session, refs: Iterable[str]) -> dict[str, frozenset[str]]:
    """Scene id as written in a timeline -> the dishes the owner's decision lets that scene be
    named after (an empty set = "none"), for `ClaimChecker(owner=...)`. Only scenes with a
    decision IN FORCE are in the map. Refs that are not UUIDs are ignored."""
    ids = _scene_ids(refs)
    if not ids:
        return {}
    labels = load_owner_labels(session, scene_ids=ids)
    if not labels:
        return {}
    sources = _sources_of(session, ids)
    out: dict[str, frozenset[str]] = {}
    for scene_id, ref in ids.items():
        dishes = labels.dishes_for(scene_id, sources.get(scene_id))
        if dishes is not None:
            out[ref] = dishes
    return out


def confirmation_times(
    session: Session,
    scene_ids: Iterable[uuid.UUID],
    menu: MenuIndex | MenuItems | None = None,
) -> dict[uuid.UUID, dict[str, datetime]]:
    """scene id -> {dish_key of a confirmed dish: when the owner confirmed it}, for scenes whose
    decision names at least one dish. With `menu` a decision with an orphaned name (void) is
    left out. Used to tell whether a Báo sai removal is older than the confirmation."""
    wanted = set(scene_ids)
    if not wanted:
        return {}
    sources = _sources_of(session, wanted)
    stmt = select(DishLabel).where(
        or_(
            DishLabel.scene_id.in_(wanted),
            DishLabel.source_video_id.in_(set(sources.values())),
        )
    )
    scene_rows: dict[uuid.UUID, LabelRow] = {}
    clip_rows: dict[uuid.UUID, LabelRow] = {}
    for label in session.scalars(stmt):
        if label.scene_id is not None:
            scene_rows[label.scene_id] = _row_of(label)
        elif label.source_video_id is not None:
            clip_rows[label.source_video_id] = _row_of(label)
    index = None if menu is None else menu if isinstance(menu, MenuIndex) else MenuIndex(menu)
    out: dict[uuid.UUID, dict[str, datetime]] = {}
    for scene_id in wanted:
        source_id = sources.get(scene_id)
        row = effective_row(
            scene_rows.get(scene_id), clip_rows.get(source_id) if source_id is not None else None
        )
        if row is None or not row.dishes:
            continue
        if index is not None and any(index.canonical(name) is None for name in row.dishes):
            continue
        out[scene_id] = {dish_key(name): row.confirmed_at for name in row.dishes}
    return out
