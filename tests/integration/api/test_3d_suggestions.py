"""Where to use 3D on an approved script (phase B, task J3): the routes.

Asked only of a video whose render the owner approved, with its own AI call (a fake here), the
proposals checked against the J2 rules; Dùng writes the effect on a COPY (the approved script is
never touched); each decision is one `ai_suggestion` event."""

import copy
import uuid
from typing import Any

import pytest
from sqlalchemy import func, select
from tests.fakes.claude import FakeClaudeClient
from tests.integration.api.conftest import ApiEnv, ApiEnvBuilder
from tests.integration.api.seeds import Draft, seed_draft, seed_render

from vian_studio.ai.base import ProviderMissing, ProviderProcess, ProviderUsageLimit
from vian_studio.api.dependencies import get_ai_provider, get_settings
from vian_studio.domain.enums import RenderStatus, TimelineValidationStatus
from vian_studio.models import (
    AuditEvent,
    Concept,
    FeedbackEvent,
    RenderJob,
    Scene,
    Script,
    Timeline,
)
from vian_studio.planning.service import AUTO_APPROVER
from vian_studio.planning.suggest_3d import COST_LABEL

FIRE = {"fire_center": [0.5, 0.5], "fire_span_ms": [100, 3000], "boxes": []}
CURL = {"clip_index": 3, "effect": "curl", "reason": "Cuộn sang cảnh món ăn tiếp theo."}
LOGO = {"clip_index": 2, "effect": "logo3d", "reason": "Dấu nhà hàng ở cuối cảnh dài."}
SPARKS = {"clip_index": 2, "effect": "sparks2", "reason": "Tia lửa bám theo ngọn lửa."}
SHATTER = {"clip_index": 1, "effect": "shatter", "reason": "Vỡ kính sang cảnh chính."}


@pytest.fixture
def env3d(build_env: ApiEnvBuilder) -> ApiEnv:
    api = build_env(render_threejs=True)
    api.login()
    return api


def use_ai(env: ApiEnv, *answers: Any) -> FakeClaudeClient:
    fake = FakeClaudeClient(*answers)
    env.app.dependency_overrides[get_ai_provider] = lambda: fake
    return fake


def approved_video(env: ApiEnv, *, approved: bool = True, fire: bool = False) -> Draft:
    """A seven-clip script (2, 4, 5, 5, 4, 5, 3 s); clip 2's scene has fire when asked."""
    draft = seed_draft(env, hook="Mâm cơm đầy ắp")
    if fire:
        with env.factory() as session:
            scene = session.get(Scene, uuid.UUID(draft.library.scene_ids[2]))
            assert scene is not None
            scene.regions = FIRE
            session.commit()
    if approved:
        seed_render(env, draft.timeline_id, RenderStatus.APPROVED)
    return draft


def approve_storyboard(env: ApiEnv, draft: Draft, by: str = "Nguoi dung A") -> None:
    """The owner's "OK, chuyển sang biên tập" on the storyboard of the script's idea."""
    with env.factory() as session:
        script = session.get(Script, draft.script_id)
        assert script is not None
        concept = session.get(Concept, script.concept_id)
        assert concept is not None
        concept.data = {
            **(concept.data or {}),
            "storyboard_approved": {"by": by, "at": "2026-12-10"},
        }
        session.commit()


def storyboard_video(
    env: ApiEnv, *proposals: dict[str, Any], render: RenderStatus | None = None
) -> Draft:
    """A video still being edited (storyboard approved, no render approved), asked about."""
    draft = approved_video(env, approved=False)
    approve_storyboard(env, draft)
    if render is not None:
        seed_render(env, draft.timeline_id, render)
    use_ai(env, {"suggestions": list(proposals)})
    assert ask(env, draft).status_code == 200
    return draft


def render_statuses(env: ApiEnv, timeline_id: uuid.UUID) -> list[RenderStatus]:
    with env.factory() as session:
        return list(
            session.scalars(select(RenderJob.status).where(RenderJob.timeline_id == timeline_id))
        )


def asked_video(env: ApiEnv, *proposals: dict[str, Any], fire: bool = False) -> Draft:
    """An approved video the AI was asked about (answering `proposals`)."""
    draft = approved_video(env, fire=fire)
    use_ai(env, {"suggestions": list(proposals)})
    assert ask(env, draft).status_code == 200
    return draft


def base(draft: Draft) -> str:
    return f"/api/timelines/{draft.timeline_id}/ai-suggestions"


def ask(env: ApiEnv, draft: Draft, **query: Any) -> Any:
    return env.client.post(base(draft), headers=env.headers, params=query)


def decide(env: ApiEnv, draft: Draft, index: int, what: str) -> Any:
    return env.client.post(f"{base(draft)}/{index}/{what}", headers=env.headers)


def stored_data(env: ApiEnv, timeline_id: uuid.UUID) -> dict[str, Any]:
    with env.factory() as session:
        row = session.get(Timeline, timeline_id)
        assert row is not None
        return copy.deepcopy(dict(row.data))


