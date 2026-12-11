import random
import re
import uuid
from collections import Counter
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker
from tests.fakes.claude import FakeClaudeClient, block
from tests.fakes.intelligence import FakeEmbedder
from tests.helpers.brand import seed_snapshot
from tests.helpers.planning import build_draft, concept_batch
from tests.helpers.scenes import (
    add_scene,
    add_source,
    keyframe,
    make_factory,
    make_settings,
    quality,
)

from vian_studio.api.schemas import error_code_of
from vian_studio.brand.evidence import EvidenceResolver
from vian_studio.config import Settings
from vian_studio.domain.enums import (
    AiRunStatus,
    BrandSnapshotStatus,
    ConceptStatus,
    ContentPillar,
    EvidenceStatus,
    JobKind,
    JobStatus,
    RenderStatus,
    ReviewDecision,
    ScriptStatus,
    TimelineValidationStatus,
)
from vian_studio.intelligence.indexing import SceneIndexer
from vian_studio.intelligence.scene_search import SceneSearchService
from vian_studio.jobs.runner import JobRunner
from vian_studio.jobs.service import JobService
from vian_studio.models import (
    AiRun,
    BrandSnapshot,
    Concept,
    Job,
    MenuItem,
    RenderJob,
    Review,
    SceneUsage,
    Script,
    SourceVideo,
    Timeline,
)
from vian_studio.planning.claude_client import ClaudeRequest, ClaudeUsageLimitError
from vian_studio.planning.prompts import (
    CONCEPT_PROMPT_VERSION,
    TIMELINE_PROMPT_VERSION,
    UNTRUSTED_DATA_RULE,
    EditorialQcRequest,
)
from vian_studio.planning.schemas import EditorialQcResult
from vian_studio.planning.service import (
    INVALID_OUTPUT_NOTICES,
    ClaudeInvalidOutputError,
    ClaudePlanner,
    DraftScope,
    MenuNotApprovedError,
    PillarSelector,
    PlanningError,
    PlanningService,
    make_concept_generate_handler,
)

NOW = datetime(2026, 10, 28, 12, 0, tzinfo=UTC)
CAPTIONS = (
    "mâm cơm gia đình quây quần",
    "muôi múc canh chua nóng hổi",
    "niêu cá kho tộ sánh nước màu",
    "thực khách cười vui vẻ",
    "không gian gỗ nhiều cây xanh",
    "thịt nướng than hoa khói thơm",
)
MENU = [("Cá kho tộ", []), ("Thịt kho tàu", [])]


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return make_settings(tmp_path, planning_seed=7, claude_max_images=12)


@pytest.fixture
def factory(settings: Settings) -> sessionmaker[Session]:
    return make_factory(settings)


@pytest.fixture
def embedder() -> FakeEmbedder:
    return FakeEmbedder()


class World:
    def __init__(
        self, settings: Settings, factory: sessionmaker[Session], embedder: FakeEmbedder
    ) -> None:
        self.settings, self.factory, self.embedder = settings, factory, embedder
        self.indexer = SceneIndexer(settings, factory, embedder=embedder)
        self.sources = [
            add_source(settings, factory, published_at=NOW - timedelta(days=5 + i))
            for i in range(4)
        ]
        self.scene_ids: list[uuid.UUID] = []
        self.blocked: list[uuid.UUID] = []
        self.menu_ids = seed_snapshot(factory, MENU)[1]
        self._count = 0

    def scenes(self, count: int, *, blocked: bool = False, transcript: str | None = None) -> None:
        for _ in range(count):
            index = self._count
            self._count += 1
            source = self.sources[index % len(self.sources)]
            scene_id = add_scene(
                self.settings,
                self.factory,
                source,
                start_ms=index * 10_000,
                end_ms=index * 10_000 + 6000,
                scores=quality(blocked=blocked),
                transcript=transcript,
            )
            self.embedder.caption(
                keyframe(self.settings, scene_id), CAPTIONS[index % len(CAPTIONS)]
            )
            (self.blocked if blocked else self.scene_ids).append(scene_id)
        for source in self.sources:
            self.indexer.index_source(source)

    def service(self, client: FakeClaudeClient, *, seed: int = 7) -> PlanningService:
        return PlanningService(
            self.settings,
            self.factory,
            ClaudePlanner(client, self.settings),
            SceneSearchService(self.settings, self.factory, self.embedder, now=lambda: NOW),
            EvidenceResolver(self.settings, self.factory),
            rng=random.Random(seed),
            now=lambda: NOW,
        )


@pytest.fixture
def world(settings: Settings, factory: sessionmaker[Session], embedder: FakeEmbedder) -> World:
    return World(settings, factory, embedder)


# ---- fake Claude responders ------------------------------------------------------------------


def concepts_for(request: ClaudeRequest) -> dict[str, Any]:
    assert request.purpose == "concept_generate"
    return concept_batch(block(request, "request")["pillar"])


def timeline_for(request: ClaudeRequest, **kwargs: Any) -> dict[str, Any]:
    """A fake Claude that follows the prompt: the concept's format, and scenes the 5 latest
    drafts used least (ties: shortlist order)."""
    assert request.purpose == "timeline_build"
    shortlist = block(request, "shortlist")
    concept = block(request, "concept")
    from vian_studio.planning.schemas import SceneBounds

    bounds = {
        s["scene_id"]: SceneBounds(s["start_ms"], s["end_ms"], s["source_video_id"])
        for s in shortlist
    }
    try:
        recent = block(request, "recent_timelines")[:5]
    except KeyError:
        recent = []
    used = Counter(scene_id for item in recent for scene_id in item.get("scene_ids", []))
    order = {scene_id: index for index, scene_id in enumerate(bounds)}
    kwargs.setdefault("scene_ids", sorted(bounds, key=lambda s: (used[s], order[s])))
    return build_draft(
        concept["pillar"],
        bounds,
        concept_id=concept["concept_id"],
        video_format=concept.get("format"),
        **kwargs,
    )


def happy_client() -> FakeClaudeClient:
    return FakeClaudeClient(concepts_for, timeline_for)


# ---- pillar mix ------------------------------------------------------------------------------


def test_pillar_selector_converges_to_65_35_deterministically() -> None:
    weights = {ContentPillar.FOOD_CRAVING: 0.65, ContentPillar.BRAND_STORY: 0.35}
    history: list[ContentPillar] = []
    for _ in range(20):
        history.append(PillarSelector(weights, random.Random(1)).choose(history))
    assert Counter(history) == {ContentPillar.FOOD_CRAVING: 13, ContentPillar.BRAND_STORY: 7}

    def run(seed: int) -> list[ContentPillar]:
        selector = PillarSelector(
            {ContentPillar.FOOD_CRAVING: 0.5, ContentPillar.BRAND_STORY: 0.5}, random.Random(seed)
        )
        picks: list[ContentPillar] = []
        for _ in range(10):
            picks.append(selector.choose(picks))
        return picks

    assert run(3) == run(3)
    assert Counter(run(3)) == {ContentPillar.FOOD_CRAVING: 5, ContentPillar.BRAND_STORY: 5}


def test_pillar_selector_ranked_puts_the_choice_first_then_by_deficit() -> None:
    food, brand = ContentPillar.FOOD_CRAVING, ContentPillar.BRAND_STORY
    selector = PillarSelector({food: 0.65, brand: 0.35}, random.Random(1))
    assert selector.ranked([]) == [food, brand]  # empty history: the bigger quota first
    # three food drafts, no brand: brand has the larger deficit and leads
    assert selector.ranked([food, food, food]) == [brand, food]
    assert selector.ranked([food, food, food])[0] == selector.choose([food, food, food])
    # history of unknown pillars (e.g. trend) is ignored
    assert selector.ranked([ContentPillar.TREND, ContentPillar.TREND]) == [food, brand]
    # three pillars: the rest follow by decreasing deficit, ties by name
    three = PillarSelector({food: 0.5, brand: 0.3, ContentPillar.TREND: 0.2}, random.Random(1))
    assert three.ranked([food, food]) == [brand, ContentPillar.TREND, food]


def test_pillar_weights_come_from_settings_and_exclude_trend(world: World) -> None:
    service = world.service(happy_client())
    assert service.pillar_weights() == {
        ContentPillar.FOOD_CRAVING: 0.65,
        ContentPillar.BRAND_STORY: 0.35,
    }


