"""The Claude Code CLI adapter (`claude -p`) of the provider-neutral AI layer.

The contract (`AiProvider`, `AiRequest`, `AiResult`, the neutral errors) lives in
`vian_studio.ai.base`; the `Claude*Error` classes here subclass the neutral ones and add the
Claude wait reasons and notices. `vian_studio.planning.claude_client` re-exports everything for
old imports. The planner only needs `complete_json(request) -> result`; the answer is NOT
trusted: the planner validates `data` with Pydantic before using it.
`vian_studio.ai.factory.build_provider` picks the adapter.

`ClaudeCliClient` runs the logged-in Claude Code CLI headless, so calls use the user's Claude
subscription instead of a paid API key. Per call:

- argv is a list (no shell): `--print --output-format json --json-schema <schema>
  --system-prompt <system> --no-session-persistence --safe-mode --restricted
  --strict-mcp-config --disable-slash-commands --permission-mode dontAsk --max-turns N
  [--model M] --tools ""` or, with images,
  `--tools Read --allowedTools "Read(./**)" --add-dir <tmp>`.
  `--safe-mode` drops CLAUDE.md/skills/plugins/hooks/MCP; `--restricted` removes the
  code-running tools and WebFetch and confines file tools to the working dirs; `dontAsk`
  denies anything not pre-approved. `--bare` is NOT used: it only accepts ANTHROPIC_API_KEY.
- the prompt goes through stdin as UTF-8 (no 32k command-line limit, no quoting issues);
- the working directory is a fresh temp dir holding only resized JPEG copies of the keyframes
  (`claude_image_max_px`), listed by path at the end of the prompt; the dir is deleted after;
- the environment is an allowlist (system, profile and Claude login variables). Every
  `ANTHROPIC_*` variable is dropped: with ANTHROPIC_API_KEY present the CLI would silently bill
  the API instead of the subscription. Variables of a parent Claude Code session are dropped;
- on timeout the whole process tree is killed.

Error mapping (subclasses of the job errors, so a job handler can let them propagate):
- `ClaudeCliMissingError` -> terminal `JobError` with a fix hint;
- `ClaudeUsageLimitError` (usage/rate limit, overload) and `ClaudeNotLoggedInError` (login
  missing or expired: the owner is switching Claude accounts) -> `ClaudeWaitError`, a
  `WaitingJobError` carrying `retry_at`: the runner re-queues the job then without using up an
  attempt. A limit waits until the reset time the CLI states ("resets 1:30pm (Asia/...)" or
  "usage limit reached|<epoch>") plus `LIMIT_RESET_MARGIN`, but never longer than
  `LIMIT_POLL_WAIT` (the owner switches accounts; a limited call fails fast and costs nothing),
  else `LIMIT_FALLBACK_WAIT`; an overload (529) without a reset time waits `OVERLOAD_WAIT`; a
  missing login waits `ACCOUNT_WAIT`. A call that succeeds signals `signal_available("claude")`,
  so the runner wakes every job waiting for Claude;
- `ClaudeCliClient.healthcheck()` runs `claude --version` only: it finds the executable and proves
  it starts, without spending a model call (so it does not check the login);
- `ClaudeTimeoutError`, `ClaudeProcessError` (crash, unreadable envelope, API error) ->
  `RetryableJobError`;
- `ClaudeOutputError` (`error_max_turns`, structured-output retries exhausted) -> terminal.
Messages are sanitized (`sanitize_error`) and never contain the prompt.
"""

import json
import logging
import os
import re
import shutil
import subprocess
import tempfile
import time
from collections.abc import Mapping, Sequence
from dataclasses import replace
from datetime import UTC, datetime, timedelta, tzinfo
from pathlib import Path
from typing import Any

import psutil
from PIL import Image, UnidentifiedImageError

from vian_studio.ai.base import (
    ACCOUNT_WAIT,
    LIMIT_FALLBACK_WAIT,
    AiRequest,
    AiResult,
    HealthResult,
    ProviderCaps,
    ProviderMissing,
    ProviderNotLoggedIn,
    ProviderOutput,
    ProviderProcess,
    ProviderRetryable,
    ProviderTerminal,
    ProviderTimeout,
    ProviderUsageLimit,
    ProviderWait,
    provider_label,
    wait_reason_for,
)
from vian_studio.config import Settings, resolve_timezone
from vian_studio.jobs.runner import sanitize_error
from vian_studio.jobs.schemas import signal_available

