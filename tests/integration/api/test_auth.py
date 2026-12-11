"""Authentication, sessions, CSRF, lockout, CORS and startup rules of the local API."""

import threading
import uuid
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import select
from tests.helpers.scenes import make_settings
from tests.integration.api.conftest import ApiEnv, ApiEnvBuilder

from vian_studio.api.auth import ConfigurationError, build_auth_config
from vian_studio.main import create_app
from vian_studio.models import AuditEvent


def _set_cookie(response: Any) -> str:
    return str(response.headers.get("set-cookie", ""))


def _protected_status(api: ApiEnv) -> int:
    """Status of a protected path; 404 (no such route) still proves authentication passed."""
    status: int = api.client.get("/api/jobs").status_code
    return status


# --------------------------------------------------------------------------- local mode


def test_local_mode_session_flow(build_env: ApiEnvBuilder) -> None:
    api = build_env()
    anonymous = api.client.get("/api/session")
    assert anonymous.status_code == 200
    assert anonymous.json()["authenticated"] is False
    assert "mode" not in anonymous.json()
    assert "pin_required" not in anonymous.json()
    assert _protected_status(api) == 401

    data = api.login("  Nguoi   dung   A ")
    assert data["authenticated"] is True
    assert data["display_name"] == "Nguoi dung A"
    assert uuid.UUID(data["user_id"])

    session = api.client.get("/api/session").json()
    assert session["authenticated"] is True
    assert session["user_id"] == data["user_id"]
    assert session["csrf_token"] == data["csrf_token"]
    assert _protected_status(api) != 401


def test_same_name_gives_the_same_reviewer_id_on_every_login(build_env: ApiEnvBuilder) -> None:
    api = build_env()
    first = api.login("Nguoi dung A")
    api.client.cookies.clear()
    second = api.login("nguoi dung a ")
    assert first["user_id"] == second["user_id"]
    assert first["csrf_token"] != second["csrf_token"]


# --------------------------------------------------------------------------- cookie


def test_login_sets_http_only_same_site_cookie(build_env: ApiEnvBuilder) -> None:
    response = build_env().client.post("/api/auth/login", json={"display_name": "Nguoi dung A"})
    cookie = _set_cookie(response).lower()
    assert "vian_session=" in cookie
    assert "httponly" in cookie
    assert "samesite=strict" in cookie
    assert "path=/" in cookie
    assert "; secure" not in cookie  # plain http: the browser would drop a Secure cookie


def test_cookie_is_secure_over_https_and_when_forced(build_env: ApiEnvBuilder) -> None:
    https = build_env(base_url="https://localhost")
    response = https.client.post("/api/auth/login", json={"display_name": "Nguoi dung A"})
    assert "; secure" in _set_cookie(response).lower()

    forced = build_env(cookie_secure="always")
    response = forced.client.post("/api/auth/login", json={"display_name": "Nguoi dung A"})
    assert "; secure" in _set_cookie(response).lower()


def test_local_mode_generates_an_ephemeral_secret(tmp_path: Path) -> None:
    settings = make_settings(tmp_path)
    first = build_auth_config(settings)
    second = build_auth_config(settings)
    assert len(first.secret) >= 32
    assert first.secret != second.secret  # sessions never survive a restart


def test_sessions_of_another_secret_are_rejected(build_env: ApiEnvBuilder) -> None:
    api = build_env()
    api.login()
    cookie = api.client.cookies.get("vian_session")
    other = build_env()  # another app => another ephemeral secret
    other.client.cookies.set("vian_session", cookie or "")
    assert other.client.get("/api/session").json()["authenticated"] is False


# --------------------------------------------------------------------------- CSRF


def test_csrf_token_is_required_on_mutations(env: ApiEnv) -> None:
    missing = env.client.post("/api/auth/logout")
    assert missing.status_code == 403
    assert missing.json()["error"]["code"] == "csrf_failed"
    wrong = env.client.post("/api/auth/logout", headers={"X-CSRF-Token": "nope"})
    assert wrong.status_code == 403
    assert env.client.post("/api/auth/logout", headers=env.headers).status_code == 200


@pytest.mark.parametrize("method", ["POST", "PUT", "PATCH", "DELETE"])
def test_every_unsafe_method_needs_the_csrf_token(env: ApiEnv, method: str) -> None:
    response = env.client.request(method, "/api/anything/at/all", json={})
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "csrf_failed"


def test_logout_revokes_the_session(env: ApiEnv) -> None:
    cookie = env.client.cookies.get("vian_session")
    assert env.client.post("/api/auth/logout", headers=env.headers).status_code == 200
    env.client.cookies.set("vian_session", cookie or "")
    assert _protected_status(env) == 401


