"""GET /timelines/{id}/diff (phase B, task E3): what a rewrite (`revision_of`) or a redo
(`redo_of`) changed against the version it came from: scenes, texts, transitions, effects, plus the
video of the version before. And `LineageScene.has_source_text` (the scene shows its own text)."""

import re
import uuid
from typing import Any

from tests.helpers.render_seed import seed_timeline
from tests.integration.api.conftest import ApiEnv
from tests.integration.api.seeds import Draft, seed_draft, seed_render

from vian_studio.domain.enums import RenderStatus
from vian_studio.models import Scene, Script, Timeline

BANNED = [
    r"\bconcepts?\b", r"\bclaims?\b", r"\bjobs?\b", r"\bQC\b", r"\bverdicts?\b", r"\bevidence\b",
    r"\btimelines?\b", r"\bstoryboards?\b", r"\bjson\b", r"\bsemantic\b", r"\bbatch\b",
    r"\bmotion\b", r"\blook\b", r"\bsticker\b", r"\bsteam\b", r"\bfocus\b", r"\blayout\b",
]  # fmt: skip


def clean(text: str) -> None:
    for pattern in BANNED:
        assert not re.search(pattern, text, re.IGNORECASE), f"{pattern!r} in {text!r}"


def _diff(env: ApiEnv, timeline_id: uuid.UUID) -> Any:
    return env.client.get(f"/api/timelines/{timeline_id}/diff", headers=env.headers)


def _derive(env: ApiEnv, draft: Draft, relation: str = "revision_of") -> uuid.UUID:
    """A second script saved as the rewrite (or redo) of `draft`: same data until the test edits."""
    return seed_timeline(env.factory, draft.draft, report={relation: str(draft.timeline_id)})


def _edit(env: ApiEnv, timeline_id: uuid.UUID, change: Any) -> dict[str, Any]:
    """Change the stored data of a script in place; returns it."""
    with env.factory() as session:
        row = session.get(Timeline, timeline_id)
        assert row is not None
        data = dict(row.data)
        data["tracks"] = {k: [dict(i) for i in v] if isinstance(v, list) else v
                          for k, v in data["tracks"].items()}  # fmt: skip
        change(data)
        row.data = data
        session.commit()
        return data


def _clips(env: ApiEnv, timeline_id: uuid.UUID) -> list[dict[str, Any]]:
    with env.factory() as session:
        row = session.get(Timeline, timeline_id)
        assert row is not None
        clips: list[dict[str, Any]] = row.data["tracks"]["video"]
        return clips


def test_a_script_that_is_not_a_rewrite_has_nothing_to_compare(env: ApiEnv) -> None:
    draft = seed_draft(env)
    res = _diff(env, draft.timeline_id)
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["timeline_id"] == str(draft.timeline_id)
    assert body["relation"] is None and body["previous_timeline_id"] is None
    assert body["changed"] is False and body["total_changes"] == 0
    assert body["previous_review_url"] is None and body["previous_preview_url"] is None
    for key in ("scenes", "texts", "transitions", "effects", "fields"):
        assert body[key] == []


def test_a_rewrite_that_changed_nothing_is_reported_as_unchanged(env: ApiEnv) -> None:
    draft = seed_draft(env)
    new = _derive(env, draft)
    body = _diff(env, new).json()
    assert body["relation"] == "revision"
    assert body["previous_timeline_id"] == str(draft.timeline_id)
    assert body["previous_missing"] is False
    assert body["changed"] is False and body["total_changes"] == 0


def test_a_redo_names_its_relation(env: ApiEnv) -> None:
    draft = seed_draft(env)
    new = _derive(env, draft, "redo_of")
    assert _diff(env, new).json()["relation"] == "redo"


def test_a_replaced_scene_is_one_removed_and_one_added(env: ApiEnv) -> None:
    draft = seed_draft(env)
    clips = _clips(env, draft.timeline_id)
    unused = uuid.uuid4()  # the comparison does not need the scene to exist
    new = _derive(env, draft)
    _edit(env, new, lambda d: d["tracks"]["video"][1].update(scene_id=str(unused)))
    body = _diff(env, new).json()
    kinds = [(c["change"], c["old_index"], c["new_index"]) for c in body["scenes"]]
    assert kinds == [("removed", 1, None), ("added", None, 1)]
    removed, added = body["scenes"]
    assert removed["scene_id"] == clips[1]["scene_id"] and added["scene_id"] == str(unused)
    assert removed["old_span"] == {
        "start_ms": clips[1]["source_in_ms"],
        "end_ms": clips[1]["source_out_ms"],
    }
    assert removed["new_span"] is None and added["old_span"] is None
    assert body["changed"] is True
    assert body["total_changes"] == 2
    for change in body["scenes"]:
        clean(change["message"])
    assert "2" in removed["message"] and "2" in added["message"]  # people count scenes from 1


