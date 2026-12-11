"""`ClaudeCliClient` against a fake `claude` executable (tests/fakes/fake_claude_cli.py)."""

import json
import os
import re
import sys
import time
from pathlib import Path
from typing import Any

import psutil
import pytest
from PIL import Image
from tests.helpers.scenes import make_settings

from vian_studio.config import Settings
from vian_studio.jobs.schemas import JobError, RetryableJobError, WaitingJobError
from vian_studio.planning.claude_client import (
    ClaudeCliClient,
    ClaudeCliMissingError,
    ClaudeNotLoggedInError,
    ClaudeOutputError,
    ClaudeProcessError,
    ClaudeRequest,
    ClaudeTimeoutError,
    ClaudeUsageLimitError,
    build_cli_env,
    parse_cli_envelope,
    resolve_cli_executable,
)

FAKE_CLI = Path(__file__).resolve().parents[2] / "fakes" / "fake_claude_cli.py"
FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "claude"
SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {"ok": {"type": "boolean"}},
    "required": ["ok"],
    "additionalProperties": False,
}


def fixture(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


def request(**overrides: Any) -> ClaudeRequest:
    values: dict[str, Any] = {
        "purpose": "test",
        "prompt_version": "test-v1",
        "system": "Bạn là trợ lý. Chỉ trả JSON.",
        "prompt": "Trả lời ok=true. Mâm cơm Việt — dữ liệu dài " + "x" * 40_000,
        "schema": SCHEMA,
    }
    values.update(overrides)
    return ClaudeRequest(**values)


class Fake:
    def __init__(self, tmp_path: Path, mode: str, **settings: Any) -> None:
        self.dump = tmp_path / f"dump-{mode}.json"
        self.settings: Settings = make_settings(
            tmp_path,
            claude_cli_path=Path(sys.executable),
            claude_cli_prefix_args=[str(FAKE_CLI), mode, str(self.dump)],
            **settings,
        )
        self.client = ClaudeCliClient(self.settings)

    def seen(self) -> dict[str, Any]:
        data: dict[str, Any] = json.loads(self.dump.read_text(encoding="utf-8"))
        return data


def flag_value(argv: list[str], flag: str) -> str:
    return argv[argv.index(flag) + 1]


# ---- argv / stdin -----------------------------------------------------------------------------


def test_success_builds_safe_argv_and_sends_prompt_on_stdin(tmp_path: Path) -> None:
    fake = Fake(tmp_path, "success", claude_max_turns=4)
    req = request()
    result = fake.client.complete_json(req)
    seen = fake.seen()
    argv: list[str] = seen["argv"]

    assert argv[0] == "--print"
    assert flag_value(argv, "--output-format") == "json"
    assert json.loads(flag_value(argv, "--json-schema")) == SCHEMA
    assert flag_value(argv, "--system-prompt") == req.system
    assert flag_value(argv, "--max-turns") == "4"
    assert flag_value(argv, "--permission-mode") == "dontAsk"
    assert flag_value(argv, "--tools") == ""
    for flag in (
        "--no-session-persistence",
        "--safe-mode",
        "--restricted",
        "--strict-mcp-config",
        "--disable-slash-commands",
    ):
        assert flag in argv
    for forbidden in ("--bare", "--dangerously-skip-permissions", "--model", "--add-dir"):
        assert forbidden not in argv
    # The (long, Vietnamese) prompt goes through stdin, never the command line.
    assert seen["stdin"] == req.prompt
    assert all(req.prompt not in arg for arg in argv)
    # Runs in a private temp dir that is removed afterwards.
    assert Path(seen["cwd"]).resolve() != Path.cwd().resolve()
    assert not Path(seen["cwd"]).exists()

    assert result.data == {"ok": True, "echo": req.prompt[-20:]}
    assert result.provider == "claude_cli"
    assert result.model == "claude-sonnet-5-5"  # the model that produced the answer
    assert result.usage["input_tokens"] == 2
    assert result.usage["output_tokens"] == 52
    assert result.usage["cache_read_input_tokens"] == 967
    assert result.cost_usd == pytest.approx(0.0083627)
    assert result.num_turns == 2
    assert result.latency_ms >= 0


def test_model_comes_from_settings(tmp_path: Path) -> None:
    fake = Fake(tmp_path, "success", claude_model="sonnet")
    fake.client.complete_json(request())
    assert flag_value(fake.seen()["argv"], "--model") == "sonnet"
    fake.client.complete_json(request(model="opus"))
    assert flag_value(fake.seen()["argv"], "--model") == "opus"


def test_images_are_resized_copies_readable_only_through_read_tool(tmp_path: Path) -> None:
    originals = []
    for index in range(2):
        path = tmp_path / "data" / "scenes" / f"s{index}" / "keyframe_01.webp"
        path.parent.mkdir(parents=True, exist_ok=True)
        Image.new("RGB", (2000, 1000), (200, 120, 40)).save(path, "WEBP")
        originals.append(path)
    broken = tmp_path / "data" / "broken.webp"
    broken.write_bytes(b"not an image")

    fake = Fake(tmp_path, "success", claude_image_max_px=512)
    fake.client.complete_json(request(images=(*originals, broken)))
    seen = fake.seen()
    argv = seen["argv"]
    workdir = Path(seen["cwd"])

    assert flag_value(argv, "--tools") == "Read"
    assert flag_value(argv, "--allowedTools") == "Read(./**)"  # cwd == workdir
    assert flag_value(argv, "--max-turns") == str(fake.settings.claude_max_turns + 2)
    assert Path(flag_value(argv, "--add-dir")) == workdir
    sizes = seen["images"]
    assert len(sizes) == 2  # the unreadable file is skipped, not sent
    for copy, size in sizes.items():
        assert Path(copy).parent == workdir
        assert max(size) <= 512
        assert copy in seen["stdin"]
    for original in originals:
        assert str(original) not in seen["stdin"]


def _keyframes(tmp_path: Path, count: int) -> list[Path]:
    paths = []
    for index in range(count):
        path = tmp_path / "data" / "scenes" / f"k{index}" / "keyframe_01.webp"
        path.parent.mkdir(parents=True, exist_ok=True)
        Image.new("RGB", (640, 360), (90, 160, 60)).save(path, "WEBP")
        paths.append(path)
    return paths


def test_each_keyframe_is_listed_with_its_scene_and_counted_in_usage(tmp_path: Path) -> None:
    originals = _keyframes(tmp_path, 3)
    scenes = ("scene-a", "scene-b", "scene-c")
    fake = Fake(tmp_path, "success")
    result = fake.client.complete_json(request(images=tuple(originals), image_scenes=scenes))
    stdin: str = fake.seen()["stdin"]

    listed = re.findall(r"^ảnh (\d+) = cảnh (\S+): (\S+)$", stdin, re.M)
    expected = [(1, "scene-a"), (2, "scene-b"), (3, "scene-c")]
    assert [(int(n), scene) for n, scene, _ in listed] == expected
    for number, _, path in listed:
        assert Path(path).name == f"keyframe_{int(number):02d}.jpg"
    assert result.usage["image_count"] == 3


def test_a_broken_keyframe_keeps_the_scene_of_each_other_image(tmp_path: Path) -> None:
    good = _keyframes(tmp_path, 2)
    broken = tmp_path / "data" / "broken.webp"
    broken.write_bytes(b"not an image")
    fake = Fake(tmp_path, "success")
    result = fake.client.complete_json(
        request(images=(good[0], broken, good[1]), image_scenes=("scene-a", "scene-b", "scene-c"))
    )
    stdin: str = fake.seen()["stdin"]

    listed = re.findall(r"^ảnh (\d+) = cảnh (\S+): (\S+)$", stdin, re.M)
    assert [(int(n), scene) for n, scene, _ in listed] == [(1, "scene-a"), (3, "scene-c")]
    assert result.usage["image_count"] == 2


def test_a_call_without_images_records_zero_images(tmp_path: Path) -> None:
    fake = Fake(tmp_path, "success")
    result = fake.client.complete_json(request())
    assert result.usage["image_count"] == 0
    assert "Ảnh keyframe" not in fake.seen()["stdin"]


def test_structured_output_falls_back_to_json_in_result_text(tmp_path: Path) -> None:
    fake = Fake(tmp_path, "text_json")
    assert fake.client.complete_json(request()).data == {"ok": True}


# ---- environment ------------------------------------------------------------------------------


def test_subprocess_env_never_carries_api_keys_or_parent_session(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-DUMMY-should-not-leak")
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "https://example.invalid")
    monkeypatch.setenv("ANTHROPIC_AUTH_TOKEN", "should-not-leak")
    monkeypatch.setenv("CLAUDECODE", "1")
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "parent-session")
    monkeypatch.setenv("VIAN_SESSION_SECRET", "vian-secret")
    fake = Fake(tmp_path, "success")
    fake.client.complete_json(request())
    env = {key.upper(): value for key, value in fake.seen()["env"].items()}
    for leaked in (
        "ANTHROPIC_API_KEY",
        "ANTHROPIC_BASE_URL",
        "ANTHROPIC_AUTH_TOKEN",
        "CLAUDECODE",
        "CLAUDE_CODE_SESSION_ID",
        "VIAN_SESSION_SECRET",
    ):
        assert leaked not in env
    assert "should-not-leak" not in json.dumps(env)
    assert env["PATH"]


