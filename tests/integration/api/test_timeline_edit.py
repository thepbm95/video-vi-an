"""PATCH /timelines/{id}/edit (phase B, task E1): per-clip transitions and effects, scenes from the
library, removal, reordering, text overlays; the server normalises (house rules) and records one
feedback event per operation in the same transaction."""

import copy
import re
import uuid
from typing import Any

import pytest
from sqlalchemy import select
from tests.helpers.brand import seed_snapshot
from tests.helpers.render_seed import Library, seed_library
from tests.integration.api.conftest import ApiEnv
from tests.integration.api.seeds import Draft, seed_draft, seed_render

from vian_studio.domain.enums import RenderStatus
from vian_studio.models import FeedbackEvent, RenderJob, Scene, Script, SourceVideo, Timeline
from vian_studio.planning.claim_review import claim_digest
from vian_studio.planning.effects import SOFT_TRANSITIONS
from vian_studio.planning.formats import FORMATS, Transition
from vian_studio.planning.timeline_edit import TRANSITION_LABELS, fix_message
from vian_studio.rendering.filtergraph import xfade_cap_ms
from vian_studio.rendering.threejs.feasibility import planned_overlap_ms

# The words the web hides from staff (apps/web/src/lib/labels.ts BANNED_WORDS), the ones a server
# message could carry.
BANNED = [
    r"\bconcepts?\b", r"\bclaims?\b", r"\bjobs?\b", r"\bQC\b", r"\bverdicts?\b", r"\bevidence\b",
    r"\btimelines?\b", r"\bstoryboards?\b", r"\bjson\b", r"\bsemantic\b",
]  # fmt: skip
DISH = "Phở bò"


def clean(text: str) -> None:
    for pattern in BANNED:
        assert not re.search(pattern, text, re.IGNORECASE), f"{pattern!r} in {text!r}"


def _seed(env: ApiEnv, **kwargs: Any) -> Draft:
    # A short hook: its 2 s are enough to read it, so the house rules have nothing to lengthen.
    # The clips start 100 ms inside their scenes, as a draft planned by the cut fixes does.
    return seed_draft(env, hook="Mâm cơm đầy ắp", inside_guard=True, **kwargs)


def _edit(env: ApiEnv, draft: Draft, ops: list[dict[str, Any]], **extra: Any) -> Any:
    return env.client.patch(
        f"/api/timelines/{draft.timeline_id}/edit",
        headers=env.headers,
        json={"ops": ops, **extra},
    )


def _stored(env: ApiEnv, draft: Draft) -> dict[str, Any]:
    with env.factory() as session:
        row = session.get(Timeline, draft.timeline_id)
        assert row is not None
        data: dict[str, Any] = row.data
        return data


def _report(env: ApiEnv, draft: Draft) -> dict[str, Any]:
    with env.factory() as session:
        row = session.get(Timeline, draft.timeline_id)
        assert row is not None
        return dict(row.validation_report or {})


def _events(env: ApiEnv, draft: Draft) -> list[FeedbackEvent]:
    with env.factory() as session:
        rows = session.scalars(
            select(FeedbackEvent)
            .where(FeedbackEvent.timeline_id == draft.timeline_id)
            .order_by(FeedbackEvent.created_at, FeedbackEvent.id)
        ).all()
        session.expunge_all()
        return list(rows)


def _extra_library(env: ApiEnv, scenes: int = 2, **kwargs: Any) -> Library:
    files = []
    for index in range(2):
        path = env.settings.data_root / "raw" / uuid.uuid4().hex[:8] / f"extra{index}.mp4"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"x")
        files.append(path)
    return seed_library(env.settings, env.factory, scenes=scenes, source_files=files, **kwargs)


def _set_transcript(env: ApiEnv, scene_id: str, text: str) -> None:
    with env.factory() as session:
        scene = session.get(Scene, uuid.UUID(scene_id))
        assert scene is not None
        scene.transcript = text
        session.commit()


def _scene_ids(data: dict[str, Any]) -> list[str]:
    return [clip["scene_id"] for clip in data["tracks"]["video"]]


# ------------------------------------------------------------------ transitions


def test_set_transition_saves_and_records_one_event(env: ApiEnv) -> None:
    draft = _seed(env)
    res = _edit(env, draft, [{"op": "set_transition", "clip_index": 1, "transition": "dissolve"}])
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["timeline"]["data"]["tracks"]["video"][1]["transition_out"] == "dissolve"
    assert body["fixes"] == []
    assert _stored(env, draft)["tracks"]["video"][1]["transition_out"] == "dissolve"
    events = _events(env, draft)
    assert len(events) == 1
    event = events[0]
    assert (event.source, event.kind, event.status) == ("editor", "transition_change", "applied")
    assert event.clip_index == 1
    assert event.scene_ref == draft.library.scene_ids[1]
    assert event.target_ref == "transition:1"
    assert event.before == {"transition_out": "cut"}
    assert event.after == {"transition_out": "dissolve"}
    assert event.concept_id is not None


def test_third_strong_transition_is_lowered_and_reported(env: ApiEnv) -> None:
    draft = _seed(env)
    ops = [
        {"op": "set_transition", "clip_index": 0, "transition": "wipe_left"},
        {"op": "set_transition", "clip_index": 1, "transition": "slide"},
        {"op": "set_transition", "clip_index": 2, "transition": "whip"},
    ]
    res = _edit(env, draft, ops)
    assert res.status_code == 200, res.text
    body = res.json()
    clips = body["timeline"]["data"]["tracks"]["video"]
    assert [c["transition_out"] for c in clips[:3]] == ["wipe_left", "slide", "dissolve"]
    assert [f["code"] for f in body["fixes"]] == ["strong_transition_softened"]
    fix = body["fixes"][0]
    assert fix["clip_index"] == 2
    assert "tối đa 2" in fix["message"]
    clean(fix["message"])
    assert _stored(env, draft)["tracks"]["video"][2]["transition_out"] == "dissolve"
    events = _events(env, draft)
    assert [e.kind for e in events] == ["transition_change"] * 3  # one event per operation
    assert [e.after["transition_out"] for e in events if e.after] == ["wipe_left", "slide", "whip"]
    assert events[-1].after is not None
    assert events[-1].after["server_fixes"] == ["strong_transition_softened:clip_2"]


def _strong_at(env: ApiEnv, draft: Draft, *picks: tuple[int, str]) -> None:
    for index, name in picks:
        res = _edit(env, draft, [{"op": "set_transition", "clip_index": index, "transition": name}])
        assert res.status_code == 200 and res.json()["fixes"] == [], res.text


def _transitions(env: ApiEnv, draft: Draft) -> list[str]:
    return [clip["transition_out"] for clip in _stored(env, draft)["tracks"]["video"]]


def test_the_transition_just_set_is_kept_and_the_farthest_other_one_is_lowered(
    env: ApiEnv,
) -> None:
    draft = _seed(env)
    _strong_at(env, draft, (0, "wipe_left"), (1, "slide"))
    res = _edit(env, draft, [{"op": "set_transition", "clip_index": 3, "transition": "whip"}])
    assert res.status_code == 200, res.text
    body = res.json()
    assert _transitions(env, draft)[:4] == ["dissolve", "slide", "cut", "whip"]
    [fix] = body["fixes"]
    assert (fix["code"], fix["clip_index"]) == ("strong_transition_softened", 0)
    # it says which one was lowered and which one the person's own choice stayed
    assert "cảnh 1" in fix["message"] and "cảnh 4" in fix["message"]
    assert "vừa chọn" in fix["message"] and "tối đa 2" in fix["message"]
    clean(fix["message"])
    event = _events(env, draft)[-1]
    assert event.kind == "transition_change" and event.status == "applied"
    assert event.before == {
        "transition_out": "cut",
        "softened": [
            {
                "clip_index": 0,
                "scene_ref": draft.library.scene_ids[0],
                "transition_out": "wipe_left",
            }
        ],
    }
    assert event.after is not None
    assert event.after["transition_out"] == "whip"
    assert event.after["server_fixes"] == ["strong_transition_softened:clip_0"]