def timelines_of(env: ApiEnv, draft: Draft) -> list[Timeline]:
    with env.factory() as session:
        rows = session.scalars(
            select(Timeline)
            .where(Timeline.script_id == draft.script_id)
            .order_by(Timeline.created_at)
        ).all()
        session.expunge_all()
        return list(rows)


def events(env: ApiEnv) -> list[FeedbackEvent]:
    with env.factory() as session:
        rows = session.scalars(
            select(FeedbackEvent)
            .where(FeedbackEvent.kind == "ai_suggestion")
            .order_by(FeedbackEvent.created_at, FeedbackEvent.id)
        ).all()
        session.expunge_all()
        return list(rows)


def event_count(env: ApiEnv) -> int:
    with env.factory() as session:
        return int(session.scalar(select(func.count()).select_from(FeedbackEvent)) or 0)


def clip(data: dict[str, Any], index: int) -> dict[str, Any]:
    out: dict[str, Any] = data["tracks"]["video"][index]
    return out


# ---------------------------------------------------------------------------- asking


def test_asking_stores_the_checked_proposals_with_a_free_label(env3d: ApiEnv) -> None:
    draft = approved_video(env3d)
    before = stored_data(env3d, draft.timeline_id)
    fake = use_ai(env3d, {"suggestions": [CURL, LOGO, SPARKS]})  # no fire: sparks is dropped
    res = ask(env3d, draft)
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["asked"] is True and body["cost_label"] == COST_LABEL == "Miễn phí, chạy tại máy"
    assert body["copy_timeline_id"] is None
    assert [
        (s["index"], s["clip_index"], s["effect"], s["kind"], s["status"])
        for s in body["suggestions"]
    ] == [
        (0, 3, "curl", "transition_3d", "new"),
        (1, 2, "logo3d", "overlay_3d", "new"),
    ]
    assert [s["label"] for s in body["suggestions"]] == ["Cuộn trang", "Logo 3D"]
    assert all(s["cost_label"] == COST_LABEL for s in body["suggestions"])
    assert body["suggestions"][0]["reason"] == CURL["reason"]
    assert len(fake.requests) == 1
    request = fake.requests[0]
    assert request.purpose == "suggest_3d" and request.images == ()
    assert stored_data(env3d, draft.timeline_id) == before  # the video is not touched
    assert len(timelines_of(env3d, draft)) == 1
    assert events(env3d) == []  # asking decides nothing


def test_each_proposal_names_the_scene_of_its_clip(env3d: ApiEnv) -> None:
    """Gợi ý ghép với bảng phân cảnh theo scene_id (không theo số thứ tự cảnh)."""
    draft = asked_video(env3d, CURL)
    listed = env3d.client.get(base(draft)).json()["suggestions"]
    assert listed[0]["clip_index"] == 3
    assert listed[0]["scene_id"] == draft.library.scene_ids[3]


def test_asking_again_gives_the_stored_ones_without_another_call(env3d: ApiEnv) -> None:
    draft = asked_video(env3d, CURL)
    fake = use_ai(env3d)  # a call would fail the test
    res = ask(env3d, draft)
    assert res.status_code == 200 and len(res.json()["suggestions"]) == 1
    assert fake.requests == []
    got = env3d.client.get(base(draft))
    assert got.status_code == 200 and got.json() == res.json()


def test_asking_with_refresh_asks_again_until_something_is_decided(env3d: ApiEnv) -> None:
    draft = asked_video(env3d, CURL)
    fake = use_ai(env3d, {"suggestions": [LOGO]})
    res = ask(env3d, draft, refresh=True)
    assert res.status_code == 200
    assert [s["effect"] for s in res.json()["suggestions"]] == ["logo3d"]
    assert len(fake.requests) == 1
    assert decide(env3d, draft, 0, "reject").status_code == 200
    use_ai(env3d)  # no call allowed any more
    refused = ask(env3d, draft, refresh=True)
    assert refused.status_code == 409 and refused.json()["error"]["code"] == "suggestions_decided"


def test_a_video_with_neither_an_approved_storyboard_nor_an_approved_render_is_not_asked_about(
    env3d: ApiEnv,
) -> None:
    fake = use_ai(env3d)
    draft = approved_video(env3d, approved=False)
    res = ask(env3d, draft)
    assert res.status_code == 409 and res.json()["error"]["code"] == "timeline_not_ready_for_3d"
    for status in (RenderStatus.AWAITING_HUMAN_REVIEW, RenderStatus.REJECTED):
        seed_render(env3d, draft.timeline_id, status)
        assert ask(env3d, draft).status_code == 409
    assert fake.requests == []
    assert env3d.client.get(base(draft)).json()["asked"] is False


def test_an_unknown_video_is_not_found(env3d: ApiEnv) -> None:
    use_ai(env3d)
    res = env3d.client.post(f"/api/timelines/{uuid.uuid4()}/ai-suggestions", headers=env3d.headers)
    assert res.status_code == 404
    assert env3d.client.get(f"/api/timelines/{uuid.uuid4()}/ai-suggestions").status_code == 404


