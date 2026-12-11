"""Grounding of Claude's claims and dish names (Spec §3.3, §15.3, §15.4).

Claude never decides whether a dish name is true. Every `dish_name` claim is re-resolved here
with the deterministic `EvidenceResolver` against the clip text (transcript + OCR) of the scenes
the claim cites; only `verified` names may be used as-is. Anything else must be omitted or
flagged `human_review` by the planner (enforced in `schemas.Claim`).

Per claim, each cited scene is resolved on its own (joining clips could forge a name across a
boundary), then combined: any `conflict` wins (the sources disagree), else any `verified`,
else any `provisional`, else `unknown`. A dish staff reported a cited scene is NOT (Báo sai,
`removed`) is resolved as if that scene had no text.

`find_dish_mentions` catches menu names written into the hook, overlays, caption or
voice-over without a claim: whole-name matches on diacritic-folded tokens (canonical names and
approved aliases), so "ca kho to" is caught as "Cá kho tộ" while "cá kho" alone is not. A
single-word name is matched with its diacritics ("gả con" is not "Gà") and not when it is the
tail of a generic phrase ("mâm cơm", a set meal, is not the dish "Cơm"; the full name of a set
meal on the menu still matches itself).
"""

import re
import unicodedata
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any, Protocol

from vian_studio.brand.evidence import EvidenceDecision
from vian_studio.domain.enums import EvidenceStatus
from vian_studio.intelligence.text import dish_key, fold_diacritics, normalize_text, tokens

if TYPE_CHECKING:
    from vian_studio.planning.schemas import Claim

_PRECEDENCE = (
    EvidenceStatus.CONFLICT,
    EvidenceStatus.VERIFIED,
    EvidenceStatus.PROVISIONAL,
    EvidenceStatus.UNKNOWN,
)


class DishResolver(Protocol):
    def resolve_dish_name(self, clip_text: str | None, proposed_name: str) -> EvidenceDecision: ...


def scene_clip_text(transcript: str | None, ocr: Sequence[Any] | None) -> str:
    """The text a scene shows or says: transcript plus OCR spans, one per line."""
    parts = [transcript or ""]
    parts.extend(str(span.get("text", "")) for span in ocr or [] if isinstance(span, dict))
    return "\n".join(part for part in parts if part.strip())


def _folded_tokens(text: str) -> tuple[str, ...]:
    return tuple(fold_diacritics(token) for token in tokens(text))


# "mâm cơm" is a set meal (rice with many dishes), not the dish "Cơm". Only the exact words with
# their diacritics, adjacent (no punctuation between), count: "mắm cơm" or "mầm cơm" stay a
# mention, because wrongly hiding a dish mention is the unsafe direction.
#
# "ăn kèm bún", "cuốn bún", "với bún": the noodles served on the side of a dish, not the menu dish
# "Bún" (owner decision 2026-11-05). Same rule: only these exact adjacent words, with diacritics.
_GENERIC_PHRASES = re.compile(
    r"(?<!\w)(?:mâm\s+cơm|ăn\s+kèm\s+bún|cuốn\s+bún|với\s+bún)(?!\w)", re.IGNORECASE
)


def mask_generic_phrases(text: str) -> str:
    """`text` with the generic phrases blanked out, for matching SINGLE-word dishes only (a
    multi-word set-meal name such as "Mâm cơm Tràng An" is matched on the unmasked text)."""
    return _GENERIC_PHRASES.sub(" ", unicodedata.normalize("NFC", text))


def menu_terms(items: Iterable[tuple[str, Sequence[str]]]) -> dict[str, str]:
    """Term -> canonical name, for canonical names and approved aliases.

    A multi-word name is keyed on its diacritic-folded words. A single-word name is keyed on
    its exact casefolded word: folded, "Gà" would also match "gả" (marry off) and "Cơm" would
    match "cớm", so one word must be written with its diacritics to count as the dish."""
    terms: dict[str, str] = {}
    for canonical, aliases in items:
        for label in (canonical, *aliases):
            words = tuple(tokens(label))
            key = words[0] if len(words) == 1 else " ".join(_folded_tokens(label))
            if key:
                terms.setdefault(key, canonical)
    return terms


def find_dish_mentions(text: str, terms: Mapping[str, str]) -> set[str]:
    """Canonical names of menu dishes whose full name (or alias) appears in `text`."""
    folded = _folded_tokens(text)
    exact = tuple(tokens(mask_generic_phrases(text)))
    found: set[str] = set()
    for term, canonical in terms.items():
        wanted = tuple(term.split())
        size = len(wanted)
        words = exact if size == 1 else folded  # single words need their diacritics
        if any(words[i : i + size] == wanted for i in range(len(words) - size + 1)):
            found.add(canonical)
    return found


_WORD = re.compile(r"\w+")


