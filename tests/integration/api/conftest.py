"""Shared fixtures for the API tests: an app over a tmp SQLite store and a signed-in client."""

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session, sessionmaker
from tests.helpers.scenes import make_factory, make_settings

from vian_studio.config import Settings
from vian_studio.main import create_app


@dataclass
class ApiEnv:
    app: FastAPI
    client: TestClient
    settings: Settings
    factory: sessionmaker[Session]
    csrf: str = ""

    @property
    def headers(self) -> dict[str, str]:
        return {"X-CSRF-Token": self.csrf}

    def login(self, name: str = "Nguoi dung A", pin: str | None = None) -> dict[str, Any]:
        body: dict[str, Any] = {"display_name": name}
        if pin is not None:
            body["pin"] = pin
        response = self.client.post("/api/auth/login", json=body)
        assert response.status_code == 200, response.text
        data: dict[str, Any] = response.json()
        self.csrf = data["csrf_token"]
        return data


ApiEnvBuilder = Callable[..., ApiEnv]


@pytest.fixture
def build_env(tmp_path: Path) -> ApiEnvBuilder:
    """`build_env(**settings, base_url=...)` -> app + client (not signed in)."""

    def build(*, base_url: str = "http://localhost", **overrides: Any) -> ApiEnv:
        settings = make_settings(tmp_path, **overrides)
        factory = make_factory(settings)
        app = create_app(settings, session_factory=factory)
        client = TestClient(app, base_url=base_url, client=("127.0.0.1", 50000))
        return ApiEnv(app, client, settings, factory)

    return build


@pytest.fixture
def env(build_env: ApiEnvBuilder) -> ApiEnv:
    """A local-mode app with a signed-in client."""
    api = build_env()
    api.login()
    return api