def test_create_draft_feeds_the_65_35_selection_into_the_concept_request(world: World) -> None:
    world.scenes(12)
    client = FakeClaudeClient(concepts_for, timeline_for, concepts_for, timeline_for)
    service = world.service(client)

    first = service.create_draft()
    second = service.create_draft()

    request_block = block(client.requests[0], "request")
    assert request_block["pillar"] == "food_craving"
    assert request_block["pillar_mix"] == {"food_craving": 0.65, "brand_story": 0.35}
    assert request_block["recent_pillars"] == []
    assert first.data["pillar"] == "food_craving"
    # One food draft exists, so the next pick is brand_story (deficit 0.70 vs 0.30).
    assert block(client.requests[2], "request")["recent_pillars"] == ["food_craving"]
    assert second.data["pillar"] == "brand_story"
    assert first.validation_report is not None
    assert first.validation_report["pillar_selection"]["weights"] == {
        "food_craving": 0.65,
        "brand_story": 0.35,
    }


def test_no_approved_menu_means_no_draft_and_no_claude_call(world: World) -> None:
    world.scenes(12)
    with world.factory() as session:
        for snapshot in session.scalars(select(BrandSnapshot)):
            snapshot.status = BrandSnapshotStatus.SUPERSEDED
        session.commit()
    client = FakeClaudeClient(concepts_for, timeline_for)
    with pytest.raises(MenuNotApprovedError, match="import_menu"):
        world.service(client).create_draft()
    assert client.requests == []


# ---- audio policy ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("mode", "music", "expected"),
    [
        ("mute", "11111111-1111-4111-8111-111111111111", "BỊ TẮT"),
        ("keep", None, "được giữ khi keep_source_audio=true"),
    ],
)
def test_planner_prompts_carry_the_configured_audio_policy(
    tmp_path: Path,
    embedder: FakeEmbedder,
    mode: str,
    music: str | None,
    expected: str,
) -> None:
    settings = make_settings(
        tmp_path,
        planning_seed=7,
        claude_max_images=12,
        render_source_audio=mode,
        render_music_asset_id=music,
    )
    world = World(settings, make_factory(settings), embedder)
    world.scenes(12)
    client = happy_client()
    world.service(client).create_draft(ContentPillar.FOOD_CRAVING)
    for request in client.requests:
        assert expected in request.prompt
    assert ("nhạc nền chung" in client.requests[0].prompt) is (mode == "mute")


# ---- shortlist -------------------------------------------------------------------------------


def test_shortlist_is_capped_at_60_eligible_scenes(world: World) -> None:
    world.scenes(70)
    world.scenes(3, blocked=True)
    client = happy_client()
    world.service(client).create_draft(ContentPillar.FOOD_CRAVING)

    shortlist = block(client.requests[1], "shortlist")
    ids = [uuid.UUID(s["scene_id"]) for s in shortlist]
    assert len(ids) == 60
    assert len(set(ids)) == 60
    assert set(ids) <= set(world.scene_ids)
    assert not set(ids) & set(world.blocked)
    # Only resized keyframes of the top scenes are attached, never video files.
    images = client.requests[1].images
    assert 0 < len(images) <= world.settings.claude_max_images
    assert all(path.suffix == ".webp" for path in images)
    assert all(path.is_relative_to(world.settings.data_root.resolve()) for path in images)


def test_shortlist_has_at_least_30_scenes_when_available(world: World) -> None:
    world.scenes(35)
    client = happy_client()
    world.service(client).create_draft(ContentPillar.BRAND_STORY)
    assert len(block(client.requests[1], "shortlist")) == 35


def test_concept_without_enough_real_scenes_is_dropped(
    world: World, settings: Settings, factory: sessionmaker[Session]
) -> None:
    world.scenes(5)
    client = FakeClaudeClient(concepts_for)
    with pytest.raises(Exception, match="tìm được đủ cảnh phù hợp"):
        world.service(client).create_draft(ContentPillar.FOOD_CRAVING)
    assert client.remaining == 0 and len(client.requests) == 1  # no timeline call
    with factory() as session:
        statuses = {c.status for c in session.scalars(select(Concept))}
    assert statuses == {ConceptStatus.ARCHIVED}


def test_no_concept_with_enough_scenes_is_explained_in_plain_words(world: World) -> None:
    world.scenes(5)
    client = FakeClaudeClient(concepts_for)
    with pytest.raises(PlanningError) as excinfo:
        world.service(client).create_draft(ContentPillar.FOOD_CRAVING)
    assert str(excinfo.value) == (
        "Chưa có ý tưởng nào theo kiểu “Kể chuyện món” tìm được đủ cảnh phù hợp (có 5, cần 8). "
        "Nhập hoặc phân tích thêm clip."
    )
    # the job keeps the same words for staff
    runner = JobRunner(world.settings, world.factory)
    runner.register(
        JobKind.CONCEPT_GENERATE,
        make_concept_generate_handler(lambda _ctx: world.service(FakeClaudeClient(concepts_for))),
    )
    job = JobService(world.factory).enqueue(
        JobKind.CONCEPT_GENERATE, {"pillar": "food_craving"}, dedupe_key="short"
    )
    assert runner.run_once()
    with world.factory() as session:
        done = session.get(Job, job.id)
        assert done is not None and done.status is JobStatus.FAILED
        assert (done.last_error or "").startswith("Chưa có ý tưởng nào theo kiểu “Kể chuyện món”")


# ---- negative feedback -----------------------------------------------------------------------


def seed_rejection(world: World, scene_ids: list[uuid.UUID]) -> tuple[uuid.UUID, uuid.UUID]:
    with world.factory() as session:
        rejected = Concept(
            pillar=ContentPillar.FOOD_CRAVING,
            prompt_version="concept-v0",
            summary="Concept bị từ chối: quay lại quầy bar",
            status=ConceptStatus.REJECTED,
        )
        old = Concept(
            pillar=ContentPillar.FOOD_CRAVING, prompt_version="concept-v0", summary="Concept cũ"
        )
        script = Script(concept=old, version=1, hook="Hook cũ bị chê", body="b", caption="c")
        timeline = Timeline(
            script=script,
            schema_version="1.0",
            data={
                "hook": "Hook cũ bị chê",
                "title": "Video bị từ chối",
                "tracks": {"video": [{"scene_id": str(s)} for s in scene_ids]},
            },
        )
        render = RenderJob(timeline=timeline)
        session.add_all([rejected, render])
        session.flush()
        session.add(
            Review(
                render_id=render.id,
                reviewer="staff",
                decision=ReviewDecision.REJECTED,
                notes="Lặp cảnh quá nhiều",
            )
        )
        session.commit()
        return rejected.id, render.id


def test_recent_rejected_concepts_and_scenes_are_negative_feedback(world: World) -> None:
    world.scenes(40)
    rejected_scenes = world.scene_ids[:3]
    rejected_concept, _ = seed_rejection(world, rejected_scenes)
    client = happy_client()
    world.service(client).create_draft(ContentPillar.FOOD_CRAVING)

    concept_feedback = block(client.requests[0], "negative_feedback")
    kinds = {item["kind"] for item in concept_feedback}
    assert kinds == {"rejected_concept", "rejected_render"}
    concept_item = next(i for i in concept_feedback if i["kind"] == "rejected_concept")
    assert concept_item["concept_id"] == str(rejected_concept)
    assert "quầy bar" in concept_item["summary"]
    render_item = next(i for i in concept_feedback if i["kind"] == "rejected_render")
    assert render_item["hook"] == "Hook cũ bị chê"
    assert render_item["notes"] == "Lặp cảnh quá nhiều"
    # The prompt shows the words, not the ids: the rejected scenes are flagged in the shortlist.
    assert "scene_ids" not in render_item and "render_id" not in render_item

    timeline_feedback = block(client.requests[1], "negative_feedback")
    assert {item["kind"] for item in timeline_feedback} == kinds
    flagged = {
        s["scene_id"]
        for s in block(client.requests[1], "shortlist")
        if s.get("previously_rejected")
    }
    assert flagged == {str(s) for s in rejected_scenes} & {
        s["scene_id"] for s in block(client.requests[1], "shortlist")
    }
    assert flagged  # rejected scenes are still eligible, but flagged
    # Untrusted transcripts/feedback are fenced; the rule is in the system prompt.
    assert UNTRUSTED_DATA_RULE in client.requests[0].system