def test_replacing_a_strong_transition_by_another_strong_one_lowers_nothing(env: ApiEnv) -> None:
    draft = _seed(env)
    _strong_at(env, draft, (0, "wipe_left"), (1, "slide"))
    res = _edit(env, draft, [{"op": "set_transition", "clip_index": 1, "transition": "whip"}])
    assert res.status_code == 200 and res.json()["fixes"] == []
    assert _transitions(env, draft)[:2] == ["wipe_left", "whip"]


def test_the_kept_transition_follows_its_scene_when_scenes_move_in_the_same_request(
    env: ApiEnv,
) -> None:
    draft = _seed(env)
    _strong_at(env, draft, (0, "wipe_left"), (1, "slide"))
    ops = [
        {"op": "set_transition", "clip_index": 4, "transition": "whip"},
        {"op": "move_scene", "from_index": 4, "to_index": 2},
    ]
    res = _edit(env, draft, ops)
    assert res.status_code == 200, res.text
    clips = _stored(env, draft)["tracks"]["video"]
    assert clips[2]["scene_id"] == draft.library.scene_ids[4]
    assert clips[2]["transition_out"] == "whip"
    assert [clips[0]["transition_out"], clips[1]["transition_out"]] == ["dissolve", "slide"]


def test_three_strong_in_one_request_keep_the_first_two_in_time(env: ApiEnv) -> None:
    draft = _seed(env)
    _strong_at(env, draft, (0, "wipe_left"), (1, "slide"))
    ops = [
        {"op": "set_transition", "clip_index": 2, "transition": "whip"},
        {"op": "set_transition", "clip_index": 3, "transition": "slide_right"},
    ]
    res = _edit(env, draft, ops)
    assert res.status_code == 200, res.text
    assert _transitions(env, draft)[:4] == ["dissolve", "dissolve", "whip", "slide_right"]


# ------------------------------------------------------------------ undo (revert_event)


def _revert(env: ApiEnv, draft: Draft, event: FeedbackEvent, **extra: Any) -> Any:
    return _edit(env, draft, [{"op": "revert_event", "event_id": str(event.id)}], **extra)


def test_revert_event_applies_the_before_of_a_transition_change(env: ApiEnv) -> None:
    draft = _seed(env)
    assert (
        _edit(
            env, draft, [{"op": "set_transition", "clip_index": 1, "transition": "dissolve"}]
        ).status_code
        == 200
    )
    [original] = _events(env, draft)
    res = _revert(env, draft, original, reason_text="Làm lại cho gọn")
    assert res.status_code == 200, res.text
    assert res.json()["events"] == 1
    assert res.json()["timeline"]["data"]["tracks"]["video"][1]["transition_out"] == "cut"
    assert _transitions(env, draft)[1] == "cut"
    first, undo = _events(env, draft)
    assert first.id == original.id and first.status == "discarded"  # no longer in force
    assert (undo.source, undo.kind, undo.status) == ("editor", "undo", "applied")
    assert undo.clip_index == 1 and undo.scene_ref == draft.library.scene_ids[1]
    assert undo.target_ref == "transition:1"
    assert undo.before == {"transition_out": "dissolve"}
    assert undo.after == {"transition_out": "cut", "reverted_event_id": str(original.id)}
    assert undo.reason_text == "Làm lại cho gọn"


def test_revert_event_also_restores_the_transition_the_server_lowered(env: ApiEnv) -> None:
    draft = _seed(env)
    _strong_at(env, draft, (0, "wipe_left"), (1, "slide"))
    assert (
        _edit(
            env, draft, [{"op": "set_transition", "clip_index": 3, "transition": "whip"}]
        ).status_code
        == 200
    )
    assert _transitions(env, draft)[:4] == ["dissolve", "slide", "cut", "whip"]
    original = _events(env, draft)[-1]
    res = _revert(env, draft, original)
    assert res.status_code == 200, res.text
    assert _transitions(env, draft)[:4] == ["wipe_left", "slide", "cut", "cut"]
    assert res.json()["fixes"] == []
    undo = _events(env, draft)[-1]
    assert undo.kind == "undo" and undo.after is not None
    assert undo.after["softened"] == [
        {"clip_index": 0, "scene_ref": draft.library.scene_ids[0], "transition_out": "wipe_left"}
    ]


def test_revert_event_of_an_effect_change(env: ApiEnv) -> None:
    draft = _seed(env)
    assert (
        _edit(
            env,
            draft,
            [{"op": "set_effects", "clip_index": 2, "motion": "zoom_in", "look": "warm"}],
        ).status_code
        == 200
    )
    [original] = _events(env, draft)
    res = _revert(env, draft, original)
    assert res.status_code == 200, res.text
    clip = _stored(env, draft)["tracks"]["video"][2]
    assert "motion" not in clip and "look" not in clip  # defaults stay out of the stored JSON
    undo = _events(env, draft)[-1]
    assert undo.kind == "undo" and undo.target_ref == "clip:2"
    assert undo.before == {"motion": "zoom_in", "look": "warm"}
    assert undo.after == {
        "motion": "none",
        "look": "none",
        "reverted_event_id": str(original.id),
    }


def test_revert_event_is_refused_when_it_cannot_be_applied(env: ApiEnv) -> None:
    draft = _seed(env)
    other = _seed(env)
    assert (
        _edit(
            env, draft, [{"op": "set_transition", "clip_index": 1, "transition": "dissolve"}]
        ).status_code
        == 200
    )
    [original] = _events(env, draft)
    # an event of another script, or one that does not exist: not found
    assert _revert(env, other, original).status_code == 404
    unknown = _edit(env, draft, [{"op": "revert_event", "event_id": str(uuid.uuid4())}])
    assert unknown.status_code == 404
    # once is enough
    assert _revert(env, draft, original).status_code == 200
    again = _revert(env, draft, original)
    assert again.status_code == 409
    assert again.json()["error"]["code"] == "already_undone"
    clean(again.json()["error"]["message"])
    # an undo cannot itself be undone, and other kinds of change are not supported yet
    undo = _events(env, draft)[-1]
    assert undo.kind == "undo"
    refused = _revert(env, draft, undo)
    assert refused.status_code == 422
    assert refused.json()["error"]["code"] == "undo_not_supported"
    clean(refused.json()["error"]["message"])
    assert _edit(env, draft, [{"op": "remove_scene", "clip_index": 3}]).status_code == 200
    removed = _events(env, draft)[-1]
    assert removed.kind == "scene_remove"
    assert _revert(env, draft, removed).json()["error"]["code"] == "undo_not_supported"


def test_revert_event_needs_the_scene_to_be_in_the_video_still(env: ApiEnv) -> None:
    draft = _seed(env)
    assert (
        _edit(
            env, draft, [{"op": "set_transition", "clip_index": 3, "transition": "dissolve"}]
        ).status_code
        == 200
    )
    [original] = _events(env, draft)
    assert _edit(env, draft, [{"op": "remove_scene", "clip_index": 3}]).status_code == 200
    before = _stored(env, draft)
    res = _revert(env, draft, original)
    assert res.status_code == 409
    assert res.json()["error"]["code"] == "undo_scene_gone"
    clean(res.json()["error"]["message"])
    assert _stored(env, draft) == before


def test_revert_event_follows_the_scene_when_it_moved(env: ApiEnv) -> None:
    draft = _seed(env)
    ids = draft.library.scene_ids
    res = _edit(env, draft, [{"op": "set_transition", "clip_index": 4, "transition": "dissolve"}])
    assert res.status_code == 200
    [original] = _events(env, draft)
    moved = _edit(env, draft, [{"op": "move_scene", "from_index": 4, "to_index": 2}])
    assert moved.status_code == 200, moved.text
    assert _revert(env, draft, original).status_code == 200
    clips = _stored(env, draft)["tracks"]["video"]
    assert clips[2]["scene_id"] == ids[4]
    assert clips[2]["transition_out"] == "cut"


def test_revert_event_on_an_approved_draft_is_refused(env: ApiEnv) -> None:
    draft = _seed(env)
    assert (
        _edit(
            env, draft, [{"op": "set_transition", "clip_index": 1, "transition": "dissolve"}]
        ).status_code
        == 200
    )
    [original] = _events(env, draft)
    seed_render(env, draft.timeline_id, RenderStatus.APPROVED)
    assert _revert(env, draft, original).status_code == 409