def test_build_cli_env_keeps_only_login_and_system_variables() -> None:
    parent = {
        "Path": r"C:\Windows",
        "SystemRoot": r"C:\Windows",
        "USERPROFILE": r"C:\Users\me",
        "APPDATA": r"C:\Users\me\AppData\Roaming",
        "LOCALAPPDATA": r"C:\Users\me\AppData\Local",
        "CLAUDE_CONFIG_DIR": r"C:\cfg",
        "CLAUDE_CODE_OAUTH_TOKEN": "subscription-token",
        "ANTHROPIC_API_KEY": "sk-ant-x",
        "anthropic_api_key": "sk-ant-y",
        "OPENAI_API_KEY": "sk-z",
        "CLAUDE_CODE_ENTRYPOINT": "sdk",
    }
    env = build_cli_env(parent)
    assert env == {
        "Path": r"C:\Windows",
        "SystemRoot": r"C:\Windows",
        "USERPROFILE": r"C:\Users\me",
        "APPDATA": r"C:\Users\me\AppData\Roaming",
        "LOCALAPPDATA": r"C:\Users\me\AppData\Local",
        "CLAUDE_CONFIG_DIR": r"C:\cfg",
        "CLAUDE_CODE_OAUTH_TOKEN": "subscription-token",
    }


