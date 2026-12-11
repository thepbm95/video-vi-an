"""Deterministic dish-name grounding against the approved menu snapshot (Spec §8.2, §15.4).

`EvidenceResolver.resolve_dish_name(clip_text, proposed_name)` is pure string logic over the
single `approved` snapshot's `verified` menu items. It never calls an AI model: source
conflicts are surfaced as `conflict`, never adjudicated here. Anything other than `verified`
must go to human review (`EvidenceDecision.needs_human_review`).

Matching levels (strongest first), computed per menu term (canonical name or alias):
- EXACT   token sequences equal after NFC, whitespace/punctuation and case normalization,
          diacritics kept ("Cá kho tộ" == "  CÁ KHO TỘ!! ").
- FOLD    equal only after folding diacritics ("ca kho to" ~ "Cá kho tộ").
- NEAR    clip phrase within `evidence_max_edit_distance` edits of the term on the folded form
          (terms of 6+ letters only), e.g. an OCR slip "ca kho top".
- PARTIAL clip contains a contiguous run of 2+ tokens of a longer (3+ token) term, not all of it.
Clip phrases are looked for as contiguous token runs inside the clip text, so extra words
("Cá kho tộ 89k") are fine. A mention fully inside a longer EXACT/FOLD mention is dropped
("Cá kho" inside "Cá kho tộ").

Decision (P = menu items the proposed name equals; C = menu items mentioned in the clip):
- no single approved snapshot (none, or more than one)            -> unknown
- P matches the menu (EXACT, alias included):
    C has the same item at EXACT                                  -> verified
    C has another item at EXACT/FOLD (and not P's at EXACT)       -> conflict
    C has P's item only at FOLD/NEAR/PARTIAL                      -> provisional
    clip empty or names no menu dish                              -> unknown (menu-only)
- P matches only at FOLD ("ca kho to"): same table, but never verified (provisional at best)
- P not on the menu:
    P is a fragment/extension of a dish named in the clip         -> provisional
    clip text contains P (clip-only, not on menu)                 -> provisional
    clip names a menu dish                                        -> conflict
    otherwise                                                     -> unknown
An approved alias counts as EXACT for both sides and the canonical name is returned. Diacritic
folding and near matches are deliberately never `verified`: dropped marks change dishes
("tộ"/"tô") and near-similar dishes must not be merged without human approval. Without clip
text a dish is never verified, not even through an alias: the clip is what grounds the name.
"""

import re
import uuid
from dataclasses import dataclass
from enum import IntEnum
from typing import Literal

from sqlalchemy.orm import Session, sessionmaker

from vian_studio.config import Settings
from vian_studio.domain.enums import EvidenceStatus
from vian_studio.intelligence.text import fold_diacritics, normalize_text
from vian_studio.repositories import BrandSnapshotRepository, MenuItemRepository

_WORD = re.compile(r"\w+")
_MIN_FUZZY_LETTERS = 6
_MIN_PARTIAL_TOKENS = 2


class MatchLevel(IntEnum):
    PARTIAL = 1
    NEAR = 2
    FOLD = 3
    EXACT = 4


_STRONG = (MatchLevel.EXACT, MatchLevel.FOLD)


@dataclass(frozen=True)
class EvidenceRef:
    """One piece of evidence: a snapshot, a menu item, or a span of the clip text."""

    kind: Literal["snapshot", "menu_item", "clip_text"]
    id: str
    text: str | None = None
    span: tuple[int, int] | None = None


@dataclass(frozen=True)
class EvidenceDecision:
    status: EvidenceStatus
    # Standard menu name to use when one menu dish was matched (alias -> canonical), else None.
    canonical_name: str | None
    menu_item_id: uuid.UUID | None
    snapshot_id: uuid.UUID | None
    evidence: tuple[EvidenceRef, ...]
    reasons: tuple[str, ...]  # human-readable
    codes: tuple[str, ...]  # machine-readable, stable

    @property
    def needs_human_review(self) -> bool:
        return self.status is not EvidenceStatus.VERIFIED