def test_with_3d_switched_off_nothing_is_asked(build_env: ApiEnvBuilder) -> None:
    env = build_env()  # render_threejs is off by default
    env.login()
    fake = use_ai(env)
    draft = approved_video(env)
    res = ask(env, draft)
    assert res.status_code == 409 and res.json()["error"]["code"] == "threejs_off"
    assert fake.requests == []


def test_asking_needs_the_csrf_token(env3d: ApiEnv) -> None:
    draft = approved_video(env3d)
    use_ai(env3d)
    assert env3d.client.post(base(draft)).status_code == 403


def test_sparks_are_offered_only_where_fire_was_found(env3d: ApiEnv) -> None:
    draft = approved_video(env3d, fire=True)
    fake = use_ai(env3d, {"suggestions": [SPARKS, SHATTER]})
    res = ask(env3d, draft)
    assert [s["effect"] for s in res.json()["suggestions"]] == ["sparks2", "shatter"]
    listed = fake.requests[0].prompt
    assert "sparks2" in listed and '"fire": true' in listed


def test_the_ai_failing_stores_nothing_and_says_so_plainly(env3d: ApiEnv) -> None:
    draft = approved_video(env3d)
    cases: list[tuple[Exception, int, str]] = [
        (ProviderUsageLimit("limit reached"), 503, "ai_busy"),
        (ProviderMissing("claude not found"), 503, "ai_missing"),
        (ProviderProcess("crashed"), 502, "ai_failed"),
    ]
    for error, status, code in cases:
        use_ai(env3d, error)
        res = ask(env3d, draft)
        assert res.status_code == status, res.text
        assert res.json()["error"]["code"] == code
        assert "limit reached" not in res.text and "crashed" not in res.text
    assert env3d.client.get(base(draft)).json()["asked"] is False


def test_an_answer_with_nothing_that_fits_is_stored_as_empty(env3d: ApiEnv) -> None:
    draft = approved_video(env3d)
    use_ai(env3d, {"suggestions": []})
    res = ask(env3d, draft)
    assert res.status_code == 200
    assert res.json()["asked"] is True and res.json()["suggestions"] == []
    use_ai(env3d, "not json at all")
    assert ask(env3d, draft, refresh=True).json()["suggestions"] == []


# ---------------------------------------------------------------------------- Dùng


def test_using_a_proposal_writes_it_on_a_copy_and_not_on_the_approved_script(
    env3d: ApiEnv,
) -> None:
    draft = asked_video(env3d, CURL, LOGO)
    approved_before = stored_data(env3d, draft.timeline_id)
    res = decide(env3d, draft, 0, "accept")
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["suggestions"][0]["status"] == "hop" and body["suggestions"][1]["status"] == "new"
    copy_id = uuid.UUID(body["copy_timeline_id"])
    assert copy_id != draft.timeline_id
    assert stored_data(env3d, draft.timeline_id) == approved_before  # the approved one stays
    rows = timelines_of(env3d, draft)
    assert [r.id for r in rows if r.id == copy_id] == [copy_id] and len(rows) == 2
    made = stored_data(env3d, copy_id)
    assert clip(made, 3)["transition_3d"] == "curl"
    assert "transition_3d" not in clip(approved_before, 3)
    expected = copy.deepcopy(approved_before)
    clip(expected, 3)["transition_3d"] = "curl"
    assert made == expected  # nothing else differs, and the fields stay compact
    with env3d.factory() as session:
        row = session.get(Timeline, copy_id)
        assert row is not None and row.script_id == draft.script_id
        report = row.validation_report or {}
        assert report["copied_from_timeline_id"] == str(draft.timeline_id)
        assert "suggestions_3d" not in report
        assert row.validation_status.value == "valid"
    [event] = events(env3d)
    assert (event.source, event.kind, event.verdict, event.status) == (
        "editor",
        "ai_suggestion",
        "hop",
        "applied",
    )
    assert event.timeline_id == draft.timeline_id and event.result_timeline_id == copy_id
    assert event.clip_index == 3 and event.scene_ref == draft.library.scene_ids[3]
    assert event.at_ms == clip(approved_before, 3)["timeline_in_ms"]
    assert event.target_ref == "suggestion3d:0"
    assert event.before == {"used": False, "kind": "transition_3d", "effect": "curl"}
    assert event.after == {"used": True, "kind": "transition_3d", "effect": "curl"}
    assert event.actor_name == "Nguoi dung A"


def test_a_second_use_goes_on_the_same_copy_and_the_same_decision_twice_is_one_event(
    env3d: ApiEnv,
) -> None:
    draft = asked_video(env3d, CURL, LOGO)
    first = decide(env3d, draft, 0, "accept").json()
    again = decide(env3d, draft, 0, "accept")
    assert again.status_code == 200 and again.json() == first
    assert len(events(env3d)) == 1
    second = decide(env3d, draft, 1, "accept").json()
    assert second["copy_timeline_id"] == first["copy_timeline_id"]
    assert len(timelines_of(env3d, draft)) == 2
    made = stored_data(env3d, uuid.UUID(first["copy_timeline_id"]))
    assert clip(made, 3)["transition_3d"] == "curl" and clip(made, 2)["overlay_3d"] == "logo3d"
    assert [e.verdict for e in events(env3d)] == ["hop", "hop"]