# ---- envelope parsing and error mapping ------------------------------------------------------


def test_parse_success_envelope_fixture() -> None:
    result = parse_cli_envelope(fixture("cli_success_envelope.json"), "", 0, latency_ms=5)
    assert result.data == {"ok": True}
    assert result.text == '{"ok":true}'
    assert result.model == "claude-sonnet-5-5"
    assert result.latency_ms == 5


def test_not_logged_in_is_a_retryable_wait_with_fix_hint(tmp_path: Path) -> None:
    # The owner logs out and in to switch Claude accounts: the job waits for the new login
    # instead of failing (the runner re-queues it without using an attempt).
    with pytest.raises(ClaudeNotLoggedInError) as excinfo:
        Fake(tmp_path, "not_logged_in").client.complete_json(request())
    assert isinstance(excinfo.value, RetryableJobError)
    assert isinstance(excinfo.value, WaitingJobError)
    assert not isinstance(excinfo.value, JobError)
    assert "claude" in str(excinfo.value) and "/login" in str(excinfo.value)


def test_usage_limit_is_retryable(tmp_path: Path) -> None:
    with pytest.raises(ClaudeUsageLimitError) as excinfo:
        Fake(tmp_path, "usage_limit").client.complete_json(request())
    assert isinstance(excinfo.value, RetryableJobError)
    assert "usage limit" in str(excinfo.value).lower()


@pytest.mark.parametrize(
    "text",
    [
        "You've hit your limit · resets 3pm (Asia/Saigon)",
        "5-hour limit reached ∙ resets 9pm",
        "API Error: 529 Overloaded",
        "API Error: 429 rate_limit_error",
    ],
)
def test_limit_and_overload_messages_are_retryable(text: str) -> None:
    envelope = json.loads(fixture("cli_not_logged_in_envelope.json"))
    envelope["result"] = text
    with pytest.raises(ClaudeUsageLimitError):
        parse_cli_envelope(json.dumps(envelope), "", 1, latency_ms=1)


@pytest.mark.parametrize(
    "text",
    [
        "Error: Claude AI usage limit reached|1761710400",
        "API Error: Repeated 529 Overloaded errors",
        "Request rejected (429) · rate limited",
        "Error: You've hit your limit · resets 3pm",
    ],
)
def test_prefixed_limit_messages_in_an_error_envelope_are_retryable(text: str) -> None:
    envelope = json.loads(fixture("cli_not_logged_in_envelope.json"))
    envelope["result"] = text
    with pytest.raises(ClaudeUsageLimitError):
        parse_cli_envelope(json.dumps(envelope), "", 1, latency_ms=1)


