"""Staff corrections of scene labels ("Báo sai"), computed in ONE place.

Every active `feedback_scenes` row of an active lesson (`feedback_items.active`) says something
about one scene: `relabel` = the scene is NOT `wrong_dish` (when set) and IS `right_dish` (when
set); `demote` = a bad cut, ranked lower by scene search. `scene_tags` are never changed:
retiring a lesson removes every effect because effects are only ever computed here, from active
rows. Rules:

- a removed dish (with its approved-menu aliases) no longer matches the scene in scene search
  (its words are cut out of the transcript, OCR and tags before the lexical overlap) and is
  never evidence for that dish on that scene (`planning.claims.ClaimChecker`), nor in that
  scene's clip text for the voice-over (`rendering.service`); a person's claim approval given
  before the report no longer counts (`planning.claim_recheck`, newest person wins);
  a removal reported BEFORE the owner confirmed that dish on the scene (`intelligence.dish_labels`)
  is overruled: the owner looked later. A removal reported AFTER the confirmation stays and
  suspends the dish (`dish_labels.resolve_label`);
- an added dish matches like a trusted tag in scene search and is told to Claude as a note,
  but is NOT evidence: a dish name still needs the clip's own text or a person's approval;
- per scene and dish the newest report wins; a demote costs `Settings.search_feedback_demote`
  once, however many reports.

Everything is pure except `load_corrections` / `removed_by_scene`, the only database reads.
"""

import uuid
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from vian_studio.domain.enums import EvidenceStatus
from vian_studio.intelligence.dish_labels import confirmation_times
from vian_studio.intelligence.text import dish_key as dish_key  # moved; re-exported
from vian_studio.intelligence.text import fold_diacritics, tokens
from vian_studio.models import FeedbackItem, FeedbackScene
from vian_studio.repositories import BrandSnapshotRepository

# Neutral: a demote comes from "Cắt ghép sai" or "Khác" (the reason is in the lesson itself).
DEMOTED_NOTE = "bị hạ ưu tiên vì nhân viên báo sai: chỉ dùng khi không còn cảnh khác"


@dataclass(frozen=True)
class FeedbackSceneRow:
    scene_id: uuid.UUID
    effect: str  # "relabel" | "demote"
    wrong_dish: str | None = None
    right_dish: str | None = None
    created_at: datetime | None = None  # when the lesson was reported


@dataclass(frozen=True)
class SceneCorrection:
    removed: tuple[str, ...] = ()  # names reported wrong, as reported
    removed_terms: tuple[str, ...] = ()  # those names plus their approved-menu aliases
    added: tuple[str, ...] = ()  # menu names reported right
    demoted: bool = False
    # (dish_key of a removed term, when the removal in effect was reported); rows given
    # without `created_at` add nothing here
    removed_since: tuple[tuple[str, datetime], ...] = ()

    def removes(self, name: str) -> bool:
        key = dish_key(name)
        return any(dish_key(term) == key for term in self.removed_terms)

    def removed_at(self, name: str) -> datetime | None:
        """When the removal of `name` (or one of its aliases) now in effect was reported."""
        key = dish_key(name)
        return max((at for term, at in self.removed_since if term == key), default=None)

    def notes(self) -> tuple[str, ...]:
        """What Claude reads next to the scene (shortlist `owner_notes`)."""
        notes = [f"không phải món {name}" for name in self.removed]
        notes += [f"là món {name}" for name in self.added]
        if self.demoted:
            notes.append(DEMOTED_NOTE)
        return tuple(notes)


def _utc(moment: datetime) -> datetime:
    return moment if moment.tzinfo is not None else moment.replace(tzinfo=UTC)


