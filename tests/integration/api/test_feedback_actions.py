"""Báo sai actions: "Gửi và làm lại" queues ONE rewrite of the same idea; "Gửi và xoá kịch
bản" deletes the script (never an approved one or one being rendered) and keeps the lesson."""

import logging
import os
import shutil
import uuid
from typing import Any

import pytest
from sqlalchemy import func, select
from tests.helpers.brand import seed_snapshot
from tests.helpers.planning import concept as concept_payload
from tests.integration.api.conftest import ApiEnv
from tests.integration.api.seeds import Draft, seed_draft, seed_render

from vian_studio.domain.enums import (
    BrandSnapshotStatus,
    ConceptStatus,
    JobKind,
    JobStatus,
    RenderStatus,
    ReviewDecision,
)
from vian_studio.jobs.service import JobService
from vian_studio.models import (
    AuditEvent,
    BrandSnapshot,
    Concept,
    FeedbackItem,
    Job,
    RenderJob,
    Review,
    SceneUsage,
    Script,
    Timeline,
)
from vian_studio.models.base import utcnow

MENU = [("Canh chua cá lóc", []), ("Cá kho tộ", [])]


def _draft(env: ApiEnv) -> Draft:
    seed_snapshot(env.factory, MENU)
    return seed_draft(env)


def _clips(draft: Draft) -> list[str]:
    return [clip.scene_id for clip in draft.draft.timeline.tracks.video]


def _report(env: ApiEnv, draft: Draft, **body: Any) -> Any:
    return env.client.post(
        f"/api/timelines/{draft.timeline_id}/feedback", headers=env.headers, json=body
    )


def _concept_id(env: ApiEnv, draft: Draft) -> uuid.UUID:
    with env.factory() as session:
        script = session.get(Script, draft.script_id)
        assert script is not None
        return script.concept_id


def _ready_for_redo(env: ApiEnv, draft: Draft) -> None:
    """seed_timeline stores no idea payload; a planned idea always has one."""
    with env.factory() as session:
        concept = session.get(Concept, _concept_id(env, draft))
        assert concept is not None
        concept.data = concept_payload("food_craving")
        session.commit()


def _second_script(env: ApiEnv, draft: Draft) -> uuid.UUID:
    """Another script (version 2, e.g. an earlier redo) of the same idea; returns its timeline."""
    with env.factory() as session:
        first = session.get(Timeline, draft.timeline_id)
        script = session.get(Script, draft.script_id)
        assert first is not None and script is not None
        copy = Timeline(
            script=Script(
                concept_id=script.concept_id,
                version=2,
                hook=script.hook,
                body=script.body,
                caption=script.caption,
            ),
            schema_version=first.schema_version,
            data=first.data,
            validation_status=first.validation_status,
            validation_report=first.validation_report,
        )
        session.add(copy)
        session.commit()
        return copy.id


def _count(env: ApiEnv, model: Any) -> int:
    with env.factory() as session:
        return int(session.scalar(select(func.count()).select_from(model)) or 0)


def _actions(env: ApiEnv) -> list[str]:
    with env.factory() as session:
        return [row.action for row in session.scalars(select(AuditEvent))]


