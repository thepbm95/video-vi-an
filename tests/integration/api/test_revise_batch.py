"""POST /timelines/{id}/revise-batch (phase B, task E2a): everything the person marked in the editor
goes to the AI in ONE send: one rewrite job (`revision:<timeline>`) and one feedback event per
verdict, per typed wording, per note at a second and for the whole-video note, all sharing one
batch id, all in the transaction of the send. A send while the rewrite runs is refused."""

import re
import uuid
from typing import Any

from sqlalchemy import select
from tests.integration.api.conftest import ApiEnv
from tests.integration.api.seeds import Draft, seed_draft, seed_render

from vian_studio.domain.enums import JobKind, JobStatus, RenderStatus
from vian_studio.models import FeedbackEvent, Job, Timeline

BANNED = [
    r"\bconcepts?\b", r"\bclaims?\b", r"\bjobs?\b", r"\bQC\b", r"\bverdicts?\b", r"\bevidence\b",
    r"\btimelines?\b", r"\bstoryboards?\b", r"\bjson\b", r"\bsemantic\b", r"\bbatch\b",
]  # fmt: skip


def clean(text: str) -> None:
    for pattern in BANNED:
        assert not re.search(pattern, text, re.IGNORECASE), f"{pattern!r} in {text!r}"


def _url(draft: Draft) -> str:
    return f"/api/timelines/{draft.timeline_id}/revise-batch"


def _send(env: ApiEnv, draft: Draft, body: dict[str, Any]) -> Any:
    return env.client.post(_url(draft), headers=env.headers, json=body)


def _jobs(env: ApiEnv) -> list[Job]:
    with env.factory() as session:
        rows = list(session.scalars(select(Job).where(Job.kind == JobKind.CONCEPT_GENERATE)))
        session.expunge_all()
        return rows


def _events(env: ApiEnv, draft: Draft) -> list[FeedbackEvent]:
    with env.factory() as session:
        rows = list(
            session.scalars(
                select(FeedbackEvent)
                .where(FeedbackEvent.timeline_id == draft.timeline_id)
                .order_by(FeedbackEvent.created_at, FeedbackEvent.id)
            )
        )
        session.expunge_all()
        return rows


def _stored(env: ApiEnv, draft: Draft) -> dict[str, Any]:
    with env.factory() as session:
        row = session.get(Timeline, draft.timeline_id)
        assert row is not None
        data: dict[str, Any] = row.data
        return data


FULL = {
    "scene_reviews": [
        {"clip_index": 0, "verdict": "hop"},
        {
            "clip_index": 1,
            "verdict": "doi",
            "reason_codes": ["not_the_dish", "too_dark"],
            "note": "  Cảnh này tối, đổi cảnh sáng hơn  ",
        },
        {"clip_index": 2, "verdict": "bo", "reason_codes": ["too_long"]},
    ],
    "text_edits": [{"index": 0, "text": "Nóng hổi, thơm lừng", "note": "Ngắn gọn hơn"}],
    "marks": [{"at_ms": 2500, "clip_index": 0, "text": "Cắt sớm hơn một chút"}],
    "whole_note": "Nhịp hơi chậm, tăng tốc đoạn giữa",
}