logger = logging.getLogger(__name__)

PROVIDER_NAME = "claude"  # the `Settings.ai_provider` value of this adapter
PROVIDER_CLI = "claude_cli"
HEALTHCHECK_TIMEOUT_S = 15.0
WINDOWS_ARGV_LIMIT = 30_000  # CreateProcess allows 32767 characters
_NPM_NATIVE = Path("node_modules") / "@anthropic-ai" / "claude-code" / "bin" / "claude.exe"
_KILL_WAIT_S = 5.0
_STDERR_CHARS = 500
# How long a job waits for Claude (see `ClaudeWaitError`; `ACCOUNT_WAIT` and
# `LIMIT_FALLBACK_WAIT` come from `vian_studio.ai.base`).
LIMIT_RESET_MARGIN = timedelta(minutes=2)  # after the stated reset, so the limit is really over
# The longest a usage limit waits, whatever reset it states: the owner rotates Claude Max accounts
# and a call on a limited account fails fast without using quota, so the job polls.
LIMIT_POLL_WAIT = timedelta(minutes=15)
OVERLOAD_WAIT = timedelta(minutes=2)  # API overloaded (529) and no reset time: usually brief
# A zone-less clock reset ("resets 3pm") at most this long ago means the limit is just over (or
# this PC's clock is a little off), not "3pm tomorrow".
LIMIT_CLOCK_PAST_TOLERANCE = timedelta(hours=2)
WAIT_GROUP = PROVIDER_NAME  # `wait_reason` prefix of every Claude wait (`jobs.schemas.wait_group`)
_LABEL = provider_label(PROVIDER_NAME)  # "Claude", shown in the wait notices


# ---------------------------------------------------------------------- errors


class ClaudeRetryableError(ProviderRetryable):
    """Transient Claude failure; the job may be retried later."""


class ClaudeWaitError(ClaudeRetryableError, ProviderWait):
    """Claude cannot answer for a while, but will without anyone fixing the job: the job waits
    until `retry_at` (no attempt used) instead of failing. Without an explicit `retry_at` the
    class default applies (`_default_retry_at`)."""

    wait_reason = wait_reason_for(PROVIDER_NAME)
    provider_label = _LABEL

    @staticmethod
    def _default_retry_at(message: str) -> datetime:
        return datetime.now(UTC) + ACCOUNT_WAIT


class ClaudeUsageLimitError(ClaudeWaitError, ProviderUsageLimit):
    """Subscription usage limit, rate limit or overload; waits until the stated reset."""

    wait_reason = wait_reason_for(PROVIDER_NAME, "usage_limit")
    provider_label = _LABEL

    @staticmethod
    def _default_retry_at(message: str) -> datetime:
        return usage_limit_retry_at(message, now=datetime.now(UTC), local_tz=_machine_zone())


class ClaudeTimeoutError(ClaudeRetryableError, ProviderTimeout):
    """The CLI did not finish within `claude_timeout_s`; its process tree was killed."""


class ClaudeProcessError(ClaudeRetryableError, ProviderProcess):
    """The CLI crashed, returned an unreadable envelope or reported an API error."""


class ClaudeTerminalError(ProviderTerminal):
    """A Claude failure retrying will not fix."""


class ClaudeCliMissingError(ClaudeTerminalError, ProviderMissing):
    """The `claude` executable could not be found or is not usable."""


class ClaudeNotLoggedInError(ClaudeWaitError, ProviderNotLoggedIn):
    """The CLI has no valid login (missing, expired, rejected). The owner logs out and in to
    switch Claude accounts, so this is a short wait (`ACCOUNT_WAIT`), not a failure."""

    wait_reason = wait_reason_for(PROVIDER_NAME, "login")
    provider_label = _LABEL


class ClaudeOutputError(ClaudeTerminalError, ProviderOutput):
    """The CLI ran but could not produce an answer (turn/structured-output limits)."""


# ---------------------------------------------------------------------- helpers

