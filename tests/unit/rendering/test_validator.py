import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy.orm import Session, sessionmaker
from tests.helpers.brand import seed_snapshot
from tests.helpers.feedback import add_feedback
from tests.helpers.render_seed import Library, seed_library, seed_timeline
from tests.helpers.scenes import add_usage, make_factory, make_settings
from tests.helpers.timelines import make_draft

from vian_studio.brand.evidence import EvidenceResolver
from vian_studio.config import Settings
from vian_studio.domain.enums import (
    BrandSnapshotStatus,
    FeedbackEffect,
    MusicAssetStatus,
    RenderStatus,
    SourceStatus,
)
from vian_studio.models import MusicAsset, RenderJob, Scene, SceneUsage, SourceVideo
from vian_studio.planning.schemas import Annotation, Placement, SceneBounds, TimelineDraft
from vian_studio.rendering.music import is_usable
from vian_studio.rendering.subtitles import ApproxMeasure, TextLayouter
from vian_studio.rendering.validator import TimelineValidator, ValidationReport

DISH = "Cá kho tộ"
CLAIM = {
    "text": "Cá kho tộ",
    "kind": "dish_name",
    "dish_name": DISH,
    "evidence": [],  # filled per test with the scene text citation
    "human_review": False,
}
VOICE = {
    "enabled": True,
    "script": "Cơm nóng, canh ngọt.",
    "voice_profile_id": None,
    "start_ms": 1000,
    "max_duration_ms": 6000,
}


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return make_settings(tmp_path)


@pytest.fixture
def factory(settings: Settings) -> sessionmaker[Session]:
    return make_factory(settings)


@pytest.fixture
def library(settings: Settings, factory: sessionmaker[Session]) -> Library:
    return seed_library(settings, factory, transcripts={0: "cá kho tộ nóng hổi"})


@pytest.fixture
def bare_validator(settings: Settings, factory: sessionmaker[Session]) -> TimelineValidator:
    """A validator over a database with no approved menu."""
    return TimelineValidator(
        settings, factory, EvidenceResolver(settings, factory), TextLayouter(ApproxMeasure())
    )


@pytest.fixture
def validator(
    bare_validator: TimelineValidator, factory: sessionmaker[Session]
) -> TimelineValidator:
    seed_snapshot(factory, [("Món không xuất hiện trong video", [])])  # the guard needs a menu
    return bare_validator


def codes(report: ValidationReport) -> set[str]:
    return {issue.code for issue in report.errors}


def dish_claim(library: Library, *, human_review: bool = False) -> dict[str, object]:
    first = library.scene_ids[0]
    return {
        **CLAIM,
        "evidence": [{"kind": "scene_text", "ref": first}],
        "human_review": human_review,
    }


def test_a_clean_draft_passes_with_no_errors(
    validator: TimelineValidator, library: Library
) -> None:
    report = validator.validate(make_draft(library.bounds))
    assert report.ok and report.errors == ()
    assert report.to_json()["ok"] is True


def test_a_scene_that_is_not_in_the_database_fails(
    validator: TimelineValidator, library: Library
) -> None:
    bounds = dict(library.bounds)
    bounds[str(uuid.uuid4())] = SceneBounds(10_000, 16_000, "source-x")
    draft = make_draft(bounds, scene_ids=[*library.scene_ids[:6], list(bounds)[-1]])
    report = validator.validate(draft)
    assert "missing_scene" in codes(report)
    assert "not-a-uuid" not in " ".join(issue.message for issue in report.errors)


def test_a_scene_id_that_is_not_even_a_uuid_is_just_missing(
    validator: TimelineValidator, library: Library
) -> None:
    bounds = {**library.bounds, "../../etc": SceneBounds(10_000, 16_000, "s")}
    draft = make_draft(bounds, scene_ids=[*library.scene_ids[:6], "../../etc"])
    assert "missing_scene" in codes(validator.validate(draft))


