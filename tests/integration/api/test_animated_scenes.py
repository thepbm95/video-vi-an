"""Animated scenes for a missing shot (phase B, J4): the six templates, what each one may say, the
route that queues one, the worker that draws it (a fake drawing) and imports it as a source clip
labelled "Cảnh hoạt hoạ do máy dựng", and the idea's library check that runs again afterwards."""

import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from PIL import Image
from sqlalchemy import select
from tests.helpers.brand import seed_snapshot
from tests.helpers.dish_labels import add_label
from tests.helpers.media_factory import no_audio
from tests.helpers.scenes import add_scene, add_source
from tests.integration.api.conftest import ApiEnv, ApiEnvBuilder
from tests.integration.api.test_coverage_routes import SHOTS, seed, stored, stored_coverage
from tests.integration.api.test_flow_import import inbox_is_empty
from tests.unit.media.test_strip_audio import streams
from tests.unit.planning.test_coverage_flow import EverySceneSearch, hit_of

from vian_studio.brand.evidence import EvidenceResolver
from vian_studio.brand.restaurant import Branch, RestaurantInfo, save_restaurant_info
from vian_studio.domain.enums import ConceptStatus, JobKind, JobStatus
from vian_studio.flow.intake import (
    animated_concept_id,
    made_clip_concept_id,
    recheck_after_flow_import,
)
from vian_studio.intelligence.dish_labels import owner_dishes_by_ref
from vian_studio.intelligence.scene_dishes import verified_dishes_by_scene
from vian_studio.jobs.runner import JobRunner
from vian_studio.jobs.schemas import JobContext, JobError
from vian_studio.models import AuditEvent, BrandSnapshot, Job, Scene, SourceVideo
from vian_studio.planning.display_text import find_banned_words, technical_codes
from vian_studio.sources.animated import make_animated_clip
from vian_studio.sources.jobs import make_source_import_handler
from vian_studio.sources.origin import origin_label, origin_warnings

DISHES = ["Chả cá lăng", "Gỏi cuốn tôm thịt", "Canh chua"]
ENTRIES = [
    {"name": "Chả cá lăng", "kind": "item", "category": "Món chính", "page": 2,
     "details": {"price": 250, "signature": True}},
    {"name": "Gỏi cuốn tôm thịt", "kind": "item", "category": "Khai vị", "page": 1,
     "details": {"price_vua": 170, "price_nho": 119}},
    {"name": "Canh chua", "kind": "item", "category": "Canh", "page": 3, "details": {}},
]  # fmt: skip
LABEL = "Cảnh hoạt hoạ do máy dựng"


def stock_menu(
    env: ApiEnv, *, unit: str = "nghìn đồng", vat: Any = False, restaurant: str = "Vị An"
) -> None:
    """An approved menu snapshot in the owner-menu shape (prices in the entries' details)."""
    snapshot_id, _ = seed_snapshot(env.factory, [(name, []) for name in DISHES])
    with env.factory() as session:
        row = session.get(BrandSnapshot, snapshot_id)
        assert row is not None
        row.extracted_data = {
            "source": "owner_menu_file",
            "restaurant": restaurant,
            "currency_unit": unit,
            "vat_included": vat,
            "entries": ENTRIES,
        }
        session.commit()


def save_info(env: ApiEnv, **over: Any) -> None:
    info = RestaurantInfo(
        display_name="Nhà hàng Vị An",
        branches=[Branch(name="Cơ sở 1", address="12 Ngõ Huyện, Hà Nội")],
        hotline="0901 234 567",
        **over,
    )
    with env.factory() as session:
        save_restaurant_info(session, info)
        session.commit()


def confirmed_scenes(env: ApiEnv, dish: str, count: int = 2) -> list[uuid.UUID]:
    """`count` scenes of REAL clips (one each) the owner confirmed as `dish`."""
    scenes = []
    for _ in range(count):
        source = add_source(env.settings, env.factory)
        scene = add_scene(env.settings, env.factory, source, start_ms=0, end_ms=3000)
        add_label(env.factory, [dish], scene=scene)
        scenes.append(scene)
    return scenes


@pytest.fixture(autouse=True)
def no_frame_ocr(monkeypatch: pytest.MonkeyPatch) -> None:
    """The frame check needs the OCR models: tests that want it bring their own engine."""
    monkeypatch.setattr("vian_studio.sources.animated.frame_ocr", lambda settings: None)


@pytest.fixture
def on(build_env: ApiEnvBuilder) -> ApiEnv:
    """A signed-in app with the 3D drawing switched on."""
    env = build_env(render_threejs=True)
    env.login()
    return env


def templates(env: ApiEnv) -> dict[str, Any]:
    response = env.client.get("/api/animated/templates")
    assert response.status_code == 200, response.text
    return {item["id"]: item for item in response.json()["templates"]}


def create(env: ApiEnv, **body: Any) -> Any:
    return env.client.post("/api/animated/scenes", headers=env.headers, json=body)


def import_jobs(env: ApiEnv) -> list[Job]:
    with env.factory() as session:
        rows = list(session.scalars(select(Job).where(Job.kind == JobKind.SOURCE_IMPORT)))
        session.expunge_all()
    return rows


def code_of(response: Any) -> str:
    return str(response.json()["error"]["code"])


# ---- what can be made ----------------------------------------------------------------------


def test_with_no_menu_and_no_details_only_the_logo_can_be_made(on: ApiEnv) -> None:
    got = templates(on)
    assert list(got) == [
        "dish_title", "logo3d", "dish_carousel", "price_card", "place_card", "intro_card",
    ]  # fmt: skip
    assert [i for i, item in got.items() if item["available"]] == ["logo3d"]
    for item in got.values():
        if not item["available"]:
            assert "Thiếu ở nguồn" in item["reason"] and item["dishes"] == []
        assert not find_banned_words(item["label"] + item["note"] + (item["reason"] or ""))
    body = on.client.get("/api/animated/templates").json()
    assert body["enabled"] is True and body["disabled_reason"] is None
    assert body["seconds"] == [2, 3, 5] and body["label"] == LABEL


