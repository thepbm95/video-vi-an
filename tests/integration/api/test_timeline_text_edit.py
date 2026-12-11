"""Integration tests for editing hook/caption on timelines/scripts."""

import uuid
from typing import Any

import pytest
from sqlalchemy import select
from tests.helpers.brand import seed_snapshot
from tests.integration.api.conftest import ApiEnv
from tests.integration.api.seeds import seed_draft, seed_render

from vian_studio.domain.enums import JobKind, JobStatus, RenderStatus, ScriptStatus
from vian_studio.models import AuditEvent, Job, RenderJob, Script, Timeline


def _seed_menu(env: ApiEnv) -> None:
    seed_snapshot(env.factory, [("Phở bò", ["pho bo"]), ("Nem rán", ["nem ran"])])


def test_edit_text_when_approved_returns_409(env: ApiEnv) -> None:
    _seed_menu(env)
    draft = seed_draft(env)
    seed_render(env, draft.timeline_id, RenderStatus.APPROVED)

    res = env.client.patch(
        f"/api/timelines/{draft.timeline_id}/text",
        headers=env.headers,
        json={"hook": "Hook mới cực ngắn"},
    )
    assert res.status_code == 409
    assert "duyệt" in res.json()["error"]["message"].lower()


def test_edit_text_with_undeclared_dish_name_blocked(env: ApiEnv) -> None:
    _seed_menu(env)
    draft = seed_draft(env)

    # "Phở bò" is on the menu, but this draft only claims/has evidence for other things
    res = env.client.patch(
        f"/api/timelines/{draft.timeline_id}/text",
        headers=env.headers,
        json={"hook": "Thử ngay Phở bò gia truyền ngon nức tiếng"},
    )
    assert res.status_code == 400
    data = res.json()
    assert data["error"]["code"] == "undeclared_dish_name"
    assert "Phở bò" in data["error"]["message"]


def test_edit_text_hook_too_long_blocked(env: ApiEnv) -> None:
    _seed_menu(env)
    draft = seed_draft(env)

    # 16 words > 14 words limit
    long_hook = "Một hai ba bốn năm sáu bảy tám chín mười mười một mười hai mười ba mười bốn mười lăm"
    res = env.client.patch(
        f"/api/timelines/{draft.timeline_id}/text",
        headers=env.headers,
        json={"hook": long_hook},
    )
    assert res.status_code == 400
    assert "từ" in res.json()["error"]["message"]


def test_edit_text_valid_updates_script_timeline_marks_render_and_audits(env: ApiEnv) -> None:
    _seed_menu(env)
    draft = seed_draft(env)
    render_id = seed_render(env, draft.timeline_id, RenderStatus.AWAITING_HUMAN_REVIEW)

    new_hook = "Bí quyết gia truyền thơm lừng cả gian bếp"
    new_caption = "Hương vị đậm đà không thể chối từ #vian #food"

    res = env.client.patch(
        f"/api/timelines/{draft.timeline_id}/text",
        headers=env.headers,
        json={"hook": new_hook, "caption": new_caption},
    )
    assert res.status_code == 200, res.text
    detail = res.json()
    assert detail["hook"] == new_hook
    assert detail["caption"] == new_caption

    # Check database models
    with env.factory() as session:
        timeline = session.get(Timeline, draft.timeline_id)
        assert timeline is not None
        assert timeline.data.get("hook") == new_hook
        assert timeline.data.get("caption") == new_caption

        script = session.get(Script, timeline.script_id)
        assert script is not None
        assert script.hook == new_hook
        assert script.caption == new_caption

        # Old render must be marked REVISION_REQUESTED
        render = session.get(RenderJob, render_id)
        assert render is not None
        assert render.status == RenderStatus.REVISION_REQUESTED

        # Audit event recorded
        audit = session.scalars(
            select(AuditEvent).where(
                AuditEvent.action == "timeline.edit_text",
                AuditEvent.subject_id == str(draft.timeline_id),
            )
        ).one_or_none()
        assert audit is not None
        assert audit.details["after"]["hook"] == new_hook
        assert audit.details["after"]["caption"] == new_caption

    # Trying to approve the stale render must be refused
    res_approve = env.client.post(
        f"/api/reviews/{render_id}/approve",
        headers=env.headers,
        json={"notes": "Thử duyệt bản cũ"},
    )
    assert res_approve.status_code == 409


