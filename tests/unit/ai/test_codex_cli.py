"""`CodexCliClient` (vian_studio.ai.codex_cli) against a fake `codex` executable
(tests/fakes/fake_codex_cli.py) and against real output samples from the B0.3 trials
(tests/fixtures/codex). No test calls the real CLI."""

import json
import sys
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import psutil
import pytest
from PIL import Image
from tests.helpers.scenes import make_settings

from vian_studio.ai import base, codex_cli, factory
from vian_studio.ai.base import (
    AiProvider,
    AiRequest,
    ProviderCaps,
    ProviderMissing,
    ProviderNotLoggedIn,
    ProviderProcess,
    ProviderTerminal,
    ProviderTimeout,
    ProviderUsageLimit,
    caps_of,
    healthcheck_of,
)
from vian_studio.ai.claude_cli import LIMIT_POLL_WAIT, LIMIT_RESET_MARGIN
from vian_studio.ai.codex_cli import CodexCliClient
from vian_studio.config import Settings
from vian_studio.jobs.schemas import JobError, RetryableJobError, WaitingJobError, wait_group

FAKE_CLI = Path(__file__).resolve().parents[2] / "fakes" / "fake_codex_cli.py"
FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "codex"
SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {"ok": {"type": "boolean"}},
    "required": ["ok"],
    "additionalProperties": False,
}


def request(**overrides: Any) -> AiRequest:
    values: dict[str, Any] = {
        "purpose": "test",
        "prompt_version": "test-v1",
        "system": "Bạn là trợ lý. Chỉ trả JSON.",
        "prompt": "Trả lời ok=true. Mâm cơm Việt — dữ liệu dài " + "x" * 40_000,
        "schema": SCHEMA,
    }
    values.update(overrides)
    return AiRequest(**values)


class Fake:
    def __init__(self, tmp_path: Path, mode: str, role: str = "planner", **settings: Any) -> None:
        self.dump = tmp_path / f"dump-{mode}.json"
        self.settings: Settings = make_settings(
            tmp_path,
            ai_provider="codex",
            codex_cli_path=Path(sys.executable),
            codex_cli_prefix_args=[str(FAKE_CLI), mode, str(self.dump)],
            **settings,
        )
        self.client = CodexCliClient(self.settings, role=role)  # type: ignore[arg-type]

    def seen(self) -> dict[str, Any]:
        data: dict[str, Any] = json.loads(self.dump.read_text(encoding="utf-8"))
        return data


def flag_value(argv: list[str], flag: str) -> str:
    return argv[argv.index(flag) + 1]


def config_values(argv: list[str]) -> list[str]:
    return [argv[i + 1] for i, arg in enumerate(argv) if arg == "-c"]


# ---- argv / stdin -----------------------------------------------------------------------------


def test_success_builds_safe_argv_and_sends_prompt_on_stdin(tmp_path: Path) -> None:
    fake = Fake(tmp_path, "success")
    req = request()
    result = fake.client.complete_json(req)
    seen = fake.seen()
    argv: list[str] = seen["argv"]

    assert argv[0] == "exec"
    assert argv[-1] == "-"  # the prompt is read from stdin
    for flag in ("--ephemeral", "--skip-git-repo-check", "--json"):
        assert flag in argv
    assert flag_value(argv, "-s") == "read-only"
    assert flag_value(argv, "-C") == seen["cwd"]
    assert seen["schema"] == SCHEMA  # --output-schema points at a file holding the schema
    assert flag_value(argv, "-o").endswith("last.txt")
    for forbidden in (
        "--dangerously-bypass-approvals-and-sandbox",
        "-m",
        "-i",
        "--oss",
        "--add-dir",
    ):
        assert forbidden not in argv
    assert not any(arg.startswith("--dangerously") for arg in argv)
    # The (long, Vietnamese) prompt goes through stdin, never the command line.
    assert seen["stdin"] == req.prompt
    assert all(req.prompt not in arg for arg in argv)
    # Runs in a private temp dir that is removed afterwards.
    assert Path(seen["cwd"]).resolve() != Path.cwd().resolve()
    assert not Path(seen["cwd"]).exists()

    assert result.data == {"ok": True, "echo": req.prompt[-20:]}
    assert result.provider == "codex_cli"
    assert result.model == "codex-default"
    assert result.usage["input_tokens"] == 17770
    assert result.usage["output_tokens"] == 21
    assert result.cost_usd is None
    assert result.latency_ms >= 0


