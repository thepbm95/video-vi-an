import uuid
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError
from sqlalchemy.orm import Session, sessionmaker
from tests.helpers.brand import seed_snapshot
from tests.helpers.planning import build_draft, make_bounds
from tests.helpers.scenes import make_factory, make_settings

from vian_studio.brand.evidence import EvidenceResolver
from vian_studio.config import Settings
from vian_studio.domain.enums import EvidenceStatus
from vian_studio.planning.claims import ClaimChecker, find_dish_mentions, menu_terms
from vian_studio.planning.schemas import Claim, PlanningContext, TimelineDraft, validate_output

MENU = [
    ("Cá kho tộ", ["cá kho làng Vũ Đại"]),
    ("Thịt kho tàu", []),
    ("Canh chua cá lóc", []),
]
SCENE_TEXT = {
    "scene-2": "Cá kho tộ nóng hổi",
    "scene-3": "Thịt kho tàu",
    "scene-4": "ca kho to",
    "scene-5": "món ngon",
    "scene-8": "Cá kho tộ nóng hổi",  # shortlisted, but not a clip of the drafts
}
SCENES = make_bounds(8, length_ms=30000)


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return make_settings(tmp_path)


@pytest.fixture
def factory(settings: Settings) -> sessionmaker[Session]:
    return make_factory(settings)


@pytest.fixture
def menu_ids(factory: sessionmaker[Session]) -> dict[str, uuid.UUID]:
    return seed_snapshot(factory, MENU)[1]


@pytest.fixture
def checker(
    settings: Settings, factory: sessionmaker[Session], menu_ids: dict[str, uuid.UUID]
) -> ClaimChecker:
    return ClaimChecker(EvidenceResolver(settings, factory), SCENE_TEXT)


@pytest.fixture
def context(checker: ClaimChecker, menu_ids: dict[str, uuid.UUID]) -> PlanningContext:
    refs = {f"scene_text:{scene}" for scene in SCENE_TEXT}
    refs |= {f"menu_item:{item}" for item in menu_ids.values()}
    return PlanningContext(
        pillar="food_craving",
        concept_id="concept-1",
        scenes=SCENES,
        evidence_refs=frozenset(refs),
        dish_checker=checker,
        menu_terms=menu_terms(MENU),
    )


def dish_claim(
    name: str, *scenes: str, human_review: bool = False, menu_item: uuid.UUID | None = None
) -> dict[str, Any]:
    evidence = [{"kind": "scene_text", "ref": scene} for scene in scenes]
    if menu_item is not None:
        evidence.append({"kind": "menu_item", "ref": str(menu_item)})
    return {
        "text": f"Món {name}",
        "kind": "dish_name",
        "dish_name": name,
        "evidence": evidence,
        "human_review": human_review,
    }


def draft(claims: list[dict[str, Any]], **kwargs: Any) -> dict[str, Any]:
    return build_draft("food_craving", SCENES, claims=claims, **kwargs)


def test_verified_dish_claim_passes_with_canonical_name(
    context: PlanningContext, checker: ClaimChecker, menu_ids: dict[str, uuid.UUID]
) -> None:
    claim = dish_claim("Cá kho tộ", "scene-2", menu_item=menu_ids["Cá kho tộ"])
    result = validate_output(TimelineDraft, draft([claim], hook="Cá kho tộ nóng hổi"), context)
    [verdict] = checker.report(result.timeline.claims)
    assert verdict.status is EvidenceStatus.VERIFIED
    assert verdict.canonical_name == "Cá kho tộ"
    assert verdict.needs_review is False
    assert verdict.to_json()["menu_item_id"] == str(menu_ids["Cá kho tộ"])


@pytest.mark.parametrize(
    ("status", "name", "scene"),
    [
        ("provisional", "Cá kho tộ", "scene-4"),
        ("conflict", "Cá kho tộ", "scene-3"),
        ("unknown", "Bún chả", "scene-5"),
    ],
)
def test_unverified_dish_name_is_rejected(
    context: PlanningContext, checker: ClaimChecker, status: str, name: str, scene: str
) -> None:
    claim = dish_claim(name, scene)
    assert checker(Claim.model_validate(claim)).status == status
    with pytest.raises(ValidationError) as excinfo:
        validate_output(TimelineDraft, draft([claim]), context)
    message = str(excinfo.value)
    assert f"'{name}'" in message and status in message
    assert "omit the dish name or set human_review" in message