def _exact_run(text: str) -> tuple[str, ...]:
    """Word tokens the way `EvidenceResolver` reads them (`_Text.of(...).exact`): NFC and
    whitespace normalised, case-folded, diacritics kept. An EXACT clip mention is equality of
    such runs, so this must stay the same function of the text."""
    return tuple(match.group().casefold() for match in _WORD.finditer(normalize_text(text)))


class MenuNames:
    """The approved menu as the dish checks need it: the loose-scan `terms` and, per dish, the
    exact word runs the resolver could take as an EXACT mention of it.

    `exact_runs(name)` is every label (canonical name and aliases) of every menu item that has
    `name` as one of its own labels: the items a proposal of `name` can resolve to
    (`EvidenceResolver._proposed_items`, EXACT). `name` can only be `verified` if the clip holds
    one of these runs (`_on_menu` needs the item's best mention to be EXACT)."""

    def __init__(self, items: Iterable[tuple[str, Sequence[str]]]) -> None:
        entries = [(canonical, tuple(aliases)) for canonical, aliases in items]
        self.terms = menu_terms(entries)
        self._labels = [
            frozenset(run for label in (canonical, *aliases) if (run := _exact_run(label)))
            for canonical, aliases in entries
        ]
        self._cache: dict[str, frozenset[tuple[str, ...]]] = {}

    def exact_runs(self, name: str) -> frozenset[tuple[str, ...]]:
        if name not in self._cache:
            wanted = _exact_run(name)
            runs: set[tuple[str, ...]] = set()
            for labels in self._labels:
                if wanted in labels:
                    runs |= labels
            self._cache[name] = frozenset(runs)
        return self._cache[name]


def _holds_run(words: tuple[str, ...], runs: Iterable[tuple[str, ...]]) -> bool:
    return any(
        words[i : i + len(run)] == run for run in runs for i in range(len(words) - len(run) + 1)
    )


def verified_dishes(
    resolver: DishResolver,
    clip_text: str,
    names: MenuNames,
    removed: Iterable[str] = (),
    *,
    owner: Collection[str] | None = None,
    skip: Collection[str] = (),
) -> frozenset[str]:
    """Menu dishes a scene with this clip text may NAME: the dishes `find_dish_mentions` finds in
    it that the very check a `dish_name` claim gets (`ClaimChecker`, so `removed` dishes staff
    reported wrong count as no evidence) calls `verified`. The one measure of "this scene can
    name dish X": the planner counts dishes with it and shows them to Claude per scene.

    A name that is only a look-alike (no diacritics, a near spelling, part of a longer name)
    is found by the loose scan but is not `verified`, so it is not returned (and costs no
    resolver call). A generic phrase
    ("mâm cơm") is not a dish mention (see the module doc) and is not returned either.

    The check is the costly part (the resolver weighs the clip against the whole menu per name),
    so a caller that only needs the union over many scenes passes the dishes it already has as
    `skip`: those are not checked again and not returned.

    `owner` is the owner's confirmed dishes for this scene (current canonical menu names, see
    `intelligence.dish_labels`), given only when a decision is in force; it is the COMPLETE
    answer: the clip text and `removed` are not looked at and the result is `owner` (minus
    `skip`) with no resolver call. Every returned name is `verified` by
    `ClaimChecker(owner=...)`, the same set. `None` (no decision) keeps the text rule."""
    if owner is not None:
        return frozenset(name for name in owner if name not in skip)
    named = {name for name in find_dish_mentions(clip_text, names.terms) if name not in skip}
    if named:
        # Cheap necessary condition for `verified`: the clip holds the exact word run of the
        # dish (or of an alias / a same-named item). A look-alike never does, so it skips the
        # resolver; every name that passes is still decided by the resolver alone.
        words = _exact_run(clip_text)
        named = {name for name in named if _holds_run(words, names.exact_runs(name))}
    if not named:
        return frozenset()
    scene = "scene"
    checker = ClaimChecker(resolver, {scene: clip_text}, {scene: tuple(removed)})
    return frozenset(
        name
        for name in named
        if checker.check_dish(name, [scene]).status is EvidenceStatus.VERIFIED
    )


@dataclass(frozen=True)
class ClaimVerdict:
    text: str
    kind: str
    dish_name: str | None
    human_review: bool
    status: EvidenceStatus
    canonical_name: str | None
    menu_item_id: str | None
    codes: tuple[str, ...]
    evidence: tuple[dict[str, str], ...]

    @property
    def needs_review(self) -> bool:
        return self.human_review or self.status is not EvidenceStatus.VERIFIED

    def to_json(self) -> dict[str, Any]:
        return {
            "text": self.text,
            "kind": self.kind,
            "dish_name": self.dish_name,
            "human_review": self.human_review,
            "status": self.status.value,
            "canonical_name": self.canonical_name,
            "menu_item_id": self.menu_item_id,
            "codes": list(self.codes),
            "evidence": [dict(item) for item in self.evidence],
            "needs_review": self.needs_review,
        }


