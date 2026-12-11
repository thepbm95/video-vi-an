"""The render gate checks panel scenes like clip scenes, a dish in a panel label against its own
scene, says (mildly) when a label cannot be drawn, and when an end card cannot be drawn."""

import uuid
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy.orm import Session, sessionmaker
from tests.helpers.brand import seed_snapshot
from tests.helpers.planning import dish_claims
from tests.helpers.render_seed import Library, seed_library
from tests.helpers.scenes import make_factory, make_settings
from tests.helpers.timelines import make_effect_draft

from vian_studio.brand.evidence import EvidenceResolver
from vian_studio.brand.restaurant import Branch, RestaurantInfo, save_restaurant_info
from vian_studio.config import Settings
from vian_studio.models import Scene
from vian_studio.planning.claims import menu_terms
from vian_studio.planning.schemas import SceneBounds, TimelineDraft
from vian_studio.rendering.subtitles import ApproxMeasure, TextLayouter
from vian_studio.rendering.validator import TimelineValidator, ValidationReport

DISH = "Cá kho tộ"


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return make_settings(tmp_path)


@pytest.fixture
def factory(settings: Settings) -> sessionmaker[Session]:
    return make_factory(settings)


@pytest.fixture
def library(settings: Settings, factory: sessionmaker[Session]) -> Library:
    return seed_library(
        settings, factory, scenes=9, transcripts={0: "cá kho tộ nóng hổi", 7: "cá kho tộ ô dưới"}
    )


@pytest.fixture
def validator(settings: Settings, factory: sessionmaker[Session]) -> TimelineValidator:
    seed_snapshot(factory, [(DISH, [])])
    return TimelineValidator(
        settings, factory, EvidenceResolver(settings, factory), TextLayouter(ApproxMeasure())
    )


def errors(report: ValidationReport) -> dict[str, set[str | None]]:
    found: dict[str, set[str | None]] = {}
    for issue in report.errors:
        found.setdefault(issue.code, set()).add(issue.path)
    return found


def split(
    library: Library, scene: str | None = None, label: str | None = None, **extra: Any
) -> TimelineDraft:
    """Story draft over the first 7 scenes; clip 2 (5 s) is split2 with `scene` below."""
    panel_scene = scene or library.scene_ids[7]

    def edit(raw: dict[str, Any]) -> None:
        clip = raw["timeline"]["tracks"]["video"][2]
        start = (library.bounds | extra.get("bounds", {}))[panel_scene].start_ms
        length = clip["source_out_ms"] - clip["source_in_ms"]
        panel: dict[str, Any] = {
            "scene_id": panel_scene,
            "source_in_ms": start,
            "source_out_ms": start + length,
        }
        if label is not None:
            panel["label"] = label
        clip.update(layout="split2", panels=[panel])
        if "claims" in extra:
            raw["timeline"]["claims"] = extra["claims"]
        if "end_card" in extra:
            raw["timeline"]["end_card"] = extra["end_card"]

    return make_effect_draft(
        library.bounds | extra.get("bounds", {}), edit, menu_terms=menu_terms([(DISH, [])])
    )


def test_a_clean_split_passes(validator: TimelineValidator, library: Library) -> None:
    report = validator.validate(split(library))
    assert report.ok, report.summary()


def test_a_blocked_panel_scene_is_refused_at_its_path(
    validator: TimelineValidator, library: Library, factory: sessionmaker[Session]
) -> None:
    with factory() as session:
        scene = session.get(Scene, uuid.UUID(library.scene_ids[7]))
        assert scene is not None
        scene.quality_scores = {**(scene.quality_scores or {}), "blocked": True}
        session.commit()
    assert errors(validator.validate(split(library)))["scene_blocked"] == {
        "tracks.video[2].panels[0]"
    }


def test_a_missing_panel_scene_is_refused(validator: TimelineValidator, library: Library) -> None:
    ghost = str(uuid.uuid4())
    draft = split(library, ghost, bounds={ghost: SceneBounds(10_000, 16_000, "source-x")})
    assert errors(validator.validate(draft))["missing_scene"] == {"tracks.video[2].panels[0]"}


def test_a_dish_in_a_panel_label_needs_that_panel_s_own_evidence(
    validator: TimelineValidator, library: Library
) -> None:
    panel_scene = library.scene_ids[7]
    draft = split(library, label=DISH, claims=dish_claims([(panel_scene, DISH)]))
    assert validator.validate(draft).ok
    # the same claim moved to clip 0 (whose text also says the dish): the label is now unproven
    moved = draft.model_copy(deep=True)
    claim = moved.timeline.claims[0]
    moved.timeline.claims[0] = claim.model_copy(
        update={"evidence": [claim.evidence[0].model_copy(update={"ref": library.scene_ids[0]})]}
    )
    assert "undeclared_dish" in errors(validator.validate(moved))


def test_a_label_that_cannot_be_drawn_is_a_mild_warning_not_an_error(
    validator: TimelineValidator, library: Library
) -> None:
    draft = split(library, label="Ngon" * 10)  # one 40-char word: wider than the safe zone
    report = validator.validate(draft)
    assert report.ok, report.summary()
    dropped = [issue for issue in report.warnings if issue.code == "panel_label_dropped"]
    assert [issue.path for issue in dropped] == ["tracks.video[2].panels[0].label"]


def test_an_end_card_without_saved_info_is_only_a_warning(
    validator: TimelineValidator, library: Library, factory: sessionmaker[Session]
) -> None:
    draft = split(library, end_card=True)
    report = validator.validate(draft)
    assert report.ok and "end_card_skipped" in {issue.code for issue in report.warnings}
    with factory() as session:
        save_restaurant_info(
            session,
            RestaurantInfo(
                display_name="Vị An", branches=[Branch(name="Cơ sở 1", address="1 Phố Huế")]
            ),
        )
        session.commit()
    assert "end_card_skipped" not in {i.code for i in validator.validate(draft).warnings}