def test_a_source_file_shorter_than_the_scene_fails(
    validator: TimelineValidator, library: Library, factory: sessionmaker[Session]
) -> None:
    draft = make_draft(library.bounds)
    with factory() as session:  # the scene is inside the source row but the file is shorter
        first = session.get(Scene, uuid.UUID(draft.timeline.tracks.video[0].scene_id))
        assert first is not None
        source = session.get(SourceVideo, first.source_video_id)
        assert source is not None
        source.duration_ms = first.start_ms + 500
        session.commit()
    assert "source_bounds" in codes(validator.validate(draft))


def test_blocked_and_superseded_scenes_are_rejected(
    validator: TimelineValidator, library: Library, factory: sessionmaker[Session]
) -> None:
    draft = make_draft(library.bounds)
    first, second = library.scene_ids[:2]
    with factory() as session:
        one = session.get(Scene, uuid.UUID(first))
        two = session.get(Scene, uuid.UUID(second))
        assert one is not None and two is not None
        one.quality_scores = {**(one.quality_scores or {}), "blocked": True}
        two.quality_scores = {**(two.quality_scores or {}), "superseded_by": "media-v2"}
        session.commit()
    report = validator.validate(draft)
    flagged = [i for i in report.errors if i.code == "scene_blocked"]
    assert {i.path for i in flagged} == {"tracks.video[0]", "tracks.video[1]"}


def test_a_source_that_is_blocked_or_missing_on_disk_fails(
    validator: TimelineValidator,
    library: Library,
    factory: sessionmaker[Session],
    settings: Settings,
) -> None:
    draft = make_draft(library.bounds)
    library.files[0].unlink()
    assert "source_unavailable" in codes(validator.validate(draft))
    library.files[0].write_bytes(b"x")
    with factory() as session:
        source = session.get(SourceVideo, library.sources[1])
        assert source is not None
        source.import_status = SourceStatus.BLOCKED
        session.commit()
    assert "source_unavailable" in codes(validator.validate(draft))


NOW = datetime.now(UTC)


def test_a_scene_from_the_previous_approved_export_may_not_be_reused(
    validator: TimelineValidator, library: Library, factory: sessionmaker[Session]
) -> None:
    draft = make_draft(library.bounds)
    add_usage(
        factory,
        uuid.UUID(library.scene_ids[3]),
        NOW - timedelta(days=1),
        status=RenderStatus.APPROVED,
        status_changed_at=NOW - timedelta(days=1),
    )
    assert "repeated_recent_scene" in codes(validator.validate(draft))

    # an approved render of the very same timeline is not "the previous export"
    timeline_id = seed_timeline(factory, draft)
    with factory() as session:
        session.query(SceneUsage).delete()
        render = RenderJob(
            timeline_id=timeline_id,
            status=RenderStatus.APPROVED,
            status_changed_at=NOW,
        )
        session.add(render)
        session.flush()
        session.add(
            SceneUsage(
                scene_id=uuid.UUID(library.scene_ids[3]),
                render_id=render.id,
                used_at=NOW,
                duration_ms=1000,
            )
        )
        session.commit()
    assert validator.validate(draft, timeline_id=timeline_id).ok
    assert "repeated_recent_scene" in codes(validator.validate(draft))  # without the exclusion


def test_owner_can_allow_consecutive_exports_to_share_scenes(
    tmp_path: Path, library: Library, factory: sessionmaker[Session]
) -> None:
    """One dish and a small batch of clips: two exports in a row cannot avoid each other's
    footage. The owner turns the rule off with `allow_consecutive_scene_reuse`."""
    relaxed = make_settings(tmp_path, allow_consecutive_scene_reuse=True)
    seed_snapshot(factory, [("Món không xuất hiện trong video", [])])
    validator = TimelineValidator(
        relaxed, factory, EvidenceResolver(relaxed, factory), TextLayouter(ApproxMeasure())
    )
    add_usage(
        factory,
        uuid.UUID(library.scene_ids[3]),
        NOW - timedelta(days=1),
        status=RenderStatus.APPROVED,
        status_changed_at=NOW - timedelta(days=1),
    )
    assert "repeated_recent_scene" not in codes(validator.validate(make_draft(library.bounds)))


