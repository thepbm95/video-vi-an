"""A clip from Flow comes back (phase B, W2): imported with its sound cut, marked as made by an AI,
never evidence of a dish, its package marked imported, the idea's library checked again; and the
Flow packages made together with the choice "Flow" of the missing shots."""

import hashlib
import uuid
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import select
from tests.helpers.brand import seed_snapshot
from tests.helpers.dish_labels import add_label
from tests.helpers.media_factory import two_scenes_with_audio
from tests.helpers.scenes import add_scene, add_source, make_factory, make_settings
from tests.integration.api.conftest import ApiEnv
from tests.integration.api.test_coverage_routes import (
    SHOTS,
    seed,
    stored,
    stored_coverage,
)
from tests.integration.api.test_flow_routes import body as job_body
from tests.integration.api.test_flow_routes import make, nothing_written, ready
from tests.unit.media.test_strip_audio import streams
from tests.unit.planning.test_coverage_flow import EverySceneSearch, hit_of

from vian_studio.brand.evidence import EvidenceResolver
from vian_studio.domain.enums import (
    ConceptStatus,
    EvidenceStatus,
    JobKind,
    JobStatus,
    SourceOrigin,
)
from vian_studio.flow.intake import flow_ref, mark_job_imported, recheck_after_flow_import
from vian_studio.intelligence.dish_labels import owner_dishes_by_ref
from vian_studio.jobs.runner import JobRunner
from vian_studio.jobs.service import JobService
from vian_studio.models import AuditEvent, FeedbackEvent, Job, Scene, SourceVideo
from vian_studio.planning.claims import ClaimChecker
from vian_studio.planning.coverage import ShotNeed
from vian_studio.planning.coverage_flow import CoverageChecker
from vian_studio.planning.display_text import find_banned_words, technical_codes
from vian_studio.sources.import_service import SourceImportError, SourceImportService
from vian_studio.sources.jobs import make_source_import_handler
from vian_studio.sources.origin import ORIGIN_LABELS, origin_label, origin_warnings
from vian_studio.sources.schemas import ManualImport
from vian_studio.sources.yt_dlp_client import YtDlpClient

MP4 = b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 64
REF = {"concept_id": str(uuid.uuid4()), "job_id": str(uuid.uuid4()), "shot_index": 1}


def video_bytes(tmp_path: Path) -> bytes:
    return two_scenes_with_audio(tmp_path / "flow-made.mp4").read_bytes()


def upload(env: ApiEnv, concept_id: uuid.UUID, job_id: str, content: bytes = MP4) -> Any:
    return env.client.post(
        f"/api/concepts/{concept_id}/flow-jobs/{job_id}/import",
        content=content,
        headers={**env.headers, "Content-Type": "video/mp4"},
    )


def import_jobs(env: ApiEnv) -> list[Job]:
    with env.factory() as session:
        rows = list(session.scalars(select(Job).where(Job.kind == JobKind.SOURCE_IMPORT)))
        session.expunge_all()
    return rows


def inbox_is_empty(env: ApiEnv) -> bool:
    inbox = env.settings.data_root / "inbox" / "video"
    return not inbox.exists() or not any(inbox.iterdir())


def run_import(env: ApiEnv) -> JobRunner:
    runner = JobRunner(env.settings, env.factory)
    runner.register(JobKind.SOURCE_IMPORT, make_source_import_handler())
    runner.run_pending()
    return runner


def make_service(tmp_path: Path) -> tuple[SourceImportService, Any, Any]:
    settings = make_settings(tmp_path)
    factory = make_factory(settings)
    service = SourceImportService(
        settings, factory, JobService(factory), YtDlpClient(command=("never-run",))
    )
    (settings.data_root / "inbox" / "video").mkdir(parents=True)
    return service, settings, factory


# ---- the import: sound cut, marked as AI --------------------------------------------------------