class ClaimChecker:
    """Resolves `dish_name` claims against the cited scenes' clip text.

    `scene_texts` maps scene id -> clip text (`scene_clip_text`). Usable as the
    `PlanningContext.dish_checker` callable.

    `owner` maps scene id -> the dishes the owner confirmed for that scene (current canonical
    menu names), for scenes with a decision in force only. For such a scene the owner's set is
    the complete answer: a dish in it is `verified` whatever the clip text says, any other dish
    is not (the clip text and `removed` are not looked at). Scenes not in `owner` use the text."""

    def __init__(
        self,
        resolver: DishResolver,
        scene_texts: Mapping[str, str],
        removed: Mapping[str, Iterable[str]] | None = None,
        owner: Mapping[str, Collection[str]] | None = None,
    ) -> None:
        self._resolver = resolver
        self._scene_texts = dict(scene_texts)
        # Scene id -> dish keys staff reported the scene is NOT: never that scene's evidence.
        self._removed = {
            ref: frozenset(dish_key(name) for name in names)
            for ref, names in (removed or {}).items()
        }
        # Scene id -> the owner's confirmed dishes (a decision in force; empty = "none").
        self._owner = {ref: tuple(sorted(set(names))) for ref, names in (owner or {}).items()}

    def __call__(self, claim: "Claim") -> EvidenceDecision:
        assert claim.dish_name is not None
        cited = [c.ref for c in claim.evidence if c.kind == "scene_text"]
        return self.check_dish(claim.dish_name, cited)

    def check_dish(self, dish_name: str, cited_scene_ids: Sequence[str]) -> EvidenceDecision:
        """Resolve `dish_name` against the clip text of each cited scene (see the module doc)."""
        decisions = [self._decide(ref, dish_name) for ref in cited_scene_ids]
        if not decisions:
            decisions = [self._resolver.resolve_dish_name(None, dish_name)]
        for status in _PRECEDENCE:
            for decision in decisions:
                if decision.status is status:
                    return decision
        return decisions[0]

    def _decide(self, ref: str, dish_name: str) -> EvidenceDecision:
        if ref in self._owner:
            return self._decide_owner(self._owner[ref], dish_name)
        decision = self._resolver.resolve_dish_name(self._scene_texts.get(ref) or None, dish_name)
        removed = self._removed.get(ref)
        canonical = decision.canonical_name
        if removed and (
            dish_key(dish_name) in removed
            or (canonical is not None and dish_key(canonical) in removed)
        ):
            return self._resolver.resolve_dish_name(None, dish_name)
        return decision

    def _decide_owner(self, confirmed: Sequence[str], dish_name: str) -> EvidenceDecision:
        """The owner's set decides. The resolver reads each confirmed name as if it were the
        clip's whole text, so its alias and diacritic rules stay the ones of the text path: only
        an exact name (or approved alias) of a confirmed dish is `verified`."""
        for canonical in confirmed:
            decision = self._resolver.resolve_dish_name(canonical, dish_name)
            if decision.status is EvidenceStatus.VERIFIED:
                return replace(
                    decision,
                    reasons=(f"The owner confirmed that the scene shows '{canonical}'.",),
                    codes=("owner_confirmed",),
                    # snapshot and menu item only: the "clip text" was the confirmed name itself
                    evidence=tuple(ref for ref in decision.evidence if ref.kind != "clip_text"),
                )
        return self._resolver.resolve_dish_name(None, dish_name)

    def report(self, claims: Sequence["Claim"]) -> list[ClaimVerdict]:
        verdicts: list[ClaimVerdict] = []
        for claim in claims:
            evidence = tuple({"kind": c.kind, "ref": c.ref} for c in claim.evidence)
            if claim.kind == "dish_name" and claim.dish_name:
                decision = self(claim)
                verdicts.append(
                    ClaimVerdict(
                        text=claim.text,
                        kind=claim.kind,
                        dish_name=claim.dish_name,
                        human_review=claim.human_review,
                        status=decision.status,
                        canonical_name=decision.canonical_name,
                        menu_item_id=str(decision.menu_item_id) if decision.menu_item_id else None,
                        codes=decision.codes,
                        evidence=evidence,
                    )
                )
            else:
                # Non-dish claims are grounded by citing provided evidence (schema-enforced).
                verdicts.append(
                    ClaimVerdict(
                        text=claim.text,
                        kind=claim.kind,
                        dish_name=None,
                        human_review=claim.human_review,
                        status=EvidenceStatus.VERIFIED,
                        canonical_name=None,
                        menu_item_id=None,
                        codes=("cited_evidence",),
                        evidence=evidence,
                    )
                )
        return verdicts