@pytest.mark.parametrize(
    "status",
    [
        RenderStatus.QUEUED,
        RenderStatus.AWAITING_HUMAN_REVIEW,
        RenderStatus.REJECTED,
        RenderStatus.REVISION_REQUESTED,
        RenderStatus.FAILED,
    ],
)
def test_a_render_of_another_draft_that_was_never_approved_does_not_block_reuse(
    validator: TimelineValidator,
    library: Library,
    factory: sessionmaker[Session],
    status: RenderStatus,
) -> None:
    add_usage(factory, uuid.UUID(library.scene_ids[3]), NOW, status=status, status_changed_at=NOW)
    assert "repeated_recent_scene" not in codes(validator.validate(make_draft(library.bounds)))


def test_reuse_follows_draft_a_awaiting_review_then_approved(
    validator: TimelineValidator,
    library: Library,
    factory: sessionmaker[Session],
    settings: Settings,
) -> None:
    """Draft A is rendered (awaiting review): draft B may use the same footage. Once A is
    approved, B is blocked, however old A's export is (no time window: Spec §9.3 only says
    "two consecutive exports")."""
    draft_b = make_draft(library.bounds)
    scene = uuid.UUID(library.scene_ids[3])
    add_usage(factory, scene, NOW, status=RenderStatus.AWAITING_HUMAN_REVIEW)
    assert "repeated_recent_scene" not in codes(validator.validate(draft_b))

    with factory() as session:
        render = session.query(RenderJob).one()
        render.status = RenderStatus.APPROVED
        render.status_changed_at = NOW
        session.commit()
    assert "repeated_recent_scene" in codes(validator.validate(draft_b))

    with factory() as session:
        render = session.query(RenderJob).one()
        render.status_changed_at = NOW - timedelta(days=settings.search_reuse_window_days + 1)
        session.commit()
    assert "repeated_recent_scene" in codes(validator.validate(draft_b))


def test_unverified_dish_claims_block_the_render(
    validator: TimelineValidator,
    library: Library,
    factory: sessionmaker[Session],
    settings: Settings,
) -> None:
    seed_snapshot(factory, [(DISH, [])], replace_approved=True)
    ok = make_draft(library.bounds, claims=[dish_claim(library)])
    assert validator.validate(ok).ok  # verified by the menu AND the clip text

    flagged = make_draft(library.bounds, claims=[dish_claim(library, human_review=True)])
    assert "unverified_dish" in codes(validator.validate(flagged))

    wrong_scene = dish_claim(library)
    wrong_scene["evidence"] = [{"kind": "scene_text", "ref": library.scene_ids[1]}]  # no dish text
    bad = make_draft(library.bounds, claims=[wrong_scene])
    assert "unverified_dish" in codes(validator.validate(bad))


def test_a_dish_that_is_not_on_the_approved_menu_is_unverified(
    validator: TimelineValidator, library: Library, factory: sessionmaker[Session]
) -> None:
    seed_snapshot(
        factory, [("Thịt kho tàu", [])], replace_approved=True
    )  # the dish was dropped from the menu
    draft = make_draft(library.bounds, claims=[dish_claim(library)])
    assert "unverified_dish" in codes(validator.validate(draft))


def test_other_claims_need_review_free_provable_evidence(
    validator: TimelineValidator, library: Library
) -> None:
    fact = {
        "text": "Mở cửa từ 10 giờ",
        "kind": "brand_fact",
        "dish_name": None,
        "evidence": [{"kind": "brand_fact", "ref": "fact-1"}],
        "human_review": False,
    }
    draft = make_draft(
        library.bounds, claims=[fact], evidence_refs=frozenset({"brand_fact:fact-1"})
    )
    assert "unverified_claim" in codes(validator.validate(draft))  # nothing can verify a fact yet


def test_a_dish_named_without_a_claim_fails_against_todays_menu(
    validator: TimelineValidator, library: Library, factory: sessionmaker[Session]
) -> None:
    seed_snapshot(factory, [(DISH, [])], replace_approved=True)
    draft = make_draft(library.bounds, hook="Cá kho tộ ngon nhất hôm nay")
    assert "undeclared_dish" in codes(validator.validate(draft))


