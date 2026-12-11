"""Editing the hook never leaves a stale highlight: the stored timeline stays renderable."""

import uuid
from typing import Any

from tests.integration.api.conftest import ApiEnv
from tests.integration.api.seeds import seed_draft

from vian_studio.models import Timeline


def highlight_hook(env: ApiEnv, timeline_id: uuid.UUID) -> None:
    with env.factory() as session:
        row = session.get(Timeline, timeline_id)
        assert row is not None
        data = dict(row.data)
        tracks = dict(data["tracks"])
        text = [dict(overlay) for overlay in tracks["text"]]
        text[0].update(animation="highlight", highlight_text="tan làm")
        tracks["text"] = text
        data["tracks"] = tracks
        row.data = data
        session.commit()


def edited_hook(env: ApiEnv, timeline_id: uuid.UUID, hook: str) -> dict[str, Any]:
    response = env.client.patch(
        f"/api/timelines/{timeline_id}/text", headers=env.headers, json={"hook": hook}
    )
    assert response.status_code == 200, response.text
    with env.factory() as session:
        row = session.get(Timeline, timeline_id)
        assert row is not None
        overlay: dict[str, Any] = row.data["tracks"]["text"][0]
        return overlay


def test_a_new_hook_without_the_phrase_drops_the_highlight(env: ApiEnv) -> None:
    draft = seed_draft(env)  # hook: "Mâm cơm này khiến bạn muốn tan làm sớm"
    highlight_hook(env, draft.timeline_id)
    overlay = edited_hook(env, draft.timeline_id, "Mâm cơm nóng hổi chờ bạn")
    assert overlay["text"] == "Mâm cơm nóng hổi chờ bạn"
    assert "animation" not in overlay and "highlight_text" not in overlay


def test_a_new_hook_that_keeps_the_phrase_keeps_the_highlight(env: ApiEnv) -> None:
    draft = seed_draft(env)
    highlight_hook(env, draft.timeline_id)
    overlay = edited_hook(env, draft.timeline_id, "Muốn tan làm sớm vì mâm cơm này")
    assert (overlay["animation"], overlay["highlight_text"]) == ("highlight", "tan làm")
