"""The guards that keep a loopback-only app safe from other devices, web pages and the network.

The app only answers this computer. A page open in the owner's browser can still try DNS
rebinding or cross-site requests, so the Host allow-list, the Origin check, the CSRF token,
default deny and the security headers all stay; nothing may switch the loopback checks off.
"""

import inspect
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from tests.helpers.scenes import make_factory, make_settings
from tests.integration.api.conftest import ApiEnv, ApiEnvBuilder

from vian_studio.api.auth import ConfigurationError
from vian_studio.api.security import SecurityMiddleware
from vian_studio.config import Settings
from vian_studio.main import create_app

REMOTE_PEERS = ["192.168.1.50", "10.0.0.7", "203.0.113.9", "testclient"]
NON_LOOPBACK_BINDS = ["0.0.0.0", "192.168.1.20", "::", "myhost.lan", "[::]"]


def _app(tmp_path: Path, **overrides: object):  # type: ignore[no-untyped-def]
    settings = make_settings(tmp_path, **overrides)
    return create_app(settings, session_factory=make_factory(settings))


def _assert_security_headers(response) -> None:  # type: ignore[no-untyped-def]
    assert response.headers["x-frame-options"] == "DENY"
    assert response.headers["x-content-type-options"] == "nosniff"
    assert "default-src 'none'" in response.headers["content-security-policy"]


# ------------------------------------------------------------------ other devices on the network


@pytest.mark.parametrize("peer", REMOTE_PEERS)
def test_a_non_loopback_peer_is_refused_everywhere(tmp_path: Path, peer: str) -> None:
    app = _app(tmp_path)
    remote = TestClient(app, base_url="http://localhost", client=(peer, 1234))
    for response in (
        remote.get("/api/health"),
        remote.get("/api/session"),
        remote.get("/api/jobs"),
        remote.get("/"),
        remote.post("/api/auth/login", json={"display_name": "Nguoi dung A"}),
    ):
        assert response.status_code == 403
        assert response.json()["error"]["code"] == "local_only"
        assert "set-cookie" not in response.headers
        _assert_security_headers(response)


@pytest.mark.parametrize("peer", ["127.0.0.1", "127.0.0.5", "::1"])
def test_loopback_peers_are_served(tmp_path: Path, peer: str) -> None:
    client = TestClient(_app(tmp_path), base_url="http://localhost", client=(peer, 1234))
    assert client.get("/api/health").status_code == 200


# ------------------------------------------------------------------ DNS rebinding


@pytest.mark.parametrize(
    "base_url", ["http://evil.example:8000", "http://studio-pc:8000", "http://192.168.1.5:8000"]
)
def test_an_unknown_host_is_refused_even_with_a_matching_origin(
    tmp_path: Path, base_url: str
) -> None:
    client = TestClient(_app(tmp_path), base_url=base_url, client=("127.0.0.1", 1234))
    login = client.post(
        "/api/auth/login", json={"display_name": "Nguoi dung A"}, headers={"Origin": base_url}
    )
    assert login.status_code == 400
    assert login.json()["error"]["code"] == "invalid_host"
    assert "set-cookie" not in login.headers
    _assert_security_headers(login)
    assert client.get("/api/health").status_code == 400
    assert client.get("/").status_code == 400


@pytest.mark.parametrize(
    "base_url", ["http://localhost:8000", "http://127.0.0.1:8000", "http://[::1]:8000"]
)
def test_the_loopback_names_are_allowed_hosts(tmp_path: Path, base_url: str) -> None:
    client = TestClient(_app(tmp_path), base_url=base_url, client=("127.0.0.1", 1234))
    login = client.post(
        "/api/auth/login", json={"display_name": "Nguoi dung A"}, headers={"Origin": base_url}
    )
    assert login.status_code == 200


def test_a_configured_extra_host_is_allowed_and_others_are_not(tmp_path: Path) -> None:
    app = _app(tmp_path, allowed_hosts=["localhost", "vian.local", " 10.0.0.9:8000 "])
    ok = TestClient(app, base_url="http://vian.local:8000", client=("127.0.0.1", 1234))
    assert ok.get("/api/health").status_code == 200
    ok2 = TestClient(app, base_url="http://10.0.0.9:8000", client=("127.0.0.1", 1234))
    assert ok2.get("/api/health").status_code == 200
    other = TestClient(app, base_url="http://10.0.0.10:8000", client=("127.0.0.1", 1234))
    assert other.get("/api/health").status_code == 400


# ------------------------------------------------------------------ cross-site requests


def test_a_cross_origin_unsafe_request_is_refused(build_env: ApiEnvBuilder) -> None:
    api = build_env()
    for origin in ("http://evil.example", "null", "http://localhost.evil.example"):
        login = api.client.post(
            "/api/auth/login", json={"display_name": "Nguoi dung A"}, headers={"Origin": origin}
        )
        assert login.status_code == 403, origin
        assert login.json()["error"]["code"] == "origin_not_allowed"
        assert "set-cookie" not in login.headers
    api.login()
    # even with the right CSRF token, a foreign origin is refused
    foreign = api.client.post(
        "/api/auth/logout", headers={**api.headers, "Origin": "http://evil.example"}
    )
    assert foreign.status_code == 403
    assert foreign.json()["error"]["code"] == "origin_not_allowed"
    assert api.client.get("/api/session").json()["authenticated"] is True