def test_the_switch_is_reported_when_the_drawing_is_off(env: ApiEnv) -> None:
    body = env.client.get("/api/animated/templates").json()
    assert body["enabled"] is False and "đang tắt" in body["disabled_reason"]
    assert len(body["templates"]) == 6  # still listed, so the tab can show them


def test_each_template_is_offered_only_for_what_the_sources_hold(on: ApiEnv) -> None:
    stock_menu(on)
    save_info(on)
    confirmed_scenes(on, "Chả cá lăng", 3)
    confirmed_scenes(on, "Canh chua", 1)  # one picture is not enough for a flight
    got = templates(on)
    assert got["dish_title"]["dishes"] == sorted(DISHES)
    assert got["price_card"]["dishes"] == [
        "Chả cá lăng",
        "Gỏi cuốn tôm thịt",
    ]  # Canh chua: no price
    assert got["dish_carousel"]["dishes"] == ["Chả cá lăng"]
    assert all(got[i]["available"] for i in ("dish_title", "price_card", "dish_carousel"))
    assert got["place_card"]["available"] and got["intro_card"]["available"]
    assert got["logo3d"]["available"] and got["logo3d"]["dishes"] == []


def test_a_menu_that_is_not_approved_or_has_no_unit_gives_no_dish_and_no_price(on: ApiEnv) -> None:
    seed_snapshot(on.factory, [("Chả cá lăng", [])], status="staged")  # type: ignore[arg-type]
    assert templates(on)["dish_title"]["available"] is False
    stock_menu(on, unit="đồng")  # a unit the app does not read: no price card
    got = templates(on)
    assert got["dish_title"]["available"] and got["price_card"]["available"] is False
    assert "không ghi giá" in got["price_card"]["reason"]


def test_a_price_without_its_vat_status_is_not_shown(on: ApiEnv) -> None:
    stock_menu(on, vat=None)
    assert templates(on)["price_card"]["available"] is False


def test_pictures_count_only_when_they_are_real_confirmed_scenes(on: ApiEnv) -> None:
    stock_menu(on)
    scenes = confirmed_scenes(on, "Chả cá lăng", 2)
    assert templates(on)["dish_carousel"]["available"]
    with on.factory() as session:  # one clip turns out to be made by the studio
        source = session.get(Scene, scenes[0]).source_video_id  # type: ignore[union-attr]
        row = session.get(SourceVideo, source)
        assert row is not None
        row.origin = "animated"
        session.commit()
    got = templates(on)["dish_carousel"]
    assert got["available"] is False and got["dishes"] == []
    unlabelled = add_source(on.settings, on.factory)  # a clip nobody confirmed does not count
    add_scene(on.settings, on.factory, unlabelled, start_ms=0, transcript="chả cá lăng")
    assert templates(on)["dish_carousel"]["available"] is False


# ---- queueing one --------------------------------------------------------------------------


def test_nothing_is_queued_while_the_drawing_is_off(env: ApiEnv) -> None:
    stock_menu(env)
    refused = create(env, template="logo3d", seconds=3)
    assert refused.status_code == 409 and code_of(refused) == "animated_disabled"
    assert import_jobs(env) == []


def test_a_template_without_its_source_is_refused_with_what_is_missing(on: ApiEnv) -> None:
    refused = create(on, template="place_card", seconds=3)
    assert refused.status_code == 409 and code_of(refused) == "animated_unavailable"
    assert "Thiếu ở nguồn" in refused.json()["error"]["message"]
    assert create(on, template="intro_card").status_code == 409
    assert create(on, template="dish_title", dish="Chả cá lăng").status_code == 409  # no menu
    stock_menu(on)
    assert create(on, template="dish_title").status_code == 409  # needs a dish
    unknown = create(on, template="dish_title", dish="Phở rồng lửa")
    assert (
        unknown.status_code == 409
        and "không có trong thực đơn" in unknown.json()["error"]["message"]
    )
    no_price = create(on, template="price_card", dish="Canh chua")
    assert no_price.status_code == 409 and "không ghi giá" in no_price.json()["error"]["message"]
    few = create(on, template="dish_carousel", dish="Chả cá lăng")
    assert few.status_code == 409 and "ít nhất 2" in few.json()["error"]["message"]
    assert import_jobs(on) == []


def test_bad_input_is_refused_before_anything_else(on: ApiEnv) -> None:
    stock_menu(on)
    assert create(on, template="spin_the_dish").status_code == 422
    assert create(on, template="dish_title", seconds=4, dish="Canh chua").status_code == 422
    assert create(on, template="logo3d", concept_id="nope").status_code == 422
    assert create(on, template="logo3d", concept_id=str(uuid.uuid4())).status_code == 404
    closed = seed(on, status=ConceptStatus.SCRIPTING, coverage=stored_coverage())
    refused = create(on, template="logo3d", concept_id=str(closed))
    assert refused.status_code == 409 and code_of(refused) == "concept_not_open"
    assert on.client.post("/api/animated/scenes", json={"template": "logo3d"}).status_code == 403
    assert import_jobs(on) == []


def test_a_dish_name_with_a_banned_word_never_reaches_a_card(on: ApiEnv) -> None:
    snapshot, _ = seed_snapshot(on.factory, [("Cá tunnel", [])])
    assert snapshot
    refused = create(on, template="dish_title", dish="Cá tunnel")
    assert refused.status_code == 409 and code_of(refused) == "animated_refused"
    assert import_jobs(on) == []