def test_the_call_is_made_lean_with_c_overrides_only(tmp_path: Path) -> None:
    fake = Fake(tmp_path, "success", codex_reasoning_effort="low")
    fake.client.complete_json(request())
    values = config_values(fake.seen()["argv"])
    assert "service_tier='default'" in values
    assert "model_reasoning_effort='low'" in values
    plugins = next(v for v in values if v.startswith("plugins="))
    assert "'caveman@caveman'={enabled=false}" in plugins
    assert plugins.startswith("plugins={") and plugins.endswith("}")


def test_no_plugin_override_when_the_list_is_empty(tmp_path: Path) -> None:
    fake = Fake(tmp_path, "success", codex_disable_plugins=[])
    fake.client.complete_json(request())
    assert not any(v.startswith("plugins=") for v in config_values(fake.seen()["argv"]))


def test_the_system_prompt_goes_through_an_instructions_file(tmp_path: Path) -> None:
    fake = Fake(tmp_path, "success")
    fake.client.complete_json(request(system="Luật: chỉ trả JSON."))
    seen = fake.seen()
    assert seen["instructions"] == "Luật: chỉ trả JSON."
    assert "Luật: chỉ trả JSON." not in seen["stdin"]


def test_an_empty_system_prompt_adds_no_instructions_file(tmp_path: Path) -> None:
    fake = Fake(tmp_path, "success")
    fake.client.complete_json(request(system=""))
    seen = fake.seen()
    assert seen["instructions"] is None
    assert not any(v.startswith("model_instructions_file") for v in config_values(seen["argv"]))


def test_model_comes_from_the_request_then_the_role_setting(tmp_path: Path) -> None:
    fake = Fake(tmp_path, "success", codex_model="gpt-planner", codex_qc_model="gpt-qc")
    fake.client.complete_json(request())
    assert flag_value(fake.seen()["argv"], "-m") == "gpt-planner"
    fake.client.complete_json(request(model="gpt-pick"))
    assert flag_value(fake.seen()["argv"], "-m") == "gpt-pick"
    qc = Fake(tmp_path, "success", role="qc", codex_model="gpt-planner", codex_qc_model="gpt-qc")
    qc.client.complete_json(request())
    assert flag_value(qc.seen()["argv"], "-m") == "gpt-qc"
    assert qc.client.model == "gpt-qc"
    only_base = Fake(tmp_path, "success", role="qc", codex_model="gpt-planner")
    assert only_base.client.model == "gpt-planner"
    assert CodexCliClient(make_settings(tmp_path)).model == "codex-default"


def test_images_are_attached_with_i_and_listed_in_the_prompt(tmp_path: Path) -> None:
    pictures = []
    for index in (1, 2):
        path = tmp_path / f"anh{index}.png"
        Image.new("RGB", (2000, 1000), (index * 50, 10, 10)).save(path)
        pictures.append(path)
    broken = tmp_path / "hong.png"
    broken.write_bytes(b"not an image")
    fake = Fake(tmp_path, "success", claude_image_max_px=256)
    result = fake.client.complete_json(
        request(images=(pictures[0], broken, pictures[1]), image_scenes=("S1", "S2", "S3"))
    )
    seen = fake.seen()
    argv: list[str] = seen["argv"]
    attached = [argv[i + 1] for i, arg in enumerate(argv) if arg == "-i"]
    assert [Path(p).name for p in attached] == ["keyframe_01.jpg", "keyframe_03.jpg"]
    assert seen["images"] == ["keyframe_01.jpg", "keyframe_03.jpg"]  # resized copies in the cwd
    # an unreadable image leaves a gap in the numbers, the listing keeps image = scene
    assert "ảnh 1 = cảnh S1" in seen["stdin"]
    assert "ảnh 3 = cảnh S3" in seen["stdin"]
    assert "ảnh 2" not in seen["stdin"]
    assert result.usage["image_count"] == 2
    assert argv[-1] == "-" and "--json" in argv  # a multi-value -i never swallows the stdin marker