_ENV_ALLOW = frozenset(
    name.upper()
    for name in (
        "PATH",
        "PATHEXT",
        "SYSTEMROOT",
        "SYSTEMDRIVE",
        "WINDIR",
        "COMSPEC",
        "TEMP",
        "TMP",
        "TMPDIR",
        "HOME",
        "USERPROFILE",
        "HOMEDRIVE",
        "HOMEPATH",
        "APPDATA",
        "LOCALAPPDATA",
        "PROGRAMDATA",
        "PROGRAMFILES",
        "PROGRAMFILES(X86)",
        "USERNAME",
        "USERDOMAIN",
        "COMPUTERNAME",
        "NUMBER_OF_PROCESSORS",
        "PROCESSOR_ARCHITECTURE",
        "OS",
        "LANG",
        "LC_ALL",
        "XDG_CONFIG_HOME",
        "HTTP_PROXY",
        "HTTPS_PROXY",
        "NO_PROXY",
        # Claude Code login: config dir and the subscription token from `claude setup-token`.
        "CLAUDE_CONFIG_DIR",
        "CLAUDE_CODE_OAUTH_TOKEN",
        "CLAUDE_CODE_GIT_BASH_PATH",
    )
)


def build_cli_env(parent: Mapping[str, str]) -> dict[str, str]:
    """Allowlisted copy of `parent` (names compared case-insensitively, as on Windows)."""
    return {key: value for key, value in parent.items() if key.upper() in _ENV_ALLOW}


def resolve_cli_executable(configured: Path | None) -> Path:
    """The executable to run. npm's `claude.cmd` shim is replaced by the native claude.exe it
    wraps: batch files re-parse arguments through cmd.exe, which mangles JSON arguments."""
    if configured is None:
        found = shutil.which("claude")
        if found is None:
            raise ClaudeCliMissingError(
                "Claude Code CLI not found on PATH; install it (npm i -g @anthropic-ai/claude-code)"
                ", run `claude` once to log in, or set VIAN_CLAUDE_CLI_PATH"
            )
        path = Path(found)
    else:
        path = configured
    if not path.is_file():
        raise ClaudeCliMissingError(
            f"Claude Code CLI not found at {path.name!r}; fix VIAN_CLAUDE_CLI_PATH"
        )
    if path.suffix.lower() in {".cmd", ".bat"}:
        native = path.parent / _NPM_NATIVE
        if native.is_file():
            return native.resolve()
        raise ClaudeCliMissingError(
            f"{path.name} is a batch shim and its claude.exe was not found; set "
            "VIAN_CLAUDE_CLI_PATH to the native claude executable"
        )
    return path.resolve()


def _kill_tree(process: subprocess.Popen[bytes]) -> None:
    try:
        parent = psutil.Process(process.pid)
        procs = [*parent.children(recursive=True), parent]
    except psutil.NoSuchProcess:
        procs = []
    for proc in procs:
        try:
            proc.kill()
        except psutil.NoSuchProcess:
            pass
    psutil.wait_procs(procs, timeout=_KILL_WAIT_S)


def image_listing(copies: Sequence[Path], scene_ids: Sequence[str] = ()) -> str:
    """One line per keyframe copy, "ảnh N = cảnh S: <path>". N is the image's place in the
    request (its copy is named keyframe_NN.jpg), so an unreadable image leaves a gap instead of
    shifting the others. Without scene ids the "= cảnh S" part is left out."""
    lines = []
    for copy in copies:
        number = int(copy.stem.rsplit("_", 1)[1])
        scene = scene_ids[number - 1] if number <= len(scene_ids) else None
        label = f"ảnh {number} = cảnh {scene}" if scene else f"ảnh {number}"
        lines.append(f"{label}: {copy}")
    return "\n".join(lines)


def prepare_images(paths: tuple[Path, ...], workdir: Path, max_px: int) -> list[Path]:
    """Resized JPEG copies in `workdir`; unreadable images are skipped (logged)."""
    copies: list[Path] = []
    for index, source in enumerate(paths, 1):
        target = workdir / f"keyframe_{index:02d}.jpg"
        try:
            with Image.open(source) as image:
                image.thumbnail((max_px, max_px))
                image.convert("RGB").save(target, "JPEG", quality=85)
        except (OSError, UnidentifiedImageError, ValueError) as exc:
            logger.warning("skipping keyframe %d for Claude: %s", index, type(exc).__name__)
            continue
        copies.append(target)
    return copies


