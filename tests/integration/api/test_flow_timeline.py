"""Flow packages for a place in a video (phase B, W3): the package is tied to a script (bản nháp)
and the place a clip goes (`insert_at`); the two frames are real pictures of the scenes beside it;
the agreement to the cost is required; one waiting package per place; when the clip comes back and
is indexed it is put in the video with an `insert_scene` edit, and the scene never names a dish."""

import uuid
from typing import Any

from sqlalchemy import select
from tests.helpers.scenes import add_scene, add_source
from tests.integration.api.conftest import ApiEnv
from tests.integration.api.seeds import Draft, seed_draft, seed_render
from tests.integration.api.test_coverage_routes import seed, stored, stored_coverage
from tests.integration.api.test_flow_import import MP4, REF, upload

from vian_studio.brand.evidence import EvidenceResolver
from vian_studio.domain.enums import JobKind, RenderStatus
from vian_studio.flow.intake import insert_after_flow_import, mark_job_imported
from vian_studio.models import (
    AuditEvent,
    Concept,
    FeedbackEvent,
    Job,
    Scene,
    Script,
    Timeline,
)
from vian_studio.models import SourceVideo as SourceVideoRow
from vian_studio.planning.display_text import find_banned_words, technical_codes

PLACE = 2  # between the second and the third scene of the video


def _draft(env: ApiEnv) -> Draft:
    return seed_draft(env, hook="Mâm cơm đầy ắp")


def _clip_scenes(env: ApiEnv, draft: Draft) -> list[str]:
    return [c["scene_id"] for c in _timeline_data(env, draft)["tracks"]["video"]]


def _timeline_data(env: ApiEnv, draft: Draft) -> dict[str, Any]:
    with env.factory() as session:
        row = session.get(Timeline, draft.timeline_id)
        assert row is not None
        data: dict[str, Any] = row.data
        return data


def _with_keyframes(env: ApiEnv, scene_ids: list[str], count: int = 3) -> None:
    with env.factory() as session:
        for scene_id in scene_ids:
            scene = session.get(Scene, uuid.UUID(scene_id))
            assert scene is not None
            paths = []
            for n in range(1, count + 1):
                relative = f"keyframes/{scene_id}/{n}.jpg"
                path = env.settings.data_root / relative
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(f"frame-{scene_id}-{n}".encode())
                paths.append(relative)
            scene.keyframes = paths
        session.commit()


def _ready(env: ApiEnv) -> Draft:
    draft = _draft(env)
    _with_keyframes(env, draft.library.scene_ids)
    return draft


def _body(**over: Any) -> dict[str, Any]:
    data: dict[str, Any] = {"insert_at": PLACE, "situation": "dao_chao", "confirm_cost": True}
    data.update(over)
    return data


def _make(env: ApiEnv, draft: Draft, payload: dict[str, Any]) -> Any:
    return env.client.post(
        f"/api/timelines/{draft.timeline_id}/flow-jobs", headers=env.headers, json=payload
    )


def _concept_id(env: ApiEnv, draft: Draft) -> uuid.UUID:
    with env.factory() as session:
        script = session.get(Script, draft.script_id)
        assert script is not None
        return script.concept_id


def _nothing_written(env: ApiEnv, draft: Draft) -> None:
    assert "flow_jobs" not in stored(env, _concept_id(env, draft))
    assert not (env.settings.data_root / "flow-jobs").exists()
    with env.factory() as session:
        assert list(session.scalars(select(FeedbackEvent))) == []


# ---- the agreement ------------------------------------------------------------------------------


def test_without_the_agreement_nothing_is_made(env: ApiEnv) -> None:
    draft = _ready(env)
    for extra in ({"confirm_cost": False}, {}):
        payload = _body()
        payload.pop("confirm_cost")
        payload.update(extra)
        response = _make(env, draft, payload)
        assert response.status_code == 409
        assert response.json()["error"]["code"] == "flow_cost_unconfirmed"
        assert "10 lượt" in response.json()["error"]["message"]
    _nothing_written(env, draft)


# ---- the package --------------------------------------------------------------------------------


