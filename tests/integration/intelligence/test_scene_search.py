import threading
import time
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from sqlalchemy import delete, select
from sqlalchemy.orm import Session, sessionmaker
from tests.fakes.intelligence import FakeEmbedder
from tests.helpers.scenes import (
    add_scene,
    add_source,
    add_usage,
    keyframe,
    make_factory,
    make_settings,
    quality,
)

from vian_studio.config import Settings
from vian_studio.domain.enums import SourceStatus
from vian_studio.intelligence import scene_search
from vian_studio.intelligence.index import scene_index_fingerprint
from vian_studio.intelligence.indexing import SceneIndexer
from vian_studio.intelligence.scene_search import (
    SceneFilters,
    SceneSearchService,
    eligible_scene_clause,
)
from vian_studio.models import Embedding, Scene, SourceVideo

NOW = datetime(2026, 10, 28, 12, 0, tzinfo=UTC)


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return make_settings(tmp_path)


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
        self.search = SceneSearchService(settings, factory, embedder, now=lambda: NOW)
        self._next_start: dict[uuid.UUID, int] = {}

    def source(
        self, *, age_days: float = 10, status: SourceStatus = SourceStatus.INDEXED
    ) -> uuid.UUID:
        return add_source(
            self.settings,
            self.factory,
            status=status,
            published_at=NOW - timedelta(days=age_days),
        )

    def scene(
        self, source_id: uuid.UUID, caption: str, *, index: bool = True, **kwargs: object
    ) -> uuid.UUID:
        start = self._next_start.get(source_id, 0)
        self._next_start[source_id] = start + 2000
        scene_id = add_scene(self.settings, self.factory, source_id, start_ms=start, **kwargs)  # type: ignore[arg-type]
        self.embedder.caption(keyframe(self.settings, scene_id), caption)
        return scene_id

    def index(self, *source_ids: uuid.UUID) -> None:
        for source_id in source_ids:
            self.indexer.index_source(source_id)

    def ids(
        self, query: str, filters: SceneFilters | None = None, limit: int = 10
    ) -> list[uuid.UUID]:
        return [hit.scene_id for hit in self.search.search(query, limit, filters or SceneFilters())]


@pytest.fixture
def world(settings: Settings, factory: sessionmaker[Session], embedder: FakeEmbedder) -> World:
    return World(settings, factory, embedder)


@pytest.fixture
def restaurant(world: World) -> dict[str, uuid.UUID]:
    """Five target scenes plus distractors across two sources."""
    a, b = world.source(age_days=5), world.source(age_days=40)
    scenes = {
        "soup": world.scene(a, "muôi múc canh chua nóng hổi từ nồi", transcript="canh chua cá lóc"),
        "family": world.scene(a, "mâm cơm gia đình quây quần", transcript="bữa cơm cả nhà"),
        "guest": world.scene(b, "thực khách cười vui vẻ bên bàn", tags=("khách hàng",)),
        "wood": world.scene(b, "không gian gỗ ấm cúng nhiều cây xanh"),
        "braise": world.scene(b, "niêu cá kho tộ sánh nước màu", transcript="món cá kho tộ"),
        "grill": world.scene(a, "thịt nướng than hoa khói thơm"),
        "drink": world.scene(b, "ly trà đá mát lạnh"),
    }
    world.index(a, b)
    return scenes


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ("múc canh", "soup"),
        ("mâm cơm gia đình", "family"),
        ("khách cười", "guest"),
        ("không gian gỗ và cây", "wood"),
        ("món kho", "braise"),
    ],
)
def test_vietnamese_queries_return_the_expected_scene_first(
    world: World, restaurant: dict[str, uuid.UUID], query: str, expected: str
) -> None:
    hits = world.search.search(query, 3, SceneFilters())

    assert hits, query
    assert hits[0].scene_id == restaurant[expected]
    assert hits[0].similarity > 0.9
    assert hits == sorted(hits, key=lambda hit: hit.score, reverse=True)
    assert len(hits) <= 3


def test_decomposed_unicode_query_matches_like_the_composed_one(
    world: World, restaurant: dict[str, uuid.UUID]
) -> None:
    import unicodedata

    decomposed = unicodedata.normalize("NFD", "  món   kho ")
    assert world.ids(decomposed)[0] == restaurant["braise"]


def test_blank_query_returns_nothing(world: World, restaurant: dict[str, uuid.UUID]) -> None:
    assert world.ids("   ") == []