def test_a_copy_that_was_rendered_is_left_alone_and_the_next_use_makes_a_new_one(
    env3d: ApiEnv,
) -> None:
    draft = asked_video(env3d, CURL, LOGO)
    first = decide(env3d, draft, 0, "accept").json()["copy_timeline_id"]
    seed_render(env3d, uuid.UUID(first), RenderStatus.AWAITING_HUMAN_REVIEW)
    second = decide(env3d, draft, 1, "accept").json()["copy_timeline_id"]
    assert second != first and len(timelines_of(env3d, draft)) == 3
    assert "overlay_3d" not in clip(stored_data(env3d, uuid.UUID(first)), 2)
    made = stored_data(env3d, uuid.UUID(second))  # the new one carries both
    assert clip(made, 3)["transition_3d"] == "curl" and clip(made, 2)["overlay_3d"] == "logo3d"


def test_the_copy_is_the_latest_draft_of_the_script(env3d: ApiEnv) -> None:
    draft = asked_video(env3d, CURL)
    copy_id = uuid.UUID(decide(env3d, draft, 0, "accept").json()["copy_timeline_id"])
    rows = timelines_of(env3d, draft)
    assert rows[-1].id == copy_id  # the script's latest timeline is what gets rendered next


def test_using_a_proposal_the_video_no_longer_fits_is_refused_and_writes_nothing(
    env3d: ApiEnv,
) -> None:
    draft = asked_video(env3d, SPARKS, fire=True)
    with env3d.factory() as session:  # the fire is taken out of the library afterwards
        scene = session.get(Scene, uuid.UUID(draft.library.scene_ids[2]))
        assert scene is not None
        scene.regions = None
        session.commit()
    known = event_count(env3d)
    res = decide(env3d, draft, 0, "accept")
    assert res.status_code == 409 and res.json()["error"]["code"] == "suggestion_not_possible"
    assert event_count(env3d) == known and len(timelines_of(env3d, draft)) == 1
    assert env3d.client.get(base(draft)).json()["suggestions"][0]["status"] == "new"


def test_the_third_strong_transition_is_dropped_when_asking(env3d: ApiEnv) -> None:
    third = {"clip_index": 4, "effect": "particles", "reason": "Hạt bay sang cảnh cuối."}
    draft = asked_video(env3d, SHATTER, CURL, third)  # a video keeps two strong transitions
    listed = env3d.client.get(base(draft)).json()["suggestions"]
    assert [s["effect"] for s in listed] == ["shatter", "curl"]
    assert decide(env3d, draft, 0, "accept").status_code == 200
    assert decide(env3d, draft, 1, "accept").status_code == 200


# ---------------------------------------------------------------------------- Bỏ qua


def test_skipping_only_keeps_the_decision(env3d: ApiEnv) -> None:
    draft = asked_video(env3d, CURL)
    before = stored_data(env3d, draft.timeline_id)
    res = decide(env3d, draft, 0, "reject")
    assert res.status_code == 200
    assert res.json()["suggestions"][0]["status"] == "bo" and res.json()["copy_timeline_id"] is None
    assert len(timelines_of(env3d, draft)) == 1
    assert stored_data(env3d, draft.timeline_id) == before
    [event] = events(env3d)
    assert event.verdict == "bo" and event.result_timeline_id is None
    assert event.before == {"used": False, "kind": "transition_3d", "effect": "curl"}
    assert event.after == {"used": False, "kind": "transition_3d", "effect": "curl"}
    assert decide(env3d, draft, 0, "reject").status_code == 200
    assert len(events(env3d)) == 1  # the same decision again writes no second event


def test_skipping_after_using_takes_the_effect_off_the_copy_again(env3d: ApiEnv) -> None:
    draft = asked_video(env3d, CURL, LOGO)
    copy_id = uuid.UUID(decide(env3d, draft, 0, "accept").json()["copy_timeline_id"])
    decide(env3d, draft, 1, "accept")
    res = decide(env3d, draft, 0, "reject")
    assert res.status_code == 200 and res.json()["copy_timeline_id"] == str(copy_id)
    made = stored_data(env3d, copy_id)
    assert "transition_3d" not in clip(made, 3) and clip(made, 2)["overlay_3d"] == "logo3d"
    assert [e.verdict for e in events(env3d)] == ["hop", "hop", "bo"]


def test_changing_ones_mind_after_skipping_uses_it(env3d: ApiEnv) -> None:
    draft = asked_video(env3d, CURL)
    decide(env3d, draft, 0, "reject")
    res = decide(env3d, draft, 0, "accept")
    assert res.status_code == 200 and res.json()["suggestions"][0]["status"] == "hop"
    assert [e.verdict for e in events(env3d)] == ["bo", "hop"]


# ---------------------------------------------------------------------------- refused