def test_the_package_takes_the_real_frames_of_the_two_scenes_beside_the_place(env: ApiEnv) -> None:
    draft = _ready(env)
    before, after = _clip_scenes(env, draft)[PLACE - 1], _clip_scenes(env, draft)[PLACE]
    response = _make(env, draft, _body())
    assert response.status_code == 200, response.text
    job = response.json()
    assert job["status"] == "waiting_owner" and job["cost_confirmed"] is True
    assert job["timeline_id"] == str(draft.timeline_id) and job["insert_at"] == PLACE
    assert job["dish"] is None and "the dish" in job["prompt"]  # an AI scene names no dish
    assert job["start"]["scene_id"] == before and job["end"]["scene_id"] == after
    assert job["shot_description"] and not find_banned_words(job["shot_description"])
    assert not technical_codes(job["shot_description"])
    folder = env.settings.data_root / job["folder"]
    assert (folder / "start.jpg").read_bytes().startswith(f"frame-{before}-".encode())
    assert (folder / "end.jpg").read_bytes().startswith(f"frame-{after}-".encode())
    assert sorted(p.name for p in folder.iterdir()) == [
        "end.jpg",
        "prompt.txt",
        "spec.json",
        "start.jpg",
    ]
    # the package is kept with the idea of the script, flagged with its video and place
    kept = stored(env, _concept_id(env, draft))["flow_jobs"]
    assert [j["id"] for j in kept] == [job["id"]]
    assert kept[0]["timeline_id"] == str(draft.timeline_id) and kept[0]["insert_at"] == PLACE
    listed = env.client.get(f"/api/timelines/{draft.timeline_id}/flow-jobs").json()
    assert [j["id"] for j in listed["jobs"]] == [job["id"]]
    # nothing in the video changed yet
    assert _clip_scenes(env, draft) == draft.library.scene_ids[: len(_clip_scenes(env, draft))]


def test_the_frames_are_the_pictures_nearest_the_cut_points(env: ApiEnv) -> None:
    draft = _ready(env)
    data = _timeline_data(env, draft)
    clips = data["tracks"]["video"]
    with env.factory() as session:
        rows = {
            c["scene_id"]: session.get(Scene, uuid.UUID(c["scene_id"]))
            for c in clips[PLACE - 1 : PLACE + 1]
        }
        previous, following = rows[clips[PLACE - 1]["scene_id"]], rows[clips[PLACE]["scene_id"]]
        assert previous is not None and following is not None
        previous_span = (previous.start_ms, previous.end_ms)
        following_span = (following.start_ms, following.end_ms)
    job = _make(env, draft, _body()).json()

    def nearest(span: tuple[int, int], at: int) -> int:
        ratio = min(max((at - span[0]) / (span[1] - span[0]), 0.0), 1.0)
        return round(ratio * 2) + 1  # 3 keyframes: first, middle, last

    assert job["start"]["keyframe"] == nearest(previous_span, clips[PLACE - 1]["source_out_ms"])
    assert job["end"]["keyframe"] == nearest(following_span, clips[PLACE]["source_in_ms"])


def test_the_place_needs_a_scene_on_each_side(env: ApiEnv) -> None:
    draft = _ready(env)
    count = len(_clip_scenes(env, draft))
    for place in (0, count, count + 5):
        response = _make(env, draft, _body(insert_at=place))
        assert response.status_code == 409, place
        assert response.json()["error"]["code"] == "flow_place_needs_neighbours"
    assert _make(env, draft, _body(insert_at=-1)).status_code == 422
    _nothing_written(env, draft)


def test_a_scene_beside_the_place_without_a_picture_is_missing_at_the_source(env: ApiEnv) -> None:
    draft = _draft(env)  # no keyframes written
    response = _make(env, draft, _body())
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "flow_frame_missing"
    assert "Thiếu ở nguồn" in response.json()["error"]["message"]
    _nothing_written(env, draft)


def test_an_unknown_situation_a_dish_or_an_unknown_video_are_refused(env: ApiEnv) -> None:
    draft = _ready(env)
    assert _make(env, draft, _body(situation="biet_thu")).status_code == 422
    assert _make(env, draft, _body(dish="Phở bò")).status_code == 422  # an AI scene names no dish
    missing = env.client.post(
        f"/api/timelines/{uuid.uuid4()}/flow-jobs", headers=env.headers, json=_body()
    )
    assert missing.status_code == 404
    _nothing_written(env, draft)