def test_retry_stale_render_job_blocked_after_edit(env: ApiEnv) -> None:
    _seed_menu(env)
    draft = seed_draft(env)
    seed_render(env, draft.timeline_id, RenderStatus.AWAITING_HUMAN_REVIEW)

    with env.factory() as session:
        job = Job(
            kind=JobKind.RENDER_REVIEW,
            status=JobStatus.FAILED,
            dedupe_key=f"render-review:{draft.timeline_id}",
            payload={"timeline_id": str(draft.timeline_id)},
        )
        session.add(job)
        session.commit()
        job_id = job.id

    # Edit the text -> marks render as REVISION_REQUESTED
    res_edit = env.client.patch(
        f"/api/timelines/{draft.timeline_id}/text",
        headers=env.headers,
        json={"hook": "Hook mới thơm lừng gian bếp"},
    )
    assert res_edit.status_code == 200

    # Retrying the old job must be blocked with 409
    res_retry = env.client.post(f"/api/jobs/{job_id}/retry", headers=env.headers)
    assert res_retry.status_code == 409
    assert res_retry.json()["error"]["code"] == "render_needs_new_build"


def test_edit_text_allows_declared_dish_name(env: ApiEnv) -> None:
    _seed_menu(env)
    # Draft with declared claim for "Phở bò"
    draft = seed_draft(
        env,
        claims=lambda lib: [
            {
                "text": "Phở bò thơm ngon",
                "kind": "dish_name",
                "dish_name": "Phở bò",
                "evidence": [{"kind": "scene_text", "ref": lib.scene_ids[0]}],
                "human_review": False,
            }
        ],
    )
    res = env.client.patch(
        f"/api/timelines/{draft.timeline_id}/text",
        headers=env.headers,
        json={"hook": "Thử ngay Phở bò gia truyền ngon nhất"},
    )
    assert res.status_code == 200, res.text
    assert res.json()["hook"] == "Thử ngay Phở bò gia truyền ngon nhất"


def test_edit_text_empty_and_blank_rejected(env: ApiEnv) -> None:
    _seed_menu(env)
    draft = seed_draft(env)

    # Empty payload
    res1 = env.client.patch(
        f"/api/timelines/{draft.timeline_id}/text",
        headers=env.headers,
        json={},
    )
    assert res1.status_code == 400
    assert res1.json()["error"]["code"] == "empty_edit"

    # Blank hook
    res2 = env.client.patch(
        f"/api/timelines/{draft.timeline_id}/text",
        headers=env.headers,
        json={"hook": "   "},
    )
    assert res2.status_code == 400
    assert res2.json()["error"]["code"] == "blank_hook"

def test_edit_text_caption_limit_matches_the_render_schema(env: ApiEnv) -> None:
    _seed_menu(env)
    draft = seed_draft(env)

    too_long = env.client.patch(
        f"/api/timelines/{draft.timeline_id}/text",
        headers=env.headers,
        json={"caption": "a" * 301},
    )
    assert too_long.status_code == 400
    assert too_long.json()["error"]["code"] == "caption_too_long"

    at_limit = env.client.patch(
        f"/api/timelines/{draft.timeline_id}/text",
        headers=env.headers,
        json={"caption": "a" * 300},
    )
    assert at_limit.status_code == 200, at_limit.text


def _place_every_text(env: ApiEnv, timeline_id: uuid.UUID, placement: dict[str, Any]) -> None:
    with env.factory() as session:
        timeline = session.get(Timeline, timeline_id)
        assert timeline is not None
        data = dict(timeline.data)
        tracks = dict(data["tracks"])
        tracks["text"] = [{**overlay, "placement": placement} for overlay in tracks["text"]]
        timeline.data = {**data, "tracks": tracks}
        session.commit()