def test_a_flow_clip_is_stored_without_sound_and_marked_as_made_by_an_ai(tmp_path: Path) -> None:
    service, settings, factory = make_service(tmp_path)
    clip = two_scenes_with_audio(settings.data_root / "inbox" / "video" / "flow.mp4")
    assert streams(settings, clip) == ["video", "audio"]
    meta = ManualImport(caption="Cảnh do AI tạo: nồi", origin=SourceOrigin.FLOW, origin_ref=REF)
    source = service.import_local(clip, meta)

    stored_file = settings.data_root / str(source.file_path)
    assert streams(settings, stored_file) == ["video"]  # the sound is gone
    assert source.hash == hashlib.sha256(stored_file.read_bytes()).hexdigest()  # hash = bytes kept
    assert source.origin == "flow"
    assert source.extracted_meta is not None
    assert source.extracted_meta["audio_removed"] is True
    assert source.extracted_meta["flow"] == REF
    assert streams(settings, clip) == ["video", "audio"]  # the uploaded file is only read
    assert [p.name for p in clip.parent.iterdir()] == ["flow.mp4"]  # no temp copy left behind
    assert list(settings.data_root.rglob("source.*")) == [stored_file]
    with factory() as session:
        jobs = list(session.scalars(select(Job)))
    assert [j.kind for j in jobs] == [JobKind.SOURCE_ANALYZE]  # analysed like any clip

    again = service.import_local(clip, meta)  # the same file again is the same clip
    assert again.id == source.id


def test_real_footage_is_stored_as_it_is_with_its_sound_and_no_origin(tmp_path: Path) -> None:
    service, settings, _ = make_service(tmp_path)
    clip = two_scenes_with_audio(settings.data_root / "inbox" / "video" / "real.mp4")
    source = service.import_local(clip, ManualImport(caption="Bếp"))
    stored_file = settings.data_root / str(source.file_path)
    assert source.origin is None
    assert stored_file.read_bytes() == clip.read_bytes()
    assert streams(settings, stored_file) == ["video", "audio"]
    assert "audio_removed" not in (source.extracted_meta or {})


def test_the_same_bytes_are_never_relabelled(tmp_path: Path) -> None:
    service, settings, _ = make_service(tmp_path)
    clip = two_scenes_with_audio(settings.data_root / "inbox" / "video" / "flow.mp4")
    ai = service.import_local(clip, ManualImport(origin=SourceOrigin.FLOW))
    stored_file = settings.data_root / str(ai.file_path)
    with pytest.raises(SourceImportError, match="nhãn khác"):
        service.import_local(stored_file, ManualImport())  # the same bytes as real footage
    with pytest.raises(SourceImportError, match="nhãn khác"):
        service.import_local(stored_file, ManualImport(origin=SourceOrigin.ANIMATED))


def test_the_labels_and_warnings_are_vietnamese_and_pass_the_word_filter() -> None:
    assert origin_label("flow") == "Cảnh do AI tạo"
    assert origin_label(None) is None and origin_warnings(None) == []
    assert set(ORIGIN_LABELS) == {member.value for member in SourceOrigin}
    flow_warnings = origin_warnings("flow")
    assert any("Veo" in warning for warning in flow_warnings)
    assert any("không dùng để nói về món" in warning for warning in flow_warnings)
    for kind in SourceOrigin:
        for text in [origin_label(kind.value) or "", *origin_warnings(kind.value)]:
            assert text and not find_banned_words(text) and not technical_codes(text)


# ---- the upload for a package -------------------------------------------------------------------


def test_the_clip_of_a_waiting_package_is_queued_as_an_ai_import(env: ApiEnv) -> None:
    concept_id, ids = ready(env)
    job = make(env, concept_id, job_body(ids)).json()
    response = upload(env, concept_id, job["id"])
    assert response.status_code == 202, response.text
    assert response.json()["kind"] == "source_import"
    [queued] = import_jobs(env)
    payload = queued.payload
    assert payload["origin"] == "flow"
    assert payload["origin_ref"] == {
        "concept_id": str(concept_id),
        "job_id": job["id"],
        "shot_index": 1,
    }
    assert payload["caption"] == "Cảnh do AI tạo: tay gắp miếng cá kho"
    assert payload["upload"].startswith("inbox/video/")
    assert (env.settings.data_root / payload["upload"]).read_bytes() == MP4
    with env.factory() as session:
        assert "flow.import" in [a.action for a in session.scalars(select(AuditEvent))]


def test_a_package_that_is_not_waiting_takes_no_clip(env: ApiEnv) -> None:
    concept_id, ids = ready(env)
    job = make(env, concept_id, job_body(ids)).json()
    assert upload(env, uuid.uuid4(), job["id"]).status_code == 404
    unknown = upload(env, concept_id, str(uuid.uuid4()))
    assert unknown.status_code == 404
    env.client.post(f"/api/concepts/{concept_id}/flow-jobs/{job['id']}/cancel", headers=env.headers)
    refused = upload(env, concept_id, job["id"])
    assert refused.status_code == 409 and refused.json()["error"]["code"] == "flow_job_not_waiting"
    assert import_jobs(env) == [] and inbox_is_empty(env)


