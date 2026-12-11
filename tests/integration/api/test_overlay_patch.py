"""PATCH /timelines/{id}/overlays and POST /timelines/{id}/overlay-layout (phase B, task G3): where
the texts and effects sit, their look, the font pack and the checklist corner; the server checks
the result with the planning schema and the safe zone, saves it, writes one feedback event per
change (before/after) and has the old renders rebuilt."""

import re
import uuid
from typing import Any

from sqlalchemy import select
from tests.integration.api.conftest import ApiEnv
from tests.integration.api.seeds import Draft, seed_draft, seed_render

from vian_studio.domain.enums import RenderStatus
from vian_studio.models import FeedbackEvent, RenderJob, Scene, Timeline
from vian_studio.planning.formats import FORMATS

BANNED = [
    r"\bconcepts?\b", r"\bclaims?\b", r"\bjobs?\b", r"\bQC\b", r"\bverdicts?\b", r"\bevidence\b",
    r"\btimelines?\b", r"\bstoryboards?\b", r"\bjson\b", r"\bsemantic\b", r"\bplacement\b",
]  # fmt: skip
CENTRE = {"x": 0.5, "y": 0.5}


def clean(text: str) -> None:
    for pattern in BANNED:
        assert not re.search(pattern, text, re.IGNORECASE), f"{pattern!r} in {text!r}"


BODY = {
    "text": "Nóng hổi vừa ra lò",
    "start_ms": 8000,
    "end_ms": 11000,
    "style": "body",
    "position": "middle",
}


def _seed(env: ApiEnv, **kwargs: Any) -> Draft:
    """A script with a hook, a closing text and one body text (the seed has no body text)."""
    draft = seed_draft(env, hook="Mâm cơm đầy ắp", **kwargs)
    with env.factory() as session:
        row = session.get(Timeline, draft.timeline_id)
        assert row is not None
        data = dict(row.data)
        tracks = dict(data["tracks"])
        tracks["text"] = [*tracks["text"], dict(BODY)]
        row.data = {**data, "tracks": tracks}
        session.commit()
    return draft


def _detail(env: ApiEnv, draft: Draft) -> dict[str, Any]:
    res = env.client.get(f"/api/timelines/{draft.timeline_id}", headers=env.headers)
    assert res.status_code == 200, res.text
    body: dict[str, Any] = res.json()
    return body


def _patch(env: ApiEnv, draft: Draft, body: dict[str, Any], *, stale: str | None = None) -> Any:
    """PATCH with the version the editor last read (or `stale`)."""
    updated_at = stale or _detail(env, draft)["updated_at"]
    return env.client.patch(
        f"/api/timelines/{draft.timeline_id}/overlays",
        headers=env.headers,
        json={"updated_at": updated_at, **body},
    )


def _stored(env: ApiEnv, draft: Draft) -> dict[str, Any]:
    with env.factory() as session:
        row = session.get(Timeline, draft.timeline_id)
        assert row is not None
        data: dict[str, Any] = row.data
        return data


def _events(env: ApiEnv, draft: Draft) -> list[FeedbackEvent]:
    with env.factory() as session:
        rows = session.scalars(
            select(FeedbackEvent)
            .where(FeedbackEvent.timeline_id == draft.timeline_id)
            .order_by(FeedbackEvent.created_at, FeedbackEvent.id)
        ).all()
        session.expunge_all()
        return list(rows)


def _text_index(env: ApiEnv, draft: Draft, style: str) -> int:
    texts = _stored(env, draft)["tracks"]["text"]
    return next(i for i, t in enumerate(texts) if t["style"] == style)


def _set_clip(env: ApiEnv, draft: Draft, index: int, **fields: Any) -> None:
    """Put fields straight on a stored clip (how the tests give a clip a sticker)."""
    with env.factory() as session:
        row = session.get(Timeline, draft.timeline_id)
        assert row is not None
        data = dict(row.data)
        tracks = dict(data["tracks"])
        video = [dict(c) for c in tracks["video"]]
        video[index].update(fields)
        tracks["video"] = video
        row.data = {**data, "tracks": tracks}
        session.commit()


# ------------------------------------------------------------------ texts


def test_move_a_text_saves_the_placement_and_records_before_and_after(env: ApiEnv) -> None:
    draft = _seed(env)
    index = _text_index(env, draft, "body")
    first = _detail(env, draft)
    res = _patch(env, draft, {"texts": [{"index": index, "placement": {**CENTRE, "scale": 1.2}}]})
    assert res.status_code == 200, res.text
    body = res.json()
    placed = {"x": 0.5, "y": 0.5, "scale": 1.2, "rotation": 0.0}
    assert body["timeline"]["data"]["tracks"]["text"][index]["placement"] == placed
    assert _stored(env, draft)["tracks"]["text"][index]["placement"] == placed
    assert body["timeline"]["updated_at"] != first["updated_at"]  # the next patch uses this one
    assert body["events"] == 1 and body["invalidated_renders"] == []
    [event] = _events(env, draft)
    assert (event.source, event.kind, event.status) == ("editor", "overlay_move", "applied")
    assert event.target_ref == f"overlay:{index}"
    assert event.at_ms == first["data"]["tracks"]["text"][index]["start_ms"]
    assert event.before == {"placement": None}
    assert event.after == {"placement": placed}
    assert event.concept_id is not None and event.timeline_id == draft.timeline_id


