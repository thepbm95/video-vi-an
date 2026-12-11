"""`AgyCliClient` (vian_studio.ai.agy_cli) against a fake `agy` executable
(tests/fakes/fake_agy_cli.py) and against real output samples (tests/fixtures/agy: B0.3 trials and
the print timeout). No test calls the real CLI."""

import json
import os
import sys
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import psutil
import pytest
from PIL import Image
from tests.helpers.scenes import make_settings

from vian_studio.ai import agy_cli, base, cli_common, factory
from vian_studio.ai.agy_cli import AgyCliClient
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
from vian_studio.ai.cli_common import build_contact_sheets
from vian_studio.config import Settings
from vian_studio.jobs.schemas import JobError, RetryableJobError, WaitingJobError, wait_group

FAKE_CLI = Path(__file__).resolve().parents[2] / "fakes" / "fake_agy_cli.py"
FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "agy"
SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {"ok": {"type": "boolean"}},
    "required": ["ok"],
    "additionalProperties": False,
}


def fixture(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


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
            ai_provider="agy",
            agy_cli_path=Path(sys.executable),
            agy_cli_prefix_args=[str(FAKE_CLI), mode, str(self.dump)],
            **settings,
        )
        self.client = AgyCliClient(self.settings, role=role)

    def seen(self) -> dict[str, Any]:
        data: dict[str, Any] = json.loads(self.dump.read_text(encoding="utf-8"))
        return data


def flag_value(argv: list[str], flag: str) -> str:
    return argv[argv.index(flag) + 1]


# ---- argv / prompt file -----------------------------------------------------------------------


def test_success_builds_safe_argv_and_hands_the_prompt_over_as_a_file(tmp_path: Path) -> None:
    fake = Fake(tmp_path, "success", agy_timeout_s=120.0)
    req = request()
    result = fake.client.complete_json(req)
    seen = fake.seen()
    argv: list[str] = seen["argv"]

    assert flag_value(argv, "--mode") == "plan"  # no file edits, no commands
    assert flag_value(argv, "--output-format") == "json"
    assert seen["schema"] == SCHEMA  # --json-schema points at a file holding the schema
    assert flag_value(argv, "--add-dir") == seen["cwd"]
    assert flag_value(argv, "--print-timeout") == "120s"
    assert not any(arg.startswith("--dangerously") for arg in argv)
    for forbidden in ("--model", "-i", "--continue", "--conversation", "--remote-agent"):
        assert forbidden not in argv
    # agy cannot read stdin and the prompt is long: -p only names the prompt file
    instruction = flag_value(argv, "-p")
    assert str(Path(seen["cwd"]) / "prompt.txt") in instruction
    assert all(req.prompt not in arg for arg in argv)
    assert argv[-2] == "-p"
    assert Path(seen["cwd"]).resolve() != Path.cwd().resolve()
    assert not Path(seen["cwd"]).exists()  # removed afterwards

    assert result.data == {"ok": True, "echo": seen["prompt"][-20:]}
    assert result.provider == "agy_cli"
    assert result.model == "agy-default"
    assert result.usage["input_tokens"] == 17991
    assert result.usage["output_tokens"] == 101
    assert result.usage["reasoning_tokens"] == 78
    assert result.cost_usd is None
    assert result.num_turns == 1
    assert result.latency_ms >= 0


def test_the_call_runs_in_an_empty_temp_dir_so_no_project_instructions_are_read(
    tmp_path: Path,
) -> None:
    fake = Fake(tmp_path, "success")
    fake.client.complete_json(request())
    assert fake.seen()["files"] == ["prompt.txt", "schema.json"]  # no AGENTS.md, no CLAUDE.md


def test_the_system_prompt_is_merged_into_the_prompt_file(tmp_path: Path) -> None:
    fake = Fake(tmp_path, "success")
    req = request(system="Luật: chỉ trả JSON.", prompt="Hỏi: mấy giờ?")
    fake.client.complete_json(req)
    prompt = fake.seen()["prompt"]
    assert "Luật: chỉ trả JSON." in prompt and "Hỏi: mấy giờ?" in prompt
    assert prompt.index("Luật: chỉ trả JSON.") < prompt.index("Hỏi: mấy giờ?")
    fake.client.complete_json(request(system="", prompt="Chỉ có yêu cầu"))
    assert "# Quy tắc" not in fake.seen()["prompt"]


