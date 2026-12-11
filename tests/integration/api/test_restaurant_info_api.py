"""Cài đặt > Thông tin nhà hàng over HTTP: read, save (audited, refused when the card cannot hold
it), the map upload (type, size, decodable) and its media URL."""

import io
import uuid
from typing import Any

from PIL import Image
from sqlalchemy import select
from tests.integration.api.conftest import ApiEnv

from vian_studio.brand.restaurant import MAX_MAP_BYTES
from vian_studio.models import AuditEvent

BODY: dict[str, Any] = {
    "display_name": "Nhà hàng Vị An",
    "branches": [{"name": "Cơ sở 1", "address": "12 Phố Huế, Hai Bà Trưng, Hà Nội"}],
    "hotline": "0912 345 678",
    "invite": "Ghé Vị An ăn cơm nhà nhé!",
}


def png(size: tuple[int, int] = (400, 300)) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", size, (200, 30, 30)).save(buffer, format="PNG")
    return buffer.getvalue()


def upload(env: ApiEnv, data: bytes, content_type: str = "image/png") -> Any:
    headers = {**env.headers, "Content-Type": content_type}
    return env.client.post("/api/restaurant-info/map", content=data, headers=headers)


def save(env: ApiEnv, body: dict[str, Any]) -> Any:
    return env.client.put("/api/restaurant-info", headers=env.headers, json=body)


def actions(env: ApiEnv) -> list[str]:
    with env.factory() as session:
        return [row.action for row in session.scalars(select(AuditEvent))]


def test_nothing_is_saved_at_first(env: ApiEnv) -> None:
    response = env.client.get("/api/restaurant-info")
    assert response.status_code == 200
    data = response.json()
    assert data["saved"] is False and data["display_name"] == "" and data["branches"] == []
    assert data["map_url"] is None and data["max_card_branches"] == 2


def test_saving_is_audited_and_reads_back(env: ApiEnv) -> None:
    response = save(env, BODY)
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["saved"] is True and data["updated_by"] == "Nguoi dung A"
    assert data["branches"] == BODY["branches"] and data["hotline"] == "0912 345 678"
    assert env.client.get("/api/restaurant-info").json()["display_name"] == "Nhà hàng Vị An"
    assert actions(env).count("restaurant.update") == 1
    overrides = env.client.get("/api/settings").json()["overrides"]
    assert "restaurant_info" not in overrides  # the generic settings API never shows it


def test_invalid_details_are_refused(env: ApiEnv) -> None:
    for body in (
        {**BODY, "branches": []},
        {**BODY, "hotline": "gọi em"},
        {**BODY, "display_name": ""},
        {**BODY, "extra": 1},
    ):
        response = save(env, body)
        assert response.status_code == 422, body
        assert response.json()["error"]["code"] == "validation_error"
    assert actions(env).count("restaurant.update") == 0


def test_details_the_card_cannot_hold_are_refused_before_saving(env: ApiEnv) -> None:
    long_address = {**BODY, "branches": [{"name": "Cơ sở 1", "address": ("Số 1 " * 32).strip()}]}
    response = save(env, long_address)
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "end_card_too_long"
    assert env.client.get("/api/restaurant-info").json()["saved"] is False


def test_the_map_is_uploaded_saved_and_served(env: ApiEnv) -> None:
    uploaded = upload(env, png())
    assert uploaded.status_code == 201, uploaded.text
    upload_id = uploaded.json()["upload_id"]
    assert env.client.get("/api/restaurant-info").json()["map_url"] is None  # not saved yet
    saved = save(env, {**BODY, "map_upload_id": upload_id}).json()
    url = f"/api/media/map-{uuid.UUID(upload_id)}"
    assert saved["map_url"] == url and saved["map_upload_id"] == upload_id
    assert saved["note"] is None  # everything fits on the card
    media = env.client.get(url)
    assert media.status_code == 200 and media.headers["content-type"] == "image/png"
    other = upload(env, png()).json()["upload_id"]  # uploaded, never saved: not served
    assert env.client.get(f"/api/media/map-{uuid.UUID(other)}").status_code == 404
    assert {"restaurant.map_upload", "restaurant.update"} <= set(actions(env))


def test_details_that_leave_no_room_for_the_map_are_saved_with_a_note(env: ApiEnv) -> None:
    """The card drops the map before the text: still saved (200), but staff are told."""
    upload_id = upload(env, png()).json()["upload_id"]
    wordy = {
        **BODY,
        "branches": [
            {
                "name": "Cơ sở 1",
                "address": (
                    "Số 12 Phố Huế, phường Hai Bà Trưng, quận Hai Bà Trưng, thành phố Hà Nội"
                ),
            },
            {
                "name": "Cơ sở 2",
                "address": "Số 45 Láng Hạ, phường Thành Công, quận Đống Đa, thành phố Hà Nội",
            },
        ],
        "invite": "Ghé Vị An ăn bữa cơm nhà ấm áp cùng cả gia đình nhé",
        "map_upload_id": upload_id,
    }
    response = save(env, wordy)
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["note"] == "end_card_map_dropped"
    assert data["map_upload_id"] == upload_id  # the map is kept: shorter text brings it back
    assert env.client.get("/api/restaurant-info").json()["saved"] is True


def test_a_map_upload_must_be_a_real_small_png_or_jpeg(env: ApiEnv) -> None:
    assert upload(env, b"GIF89a" + b"0" * 64, "image/gif").status_code == 415
    broken = upload(env, b"\x89PNG\r\n\x1a\n" + b"garbage" * 64)
    assert broken.status_code == 415 and broken.json()["error"]["code"] == "invalid_image"
    big = upload(env, b"\x89PNG\r\n\x1a\n" + b"0" * MAX_MAP_BYTES)
    assert big.status_code == 413
    folder = env.settings.data_root / "brand" / "map"
    assert not folder.exists() or not any(folder.iterdir())
    inbox = env.settings.data_root / "inbox" / "map"
    assert not inbox.exists() or not any(p for p in inbox.iterdir() if not p.name.startswith("."))


def test_an_unknown_map_is_refused(env: ApiEnv) -> None:
    response = save(env, {**BODY, "map_upload_id": "0" * 32})
    assert response.status_code == 422 and response.json()["error"]["code"] == "map_not_found"
