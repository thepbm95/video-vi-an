"""An animated scene made for ONE shot is attached to that shot (phase B, K4-animcover): the shot is
named when the scene is asked for, the library check counts it as covered without searching by
meaning (a card has no tags to match), a pending shot of a storyboard becomes that scene, and the
approval is no longer blocked by a shot a scene was made for."""

import shutil
import uuid
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import select
from tests.helpers.media_factory import no_audio
from tests.helpers.scenes import add_scene, add_source
from tests.integration.api.conftest import ApiEnv, ApiEnvBuilder
from tests.integration.api.test_animated_scenes import (
    animated_source,
    create,
    fake_animator,
    import_jobs,
    run_import,
    save_info,
    stock_menu,
)
from tests.integration.api.test_coverage_routes import (
    SHOTS,
    FakeSearch,
    library,
    recheck,
    scene_hits,
    seed,
    stored,
    stored_coverage,
)
from tests.integration.api.test_storyboard_routes import jobs as storyboard_jobs
from tests.integration.api.test_storyboard_routes import post as storyboard_post
from tests.integration.api.test_storyboard_routes import seed_idea
from tests.unit.planning.test_coverage_flow import EverySceneSearch, hit_of

from vian_studio.api.routes.coverage import get_lazy_search
from vian_studio.brand.evidence import EvidenceResolver
from vian_studio.domain.enums import ConceptStatus
from vian_studio.flow.intake import recheck_after_flow_import
from vian_studio.models import Concept, Scene, SourceVideo
from vian_studio.planning.animated_attach import animated_attachments
from vian_studio.planning.schemas import SCOPE_KEY, StoryboardDraft
from vian_studio.planning.storyboard_follow import board_scene_ids