def test_a_second_move_records_the_first_placement_as_before(env: ApiEnv) -> None:
    draft = _seed(env)
    index = _text_index(env, draft, "body")
    assert _patch(env, draft, {"texts": [{"index": index, "placement": CENTRE}]}).status_code == 200
    moved = {"x": 0.4, "y": 0.45, "scale": 1.0, "rotation": 10.0}
    res = _patch(env, draft, {"texts": [{"index": index, "placement": moved}]})
    assert res.status_code == 200, res.text
    last = _events(env, draft)[-1]
    assert last.before == {"placement": {"x": 0.5, "y": 0.5, "scale": 1.0, "rotation": 0.0}}
    assert last.after == {"placement": moved}


def test_the_look_and_accent_of_a_text_are_one_style_event(env: ApiEnv) -> None:
    draft = _seed(env)
    index = _text_index(env, draft, "body")
    res = _patch(env, draft, {"texts": [{"index": index, "look": "16b", "accent": "earth_orange"}]})
    assert res.status_code == 200, res.text
    stored = _stored(env, draft)["tracks"]["text"][index]
    assert (stored["look"], stored["accent"]) == ("16b", "earth_orange")
    [event] = _events(env, draft)
    assert event.kind == "overlay_style" and event.target_ref == f"overlay:{index}"
    assert event.before == {"look": None, "accent": None}
    assert event.after == {"look": "16b", "accent": "earth_orange"}


def test_a_change_of_text_is_a_text_edit_event(env: ApiEnv) -> None:
    draft = _seed(env)
    index = _text_index(env, draft, "body")
    old = _stored(env, draft)["tracks"]["text"][index]["text"]
    res = _patch(env, draft, {"texts": [{"index": index, "text": "Thơm lừng cả gian bếp"}]})
    assert res.status_code == 200, res.text
    assert _stored(env, draft)["tracks"]["text"][index]["text"] == "Thơm lừng cả gian bếp"
    [event] = _events(env, draft)
    assert event.kind == "text_edit"
    assert event.before == {"text": old} and event.after == {"text": "Thơm lừng cả gian bếp"}


def test_the_hook_text_is_not_edited_here_and_a_lost_highlight_is_refused(env: ApiEnv) -> None:
    draft = _seed(env)
    hook = _text_index(env, draft, "hook_primary")
    res = _patch(env, draft, {"texts": [{"index": hook, "text": "Hook khác hẳn"}]})
    assert res.status_code == 422
    assert res.json()["error"]["code"] == "hook_text_elsewhere"
    clean(res.json()["error"]["message"])
    assert _events(env, draft) == []
    body = _text_index(env, draft, "body")
    with env.factory() as session:
        row = session.get(Timeline, draft.timeline_id)
        assert row is not None
        data = dict(row.data)
        texts = [dict(t) for t in data["tracks"]["text"]]
        phrase = texts[body]["text"].split(" ")[0]
        texts[body].update(animation="highlight", highlight_text=phrase)
        row.data = {**data, "tracks": {**data["tracks"], "text": texts}}
        session.commit()
    lost = _patch(env, draft, {"texts": [{"index": body, "text": "Hoàn toàn khác"}]})
    assert lost.status_code == 422
    assert lost.json()["error"]["code"] == "highlight_phrase_lost"
    clean(lost.json()["error"]["message"])
    assert _events(env, draft) == []


def test_a_placement_outside_the_safe_zone_is_refused_and_nothing_is_saved(env: ApiEnv) -> None:
    draft = _seed(env)
    index = _text_index(env, draft, "body")
    before = _stored(env, draft)
    for y in (0.97, 0.03):  # the button area, the top bar
        res = _patch(env, draft, {"texts": [{"index": index, "placement": {"x": 0.5, "y": y}}]})
        assert res.status_code == 422, res.text
        error = res.json()["error"]
        assert error["code"] == "text_safe_zone"
        assert "vùng an toàn" in error["message"]
        clean(error["message"])
    side = _patch(env, draft, {"texts": [{"index": index, "placement": {"x": 0.98, "y": 0.5}}]})
    assert side.status_code == 422 and side.json()["error"]["code"] == "text_safe_zone"
    assert _stored(env, draft) == before and _events(env, draft) == []


def test_a_text_smaller_than_48_px_after_the_scale_is_refused(env: ApiEnv) -> None:
    draft = _seed(env)
    body = _text_index(env, draft, "body")
    hook = _text_index(env, draft, "hook_primary")
    small = _patch(env, draft, {"texts": [{"index": body, "placement": {**CENTRE, "scale": 0.5}}]})
    assert small.status_code == 422, small.text
    error = small.json()["error"]
    assert error["code"] == "text_too_small"
    assert "48" in error["message"]
    clean(error["message"])
    # the hook has a floor of 52 px: 72 px x 0.7 = 50 px
    hook_small = _patch(
        env, draft, {"texts": [{"index": hook, "placement": {**CENTRE, "scale": 0.7}}]}
    )
    assert hook_small.status_code == 422
    assert hook_small.json()["error"]["code"] == "text_too_small"
    assert "52" in hook_small.json()["error"]["message"]
    # 56 px x 0.9 = 50 px is fine
    fine = _patch(env, draft, {"texts": [{"index": body, "placement": {**CENTRE, "scale": 0.9}}]})
    assert fine.status_code == 200, fine.text
    assert len(_events(env, draft)) == 1


