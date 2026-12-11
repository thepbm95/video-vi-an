"""The agy (Antigravity) CLI adapter (`agy -p`) of the provider-neutral AI layer. EXPERIMENTAL.

`AgyCliClient` runs the logged-in agy CLI headless on the owner's Google login. What it relies on
was measured in B0.3 (dieu-phoi/giai-doan-b/cli-thu/NANG-LUC-CLI.md, agy 1.5.28) and re-measured
for this adapter (cli-thu/agy-9-*, agy-10-*, smoke-agy.txt). Per call:

- argv is a list (no shell): `[--model M] --mode plan --output-format json --json-schema
  <tmp>/schema.json --add-dir <tmp> --print-timeout <N>s -p "Đọc file <tmp>/prompt.txt ..."`.
  agy does NOT read stdin and has NO system-prompt flag, so the system prompt, the request and the
  image list are written to `prompt.txt` and `-p` only names that file. `--mode plan` keeps it from
  editing files or running commands; `--dangerously-skip-permissions` is never passed;
- the working directory is a fresh EMPTY temp dir (deleted after), so agy reads no AGENTS.md or
  CLAUDE.md of the project. It holds the prompt, the schema and resized JPEG copies of the keyframes
  (agy opens them by path: `--add-dir`);
- the environment is an allowlist: no GEMINI_API_KEY / GOOGLE_API_KEY (the call must use the Google
  login of the profile);
- `--print-timeout` is the step's entry of `agy_step_timeouts_s`, else `agy_timeout_s` (also the
  ceiling of every step): agy then stops itself and says so ("print_timeout", exit 3);
  `HARD_KILL_GRACE_S` later the whole process tree is killed;
- the answer is the envelope `{"status": "SUCCESS", "structured_output": {...}, "response": "...",
  "usage": {...}}`; around an error agy prints extra lines (`error: ...`, `AGY_ERROR: {...}`) before
  the envelope, so the envelope is the last JSON line. `data` is untrusted: the planner validates
  it.

Error mapping (the neutral errors of `vian_studio.ai.base`): the `AGY_ERROR` status first
(RESOURCE_EXHAUSTED -> usage limit, UNAUTHENTICATED -> not logged in, DEADLINE_EXCEEDED -> timeout),
then the CLI's text ("invalid model selection" -> terminal model error). A usage limit waits until
the stated reset, never longer than `LIMIT_POLL_WAIT`. Only the print timeout and the invalid model
were seen for real; the limit and login wording are the usual Gemini ones, NOT yet seen.

`healthcheck()` runs `agy --version` and `agy login --status` (no model call) and notes a version
other than `TESTED_VERSION_PREFIX`.
"""

import json
import os
import re
import shutil
import tempfile
from collections.abc import Callable, Mapping
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal, NoReturn

from vian_studio.ai.base import (
    AiRequest,
    AiResult,
    HealthResult,
    ProviderCaps,
    ProviderMissing,
    ProviderNotLoggedIn,
    ProviderProcess,
    ProviderTerminal,
    ProviderTimeout,
    ProviderUsageLimit,
    provider_label,
    wait_reason_for,
)
from vian_studio.ai.claude_cli import image_listing
from vian_studio.ai.cli_common import (
    CliTimeoutError,
    ContactSheet,
    build_contact_sheets,
    build_env,
    contact_sheet_listing,
    limit_retry_at,
    parse_duration,
    parse_json_text,
    prepare_images,
    quick_run,
    run_cli,
    tail_of,
)
from vian_studio.config import Settings
from vian_studio.jobs.schemas import signal_available

Role = Literal["planner", "qc"]

PROVIDER_NAME = "agy"  # the `Settings.ai_provider` value of this adapter
PROVIDER_CLI = "agy_cli"
WAIT_GROUP = PROVIDER_NAME  # `wait_reason` prefix of every agy wait
TESTED_VERSION_PREFIX = "1.5."  # the agy line B0.3 measured
HEALTHCHECK_TIMEOUT_S = 15.0
HARD_KILL_GRACE_S = 30.0  # after --print-timeout agy needs a moment to say so
_LABEL = provider_label(PROVIDER_NAME)  # "Antigravity"
_FALLBACK_MODEL = "agy-default"


# ---------------------------------------------------------------------- errors