@pytest.mark.parametrize("what", ["accept", "reject"])
def test_a_decision_that_is_refused_leaves_no_event_and_no_copy(env3d: ApiEnv, what: str) -> None:
    draft = asked_video(env3d, CURL)
    known = event_count(env3d)
    assert decide(env3d, draft, 5, what).status_code == 404
    assert env3d.client.post(f"{base(draft)}/-1/{what}", headers=env3d.headers).status_code == 404
    assert env3d.client.post(f"{base(draft)}/0/{what}").status_code == 403  # no CSRF token
    assert env3d.client.post(f"{base(draft)}/x/{what}", headers=env3d.headers).status_code == 422
    unknown = f"/api/timelines/{uuid.uuid4()}/ai-suggestions/0/{what}"
    assert env3d.client.post(unknown, headers=env3d.headers).status_code == 404
    assert event_count(env3d) == known and len(timelines_of(env3d, draft)) == 1


@pytest.mark.parametrize("what", ["accept", "reject"])
def test_deciding_before_anything_was_asked_or_on_an_unapproved_video_is_refused(
    env3d: ApiEnv, what: str
) -> None:
    draft = approved_video(env3d)
    res = decide(env3d, draft, 0, what)
    assert res.status_code == 404  # nothing was proposed
    other = approved_video(env3d, approved=False)
    res = decide(env3d, other, 0, what)
    assert res.status_code == 409 and res.json()["error"]["code"] == "timeline_not_ready_for_3d"
    assert events(env3d) == []


def test_the_routes_are_in_the_contract() -> None:
    from vian_studio.api.openapi import build_openapi

    paths = build_openapi()["paths"]
    prefix = "/api/timelines/{timeline_id}/ai-suggestions"
    assert set(paths[prefix]) == {"get", "post"}
    assert set(paths[prefix + "/{index}/accept"]) == {"post"}
    assert set(paths[prefix + "/{index}/reject"]) == {"post"}


# ------------------------------------------------------------------ (a) storyboard approved


def test_a_video_whose_storyboard_the_owner_approved_is_asked_about_before_any_render(
    env3d: ApiEnv,
) -> None:
    draft = approved_video(env3d, approved=False)
    approve_storyboard(env3d, draft)
    before = stored_data(env3d, draft.timeline_id)
    use_ai(env3d, {"suggestions": [CURL, LOGO]})
    res = ask(env3d, draft)
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["mode"] == "in_place" and body["copy_timeline_id"] is None
    assert [s["effect"] for s in body["suggestions"]] == ["curl", "logo3d"]
    assert body["cost_label"] == COST_LABEL
    assert stored_data(env3d, draft.timeline_id) == before  # asking changes nothing
    assert env3d.client.get(base(draft)).json()["mode"] == "in_place"


def test_the_mode_follows_the_approved_render_when_both_hold(env3d: ApiEnv) -> None:
    draft = asked_video(env3d, CURL)
    approve_storyboard(env3d, draft)  # the render was approved too: the approved one is not edited
    assert env3d.client.get(base(draft)).json()["mode"] == "copy"
    res = decide(env3d, draft, 0, "accept")
    assert res.json()["mode"] == "copy" and res.json()["copy_timeline_id"] is not None


def test_a_storyboard_that_is_only_asked_for_changes_is_not_enough(env3d: ApiEnv) -> None:
    draft = approved_video(env3d, approved=False)
    with env3d.factory() as session:  # a board was made and reviewed but not approved
        script = session.get(Script, draft.script_id)
        assert script is not None
        concept = session.get(Concept, script.concept_id)
        assert concept is not None
        concept.data = {"storyboard": {"shots": []}, "storyboard_review": {"shots": []}}
        session.commit()
    use_ai(env3d)
    assert ask(env3d, draft).status_code == 409


def test_using_a_proposal_before_approval_writes_on_the_video_itself(env3d: ApiEnv) -> None:
    draft = storyboard_video(env3d, CURL, LOGO)
    before = stored_data(env3d, draft.timeline_id)
    res = decide(env3d, draft, 0, "accept")
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["mode"] == "in_place" and body["copy_timeline_id"] is None
    assert body["suggestions"][0]["status"] == "hop" and body["invalidated_renders"] == []
    assert len(timelines_of(env3d, draft)) == 1  # no copy: the video is still editable
    expected = copy.deepcopy(before)
    clip(expected, 3)["transition_3d"] = "curl"
    assert stored_data(env3d, draft.timeline_id) == expected
    with env3d.factory() as session:
        row = session.get(Timeline, draft.timeline_id)
        assert row is not None and "timeline_edited_at" in (row.validation_report or {})
    [event] = events(env3d)
    assert (event.verdict, event.kind, event.source, event.target_ref) == (
        "hop",
        "ai_suggestion",
        "editor",
        "suggestion3d:0",
    )
    assert event.timeline_id == draft.timeline_id and event.result_timeline_id is None
    assert event.clip_index == 3 and event.scene_ref == draft.library.scene_ids[3]
    again = decide(env3d, draft, 0, "accept")  # the same decision twice: one event
    assert again.status_code == 200 and len(events(env3d)) == 1
    assert decide(env3d, draft, 1, "accept").status_code == 200
    made = stored_data(env3d, draft.timeline_id)
    assert clip(made, 3)["transition_3d"] == "curl" and clip(made, 2)["overlay_3d"] == "logo3d"