def test_a_turn_or_scale_outside_the_limits_is_refused(env: ApiEnv) -> None:
    draft = _seed(env)
    index = _text_index(env, draft, "body")
    for placement in (
        {**CENTRE, "rotation": 45},
        {**CENTRE, "scale": 3},
        {"x": 1.5, "y": 0.5},
    ):
        res = _patch(env, draft, {"texts": [{"index": index, "placement": placement}]})
        assert res.status_code == 422, placement
    assert _events(env, draft) == []


def test_a_text_that_is_not_in_the_video_is_refused(env: ApiEnv) -> None:
    draft = _seed(env)
    res = _patch(env, draft, {"texts": [{"index": 99, "placement": CENTRE}]})
    assert res.status_code == 422
    assert res.json()["error"]["code"] == "text_out_of_range"
    clean(res.json()["error"]["message"])


def test_setting_a_placement_back_to_null_takes_it_out_of_the_stored_script(env: ApiEnv) -> None:
    draft = _seed(env)
    original = _stored(env, draft)
    index = _text_index(env, draft, "body")
    assert _patch(env, draft, {"texts": [{"index": index, "placement": CENTRE}]}).status_code == 200
    cleared = _patch(env, draft, {"texts": [{"index": index, "placement": None}]})
    assert cleared.status_code == 200, cleared.text
    # byte for byte what it was, except that a person has touched the text (T11g: origin 'user')
    original["tracks"]["text"][index]["origin"] = "user"
    assert _stored(env, draft) == original
    last = _events(env, draft)[-1]
    assert last.after == {"placement": None}


# ------------------------------------------------------------------ clips' effects, checklist, font


def test_the_placement_of_an_effect_of_a_clip(env: ApiEnv) -> None:
    draft = _seed(env)
    _set_clip(env, draft, 2, sticker="fire")
    spot = {"x": 0.65, "y": 0.35, "scale": 1.5, "rotation": -12.0}  # the turned box ends at 915
    res = _patch(env, draft, {"clips": [{"clip_index": 2, "placements": {"sticker": spot}}]})
    assert res.status_code == 200, res.text
    assert _stored(env, draft)["tracks"]["video"][2]["placements"] == {"sticker": spot}
    [event] = _events(env, draft)
    assert event.kind == "overlay_move"
    assert event.target_ref == "sticker:clip2" and event.clip_index == 2
    assert event.scene_ref == draft.library.scene_ids[2]
    assert event.before == {"placement": None} and event.after == {"placement": spot}
    cleared = _patch(env, draft, {"clips": [{"clip_index": 2, "placements": {"sticker": None}}]})
    assert cleared.status_code == 200, cleared.text
    assert "placements" not in _stored(env, draft)["tracks"]["video"][2]  # an empty dict is None


def test_an_effect_the_clip_does_not_have_or_outside_the_safe_zone_is_refused(
    env: ApiEnv,
) -> None:
    draft = _seed(env)
    missing = _patch(
        env, draft, {"clips": [{"clip_index": 1, "placements": {"sticker": {**CENTRE}}}]}
    )
    assert missing.status_code == 422
    assert missing.json()["error"]["code"] == "effect_not_in_clip"
    clean(missing.json()["error"]["message"])
    _set_clip(env, draft, 1, sticker="heart")
    outside = _patch(
        env, draft, {"clips": [{"clip_index": 1, "placements": {"sticker": {"x": 0.5, "y": 0.95}}}]}
    )
    assert outside.status_code == 422
    assert outside.json()["error"]["code"] == "placement_safe_zone"
    assert "vùng an toàn" in outside.json()["error"]["message"]
    clean(outside.json()["error"]["message"])
    gone = _patch(env, draft, {"clips": [{"clip_index": 50, "placements": {"sticker": None}}]})
    assert gone.status_code == 422 and gone.json()["error"]["code"] == "clip_out_of_range"
    assert _events(env, draft) == []


def test_an_effect_whose_box_spills_out_of_the_safe_zone_is_refused_though_its_centre_is_in(
    env: ApiEnv,
) -> None:
    draft = _seed(env)
    _set_clip(env, draft, 2, sticker="fire", steam=True)

    def place(slot: str, **spot: float) -> Any:
        return _patch(env, draft, {"clips": [{"clip_index": 2, "placements": {slot: spot}}]})

    # the old spot of this test: the centre is inside but the turned, scaled picture ends at 969
    spill = place("sticker", x=0.7, y=0.35, scale=1.5, rotation=-12.0)
    assert spill.status_code == 422
    assert spill.json()["error"]["code"] == "placement_safe_zone"
    assert "hình dán của cảnh 3" in spill.json()["error"]["message"].lower()
    clean(spill.json()["error"]["message"])
    half_turn = place("sticker", x=240 / 1080, y=0.5, scale=1.0, rotation=30.0)
    assert half_turn.status_code == 422  # the turn widens the box past the left edge
    too_big = place("steam", x=0.5, y=0.5, scale=2.0)
    assert too_big.status_code == 422 and "quá lớn" in too_big.json()["error"]["message"]
    assert "placements" not in _stored(env, draft)["tracks"]["video"][2]
    assert _events(env, draft) == []
    edge = place("sticker", x=240 / 1080, y=0.5)  # the picture touches the edge exactly
    assert edge.status_code == 200, edge.text
    assert _stored(env, draft)["tracks"]["video"][2]["placements"]["sticker"]["x"] == 240 / 1080
    steam = place("steam", x=0.5, y=0.5)
    assert steam.status_code == 200, steam.text


