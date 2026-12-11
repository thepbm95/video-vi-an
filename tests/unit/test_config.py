import os
from pathlib import Path

import pytest

from vian_studio.config import Settings, resolve_under_data_root
from vian_studio.domain.errors import UnsafePathError
from vian_studio.system_info import HardwareProbe


def test_resolve_under_data_root_rejects_parent_escape(tmp_path: Path) -> None:
    settings = Settings(data_root=tmp_path)
    with pytest.raises(UnsafePathError):
        resolve_under_data_root("../secret.txt", settings=settings)


def test_resolve_under_data_root_rejects_absolute_outside(tmp_path: Path) -> None:
    settings = Settings(data_root=tmp_path / "data")
    outside = str((tmp_path / "other.txt").resolve())
    with pytest.raises(UnsafePathError):
        resolve_under_data_root(outside, settings=settings)


def test_resolve_under_data_root_accepts_descendant(tmp_path: Path) -> None:
    settings = Settings(data_root=tmp_path)
    resolved = resolve_under_data_root("projects/a/../b/out.mp4", settings=settings)
    assert resolved == (tmp_path / "projects" / "b" / "out.mp4").resolve()


def test_settings_defaults_to_localhost() -> None:
    settings = Settings(_env_file=None)
    assert settings.host == "127.0.0.1"
    assert settings.port == 8000


def test_hardware_probe_has_cpu_ram_disk_profile(tmp_path: Path) -> None:
    profile = HardwareProbe.detect(tmp_path)
    assert profile.cpu_count >= 1
    assert profile.ram_total_bytes > 0
    assert profile.disk_free_bytes > 0
    assert profile.gpu_name is None or isinstance(profile.gpu_name, str)
    assert profile.vram_mb is None or profile.vram_mb > 0


def test_no_paid_claude_api_key_is_offered() -> None:
    """The owner has a Claude Max plan and no paid key: nothing may invite pasting one."""
    from vian_studio.config import REPO_ROOT

    assert "claude_api_key" not in Settings.model_fields
    example = (REPO_ROOT / ".env.example").read_text(encoding="utf-8")
    assert "CLAUDE_API_KEY" not in example


def test_dotenv_with_blank_leftover_export_root_still_loads(tmp_path: Path) -> None:
    """`VIAN_EXPORT_ROOT=` stays in older `.env` files after the handoff exporter was removed."""
    env_file = tmp_path / ".env"
    env_file.write_text("VIAN_EXPORT_ROOT=\nVIAN_WEB_ROOT=\nVIAN_PORT=8123\n", encoding="utf-8")
    settings = Settings(_env_file=env_file)  # type: ignore[call-arg]
    assert settings.port == 8123
    assert settings.web_root is None
    assert not hasattr(settings, "export_root")


def test_dotenv_with_leftover_schedule_lines_still_loads(tmp_path: Path) -> None:
    """The scheduler was removed; older `.env` files still carry its `VIAN_SCHEDULE_*` lines."""
    env_file = tmp_path / ".env"
    env_file.write_text(
        "VIAN_SCHEDULE_ENABLED=false\n"
        "VIAN_SCHEDULE_TIMEZONE=Asia/Ho_Chi_Minh\n"
        "VIAN_SCHEDULE_TICK_INTERVAL_S=30\n"
        "VIAN_SCHEDULE_SOURCE_SYNC_ENABLED=false\n"
        "VIAN_SCHEDULE_SOURCE_SYNC_TIME=03:00\n"
        "VIAN_SCHEDULE_BRAND_SYNC_ENABLED=false\n"
        "VIAN_SCHEDULE_BRAND_SYNC_TIME=03:30\n"
        "VIAN_SCHEDULE_DRAFTS_ENABLED=false\n"
        "VIAN_SCHEDULE_DRAFTS_TIME=07:00\n"
        "VIAN_SCHEDULE_MAINTENANCE_ENABLED=false\n"
        "VIAN_SCHEDULE_MAINTENANCE_TIME=04:00\n"
        "VIAN_PORT=8124\n",
        encoding="utf-8",
    )
    settings = Settings(_env_file=env_file)  # type: ignore[call-arg]
    assert settings.port == 8124
    assert settings.schedule_timezone == "Asia/Ho_Chi_Minh"  # still used for wait notices
    assert not hasattr(settings, "schedule_enabled")


def test_dotenv_with_leftover_website_menu_settings_still_loads(tmp_path: Path) -> None:
    """Website menu sync was removed; older `.env` files still carry its `VIAN_*` lines."""
    env_file = tmp_path / ".env"
    lines = [
        'VIAN_OFFICIAL_MENU_DOMAINS=["nhahangvian.com"]',
        'VIAN_BRAND_SOURCE_URLS=["https://nhahangvian.com/thuc-don/"]',
        "VIAN_BRAND_FETCH_TIMEOUT_S=15",
        "VIAN_PORT=8124",
    ]
    env_file.write_text(os.linesep.join(lines) + os.linesep, encoding="utf-8")
    settings = Settings(_env_file=env_file)  # type: ignore[call-arg]
    assert settings.port == 8124
    for gone in ("official_menu_domains", "brand_source_urls", "brand_fetch_timeout_s"):
        assert not hasattr(settings, gone)


LEFTOVER_AUTH_LINES = [
    "VIAN_LAN_MODE=true",
    "VIAN_ACCESS_PIN=24681035",
    "VIAN_SESSION_SECRET=leftover-session-secret-0123456789abcdef",
    "VIAN_LOGIN_MAX_FAILURES=5",
    "VIAN_LOGIN_GLOBAL_MAX_FAILURES=200",
    "VIAN_LOGIN_WINDOW_S=900",
    "VIAN_LOGIN_LOCKOUT_S=900",
    "VIAN_COOKIE_SECURE=auto",
    'VIAN_ALLOWED_HOSTS=["localhost","127.0.0.1","[::1]"]',
    "VIAN_CORS_ALLOWED_ORIGINS=[]",
    "VIAN_HOST=127.0.0.1",
    "VIAN_PORT=8124",
]


def test_dotenv_with_leftover_lan_pin_and_session_lines_still_loads_and_stays_local(
    tmp_path: Path,
) -> None:
    """LAN mode, the PIN, the login lockout and the fixed session secret were removed; an older
    `.env` may still carry their lines. They are ignored: the app starts, asks only for a name
    and keeps answering this computer only."""
    from fastapi.testclient import TestClient
    from tests.helpers.scenes import make_factory

    from vian_studio.main import create_app

    env_file = tmp_path / ".env"
    env_file.write_text(os.linesep.join(LEFTOVER_AUTH_LINES) + os.linesep, encoding="utf-8")
    settings = Settings(  # type: ignore[call-arg]
        _env_file=env_file, data_root=tmp_path / "data", web_root=tmp_path / "no-web"
    )
    assert settings.port == 8124
    assert settings.cookie_secure == "auto"
    gone = ("lan_mode", "access_pin", "session_secret", "login_max_failures", "login_lockout_s")
    for name in gone:
        assert not hasattr(settings, name)
    app = create_app(settings, session_factory=make_factory(settings))
    assert app.state.auth.secret != "leftover-session-secret-0123456789abcdef"
    near = TestClient(app, base_url="http://localhost", client=("127.0.0.1", 1234))
    login = near.post("/api/auth/login", json={"display_name": "Nguoi dung A"})
    assert login.status_code == 200  # no PIN asked, even though one is still in the file
    far = TestClient(app, base_url="http://localhost", client=("192.168.1.50", 1234))
    assert far.get("/api/health").status_code == 403
