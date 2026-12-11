"""Where the clips come from: all, only new (by import date), new + old, or picked by hand."""

import uuid
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy.orm import Session, sessionmaker
from tests.fakes.claude import FakeClaudeClient, block
from tests.fakes.intelligence import FakeEmbedder
from tests.helpers.scenes import add_scene, keyframe, make_factory, make_settings, quality
from tests.integration.planning.test_planning_flow import (
    NOW,
    World,
    concepts_for,
    set_captions,
    timeline_for,
)

from vian_studio.config import Settings
from vian_studio.domain.enums import (
    ConceptStatus,
    ContentPillar,
    JobKind,
    JobStatus,
    SourceStatus,
    TimelineValidationStatus,
)
from vian_studio.intelligence.scene_search import SceneFilters
from vian_studio.jobs.runner import JobRunner
from vian_studio.jobs.service import JobService
from vian_studio.models import Concept, Job, SourceVideo, Timeline
from vian_studio.planning.service import (
    DraftScope,
    NotEnoughScenesError,
    PlanningError,
    make_concept_generate_handler,
)
from vian_studio.qc.editorial import EditorialQcService
from vian_studio.reviews.service import ReviewService


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return make_settings(tmp_path, planning_seed=7, claude_max_images=12)


@pytest.fixture
def factory(settings: Settings) -> sessionmaker[Session]:
    return make_factory(settings)


@pytest.fixture
def world(settings: Settings, factory: sessionmaker[Session]) -> World:
    world = World(settings, factory, FakeEmbedder())
    # sources 0 and 1 were imported 3 days ago, 2 and 3 forty days ago
    with factory() as session:
        for index, source_id in enumerate(world.sources):
            row = session.get(SourceVideo, source_id)
            assert row is not None
            row.created_at = NOW - timedelta(days=3 if index < 2 else 40)
        session.commit()
    return world


def shortlist_sources(client: FakeClaudeClient) -> set[uuid.UUID]:
    request = next(r for r in client.requests if r.purpose == "timeline_build")
    return {uuid.UUID(s["source_video_id"]) for s in block(request, "shortlist")}


def test_only_new_clips_uses_clips_imported_in_the_window(world: World) -> None:
    world.scenes(40)
    service = world.service(FakeClaudeClient())
    scope = service.build_scope(mode="new", days=14, note="Món mới")
    assert scope.source_ids == frozenset(world.sources[:2])
    assert (scope.mode, scope.days, scope.note) == ("new", 14, "Món mới")
    client = FakeClaudeClient(concepts_for, timeline_for)
    world.service(client).create_draft(ContentPillar.FOOD_CRAVING, scope=scope)
    assert shortlist_sources(client) <= set(world.sources[:2])


def test_only_new_clips_without_any_new_clip_is_refused(world: World) -> None:
    world.scenes(8)
    with world.factory() as session:  # the fixture's "new" clips are 3 days old: age them
        for source_id in world.sources[:2]:
            row = session.get(SourceVideo, source_id)
            assert row is not None
            row.created_at = NOW - timedelta(days=10)
        session.commit()
    with pytest.raises(PlanningError, match="Chưa có clip nào nhập trong 7 ngày qua"):
        world.service(FakeClaudeClient()).build_scope(mode="new", days=7)


def test_too_few_new_scenes_is_refused_in_plain_words_before_any_claude_call(
    world: World,
) -> None:
    world.scenes(12)  # 6 scenes in the two new clips; a draft needs 8
    client = FakeClaudeClient()
    service = world.service(client)
    scope = service.build_scope(mode="new")
    with pytest.raises(NotEnoughScenesError) as excinfo:
        service.create_draft(ContentPillar.FOOD_CRAVING, scope=scope)
    assert str(excinfo.value).startswith(
        "Clip mới chưa đủ cảnh để làm kiểu này (có 6, cần 8). Chọn Mới + cũ hoặc nhập thêm clip."
    )
    assert client.requests == []