def test_dish_filter_escapes_sql_wildcards(world: World) -> None:
    source = world.source()
    normal_dish = world.scene(source, "thịt kho trứng", transcript="thịt kho trứng")
    percent_dish = world.scene(source, "bò 100% tái lăn", transcript="bò 100% tái lăn")
    world.index(source)

    # Search with dish="%" should only match the scene that literally contains "%"
    percent_matches = world.ids("thịt bò", SceneFilters(dish="%"))
    assert percent_matches == [percent_dish]
    assert normal_dish not in percent_matches

    # Search with dish="_" should not match unless there's a literal "_"
    underscore_matches = world.ids("thịt bò", SceneFilters(dish="_"))
    assert underscore_matches == []


def test_dish_and_tag_filters_ignore_vietnamese_letter_case(world: World) -> None:
    source = world.source(age_days=5)
    fish = world.scene(
        source, "chả cá lăng", transcript="CHẢ CÁ LĂNG NƯỚNG", tags=("Món Đặc Biệt",)
    )
    pho = world.scene(source, "phở bò", transcript="phở bò", tags=("món thường",))
    world.index(source)
    for dish in ("chả cá lăng", "Chả Cá Lăng", "CHẢ CÁ LĂNG"):
        hits = world.ids("món ăn", SceneFilters(dish=dish))
        assert fish in hits and pho not in hits, dish
    for tag in ("món đặc biệt", "MÓN ĐẶC BIỆT"):
        hits = world.ids("món ăn", SceneFilters(tag=tag))
        assert fish in hits and pho not in hits, tag
    assert world.ids("món ăn", SceneFilters(dish="Ả_")) == []  # '_' stays literal


def test_quality_threshold_filter_drops_low_quality_scenes(world: World) -> None:
    source = world.source()
    blurry = world.scene(source, "cá kho tộ nước màu", scores=quality(sharpness=0.05))
    sharp = world.scene(source, "thịt kho trứng", scores=quality(sharpness=0.9))
    world.index(source)

    assert blurry in world.ids("món kho")  # only ranked lower without a threshold

    filtered = world.ids("món kho", SceneFilters(min_quality=0.6))
    assert filtered[0] == sharp
    assert blurry not in filtered


def test_source_recency_filter_drops_scenes_from_old_sources(world: World) -> None:
    old, new = world.source(age_days=3 * 365), world.source(age_days=20)
    old_scene = world.scene(old, "cá kho tộ nước màu")
    new_scene = world.scene(new, "thịt kho")
    world.index(old, new)

    assert old_scene in world.ids("món kho")

    recent = world.ids("món kho", SceneFilters(max_source_age_days=365))
    assert recent[0] == new_scene
    assert old_scene not in recent
    only_old = world.ids("món kho", SceneFilters(source_ids=frozenset({old})))
    assert only_old == [old_scene]


def test_scene_filters_by_tag_dish_and_duration(world: World) -> None:
    source = world.source(age_days=5)
    s1 = world.scene(source, "thịt kho tàu mềm rục", tags=("food_close_up",))
    s2 = world.scene(source, "canh chua cá lóc", transcript="canh chua cá lóc", tags=("soup",))
    world.index(source)

    tag_hits = world.ids("thịt kho", SceneFilters(tag="food_close_up"))
    assert s1 in tag_hits
    assert s2 not in tag_hits

    dish_hits = world.ids("món ăn", SceneFilters(dish="canh chua"))
    assert s2 in dish_hits
    assert s1 not in dish_hits


@pytest.mark.parametrize("factor", ["quality", "reuse", "recency"])
def test_each_score_factor_reorders_otherwise_identical_scenes(world: World, factor: str) -> None:
    caption = "mâm cơm gia đình"
    if factor == "recency":
        newer, older = world.source(age_days=1), world.source(age_days=900)
        better = world.scene(newer, caption)
        worse = world.scene(older, caption)
        world.index(newer, older)
    else:
        source = world.source()
        if factor == "quality":
            better = world.scene(source, caption, scores=quality(sharpness=0.95))
            worse = world.scene(source, caption, scores=quality(sharpness=0.3))
        else:
            worse = world.scene(source, caption)
            better = world.scene(source, caption)
            add_usage(world.factory, worse, NOW - timedelta(days=2))
            add_usage(world.factory, worse, NOW - timedelta(days=1))
        world.index(source)

    hits = world.search.search("mâm cơm", 5, SceneFilters())

    assert [hit.scene_id for hit in hits[:2]] == [better, worse]
    assert hits[0].similarity == pytest.approx(hits[1].similarity)
    if factor == "reuse":
        assert (hits[0].recent_uses, hits[1].recent_uses) == (0, 2)
        capped = world.ids("mâm cơm", SceneFilters(max_recent_uses=1))
        assert worse not in capped