_FENCED_JSON = re.compile(r"```(?:json)?\s*(.*?)\s*```", re.S)


def _parse_json_text(text: str) -> Any:
    candidates = [text.strip()]
    candidates += [m.group(1) for m in _FENCED_JSON.finditer(text)]
    for candidate in candidates:
        try:
            return json.loads(candidate)
        except ValueError:
            continue
    return None


_NOT_LOGGED_IN = re.compile(
    r"not logged in|please run /login|/login|invalid api key|oauth token (?:has )?expired"
    r"|authentication_error",
    re.I,
)
# The CLI's own limit messages, each at the start of a line: "Claude AI usage limit
# reached|<epoch>", "You've hit your limit", "5-hour limit reached", "API Error: 429 ...
# rate_limit_error", "API Error: 529 ... overloaded_error". Prose that merely mentions "429" or
# "overloaded" (a dish number, a busy kitchen) must NOT match: that is an invalid answer.
_LIMITED = re.compile(
    r"^\s*(?:"
    r"claude ai usage limit reached"
    r"|you(?:'ve| have) hit your (?:[\w-]+ )?limit"
    r"|(?:\d+-hour|weekly|session|usage|opus weekly) limit reached"
    r"|api error:?\s*\(?(?:429|529)\b"
    r"|(?:rate_limit|overloaded)_error\b"
    r")",
    re.I | re.M,
)
# The same shapes found anywhere in an error text (stderr, an is_error envelope), where the CLI
# prefixes them ("Error: Claude AI usage limit reached", "API Error: Repeated 529 Overloaded",
# "Request rejected (429)"). An error context already says something failed, so a limit phrase is
# trustworthy there; the strict anchored form above stays for plain-text "successful" answers.
_LIMITED_ANYWHERE = re.compile(
    r"\bclaude (?:ai )?usage limit reached"
    r"|\byou(?:'ve| have) hit your (?:[\w-]+ )?limit"
    # the generic "<kind> limit reached" is common words, so it must start the message (after
    # punctuation, a [TAG] or an "Error:" / "claude:" prefix): "tool usage limit reached" is not it
    r"|(?:^[^\w\n]*|\]\s*|\b(?:error|claude):\s*)"
    r"(?:\d+-hour|weekly|session|usage|opus weekly) limit reached"
    r"|api error:?\s*(?:repeated\s+)?\(?(?:429|529)\b"
    r"|\brepeated (?:429|529)\b"
    r"|\brejected \(?(?:429|529)\b"
    r"|\b(?:rate_limit|overloaded)_error\b",
    re.I | re.M,
)
_LIMIT_STATUSES = frozenset({"429", "529"})
_LIMIT_TEXT_CHARS = 600  # a limit notice is short; a long plain-text answer is not one


def _main_model(envelope: Mapping[str, Any]) -> str | None:
    usage = envelope.get("modelUsage")
    if not isinstance(usage, Mapping) or not usage:
        return None
    best = max(
        usage.items(),
        key=lambda item: item[1].get("outputTokens", 0) if isinstance(item[1], Mapping) else 0,
    )
    return str(best[0])