def test_no_approved_menu_blocks_the_render(
    bare_validator: TimelineValidator, library: Library, factory: sessionmaker[Session]
) -> None:
    validator = bare_validator
    draft = make_draft(library.bounds, hook="Cá kho tộ ngon nhất hôm nay")
    report = validator.validate(draft)
    assert "brand_menu_missing" in codes(report)
    assert not report.ok
    message = next(i.message for i in report.errors if i.code == "brand_menu_missing")
    assert "vian_studio.brand.import_menu" in message
    assert "brand step" not in message
    seed_snapshot(factory, [(DISH, [])], status=BrandSnapshotStatus.SUPERSEDED)
    assert "brand_menu_missing" in codes(validator.validate(draft))  # superseded is not approved


def test_an_approved_snapshot_without_items_also_blocks_the_render(
    bare_validator: TimelineValidator, library: Library, factory: sessionmaker[Session]
) -> None:
    seed_snapshot(factory, [])
    assert "brand_menu_missing" in codes(bare_validator.validate(make_draft(library.bounds)))


def add_music(
    factory: sessionmaker[Session],
    settings: Settings,
    *,
    status: MusicAssetStatus = MusicAssetStatus.ACTIVE,
    rights: str | None = "licence",
    approved_by: str | None = "reviewer",
    write: bool = True,
) -> str:
    asset_id = uuid.uuid4()
    relative = f"music/{asset_id}/track.mp3"
    if write:
        (settings.data_root / relative).parent.mkdir(parents=True, exist_ok=True)
        (settings.data_root / relative).write_bytes(b"x")
    with factory() as session:
        session.add(
            MusicAsset(
                id=asset_id,
                title="t",
                file_path=relative,
                hash=uuid.uuid4().hex + uuid.uuid4().hex,
                duration_ms=60_000,
                rights_note=rights,
                approved_by=approved_by,
                status=status,
            )
        )
        session.commit()
    return str(asset_id)


def test_music_must_be_an_active_licensed_asset(
    validator: TimelineValidator,
    library: Library,
    factory: sessionmaker[Session],
    settings: Settings,
) -> None:
    good = add_music(factory, settings)
    accepted = make_draft(library.bounds, music_asset_ids=frozenset({good})).model_copy(deep=True)
    accepted.timeline.tracks.audio.music_asset_id = good
    assert validator.validate(accepted).ok

    bad_ids = [
        add_music(factory, settings, status=MusicAssetStatus.PENDING),
        add_music(factory, settings, status=MusicAssetStatus.RETIRED),
        add_music(factory, settings, write=False),  # licensed but the file is gone
        str(uuid.uuid4()),
        "not-a-uuid",
    ]
    for asset_id in bad_ids:
        draft = accepted.model_copy(deep=True)
        draft.timeline.tracks.audio.music_asset_id = asset_id
        report = validator.validate(draft)
        assert {"music_not_approved", "music_unavailable"} & codes(report), asset_id


def test_the_default_music_of_the_settings_is_validated_like_a_planned_one(
    library: Library,
    factory: sessionmaker[Session],
    settings: Settings,
) -> None:
    seed_snapshot(factory, [("Món không xuất hiện trong video", [])])
    good = add_music(factory, settings)
    draft = make_draft(library.bounds)
    assert draft.timeline.tracks.audio.music_asset_id is None

    def validator_with(asset_id: str) -> TimelineValidator:
        config = settings.model_copy(update={"render_music_asset_id": asset_id})
        return TimelineValidator(
            config, factory, EvidenceResolver(config, factory), TextLayouter(ApproxMeasure())
        )

    assert validator_with(good).validate(draft).ok
    assert validator_with("").validate(draft).ok  # a blank default is no default
    assert validator_with("  ").validate(draft).ok
    retired = add_music(factory, settings, status=MusicAssetStatus.RETIRED)
    report = validator_with(retired).validate(draft)
    assert "music_not_approved" in codes(report)
    assert "music_not_approved" in codes(validator_with("not-a-uuid").validate(draft))


@pytest.mark.parametrize(
    ("rights", "approver", "usable"),
    [
        ("licence", "reviewer", True),
        ("  ", "reviewer", False),
        ("licence", "", False),
        (None, None, False),
    ],
)
def test_licence_evidence_decides_whether_music_is_usable(
    rights: str | None, approver: str | None, usable: bool
) -> None:
    asset = MusicAsset(
        title="t",
        file_path="music/x/track.mp3",
        hash="h",
        duration_ms=1,
        rights_note=rights,
        approved_by=approver,
        status=MusicAssetStatus.ACTIVE,
    )
    assert is_usable(asset) is usable  # the validator uses the same rule as the DB check


