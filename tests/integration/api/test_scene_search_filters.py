"""Integration tests for scene search query filters."""

import uuid
from typing import Any

import pytest
from tests.integration.api.conftest import ApiEnv

from vian_studio.api.dependencies import get_scene_search
from vian_studio.intelligence.scene_search import SceneFilters, SceneHit


class _CapturingSearch:
    def __init__(self) -> None:
        self.calls: list[tuple[str, int, SceneFilters | None]] = []

    def search(
        self, query: str, limit: int = 20, filters: SceneFilters | None = None
    ) -> list[SceneHit]:
        self.calls.append((query, limit, filters))
        return [
            SceneHit(
                scene_id=uuid.uuid4(),
                source_video_id=uuid.uuid4(),
                start_ms=1000,
                end_ms=4000,
                keyframes=["scenes/1/keyframe_01.webp"],
                transcript="cá kho tộ",
                score=0.9,
                similarity=0.8,
                lexical=0.9,
                quality=0.85,
                recency=0.7,
                recent_uses=1,
            )
        ]


def test_search_scenes_invalid_params_rejected(env: ApiEnv) -> None:
    fake = _CapturingSearch()
    env.app.dependency_overrides[get_scene_search] = lambda: fake

    # Negative duration
    res = env.client.get("/api/scenes/search", params={"q": "thịt kho", "min_duration_ms": -1})
    assert res.status_code == 422

    # Negative recent uses
    res = env.client.get("/api/scenes/search", params={"q": "thịt kho", "max_recent_uses": -5})
    assert res.status_code == 422

    # Quality out of bounds (> 1.0)
    res = env.client.get("/api/scenes/search", params={"q": "thịt kho", "min_quality": 1.2})
    assert res.status_code == 422

    # Quality out of bounds (< 0.0)
    res = env.client.get("/api/scenes/search", params={"q": "thịt kho", "min_quality": -0.1})
    assert res.status_code == 422

    # min_duration > max_duration
    res = env.client.get(
        "/api/scenes/search",
        params={"q": "thịt kho", "min_duration_ms": 6000, "max_duration_ms": 2000},
    )
    assert res.status_code == 400
    assert "thời lượng" in res.json()["error"]["message"].lower()


def test_search_scenes_passes_all_filters_to_service(env: ApiEnv) -> None:
    fake = _CapturingSearch()
    env.app.dependency_overrides[get_scene_search] = lambda: fake

    res = env.client.get(
        "/api/scenes/search",
        params={
            "q": "thịt kho trứng",
            "limit": 15,
            "tag": "food_close_up",
            "dish": "thịt kho",
            "min_duration_ms": 1500,
            "max_duration_ms": 6000,
            "max_recent_uses": 2,
            "min_quality": 0.75,
        },
    )
    assert res.status_code == 200, res.text
    assert len(fake.calls) == 1
    query, limit, filters = fake.calls[0]
    assert query == "thịt kho trứng"
    assert limit == 15
    assert filters is not None
    assert filters.tag == "food_close_up"
    assert filters.dish == "thịt kho"
    assert filters.min_duration_ms == 1500
    assert filters.max_duration_ms == 6000
    assert filters.max_recent_uses == 2
    assert filters.min_quality == 0.75