def test_the_font_pack_and_the_checklist_corner_are_saved_and_cleared(env: ApiEnv) -> None:
    draft = _seed(env)
    corner = {"x": 0.3, "y": 0.4, "scale": 1.0, "rotation": 0.0}
    res = _patch(env, draft, {"font_pack": "p3", "checklist_at": corner})
    assert res.status_code == 200, res.text
    data = _stored(env, draft)
    assert data["font_pack"] == "p3" and data["checklist_at"] == corner
    kinds = {e.target_ref: (e.kind, e.before, e.after) for e in _events(env, draft)}
    assert kinds["font_pack"] == ("overlay_style", {"font_pack": None}, {"font_pack": "p3"})
    assert kinds["checklist"] == ("overlay_move", {"placement": None}, {"placement": corner})
    off = _patch(env, draft, {"font_pack": None, "checklist_at": None})
    assert off.status_code == 200, off.text
    data = _stored(env, draft)
    assert "font_pack" not in data and "checklist_at" not in data
    outside = _patch(env, draft, {"checklist_at": {"x": 0.5, "y": 0.99}})
    assert outside.status_code == 422
    assert outside.json()["error"]["code"] == "placement_safe_zone"
    assert _patch(env, draft, {"font_pack": "nope"}).status_code == 422


# ------------------------------------------------------------------ the request as a whole


def test_a_request_that_changes_nothing_saves_and_records_nothing(env: ApiEnv) -> None:
    draft = _seed(env)
    index = _text_index(env, draft, "body")
    first = _detail(env, draft)
    res = _patch(env, draft, {"texts": [{"index": index, "placement": None}], "font_pack": None})
    assert res.status_code == 200, res.text
    assert res.json()["events"] == 0
    assert _detail(env, draft)["updated_at"] == first["updated_at"]
    assert _stored(env, draft) == first["data"]
    assert _events(env, draft) == []


def test_an_empty_request_is_refused(env: ApiEnv) -> None:
    draft = _seed(env)
    assert _patch(env, draft, {}).status_code == 422
    assert _patch(env, draft, {"texts": [], "clips": []}).status_code == 422


def test_one_bad_change_saves_none_of_the_batch_and_a_batch_shares_one_id(env: ApiEnv) -> None:
    draft = _seed(env)
    body = _text_index(env, draft, "body")
    hook = _text_index(env, draft, "hook_primary")
    before = _stored(env, draft)
    bad = _patch(
        env,
        draft,
        {
            "texts": [
                {"index": body, "placement": CENTRE},
                {"index": hook, "placement": {"x": 0.5, "y": 0.97}},
            ]
        },
    )
    assert bad.status_code == 422
    assert _stored(env, draft) == before and _events(env, draft) == []
    ok = _patch(
        env,
        draft,
        {
            "texts": [
                {"index": body, "placement": CENTRE},
                {"index": hook, "look": "20"},
            ],
            "reason_text": " Cho dễ đọc hơn ",
            "reason_codes": ["hard_to_read"],
        },
    )
    assert ok.status_code == 200, ok.text
    events = _events(env, draft)
    assert len(events) == 2
    assert events[0].batch_id is not None and events[0].batch_id == events[1].batch_id
    assert {e.reason_text for e in events} == {"Cho dễ đọc hơn"}
    assert events[0].reason_codes == ["hard_to_read"]


def test_two_people_editing_at_once_the_second_gets_a_conflict(env: ApiEnv) -> None:
    draft = _seed(env)
    index = _text_index(env, draft, "body")
    stale = _detail(env, draft)["updated_at"]
    assert _patch(env, draft, {"texts": [{"index": index, "placement": CENTRE}]}).status_code == 200
    late = _patch(
        env,
        draft,
        {"texts": [{"index": index, "placement": {"x": 0.4, "y": 0.3}}]},
        stale=stale,
    )
    assert late.status_code == 409
    assert late.json()["error"]["code"] == "timeline_changed"
    clean(late.json()["error"]["message"])
    assert _stored(env, draft)["tracks"]["text"][index]["placement"]["x"] == 0.5
    assert len(_events(env, draft)) == 1
    # the lock is on the version, not on the person: the fresh one goes through
    fresh = _patch(env, draft, {"texts": [{"index": index, "placement": {"x": 0.4, "y": 0.3}}]})
    assert fresh.status_code == 200, fresh.text


def test_a_missing_version_is_refused(env: ApiEnv) -> None:
    draft = _seed(env)
    res = env.client.patch(
        f"/api/timelines/{draft.timeline_id}/overlays",
        headers=env.headers,
        json={"font_pack": "p1"},
    )
    assert res.status_code == 422


