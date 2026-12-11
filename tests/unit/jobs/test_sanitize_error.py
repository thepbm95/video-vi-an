"""Secret redaction of messages stored in job errors, audit details and API output."""

from collections.abc import Iterator
from pathlib import Path

import pytest
from pydantic import SecretStr

from vian_studio.config import Settings
from vian_studio.jobs import runner
from vian_studio.jobs.runner import register_secrets, sanitize_error


@pytest.fixture(autouse=True)
def _clean_registry() -> Iterator[None]:
    register_secrets()  # clear
    yield
    register_secrets()


@pytest.mark.parametrize(
    ("text", "leaked"),
    [
        ("refresh_token=abc123XYZ", "abc123XYZ"),
        ("client_secret: s3cr3tvalue", "s3cr3tvalue"),
        ("x-goog-api-key: AIzaFAKEKEY123", "AIzaFAKEKEY123"),
        ('{"access_token": "tok-123456"}', "tok-123456"),
        ("api-key=AAAA1111", "AAAA1111"),
        ('password="a\\"b"', 'b"'),
        (r"password='it\'s secret'", "secret"),
        ('login failed password="never closed and then more', "never closed"),
        ("password='never closed", "never closed"),
        ("PASSWD=hunter22", "hunter22"),
    ],
)
def test_secrets_are_redacted(text: str, leaked: str) -> None:
    out = sanitize_error(text)
    assert leaked not in out, out
    assert "***" in out


def test_escaped_quote_value_is_replaced_whole() -> None:
    assert sanitize_error('password="a\\"b" and more') == "password=*** and more"


def test_plain_text_and_similar_words_survive() -> None:
    text = "ffmpeg exited 1 while reading keyframes for scene 4 (monkey business)"
    assert sanitize_error(text) == text


def test_configured_secret_values_are_stripped_literally() -> None:
    register_secrets("Zq9-session-secret-value", "24681035", "gem-AIzaKEY", "ab")
    out = sanitize_error("boom Zq9-session-secret-value pin 24681035 key gem-AIzaKEY ab")
    for secret in ("Zq9-session-secret-value", "24681035", "gem-AIzaKEY"):
        assert secret not in out
    assert out.count("***") == 3
    assert out.endswith(" ab")  # too short to be a secret: left alone


def test_settings_secrets_are_registered(tmp_path: Path) -> None:
    settings = Settings(
        _env_file=None,  # type: ignore[call-arg]
        data_root=tmp_path,
        gemini_api_key=SecretStr("gemini-literal-key"),
    )
    runner.register_settings_secrets(settings)
    out = sanitize_error("boom gemini-literal-key")
    assert "literal-key" not in out


def test_the_api_registers_its_secrets_at_startup(tmp_path: Path) -> None:
    from vian_studio.main import create_app

    secret = "gem-" + "z" * 40
    settings = Settings(
        _env_file=None,  # type: ignore[call-arg]
        data_root=tmp_path,
        web_root=tmp_path / "none",
        gemini_api_key=SecretStr(secret),
    )
    create_app(settings)
    assert secret not in sanitize_error(f"boom {secret}")


# ------------------------------------------------------------------ linear time (no ReDoS)

_ADVERSARIAL = {
    "hyphen_words": "a-" * 100_000,
    "leading_hyphens": "-a" * 100_000 + "_key",
    "one_long_word": "a" * 200_000,
    "underscore_words": "ab_" * 70_000 + "x",
    "open_quotes": 'key="' * 40_000,
    "key_then_hyphens": "token=" + "a-" * 100_000,
    "query_ampersands": "?" + "&a" * 100_000,
    "bearer_run": "Bearer " + "a" * 200_000,
}


@pytest.mark.parametrize("name", sorted(_ADVERSARIAL))
def test_every_redaction_rule_is_linear_on_adversarial_input(name: str) -> None:
    import time

    text = _ADVERSARIAL[name]
    started = time.perf_counter()
    for pattern, replacement in runner._REDACTIONS:
        pattern.sub(replacement, text)
    assert time.perf_counter() - started < 1.0


@pytest.mark.parametrize("name", sorted(_ADVERSARIAL))
def test_sanitize_error_is_fast_and_bounded_on_huge_messages(name: str) -> None:
    import time

    started = time.perf_counter()
    out = sanitize_error(_ADVERSARIAL[name])
    assert time.perf_counter() - started < 0.5
    assert len(out) <= 2000


def test_input_is_capped_before_the_regex_work() -> None:
    text = "x" * 50_000 + " api_key=SECRETVALUE"
    assert "SECRETVALUE" not in sanitize_error(text)
    assert sanitize_error("p" * 50_000 + " ok") == "p" * 2000