@dataclass(frozen=True)
class _Term:
    item_id: uuid.UUID
    canonical: str
    is_alias: bool
    exact: tuple[str, ...]
    folded: tuple[str, ...]


@dataclass(frozen=True)
class _Menu:
    snapshot_id: uuid.UUID
    terms: tuple[_Term, ...]
    names: dict[uuid.UUID, str]


@dataclass(frozen=True)
class _Mention:
    item_id: uuid.UUID
    level: MatchLevel
    start: int  # token index
    end: int  # exclusive
    is_alias: bool


def _mention_order(mention: _Mention) -> tuple[int, int, int]:
    return (-mention.level, mention.start, mention.end)


@dataclass(frozen=True)
class _Text:
    """A normalized string split into word tokens (exact and diacritic-folded forms)."""

    text: str
    exact: tuple[str, ...]
    folded: tuple[str, ...]
    spans: tuple[tuple[int, int], ...]  # character span of each token in `text`

    @classmethod
    def of(cls, raw: str | None) -> "_Text":
        text = normalize_text(raw or "")
        matches = list(_WORD.finditer(text))
        return cls(
            text,
            tuple(m.group().casefold() for m in matches),
            tuple(fold_diacritics(m.group()) for m in matches),
            tuple((m.start(), m.end()) for m in matches),
        )

    def ref(self, start: int, end: int) -> EvidenceRef:
        first, last = self.spans[start][0], self.spans[end - 1][1]
        return EvidenceRef(
            "clip_text", f"clip_text:{first}-{last}", self.text[first:last], (first, last)
        )


def edit_distance(a: str, b: str) -> int:
    """Levenshtein distance."""
    if a == b:
        return 0
    previous = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        current = [i]
        for j, cb in enumerate(b, 1):
            current.append(min(previous[j] + 1, current[j - 1] + 1, previous[j - 1] + (ca != cb)))
        previous = current
    return previous[-1]


def _runs(tokens: tuple[str, ...], low: int, high: int) -> set[tuple[str, ...]]:
    return {
        tokens[i : i + size] for size in range(low, high + 1) for i in range(len(tokens) - size + 1)
    }


class _Builder:
    """Builds decisions that always carry snapshot, menu-item and clip-span evidence."""

    def __init__(self, menu: _Menu, clip: _Text) -> None:
        self.menu = menu
        self.clip = clip

    def __call__(
        self,
        status: EvidenceStatus,
        codes: list[str],
        reasons: list[str],
        *,
        item: uuid.UUID | None = None,
        items: list[uuid.UUID] | None = None,
        spans: list[tuple[int, int]] | None = None,
    ) -> EvidenceDecision:
        refs = [EvidenceRef("snapshot", str(self.menu.snapshot_id))]
        refs += [EvidenceRef("menu_item", str(i), self.menu.names[i]) for i in items or []]
        refs += [self.clip.ref(start, end) for start, end in spans or []]
        return EvidenceDecision(
            status=status,
            canonical_name=self.menu.names[item] if item else None,
            menu_item_id=item,
            snapshot_id=self.menu.snapshot_id,
            evidence=tuple(refs),
            reasons=tuple(reasons),
            codes=tuple(codes),
        )


def _quoted(menu: _Menu, items: list[uuid.UUID]) -> str:
    return ", ".join(f"'{menu.names[i]}'" for i in items)


def _no_menu(code: str, reason: str) -> EvidenceDecision:
    return EvidenceDecision(EvidenceStatus.UNKNOWN, None, None, None, (), (reason,), (code,))


