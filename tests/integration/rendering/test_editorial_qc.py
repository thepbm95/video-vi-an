"""Editorial QC through a scripted Claude client: no CLI, no network, no API key."""

import copy
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker
from tests.fakes.claude import FakeClaudeClient, block
from tests.helpers.media_factory import _run, ffmpeg_binary
from tests.helpers.render_seed import Library, seed_library, seed_timeline
from tests.helpers.scenes import make_factory, make_settings
from tests.helpers.timelines import make_draft

from vian_studio.config import Settings
from vian_studio.domain.enums import (
    AiRunStatus,
    JobKind,
    JobStatus,
    RenderStatus,
    ReviewDecision,
)
from vian_studio.domain.fingerprint import timeline_fingerprint
from vian_studio.jobs.schemas import JobError
from vian_studio.jobs.service import JobService
from vian_studio.media.ffmpeg import resolve_tools
from vian_studio.models import AiRun, Job, RenderJob, Review, Timeline
from vian_studio.planning.claude_client import ClaudeCliMissingError, ClaudeUsageLimitError
from vian_studio.planning.service import ClaudePlanner
from vian_studio.qc.editorial import (
    MAX_AUTO_REVISIONS,
    EditorialQcService,
    EditorialQcStateError,
)

PLAN = (
    ("hook", 2000),
    ("preparation", 3000),
    ("food", 3000),
    ("experience", 4000),
    ("interaction", 3000),
)
TIME_POINTS = [1000, 3500, 6500, 10000, 13500]


def verdict(decision: str, *issues: dict[str, Any]) -> dict[str, Any]:
    return {"decision": decision, "summary": f"decision {decision}", "issues": list(issues)}


ISSUE = {"code": "hook_mismatch", "severity": "error", "message": "Hook does not match", "at_ms": 0}
WARNING = {"code": "pacing", "severity": "warning", "message": "A little slow", "at_ms": None}


@dataclass
class Env:
    settings: Settings
    factory: sessionmaker[Session]
    client: FakeClaudeClient
    service: EditorialQcService
    jobs: JobService
    timeline_id: uuid.UUID
    render_id: uuid.UUID
    library: Library


def make_env(
    tmp_path: Path,
    *,
    status: RenderStatus = RenderStatus.EDITORIAL_QC,
    revision_depth: int | None = None,
    video_format: str | None = None,
    scenes: int = 5,
    transcripts: dict[int, str] | None = None,
) -> Env:
    ffmpeg_binary()
    settings = make_settings(tmp_path, claude_max_images=3)
    factory = make_factory(settings)
    library = seed_library(
        settings, factory, scenes=scenes, transcripts=transcripts or {1: "mâm cơm nóng hổi"}
    )
    draft = make_draft(library.bounds, plan=PLAN)
    report: dict[str, Any] = {}
    if revision_depth is not None:
        report["revision_depth"] = revision_depth
    if video_format is not None:
        report["format"] = video_format
    timeline_id = seed_timeline(factory, draft, report=report)
    # a previous draft whose hook the QC prompt must receive as "recent"
    older = make_draft(library.bounds, plan=PLAN, hook="Một hook cũ hơn nhiều")
    seed_timeline(factory, older)

    with factory() as session:
        render = RenderJob(
            timeline_id=timeline_id,
            status=status,
            output_path="renders/x/final.mp4",
            qc_report={},
        )
        session.add(render)
        session.flush()
        render_id = render.id
        directory = settings.data_root / "renders" / str(render_id)
        directory.mkdir(parents=True)
        _run(
            [
                "-f", "lavfi", "-i", "testsrc2=s=270x480:r=30:d=15",
                "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
                str(directory / "final.mp4"),
            ]
        )  # fmt: skip
        render.output_path = f"renders/{render_id}/final.mp4"
        render.qc_report = {
            "artifacts": {
                "review": {
                    "relative_path": f"renders/{render_id}/final.mp4",
                    "time_points": TIME_POINTS,
                    "duration_ms": 15_000,
                }
            },
            "technical": {
                "review": {"status": "passed", "findings": [], "metrics": {"width": 270}}
            },
        }
        session.commit()

    client = FakeClaudeClient()
    jobs = JobService(factory)
    service = EditorialQcService(
        settings, factory, ClaudePlanner(client, settings), resolve_tools(settings), jobs
    )
    return Env(settings, factory, client, service, jobs, timeline_id, render_id, library)