def test_edit_text_checks_the_placement_of_the_overlays(env: ApiEnv) -> None:
    _seed_menu(env)
    draft = seed_draft(env)
    url = f"/api/timelines/{draft.timeline_id}/text"
    body = {"hook": "Bí quyết gia truyền thơm lừng"}

    _place_every_text(env, draft.timeline_id, {"x": 0.5, "y": 0.5})
    ok = env.client.patch(url, headers=env.headers, json=body)
    assert ok.status_code == 200, ok.text

    _place_every_text(env, draft.timeline_id, {"x": 0.5, "y": 0.97})  # in the button area
    outside = env.client.patch(url, headers=env.headers, json=body)
    assert outside.status_code == 400
    assert outside.json()["error"]["code"] == "text_safe_zone"

    _place_every_text(env, draft.timeline_id, {"x": 0.5, "y": 0.5, "rotation": 80})
    broken = env.client.patch(url, headers=env.headers, json=body)
    assert broken.status_code == 400
    assert broken.json()["error"]["code"] == "text_placement"
    assert "rotation" in broken.json()["error"]["message"]


def test_new_hook_is_checked_with_the_placement_of_the_hook_overlay(env: ApiEnv) -> None:
    _seed_menu(env)
    draft = seed_draft(env)
    url = f"/api/timelines/{draft.timeline_id}/text"
    with env.factory() as session:
        timeline = session.get(Timeline, draft.timeline_id)
        assert timeline is not None
        data = dict(timeline.data)
        tracks = dict(data["tracks"])
        # only the hook sits low in the frame (in the button area); the other texts stay put
        tracks["text"] = [
            {**o, "placement": {"x": 0.5, "y": 0.97}} if o.get("style") == "hook_primary" else o
            for o in tracks["text"]
        ]
        timeline.data = {**data, "tracks": tracks}
        session.commit()

    outside = env.client.patch(url, headers=env.headers, json={"hook": "Bí quyết gia truyền"})
    assert outside.status_code == 400
    error = outside.json()["error"]
    assert error["code"] == "text_safe_zone"
    # the hook check itself sees the placement (not only the later check of every overlay)
    assert error["message"].startswith("Chữ mở đầu")


def test_edit_text_layout_overflow_rejected(env: ApiEnv) -> None:
    _seed_menu(env)
    draft = seed_draft(env)

    # Word wider than the safe zone
    overflow_hook = "TuSieuDaiKhongTheVuaVaoVungAnToanCuaKhungHinhVideo12345678901234567890"
    res = env.client.patch(
        f"/api/timelines/{draft.timeline_id}/text",
        headers=env.headers,
        json={"hook": overflow_hook},
    )
    assert res.status_code == 400
    assert res.json()["error"]["code"] == "text_safe_zone"

    # Verify data in database was NOT changed
    with env.factory() as session:
        timeline = session.get(Timeline, draft.timeline_id)
        assert timeline is not None
        assert timeline.data.get("hook") != overflow_hook


def test_record_technical_does_not_advance_when_revision_requested(env: ApiEnv) -> None:
    from pathlib import Path
    from vian_studio.rendering.filtergraph import RenderQuality
    from vian_studio.rendering.jobs import _record_technical
    from vian_studio.rendering.service import RenderArtifact
    from vian_studio.qc.technical import TechnicalQcReport

    draft = seed_draft(env)
    render_id = seed_render(env, draft.timeline_id, RenderStatus.REVISION_REQUESTED)

    artifact = RenderArtifact(
        render_id=render_id,
        timeline_id=draft.timeline_id,
        quality=RenderQuality.REVIEW,
        path=Path("mock.mp4"),
        relative_path="mock.mp4",
        duration_ms=5000,
        width=1080,
        height=1920,
        fps=30.0,
        size_bytes=1000,
        sha256="mock_sha256",
        expected_duration_ms=5000,
        time_points=(),
        voiceover=None,
        warnings=(),
    )
    report = TechnicalQcReport(findings=(), metrics={})

    advanced = _record_technical(
        env.factory,
        artifact,
        report,
        next_status=RenderStatus.EDITORIAL_QC,
    )
    assert advanced is False

    with env.factory() as session:
        render = session.get(RenderJob, render_id)
        assert render is not None
        # Status MUST stay REVISION_REQUESTED, not advance to EDITORIAL_QC!
        assert render.status == RenderStatus.REVISION_REQUESTED