def test_an_approved_script_cannot_be_changed_and_a_waiting_render_is_rebuilt(env: ApiEnv) -> None:
    draft = _seed(env)
    index = _text_index(env, draft, "body")
    render_id = seed_render(env, draft.timeline_id, RenderStatus.AWAITING_HUMAN_REVIEW)
    res = _patch(env, draft, {"texts": [{"index": index, "placement": CENTRE}]})
    assert res.status_code == 200, res.text
    assert res.json()["invalidated_renders"] == [str(render_id)]
    with env.factory() as session:
        row = session.get(RenderJob, render_id)
        assert row is not None and row.status is RenderStatus.REVISION_REQUESTED
    other = _seed(env)
    seed_render(env, other.timeline_id, RenderStatus.APPROVED)
    refused = _patch(env, other, {"font_pack": "p2"})
    assert refused.status_code == 409
    assert refused.json()["error"]["code"] == "timeline_approved"
    assert _events(env, other) == []


def test_an_unknown_script_is_404(env: ApiEnv) -> None:
    res = env.client.patch(
        f"/api/timelines/{uuid.uuid4()}/overlays",
        headers=env.headers,
        json={"updated_at": "2026-01-01T00:00:00Z", "font_pack": "p1"},
    )
    assert res.status_code == 404


def test_the_change_adds_only_what_was_asked_to_an_old_script(env: ApiEnv) -> None:
    draft = _seed(env)
    before = _stored(env, draft)
    index = _text_index(env, draft, "body")
    res = _patch(env, draft, {"texts": [{"index": index, "placement": CENTRE}]})
    assert res.status_code == 200, res.text
    after = _stored(env, draft)
    assert set(after) == set(before)
    assert after["tracks"]["video"] == before["tracks"]["video"]
    assert after["claims"] == before["claims"]
    for number, (old, new) in enumerate(
        zip(before["tracks"]["text"], after["tracks"]["text"], strict=True)
    ):
        if number == index:
            # T11g: the text is a person's now, so it also has its origin
            assert set(new) - set(old) == {"placement", "origin"}
        else:
            assert new == old


def test_editing_the_hook_text_keeps_the_look_placement_and_accent_of_the_hook(
    env: ApiEnv,
) -> None:
    draft = _seed(env)
    hook = _text_index(env, draft, "hook_primary")
    style = {"look": "16c", "accent": "beige", "placement": {"x": 0.5, "y": 0.3, "scale": 1.0}}
    assert _patch(env, draft, {"texts": [{"index": hook, **style}]}).status_code == 200
    kept = _stored(env, draft)["tracks"]["text"][hook]
    res = env.client.patch(
        f"/api/timelines/{draft.timeline_id}/text",
        headers=env.headers,
        json={"hook": "Bí quyết gia truyền thơm lừng"},
    )
    assert res.status_code == 200, res.text
    after = _stored(env, draft)["tracks"]["text"][hook]
    assert after["text"] == "Bí quyết gia truyền thơm lừng"
    assert (after["look"], after["accent"], after["placement"]) == (
        kept["look"],
        kept["accent"],
        kept["placement"],
    )


# ------------------------------------------------------------------ overlay-layout


def _layout(env: ApiEnv, draft: Draft, items: list[dict[str, Any]]) -> Any:
    return env.client.post(
        f"/api/timelines/{draft.timeline_id}/overlay-layout",
        headers=env.headers,
        json={"items": items},
    )