def render_row(env: Env) -> RenderJob:
    with env.factory() as session:
        row = session.get(RenderJob, env.render_id)
        assert row is not None
        session.expunge(row)
        return row


def revision_jobs(env: Env) -> list[Job]:
    with env.factory() as session:
        return list(session.scalars(select(Job).where(Job.kind == JobKind.CONCEPT_GENERATE)))


def test_pass_goes_to_human_review_with_a_storyboard_from_the_rendered_time_points(
    tmp_path: Path,
) -> None:
    env = make_env(tmp_path)
    env.client.queue(verdict("pass", WARNING))
    result = env.service.check(env.render_id)

    assert result.decision == "pass"
    row = render_row(env)
    assert row.status is RenderStatus.AWAITING_HUMAN_REVIEW
    assert row.qc_report is not None
    editorial = row.qc_report["editorial"]
    assert editorial["result"]["decision"] == "pass"
    assert editorial["disposition"]["action"] == "awaiting_human_review"
    assert editorial["disposition"]["warning"] is None
    assert row.qc_report["technical"]["review"]["status"] == "passed"  # kept
    assert revision_jobs(env) == []

    (request,) = env.client.requests
    assert request.purpose == "editorial_qc"
    assert len(request.images) == 3  # capped by claude_max_images, spread over the time points
    for image in request.images:
        assert image.is_file() and image.resolve().is_relative_to(env.settings.data_root.resolve())
        assert image.suffix == ".jpg"
    assert block(request, "technical_report")["storyboard_time_ms"] == [1000, 6500, 13500]
    timeline = block(request, "timeline")
    assert timeline["hook"] == "Mâm cơm này khiến bạn muốn tan làm sớm"
    assert len(block(request, "beats")) == 5
    transcript = block(request, "final_transcript")
    assert "mâm cơm nóng hổi" in transcript  # speech/text of the clips shown
    assert "Bạn chọn món nào?" in transcript  # the on-screen text
    assert block(request, "recent_hooks") == ["Một hook cũ hơn nhiều"]
    with env.factory() as session:
        runs = list(session.scalars(select(AiRun)))
        assert [r.purpose for r in runs] == ["editorial_qc"]
        assert runs[0].result_status is AiRunStatus.SUCCEEDED and runs[0].provider == "fake"


def test_the_qc_prompt_carries_the_stored_video_format(tmp_path: Path) -> None:
    kitchen = make_env(tmp_path / "kitchen", video_format="kitchen")
    kitchen.client.queue(verdict("pass"))
    kitchen.service.check(kitchen.render_id)
    (request,) = kitchen.client.requests
    assert "Hậu trường bếp" in request.prompt

    old = make_env(tmp_path / "old")  # a draft stored before formats: its pillar's formula
    old.client.queue(verdict("pass"))
    old.service.check(old.render_id)
    (request,) = old.client.requests
    assert "Kể chuyện món" in request.prompt and "Hậu trường bếp" not in request.prompt


def test_the_qc_transcript_carries_the_panel_scenes_and_their_labels(tmp_path: Path) -> None:
    """A split3 clip shows two more scenes: QC must hear their text and read every label, or it
    may ask to revise a clip that names a dish its panels prove."""
    env = make_env(
        tmp_path,
        scenes=7,
        transcripts={1: "mâm cơm nóng hổi", 5: "đây là cá kho tộ", 6: "canh chua bông điên điển"},
    )
    panel_a, panel_b = env.library.scene_ids[5], env.library.scene_ids[6]
    with env.factory() as session:
        row = session.get(Timeline, env.timeline_id)
        assert row is not None
        data = dict(row.data)
        video = [dict(c) for c in data["tracks"]["video"]]
        assert panel_a not in {c["scene_id"] for c in video}
        video[0].update(
            layout="split3",
            label="Món 1",
            panels=[
                {"scene_id": panel_a, "source_in_ms": 0, "source_out_ms": 1, "label": "Cá kho"},
                {"scene_id": panel_b, "source_in_ms": 0, "source_out_ms": 1, "label": None},
            ],
        )
        data["tracks"] = {**data["tracks"], "video": video}
        row.data = data
        session.commit()
    env.client.queue(verdict("pass"))
    env.service.check(env.render_id)

    (request,) = env.client.requests
    transcript = block(request, "final_transcript")
    assert "đây là cá kho tộ" in transcript and "canh chua bông điên điển" in transcript
    # panels numbered top to bottom: the clip's own scene is panel 1
    assert f"panel 2 ({panel_a}): đây là cá kho tộ; nhãn: Cá kho" in transcript
    assert f"panel 3 ({panel_b}): canh chua bông điên điển" in transcript
    assert "nhãn: Món 1" in transcript  # the clip's own (top panel) label