def test_tampered_or_expired_cookies_are_rejected(env: ApiEnv) -> None:
    cookie = env.client.cookies.get("vian_session") or ""
    # Drop the server-issued cookie first: setting a second, domain-less cookie of the same name
    # leaves both in the jar and which one is sent depends on the installed httpx stack.
    env.client.cookies.clear()
    env.client.cookies.set("vian_session", cookie[:-3] + "AAA")
    assert _protected_status(env) == 401
    env.client.cookies.clear()
    env.client.cookies.set("vian_session", "garbage")
    assert _protected_status(env) == 401


def test_sessions_expire(build_env: ApiEnvBuilder) -> None:
    api = build_env(session_ttl_s=60)
    now = [1000.0]
    api.app.state.auth.wall_clock = lambda: now[0]
    api.login()
    assert _protected_status(api) != 401
    now[0] += 61
    assert _protected_status(api) == 401


# ------------------------------------------------------------------- sessions live in this process


def _status_with(api: ApiEnv, cookie: str) -> int:
    status: int = api.client.get(
        "/api/jobs", headers={"Cookie": f"vian_session={cookie}"}
    ).status_code
    return status


def test_logout_ends_only_that_session(build_env: ApiEnvBuilder) -> None:
    api = build_env()
    api.login("Nguoi dung A")
    user_a = api.client.cookies.get("vian_session") or ""
    api.client.cookies.clear()
    api.login("Nguoi dung B")
    user_b = api.client.cookies.get("vian_session") or ""
    assert api.client.post("/api/auth/logout", headers=api.headers).status_code == 200
    api.client.cookies.clear()
    assert _status_with(api, user_b) == 401
    assert _status_with(api, user_a) != 401


def test_a_logged_out_session_stays_out_for_the_life_of_the_process(env: ApiEnv) -> None:
    cookie = env.client.cookies.get("vian_session") or ""
    assert env.client.post("/api/auth/logout", headers=env.headers).status_code == 200
    env.client.cookies.clear()
    for _ in range(3):
        assert _status_with(env, cookie) == 401
    session = env.client.get("/api/session", headers={"Cookie": f"vian_session={cookie}"})
    assert session.json()["authenticated"] is False
    env.login("Nguoi dung A")  # signing in again works
    assert _protected_status(env) != 401