def test_another_allowed_host_is_not_the_request_origin(tmp_path: Path) -> None:
    app = _app(tmp_path)
    client = TestClient(app, base_url="http://localhost:8000", client=("127.0.0.1", 1234))
    response = client.post(
        "/api/auth/login",
        json={"display_name": "Nguoi dung A"},
        headers={"Origin": "http://127.0.0.1:9999"},
    )
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "origin_not_allowed"


@pytest.mark.parametrize("method", ["POST", "PUT", "PATCH", "DELETE"])
def test_a_missing_or_wrong_csrf_token_is_refused(env: ApiEnv, method: str) -> None:
    for headers in ({}, {"X-CSRF-Token": "nope"}, {"X-CSRF-Token": env.csrf + "x"}):
        response = env.client.request(method, "/api/settings", json={}, headers=headers)
        assert response.status_code == 403
        assert response.json()["error"]["code"] == "csrf_failed"


def test_the_csrf_token_of_another_session_is_refused(build_env: ApiEnvBuilder) -> None:
    api = build_env()
    other = api.login("Nguoi dung B")["csrf_token"]
    api.client.cookies.clear()
    api.login("Nguoi dung A")
    response = api.client.post("/api/auth/logout", headers={"X-CSRF-Token": other})
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "csrf_failed"


def test_the_session_cookie_is_http_only_and_same_site_strict(build_env: ApiEnvBuilder) -> None:
    api = build_env()
    response = api.client.post("/api/auth/login", json={"display_name": "Nguoi dung A"})
    cookie = str(response.headers.get("set-cookie", "")).lower()
    assert "vian_session=" in cookie
    assert "httponly" in cookie
    assert "samesite=strict" in cookie
    assert "path=/" in cookie


# ------------------------------------------------------------------ default deny


@pytest.mark.parametrize(
    "path",
    ["/api/jobs", "/api/sources", "/api/reviews", "/api/settings", "/api/music", "/api/no/such"],
)
def test_an_unauthenticated_api_read_is_refused(build_env: ApiEnvBuilder, path: str) -> None:
    response = build_env().client.get(path)
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "not_authenticated"
    _assert_security_headers(response)


def test_responses_never_carry_the_signing_secret(build_env: ApiEnvBuilder) -> None:
    api = build_env()
    secret = api.app.state.auth.secret
    bodies = [
        str(api.login("Nguoi dung A")),
        api.client.get("/api/session").text,
        str(api.client.get("/api/session").headers),
    ]
    for body in bodies:
        assert secret not in body


# ------------------------------------------------------------------ errors


def test_unhandled_errors_are_a_json_500_with_security_headers(tmp_path: Path) -> None:
    settings = make_settings(tmp_path)
    app = create_app(settings, session_factory=make_factory(settings))

    @app.get("/api/boom-for-test")
    def boom() -> None:
        raise RuntimeError("secret internal detail /srv/path")

    # Auth is default-deny; sign in first.
    client = TestClient(app, base_url="http://localhost", client=("127.0.0.1", 1234))
    client.post("/api/auth/login", json={"display_name": "Nguoi dung A"})
    response = client.get("/api/boom-for-test")
    assert response.status_code == 500
    assert response.json()["error"]["code"] == "internal_error"
    assert "secret internal detail" not in response.text
    assert "Traceback" not in response.text
    assert response.headers["x-frame-options"] == "DENY"
    assert response.headers["x-content-type-options"] == "nosniff"
    assert "default-src 'none'" in response.headers["content-security-policy"]


# ------------------------------------------------------------------ startup


@pytest.mark.parametrize("host", NON_LOOPBACK_BINDS)
def test_a_non_loopback_host_refuses_to_start(tmp_path: Path, host: str) -> None:
    with pytest.raises(ConfigurationError, match="VIAN_HOST"):
        create_app(make_settings(tmp_path, host=host))


@pytest.mark.parametrize("host", ["127.0.0.1", "localhost", "::1", "[::1]", "127.0.0.5"])
def test_a_loopback_host_starts(tmp_path: Path, host: str) -> None:
    create_app(make_settings(tmp_path, host=host))


# ------------------------------------------------------------------ nothing switches them off

LEFTOVER_LAN_ENV = {
    "VIAN_LAN_MODE": "true",
    "VIAN_SESSION_SECRET": "s3cret-" + "x" * 40,
    "VIAN_ACCESS_PIN": "24681035",
}


def test_no_environment_variable_switches_the_loopback_checks_off(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for key, value in LEFTOVER_LAN_ENV.items():
        monkeypatch.setenv(key, value)
    for host in NON_LOOPBACK_BINDS:
        with pytest.raises(ConfigurationError, match="VIAN_HOST"):
            create_app(make_settings(tmp_path, host=host))
    app = _app(tmp_path)
    remote = TestClient(app, base_url="http://localhost", client=("192.168.1.50", 1234))
    assert remote.get("/api/health").status_code == 403


def test_no_setting_or_parameter_switches_the_loopback_checks_off() -> None:
    assert set(inspect.signature(SecurityMiddleware.__init__).parameters) == {
        "self",
        "app",
        "allowed_hosts",
    }
    assert set(inspect.signature(create_app).parameters) == {"settings", "session_factory"}
    assert not {"lan_mode", "loopback_only"} & set(Settings.model_fields)