def test_an_approved_video_takes_no_package(env: ApiEnv) -> None:
    draft = _ready(env)
    seed_render(env, draft.timeline_id, RenderStatus.APPROVED)
    response = _make(env, draft, _body())
    assert response.status_code == 409 and response.json()["error"]["code"] == "timeline_approved"
    _nothing_written(env, draft)


def test_a_place_has_one_waiting_package_until_it_is_set_aside(env: ApiEnv) -> None:
    draft = _ready(env)
    first = _make(env, draft, _body())
    assert first.status_code == 200
    again = _make(env, draft, _body())
    assert again.status_code == 409 and again.json()["error"]["code"] == "flow_job_exists"
    other = _make(env, draft, _body(insert_at=PLACE + 1))
    assert other.status_code == 200  # another place is another package
    cancel = env.client.post(
        f"/api/concepts/{_concept_id(env, draft)}/flow-jobs/{first.json()['id']}/cancel",
        headers=env.headers,
    )
    assert cancel.status_code == 200
    assert _make(env, draft, _body()).status_code == 200


def test_a_timeline_package_does_not_block_a_missing_shot_of_the_same_number(env: ApiEnv) -> None:
    draft = _ready(env)
    job = _make(env, draft, _body(insert_at=1)).json()
    # the same idea, listed as having a missing shot number 1: the package of a place is not it
    concept_id = _concept_id(env, draft)
    with env.factory() as session:
        concept = session.get(Concept, concept_id)
        assert concept is not None
        concept.data = {**(concept.data or {}), **stored_coverage_data(job)}
        session.commit()
    from tests.integration.api.test_flow_routes import body as shot_body
    from tests.integration.api.test_flow_routes import make as make_shot

    response = make_shot(env, concept_id, shot_body(draft.library.scene_ids[:2], shot_index=1))
    assert response.status_code == 200, response.text


def stored_coverage_data(job: dict[str, Any]) -> dict[str, Any]:
    from tests.integration.api.test_coverage_routes import SHOTS

    return {
        "idea": {"text": "Ý", "shots": SHOTS},
        "coverage": stored_coverage(),
        "flow_jobs": [job],
    }


def test_the_package_is_one_ai_suggestion_of_this_video_and_place(env: ApiEnv) -> None:
    draft = _ready(env)
    job = _make(env, draft, _body()).json()
    with env.factory() as session:
        events = list(session.scalars(select(FeedbackEvent)))
        assert len(events) == 1
        event = events[0]
        assert (event.kind, event.source, event.verdict) == ("ai_suggestion", "create", "hop")
        assert event.timeline_id == draft.timeline_id and event.clip_index == PLACE
        assert event.concept_id == _concept_id(env, draft)
        assert event.target_ref == f"flow:{job['id']}"
        assert event.after is not None and event.after["cost_confirmed"] is True
        assert event.after["insert_at"] == PLACE
        assert "flow.prepare" in [a.action for a in session.scalars(select(AuditEvent))]


# ---- the clip comes back ------------------------------------------------------------------------


def test_the_upload_of_a_place_package_remembers_the_video_and_the_place(env: ApiEnv) -> None:
    draft = _ready(env)
    job = _make(env, draft, _body()).json()
    response = upload(env, _concept_id(env, draft), job["id"])
    assert response.status_code == 202, response.text
    with env.factory() as session:
        queued = list(session.scalars(select(Job).where(Job.kind == JobKind.SOURCE_IMPORT)))
    assert len(queued) == 1
    ref = queued[0].payload["origin_ref"]
    assert ref["job_id"] == job["id"] and ref["timeline_id"] == str(draft.timeline_id)
    assert ref["insert_at"] == PLACE
    assert queued[0].payload["origin"] == "flow"
    assert MP4 and REF  # the shared fixtures are the ones of the import tests


def _ai_clip(env: ApiEnv, draft: Draft, job: dict[str, Any], scenes: int = 1) -> uuid.UUID:
    """The clip Flow made, imported and indexed: a flow source with `scenes` scenes, its package
    marked imported."""
    concept_id = _concept_id(env, draft)
    source = add_source(env.settings, env.factory)
    for n in range(scenes):
        add_scene(env.settings, env.factory, source, start_ms=n * 4000, end_ms=n * 4000 + 3000)
    with env.factory() as session:
        row = session.get(SourceVideoRow, source)
        assert row is not None
        row.origin = "flow"
        row.extracted_meta = {"flow": {"concept_id": str(concept_id), "job_id": job["id"]}}
        assert mark_job_imported(session, concept_id, uuid.UUID(job["id"]), source)
        session.commit()
    return source