def test_model_comes_from_the_request_then_the_role_setting(tmp_path: Path) -> None:
    fake = Fake(
        tmp_path, "success", agy_model="gemini-4-hydrogen-low", agy_qc_model="gemini-4-neon-high"
    )
    fake.client.complete_json(request())
    assert flag_value(fake.seen()["argv"], "--model") == "gemini-4-hydrogen-low"
    result = fake.client.complete_json(request(model="gemini-4-carbon-low"))
    assert flag_value(fake.seen()["argv"], "--model") == "gemini-4-carbon-low"
    assert result.model == "gemini-4-carbon-low"
    qc = Fake(tmp_path, "success", role="qc", agy_model="a", agy_qc_model="b")
    qc.client.complete_json(request())
    assert flag_value(qc.seen()["argv"], "--model") == "b" and qc.client.model == "b"
    only_base = Fake(tmp_path, "success", role="qc", agy_model="a")
    assert only_base.client.model == "a"
    assert AgyCliClient(make_settings(tmp_path)).model == "agy-default"


def test_images_are_copied_next_to_the_prompt_and_listed_by_path(tmp_path: Path) -> None:
    pictures = []
    for index in (1, 2):
        path = tmp_path / f"anh{index}.png"
        Image.new("RGB", (2000, 1000), (index * 50, 10, 10)).save(path)
        pictures.append(path)
    broken = tmp_path / "hong.png"
    broken.write_bytes(b"not an image")
    fake = Fake(tmp_path, "success", claude_image_max_px=256, agy_contact_sheet=False)
    result = fake.client.complete_json(
        request(images=(pictures[0], broken, pictures[1]), image_scenes=("S1", "S2", "S3"))
    )
    seen = fake.seen()
    assert seen["files"] == ["keyframe_01.jpg", "keyframe_03.jpg", "prompt.txt", "schema.json"]
    prompt = seen["prompt"]
    assert f"ảnh 1 = cảnh S1: {Path(seen['cwd']) / 'keyframe_01.jpg'}" in prompt
    assert "ảnh 3 = cảnh S3" in prompt and "ảnh 2" not in prompt
    assert result.usage["image_count"] == 2


