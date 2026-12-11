"""Which dishes a scene may NAME: decided by the check a dish_name claim gets, told to Claude per
scene (`verified_dishes`), and what the repair prompt says for a format that needs dish names."""

from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError
from sqlalchemy.orm import Session, sessionmaker
from tests.helpers.brand import seed_snapshot
from tests.helpers.planning import concept
from tests.helpers.scenes import make_factory, make_settings

from vian_studio.brand.evidence import EvidenceDecision, EvidenceResolver
from vian_studio.config import Settings
from vian_studio.planning.claims import (
    ClaimChecker,
    MenuNames,
    find_dish_mentions,
    verified_dishes,
)
from vian_studio.planning.formats import FORMATS
from vian_studio.planning.prompts import (
    MenuEntry,
    ShortlistScene,
    TimelineRequest,
    format_rules_text,
    read_data_block,
    render_repair_prompt,
    render_timeline_prompt,
)
from vian_studio.planning.schemas import Claim, ConceptDraft, PlanningContext, validate_output
from vian_studio.planning.service import unverified_dish_problems

MENU = [
    ("Cá kho tộ", ["cá kho làng Vũ Đại"]),
    ("Thịt kho tàu", []),
    ("Canh chua cá lóc", []),
    ("Cơm", []),
]
NAMES = MenuNames(MENU)


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return make_settings(tmp_path)


@pytest.fixture
def factory(settings: Settings) -> sessionmaker[Session]:
    return make_factory(settings)


@pytest.fixture
def resolver(settings: Settings, factory: sessionmaker[Session]) -> EvidenceResolver:
    seed_snapshot(factory, MENU)
    return EvidenceResolver(settings, factory)


# ---- the measure: exactly what a dish_name claim would get ----------------------------------


def test_only_exactly_named_dishes_are_verified(resolver: EvidenceResolver) -> None:
    assert verified_dishes(resolver, "Cá kho tộ nóng hổi", NAMES) == {"Cá kho tộ"}
    both = verified_dishes(resolver, "Thịt kho tàu và Cá kho tộ", NAMES)
    assert both == {"Cá kho tộ", "Thịt kho tàu"}
    assert verified_dishes(resolver, "cá kho làng Vũ Đại", NAMES) == {"Cá kho tộ"}  # alias
    assert verified_dishes(resolver, "món ngon", NAMES) == frozenset()


def test_a_dish_found_only_loosely_is_not_verified(resolver: EvidenceResolver) -> None:
    # No diacritics: the loose matcher finds the dish, the claim check calls it provisional.
    assert verified_dishes(resolver, "ca kho to", NAMES) == frozenset()
    checker = ClaimChecker(resolver, {})
    assert checker.check_dish("Cá kho tộ", []).status.value == "unknown"


def test_a_generic_phrase_is_not_a_dish(resolver: EvidenceResolver) -> None:
    # "mâm cơm" is a set meal, not the dish "Cơm" (owner decision, claims.py)
    assert verified_dishes(resolver, "mâm cơm gia đình", NAMES) == frozenset()
    assert verified_dishes(resolver, "Cơm nóng", NAMES) == {"Cơm"}


def test_a_dish_staff_reported_wrong_is_not_verified(resolver: EvidenceResolver) -> None:
    text = "Thịt kho tàu và Cá kho tộ"
    # `removed_terms` of a Báo sai: the reported name together with the menu aliases of the dish
    removed = ("Cá kho tộ", "cá kho làng Vũ Đại")
    assert verified_dishes(resolver, text, NAMES, removed=removed) == {"Thịt kho tàu"}
    assert verified_dishes(resolver, text, NAMES, removed=("Thịt kho tàu",)) == {"Cá kho tộ"}


# ---- the pre-check: a necessary condition, so no verdict changes -----------------------------

PRECHECK_MENU = [
    *MENU,
    ("Bún chả", []),
    ("Bún", []),
    ("Canh cua mồng tơi", []),
    ("Gà nướng", ["Gà mật"]),
    ("Gà mật", []),  # a label shared with another dish: "Gà mật" can resolve to either item
    ("Mâm cơm Tràng An", []),
]
PRECHECK_NAMES = MenuNames(PRECHECK_MENU)
CASES: list[tuple[str, tuple[str, ...]]] = [
    ("Cá kho tộ nóng hổi", ()),  # exact
    ("CÁ KHO TỘ!! giá 89k", ()),  # case and punctuation
    ("cá kho làng Vũ Đại", ()),  # alias
    ("ca kho to", ()),  # no diacritics: a look-alike
    ("ca kho top", ()),  # near spelling
    ("Canh cua nóng", ()),  # a partial name
    ("canh cua mong tơi", ()),  # look-alike of a long name
    ("mâm cơm gia đình", ()),  # generic phrase
    ("mâm cơm gia đình và cơm nóng", ()),
    ("Thưởng thức Mâm cơm Tràng An", ()),
    ("ăn kèm bún và một tô bún nóng", ()),
    ("Bún chả Hà Nội", ()),
    ("Gà mật nướng", ()),  # a label two dishes share
    ("Gà nướng", ()),
    ("Thịt kho tàu và Cá kho tộ", ("Cá kho tộ", "cá kho làng Vũ Đại")),  # Báo sai removal
    ("Thịt kho tàu và Cá kho tộ", ("Thịt kho tàu",)),
    ("Thịt​ kho  tàu", ()),  # invisible character, odd spaces
    ("món ngon", ()),
    ("", ()),
]