def test_old_usage_outside_the_reuse_window_is_not_penalized(world: World) -> None:
    source = world.source()
    first = world.scene(source, "mâm cơm")
    second = world.scene(source, "mâm cơm")
    add_usage(world.factory, first, NOW - timedelta(days=400))
    world.index(source)

    hits = world.search.search("mâm cơm", 5, SceneFilters())
    assert {hit.scene_id for hit in hits[:2]} == {first, second}
    assert hits[0].score == pytest.approx(hits[1].score)


def test_lexical_match_on_transcript_ocr_and_tags_breaks_semantic_ties(world: World) -> None:
    source = world.source()
    plain = world.scene(source, "nồi canh")
    spoken = world.scene(source, "nồi canh", transcript="Canh chua ngon")
    world.index(source)

    hits = world.search.search("canh chua", 5, SceneFilters())
    assert [hit.scene_id for hit in hits[:2]] == [spoken, plain]
    assert hits[0].lexical > hits[1].lexical


def test_blocked_superseded_deleted_and_bad_source_scenes_never_appear(
    world: World, settings: Settings
) -> None:
    good_source = world.source()
    blocked_source = world.source(status=SourceStatus.BLOCKED)
    failed_source = world.source(status=SourceStatus.FAILED)
    caption = "niêu cá kho tộ nước màu"
    good = world.scene(good_source, "thịt kho")
    blocked = world.scene(good_source, caption)
    superseded = world.scene(good_source, caption)
    deleted = world.scene(good_source, caption)
    never_indexed_blocked = world.scene(good_source, caption, scores=quality(blocked=True))
    in_blocked = world.scene(blocked_source, caption)
    in_failed = world.scene(failed_source, caption)
    world.index(good_source)
    # Index the bad sources' scenes too, so only the eligibility filter keeps them out.
    with world.factory() as session:
        for source_id in (blocked_source, failed_source):
            session.get_one(SourceVideo, source_id).import_status = SourceStatus.INDEXED
        session.commit()
    world.index(blocked_source, failed_source)
    with world.factory() as session:
        session.get_one(SourceVideo, blocked_source).import_status = SourceStatus.BLOCKED
        session.get_one(SourceVideo, failed_source).import_status = SourceStatus.FAILED
        # Re-analysis later marks one scene blocked and supersedes another (Task 5 keys).
        session.get_one(Scene, blocked).quality_scores = quality(blocked=True)
        session.get_one(Scene, superseded).quality_scores = quality(
            blocked=True, reasons=["superseded"], superseded_by="media-v2"
        )
        session.commit()
    # These vectors were indexed while eligible; the stale index still holds them, so only
    # query-time filtering keeps them out (status/quality changes do not touch the mapping).
    stale = {blocked, superseded, in_blocked, in_failed}
    index = world.search.store.load()
    assert index is not None
    assert stale <= set(index.ids)
    assert never_indexed_blocked not in index.ids  # blocked scenes are not embedded

    excluded = stale | {never_indexed_blocked}
    for query in ("món kho", "cá kho tộ", "nước màu"):
        ids = world.ids(query, limit=50)
        assert set(ids) == {good, deleted}  # `deleted` is still live at this point
        assert not excluded & set(ids)
    index = world.search.store.load()
    assert index is not None and stale <= set(index.ids)  # really served from the stale index

    # Deleted like Task 5's retire step (rows gone, vector file left behind).
    with world.factory() as session:
        session.delete(session.get_one(Scene, deleted))
        session.execute(delete(Embedding).where(Embedding.entity_id == deleted))
        session.commit()
    for query in ("món kho", "nước màu"):
        assert world.ids(query, limit=50) == [good]

    # A rebuild applies eligibility: ineligible vectors are not written to the index.
    world.indexer.rebuild_index()
    rebuilt = world.search.store.load()
    assert rebuilt is not None
    assert set(rebuilt.ids) == {good}


