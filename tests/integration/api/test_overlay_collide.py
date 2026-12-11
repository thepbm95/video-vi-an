"""PATCH /timelines/{id}/overlays (T-collide): a text a person puts over another text that is shown
at the same time is saved all the same; the answer warns in plain Vietnamese, for the text they
changed, and the other texts say nothing."""

from typing import Any

from tests.integration.api.conftest import ApiEnv
from tests.integration.api.seeds import Draft
from tests.integration.api.test_overlay_patch import _patch, _seed, _stored, _text_index, clean

from vian_studio.models import Timeline
from vian_studio.planning.display_text import is_display_safe

WARNING = "Chữ chồng lên chữ khác"


def _body_with_the_hook(env: ApiEnv, draft: Draft) -> int:
    """Show the body text during the hook (the seed's body text comes much later)."""
    texts = _stored(env, draft)["tracks"]["text"]
    hook = next(t for t in texts if t["style"] == "hook_primary")
    with env.factory() as session:
        row = session.get(Timeline, draft.timeline_id)
        assert row is not None
        data = dict(row.data)
        tracks = dict(data["tracks"])
        changed = [dict(t) for t in tracks["text"]]
        for text in changed:
            if text["style"] == "body":
                text.update({"start_ms": hook["start_ms"], "end_ms": hook["end_ms"]})
        tracks["text"] = changed
        row.data = {**data, "tracks": tracks}
        session.commit()
    return _text_index(env, draft, "body")


def _warnings(res: Any) -> list[str]:
    assert res.status_code == 200, res.text
    found: list[str] = res.json()["warnings"]
    return found


def test_a_text_put_over_another_text_is_saved_and_warned(env: ApiEnv) -> None:
    draft = _seed(env)
    index = _body_with_the_hook(env, draft)
    res = _patch(env, draft, {"texts": [{"index": index, "placement": {"x": 0.5, "y": 0.17}}]})
    [warning] = _warnings(res)
    assert warning.startswith(f"Chữ số {index + 1}: {WARNING}")
    assert is_display_safe(warning)
    clean(warning)
    assert _stored(env, draft)["tracks"]["text"][index]["placement"]["y"] == 0.17  # not refused


def test_a_text_that_keeps_clear_of_the_others_has_no_overlap_warning(env: ApiEnv) -> None:
    draft = _seed(env)
    index = _body_with_the_hook(env, draft)
    res = _patch(env, draft, {"texts": [{"index": index, "placement": {"x": 0.5, "y": 0.55}}]})
    assert not [w for w in _warnings(res) if w.startswith(WARNING)]


def test_texts_shown_one_after_the_other_do_not_overlap(env: ApiEnv) -> None:
    draft = _seed(env)  # the seed's body text is shown long after the hook
    index = _text_index(env, draft, "body")
    res = _patch(env, draft, {"texts": [{"index": index, "placement": {"x": 0.5, "y": 0.17}}]})
    assert not [w for w in _warnings(res) if w.startswith(WARNING)]


def test_a_text_the_request_did_not_change_is_not_warned_about(env: ApiEnv) -> None:
    draft = _seed(env)
    index = _body_with_the_hook(env, draft)
    other = _text_index(env, draft, "hook_primary")
    res = _patch(env, draft, {"texts": [{"index": other, "accent": "beige"}]})
    assert index != other
    assert not [w for w in _warnings(res) if w.startswith(WARNING)]