@pytest.mark.parametrize(
    ("status", "excluded"),
    [(RenderStatus.APPROVED, True), (RenderStatus.AWAITING_HUMAN_REVIEW, False)],
)
def test_only_scenes_of_the_previous_approved_export_are_excluded(
    world: World, status: RenderStatus, excluded: bool
) -> None:
    world.scenes(40)
    client = FakeClaudeClient(concepts_for, timeline_for, concepts_for, timeline_for)
    service = world.service(client)
    first = service.create_draft(ContentPillar.FOOD_CRAVING)
    used = [uuid.UUID(c["scene_id"]) for c in first.data["tracks"]["video"]]
    with world.factory() as session:
        render = RenderJob(timeline_id=first.id, status=status, status_changed_at=NOW)
        session.add(render)
        session.flush()
        for scene_id in used:
            session.add(
                SceneUsage(scene_id=scene_id, render_id=render.id, used_at=NOW, duration_ms=1000)
            )
        session.commit()
    service.create_draft(ContentPillar.FOOD_CRAVING)
    shortlist = {uuid.UUID(s["scene_id"]) for s in block(client.requests[3], "shortlist")}
    assert bool(shortlist & set(used)) is not excluded
    usage = block(client.requests[2], "scene_usage")
    assert {u["scene_id"] for u in usage} == {str(s) for s in used}


# ---- persistence -----------------------------------------------------------------------------


def test_draft_persists_prompt_model_and_input_hash(
    world: World, factory: sessionmaker[Session]
) -> None:
    world.scenes(40)
    client = happy_client()
    timeline = world.service(client).create_draft(ContentPillar.FOOD_CRAVING)

    assert timeline.validation_status is TimelineValidationStatus.VALID
    report = timeline.validation_report
    assert report is not None
    assert report["prompt_version"] == TIMELINE_PROMPT_VERSION
    assert report["model"] == "fake-claude-1"
    assert len(report["input_hash"]) == 64
    assert len(report["shortlist"]) == 40
    with factory() as session:
        runs = list(session.scalars(select(AiRun).order_by(AiRun.created_at)))
        assert [r.purpose for r in runs] == ["concept_generate", "timeline_build"]
        assert [r.prompt_version for r in runs] == [CONCEPT_PROMPT_VERSION, TIMELINE_PROMPT_VERSION]
        assert all(r.result_status is AiRunStatus.SUCCEEDED for r in runs)
        assert all(r.provider == "fake" and r.model == "fake-claude-1" for r in runs)
        assert runs[1].input_hash == report["input_hash"]
        assert str(runs[1].id) == report["ai_run_id"]
        assert runs[1].usage["output_tokens"] > 0
        # Hashes and usage only: the prompt itself is never stored.
        assert all("Mâm cơm" not in str(r.usage) and r.error is None for r in runs)

        script = session.get(Script, timeline.script_id)
        assert script is not None
        assert script.status is ScriptStatus.DRAFT
        assert script.hook == timeline.data["hook"]
        concept = session.get(Concept, script.concept_id)
        assert concept is not None
        assert concept.status is ConceptStatus.VALIDATED
        assert concept.prompt_version == CONCEPT_PROMPT_VERSION
        assert timeline.data["concept_id"] == str(concept.id)
        others = list(session.scalars(select(Concept).where(Concept.id != concept.id)))
        assert len(others) == 2 and {c.status for c in others} == {ConceptStatus.PROPOSED}


def test_an_unscripted_idea_can_be_scripted_later_without_asking_for_new_concepts(
    world: World, factory: sessionmaker[Session]
) -> None:
    world.scenes(40)
    client = happy_client()
    service = world.service(client)
    first = service.create_draft(ContentPillar.FOOD_CRAVING)
    with factory() as session:
        proposed = list(
            session.scalars(select(Concept).where(Concept.status == ConceptStatus.PROPOSED))
        )
    assert len(proposed) == 2
    requests_before = len(client.requests)
    client.queue(timeline_for)  # the one timeline call the scripting is allowed to make

    second = service.script_existing_concept(proposed[0].id)

    assert second.id != first.id
    assert second.data["concept_id"] == str(proposed[0].id)
    # Exactly one more Claude call (the timeline), none for new concepts.
    assert [r.purpose for r in client.requests[requests_before:]] == ["timeline_build"]
    with factory() as session:
        concept = session.get(Concept, proposed[0].id)
        assert concept is not None and concept.status is ConceptStatus.VALIDATED
        other = session.get(Concept, proposed[1].id)
        assert other is not None and other.status is ConceptStatus.PROPOSED
    # A scripted idea cannot be scripted again, and an unknown one is refused.
    with pytest.raises(PlanningError):
        service.script_existing_concept(proposed[0].id)
    with pytest.raises(PlanningError):
        service.script_existing_concept(uuid.uuid4())


def test_scripting_an_idea_needs_an_approved_menu(
    world: World, factory: sessionmaker[Session]
) -> None:
    world.scenes(40)
    service = world.service(happy_client())
    service.create_draft(ContentPillar.FOOD_CRAVING)
    with factory() as session:
        proposed = session.scalars(
            select(Concept).where(Concept.status == ConceptStatus.PROPOSED)
        ).first()
        assert proposed is not None
        concept_id = proposed.id
        for item in session.scalars(select(MenuItem)):
            session.delete(item)
        session.commit()
    with pytest.raises(MenuNotApprovedError):
        service.script_existing_concept(concept_id)


def test_concept_rows_keep_the_full_payload_not_just_the_summary(
    world: World, factory: sessionmaker[Session]
) -> None:
    world.scenes(40)

    def concepts_naming_a_format(request: ClaudeRequest) -> dict[str, Any]:
        # Claude names the first offered format, so the stored row is exactly the answer
        # (a concept naming none is stored with that default).
        batch = concepts_for(request)
        for item in batch["concepts"]:
            item["format"] = block(request, "format_options")[0]["key"]
        return batch

    client = FakeClaudeClient(concepts_naming_a_format, timeline_for)
    world.service(client).create_draft(ContentPillar.FOOD_CRAVING)
    answered = concepts_naming_a_format(client.requests[0])["concepts"]
    with factory() as session:
        rows = list(session.scalars(select(Concept).order_by(Concept.created_at, Concept.id)))
    stored = sorted((row.data or {} for row in rows), key=lambda d: d["title"])
    assert stored == sorted(answered, key=lambda d: d["title"])
    assert all(
        {"angle", "scene_queries", "dish_focus", "novelty_note", "human_review", "pillar"}
        <= d.keys()
        for d in stored
    )
    # the readable summary stays as before
    assert all(row.summary.startswith(row.data["title"]) for row in rows if row.data)


def test_input_hash_is_stable_for_identical_input_and_tracks_changes(tmp_path: Path) -> None:
    from vian_studio.planning.service import input_hash

    req = ClaudeRequest(
        purpose="p", prompt_version="v1", system="s", prompt="mâm cơm", schema={"type": "object"}
    )
    same = ClaudeRequest(
        purpose="p", prompt_version="v1", system="s", prompt="mâm cơm", schema={"type": "object"}
    )
    assert input_hash(req, "m") == input_hash(same, "m")
    assert len(input_hash(req, "m")) == 64
    assert input_hash(req, "m") != input_hash(req, "other-model")
    changed = ClaudeRequest(
        purpose="p", prompt_version="v2", system="s", prompt="mâm cơm", schema={"type": "object"}
    )
    assert input_hash(req, "m") != input_hash(changed, "m")
    image = tmp_path / "k.jpg"
    image.write_bytes(b"one")
    with_image = ClaudeRequest(
        purpose="p", prompt_version="v1", system="s", prompt="x", schema={}, images=(image,)
    )
    before = input_hash(with_image, "m")
    image.write_bytes(b"two")
    assert input_hash(with_image, "m") != before


# ---- one repair attempt ----------------------------------------------------------------------


def test_invalid_json_gets_exactly_one_repair_attempt(
    world: World, factory: sessionmaker[Session]
) -> None:
    world.scenes(20)
    client = FakeClaudeClient(concepts_for, "{not json", timeline_for)
    timeline = world.service(client).create_draft(ContentPillar.FOOD_CRAVING)
    assert timeline.validation_status is TimelineValidationStatus.VALID
    assert [r.purpose for r in client.requests] == [
        "concept_generate",
        "timeline_build",
        "timeline_build",
    ]
    repair = client.requests[2]
    assert "not valid JSON" in repair.prompt
    assert "{not json" in repair.prompt
    with factory() as session:
        runs = session.scalars(select(AiRun).where(AiRun.purpose == "timeline_build")).all()
        statuses = [r.result_status for r in sorted(runs, key=lambda r: r.usage["attempt"])]
    assert statuses == [AiRunStatus.INVALID_OUTPUT, AiRunStatus.SUCCEEDED]