def test_a_scene_the_ai_changed_carries_its_reason(env: ApiEnv) -> None:
    draft = seed_draft(env)
    clips = _clips(env, draft.timeline_id)
    unused = uuid.uuid4()
    reasons = {
        clips[1]["scene_id"]: "Theo góp ý chung của bạn: “Nhịp nhanh hơn”.",
        str(unused): "Thêm cảnh để đủ thời lượng tối thiểu sau khi bỏ cảnh.",
    }
    new = seed_timeline(
        env.factory,
        draft.draft,
        report={"revision_of": str(draft.timeline_id), "revision_scene_reasons": reasons},
    )
    _edit(env, new, lambda d: d["tracks"]["video"][1].update(scene_id=str(unused)))
    removed, added = _diff(env, new).json()["scenes"]
    assert removed["reason"] == reasons[clips[1]["scene_id"]]
    assert added["reason"] == reasons[str(unused)]
    clean(removed["reason"] + added["reason"])


def test_a_scene_change_without_a_recorded_reason_has_none(env: ApiEnv) -> None:
    draft = seed_draft(env)
    new = _derive(env, draft)
    _edit(env, new, lambda d: d["tracks"]["video"].pop(0))
    assert _diff(env, new).json()["scenes"][0]["reason"] is None


def test_removing_a_scene_does_not_make_the_ones_after_it_look_moved(env: ApiEnv) -> None:
    draft = seed_draft(env)
    clips = _clips(env, draft.timeline_id)
    new = _derive(env, draft)
    _edit(env, new, lambda d: d["tracks"]["video"].pop(0))
    body = _diff(env, new).json()
    assert [(c["change"], c["old_index"]) for c in body["scenes"]] == [("removed", 0)]
    assert body["scenes"][0]["scene_id"] == clips[0]["scene_id"]


def test_two_scenes_that_swap_places_report_one_move(env: ApiEnv) -> None:
    draft = seed_draft(env)
    clips = _clips(env, draft.timeline_id)
    new = _derive(env, draft)

    def swap(data: dict[str, Any]) -> None:
        video = data["tracks"]["video"]
        video[1], video[2] = video[2], video[1]

    _edit(env, new, swap)
    body = _diff(env, new).json()
    assert len(body["scenes"]) == 1
    [moved] = body["scenes"]
    assert moved["change"] == "moved"
    assert {moved["old_index"], moved["new_index"]} == {1, 2}
    assert moved["scene_id"] in {clips[1]["scene_id"], clips[2]["scene_id"]}
    clean(moved["message"])


def test_a_cut_that_starts_or_ends_elsewhere_is_trimmed(env: ApiEnv) -> None:
    draft = seed_draft(env)
    clips = _clips(env, draft.timeline_id)
    new = _derive(env, draft)
    _edit(
        env,
        new,
        lambda d: d["tracks"]["video"][0].update(source_out_ms=clips[0]["source_out_ms"] - 200),
    )
    [change] = _diff(env, new).json()["scenes"]
    assert change["change"] == "trimmed" and change["old_index"] == change["new_index"] == 0
    assert change["old_span"]["end_ms"] - change["new_span"]["end_ms"] == 200
    clean(change["message"])


def test_transitions_and_effects_of_a_kept_scene(env: ApiEnv) -> None:
    draft = seed_draft(env)
    clips = _clips(env, draft.timeline_id)
    new = _derive(env, draft)

    def edit(data: dict[str, Any]) -> None:
        video = data["tracks"]["video"]
        video[0]["transition_out"] = "dissolve"
        video[1]["motion"] = "zoom_in"
        video[1]["steam"] = True
        video[2]["sticker"] = "fire"

    _edit(env, new, edit)
    body = _diff(env, new).json()
    assert body["scenes"] == []
    [transition] = body["transitions"]
    assert transition["scene_id"] == clips[0]["scene_id"]
    assert (transition["old_index"], transition["new_index"]) == (0, 0)
    assert (transition["before"], transition["after"]) == ("cut", "dissolve")
    assert (transition["before_label"], transition["after_label"]) == ("Cắt thẳng", "Mờ chồng")
    effects = {(e["new_index"], e["field"]): e for e in body["effects"]}
    assert set(effects) == {(1, "motion"), (1, "steam"), (2, "sticker")}
    assert (effects[1, "motion"]["before"], effects[1, "motion"]["after"]) == ("none", "zoom_in")
    assert (effects[1, "steam"]["before"], effects[1, "steam"]["after"]) == (False, True)
    assert effects[1, "motion"]["field_label"] == "Chuyển động"
    assert body["total_changes"] == 4
    for change in [transition, *body["effects"]]:
        clean(change["message"])


