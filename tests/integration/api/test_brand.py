"""Brand/menu endpoints: owner menu upload (import + approve in one step) and the active menu."""

import json
import uuid
from typing import Any

from sqlalchemy import select
from tests.integration.api.conftest import ApiEnv

from vian_studio.domain.enums import BrandSnapshotStatus
from vian_studio.models import AuditEvent, BrandSnapshot

MENU: dict[str, Any] = {
    "restaurant": "Vị An",
    "source": "Ảnh menu",
    "currency_unit": "nghìn đồng",
    "vat_included": False,
    "notes": [],
    "needs_owner_review": False,
    "owner_approved_on": "2026-10-29",
    "aliases_to_confirm": [],
    "extras": [],
    "items": [
        {"category": "Canh", "name": "Canh cua mồng tơi", "price": 99, "page": 3},
        {"category": "Kho", "name": "Thịt kho trứng cút", "price": 129, "page": 4},
    ],
    "sets": [],
}


def _upload(env: ApiEnv, data: Any, content_type: str = "application/json") -> Any:
    body = data if isinstance(data, bytes) else json.dumps(data, ensure_ascii=False).encode()
    return env.client.post(
        "/api/brand/menu", content=body, headers={**env.headers, "Content-Type": content_type}
    )


def _user_id(env: ApiEnv) -> str:
    return str(env.client.get("/api/session").json()["user_id"])


def _status(env: ApiEnv, snapshot_id: uuid.UUID | str) -> BrandSnapshotStatus:
    with env.factory() as session:
        row = session.get(BrandSnapshot, uuid.UUID(str(snapshot_id)))
        assert row is not None
        return row.status


# ------------------------------------------------------------------------------ owner menu file


def test_owner_menu_upload_imports_and_approves(env: ApiEnv) -> None:
    response = _upload(env, MENU)
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "approved"
    assert body["approved_by"] == _user_id(env)
    assert body["item_count"] == 2
    assert not any((env.settings.data_root / "inbox" / "menu").glob("*"))  # inbox copy removed
    names = [i["canonical_name"] for i in env.client.get("/api/brand/menu-items").json()]
    assert names == ["Canh cua mồng tơi", "Thịt kho trứng cút"]
    with env.factory() as session:
        actions = {a.action for a in session.scalars(select(AuditEvent))}
    assert "brand.import_menu" in actions


def test_owner_menu_upload_is_idempotent(env: ApiEnv) -> None:
    first = _upload(env, MENU).json()
    second = _upload(env, MENU).json()
    assert first["id"] == second["id"]


def test_a_second_owner_menu_upload_replaces_the_first_in_one_step(env: ApiEnv) -> None:
    first = _upload(env, MENU).json()
    changed = {**MENU, "items": [MENU["items"][0], {**MENU["items"][1], "name": "Cá kho tộ"}]}
    response = _upload(env, changed)
    assert response.status_code == 200
    second = response.json()
    assert second["id"] != first["id"]
    assert second["status"] == "approved" and second["approved_by"] == _user_id(env)
    assert _status(env, first["id"]) is BrandSnapshotStatus.SUPERSEDED
    names = [i["canonical_name"] for i in env.client.get("/api/brand/menu-items").json()]
    assert names == ["Canh cua mồng tơi", "Cá kho tộ"]
    with env.factory() as session:
        actions = [a.action for a in session.scalars(select(AuditEvent))]
    assert actions.count("brand.import_menu") == 2


def test_unreviewed_or_malformed_menus_are_refused(env: ApiEnv) -> None:
    unreviewed = _upload(env, {**MENU, "needs_owner_review": True})
    assert unreviewed.status_code == 409
    assert unreviewed.json()["error"]["code"] == "menu_refused"
    broken = _upload(env, {**MENU, "items": "nope"})
    assert broken.status_code == 422
    assert broken.json()["error"]["code"] == "menu_invalid"
    with env.factory() as session:
        assert not list(session.scalars(select(BrandSnapshot)))


def test_owner_menu_upload_checks_type_and_size(env: ApiEnv) -> None:
    assert _upload(env, MENU, "text/plain").status_code == 415
    assert _upload(env, b"not json at all").status_code == 415  # does not look like a JSON object
    huge = b'{"x": "' + b"a" * (3 * 1024 * 1024) + b'"}'
    assert _upload(env, huge).status_code == 413


def test_the_menu_file_path_cannot_come_from_the_client(env: ApiEnv) -> None:
    secret = env.settings.data_root / "secret.json"
    secret.parent.mkdir(parents=True, exist_ok=True)
    secret.write_text(json.dumps(MENU))
    response = env.client.post(
        f"/api/brand/menu?path={secret}", headers=env.headers, json={"path": str(secret)}
    )
    assert response.status_code in (409, 422)  # not a menu file: refused, nothing imported
    with env.factory() as session:
        assert not list(session.scalars(select(BrandSnapshot)))
