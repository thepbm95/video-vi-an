"""P5: which AI provider is in force, and `GET /api/settings/ai/health` (the "Kiểm tra kết nối"
button): runs each adapter's `healthcheck()` against a stand-in CLI, never spends a model call,
and the owner may pick the provider through `PUT /api/settings` (read by the next job)."""

import sys
from pathlib import Path
from typing import Any

import pytest
from tests.helpers.scenes import make_factory, make_settings
from tests.integration.api.conftest import ApiEnv, ApiEnvBuilder

from vian_studio.ai.factory import effective_ai_provider, settings_with_ai_provider

FAKES = Path(__file__).resolve().parents[2] / "fakes"
FAKE_CODEX = FAKES / "fake_codex_cli.py"
FAKE_AGY = FAKES / "fake_agy_cli.py"

VERSION_CLI = """
import sys
if "--version" in sys.argv:
    print("2.1.293 (Claude Code)")
else:
    sys.stderr.write("a model call: this must never happen")
    sys.exit(9)
"""


def cli_settings(tmp_path: Path, *, codex: str = "success", agy: str = "success") -> dict[str, Any]:
    claude = tmp_path / "fake_claude_version.py"
    claude.write_text(VERSION_CLI, encoding="utf-8")
    exe = Path(sys.executable)
    return {
        "claude_cli_path": exe,
        "claude_cli_prefix_args": [str(claude)],
        "codex_cli_path": exe,
        "codex_cli_prefix_args": [str(FAKE_CODEX), codex, str(tmp_path / "codex-dump.json")],
        "agy_cli_path": exe,
        "agy_cli_prefix_args": [str(FAKE_AGY), agy, str(tmp_path / "agy-dump.json")],
    }


def health(env: ApiEnv, provider: str | None = None) -> Any:
    params = {"provider": provider} if provider else {}
    return env.client.get("/api/settings/ai/health", params=params)


# ---- the provider in force --------------------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "label", "experimental"),
    [("claude", "Claude", False), ("codex", "Codex", True), ("agy", "Antigravity", True)],
)
def test_settings_say_which_provider_is_in_force(
    build_env: ApiEnvBuilder, name: str, label: str, experimental: bool
) -> None:
    env = build_env(ai_provider=name)
    env.login()
    effective = env.client.get("/api/settings").json()["effective"]
    assert effective["ai_provider"] == name
    assert effective["ai_provider_label"] == label
    assert effective["ai_provider_experimental"] is experimental


def test_the_default_provider_is_claude(env: ApiEnv) -> None:
    effective = env.client.get("/api/settings").json()["effective"]
    assert (effective["ai_provider"], effective["ai_provider_label"]) == ("claude", "Claude")
    assert "ai_provider" in env.client.get("/api/settings").json()["editable"]


def test_the_owner_can_pick_the_provider(env: ApiEnv) -> None:
    saved = env.client.put(
        "/api/settings", headers=env.headers, json={"values": {"ai_provider": "codex"}}
    )
    assert saved.status_code == 200, saved.text
    body = saved.json()
    assert body["overrides"]["ai_provider"] == "codex"
    assert body["effective"]["ai_provider_label"] == "Codex"
    assert body["effective"]["ai_provider_experimental"] is True
    assert env.client.get("/api/settings").json()["effective"]["ai_provider"] == "codex"


@pytest.mark.parametrize("bad", ["gemini", "", "Claude ", 3, None])
def test_an_unknown_provider_is_refused(env: ApiEnv, bad: object) -> None:
    response = env.client.put(
        "/api/settings", headers=env.headers, json={"values": {"ai_provider": bad}}
    )
    assert response.status_code == 422
    assert "ai_provider" in response.text
    assert env.client.get("/api/settings").json()["effective"]["ai_provider"] == "claude"


def test_validate_endpoint_knows_the_key(env: ApiEnv) -> None:
    ok = env.client.post(
        "/api/settings/validate", headers=env.headers, json={"values": {"ai_provider": "agy"}}
    )
    assert ok.json()["valid"] is True
    bad = env.client.post(
        "/api/settings/validate", headers=env.headers, json={"values": {"ai_provider": "x"}}
    )
    assert bad.json()["valid"] is False


def test_jobs_read_the_stored_choice(tmp_path: Path) -> None:
    settings = make_settings(tmp_path, ai_provider="claude")
    factory = make_factory(settings)
    assert effective_ai_provider(factory, settings) == "claude"
    assert settings_with_ai_provider(settings, factory) is settings  # nothing stored: untouched

    from vian_studio.repositories import SettingRepository

    with factory() as session:
        SettingRepository(session).set("ai_provider", "agy")
        session.commit()
    assert effective_ai_provider(factory, settings) == "agy"
    chosen = settings_with_ai_provider(settings, factory)
    assert chosen.ai_provider == "agy"
    assert settings.ai_provider == "claude"  # the original object is not changed


def test_a_garbled_stored_choice_falls_back_to_the_environment(tmp_path: Path) -> None:
    settings = make_settings(tmp_path, ai_provider="codex")
    factory = make_factory(settings)
    from vian_studio.repositories import SettingRepository

    with factory() as session:
        SettingRepository(session).set("ai_provider", "gemini")
        session.commit()
    assert effective_ai_provider(factory, settings) == "codex"