def test_new_and_old_keeps_every_clip_but_favours_the_new_ones(tmp_path: Path) -> None:
    small = make_settings(tmp_path / "mixed", planning_seed=7, planning_shortlist_max=20)
    world = World(small, make_factory(small), FakeEmbedder())
    with world.factory() as session:
        for index, source_id in enumerate(world.sources):
            row = session.get(SourceVideo, source_id)
            assert row is not None
            row.created_at = NOW - timedelta(days=3 if index == 0 else 40)
        session.commit()
    world.scenes(60)  # 15 per clip; only clip 0 is new
    service = world.service(FakeClaudeClient())
    scope = service.build_scope(mode="mixed")
    assert scope.source_ids is None and scope.fresh_ids == frozenset({world.sources[0]})
    client = FakeClaudeClient(concepts_for, timeline_for)
    world.service(client).create_draft(ContentPillar.FOOD_CRAVING, scope=scope)
    shortlist = block(client.requests[1], "shortlist")
    assert len(shortlist) == 20
    fresh = [s for s in shortlist if uuid.UUID(s["source_video_id"]) == world.sources[0]]
    assert len(fresh) >= 8  # at least 40 %
    assert len({s["source_video_id"] for s in shortlist}) > 1  # old clips stay in


def test_picked_clips_are_the_only_source_of_scenes(world: World) -> None:
    world.scenes(40)
    picked = [world.sources[1], world.sources[3]]
    client = FakeClaudeClient(concepts_for, timeline_for)
    service = world.service(client)
    scope = service.build_scope(mode="pick", source_ids=picked)
    assert scope.source_ids == frozenset(picked) and scope.mode == "pick"
    service.create_draft(ContentPillar.FOOD_CRAVING, scope=scope)
    assert shortlist_sources(client) == set(picked)


def test_picking_an_unknown_or_unfinished_clip_is_refused(world: World) -> None:
    world.scenes(8)
    service = world.service(FakeClaudeClient())
    with pytest.raises(PlanningError, match="chưa xử lý xong"):
        service.build_scope(mode="pick", source_ids=[uuid.uuid4()])
    with world.factory() as session:
        row = session.get(SourceVideo, world.sources[2])
        assert row is not None
        row.import_status = SourceStatus.DOWNLOADED
        session.commit()
    with pytest.raises(PlanningError, match="chưa xử lý xong"):
        service.build_scope(mode="pick", source_ids=[world.sources[0], world.sources[2]])
    with pytest.raises(PlanningError):
        service.build_scope(mode="pick", source_ids=[])


def test_a_picked_idea_is_scripted_later_from_the_same_clips(
    world: World, factory: sessionmaker[Session]
) -> None:
    world.scenes(40)
    picked = [world.sources[2]]
    client = FakeClaudeClient(concepts_for, timeline_for)
    service = world.service(client)
    service.create_draft(
        ContentPillar.FOOD_CRAVING, scope=service.build_scope(mode="pick", source_ids=picked)
    )
    with factory() as session:
        idea = next(c for c in session.query(Concept) if c.status is ConceptStatus.PROPOSED)
        remembered = (idea.data or {})["_scope"]
    assert remembered["mode"] == "pick" and remembered["source_ids"] == [str(picked[0])]
    client.queue(timeline_for)
    service.script_existing_concept(idea.id)
    last = client.requests[-1]
    assert {uuid.UUID(s["source_video_id"]) for s in block(last, "shortlist")} == set(picked)


# ---- the concept_generate job ----------------------------------------------------------------


class FakeTimeline:
    id = uuid.UUID(int=1)
    data = {"pillar": "food_craving"}
    validation_status = TimelineValidationStatus.VALID


def run_job(world: World, payload: dict[str, Any], planning: Any) -> Job:
    runner = JobRunner(world.settings, world.factory)
    runner.register(JobKind.CONCEPT_GENERATE, make_concept_generate_handler(lambda _ctx: planning))
    JobService(world.factory).enqueue(JobKind.CONCEPT_GENERATE, payload, dedupe_key="t")
    assert runner.run_once()
    with world.factory() as session:
        job = session.query(Job).one()
        session.expunge(job)
        return job


def test_an_empty_payload_still_plans_with_ai_choice_and_all_clips(world: World) -> None:
    calls: list[Any] = []

    class OldPlanning:  # the signature every older fake and an empty payload rely on
        def create_draft(self, pillar: Any) -> FakeTimeline:
            calls.append(pillar)
            return FakeTimeline()

    run_job(world, {}, OldPlanning())
    assert calls == [None]