def parse_cli_envelope(
    stdout: str,
    stderr: str,
    returncode: int,
    *,
    latency_ms: int,
    fallback_model: str = "",
    local_tz: tzinfo | None = None,
) -> AiResult:
    """Map the `--output-format json` result envelope to a result or a typed error. A usage
    limit carries the reset time the CLI states; a clock time without a zone is read in
    `local_tz` (default: this PC's zone)."""

    def limit_error(message: str, raw: str) -> ClaudeUsageLimitError:
        retry_at = usage_limit_retry_at(
            raw, now=datetime.now(UTC), local_tz=local_tz or _machine_zone()
        )
        return ClaudeUsageLimitError(message, retry_at=retry_at)

    try:
        envelope = json.loads(stdout)
    except ValueError:
        envelope = None
    if not isinstance(envelope, dict):
        tail = sanitize_error(stderr.strip()[-_STDERR_CHARS:])
        if _LIMITED_ANYWHERE.search(stderr) or _LIMITED_ANYWHERE.search(stdout[:_STDERR_CHARS]):
            raise limit_error(
                f"Claude usage limit reached; retry later ({tail})",
                f"{stderr}\n{stdout[:_STDERR_CHARS]}",
            )
        if _NOT_LOGGED_IN.search(stderr):
            raise ClaudeNotLoggedInError(_LOGIN_HINT)
        raise ClaudeProcessError(
            f"Claude CLI returned no result envelope (exit code {returncode}): "
            f"{tail or 'no stderr'}"
        )
    if envelope.get("type") != "result":
        raise ClaudeProcessError(
            f"Claude CLI envelope is not a result (type {str(envelope.get('type'))[:40]!r})"
        )
    text = str(envelope.get("result") or "")
    subtype = str(envelope.get("subtype") or "")
    if envelope.get("is_error") or returncode != 0 or subtype.startswith("error"):
        message = sanitize_error(f"{text} {envelope.get('api_error_status') or ''}".strip())
        status = str(envelope.get("api_error_status") or "").strip()
        if status in _LIMIT_STATUSES or _LIMITED_ANYWHERE.search(text):
            raise limit_error(
                f"Claude usage limit reached; retry later ({message})", f"{text} {status}"
            )
        if _NOT_LOGGED_IN.search(text):
            raise ClaudeNotLoggedInError(_LOGIN_HINT)
        if subtype.startswith("error_max"):
            raise ClaudeOutputError(f"Claude CLI stopped without an answer ({subtype})")
        raise ClaudeProcessError(
            f"Claude CLI failed (exit code {returncode}, {subtype or 'error'}): {message[:300]}"
        )
    data = envelope.get("structured_output")
    if data is None:
        data = _parse_json_text(text)
    if data is None and len(text) <= _LIMIT_TEXT_CHARS and _LIMITED.search(text):
        # Some CLI versions report a hit limit as a "successful" plain-text answer.
        raise limit_error(
            f"Claude usage limit reached; retry later ({sanitize_error(text)[:300]})", text
        )
    raw_usage = envelope.get("usage")
    usage: dict[str, Any] = raw_usage if isinstance(raw_usage, dict) else {}
    kept = {
        key: usage[key]
        for key in (
            "input_tokens",
            "output_tokens",
            "cache_creation_input_tokens",
            "cache_read_input_tokens",
        )
        if isinstance(usage.get(key), int)
    }
    cost = envelope.get("total_cost_usd")
    turns = envelope.get("num_turns")
    return AiResult(
        data=data,
        text=text,
        model=_main_model(envelope) or fallback_model or "claude-cli-default",
        provider=PROVIDER_CLI,
        usage=kept,
        cost_usd=float(cost) if isinstance(cost, int | float) else None,
        latency_ms=latency_ms,
        num_turns=turns if isinstance(turns, int) else None,
    )


# "resets 1:30pm (Asia/Ho_Chi_Minh)", "resets 5:10pm", "resets 9pm", "resets Nov 8, 1pm",
# "resets 13:30". A bare hour without am/pm or minutes ("resets 9") is not trusted.
_RESET_AT = re.compile(
    r"\bresets\s+(?:at\s+)?"
    r"(?:(?P<month>jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s+"
    r"(?P<day>\d{1,2}),?\s+(?:at\s+)?)?"
    r"(?P<hour>\d{1,2})(?::(?P<minute>[0-5]\d))?\s*(?P<ampm>[ap]\.?m\b\.?)?"
    r"(?:\s*\((?P<zone>[A-Za-z][A-Za-z0-9_+\-]*(?:/[A-Za-z0-9_+\-]+)*)\))?",
    re.I,
)
_RESET_EPOCH = re.compile(r"limit reached\|(\d{9,11})\b", re.I)
_OVERLOADED = re.compile(r"\b529\b|\boverloaded", re.I)
_MONTHS = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")


def _machine_zone() -> tzinfo:
    """The zone of this PC (the CLI prints reset times in it when it names no zone)."""
    return datetime.now().astimezone().tzinfo or UTC


def _zone(name: str | None, local_tz: tzinfo) -> tzinfo:
    if not name:
        return local_tz
    try:
        return resolve_timezone(name)
    except ValueError:
        return local_tz