def test_the_environment_is_an_allowlist_without_any_api_key(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name in ("OPENAI_API_KEY", "CODEX_API_KEY", "ANTHROPIC_API_KEY", "GEMINI_API_KEY"):
        monkeypatch.setenv(name, "geheim")
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "codex-home"))
    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", "geheim")
    fake = Fake(tmp_path, "success")
    fake.client.complete_json(request())
    env = {key.upper(): value for key, value in fake.seen()["env"].items()}
    for name in ("OPENAI_API_KEY", "CODEX_API_KEY", "ANTHROPIC_API_KEY", "GEMINI_API_KEY"):
        assert name not in env
    assert "CLAUDE_CODE_OAUTH_TOKEN" not in env
    assert env["CODEX_HOME"] == str(tmp_path / "codex-home")  # the login lives there
    assert "PATH" in env or "SYSTEMROOT" in env


def test_a_successful_call_wakes_the_jobs_waiting_for_codex(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    woken: list[str] = []
    monkeypatch.setattr(codex_cli, "signal_available", woken.append)
    Fake(tmp_path, "success").client.complete_json(request())
    assert woken == ["codex"]
    with pytest.raises(ProviderProcess):
        Fake(tmp_path, "crash").client.complete_json(request())
    assert woken == ["codex"]  # a failed call wakes nobody


# ---- answers ----------------------------------------------------------------------------------


def test_the_answer_may_come_from_the_events_when_the_file_is_empty(tmp_path: Path) -> None:
    result = Fake(tmp_path, "events_only").client.complete_json(request(prompt="Hỏi gì đó"))
    assert result.data == {"ok": True, "echo": "Hỏi gì đó"}
    assert result.usage == {"input_tokens": 5, "output_tokens": 6, "image_count": 0}


def test_prose_that_is_not_json_is_returned_untrusted_as_text(tmp_path: Path) -> None:
    result = Fake(tmp_path, "not_json").client.complete_json(request())
    assert result.data is None
    assert result.text == "Xin chào, đây không phải JSON."


def test_parse_the_real_b03_sample() -> None:
    stdout = (FIXTURES / "success.jsonl").read_text(encoding="utf-8")
    result = codex_cli.parse_exec_output(
        stdout, "", 0, last_message='{"a":"xin chao","b":7}', latency_ms=6987, fallback_model="m"
    )
    assert result.data == {"a": "xin chao", "b": 7}
    assert result.model == "m"
    assert result.usage == {
        "input_tokens": 17770,
        "output_tokens": 21,
        "cache_read_input_tokens": 0,
        "reasoning_tokens": 0,
    }
    assert result.latency_ms == 6987
    # without the -o file the agent message of the events carries the same answer
    again = codex_cli.parse_exec_output(stdout, "", 0, last_message=None, latency_ms=1)
    assert again.data == {"a": "xin chao", "b": 7}


def test_a_fenced_json_answer_is_read(tmp_path: Path) -> None:
    result = codex_cli.parse_exec_output(
        "", "", 0, last_message='```json\n{"ok": true}\n```', latency_ms=1
    )
    assert result.data == {"ok": True}


# ---- errors -----------------------------------------------------------------------------------


def test_the_real_bad_model_error_is_terminal_and_names_the_setting(tmp_path: Path) -> None:
    fake = Fake(tmp_path, "bad_model", codex_model="mo-hinh-xyz")
    with pytest.raises(ProviderTerminal) as excinfo:
        fake.client.complete_json(request())
    error = excinfo.value
    assert isinstance(error, JobError) and not isinstance(error, RetryableJobError)
    assert "mo-hinh-xyz" in str(error) and "VIAN_CODEX_MODEL" in str(error)


def test_a_usage_limit_waits_until_the_stated_reset(tmp_path: Path) -> None:
    before = datetime.now(UTC)
    with pytest.raises(ProviderUsageLimit) as excinfo:
        Fake(tmp_path, "limit_in").client.complete_json(request())
    error = excinfo.value
    assert isinstance(error, WaitingJobError)
    assert error.wait_reason == "codex_usage_limit"
    assert wait_group(error.wait_reason) == "codex"
    assert error.provider_label == "Codex"
    # "try again in 5 minutes" + the 2 minute margin
    assert (
        before + timedelta(minutes=6, seconds=30) < error.retry_at < before + timedelta(minutes=8)
    )
    assert "Tài khoản Codex đã hết lượt dùng" in error.notice(error.retry_at, UTC)


def test_a_clock_time_reset_is_read_but_never_waited_past_the_poll_cap(tmp_path: Path) -> None:
    before = datetime.now(UTC)
    with pytest.raises(ProviderUsageLimit) as excinfo:
        Fake(tmp_path, "limit_at").client.complete_json(request())
    retry_at = excinfo.value.retry_at
    assert before <= retry_at <= before + LIMIT_POLL_WAIT + timedelta(seconds=30)


def test_a_far_reset_is_polled_and_a_missing_one_falls_back() -> None:
    now = datetime(2026, 12, 11, 9, 0, tzinfo=UTC)
    far = codex_cli.usage_limit_retry_at(
        "You've hit your usage limit. Try again in 3 days 4 hours 5 minutes.", now=now, local_tz=UTC
    )
    assert far == now + LIMIT_POLL_WAIT  # the owner may switch accounts meanwhile
    unsaid = codex_cli.usage_limit_retry_at("You've hit your usage limit.", now=now, local_tz=UTC)
    assert unsaid == now + base.LIMIT_FALLBACK_WAIT
    soon = codex_cli.usage_limit_retry_at("try again in 3 minutes", now=now, local_tz=UTC)
    assert soon == now + timedelta(minutes=3) + LIMIT_RESET_MARGIN


def test_reset_times_of_the_clock_and_date_forms() -> None:
    now = datetime(2026, 12, 11, 9, 0, tzinfo=UTC)
    at = codex_cli.parse_limit_reset("or try again at 3:42 PM.", now=now, local_tz=UTC)
    assert at == datetime(2026, 12, 11, 15, 42, tzinfo=UTC)
    tomorrow = codex_cli.parse_limit_reset("try again at 8:05 AM.", now=now, local_tz=UTC)
    assert tomorrow == datetime(2026, 12, 12, 8, 5, tzinfo=UTC)
    dated = codex_cli.parse_limit_reset(
        "try again at Dec 14th, 2026 3:42 PM.", now=now, local_tz=UTC
    )
    assert dated == datetime(2026, 12, 14, 15, 42, tzinfo=UTC)
    assert codex_cli.parse_limit_reset("hết lượt, không nói giờ", now=now, local_tz=UTC) is None


def test_a_missing_login_waits_without_failing(tmp_path: Path) -> None:
    with pytest.raises(ProviderNotLoggedIn) as excinfo:
        Fake(tmp_path, "login").client.complete_json(request())
    error = excinfo.value
    assert isinstance(error, WaitingJobError)
    assert error.wait_reason == "codex_login"
    assert error.provider_label == "Codex"
    assert error.retry_at - datetime.now(UTC) <= base.ACCOUNT_WAIT + timedelta(seconds=5)
    assert "Codex chưa đăng nhập" in error.notice(error.retry_at, UTC)


def test_a_crash_is_retryable_and_the_message_hides_secrets_and_prompt(tmp_path: Path) -> None:
    req = request(prompt="PROMPT-RIENG-" + "y" * 100)
    with pytest.raises(ProviderProcess) as excinfo:
        Fake(tmp_path, "crash").client.complete_json(req)
    error = excinfo.value
    assert isinstance(error, RetryableJobError) and not isinstance(error, WaitingJobError)
    assert "DUMMY_DUMMY" not in str(error)
    assert "PROMPT-RIENG" not in str(error)
    assert "3" in str(error)  # the exit code


def test_a_turn_without_an_answer_is_a_retryable_process_error(tmp_path: Path) -> None:
    with pytest.raises(ProviderProcess):
        Fake(tmp_path, "no_answer").client.complete_json(request())


def test_timeout_kills_the_whole_process_tree(tmp_path: Path) -> None:
    fake = Fake(tmp_path, "hang", codex_timeout_s=3.0)
    started = time.monotonic()
    with pytest.raises(ProviderTimeout) as excinfo:
        fake.client.complete_json(request())
    assert time.monotonic() - started < 30
    assert isinstance(excinfo.value, RetryableJobError)
    child = int(fake.dump.with_suffix(".child").read_text(encoding="utf-8"))
    deadline = time.monotonic() + 10
    while psutil.pid_exists(child) and time.monotonic() < deadline:
        try:
            if psutil.Process(child).status() == psutil.STATUS_ZOMBIE:
                break
        except psutil.NoSuchProcess:
            break
        time.sleep(0.1)
    assert not (psutil.pid_exists(child) and psutil.Process(child).status() != psutil.STATUS_ZOMBIE)


def test_a_missing_executable_is_terminal(tmp_path: Path) -> None:
    settings = make_settings(tmp_path, codex_cli_path=tmp_path / "khong-co.exe")
    with pytest.raises(ProviderMissing) as excinfo:
        CodexCliClient(settings).complete_json(request())
    assert isinstance(excinfo.value, JobError) and not isinstance(excinfo.value, RetryableJobError)
    assert "VIAN_CODEX_CLI_PATH" in str(excinfo.value)


# ---- error text classification ---------------------------------------------------------------


@pytest.mark.parametrize(
    "message",
    [
        "You've hit your usage limit. Upgrade to Plus to continue using Codex.",
        "exceeded retry limit, last status: 429 Too Many Requests",
        "rate limit exceeded",
        "Selected model is at capacity. Please try a different model.",
    ],
)
def test_limit_messages(message: str) -> None:
    with pytest.raises(ProviderUsageLimit):
        codex_cli.parse_exec_output(
            json.dumps({"type": "error", "message": message}) + "\n", "", 1, last_message=None
        )


@pytest.mark.parametrize(
    "message",
    [
        "ChatGPT OAuth login required",
        "Not logged in",
        "Your access token could not be refreshed. Please log out and sign in again.",
        "unexpected status 401 Unauthorized: Missing bearer or basic authentication",
    ],
)
def test_login_messages(message: str) -> None:
    with pytest.raises(ProviderNotLoggedIn):
        codex_cli.parse_exec_output("", message, 1, last_message=None)


def test_an_answer_that_merely_talks_about_a_limit_is_not_an_error() -> None:
    text = json.dumps({"ok": True, "note": "Món này hết lượt 429 rate limit"})
    result = codex_cli.parse_exec_output("", "", 0, last_message=text, latency_ms=1)
    assert result.data == {"ok": True, "note": "Món này hết lượt 429 rate limit"}


# ---- executable resolution -------------------------------------------------------------------


def test_a_configured_path_wins(tmp_path: Path) -> None:
    exe = tmp_path / "codex.exe"
    exe.write_bytes(b"")
    assert codex_cli.resolve_codex_executable(exe) == exe.resolve()
    with pytest.raises(ProviderMissing):
        codex_cli.resolve_codex_executable(tmp_path / "nope.exe")


def test_the_newest_vscode_extension_copy_is_found(tmp_path: Path) -> None:
    root = tmp_path / ".vscode" / "extensions"
    old = root / "openai.chatgpt-1.0-win32-x64" / "bin" / "windows-x86_64"
    new = root / "openai.chatgpt-2.0-win32-x64" / "bin" / "windows-x86_64"
    for folder in (old, new):
        folder.mkdir(parents=True)
        (folder / "codex.exe").write_bytes(b"")
    stamp = time.time()
    import os

    os.utime(old / "codex.exe", (stamp - 1000, stamp - 1000))
    found = codex_cli.resolve_codex_executable(None, home=tmp_path, which=lambda _: None)
    assert found == (new / "codex.exe").resolve()


def test_a_cmd_shim_is_replaced_by_the_exe_it_points_at(tmp_path: Path) -> None:
    exe = tmp_path / "real" / "codex.exe"
    exe.parent.mkdir()
    exe.write_bytes(b"")
    shim = tmp_path / "bin" / "codex.cmd"
    shim.parent.mkdir()
    shim.write_text(f'@echo off\r\n"{exe}" %*\r\n', encoding="utf-8")
    found = codex_cli.resolve_codex_executable(
        None,
        home=tmp_path / "khong-co-home",
        which=lambda name: str(shim) if name == "codex" else None,
    )
    assert found == exe.resolve()
    lone = tmp_path / "lone" / "codex.cmd"
    lone.parent.mkdir()
    lone.write_text("@echo off\r\nnode x.js\r\n", encoding="utf-8")
    with pytest.raises(ProviderMissing):
        codex_cli.resolve_codex_executable(
            None,
            home=tmp_path / "khong-co-home",
            which=lambda name: str(lone) if name == "codex" else None,
        )


def test_nothing_found_says_how_to_fix_it(tmp_path: Path) -> None:
    with pytest.raises(ProviderMissing) as excinfo:
        codex_cli.resolve_codex_executable(None, home=tmp_path, which=lambda _: None)
    assert "VIAN_CODEX_CLI_PATH" in str(excinfo.value)


# ---- healthcheck ------------------------------------------------------------------------------


def test_healthcheck_checks_version_and_login_without_a_model_call(tmp_path: Path) -> None:
    result = Fake(tmp_path, "success").client.healthcheck()
    assert result.ok is True
    assert result.version == "0.171.0-alpha.13.2"
    assert "0.171.0-alpha.13.2" in result.detail and "đã đăng nhập" in result.detail
    assert "khác bản" not in result.detail


def test_healthcheck_notes_a_version_other_than_the_tested_one(tmp_path: Path) -> None:
    result = Fake(tmp_path, "newer").client.healthcheck()
    assert result.ok is True
    assert result.version == "0.200.1"
    assert "khác bản đã thử" in result.detail and codex_cli.TESTED_VERSION_PREFIX in result.detail


def test_healthcheck_reports_a_missing_login(tmp_path: Path) -> None:
    result = Fake(tmp_path, "logged_out").client.healthcheck()
    assert result.ok is False
    assert "chưa đăng nhập" in result.detail
    assert result.version == "0.171.0-alpha.13.2"


def test_healthcheck_reports_a_missing_executable(tmp_path: Path) -> None:
    settings = make_settings(tmp_path, codex_cli_path=tmp_path / "khong-co.exe")
    result = CodexCliClient(settings).healthcheck()
    assert result.ok is False and result.version is None
    assert "Codex" in result.detail and "VIAN_CODEX_CLI_PATH" in result.detail


def test_healthcheck_gives_up_on_a_hanging_cli(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(codex_cli, "HEALTHCHECK_TIMEOUT_S", 1.0)
    settings = make_settings(
        tmp_path,
        codex_cli_path=Path(sys.executable),
        codex_cli_prefix_args=["-c", "import time; time.sleep(30)", "--"],
    )
    result = CodexCliClient(settings).healthcheck()
    assert result.ok is False and "quá 1 giây" in result.detail


def test_healthcheck_is_found_by_healthcheck_of(tmp_path: Path) -> None:
    assert healthcheck_of(Fake(tmp_path, "success").client).ok is True


# ---- contract ---------------------------------------------------------------------------------


def test_the_adapter_declares_what_it_can_do(tmp_path: Path) -> None:
    client = CodexCliClient(make_settings(tmp_path))
    assert isinstance(client, AiProvider)
    assert client.provider == "codex_cli"
    assert caps_of(client) == ProviderCaps(
        native_schema=True,
        supports_images=True,
        supports_system_prompt=True,
        max_prompt_bytes=None,
    )


def test_the_factory_builds_it_with_the_role(tmp_path: Path) -> None:
    settings = make_settings(tmp_path, ai_provider="codex", codex_qc_model="gpt-qc")
    planner = factory.build_provider(settings, role="planner")
    qc = factory.build_provider(settings, role="qc")
    assert type(planner) is CodexCliClient and type(qc) is CodexCliClient
    assert qc.model == "gpt-qc" and planner.model == "codex-default"


def test_the_label_and_wait_reasons_are_codexs() -> None:
    assert base.provider_label("codex") == "Codex"
    assert codex_cli.CodexUsageLimitError.wait_reason == "codex_usage_limit"
    assert codex_cli.CodexNotLoggedInError.wait_reason == "codex_login"
    assert codex_cli.WAIT_GROUP == "codex"


# ---- strict schemas ---------------------------------------------------------------------------


def test_strict_schema_requires_every_field_and_makes_the_optional_ones_nullable() -> None:
    schema = {
        "type": "object",
        "title": "Gốc",
        "properties": {
            "title": {"type": "string", "default": "x"},  # a FIELD named title is kept
            "note": {"type": "string", "maxLength": 80, "default": ""},
            "at_ms": {"anyOf": [{"type": "integer"}, {"type": "null"}], "default": None},
            "kind": {"enum": ["a", "b"], "type": "string"},
            "tags": {"type": "array", "items": {"type": "string"}},
            "inner": {
                "type": "object",
                "properties": {"x": {"type": "integer"}, "y": {"type": "number"}},
                "required": ["x"],
            },
            "pick": {"anyOf": [{"type": "string"}, {"type": "integer"}]},
        },
        "required": ["title"],
    }
    original = json.loads(json.dumps(schema))
    strict = codex_cli.strict_schema(schema)
    assert schema == original  # the input is not touched
    assert "title" not in strict and "default" not in strict["properties"]["title"]
    assert strict["additionalProperties"] is False
    assert strict["required"] == list(schema["properties"])
    props = strict["properties"]
    assert props["title"] == {"type": "string"}  # required stays as it was
    assert props["note"] == {"type": ["string", "null"], "maxLength": 80}
    assert props["at_ms"] == {"anyOf": [{"type": "integer"}, {"type": "null"}]}
    assert props["kind"] == {"enum": ["a", "b", None], "type": ["string", "null"]}
    assert props["tags"]["type"] == ["array", "null"]
    inner = props["inner"]
    assert inner["type"] == ["object", "null"] and inner["additionalProperties"] is False
    assert inner["required"] == ["x", "y"]
    assert inner["properties"]["x"] == {"type": "integer"}
    assert inner["properties"]["y"] == {"type": ["number", "null"]}
    assert props["pick"]["anyOf"][-1] == {"type": "null"}


def test_strict_schema_handles_items_refs_and_is_stable() -> None:
    schema = {
        "type": "object",
        "properties": {
            "rows": {
                "type": "array",
                "items": {"type": "object", "properties": {"a": {"type": "string"}}},
            },
            "link": {"$ref": "#/$defs/x"},
        },
        "required": ["rows"],
        "$defs": {"x": {"type": "object", "properties": {"b": {"type": "string"}}}},
    }
    strict = codex_cli.strict_schema(schema)
    assert strict["properties"]["rows"]["items"]["additionalProperties"] is False
    assert strict["properties"]["rows"]["items"]["required"] == ["a"]
    assert strict["properties"]["link"] == {"anyOf": [{"$ref": "#/$defs/x"}, {"type": "null"}]}
    assert strict["$defs"]["x"]["additionalProperties"] is False
    assert codex_cli.strict_schema(strict) == strict


def test_a_null_of_an_optional_field_is_dropped_from_the_answer() -> None:
    schema = {
        "type": "object",
        "properties": {
            "a": {"type": "string"},
            "n": {"type": "integer"},
            "keep": {"anyOf": [{"type": "string"}, {"type": "null"}]},
            "rows": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {"x": {"type": "integer"}, "y": {"type": "integer"}},
                    "required": ["x"],
                },
            },
        },
        "required": ["a", "keep"],
    }
    data = {"a": "s", "n": None, "keep": None, "rows": [{"x": 1, "y": None}, {"x": None}]}
    assert codex_cli.prune_nulls(data, schema) == {
        "a": "s",
        "keep": None,  # required, so a null is the answer
        "rows": [{"x": 1}, {"x": None}],
    }
    assert codex_cli.prune_nulls([1, None], schema) == [1, None]
    assert codex_cli.prune_nulls("x", {}) == "x"


def test_the_schema_file_is_the_strict_one_and_the_answer_is_pruned(tmp_path: Path) -> None:
    schema = {
        "type": "object",
        "properties": {"ok": {"type": "boolean"}, "echo": {"type": "string", "default": ""}},
        "required": ["ok"],
    }
    fake = Fake(tmp_path, "success")
    result = fake.client.complete_json(request(schema=schema))
    seen_schema = fake.seen()["schema"]
    assert (
        seen_schema["required"] == ["ok", "echo"] and seen_schema["additionalProperties"] is False
    )
    assert seen_schema["properties"]["echo"] == {"type": ["string", "null"]}
    assert result.data["ok"] is True


def test_the_real_schema_error_of_the_api_is_a_readable_process_error() -> None:
    line = (
        '{"type":"error","error":{"message":"Invalid schema for response_format '
        "'codex_output_schema': 'schema.additionalProperties' is required to be supplied and to "
        'be false when strict is true.","type":"invalid_request_error",'
        '"code":"invalid_json_schema"},"status":400}\n'
    )
    with pytest.raises(ProviderProcess) as excinfo:
        codex_cli.parse_exec_output(line, "", 1, last_message=None)
    assert "additionalProperties" in str(excinfo.value)