def test_planning_and_qc_jobs_build_the_chosen_provider(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The two places that build the provider for a job honour the stored choice."""
    from types import SimpleNamespace

    from vian_studio.jobs.schemas import JobContext
    from vian_studio.planning import service as planning_service
    from vian_studio.repositories import SettingRepository

    settings = make_settings(tmp_path)
    factory = make_factory(settings)
    with factory() as session:
        SettingRepository(session).set("ai_provider", "codex")
        session.commit()
    seen: list[str] = []

    def fake_build(settings_: Any, role: str = "planner") -> Any:
        seen.append(f"{role}:{settings_.ai_provider}")
        return object()

    monkeypatch.setattr(planning_service, "build_provider", fake_build)
    monkeypatch.setattr(
        "vian_studio.intelligence.indexing.build_adapters",
        lambda _s: SimpleNamespace(embedder=object()),
    )
    monkeypatch.setattr(planning_service, "ClaudePlanner", lambda *a, **k: object())
    monkeypatch.setattr(planning_service, "SceneSearchService", lambda *a, **k: object())
    monkeypatch.setattr(planning_service, "EvidenceResolver", lambda *a, **k: object())
    monkeypatch.setattr(planning_service, "PlanningService", lambda *a, **k: object())
    ctx = JobContext(
        job_id=__import__("uuid").uuid4(), attempt=1, settings=settings, session_factory=factory
    )
    planning_service.build_planning_service(ctx)
    assert seen == ["planner:codex"]


# ---- GET /settings/ai/health ------------------------------------------------------------------


def test_health_of_the_provider_in_force(build_env: ApiEnvBuilder, tmp_path: Path) -> None:
    env = build_env(**cli_settings(tmp_path))
    env.login()
    response = health(env)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["provider"] == "claude"
    assert body["label"] == "Claude"
    assert body["experimental"] is False
    assert body["ok"] is True
    assert body["version"] == "2.1.293 (Claude Code)"
    assert "2.1.293" in body["detail"]
    assert body["supports_images"] is True
    assert body["note"] is None


def test_health_of_codex_checks_version_and_login(build_env: ApiEnvBuilder, tmp_path: Path) -> None:
    env = build_env(**cli_settings(tmp_path))
    env.login()
    body = health(env, "codex").json()
    assert (body["provider"], body["label"], body["experimental"]) == ("codex", "Codex", True)
    assert body["ok"] is True
    assert body["version"] == "0.171.0-alpha.13.2"
    assert not (tmp_path / "codex-dump.json").exists()  # only --version / login status ran


def test_health_of_codex_says_when_it_is_logged_out(
    build_env: ApiEnvBuilder, tmp_path: Path
) -> None:
    env = build_env(**cli_settings(tmp_path, codex="logged_out"))
    env.login()
    body = health(env, "codex").json()
    assert body["ok"] is False
    assert "chưa đăng nhập" in body["detail"]
    assert body["version"]  # it did start, so the version is known


def test_health_of_agy(build_env: ApiEnvBuilder, tmp_path: Path) -> None:
    env = build_env(**cli_settings(tmp_path))
    env.login()
    body = health(env, "agy").json()
    assert (body["provider"], body["label"], body["experimental"]) == ("agy", "Antigravity", True)
    assert body["ok"] is True
    assert body["version"] == "1.5.28"
    assert not (tmp_path / "agy-dump.json").exists()


def test_health_of_agy_logged_out(build_env: ApiEnvBuilder, tmp_path: Path) -> None:
    env = build_env(**cli_settings(tmp_path, agy="logged_out"))
    env.login()
    body = health(env, "agy").json()
    assert body["ok"] is False
    assert "chưa đăng nhập" in body["detail"]


def test_a_missing_executable_is_a_plain_answer_not_an_error(
    build_env: ApiEnvBuilder, tmp_path: Path
) -> None:
    env = build_env(
        codex_cli_path=tmp_path / "khong-co.exe", agy_cli_path=tmp_path / "khong-co.exe"
    )
    env.login()
    for name in ("codex", "agy"):
        response = health(env, name)
        assert response.status_code == 200
        assert response.json()["ok"] is False
        assert "Không tìm thấy" in response.json()["detail"]


def test_health_follows_the_owners_pick(build_env: ApiEnvBuilder, tmp_path: Path) -> None:
    env = build_env(**cli_settings(tmp_path))
    env.login()
    env.client.put("/api/settings", headers=env.headers, json={"values": {"ai_provider": "agy"}})
    assert health(env).json()["provider"] == "agy"
    assert health(env, "claude").json()["provider"] == "claude"  # asking for another still works


def test_health_refuses_an_unknown_provider(env: ApiEnv) -> None:
    assert health(env, "gemini").status_code == 422


def test_health_needs_a_signed_in_person(build_env: ApiEnvBuilder, tmp_path: Path) -> None:
    env = build_env(**cli_settings(tmp_path))
    assert health(env).status_code == 401


def test_an_unexpected_failure_is_reported_without_details(
    env: ApiEnv, monkeypatch: pytest.MonkeyPatch
) -> None:
    def boom(_provider: object) -> object:
        raise RuntimeError("C:\\secret\\path sk-123")

    monkeypatch.setattr("vian_studio.api.routes.settings.healthcheck_of", boom)
    body = health(env, "codex").json()
    assert body["ok"] is False
    assert "secret" not in body["detail"] and "sk-123" not in body["detail"]
    assert "Codex" in body["detail"]


def test_a_provider_without_image_reading_carries_the_quality_note(
    env: ApiEnv, monkeypatch: pytest.MonkeyPatch
) -> None:
    from vian_studio.ai.base import DEFAULT_CAPS, HealthResult

    class NoImages:
        provider = "codex"
        model = "m"
        caps = DEFAULT_CAPS

        def healthcheck(self) -> HealthResult:
            return HealthResult(ok=True, detail="ổn", version="1")

    monkeypatch.setattr(
        "vian_studio.api.routes.settings.build_provider", lambda s, role: NoImages()
    )
    body = health(env, "codex").json()
    assert body["supports_images"] is False
    assert body["note"] == "Nhà cung cấp này không đọc được ảnh nên chất lượng có thể thấp hơn."