def parse_limit_reset(text: str, *, now: datetime, local_tz: tzinfo) -> datetime | None:
    """When a usage limit stated in CLI `text` resets (UTC), or None when it does not say.

    `usage limit reached|<epoch>` is exact. A clock time ("resets 1:30pm") is read in the zone
    named after it, else `local_tz` (this PC's zone), and is its next occurrence after `now`;
    one that passed at most `LIMIT_CLOCK_PAST_TOLERANCE` ago is None (the limit is just over,
    the caller's short fallback wait applies), not the same time tomorrow."""
    epoch = _RESET_EPOCH.search(text)
    if epoch:
        return datetime.fromtimestamp(int(epoch.group(1)), UTC)
    for match in _RESET_AT.finditer(text):
        hour = int(match["hour"])
        minute = int(match["minute"] or 0)
        ampm = (match["ampm"] or "").lower()[:1]
        if ampm:
            if not 1 <= hour <= 12:
                continue
            hour = hour % 12 + (12 if ampm == "p" else 0)
        elif match["minute"] is None or hour > 23:
            continue
        zone = _zone(match["zone"], local_tz)
        local_now = now.astimezone(zone)
        if match["month"]:
            month = _MONTHS.index(match["month"].lower()[:3]) + 1
            try:
                reset = datetime(
                    local_now.year, month, int(match["day"]), hour, minute, tzinfo=zone
                )
            except ValueError:
                continue
            if reset <= now - timedelta(days=1):  # "resets Jan 2" said in late December
                reset = reset.replace(year=reset.year + 1)
        else:
            reset = local_now.replace(hour=hour, minute=minute, second=0, microsecond=0)
            if reset <= now:
                if now - reset <= LIMIT_CLOCK_PAST_TOLERANCE:
                    return None
                reset += timedelta(days=1)
        return reset.astimezone(UTC)
    return None


def usage_limit_retry_at(text: str, *, now: datetime, local_tz: tzinfo) -> datetime:
    """When to try again after a usage limit: the stated reset plus `LIMIT_RESET_MARGIN` (never
    sooner than that margin from `now`) but at most `LIMIT_POLL_WAIT` from `now` (the owner may
    switch to another account meanwhile). Without a readable reset: `OVERLOAD_WAIT` for an
    overload (529), else `LIMIT_FALLBACK_WAIT`."""
    reset = parse_limit_reset(text, now=now, local_tz=local_tz)
    if reset is None:
        return now + (OVERLOAD_WAIT if _OVERLOADED.search(text) else LIMIT_FALLBACK_WAIT)
    return min(max(reset, now) + LIMIT_RESET_MARGIN, now + LIMIT_POLL_WAIT)


_LOGIN_HINT = (
    "Claude Code CLI is not logged in: run `claude` in a terminal and complete /login with "
    "the Claude subscription account, then retry"
)


# ---------------------------------------------------------------------- CLI adapter