def test_the_job_passes_the_format_and_the_picked_clips(world: World) -> None:
    calls: list[Any] = []
    picked = [str(world.sources[1])]

    class Planning:
        def build_scope(self, **kwargs: Any) -> DraftScope:
            calls.append(("scope", kwargs))
            return DraftScope(source_ids=frozenset({world.sources[1]}), mode="pick")

        def create_draft(self, pillar: Any, **kwargs: Any) -> FakeTimeline:
            calls.append(("draft", pillar, kwargs))
            return FakeTimeline()

    run_job(
        world,
        {"format": "kitchen", "source_scope": {"mode": "pick", "source_ids": picked},
         "campaign_note": "mới"},
        Planning(),
    )  # fmt: skip
    assert calls[0] == (
        "scope",
        {"mode": "pick", "days": None, "source_ids": [world.sources[1]],
         "caption_prefix": "", "note": "mới"},
    )  # fmt: skip
    assert calls[1] == (
        "draft",
        None,
        {
            "scope": DraftScope(source_ids=frozenset({world.sources[1]}), mode="pick"),
            "video_format": "kitchen",
        },
    )


def test_the_job_refuses_an_unknown_format(world: World) -> None:
    class Planning:
        def create_draft(self, pillar: Any, **kwargs: Any) -> FakeTimeline:
            raise AssertionError("must not plan")

    job = run_job(world, {"format": "dance"}, Planning())
    assert "unknown format" in (job.last_error or "")


# ---- owner checks: "Tự chọn clip" really limits the clips, "Chỉ clip mới" is the import date ----


def test_only_new_clips_goes_by_import_date_not_by_publish_date(world: World) -> None:
    world.scenes(8)
    with world.factory() as session:
        published = {
            row.id: row.published_at
            for row in session.query(SourceVideo).filter(SourceVideo.id.in_(world.sources))
        }
    # every clip was published within the last 14 days; only 0 and 1 were imported in it
    assert all(
        value is not None and NOW - value.replace(tzinfo=NOW.tzinfo) < timedelta(days=14)
        for value in published.values()
    )
    scope = world.service(FakeClaudeClient()).build_scope(mode="new", days=14)
    assert scope.source_ids == frozenset(world.sources[:2])


def test_picked_clips_win_over_better_matching_clips_that_were_not_picked(world: World) -> None:
    world.scenes(40)
    service = world.service(FakeClaudeClient())
    # the concept asks for "mâm cơm gia đình": only clips 0 and 2 hold those (best) scenes
    best = service.search.search("mâm cơm gia đình", 5, SceneFilters())
    assert {hit.source_video_id for hit in best} <= {world.sources[0], world.sources[2]}
    picked = [world.sources[1], world.sources[3]]
    client = FakeClaudeClient(concepts_for, timeline_for)
    service = world.service(client)
    service.create_draft(
        ContentPillar.FOOD_CRAVING, scope=service.build_scope(mode="pick", source_ids=picked)
    )
    timeline = next(r for r in client.requests if r.purpose == "timeline_build")
    shortlisted = {s["scene_id"] for s in block(timeline, "shortlist")}
    assert shortlisted and not shortlisted & {str(hit.scene_id) for hit in best}
    assert shortlist_sources(client) == set(picked)
    # the pictures Claude sees are of picked clips only
    not_picked = [s for i, s in enumerate(world.scene_ids) if i % 4 in (0, 2)]
    assert timeline.images
    assert not {p.resolve() for p in timeline.images} & {
        keyframe(world.settings, s).resolve() for s in not_picked
    }


def test_too_few_scenes_in_the_picked_clips_is_refused_before_any_claude_call(
    world: World,
) -> None:
    world.scenes(12)  # 3 scenes per clip; a draft needs 8
    client = FakeClaudeClient()
    service = world.service(client)
    scope = service.build_scope(mode="pick", source_ids=[world.sources[2]])
    with pytest.raises(NotEnoughScenesError) as excinfo:
        service.create_draft(ContentPillar.FOOD_CRAVING, scope=scope)
    assert str(excinfo.value).startswith(
        "Các clip đã chọn chưa đủ cảnh để làm kiểu này (có 3, cần 8). Chọn thêm clip."
    )
    assert client.requests == []
    with pytest.raises(NotEnoughScenesError, match="Các clip đã chọn chưa đủ cảnh"):
        service.create_draft(None, scope=scope)  # "Để AI chọn" tries both pillars, same answer
    assert client.requests == []