def test_text_outside_the_safe_zone_fails(validator: TimelineValidator, library: Library) -> None:
    draft = make_draft(library.bounds).model_copy(deep=True)
    draft.timeline.tracks.text[1] = draft.timeline.tracks.text[1].model_copy(
        update={"text": "x" * 100}
    )
    report = validator.validate(draft)
    flagged = [i for i in report.errors if i.code == "text_safe_zone"]
    assert [i.path for i in flagged] == ["tracks.text[1]"]


def test_a_placed_text_is_checked_where_it_is_placed_and_turned(
    validator: TimelineValidator, library: Library
) -> None:
    def flagged(placement: Placement | None) -> list[str]:
        draft = make_draft(library.bounds).model_copy(deep=True)
        draft.timeline.tracks.text[1] = draft.timeline.tracks.text[1].model_copy(
            update={"text": "Cơm ngon", "placement": placement}
        )
        report = validator.validate(draft)
        return [i.path for i in report.errors if i.code == "text_safe_zone"]

    assert flagged(Placement(x=0.5, y=0.5)) == []
    assert flagged(Placement(x=0.5, y=0.95)) == ["tracks.text[1]"]  # in the app's button area
    # the flat block fits 260 px down; turned 30 degrees its box leaves the safe zone
    assert flagged(Placement(x=0.5, y=260 / 1920)) == []
    assert flagged(Placement(x=0.5, y=260 / 1920, rotation=30)) == ["tracks.text[1]"]
    assert flagged(Placement(x=0.5, y=0.5, scale=0.5)) == ["tracks.text[1]"]  # under 48 px


def test_with_text_looks_on_a_look_is_judged_by_its_picture_box(
    settings: Settings, factory: sessionmaker[Session], library: Library
) -> None:
    """A long run of narrow letters: too wide for the plain block (ApproxMeasure), drawn as a
    look it fits. With `render_text_looks` the validator judges the picture's box, as the
    renderer draws it; a look that is not drawn (30 without a number) is still plain text."""
    seed_snapshot(factory, [("Món không xuất hiện trong video", [])])

    def flagged(looks: bool, look: str | None) -> list[str]:
        checker = TimelineValidator(
            settings.model_copy(update={"render_text_looks": looks}),
            factory,
            EvidenceResolver(settings, factory),
            TextLayouter(ApproxMeasure()),
        )
        draft = make_draft(library.bounds).model_copy(deep=True)
        draft.timeline.tracks.text[1] = draft.timeline.tracks.text[1].model_copy(
            update={"text": "lì" * 16, "look": look}
        )
        report = checker.validate(draft)
        return [i.path for i in report.errors if i.code == "text_safe_zone"]

    assert flagged(False, "1") == ["tracks.text[1]"]  # looks off: drawn as plain text
    assert flagged(True, "1") == []
    assert flagged(True, "30") == ["tracks.text[1]"]  # no number to count up to: plain text
    assert flagged(True, None) == ["tracks.text[1]"]


def looks_on(
    settings: Settings, factory: sessionmaker[Session], **fields: object
) -> TimelineValidator:
    return TimelineValidator(
        settings.model_copy(update={"render_text_looks": True, **fields}),
        factory,
        EvidenceResolver(settings, factory),
        TextLayouter(ApproxMeasure()),
    )