def test_texts_edited_added_removed_and_retimed(env: ApiEnv) -> None:
    draft = seed_draft(env, hook="Mâm cơm đầy ắp")
    old_texts = [dict(t) for t in _stored_texts(env, draft.timeline_id)]
    new = _derive(env, draft)

    def edit(data: dict[str, Any]) -> None:
        texts = data["tracks"]["text"]
        hook = next(t for t in texts if t["style"] == "hook_primary")
        hook["text"] = "Mâm cơm nóng hổi"
        data["hook"] = "Mâm cơm nóng hổi"
        cta = next(t for t in texts if t["style"] == "cta")
        cta["start_ms"] = cta["start_ms"] - 500
        texts.append({"text": "Chỉ 30 phút", "start_ms": 8000, "end_ms": 10000, "style": "body"})

    _edit(env, new, edit)
    body = _diff(env, new).json()
    by_kind = {(t["change"], t["style"]): t for t in body["texts"]}
    edited = by_kind["edited", "hook_primary"]
    assert (
        edited["before"]["text"] == old_texts[0]["text"]
        or edited["before"]["text"] == "Mâm cơm đầy ắp"
    )
    assert edited["after"]["text"] == "Mâm cơm nóng hổi"
    assert by_kind["added", "body"]["after"]["text"] == "Chỉ 30 phút"
    assert (
        by_kind["retimed", "cta"]["after"]["start_ms"]
        == by_kind["retimed", "cta"]["before"]["start_ms"] - 500
    )
    assert [f["field"] for f in body["fields"]] == ["hook"]
    assert body["fields"][0]["after"] == "Mâm cơm nóng hổi"
    for change in [*body["texts"], *body["fields"]]:
        clean(change["message"])


def test_a_text_that_was_taken_out(env: ApiEnv) -> None:
    draft = seed_draft(env)
    new = _derive(env, draft)
    removed = _edit(env, new, lambda d: d["tracks"]["text"].pop())  # the closing text
    [change] = [t for t in _diff(env, new).json()["texts"]]
    assert change["change"] == "removed" and change["after"] is None
    assert change["before"]["text"]
    assert len(removed["tracks"]["text"]) == len(_stored_texts(env, draft.timeline_id)) - 1


def _stored_texts(env: ApiEnv, timeline_id: uuid.UUID) -> list[dict[str, Any]]:
    with env.factory() as session:
        row = session.get(Timeline, timeline_id)
        assert row is not None
        texts: list[dict[str, Any]] = row.data["tracks"]["text"]
        return texts


def test_the_video_of_the_version_before_is_offered_when_it_exists(env: ApiEnv) -> None:
    draft = seed_draft(env)
    new = _derive(env, draft)
    assert _diff(env, new).json()["previous_review_url"] is None  # nothing was built yet
    render = seed_render(env, draft.timeline_id, RenderStatus.AWAITING_HUMAN_REVIEW)
    body = _diff(env, new).json()
    assert body["previous_render_id"] == str(render)
    assert body["previous_review_url"] == f"/api/media/render-{render}-review"
    assert body["previous_preview_url"] == f"/api/media/render-{render}-preview"
    failed = seed_render(env, draft.timeline_id, RenderStatus.FAILED, with_files=False)
    body = _diff(env, new).json()  # a failed build has no video: the one before it is offered
    assert body["previous_render_id"] == str(render) and str(failed) != body["previous_render_id"]


def test_a_deleted_previous_version_is_said_so(env: ApiEnv) -> None:
    draft = seed_draft(env)
    new = _derive(env, draft)
    with env.factory() as session:
        row = session.get(Timeline, draft.timeline_id)
        assert row is not None
        script = session.get(Script, row.script_id)
        session.delete(row)
        session.flush()
        if script is not None:
            session.delete(script)
        session.commit()
    body = _diff(env, new).json()
    assert body["relation"] == "revision" and body["previous_missing"] is True
    assert body["previous_timeline_id"] == str(draft.timeline_id)
    assert body["changed"] is False and body["scenes"] == []


def test_an_unknown_script_is_not_found(env: ApiEnv) -> None:
    assert _diff(env, uuid.uuid4()).status_code == 404


# ------------------------------------------------------------------ LineageScene.has_source_text


def _lineage_scene(env: ApiEnv, draft: Draft, index: int) -> dict[str, Any]:
    res = env.client.get(f"/api/timelines/{draft.timeline_id}", headers=env.headers)
    assert res.status_code == 200, res.text
    scene: dict[str, Any] = res.json()["lineage"]["clips"][index]["scene"]
    return scene


def test_a_scene_with_text_in_the_picture_says_so(env: ApiEnv) -> None:
    draft = seed_draft(env)
    clips = _clips(env, draft.timeline_id)
    first, second, third = (uuid.UUID(c["scene_id"]) for c in clips[:3])
    with env.factory() as session:
        one = session.get(Scene, first)
        two = session.get(Scene, second)
        three = session.get(Scene, third)
        assert one is not None and two is not None and three is not None
        one.ocr = [{"text": "Bún chả Hà Nội", "confidence": 0.9}]
        two.ocr = [{"text": "   ", "confidence": 0.9}, {"confidence": 0.5}]
        three.ocr = None
        session.commit()
    assert _lineage_scene(env, draft, 0)["has_source_text"] is True
    assert _lineage_scene(env, draft, 1)["has_source_text"] is False  # blank spans are no text
    assert _lineage_scene(env, draft, 2)["has_source_text"] is False
