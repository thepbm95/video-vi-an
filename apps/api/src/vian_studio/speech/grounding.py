"""Dish-name grounding for voice-over text (Spec §8.2, §15.4).

The voice-over may only speak a dish name that the approved menu and the clip text of the
video both back (`EvidenceResolver` says `verified`), spelled exactly as on the menu: a TTS
engine reads "ca kho to" as different words than "cá kho tộ". Two sources of names are checked:

- dishes of the single approved snapshot found in the text (every item, whatever its status,
  so a `provisional` dish is caught and blocked rather than ignored);
- dishes the plan declared (`dish_names`) that appear in the text, even if the menu does not
  know them (an unknown dish is exactly what must be blocked).

With no approved snapshot (or one without dishes) nothing on a menu can be recognised, so
`unverified` fails closed with `BrandMenuMissingError`: no voice-over without an approved menu.
"""

from dataclasses import dataclass

from sqlalchemy.orm import Session, sessionmaker

from vian_studio.domain.enums import EvidenceStatus
from vian_studio.intelligence.text import fold_diacritics, tokens
from vian_studio.planning.claims import DishResolver, mask_generic_phrases
from vian_studio.repositories import BrandSnapshotRepository
from vian_studio.speech.protocols import BrandMenuMissingError

Tokens = tuple[str, ...]


@dataclass(frozen=True)
class DishMention:
    """A menu dish found in a text."""

    canonical: str
    spoken: Tokens  # the tokens as written in the text (casefolded, diacritics kept)
    exact_spelling: bool  # every occurrence uses a menu spelling, diacritics included


@dataclass(frozen=True)
class _Menu:
    # folded label tokens -> canonical names (several when labels differ only by diacritics)
    folded: dict[Tokens, tuple[str, ...]]
    # canonical name -> accepted exact spellings (casefolded tokens, diacritics kept)
    exact: dict[str, frozenset[Tokens]]


def _folded(text: str) -> Tokens:
    return tuple(fold_diacritics(token) for token in tokens(text))


def _contains(words: Tokens, wanted: Tokens) -> bool:
    size = len(wanted)
    return any(words[i : i + size] == wanted for i in range(len(words) - size + 1))


class DishGuard:
    def __init__(self, resolver: DishResolver, factory: sessionmaker[Session]) -> None:
        self._resolver = resolver
        self._factory = factory

    # ------------------------------------------------------------------ menu
    def _menu(self) -> _Menu:
        with self._factory() as session:
            items = BrandSnapshotRepository(session).approved_menu_items()
            labelled = [
                (item.canonical_name, [a for a in item.aliases if isinstance(a, str)])
                for item in items
            ]
        folded: dict[Tokens, list[str]] = {}
        exact: dict[str, set[Tokens]] = {}
        for canonical, aliases in labelled:
            for label in (canonical, *aliases):
                key = _folded(label)
                if key:
                    names = folded.setdefault(key, [])
                    if canonical not in names:
                        names.append(canonical)
                    exact.setdefault(canonical, set()).add(tuple(tokens(label)))
        return _Menu(
            {key: tuple(names) for key, names in folded.items()},
            {name: frozenset(forms) for name, forms in exact.items()},
        )

    # ------------------------------------------------------------------ mentions
    def mentions(self, text: str) -> list[DishMention]:
        """Menu dishes whose full name (or alias) is in `text`, one entry per dish."""
        menu = self._menu()
        spoken = tuple(tokens(text))
        folded = _folded(text)
        masked = mask_generic_phrases(text)  # single words ignore "mâm cơm"
        spoken_single, folded_single = tuple(tokens(masked)), _folded(masked)
        found: dict[str, DishMention] = {}
        labelled = [(key, canonical) for key, names in menu.folded.items() for canonical in names]
        for key, canonical in sorted(labelled, key=lambda kv: (-len(kv[0]), kv[0], kv[1])):
            size = len(key)
            words, heard = (folded_single, spoken_single) if size == 1 else (folded, spoken)
            for start in range(len(words) - size + 1):
                if words[start : start + size] != key:
                    continue
                run = heard[start : start + size]
                exact = run in menu.exact.get(canonical, frozenset())
                if size == 1 and not exact:
                    continue  # one word needs its diacritics: "gả con" is not the dish "Gà"
                previous = found.get(canonical)
                if previous is None:
                    found[canonical] = DishMention(canonical, run, exact)
                elif previous.exact_spelling and not exact:
                    found[canonical] = DishMention(canonical, run, False)
        return list(found.values())

    # ------------------------------------------------------------------ verification
    def unverified(
        self, text: str, dish_names: tuple[str, ...], clip_texts: tuple[str, ...]
    ) -> tuple[str, ...]:
        """Dish names in `text` that are not verified by the menu and the clip text."""
        if not self._menu().folded:
            raise BrandMenuMissingError()
        blocked: list[str] = []

        def block(name: str) -> None:
            if name not in blocked:
                blocked.append(name)

        for mention in self.mentions(text):
            if not mention.exact_spelling or not self._verified(mention.canonical, clip_texts):
                block(mention.canonical)
        words = _folded(text)
        single_words = _folded(mask_generic_phrases(text))
        for declared in dish_names:
            wanted = _folded(declared)
            haystack = single_words if len(wanted) == 1 else words
            if wanted and _contains(haystack, wanted) and not self._verified(declared, clip_texts):
                block(declared)
        return tuple(blocked)

    def _verified(self, name: str, clip_texts: tuple[str, ...]) -> bool:
        """Every clip is resolved on its own (joining clips could forge a name across a cut)."""
        decisions = [self._resolver.resolve_dish_name(text, name) for text in clip_texts]
        if not decisions:
            decisions = [self._resolver.resolve_dish_name(None, name)]
        if any(d.status is EvidenceStatus.CONFLICT for d in decisions):
            return False
        return any(d.status is EvidenceStatus.VERIFIED for d in decisions)