def test_approve_refused_when_render_text_does_not_match_current_timeline_text(env: ApiEnv) -> None:
    _seed_menu(env)
    draft = seed_draft(env)
    render_id = seed_render(env, draft.timeline_id, RenderStatus.AWAITING_HUMAN_REVIEW)

    # Manually change rendered_text in qc_report to simulate render done on old text
    with env.factory() as session:
        render = session.get(RenderJob, render_id)
        assert render is not None
        render.qc_report = {
            **(render.qc_report or {}),
            "rendered_text": {"hook": "Chữ cũ lúc bắt đầu dựng", "caption": "Caption cũ"},
        }
        session.commit()

    res = env.client.post(
        f"/api/reviews/{render_id}/approve",
        headers=env.headers,
        json={"notes": "Thử duyệt bản chữ cũ"},
    )
    assert res.status_code == 409
    data = res.json()
    assert data["error"]["code"] == "render_text_changed"


def test_approve_allowed_when_render_text_matches_current_timeline_text(env: ApiEnv) -> None:
    _seed_menu(env)
    draft = seed_draft(env)
    render_id = seed_render(env, draft.timeline_id, RenderStatus.AWAITING_HUMAN_REVIEW)

    # By default seed_render sets rendered_text matching the draft timeline text
    res = env.client.post(
        f"/api/reviews/{render_id}/approve",
        headers=env.headers,
        json={"notes": "Duyệt bản dựng đạt chuẩn"},
    )
    assert res.status_code == 200, res.text
    assert res.json()["status"] == "approved"



def _voiced(script: str = "Cơm nóng, canh ngọt.") -> dict[str, Any]:
    return {
        "enabled": True,
        "script": script,
        "voice_profile_id": None,
        "start_ms": 1000,
        "max_duration_ms": 6000,
    }


def _edit_voiceover(env: ApiEnv, timeline_id: uuid.UUID, script: Any) -> Any:
    return env.client.patch(
        f"/api/timelines/{timeline_id}/text",
        headers=env.headers,
        json={"voiceover_script": script},
    )


def _stored_script(env: ApiEnv, timeline_id: uuid.UUID) -> str | None:
    with env.factory() as session:
        timeline = session.get(Timeline, timeline_id)
        assert timeline is not None
        return timeline.data["tracks"]["audio"]["voiceover"]["script"]


def test_edit_voiceover_script_updates_timeline_invalidates_render_and_audits(
    env: ApiEnv,
) -> None:
    _seed_menu(env)
    draft = seed_draft(env, voiceover=_voiced())
    render_id = seed_render(env, draft.timeline_id, RenderStatus.AWAITING_HUMAN_REVIEW)

    res = _edit_voiceover(env, draft.timeline_id, "  Bát canh nóng hổi, cơm dẻo thơm.  ")
    assert res.status_code == 200, res.text
    voiceover = res.json()["data"]["tracks"]["audio"]["voiceover"]
    assert voiceover["script"] == "Bát canh nóng hổi, cơm dẻo thơm."
    # Only the script changes: the planned timing and limits stay as validated.
    assert voiceover["enabled"] is True
    assert voiceover["start_ms"] == 1000
    assert voiceover["max_duration_ms"] == 6000

    with env.factory() as session:
        render = session.get(RenderJob, render_id)
        assert render is not None
        assert render.status == RenderStatus.REVISION_REQUESTED
        audit = session.scalars(
            select(AuditEvent).where(
                AuditEvent.action == "timeline.edit_text",
                AuditEvent.subject_id == str(draft.timeline_id),
            )
        ).one()
        assert audit.details["before"]["voiceover_script"] == "Cơm nóng, canh ngọt."
        assert audit.details["after"]["voiceover_script"] == "Bát canh nóng hổi, cơm dẻo thơm."


def test_edit_voiceover_script_when_draft_has_no_voiceover_returns_409(env: ApiEnv) -> None:
    _seed_menu(env)
    draft = seed_draft(env)  # voice-over disabled in the plan

    res = _edit_voiceover(env, draft.timeline_id, "Một lời đọc mới")
    assert res.status_code == 409
    assert res.json()["error"]["code"] == "voiceover_not_planned"


def test_edit_voiceover_script_when_approved_returns_409_and_keeps_script(env: ApiEnv) -> None:
    _seed_menu(env)
    draft = seed_draft(env, voiceover=_voiced())
    seed_render(env, draft.timeline_id, RenderStatus.APPROVED)

    res = _edit_voiceover(env, draft.timeline_id, "Lời đọc mới sau khi đã duyệt")
    assert res.status_code == 409
    assert res.json()["error"]["code"] == "timeline_approved"
    assert _stored_script(env, draft.timeline_id) == "Cơm nóng, canh ngọt."