def test_the_upload_is_checked_like_any_video_upload(env: ApiEnv) -> None:
    concept_id, ids = ready(env)
    job = make(env, concept_id, job_body(ids)).json()
    url = f"/api/concepts/{concept_id}/flow-jobs/{job['id']}/import"
    plain = env.client.post(url, content=MP4, headers={**env.headers, "Content-Type": "text/plain"})
    assert plain.status_code == 415
    fake = upload(env, concept_id, job["id"], b"this is not a video at all")
    assert fake.status_code == 415
    no_csrf = env.client.post(url, content=MP4, headers={"Content-Type": "video/mp4"})
    assert no_csrf.status_code == 403
    assert import_jobs(env) == [] and inbox_is_empty(env)


def test_the_worker_imports_the_clip_and_the_package_becomes_imported(
    env: ApiEnv, tmp_path: Path
) -> None:
    concept_id, ids = ready(env)
    job = make(env, concept_id, job_body(ids)).json()
    assert upload(env, concept_id, job["id"], video_bytes(tmp_path)).status_code == 202
    run_import(env)

    with env.factory() as session:
        [queued] = [j for j in session.scalars(select(Job)) if j.kind is JobKind.SOURCE_IMPORT]
        assert queued.status is JobStatus.SUCCEEDED
        result = queued.result or {}
        source = session.scalars(select(SourceVideo).where(SourceVideo.origin.is_not(None))).one()
        assert result["source_id"] == str(source.id)
        assert result["origin"] == "flow" and result["origin_label"] == "Cảnh do AI tạo"
        assert any("Veo" in w for w in result["warnings"])
        assert result["flow_job_imported"] is True
        assert streams(env.settings, env.settings.data_root / str(source.file_path)) == ["video"]
        assert flow_ref(source.extracted_meta) == (concept_id, uuid.UUID(job["id"]))
        source_id = str(source.id)
    [package] = env.client.get(f"/api/concepts/{concept_id}/flow-jobs").json()["jobs"]
    assert package["status"] == "imported" and package["source_id"] == source_id
    assert stored(env, concept_id)["flow_jobs"][0]["status"] == "imported"
    assert not (env.settings.data_root / "inbox" / "video").exists() or inbox_is_empty(env)

    # the package takes no second clip
    assert upload(env, concept_id, job["id"]).status_code == 409

    # staff see the label and the warnings on the clip; real footage has none
    detail = env.client.get(f"/api/sources/{source_id}").json()
    assert detail["origin"] == "flow" and detail["origin_label"] == "Cảnh do AI tạo"
    assert any("Veo" in w for w in detail["warnings"])
    listed = {item["id"]: item for item in env.client.get("/api/sources").json()["items"]}
    assert listed[source_id]["origin_label"] == "Cảnh do AI tạo"
    real = add_source(env.settings, env.factory)
    plain = env.client.get(f"/api/sources/{real}").json()
    assert plain["origin"] is None and plain["origin_label"] is None and plain["warnings"] is None


def test_a_package_set_aside_meanwhile_still_gets_its_clip_stored(
    env: ApiEnv, tmp_path: Path
) -> None:
    concept_id, ids = ready(env)
    job = make(env, concept_id, job_body(ids)).json()
    assert upload(env, concept_id, job["id"], video_bytes(tmp_path)).status_code == 202
    env.client.post(f"/api/concepts/{concept_id}/flow-jobs/{job['id']}/cancel", headers=env.headers)
    run_import(env)
    with env.factory() as session:
        assert session.scalars(select(SourceVideo).where(SourceVideo.origin == "flow")).one()
        [queued] = [j for j in session.scalars(select(Job)) if j.kind is JobKind.SOURCE_IMPORT]
        assert queued.result is not None and queued.result["flow_job_imported"] is False
    assert stored(env, concept_id)["flow_jobs"][0]["status"] == "cancelled"


def test_mark_job_imported_leaves_other_packages_and_unknown_ones_alone(env: ApiEnv) -> None:
    concept_id, ids = ready(env)
    job = make(env, concept_id, job_body(ids)).json()
    with env.factory() as session:
        assert mark_job_imported(session, concept_id, uuid.uuid4(), uuid.uuid4()) is False
        assert mark_job_imported(session, uuid.uuid4(), uuid.UUID(job["id"]), uuid.uuid4()) is False
    assert stored(env, concept_id)["flow_jobs"][0]["status"] == "waiting_owner"