def test_one_send_is_one_job_and_one_event_per_item(env: ApiEnv) -> None:
    draft = seed_draft(env)
    data = _stored(env, draft)
    clips = data["tracks"]["video"]
    res = _send(env, draft, FULL)
    assert res.status_code == 202, res.text
    out = res.json()
    assert out["events"] == 6  # 3 verdicts + 1 wording + 1 note at a second + 1 whole note
    [job] = _jobs(env)
    assert str(job.id) == out["job_id"]
    assert job.dedupe_key == f"revision:{draft.timeline_id}"
    assert job.status is JobStatus.QUEUED
    payload = job.payload
    assert payload["revision_of_timeline_id"] == str(draft.timeline_id)
    assert payload["revision_depth"] == 1
    assert payload["pillar"] == data["pillar"]
    batch = payload["revision_batch"]
    assert batch["batch_id"] == out["batch_id"]
    assert [r["clip_index"] for r in batch["scene_reviews"]] == [0, 1, 2]
    assert batch["scene_reviews"][1] == {
        "clip_index": 1,
        "scene_id": clips[1]["scene_id"],
        "verdict": "doi",
        "reason_codes": ["not_the_dish", "too_dark"],
        "note": "Cảnh này tối, đổi cảnh sáng hơn",
    }
    assert batch["text_edits"][0]["index"] == 0
    assert batch["text_edits"][0]["before"] == data["tracks"]["text"][0]["text"]
    assert batch["text_edits"][0]["text"] == "Nóng hổi, thơm lừng"
    assert batch["marks"] == [
        {
            "at_ms": 2500,
            "clip_index": 0,
            "scene_id": clips[0]["scene_id"],
            "text": "Cắt sớm hơn một chút",
        }
    ]
    assert batch["whole_note"] == "Nhịp hơi chậm, tăng tốc đoạn giữa"

    events = _events(env, draft)
    assert len(events) == 6
    assert {e.batch_id for e in events} == {uuid.UUID(out["batch_id"])}
    assert {(e.source, e.status) for e in events} == {("editor", "sent")}
    assert {e.concept_id for e in events} != {None}
    assert [e.kind for e in events] == [
        "scene_verdict",
        "scene_verdict",
        "scene_verdict",
        "text_edit",
        "timed_note",
        "whole_note",
    ]
    verdicts = events[:3]
    assert [(e.clip_index, e.verdict) for e in verdicts] == [(0, "hop"), (1, "doi"), (2, "bo")]
    assert verdicts[1].scene_ref == clips[1]["scene_id"]
    assert verdicts[1].at_ms == clips[1]["timeline_in_ms"]
    assert verdicts[1].reason_codes == ["not_the_dish", "too_dark"]
    assert verdicts[1].reason_text == "Cảnh này tối, đổi cảnh sáng hơn"
    assert verdicts[1].before == {"scene_id": clips[1]["scene_id"]}
    assert verdicts[1].after == {"verdict": "doi"}
    assert verdicts[0].reason_codes == [] and verdicts[0].reason_text is None
    edit = events[3]
    assert edit.target_ref == "overlay:0"
    assert edit.at_ms == data["tracks"]["text"][0]["start_ms"]
    assert edit.before == {"text": data["tracks"]["text"][0]["text"]}
    assert edit.after == {"text": "Nóng hổi, thơm lừng"}
    assert edit.reason_text == "Ngắn gọn hơn"
    note = events[4]
    assert (note.at_ms, note.clip_index, note.scene_ref) == (2500, 0, clips[0]["scene_id"])
    assert note.reason_text == "Cắt sớm hơn một chút"
    assert note.after == {"note": "Cắt sớm hơn một chút"}
    whole = events[5]
    assert whole.reason_text == "Nhịp hơi chậm, tăng tốc đoạn giữa"
    assert whole.clip_index is None and whole.scene_ref is None
    # The send does not touch the script itself: the AI writes a new version.
    assert _stored(env, draft) == data


def test_the_events_are_readable_through_the_feedback_events_route(env: ApiEnv) -> None:
    draft = seed_draft(env)
    assert _send(env, draft, FULL).status_code == 202
    res = env.client.get(
        f"/api/feedback-events?timeline_id={draft.timeline_id}", headers=env.headers
    )
    assert res.status_code == 200
    assert [e["status"] for e in res.json()] == ["sent"] * 6


def test_a_second_send_while_the_rewrite_runs_is_refused_and_leaves_nothing(env: ApiEnv) -> None:
    draft = seed_draft(env)
    assert _send(env, draft, FULL).status_code == 202
    for status in (JobStatus.QUEUED, JobStatus.RUNNING):
        with env.factory() as session:
            job = session.scalars(select(Job)).one()
            job.status = status
            session.commit()
        res = _send(env, draft, {"whole_note": "Thêm một ý nữa"})
        assert res.status_code == 409, res.text
        assert res.json()["error"]["code"] == "revision_pending"
        clean(res.json()["error"]["message"])
    assert len(_jobs(env)) == 1
    assert len(_events(env, draft)) == 6