def test_second_invalid_answer_is_a_terminal_error(
    world: World, factory: sessionmaker[Session]
) -> None:
    world.scenes(20)

    def unknown_scene(request: ClaudeRequest) -> dict[str, Any]:
        data = timeline_for(request)
        data["timeline"]["tracks"]["video"][0]["scene_id"] = "scene-invented"
        data["beats"][0]["scene_ids"] = ["scene-invented"]
        return data

    client = FakeClaudeClient(concepts_for, unknown_scene, unknown_scene, timeline_for)
    with pytest.raises(ClaudeInvalidOutputError) as excinfo:
        world.service(client).create_draft(ContentPillar.FOOD_CRAVING)
    from vian_studio.jobs.schemas import JobError, RetryableJobError

    assert isinstance(excinfo.value, JobError)
    assert not isinstance(excinfo.value, RetryableJobError)
    assert client.remaining == 1  # exactly one repair, never a third call
    assert "unknown scene_id 'scene-invented'" in client.requests[2].prompt
    with factory() as session:
        assert session.scalars(select(Timeline)).all() == []
        timeline_runs = list(
            session.scalars(select(AiRun).where(AiRun.purpose == "timeline_build"))
        )
        concepts = list(session.scalars(select(Concept)))
    assert [r.result_status for r in timeline_runs] == [AiRunStatus.INVALID_OUTPUT] * 2
    assert all(r.error for r in timeline_runs)
    assert ConceptStatus.SCRIPTING not in {c.status for c in concepts}


def test_transport_errors_are_recorded_and_propagate(
    world: World, factory: sessionmaker[Session]
) -> None:
    world.scenes(20)
    client = FakeClaudeClient(ClaudeUsageLimitError("Claude usage limit reached; retry later"))
    with pytest.raises(ClaudeUsageLimitError):
        world.service(client).create_draft(ContentPillar.FOOD_CRAVING)
    with factory() as session:
        [run] = session.scalars(select(AiRun)).all()
    assert run.result_status is AiRunStatus.FAILED
    assert run.error is not None and "usage limit" in run.error


# ---- dish names ------------------------------------------------------------------------------


def dish_timeline(*, human_review: bool, name: str = "Cá kho tộ") -> Any:
    def respond(request: ClaudeRequest) -> dict[str, Any]:
        shortlist = block(request, "shortlist")
        texted = next(s for s in shortlist if s["transcript"])
        claim = {
            "text": f"Món {name}",
            "kind": "dish_name",
            "dish_name": name,
            "evidence": [{"kind": "scene_text", "ref": texted["scene_id"]}],
            "human_review": human_review,
        }
        return timeline_for(request, claims=[claim], hook=f"{name} nóng hổi đây")

    return respond


def test_conflicting_dish_name_is_blocked_after_one_repair(world: World) -> None:
    world.scenes(20, transcript="Thịt kho tàu")
    client = FakeClaudeClient(
        concepts_for, dish_timeline(human_review=False), dish_timeline(human_review=False)
    )
    with pytest.raises(ClaudeInvalidOutputError, match="conflict"):
        world.service(client).create_draft(ContentPillar.FOOD_CRAVING)
    assert "omit the dish name or set human_review" in client.requests[2].prompt


def test_conflicting_dish_name_marked_for_review_goes_to_human_review(
    world: World, factory: sessionmaker[Session]
) -> None:
    world.scenes(20, transcript="Thịt kho tàu")
    client = FakeClaudeClient(
        concepts_for, dish_timeline(human_review=True), dish_timeline(human_review=True)
    )
    timeline = world.service(client).create_draft(ContentPillar.FOOD_CRAVING)
    assert timeline.validation_status is TimelineValidationStatus.HUMAN_REVIEW
    assert timeline.validation_report is not None
    [claim] = timeline.validation_report["claims"]
    assert claim["status"] == "conflict" and claim["needs_review"] is True
    with factory() as session:
        script = session.get(Script, timeline.script_id)
        assert script is not None and script.status is ScriptStatus.HUMAN_REVIEW


def test_verified_dish_name_passes(world: World) -> None:
    world.scenes(20, transcript="Cá kho tộ nóng hổi")
    client = FakeClaudeClient(concepts_for, dish_timeline(human_review=False))
    timeline = world.service(client).create_draft(ContentPillar.FOOD_CRAVING)
    assert timeline.validation_status is TimelineValidationStatus.VALID
    assert timeline.validation_report is not None
    [claim] = timeline.validation_report["claims"]
    assert claim["status"] == "verified" and claim["canonical_name"] == "Cá kho tộ"
    evidence = block(client.requests[1], "evidence")
    # Only the dish the clips name is offered; the menu's other dishes stay out of the prompt.
    assert {m["name"] for m in evidence["menu_items"]} == {"Cá kho tộ"}


def test_unverified_flagged_dish_is_repaired_by_dropping_the_name(
    world: World, factory: sessionmaker[Session]
) -> None:
    world.scenes(20, transcript="Thịt kho tàu")  # the clips say "Thịt kho tàu", not "Cá kho tộ"
    client = FakeClaudeClient(concepts_for, dish_timeline(human_review=True), timeline_for)
    timeline = world.service(client).create_draft(ContentPillar.FOOD_CRAVING)

    assert len(client.requests) == 3  # concepts, timeline, ONE repair
    repair = client.requests[2].prompt
    errors = block(client.requests[2], "errors")
    assert any("'Cá kho tộ'" in e and "conflict" in e for e in errors)
    assert "remove or replace the dish name" in repair
    assert "candidate scenes" in repair
    assert timeline.validation_status is TimelineValidationStatus.VALID
    assert timeline.data["claims"] == []
    assert timeline.validation_report is not None
    assert timeline.validation_report["human_review_reasons"] == []
    with factory() as session:
        runs = list(
            session.scalars(
                select(AiRun).where(AiRun.purpose == "timeline_build").order_by(AiRun.created_at)
            )
        )
    assert sorted(r.result_status.value for r in runs) == ["invalid_output", "succeeded"]


def test_dish_still_unverified_after_repair_is_saved_as_human_review_with_the_reason(
    world: World,
) -> None:
    world.scenes(20, transcript="Thịt kho tàu")
    flagged = dish_timeline(human_review=True)
    client = FakeClaudeClient(concepts_for, flagged, flagged)
    timeline = world.service(client).create_draft(ContentPillar.FOOD_CRAVING)

    assert len(client.requests) == 3 and client.remaining == 0
    assert timeline.validation_status is TimelineValidationStatus.HUMAN_REVIEW
    assert timeline.validation_report is not None
    [reason] = timeline.validation_report["human_review_reasons"]
    assert "Cá kho tộ" in reason and "conflict" in reason and "repair" in reason


def test_broken_repair_keeps_the_first_usable_draft_for_human_review(world: World) -> None:
    world.scenes(20, transcript="Thịt kho tàu")
    broken = "not json at all"
    client = FakeClaudeClient(concepts_for, dish_timeline(human_review=True), broken)
    timeline = world.service(client).create_draft(ContentPillar.FOOD_CRAVING)

    assert timeline.validation_status is TimelineValidationStatus.HUMAN_REVIEW
    assert timeline.validation_report is not None
    assert timeline.validation_report["human_review_reasons"]
    assert timeline.data["claims"][0]["dish_name"] == "Cá kho tộ"


def test_usage_limit_on_the_repair_keeps_the_valid_first_draft(
    world: World, factory: sessionmaker[Session]
) -> None:
    world.scenes(20, transcript="Thịt kho tàu")
    client = FakeClaudeClient(
        concepts_for,
        dish_timeline(human_review=True),
        ClaudeUsageLimitError("Claude usage limit reached; retry later"),
    )
    timeline = world.service(client).create_draft(ContentPillar.FOOD_CRAVING)

    assert timeline.validation_status is TimelineValidationStatus.HUMAN_REVIEW
    assert timeline.validation_report is not None
    assert timeline.validation_report["human_review_reasons"]
    assert timeline.data["claims"][0]["dish_name"] == "Cá kho tộ"
    with factory() as session:
        runs = list(
            session.scalars(
                select(AiRun).where(AiRun.purpose == "timeline_build").order_by(AiRun.created_at)
            )
        )
        concept = session.scalars(select(Concept)).first()
    assert sorted(r.result_status.value for r in runs) == ["failed", "invalid_output"]
    assert concept is not None and concept.status is not ConceptStatus.PROPOSED


def test_usage_limit_on_the_first_attempt_still_propagates(world: World) -> None:
    world.scenes(20)
    client = FakeClaudeClient(
        concepts_for, ClaudeUsageLimitError("Claude usage limit reached; retry later")
    )
    with pytest.raises(ClaudeUsageLimitError):
        world.service(client).create_draft(ContentPillar.FOOD_CRAVING)