# ---- never evidence of a dish -------------------------------------------------------------------


def make_ai(env: ApiEnv, source_id: uuid.UUID, origin: str = "flow") -> None:
    with env.factory() as session:
        source = session.get(SourceVideo, source_id)
        assert source is not None
        source.origin = origin
        session.commit()


def test_a_scene_of_an_ai_clip_never_names_a_dish_even_when_the_owner_says_so(
    env: ApiEnv,
) -> None:
    seed_snapshot(env.factory, [("Chả cá lăng", [])])
    source = add_source(env.settings, env.factory)
    scene = add_scene(
        env.settings, env.factory, source, start_ms=0, transcript="chả cá lăng nóng hổi"
    )
    add_label(env.factory, ["Chả cá lăng"], scene=scene)
    ref = str(scene)
    resolver = EvidenceResolver(env.settings, env.factory)

    with env.factory() as session:  # real footage: the owner's word counts
        owner = owner_dishes_by_ref(session, [ref])
    assert owner == {ref: frozenset({"Chả cá lăng"})}
    verified = ClaimChecker(resolver, {ref: "chả cá lăng"}, owner=owner)
    assert verified.check_dish("Chả cá lăng", [ref]).status is EvidenceStatus.VERIFIED

    make_ai(env, source)  # the same scene, now from a clip an AI made
    with env.factory() as session:
        owner = owner_dishes_by_ref(session, [ref])
    assert owner == {ref: frozenset()}  # "no dish", whatever was confirmed
    blocked = ClaimChecker(resolver, {ref: "chả cá lăng nóng hổi"}, owner=owner)
    assert blocked.check_dish("Chả cá lăng", [ref]).status is not EvidenceStatus.VERIFIED


def test_the_clip_text_of_an_ai_clip_cannot_verify_a_dish_either(env: ApiEnv) -> None:
    seed_snapshot(env.factory, [("Chả cá lăng", [])])
    source = add_source(env.settings, env.factory)
    scene = add_scene(env.settings, env.factory, source, start_ms=0, transcript="chả cá lăng")
    ref = str(scene)
    make_ai(env, source, "animated")
    with env.factory() as session:
        owner = owner_dishes_by_ref(session, [ref])
    assert owner == {ref: frozenset()}  # no label needed: the origin alone decides
    checker = ClaimChecker(
        EvidenceResolver(env.settings, env.factory), {ref: "chả cá lăng"}, owner=owner
    )
    assert checker.check_dish("Chả cá lăng", [ref]).status is not EvidenceStatus.VERIFIED


def test_an_ai_scene_fills_a_shot_without_a_dish_but_not_one_that_names_a_dish(
    env: ApiEnv,
) -> None:
    seed_snapshot(env.factory, [("Chả cá lăng", [])])
    source = add_source(env.settings, env.factory)
    for n in range(2):
        add_scene(
            env.settings,
            env.factory,
            source,
            start_ms=n * 4000,
            end_ms=n * 4000 + 3000,
            transcript="chả cá lăng",
        )
    make_ai(env, source)
    with env.factory() as session:
        hits = [hit_of(s) for s in session.scalars(select(Scene).order_by(Scene.start_ms))]
    checker = CoverageChecker(
        env.settings,
        env.factory,
        EverySceneSearch(hits),
        EvidenceResolver(env.settings, env.factory),
    )
    plain = ShotNeed(index=0, description="nồi sôi", query="nồi sôi", duration_ms=2000)
    dish = ShotNeed(
        index=1, description="chả cá", query="chả cá", duration_ms=2000, dish="Chả cá lăng"
    )
    result = checker.check([plain, dish])
    assert [item.shot_index for item in result.covered] == [0]
    assert [item.shot_index for item in result.missing] == [1]  # the clip names no dish


# ---- the idea is checked again once the clip is in the library ----------------------------------


def flow_source_with_scenes(env: ApiEnv, concept_id: uuid.UUID, count: int = 4) -> uuid.UUID:
    source = add_source(env.settings, env.factory)
    for n in range(count):
        add_scene(env.settings, env.factory, source, start_ms=n * 4000, end_ms=n * 4000 + 3000)
    with env.factory() as session:
        row = session.get(SourceVideo, source)
        assert row is not None
        row.origin = "flow"
        row.extracted_meta = {"flow": {"concept_id": str(concept_id), "job_id": str(uuid.uuid4())}}
        session.commit()
    return source