def test_a_new_send_is_accepted_once_the_rewrite_has_finished(env: ApiEnv) -> None:
    draft = seed_draft(env)
    assert _send(env, draft, FULL).status_code == 202
    with env.factory() as session:
        session.scalars(select(Job)).one().status = JobStatus.SUCCEEDED
        session.commit()
    res = _send(env, draft, {"whole_note": "Lần hai"})
    assert res.status_code == 202, res.text
    assert len(_jobs(env)) == 2
    events = _events(env, draft)
    assert len(events) == 7
    assert len({e.batch_id for e in events}) == 2


def test_the_depth_of_the_chain_goes_up_by_one(env: ApiEnv) -> None:
    draft = seed_draft(env, report={"revision_depth": 1, "format": None})
    assert _send(env, draft, {"whole_note": "Sửa tiếp"}).status_code == 202
    [job] = _jobs(env)
    assert job.payload["revision_depth"] == 2


def test_a_note_at_a_second_without_a_clip_finds_the_clip_on_screen(env: ApiEnv) -> None:
    draft = seed_draft(env)
    clips = _stored(env, draft)["tracks"]["video"]
    at = clips[1]["timeline_in_ms"] + 100
    res = _send(env, draft, {"marks": [{"at_ms": at, "text": "Chỗ này giật"}]})
    assert res.status_code == 202, res.text
    [event] = _events(env, draft)
    assert (event.kind, event.clip_index, event.scene_ref) == (
        "timed_note",
        1,
        clips[1]["scene_id"],
    )
    [job] = _jobs(env)
    assert job.payload["revision_batch"]["marks"][0]["clip_index"] == 1


def test_blank_notes_do_not_count_and_an_empty_send_is_refused(env: ApiEnv) -> None:
    draft = seed_draft(env)
    empties: list[dict[str, Any]] = [{}, {"whole_note": "   "}, {"scene_reviews": [], "marks": []}]
    for body in empties:
        res = _send(env, draft, body)
        assert res.status_code == 422, res.text
        assert res.json()["error"]["code"] == "batch_empty"
        clean(res.json()["error"]["message"])
    assert _jobs(env) == [] and _events(env, draft) == []


def test_only_agreeing_verdicts_leave_nothing_for_the_ai_to_fix(env: ApiEnv) -> None:
    draft = seed_draft(env)
    res = _send(env, draft, {"scene_reviews": [{"clip_index": 0, "verdict": "hop"}]})
    assert res.status_code == 422, res.text
    assert res.json()["error"]["code"] == "batch_nothing_to_fix"
    assert _jobs(env) == [] and _events(env, draft) == []


def test_a_note_on_an_unseen_scene_is_a_note_and_neither_pinned_nor_dropped(env: ApiEnv) -> None:
    draft = seed_draft(env)
    clips = _stored(env, draft)["tracks"]["video"]
    # Only notes on scenes the person has not judged: valid, no "nothing to fix" refusal.
    body = {"scene_reviews": [{"clip_index": 1, "verdict": None, "note": "  Cảnh này hơi rung  "}]}
    res = _send(env, draft, body)
    assert res.status_code == 202, res.text
    assert res.json()["events"] == 1
    [job] = _jobs(env)
    [review] = job.payload["revision_batch"]["scene_reviews"]
    assert review == {
        "clip_index": 1,
        "scene_id": clips[1]["scene_id"],
        "verdict": None,
        "reason_codes": [],
        "note": "Cảnh này hơi rung",
    }
    [event] = _events(env, draft)
    assert event.kind == "scene_note"
    assert event.verdict is None
    assert (event.clip_index, event.scene_ref) == (1, clips[1]["scene_id"])
    assert event.at_ms == clips[1]["timeline_in_ms"]
    assert event.reason_text == "Cảnh này hơi rung"
    assert event.before == {"scene_id": clips[1]["scene_id"]}
    assert event.after == {"note": "Cảnh này hơi rung"}
    assert (event.source, event.status) == ("editor", "sent")


def test_the_verdict_may_be_left_out_when_there_is_a_note(env: ApiEnv) -> None:
    draft = seed_draft(env)
    body = {
        "scene_reviews": [
            {"clip_index": 0, "verdict": "hop"},
            {"clip_index": 1, "note": "Chú ý màu"},
            {"clip_index": 2, "verdict": "doi", "note": "Đổi cảnh"},
        ]
    }
    res = _send(env, draft, body)
    assert res.status_code == 202, res.text
    assert [e.kind for e in _events(env, draft)] == [
        "scene_verdict",
        "scene_note",
        "scene_verdict",
    ]
    reviews = _jobs(env)[0].payload["revision_batch"]["scene_reviews"]
    assert [r["verdict"] for r in reviews] == ["hop", None, "doi"]