def test_last_clip_transition_is_always_a_cut(env: ApiEnv) -> None:
    draft = _seed(env)
    res = _edit(env, draft, [{"op": "set_transition", "clip_index": 6, "transition": "dissolve"}])
    assert res.status_code == 200
    assert [f["code"] for f in res.json()["fixes"]] == ["last_cut"]
    assert _stored(env, draft)["tracks"]["video"][6]["transition_out"] == "cut"


def test_a_transition_the_format_does_not_use_is_refused(env: ApiEnv) -> None:
    draft = _seed(env)
    assert "spin" not in FORMATS["story"].transitions
    res = _edit(env, draft, [{"op": "set_transition", "clip_index": 1, "transition": "spin"}])
    assert res.status_code == 422
    assert res.json()["error"]["code"] == "transition_not_in_format"
    clean(res.json()["error"]["message"])
    assert _events(env, draft) == []


def test_a_change_that_changes_nothing_records_nothing(env: ApiEnv) -> None:
    draft = _seed(env)
    before = _stored(env, draft)
    res = _edit(env, draft, [{"op": "set_transition", "clip_index": 1, "transition": "cut"}])
    assert res.status_code == 200
    assert _stored(env, draft) == before
    assert _events(env, draft) == []


# ------------------------------------------------------------------ effects


def test_set_effects_changes_only_what_was_given(env: ApiEnv) -> None:
    draft = _seed(env)
    res = _edit(
        env,
        draft,
        [{"op": "set_effects", "clip_index": 2, "motion": "zoom_in", "look": "warm"}],
    )
    assert res.status_code == 200, res.text
    clip = _stored(env, draft)["tracks"]["video"][2]
    assert (clip["motion"], clip["look"]) == ("zoom_in", "warm")
    assert "layout" not in clip and "steam" not in clip  # defaults stay out of the stored JSON
    [event] = _events(env, draft)
    assert event.kind == "effect_change"
    assert event.before == {"motion": "none", "look": "none"}
    assert event.after == {"motion": "zoom_in", "look": "warm"}
    assert event.target_ref == "clip:2"


def test_an_effect_the_format_does_not_use_is_refused(env: ApiEnv) -> None:
    draft = _seed(env)
    assert "shake" not in FORMATS["story"].motions
    res = _edit(env, draft, [{"op": "set_effects", "clip_index": 2, "motion": "shake"}])
    assert res.status_code == 422
    assert res.json()["error"]["code"] == "effect_not_in_format"
    clean(res.json()["error"]["message"])
    assert _events(env, draft) == []


def test_set_effects_needs_something_to_change(env: ApiEnv) -> None:
    draft = _seed(env)
    res = _edit(env, draft, [{"op": "set_effects", "clip_index": 2}])
    assert res.status_code == 422


# ------------------------------------------------------------------ insert, remove, move


def test_insert_scene_recomputes_times_beats_and_texts(env: ApiEnv) -> None:
    draft = _seed(env)
    extra = _extra_library(env)
    new_scene = extra.scene_ids[0]
    res = _edit(env, draft, [{"op": "insert_scene", "scene_id": new_scene, "index": 2}])
    assert res.status_code == 200, res.text
    data = _stored(env, draft)
    clips = data["tracks"]["video"]
    assert len(clips) == 8
    assert clips[2]["scene_id"] == new_scene
    assert clips[2]["crop_mode"] == "smart_9_16"
    length = clips[2]["source_out_ms"] - clips[2]["source_in_ms"]
    assert length == 2500  # the format's longest usual shot, not the whole 6 s scene
    starts = [c["timeline_in_ms"] for c in clips]
    assert starts[:3] == [0, 2000, 6000]
    assert starts[3] == 6000 + length
    assert data["target_duration_ms"] == 28000 + length
    cta = [t for t in data["tracks"]["text"] if t["style"] == "cta"][0]
    assert cta["end_ms"] == 28000 + length  # the closing text moved with the end
    assert cta["start_ms"] == 25500 + length
    hook = [t for t in data["tracks"]["text"] if t["style"] == "hook_primary"][0]
    assert (hook["start_ms"], hook["end_ms"]) == (0, 2000)
    beats = _report(env, draft)["beats"]
    holder = [b for b in beats if new_scene in b["scene_ids"]]
    assert [b["role"] for b in holder] == ["preparation"]  # joins the beat before it
    assert beats[-1]["end_ms"] == 28000 + length
    [event] = _events(env, draft)
    assert event.kind == "scene_insert"
    assert event.scene_ref == new_scene
    assert event.clip_index == 2
    assert (
        event.after is not None
        and event.after["source_out_ms"] - event.after["source_in_ms"] == length
    )


def test_insert_scene_already_in_the_video_is_refused(env: ApiEnv) -> None:
    draft = _seed(env)
    res = _edit(
        env, draft, [{"op": "insert_scene", "scene_id": draft.library.scene_ids[0], "index": 1}]
    )
    assert res.status_code == 409
    assert res.json()["error"]["code"] == "scene_already_used"
    assert _events(env, draft) == []


def test_insert_scene_unknown_blocked_or_out_of_range_is_refused(env: ApiEnv) -> None:
    draft = _seed(env)
    extra = _extra_library(env, scenes=3)
    unknown = _edit(env, draft, [{"op": "insert_scene", "scene_id": str(uuid.uuid4()), "index": 1}])
    assert (unknown.status_code, unknown.json()["error"]["code"]) == (422, "scene_not_found")
    with env.factory() as session:
        scene = session.get(Scene, uuid.UUID(extra.scene_ids[0]))
        assert scene is not None
        scene.quality_scores = {**(scene.quality_scores or {}), "blocked": True}
        session.commit()
    blocked = _edit(
        env, draft, [{"op": "insert_scene", "scene_id": extra.scene_ids[0], "index": 1}]
    )
    assert (blocked.status_code, blocked.json()["error"]["code"]) == (422, "scene_unavailable")
    outside = _edit(
        env,
        draft,
        [
            {
                "op": "insert_scene",
                "scene_id": extra.scene_ids[1],
                "index": 1,
                "source_in_ms": 0,
                "source_out_ms": 1000,
            }
        ],
    )
    assert (outside.status_code, outside.json()["error"]["code"]) == (422, "scene_range")
    too_far = _edit(
        env, draft, [{"op": "insert_scene", "scene_id": extra.scene_ids[1], "index": 9}]
    )
    assert (too_far.status_code, too_far.json()["error"]["code"]) == (422, "clip_out_of_range")
    for res in (unknown, blocked, outside, too_far):
        clean(res.json()["error"]["message"])
    assert _events(env, draft) == []
    assert len(_stored(env, draft)["tracks"]["video"]) == 7


def test_insert_scene_with_a_verified_dish_adds_the_claim(env: ApiEnv) -> None:
    seed_snapshot(env.factory, [(DISH, ["pho bo"])])
    draft = _seed(env)
    extra = _extra_library(env)
    _set_transcript(env, extra.scene_ids[0], "phở bò nóng hổi")
    res = _edit(
        env,
        draft,
        [{"op": "insert_scene", "scene_id": extra.scene_ids[0], "index": 3, "dish_name": DISH}],
    )
    assert res.status_code == 200, res.text
    assert [c["action"] for c in res.json()["claim_changes"]] == ["added"]
    claims = _stored(env, draft)["claims"]
    assert [(c["kind"], c["dish_name"]) for c in claims] == [("dish_name", DISH)]
    assert claims[0]["evidence"] == [{"kind": "scene_text", "ref": extra.scene_ids[0]}]
    assert claims[0]["human_review"] is False
    verdicts = _report(env, draft)["claims"]
    assert [v["status"] for v in verdicts] == ["verified"]
    with env.factory() as session:
        script = session.scalars(select(Script)).one()
        assert [c["dish_name"] for c in script.claims] == [DISH]


def test_insert_scene_with_an_unverified_dish_drops_the_claim(env: ApiEnv) -> None:
    seed_snapshot(env.factory, [(DISH, ["pho bo"])])
    draft = _seed(env)
    extra = _extra_library(env)
    _set_transcript(env, extra.scene_ids[0], "một đĩa rau luộc")
    res = _edit(
        env,
        draft,
        [{"op": "insert_scene", "scene_id": extra.scene_ids[0], "index": 3, "dish_name": DISH}],
    )
    assert res.status_code == 200, res.text
    changes = res.json()["claim_changes"]
    assert [c["action"] for c in changes] == ["not_added"]
    assert DISH in changes[0]["message"]
    clean(changes[0]["message"])
    assert _stored(env, draft)["claims"] == []
    assert len(_stored(env, draft)["tracks"]["video"]) == 8  # the scene itself stays
    assert [e.kind for e in _events(env, draft)] == ["scene_insert"]