@pytest.mark.parametrize(
    ("name", "scene"),
    [("Cá kho tộ", "scene-4"), ("Cá kho tộ", "scene-3"), ("Bún chả", "scene-5")],
)
def test_unverified_dish_name_flagged_for_human_review_is_kept_for_review(
    context: PlanningContext, checker: ClaimChecker, name: str, scene: str
) -> None:
    result = validate_output(
        TimelineDraft, draft([dish_claim(name, scene, human_review=True)]), context
    )
    [verdict] = checker.report(result.timeline.claims)
    assert verdict.needs_review is True
    assert verdict.status is not EvidenceStatus.VERIFIED


def test_conflict_in_any_cited_scene_wins_over_a_verified_one(checker: ClaimChecker) -> None:
    claim = Claim.model_validate(dish_claim("Cá kho tộ", "scene-2", "scene-3"))
    assert checker(claim).status is EvidenceStatus.CONFLICT


def test_dish_claim_must_cite_clip_text(
    context: PlanningContext, menu_ids: dict[str, uuid.UUID]
) -> None:
    claim = dish_claim("Cá kho tộ", menu_item=menu_ids["Cá kho tộ"])
    with pytest.raises(ValidationError, match="clip text"):
        validate_output(TimelineDraft, draft([claim]), context)


def test_dish_claim_needs_a_dish_name() -> None:
    claim = dish_claim("Cá kho tộ", "scene-2")
    claim["dish_name"] = None
    with pytest.raises(ValidationError, match="dish_name"):
        Claim.model_validate(claim)


@pytest.mark.parametrize("field", ["hook", "caption"])
def test_dish_name_on_screen_without_claim_is_rejected(
    context: PlanningContext, field: str
) -> None:
    text = "ca kho to nóng hổi mời bạn"
    with pytest.raises(ValidationError, match="'Cá kho tộ'.*without a dish_name claim"):
        validate_output(TimelineDraft, draft([], **{field: text}), context)


def test_dish_name_in_voiceover_without_claim_is_rejected(context: PlanningContext) -> None:
    voiceover = {
        "enabled": True,
        "script": "Thịt kho tàu đây rồi.",
        "voice_profile_id": None,
        "start_ms": 0,
        "max_duration_ms": 6000,
    }
    with pytest.raises(ValidationError, match="'Thịt kho tàu'"):
        validate_output(TimelineDraft, draft([], voiceover=voiceover), context)


def test_generic_descriptions_need_no_claim(context: PlanningContext) -> None:
    validate_output(TimelineDraft, draft([], hook="Món kho nóng hổi cho mâm cơm"), context)


def test_find_dish_mentions_matches_whole_names_only() -> None:
    terms = menu_terms(MENU)
    assert find_dish_mentions("Cá kho nóng", terms) == set()
    assert find_dish_mentions("CÁ KHO TỘ!!", terms) == {"Cá kho tộ"}
    assert find_dish_mentions("cá kho làng vũ đại", terms) == {"Cá kho tộ"}
    assert find_dish_mentions("thit kho tau va canh chua ca loc", terms) == {
        "Thịt kho tàu",
        "Canh chua cá lóc",
    }


def test_dish_claim_must_cite_a_scene_used_as_a_clip(context: PlanningContext) -> None:
    claim = dish_claim("Cá kho tộ", "scene-8")
    with pytest.raises(ValidationError, match="not a clip of the timeline"):
        validate_output(TimelineDraft, draft([claim], hook="Cá kho tộ nóng hổi"), context)