class AgyUsageLimitError(ProviderUsageLimit):
    """The Google plan's quota (Gemini weekly / five-hour limit) is used up; waits for the reset."""

    wait_reason = wait_reason_for(PROVIDER_NAME, "usage_limit")
    provider_label = _LABEL

    @staticmethod
    def _default_retry_at(message: str) -> datetime:
        return usage_limit_retry_at(message, now=datetime.now(UTC))


class AgyNotLoggedInError(ProviderNotLoggedIn):
    """agy has no valid Google login. The owner switches accounts by logging out and in, so this
    is a short wait (`ACCOUNT_WAIT`), not a failure."""

    wait_reason = wait_reason_for(PROVIDER_NAME, "login")
    provider_label = _LABEL


class AgyTimeoutError(ProviderTimeout):
    """agy did not finish within `agy_timeout_s` (its own print timeout, or killed)."""


class AgyProcessError(ProviderProcess):
    """agy crashed, gave no answer or reported an error."""


class AgyCliMissingError(ProviderMissing):
    """The `agy` executable could not be found or is not usable."""


class AgyModelError(ProviderTerminal):
    """agy does not know the configured model; retrying will not fix it."""


# ---------------------------------------------------------------------- executable


def resolve_agy_executable(
    configured: Path | None,
    *,
    local_app_data: Path | None = None,
    which: Callable[[str], str | None] = shutil.which,
) -> Path:
    """The `agy` to run: the configured path; else `agy` on PATH; else the installer's default
    `%LOCALAPPDATA%\\agy\\bin\\agy.exe`."""
    if configured is not None:
        if not configured.is_file():
            raise AgyCliMissingError(
                f"Không tìm thấy agy ở {configured.name!r}; sửa VIAN_AGY_CLI_PATH."
            )
        return configured.resolve()
    on_path = which("agy")
    if on_path and Path(on_path).is_file():
        return Path(on_path).resolve()
    base = local_app_data
    if base is None and os.environ.get("LOCALAPPDATA"):
        base = Path(os.environ["LOCALAPPDATA"])
    if base is not None:
        default = base / "agy" / "bin" / "agy.exe"
        if default.is_file():
            return default.resolve()
    raise AgyCliMissingError(
        "Không tìm thấy agy (Antigravity) trên máy này. Cài agy, đăng nhập một lần, "
        "hoặc đặt đường dẫn vào VIAN_AGY_CLI_PATH."
    )


# ---------------------------------------------------------------------- reading the output

_NOT_LOGGED_IN = re.compile(
    r"not (?:signed|logged) in|sign[- ]?in required|log ?in required|please (?:sign|log) ?in"
    r"|agy login|unauthenticated|authentication (?:failed|required|error)"
    r"|invalid authentication credentials|invalid_grant|token (?:has )?expired|\b401\b",
    re.I,
)
_LIMITED = re.compile(
    r"resource_exhausted|exhausted your capacity|quota|rate[ _]limit|too many requests|\b429\b"
    r"|usage limit|limit (?:reached|exceeded)|overloaded|model is overloaded",
    re.I,
)
_MODEL_REFUSED = re.compile(r"invalid model selection|not recognized as a known model", re.I)
_RESET_IN = re.compile(r"(?:reset|retry|try again)\w*\s+(?:after|in)\s+([^.\n]+)", re.I)
_AGY_ERROR = re.compile(r"^AGY_ERROR:\s*(\{.*\})\s*$", re.M)
_REASON_STATUS = {
    "RESOURCE_EXHAUSTED": "limit",
    "UNAUTHENTICATED": "login",
    "DEADLINE_EXCEEDED": "timeout",
}


def usage_limit_retry_at(text: str, *, now: datetime | None = None) -> datetime:
    """When to try again after a quota error: the reset the text states ("reset after 3h12m45s")
    plus a margin, never later than `LIMIT_POLL_WAIT` (see `cli_common.limit_retry_at`)."""
    now = now or datetime.now(UTC)
    match = _RESET_IN.search(text)
    span = parse_duration(match.group(1)) if match else None
    return limit_retry_at(now + span if span is not None else None, now=now)


def _json_lines(stdout: str) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    for line in stdout.splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            value = json.loads(line)
        except ValueError:
            continue
        if isinstance(value, dict):
            found.append(value)
    return found


