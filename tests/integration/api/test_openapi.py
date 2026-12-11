"""The OpenAPI document is the frontend contract: deterministic and committed."""

import json
from typing import Any

from vian_studio.api.openapi import SNAPSHOT_PATH, build_openapi, render_openapi_json

QUEUED = {
    ("post", "/api/sources/sync"),
    ("post", "/api/sources/import"),
    ("post", "/api/sources/{source_id}/analyze"),
    ("post", "/api/concepts/generate"),
    ("post", "/api/scripts/{script_id}/render"),
    ("post", "/api/music"),
    ("post", "/api/voices/{profile_id}/sample"),
}


def test_generation_is_deterministic() -> None:
    assert render_openapi_json() == render_openapi_json()
    assert build_openapi() == build_openapi()


def test_committed_snapshot_matches_the_app() -> None:
    assert SNAPSHOT_PATH.name == "openapi.json"
    assert SNAPSHOT_PATH.parent.name == "web"
    committed: dict[str, Any] = json.loads(SNAPSHOT_PATH.read_text(encoding="utf-8"))
    assert committed == build_openapi(), (
        "apps/web/openapi.json is stale: run `uv run python -m vian_studio.api.openapi`"
    )


def test_every_workflow_endpoint_is_in_the_contract() -> None:
    paths = build_openapi()["paths"]
    expected = [
        "/api/auth/login",
        "/api/auth/logout",
        "/api/session",
        "/api/media/{asset_id}",
        "/api/sources/sync",
        "/api/sources/import",
        "/api/sources",
        "/api/sources/{source_id}",
        "/api/sources/{source_id}/analyze",
        "/api/scenes/search",
        "/api/brand/menu",
        "/api/concepts/generate",
        "/api/timelines/{timeline_id}/lineage",
        "/api/timelines/{timeline_id}/claims/{index}/approve",
        "/api/scripts/{script_id}/render",
        "/api/jobs/{job_id}",
        "/api/jobs/{job_id}/logs",
        "/api/reviews",
        "/api/reviews/{render_id}/approve",
        "/api/reviews/{render_id}/reject",
        "/api/reviews/{render_id}/revise",
        "/api/music",
        "/api/music/{music_id}/approve",
        "/api/voices",
        "/api/settings",
        "/api/settings/validate",
    ]
    for path in expected:
        assert path in paths, path


def test_queued_work_is_documented_as_202_with_a_job_model() -> None:
    paths = build_openapi()["paths"]
    for method, path in QUEUED:
        responses = paths[path][method]["responses"]
        assert "202" in responses, (method, path)
        schema = responses["202"]["content"]["application/json"]["schema"]
        assert schema["$ref"].endswith("/JobOut"), (method, path)


def test_operation_ids_are_unique_and_readable() -> None:
    ids = [
        op["operationId"]
        for item in build_openapi()["paths"].values()
        for op in item.values()
        if isinstance(op, dict)
    ]
    assert len(ids) == len(set(ids))
    assert all("_api_" not in operation_id for operation_id in ids)


def test_the_contract_exposes_no_secret_fields() -> None:
    text = render_openapi_json().lower()
    for word in ("session_secret", "claude_api_key", "gemini_api_key", "access_pin"):
        assert word not in text