def test_picking_a_blocked_clip_is_refused(world: World) -> None:
    world.scenes(40)
    service = world.service(FakeClaudeClient())
    with world.factory() as session:
        row = session.get(SourceVideo, world.sources[3])
        assert row is not None
        row.import_status = SourceStatus.BLOCKED
        session.commit()
    with pytest.raises(PlanningError, match="chưa xử lý xong"):
        service.build_scope(mode="pick", source_ids=[world.sources[3]])


def test_the_old_batch_prefix_narrows_every_mode(world: World) -> None:
    world.scenes(40)
    set_captions(world, ["1793_a", "12", "1793_b", "7"])
    service = world.service(FakeClaudeClient())
    new = service.build_scope(mode="new", caption_prefix="1793")
    assert new.source_ids == frozenset({world.sources[0]})  # new (0, 1) inside the batch (0, 2)
    mixed = service.build_scope(mode="mixed", caption_prefix="1793")
    assert mixed.source_ids == frozenset({world.sources[0], world.sources[2]})
    assert mixed.fresh_ids == frozenset({world.sources[0]})
    picked = service.build_scope(
        mode="pick", source_ids=[world.sources[0], world.sources[1]], caption_prefix="1793"
    )
    assert picked.source_ids == frozenset({world.sources[0]})
    with pytest.raises(PlanningError, match="1793"):
        service.build_scope(mode="pick", source_ids=[world.sources[1]], caption_prefix="1793")
    set_captions(world, ["7", "12", "1793_a", "1793_b"])
    with pytest.raises(PlanningError, match="Chưa có clip nào nhập trong 14 ngày qua"):
        service.build_scope(mode="new", caption_prefix="1793")


def test_all_clips_is_the_plain_scope(world: World) -> None:
    world.scenes(8)
    service = world.service(FakeClaudeClient())
    assert service.build_scope() == DraftScope()
    assert service.build_scope(note=" Món mới ") == DraftScope(note="Món mới")
    with pytest.raises(PlanningError):
        service.build_scope(mode="dance")
    with pytest.raises(PlanningError):
        service.build_scope(mode="new", days=-3)
    with pytest.raises(PlanningError):
        service.build_scope(mode="new", days=True)  # type: ignore[arg-type]


def test_a_new_and_old_idea_remembers_its_new_clips(
    world: World, factory: sessionmaker[Session]
) -> None:
    world.scenes(40)
    client = FakeClaudeClient(concepts_for, timeline_for)
    service = world.service(client)
    scope = service.build_scope(mode="mixed", days=30)
    service.create_draft(ContentPillar.FOOD_CRAVING, scope=scope)
    with factory() as session:
        idea = next(c for c in session.query(Concept) if c.status is ConceptStatus.PROPOSED)
        remembered = (idea.data or {})["_scope"]
    assert remembered == {
        "source_ids": None,
        "note": "",
        "mode": "mixed",
        "days": 30,
        "fresh_ids": sorted(str(i) for i in world.sources[:2]),
    }


def test_the_job_turns_a_bad_pick_into_a_plain_error(world: World) -> None:
    world.scenes(8)
    planning = world.service(FakeClaudeClient())
    job = run_job(
        world, {"source_scope": {"mode": "pick", "source_ids": [str(uuid.uuid4())]}}, planning
    )
    assert "chưa xử lý xong" in (job.last_error or "")
    with world.factory() as session:
        assert session.query(Concept).count() == 0


# ---- revisions keep the original clip choice, format and note -------------------------------


def qc_revision(world: World, timeline_id: uuid.UUID) -> None:
    """Queue the revision exactly as editorial QC does after a "revise" verdict."""
    render_id = uuid.uuid4()
    with world.factory() as session:
        row = session.get(Timeline, timeline_id)
        assert row is not None
        row.validation_report = {
            **(row.validation_report or {}),
            "revision_requested": {
                "render_id": str(render_id),
                "enqueued": False,
                "job_id": None,
                "issues": [],
            },
        }
        session.commit()
    jobs = JobService(world.factory)
    qc = EditorialQcService(world.settings, world.factory, None, None, jobs)  # type: ignore[arg-type]
    qc._complete_enqueue(render_id, timeline_id)


def reviewer_revision(world: World, timeline_id: uuid.UUID) -> None:
    """Queue the revision exactly as a reviewer's "Yêu cầu sửa" does."""
    render_id = uuid.uuid4()
    with world.factory() as session:
        payload = ReviewService._revision_payload(session, render_id, timeline_id)
    assert payload
    JobService(world.factory).enqueue(
        JobKind.CONCEPT_GENERATE, payload, dedupe_key=f"revision:{timeline_id}"
    )


