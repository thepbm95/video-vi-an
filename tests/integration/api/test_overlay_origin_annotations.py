"""PATCH /timelines/{id}/overlays (T11g): a text that a person changes is marked as theirs
(`origin` 'user'), and a clip takes up to two rings or arrows."""

from typing import Any

from tests.integration.api.conftest import ApiEnv
from tests.integration.api.test_overlay_patch import (
    CENTRE,
    _events,
    _patch,
    _seed,
    _set_clip,
    _stored,
    _text_index,
    clean,
)

RING = {"kind": "ring", "placement": {**CENTRE, "rotation": -10}, "aspect": 1.4}


def _clip_marks(env: ApiEnv, draft: Any, index: int = 1) -> Any:
    return _stored(env, draft)["tracks"]["video"][index].get("annotations")


def test_a_text_a_person_changes_is_marked_as_theirs_and_the_rest_are_not(env: ApiEnv) -> None:
    draft = _seed(env)
    index = _text_index(env, draft, "body")
    before = _stored(env, draft)["tracks"]["text"]
    assert not any("origin" in t for t in before)
    res = _patch(env, draft, {"texts": [{"index": index, "placement": CENTRE}]})
    assert res.status_code == 200, res.text
    after = _stored(env, draft)["tracks"]["text"]
    assert after[index]["origin"] == "user"
    assert [t for n, t in enumerate(after) if n != index] == [
        t for n, t in enumerate(before) if n != index
    ]
    assert res.json()["timeline"]["data"]["tracks"]["text"][index]["origin"] == "user"


def test_a_look_or_a_new_text_also_marks_it_and_a_change_of_nothing_does_not(env: ApiEnv) -> None:
    draft = _seed(env)
    index = _text_index(env, draft, "body")
    same = _patch(env, draft, {"texts": [{"index": index, "look": None}]})
    assert same.status_code == 200 and same.json()["events"] == 0
    assert "origin" not in _stored(env, draft)["tracks"]["text"][index]
    res = _patch(env, draft, {"texts": [{"index": index, "look": "11", "accent": "beige"}]})
    assert res.status_code == 200, res.text
    assert _stored(env, draft)["tracks"]["text"][index]["origin"] == "user"
    edited = _patch(env, draft, {"texts": [{"index": index, "text": "Thơm lừng cả gian bếp"}]})
    assert edited.status_code == 200, edited.text
    assert _stored(env, draft)["tracks"]["text"][index]["origin"] == "user"


def test_a_ring_is_saved_compact_with_one_event_and_can_be_taken_away(env: ApiEnv) -> None:
    draft = _seed(env)
    res = _patch(env, draft, {"annotations": [{"clip_index": 1, "annotations": [RING]}]})
    assert res.status_code == 200, res.text
    assert _clip_marks(env, draft) == [
        {
            "kind": "ring",
            "placement": {"x": 0.5, "y": 0.5, "scale": 1.0, "rotation": -10.0},
            "aspect": 1.4,
        }
    ]
    [event] = _events(env, draft)
    assert (event.kind, event.target_ref, event.clip_index) == (
        "overlay_move",
        "annotation:clip1",
        1,
    )
    assert event.before == {"annotations": None}
    assert event.after == {"annotations": _clip_marks(env, draft)}
    again = _patch(env, draft, {"annotations": [{"clip_index": 1, "annotations": [RING]}]})
    assert again.status_code == 200 and again.json()["events"] == 0  # nothing changes
    gone = _patch(env, draft, {"annotations": [{"clip_index": 1, "annotations": []}]})
    assert gone.status_code == 200, gone.text
    assert "annotations" not in _stored(env, draft)["tracks"]["video"][1]
    assert _events(env, draft)[-1].after == {"annotations": None}


def test_an_arrow_from_a_text_to_the_dish_is_saved(env: ApiEnv) -> None:
    draft = _seed(env)
    hook = _text_index(env, draft, "hook_primary")
    arrow = {
        "kind": "arrow",
        "text_ref": hook,
        "placement": CENTRE,
        "target": {"x": 0.5, "y": 0.5},
        "draw_on": False,
        "color": "beige",
    }
    res = _patch(env, draft, {"annotations": [{"clip_index": 0, "annotations": [RING, arrow]}]})
    assert res.status_code == 200, res.text
    marks = _clip_marks(env, draft, 0)
    assert [m["kind"] for m in marks] == ["ring", "arrow"]
    assert marks[1]["text_ref"] == hook and marks[1]["draw_on"] is False


def test_what_cannot_be_drawn_is_refused_in_plain_words_and_nothing_is_saved(env: ApiEnv) -> None:
    draft = _seed(env)
    hook = _text_index(env, draft, "hook_primary")

    def refused(marks: list[dict[str, Any]], clip: int = 1) -> Any:
        res = _patch(env, draft, {"annotations": [{"clip_index": clip, "annotations": marks}]})
        assert res.status_code == 422, res.text
        clean(res.json()["error"]["message"])
        return res.json()["error"]

    outside = refused([{"kind": "ring", "placement": {"x": 0.03, "y": 0.5}}])
    assert outside["code"] == "placement_safe_zone" and "vùng an toàn" in outside["message"]
    big = refused(
        [{"kind": "ring", "placement": {"x": 0.5, "y": 0.5, "scale": 2.0}, "aspect": 2.0}]
    )
    assert big["code"] == "placement_safe_zone"
    missing = refused([{"kind": "arrow", "text_ref": 40, "placement": CENTRE, "target": CENTRE}])
    assert missing["code"] == "text_out_of_range"
    inside = refused(
        [{"kind": "arrow", "text_ref": hook, "placement": CENTRE, "target": {"x": 0.5, "y": 0.17}}]
    )
    assert inside["code"] == "annotation_unplaceable" and "khung chữ" in inside["message"]
    short = refused([{"kind": "arrow", "placement": CENTRE, "target": {"x": 0.5, "y": 0.51}}])
    assert short["code"] == "annotation_unplaceable" and "quá ngắn" in short["message"]
    assert refused([RING], clip=50)["code"] == "clip_out_of_range"
    assert _clip_marks(env, draft) is None and _events(env, draft) == []


def test_three_rings_a_ring_with_a_target_or_a_window_past_the_clip_are_refused(
    env: ApiEnv,
) -> None:
    draft = _seed(env)

    def status(marks: list[dict[str, Any]]) -> int:
        res = _patch(env, draft, {"annotations": [{"clip_index": 1, "annotations": marks}]})
        return int(res.status_code)

    assert status([RING, RING, RING]) == 422
    assert status([{**RING, "target": CENTRE}]) == 422
    assert status([{**RING, "aspect": 3.0}]) == 422
    assert status([{**RING, "end_ms": 10**7}]) == 422
    assert _clip_marks(env, draft) is None


def test_a_clip_with_several_frames_takes_no_ring(env: ApiEnv) -> None:
    draft = _seed(env)
    _set_clip(
        env,
        draft,
        1,
        layout="split2",
        panels=[
            {
                "scene_id": draft.library.scene_ids[3],
                "source_in_ms": _stored(env, draft)["tracks"]["video"][1]["source_in_ms"],
                "source_out_ms": _stored(env, draft)["tracks"]["video"][1]["source_out_ms"],
            }
        ],
    )
    res = _patch(env, draft, {"annotations": [{"clip_index": 1, "annotations": [RING]}]})
    assert res.status_code == 422
    assert res.json()["error"]["code"] == "annotation_layout"
    clean(res.json()["error"]["message"])
