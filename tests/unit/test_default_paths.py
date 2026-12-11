"""The default data root and database URL belong to the repository, not to the current directory."""

from pathlib import Path

import pytest

from vian_studio.config import REPO_ROOT, Settings, find_repo_root


def _settings(**overrides: object) -> Settings:
    return Settings(_env_file=None, **overrides)  # type: ignore[call-arg]


def test_repo_root_is_this_repository() -> None:
    assert (REPO_ROOT / "pyproject.toml").is_file()
    assert (REPO_ROOT / "apps" / "api").is_dir()


def test_defaults_do_not_depend_on_the_current_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    here = _settings()
    monkeypatch.chdir(tmp_path)
    elsewhere = _settings()
    assert elsewhere.data_root == here.data_root == REPO_ROOT / "data"
    assert elsewhere.database_url == here.database_url
    assert elsewhere.database_url == f"sqlite:///{(REPO_ROOT / 'data' / 'vian.db').as_posix()}"


def test_relative_values_are_anchored_to_the_repository(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("VIAN_DATA_ROOT", "./store")
    monkeypatch.setenv("VIAN_DATABASE_URL", "sqlite:///./store/main.db")
    settings = _settings()
    assert settings.data_root == REPO_ROOT / "store"
    assert settings.database_url == f"sqlite:///{(REPO_ROOT / 'store' / 'main.db').as_posix()}"
    assert not (tmp_path / "store").exists()


@pytest.mark.parametrize(
    "url",
    ["sqlite://", "sqlite:///:memory:", "postgresql://u:p@localhost/db"],
)
def test_other_database_urls_are_left_alone(url: str) -> None:
    assert _settings(database_url=url).database_url == url


def test_absolute_values_are_kept(tmp_path: Path) -> None:
    db = (tmp_path / "x.db").as_posix()
    settings = _settings(data_root=tmp_path, database_url=f"sqlite:///{db}")
    assert settings.data_root == tmp_path
    assert settings.database_url == f"sqlite:///{db}"


def test_a_source_checkout_is_the_repo_root(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text("[project]\n", encoding="utf-8")
    assert find_repo_root(tmp_path, cwd=Path("/elsewhere")) == tmp_path


def test_a_non_editable_install_falls_back_to_the_working_directory(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    site = tmp_path / ".venv" / "Lib"  # no pyproject.toml above: a wheel in site-packages
    site.mkdir(parents=True)
    work = tmp_path / "work"
    work.mkdir()
    with caplog.at_level("WARNING"):
        assert find_repo_root(site, cwd=work) == work
    assert "VIAN_DATA_ROOT" in caplog.text