REVISIONS = [
    pytest.param(qc_revision, id="editorial-qc"),
    pytest.param(reviewer_revision, id="reviewer"),
]


def run_revision(world: World, client: FakeClaudeClient) -> Job:
    runner = JobRunner(world.settings, world.factory)
    runner.register(
        JobKind.CONCEPT_GENERATE, make_concept_generate_handler(lambda _ctx: world.service(client))
    )
    assert runner.run_once()
    with world.factory() as session:
        job = session.query(Job).filter(Job.kind == JobKind.CONCEPT_GENERATE).one()
        session.expunge(job)
        return job


def last_shortlist_sources(client: FakeClaudeClient) -> set[uuid.UUID]:
    request = [r for r in client.requests if r.purpose == "timeline_build"][-1]
    return {uuid.UUID(s["source_video_id"]) for s in block(request, "shortlist")}


def remembered_scope(world: World, timeline_id: str) -> dict[str, Any]:
    with world.factory() as session:
        row = session.get(Timeline, uuid.UUID(timeline_id))
        assert row is not None
        return dict((row.script.concept.data or {})["_scope"])


@pytest.mark.parametrize("revise", REVISIONS)
def test_a_revision_of_a_picked_draft_stays_inside_the_picked_clips(
    world: World, revise: Any
) -> None:
    world.scenes(40)
    picked = [world.sources[1], world.sources[3]]
    client = FakeClaudeClient(concepts_for, timeline_for)
    service = world.service(client)
    first = service.create_draft(
        ContentPillar.FOOD_CRAVING, scope=service.build_scope(mode="pick", source_ids=picked)
    )
    revise(world, first.id)
    client.queue(timeline_for)  # a revision re-scripts the same idea: no concept call
    job = run_revision(world, client)
    assert job.status is JobStatus.SUCCEEDED, job.last_error
    assert len(client.requests) == 3  # the revision's timeline call only
    revised = last_shortlist_sources(client)
    assert revised and revised <= set(picked)
    assert job.result is not None
    assert remembered_scope(world, job.result["timeline_id"])["mode"] == "pick"


@pytest.mark.parametrize("revise", REVISIONS)
def test_a_revision_keeps_the_format_and_the_note(world: World, revise: Any) -> None:
    world.scenes(40)
    note = "Món mới: Chả cá lăng."
    client = FakeClaudeClient(concepts_for, timeline_for)
    first = world.service(client).create_draft(
        ContentPillar.FOOD_CRAVING, scope=DraftScope(note=note), video_format="kitchen"
    )
    assert first.validation_report is not None
    assert first.validation_report["format"] == "kitchen"
    revise(world, first.id)
    client.queue(timeline_for)  # a revision re-scripts the same idea: no concept call
    job = run_revision(world, client)
    assert job.status is JobStatus.SUCCEEDED, job.last_error
    (timeline_request,) = client.requests[2:]
    assert block(timeline_request, "campaign_note") == note
    assert job.result is not None
    assert job.result["concept_id"] == first.data["concept_id"]  # the same idea
    with world.factory() as session:
        revised = session.get(Timeline, uuid.UUID(job.result["timeline_id"]))
        assert revised is not None and revised.validation_report is not None
        assert revised.validation_report["format"] == "kitchen"


@pytest.mark.parametrize("revise", REVISIONS)
def test_a_revision_of_a_new_clips_draft_keeps_the_new_clips_and_the_days(
    world: World, revise: Any
) -> None:
    world.scenes(40)
    client = FakeClaudeClient(concepts_for, timeline_for)
    service = world.service(client)
    first = service.create_draft(
        ContentPillar.FOOD_CRAVING, scope=service.build_scope(mode="new", days=7)
    )
    revise(world, first.id)
    client.queue(timeline_for)  # a revision re-scripts the same idea: no concept call
    job = run_revision(world, client)
    assert job.status is JobStatus.SUCCEEDED, job.last_error
    revised = last_shortlist_sources(client)
    assert revised and revised <= set(world.sources[:2])
    assert job.result is not None
    remembered = remembered_scope(world, job.result["timeline_id"])
    assert (remembered["mode"], remembered["days"]) == ("new", 7)
    assert remembered["source_ids"] == sorted(str(i) for i in world.sources[:2])


