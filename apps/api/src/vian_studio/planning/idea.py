"""A user-typed idea after the model has completed it (phase B, I1): the dish checks.

The model is told to keep a dish the owner typed but the verified menu lacks in
`unverified_dishes` and to leave it out of `needs_dish` and of the text on screen. It is not
trusted to do so: `settle_idea` redoes the check against the verified menu and writes down what it
had to change, in words staff can read (`code: text` like the other warnings; the web shows the
code in plain words). Nothing here invents a dish: a name is only ever dropped, never added.
"""

from collections.abc import Sequence

from vian_studio.intelligence.text import dish_key, tokens
from vian_studio.planning.claims import find_dish_mentions, menu_terms
from vian_studio.planning.prompts import MenuEntry
from vian_studio.planning.schemas import REVIEW_REASON_CHARS, IdeaDraft

NAME_CHARS = 60  # how much of a dish name a warning quotes
REVIEW_REASON = "Ý tưởng có món chưa xác minh trong thực đơn: hỏi lại chủ ở bước kiểm kho cảnh."
assert len(REVIEW_REASON) <= REVIEW_REASON_CHARS


def _key(label: str) -> str:
    """Match form of a dish name, as `claims.menu_terms` keys it: one word keeps its diacritics
    ("Gà" is not "gả"), several words are compared folded ("ca kho to" is "Cá kho tộ")."""
    words = tokens(label)
    return words[0] if len(words) == 1 else dish_key(label)


def verified_names(menu: Sequence[MenuEntry]) -> dict[str, str]:
    """Match form -> the name the menu spells, for every verified dish and its aliases."""
    found: dict[str, str] = {}
    for entry in menu:
        for label in (entry.name, *entry.aliases):
            key = _key(label)
            if key:
                found.setdefault(key, entry.name)
    return found


def unverified_names(draft: IdeaDraft, verified: dict[str, str]) -> list[str]:
    """The dishes the idea names that the verified menu lacks: the model's own list and the dish
    of every shot, once each, in order. A dish the menu does have is never listed."""
    names: list[str] = []
    seen: set[str] = set()
    asked = (shot.needs_dish for shot in draft.shots if shot.needs_dish)
    for name in (*draft.unverified_dishes, *asked):
        key = _key(name)
        if key and key not in verified and key not in seen:
            seen.add(key)
            names.append(name)
    return names


def _in_hook(draft: IdeaDraft, names: Sequence[str]) -> list[str]:
    """The unverified dishes the hook (text on screen) names."""
    if not names:
        return []
    found = find_dish_mentions(draft.concept.hook, menu_terms((name, []) for name in names))
    return [name for name in names if name in found]


def idea_dish_problems(draft: IdeaDraft, menu: Sequence[MenuEntry]) -> list[str]:
    """Repair advice when the hook names a dish the verified menu lacks (empty when clean)."""
    names = unverified_names(draft, verified_names(menu))
    return [
        f"concept.hook names the dish '{name}' which is not on the verified menu; the hook is text "
        "on screen: say it in general words and keep the dish only in unverified_dishes"
        for name in _in_hook(draft, names)
    ]


def settle_idea(draft: IdeaDraft, menu: Sequence[MenuEntry]) -> IdeaDraft:
    """The idea as it is kept: `unverified_dishes` is what the verified menu really lacks, a shot
    asks only for a verified dish (spelt as the menu spells it), and every change is a warning.
    An idea with a warning is marked for staff to look at."""
    verified = verified_names(menu)
    unverified = unverified_names(draft, verified)
    warnings = [
        f"dish_unverified: Món “{name[:NAME_CHARS]}” chưa có trong thực đơn đã xác minh. Ý tưởng "
        "vẫn giữ món này, nhưng chưa đưa tên món vào chữ trên hình và sẽ hỏi lại chủ ở bước kiểm "
        "kho cảnh."
        for name in unverified
    ]
    shots = []
    for index, shot in enumerate(draft.shots):
        if shot.needs_dish is None:
            shots.append(shot)
        elif (canonical := verified.get(_key(shot.needs_dish))) is not None:
            shots.append(shot.model_copy(update={"needs_dish": canonical}))
        else:
            shots.append(shot.model_copy(update={"needs_dish": None}))
            warnings.append(
                f"needs_dish_cleared: Cảnh {index + 1} cần món “{shot.needs_dish[:NAME_CHARS]}” "
                "nhưng món này chưa xác minh nên không bắt buộc đúng món ở cảnh này."
            )
    warnings += [
        f"hook_dish_unverified: Câu mở đầu có tên món “{name[:NAME_CHARS]}” chưa xác minh. "
        "Sửa câu mở đầu trước khi dùng."
        for name in _in_hook(draft, unverified)
    ]
    concept = draft.concept
    if warnings:
        concept = concept.model_copy(
            update={
                "human_review": True,
                "human_review_reason": concept.human_review_reason or REVIEW_REASON,
            }
        )
    return draft.model_copy(
        update={
            "concept": concept,
            "shots": shots,
            "unverified_dishes": unverified,
            "warnings": warnings,
        }
    )