@pytest.mark.parametrize("status", [429, 529, "429"])
def test_api_error_status_429_or_529_in_an_error_envelope_is_retryable(status: object) -> None:
    envelope = json.loads(fixture("cli_not_logged_in_envelope.json"))
    envelope.update(result="Something went wrong", api_error_status=status)
    with pytest.raises(ClaudeUsageLimitError):
        parse_cli_envelope(json.dumps(envelope), "", 1, latency_ms=1)


def test_other_api_error_status_is_still_a_process_error() -> None:
    envelope = json.loads(fixture("cli_not_logged_in_envelope.json"))
    envelope.update(result="Something went wrong", api_error_status=500)
    with pytest.raises(ClaudeProcessError):
        parse_cli_envelope(json.dumps(envelope), "", 1, latency_ms=1)


@pytest.mark.parametrize(
    "stderr",
    [
        "Error: Claude AI usage limit reached|1761710400",
        "API Error: Repeated 529 Overloaded errors",
        "Request rejected (429)",
    ],
)
def test_prefixed_limit_messages_on_stderr_are_retryable(stderr: str) -> None:
    with pytest.raises(ClaudeUsageLimitError):
        parse_cli_envelope("", stderr, 1, latency_ms=1)


def test_prefixed_limit_text_in_a_successful_envelope_stays_strict() -> None:
    envelope = json.loads(fixture("cli_success_envelope.json"))
    envelope.pop("structured_output")
    prose = "Note: Claude AI usage limit reached is the message the CLI shows"
    envelope.update(is_error=False, result=prose)
    result = parse_cli_envelope(json.dumps(envelope), "", 0, latency_ms=1)
    assert result.data is None


def test_limit_text_in_a_successful_envelope_without_json_is_retryable() -> None:
    envelope = json.loads(fixture("cli_success_envelope.json"))
    envelope.pop("structured_output")
    envelope.update(is_error=False, result="Claude AI usage limit reached|1761710400")
    with pytest.raises(ClaudeUsageLimitError):
        parse_cli_envelope(json.dumps(envelope), "", 0, latency_ms=1)


def test_limit_text_on_unparseable_stdout_is_retryable() -> None:
    with pytest.raises(ClaudeUsageLimitError):
        parse_cli_envelope("Claude AI usage limit reached|1761710400", "", 1, latency_ms=1)


def test_envelope_must_be_a_result() -> None:
    envelope = json.loads(fixture("cli_success_envelope.json"))
    envelope["type"] = "system"
    with pytest.raises(ClaudeProcessError, match="result"):
        parse_cli_envelope(json.dumps(envelope), "", 0, latency_ms=1)


def test_max_turns_is_a_terminal_output_error() -> None:
    envelope = json.loads(fixture("cli_success_envelope.json"))
    envelope.update(is_error=True, subtype="error_max_turns", result="")
    with pytest.raises(ClaudeOutputError) as excinfo:
        parse_cli_envelope(json.dumps(envelope), "", 1, latency_ms=1)
    assert not isinstance(excinfo.value, RetryableJobError)


def test_crash_is_retryable_and_stderr_is_sanitized(tmp_path: Path) -> None:
    with pytest.raises(ClaudeProcessError) as excinfo:
        Fake(tmp_path, "crash").client.complete_json(request())
    assert isinstance(excinfo.value, RetryableJobError)
    message = str(excinfo.value)
    assert "exit code 3" in message
    assert "DUMMY_DUMMY" not in message


def test_non_json_stdout_is_a_retryable_process_error(tmp_path: Path) -> None:
    with pytest.raises(ClaudeProcessError, match="envelope"):
        Fake(tmp_path, "garbage").client.complete_json(request())


def test_timeout_kills_the_whole_process_tree(tmp_path: Path) -> None:
    fake = Fake(tmp_path, "hang", claude_timeout_s=3.0)
    started = time.monotonic()
    with pytest.raises(ClaudeTimeoutError) as excinfo:
        fake.client.complete_json(request())
    assert time.monotonic() - started < 30
    assert isinstance(excinfo.value, RetryableJobError)
    child_file = fake.dump.with_suffix(".child")
    assert child_file.exists()
    child = int(child_file.read_text(encoding="utf-8"))
    deadline = time.monotonic() + 10
    while psutil.pid_exists(child) and time.monotonic() < deadline:
        try:
            if psutil.Process(child).status() == psutil.STATUS_ZOMBIE:
                break
        except psutil.NoSuchProcess:
            break
        time.sleep(0.1)
    alive = psutil.pid_exists(child) and psutil.Process(child).status() != psutil.STATUS_ZOMBIE
    assert not alive