def test_edit_voiceover_script_with_undeclared_dish_name_blocked(env: ApiEnv) -> None:
    _seed_menu(env)
    draft = seed_draft(env, voiceover=_voiced())

    res = _edit_voiceover(env, draft.timeline_id, "Mời bạn thử Phở bò gia truyền")
    assert res.status_code == 400
    assert res.json()["error"]["code"] == "undeclared_dish_name"
    assert "Phở bò" in res.json()["error"]["message"]
    assert _stored_script(env, draft.timeline_id) == "Cơm nóng, canh ngọt."


def test_edit_voiceover_script_allows_declared_dish_name(env: ApiEnv) -> None:
    _seed_menu(env)
    draft = seed_draft(
        env,
        voiceover=_voiced(),
        claims=lambda lib: [
            {
                "text": "Phở bò thơm ngon",
                "kind": "dish_name",
                "dish_name": "Phở bò",
                "evidence": [{"kind": "scene_text", "ref": lib.scene_ids[0]}],
                "human_review": False,
            }
        ],
    )
    res = _edit_voiceover(env, draft.timeline_id, "Mời bạn thử Phở bò gia truyền")
    assert res.status_code == 200, res.text


@pytest.mark.parametrize(
    ("script", "code"),
    [
        ("   ", "blank_voiceover_script"),
        ("Dòng một.\nDòng hai.\nDòng ba.", "invalid_voiceover"),  # at most 2 lines
        (" ".join(["chữ"] * 40), "invalid_voiceover"),  # cannot be read in max_duration_ms
        ("x" * 301, "invalid_voiceover"),
    ],
)
def test_edit_voiceover_script_invalid_rejected_and_unchanged(
    env: ApiEnv, script: str, code: str
) -> None:
    _seed_menu(env)
    draft = seed_draft(env, voiceover=_voiced())

    res = _edit_voiceover(env, draft.timeline_id, script)
    assert res.status_code == 400
    assert res.json()["error"]["code"] == code
    assert _stored_script(env, draft.timeline_id) == "Cơm nóng, canh ngọt."


def _set_rendered_text(env: ApiEnv, render_id: uuid.UUID, rendered: dict[str, Any]) -> None:
    with env.factory() as session:
        render = session.get(RenderJob, render_id)
        assert render is not None
        render.qc_report = {**(render.qc_report or {}), "rendered_text": rendered}
        session.commit()


def test_approve_refused_when_the_voiceover_script_changed_after_the_render(env: ApiEnv) -> None:
    from vian_studio.rendering.text_snapshot import render_text_snapshot

    _seed_menu(env)
    draft = seed_draft(env)
    render_id = seed_render(env, draft.timeline_id, RenderStatus.AWAITING_HUMAN_REVIEW)
    with env.factory() as session:
        timeline = session.get(Timeline, draft.timeline_id)
        assert timeline is not None
        snapshot = render_text_snapshot(timeline.data)
    # The render was built when the voice-over said something else.
    _set_rendered_text(env, render_id, {**snapshot, "voiceover": "Lời đọc cũ lúc dựng"})

    res = env.client.post(
        f"/api/reviews/{render_id}/approve", headers=env.headers, json={"notes": "Thử duyệt"}
    )
    assert res.status_code == 409
    assert res.json()["error"]["code"] == "render_text_changed"


def test_approve_allowed_when_the_snapshot_includes_a_matching_voiceover(env: ApiEnv) -> None:
    from vian_studio.rendering.text_snapshot import render_text_snapshot

    _seed_menu(env)
    draft = seed_draft(env)
    render_id = seed_render(env, draft.timeline_id, RenderStatus.AWAITING_HUMAN_REVIEW)
    with env.factory() as session:
        timeline = session.get(Timeline, draft.timeline_id)
        assert timeline is not None
        snapshot = render_text_snapshot(timeline.data)
    assert set(snapshot) == {"hook", "caption", "voiceover"}
    _set_rendered_text(env, render_id, snapshot)

    res = env.client.post(
        f"/api/reviews/{render_id}/approve", headers=env.headers, json={"notes": "Duyệt đạt chuẩn"}
    )
    assert res.status_code == 200, res.text