def plain_path(resolver: EvidenceResolver, text: str, removed: tuple[str, ...]) -> frozenset[str]:
    """What the pre-check must not change: every loosely found name sent to the claim check."""
    checker = ClaimChecker(resolver, {"s": text}, {"s": removed})
    return frozenset(
        name
        for name in find_dish_mentions(text, PRECHECK_NAMES.terms)
        if checker.check_dish(name, ["s"]).status.value == "verified"
    )


@pytest.fixture
def precheck_resolver(settings: Settings, factory: sessionmaker[Session]) -> EvidenceResolver:
    seed_snapshot(factory, PRECHECK_MENU)
    return EvidenceResolver(settings, factory)


@pytest.mark.parametrize(("text", "removed"), CASES)
def test_the_precheck_never_changes_a_verdict(
    precheck_resolver: EvidenceResolver, text: str, removed: tuple[str, ...]
) -> None:
    expected = plain_path(precheck_resolver, text, removed)
    assert verified_dishes(precheck_resolver, text, PRECHECK_NAMES, removed) == expected


def test_the_sample_really_holds_verified_and_unverified_names(
    precheck_resolver: EvidenceResolver,
) -> None:
    results = [plain_path(precheck_resolver, text, removed) for text, removed in CASES]
    assert any(results) and sum(1 for r in results if not r) >= 5


class CountingResolver:
    def __init__(self, inner: EvidenceResolver) -> None:
        self.inner, self.calls = inner, 0

    def resolve_dish_name(self, clip_text: str | None, proposed_name: str) -> EvidenceDecision:
        self.calls += 1
        return self.inner.resolve_dish_name(clip_text, proposed_name)


def test_look_alike_mentions_never_reach_the_resolver(precheck_resolver: EvidenceResolver) -> None:
    counting = CountingResolver(precheck_resolver)
    for text in ("ca kho to", "ca kho top", "Canh cua nóng", "canh cua mong tơi", "thit kho tau"):
        assert verified_dishes(counting, text, PRECHECK_NAMES) == frozenset()  # type: ignore[arg-type]
    assert counting.calls == 0
    assert verified_dishes(counting, "Thịt kho tàu thơm", PRECHECK_NAMES) == {"Thịt kho tàu"}  # type: ignore[arg-type]
    assert counting.calls == 1


def test_an_alias_in_the_clip_lets_the_name_through_to_the_resolver(
    precheck_resolver: EvidenceResolver,
) -> None:
    counting = CountingResolver(precheck_resolver)
    # the dish is "Cá kho tộ", the clip only says its alias: the exact run is the alias's
    assert verified_dishes(counting, "cá kho làng Vũ Đại", PRECHECK_NAMES) == {"Cá kho tộ"}  # type: ignore[arg-type]
    assert counting.calls == 1


# ---- the prompt: which scene carries which verified name ------------------------------------


def scene(scene_id: str, *dishes: str) -> ShortlistScene:
    return ShortlistScene(scene_id, "v1", 0, 5000, 0.5, verified_dishes=dishes)


def request(*scenes: ShortlistScene, video_format: str | None = None) -> TimelineRequest:
    return TimelineRequest(
        concept_id="c-1",
        concept=ConceptDraft.model_validate(concept("food_craving")),
        shortlist=scenes,
        voiceover_allowed=False,
        video_format=video_format,
    )


def test_verified_dishes_reach_the_prompt_only_for_scenes_that_have_them() -> None:
    assert scene("s1", "Cá kho tộ").to_prompt()["verified_dishes"] == ["Cá kho tộ"]
    assert "verified_dishes" not in scene("s2").to_prompt()  # empty: the field is left out


def test_the_menu_block_names_only_the_dishes_the_shortlist_verified() -> None:
    """The prompt shows the menu's dishes that some shortlist scene names (with aliases); the
    full menu stays in the request, where the code-side checks read it."""
    menu = (
        MenuEntry("m1", "Cá kho tộ", ("cá kho làng Vũ Đại",)),
        MenuEntry("m2", "Thịt kho tàu", ()),
        MenuEntry("m3", "Canh chua cá lóc", ()),
        MenuEntry("m4", "Cơm", ()),
    )
    req = TimelineRequest(
        concept_id="c-1",
        concept=ConceptDraft.model_validate(concept("food_craving")),
        shortlist=(scene("s1", "Cá kho tộ"), scene("s2", "Canh chua cá lóc")),
        voiceover_allowed=False,
        menu=menu,
    )
    evidence = read_data_block(render_timeline_prompt(req), "evidence")
    assert [item["name"] for item in evidence["menu_items"]] == ["Cá kho tộ", "Canh chua cá lóc"]
    assert evidence["menu_items"][0]["aliases"] == ["cá kho làng Vũ Đại"]
    assert len(req.menu) == 4  # the request keeps the full menu for the code-side checks


