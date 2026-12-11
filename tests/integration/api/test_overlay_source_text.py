"""T11-fix: the editor is told when a text covers the text that is already burned into the clip
under it (Scene.ocr boxes): POST /timelines/{id}/overlay-layout gives a warning and the boxes,
PATCH /timelines/{id}/overlays lists the warning for the texts it changed."""

import re
import uuid
from typing import Any

from PIL import Image
from sqlalchemy import select
from tests.integration.api.conftest import ApiEnv
from tests.integration.api.seeds import Draft, seed_draft

from vian_studio.models import Scene, Timeline
from vian_studio.planning.display_text import is_display_safe

WARNING = "Đè lên chữ có sẵn trong clip"
BODY = {
    "text": "Nóng hổi vừa ra lò",
    "start_ms": 8000,
    "end_ms": 11000,
    "style": "body",
    "position": "middle",
}
# a title burned into the clip, as the OCR found it in a 540x960 keyframe (frame: x2)
TITLE = [[60, 380], [480, 380], [480, 520], [60, 520]]  # frame y 760-1040: the middle


def _seed(env: ApiEnv, *, ocr: bool = True) -> Draft:
    draft = seed_draft(env, hook="Mâm cơm đầy ắp")
    with env.factory() as session:
        row = session.get(Timeline, draft.timeline_id)
        assert row is not None
        data = dict(row.data)
        tracks = dict(data["tracks"])
        tracks["text"] = [*tracks["text"], dict(BODY)]
        row.data = {**data, "tracks": tracks}
        if ocr:
            under = _scene_under(tracks["video"], 9000)
            scene = session.get(Scene, uuid.UUID(under))
            assert scene is not None
            relative = f"scenes/{under}/keyframe_01.webp"
            folder = env.settings.data_root / "scenes" / under
            folder.mkdir(parents=True, exist_ok=True)
            Image.new("RGB", (540, 960)).save(folder / "keyframe_01.webp")
            scene.keyframes = [relative]
            scene.ocr = [
                {
                    "text": "Bao nhiêu tiền mâm này là hợp lý?",
                    "confidence": 0.9,
                    "keyframe": relative,
                    "box": TITLE,
                    "model": "easyocr/vi+en",
                }
            ]
        session.commit()
    return draft


def _scene_under(clips: list[dict[str, Any]], at_ms: int) -> str:
    start = 0
    for clip in clips:
        length = clip["source_out_ms"] - clip["source_in_ms"]
        if start <= at_ms < start + length:
            return str(clip["scene_id"])
        start += length
    raise AssertionError("no clip there")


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


def test_a_stored_text_over_burned_in_text_is_warned_with_the_boxes(env: ApiEnv) -> None:
    draft = _seed(env)
    item = _layout(env, draft, overlay_index=_body_index(env, draft))
    assert item["fits"] is True and item["problems"] == []
    [warning] = item["warnings"]
    assert warning["code"] == "text_over_source_text"
    assert warning["message"].startswith(WARNING)
    assert is_display_safe(warning["message"])
    assert not re.search(r"[a-z]+_[a-z]+", warning["message"])
    assert item["source_text"] == [{"left": 120, "top": 760, "width": 840, "height": 280}]


def test_the_same_text_moved_clear_of_it_has_no_warning(env: ApiEnv) -> None:
    draft = _seed(env)
    item = _layout(
        env, draft, overlay_index=_body_index(env, draft), placement={"x": 0.5, "y": 0.2}
    )
    assert item["warnings"] == []
    assert item["source_text"]  # the boxes are still given: the editor can draw them


def test_a_free_text_or_a_clip_without_burned_in_text_has_nothing_to_say(env: ApiEnv) -> None:
    draft = _seed(env)
    free = _layout(env, draft, text="Cơm ngon", style="body", position="middle")
    assert free["warnings"] == [] and free["source_text"] == []
    clean_draft = _seed(env, ocr=False)
    item = _layout(env, clean_draft, overlay_index=_body_index(env, clean_draft))
    assert item["warnings"] == [] and item["source_text"] == []


def test_ocr_without_a_box_says_nothing(env: ApiEnv) -> None:
    draft = _seed(env)
    with env.factory() as session:
        for scene in session.scalars(select(Scene)).all():
            if scene.ocr:
                scene.ocr = [{"text": "chỉ có chữ", "confidence": 0.9}]
        session.commit()
    item = _layout(env, draft, overlay_index=_body_index(env, draft))
    assert item["warnings"] == [] and item["source_text"] == []


def test_patch_lists_the_warning_for_the_texts_it_changed(env: ApiEnv) -> None:
    draft = _seed(env)
    index = _body_index(env, draft)
    covering = _patch(env, draft, {"texts": [{"index": index, "placement": {"x": 0.5, "y": 0.5}}]})
    assert covering.status_code == 200, covering.text
    [line] = covering.json()["warnings"]
    assert line.startswith(f"Chữ số {index + 1}: {WARNING}")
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