def test_a_label_look_needs_a_dish_the_clip_has_verified(
    settings: Settings, factory: sessionmaker[Session], library: Library
) -> None:
    """16b and 16c say "new" or "special" about a dish: only over a clip whose dish a claim
    verified against the approved menu. Without the flag a look is nothing to check."""
    seed_snapshot(factory, [(DISH, [])], replace_approved=True)

    def labelled(claims: list[dict[str, object]], look: str = "16b") -> TimelineDraft:
        draft = make_draft(library.bounds, claims=claims).model_copy(deep=True)
        text = draft.timeline.tracks.text
        text[0] = text[0].model_copy(update={"look": look})  # the hook, over the first clip
        return draft

    checker = looks_on(settings, factory)
    verified = checker.validate(labelled([dish_claim(library)]))
    assert verified.ok and not [i for i in verified.warnings if i.code.startswith("look_")]

    for look in ("16b", "16c"):
        bare = checker.validate(labelled([], look))
        (issue,) = [i for i in bare.errors if i.code == "look_label_unverified"]
        assert issue.path == "tracks.text[0]" and not bare.ok

    # a dish the menu no longer has: the claim fails, so the render is blocked all the same
    seed_snapshot(factory, [("Thịt kho tàu", [])], replace_approved=True)
    assert not checker.validate(labelled([dish_claim(library)])).ok

    other = looks_on(settings, factory, render_text_looks=False)
    assert other.validate(labelled([])).ok  # looks off: the label is not drawn, nothing to judge


def test_costly_looks_over_the_cap_are_a_warning_never_an_error(
    settings: Settings, factory: sessionmaker[Session], library: Library
) -> None:
    seed_snapshot(factory, [("Món không xuất hiện trong video", [])])
    draft = make_draft(library.bounds).model_copy(deep=True)
    text = draft.timeline.tracks.text
    text[0] = text[0].model_copy(update={"look": "11"})
    text[1] = text[1].model_copy(update={"look": "20"})

    report = looks_on(settings, factory).validate(draft)
    assert report.ok
    (issue,) = [i for i in report.warnings if i.code == "look_cost_capped"]
    assert issue.path == "tracks.text[1]" and "look 20" in issue.message
    two = looks_on(settings, factory, render_expensive_looks=2).validate(draft)
    assert not [i for i in two.warnings if i.code == "look_cost_capped"]
    asked = draft.model_copy(deep=True)
    asked.timeline.tracks.text[1] = text[1].model_copy(update={"animation": "fade"})
    assert not [
        i for i in looks_on(settings, factory).validate(asked).warnings
        if i.code == "look_cost_capped"
    ]  # fmt: skip


def test_a_text_of_a_person_brings_the_cap_of_costly_looks_to_two(
    settings: Settings, factory: sessionmaker[Session], library: Library
) -> None:
    seed_snapshot(factory, [("Món không xuất hiện trong video", [])])
    draft = make_draft(library.bounds).model_copy(deep=True)
    text = draft.timeline.tracks.text
    text[0] = text[0].model_copy(update={"look": "11"})
    text[1] = text[1].model_copy(update={"look": "20", "origin": "user"})
    report = looks_on(settings, factory).validate(draft)
    assert report.ok and not [i for i in report.warnings if i.code == "look_cost_capped"]
    text.append(text[0].model_copy(update={"look": "23", "start_ms": 3000, "end_ms": 4000}))
    (issue,) = [
        i for i in looks_on(settings, factory).validate(draft).warnings
        if i.code == "look_cost_capped"
    ]  # fmt: skip
    assert issue.path == "tracks.text[2]" and "at most 2" in issue.message


def test_a_ring_or_arrow_is_a_warning_when_it_is_not_drawn_never_an_error(
    settings: Settings, factory: sessionmaker[Session], library: Library
) -> None:
    seed_snapshot(factory, [("Món không xuất hiện trong video", [])])
    draft = make_draft(library.bounds).model_copy(deep=True)
    clips = draft.timeline.tracks.video
    ring = {"kind": "ring", "placement": {"x": 0.5, "y": 0.5}}
    outside = {"kind": "ring", "placement": {"x": 0.02, "y": 0.5}}
    clips[1] = clips[1].model_copy(update={"annotations": [Annotation.model_validate(ring)]})
    clips[2] = clips[2].model_copy(update={"annotations": [Annotation.model_validate(outside)]})
    on = looks_on(settings, factory).validate(draft)
    assert on.ok
    (issue,) = [i for i in on.warnings if i.code == "annotation_skipped"]
    assert issue.path == "tracks.video[2].annotations[0]" and "safe zone" in issue.message
    off = looks_on(settings, factory, render_text_looks=False).validate(draft)
    assert off.ok and [i.code for i in off.warnings if i.code.startswith("annotation_")] == [
        "annotation_not_drawn"
    ]
    plain = looks_on(settings, factory).validate(make_draft(library.bounds))
    assert not [i for i in plain.warnings if i.code.startswith("annotation_")]


