"""R3: the editor is told when a text may cover a person's face (`Scene.regions` faces):
POST /timelines/{id}/overlay-layout gives a warning, PATCH /timelines/{id}/overlays lists it for the
texts it changed. Not an error: nothing is refused. A scene with no faces says nothing."""

import re
import uuid
from typing import Any

from PIL import Image
from sqlalchemy import select
from tests.integration.api.conftest import ApiEnv
from tests.integration.api.seeds import Draft, seed_draft

from vian_studio.models import Scene, Timeline
from vian_studio.planning.display_text import is_display_safe
from vian_studio.rendering.region_avoid import FACE_WARNING

BODY = {
    "text": "Nóng hổi vừa ra lò",
    "start_ms": 8000,
    "end_ms": 11000,
    "style": "body",
    "position": "middle",
}
# a face in the middle of a 540x960 keyframe: frame (x2) 324-756 x 768-1152
FACE = {"label": "face", "label_vi": "mặt", "box": [0.3, 0.4, 0.7, 0.6], "score": 0.6}


def _scene_under(clips: list[dict[str, Any]], at_ms: int) -> str:
    start = 0
    for clip in clips:
        length = clip["source_out_ms"] - clip["source_in_ms"]
        if start <= at_ms < start + length:
            return str(clip["scene_id"])
        start += length
    raise AssertionError("no clip there")


def _seed(env: ApiEnv, *, faces: bool = True) -> Draft:
    draft = seed_draft(env, hook="Mâm cơm đầy ắp")
    with env.factory() as session:
        row = session.get(Timeline, draft.timeline_id)
        assert row is not None
        data = dict(row.data)
        tracks = dict(data["tracks"])
        tracks["text"] = [*tracks["text"], dict(BODY)]
        row.data = {**data, "tracks": tracks}
        under = _scene_under(tracks["video"], 9000)
        scene = session.get(Scene, uuid.UUID(under))
        assert scene is not None
        relative = f"scenes/{under}/keyframe_01.webp"
        folder = env.settings.data_root / "scenes" / under
        folder.mkdir(parents=True, exist_ok=True)
        Image.new("RGB", (540, 960)).save(folder / "keyframe_01.webp")
        scene.keyframes = [relative]
        if faces:
            scene.regions = {
                "version": "owlv2-base-v4",
                "keyframe": relative,
                "boxes": [],
                "faces": [FACE],
            }
        session.commit()
    return draft


def _body_index(env: ApiEnv, draft: Draft) -> int:
    with env.factory() as session:
        data = session.scalars(select(Timeline.data).where(Timeline.id == draft.timeline_id)).one()
    return next(i for i, t in enumerate(data["tracks"]["text"]) if t["style"] == "body")


def _layout(env: ApiEnv, draft: Draft, **query: Any) -> dict[str, Any]:
    res = env.client.post(
        f"/api/timelines/{draft.timeline_id}/overlay-layout",
        headers=env.headers,
        json={"items": [query]},
    )
    assert res.status_code == 200, res.text
    item: dict[str, Any] = res.json()["items"][0]
    return item


def _patch(env: ApiEnv, draft: Draft, body: dict[str, Any]) -> Any:
    detail = env.client.get(f"/api/timelines/{draft.timeline_id}", headers=env.headers).json()
    return env.client.patch(
        f"/api/timelines/{draft.timeline_id}/overlays",
        headers=env.headers,
        json={"updated_at": detail["updated_at"], **body},
    )


def test_a_stored_text_over_a_face_is_warned(env: ApiEnv) -> None:
    draft = _seed(env)
    item = _layout(env, draft, overlay_index=_body_index(env, draft))
    assert item["fits"] is True and item["problems"] == []
    [warning] = item["warnings"]
    assert warning["code"] == "text_over_face"
    assert warning["message"].startswith(FACE_WARNING)
    assert is_display_safe(warning["message"])
    assert not re.search(r"[a-z]+_[a-z]+", warning["message"])


def test_the_same_text_moved_clear_of_the_face_has_no_warning(env: ApiEnv) -> None:
    draft = _seed(env)
    item = _layout(
        env, draft, overlay_index=_body_index(env, draft), placement={"x": 0.5, "y": 0.2}
    )
    assert item["warnings"] == []


def test_a_scene_without_faces_has_nothing_to_say(env: ApiEnv) -> None:
    draft = _seed(env, faces=False)
    item = _layout(env, draft, overlay_index=_body_index(env, draft))
    assert item["warnings"] == []


def test_a_dish_alone_is_not_a_face(env: ApiEnv) -> None:
    draft = _seed(env, faces=False)
    with env.factory() as session:
        for scene in session.scalars(select(Scene)).all():
            if scene.keyframes:
                scene.regions = {
                    "version": "owlv2-base-v4",
                    "keyframe": scene.keyframes[0],
                    "boxes": [{"label": "bowl", "box": [0.2, 0.3, 0.8, 0.7], "score": 0.7}],
                }
        session.commit()
    item = _layout(env, draft, overlay_index=_body_index(env, draft))
    assert item["warnings"] == []


def test_patch_lists_the_warning_for_the_texts_it_changed_and_does_not_refuse(
    env: ApiEnv,
) -> None:
    draft = _seed(env)
    index = _body_index(env, draft)
    covering = _patch(env, draft, {"texts": [{"index": index, "placement": {"x": 0.5, "y": 0.5}}]})
    assert covering.status_code == 200, covering.text
    [line] = covering.json()["warnings"]
    assert line.startswith(f"Chữ số {index + 1}: {FACE_WARNING}")
    assert is_display_safe(line)
    clear = _patch(env, draft, {"texts": [{"index": index, "placement": {"x": 0.5, "y": 0.2}}]})
    assert clear.status_code == 200, clear.text
    assert clear.json()["warnings"] == []


def test_patch_does_not_warn_about_a_text_it_did_not_change(env: ApiEnv) -> None:
    draft = _seed(env)
    index = _body_index(env, draft)
    other = 0 if index != 0 else 1
    res = _patch(env, draft, {"texts": [{"index": other, "placement": {"x": 0.5, "y": 0.3}}]})
    assert res.status_code == 200, res.text
    assert res.json()["warnings"] == []