def _claim_on(scene_id: str) -> dict[str, Any]:
    return {
        "text": "Canh chua cá lóc",
        "kind": "dish_name",
        "dish_name": "Canh chua cá lóc",
        "evidence": [{"kind": "scene_text", "ref": scene_id}],
        "human_review": False,
    }


def test_remove_scene_recomputes_and_drops_claims_of_the_scene(env: ApiEnv) -> None:
    draft = _seed(env, claims=lambda lib: [_claim_on(lib.scene_ids[3])])
    removed = draft.library.scene_ids[3]
    res = _edit(env, draft, [{"op": "remove_scene", "clip_index": 3}])
    assert res.status_code == 200, res.text
    assert [c["action"] for c in res.json()["claim_changes"]] == ["removed"]
    data = _stored(env, draft)
    assert removed not in _scene_ids(data)
    assert data["claims"] == []
    assert [c["timeline_in_ms"] for c in data["tracks"]["video"]] == [
        0,
        2000,
        6000,
        11000,
        15000,
        20000,
    ]
    assert data["target_duration_ms"] == 23000
    cta = [t for t in data["tracks"]["text"] if t["style"] == "cta"][0]
    assert cta["end_ms"] == 23000
    assert all(removed not in b["scene_ids"] for b in _report(env, draft)["beats"])
    assert _report(env, draft)["claims"] == []
    [event] = _events(env, draft)
    assert (event.kind, event.clip_index, event.scene_ref) == ("scene_remove", 3, removed)
    assert event.before is not None and event.before["source_out_ms"] > event.before["source_in_ms"]


def test_a_person_approval_follows_its_claim_to_the_new_index(env: ApiEnv) -> None:
    def claims(lib: Library) -> list[dict[str, Any]]:
        flagged = {
            "text": "Mở cửa từ 10 giờ sáng",
            "kind": "brand_fact",
            "dish_name": None,
            "evidence": [{"kind": "scene_text", "ref": lib.scene_ids[5]}],
            "human_review": True,
        }
        return [_claim_on(lib.scene_ids[3]), flagged]

    draft = _seed(env, claims=claims)
    with env.factory() as session:
        row = session.get(Timeline, draft.timeline_id)
        assert row is not None
        row.validation_report = {
            **(row.validation_report or {}),
            "claim_approvals": {"1": {"digest": claim_digest(row.data["claims"][1]), "by": "x"}},
        }
        session.commit()
    res = _edit(env, draft, [{"op": "remove_scene", "clip_index": 3}])
    assert res.status_code == 200, res.text
    assert [c["text"] for c in _stored(env, draft)["claims"]] == ["Mở cửa từ 10 giờ sáng"]
    approvals = _report(env, draft)["claim_approvals"]
    assert list(approvals) == ["0"]  # the approval moved with its claim
    assert approvals["0"]["digest"] == claim_digest(_stored(env, draft)["claims"][0])


def test_remove_scene_that_breaks_the_format_saves_nothing(env: ApiEnv) -> None:
    draft = _seed(env)
    before = _stored(env, draft)
    res = _edit(env, draft, [{"op": "remove_scene", "clip_index": 0}])  # the only hook scene
    assert res.status_code == 422
    error = res.json()["error"]
    assert error["code"] == "edit_invalid"
    clean(error["message"])
    assert _stored(env, draft) == before
    assert _events(env, draft) == []


def test_remove_scenes_below_the_shortest_video_is_refused(env: ApiEnv) -> None:
    draft = _seed(env)
    res = _edit(env, draft, [{"op": "remove_scene", "clip_index": 3}] * 3)
    assert res.status_code == 422
    assert res.json()["error"]["code"] == "edit_invalid"
    assert _events(env, draft) == []


def test_move_scene_reorders_and_recomputes_times(env: ApiEnv) -> None:
    draft = _seed(env)
    ids = draft.library.scene_ids
    res = _edit(env, draft, [{"op": "move_scene", "from_index": 4, "to_index": 2}])
    assert res.status_code == 200, res.text
    data = _stored(env, draft)
    assert _scene_ids(data) == [ids[0], ids[1], ids[4], ids[2], ids[3], ids[5], ids[6]]
    assert [c["timeline_in_ms"] for c in data["tracks"]["video"]] == [
        0, 2000, 6000, 10000, 15000, 20000, 25000,
    ]  # fmt: skip
    assert data["target_duration_ms"] == 28000
    [event] = _events(env, draft)
    assert event.kind == "scene_reorder"
    # the move puts two clips of one file next to each other: the cut fixes warn about it
    assert (event.before, event.after) == (
        {"index": 4},
        {"index": 2, "server_fixes": ["jump_cut:clip_1"]},
    )
    assert event.scene_ref == ids[4]


# ------------------------------------------------------------------ text


def test_add_and_remove_text(env: ApiEnv) -> None:
    draft = _seed(env)
    add = {
        "op": "add_text",
        "text": "Nóng hổi vừa ra lò",
        "start_ms": 8000,
        "end_ms": 11000,
        "style": "body",
        "position": "middle",
    }
    res = _edit(env, draft, [add])
    assert res.status_code == 200, res.text
    texts = _stored(env, draft)["tracks"]["text"]
    assert [t["text"] for t in texts][-1] == "Nóng hổi vừa ra lò"
    added = len(texts) - 1
    res = _edit(env, draft, [{"op": "remove_text", "text_index": added}])
    assert res.status_code == 200, res.text
    assert len(_stored(env, draft)["tracks"]["text"]) == added
    events = _events(env, draft)
    assert [e.kind for e in events] == ["text_edit", "text_edit"]
    assert events[0].target_ref == f"overlay:{added}"
    assert events[0].before is None and events[0].after is not None
    assert events[0].after["text"] == "Nóng hổi vừa ra lò"
    assert events[1].before is not None and events[1].after is None


def test_the_hook_text_cannot_be_removed_here(env: ApiEnv) -> None:
    draft = _seed(env)
    res = _edit(env, draft, [{"op": "remove_text", "text_index": 0}])
    assert res.status_code == 422
    assert res.json()["error"]["code"] == "hook_text_required"
    clean(res.json()["error"]["message"])


def test_added_text_must_fit_the_video_and_not_name_an_unclaimed_dish(env: ApiEnv) -> None:
    seed_snapshot(env.factory, [(DISH, ["pho bo"])])
    draft = _seed(env)
    late = {"op": "add_text", "text": "Quá muộn", "start_ms": 27000, "end_ms": 40000}
    assert _edit(env, draft, [late]).status_code == 422
    dish = {"op": "add_text", "text": "Thử ngay phở bò", "start_ms": 8000, "end_ms": 11000}
    res = _edit(env, draft, [dish])
    assert res.status_code == 422
    assert res.json()["error"]["code"] == "edit_invalid"
    assert DISH.lower() in res.json()["error"]["message"].lower()
    clean(res.json()["error"]["message"])
    assert _events(env, draft) == []


# ------------------------------------------------------------------ all or nothing, states


def test_a_bad_operation_saves_none_of_the_batch(env: ApiEnv) -> None:
    draft = _seed(env)
    before = _stored(env, draft)
    ops = [
        {"op": "set_transition", "clip_index": 1, "transition": "dissolve"},
        {"op": "remove_scene", "clip_index": 99},
    ]
    res = _edit(env, draft, ops)
    assert res.status_code == 422
    assert res.json()["error"]["code"] == "clip_out_of_range"
    clean(res.json()["error"]["message"])
    assert _stored(env, draft) == before
    assert _events(env, draft) == []