def test_revocations_from_many_threads_are_all_kept(build_env: ApiEnvBuilder) -> None:
    """Replaces the old two-process state-file test: revocation now lives in this process."""
    config = build_env().app.state.auth
    issued = [[config.issue(f"Nguoi dung A {i} {n}") for n in range(15)] for i in range(4)]
    assert all(config.authenticate(cookie) is not None for row in issued for _, cookie in row)

    def work(index: int) -> None:
        for principal, _ in issued[index]:
            config.revoke(principal)

    threads = [threading.Thread(target=work, args=(i,)) for i in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert all(config.authenticate(cookie) is None for row in issued for _, cookie in row)


def test_a_restart_ends_every_session_even_with_a_leftover_secret(
    build_env: ApiEnvBuilder, monkeypatch: pytest.MonkeyPatch
) -> None:
    leftover = "leftover-" + "k" * 40
    monkeypatch.setenv("VIAN_SESSION_SECRET", leftover)
    first = build_env()
    first.login()
    cookie = first.client.cookies.get("vian_session") or ""
    restarted = build_env()
    assert first.app.state.auth.secret != leftover
    assert restarted.app.state.auth.secret not in (leftover, first.app.state.auth.secret)
    assert _status_with(restarted, cookie) == 401


def test_there_is_no_log_everyone_out_route(env: ApiEnv) -> None:
    response = env.client.post("/api/auth/logout-all", headers=env.headers)
    assert response.status_code == 404
    assert _protected_status(env) != 401


def test_sessions_never_touch_the_data_folder(build_env: ApiEnvBuilder, tmp_path: Path) -> None:
    auth_dir = tmp_path / "data" / "auth"
    auth_dir.mkdir(parents=True)
    old_state = auth_dir / "session-state.json"
    old_state.write_text('{"epoch": "old", "revoked": {}}', encoding="utf-8")
    before = (old_state.read_bytes(), old_state.stat().st_mtime_ns)
    api = build_env()
    api.login()
    assert api.client.post("/api/auth/logout", headers=api.headers).status_code == 200
    assert (old_state.read_bytes(), old_state.stat().st_mtime_ns) == before
    assert sorted(path.name for path in auth_dir.iterdir()) == ["session-state.json"]


# --------------------------------------------------------------------------- hardening


def test_untrusted_host_header_is_refused_in_local_mode(build_env: ApiEnvBuilder) -> None:
    api = build_env(base_url="http://evil.example")
    assert api.client.get("/api/health").status_code == 400


def test_foreign_origin_cannot_log_in(build_env: ApiEnvBuilder) -> None:
    api = build_env()
    response = api.client.post(
        "/api/auth/login",
        json={"display_name": "Nguoi dung A"},
        headers={"Origin": "http://evil.example"},
    )
    assert response.status_code == 403
    same = api.client.post(
        "/api/auth/login",
        json={"display_name": "Nguoi dung A"},
        headers={"Origin": "http://localhost"},
    )
    assert same.status_code == 200


def test_security_headers_on_every_response(env: ApiEnv) -> None:
    for response in (env.client.get("/api/health"), env.client.get("/api/session")):
        headers = response.headers
        assert headers["x-content-type-options"] == "nosniff"
        assert headers["x-frame-options"] == "DENY"
        assert headers["referrer-policy"] == "no-referrer"
        assert "frame-ancestors 'none'" in headers["content-security-policy"]
        assert "no-store" in headers["cache-control"]


def test_cors_rejects_wildcards_and_only_echoes_allowed_origins(
    build_env: ApiEnvBuilder, tmp_path: Path
) -> None:
    with pytest.raises(ConfigurationError, match="cors"):
        create_app(make_settings(tmp_path, cors_allowed_origins=["*"]))
    api = build_env(cors_allowed_origins=["http://localhost:3000"])
    allowed = api.client.get("/api/health", headers={"Origin": "http://localhost:3000"})
    assert allowed.headers["access-control-allow-origin"] == "http://localhost:3000"
    assert allowed.headers["access-control-allow-credentials"] == "true"
    other = api.client.get("/api/health", headers={"Origin": "http://evil.example"})
    assert "access-control-allow-origin" not in other.headers
    default = build_env().client.get("/api/health", headers={"Origin": "http://localhost:3000"})
    assert "access-control-allow-origin" not in default.headers


def test_responses_never_carry_secrets(build_env: ApiEnvBuilder) -> None:
    api = build_env(gemini_api_key="DUMMY_gem_literal_key")
    data = api.login("Nguoi dung A")
    bodies = [
        str(data),
        api.client.get("/api/session").text,
        api.client.post("/api/auth/login", json={"display_name": " "}).text,
        api.client.get("/api/settings").text,
    ]
    for body in bodies:
        assert api.app.state.auth.secret not in body
        assert "DUMMY_gem_literal_key" not in body


def test_login_and_logout_are_audited(env: ApiEnv) -> None:
    user_id = env.client.get("/api/session").json()["user_id"]
    env.client.post("/api/auth/logout", headers=env.headers)
    with env.factory() as session:
        rows = list(session.scalars(select(AuditEvent)))
    assert {row.action for row in rows} >= {"auth.login", "auth.logout"}
    assert {row.actor_id for row in rows} == {user_id}


def test_unauthenticated_failure_body_is_stable(build_env: ApiEnvBuilder) -> None:
    api = build_env()
    response = api.client.get("/api/jobs")
    assert response.status_code == 401
    assert response.json() == {"error": {"code": "not_authenticated", "message": "Cần đăng nhập."}}


# --------------------------------------------------------------------------- malformed headers


def _raw(api: ApiEnv, method: str, path: str, headers: list[tuple[bytes, bytes]]) -> Any:
    return api.client.request(method, path, headers=headers)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "cookie",
    [
        "vian_session=v1.\xe9.abc",
        "vian_session=v1.abc.\xe9\xe9",
        "vian_session=v1.²³.¹",
        "vian_session=\xff\xfe",
    ],
)
def test_non_ascii_cookies_are_anonymous_not_a_500(env: ApiEnv, cookie: str) -> None:
    env.client.cookies.clear()
    response = _raw(env, "GET", "/api/jobs", [(b"cookie", cookie.encode("latin-1"))])
    assert response.status_code == 401
    session = _raw(env, "GET", "/api/session", [(b"cookie", cookie.encode("latin-1"))])
    assert session.status_code == 200
    assert session.json()["authenticated"] is False


def test_non_ascii_csrf_token_is_refused_not_a_500(env: ApiEnv) -> None:
    response = _raw(
        env,
        "POST",
        "/api/auth/logout",
        [(b"x-csrf-token", "\xe9²".encode("latin-1"))],
    )
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "csrf_failed"


# --------------------------------------------------------------------------- local-only mode


@pytest.mark.parametrize("client_host", ["192.168.1.50", "10.0.0.7", "testclient"])
def test_local_mode_serves_loopback_clients_only(tmp_path: Path, client_host: str) -> None:
    from fastapi.testclient import TestClient

    app = create_app(make_settings(tmp_path))
    remote = TestClient(app, base_url="http://localhost", client=(client_host, 1234))
    # a LAN peer that forges `Host: localhost` still gets nothing, not even a login
    assert remote.get("/api/health").status_code == 403
    login = remote.post("/api/auth/login", json={"display_name": "Nguoi dung A"})
    assert login.status_code == 403
    assert login.json()["error"]["code"] == "local_only"
    assert "set-cookie" not in login.headers
    for loopback in ("127.0.0.1", "::1"):
        near = TestClient(app, base_url="http://localhost", client=(loopback, 1234))
        assert near.get("/api/health").status_code == 200