def test_the_request_queues_one_import_job_with_the_plan_and_the_label(on: ApiEnv) -> None:
    stock_menu(on)
    save_info(on)
    concept_id = seed(on, coverage=stored_coverage())
    response = create(on, template="price_card", seconds=5, dish="gỏi cuốn tôm thịt",
                      concept_id=str(concept_id))  # fmt: skip
    assert response.status_code == 202, response.text
    assert response.json()["kind"] == "source_import"
    [job] = import_jobs(on)
    payload = job.payload
    assert payload["origin"] == "animated" and "upload" not in payload
    assert payload["caption"] == f"{LABEL}: Thẻ giá - Gỏi cuốn tôm thịt"
    assert payload["origin_ref"] == {
        "template": "price_card", "seconds": 5, "dish": "Gỏi cuốn tôm thịt",
        "concept_id": str(concept_id),
    }  # fmt: skip
    plan = payload["animated"]
    assert plan["template"] == "price_card" and plan["seconds"] == 5
    assert [(line["role"], line["text"]) for line in plan["lines"]] == [
        ("brand", "Nhà hàng Vị An"),
        ("title", "Gỏi cuốn tôm thịt"),
        ("sub", "Vừa 170.000đ"),
        ("sub", "Nhỏ 119.000đ"),
        ("small", "Giá chưa gồm VAT"),
    ]
    again = create(on, template="price_card", seconds=5, dish="Gỏi cuốn tôm thịt",
                   concept_id=str(concept_id))  # fmt: skip
    assert again.json()["id"] == response.json()["id"]  # the same request is the same job
    with on.factory() as session:
        actions = [a.action for a in session.scalars(select(AuditEvent))]
    assert actions.count("animated.create") == 2


def test_the_words_of_every_card_come_from_the_sources_only(on: ApiEnv) -> None:
    stock_menu(on)
    save_info(on)
    confirmed_scenes(on, "Chả cá lăng", 2)

    def lines(**body: Any) -> list[tuple[str, str]]:
        job_id = create(on, **body).json()["id"]
        [job] = [j for j in import_jobs(on) if str(j.id) == job_id]
        return [(x["role"], x["text"]) for x in job.payload["animated"].get("lines", [])]

    assert lines(template="dish_title", dish="Chả cá lăng") == [
        ("brand", "Nhà hàng Vị An"), ("title", "Chả cá lăng"), ("small", "Món chính"),
    ]  # fmt: skip
    assert lines(template="price_card", dish="Chả cá lăng", seconds=2) == [
        ("brand", "Nhà hàng Vị An"), ("title", "Chả cá lăng"),
        ("sub", "250.000đ"), ("small", "Giá chưa gồm VAT"),
    ]  # fmt: skip
    assert lines(template="place_card") == [
        ("brand", "Nhà hàng Vị An"),
        ("label", "Cơ sở 1"),
        ("body", "12 Ngõ Huyện, Hà Nội"),
        ("accent", "Hotline: 0901 234 567"),
    ]  # no opening hours are saved anywhere, so none is shown
    assert lines(template="intro_card") == [("title", "Nhà hàng Vị An")]  # says "Nhà hàng" once
    assert lines(template="logo3d") == []
    carousel = create(on, template="dish_carousel", dish="Chả cá lăng").json()["id"]
    [job] = [j for j in import_jobs(on) if str(j.id) == carousel]
    assert len(job.payload["animated"]["images"]) == 2


def test_numbered_branch_names_are_written_alike_and_other_names_are_left_alone() -> None:
    from vian_studio.sources.animated import _short_name

    assert _short_name("Cơ Sở 1") == _short_name("cơ sở 1") == "Cơ sở 1"
    assert _short_name(" CƠ SỞ 2 ") == "Cơ sở 2" and _short_name("Chi Nhánh 3") == "Chi nhánh 3"
    assert _short_name("Hoàng Cầu") == "Hoàng Cầu"  # a place name keeps its capitals
    assert _short_name("Cơ sở Hà Đông") == "Cơ sở Hà Đông"


def test_the_address_card_lasts_300_ms_a_word_and_at_least_3_seconds(on: ApiEnv) -> None:
    stock_menu(on)
    save_info(on)  # 16 words: 4.8 s of reading + 0.8 s for the lines to come and go = 6 s
    job_id = create(on, template="place_card", seconds=2).json()["id"]
    [job] = [j for j in import_jobs(on) if str(j.id) == job_id]
    assert job.payload["animated"]["seconds"] == 6 and job.payload["origin_ref"]["seconds"] == 6
    long_id = create(on, template="place_card", seconds=5).json()["id"]
    [again] = [j for j in import_jobs(on) if str(j.id) == long_id]
    assert again.payload["animated"]["seconds"] == 6  # asking for 5 s does not make it unreadable


def test_the_intro_card_adds_nha_hang_when_the_name_does_not_say_it(on: ApiEnv) -> None:
    stock_menu(on)  # no restaurant details saved: the name in the menu file, "Vị An"
    job_id = create(on, template="intro_card", seconds=2).json()["id"]
    [job] = [j for j in import_jobs(on) if str(j.id) == job_id]
    assert [(x["role"], x["text"]) for x in job.payload["animated"]["lines"]] == [
        ("small", "Nhà hàng"), ("title", "Vị An"),
    ]  # fmt: skip


def test_the_price_card_says_nothing_about_vat_when_the_menu_includes_it(on: ApiEnv) -> None:
    stock_menu(on, vat=True)
    job_id = create(on, template="price_card", dish="Chả cá lăng").json()["id"]
    [job] = [j for j in import_jobs(on) if str(j.id) == job_id]
    assert [x["text"] for x in job.payload["animated"]["lines"]] == [
        "Vị An",
        "Chả cá lăng",
        "250.000đ",
    ]  # no restaurant details saved: the name of the menu file


# ---- the worker: draw, import, label ---------------------------------------------------------


def fake_animator(seen: list[dict[str, Any]]) -> Callable[[JobContext, dict[str, Any]], Path]:
    def draw(ctx: JobContext, plan: dict[str, Any]) -> Path:
        seen.append(plan)
        inbox = ctx.settings.data_root / "inbox" / "video"
        inbox.mkdir(parents=True, exist_ok=True)
        return no_audio(inbox / f"animated-{uuid.uuid4().hex}.mp4", seconds=1.0)

    return draw


def run_import(env: ApiEnv, animate: Any) -> JobRunner:
    runner = JobRunner(env.settings, env.factory)
    runner.register(JobKind.SOURCE_IMPORT, make_source_import_handler(animate=animate))
    runner.run_pending()
    return runner