def build_corrections(
    rows: Iterable[FeedbackSceneRow],
    menu: Iterable[tuple[str, Sequence[str]]] = (),
    confirmed: Mapping[uuid.UUID, Mapping[str, datetime]] | None = None,
) -> dict[uuid.UUID, SceneCorrection]:
    """Per-scene corrections from rows given OLDEST FIRST (a newer report wins). `menu` is
    (canonical name, aliases) of the approved menu, used to remove a dish under all its names.

    `confirmed` (`dish_labels.confirmation_times`: scene -> {dish_key: when the owner confirmed
    it}) overrules older removals: a removal of a dish reported EARLIER than the owner's
    confirmation of that dish (under any of its menu names) on that scene is ignored, as if it
    had never been reported (no removal, no note). A removal without a date, or reported at or
    after the confirmation, counts. `None` is the behaviour without owner labels."""
    groups: dict[str, tuple[str, ...]] = {}
    for canonical, aliases in menu:
        names = (canonical, *aliases)
        for name in names:
            # an alias shared by two menu items is attributed to the first one
            groups.setdefault(dish_key(name), names)

    def group_key(name: str) -> str:
        """Same key for every name of one menu dish; the plain `dish_key` off the menu."""
        names = groups.get(dish_key(name))
        return dish_key(names[0]) if names else dish_key(name)

    confirmed_at: dict[uuid.UUID, dict[str, datetime]] = defaultdict(dict)
    for scene_id, by_dish in (confirmed or {}).items():
        for name, when in by_dish.items():
            group = group_key(name)
            known = confirmed_at[scene_id].get(group)
            confirmed_at[scene_id][group] = when if known is None else max(known, when, key=_utc)

    def overruled(scene_id: uuid.UUID, group: str, reported: datetime | None) -> bool:
        confirmed_on = confirmed_at.get(scene_id, {}).get(group)
        return (
            reported is not None
            and confirmed_on is not None
            and _utc(reported) < _utc(confirmed_on)
        )

    removed: dict[uuid.UUID, dict[str, str]] = defaultdict(dict)
    removed_at: dict[uuid.UUID, dict[str, datetime]] = defaultdict(dict)
    added: dict[uuid.UUID, dict[str, str]] = defaultdict(dict)
    demoted: set[uuid.UUID] = set()
    for row in rows:
        if row.effect == "demote":
            demoted.add(row.scene_id)
            continue
        wrong = (row.wrong_dish or "").strip()
        if wrong and overruled(row.scene_id, group_key(wrong), row.created_at):
            wrong = ""  # the owner confirmed this dish on this scene later: not a removal
        if wrong:
            removed[row.scene_id][group_key(wrong)] = wrong
            if row.created_at is not None:
                removed_at[row.scene_id][group_key(wrong)] = row.created_at
            added[row.scene_id].pop(group_key(wrong), None)
        right = (row.right_dish or "").strip()
        if right:
            added[row.scene_id][group_key(right)] = right
            removed[row.scene_id].pop(group_key(right), None)
            removed_at[row.scene_id].pop(group_key(right), None)
    out: dict[uuid.UUID, SceneCorrection] = {}
    for scene_id in set(removed) | set(added) | demoted:
        gone = removed.get(scene_id, {})
        new = added.get(scene_id, {})
        if not gone and not new and scene_id not in demoted:
            continue
        terms = set(gone.values())
        since: set[tuple[str, datetime]] = set()
        for group, name in gone.items():
            names = groups.get(dish_key(name), (name,))
            terms.update(names)
            at = removed_at.get(scene_id, {}).get(group)
            if at is not None:
                since.update((dish_key(term), at) for term in (name, *names))
        out[scene_id] = SceneCorrection(
            removed=tuple(sorted(gone.values())),
            removed_terms=tuple(sorted(terms)),
            added=tuple(sorted(new.values())),
            demoted=scene_id in demoted,
            removed_since=tuple(sorted(since)),
        )
    return out


def strip_dishes(text: str, names: Iterable[str]) -> str:
    """`text` without the words of any of `names` (whole-word runs, diacritics folded; a ONE-word
    name must match with its diacritics, like `find_dish_mentions`). Returned unchanged when no
    name occurs; otherwise as lowercase words joined by spaces."""
    words = tokens(text)
    if not words:
        return text
    folded = [fold_diacritics(word) for word in words]
    drop = [False] * len(words)
    for name in names:
        wanted = tokens(name)
        if not wanted:
            continue
        sequence, target = (
            (words, wanted)
            if len(wanted) == 1
            else (folded, [fold_diacritics(word) for word in wanted])
        )
        size = len(target)
        for start in range(len(sequence) - size + 1):
            if sequence[start : start + size] == target:
                for index in range(start, start + size):
                    drop[index] = True
    if not any(drop):
        return text
    return " ".join(word for word, gone in zip(words, drop, strict=True) if not gone)