def test_using_a_proposal_in_place_puts_the_renders_of_the_old_version_back(
    env3d: ApiEnv,
) -> None:
    draft = storyboard_video(env3d, CURL, render=RenderStatus.AWAITING_HUMAN_REVIEW)
    with env3d.factory() as session:
        row = session.get(Timeline, draft.timeline_id)
        assert row is not None
        row.validation_report = {**(row.validation_report or {}), "render_validation": {"ok": 1}}
        session.commit()
    res = decide(env3d, draft, 0, "accept")
    assert res.status_code == 200, res.text
    assert len(res.json()["invalidated_renders"]) == 1
    assert render_statuses(env3d, draft.timeline_id) == [RenderStatus.REVISION_REQUESTED]
    with env3d.factory() as session:
        row = session.get(Timeline, draft.timeline_id)
        assert row is not None and "render_validation" not in (row.validation_report or {})


def test_skipping_after_using_in_place_takes_the_effect_off_the_video(env3d: ApiEnv) -> None:
    draft = storyboard_video(env3d, CURL, LOGO)
    before = stored_data(env3d, draft.timeline_id)
    decide(env3d, draft, 0, "accept")
    decide(env3d, draft, 1, "accept")
    res = decide(env3d, draft, 0, "reject")
    assert res.status_code == 200 and res.json()["suggestions"][0]["status"] == "bo"
    made = stored_data(env3d, draft.timeline_id)
    assert "transition_3d" not in clip(made, 3) and clip(made, 2)["overlay_3d"] == "logo3d"
    expected = copy.deepcopy(before)
    clip(expected, 2)["overlay_3d"] = "logo3d"
    assert made == expected
    assert [e.verdict for e in events(env3d)] == ["hop", "hop", "bo"]


def test_skipping_in_place_only_keeps_the_decision_and_leaves_the_renders(env3d: ApiEnv) -> None:
    draft = storyboard_video(env3d, CURL, render=RenderStatus.AWAITING_HUMAN_REVIEW)
    before = stored_data(env3d, draft.timeline_id)
    res = decide(env3d, draft, 0, "reject")
    assert res.status_code == 200 and res.json()["invalidated_renders"] == []
    assert stored_data(env3d, draft.timeline_id) == before
    assert render_statuses(env3d, draft.timeline_id) == [RenderStatus.AWAITING_HUMAN_REVIEW]
    assert [e.verdict for e in events(env3d)] == ["bo"]


def test_using_in_place_is_checked_again_and_refused_when_it_no_longer_fits(
    env3d: ApiEnv,
) -> None:
    draft = approved_video(env3d, approved=False, fire=True)
    approve_storyboard(env3d, draft)
    use_ai(env3d, {"suggestions": [SPARKS]})
    assert ask(env3d, draft).status_code == 200
    with env3d.factory() as session:
        scene = session.get(Scene, uuid.UUID(draft.library.scene_ids[2]))
        assert scene is not None
        scene.regions = None
        session.commit()
    before = stored_data(env3d, draft.timeline_id)
    res = decide(env3d, draft, 0, "accept")
    assert res.status_code == 409 and res.json()["error"]["code"] == "suggestion_not_possible"
    assert stored_data(env3d, draft.timeline_id) == before and events(env3d) == []


def test_a_copy_of_an_approved_video_is_itself_asked_about_in_place(env3d: ApiEnv) -> None:
    draft = asked_video(env3d, CURL)
    copy_id = uuid.UUID(decide(env3d, draft, 0, "accept").json()["copy_timeline_id"])
    approve_storyboard(env3d, draft)  # its idea's storyboard is approved: the copy is editable
    again = Draft(copy_id, draft.script_id, draft.library, draft.draft)
    use_ai(env3d, {"suggestions": [LOGO]})
    res = ask(env3d, again)
    assert res.status_code == 200 and res.json()["mode"] == "in_place"
    assert decide(env3d, again, 0, "accept").status_code == 200
    made = stored_data(env3d, copy_id)
    assert clip(made, 3)["transition_3d"] == "curl" and clip(made, 2)["overlay_3d"] == "logo3d"


# ------------------------------------------------------------------ the gate: four cases


def approve_script(env: ApiEnv, draft: Draft) -> Any:
    return env.client.post(
        f"/api/timelines/{draft.timeline_id}/script-approved", headers=env.headers
    )


def test_the_gate_opens_for_a_storyboard_a_script_or_a_render_and_not_for_nothing(
    env3d: ApiEnv,
) -> None:
    cases: dict[str, Any] = {
        "storyboard": lambda d: approve_storyboard(env3d, d),
        "script": lambda d: approve_script(env3d, d),
        "render": lambda d: seed_render(env3d, d.timeline_id, RenderStatus.APPROVED),
        "nothing": lambda d: None,
    }
    expected = {"storyboard": "in_place", "script": "in_place", "render": "copy", "nothing": None}
    for name, open_gate in cases.items():
        draft = approved_video(env3d, approved=False)
        open_gate(draft)
        use_ai(env3d, {"suggestions": [CURL]})
        res = ask(env3d, draft)
        if expected[name] is None:
            assert res.status_code == 409, name
            assert res.json()["error"]["code"] == "timeline_not_ready_for_3d"
        else:
            assert res.status_code == 200, (name, res.text)
            assert res.json()["mode"] == expected[name], name
            assert decide(env3d, draft, 0, "accept").status_code == 200, name