def _insert(env: ApiEnv, source: uuid.UUID) -> dict[str, Any] | None:
    return insert_after_flow_import(
        env.settings, env.factory, EvidenceResolver(env.settings, env.factory), source
    )


def test_the_indexed_clip_is_put_in_the_video_at_the_place_by_an_insert_edit(env: ApiEnv) -> None:
    draft = _ready(env)
    old = _clip_scenes(env, draft)
    job = _make(env, draft, _body()).json()
    source = _ai_clip(env, draft, job)
    with env.factory() as session:
        new_scene = str(
            session.scalars(select(Scene.id).where(Scene.source_video_id == source)).one()
        )
    with env.factory() as session:
        before_events = len(list(session.scalars(select(FeedbackEvent))))

    note = _insert(env, source)
    assert note is not None and note["inserted"] == [new_scene] and note["clip_index"] == PLACE

    assert _clip_scenes(env, draft) == [*old[:PLACE], new_scene, *old[PLACE:]]
    with env.factory() as session:
        events = list(
            session.scalars(
                select(FeedbackEvent).order_by(FeedbackEvent.created_at, FeedbackEvent.id)
            )
        )[before_events:]
        assert sorted((e.source, e.kind) for e in events) == [
            ("create", "ai_suggestion"),
            ("editor", "scene_insert"),
        ]
        insert = next(e for e in events if e.kind == "scene_insert")
        assert insert.timeline_id == draft.timeline_id and insert.clip_index == PLACE
        assert insert.scene_ref == new_scene
        suggestion = next(e for e in events if e.kind == "ai_suggestion")
        assert suggestion.target_ref == f"flow:{job['id']}" and suggestion.verdict == "hop"
        assert suggestion.timeline_id == draft.timeline_id and suggestion.clip_index == PLACE
        assert suggestion.after is not None and suggestion.after["inserted"] == [new_scene]
        assert insert.actor_name == "Nguoi dung A" == suggestion.actor_name  # whoever prepared the package
        assert "flow.insert" in [a.action for a in session.scalars(select(AuditEvent))]
    kept = stored(env, _concept_id(env, draft))["flow_jobs"][0]
    assert kept["status"] == "imported" and kept["inserted"] == [new_scene]


def test_an_ai_scene_in_the_video_names_no_dish(env: ApiEnv) -> None:
    draft = _ready(env)
    job = _make(env, draft, _body()).json()
    source = _ai_clip(env, draft, job)
    _insert(env, source)
    data = _timeline_data(env, draft)
    assert len(data["claims"]) == len(draft.draft.timeline.claims)  # no claim was added
    with env.factory() as session:
        new_scene = session.scalars(select(Scene.id).where(Scene.source_video_id == source)).one()
    assert all(
        str(new_scene) not in {item["ref"] for item in claim.get("evidence") or []}
        for claim in data["claims"]
    )


def test_a_clip_of_many_scenes_goes_in_order_from_the_place(env: ApiEnv) -> None:
    draft = _ready(env)
    old = _clip_scenes(env, draft)
    job = _make(env, draft, _body()).json()
    source = _ai_clip(env, draft, job, scenes=2)
    with env.factory() as session:
        made = [
            str(i)
            for i in session.scalars(
                select(Scene.id).where(Scene.source_video_id == source).order_by(Scene.start_ms)
            )
        ]
    note = _insert(env, source)
    assert note is not None and note["inserted"] == made
    assert _clip_scenes(env, draft) == [*old[:PLACE], *made, *old[PLACE:]]