def test_the_environment_is_an_allowlist_without_any_api_key(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name in ("GEMINI_API_KEY", "GOOGLE_API_KEY", "OPENAI_API_KEY", "ANTHROPIC_API_KEY"):
        monkeypatch.setenv(name, "geheim")
    fake = Fake(tmp_path, "success")
    fake.client.complete_json(request())
    env = {key.upper() for key in fake.seen()["env"]}
    for name in ("GEMINI_API_KEY", "GOOGLE_API_KEY", "OPENAI_API_KEY", "ANTHROPIC_API_KEY"):
        assert name not in env
    assert "PATH" in env or "SYSTEMROOT" in env


def test_a_successful_call_wakes_the_jobs_waiting_for_agy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    woken: list[str] = []
    monkeypatch.setattr(agy_cli, "signal_available", woken.append)
    Fake(tmp_path, "success").client.complete_json(request())
    assert woken == ["agy"]
    with pytest.raises(ProviderProcess):
        Fake(tmp_path, "crash").client.complete_json(request())
    assert woken == ["agy"]


# ---- answers ----------------------------------------------------------------------------------


def test_log_lines_before_the_envelope_are_skipped(tmp_path: Path) -> None:
    result = Fake(tmp_path, "noisy").client.complete_json(request(prompt="Hỏi gì đó"))
    assert result.data["ok"] is True


def test_plain_text_json_without_an_envelope_is_read(tmp_path: Path) -> None:
    result = Fake(tmp_path, "text_only").client.complete_json(request(prompt="Hỏi gì đó"))
    assert result.data["ok"] is True
    assert result.usage == {"image_count": 0}


def test_parse_the_real_b03_sample() -> None:
    result = agy_cli.parse_print_output(
        fixture("success.txt"), "", 0, latency_ms=33483, fallback_model="gemini-4-hydrogen-low"
    )
    assert result.data == {"a": "xin chao", "b": 7}
    assert result.text == '{"a":"xin chao","b":7}'
    assert result.model == "gemini-4-hydrogen-low"
    assert result.usage == {
        "input_tokens": 17991,
        "output_tokens": 101,
        "reasoning_tokens": 78,
        "cache_read_input_tokens": 0,
    }
    assert result.num_turns == 1 and result.latency_ms == 33483


def test_an_answer_only_in_the_response_text_is_parsed() -> None:
    envelope = json.dumps({"status": "SUCCESS", "response": '```json\n{"ok": true}\n```'})
    assert agy_cli.parse_print_output(envelope, "", 0).data == {"ok": True}


def test_prose_that_is_not_json_is_returned_untrusted_as_text() -> None:
    envelope = json.dumps({"status": "SUCCESS", "response": "Xin chào, không phải JSON."})
    result = agy_cli.parse_print_output(envelope, "", 0)
    assert result.data is None and result.text == "Xin chào, không phải JSON."


def test_a_success_without_any_answer_is_a_retryable_process_error(tmp_path: Path) -> None:
    with pytest.raises(ProviderProcess):
        Fake(tmp_path, "no_answer").client.complete_json(request())


# ---- errors -----------------------------------------------------------------------------------


def test_the_real_print_timeout_is_a_retryable_timeout() -> None:
    with pytest.raises(ProviderTimeout) as excinfo:
        agy_cli.parse_print_output(fixture("print-timeout.txt"), "", 3)
    assert isinstance(excinfo.value, RetryableJobError)
    assert not isinstance(excinfo.value, WaitingJobError)


def test_the_real_bad_model_error_is_terminal_and_names_the_setting() -> None:
    with pytest.raises(ProviderTerminal) as excinfo:
        agy_cli.parse_print_output(fixture("bad-model.txt"), "", 1)
    error = excinfo.value
    assert isinstance(error, JobError) and not isinstance(error, RetryableJobError)
    assert "VIAN_AGY_MODEL" in str(error)


def test_a_usage_limit_waits_until_the_stated_reset(tmp_path: Path) -> None:
    before = datetime.now(UTC)
    with pytest.raises(ProviderUsageLimit) as excinfo:
        Fake(tmp_path, "limit").client.complete_json(request())
    error = excinfo.value
    assert isinstance(error, WaitingJobError)
    assert error.wait_reason == "agy_usage_limit"
    assert wait_group(error.wait_reason) == "agy"
    assert error.provider_label == "Antigravity"
    # "quota will reset after 5m" + the 2 minute margin
    assert (
        before + timedelta(minutes=6, seconds=30) < error.retry_at < before + timedelta(minutes=8)
    )
    assert "Tài khoản Antigravity đã hết lượt dùng" in error.notice(error.retry_at, UTC)


def test_a_far_reset_is_polled_and_a_missing_one_falls_back() -> None:
    now = datetime(2026, 12, 11, 9, 0, tzinfo=UTC)
    far = agy_cli.usage_limit_retry_at("quota will reset after 70h12m45s", now=now)
    assert far == now + LIMIT_POLL_WAIT
    assert (
        agy_cli.usage_limit_retry_at("RESOURCE_EXHAUSTED", now=now)
        == now + base.LIMIT_FALLBACK_WAIT
    )
    soon = agy_cli.usage_limit_retry_at("will reset after 3m", now=now)
    assert soon == now + timedelta(minutes=3) + LIMIT_RESET_MARGIN


def test_a_missing_login_waits_without_failing(tmp_path: Path) -> None:
    with pytest.raises(ProviderNotLoggedIn) as excinfo:
        Fake(tmp_path, "login").client.complete_json(request())
    error = excinfo.value
    assert isinstance(error, WaitingJobError)
    assert error.wait_reason == "agy_login"
    assert error.provider_label == "Antigravity"
    assert error.retry_at - datetime.now(UTC) <= base.ACCOUNT_WAIT + timedelta(seconds=5)
    assert "Antigravity chưa đăng nhập" in error.notice(error.retry_at, UTC)


def test_the_echoed_schema_in_the_envelope_is_never_searched_for_errors() -> None:
    schema = {"type": "object", "properties": {"quota": {"type": "string"}}}
    envelope = json.dumps(
        {"status": "ERROR", "response": "", "error": "boom", "json_schema": schema}
    )
    with pytest.raises(ProviderProcess):  # not a usage limit, whatever the field names say
        agy_cli.parse_print_output(envelope, "", 1)


def test_a_crash_is_retryable_and_the_message_hides_secrets_and_prompt(tmp_path: Path) -> None:
    req = request(prompt="PROMPT-RIENG-" + "y" * 100)
    with pytest.raises(ProviderProcess) as excinfo:
        Fake(tmp_path, "crash").client.complete_json(req)
    error = excinfo.value
    assert isinstance(error, RetryableJobError) and not isinstance(error, WaitingJobError)
    assert "DUMMY_DUMMY" not in str(error) and "PROMPT-RIENG" not in str(error)
    assert "3" in str(error)


@pytest.mark.parametrize(
    "text",
    [
        "AGY_ERROR: " + json.dumps({"status": "RESOURCE_EXHAUSTED", "short_error": "x"}),
        "error: 429 Too Many Requests",
        "You have exhausted your capacity on this model.",
    ],
)
def test_limit_messages(text: str) -> None:
    with pytest.raises(ProviderUsageLimit):
        agy_cli.parse_print_output(text, "", 1)


@pytest.mark.parametrize(
    "text",
    [
        "AGY_ERROR: " + json.dumps({"status": "UNAUTHENTICATED", "short_error": "x"}),
        "error: not signed in; run agy login",
        "error: authentication required",
    ],
)
def test_login_messages(text: str) -> None:
    with pytest.raises(ProviderNotLoggedIn):
        agy_cli.parse_print_output(text, "", 1)


def test_timeout_kills_the_whole_process_tree(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(agy_cli, "HARD_KILL_GRACE_S", 2.0)
    fake = Fake(tmp_path, "hang", agy_timeout_s=1.0)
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
    settings = make_settings(tmp_path, agy_cli_path=tmp_path / "khong-co.exe")
    with pytest.raises(ProviderMissing) as excinfo:
        AgyCliClient(settings).complete_json(request())
    assert isinstance(excinfo.value, JobError) and not isinstance(excinfo.value, RetryableJobError)
    assert "VIAN_AGY_CLI_PATH" in str(excinfo.value)


# ---- executable resolution -------------------------------------------------------------------


def test_a_configured_path_wins(tmp_path: Path) -> None:
    exe = tmp_path / "agy.exe"
    exe.write_bytes(b"")
    assert agy_cli.resolve_agy_executable(exe) == exe.resolve()
    with pytest.raises(ProviderMissing):
        agy_cli.resolve_agy_executable(tmp_path / "nope.exe")


def test_path_then_the_installers_default_location(tmp_path: Path) -> None:
    on_path = tmp_path / "bin" / "agy.exe"
    on_path.parent.mkdir()
    on_path.write_bytes(b"")
    found = agy_cli.resolve_agy_executable(None, which=lambda _: str(on_path))
    assert found == on_path.resolve()
    default = tmp_path / "local" / "agy" / "bin" / "agy.exe"
    default.parent.mkdir(parents=True)
    default.write_bytes(b"")
    found = agy_cli.resolve_agy_executable(
        None, local_app_data=tmp_path / "local", which=lambda _: None
    )
    assert found == default.resolve()


def test_nothing_found_says_how_to_fix_it(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("LOCALAPPDATA", raising=False)
    with pytest.raises(ProviderMissing) as excinfo:
        agy_cli.resolve_agy_executable(None, which=lambda _: None)
    assert "VIAN_AGY_CLI_PATH" in str(excinfo.value)
    assert os.environ.get("LOCALAPPDATA") is None


# ---- healthcheck ------------------------------------------------------------------------------


def test_healthcheck_checks_version_and_login_without_a_model_call(tmp_path: Path) -> None:
    result = Fake(tmp_path, "success").client.healthcheck()
    assert result.ok is True
    assert result.version == "1.5.28"
    assert "1.5.28" in result.detail and "đã đăng nhập" in result.detail
    assert "khác bản" not in result.detail


def test_healthcheck_notes_a_version_other_than_the_tested_one(tmp_path: Path) -> None:
    result = Fake(tmp_path, "newer").client.healthcheck()
    assert result.ok is True and result.version == "2.0.1"
    assert "khác bản đã thử" in result.detail and agy_cli.TESTED_VERSION_PREFIX in result.detail


def test_healthcheck_reports_a_missing_login(tmp_path: Path) -> None:
    result = Fake(tmp_path, "logged_out").client.healthcheck()
    assert result.ok is False and result.version == "1.5.28"
    assert "chưa đăng nhập" in result.detail and "agy login" in result.detail


def test_healthcheck_reports_a_missing_executable(tmp_path: Path) -> None:
    settings = make_settings(tmp_path, agy_cli_path=tmp_path / "khong-co.exe")
    result = AgyCliClient(settings).healthcheck()
    assert result.ok is False and result.version is None
    assert "agy" in result.detail and "VIAN_AGY_CLI_PATH" in result.detail


def test_healthcheck_gives_up_on_a_hanging_cli(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(agy_cli, "HEALTHCHECK_TIMEOUT_S", 1.0)
    settings = make_settings(
        tmp_path,
        agy_cli_path=Path(sys.executable),
        agy_cli_prefix_args=["-c", "import time; time.sleep(30)", "--"],
    )
    result = AgyCliClient(settings).healthcheck()
    assert result.ok is False and "quá 1 giây" in result.detail


def test_healthcheck_is_found_by_healthcheck_of(tmp_path: Path) -> None:
    assert healthcheck_of(Fake(tmp_path, "success").client).ok is True


# ---- contract ---------------------------------------------------------------------------------


def test_the_adapter_declares_what_it_can_do(tmp_path: Path) -> None:
    client = AgyCliClient(make_settings(tmp_path))
    assert isinstance(client, AiProvider)
    assert client.provider == "agy_cli"
    assert caps_of(client) == ProviderCaps(
        native_schema=True,
        supports_images=True,
        supports_system_prompt=False,  # no flag: the system prompt is merged into the prompt file
        max_prompt_bytes=None,
    )


def test_the_factory_builds_it_with_the_role(tmp_path: Path) -> None:
    settings = make_settings(tmp_path, ai_provider="agy", agy_qc_model="gemini-4-neon-high")
    planner = factory.build_provider(settings, role="planner")
    qc = factory.build_provider(settings, role="qc")
    assert type(planner) is AgyCliClient and type(qc) is AgyCliClient
    assert qc.model == "gemini-4-neon-high" and planner.model == "agy-default"


def test_the_label_and_wait_reasons_are_antigravitys() -> None:
    assert base.provider_label("agy") == "Antigravity"
    assert agy_cli.AgyUsageLimitError.wait_reason == "agy_usage_limit"
    assert agy_cli.AgyNotLoggedInError.wait_reason == "agy_login"
    assert agy_cli.WAIT_GROUP == "agy"


# ---- the model and effort per step (P6-fix) ----------------------------------------------------


def argv_of(fake: Fake, **overrides: Any) -> list[str]:
    fake.client.complete_json(request(**overrides))
    argv: list[str] = fake.seen()["argv"]
    return argv


def test_the_model_is_chosen_per_step_and_the_effort_is_passed_as_its_own_flag(
    tmp_path: Path,
) -> None:
    steps = {
        "timeline_build": "gemini-4-neon-high",
        "repair": "gemini-4-hydrogen-low@low",
        "storyboard": "gemini-4-carbon-medium@high",
    }
    fake = Fake(tmp_path, "success", agy_step_models=steps)
    argv = argv_of(fake, purpose="timeline_build", step="timeline_build")
    assert flag_value(argv, "--model") == "gemini-4-neon-high" and "--effort" not in argv
    argv = argv_of(fake, purpose="timeline_build", step="repair")
    assert flag_value(argv, "--model") == "gemini-4-hydrogen-low"
    assert flag_value(argv, "--effort") == "low"
    argv = argv_of(fake, purpose="storyboard")  # no step: the purpose names it
    assert flag_value(argv, "--model") == "gemini-4-carbon-medium"
    assert flag_value(argv, "--effort") == "high"


def test_a_repair_without_its_own_entry_uses_the_entry_of_its_purpose(tmp_path: Path) -> None:
    fake = Fake(tmp_path, "success", agy_step_models={"timeline_build": "gemini-4-neon-low"})
    argv = argv_of(fake, purpose="timeline_build", step="repair")
    assert flag_value(argv, "--model") == "gemini-4-neon-low"


def test_a_step_without_an_entry_falls_back_to_the_role_then_the_base_model(
    tmp_path: Path,
) -> None:
    steps = {"storyboard": "gemini-4-neon-low", "idea_complete": "  "}
    base = Fake(tmp_path, "success", agy_model="gemini-4-hydrogen-low", agy_step_models=steps)
    assert flag_value(argv_of(base, purpose="timeline_build"), "--model") == "gemini-4-hydrogen-low"
    # an entry that is blank counts as none
    argv = argv_of(base, purpose="idea_complete")
    assert flag_value(argv, "--model") == "gemini-4-hydrogen-low"
    qc = Fake(
        tmp_path, "success", role="qc", agy_model="a", agy_qc_model="b", agy_step_models=steps
    )
    assert flag_value(argv_of(qc, purpose="editorial_qc"), "--model") == "b"
    nothing = Fake(tmp_path, "success", agy_step_models={})
    argv = argv_of(nothing, purpose="timeline_build")
    assert "--model" not in argv and "--effort" not in argv  # the CLI's own default


def test_the_request_model_beats_the_step_table(tmp_path: Path) -> None:
    fake = Fake(tmp_path, "success", agy_step_models={"timeline_build": "gemini-4-neon-low"})
    argv = argv_of(fake, purpose="timeline_build", model="gemini-4-carbon-low@high")
    assert flag_value(argv, "--model") == "gemini-4-carbon-low"
    assert flag_value(argv, "--effort") == "high"


def test_the_default_table_is_the_one_neon_proposed_and_opus_checked(tmp_path: Path) -> None:
    assert make_settings(tmp_path).agy_step_models == {
        "concept_generate": "gemini-4-neon-low",
        "idea_complete": "gemini-4-carbon-low",
        "storyboard": "gemini-4-hydrogen-medium",
        "timeline_build": "gemini-4-hydrogen-medium",
        "repair": "gemini-4-carbon-medium",
        "repair_semantic": "gemini-4-neon-medium",
        "editorial_qc": "gemini-4-hydrogen-high",
    }
    fake = Fake(tmp_path, "success")
    for step, model in make_settings(tmp_path).agy_step_models.items():
        assert flag_value(argv_of(fake, purpose="x", step=step), "--model") == model, step
    # a step the table does not name: the CLI's own default
    assert "--model" not in argv_of(fake, purpose="suggest_3d")


def test_every_default_model_is_one_agy_lists(tmp_path: Path) -> None:
    listed = {
        "gemini-4-neon-low", "gemini-4-carbon-low", "gemini-4-carbon-medium",
        "gemini-4-neon-medium", "gemini-4-hydrogen-medium", "gemini-4-hydrogen-high",
    }  # fmt: skip
    assert set(make_settings(tmp_path).agy_step_models.values()) <= listed


def test_the_step_table_can_come_from_the_environment_as_json(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("VIAN_AGY_STEP_MODELS", '{"timeline_build": "gemini-4-neon-high@medium"}')
    settings = make_settings(tmp_path)
    assert settings.agy_step_models == {"timeline_build": "gemini-4-neon-high@medium"}


def test_every_step_the_planner_and_the_3d_suggester_send_is_a_known_step() -> None:
    from vian_studio.planning import service, suggest_3d

    purposes = {
        service.PURPOSE_CONCEPTS,
        service.PURPOSE_IDEA_COMPLETE,
        service.PURPOSE_TIMELINE,
        service.PURPOSE_STORYBOARD,
        service.PURPOSE_QC,
        suggest_3d.PURPOSE,
    }
    assert purposes <= set(base.AI_STEPS)
    assert {"repair", "repair_semantic"} <= set(base.AI_STEPS)
    assert set(make_settings(Path(".")).agy_step_models) <= set(base.AI_STEPS)


# ---- contact sheets (P6-fix) -------------------------------------------------------------------


def pictures_in(tmp_path: Path, count: int, size: tuple[int, int] = (900, 1600)) -> list[Path]:
    paths = []
    for index in range(count):
        path = tmp_path / f"khung{index}.png"
        Image.new("RGB", size, (40 + index * 9 % 200, 90, 60)).save(path)
        paths.append(path)
    return paths


def test_many_keyframes_become_numbered_grid_sheets_by_default(tmp_path: Path) -> None:
    pictures = pictures_in(tmp_path, 24)
    scenes = tuple(f"S{n}" for n in range(1, 25))
    fake = Fake(tmp_path, "success")
    result = fake.client.complete_json(request(images=tuple(pictures), image_scenes=scenes))
    seen = fake.seen()
    assert seen["files"] == [
        "keyframe_sheet_01.jpg",
        "keyframe_sheet_02.jpg",
        "prompt.txt",
        "schema.json",
    ]
    prompt = seen["prompt"]
    cwd = Path(seen["cwd"])
    assert f"lưới 1 (ảnh 1–12): {cwd / 'keyframe_sheet_01.jpg'}" in prompt
    assert f"lưới 2 (ảnh 13–24): {cwd / 'keyframe_sheet_02.jpg'}" in prompt
    assert "ảnh 1 = cảnh S1" in prompt and "ảnh 13 = cảnh S13" in prompt
    assert "ảnh 24 = cảnh S24" in prompt
    assert prompt.count("= cảnh") == 24
    assert result.usage["image_count"] == 24 and result.usage["image_sheets"] == 2
    assert "keyframe_01.jpg" not in prompt  # nothing is opened one by one


def test_a_sheet_is_a_readable_grid_with_a_number_tag_on_every_cell(tmp_path: Path) -> None:
    pictures = pictures_in(tmp_path, 5)
    out = tmp_path / "out"
    out.mkdir()
    sheets = build_contact_sheets(pictures, out, cell_px=200, per_sheet=12)
    assert [s.numbers for s in sheets] == [(1, 2, 3, 4, 5)]
    with Image.open(sheets[0].path) as sheet:
        # 4 columns, 2 rows of 200 px cells with 4 px gaps
        assert sheet.size == (4 * 200 + 5 * 4, 2 * 200 + 3 * 4)
        for position in range(5):
            row, column = divmod(position, 4)
            left, top = 4 + column * 204, 4 + row * 204
            pixels = sheet.convert("RGB").load()
            assert pixels is not None
            left += (200 - 113) // 2  # a 9:16 frame in a 200 px cell: the tag is on the picture
            tag: list[Any] = [pixels[left + x, top + y] for x in range(60) for y in range(40)]
            yellow = sum(1 for px in tag if px[0] > 220 and px[1] > 190 and px[2] < 60)
            black = sum(1 for px in tag if sum(px) < 90)
            assert yellow > 300 and black > 30, (position, yellow, black)  # a tag with digits


def test_a_sheet_holds_at_most_the_configured_number_of_cells(tmp_path: Path) -> None:
    fake = Fake(tmp_path, "success", agy_sheet_cells=2)
    fake.client.complete_json(
        request(images=tuple(pictures_in(tmp_path, 5)), image_scenes=("A", "B", "C", "D", "E"))
    )
    seen = fake.seen()
    assert [f for f in seen["files"] if f.startswith("keyframe")] == [
        "keyframe_sheet_01.jpg",
        "keyframe_sheet_02.jpg",
        "keyframe_sheet_03.jpg",
    ]
    assert "lưới 3 (ảnh 5–5)" in seen["prompt"] or "lưới 3 (ảnh 5–5):" in seen["prompt"]


def test_an_unreadable_keyframe_leaves_a_gap_in_the_numbers_of_the_sheet(tmp_path: Path) -> None:
    pictures = pictures_in(tmp_path, 3)
    broken = tmp_path / "hong.png"
    broken.write_bytes(b"not an image")
    fake = Fake(tmp_path, "success")
    fake.client.complete_json(
        request(images=(pictures[0], broken, pictures[1]), image_scenes=("S1", "S2", "S3"))
    )
    prompt = fake.seen()["prompt"]
    assert "lưới 1 (ảnh 1–3)" in prompt
    assert "ảnh 1 = cảnh S1" in prompt and "ảnh 3 = cảnh S3" in prompt
    assert "ảnh 2 =" not in prompt


def test_a_single_keyframe_and_the_switch_off_keep_the_separate_images(tmp_path: Path) -> None:
    one = Fake(tmp_path, "success")
    one.client.complete_json(request(images=tuple(pictures_in(tmp_path, 1)), image_scenes=("S1",)))
    assert "keyframe_01.jpg" in one.seen()["files"]
    off = Fake(tmp_path, "success", agy_contact_sheet=False)
    off.client.complete_json(
        request(images=tuple(pictures_in(tmp_path, 3)), image_scenes=("S1", "S2", "S3"))
    )
    assert [f for f in off.seen()["files"] if f.startswith("keyframe")] == [
        "keyframe_01.jpg",
        "keyframe_02.jpg",
        "keyframe_03.jpg",
    ]


# ---- the timeout per step and the sheets of the video check (P6-fix) --------------------------


def print_timeout(argv: list[str]) -> str:
    return flag_value(argv, "--print-timeout")


def test_the_print_timeout_is_chosen_per_step_with_the_global_one_as_ceiling(
    tmp_path: Path,
) -> None:
    fake = Fake(tmp_path, "success")
    expected = {
        "concept_generate": "180s",
        "idea_complete": "180s",
        "repair": "180s",
        "repair_semantic": "180s",
        "storyboard": "360s",
        "timeline_build": "360s",
        "editorial_qc": "300s",
    }
    for step, seconds in expected.items():
        assert print_timeout(argv_of(fake, purpose="x", step=step)) == seconds, step
    # a step with no entry, and the purpose when the step has none
    assert print_timeout(argv_of(fake, purpose="something_new")) == "600s"
    assert print_timeout(argv_of(fake, purpose="storyboard", step="repair")) == "180s"
    assert print_timeout(argv_of(fake, purpose="timeline_build", step="other")) == "360s"
    low = Fake(tmp_path, "success", agy_timeout_s=120.0)
    assert print_timeout(argv_of(low, purpose="x", step="timeline_build")) == "120s"
    assert print_timeout(argv_of(low, purpose="x", step="nothing")) == "120s"


def test_the_hard_kill_waits_for_the_step_timeout_not_the_global_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[float] = []
    real = cli_common.run_cli

    def spy(argv: Any, stdin: Any, cwd: Any, env: Any, timeout: float) -> Any:
        seen.append(timeout)
        return real(argv, stdin, cwd, env, timeout)

    monkeypatch.setattr(agy_cli, "run_cli", spy)
    Fake(tmp_path, "success").client.complete_json(request(purpose="x", step="concept_generate"))
    assert seen == [180.0 + agy_cli.HARD_KILL_GRACE_S]


def test_the_video_check_uses_at_most_two_sheets_of_bigger_cells(tmp_path: Path) -> None:
    fake = Fake(tmp_path, "success")
    scenes = tuple(f"f{n}" for n in range(1, 17))
    fake.client.complete_json(
        request(
            purpose="editorial_qc",
            images=tuple(pictures_in(tmp_path, 16, size=(1280, 720))),
            image_scenes=scenes,
        )
    )
    seen = fake.seen()
    assert [f for f in seen["files"] if f.startswith("keyframe")] == [
        "keyframe_sheet_01.jpg",
        "keyframe_sheet_02.jpg",
    ]
    assert "lưới 1 (ảnh 1–8)" in seen["prompt"] and "lưới 2 (ảnh 9–16)" in seen["prompt"]
    out = tmp_path / "qc-sheet"
    out.mkdir()
    sheets = build_contact_sheets(pictures_in(tmp_path, 8), out, cell_px=480, per_sheet=8)
    with Image.open(sheets[0].path) as sheet:
        assert sheet.size == (4 * 480 + 5 * 4, 2 * 480 + 3 * 4)  # 4 x 2 cells of 480 px