def test_dangling_index_ids_are_dropped_by_the_join_to_live_scenes(world: World) -> None:
    source = world.source()
    scene = world.scene(source, "cá kho tộ")
    world.index(source)
    ghost = uuid.uuid4()  # e.g. a scene deleted after this index was written
    store = world.search.store
    with world.factory() as session:
        fingerprint = scene_index_fingerprint(store, session)
    vector = world.embedder.embed_text("cá kho tộ")
    store.rebuild([(scene, vector), (ghost, vector)], fingerprint)  # index looks current

    ids = world.ids("món kho")

    assert ids == [scene]
    index = store.load()
    assert index is not None and ghost in index.ids  # search did not need a rebuild


def test_out_of_order_stale_rebuild_heals_on_the_next_search(world: World) -> None:
    first, second = world.source(), world.source()
    a = world.scene(first, "cá kho tộ")
    world.index(first)
    stale_bytes = world.search.store.path.read_bytes()  # snapshot without `second`
    b = world.scene(second, "thịt kho")
    world.index(second)
    # A slower rebuild that read its snapshot before `second` was embedded lands last.
    world.search.store.path.write_bytes(stale_bytes)
    index = world.search.store.load()
    assert index is not None and b not in index.ids

    assert set(world.ids("món kho")) == {a, b}
    healed = world.search.store.load()
    assert healed is not None and set(healed.ids) == {a, b}


def test_reindexing_with_new_keyframe_content_refreshes_the_index(world: World) -> None:
    source = world.source()
    scene = world.scene(source, "ly trà đá")
    world.index(source)
    stale_bytes = world.search.store.path.read_bytes()
    world.embedder.caption(keyframe(world.settings, scene), "cá kho tộ")
    world.index(source)
    world.search.store.path.write_bytes(stale_bytes)  # stale rebuild won the race

    hits = world.search.search("món kho", 5, SceneFilters())
    assert hits and hits[0].scene_id == scene and hits[0].similarity > 0.9


def test_scene_whose_embedding_row_was_removed_is_not_matched_by_vector(world: World) -> None:
    source = world.source()
    scene = world.scene(source, "cá kho tộ")
    world.index(source)
    with world.factory() as session:
        session.execute(delete(Embedding).where(Embedding.entity_id == scene))
        session.commit()
    world.indexer.rebuild_index()

    index = world.search.store.load()
    assert index is not None and scene not in index.ids
    assert scene not in world.ids("món kho")  # no vector, no lexical text: not relevant


def test_search_rebuilds_a_missing_index_from_db_mapping(
    world: World, restaurant: dict[str, uuid.UUID]
) -> None:
    path = world.search.store.path
    path.unlink()

    assert world.ids("múc canh")[0] == restaurant["soup"]
    assert path.is_file()


def test_eligible_scene_clause_checks_blocked_and_superseded_json_flags(
    world: World, factory: sessionmaker[Session]
) -> None:
    source = world.source()
    ok = world.scene(source, "a")
    explicit_false = world.scene(source, "b", scores=quality(blocked=False))
    no_scores = world.scene(source, "c", scores={})
    blocked = world.scene(source, "d", scores=quality(blocked=True))
    superseded = world.scene(source, "e", scores=quality(superseded_by="v2"))
    both = world.scene(source, "f", scores=quality(blocked=True, superseded_by="v2"))
    with factory() as session:
        session.get_one(Scene, no_scores).quality_scores = None
        session.commit()
        eligible = set(
            session.scalars(
                select(Scene.id)
                .join(SourceVideo, Scene.source_video_id == SourceVideo.id)
                .where(eligible_scene_clause())
            )
        )
    assert eligible == {ok, explicit_false, no_scores}
    assert not {blocked, superseded, both} & eligible


def test_concurrent_stale_searches_trigger_a_single_rebuild(
    world: World, restaurant: dict[str, uuid.UUID], monkeypatch: pytest.MonkeyPatch
) -> None:
    world.search.store.path.unlink()  # every thread sees a missing/stale index
    calls: list[int] = []
    real = scene_search.rebuild_scene_index

    def counting(store: Any, session: Any) -> Any:
        calls.append(1)
        time.sleep(0.2)  # widen the race window
        return real(store, session)

    monkeypatch.setattr(scene_search, "rebuild_scene_index", counting)
    other = SceneSearchService(world.settings, world.factory, world.embedder, now=lambda: NOW)
    services = [world.search, other] * 3
    barrier = threading.Barrier(len(services))
    results: list[uuid.UUID] = []
    errors: list[BaseException] = []

    def run(service: SceneSearchService) -> None:
        barrier.wait()
        try:
            results.append(service.search("múc canh", 1, SceneFilters())[0].scene_id)
        except BaseException as exc:  # surfaced below
            errors.append(exc)

    threads = [threading.Thread(target=run, args=(service,)) for service in services]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)

    assert errors == []
    assert results == [restaurant["soup"]] * len(services)
    assert len(calls) == 1