def test_single_token_menu_names_need_the_exact_diacritics() -> None:
    terms = menu_terms([("Gà", []), ("Cơm", []), ("Cá kho tộ", [])])
    assert find_dish_mentions("Gà rán giòn", terms) == {"Gà"}
    assert find_dish_mentions("gả con về nhà chồng", terms) == set()  # "gả" is not "gà"
    assert find_dish_mentions("ga ran", terms) == set()  # unmarked single word: not a dish
    assert find_dish_mentions("CƠM nóng", terms) == {"Cơm"}
    # multi-token names keep the fold match ("ca kho to" is caught)
    assert find_dish_mentions("ca kho to", terms) == {"Cá kho tộ"}


def test_a_set_meal_is_not_the_single_word_dish_com() -> None:
    terms = menu_terms([("Cơm", []), ("Mâm cơm Tràng An", []), ("Cá kho tộ", [])])
    assert find_dish_mentions("Cơm nóng cho bữa tối", terms) == {"Cơm"}
    assert find_dish_mentions("Món kho nóng hổi cho mâm cơm", terms) == set()
    assert find_dish_mentions("MÂM CƠM đầy đủ", terms) == set()
    assert find_dish_mentions("mâm cơm đầy đủ và cơm nóng", terms) == {"Cơm"}  # a second, real one
    # a full set-meal name still matches itself, and does not drag the dish "Cơm" along
    assert find_dish_mentions("Thưởng thức Mâm cơm Tràng An", terms) == {"Mâm cơm Tràng An"}


def test_bun_as_a_side_is_not_the_dish_bun() -> None:
    terms = menu_terms([("Bún", []), ("Bún chả", [])])
    for text in (
        "Chả cá lăng ăn kèm bún",
        "Gắp chả cá rồi cuốn bún với thì là",
        "Chấm mắm tôm, ăn với bún",
        "ĂN KÈM BÚN thật đã",
    ):
        assert find_dish_mentions(text, terms) == set(), text
    # the dish itself, and a second real mention next to a side, still count
    assert find_dish_mentions("Bún nóng cho bữa tối", terms) == {"Bún"}
    assert find_dish_mentions("ăn kèm bún và một tô bún nóng", terms) == {"Bún"}
    # a full dish name that starts with the side word still matches itself
    assert find_dish_mentions("ăn kèm bún chả", terms) == {"Bún chả"}


def test_only_the_exact_adjacent_side_phrases_make_bun_generic() -> None:
    terms = menu_terms([("Bún", [])])
    for text in ("ăn kèm, bún nóng", "kèm bún nóng", "cuốn, bún", "với cả bún", "ăn bún"):
        assert find_dish_mentions(text, terms) == {"Bún"}, text


def test_only_the_exact_adjacent_words_mam_com_make_com_generic() -> None:
    terms = menu_terms([("Cơm", []), ("Bún", [])])
    for text in ("mắm cơm nóng", "mầm cơm nóng", "Cái mâm, cơm nóng", "mam cơm nóng"):
        assert find_dish_mentions(text, terms) == {"Cơm"}, text
    assert find_dish_mentions("mắm bún chả", terms) == {"Bún"}
    assert find_dish_mentions("Mâm   Cơm nóng", terms) == set()  # still adjacent words


def test_a_dish_staff_reported_wrong_for_a_scene_is_never_its_evidence(
    settings: Settings, factory: sessionmaker[Session], menu_ids: dict[str, uuid.UUID]
) -> None:
    resolver = EvidenceResolver(settings, factory)
    plain = ClaimChecker(resolver, SCENE_TEXT)
    corrected = ClaimChecker(resolver, SCENE_TEXT, removed={"scene-2": ["Cá kho tộ"]})
    verified = EvidenceStatus.VERIFIED
    assert plain.check_dish("Cá kho tộ", ["scene-2"]).status is verified
    assert corrected.check_dish("Cá kho tộ", ["scene-2"]).status is not verified
    # Named by its alias it is still the removed dish.
    assert corrected.check_dish("cá kho làng Vũ Đại", ["scene-2"]).status is not verified
    # Another cited scene that still shows the dish keeps it verified.
    assert corrected.check_dish("Cá kho tộ", ["scene-2", "scene-8"]).status is verified
    # Other dishes and scenes are untouched.
    assert corrected.check_dish("Thịt kho tàu", ["scene-3"]).status is verified