@pytest.fixture(autouse=True)
def no_frame_ocr(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("vian_studio.sources.animated.frame_ocr", lambda settings: None)


@pytest.fixture
def on(build_env: ApiEnvBuilder) -> ApiEnv:
    env = build_env(render_threejs=True)
    env.login()
    return env


@pytest.fixture
def search(on: ApiEnv) -> FakeSearch:
    fake = FakeSearch()
    on.app.dependency_overrides[get_lazy_search] = lambda: lambda: fake
    return fake


def card_for(
    env: ApiEnv, concept_id: uuid.UUID, *, shot: int | None = None, board: int | None = None
) -> tuple[uuid.UUID, uuid.UUID]:
    """An indexed animated clip with one scene, as the studio keeps it once a card was made for
    `shot` (an idea shot) or `board` (a pending shot of the storyboard). (source id, scene id)"""
    source_id = add_source(env.settings, env.factory)
    ref: dict[str, Any] = {"template": "price_card", "seconds": 3, "concept_id": str(concept_id)}
    if shot is not None:
        ref["shot_index"] = shot
    if board is not None:
        ref["board_shot_index"] = board
    with env.factory() as session:
        row = session.get(SourceVideo, source_id)
        assert row is not None
        row.origin = "animated"
        row.extracted_meta = {"animated": ref}
        session.commit()
    return source_id, add_scene(env.settings, env.factory, source_id, start_ms=0, end_ms=3000)


# ---- the shot is named when the scene is asked for ------------------------------------------


def test_the_shot_asked_for_is_kept_on_the_job_and_on_the_clip(on: ApiEnv) -> None:
    stock_menu(on)
    save_info(on)
    concept_id = seed(on, coverage=stored_coverage())
    response = create(on, template="intro_card", concept_id=str(concept_id), shot_index=1)
    assert response.status_code == 202, response.text
    [job] = import_jobs(on)
    assert job.payload["origin_ref"]["shot_index"] == 1
    assert "board_shot_index" not in job.payload["origin_ref"]
    run_import(on, fake_animator([]))
    source = animated_source(on)
    assert source.extracted_meta is not None
    assert source.extracted_meta["animated"]["shot_index"] == 1


def test_a_clip_for_another_shot_is_another_job(on: ApiEnv) -> None:
    stock_menu(on)
    save_info(on)
    concept_id = seed(on, coverage=stored_coverage())
    first = create(on, template="intro_card", concept_id=str(concept_id), shot_index=1)
    second = create(on, template="intro_card", concept_id=str(concept_id), shot_index=2)
    assert first.json()["id"] != second.json()["id"]


@pytest.mark.parametrize(
    ("body", "status", "code"),
    [
        ({"shot_index": 9}, 409, "animated_shot_unknown"),  # the idea has 3 shots
        ({"board_shot_index": 0}, 409, "animated_shot_unknown"),  # no storyboard
        ({"shot_index": 1, "board_shot_index": 0}, 422, None),  # one or the other
        ({"shot_index": -1}, 422, None),
    ],
)
def test_a_shot_that_is_not_there_is_refused_before_anything_is_queued(
    on: ApiEnv, body: dict[str, Any], status: int, code: str | None
) -> None:
    stock_menu(on)
    save_info(on)
    concept_id = seed(on, coverage=stored_coverage())
    refused = create(on, template="intro_card", concept_id=str(concept_id), **body)
    assert refused.status_code == status, refused.text
    if code is not None:
        assert refused.json()["error"]["code"] == code
    assert import_jobs(on) == []


def test_a_shot_needs_an_idea(on: ApiEnv) -> None:
    stock_menu(on)
    refused = create(on, template="logo3d", shot_index=0)
    assert refused.status_code == 422
    assert import_jobs(on) == []


# ---- the library check counts the attached scene -------------------------------------------


def test_recheck_counts_a_scene_made_for_a_missing_shot_without_searching_it(
    on: ApiEnv, search: FakeSearch
) -> None:
    concept_id = seed(on, coverage=stored_coverage())
    library(on)
    search.hits = scene_hits(on, 1)  # the library really has only shot 0
    _, scene_1 = card_for(on, concept_id, shot=1)
    _, scene_2 = card_for(on, concept_id, shot=2)
    response = recheck(on, concept_id)
    assert response.status_code == 200, response.text
    coverage = response.json()["coverage"]
    assert coverage["ok"] is True and coverage["missing"] == []
    by_shot = {item["shot_index"]: item["scene_id"] for item in coverage["covered"]}
    assert by_shot[1] == str(scene_1) and by_shot[2] == str(scene_2)
    assert stored(on, concept_id)["coverage"]["ok"] is True


def test_a_shot_without_its_scene_stays_missing(on: ApiEnv, search: FakeSearch) -> None:
    concept_id = seed(on, coverage=stored_coverage())
    library(on)
    search.hits = scene_hits(on, 1)
    _, scene_1 = card_for(on, concept_id, shot=1)
    coverage = recheck(on, concept_id).json()["coverage"]
    assert coverage["ok"] is False
    assert [item["shot_index"] for item in coverage["missing"]] == [2]
    assert {item["shot_index"]: item["scene_id"] for item in coverage["covered"]}[1] == str(scene_1)


def test_the_attached_scene_covers_only_its_own_shot(on: ApiEnv, search: FakeSearch) -> None:
    """The search finds the card for every shot (it matches by meaning): it still fills one."""
    concept_id = seed(on, coverage=stored_coverage())
    _, scene = card_for(on, concept_id, shot=1)
    with on.factory() as session:
        row = session.get(Scene, scene)
        assert row is not None
        search.hits = [hit_of(row)]
    coverage = recheck(on, concept_id).json()["coverage"]
    assert [item["scene_id"] for item in coverage["covered"]].count(str(scene)) == 1


def test_a_clip_made_for_the_idea_but_for_no_shot_is_not_attached(
    on: ApiEnv, search: FakeSearch
) -> None:
    concept_id = seed(on, coverage=stored_coverage())
    card_for(on, concept_id)  # no shot named: it only joins the library
    search.hits = []
    assert recheck(on, concept_id).json()["coverage"]["ok"] is False


def test_a_clip_of_another_idea_is_not_attached(on: ApiEnv, search: FakeSearch) -> None:
    concept_id = seed(on, coverage=stored_coverage())
    other = seed(on, coverage=stored_coverage())
    card_for(on, other, shot=1)
    search.hits = []
    assert len(recheck(on, concept_id).json()["coverage"]["covered"]) == 0


def test_the_attached_clip_joins_the_clips_the_idea_was_planned_in(
    on: ApiEnv, search: FakeSearch
) -> None:
    kept = add_source(on.settings, on.factory)
    concept_id = seed(
        on, coverage=stored_coverage(), extra={SCOPE_KEY: {"source_ids": [str(kept)]}}
    )
    source, _ = card_for(on, concept_id, shot=1)
    search.hits = []
    recheck(on, concept_id)
    assert str(source) in stored(on, concept_id)[SCOPE_KEY]["source_ids"]


def test_the_index_job_note_counts_the_attached_scene(on: ApiEnv) -> None:
    concept_id = seed(on, shots=SHOTS[:1], coverage={"ok": False, "covered": [], "missing": []})
    source, _ = card_for(on, concept_id, shot=0)
    note = recheck_after_flow_import(
        on.settings,
        on.factory,
        EverySceneSearch([]),
        EvidenceResolver(on.settings, on.factory),
        source,
    )
    assert note == {"concept_id": str(concept_id), "ok": True, "missing": 0}
    assert stored(on, concept_id)["coverage"]["ok"] is True


def test_a_scene_not_indexed_yet_is_not_attached(on: ApiEnv) -> None:
    concept_id = seed(on, coverage=stored_coverage())
    source_id = add_source(on.settings, on.factory)
    with on.factory() as session:
        row = session.get(SourceVideo, source_id)
        assert row is not None
        row.origin = "animated"
        row.extracted_meta = {"animated": {"concept_id": str(concept_id), "shot_index": 1}}
        session.commit()
    with on.factory() as session:
        assert animated_attachments(session, concept_id) == []


# ---- a pending shot of the storyboard ------------------------------------------------------


def test_a_pending_shot_becomes_the_scene_made_for_it_and_the_board_can_be_approved(
    on: ApiEnv,
) -> None:
    concept_id, _ = seed_idea(on, pending_last=True)
    refused = storyboard_post(on, concept_id, "/approve")
    assert refused.status_code == 409  # the last shot is still a pending one
    stock_menu(on)
    save_info(on)
    queued = create(on, template="intro_card", concept_id=str(concept_id), board_shot_index=3)
    assert queued.status_code == 202, queued.text
    run_import(on, fake_animator([]))
    source = animated_source(on).id
    scene = add_scene(on.settings, on.factory, source, start_ms=0, end_ms=3000)
    approved = storyboard_post(on, concept_id, "/approve")
    assert approved.status_code == 202, approved.text
    board = stored(on, concept_id)["storyboard"]
    last = board["shots"][3]
    assert last["source"] == "library" and last["scene_id"] == str(scene)
    assert "keyframe_n" not in last and last["content"] == "Cảnh quay mặt tiền quán lúc chiều"
    assert str(scene) in board_scene_ids_of(board)  # the script is pinned to it
    assert len(storyboard_jobs(on)) == 1


def board_scene_ids_of(board: dict[str, Any]) -> list[str]:
    return board_scene_ids(StoryboardDraft.model_validate(board))


def test_only_a_pending_shot_can_be_asked_for(on: ApiEnv) -> None:
    stock_menu(on)
    save_info(on)
    concept_id, _ = seed_idea(on, pending_last=True)
    refused = create(on, template="intro_card", concept_id=str(concept_id), board_shot_index=0)
    assert refused.status_code == 409
    assert refused.json()["error"]["code"] == "animated_shot_unknown"
    assert import_jobs(on) == []


def test_a_pending_shot_without_its_scene_still_blocks_the_approval(on: ApiEnv) -> None:
    concept_id, _ = seed_idea(on, pending_last=True)
    card_for(on, uuid.uuid4(), board=3)  # a card of another idea
    refused = storyboard_post(on, concept_id, "/approve")
    assert refused.status_code == 409
    assert stored(on, concept_id)["storyboard"]["shots"][3]["source"] == "pending"


def test_the_idea_stays_at_the_storyboard_step(on: ApiEnv) -> None:
    concept_id, _ = seed_idea(on, pending_last=True)
    card_for(on, concept_id, board=3)
    storyboard_post(on, concept_id, "/approve")
    with on.factory() as session:
        row = session.get(Concept, concept_id)
        assert row is not None and row.status is ConceptStatus.SHORTLISTED


# ---- the same card made again for another idea ---------------------------------------------


def test_the_same_card_made_for_another_idea_is_attached_to_both(on: ApiEnv) -> None:
    """The drawing is the same bytes, so the studio keeps ONE clip: it must remember every idea
    (and shot) the card was made for, not only the first."""
    stock_menu(on)
    save_info(on)
    first = seed(on, coverage=stored_coverage())
    second = seed(on, coverage=stored_coverage())
    seed_clip = no_audio(on.settings.data_root / "seed.mp4", seconds=1.0)

    def draw(ctx: Any, plan: dict[str, Any]) -> Path:
        inbox = ctx.settings.data_root / "inbox" / "video"
        inbox.mkdir(parents=True, exist_ok=True)
        target = inbox / f"animated-{uuid.uuid4().hex}.mp4"
        shutil.copy(seed_clip, target)
        return target

    assert create(on, template="intro_card", concept_id=str(first), shot_index=1).status_code == 202
    assert (
        create(on, template="intro_card", concept_id=str(second), shot_index=2).status_code == 202
    )
    run_import(on, draw)
    with on.factory() as session:
        rows = list(session.scalars(select(SourceVideo).where(SourceVideo.origin == "animated")))
        assert len(rows) == 1  # one clip for the same bytes
        source = rows[0].id
    scene = add_scene(on.settings, on.factory, source, start_ms=0, end_ms=3000)
    with on.factory() as session:
        assert [(a.scene_id, a.shot_index) for a in animated_attachments(session, first)] == [
            (scene, 1)
        ]
        assert [(a.scene_id, a.shot_index) for a in animated_attachments(session, second)] == [
            (scene, 2)
        ]


def test_recheck_of_an_idea_without_shots_turns_a_pending_shot_into_its_scene(on: ApiEnv) -> None:
    """The AI's own idea has no shot list to check, but its board can have a pending shot a card
    was made for: the check after the card (the button on that shot) must take it."""
    concept_id, _ = seed_idea(on, pending_last=True)
    _, scene = card_for(on, concept_id, board=3)
    response = recheck(on, concept_id)
    assert response.status_code == 200, response.text
    assert response.json()["coverage"]["ok"] is True
    assert stored(on, concept_id)["storyboard"]["shots"][3]["scene_id"] == str(scene)
    assert storyboard_post(on, concept_id, "/approve").status_code == 202


def test_recheck_of_an_idea_without_shots_and_without_a_card_is_still_refused(
    on: ApiEnv,
) -> None:
    concept_id, _ = seed_idea(on, pending_last=True)
    refused = recheck(on, concept_id)
    assert refused.status_code == 409
    assert refused.json()["error"]["code"] == "coverage_no_shots"