def test_report_points_at_the_attempt_that_produced_the_kept_draft(
    world: World, factory: sessionmaker[Session]
) -> None:
    world.scenes(20, transcript="Thịt kho tàu")
    client = FakeClaudeClient(concepts_for, dish_timeline(human_review=True), "not json at all")
    timeline = world.service(client).create_draft(ContentPillar.FOOD_CRAVING)

    report = timeline.validation_report
    assert report is not None
    assert report["attempts"] == 2 and report["kept_attempt"] == 1
    with factory() as session:
        runs = list(
            session.scalars(
                select(AiRun).where(AiRun.purpose == "timeline_build").order_by(AiRun.created_at)
            )
        )
    first = next(r for r in runs if r.usage["attempt"] == 1)
    assert report["ai_run_id"] == str(first.id)
    assert report["input_hash"] == first.input_hash


def test_kept_attempt_is_the_recorded_attempt_not_a_list_position(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    from vian_studio.planning.service import AiRunRecord

    world.scenes(20, transcript="Thịt kho tàu")
    client = FakeClaudeClient(concepts_for, dish_timeline(human_review=True), "not json at all")
    service = world.service(client)
    take_runs = service.planner.take_runs

    def with_stray_record() -> list[AiRunRecord]:
        stray = AiRunRecord("p", "m", "other", "v", "h", {}, 0.0, AiRunStatus.SUCCEEDED)
        return [stray, *take_runs()]  # something else ahead of the timeline attempts

    monkeypatch.setattr(service.planner, "take_runs", with_stray_record)
    timeline = service.create_draft(ContentPillar.FOOD_CRAVING)
    report = timeline.validation_report
    assert report is not None and report["kept_attempt"] == 1
    assert report["input_hash"] != "h" and report["provider"] == "fake"


def test_the_kept_run_is_cleared_by_every_call(world: World) -> None:
    from pydantic import BaseModel

    from vian_studio.planning.schemas import PlanningContext

    class Answer(BaseModel):
        ok: bool

    client = FakeClaudeClient({"ok": True}, ClaudeUsageLimitError("limit"))
    planner = world.service(client).planner

    def call() -> Answer:
        return planner._structured(
            Answer,
            PlanningContext(pillar=ContentPillar.FOOD_CRAVING),
            purpose="timeline_build",
            prompt_version="v",
            prompt="p",
            images=(),
            model=None,
        )

    call()
    assert planner.kept_run_id is not None
    with pytest.raises(ClaudeUsageLimitError):
        call()
    assert planner.kept_run_id is None  # not the stale id of the previous call


def test_report_points_at_the_repair_when_the_repair_is_kept(
    world: World, factory: sessionmaker[Session]
) -> None:
    world.scenes(20, transcript="Thịt kho tàu")
    client = FakeClaudeClient(concepts_for, dish_timeline(human_review=True), timeline_for)
    timeline = world.service(client).create_draft(ContentPillar.FOOD_CRAVING)

    report = timeline.validation_report
    assert report is not None
    assert report["attempts"] == 2 and report["kept_attempt"] == 2
    with factory() as session:
        second = next(
            r
            for r in session.scalars(select(AiRun).where(AiRun.purpose == "timeline_build"))
            if r.usage["attempt"] == 2
        )
    assert report["ai_run_id"] == str(second.id)


def test_verified_dish_needs_no_repair(world: World) -> None:
    world.scenes(20, transcript="Cá kho tộ nóng hổi")
    client = FakeClaudeClient(concepts_for, dish_timeline(human_review=False))
    timeline = world.service(client).create_draft(ContentPillar.FOOD_CRAVING)
    assert len(client.requests) == 2
    assert timeline.validation_report is not None
    assert timeline.validation_report["human_review_reasons"] == []


# ---- job handler -----------------------------------------------------------------------------


def test_concept_generate_job_runs_the_planner(world: World) -> None:
    world.scenes(20)
    client = happy_client()
    runner = JobRunner(world.settings, world.factory)
    runner.register(
        JobKind.CONCEPT_GENERATE, make_concept_generate_handler(lambda _ctx: world.service(client))
    )
    job = JobService(world.factory).enqueue(
        JobKind.CONCEPT_GENERATE, {"pillar": "brand_story"}, dedupe_key="draft-1"
    )
    assert runner.run_once()
    with world.factory() as session:
        done = session.get(Job, job.id)
        assert done is not None
        assert done.status is JobStatus.SUCCEEDED, done.last_error
        assert done.result is not None
        timeline = session.get(Timeline, uuid.UUID(done.result["timeline_id"]))
        assert timeline is not None and timeline.data["pillar"] == "brand_story"


def test_concept_generate_job_can_plan_several_drafts_and_keeps_those_done_when_one_fails(
    world: World,
) -> None:
    class FakeTimeline:
        def __init__(self, n: int) -> None:
            self.id = uuid.UUID(int=n)
            self.data = {"pillar": "brand_story"}
            self.validation_status = TimelineValidationStatus.VALID

    calls: list[int] = []

    class FakePlanning:
        def create_draft(self, _pillar: Any) -> FakeTimeline:
            calls.append(len(calls) + 1)
            if len(calls) == 3:
                raise RuntimeError("the planner failed on the third draft")
            return FakeTimeline(len(calls))

    runner = JobRunner(world.settings, world.factory)
    runner.register(
        JobKind.CONCEPT_GENERATE, make_concept_generate_handler(lambda _ctx: FakePlanning())
    )
    job = JobService(world.factory).enqueue(
        JobKind.CONCEPT_GENERATE, {"pillar": "brand_story", "drafts": 4}, dedupe_key="drafts-4"
    )
    assert runner.run_once()
    with world.factory() as session:
        done = session.get(Job, job.id)
        assert done is not None and done.status is JobStatus.SUCCEEDED, done and done.last_error
        assert done.result is not None
        assert done.result["drafts_requested"] == 4 and done.result["drafts_planned"] == 2
        assert len(done.result["timeline_ids"]) == 2
    assert calls == [1, 2, 3]  # stopped at the failure, did not burn the fourth call


def test_concept_generate_job_rejects_trend_pillar(world: World) -> None:
    runner = JobRunner(world.settings, world.factory)
    runner.register(
        JobKind.CONCEPT_GENERATE,
        make_concept_generate_handler(lambda _ctx: world.service(FakeClaudeClient())),
    )
    job = JobService(world.factory).enqueue(
        JobKind.CONCEPT_GENERATE, {"pillar": "trend"}, dedupe_key="draft-trend"
    )
    runner.run_once()
    with world.factory() as session:
        done = session.get(Job, job.id)
        assert done is not None and done.status is JobStatus.FAILED
        assert done.last_error is not None and "pillar" in done.last_error


def long_hooks(*indexes: int) -> Any:
    """Concepts whose ideas at `indexes` have a 15-word hook (the limit is 14)."""

    def respond(request: ClaudeRequest) -> dict[str, Any]:
        data = concepts_for(request)
        for index in indexes:
            data["concepts"][index]["hook"] = " ".join(["ngon"] * 15)
        return data

    return respond


def run_concept_job(world: World, client: FakeClaudeClient) -> Job:
    runner = JobRunner(world.settings, world.factory)
    runner.register(
        JobKind.CONCEPT_GENERATE, make_concept_generate_handler(lambda _ctx: world.service(client))
    )
    job = JobService(world.factory).enqueue(
        JobKind.CONCEPT_GENERATE, {"pillar": "food_craving"}, dedupe_key="draft-hooks"
    )
    assert runner.run_once()
    with world.factory() as session:
        done = session.get(Job, job.id)
        assert done is not None
        session.expunge(done)
        return done


def test_one_idea_over_the_hook_limit_is_dropped_not_the_whole_batch(world: World) -> None:
    world.scenes(20)
    client = FakeClaudeClient(long_hooks(1), long_hooks(1), timeline_for)
    done = run_concept_job(world, client)
    assert done.status is JobStatus.SUCCEEDED, done.last_error
    assert [r.purpose for r in client.requests] == [
        "concept_generate",
        "concept_generate",
        "timeline_build",
    ]
    dropped = [{"index": 1, "title": "Ý tưởng 2", "reasons": ["hook has 15 words; at most 14"]}]
    assert done.result is not None and done.result["dropped_concepts"] == dropped
    with world.factory() as session:
        titles = sorted(c.data["title"] for c in session.scalars(select(Concept)))
        timeline = session.get(Timeline, uuid.UUID(done.result["timeline_id"]))
        assert timeline is not None and timeline.validation_report is not None
        assert timeline.validation_report["dropped_concepts"] == dropped
    assert titles == ["Ý tưởng 1", "Ý tưởng 3"]


def test_every_idea_bad_after_the_repair_fails_in_plain_words(world: World) -> None:
    world.scenes(20)
    client = FakeClaudeClient(long_hooks(0, 1, 2), long_hooks(0, 1, 2))
    done = run_concept_job(world, client)
    assert done.status is JobStatus.FAILED
    assert done.last_error == "AI viết ý tưởng chưa đạt yêu cầu sau khi sửa. Bấm Thử lại."
    assert client.remaining == 0
    with world.factory() as session:
        assert session.scalars(select(Concept)).all() == []
        runs = list(session.scalars(select(AiRun).where(AiRun.purpose == "concept_generate")))
    # the technical detail stays in the AI-run records (and the logs)
    assert all(r.error and "hook has 15 words" in r.error for r in runs)


def test_a_wrong_pillar_still_fails_the_batch(world: World) -> None:
    world.scenes(20)

    def wrong_pillar(request: ClaudeRequest) -> dict[str, Any]:
        data = long_hooks(2)(request)
        data["concepts"][1]["pillar"] = "brand_story"
        return data

    client = FakeClaudeClient(wrong_pillar, wrong_pillar)
    done = run_concept_job(world, client)
    assert done.status is JobStatus.FAILED
    with world.factory() as session:
        assert session.scalars(select(Concept)).all() == []


# ---- review follow-ups -----------------------------------------------------------------------


def demote(world: World, name: str, status: EvidenceStatus) -> None:
    with world.factory() as session:
        item = session.get(MenuItem, world.menu_ids[name])
        assert item is not None
        item.status = status
        session.commit()


def named_hook(name: str) -> Any:
    def respond(request: ClaudeRequest) -> dict[str, Any]:
        return timeline_for(request, hook=f"{name} nóng hổi đây")

    return respond


@pytest.mark.parametrize(
    "status", [EvidenceStatus.PROVISIONAL, EvidenceStatus.CONFLICT, EvidenceStatus.UNKNOWN]
)
def test_unverified_menu_dish_named_without_claim_is_rejected(
    world: World, status: EvidenceStatus
) -> None:
    world.scenes(20)
    demote(world, "Thịt kho tàu", status)
    client = FakeClaudeClient(concepts_for, named_hook("Thịt kho tàu"), named_hook("Thịt kho tàu"))
    with pytest.raises(ClaudeInvalidOutputError, match="'Thịt kho tàu'"):
        world.service(client).create_draft(ContentPillar.FOOD_CRAVING)
    # The unverified dish is never offered to the model as a name.
    evidence = block(client.requests[1], "evidence")
    assert "Thịt kho tàu" not in {m["name"] for m in evidence.get("menu_items", [])}


def test_unverified_menu_dish_with_flagged_claim_goes_to_human_review(world: World) -> None:
    world.scenes(20, transcript="Thịt kho tàu")
    demote(world, "Thịt kho tàu", EvidenceStatus.PROVISIONAL)
    flagged = dish_timeline(human_review=True, name="Thịt kho tàu")
    client = FakeClaudeClient(concepts_for, flagged, flagged)
    timeline = world.service(client).create_draft(ContentPillar.FOOD_CRAVING)
    assert timeline.validation_status is TimelineValidationStatus.HUMAN_REVIEW
    assert timeline.validation_report is not None
    [claim] = timeline.validation_report["claims"]
    assert claim["status"] != "verified" and claim["needs_review"] is True


def test_auto_pillar_falls_back_when_its_concepts_lack_scenes(
    world: World, monkeypatch: pytest.MonkeyPatch, factory: sessionmaker[Session]
) -> None:
    world.scenes(20)
    service = world.service(FakeClaudeClient(concepts_for, concepts_for, timeline_for))
    real = service._shortlist

    def no_food(draft: Any, pillar: ContentPillar, *args: Any, **kwargs: Any) -> list[Any]:
        return [] if pillar is ContentPillar.FOOD_CRAVING else real(draft, pillar, *args, **kwargs)

    monkeypatch.setattr(service, "_shortlist", no_food)
    timeline = service.create_draft()
    assert timeline.data["pillar"] == "brand_story"
    assert timeline.validation_report is not None
    selection = timeline.validation_report["pillar_selection"]
    assert selection["selected"] == "brand_story"
    assert selection["fallback_from"] == ["food_craving"]
    with factory() as session:
        food = session.scalars(
            select(Concept).where(Concept.pillar == ContentPillar.FOOD_CRAVING)
        ).all()
    assert food and {c.status for c in food} == {ConceptStatus.ARCHIVED}


def test_explicit_pillar_does_not_fall_back(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    world.scenes(20)
    client = FakeClaudeClient(concepts_for)
    service = world.service(client)
    monkeypatch.setattr(service, "_shortlist", lambda *_args, **_kwargs: [])
    with pytest.raises(PlanningError):
        service.create_draft(ContentPillar.FOOD_CRAVING)
    assert len(client.requests) == 1


def test_concept_flagged_for_human_review_yields_a_human_review_draft(
    world: World, factory: sessionmaker[Session]
) -> None:
    world.scenes(20)

    def flagged(request: ClaudeRequest) -> dict[str, Any]:
        batch = concepts_for(request)
        batch["concepts"][0]["human_review"] = True
        return batch

    timeline = world.service(FakeClaudeClient(flagged, timeline_for)).create_draft(
        ContentPillar.FOOD_CRAVING
    )
    assert timeline.validation_status is TimelineValidationStatus.HUMAN_REVIEW
    assert timeline.validation_report is not None
    assert timeline.validation_report["concept_human_review"] is True
    with factory() as session:
        script = session.get(Script, timeline.script_id)
        assert script is not None and script.status is ScriptStatus.HUMAN_REVIEW


def test_editorial_qc_storyboard_respects_the_image_cap(tmp_path: Path) -> None:
    settings = make_settings(tmp_path, claude_max_images=2)
    client = FakeClaudeClient({"decision": "pass", "summary": "Ổn", "issues": []})
    storyboard = tuple(tmp_path / f"frame_{i}.jpg" for i in range(5))
    result = ClaudePlanner(client, settings).editorial_qc(
        EditorialQcRequest(timeline={}, beats=(), pillar="food_craving", storyboard=storyboard)
    )
    assert result.decision == "pass"
    assert client.requests[0].images == storyboard[:2]


# ---- batch scope (a batch of newly added clips, planned on its own) ---------------------------


def test_batch_scope_limits_the_shortlist_to_the_batch_sources(world: World) -> None:
    world.scenes(40)
    batch = frozenset(world.sources[:2])
    client = happy_client()
    world.service(client).create_draft(
        ContentPillar.FOOD_CRAVING, scope=DraftScope(source_ids=batch)
    )
    shortlist = block(client.requests[1], "shortlist")
    assert shortlist
    assert {uuid.UUID(s["source_video_id"]) for s in shortlist} <= batch


def test_campaign_note_reaches_the_concept_and_the_timeline_prompts(world: World) -> None:
    world.scenes(40)
    note = "Giới thiệu món mới Chả cá lăng, có ở cả 2 cơ sở."
    client = happy_client()
    world.service(client).create_draft(ContentPillar.FOOD_CRAVING, scope=DraftScope(note=note))
    assert block(client.requests[0], "campaign_note") == note
    assert block(client.requests[1], "campaign_note") == note


def test_prompts_have_no_campaign_note_without_a_scope(world: World) -> None:
    world.scenes(40)
    client = happy_client()
    world.service(client).create_draft(ContentPillar.FOOD_CRAVING)
    assert all("campaign_note" not in request.prompt for request in client.requests)


def set_captions(world: World, captions: list[str]) -> None:
    with world.factory() as session:
        for source_id, caption in zip(world.sources, captions, strict=True):
            session.get(SourceVideo, source_id).caption = caption  # type: ignore[union-attr]
        session.commit()


def test_resolve_scope_picks_the_sources_whose_caption_starts_with_the_prefix(
    world: World,
) -> None:
    world.scenes(8)
    set_captions(world, ["1793_a", "1793_b", "12", "7"])
    scope = world.service(happy_client()).resolve_scope("1793", "ghi chú")
    assert scope.source_ids == frozenset(world.sources[:2])
    assert scope.note == "ghi chú"


def test_resolve_scope_without_matching_clips_is_an_error(world: World) -> None:
    world.scenes(8)
    set_captions(world, ["1", "2", "3", "4"])
    with pytest.raises(PlanningError, match="không có clip"):
        world.service(happy_client()).resolve_scope("1793", "")


def test_concept_generate_job_resolves_a_batch_and_plans_inside_it(world: World) -> None:
    calls: list[Any] = []

    class FakeTimeline:
        id = uuid.UUID(int=1)
        data = {"pillar": "food_craving"}
        validation_status = TimelineValidationStatus.VALID

    class FakePlanning:
        def resolve_scope(self, prefix: str, note: str) -> DraftScope:
            return DraftScope(source_ids=frozenset({uuid.UUID(int=9)}), note=f"{prefix}|{note}")

        def create_draft(self, pillar: Any, *, scope: DraftScope | None = None) -> FakeTimeline:
            calls.append(scope)
            return FakeTimeline()

    runner = JobRunner(world.settings, world.factory)
    runner.register(
        JobKind.CONCEPT_GENERATE, make_concept_generate_handler(lambda _ctx: FakePlanning())
    )
    JobService(world.factory).enqueue(
        JobKind.CONCEPT_GENERATE,
        {"pillar": "food_craving", "source_caption_prefix": "1793", "campaign_note": "mới"},
        dedupe_key="batch-1",
    )
    assert runner.run_once()
    assert calls == [DraftScope(source_ids=frozenset({uuid.UUID(int=9)}), note="1793|mới")]


def test_an_idea_planned_inside_a_batch_is_scripted_later_inside_the_same_batch(
    world: World, factory: sessionmaker[Session]
) -> None:
    world.scenes(40)
    batch = frozenset(world.sources[:2])
    note = "Món mới: Chả cá lăng."
    client = happy_client()
    service = world.service(client)
    service.create_draft(ContentPillar.FOOD_CRAVING, scope=DraftScope(source_ids=batch, note=note))
    with factory() as session:
        proposed = list(
            session.scalars(select(Concept).where(Concept.status == ConceptStatus.PROPOSED))
        )
    assert proposed
    client.queue(timeline_for)

    service.script_existing_concept(proposed[0].id)  # no scope given: the idea remembers it

    request = client.requests[-1]
    assert request.purpose == "timeline_build"
    assert {uuid.UUID(s["source_video_id"]) for s in block(request, "shortlist")} <= batch
    assert block(request, "campaign_note") == note


def test_an_idea_planned_without_a_batch_keeps_its_plain_payload(
    world: World, factory: sessionmaker[Session]
) -> None:
    world.scenes(40)
    world.service(happy_client()).create_draft(ContentPillar.FOOD_CRAVING)
    with factory() as session:
        for concept in session.scalars(select(Concept)):
            assert "_scope" not in (concept.data or {})


def test_script_job_for_an_idea_can_carry_a_batch(world: World) -> None:
    calls: list[Any] = []

    class FakeTimeline:
        id = uuid.UUID(int=2)
        data = {"pillar": "food_craving"}
        validation_status = TimelineValidationStatus.VALID

    class FakePlanning:
        def resolve_scope(self, prefix: str, note: str) -> DraftScope:
            return DraftScope(source_ids=frozenset({uuid.UUID(int=9)}), note=f"{prefix}|{note}")

        def script_existing_concept(
            self, concept_id: uuid.UUID, *, scope: DraftScope | None = None
        ) -> FakeTimeline:
            calls.append((concept_id, scope))
            return FakeTimeline()

    runner = JobRunner(world.settings, world.factory)
    runner.register(
        JobKind.CONCEPT_GENERATE, make_concept_generate_handler(lambda _ctx: FakePlanning())
    )
    concept_id = uuid.UUID(int=5)
    JobService(world.factory).enqueue(
        JobKind.CONCEPT_GENERATE,
        {"concept_id": str(concept_id), "source_caption_prefix": "1793", "campaign_note": "mới"},
        dedupe_key="script-batch-1",
    )
    assert runner.run_once()
    assert calls == [
        (concept_id, DraftScope(source_ids=frozenset({uuid.UUID(int=9)}), note="1793|mới"))
    ]


def test_planner_keeps_previous_export_scenes_when_the_owner_allows_reuse(
    tmp_path: Path, factory: sessionmaker[Session], embedder: FakeEmbedder
) -> None:
    relaxed = make_settings(
        tmp_path, planning_seed=7, claude_max_images=12, allow_consecutive_scene_reuse=True
    )
    relaxed_factory = make_factory(relaxed)
    world = World(relaxed, relaxed_factory, embedder)
    world.scenes(40)
    assert world.service(happy_client())._previous_export_scenes() == frozenset()


# ---- a Claude wait in the middle of a planning job -------------------------------------------


def _due_now(factory: sessionmaker[Session], job_id: uuid.UUID) -> None:
    from sqlalchemy import update

    from vian_studio.models.base import utcnow

    with factory() as session:
        session.execute(
            update(Job).where(Job.id == job_id).values(run_after=utcnow() - timedelta(seconds=1))
        )
        session.commit()


def test_a_limit_on_the_script_call_reuses_the_ideas_already_saved_when_the_job_resumes(
    world: World,
) -> None:
    """The concept call succeeded and its ideas were saved; the timeline call then hit the usage
    limit. The job waits and, when it runs again, scripts the SAME idea: no second concept call,
    no duplicate ideas."""
    world.scenes(20)
    client = FakeClaudeClient(
        concepts_for,
        ClaudeUsageLimitError("Claude usage limit reached; retry later (resets 9pm)"),
        timeline_for,
    )
    runner = JobRunner(world.settings, world.factory)
    runner.register(
        JobKind.CONCEPT_GENERATE, make_concept_generate_handler(lambda _ctx: world.service(client))
    )
    job = JobService(world.factory).enqueue(
        JobKind.CONCEPT_GENERATE, {"pillar": "brand_story"}, dedupe_key="draft-wait"
    )
    assert runner.run_once()
    with world.factory() as session:
        waiting = session.get(Job, job.id)
        assert waiting is not None
        assert waiting.status is JobStatus.QUEUED, waiting.last_error
        assert waiting.attempt == 0
        assert (waiting.last_error or "").startswith("Tài khoản Claude đã hết lượt dùng.")
        ideas_before = {c.id for c in session.scalars(select(Concept))}
        resume_id = waiting.payload.get("resume_concept_id")
    assert resume_id is not None and uuid.UUID(resume_id) in ideas_before

    _due_now(world.factory, job.id)
    assert runner.run_once()
    with world.factory() as session:
        done = session.get(Job, job.id)
        assert done is not None
        assert done.status is JobStatus.SUCCEEDED, done.last_error
        assert done.result is not None
        timeline = session.get(Timeline, uuid.UUID(done.result["timeline_id"]))
        assert timeline is not None
        script = session.get(Script, timeline.script_id)
        ideas_after = {c.id for c in session.scalars(select(Concept))}
    assert script is not None and script.concept_id == uuid.UUID(resume_id)
    assert ideas_after == ideas_before  # no duplicate ideas
    assert [r.purpose for r in client.requests] == [
        "concept_generate",
        "timeline_build",
        "timeline_build",
    ]


def test_a_resumed_job_plans_afresh_when_the_saved_idea_is_no_longer_open(
    world: World,
) -> None:
    world.scenes(20)
    client = FakeClaudeClient(
        concepts_for,
        ClaudeUsageLimitError("Claude usage limit reached; retry later"),
        concepts_for,
        timeline_for,
    )
    runner = JobRunner(world.settings, world.factory)
    runner.register(
        JobKind.CONCEPT_GENERATE, make_concept_generate_handler(lambda _ctx: world.service(client))
    )
    job = JobService(world.factory).enqueue(
        JobKind.CONCEPT_GENERATE, {"pillar": "brand_story"}, dedupe_key="draft-wait-2"
    )
    assert runner.run_once()
    with world.factory() as session:
        waiting = session.get(Job, job.id)
        assert waiting is not None
        resume_id = uuid.UUID(waiting.payload["resume_concept_id"])
        idea = session.get(Concept, resume_id)
        assert idea is not None
        idea.status = ConceptStatus.REJECTED  # staff threw the idea away meanwhile
        session.commit()

    _due_now(world.factory, job.id)
    assert runner.run_once()
    with world.factory() as session:
        done = session.get(Job, job.id)
        assert done is not None and done.status is JobStatus.SUCCEEDED, done and done.last_error
        assert done.result is not None
        timeline = session.get(Timeline, uuid.UUID(done.result["timeline_id"]))
        assert timeline is not None
        script = session.get(Script, timeline.script_id)
    assert script is not None and script.concept_id != resume_id
    assert [r.purpose for r in client.requests].count("concept_generate") == 2


def test_a_resumed_job_plans_afresh_when_the_idea_changes_just_before_its_script_call(
    world: World,
) -> None:
    """Staff reject (or script) the remembered idea after the job checked it but before the
    script call: the job plans a new draft instead of failing."""
    world.scenes(20)
    client = FakeClaudeClient(
        concepts_for,
        ClaudeUsageLimitError("Claude usage limit reached; retry later"),
        concepts_for,
        timeline_for,
    )
    builds: list[int] = []
    remembered: list[uuid.UUID] = []

    def build(_ctx: object) -> PlanningService:
        builds.append(1)
        if remembered and len(builds) == 2:  # the resumed run, right after its status check
            with world.factory() as session:
                idea = session.get(Concept, remembered[0])
                assert idea is not None and idea.status is ConceptStatus.PROPOSED
                idea.status = ConceptStatus.REJECTED
                session.commit()
        return world.service(client)

    runner = JobRunner(world.settings, world.factory)
    runner.register(JobKind.CONCEPT_GENERATE, make_concept_generate_handler(build))
    job = JobService(world.factory).enqueue(
        JobKind.CONCEPT_GENERATE, {"pillar": "brand_story"}, dedupe_key="draft-wait-3"
    )
    assert runner.run_once()
    with world.factory() as session:
        waiting = session.get(Job, job.id)
        assert waiting is not None
        remembered.append(uuid.UUID(waiting.payload["resume_concept_id"]))

    _due_now(world.factory, job.id)
    assert runner.run_once()
    with world.factory() as session:
        done = session.get(Job, job.id)
        assert done is not None and done.status is JobStatus.SUCCEEDED, done and done.last_error
        assert done.result is not None
        timeline = session.get(Timeline, uuid.UUID(done.result["timeline_id"]))
        assert timeline is not None
        script = session.get(Script, timeline.script_id)
    assert script is not None and script.concept_id != remembered[0]
    assert [r.purpose for r in client.requests].count("concept_generate") == 2


# ---- K3: a beat naming a scene outside the clips, for every provider ----------------------------


def test_a_beat_scene_outside_the_clips_is_fixed_by_code_before_any_repair(world: World) -> None:
    world.scenes(20)

    def extra_scene(request: ClaudeRequest) -> dict[str, Any]:
        data = timeline_for(request)
        data["beats"][1]["scene_ids"] = ["scene-outside", *data["beats"][1]["scene_ids"]]
        return data

    client = FakeClaudeClient(concepts_for, extra_scene)
    timeline = world.service(client).create_draft(ContentPillar.FOOD_CRAVING)
    assert timeline.validation_status is TimelineValidationStatus.VALID
    assert [r.purpose for r in client.requests] == ["concept_generate", "timeline_build"]


@pytest.mark.parametrize(
    ("provider", "label"), [("claude", "Claude"), ("codex", "Codex"), ("agy", "Antigravity")]
)
def test_a_second_bad_answer_names_the_provider_and_the_valid_scene_ids(
    world: World, provider: str, label: str
) -> None:
    world.scenes(20)

    def beat_outside_the_clips(request: ClaudeRequest) -> dict[str, Any]:
        data = timeline_for(request)
        data["beats"][1]["scene_ids"] = ["scene-outside"]
        return data

    client = FakeClaudeClient(
        concepts_for, beat_outside_the_clips, beat_outside_the_clips, timeline_for
    )
    client.provider = provider
    with pytest.raises(ClaudeInvalidOutputError) as excinfo:
        world.service(client).create_draft(ContentPillar.FOOD_CRAVING)
    message = str(excinfo.value)
    assert f"{label} output failed validation" in message
    if label != "Claude":
        assert "Claude" not in message
    repair = client.requests[2].prompt
    assert "'scene-outside' that is not a clip" in repair
    assert "valid scene_ids" in repair
    assert client.remaining == 1  # exactly one repair, never a third call


# ---- P6-fix: the model, the repair's pictures, the error code, the call log --------------------


def _bad_beat(request: ClaudeRequest) -> dict[str, Any]:
    data = timeline_for(request)
    data["beats"][1]["scene_ids"] = ["scene-outside"]
    return data


@pytest.mark.parametrize(
    ("provider", "expected"),
    [("claude_cli", "claude-test-model"), ("codex_cli", None), ("agy_cli", None), ("codex", None)],
)
def test_the_claude_model_is_only_sent_to_claude(
    world: World, provider: str, expected: str | None
) -> None:
    world.settings.claude_model = "claude-test-model"
    world.scenes(20)
    client = FakeClaudeClient(concepts_for, timeline_for)
    client.provider = provider
    world.service(client).create_draft(ContentPillar.FOOD_CRAVING)
    assert [r.model for r in client.requests] == [expected, expected]


@pytest.mark.parametrize(
    ("provider", "kept"),
    [("claude_cli", True), ("codex_cli", False), ("agy_cli", False)],
)
def test_the_repair_of_codex_and_agy_sends_no_pictures(
    world: World, provider: str, kept: bool
) -> None:
    world.scenes(20)
    client = FakeClaudeClient(concepts_for, _bad_beat, timeline_for)
    client.provider = provider
    world.service(client).create_draft(ContentPillar.FOOD_CRAVING)
    first, repair = client.requests[1], client.requests[2]
    assert first.images and len(first.image_scenes) == len(first.images)
    if kept:
        assert repair.images == first.images and repair.image_scenes == first.image_scenes
    else:
        assert repair.images == () and repair.image_scenes == ()
    assert "scene-outside" in repair.prompt  # the repair itself is unchanged


def test_an_answer_that_stays_invalid_after_the_repair_has_a_code_and_a_notice(
    world: World,
) -> None:
    world.scenes(20)
    client = FakeClaudeClient(concepts_for, _bad_beat, _bad_beat)
    runner = JobRunner(world.settings, world.factory)
    runner.register(
        JobKind.CONCEPT_GENERATE,
        make_concept_generate_handler(lambda _ctx: world.service(client)),
    )
    job = JobService(world.factory).enqueue(
        JobKind.CONCEPT_GENERATE, {"pillar": "food_craving"}, dedupe_key="invalid-twice"
    )
    assert runner.run_once()
    with world.factory() as session:
        failed = session.get(Job, job.id)
        assert failed is not None and failed.status is JobStatus.FAILED
        assert error_code_of(failed) == "ai_output_invalid"
        assert failed.last_error == INVALID_OUTPUT_NOTICES["timeline_build"]
        assert "output failed validation" not in (failed.last_error or "")


def test_every_ai_call_is_logged_with_its_size_and_duration(
    world: World, caplog: pytest.LogCaptureFixture
) -> None:
    world.scenes(20)
    client = FakeClaudeClient(concepts_for, _bad_beat, timeline_for)
    client.provider = "agy_cli"
    with caplog.at_level("INFO", logger="vian_studio.planning.service"):
        world.service(client).create_draft(ContentPillar.FOOD_CRAVING)
    lines = [r.getMessage() for r in caplog.records if r.getMessage().startswith("AI call:")]
    assert len(lines) == 3
    assert all(line.startswith("AI call: provider=agy ") for line in lines)
    assert "purpose=concept_generate attempt=1 images=0 " in lines[0]
    assert (
        "purpose=timeline_build attempt=1 images=" in lines[1] and "attempt=2 images=0 " in lines[2]
    )
    for line, request in zip(lines, client.requests, strict=True):
        assert f"prompt_bytes={len(request.prompt.encode('utf-8'))} " in line
        assert re.search(r" seconds=\d+\.\d$", line), line


def _soft_planner(provider: str) -> tuple[ClaudePlanner, FakeClaudeClient]:
    client = FakeClaudeClient()
    client.provider = provider
    return ClaudePlanner(client, make_settings(Path("."), claude_max_images=24)), client


@pytest.mark.parametrize(
    ("first", "step"),
    [({"decision": "oops"}, "repair"), ("khong phai json", "repair"), (None, "repair_semantic")],
)
def test_the_repair_step_says_whether_the_structure_or_the_meaning_was_wrong(
    first: Any, step: str
) -> None:
    from vian_studio.planning.schemas import PlanningContext

    ok = {"decision": "pass", "summary": "Ổn", "issues": []}
    planner, client = _soft_planner("agy_cli")
    client.queue(first if first is not None else ok, ok)
    calls: list[int] = []

    def soft(_result: Any) -> list[str]:
        calls.append(1)
        return ["vấn đề về ý nghĩa"] if len(calls) == 1 else []

    planner._structured(
        EditorialQcResult,
        PlanningContext(pillar="food_craving"),
        purpose="editorial_qc",
        prompt_version="t",
        prompt="p",
        images=(),
        model=None,
        soft_check=soft,
    )
    assert [r.step for r in client.requests] == ["editorial_qc", step]


@pytest.mark.parametrize(
    ("provider", "count"), [("agy_cli", 16), ("codex_cli", 20), ("claude_cli", 20)]
)
def test_the_video_check_shows_agy_at_most_sixteen_frames(provider: str, count: int) -> None:
    planner, client = _soft_planner(provider)
    client.queue({"decision": "pass", "summary": "Ổn", "issues": []})
    storyboard = tuple(Path(f"frame_{i}.jpg") for i in range(20))
    planner.editorial_qc(
        EditorialQcRequest(timeline={}, beats=(), pillar="food_craving", storyboard=storyboard)
    )
    assert len(client.requests[0].images) == count