def test_the_insert_runs_once_and_only_for_a_place_package(env: ApiEnv) -> None:
    draft = _ready(env)
    job = _make(env, draft, _body()).json()
    source = _ai_clip(env, draft, job)
    assert _insert(env, source) is not None
    after = _clip_scenes(env, draft)
    again = _insert(env, source)
    assert again is not None and again["skipped"] == "already inserted"
    assert _clip_scenes(env, draft) == after
    real = add_source(env.settings, env.factory)
    assert _insert(env, real) is None  # a real clip is never put anywhere
    # a package of a missing shot (no video) is left to the library check
    concept_id = seed(env, coverage=stored_coverage())
    shot_source = add_source(env.settings, env.factory)
    add_scene(env.settings, env.factory, shot_source, start_ms=0, end_ms=3000)
    with env.factory() as session:
        row = session.get(SourceVideoRow, shot_source)
        assert row is not None
        row.origin = "flow"
        row.extracted_meta = {"flow": {"concept_id": str(concept_id), "job_id": str(uuid.uuid4())}}
        session.commit()
    assert _insert(env, shot_source) is None


def test_an_approved_or_gone_video_is_left_alone_and_the_clip_stays_in_the_library(
    env: ApiEnv,
) -> None:
    draft = _ready(env)
    job = _make(env, draft, _body()).json()
    source = _ai_clip(env, draft, job)
    before = _clip_scenes(env, draft)
    seed_render(env, draft.timeline_id, RenderStatus.APPROVED)
    note = _insert(env, source)
    assert note is not None and "inserted" not in note and note["skipped"]
    assert _clip_scenes(env, draft) == before
    kept = stored(env, _concept_id(env, draft))["flow_jobs"][0]
    assert kept["status"] == "imported" and "inserted" not in kept
    with env.factory() as session:
        assert not [e for e in session.scalars(select(FeedbackEvent)) if e.kind == "scene_insert"]


def test_the_package_set_aside_meanwhile_is_not_inserted(env: ApiEnv) -> None:
    draft = _ready(env)
    job = _make(env, draft, _body()).json()
    concept_id = _concept_id(env, draft)
    assert (
        env.client.post(
            f"/api/concepts/{concept_id}/flow-jobs/{job['id']}/cancel", headers=env.headers
        ).status_code
        == 200
    )
    source = add_source(env.settings, env.factory)
    add_scene(env.settings, env.factory, source, start_ms=0, end_ms=3000)
    with env.factory() as session:
        row = session.get(SourceVideoRow, source)
        assert row is not None
        row.origin = "flow"
        row.extracted_meta = {"flow": {"concept_id": str(concept_id), "job_id": job["id"]}}
        session.commit()
    note = _insert(env, source)
    assert note is not None and note["skipped"] and "inserted" not in note


def test_the_index_job_puts_the_clip_in_the_video(env: ApiEnv) -> None:
    from tests.fakes.intelligence import FakeEmbedder

    from vian_studio.intelligence.indexing import _recheck_flow_idea
    from vian_studio.jobs.schemas import JobContext

    draft = _ready(env)
    old = _clip_scenes(env, draft)
    job = _make(env, draft, _body()).json()
    source = _ai_clip(env, draft, job)
    ctx = JobContext(uuid.uuid4(), 1, env.settings, env.factory)
    note = _recheck_flow_idea(ctx, source, FakeEmbedder())
    assert note is not None and note["timeline_insert"]["clip_index"] == PLACE
    assert len(_clip_scenes(env, draft)) == len(old) + 1


def test_a_package_of_a_missing_shot_keeps_exactly_its_old_keys(env: ApiEnv) -> None:
    from tests.integration.api.test_flow_routes import body as shot_body
    from tests.integration.api.test_flow_routes import make as make_shot
    from tests.integration.api.test_flow_routes import ready as shot_ready

    concept_id, ids = shot_ready(env)
    made = make_shot(env, concept_id, shot_body(ids))
    assert made.status_code == 200
    kept = stored(env, concept_id)["flow_jobs"][0]
    for key in ("timeline_id", "insert_at", "inserted"):
        assert key not in kept
    spec = (env.settings.data_root / made.json()["folder"] / "spec.json").read_text("utf-8")
    assert "timeline_id" not in spec and "insert_at" not in spec and "inserted" not in spec


def test_the_spec_file_of_a_place_package_names_its_video_and_place(env: ApiEnv) -> None:
    draft = _ready(env)
    job = _make(env, draft, _body()).json()
    spec = (env.settings.data_root / job["folder"] / "spec.json").read_text("utf-8")
    assert str(draft.timeline_id) in spec and '"insert_at": 2' in spec
    assert "inserted" not in stored(env, _concept_id(env, draft))["flow_jobs"][0]