def animated_source(env: ApiEnv) -> SourceVideo:
    with env.factory() as session:
        row = session.scalars(select(SourceVideo).where(SourceVideo.origin == "animated")).one()
        session.expunge(row)
        return row


def test_the_worker_draws_the_plan_and_imports_a_labelled_clip(on: ApiEnv) -> None:
    stock_menu(on)
    save_info(on)
    concept_id = seed(on, coverage=stored_coverage())
    create(on, template="dish_title", dish="Canh chua", seconds=2, concept_id=str(concept_id))
    seen: list[dict[str, Any]] = []
    run_import(on, fake_animator(seen))

    assert [p["template"] for p in seen] == ["dish_title"] and seen[0]["seconds"] == 2
    source = animated_source(on)
    assert source.origin == "animated" and source.caption == f"{LABEL}: Thẻ tên món - Canh chua"
    assert streams(on.settings, on.settings.data_root / str(source.file_path)) == ["video"]
    assert source.extracted_meta is not None
    assert source.extracted_meta["animated"] == {
        "template": "dish_title", "seconds": 2, "dish": "Canh chua",
        "concept_id": str(concept_id),
    }  # fmt: skip
    assert source.extracted_meta["animated_lines"] == ["Nhà hàng Vị An", "Canh chua", "Canh"]
    assert source.extracted_meta["audio_removed"] is True
    assert animated_concept_id(source.extracted_meta) == concept_id
    assert made_clip_concept_id(source.extracted_meta) == concept_id
    assert inbox_is_empty(on)  # the drawn file was taken in, nothing left over
    with on.factory() as session:
        [job] = [j for j in session.scalars(select(Job)) if j.kind is JobKind.SOURCE_IMPORT]
        assert job.status is JobStatus.SUCCEEDED
        result = job.result or {}
        assert result["origin"] == "animated" and result["origin_label"] == LABEL
        assert result["source_id"] == str(source.id)
        kinds = {j.kind for j in session.scalars(select(Job))}
        assert JobKind.SOURCE_ANALYZE in kinds  # analysed and indexed like any clip
    detail = on.client.get(f"/api/sources/{source.id}").json()
    assert detail["origin"] == "animated" and detail["origin_label"] == LABEL
    assert any("không phải cảnh quay thật" in w for w in detail["warnings"])
    assert any("không dùng để nói về món" in w for w in detail["warnings"])
    listed = {i["id"]: i for i in on.client.get("/api/sources").json()["items"]}
    assert listed[str(source.id)]["origin_label"] == LABEL


def test_the_label_and_warnings_say_the_machine_made_it_and_pass_the_filter() -> None:
    assert origin_label("animated") == LABEL
    for text in [LABEL, *origin_warnings("animated")]:
        assert text and not find_banned_words(text) and not technical_codes(text)


def test_an_animated_scene_never_names_a_dish_even_when_its_card_says_the_name(on: ApiEnv) -> None:
    stock_menu(on)
    create(on, template="dish_title", dish="Chả cá lăng")
    run_import(on, fake_animator([]))
    source = animated_source(on)
    scene = add_scene(on.settings, on.factory, source.id, start_ms=0, transcript="Chả cá lăng")
    with on.factory() as session:
        row = session.get(Scene, scene)
        assert row is not None
        row.ocr = [{"text": "Chả cá lăng"}]  # the card's own text, read back from its pictures
        session.commit()
    add_label(on.factory, ["Chả cá lăng"], scene=scene)  # even an owner's confirmation
    with on.factory() as session:
        shown = verified_dishes_by_scene(
            session, EvidenceResolver(on.settings, on.factory), [scene]
        )
        assert shown == {scene: []}
        assert owner_dishes_by_ref(session, [str(scene)]) == {str(scene): frozenset()}
    # the same words on a REAL clip do name the dish: only the origin makes the difference
    real = add_source(on.settings, on.factory)
    twin = add_scene(on.settings, on.factory, real, start_ms=0, transcript="Chả cá lăng")
    with on.factory() as session:
        row = session.get(Scene, twin)
        assert row is not None
        row.ocr = [{"text": "Chả cá lăng"}]
        session.commit()
    with on.factory() as session:
        shown = verified_dishes_by_scene(session, EvidenceResolver(on.settings, on.factory), [twin])
        assert shown == {twin: ["Chả cá lăng"]}


def test_a_drawing_that_fails_fails_the_job_and_leaves_no_file(on: ApiEnv) -> None:
    stock_menu(on)
    create(on, template="logo3d")

    def broken(ctx: JobContext, plan: dict[str, Any]) -> Path:
        raise JobError("Chưa cài bộ dựng hiệu ứng 3D.")

    run_import(on, broken)
    with on.factory() as session:
        [job] = [j for j in session.scalars(select(Job)) if j.kind is JobKind.SOURCE_IMPORT]
        assert job.status is JobStatus.FAILED and "bộ dựng" in str(job.last_error)
        assert session.scalars(select(SourceVideo)).first() is None
    assert inbox_is_empty(on)


def test_a_plan_that_is_not_an_animated_import_is_refused(on: ApiEnv) -> None:
    from vian_studio.jobs.service import JobService

    JobService(on.factory).enqueue(
        JobKind.SOURCE_IMPORT,
        {"animated": {"template": "logo3d", "seconds": 3}, "caption": "x"},
        dedupe_key="animated:forged",
    )
    drawn: list[dict[str, Any]] = []
    run_import(on, fake_animator(drawn))
    assert drawn == []  # without origin "animated" the plan is never drawn
    with on.factory() as session:
        [job] = [j for j in session.scalars(select(Job)) if j.kind is JobKind.SOURCE_IMPORT]
        assert job.status is JobStatus.FAILED