def recheck(env: ApiEnv, source: uuid.UUID, search: EverySceneSearch) -> dict[str, Any]:
    return recheck_after_flow_import(
        env.settings, env.factory, search, EvidenceResolver(env.settings, env.factory), source
    )


def scene_hits_of(env: ApiEnv, source: uuid.UUID) -> list[Any]:
    with env.factory() as session:
        rows = session.scalars(
            select(Scene).where(Scene.source_video_id == source).order_by(Scene.start_ms)
        )
        return [hit_of(scene) for scene in rows]


def test_the_idea_is_checked_again_and_the_filled_shots_stop_being_missing(env: ApiEnv) -> None:
    concept_id = seed(env, coverage=stored_coverage())
    source = flow_source_with_scenes(env, concept_id)
    note = recheck(env, source, EverySceneSearch(scene_hits_of(env, source)))
    assert note == {"concept_id": str(concept_id), "ok": True, "missing": 0}
    coverage = stored(env, concept_id)["coverage"]
    assert coverage["ok"] is True and coverage["missing"] == []
    assert len(coverage["covered"]) == len(SHOTS)


def test_a_shot_that_names_a_dish_stays_missing_after_the_clip_comes(env: ApiEnv) -> None:
    seed_snapshot(env.factory, [("Chả cá lăng", [])])
    shots = [
        {"shot_query": "nồi sôi", "duration_ms": 2000},
        {"shot_query": "chả cá", "needs_dish": "Chả cá lăng", "duration_ms": 2000},
    ]
    concept_id = seed(env, shots=shots, coverage={"ok": False, "covered": [], "missing": []})
    source = flow_source_with_scenes(env, concept_id)
    note = recheck(env, source, EverySceneSearch(scene_hits_of(env, source)))
    assert note["ok"] is False and note["missing"] == 1
    assert [m["shot_index"] for m in stored(env, concept_id)["coverage"]["missing"]] == [1]


def test_the_clip_joins_a_picked_set_of_clips_so_it_can_be_found(env: ApiEnv) -> None:
    picked = add_source(env.settings, env.factory)
    concept_id = seed(
        env,
        coverage=stored_coverage(),
        extra={"_scope": {"mode": "pick", "source_ids": [str(picked)]}},
    )
    source = flow_source_with_scenes(env, concept_id)
    search = EverySceneSearch(scene_hits_of(env, source))
    recheck(env, source, search)
    searched = {call[1].source_ids for call in search.calls if call[1] is not None}
    assert searched == {frozenset({picked, source})}
    assert set(stored(env, concept_id)["_scope"]["source_ids"]) == {str(picked), str(source)}


def test_an_idea_that_is_closed_or_gone_or_has_no_shots_is_left_alone(env: ApiEnv) -> None:
    closed = seed(env, status=ConceptStatus.SCRIPTING, coverage=stored_coverage())
    source = flow_source_with_scenes(env, closed)
    search = EverySceneSearch(scene_hits_of(env, source))
    assert "no longer open" in recheck(env, source, search)["skipped"]
    assert stored(env, closed)["coverage"]["ok"] is False
    gone = flow_source_with_scenes(env, uuid.uuid4())
    assert recheck(env, gone, search)["skipped"] == "idea is gone"
    shotless = seed(env, shots=[], coverage=stored_coverage())
    other = flow_source_with_scenes(env, shotless)
    assert recheck(env, other, search)["skipped"] == "idea has no shot list"
    real = add_source(env.settings, env.factory)
    assert recheck(env, real, search)["skipped"] == "not a flow clip"
    assert search.calls == []


def test_a_failing_check_is_reported_not_raised(env: ApiEnv) -> None:
    concept_id = seed(env, coverage=stored_coverage())
    source = flow_source_with_scenes(env, concept_id)

    class Broken:
        def search(self, *args: Any, **kwargs: Any) -> list[Any]:
            raise RuntimeError("embedder is down")

    note = recheck_after_flow_import(
        env.settings,
        env.factory,
        Broken(),
        EvidenceResolver(env.settings, env.factory),
        source,
    )
    assert note == {"skipped": "error: RuntimeError"}
    assert stored(env, concept_id)["coverage"]["ok"] is False