def test_a_batch_shares_one_batch_id_and_the_reason(env: ApiEnv) -> None:
    draft = _seed(env)
    ops = [
        {"op": "set_transition", "clip_index": 1, "transition": "dissolve"},
        {"op": "set_effects", "clip_index": 2, "look": "warm"},
    ]
    res = _edit(env, draft, ops, reason_text="  Đổi cho mượt hơn  ", reason_codes=["too_abrupt"])
    assert res.status_code == 200, res.text
    events = _events(env, draft)
    assert len(events) == 2
    assert events[0].batch_id is not None and events[0].batch_id == events[1].batch_id
    assert {e.reason_text for e in events} == {"Đổi cho mượt hơn"}
    assert events[0].reason_codes == ["too_abrupt"]
    single = _edit(
        env, draft, [{"op": "set_transition", "clip_index": 3, "transition": "dissolve"}]
    )
    assert single.status_code == 200
    assert _events(env, draft)[-1].batch_id is None


def test_empty_or_unknown_operations_are_refused(env: ApiEnv) -> None:
    draft = _seed(env)
    assert _edit(env, draft, []).status_code == 422
    assert _edit(env, draft, [{"op": "explode", "clip_index": 1}]).status_code == 422
    missing = env.client.patch(
        f"/api/timelines/{uuid.uuid4()}/edit",
        headers=env.headers,
        json={"ops": [{"op": "remove_scene", "clip_index": 1}]},
    )
    assert missing.status_code == 404


def test_an_approved_draft_cannot_be_edited(env: ApiEnv) -> None:
    draft = _seed(env)
    seed_render(env, draft.timeline_id, RenderStatus.APPROVED)
    res = _edit(env, draft, [{"op": "set_transition", "clip_index": 1, "transition": "dissolve"}])
    assert res.status_code == 409
    assert res.json()["error"]["code"] == "timeline_approved"
    assert _events(env, draft) == []


def test_a_render_waiting_for_review_must_be_rebuilt(env: ApiEnv) -> None:
    draft = _seed(env)
    render_id = seed_render(env, draft.timeline_id, RenderStatus.AWAITING_HUMAN_REVIEW)
    res = _edit(env, draft, [{"op": "set_transition", "clip_index": 1, "transition": "dissolve"}])
    assert res.status_code == 200
    assert res.json()["invalidated_renders"] == [str(render_id)]
    with env.factory() as session:
        row = session.get(RenderJob, render_id)
        assert row is not None
        assert row.status is RenderStatus.REVISION_REQUESTED


def test_the_edit_adds_nothing_new_to_an_old_timeline(env: ApiEnv) -> None:
    draft = _seed(env)
    before = _stored(env, draft)
    res = _edit(env, draft, [{"op": "set_transition", "clip_index": 1, "transition": "dissolve"}])
    assert res.status_code == 200
    after = _stored(env, draft)
    assert set(after) == set(before)  # no font_pack / checklist_at / end_card keys appear
    for old, new in zip(before["tracks"]["video"], after["tracks"]["video"], strict=True):
        assert set(old) == set(new)
    assert after["claims"] == before["claims"]
    assert after["tracks"]["text"] == before["tracks"]["text"]


# ------------------------------------------------------------------ transitions list


def test_formats_transitions_lists_labelled_transitions(env: ApiEnv) -> None:
    res = env.client.get("/api/formats/story/transitions", headers=env.headers)
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["format"] == "story"
    assert body["max_strong"] == 2
    ids = [t["id"] for t in body["transitions"]]
    assert set(ids) == set(FORMATS["story"].transitions)
    by_id = {t["id"]: t for t in body["transitions"]}
    assert by_id["cut"]["strong"] is False and by_id["cut"]["label"] == "Cắt thẳng"
    assert by_id["whip"]["strong"] is True
    assert all(t["strong"] == (t["id"] not in SOFT_TRANSITIONS) for t in body["transitions"])
    for item in body["transitions"]:
        clean(item["label"])


def test_formats_transitions_unknown_format_is_404(env: ApiEnv) -> None:
    assert env.client.get("/api/formats/nope/transitions", headers=env.headers).status_code == 404


def test_every_transition_has_a_vietnamese_label() -> None:
    from typing import get_args

    values = get_args(Transition)
    assert set(TRANSITION_LABELS) == set(values)
    assert len(set(TRANSITION_LABELS.values())) == len(values)  # told apart
    for label in TRANSITION_LABELS.values():
        assert label.strip() and label == label.strip()
        clean(label)


@pytest.mark.parametrize(
    "code",
    [
        "strong_transition_softened:clip_4",
        "last_cut:clip_6",
        "first_clip_motion:clip_0",
        "big_effect_too_close:clip_3",
        "shake_removed:clip_1",
        "sticker_too_close:clip_2",
        "steam_too_short:clip_2",
        "steam_needs_lid_time:clip_2",
        "steam_open_too_late:clip_2",
        "glass_tag_unverified:clip_2",
        "text_overlap_trimmed:overlay_1",
        "text_extended:overlay_1",
        "numeral_added:clip_1",
        "tick_removed:clip_2",
        "something_new:clip_2",
    ],
)
def test_every_fix_has_a_plain_vietnamese_message(code: str) -> None:
    check_fix_message(code)


def test_the_lowered_transition_message_says_which_one_the_person_choice_kept() -> None:
    message = fix_message("strong_transition_softened:clip_0", [3, 4])
    assert "cảnh 4 và cảnh 5" in message and "cảnh 1" in message and "vừa chọn" in message
    clean(message)
    # the person's own pick lowered (three chosen at once): the plain message, nothing kept
    own = fix_message("strong_transition_softened:clip_3", [3])
    assert own == fix_message("strong_transition_softened:clip_3")
    assert "vừa chọn" not in own


def check_fix_message(code: str) -> None:
    message = fix_message(code)
    assert message.endswith(".") and len(message) > 15
    clean(message)
    assert code.split(":")[0] not in message  # never the raw code


# ------------------------------------------------------------------ event ids (the undo button)


def test_edit_answers_with_the_id_kind_and_operation_of_each_event(env: ApiEnv) -> None:
    draft = _seed(env)
    res = _edit(
        env,
        draft,
        [
            {"op": "set_transition", "clip_index": 1, "transition": "dissolve"},
            {"op": "set_transition", "clip_index": 2, "transition": "dissolve"},
        ],
    )
    assert res.status_code == 200, res.text
    body = res.json()
    events = _events(env, draft)
    assert body["events"] == 2  # the count stays as it was
    assert body["event_ids"] == [
        {"id": str(events[0].id), "kind": "transition_change", "op_index": 0},
        {"id": str(events[1].id), "kind": "transition_change", "op_index": 1},
    ]


def test_op_index_is_the_position_of_the_operation_in_the_request(env: ApiEnv) -> None:
    draft = _seed(env)
    res = _edit(
        env,
        draft,
        [
            {"op": "set_transition", "clip_index": 1, "transition": "cut"},  # already a cut
            {"op": "set_transition", "clip_index": 1, "transition": "dissolve"},
        ],
    )
    assert res.status_code == 200, res.text
    [event] = _events(env, draft)
    assert res.json()["event_ids"] == [
        {"id": str(event.id), "kind": "transition_change", "op_index": 1}
    ]


def test_undo_answers_with_the_id_of_its_own_event(env: ApiEnv) -> None:
    draft = _seed(env)
    made = _edit(env, draft, [{"op": "set_transition", "clip_index": 1, "transition": "dissolve"}])
    assert made.status_code == 200, made.text
    [original] = _events(env, draft)
    res = _revert(env, draft, original)
    assert res.status_code == 200, res.text
    _, undo = _events(env, draft)
    assert res.json()["event_ids"] == [{"id": str(undo.id), "kind": "undo", "op_index": 0}]


def test_a_change_that_changes_nothing_answers_with_no_event_ids(env: ApiEnv) -> None:
    draft = _seed(env)
    res = _edit(env, draft, [{"op": "set_transition", "clip_index": 1, "transition": "cut"}])
    assert res.status_code == 200, res.text
    assert res.json()["events"] == 0 and res.json()["event_ids"] == []


def _give_clip_steam(env: ApiEnv, draft: Draft, index: int) -> None:
    """An old draft: the stored clip carries `steam` (no format offers it any more)."""
    with env.factory() as session:
        row = session.get(Timeline, draft.timeline_id)
        assert row is not None
        data = dict(row.data)
        tracks = dict(data["tracks"])
        video = [dict(c) for c in tracks["video"]]
        video[index]["steam"] = True
        tracks["video"] = video
        row.data = {**data, "tracks": tracks}
        session.commit()