def test_old_index_file_without_fingerprint_is_rebuilt(
    world: World, restaurant: dict[str, uuid.UUID]
) -> None:
    store = world.search.store
    with np.load(store.path, allow_pickle=False) as data:
        old = {key: data[key] for key in data.files if key != "fingerprint"}
    with store.path.open("wb") as handle:
        np.savez(handle, **old)

    assert world.ids("múc canh")[0] == restaurant["soup"]
    with np.load(store.path, allow_pickle=False) as data:
        assert "fingerprint" in data.files and str(data["fingerprint"])


def plan_without_render(factory: sessionmaker[Session], *scene_ids: uuid.UUID) -> None:
    """A draft that was scripted but never rendered (no render job, no scene_usage row)."""
    from vian_studio.models import Concept, Script, Timeline

    with factory() as session:
        concept = Concept(pillar="food_craving", prompt_version="concept-v1", summary="t")
        script = Script(concept=concept, version=1, hook="h", body="b", caption="c")
        session.add(
            Timeline(
                script=script,
                schema_version="1.0",
                data={"tracks": {"video": [{"scene_id": str(s)} for s in scene_ids]}},
            )
        )
        session.commit()


def test_scenes_of_unrendered_drafts_are_penalised_less_than_rendered_ones(
    world: World, factory: sessionmaker[Session]
) -> None:
    source = world.source()
    fresh = world.scene(source, "mâm cơm gia đình")
    planned = world.scene(source, "mâm cơm gia đình")
    rendered = world.scene(source, "mâm cơm gia đình")
    world.index(source)
    plan_without_render(factory, planned)
    add_usage(factory, rendered, NOW - timedelta(days=1))
    hits = world.search.search("mâm cơm", 10)
    assert [hit.scene_id for hit in hits] == [fresh, planned, rendered]
    by_id = {hit.scene_id: hit for hit in hits}
    assert (by_id[planned].planned_uses, by_id[planned].recent_uses) == (1, 0)
    assert (by_id[rendered].planned_uses, by_id[rendered].recent_uses) == (0, 1)


def plan_with_render(
    factory: sessionmaker[Session], scene_id: uuid.UUID, *, with_usage: bool
) -> None:
    """A scripted draft with one render job; `with_usage` is a review render that wrote its
    scene_usage rows (a queued, preview or failed render has none)."""
    from vian_studio.models import Concept, RenderJob, SceneUsage, Script, Timeline

    with factory() as session:
        concept = Concept(pillar="food_craving", prompt_version="concept-v1", summary="t")
        script = Script(concept=concept, version=1, hook="h", body="b", caption="c")
        timeline = Timeline(
            script=script,
            schema_version="1.0",
            data={"tracks": {"video": [{"scene_id": str(scene_id)}]}},
        )
        render = RenderJob(timeline=timeline)
        session.add(render)
        session.flush()
        if with_usage:
            session.add(
                SceneUsage(
                    scene_id=scene_id,
                    render_id=render.id,
                    used_at=NOW - timedelta(days=1),
                    duration_ms=1000,
                )
            )
        session.commit()


def test_a_draft_stays_planned_until_a_review_render_wrote_scene_usage(
    world: World, factory: sessionmaker[Session]
) -> None:
    source = world.source()
    queued = world.scene(source, "mâm cơm gia đình")
    reviewed = world.scene(source, "mâm cơm gia đình")
    world.index(source)
    plan_with_render(factory, queued, with_usage=False)
    plan_with_render(factory, reviewed, with_usage=True)

    by_id = {hit.scene_id: hit for hit in world.search.search("mâm cơm", 10)}
    assert (by_id[queued].planned_uses, by_id[queued].recent_uses) == (1, 0)
    assert (by_id[reviewed].planned_uses, by_id[reviewed].recent_uses) == (0, 1)