def _log_text(stdout: str) -> str:
    """The lines of `stdout` that are not JSON (agy's log, `error: ...` and `AGY_ERROR: ...`
    lines): the envelope echoes the request's schema, which must not be searched for errors."""
    return "\n".join(line for line in stdout.splitlines() if not line.lstrip().startswith("{"))


def _envelope(stdout: str) -> dict[str, Any] | None:
    """The result envelope: the last JSON line that has a `status` (log lines may come first)."""
    for value in reversed(_json_lines(stdout)):
        if "status" in value and ("response" in value or "error" in value):
            envelope: dict[str, Any] = value
            return envelope
    return None


def _usage(envelope: Mapping[str, Any]) -> dict[str, Any]:
    raw = envelope.get("usage")
    if not isinstance(raw, dict):
        return {}
    renamed = {
        "input_tokens": "input_tokens",
        "output_tokens": "output_tokens",
        "thinking_tokens": "reasoning_tokens",
        "cache_read_tokens": "cache_read_input_tokens",
    }
    return {new: raw[old] for old, new in renamed.items() if isinstance(raw.get(old), int)}


def parse_print_output(
    stdout: str,
    stderr: str,
    returncode: int,
    *,
    latency_ms: int = 0,
    fallback_model: str = "",
) -> AiResult:
    """Map what `agy -p ... --output-format json` printed to a result or a typed error."""
    envelope = _envelope(stdout)
    if envelope is None:
        if returncode == 0 and stdout.strip():
            # An agy that ignored --output-format json: the plain text is the answer.
            text = stdout.strip()
            return AiResult(
                data=parse_json_text(text),
                text=text,
                model=fallback_model or _FALLBACK_MODEL,
                provider=PROVIDER_CLI,
            )
        _raise_for_error(f"{_log_text(stdout)}\n{stderr}", returncode)
    status = str(envelope.get("status") or "").upper()
    if returncode != 0 or status != "SUCCESS":
        raw = "\n".join(
            part
            for part in (str(envelope.get("error") or ""), _log_text(stdout), stderr)
            if part.strip()
        )
        _raise_for_error(raw, returncode)
    text = str(envelope.get("response") or "").strip()
    data = envelope.get("structured_output")
    if data is None:
        data = parse_json_text(text)
    if data is None and not text:
        raise AgyProcessError("agy chạy xong nhưng không trả lời; thử lại sau.")
    turns = envelope.get("num_turns")
    return AiResult(
        data=data,
        text=text,
        model=fallback_model or _FALLBACK_MODEL,
        provider=PROVIDER_CLI,
        usage=_usage(envelope),
        cost_usd=None,
        latency_ms=latency_ms,
        num_turns=turns if isinstance(turns, int) else None,
    )


def _agy_error_status(raw: str) -> str:
    match = _AGY_ERROR.search(raw)
    if match is None:
        return ""
    try:
        info = json.loads(match.group(1))
    except ValueError:
        return ""
    status = info.get("status") if isinstance(info, dict) else None
    return _REASON_STATUS.get(str(status or "").upper(), "")


def _raise_for_error(raw: str, returncode: int) -> NoReturn:
    """Raise the typed error for agy's error text `raw` (its AGY_ERROR line, the envelope's
    `error`, stdout and stderr). The model's own answer is never searched."""
    kind = _agy_error_status(raw)
    if _MODEL_REFUSED.search(raw):
        raise AgyModelError(
            "agy không nhận model đã đặt trong VIAN_AGY_MODEL "
            "(để trống nếu muốn dùng model mặc định; `agy models` liệt kê các model)."
        )
    if kind == "login" or (not kind and _NOT_LOGGED_IN.search(raw)):
        raise AgyNotLoggedInError(
            "agy chưa đăng nhập (hoặc phiên đăng nhập đã hết hạn); chạy `agy login` rồi thử lại."
        )
    if kind == "limit" or (not kind and _LIMITED.search(raw)):
        raise AgyUsageLimitError(
            f"agy hết lượt dùng hoặc đang quá tải; thử lại sau ({tail_of(raw)})",
            retry_at=usage_limit_retry_at(raw),
        )
    if kind == "timeout":
        raise AgyTimeoutError("agy không trả lời kịp trong thời gian cho phép (print timeout).")
    raise AgyProcessError(
        f"agy báo lỗi (mã thoát {returncode}): {tail_of(raw) or 'không có nội dung lỗi'}"
    )