def test_the_index_job_re_checks_only_a_flow_clip(env: ApiEnv) -> None:
    from tests.fakes.intelligence import FakeEmbedder

    from vian_studio.intelligence.indexing import _recheck_flow_idea
    from vian_studio.jobs.schemas import JobContext

    ctx = JobContext(uuid.uuid4(), 1, env.settings, env.factory)
    concept_id = seed(env, coverage=stored_coverage())
    source = flow_source_with_scenes(env, concept_id)
    note = _recheck_flow_idea(ctx, source, FakeEmbedder())
    assert note is not None and "skipped" not in note  # the check ran
    assert note["ok"] is False  # nothing is indexed in this test: the shots stay missing
    real = add_source(env.settings, env.factory)
    assert _recheck_flow_idea(ctx, real, FakeEmbedder()) is None


# ---- the choice "Flow" with the packages ---------------------------------------------------------


def resolve_flow(env: ApiEnv, concept_id: uuid.UUID, payload: dict[str, Any]) -> Any:
    return env.client.post(
        f"/api/concepts/{concept_id}/coverage-resolution", headers=env.headers, json=payload
    )


def shot(ids: list[str], index: int = 1, **over: Any) -> dict[str, Any]:
    data = job_body(ids, shot_index=index)
    data.pop("confirm_cost")
    data.update(over)
    return data


def test_the_flow_choice_with_the_agreement_prepares_the_packages(env: ApiEnv) -> None:
    concept_id, ids = ready(env)
    payload = {"action": "flow", "confirm_cost": True, "flow_jobs": [shot(ids, 1), shot(ids, 2)]}
    response = resolve_flow(env, concept_id, payload)
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["action"] == "flow" and data["waiting"] is True
    assert [j["shot_index"] for j in data["flow_jobs"]] == [1, 2]
    assert all(j["status"] == "waiting_owner" and j["cost_confirmed"] for j in data["flow_jobs"])
    assert "2 gói Flow" in data["message"]
    assert not find_banned_words(data["message"]) and not technical_codes(data["message"])
    assert data["coverage"]["choice"]["action"] == "flow"
    assert [j["shot_index"] for j in stored(env, concept_id)["flow_jobs"]] == [1, 2]
    for job in data["flow_jobs"]:
        assert (env.settings.data_root / job["folder"] / "prompt.txt").is_file()
    with env.factory() as session:
        kinds = sorted(e.kind for e in session.scalars(select(FeedbackEvent)))
    assert kinds == ["ai_suggestion", "ai_suggestion", "coverage_choice"]
    assert len(stored(env, concept_id)["coverage"]["missing"]) == 2  # nothing is made up


def test_the_flow_choice_without_packages_only_records_the_choice(env: ApiEnv) -> None:
    concept_id = seed(env, coverage=stored_coverage())
    data = resolve_flow(env, concept_id, {"action": "flow", "confirm_cost": True}).json()
    assert data["flow_jobs"] == [] and data["waiting"] is True
    assert "flow_jobs" not in stored(env, concept_id)
    assert not (env.settings.data_root / "flow-jobs").exists()


def test_packages_without_the_agreement_make_nothing(env: ApiEnv) -> None:
    concept_id, ids = ready(env)
    response = resolve_flow(env, concept_id, {"action": "flow", "flow_jobs": [shot(ids, 1)]})
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "flow_cost_unconfirmed"
    nothing_written(env, concept_id)
    assert "choice" not in stored(env, concept_id)["coverage"]


def test_one_refused_package_leaves_no_package_and_no_choice(env: ApiEnv) -> None:
    concept_id, ids = ready(env)
    payload = {"action": "flow", "confirm_cost": True, "flow_jobs": [shot(ids, 1), shot(ids, 0)]}
    response = resolve_flow(env, concept_id, payload)  # shot 0 is covered: not a missing shot
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "flow_shot_not_missing"
    assert "flow_jobs" not in stored(env, concept_id)
    folder = env.settings.data_root / "flow-jobs"  # the first package's folder was taken away
    assert not folder.exists() or not any(folder.iterdir())
    assert "choice" not in stored(env, concept_id)["coverage"]
    with env.factory() as session:
        assert list(session.scalars(select(FeedbackEvent))) == []
        assert (
            list(session.scalars(select(AuditEvent).where(AuditEvent.action == "flow.prepare")))
            == []
        )


def test_packages_belong_to_the_flow_choice_only(env: ApiEnv) -> None:
    concept_id, ids = ready(env)
    response = resolve_flow(env, concept_id, {"action": "upload", "flow_jobs": [shot(ids, 1)]})
    assert response.status_code == 422
    nothing_written(env, concept_id)