class ClaudeCliClient:
    provider = PROVIDER_CLI
    # Schema enforced by `--json-schema`, keyframes read through the Read tool, the system prompt
    # has its own flag, and the prompt goes through stdin (no known size ceiling).
    caps = ProviderCaps(
        native_schema=True,
        supports_images=True,
        supports_system_prompt=True,
        max_prompt_bytes=None,
    )

    def __init__(self, settings: Settings) -> None:
        self._settings = settings

    @property
    def model(self) -> str:
        return self._settings.claude_model or "claude-cli-default"

    def build_argv(
        self, executable: Path, request: AiRequest, workdir: Path, image_count: int
    ) -> list[str]:
        settings = self._settings
        argv = [str(executable), *settings.claude_cli_prefix_args]
        argv += [
            "--print",
            "--output-format",
            "json",
            "--json-schema",
            json.dumps(request.schema, ensure_ascii=False, separators=(",", ":")),
            "--system-prompt",
            request.system,
            "--no-session-persistence",
            "--safe-mode",
            "--restricted",
            "--strict-mcp-config",
            "--disable-slash-commands",
            "--permission-mode",
            "dontAsk",
            "--max-turns",
            # Reading each keyframe may take a turn of its own.
            str(settings.claude_max_turns + image_count),
        ]
        model = request.model or settings.claude_model
        if model:
            argv += ["--model", model]
        if image_count:
            # Pre-approve Read only below the cwd, which is the per-request image dir
            # (`Read(./**)` verified with CLI 2.1.293 under --restricted/dontAsk).
            argv += ["--tools", "Read", "--allowedTools", "Read(./**)", "--add-dir", str(workdir)]
        else:
            argv += ["--tools", ""]
        return argv

    def healthcheck(self) -> HealthResult:
        """Is the CLI there and does it start? Runs `claude --version` (no prompt, no model call,
        no turn spent). The login is NOT checked: only a real call can tell."""
        try:
            executable = resolve_cli_executable(self._settings.claude_cli_path)
        except ClaudeCliMissingError:
            return HealthResult(
                ok=False,
                detail=(
                    "Không tìm thấy Claude Code trên máy này. Cài Claude Code, đăng nhập một lần, "
                    "hoặc đặt đường dẫn vào VIAN_CLAUDE_CLI_PATH."
                ),
            )
        argv = [str(executable), *self._settings.claude_cli_prefix_args, "--version"]
        try:
            done = subprocess.run(
                argv,
                capture_output=True,
                stdin=subprocess.DEVNULL,
                timeout=HEALTHCHECK_TIMEOUT_S,
                env=build_cli_env(os.environ),
                check=False,
            )
        except subprocess.TimeoutExpired:
            return HealthResult(
                ok=False,
                detail=f"Claude Code không trả lời quá {HEALTHCHECK_TIMEOUT_S:g} giây.",
            )
        except OSError:
            return HealthResult(
                ok=False,
                detail="Không chạy được Claude Code. Kiểm tra lại VIAN_CLAUDE_CLI_PATH.",
            )
        version = done.stdout.decode("utf-8", errors="replace").strip().splitlines()
        if done.returncode != 0 or not version:
            return HealthResult(
                ok=False,
                detail=f"Claude Code báo lỗi khi chạy thử (mã thoát {done.returncode}).",
            )
        return HealthResult(
            ok=True,
            detail=(
                f"Claude Code chạy được (phiên bản {version[0].strip()}). "
                "Chưa kiểm tra đăng nhập để không tốn lượt."
            ),
            version=version[0].strip(),
        )

    def complete_json(self, request: AiRequest) -> AiResult:
        executable = resolve_cli_executable(self._settings.claude_cli_path)
        with tempfile.TemporaryDirectory(prefix="vian-claude-") as tmp:
            workdir = Path(tmp).resolve()
            images = prepare_images(request.images, workdir, self._settings.claude_image_max_px)
            prompt = request.prompt
            if images:
                listing = image_listing(images, request.image_scenes)
                prompt += "\n\nẢnh keyframe (đọc bằng công cụ Read, theo số thứ tự):\n" + listing
            argv = self.build_argv(executable, request, workdir, len(images))
            if os.name == "nt" and len(subprocess.list2cmdline(argv)) > WINDOWS_ARGV_LIMIT:
                raise ClaudeTerminalError("Claude CLI arguments exceed the Windows limit")
            result = self._run(argv, prompt, workdir)
            # Audit: how many images this call carried (ai_runs.usage, next to the attempt).
            return replace(result, usage={**result.usage, "image_count": len(images)})

    def _run(self, argv: list[str], prompt: str, workdir: Path) -> AiResult:
        timeout = self._settings.claude_timeout_s
        started = time.monotonic()
        try:
            process = subprocess.Popen(
                argv,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                cwd=workdir,
                env=build_cli_env(os.environ),
            )
        except OSError as exc:
            raise ClaudeCliMissingError(
                f"cannot start Claude Code CLI ({type(exc).__name__}); check VIAN_CLAUDE_CLI_PATH"
            ) from exc
        try:
            stdout, stderr = process.communicate(prompt.encode("utf-8"), timeout=timeout)
        except subprocess.TimeoutExpired:
            _kill_tree(process)
            process.communicate()
            raise ClaudeTimeoutError(
                f"Claude CLI did not answer within {timeout:g} s; process tree killed"
            ) from None
        except BaseException:
            _kill_tree(process)
            raise
        latency_ms = int((time.monotonic() - started) * 1000)
        result = parse_cli_envelope(
            stdout.decode("utf-8", errors="replace"),
            stderr.decode("utf-8", errors="replace"),
            process.returncode,
            latency_ms=latency_ms,
            fallback_model=self._settings.claude_model,
            # The CLI prints a zone-less reset time in the zone of the PC it runs on.
            local_tz=_machine_zone(),
        )
        signal_available(WAIT_GROUP)  # Claude answers again: wake the jobs waiting for it
        return result