def test_the_editor_no_longer_accepts_steam(env: ApiEnv) -> None:
    """Steam was dropped: no format offers it, so setting it is refused."""
    draft = _seed(env)
    res = _edit(env, draft, [{"op": "set_effects", "clip_index": 1, "steam": True}])
    assert res.status_code == 422, res.text
    assert "effect_not_in_format" in res.text
    assert "steam" not in _stored(env, draft)["tracks"]["video"][1]


def test_steam_on_an_old_draft_is_taken_off_with_a_fix_when_it_is_next_edited(
    env: ApiEnv,
) -> None:
    draft = _seed(env)
    _give_clip_steam(env, draft, 1)
    assert _stored(env, draft)["tracks"]["video"][1]["steam"] is True
    res = _edit(env, draft, [{"op": "set_effects", "clip_index": 0, "motion": "zoom_in"}])
    assert res.status_code == 200, res.text
    [fix] = [f for f in res.json()["fixes"] if f["code"] == "steam_not_in_format"]
    assert fix["clip_index"] == 1
    clean(fix["message"])
    assert "steam" not in _stored(env, draft)["tracks"]["video"][1]


# ------------------------------------------------------------------ text times after an edit


def _hook_runs_to(env: ApiEnv, draft: Draft, words: str, end_ms: int) -> None:
    """The hook (0-2 s, the first clip's length) as a text lasting until `end_ms`."""
    with env.factory() as session:
        row = session.get(Timeline, draft.timeline_id)
        assert row is not None
        data = dict(row.data)
        tracks = dict(data["tracks"])
        texts = [dict(t) for t in tracks["text"]]
        hook = next(t for t in texts if t["style"] == "hook_primary")
        hook.update(text=words, start_ms=0, end_ms=end_ms)
        tracks["text"] = texts
        row.data = {**data, "tracks": tracks}
        session.commit()


def _animated_card(env: ApiEnv) -> str:
    """A scene of the library cut from an animated clip (a name card the studio drew)."""
    extra = _extra_library(env)
    with env.factory() as session:
        for source_id in extra.sources:
            source = session.get(SourceVideo, source_id)
            assert source is not None
            source.origin = "animated"
        session.commit()
    return extra.scene_ids[0]


def _hook(data: dict[str, Any]) -> dict[str, Any]:
    return next(t for t in data["tracks"]["text"] if t["style"] == "hook_primary")


def test_an_animated_card_inserted_after_the_hook_cuts_the_hook_short_of_it(env: ApiEnv) -> None:
    draft = _seed(env)
    _hook_runs_to(env, draft, "Mâm cơm đầy ắp", 3000)  # 3 s: it runs 1 s into the card at 2 s
    card = _animated_card(env)
    res = _edit(env, draft, [{"op": "insert_scene", "scene_id": card, "index": 1}])
    assert res.status_code == 200, res.text
    data = _stored(env, draft)
    assert data["tracks"]["video"][1]["scene_id"] == card
    assert (_hook(data)["start_ms"], _hook(data)["end_ms"]) == (0, 2000 - 250)
    assert "text_before_cut:overlay_0" in _report(env, draft)["house_fixes"]
    assert "text_before_cut:overlay_0" in [f["code"] + ":overlay_0" for f in res.json()["fixes"]]


def test_a_hook_too_long_to_end_before_the_card_is_still_cut_off_and_warned_about(
    env: ApiEnv,
) -> None:
    draft = _seed(env)
    long_hook = "Mâm cơm này khiến bạn muốn tan làm sớm"  # nine words: 2.7 s to read
    _hook_runs_to(env, draft, long_hook, 3000)
    card = _animated_card(env)
    res = _edit(env, draft, [{"op": "insert_scene", "scene_id": card, "index": 1}])
    assert res.status_code == 200, res.text
    # K4 V3: the hook was left running over the name card; it is never drawn on a card now
    hook = _hook(_stored(env, draft))
    assert (hook["start_ms"], hook["end_ms"]) == (0, 2000 - 250)
    fixes = _report(env, draft)["house_fixes"]
    assert "text_before_cut:overlay_0" in fixes and "text_cut_short:overlay_0" in fixes
    assert "text_before_cut_kept:overlay_0" not in fixes
    [warning] = [w for w in _report(env, draft)["warnings"] if "thẻ hoạt hoạ hoặc thẻ kết" in w]
    clean(warning)


def test_an_edit_that_needs_no_text_fix_leaves_no_house_fixes_behind(env: ApiEnv) -> None:
    draft = _seed(env)
    res = _edit(env, draft, [{"op": "set_transition", "clip_index": 1, "transition": "dissolve"}])
    assert res.status_code == 200, res.text
    assert "house_fixes" not in _report(env, draft)


# ------------------------------------------------------------------ end card (K4-endcard)

CARD_INFO = {
    "display_name": "Nhà hàng Vị An",
    "branches": [{"name": "Cơ sở 1", "address": "12 Phố Huế, Hai Bà Trưng, Hà Nội"}],
    "hotline": "0912 345 678",
}


def _save_restaurant(env: ApiEnv) -> None:
    res = env.client.put("/api/restaurant-info", headers=env.headers, json=CARD_INFO)
    assert res.status_code == 200, res.text


def _card(on: bool) -> list[dict[str, Any]]:
    return [{"op": "set_end_card", "enabled": on}]


def test_end_card_on_is_stored_and_is_one_effect_change(env: ApiEnv) -> None:
    draft = _seed(env)
    _save_restaurant(env)
    res = _edit(env, draft, _card(True))
    assert res.status_code == 200, res.text
    assert res.json()["timeline"]["data"]["end_card"] is True
    assert _stored(env, draft)["end_card"] is True
    [event] = _events(env, draft)
    assert (event.source, event.kind, event.status) == ("editor", "effect_change", "applied")
    assert event.target_ref == "end_card"
    assert event.clip_index is None and event.scene_ref is None
    assert event.before == {"end_card": False} and event.after == {"end_card": True}
    assert res.json()["events"] == 1


def test_end_card_off_is_stored_and_is_one_effect_change(env: ApiEnv) -> None:
    draft = _seed(env)
    _save_restaurant(env)
    assert _edit(env, draft, _card(True)).status_code == 200
    res = _edit(env, draft, _card(False))
    assert res.status_code == 200, res.text
    assert _stored(env, draft)["end_card"] is False
    last = _events(env, draft)[-1]
    assert last.kind == "effect_change" and last.target_ref == "end_card"
    assert last.before == {"end_card": True} and last.after == {"end_card": False}


def test_end_card_on_without_restaurant_details_is_refused_and_saves_nothing(
    env: ApiEnv,
) -> None:
    draft = _seed(env)
    before = _stored(env, draft)
    res = _edit(env, draft, _card(True))
    assert res.status_code == 422
    assert res.json()["error"]["code"] == "restaurant_info_missing"
    clean(res.json()["error"]["message"])
    assert "Cài đặt" in res.json()["error"]["message"]
    assert _stored(env, draft) == before
    assert _events(env, draft) == []


def test_end_card_off_needs_no_restaurant_details(env: ApiEnv) -> None:
    draft = _seed(env)
    res = _edit(env, draft, _card(False))  # already no card: nothing to change
    assert res.status_code == 200
    assert _events(env, draft) == []
    assert "end_card" not in _stored(env, draft) or _stored(env, draft)["end_card"] in (None, False)


def test_end_card_already_in_that_state_records_nothing(env: ApiEnv) -> None:
    draft = _seed(env)
    _save_restaurant(env)
    assert _edit(env, draft, _card(True)).status_code == 200
    known = len(_events(env, draft))
    res = _edit(env, draft, _card(True))
    assert res.status_code == 200 and res.json()["events"] == 0
    assert len(_events(env, draft)) == known


def test_end_card_change_makes_a_waiting_render_stale(env: ApiEnv) -> None:
    draft = _seed(env)
    _save_restaurant(env)
    render_id = seed_render(env, draft.timeline_id)
    res = _edit(env, draft, _card(True))
    assert res.status_code == 200
    assert res.json()["invalidated_renders"] == [str(render_id)]