def test_a_plan_the_filter_refuses_is_not_drawn_even_from_a_stored_payload(on: ApiEnv) -> None:
    from vian_studio.jobs.service import JobService

    JobService(on.factory).enqueue(
        JobKind.SOURCE_IMPORT,
        {
            "animated": {
                "template": "dish_title",
                "seconds": 3,
                "lines": [{"text": "Job nhanh", "role": "title"}],
            },
            "origin": "animated",
        },
        dedupe_key="animated:forged2",
    )
    run_import(on, None)  # the real maker: the plan is refused before any tool is looked for
    with on.factory() as session:
        [job] = [j for j in session.scalars(select(Job)) if j.kind is JobKind.SOURCE_IMPORT]
        assert job.status is JobStatus.FAILED
    assert inbox_is_empty(on)


def maker_ctx(env: ApiEnv) -> JobContext:
    return JobContext(uuid.uuid4(), 1, env.settings, env.factory)


def test_the_real_maker_refuses_when_the_drawing_is_off_or_a_picture_is_gone(env: ApiEnv) -> None:
    plan = {"template": "logo3d", "seconds": 2}
    with pytest.raises(JobError, match="đang tắt"):
        make_animated_clip(maker_ctx(env), plan)
    assert inbox_is_empty(env)
    carousel = {
        "template": "dish_carousel",
        "seconds": 3,
        "images": [{"scene_id": str(uuid.uuid4()), "keyframe": 1}] * 2,
    }
    with pytest.raises(JobError, match="Thiếu ở nguồn"):  # both pictures gone: nothing to draw
        make_animated_clip(maker_ctx(env), carousel)