def test_no_verdict_and_no_note_is_refused(env: ApiEnv) -> None:
    draft = seed_draft(env)
    bodies: list[dict[str, Any]] = [
        {"scene_reviews": [{"clip_index": 0}]},
        {"scene_reviews": [{"clip_index": 0, "verdict": None}]},
        {"scene_reviews": [{"clip_index": 0, "verdict": None, "note": "   "}]},
    ]
    for body in bodies:
        assert _send(env, draft, body).status_code == 422, body
    assert _jobs(env) == [] and _events(env, draft) == []


def test_bad_places_are_refused_and_nothing_is_saved(env: ApiEnv) -> None:
    draft = seed_draft(env)
    clips = len(_stored(env, draft)["tracks"]["video"])
    texts = len(_stored(env, draft)["tracks"]["text"])
    bad: list[dict[str, Any]] = [
        {"scene_reviews": [{"clip_index": clips, "verdict": "doi"}]},
        {
            "scene_reviews": [
                {"clip_index": 0, "verdict": "doi"},
                {"clip_index": 0, "verdict": "bo"},
            ]
        },
        {"text_edits": [{"index": texts, "text": "Chữ mới"}]},
        {"text_edits": [{"index": 0, "text": "A"}, {"index": 0, "text": "B"}]},
        {"marks": [{"at_ms": 0, "clip_index": clips, "text": "x"}]},
        {"marks": [{"at_ms": 10**9, "text": "ngoài video"}]},
    ]
    for body in bad:
        res = _send(env, draft, body)
        assert res.status_code == 422, (body, res.text)
        assert res.json()["error"]["code"] == "batch_invalid", (body, res.text)
        clean(res.json()["error"]["message"])
    assert _jobs(env) == [] and _events(env, draft) == []


def test_malformed_bodies_are_refused_by_the_schema(env: ApiEnv) -> None:
    draft = seed_draft(env)
    bodies: list[dict[str, Any]] = [
        {"scene_reviews": [{"clip_index": 0, "verdict": "tot"}]},
        {"scene_reviews": [{"clip_index": -1, "verdict": "doi"}]},
        {"scene_reviews": [{"clip_index": 0, "verdict": "doi", "note": "x" * 1001}]},
        {"text_edits": [{"index": 0, "text": "x" * 121}]},
        {"text_edits": [{"index": 0, "text": ""}]},
        {"marks": [{"at_ms": -1, "text": "x"}]},
        {
            "scene_reviews": [{"clip_index": 0, "verdict": "doi", "note": "x"}],
            "text_edits": [{"text": "A"}],
        },
        {"whole_note": "x" * 1001},
        {"whole_note": "ok", "actor_id": "someone"},
    ]
    for body in bodies:
        assert _send(env, draft, body).status_code == 422, body
    assert _jobs(env) == [] and _events(env, draft) == []


def test_unknown_and_approved_drafts_are_refused(env: ApiEnv) -> None:
    draft = seed_draft(env)
    res = env.client.post(
        f"/api/timelines/{uuid.uuid4()}/revise-batch", headers=env.headers, json=FULL
    )
    assert res.status_code == 404
    seed_render(env, draft.timeline_id, RenderStatus.APPROVED)
    res = _send(env, draft, FULL)
    assert res.status_code == 409
    assert res.json()["error"]["code"] == "timeline_approved"
    assert _jobs(env) == [] and _events(env, draft) == []


def test_without_an_approved_menu_nothing_is_queued(env: ApiEnv) -> None:
    draft = seed_draft(env, menu=False)
    res = _send(env, draft, FULL)
    assert res.status_code == 409
    assert res.json()["error"]["code"] == "brand_menu_missing"
    assert _jobs(env) == [] and _events(env, draft) == []


def test_the_send_needs_a_signed_in_person(env: ApiEnv) -> None:
    draft = seed_draft(env)
    res = env.client.post(_url(draft), json=FULL)  # no CSRF header
    assert res.status_code in (401, 403)
    assert _jobs(env) == []