# ---- "Mới + cũ" retrieves the new clips' scenes ----------------------------------------------


def test_new_and_old_brings_in_new_scenes_that_rank_below_every_query_cut(tmp_path: Path) -> None:
    small = make_settings(tmp_path / "low", planning_seed=7, planning_shortlist_max=20)
    world = World(small, make_factory(small), FakeEmbedder())
    old, fresh_clip = world.sources[:3], world.sources[3]
    with world.factory() as session:
        for source_id in world.sources:
            row = session.get(SourceVideo, source_id)
            assert row is not None
            row.created_at = NOW - timedelta(days=3 if source_id == fresh_clip else 40)
        session.commit()
    # 60 old scenes match the concept queries ("mâm cơm gia đình", "múc canh") well: each
    # query's top 20 is old. The 20 new scenes (grilling) match neither query.
    plan = [(old[i % 3], "mâm cơm gia đình quây quần" if i % 2 else "muôi múc canh chua")
            for i in range(60)] + [(fresh_clip, "thịt nướng than hoa khói thơm")] * 20  # fmt: skip
    for index, (source, caption) in enumerate(plan):
        scene_id = add_scene(
            small, world.factory, source, start_ms=index * 10_000, end_ms=index * 10_000 + 6000,
            scores=quality(),
        )  # fmt: skip
        world.embedder.caption(keyframe(small, scene_id), caption)
    for source in world.sources:
        world.indexer.index_source(source)
    service = world.service(FakeClaudeClient())
    top = service.search.search("múc canh", 20, SceneFilters())
    assert all(hit.source_video_id != fresh_clip for hit in top)
    scope = service.build_scope(mode="mixed")
    assert scope.fresh_ids == frozenset({fresh_clip})
    client = FakeClaudeClient(concepts_for, timeline_for)
    world.service(client).create_draft(ContentPillar.FOOD_CRAVING, scope=scope)
    shortlist = block(client.requests[1], "shortlist")
    assert len(shortlist) == 20
    fresh = [s for s in shortlist if uuid.UUID(s["source_video_id"]) == fresh_clip]
    assert len(fresh) >= 8  # at least 40 % from the new clip, which has 20 scenes to give
    assert len(fresh) < len(shortlist)  # old clips stay in


# ---- plain words for stale picks and bad payloads --------------------------------------------

STALE_PICK = (
    "Các clip đã chọn không còn dùng được (đã xoá hoặc chưa xử lý xong). Tạo ý tưởng mới và "
    "chọn lại clip."
)


def block_sources(world: World, sources: list[uuid.UUID]) -> None:
    with world.factory() as session:
        for source_id in sources:
            row = session.get(SourceVideo, source_id)
            assert row is not None
            row.import_status = SourceStatus.BLOCKED
        session.commit()


def proposed_idea(world: World) -> Concept:
    with world.factory() as session:
        idea = next(c for c in session.query(Concept) if c.status is ConceptStatus.PROPOSED)
        session.expunge(idea)
        return idea


def test_a_picked_idea_whose_clips_are_gone_is_refused_in_plain_words(world: World) -> None:
    world.scenes(40)
    picked = [world.sources[1], world.sources[3]]
    client = FakeClaudeClient(concepts_for, timeline_for)
    service = world.service(client)
    service.create_draft(
        ContentPillar.FOOD_CRAVING, scope=service.build_scope(mode="pick", source_ids=picked)
    )
    idea = proposed_idea(world)
    block_sources(world, picked)
    calls = len(client.requests)
    with pytest.raises(PlanningError) as excinfo:
        service.script_existing_concept(idea.id)
    assert str(excinfo.value) == STALE_PICK
    assert len(client.requests) == calls  # refused before any Claude call


@pytest.mark.parametrize("revise", REVISIONS)
def test_a_revision_of_a_pick_whose_clips_are_gone_is_refused_in_plain_words(
    world: World, revise: Any
) -> None:
    world.scenes(40)
    picked = [world.sources[1], world.sources[3]]
    client = FakeClaudeClient(concepts_for, timeline_for)
    service = world.service(client)
    first = service.create_draft(
        ContentPillar.FOOD_CRAVING, scope=service.build_scope(mode="pick", source_ids=picked)
    )
    revise(world, first.id)
    block_sources(world, picked)
    job = run_revision(world, client)
    assert job.status is JobStatus.FAILED
    assert job.last_error == STALE_PICK
    assert len(client.requests) == 2  # no Claude call for the refused revision