def test_the_real_maker_draws_into_the_inbox_with_the_stage(
    on: ApiEnv, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from vian_studio.rendering.threejs import animated as drawing

    drawn: dict[str, Any] = {}

    def fake_render(stage: Any, plan: Any, out: Path, *, images: Any = ()) -> None:
        drawn.update(plan=plan, out=out, images=list(images))
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(b"mp4")

    monkeypatch.setattr(drawing, "render_animated", fake_render)
    stock_menu(on)
    scenes = confirmed_scenes(on, "Chả cá lăng", 2)
    for scene in scenes:  # real picture files behind the keyframes
        with on.factory() as session:
            row = session.get(Scene, scene)
            assert row is not None
            Image.new("RGB", (64, 64)).save(on.settings.data_root / row.keyframes[0], "WEBP")
    create(on, template="dish_carousel", dish="Chả cá lăng")
    [job] = import_jobs(on)
    out = make_animated_clip(maker_ctx(on), job.payload["animated"])
    assert out == drawn["out"] and out.parent == on.settings.data_root / "inbox" / "video"
    assert out.name.startswith("animated-") and out.suffix == ".mp4"
    assert [p.name for p in drawn["images"]] == ["keyframe_01.webp", "keyframe_01.webp"]


# ---- the carousel's pictures are full-size frames of the source clips ------------------------


def clip_with_file(env: ApiEnv, relative: str = "originals/abc/source.mp4") -> uuid.UUID:
    from tests.helpers.media_factory import HEIGHT, WIDTH  # noqa: F401

    source = add_source(env.settings, env.factory)
    path = env.settings.data_root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    no_audio(path, seconds=2.0)
    with env.factory() as session:
        row = session.get(SourceVideo, source)
        assert row is not None
        row.file_path = relative
        session.commit()
    return source


def test_a_carousel_card_is_the_sharpest_frame_of_the_source_clip_at_full_size_and_kept(
    on: ApiEnv, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tests.helpers.media_factory import HEIGHT, WIDTH

    from vian_studio.rendering.threejs.animated import ImageRef
    from vian_studio.sources import animated as module
    from vian_studio.sources import scene_frames

    source = clip_with_file(on)
    scene = add_scene(on.settings, on.factory, source, start_ms=0, end_ms=2000)  # tiny keyframe
    ctx = maker_ctx(on)
    first = module.picture_of(ctx, ImageRef(str(scene), 1))
    assert first.parent == on.settings.data_root / "cache" / "animated" / "frames"
    assert first.name.startswith(f"{scene}-best-") and first.suffix == ".png"
    with Image.open(first) as picture:
        assert picture.size == (WIDTH, HEIGHT)  # the clip's own size, not the small keyframe

    def refuse(*args: Any, **kwargs: Any) -> Path:
        raise AssertionError("ffmpeg ran again for a scene that is cached")

    monkeypatch.setattr(scene_frames, "run_tool", refuse)
    assert module.picture_of(ctx, ImageRef(str(scene), 1)) == first  # one file per scene


def test_a_clip_that_is_gone_gives_the_small_keyframe_and_a_scene_that_is_gone_an_error(
    on: ApiEnv,
) -> None:
    from vian_studio.rendering.threejs.animated import ImageRef
    from vian_studio.sources import animated as module

    nofile = add_source(on.settings, on.factory)
    scene = add_scene(on.settings, on.factory, nofile, start_ms=0, end_ms=2000)
    ctx = maker_ctx(on)
    assert module.picture_of(ctx, ImageRef(str(scene), 1)).name == "keyframe_01.webp"
    lost = clip_with_file(on, "originals/lost/source.mp4")
    other = add_scene(on.settings, on.factory, lost, start_ms=0, end_ms=2000)
    (on.settings.data_root / "originals" / "lost" / "source.mp4").unlink()
    assert module.picture_of(ctx, ImageRef(str(other), 1)).name == "keyframe_01.webp"
    with pytest.raises(JobError, match="không còn trong kho"):
        module.picture_of(ctx, ImageRef(str(uuid.uuid4()), 1))
    with pytest.raises(JobError):
        module.picture_of(ctx, ImageRef("not-a-uuid", 1))


# ---- which scenes a carousel may show --------------------------------------------------------


def scene_of(
    env: ApiEnv, dishes: list[str], *, ocr: list[dict[str, Any]] | None = None, size: bool = False
) -> uuid.UUID:
    """A scene of its own real clip, the owner confirmed as `dishes`, with `ocr` spans; `size`
    writes a real keyframe so a text box can be measured against the frame."""
    source = add_source(env.settings, env.factory)
    scene = add_scene(env.settings, env.factory, source, start_ms=0, end_ms=3000)
    add_label(env.factory, dishes, scene=scene)
    with env.factory() as session:
        row = session.get(Scene, scene)
        assert row is not None
        if ocr is not None:
            for span in ocr:
                span["keyframe"] = row.keyframes[0]
            row.ocr = ocr
            session.commit()
        if size:
            Image.new("RGB", (540, 960)).save(env.settings.data_root / row.keyframes[0], "WEBP")
    return scene


def span(text: str, width: int, height: int) -> dict[str, Any]:
    return {
        "text": text,
        "confidence": 0.9,
        "box": [[10, 10], [10 + width, 10], [10 + width, 10 + height], [10, 10 + height]],
    }


def carousel_for(env: ApiEnv, dish: str = "Chả cá lăng") -> list[str]:
    response = create(env, template="dish_carousel", dish=dish)
    assert response.status_code == 202, response.text
    [job] = [j for j in import_jobs(env) if str(j.id) == response.json()["id"]]
    return [image["scene_id"] for image in job.payload["animated"]["images"]]


def test_only_scenes_whose_verified_dishes_include_that_very_dish_are_shown(on: ApiEnv) -> None:
    stock_menu(on)
    for _ in range(2):
        scene_of(on, ["Canh chua"])  # confirmed, but another dish
    got = templates(on)["dish_carousel"]
    assert got["dishes"] == ["Canh chua"]  # no filling Chả cá lăng with scenes of another dish
    refused = create(on, template="dish_carousel", dish="Chả cá lăng")
    assert refused.status_code == 409 and "Thiếu ở nguồn" in refused.json()["error"]["message"]
    mixed = [scene_of(on, ["Chả cá lăng", "Canh chua"]), scene_of(on, ["Chả cá lăng"])]
    assert templates(on)["dish_carousel"]["dishes"] == ["Canh chua", "Chả cá lăng"]
    assert set(carousel_for(on)) == {
        str(s) for s in mixed
    }  # a scene that has it among others counts


def test_scenes_with_blocking_text_are_left_out_and_clean_ones_come_first(on: ApiEnv) -> None:
    stock_menu(on)
    blocked_words = scene_of(
        on, ["Chả cá lăng"], ocr=[span("giá chỉ từ hôm nay", 40, 10)], size=True
    )
    blocked_area = scene_of(on, ["Chả cá lăng"], ocr=[span("Vị An", 200, 100)], size=True)
    assert templates(on)["dish_carousel"]["available"] is False  # nothing clean: no filler
    small_text = scene_of(on, ["Chả cá lăng"], ocr=[span("Vị An", 60, 20)], size=True)
    multi = scene_of(on, ["Chả cá lăng", "Canh chua"])
    clean = scene_of(on, ["Chả cá lăng"])
    shown = carousel_for(on)
    assert str(blocked_words) not in shown and str(blocked_area) not in shown
    # the worst of the three first, the best (one dish, no text at all) last: it fills the screen
    assert shown == [str(small_text), str(multi), str(clean)]


def test_two_small_boxes_on_one_keyframe_reaching_swirl_share_are_excluded(on: ApiEnv) -> None:
    stock_menu(on)
    # Each box is 45x100 = 4500 px (~0.87% of 540x960), together ~1.74% >= 1.5% (SWIRL_TEXT_SHARE)
    two_boxes = scene_of(
        on,
        ["Chả cá lăng"],
        ocr=[span("A", 45, 100), span("B", 45, 100)],
        size=True,
    )
    clean1 = scene_of(on, ["Chả cá lăng"])
    clean2 = scene_of(on, ["Chả cá lăng"])
    shown = carousel_for(on)
    assert str(two_boxes) not in shown
    assert set(shown) == {str(clean1), str(clean2)}


def test_one_scene_is_not_enough_for_a_carousel_two_are(on: ApiEnv) -> None:
    stock_menu(on)
    scene_of(on, ["Chả cá lăng"])
    assert templates(on)["dish_carousel"]["available"] is False  # one scene is not enough
    scene_of(on, ["Chả cá lăng"])
    assert templates(on)["dish_carousel"]["available"] is True


# ---- the frame check: text in a cut frame drops the scene --------------------------------------


class TextyOcr:
    """A fake OCR engine: it reads a word in the frames of the scenes it is told about."""

    def __init__(self, texty: set[uuid.UUID], broken: set[uuid.UUID] | None = None) -> None:
        self.texty = {str(s) for s in texty}
        self.broken = {str(s) for s in broken or set()}
        self.read_files: list[str] = []

    def read(self, image: Path) -> list[Any]:
        from vian_studio.intelligence.protocols import OcrSpan

        self.read_files.append(image.name)
        if any(s in str(image) for s in self.broken):
            raise OSError("unreadable")
        if any(s in str(image) for s in self.texty):
            return [OcrSpan("TRANG", 0.9, ((0, 0), (100, 0), (100, 40), (0, 40)))]
        return [OcrSpan("Tr ,", 0.33, ((0, 0), (10, 0), (10, 10), (0, 10)))]  # noise: not text


def carousel_plan(on: ApiEnv, count: int = 3) -> tuple[Any, list[uuid.UUID]]:
    """A plan over scenes of `count` real clips with files (the last is the best)."""
    from vian_studio.rendering.threejs.animated import (
        AnimatedPlan,
        AnimatedTemplate,
        ImageRef,
    )

    scenes = []
    for n in range(count):
        source = clip_with_file(on, f"originals/clip{n}/source.mp4")
        scenes.append(add_scene(on.settings, on.factory, source, start_ms=0, end_ms=2000))
    plan = AnimatedPlan(
        AnimatedTemplate.DISH_CAROUSEL,
        5,
        images=tuple(ImageRef(str(s), 1) for s in scenes),
        dish="Chả cá lăng",
    )
    return plan, scenes


def test_a_frame_with_text_is_dropped_and_the_next_scene_takes_its_place(
    on: ApiEnv, monkeypatch: pytest.MonkeyPatch
) -> None:
    from vian_studio.sources import animated as module

    plan, (a, b, c) = carousel_plan(on)
    ocr = TextyOcr({c})  # the best scene has a word on it
    monkeypatch.setattr(module, "frame_ocr", lambda settings: ocr)
    kept, files = module._clean_pictures(maker_ctx(on), plan)
    assert [i.scene_id for i in kept.images] == [str(a), str(b)]  # the best of the rest last
    assert [str(s) in f.name for s, f in zip((a, b), files, strict=True)] == [True, True]
    assert len(ocr.read_files) == 3  # only the candidate frames were read, once each


def test_noise_is_not_text_and_a_frame_that_cannot_be_read_is_skipped(
    on: ApiEnv, monkeypatch: pytest.MonkeyPatch
) -> None:
    from vian_studio.sources import animated as module

    plan, (a, b, c) = carousel_plan(on)
    monkeypatch.setattr(module, "frame_ocr", lambda settings: TextyOcr(set(), broken={b}))
    kept, _ = module._clean_pictures(maker_ctx(on), plan)
    assert [i.scene_id for i in kept.images] == [str(a), str(c)]  # b could not be read: left out


def test_fewer_than_two_clean_frames_draw_nothing(
    on: ApiEnv, monkeypatch: pytest.MonkeyPatch
) -> None:
    from vian_studio.sources import animated as module

    plan, (a, b, c) = carousel_plan(on)
    monkeypatch.setattr(module, "frame_ocr", lambda settings: TextyOcr({a, b}))
    with pytest.raises(JobError, match="Thiếu ở nguồn"):
        module._clean_pictures(maker_ctx(on), plan)


def test_without_an_ocr_the_frames_are_all_kept(on: ApiEnv) -> None:
    from vian_studio.sources import animated as module

    plan, scenes = carousel_plan(on)
    kept, files = module._clean_pictures(maker_ctx(on), plan)  # the fixture: no OCR
    assert [i.scene_id for i in kept.images] == [str(s) for s in scenes] and len(files) == 3


def test_a_scene_taken_out_after_the_plan_was_made_is_not_drawn(on: ApiEnv) -> None:
    from vian_studio.sources import animated as module

    plan, (a, b, c, d) = carousel_plan(on, 4)
    out = on.client.post(
        "/api/animated/templates/dish_carousel/exclusions",
        headers=on.headers,
        json={"scene_id": str(c)},
    )
    assert out.status_code == 200
    kept, _ = module._clean_pictures(maker_ctx(on), plan)
    assert str(c) not in [i.scene_id for i in kept.images] and len(kept.images) == 3


def test_a_plan_keeps_at_most_eight_candidates_and_the_listing_twelve_scenes(on: ApiEnv) -> None:
    stock_menu(on)
    scenes = [scene_of(on, ["Chả cá lăng"]) for _ in range(14)]
    shown = carousel_for(on)
    assert len(shown) == 8 and set(shown) <= {str(s) for s in scenes}
    carousel = templates(on)["dish_carousel"]
    assert len([c for c in carousel["candidates"] if c["dish"] == "Chả cá lăng"]) == 12


# ---- "Bỏ cảnh này": taking a scene out of the carousel and back --------------------------------


def exclusions(env: ApiEnv, template: str = "dish_carousel") -> str:
    return f"/api/animated/templates/{template}/exclusions"


def test_the_listing_shows_the_candidate_scenes_and_those_taken_out(on: ApiEnv) -> None:
    stock_menu(on)
    scenes = [scene_of(on, ["Chả cá lăng"]) for _ in range(3)]
    listed = templates(on)["dish_carousel"]
    assert {c["scene_id"] for c in listed["candidates"]} == {str(s) for s in scenes}
    first = listed["candidates"][0]
    assert first["dish"] == "Chả cá lăng" and first["excluded"] is False
    assert first["thumbnail_url"] == f"/api/media/keyframe-{first['scene_id']}-1"
    assert all(not templates(on)[t]["candidates"] for t in ("dish_title", "logo3d", "price_card"))


def test_taking_a_scene_out_keeps_it_out_of_the_carousel_until_it_is_restored(on: ApiEnv) -> None:
    stock_menu(on)
    a, b, c = (scene_of(on, ["Chả cá lăng"]) for _ in range(3))
    done = on.client.post(exclusions(on), headers=on.headers, json={"scene_id": str(c)})
    assert done.status_code == 200, done.text
    assert done.json() == {
        "template": "dish_carousel", "scene_id": str(c), "excluded": True, "changed": True,
        "excluded_scenes": [str(c)],
    }  # fmt: skip
    listed = {x["scene_id"]: x for x in templates(on)["dish_carousel"]["candidates"]}
    assert listed[str(c)]["excluded"] is True and listed[str(a)]["excluded"] is False
    assert str(c) not in carousel_for(on)  # not drawn
    assert (
        on.client.post(exclusions(on), headers=on.headers, json={"scene_id": str(b)}).status_code
        == 200
    )
    assert templates(on)["dish_carousel"]["available"] is False  # one scene is left: not enough
    assert (
        "Thiếu ở nguồn"
        in create(on, template="dish_carousel", dish="Chả cá lăng").json()["error"]["message"]
    )
    back = on.client.delete(f"{exclusions(on)}/{b}", headers=on.headers)
    assert back.status_code == 200 and back.json()["changed"] is True
    assert back.json()["excluded_scenes"] == [str(c)]
    assert templates(on)["dish_carousel"]["available"] is True
    assert (
        on.client.delete(f"{exclusions(on)}/{c}", headers=on.headers).json()["excluded_scenes"]
        == []
    )


def test_an_exclusion_is_refused_for_what_is_not_a_library_scene_of_a_scene_template(
    on: ApiEnv,
) -> None:
    stock_menu(on)
    scene = scene_of(on, ["Chả cá lăng"])
    post = lambda template, scene_id: on.client.post(  # noqa: E731
        exclusions(on, template), headers=on.headers, json={"scene_id": str(scene_id)}
    )
    assert post("logo3d", scene).status_code == 409
    assert post("logo3d", scene).json()["error"]["code"] == "animated_no_scenes"
    assert post("spin_the_dish", scene).status_code == 404
    assert post("dish_carousel", uuid.uuid4()).status_code == 404
    made = add_scene(on.settings, on.factory, add_source(on.settings, on.factory), start_ms=0)
    with on.factory() as session:  # a scene of a clip the studio drew
        row = session.get(Scene, made)
        assert row is not None
        source = session.get(SourceVideo, row.source_video_id)
        assert source is not None
        source.origin = "animated"
        session.commit()
    refused = post("dish_carousel", made)
    assert refused.status_code == 409 and refused.json()["error"]["code"] == "animated_not_real"
    assert (
        on.client.post(exclusions(on), json={"scene_id": str(scene)}).status_code == 403
    )  # no CSRF


def test_the_exclusions_are_kept_per_template_in_the_settings_table(on: ApiEnv) -> None:
    from vian_studio.models import Setting

    scene = scene_of(on, ["Chả cá lăng"])
    on.client.post(exclusions(on), headers=on.headers, json={"scene_id": str(scene)})
    with on.factory() as session:
        row = session.get(Setting, "animated_exclusions")
        assert row is not None and row.value == {"dish_carousel": [str(scene)]}
    on.client.delete(f"{exclusions(on)}/{scene}", headers=on.headers)
    with on.factory() as session:
        row = session.get(Setting, "animated_exclusions")
        assert row is not None and row.value == {}


def test_the_listing_warns_when_the_frames_cannot_be_checked_for_text(
    build_env: ApiEnvBuilder,
) -> None:
    env = build_env(ocr_provider="none")
    env.login()
    warned = templates(env)["dish_carousel"]["warning"]
    assert warned and "đọc chữ" in warned and not find_banned_words(warned)
    assert templates(env)["logo3d"]["warning"] is None


# ---- the idea is checked again -------------------------------------------------------------


def animated_for_idea(env: ApiEnv, concept_id: uuid.UUID, count: int = 4) -> uuid.UUID:
    stock_menu(env)
    save_info(env)
    assert create(env, template="intro_card", concept_id=str(concept_id)).status_code == 202
    run_import(env, fake_animator([]))
    source = animated_source(env).id
    for n in range(count):
        add_scene(env.settings, env.factory, source, start_ms=n * 4000, end_ms=n * 4000 + 3000)
    return source


def hits(env: ApiEnv, source: uuid.UUID) -> list[Any]:
    with env.factory() as session:
        rows = session.scalars(
            select(Scene).where(Scene.source_video_id == source).order_by(Scene.start_ms)
        )
        return [hit_of(scene) for scene in rows]


def test_the_idea_is_checked_again_when_its_animated_scene_is_indexed(on: ApiEnv) -> None:
    concept_id = seed(on, coverage=stored_coverage())
    source = animated_for_idea(on, concept_id)
    note = recheck_after_flow_import(
        on.settings,
        on.factory,
        EverySceneSearch(hits(on, source)),
        EvidenceResolver(on.settings, on.factory),
        source,
    )
    assert note == {"concept_id": str(concept_id), "ok": True, "missing": 0}
    coverage = stored(on, concept_id)["coverage"]
    assert coverage["ok"] is True and coverage["missing"] == []
    assert len(coverage["covered"]) == len(SHOTS)


def test_a_shot_that_names_a_dish_stays_missing_after_an_animated_scene(on: ApiEnv) -> None:
    shots = [
        {"shot_query": "nồi sôi", "duration_ms": 2000},
        {"shot_query": "chả cá", "needs_dish": "Chả cá lăng", "duration_ms": 2000},
    ]
    concept_id = seed(on, shots=shots, coverage={"ok": False, "covered": [], "missing": []})
    source = animated_for_idea(on, concept_id)
    note = recheck_after_flow_import(
        on.settings,
        on.factory,
        EverySceneSearch(hits(on, source)),
        EvidenceResolver(on.settings, on.factory),
        source,
    )
    assert note["ok"] is False and note["missing"] == 1
    assert [m["shot_index"] for m in stored(on, concept_id)["coverage"]["missing"]] == [1]


def test_the_index_job_checks_the_idea_of_an_animated_scene_only(on: ApiEnv) -> None:
    from tests.fakes.intelligence import FakeEmbedder

    from vian_studio.intelligence.indexing import _recheck_flow_idea

    concept_id = seed(on, coverage=stored_coverage())
    source = animated_for_idea(on, concept_id)
    ctx = maker_ctx(on)
    note = _recheck_flow_idea(ctx, source, FakeEmbedder())
    assert note is not None and note["concept_id"] == str(concept_id)
    assert note["ok"] is False  # nothing is indexed in this test: the shots stay missing
    assert stored(on, concept_id)["coverage"]["ok"] is False


def test_an_animated_scene_made_without_an_idea_only_joins_the_library(on: ApiEnv) -> None:
    from tests.fakes.intelligence import FakeEmbedder

    from vian_studio.intelligence.indexing import _recheck_flow_idea

    stock_menu(on)
    create(on, template="logo3d")
    run_import(on, fake_animator([]))
    source = animated_source(on)
    assert animated_concept_id(source.extracted_meta) is None
    assert _recheck_flow_idea(maker_ctx(on), source.id, FakeEmbedder()) is None


def test_a_forged_reference_is_read_as_none() -> None:
    assert animated_concept_id(None) is None and animated_concept_id({}) is None
    assert animated_concept_id({"animated": "x"}) is None
    assert animated_concept_id({"animated": {"concept_id": "not-a-uuid"}}) is None
    assert animated_concept_id({"animated": {"template": "logo3d"}}) is None
    wanted = uuid.uuid4()
    assert animated_concept_id({"animated": {"concept_id": str(wanted)}}) == wanted
    flow = {"flow": {"concept_id": str(wanted), "job_id": str(uuid.uuid4())}}
    assert made_clip_concept_id(flow) == wanted