def test_end_card_change_cannot_be_undone_by_the_scene_undo(env: ApiEnv) -> None:
    draft = _seed(env)
    _save_restaurant(env)
    assert _edit(env, draft, _card(True)).status_code == 200
    [event] = _events(env, draft)
    res = _edit(env, draft, [{"op": "revert_event", "event_id": str(event.id)}])
    assert res.status_code == 422
    assert res.json()["error"]["code"] == "undo_not_supported"


def test_end_card_with_other_operations_keeps_one_event_each(env: ApiEnv) -> None:
    draft = _seed(env)
    _save_restaurant(env)
    res = _edit(
        env,
        draft,
        [{"op": "set_transition", "clip_index": 1, "transition": "dissolve"}, *_card(True)],
    )
    assert res.status_code == 200, res.text
    kinds = sorted((e.kind, e.target_ref) for e in _events(env, draft))
    assert kinds == [("effect_change", "end_card"), ("transition_change", "transition:1")]


def test_inserting_animated_scene_in_fast_montage_keeps_reading_floor(env: ApiEnv) -> None:
    from tests.helpers.planning import build_draft
    from tests.helpers.render_seed import seed_timeline
    from tests.helpers.timelines import NEUTRAL_MENU_TERMS, verified_checker

    from vian_studio.domain.enums import SourceOrigin
    from vian_studio.planning.schemas import PlanningContext, TimelineDraft, validate_output

    env.login()
    seed_snapshot(env.factory, [("Phở bò", [])])
    files = []
    for index in range(4):
        path = env.settings.data_root / "raw" / uuid.uuid4().hex[:8] / f"fm{index}.mp4"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"x")
        files.append(path)
    library = seed_library(env.settings, env.factory, scenes=16, source_files=files)
    plan = (("hook", 1000), *((("food", 1000),) * 14), ("cta", 1000))
    raw = build_draft("food_craving", library.bounds, video_format="fast_montage", plan=plan)
    raw["timeline"]["claims"] = []
    raw["timeline"]["hook"] = "Cơm ngon mỗi ngày"
    raw["timeline"]["caption"] = "Mâm cơm gia đình"
    raw["timeline"]["tracks"]["text"] = [
        {"text": "Cơm ngon mỗi ngày", "start_ms": 0, "end_ms": 1000, "style": "hook_primary"}
    ]
    ctx = PlanningContext(
        pillar="food_craving",
        concept_id=raw["timeline"]["concept_id"],
        scenes=library.bounds,
        evidence_refs=frozenset(f"scene_text:{sid}" for sid in library.bounds),
        dish_checker=verified_checker,
        menu_terms=NEUTRAL_MENU_TERMS,
        video_format="fast_montage",
    )
    fast_draft = validate_output(TimelineDraft, raw, ctx)
    tid = seed_timeline(
        env.factory,
        fast_draft,
        report={
            "format": "fast_montage",
            "beats": [b.model_dump(mode="json") for b in fast_draft.beats],
        },
    )
    anim_lib = _extra_library(env, scenes=1)
    anim_scene_id = anim_lib.scene_ids[0]
    with env.factory() as session:
        scene_row = session.get(Scene, uuid.UUID(anim_scene_id))
        assert scene_row is not None
        scene_row.start_ms = 0
        scene_row.end_ms = 3000
        src_row = session.get(SourceVideo, scene_row.source_video_id)
        assert src_row is not None
        src_row.origin = SourceOrigin.ANIMATED.value
        src_row.duration_ms = 3000
        src_row.extracted_meta = {
            "animated_lines": ["Nhà hàng Vị An", "Cơ sở 1", "12 Ngõ Huyện, Hà Nội"]
        }
        session.commit()

    # Explicit range shorter than reading floor (1000 ms < 3000 ms) is refused in Vietnamese.
    refused = env.client.patch(
        f"/api/timelines/{tid}/edit",
        headers=env.headers,
        json={
            "ops": [
                {
                    "op": "insert_scene",
                    "scene_id": anim_scene_id,
                    "index": 1,
                    "source_in_ms": 0,
                    "source_out_ms": 1000,
                }
            ]
        },
    )
    assert refused.status_code == 422
    assert "Thẻ hoạt hoạ cần ít nhất 3 giây" in refused.json()["error"]["message"]

    # Default insert keeps the 3000 ms reading floor (not clamped to 1000 ms) and warns cleanly.
    ok = env.client.patch(
        f"/api/timelines/{tid}/edit",
        headers=env.headers,
        json={"ops": [{"op": "insert_scene", "scene_id": anim_scene_id, "index": 1}]},
    )
    assert ok.status_code == 200, ok.text
    tl_out = ok.json()["timeline"]
    clips = tl_out["data"]["tracks"]["video"]
    inserted = clips[1]
    assert inserted["scene_id"] == anim_scene_id
    assert inserted["source_out_ms"] - inserted["source_in_ms"] == 3000
    warnings = tl_out["validation_report"]["warnings"]
    assert any("AI lưu ý: thẻ cần ít nhất 3 s để đọc kịp" in w for w in warnings)


def test_end_card_toggle_overrides_slow_closeup_and_fast_montage_defaults(env: ApiEnv) -> None:
    _save_restaurant(env)
    from tests.helpers.timelines import make_effect_draft

    closeup = _seed(
        env,
        video_format="slow_closeup",
        report={"format": "slow_closeup"},
    )
    with env.factory() as session:
        row = session.get(Timeline, closeup.timeline_id)
        assert row is not None
        row.data = {**row.data, "end_card": FORMATS["slow_closeup"].end_card_default}
        session.commit()
    assert _stored(env, closeup)["end_card"] is True
    off = _edit(env, closeup, _card(False))
    assert off.status_code == 200, off.text
    assert _stored(env, closeup)["end_card"] is False
    on = _edit(env, closeup, _card(True))
    assert on.status_code == 200, on.text
    assert _stored(env, closeup)["end_card"] is True

    files = []
    for index in range(3):
        path = env.settings.data_root / "raw" / uuid.uuid4().hex[:8] / f"fm{index}.mp4"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"x")
        files.append(path)
    library = seed_library(env.settings, env.factory, scenes=16, source_files=files)
    from tests.helpers.render_seed import seed_timeline

    montage_draft = make_effect_draft(
        library.bounds,
        lambda raw: raw["timeline"].update(end_card=FORMATS["fast_montage"].end_card_default),
        hook="Mâm cơm đầy ắp",
        video_format="fast_montage",
    )
    montage_id = seed_timeline(env.factory, montage_draft, report={"format": "fast_montage"})
    montage = Draft(montage_id, uuid.uuid4(), library, montage_draft)
    assert _stored(env, montage)["end_card"] is False
    m_on = _edit(env, montage, _card(True))
    assert m_on.status_code == 200, m_on.text
    assert _stored(env, montage)["end_card"] is True
    m_off = _edit(env, montage, _card(False))
    assert m_off.status_code == 200, m_off.text
    assert _stored(env, montage)["end_card"] is False


# ------------------------------------------------------------------ cut fixes in the editor
def _clip_window(env: ApiEnv, draft: Draft, index: int) -> tuple[int, int]:
    clip = _stored(env, draft)["tracks"]["video"][index]
    return clip["source_in_ms"], clip["source_out_ms"]


def _scene_bounds(env: ApiEnv, draft: Draft, index: int, start: int, end: int) -> None:
    """Scene `index` of the library really runs `start`-`end` of its file (its clip is kept)."""
    with env.factory() as session:
        scene = session.get(Scene, uuid.UUID(draft.library.scene_ids[index]))
        assert scene is not None
        scene.start_ms, scene.end_ms = start, end
        session.commit()


def _fix_codes(body: dict[str, Any]) -> list[str]:
    return [f"{f['code']}:clip_{f['clip_index']}" for f in body["fixes"]]