def test_a_partly_gone_pick_keeps_the_clips_still_usable(world: World) -> None:
    world.scenes(40)
    picked = [world.sources[1], world.sources[3]]
    client = FakeClaudeClient(concepts_for, timeline_for)
    service = world.service(client)
    service.create_draft(
        ContentPillar.FOOD_CRAVING, scope=service.build_scope(mode="pick", source_ids=picked)
    )
    idea = proposed_idea(world)
    block_sources(world, [world.sources[3]])
    client.queue(timeline_for)
    timeline = service.script_existing_concept(idea.id)
    assert last_shortlist_sources(client) == {world.sources[1]}
    assert timeline.validation_report is not None
    assert PARTLY_GONE.format(n=1) in timeline.validation_report["warnings"]


# `code: text` like every other warning, so the review page can show it in plain words.
PARTLY_GONE = "scope_clips_gone: {n} clip đã chọn không còn dùng được nên không có trong video."


def test_a_fully_usable_pick_has_no_gone_clips_warning(world: World) -> None:
    world.scenes(40)
    client = FakeClaudeClient(concepts_for, timeline_for)
    service = world.service(client)
    service.create_draft(
        ContentPillar.FOOD_CRAVING,
        scope=service.build_scope(mode="pick", source_ids=[world.sources[1], world.sources[3]]),
    )
    client.queue(timeline_for)
    timeline = service.script_existing_concept(proposed_idea(world).id)
    assert timeline.validation_report is not None
    assert not any("không còn dùng được" in w for w in timeline.validation_report["warnings"])


@pytest.mark.parametrize("revise", REVISIONS)
def test_a_revision_of_a_partly_gone_pick_warns_how_many_clips_are_left_out(
    world: World, revise: Any
) -> None:
    world.scenes(40)
    picked = [world.sources[1], world.sources[2], world.sources[3]]
    client = FakeClaudeClient(concepts_for, timeline_for)
    service = world.service(client)
    first = service.create_draft(
        ContentPillar.FOOD_CRAVING, scope=service.build_scope(mode="pick", source_ids=picked)
    )
    revise(world, first.id)
    block_sources(world, [world.sources[2], world.sources[3]])
    client.queue(timeline_for)  # a revision re-scripts the same idea: no concept call
    job = run_revision(world, client)
    assert job.status is JobStatus.SUCCEEDED, job.last_error
    assert last_shortlist_sources(client) == {world.sources[1]}
    assert job.result is not None
    with world.factory() as session:
        revised = session.get(Timeline, uuid.UUID(job.result["timeline_id"]))
        assert revised is not None and revised.validation_report is not None
        assert PARTLY_GONE.format(n=2) in revised.validation_report["warnings"]


def test_a_picked_idea_short_of_scenes_says_to_make_a_new_idea_with_more_clips(
    world: World,
) -> None:
    world.scenes(12)  # 3 scenes per clip; a draft needs 8
    picked = [world.sources[1], world.sources[2], world.sources[3]]
    client = FakeClaudeClient(concepts_for, timeline_for)
    service = world.service(client)
    service.create_draft(
        ContentPillar.FOOD_CRAVING, scope=service.build_scope(mode="pick", source_ids=picked)
    )
    idea = proposed_idea(world)
    block_sources(world, [world.sources[3]])
    calls = len(client.requests)
    with pytest.raises(NotEnoughScenesError) as excinfo:
        service.script_existing_concept(idea.id)
    message = str(excinfo.value)
    assert message.startswith(
        "Ý tưởng này theo kiểu “Kể chuyện món” mới tìm được 6 cảnh phù hợp (cần ít nhất 8). "
        "Tạo ý tưởng mới và chọn thêm clip."
    ), message
    assert "Nhập hoặc phân tích thêm clip." not in message
    assert len(client.requests) == calls  # refused before any Claude call