def test_revise_enqueues_exactly_one_planning_revision(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    env.client.queue(verdict("revise", ISSUE))
    result = env.service.check(env.render_id)
    assert result.decision == "revise"

    row = render_row(env)
    assert row.status is RenderStatus.REVISION_REQUESTED
    (job,) = revision_jobs(env)
    assert job.status is JobStatus.QUEUED
    assert job.dedupe_key == f"revision:{env.timeline_id}"
    assert job.payload["pillar"] == "food_craving"
    assert job.payload["revision_of_timeline_id"] == str(env.timeline_id)
    assert job.payload["revision_of_render_id"] == str(env.render_id)
    assert job.payload["revision_depth"] == 1
    assert job.payload["qc_issues"][0]["code"] == "hook_mismatch"
    with env.factory() as session:  # the feedback reaches the next planning call as a review
        (review,) = session.scalars(select(Review)).all()
        assert review.render_id == env.render_id
        assert review.decision is ReviewDecision.REVISION_REQUESTED
        assert review.reviewer == "editorial-qc" and "Hook does not match" in (review.notes or "")
        stored = session.get(Timeline, env.timeline_id)
        assert stored is not None and stored.validation_report is not None
        assert stored.validation_report["revision_requested"]["enqueued"] is True

    # running the QC again neither calls Claude nor queues a second revision
    again = env.service.check(env.render_id)
    assert again.decision == "revise"
    assert env.client.remaining == 0 and len(env.client.requests) == 1
    assert len(revision_jobs(env)) == 1


def test_a_second_revision_of_the_same_chain_is_never_requested(tmp_path: Path) -> None:
    assert MAX_AUTO_REVISIONS == 1
    env = make_env(tmp_path, revision_depth=1)  # this draft already is an automatic revision
    env.client.queue(verdict("revise", ISSUE))
    result = env.service.check(env.render_id)

    assert result.decision == "revise"  # Claude's verdict is kept as is
    row = render_row(env)
    assert row.status is RenderStatus.AWAITING_HUMAN_REVIEW  # but a person takes over
    assert revision_jobs(env) == []
    assert row.qc_report is not None
    disposition = row.qc_report["editorial"]["disposition"]
    assert disposition["action"] == "revision_limit_reached"
    assert "revision" in disposition["warning"].lower()


def test_a_lost_enqueue_is_completed_on_the_next_run_without_a_new_claude_call(
    tmp_path: Path,
) -> None:
    env = make_env(tmp_path)
    env.client.queue(verdict("revise", ISSUE))
    original = env.jobs.enqueue

    def broken(*args: Any, **kwargs: Any) -> Job:
        raise OSError("database is busy")

    env.jobs.enqueue = broken  # type: ignore[method-assign]
    with pytest.raises(OSError):
        env.service.check(env.render_id)
    env.jobs.enqueue = original  # type: ignore[method-assign]
    assert revision_jobs(env) == []
    assert render_row(env).status is RenderStatus.REVISION_REQUESTED

    env.service.check(env.render_id)
    assert len(revision_jobs(env)) == 1 and len(env.client.requests) == 1
    env.service.check(env.render_id)
    assert len(revision_jobs(env)) == 1


def set_rendered_data(env: Env, data: Any) -> None:
    """The render as its start recorded it: the fingerprint of the draft data it was made from."""
    with env.factory() as session:
        render = session.get(RenderJob, env.render_id)
        assert render is not None
        render.qc_report = {**(render.qc_report or {}), "rendered_data": timeline_fingerprint(data)}
        session.commit()


def test_a_person_edit_after_the_render_stops_the_automatic_revision(tmp_path: Path) -> None:
    """K4 autorev: the draft changed after its render was made (PATCH overlays), so Claude's
    "revise" is about the older version: no automatic revision; a person decides."""
    env = make_env(tmp_path)
    with env.factory() as session:
        timeline = session.get(Timeline, env.timeline_id)
        assert timeline is not None
        set_rendered_data(env, timeline.data)
        data = copy.deepcopy(timeline.data)
        data["tracks"]["text"][0]["text"] = "Chữ sửa sau khi dựng"
        timeline.data = data
        session.commit()
    env.client.queue(verdict("revise", ISSUE))

    result = env.service.check(env.render_id)

    assert result.decision == "revise"  # Claude's verdict is kept as it is
    row = render_row(env)
    assert row.status is RenderStatus.AWAITING_HUMAN_REVIEW
    assert revision_jobs(env) == []
    assert row.qc_report is not None
    disposition = row.qc_report["editorial"]["disposition"]
    assert disposition["action"] == "awaiting_human_review"
    assert "sau khi dựng" in disposition["warning"]


def test_an_unchanged_draft_still_gets_its_automatic_revision(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    with env.factory() as session:
        timeline = session.get(Timeline, env.timeline_id)
        assert timeline is not None
        set_rendered_data(env, timeline.data)
    env.client.queue(verdict("revise", ISSUE))

    env.service.check(env.render_id)

    assert render_row(env).status is RenderStatus.REVISION_REQUESTED
    assert len(revision_jobs(env)) == 1


def test_human_review_goes_straight_to_the_queue_with_a_warning(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    env.client.queue(verdict("human_review", ISSUE))
    result = env.service.check(env.render_id)
    assert result.decision == "human_review"
    row = render_row(env)
    assert row.status is RenderStatus.AWAITING_HUMAN_REVIEW
    assert row.qc_report is not None
    disposition = row.qc_report["editorial"]["disposition"]
    assert disposition["action"] == "awaiting_human_review"
    assert "human review" in disposition["warning"].lower()
    assert revision_jobs(env) == []


def test_when_claude_cannot_answer_a_person_reviews_with_a_warning(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    env.client.queue(ClaudeCliMissingError("claude is not installed"))
    result = env.service.check(env.render_id)
    assert result.decision == "human_review"
    row = render_row(env)
    assert row.status is RenderStatus.AWAITING_HUMAN_REVIEW
    assert row.qc_report is not None
    warning = row.qc_report["editorial"]["disposition"]["warning"]
    assert "unavailable" in warning
    with env.factory() as session:
        (run,) = session.scalars(select(AiRun)).all()
        assert run.result_status is AiRunStatus.FAILED


def test_invalid_answers_twice_also_fall_back_to_a_person(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    env.client.queue({"decision": "pass"}, {"decision": "pass"})  # schema-invalid, repaired once
    result = env.service.check(env.render_id)
    assert result.decision == "human_review"
    assert render_row(env).status is RenderStatus.AWAITING_HUMAN_REVIEW
    with env.factory() as session:
        assert [r.result_status for r in session.scalars(select(AiRun))] == [
            AiRunStatus.INVALID_OUTPUT,
            AiRunStatus.INVALID_OUTPUT,
        ]


def test_a_usage_limit_is_retried_later_and_changes_nothing(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    env.client.queue(ClaudeUsageLimitError("limit reached"))
    with pytest.raises(ClaudeUsageLimitError):
        env.service.check(env.render_id)
    assert render_row(env).status is RenderStatus.EDITORIAL_QC
    env.client.queue(verdict("pass"))
    assert env.service.check(env.render_id).decision == "pass"


def test_only_a_render_in_editorial_qc_can_be_checked(tmp_path: Path) -> None:
    env = make_env(tmp_path, status=RenderStatus.FAILED)
    with pytest.raises(EditorialQcStateError) as caught:
        env.service.check(env.render_id)
    assert isinstance(caught.value, JobError)
    with pytest.raises(EditorialQcStateError):
        env.service.check(uuid.uuid4())
    assert env.client.requests == []