def test_the_switch_must_be_on_whatever_was_approved(build_env: ApiEnvBuilder) -> None:
    env = build_env()  # render_threejs off
    env.login()
    draft = approved_video(env, approved=False)
    approve_storyboard(env, draft)
    assert approve_script(env, draft).status_code == 200
    seed_render(env, draft.timeline_id, RenderStatus.APPROVED)
    use_ai(env)
    res = ask(env, draft)
    assert res.status_code == 409 and res.json()["error"]["code"] == "threejs_off"


def test_viet_luon_does_not_open_the_gate(env3d: ApiEnv) -> None:
    draft = approved_video(env3d, approved=False)
    approve_storyboard(env3d, draft, by=AUTO_APPROVER)  # what "Viết luôn" used to write
    use_ai(env3d)
    res = ask(env3d, draft)
    assert res.status_code == 409 and res.json()["error"]["code"] == "timeline_not_ready_for_3d"
    got = env3d.client.get(base(draft)).json()
    assert got["storyboard_approved"] is False and got["mode"] is None


# ------------------------------------------------------------------ approving the script


def test_approving_the_script_is_marked_on_the_timeline_with_one_event(env3d: ApiEnv) -> None:
    draft = approved_video(env3d, approved=False)
    before = stored_data(env3d, draft.timeline_id)
    assert env3d.client.get(base(draft)).json()["script_approved"] is False
    res = approve_script(env3d, draft)
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["script_approved"] is True and body["mode"] == "in_place"
    assert body["storyboard_approved"] is False
    assert stored_data(env3d, draft.timeline_id) == before  # the script itself is not changed
    with env3d.factory() as session:
        row = session.get(Timeline, draft.timeline_id)
        assert row is not None
        mark = (row.validation_report or {})["script_approved"]
        assert mark["by"] == "Nguoi dung A" and mark["at"]
    [event] = events(env3d)
    assert (event.kind, event.source, event.verdict, event.status) == (
        "ai_suggestion",
        "editor",
        "approve",
        "applied",
    )
    assert event.timeline_id == draft.timeline_id and event.target_ref == "script_approved"
    assert event.before == {"script_approved": False} and event.after == {"script_approved": True}
    again = approve_script(env3d, draft)  # idempotent
    assert again.status_code == 200 and again.json() == body
    assert len(events(env3d)) == 1
    assert env3d.client.get(base(draft)).json()["script_approved"] is True


def test_approving_a_script_that_is_not_valid_unknown_or_without_a_token_is_refused(
    env3d: ApiEnv,
) -> None:
    held = seed_draft(env3d, hook="Mâm cơm đầy ắp", status=TimelineValidationStatus.HUMAN_REVIEW)
    res = approve_script(env3d, held)
    assert res.status_code == 409 and res.json()["error"]["code"] == "script_not_ready"
    ok = approved_video(env3d, approved=False)
    assert env3d.client.post(f"/api/timelines/{ok.timeline_id}/script-approved").status_code == 403
    unknown = f"/api/timelines/{uuid.uuid4()}/script-approved"
    assert env3d.client.post(unknown, headers=env3d.headers).status_code == 404
    assert events(env3d) == []


def test_after_approving_the_script_3d_can_be_asked_and_used_in_place(env3d: ApiEnv) -> None:
    draft = approved_video(env3d, approved=False)
    assert approve_script(env3d, draft).status_code == 200
    use_ai(env3d, {"suggestions": [CURL]})
    assert ask(env3d, draft).status_code == 200
    res = decide(env3d, draft, 0, "accept")
    assert res.status_code == 200 and res.json()["copy_timeline_id"] is None
    assert clip(stored_data(env3d, draft.timeline_id), 3)["transition_3d"] == "curl"
    assert [e.verdict for e in events(env3d)] == ["approve", "hop"]


# ---------------------------------------------------------------------------- K2fix-2e round 2
SWIRL = {"clip_index": 1, "effect": "swirl", "reason": "Xoáy sang cảnh món chính."}


def set_ocr(env: ApiEnv, draft: Draft, index: int, text: str) -> None:
    with env.factory() as session:
        scene = session.get(Scene, uuid.UUID(draft.library.scene_ids[index]))
        assert scene is not None
        scene.ocr = [{"text": text, "keyframe": "scenes/none/keyframe_01.webp", "box": None}]
        session.commit()


def test_swirl_is_blocked_only_by_the_text_the_render_would_smear(env3d: ApiEnv) -> None:
    """The render's own predicate (`heavy_text`), not any text at all: one short word of burned-in
    text keeps the swirl, a line of three words takes it away."""
    light = approved_video(env3d)
    set_ocr(env3d, light, 2, "Vị An")
    use_ai(env3d, {"suggestions": [SWIRL]})
    assert [s["effect"] for s in ask(env3d, light).json()["suggestions"]] == ["swirl"]
    heavy = approved_video(env3d)
    set_ocr(env3d, heavy, 2, "Chả cá lăng nướng")
    use_ai(env3d, {"suggestions": [SWIRL]})
    assert ask(env3d, heavy).json()["suggestions"] == []