@pytest.mark.parametrize("revise", REVISIONS)
def test_a_revision_short_of_scenes_says_to_make_a_new_idea_not_to_pick_more(
    world: World, revise: Any
) -> None:
    world.scenes(12)  # 3 scenes per clip; a draft needs 8
    picked = [world.sources[1], world.sources[2], world.sources[3]]
    client = FakeClaudeClient(concepts_for, timeline_for)
    service = world.service(client)
    first = service.create_draft(
        ContentPillar.FOOD_CRAVING, scope=service.build_scope(mode="pick", source_ids=picked)
    )
    revise(world, first.id)
    block_sources(world, [world.sources[3]])
    calls = len(client.requests)
    job = run_revision(world, client)
    assert job.status is JobStatus.FAILED
    assert (job.last_error or "").startswith(
        "Các clip đã chọn chưa đủ cảnh để làm kiểu này (có 6, cần 8). "
        "Tạo ý tưởng mới và chọn thêm clip."
    )
    assert "Chọn thêm clip." not in (job.last_error or "")
    assert len(client.requests) == calls  # refused before any Claude call


def test_a_revision_with_its_own_note_does_not_read_the_remembered_clips(world: World) -> None:
    """Only a revision without a clip source of its own uses (and checks) the remembered one;
    its format is read on its own."""
    world.scenes(40)
    client = FakeClaudeClient(concepts_for, timeline_for)
    first = world.service(client).create_draft(
        ContentPillar.FOOD_CRAVING, scope=DraftScope(note="cũ"), video_format="kitchen"
    )
    with world.factory() as session:
        concept = session.get(Timeline, first.id).script.concept  # type: ignore[union-attr]
        concept.data = {**(concept.data or {}), "_scope": {"mode": "pick"}}  # broken
        session.commit()
    calls: list[Any] = []

    class Planning:
        def create_draft(self, pillar: Any, **kwargs: Any) -> FakeTimeline:
            calls.append((pillar, kwargs))
            return FakeTimeline()

    job = run_job(
        world,
        {"revision_of_timeline_id": str(first.id), "campaign_note": "ghi chú mới"},
        Planning(),
    )
    assert job.status is JobStatus.SUCCEEDED, job.last_error
    assert calls == [(None, {"scope": DraftScope(note="ghi chú mới"), "video_format": "kitchen"})]


@pytest.mark.parametrize(
    "stored",
    [
        {"mode": "pick", "source_ids": ["not-a-uuid"]},
        {"mode": "mixed", "source_ids": None, "fresh_ids": ["x"]},
        {"mode": "pick", "source_ids": "abc"},
        {"mode": "pick"},
        {"mode": "pick", "source_ids": None},
        {"mode": "new", "source_ids": [], "days": "7"},
        {"mode": "new", "source_ids": [], "days": True},
        {"mode": "new", "source_ids": [], "days": 0},
        {"mode": "dance"},
        "pick",
    ],
)
def test_a_broken_stored_clip_source_is_a_plain_error(world: World, stored: Any) -> None:
    world.scenes(40)
    client = FakeClaudeClient(concepts_for, timeline_for)
    service = world.service(client)
    service.create_draft(ContentPillar.FOOD_CRAVING, scope=DraftScope(note="ghi chú"))
    idea = proposed_idea(world)
    with world.factory() as session:
        row = session.get(Concept, idea.id)
        assert row is not None
        row.data = {**(row.data or {}), "_scope": stored}
        session.commit()
    with pytest.raises(PlanningError, match="Nguồn clip đã lưu của ý tưởng này bị hỏng"):
        service.script_existing_concept(idea.id)


@pytest.mark.parametrize(
    ("source_scope", "words"),
    [
        ("pick", "Nguồn clip gửi lên không hợp lệ"),
        (["new"], "Nguồn clip gửi lên không hợp lệ"),
        ({"mode": "new", "days": True}, "Số ngày tính clip mới không hợp lệ"),
        ({"mode": "new", "days": "7"}, "Số ngày tính clip mới không hợp lệ"),
        ({"mode": "pick", "source_ids": ["nope"]}, "Danh sách clip đã chọn không hợp lệ"),
    ],
)
def test_a_bad_source_scope_payload_is_a_plain_error(
    world: World, source_scope: Any, words: str
) -> None:
    class Planning:
        def build_scope(self, **kwargs: Any) -> DraftScope:
            raise AssertionError("must not build a scope")

        def create_draft(self, pillar: Any, **kwargs: Any) -> FakeTimeline:
            raise AssertionError("must not plan")

    job = run_job(world, {"source_scope": source_scope}, Planning())
    assert job.status is JobStatus.FAILED
    assert words in (job.last_error or "")