def test_redo_saves_the_lesson_and_queues_one_rewrite_of_the_same_idea(env: ApiEnv) -> None:
    draft = _draft(env)
    _ready_for_redo(env, draft)
    first = _clips(draft)[0]
    response = _report(
        env, draft, kind="bad_cut", reason="Cắt vụng", scenes=[{"scene_id": first}], action="redo"
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["deleted"] is False and body["job"]["kind"] == "concept_generate"
    with env.factory() as session:
        job = session.get(Job, uuid.UUID(body["job"]["id"]))
        assert job is not None
        assert job.payload == {
            "redo_of_timeline_id": str(draft.timeline_id),
            "exclude_scene_ids": [first],
            # Fix 1: the rewrite still finds the idea if the reported script is deleted meanwhile.
            "concept_id": str(_concept_id(env, draft)),
        }
        # One rewrite per IDEA (Task 6 review): overlapping redos of one idea would collide.
        assert job.dedupe_key == f"redo:{_concept_id(env, draft)}"
        assert session.get(Timeline, draft.timeline_id) is not None  # kept
    assert _count(env, FeedbackItem) == 1
    assert _actions(env).count("timeline.redo") == 1
    again = _report(env, draft, kind="other", reason="Vẫn sai", action="redo").json()
    assert again["job"]["id"] == body["job"]["id"]  # one rewrite at a time


def test_two_scripts_of_one_idea_share_one_rewrite_while_it_is_queued(env: ApiEnv) -> None:
    draft = _draft(env)
    _ready_for_redo(env, draft)
    other = _second_script(env, draft)
    first = _report(env, draft, kind="other", reason="Làm lại", action="redo").json()
    second = env.client.post(
        f"/api/timelines/{other}/feedback",
        headers=env.headers,
        json={"kind": "other", "reason": "Cũng sai", "action": "redo"},
    )
    assert second.status_code == 201, second.text
    assert second.json()["job"]["id"] == first["job"]["id"]
    assert _count(env, Job) == 1
    assert _count(env, FeedbackItem) == 2  # both lessons are kept


def test_redo_of_an_idea_that_carries_the_storyboard_keys_is_still_accepted(env: ApiEnv) -> None:
    """The idea's extra keys (storyboard, coverage, ...) are not part of the idea payload: a redo
    must not read them as unknown fields ("ý tưởng thiếu dữ liệu")."""
    draft = _draft(env)
    with env.factory() as session:
        concept = session.get(Concept, _concept_id(env, draft))
        assert concept is not None
        concept.data = {
            **concept_payload("food_craving"),
            "_scope": {"source_ids": None, "note": "", "mode": "all", "days": 14, "fresh_ids": []},
            "visual_plan": {"font_pack": "vi_an"},
            "storyboard": {"summary": "Tóm tắt", "shots": []},
            "storyboard_review": {},
            "storyboard_approved": False,
            "coverage": {"covered": [], "missing": []},
            "origin": "user_idea",
        }
        session.commit()
    response = _report(env, draft, kind="other", reason="Làm lại", action="redo")
    assert response.status_code == 201, response.text
    assert _count(env, Job) == 1


def test_redo_of_an_idea_without_its_data_is_refused_and_saves_nothing(env: ApiEnv) -> None:
    draft = _draft(env)  # no idea payload
    response = _report(env, draft, kind="other", reason="Làm lại", action="redo")
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "redo_unavailable"
    assert _count(env, FeedbackItem) == 0 and _count(env, Job) == 0


def test_redo_without_an_approved_menu_is_refused_and_saves_nothing(env: ApiEnv) -> None:
    draft = _draft(env)
    _ready_for_redo(env, draft)
    with env.factory() as session:
        for snapshot in session.scalars(select(BrandSnapshot)):
            snapshot.status = BrandSnapshotStatus.SUPERSEDED
        session.commit()
    response = _report(env, draft, kind="other", reason="Làm lại", action="redo")
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "brand_menu_missing"
    assert _count(env, FeedbackItem) == 0 and _count(env, Job) == 0


def test_delete_removes_the_script_renders_and_files_but_keeps_the_lesson(env: ApiEnv) -> None:
    draft = _draft(env)
    concept_id = _concept_id(env, draft)
    render_id = seed_render(env, draft.timeline_id, RenderStatus.REJECTED)
    with env.factory() as session:
        session.add(
            Review(
                render_id=render_id,
                reviewer="Nguoi dung A",
                decision=ReviewDecision.REJECTED,
                notes="Sai món",
            )
        )
        session.add(
            SceneUsage(
                scene_id=uuid.UUID(_clips(draft)[0]),
                render_id=render_id,
                used_at=utcnow(),
                duration_ms=1000,
            )
        )
        session.commit()
    folder = env.settings.data_root / "renders" / str(render_id)
    assert folder.is_dir()

    response = _report(env, draft, kind="bad_idea", reason="Không hợp quán", action="delete")

    assert response.status_code == 201, response.text
    assert response.json()["deleted"] is True and response.json()["job"] is None
    with env.factory() as session:
        assert session.get(Timeline, draft.timeline_id) is None
        assert session.get(Script, draft.script_id) is None
        assert session.get(RenderJob, render_id) is None
        concept = session.get(Concept, concept_id)
        assert concept is not None and concept.status is ConceptStatus.ARCHIVED
        lesson = session.scalars(select(FeedbackItem)).one()
        assert lesson.timeline_id == draft.timeline_id and lesson.concept_id == concept_id
    assert _count(env, Review) == 0 and _count(env, SceneUsage) == 0
    assert not folder.exists()
    assert (env.settings.data_root / "renders").is_dir()  # only the render's own folder goes
    assert _actions(env).count("timeline.delete") == 1
    assert env.client.get(f"/api/timelines/{draft.timeline_id}").status_code == 404
    assert env.client.get("/api/feedback").json()["items"][0]["script_title"] is None


def test_delete_keeps_an_idea_that_still_has_another_script(env: ApiEnv) -> None:
    draft = _draft(env)
    concept_id = _concept_id(env, draft)
    other = _second_script(env, draft)
    response = _report(env, draft, kind="other", reason="Bỏ bản này", action="delete")
    assert response.status_code == 201, response.text
    with env.factory() as session:
        assert session.get(Timeline, other) is not None
        concept = session.get(Concept, concept_id)
        assert concept is not None and concept.status is not ConceptStatus.ARCHIVED


def test_a_video_awaiting_review_does_not_block_delete(env: ApiEnv) -> None:
    draft = _draft(env)
    seed_render(env, draft.timeline_id, RenderStatus.AWAITING_HUMAN_REVIEW)
    response = _report(env, draft, kind="other", reason="Bỏ", action="delete")
    assert response.status_code == 201 and response.json()["deleted"] is True


def test_an_approved_script_cannot_be_deleted(env: ApiEnv) -> None:
    draft = _draft(env)
    seed_render(env, draft.timeline_id, RenderStatus.APPROVED)
    response = _report(env, draft, kind="other", reason="Xoá", action="delete")
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "script_approved"
    assert _count(env, FeedbackItem) == 0  # nothing saved: staff can "Chỉ gửi" instead
    with env.factory() as session:
        assert session.get(Timeline, draft.timeline_id) is not None


def test_a_script_being_rendered_cannot_be_deleted(env: ApiEnv) -> None:
    draft = _draft(env)
    seed_render(env, draft.timeline_id, RenderStatus.RENDERING_PREVIEW, with_files=False)
    JobService(env.factory).enqueue(
        JobKind.RENDER_PREVIEW, {"timeline_id": str(draft.timeline_id)}, str(draft.timeline_id)
    )
    response = _report(env, draft, kind="other", reason="Xoá", action="delete")
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "script_rendering"
    assert _count(env, FeedbackItem) == 0


def test_a_fresh_script_with_a_queued_render_cannot_be_deleted(env: ApiEnv) -> None:
    """Fix 1: "Dựng video" only queues the job; the render row comes later from the worker."""
    draft = _draft(env)
    JobService(env.factory).enqueue(
        JobKind.RENDER_PREVIEW, {"timeline_id": str(draft.timeline_id)}, str(draft.timeline_id)
    )
    response = _report(env, draft, kind="other", reason="Xoá", action="delete")
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "script_rendering"
    assert _count(env, FeedbackItem) == 0
    with env.factory() as session:
        assert session.get(Timeline, draft.timeline_id) is not None


def test_a_rejected_render_with_a_queued_rerender_cannot_be_deleted(env: ApiEnv) -> None:
    draft = _draft(env)
    seed_render(env, draft.timeline_id, RenderStatus.REJECTED, with_files=False)
    JobService(env.factory).enqueue(
        JobKind.RENDER_PREVIEW, {"timeline_id": str(draft.timeline_id)}, str(draft.timeline_id)
    )
    response = _report(env, draft, kind="other", reason="Xoá", action="delete")
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "script_rendering"
    assert _count(env, FeedbackItem) == 0


def test_a_failed_render_with_its_qc_job_queued_cannot_be_deleted(env: ApiEnv) -> None:
    draft = _draft(env)
    render_id = seed_render(env, draft.timeline_id, RenderStatus.FAILED, with_files=False)
    JobService(env.factory).enqueue(
        JobKind.EDITORIAL_QC, {"render_id": str(render_id)}, str(render_id)
    )
    response = _report(env, draft, kind="other", reason="Xoá", action="delete")
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "script_rendering"


def test_a_script_whose_voice_over_is_being_made_cannot_be_deleted(env: ApiEnv) -> None:
    draft = _draft(env)
    JobService(env.factory).enqueue(
        JobKind.TTS_GENERATE,
        {"timeline_id": str(draft.timeline_id), "upload": None},
        f"tts_preview:{draft.timeline_id}",
    )
    response = _report(env, draft, kind="other", reason="Xoá", action="delete")
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "script_voiceover_pending"  # its own wording
    assert "lời đọc" in response.json()["error"]["message"].lower()
    assert "dựng" not in response.json()["error"]["message"].lower()
    assert _count(env, FeedbackItem) == 0


def test_finished_jobs_of_the_script_do_not_block_delete(env: ApiEnv) -> None:
    draft = _draft(env)
    for kind, key in (
        (JobKind.RENDER_PREVIEW, str(draft.timeline_id)),
        (JobKind.TTS_GENERATE, f"tts_preview:{draft.timeline_id}"),
    ):
        job = JobService(env.factory).enqueue(kind, {"timeline_id": str(draft.timeline_id)}, key)
        with env.factory() as session:
            row = session.get(Job, job.id)
            assert row is not None
            row.status = JobStatus.FAILED
            session.commit()
    response = _report(env, draft, kind="other", reason="Xoá", action="delete")
    assert response.status_code == 201, response.text


def test_delete_removes_the_voice_over_uploads_of_the_script_only(env: ApiEnv) -> None:
    draft = _draft(env)
    inbox = env.settings.data_root / "inbox" / "voiceover"
    mine = inbox / str(draft.timeline_id)
    other = inbox / str(uuid.uuid4())
    for folder in (mine, other):
        folder.mkdir(parents=True)
        (folder / "take.m4a").write_bytes(b"audio")
    response = _report(env, draft, kind="other", reason="Xoá", action="delete")
    assert response.status_code == 201, response.text
    assert not mine.exists()
    assert (other / "take.m4a").is_file() and inbox.is_dir()


def test_a_folder_that_cannot_be_removed_is_logged_and_the_delete_still_succeeds(
    env: ApiEnv, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    draft = _draft(env)
    render_id = seed_render(env, draft.timeline_id, RenderStatus.REJECTED)

    def locked(path: Any, *args: Any, onexc: Any = None, **kwargs: Any) -> None:
        error = PermissionError("file in use")
        if onexc is None:
            raise error
        onexc(os.unlink, str(path), error)

    monkeypatch.setattr(shutil, "rmtree", locked)
    with caplog.at_level(logging.WARNING):
        response = _report(env, draft, kind="other", reason="Xoá", action="delete")
    assert response.status_code == 201, response.text
    assert response.json()["deleted"] is True
    with env.factory() as session:
        assert session.get(Timeline, draft.timeline_id) is None
    warnings = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]
    assert any(str(render_id) in m and "file in use" in m for m in warnings), warnings


def test_a_script_with_a_queued_rewrite_can_still_be_deleted(env: ApiEnv) -> None:
    draft = _draft(env)
    _ready_for_redo(env, draft)
    first = _report(env, draft, kind="other", reason="Làm lại", action="redo")
    assert first.status_code == 201, first.text
    response = _report(env, draft, kind="other", reason="Thôi xoá", action="delete")
    assert response.status_code == 201, response.text
    with env.factory() as session:
        job = session.get(Job, uuid.UUID(first.json()["job"]["id"]))
        assert job is not None and job.status is JobStatus.QUEUED  # the rewrite still runs


def test_a_second_report_adds_its_scenes_to_the_queued_rewrite(env: ApiEnv) -> None:
    """Manager decision: while the idea's rewrite is QUEUED, later reports widen its exclusions."""
    draft = _draft(env)
    _ready_for_redo(env, draft)
    clips = _clips(draft)
    other = _second_script(env, draft)
    first = _report(
        env,
        draft,
        kind="bad_cut",
        reason="Cắt vụng",
        scenes=[{"scene_id": clips[0]}],
        action="redo",
    ).json()
    second = env.client.post(
        f"/api/timelines/{other}/feedback",
        headers=env.headers,
        json={
            "kind": "bad_cut",
            "reason": "Cũng vụng",
            "scenes": [{"scene_id": clips[1]}, {"scene_id": clips[0]}],
            "action": "redo",
        },
    )
    assert second.status_code == 201, second.text
    assert second.json()["job"]["id"] == first["job"]["id"]
    with env.factory() as session:
        job = session.get(Job, uuid.UUID(first["job"]["id"]))
        assert job is not None
        assert job.payload["exclude_scene_ids"] == sorted({clips[0], clips[1]})
        assert job.payload["redo_of_timeline_id"] == str(draft.timeline_id)
    assert _count(env, Job) == 1


def test_a_running_rewrite_is_left_as_it_is(env: ApiEnv) -> None:
    draft = _draft(env)
    _ready_for_redo(env, draft)
    clips = _clips(draft)
    first = _report(
        env,
        draft,
        kind="bad_cut",
        reason="Cắt vụng",
        scenes=[{"scene_id": clips[0]}],
        action="redo",
    ).json()
    with env.factory() as session:
        job = session.get(Job, uuid.UUID(first["job"]["id"]))
        assert job is not None
        job.status = JobStatus.RUNNING
        session.commit()
    again = _report(
        env,
        draft,
        kind="bad_cut",
        reason="Lại vụng",
        scenes=[{"scene_id": clips[1]}],
        action="redo",
    )
    assert again.status_code == 201, again.text
    assert again.json()["job"]["id"] == first["job"]["id"]
    with env.factory() as session:
        job = session.get(Job, uuid.UUID(first["job"]["id"]))
        assert job is not None and job.payload["exclude_scene_ids"] == [clips[0]]


def test_a_bad_idea_cannot_be_redone_and_saves_nothing(env: ApiEnv) -> None:
    """Final review: a redo scripts the SAME idea again, which is no answer to "Ý tưởng không
    hợp"; staff are sent to step ① for a new idea instead."""
    draft = _draft(env)
    _ready_for_redo(env, draft)
    response = _report(env, draft, kind="bad_idea", reason="Không hợp quán", action="redo")
    assert response.status_code == 409
    error = response.json()["error"]
    assert error["code"] == "redo_bad_idea"
    assert "ý tưởng mới" in error["message"] and "bước ①" in error["message"]
    assert _count(env, FeedbackItem) == 0 and _count(env, Job) == 0
    assert "timeline.redo" not in _actions(env)


def test_a_script_being_rewritten_after_yeu_cau_sua_cannot_be_deleted(env: ApiEnv) -> None:
    """Final review: QC or a reviewer's "Yêu cầu sửa" queues a revision keyed on the timeline;
    its handler reads the timeline, so deleting it meanwhile is refused in plain words."""
    draft = _draft(env)
    render_id = seed_render(env, draft.timeline_id, RenderStatus.REJECTED, with_files=False)
    job = JobService(env.factory).enqueue(
        JobKind.CONCEPT_GENERATE,
        {
            "pillar": "food_craving",
            "revision_of_timeline_id": str(draft.timeline_id),
            "revision_of_render_id": str(render_id),
            "revision_depth": 1,
        },
        f"revision:{draft.timeline_id}",
    )
    for status in (JobStatus.QUEUED, JobStatus.RUNNING):
        with env.factory() as session:
            row = session.get(Job, job.id)
            assert row is not None
            row.status = status
            session.commit()
        response = _report(env, draft, kind="other", reason="Xoá", action="delete")
        assert response.status_code == 409, response.text
        error = response.json()["error"]
        assert error["code"] == "script_revision_pending"
        assert "yêu cầu sửa" in error["message"].lower()
        assert _count(env, FeedbackItem) == 0
        with env.factory() as session:
            assert session.get(Timeline, draft.timeline_id) is not None
    with env.factory() as session:
        row = session.get(Job, job.id)
        assert row is not None
        row.status = JobStatus.SUCCEEDED
        session.commit()
    assert _report(env, draft, kind="other", reason="Xoá", action="delete").status_code == 201