def test_using_a_proposal_after_3d_was_switched_off_is_refused_in_plain_words(
    env3d: ApiEnv,
) -> None:
    draft = asked_video(env3d, CURL)
    off = env3d.settings.model_copy(update={"render_threejs": False})
    env3d.app.dependency_overrides[get_settings] = lambda: off
    known = event_count(env3d)
    res = decide(env3d, draft, 0, "accept")
    error = res.json()["error"]
    assert res.status_code == 409 and error["code"] == "threejs_off"
    assert "Hiệu ứng 3D" in error["message"] and "Cài đặt" in error["message"]
    assert event_count(env3d) == known and len(timelines_of(env3d, draft)) == 1
    env3d.app.dependency_overrides.pop(get_settings)
    assert decide(env3d, draft, 0, "accept").status_code == 200  # back on: it is used


def test_using_a_3d_transition_moves_the_text_that_would_come_up_inside_it(
    env3d: ApiEnv,
) -> None:
    """K2fix-textedge: curl into clip 4 (starting at 16 s) overlaps 1533 ms; a text of that clip
    starting at 16 s comes up after the curl instead (a person's own text stays)."""
    draft = storyboard_video(env3d, CURL)
    with env3d.factory() as session:
        row = session.get(Timeline, draft.timeline_id)
        assert row is not None
        data = copy.deepcopy(dict(row.data))
        data["tracks"]["text"] = [
            {"text": "Món này ăn là mê", "start_ms": 16_000, "end_ms": 19_000, "style": "body"},
            {
                "text": "Của tôi tự đặt",
                "start_ms": 16_000,
                "end_ms": 19_000,
                "style": "body",
                "position": "top",
                "origin": "user",
            },
        ]
        row.data = data
        session.commit()
    res = decide(env3d, draft, 0, "accept")
    assert res.status_code == 200, res.text
    made = stored_data(env3d, draft.timeline_id)
    ai, mine = made["tracks"]["text"]
    assert ai["start_ms"] >= 16_000 + 1533 + 100
    assert ai["end_ms"] - ai["start_ms"] >= 1500  # five words: the reading time it keeps
    assert (mine["start_ms"], mine["end_ms"]) == (16_000, 19_000)


TEXTS_AT_THE_CURL = [
    {"text": "Món này ăn là mê", "start_ms": 16_000, "end_ms": 19_000, "style": "body"},
    {
        "text": "Của tôi tự đặt",
        "start_ms": 16_000,
        "end_ms": 19_000,
        "style": "body",
        "position": "top",
        "origin": "user",
    },
]


def put_texts(env: ApiEnv, timeline_id: uuid.UUID) -> None:
    with env.factory() as session:
        row = session.get(Timeline, timeline_id)
        assert row is not None
        data = copy.deepcopy(dict(row.data))
        data["tracks"]["text"] = copy.deepcopy(TEXTS_AT_THE_CURL)
        row.data = data
        session.commit()


def house_fixes_of(env: ApiEnv, timeline_id: uuid.UUID) -> list[str]:
    with env.factory() as session:
        row = session.get(Timeline, timeline_id)
        assert row is not None
        return list((row.validation_report or {}).get("house_fixes") or [])


def audited_timing(env: ApiEnv, timeline_id: uuid.UUID) -> list[str]:
    with env.factory() as session:
        rows = session.scalars(
            select(AuditEvent).where(
                AuditEvent.action == "timeline.ai_suggestion.accept",
                AuditEvent.subject_id == str(timeline_id),
            )
        ).all()
        return [code for row in rows for code in row.details.get("text_timing_fixes", [])]


WANTED_FIXES = [
    "text_after_transition:overlay_0",
    "text_after_transition_kept:overlay_1",
    "text_overlap_moved:overlay_0",
]


def test_using_in_place_records_the_text_fixes_and_warns_about_a_users_text(
    env3d: ApiEnv,
) -> None:
    draft = storyboard_video(env3d, CURL)
    put_texts(env3d, draft.timeline_id)
    assert decide(env3d, draft, 0, "accept").status_code == 200
    assert house_fixes_of(env3d, draft.timeline_id) == WANTED_FIXES
    assert audited_timing(env3d, draft.timeline_id) == WANTED_FIXES


def test_using_on_a_copy_records_the_text_fixes_on_the_copy(env3d: ApiEnv) -> None:
    draft = asked_video(env3d, CURL)
    put_texts(env3d, draft.timeline_id)
    assert decide(env3d, draft, 0, "accept").status_code == 200
    source, made = timelines_of(env3d, draft)
    assert (made.validation_report or {}).get("house_fixes") == WANTED_FIXES
    assert audited_timing(env3d, draft.timeline_id) == WANTED_FIXES
    assert not (source.validation_report or {}).get("house_fixes")