# ---- executable resolution -------------------------------------------------------------------


def test_missing_cli_is_terminal_with_hint(tmp_path: Path) -> None:
    settings = make_settings(tmp_path, claude_cli_path=tmp_path / "missing" / "claude.exe")
    with pytest.raises(ClaudeCliMissingError) as excinfo:
        ClaudeCliClient(settings).complete_json(request())
    assert isinstance(excinfo.value, JobError)
    assert not isinstance(excinfo.value, RetryableJobError)
    assert "VIAN_CLAUDE_CLI_PATH" in str(excinfo.value)


def test_blank_cli_path_setting_means_lookup_on_path(tmp_path: Path) -> None:
    assert make_settings(tmp_path, claude_cli_path="").claude_cli_path is None
    assert make_settings(tmp_path, claude_cli_path="  ").claude_cli_path is None


def test_missing_cli_on_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("shutil.which", lambda _name: None)
    with pytest.raises(ClaudeCliMissingError):
        resolve_cli_executable(None)


def test_npm_cmd_shim_resolves_to_the_native_executable(tmp_path: Path) -> None:
    shim = tmp_path / "npm" / "claude.CMD"
    native = tmp_path / "npm" / "node_modules" / "@anthropic-ai" / "claude-code" / "bin"
    native.mkdir(parents=True)
    (native / "claude.exe").write_bytes(b"MZ")
    shim.write_text("@ECHO off\n", encoding="utf-8")
    assert resolve_cli_executable(shim) == (native / "claude.exe").resolve()


def test_batch_shim_without_native_executable_is_refused(tmp_path: Path) -> None:
    shim = tmp_path / "claude.cmd"
    shim.write_text("@ECHO off\n", encoding="utf-8")
    with pytest.raises(ClaudeCliMissingError, match="batch"):
        resolve_cli_executable(shim)


# ---- real CLI (opt-in) -----------------------------------------------------------------------


@pytest.mark.skipif(
    os.environ.get("VIAN_RUN_CLAUDE_CLI_SMOKE") != "1",
    reason="calls the real logged-in `claude` CLI; set VIAN_RUN_CLAUDE_CLI_SMOKE=1",
)
def test_real_claude_cli_smoke(tmp_path: Path) -> None:
    settings = make_settings(tmp_path, claude_timeout_s=180.0)
    result = ClaudeCliClient(settings).complete_json(
        ClaudeRequest(
            purpose="smoke",
            prompt_version="smoke-v1",
            system="Return only the JSON requested.",
            prompt="Reply with ok=true.",
            schema=SCHEMA,
        )
    )
    assert result.data == {"ok": True}
    assert result.model


@pytest.mark.parametrize(
    "prose",
    [
        "Món số 429 trong thực đơn rất được yêu thích, bếp đang overloaded vào giờ cao điểm.",
        "Giá 529k cho mâm cơm, xin lỗi vì chưa đạt rate limit của bạn.",
        "Here is my analysis: the scene shows plate 429 and the kitchen is overloaded.",
    ],
)
def test_prose_mentioning_429_or_overloaded_is_not_a_usage_limit(prose: str) -> None:
    envelope = json.loads(fixture("cli_success_envelope.json"))
    envelope.pop("structured_output")
    envelope.update(is_error=False, result=prose)
    result = parse_cli_envelope(json.dumps(envelope), "", 0, latency_ms=1)
    assert result.data is None and result.text == prose  # an invalid answer, not a limit


def test_prose_with_429_in_an_error_envelope_is_a_process_error_not_a_limit() -> None:
    envelope = json.loads(fixture("cli_success_envelope.json"))
    envelope.update(is_error=True, result="Scene 429 failed because the plate was overloaded")
    with pytest.raises(ClaudeProcessError):
        parse_cli_envelope(json.dumps(envelope), "", 1, latency_ms=1)