def test_two_texts_drawn_over_each_other_are_warned_not_blocked(
    settings: Settings, factory: sessionmaker[Session], library: Library
) -> None:
    """T-collide: texts shown together whose boxes meet; with the looks on only the pair that the
    renderer cannot part (a person's texts), with them off every pair that meets."""
    seed_snapshot(factory, [("Món không xuất hiện trong video", [])])
    draft = make_draft(library.bounds).model_copy(deep=True)
    hook, cta = draft.timeline.tracks.text
    colliding = [
        hook.model_copy(update={"end_ms": 2_000}),
        cta.model_copy(update={"start_ms": 300, "end_ms": 2_500, "position": "top"}),
    ]
    draft.timeline.tracks.text[:] = colliding
    off = looks_on(settings, factory, render_text_looks=False).validate(draft)
    (issue,) = [i for i in off.warnings if i.code == "text_overlap"]
    assert off.ok and issue.severity == "warning" and issue.path == "tracks.text[1]"
    assert "Chữ chồng lên chữ khác" in issue.message
    on = looks_on(settings, factory).validate(draft)  # the renderer moves the later text apart
    assert on.ok and not [i for i in on.warnings if i.code == "text_overlap"]
    mine = [t.model_copy(update={"origin": "user"}) for t in colliding]
    draft.timeline.tracks.text[:] = mine  # a person's texts stay where they are
    stuck = looks_on(settings, factory).validate(draft)
    assert stuck.ok and [i.code for i in stuck.warnings if i.code == "text_overlap"] == [
        "text_overlap"
    ]
    apart = make_draft(library.bounds)
    assert not [
        i for i in looks_on(settings, factory).validate(apart).warnings if i.code == "text_overlap"
    ]


def test_voiceover_limits_are_enforced_again_at_render_time(
    validator: TimelineValidator, library: Library
) -> None:
    ok = make_draft(library.bounds, voiceover=VOICE)
    assert validator.validate(ok).ok

    def with_voice(**updates: object) -> TimelineDraft:
        draft = ok.model_copy(deep=True)
        draft.timeline.tracks.audio.voiceover = draft.timeline.tracks.audio.voiceover.model_copy(
            update=updates
        )
        return draft

    assert "voiceover_limit" in codes(validator.validate(with_voice(max_duration_ms=9_000)))
    assert "voiceover_limit" in codes(validator.validate(with_voice(script="Một. Hai. Ba.")))
    assert "voiceover_limit" in codes(validator.validate(with_voice(start_ms=27_000)))
    long_script = "cơm " * 40
    assert "voiceover_limit" in codes(validator.validate(with_voice(script=long_script)))
    assert "voiceover_limit" in codes(validator.validate(with_voice(script=None)))
    # 30% of a 28 s video is 8.4 s: 8000 ms passes, but not on a 20 s timeline
    assert validator.validate(with_voice(max_duration_ms=8_000)).ok


def test_soft_editorial_rules_are_warnings_not_errors(
    validator: TimelineValidator, library: Library
) -> None:
    draft = make_draft(library.bounds)
    report = validator.validate(draft)
    assert report.ok
    assert {c.crop_mode for c in draft.timeline.tracks.video} == {"smart_9_16"}
    assert not any(issue.code == "smart_crop_fallback" for issue in report.warnings)
    assert all(issue.severity == "warning" for issue in report.warnings)


def test_a_dish_staff_reported_wrong_for_the_cited_scene_blocks_the_render(
    validator: TimelineValidator, library: Library, factory: sessionmaker[Session]
) -> None:
    seed_snapshot(factory, [(DISH, [])], replace_approved=True)
    draft = make_draft(library.bounds, claims=[dish_claim(library)])
    assert validator.validate(draft).ok
    add_feedback(factory, [(uuid.UUID(library.scene_ids[0]), DISH, None, FeedbackEffect.RELABEL)])
    assert "unverified_dish" in codes(validator.validate(draft))