def test_a_transition_the_person_sets_gets_the_footage_it_overlaps_by_sliding_the_window(
    env: ApiEnv,
) -> None:
    draft = _seed(env)
    start, end = _clip_window(env, draft, 2)
    # the scene has only 17 ms after the clip (less its 100 ms guard) but room before it (more than
    # the long dissolve needs)
    _scene_bounds(env, draft, 2, start - 2_000, end + 117)
    res = _edit(env, draft, [{"op": "set_transition", "clip_index": 2, "transition": "dissolve"}])
    assert res.status_code == 200, res.text
    clips = _stored(env, draft)["tracks"]["video"]
    next_ms = clips[3]["source_out_ms"] - clips[3]["source_in_ms"]
    overlap = planned_overlap_ms(  # a dissolve: the long one, at most a third of the shorter clip
        xfade_cap_ms(
            "dissolve",
            env.settings.render_dissolve_ms,
            env.settings.render_long_dissolve_ms,
            end - start,
            next_ms,
        ),
        end - start,
        next_ms,
    )
    assert overlap > env.settings.render_dissolve_ms  # the long dissolve, not the old 300 ms
    assert _fix_codes(res.json()) == ["transition_footage_slid:clip_2"]
    assert clips[2]["transition_out"] == "dissolve"  # the person's choice, untouched
    # the transition reads up to the guard (100 ms) before the scene's end: end + 117 - 100
    assert clips[2]["source_out_ms"] == end + 17 - overlap  # the same length, earlier
    assert clips[2]["source_out_ms"] - clips[2]["source_in_ms"] == end - start


def test_a_transition_the_person_sets_with_no_footage_is_kept_and_warned_about(env: ApiEnv) -> None:
    draft = _seed(env)
    start, end = _clip_window(env, draft, 1)
    _scene_bounds(env, draft, 1, start, end)  # used from its first to its last frame
    res = _edit(env, draft, [{"op": "set_transition", "clip_index": 1, "transition": "dissolve"}])
    assert res.status_code == 200, res.text
    assert _fix_codes(res.json()) == ["transition_no_footage_kept:clip_1"]
    assert _transitions(env, draft)[1] == "dissolve"
    assert _clip_window(env, draft, 1) == (start, end)
    assert fix_message("transition_no_footage_kept:clip_1") in _report(env, draft)["warnings"]
    # the same dissolve in a LATER request, where the person chose another transition: the AI's
    # transition is the one made a cut, and says so
    res = _edit(env, draft, [{"op": "set_transition", "clip_index": 3, "transition": "dissolve"}])
    assert res.status_code == 200, res.text
    assert _fix_codes(res.json()) == ["transition_no_footage:clip_1"]
    assert _transitions(env, draft)[1] == "cut"
    assert _transitions(env, draft)[3] == "dissolve"


def _continue_after(env: ApiEnv, draft: Draft, first: int, transition: str) -> None:
    """Clip `first + 1` is cut from the same file as clip `first`, 300 ms after it ends; clip
    `first` has `transition` into it."""
    with env.factory() as session:
        row = session.get(Timeline, draft.timeline_id)
        assert row is not None
        data = copy.deepcopy(row.data)
        clips = data["tracks"]["video"]
        end = clips[first]["source_out_ms"]
        length = clips[first + 1]["source_out_ms"] - clips[first + 1]["source_in_ms"]
        scene = session.get(Scene, uuid.UUID(clips[first + 1]["scene_id"]))
        owner = session.get(Scene, uuid.UUID(clips[first]["scene_id"]))
        assert scene is not None and owner is not None
        scene.source_video_id = owner.source_video_id
        scene.start_ms, scene.end_ms = end + 200, end + 300 + length + 3_000  # 100 ms in
        clips[first + 1]["source_in_ms"] = end + 300
        clips[first + 1]["source_out_ms"] = end + 300 + length
        clips[first]["transition_out"] = transition
        row.data = data
        session.commit()


def test_a_continuing_shot_is_cut_but_not_where_the_person_just_chose_a_transition(
    env: ApiEnv,
) -> None:
    draft = _seed(env)
    _continue_after(env, draft, 0, "dissolve")  # the AI's dissolve inside one shot
    res = _edit(env, draft, [{"op": "set_transition", "clip_index": 4, "transition": "dissolve"}])
    assert res.status_code == 200, res.text
    assert "continuous_cut:clip_0" in _fix_codes(res.json())
    assert _transitions(env, draft)[0] == "cut"

    other = _seed(env)
    _continue_after(env, other, 0, "cut")
    res = _edit(env, other, [{"op": "set_transition", "clip_index": 0, "transition": "dissolve"}])
    assert res.status_code == 200, res.text
    assert _fix_codes(res.json()) == ["continuous_cut_kept:clip_0"]
    assert _transitions(env, other)[0] == "dissolve"  # what the person chose stays
    assert fix_message("continuous_cut_kept:clip_0") in _report(env, other)["warnings"]


@pytest.mark.parametrize(
    "code",
    [
        "continuous_cut:clip_1",
        "continuous_cut_kept:clip_1",
        "transition_footage_slid:clip_1",
        "transition_no_footage:clip_1",
        "transition_no_footage_kept:clip_1",
        "edge_dark_slid:clip_1",
        "edge_dark_kept:clip_1",
        "luma_jump:clip_1",
        "jump_cut:clip_1",
    ],
)
def test_every_cut_fix_has_a_plain_vietnamese_message(code: str) -> None:
    check_fix_message(code)


def _opening_fade_and_action(env: ApiEnv, draft: Draft) -> None:
    """Clip 0 (2 000 ms) is the first 2 s of its scene at the start of its file, which opens on a
    366 ms fade and has the action of 5e92708f #10 (2 300-3 100 ms) right after the clip."""
    from vian_studio.intelligence.cut_profile import CUT_PROFILE_VERSION

    profile = {
        "version": CUT_PROFILE_VERSION,
        "segments": [[0, 900, "still"], [900, 1900, "action"], [1900, 2300, "camera"]]
        + [[2300, 3100, "action"], [3100, 4300, "still"]],
        "peaks_ms": [1300, 1800, 2300, 3000],
        "analysed_ms": 4300,
    }
    with env.factory() as session:
        row = session.get(Timeline, draft.timeline_id)
        assert row is not None
        data = copy.deepcopy(row.data)
        data["tracks"]["video"][0].update(source_in_ms=0, source_out_ms=2_000)
        row.data = data
        scene = session.get(Scene, uuid.UUID(draft.library.scene_ids[0]))
        assert scene is not None
        scene.start_ms, scene.end_ms, scene.cut_profile = 0, 6_000, profile
        source = session.get(SourceVideo, scene.source_video_id)
        assert source is not None
        source.duration_ms = 40_000
        fade = {"version": 1, "head_hard_ms": 0, "tail_hard_ms": 0}
        source.extracted_meta = {"edge_dark": {**fade, "head_soft_ms": 366, "tail_soft_ms": 0}}
        session.commit()


def test_an_edit_trims_a_clip_the_dark_slide_cannot_move_and_everything_after_moves_up(
    env: ApiEnv,
) -> None:
    draft = _seed(env)
    _opening_fade_and_action(env, draft)
    before = _stored(env, draft)
    res = _edit(env, draft, [{"op": "set_transition", "clip_index": 4, "transition": "dissolve"}])
    assert res.status_code == 200, res.text
    assert "edge_dark_trimmed:clip_0" in _fix_codes(res.json())
    data = _stored(env, draft)
    clips = data["tracks"]["video"]
    assert (clips[0]["source_in_ms"], clips[0]["source_out_ms"]) == (366, 2_000)
    old_total = sum(c["source_out_ms"] - c["source_in_ms"] for c in before["tracks"]["video"])
    assert data["target_duration_ms"] == old_total - 366
    assert [c["timeline_in_ms"] for c in clips[:3]] == [0, 1_634, 1_634 + 4_000]
    assert all(t["end_ms"] <= data["target_duration_ms"] for t in data["tracks"]["text"])
    beats = _report(env, draft)["beats"]
    assert (beats[0]["start_ms"], beats[-1]["end_ms"]) == (0, data["target_duration_ms"])
    assert fix_message("edge_dark_trimmed:clip_0") in _report(env, draft)["warnings"]


def test_the_clip_a_person_just_chose_a_transition_for_is_slid_not_trimmed(env: ApiEnv) -> None:
    draft = _seed(env)
    _opening_fade_and_action(env, draft)
    res = _edit(env, draft, [{"op": "set_transition", "clip_index": 0, "transition": "dissolve"}])
    assert res.status_code == 200, res.text
    assert "edge_dark_trimmed:clip_0" not in _fix_codes(res.json())
    clips = _stored(env, draft)["tracks"]["video"]
    assert clips[0]["source_out_ms"] - clips[0]["source_in_ms"] == 2_000  # the length is kept