class EvidenceResolver:
    def __init__(self, settings: Settings, factory: sessionmaker[Session]) -> None:
        self._settings = settings
        self._factory = factory

    # ------------------------------------------------------------------ public API
    def resolve_dish_name(self, clip_text: str | None, proposed_name: str) -> EvidenceDecision:
        proposed = _Text.of(proposed_name)
        if not proposed.exact:
            return _no_menu("blank_proposed_name", "The proposed dish name is empty.")
        menu = self._load_menu()
        if isinstance(menu, EvidenceDecision):
            return menu
        clip = _Text.of(clip_text)
        best = {item: group[0] for item, group in self._mentions(menu, clip).items()}
        build = _Builder(menu, clip)
        wanted = self._proposed_items(menu, proposed)
        if wanted:
            return self._on_menu(menu, wanted, best, build)
        return self._off_menu(menu, clip, proposed, best, build)

    # ------------------------------------------------------------------ menu loading
    def _load_menu(self) -> _Menu | EvidenceDecision:
        with self._factory() as session:
            approved = BrandSnapshotRepository(session).list_approved()
            if not approved:
                return _no_menu(
                    "no_active_snapshot",
                    "No approved menu snapshot is active, so no dish name can be grounded.",
                )
            if len(approved) > 1:
                return _no_menu(
                    "ambiguous_active_snapshot",
                    f"{len(approved)} approved menu snapshots exist; refusing to pick one.",
                )
            snapshot_id = approved[0].id
            terms: list[_Term] = []
            names: dict[uuid.UUID, str] = {}
            for item in MenuItemRepository(session).list_for_snapshot(snapshot_id):
                if item.status is not EvidenceStatus.VERIFIED:
                    continue
                names[item.id] = item.canonical_name
                labels = [(item.canonical_name, False)]
                labels += [(alias, True) for alias in item.aliases if isinstance(alias, str)]
                for label, is_alias in labels:
                    text = _Text.of(label)
                    if text.exact:
                        terms.append(
                            _Term(item.id, item.canonical_name, is_alias, text.exact, text.folded)
                        )
        terms.sort(key=lambda t: (t.canonical, t.is_alias, t.exact))
        return _Menu(snapshot_id, tuple(terms), names)

    # ------------------------------------------------------------------ matching
    def _fuzzy(self, folded: tuple[str, ...]) -> bool:
        enabled = self._settings.evidence_max_edit_distance > 0
        return enabled and sum(len(token) for token in folded) >= _MIN_FUZZY_LETTERS

    def _mentions(self, menu: _Menu, clip: _Text) -> dict[uuid.UUID, list[_Mention]]:
        """Menu items mentioned in the clip, strongest mention first per item."""
        found: dict[tuple[uuid.UUID, int, int], _Mention] = {}
        max_edits = self._settings.evidence_max_edit_distance
        for term in menu.terms:
            size = len(term.exact)
            fuzzy = self._fuzzy(term.folded)
            joined = " ".join(term.folded)
            for start in range(len(clip.exact) - size + 1):
                end = start + size
                if clip.exact[start:end] == term.exact:
                    level = MatchLevel.EXACT
                elif clip.folded[start:end] == term.folded:
                    level = MatchLevel.FOLD
                elif fuzzy and edit_distance(" ".join(clip.folded[start:end]), joined) <= max_edits:
                    level = MatchLevel.NEAR
                else:
                    continue
                self._keep(found, _Mention(term.item_id, level, start, end, term.is_alias))
            if size <= _MIN_PARTIAL_TOKENS:
                continue
            fragments = _runs(term.folded, _MIN_PARTIAL_TOKENS, size - 1)
            for run in range(size - 1, _MIN_PARTIAL_TOKENS - 1, -1):
                for start in range(len(clip.folded) - run + 1):
                    if clip.folded[start : start + run] in fragments:
                        partial = _Mention(
                            term.item_id, MatchLevel.PARTIAL, start, start + run, term.is_alias
                        )
                        self._keep(found, partial)
        grouped: dict[uuid.UUID, list[_Mention]] = {}
        for mention in sorted(self._drop_contained(list(found.values())), key=_mention_order):
            grouped.setdefault(mention.item_id, []).append(mention)
        return grouped

    @staticmethod
    def _keep(found: dict[tuple[uuid.UUID, int, int], _Mention], mention: _Mention) -> None:
        key = (mention.item_id, mention.start, mention.end)
        current = found.get(key)
        if current is None or mention.level > current.level:
            found[key] = mention

    @staticmethod
    def _drop_contained(mentions: list[_Mention]) -> list[_Mention]:
        """Remove mentions lying inside a longer EXACT/FOLD mention ("Cá kho" in "Cá kho tộ")."""
        strong = [m for m in mentions if m.level in _STRONG]
        return [
            m
            for m in mentions
            if not any(
                o.end - o.start > m.end - m.start and o.start <= m.start and m.end <= o.end
                for o in strong
            )
        ]

    @staticmethod
    def _proposed_items(menu: _Menu, proposed: _Text) -> dict[uuid.UUID, _Mention]:
        """Menu items the proposed name equals (EXACT, alias included) or equals once folded."""
        matched: dict[uuid.UUID, _Mention] = {}
        for term in menu.terms:
            if proposed.exact == term.exact:
                level = MatchLevel.EXACT
            elif proposed.folded == term.folded:
                level = MatchLevel.FOLD
            else:
                continue
            current = matched.get(term.item_id)
            if current is None or level > current.level:
                matched[term.item_id] = _Mention(
                    term.item_id, level, 0, len(term.exact), term.is_alias
                )
        if any(m.level is MatchLevel.EXACT for m in matched.values()):
            # An exact name outranks folded look-alikes ("ớt" vs "ót" are different dishes).
            matched = {i: m for i, m in matched.items() if m.level is MatchLevel.EXACT}
        return matched

    # ------------------------------------------------------------------ decisions
    def _on_menu(
        self,
        menu: _Menu,
        wanted: dict[uuid.UUID, _Mention],
        best: dict[uuid.UUID, _Mention],
        build: _Builder,
    ) -> EvidenceDecision:
        """The proposed name is a menu dish (or a diacritic-folded form of one)."""
        ordered = sorted(wanted, key=lambda i: menu.names[i])
        others = sorted(
            (i for i, m in best.items() if i not in wanted and m.level in _STRONG),
            key=lambda i: menu.names[i],
        )
        note = ["other_dishes_in_clip"] if others else []
        verified = [
            i
            for i in ordered
            if wanted[i].level is MatchLevel.EXACT
            and i in best
            and best[i].level is MatchLevel.EXACT
        ]
        if len(verified) == 1:
            item = verified[0]
            alias = wanted[item].is_alias or best[item].is_alias
            how = "through an approved alias, " if alias else ""
            reasons = [
                f"The clip text names '{menu.names[item]}' {how}matching the approved menu exactly."
            ]
            if others:
                reasons.append(f"The clip also names other menu dishes: {_quoted(menu, others)}.")
            return build(
                EvidenceStatus.VERIFIED,
                ["clip_menu_alias" if alias else "clip_menu_exact", *note],
                reasons,
                item=item,
                items=[item],
                spans=[(best[item].start, best[item].end)],
            )
        if len(verified) > 1:
            return build(
                EvidenceStatus.PROVISIONAL,
                ["ambiguous_menu_match"],
                [f"The name matches several menu dishes ({_quoted(menu, verified)}); pick one."],
                items=verified,
                spans=[(best[i].start, best[i].end) for i in verified],
            )
        if others:
            return build(
                EvidenceStatus.CONFLICT,
                ["clip_menu_conflict"],
                [
                    f"The clip text names {_quoted(menu, others)} but the proposed name matches "
                    f"{_quoted(menu, ordered)}. The sources disagree; a person must decide."
                ],
                items=[*ordered, *others],
                spans=[(best[i].start, best[i].end) for i in others],
            )
        in_clip = [i for i in ordered if i in best]
        if in_clip:
            item = max(in_clip, key=lambda i: (best[i].level, wanted[i].level))
            code, why = _WEAK_REASONS[best[item].level]
            return build(
                EvidenceStatus.PROVISIONAL,
                [code, *note],
                [f"{why}; review before using '{menu.names[item]}'."],
                item=item,
                items=[item],
                spans=[(best[item].start, best[item].end)],
            )
        return build(
            EvidenceStatus.UNKNOWN,
            ["menu_only"],
            [
                "The dish is on the approved menu but the clip text does not show its name, "
                "so the name cannot be assigned; use a generic description or review it."
            ],
            item=ordered[0] if len(ordered) == 1 else None,
            items=ordered,
        )

    def _off_menu(
        self,
        menu: _Menu,
        clip: _Text,
        proposed: _Text,
        best: dict[uuid.UUID, _Mention],
        build: _Builder,
    ) -> EvidenceDecision:
        """The proposed name is not a menu dish."""
        strong = {i: m for i, m in best.items() if m.level in _STRONG}
        named = sorted(strong, key=lambda i: menu.names[i])
        for item in named:
            relation = self._relation(menu, item, proposed)
            if relation is not None:
                kind = "a fragment" if relation == "partial" else "an extension"
                return build(
                    EvidenceStatus.PROVISIONAL,
                    [f"proposed_{relation}"],
                    [
                        f"The proposed name is only {kind} of '{menu.names[item]}', "
                        "which the clip names; review it."
                    ],
                    item=item,
                    items=[item],
                    spans=[(strong[item].start, strong[item].end)],
                )
        inside = [(m.start, m.end) for m in strong.values()]
        found = self._proposed_in_clip(clip, proposed, inside)
        if found is not None:
            return build(
                EvidenceStatus.PROVISIONAL,
                ["clip_only", *(["other_dishes_in_clip"] if named else [])],
                [
                    "The dish name appears in the clip text but not on the approved menu; "
                    "provisional until a person confirms it."
                ],
                spans=[found],
            )
        if named:
            return build(
                EvidenceStatus.CONFLICT,
                ["clip_menu_conflict"],
                [
                    f"The clip text names {_quoted(menu, named)} but the proposed name is not on "
                    "the approved menu. The sources disagree; a person must decide."
                ],
                items=named,
                spans=[(strong[i].start, strong[i].end) for i in named],
            )
        return build(
            EvidenceStatus.UNKNOWN,
            ["not_on_menu_not_in_clip"],
            ["The proposed name is neither on the approved menu nor in the clip text."],
        )

    @staticmethod
    def _relation(
        menu: _Menu, item: uuid.UUID, proposed: _Text
    ) -> Literal["partial", "extended"] | None:
        """Is the proposed name a 2+ token fragment of, or an extension of, a name of `item`?"""
        size = len(proposed.folded)
        for term in (t for t in menu.terms if t.item_id == item):
            length = len(term.folded)
            if _MIN_PARTIAL_TOKENS <= size < length:
                if proposed.folded in _runs(term.folded, size, size):
                    return "partial"
            if length < size and term.folded in _runs(proposed.folded, length, length):
                return "extended"
        return None

    def _proposed_in_clip(
        self, clip: _Text, proposed: _Text, inside: list[tuple[int, int]]
    ) -> tuple[int, int] | None:
        """Token span of the proposed name in the clip, ignoring pieces of named menu dishes."""
        size = len(proposed.exact)
        max_edits = self._settings.evidence_max_edit_distance
        fuzzy = self._fuzzy(proposed.folded)
        joined = " ".join(proposed.folded)
        for start in range(len(clip.exact) - size + 1):
            end = start + size
            window = clip.folded[start:end]
            same = clip.exact[start:end] == proposed.exact or window == proposed.folded
            near = fuzzy and edit_distance(" ".join(window), joined) <= max_edits
            if (same or near) and not any(a <= start and end <= b for a, b in inside):
                return (start, end)
        return None


_WEAK_REASONS: dict[MatchLevel, tuple[str, str]] = {
    MatchLevel.EXACT: (
        "proposed_folded",
        "The proposed name matches the menu only after ignoring diacritics",
    ),
    MatchLevel.FOLD: (
        "clip_menu_folded",
        "The clip text matches the menu only after ignoring diacritics",
    ),
    MatchLevel.NEAR: (
        "clip_menu_near",
        "The clip text is close to, but not the same as, the menu name",
    ),
    MatchLevel.PARTIAL: ("clip_menu_partial", "The clip text contains only part of the menu name"),
}