def corrected_texts(texts: Sequence[str], correction: SceneCorrection | None) -> list[str]:
    """Scene texts for lexical matching: removed dish words cut out, added dish names appended."""
    if correction is None:
        return list(texts)
    out = [strip_dishes(text, correction.removed_terms) for text in texts]
    out.extend(correction.added)
    return out


def corrected_tags(tags: Sequence[str], correction: SceneCorrection | None) -> tuple[str, ...]:
    """Tags shown to Claude: removed dish words cut out, emptied tags dropped, order kept."""
    if correction is None:
        return tuple(tags)
    kept = (strip_dishes(tag, correction.removed_terms) for tag in tags)
    return tuple(dict.fromkeys(tag for tag in kept if tag.strip()))


def corrected_dishes(found: Iterable[str], correction: SceneCorrection | None) -> list[str]:
    """Dishes a scene is TAKEN FOR (shown to staff): found minus removed, plus added."""
    if correction is None:
        return sorted(set(found))
    kept = {name for name in found if not correction.removes(name)}
    return sorted(kept | set(correction.added))


def evidence_dishes(found: Iterable[str], correction: SceneCorrection | None) -> set[str]:
    """Dishes a scene's clip text may PROVE: found minus removed. Added dishes never count."""
    return {name for name in found if correction is None or not correction.removes(name)}


def demote_penalty(correction: SceneCorrection | None, weight: float) -> float:
    return weight if correction is not None and correction.demoted else 0.0


# ---------------------------------------------------------------------- database reads


def verified_menu(session: Session) -> list[tuple[str, list[str]]]:
    """(canonical name, aliases) of the VERIFIED dishes of the single approved menu: the only
    dishes staff can pick as the right dish in Báo sai, and the only ones a removal covers."""
    return [
        (item.canonical_name, [a for a in item.aliases if isinstance(a, str)])
        for item in BrandSnapshotRepository(session).approved_menu_items()
        if item.status is EvidenceStatus.VERIFIED  # like PlanningService._menu
    ]


def load_corrections(
    session: Session, scene_ids: Iterable[uuid.UUID] | None = None
) -> dict[uuid.UUID, SceneCorrection]:
    """Corrections from the active lessons (all scenes, or only `scene_ids`); a removal older than
    the owner's confirmation of that dish on that scene is overruled (`build_corrections`)."""
    stmt = (
        select(
            FeedbackScene.scene_id,
            FeedbackScene.effect,
            FeedbackScene.wrong_dish,
            FeedbackScene.right_dish,
            FeedbackItem.created_at,
        )
        .join(FeedbackItem, FeedbackScene.feedback_id == FeedbackItem.id)
        .where(FeedbackItem.active.is_(True))
        .order_by(FeedbackItem.created_at, FeedbackItem.id, FeedbackScene.created_at)
    )
    if scene_ids is not None:
        wanted = list(set(scene_ids))
        if not wanted:
            return {}
        stmt = stmt.where(FeedbackScene.scene_id.in_(wanted))
    rows = [
        FeedbackSceneRow(scene_id, effect.value, wrong, right, created_at)
        for scene_id, effect, wrong, right, created_at in session.execute(stmt)
    ]
    if not rows:
        return {}
    menu = verified_menu(session)
    # owner labels only matter where a removal exists: no extra query otherwise
    removing = {row.scene_id for row in rows if (row.wrong_dish or "").strip()}
    confirmed = confirmation_times(session, removing, menu) if removing else None
    return build_corrections(rows, menu, confirmed)


def corrections_by_ref(session: Session, refs: Iterable[str]) -> dict[str, SceneCorrection]:
    """`load_corrections` keyed by the scene id as written in a timeline. Refs that are not
    UUIDs are ignored."""
    ids: dict[uuid.UUID, str] = {}
    for ref in refs:
        try:
            ids[uuid.UUID(str(ref))] = str(ref)
        except ValueError:
            continue
    return {ids[scene_id]: fix for scene_id, fix in load_corrections(session, ids).items()}


def removed_by_scene(session: Session, refs: Iterable[str]) -> dict[str, frozenset[str]]:
    """Scene id as written in a timeline -> every dish name (and alias) removed from it, for
    `ClaimChecker(removed=...)`. Refs that are not UUIDs are ignored."""
    return {
        ref: frozenset(fix.removed_terms)
        for ref, fix in corrections_by_ref(session, refs).items()
        if fix.removed_terms
    }