def test_overlay_layout_returns_the_box_the_server_draws(env: ApiEnv) -> None:
    draft = _seed(env)
    res = _layout(
        env,
        draft,
        [{"text": "Nóng hổi vừa ra lò", "style": "body", "placement": {"x": 0.5, "y": 0.5}}],
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["frame"] == {"width": 1080, "height": 1920}
    zone = body["safe_zone"]
    assert (zone["left"], zone["top"], zone["right"], zone["bottom"]) == (120, 200, 960, 1440)
    [item] = body["items"]
    assert item["fits"] is True and item["problems"] == []
    assert item["style"] == "body" and item["overlay_index"] is None
    assert item["lines"] == ["Nóng hổi vừa ra lò"]
    box = item["box"]
    assert box["width"] > 0 and box["height"] > 0
    assert item["center"]["x"] == 540.0
    assert abs(item["center"]["y"] - 960) <= 0.5  # centred on the placement (whole pixels)
    assert item["center"]["y"] == box["top"] + box["height"] / 2
    assert item["font_size"] >= item["min_font_size"] == 48
    assert item["rotation"] == 0.0
    assert item["bounds"]["left"] <= box["left"] and item["bounds"]["right"] >= box["left"]


def test_overlay_layout_turned_block_has_a_bigger_bounding_box(env: ApiEnv) -> None:
    draft = _seed(env)
    flat, turned = _layout(
        env,
        draft,
        [
            {"text": "Nóng hổi vừa ra lò", "style": "body", "placement": CENTRE},
            {
                "text": "Nóng hổi vừa ra lò",
                "style": "body",
                "placement": {**CENTRE, "rotation": 20},
            },
        ],
    ).json()["items"]
    assert turned["rotation"] == 20.0
    flat_high = flat["bounds"]["bottom"] - flat["bounds"]["top"]
    assert turned["bounds"]["bottom"] - turned["bounds"]["top"] > flat_high


def test_overlay_layout_says_in_plain_words_why_a_block_does_not_fit(env: ApiEnv) -> None:
    draft = _seed(env)
    low, small, wide = _layout(
        env,
        draft,
        [
            {"text": "Nóng hổi", "style": "body", "placement": {"x": 0.5, "y": 0.97}},
            {"text": "Nóng hổi", "style": "body", "placement": {**CENTRE, "scale": 0.5}},
            {"text": "TuSieuDaiKhongTheVuaVaoVungAnToanCuaKhungHinhVideo12345678901234567890",
             "style": "body", "placement": CENTRE},
        ],
    ).json()["items"]  # fmt: skip
    assert low["fits"] is False
    assert [p["code"] for p in low["problems"]] == ["outside_safe_zone"]
    assert [p["code"] for p in small["problems"]] == ["text_too_small"]
    assert "48" in small["problems"][0]["message"]
    assert "word_too_wide" in [p["code"] for p in wide["problems"]]
    for item in (low, small, wide):
        for problem in item["problems"]:
            clean(problem["message"])
            assert problem["message"].endswith(".")


def test_overlay_layout_of_a_stored_text_with_the_new_place(env: ApiEnv) -> None:
    draft = _seed(env)
    index = _text_index(env, draft, "body")
    stored = _stored(env, draft)["tracks"]["text"][index]
    res = _layout(
        env,
        draft,
        [
            {"overlay_index": index},
            {"overlay_index": index, "position": "top"},
            {"overlay_index": index, "placement": {"x": 0.5, "y": 0.4}},
        ],
    )
    assert res.status_code == 200, res.text
    own, higher, moved = res.json()["items"]
    assert own["overlay_index"] == index and own["style"] == stored["style"]
    assert own["lines"][0].startswith(stored["text"].split(" ")[0])
    assert abs(own["center"]["y"] - 960) <= 0.5  # the stored text sits in the middle
    assert higher["center"]["y"] < own["center"]["y"]  # a field given replaces the stored one
    assert abs(moved["center"]["y"] - 0.4 * 1920) <= 0.5


def test_overlay_layout_refuses_a_request_it_cannot_answer(env: ApiEnv) -> None:
    draft = _seed(env)
    assert _layout(env, draft, []).status_code == 422
    assert _layout(env, draft, [{"text": "Thiếu kiểu chữ"}]).status_code == 422
    assert _layout(env, draft, [{"style": "body"}]).status_code == 422
    assert _layout(env, draft, [{"overlay_index": 99}]).status_code == 422
    missing = env.client.post(
        f"/api/timelines/{uuid.uuid4()}/overlay-layout",
        headers=env.headers,
        json={"items": [{"text": "a", "style": "body"}]},
    )
    assert missing.status_code == 404
    # layout changes nothing
    assert _events(env, draft) == []


# ------------------------------------------------------------------ event ids (the undo button)


def test_overlays_patch_answers_with_the_id_kind_and_position_of_each_change(env: ApiEnv) -> None:
    draft = _seed(env)
    index = _text_index(env, draft, "body")
    _set_clip(env, draft, 2, sticker="fire")
    spot = {"x": 0.65, "y": 0.35, "scale": 1.5, "rotation": -12.0}
    res = _patch(
        env,
        draft,
        {
            "texts": [{"index": index, "placement": {**CENTRE, "scale": 1.2}}],
            "clips": [{"clip_index": 2, "placements": {"sticker": spot}}],
        },
    )
    assert res.status_code == 200, res.text
    body = res.json()
    events = _events(env, draft)
    assert body["events"] == len(events) == 2
    # a clip change comes after the texts: its position counts the texts first
    assert body["event_ids"] == [
        {"id": str(events[0].id), "kind": "overlay_move", "op_index": 0},
        {"id": str(events[1].id), "kind": "overlay_move", "op_index": 1},
    ]
    noop = _patch(env, draft, {"font_pack": None})
    assert noop.status_code == 200, noop.text
    assert noop.json()["events"] == 0 and noop.json()["event_ids"] == []


# ------------------------------------------------------------------ the lid moment (R1e)

POT = {
    "version": "owlv2-base-v3",
    "keyframe": "k.jpg",
    "boxes": [{"label": "pot", "box": [0.1, 0.1, 0.6, 0.6], "score": 0.7, "steam_ok": False}],
}
BOWL = {
    "version": "owlv2-base-v3",
    "keyframe": "k.jpg",
    "boxes": [{"label": "bowl", "box": [0.1, 0.1, 0.6, 0.6], "score": 0.7, "steam_ok": True}],
}


def _set_regions(env: ApiEnv, draft: Draft, clip_index: int, regions: dict[str, Any]) -> None:
    scene_id = _stored(env, draft)["tracks"]["video"][clip_index]["scene_id"]
    with env.factory() as session:
        scene = session.get(Scene, uuid.UUID(scene_id))
        assert scene is not None
        scene.regions = regions
        session.commit()


def _length(env: ApiEnv, draft: Draft, clip_index: int) -> int:
    clip = _stored(env, draft)["tracks"]["video"][clip_index]
    return int(clip["source_out_ms"]) - int(clip["source_in_ms"])


def _open(clip_index: int, value: int | None) -> dict[str, Any]:
    return {"clips": [{"clip_index": clip_index, "steam_open_ms": value}]}


def test_the_lid_moment_is_saved_with_one_style_event_before_and_after(env: ApiEnv) -> None:
    draft = _seed(env)
    res = _patch(env, draft, _open(2, 1_500))
    assert res.status_code == 200, res.text
    assert _stored(env, draft)["tracks"]["video"][2]["steam_open_ms"] == 1_500
    [event] = _events(env, draft)
    assert (event.source, event.kind, event.status) == ("editor", "overlay_style", "applied")
    assert event.target_ref == "steam_open:clip2" and event.clip_index == 2
    assert event.scene_ref == draft.library.scene_ids[2]
    assert event.before == {"steam_open_ms": None} and event.after == {"steam_open_ms": 1_500}
    again = _patch(env, draft, _open(2, 2_000))
    assert again.status_code == 200, again.text
    last = _events(env, draft)[-1]
    assert last.before == {"steam_open_ms": 1_500} and last.after == {"steam_open_ms": 2_000}
    same = _patch(env, draft, _open(2, 2_000))
    assert same.status_code == 200 and same.json()["events"] == 0  # nothing changed
    gone = _patch(env, draft, _open(2, None))
    assert gone.status_code == 200, gone.text
    assert "steam_open_ms" not in _stored(env, draft)["tracks"]["video"][2]  # back to old bytes


def test_a_lid_moment_outside_the_clip_is_refused_and_nothing_is_saved(env: ApiEnv) -> None:
    draft = _seed(env)
    length = _length(env, draft, 2)
    last = _patch(env, draft, _open(2, length - 1))
    assert last.status_code == 200, last.text  # the last millisecond is still inside the clip
    past = _patch(env, draft, _open(2, length))
    assert past.status_code == 422
    assert past.json()["error"]["code"] == "steam_open_out_of_range"
    assert "cảnh 3" in past.json()["error"]["message"]
    clean(past.json()["error"]["message"])
    assert _patch(env, draft, _open(2, -1)).status_code == 422
    assert _patch(env, draft, {"clips": [{"clip_index": 2}]}).status_code == 422  # asks for nothing
    assert _patch(env, draft, _open(50, 100)).json()["error"]["code"] == "clip_out_of_range"
    assert _stored(env, draft)["tracks"]["video"][2]["steam_open_ms"] == length - 1
    assert len(_events(env, draft)) == 1


def test_the_lid_moment_and_a_placement_go_in_one_request(env: ApiEnv) -> None:
    draft = _seed(env)
    _set_clip(env, draft, 2, steam=True)
    res = _patch(
        env,
        draft,
        {
            "clips": [
                {
                    "clip_index": 2,
                    "steam_open_ms": 900,
                    "placements": {"steam": {"x": 0.5, "y": 0.5}},
                }
            ]
        },
    )
    assert res.status_code == 200, res.text
    video = _stored(env, draft)["tracks"]["video"][2]
    assert video["steam_open_ms"] == 900 and video["placements"]["steam"]["x"] == 0.5
    assert [e.kind for e in _events(env, draft)] == ["overlay_style", "overlay_move"]
    assert res.json()["events"] == 2


def test_the_moment_cannot_be_taken_from_steam_over_a_pot_but_can_from_a_bowl(env: ApiEnv) -> None:
    draft = _seed(env)
    _set_clip(env, draft, 2, steam=True, steam_open_ms=1_000)
    _set_regions(env, draft, 2, POT)
    refused = _patch(env, draft, _open(2, None))
    assert refused.status_code == 422
    assert refused.json()["error"]["code"] == "steam_needs_lid_time"
    assert "cảnh 3" in refused.json()["error"]["message"].lower()
    clean(refused.json()["error"]["message"])
    assert _stored(env, draft)["tracks"]["video"][2]["steam_open_ms"] == 1_000
    changed = _patch(env, draft, _open(2, 1_200))  # moving it is fine
    assert changed.status_code == 200, changed.text
    _set_regions(env, draft, 2, BOWL)
    assert _patch(env, draft, _open(2, None)).status_code == 200


def test_overlay_layout_says_which_clips_need_the_lid_moment(env: ApiEnv) -> None:
    draft = _seed(env)
    _set_clip(env, draft, 1, steam=True)
    _set_clip(env, draft, 2, steam=True, steam_open_ms=700)
    _set_regions(env, draft, 1, POT)
    _set_regions(env, draft, 2, POT)
    _set_regions(env, draft, 3, BOWL)
    res = _layout(env, draft, [{"text": "Nóng hổi", "style": "body"}])
    assert res.status_code == 200, res.text
    clips = {c["clip_index"]: c for c in res.json()["clips"]}
    assert len(clips) == len(_stored(env, draft)["tracks"]["video"])
    assert clips[1] == {
        "clip_index": 1,
        "steam": True,
        "steam_open_ms": None,
        "steam_needs_lid_time": True,
    }
    assert clips[2]["steam_open_ms"] == 700 and clips[2]["steam_needs_lid_time"] is False
    assert clips[3]["steam_needs_lid_time"] is False  # a bowl has no lid
    assert clips[0]["steam_needs_lid_time"] is False  # no regions: as before
    done = _patch(env, draft, _open(1, 500))
    assert done.status_code == 200, done.text
    after = {
        c["clip_index"]: c
        for c in _layout(env, draft, [{"text": "a", "style": "body"}]).json()["clips"]
    }
    assert after[1]["steam_needs_lid_time"] is False and after[1]["steam_open_ms"] == 500


# ------------------------------------------------------------------ the reveal of a text (E-anim)


def _anim_patch(env: ApiEnv, draft: Draft, index: int, **fields: Any) -> Any:
    return _patch(env, draft, {"texts": [{"index": index, **fields}]})


def test_the_reveal_of_a_text_is_saved_as_one_style_event(env: ApiEnv) -> None:
    draft = _seed(env)
    index = _text_index(env, draft, "body")
    res = _anim_patch(env, draft, index, animation="wave")
    assert res.status_code == 200, res.text
    assert _stored(env, draft)["tracks"]["text"][index]["animation"] == "wave"
    assert res.json()["warnings"] == []
    [event] = _events(env, draft)
    assert (event.kind, event.target_ref) == ("overlay_style", f"overlay:{index}")
    assert event.before == {"animation": "none"} and event.after == {"animation": "wave"}
    again = _anim_patch(env, draft, index, animation="wave")  # the same value: nothing to record
    assert again.status_code == 200 and again.json()["events"] == 0
    assert len(_events(env, draft)) == 1


def test_a_reveal_outside_the_format_is_refused_in_vietnamese(env: ApiEnv) -> None:
    draft = _seed(env)
    index = _text_index(env, draft, "body")
    before = _stored(env, draft)
    assert "typewriter" not in FORMATS["story"].allowed_animations
    res = _anim_patch(env, draft, index, animation="typewriter")
    assert res.status_code == 422
    error = res.json()["error"]
    assert error["code"] == "animation_not_allowed"
    assert "Gõ chữ" in error["message"] and FORMATS["story"].name in error["message"]
    clean(error["message"])
    assert not re.search(r"typewriter", error["message"])
    assert _stored(env, draft) == before and _events(env, draft) == []
    assert _anim_patch(env, draft, index, animation="no_such_reveal").status_code == 422


def test_a_turned_text_keeps_its_reveal_and_is_told_it_is_drawn_as_fade(env: ApiEnv) -> None:
    draft = _seed(env)
    index = _text_index(env, draft, "body")
    turned = {"x": 0.5, "y": 0.5, "scale": 1.0, "rotation": 10.0}
    res = _anim_patch(env, draft, index, animation="wave", placement=turned)
    assert res.status_code == 200, res.text
    assert _stored(env, draft)["tracks"]["text"][index]["animation"] == "wave"  # as asked
    (note,) = res.json()["warnings"]
    assert f"Chữ số {index + 1}" in note and "Nổi sóng" in note and "Hiện dần" in note
    clean(note)
    assert not re.search(r"[a-z]+_[a-z]+", note)
    kept = _anim_patch(env, draft, index, animation="pop")  # pop is drawn on a turned text
    assert kept.status_code == 200, kept.text
    assert kept.json()["warnings"] == []


def test_highlight_needs_its_phrase_and_leaving_it_takes_the_phrase_away(env: ApiEnv) -> None:
    draft = _seed(env)
    index = _text_index(env, draft, "body")
    bare = _anim_patch(env, draft, index, animation="highlight")
    assert bare.status_code == 422
    assert bare.json()["error"]["code"] == "highlight_phrase_needed"
    clean(bare.json()["error"]["message"])
    lost = _anim_patch(env, draft, index, animation="highlight", highlight_text="không có đâu")
    assert lost.status_code == 422
    assert lost.json()["error"]["code"] == "highlight_phrase_needed"
    assert _events(env, draft) == []
    ok = _anim_patch(env, draft, index, animation="highlight", highlight_text="vừa ra lò")
    assert ok.status_code == 200, ok.text
    stored = _stored(env, draft)["tracks"]["text"][index]
    assert (stored["animation"], stored["highlight_text"]) == ("highlight", "vừa ra lò")
    [event] = _events(env, draft)
    assert event.before == {"animation": "none", "highlight_text": None}
    assert event.after == {"animation": "highlight", "highlight_text": "vừa ra lò"}
    off = _anim_patch(env, draft, index, animation="fade")
    assert off.status_code == 200, off.text
    assert "highlight_text" not in _stored(env, draft)["tracks"]["text"][index]
    stray = _anim_patch(env, draft, index, highlight_text="vừa ra lò")
    assert stray.status_code == 422 and _events(env, draft)[-1].after == {
        "animation": "fade",
        "highlight_text": None,
    }


def test_the_format_lists_its_reveals_with_staff_words(env: ApiEnv) -> None:
    res = env.client.get("/api/formats/story/animations", headers=env.headers)
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["format"] == "story" and body["name"] == FORMATS["story"].name
    ids = [item["id"] for item in body["animations"]]
    assert ids[0] == "none" and set(ids) == set(FORMATS["story"].allowed_animations)
    by_id = {item["id"]: item["label"] for item in body["animations"]}
    assert by_id["none"] == "Hiện ngay" and by_id["wave"] == "Nổi sóng"
    assert len(set(by_id.values())) == len(by_id)
    for label in by_id.values():
        clean(label)
    assert env.client.get("/api/formats/nope/animations", headers=env.headers).status_code == 404