def test_the_menu_block_is_left_out_when_no_shortlist_scene_names_a_dish() -> None:
    menu = (MenuEntry("m1", "Cá kho tộ", ()), MenuEntry("m2", "Cơm", ()))
    req = TimelineRequest(
        concept_id="c-1",
        concept=ConceptDraft.model_validate(concept("food_craving")),
        shortlist=(scene("s1"), scene("s2")),
        voiceover_allowed=False,
        menu=menu,
    )
    evidence = read_data_block(render_timeline_prompt(req), "evidence")
    assert "menu_items" not in evidence
    assert evidence["brand_facts"] == []


def test_the_rule_comes_with_the_field_and_other_prompts_stay_as_they_were() -> None:
    plain = render_timeline_prompt(request(scene("s1"), scene("s2")))
    assert "verified_dishes" not in plain
    with_dish = render_timeline_prompt(request(scene("s1", "Cá kho tộ"), scene("s2")))
    assert "verified_dishes của CHÍNH cảnh" in with_dish
    # only that one sentence and the field are new: the rest of the prompt is identical
    assert with_dish.count("verified_dishes") == 3


def test_top3_tells_the_planner_that_each_item_takes_its_name_from_verified_dishes() -> None:
    text = format_rules_text(FORMATS["top3"])
    assert "verified_dishes" in text and "human_review" in text
    assert "đặt human_review" not in text
    assert "verified_dishes" not in format_rules_text(FORMATS["story"])


# ---- the repair prompt ----------------------------------------------------------------------


def test_the_repair_prompt_keeps_the_old_advice_for_formats_without_dish_items() -> None:
    prompt = render_repair_prompt("gốc", "{}", ["e"])
    assert "hãy bỏ nó hoặc đặt human_review=true" in prompt
    assert render_repair_prompt("gốc", "{}", ["e"], min_dishes=0) == prompt


def test_every_repair_prompt_says_which_scene_ids_a_beat_may_list() -> None:
    """P6-fix: a model that listed a panel or an unused shortlist scene in a beat is told the rule
    (the timeline prompt itself is at its budget, so the rule is said here)."""
    for kwargs in ({}, {"min_dishes": 3}, {"compact": True}):
        prompt = render_repair_prompt("gốc", "{}", ["e"], **kwargs)
        assert "scene_ids" in prompt and "tracks.video" in prompt
        assert "không panel" in prompt and "shortlist chưa dùng" in prompt


def test_the_repair_prompt_for_top3_never_sends_the_planner_into_the_dead_end() -> None:
    prompt = render_repair_prompt("gốc", "{}", ["e"], min_dishes=3)
    assert "đặt human_review" not in prompt and "hãy bỏ nó" not in prompt
    assert "verified_dishes" in prompt and "3 món" in prompt
    assert "gốc" in prompt and "e" in prompt


# ---- the errors Claude is told ---------------------------------------------------------------


def top3_context(resolver: EvidenceResolver, video_format: str | None) -> PlanningContext:
    return PlanningContext(
        pillar="food_craving",
        scenes={},
        evidence_refs=frozenset({"scene_text:s1"}),
        dish_checker=ClaimChecker(resolver, {"s1": "Cá kho tộ"}),
        video_format=video_format,
    )


def claim(name: str) -> dict[str, Any]:
    return {
        "text": f"Món {name}",
        "kind": "dish_name",
        "dish_name": name,
        "evidence": [{"kind": "scene_text", "ref": "s1"}],
        "human_review": False,
    }


def test_an_unverified_dish_error_points_top3_at_verified_dishes(
    resolver: EvidenceResolver,
) -> None:
    with pytest.raises(ValidationError) as other:
        validate_output(Claim, claim("Thịt kho tàu"), top3_context(resolver, "story"))
    assert "omit the dish name or set human_review" in str(other.value)
    with pytest.raises(ValidationError) as top3:
        validate_output(Claim, claim("Thịt kho tàu"), top3_context(resolver, "top3"))
    message = str(top3.value)
    assert "verified_dishes" in message and "omit the dish name" not in message


def test_the_soft_check_hint_follows_the_format(resolver: EvidenceResolver) -> None:
    class Timeline:
        claims = [Claim.model_validate({**claim("Thịt kho tàu"), "human_review": True})]

    checker = ClaimChecker(resolver, {"s1": "Cá kho tộ"})
    [plain] = unverified_dish_problems(Timeline(), checker)  # type: ignore[arg-type]
    assert "remove or replace the dish name" in plain
    [top3] = unverified_dish_problems(Timeline(), checker, names_required=True)  # type: ignore[arg-type]
    assert "verified_dishes" in top3 and "remove or replace" not in top3