# ---------------------------------------------------------------------- adapter


def split_model_effort(value: str) -> tuple[str, str]:
    """ "gemini-4-neon-high@low" -> ("gemini-4-neon-high", "low"); no "@" -> (value, "")."""
    model, _, effort = value.strip().partition("@")
    return model.strip(), effort.strip()


class AgyCliClient:
    provider = PROVIDER_CLI
    # Schema enforced by `--json-schema`, keyframes opened by path (`--add-dir`); NO system-prompt
    # flag (the system prompt is merged into prompt.txt) and no stdin (the prompt is a file).
    caps = ProviderCaps(
        native_schema=True,
        supports_images=True,
        supports_system_prompt=False,
        max_prompt_bytes=None,
    )

    def __init__(self, settings: Settings, role: Role = "planner") -> None:
        self._settings = settings
        self._role = role

    @property
    def model(self) -> str:
        settings = self._settings
        if self._role == "qc" and settings.agy_qc_model:
            return settings.agy_qc_model
        return settings.agy_model or _FALLBACK_MODEL

    def _configured_model(self) -> str:
        return "" if self.model == _FALLBACK_MODEL else self.model

    def model_for(self, request: AiRequest) -> tuple[str, str]:
        """(model, effort) of one call: the request's own model, else the entry of its step in
        `agy_step_models` ("model" or "model@effort"; the step is `request.step`, else the
        purpose), else the role's model (`agy_qc_model` / `agy_model`), else the CLI's default
        (empty). Either part may be empty: nothing is passed for it."""
        if request.model:
            return split_model_effort(request.model)
        steps = self._settings.agy_step_models
        for name in (request.step, request.purpose):
            if name and steps.get(name, "").strip():
                return split_model_effort(steps[name])
        return split_model_effort(self._configured_model())

    @staticmethod
    def _step_of(request: AiRequest) -> str:
        return request.step or request.purpose

    def timeout_for(self, request: AiRequest) -> float:
        """The print timeout of one call: its step's entry in `agy_step_timeouts_s` (the purpose's
        when the step has none), else `agy_timeout_s`; never above `agy_timeout_s`."""
        settings = self._settings
        table = settings.agy_step_timeouts_s
        for name in (request.step, request.purpose):
            if name and table.get(name, 0) > 0:
                return min(table[name], settings.agy_timeout_s)
        return settings.agy_timeout_s

    def sheet_layout(self, request: AiRequest) -> tuple[int, int]:
        """(cell px, cells per sheet): the video check has bigger cells and fewer to a sheet."""
        settings = self._settings
        if self._step_of(request) == "editorial_qc":
            return settings.agy_qc_sheet_cell_px, settings.agy_qc_sheet_cells
        return settings.agy_sheet_cell_px, settings.agy_sheet_cells

    def build_argv(self, executable: Path, request: AiRequest, workdir: Path) -> list[str]:
        settings = self._settings
        argv = [str(executable), *settings.agy_cli_prefix_args]
        model, effort = self.model_for(request)
        if model:
            argv += ["--model", model]
        if effort:
            argv += ["--effort", effort]
        prompt_file = workdir / "prompt.txt"
        argv += [
            "--mode",
            "plan",
            "--output-format",
            "json",
            "--json-schema",
            str(workdir / "schema.json"),
            "--add-dir",
            str(workdir),
            "--print-timeout",
            f"{int(self.timeout_for(request))}s",
            "-p",
            f"Đọc file {prompt_file} rồi làm đúng yêu cầu trong đó. "
            "Chỉ trả lời bằng JSON đúng schema, không giải thích.",
        ]
        return argv

    def healthcheck(self) -> HealthResult:
        """Is agy there, which version, is it logged in? Runs `agy --version` and `agy login
        --status` (no prompt, no model call, nothing of the plan is spent)."""
        try:
            executable = resolve_agy_executable(self._settings.agy_cli_path)
        except AgyCliMissingError:
            return HealthResult(
                ok=False,
                detail=(
                    "Không tìm thấy agy (Antigravity) trên máy này. Cài agy, đăng nhập một lần, "
                    "hoặc đặt đường dẫn vào VIAN_AGY_CLI_PATH."
                ),
            )
        base_argv = [str(executable), *self._settings.agy_cli_prefix_args]
        env = build_env(os.environ)
        try:
            version_run = quick_run([*base_argv, "--version"], env, HEALTHCHECK_TIMEOUT_S)
            version_lines = version_run.stdout.strip().splitlines()
            if version_run.returncode != 0 or not version_lines:
                return HealthResult(
                    ok=False,
                    detail=f"agy báo lỗi khi chạy thử (mã thoát {version_run.returncode}).",
                )
            version = version_lines[0].strip()
            login_run = quick_run([*base_argv, "login", "--status"], env, HEALTHCHECK_TIMEOUT_S)
        except CliTimeoutError:
            return HealthResult(
                ok=False, detail=f"agy không trả lời quá {HEALTHCHECK_TIMEOUT_S:g} giây."
            )
        except OSError:
            return HealthResult(
                ok=False, detail="Không chạy được agy. Kiểm tra lại VIAN_AGY_CLI_PATH."
            )
        if login_run.returncode != 0:
            return HealthResult(
                ok=False,
                detail=(
                    f"agy chạy được (phiên bản {version}) nhưng chưa đăng nhập. "
                    "Chạy `agy login` và đăng nhập tài khoản Google."
                ),
                version=version,
            )
        detail = f"Antigravity (agy) chạy được (phiên bản {version}), đã đăng nhập."
        if not version.startswith(TESTED_VERSION_PREFIX):
            detail += (
                f" Phiên bản này khác bản đã thử ({TESTED_VERSION_PREFIX}x); "
                "nếu thấy lỗi lạ, hãy báo."
            )
        return HealthResult(ok=True, detail=detail, version=version)

    def complete_json(self, request: AiRequest) -> AiResult:
        settings = self._settings
        executable = resolve_agy_executable(settings.agy_cli_path)
        timeout = self.timeout_for(request)
        with tempfile.TemporaryDirectory(prefix="vian-agy-") as tmp:
            workdir = Path(tmp).resolve()
            sheets: list[ContactSheet] = []
            images: list[Path] = []
            if settings.agy_contact_sheet and len(request.images) > 1:
                cell_px, per_sheet = self.sheet_layout(request)
                sheets = build_contact_sheets(
                    request.images,
                    workdir,
                    cell_px=cell_px,
                    per_sheet=per_sheet,
                )
            else:
                images = prepare_images(request.images, workdir, settings.claude_image_max_px)
            parts = []
            if request.system.strip():
                parts.append(f"# Quy tắc\n\n{request.system.strip()}")
            parts.append(f"# Yêu cầu\n\n{request.prompt}")
            if sheets:
                parts.append(
                    "# Ảnh keyframe\n\n" + contact_sheet_listing(sheets, request.image_scenes)
                )
            elif images:
                parts.append(
                    "# Ảnh keyframe\n\nMở từng ảnh theo đường dẫn, theo số thứ tự:\n"
                    + image_listing(images, request.image_scenes)
                )
            parts.append("# Cách trả lời\n\nChỉ trả lời bằng JSON đúng schema, không giải thích.")
            (workdir / "prompt.txt").write_text("\n\n".join(parts), encoding="utf-8")
            (workdir / "schema.json").write_text(
                json.dumps(request.schema, ensure_ascii=False), encoding="utf-8"
            )
            argv = self.build_argv(executable, request, workdir)
            try:
                run = run_cli(
                    argv,
                    None,
                    workdir,
                    build_env(os.environ),
                    timeout + HARD_KILL_GRACE_S,
                )
            except CliTimeoutError:
                raise AgyTimeoutError(
                    f"agy không trả lời trong {timeout:g} giây; đã dừng nó."
                ) from None
            except OSError as exc:
                raise AgyCliMissingError(
                    f"Không chạy được agy ({type(exc).__name__}); kiểm tra VIAN_AGY_CLI_PATH."
                ) from exc
            result = parse_print_output(
                run.stdout,
                run.stderr,
                run.returncode,
                latency_ms=run.latency_ms,
                fallback_model=request.model or self._configured_model(),
            )
        signal_available(WAIT_GROUP)  # agy answers again: wake the jobs waiting for it
        usage = {**result.usage, "image_count": len(images)}
        if sheets:
            usage = {
                **usage,
                "image_count": sum(len(sheet.numbers) for sheet in sheets),
                "image_sheets": len(sheets),
            }
        return replace(result, usage=usage)