@pytest.mark.parametrize(
    "stderr",
    [
        'API Error: 429 {"type":"error","error":{"type":"rate_limit_error"}}',
        'Retrying...\nAPI Error: 529 {"type":"error","error":{"type":"overloaded_error"}}',
        "Claude AI usage limit reached|1761710400",
        "weekly limit reached ∙ resets Mon",
    ],
)
def test_real_cli_limit_shapes_on_stderr_are_retryable(stderr: str) -> None:
    with pytest.raises(ClaudeUsageLimitError):
        parse_cli_envelope("", stderr, 1, latency_ms=1)


@pytest.mark.parametrize(
    "text",
    [
        "Error: line 429 is invalid",
        "the server is overloaded today",
        "HTTP 4290 returned by the proxy",
        "Error: tool usage limit reached for this plugin",
        "Scene 529 failed because the plate was overloaded",
    ],
)
def test_ordinary_error_prose_is_not_a_usage_limit(text: str) -> None:
    envelope = json.loads(fixture("cli_not_logged_in_envelope.json"))
    envelope["result"] = text
    with pytest.raises(ClaudeProcessError) as in_envelope:
        parse_cli_envelope(json.dumps(envelope), "", 1, latency_ms=1)
    assert not isinstance(in_envelope.value, ClaudeUsageLimitError)
    with pytest.raises(ClaudeProcessError) as on_stderr:
        parse_cli_envelope("", text, 1, latency_ms=1)
    assert not isinstance(on_stderr.value, ClaudeUsageLimitError)


@pytest.mark.parametrize(
    "text",
    [
        "Claude usage limit reached. Your limit will reset at 3pm",
        "Error: Claude usage limit reached",
        "claude: Claude AI usage limit reached|1761710400",
        "[ERROR] You've hit your limit",
        "> You've hit your limit · resets 3pm",
        "Error: Request failed - You've hit your limit",
        "Something went wrong. Claude AI usage limit reached|1761710400",
        "[ERROR] 5-hour limit reached ∙ resets 9pm",
        "Claude AI usage limit reached|1761710400",
        "You have hit your weekly limit",
        "weekly limit reached ∙ resets Mon",
        "Retrying...\nAPI Error: 529 overloaded_error",
        "API Error: 429 rate_limit_error",
    ],
)
def test_real_limit_shapes_are_retryable_in_envelope_and_stderr(text: str) -> None:
    envelope = json.loads(fixture("cli_not_logged_in_envelope.json"))
    envelope["result"] = text
    with pytest.raises(ClaudeUsageLimitError):
        parse_cli_envelope(json.dumps(envelope), "", 1, latency_ms=1)
    with pytest.raises(ClaudeUsageLimitError):
        parse_cli_envelope("", text, 1, latency_ms=1)


# ---- reset times are read in this PC's zone; a success wakes the jobs waiting for Claude -----


def test_zone_less_reset_times_are_read_in_this_pcs_zone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The CLI prints "resets 3pm" in the zone of the PC it runs on, not the restaurant's
    # schedule zone (`schedule_timezone`).
    from zoneinfo import ZoneInfo

    # The adapter lives in vian_studio.ai.claude_cli (it was planning.claude_client).
    from vian_studio.ai import claude_cli

    new_york = ZoneInfo("America/New_York")
    monkeypatch.setattr(claude_cli, "_machine_zone", lambda: new_york)
    seen: dict[str, Any] = {}
    real = claude_cli.parse_cli_envelope

    def spy(*args: Any, **kwargs: Any) -> Any:
        seen.update(kwargs)
        return real(*args, **kwargs)

    monkeypatch.setattr(claude_cli, "parse_cli_envelope", spy)
    fake = Fake(tmp_path, "success")
    assert fake.settings.schedule_timezone == "Asia/Ho_Chi_Minh"
    fake.client.complete_json(request())
    assert seen["local_tz"] is new_york


def test_a_successful_call_signals_that_claude_answers_again(tmp_path: Path) -> None:
    from vian_studio.jobs.schemas import availability_snapshot, became_available

    before = availability_snapshot()
    Fake(tmp_path, "success").client.complete_json(request())
    assert "claude" in became_available(before)


def test_a_failed_call_does_not_signal(tmp_path: Path) -> None:
    from vian_studio.jobs.schemas import availability_snapshot, became_available

    before = availability_snapshot()
    with pytest.raises(ClaudeUsageLimitError):
        Fake(tmp_path, "usage_limit").client.complete_json(request())
    assert "claude" not in became_available(before)
