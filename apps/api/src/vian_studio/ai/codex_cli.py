"""The Codex CLI adapter (`codex exec`) of the provider-neutral AI layer. EXPERIMENTAL.

`CodexCliClient` runs the logged-in Codex CLI headless, so calls use the owner's ChatGPT
subscription instead of a paid API key. What it relies on was measured in B0.3
(dieu-phoi/giai-doan-b/cli-thu/NANG-LUC-CLI.md, codex-cli 0.171.0-alpha.13.2). Per call:

- argv is a list (no shell): `exec --ephemeral --skip-git-repo-check -s read-only -C <tmp>
  -c plugins={...} -c service_tier='default' -c model_reasoning_effort='<effort>'
  [-c model_instructions_file='<tmp>/instructions.txt'] [-m M] [-i <image>]... --json
  --output-schema <tmp>/schema.json -o <tmp>/last.txt -`. The `-c` values apply to this one call
  only (nothing is written to ~/.codex/config.toml): the plugins of the owner's PC are switched
  off and Fast mode is off, so a call is lean and spends little of the subscription. `-s read-only`
  makes any command the model might run fail; no `--dangerously*` flag is ever passed;
- the prompt goes through stdin as UTF-8 (`-`): no command-line size limit, no quoting issues. The
  system prompt goes through `model_instructions_file`, keyframes through `-i` (resized JPEG copies
  in the temp dir, listed in the prompt as "ảnh N = cảnh S");
- the working directory is a fresh temp dir, deleted after, so Codex reads no AGENTS.md of the
  project; the environment is an allowlist: no OPENAI_API_KEY / CODEX_API_KEY (the call must use
  the ChatGPT login, kept in CODEX_HOME / the profile);
- the answer is the last agent message (`-o` file, else the `--json` events); the usage comes from
  the `turn.completed` event. `data` is untrusted: the planner validates it.

Error mapping (the neutral errors of `vian_studio.ai.base`):
- no executable -> `CodexCliMissingError` (terminal); an unknown model ("The 'x' model is not
  supported when using Codex with a ChatGPT account", seen for real) -> `CodexModelError`
  (terminal);
- usage / rate limit -> `CodexUsageLimitError` (wait until the stated reset, never longer than
  `LIMIT_POLL_WAIT`); not logged in -> `CodexNotLoggedInError` (wait `ACCOUNT_WAIT`);
- timeout (process tree killed) -> `CodexTimeoutError`; crash, no answer -> `CodexProcessError`.
The limit and login phrases are the CLI's strings found in the binary and the usual wording; no
real limit was reached while trying, so they are NOT yet seen in a real run.

`healthcheck()` runs `codex --version` and `codex login status` (no model call) and notes a
version other than `TESTED_VERSION_PREFIX`: the output format may change with the version.
"""

import json
import os
import re
import shutil
import tempfile
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime, timedelta, tzinfo
from pathlib import Path
from typing import Any, Literal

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
    build_env,
    limit_retry_at,
    machine_zone,
    parse_duration,
    parse_json_text,
    prepare_images,
    quick_run,
    run_cli,
    tail_of,
    toml_string,
)
from vian_studio.config import Settings
from vian_studio.jobs.schemas import signal_available

Role = Literal["planner", "qc"]

PROVIDER_NAME = "codex"  # the `Settings.ai_provider` value of this adapter
PROVIDER_CLI = "codex_cli"
WAIT_GROUP = PROVIDER_NAME  # `wait_reason` prefix of every Codex wait
TESTED_VERSION_PREFIX = "0.171."  # the codex-cli line B0.3 measured
HEALTHCHECK_TIMEOUT_S = 15.0
_LABEL = provider_label(PROVIDER_NAME)  # "Codex"
_EXTENSION_GLOB = "openai.chatgpt-*/bin/*/codex.exe"  # the ChatGPT VS Code extension's copy
_FALLBACK_MODEL = "codex-default"
# The login lives in CODEX_HOME (default ~/.codex); everything else is the shared allowlist.
_EXTRA_ENV = ("CODEX_HOME",)


# ---------------------------------------------------------------------- errors


class CodexUsageLimitError(ProviderUsageLimit):
    """The ChatGPT plan's usage / rate limit (or overload) was hit; waits until the reset."""

    wait_reason = wait_reason_for(PROVIDER_NAME, "usage_limit")
    provider_label = _LABEL

    @staticmethod
    def _default_retry_at(message: str) -> datetime:
        return usage_limit_retry_at(message, now=datetime.now(UTC), local_tz=machine_zone())


class CodexNotLoggedInError(ProviderNotLoggedIn):
    """Codex has no valid ChatGPT login. The owner switches accounts by logging out and in, so
    this is a short wait (`ACCOUNT_WAIT`), not a failure."""

    wait_reason = wait_reason_for(PROVIDER_NAME, "login")
    provider_label = _LABEL


class CodexTimeoutError(ProviderTimeout):
    """Codex did not finish within `codex_timeout_s`; its process tree was killed."""


class CodexProcessError(ProviderProcess):
    """Codex crashed, gave no answer or reported an error."""


class CodexCliMissingError(ProviderMissing):
    """The `codex` executable could not be found or is not usable."""


class CodexModelError(ProviderTerminal):
    """Codex does not accept the configured model; retrying will not fix it."""


# ---------------------------------------------------------------------- strict schemas

# Codex sends `--output-schema` to the API in strict mode: every object needs
# `additionalProperties: false` and EVERY property listed in `required`. The planner's schemas have
# optional fields, so each optional field becomes "required but may be null" and a null of such a
# field is dropped from the answer again (`prune_nulls`): the planner's own validation then sees
# the same thing as if the field had been left out. Keywords strict mode does not take are removed
# (the planner validates the answer with Pydantic anyway).
_STRICT_DROP = frozenset({"default", "title", "examples"})
_SCHEMA_MAPS = ("properties", "$defs", "definitions")
_SCHEMA_ONE = ("items", "additionalProperties", "not")
_SCHEMA_LISTS = ("anyOf", "allOf", "oneOf", "prefixItems")
_NULL: dict[str, Any] = {"type": "null"}


def _nullable(prop: Any) -> Any:
    if not isinstance(prop, dict):
        return prop
    if "anyOf" in prop:
        variants = prop["anyOf"]
        if any(isinstance(v, dict) and v.get("type") == "null" for v in variants):
            return prop
        return {**prop, "anyOf": [*variants, _NULL]}
    kind = prop.get("type")
    if isinstance(kind, str) and "$ref" not in prop:
        out = {**prop, "type": [kind, "null"]}
    elif isinstance(kind, list) and "$ref" not in prop:
        out = {**prop, "type": kind if "null" in kind else [*kind, "null"]}
    else:
        return {"anyOf": [prop, _NULL]}
    if isinstance(out.get("enum"), list) and None not in out["enum"]:
        out["enum"] = [*out["enum"], None]
    return out


def strict_schema(schema: Any) -> Any:
    """`schema` in the form Codex's strict structured output accepts (see above)."""
    if isinstance(schema, list):
        return [strict_schema(item) for item in schema]
    if not isinstance(schema, dict):
        return schema
    out: dict[str, Any] = {}
    for key, value in schema.items():
        if key in _STRICT_DROP:
            continue
        if key in _SCHEMA_MAPS and isinstance(value, dict):
            out[key] = {name: strict_schema(sub) for name, sub in value.items()}
        elif key in _SCHEMA_ONE and isinstance(value, dict):
            out[key] = strict_schema(value)
        elif key in _SCHEMA_LISTS and isinstance(value, list):
            out[key] = [strict_schema(sub) for sub in value]
        else:
            out[key] = value
    properties = out.get("properties")
    if isinstance(properties, dict):
        required = set(schema.get("required") or [])
        out["properties"] = {
            name: sub if name in required else _nullable(sub) for name, sub in properties.items()
        }
        out["required"] = list(properties)
        out["additionalProperties"] = False
    return out


def prune_nulls(data: Any, schema: Any) -> Any:
    """`data` without the nulls of fields `schema` (the ORIGINAL one) does not require."""
    if not isinstance(schema, dict):
        return data
    if isinstance(data, list):
        items = schema.get("items")
        return [prune_nulls(item, items) for item in data] if isinstance(items, dict) else data
    if not isinstance(data, dict):
        return data
    properties = schema.get("properties")
    if not isinstance(properties, dict):
        for variant in schema.get("anyOf") or ():
            if isinstance(variant, dict) and isinstance(variant.get("properties"), dict):
                return prune_nulls(data, variant)
        return data
    required = set(schema.get("required") or [])
    return {
        key: prune_nulls(value, properties.get(key))
        for key, value in data.items()
        if not (value is None and key in properties and key not in required)
    }


# ---------------------------------------------------------------------- executable


def _shim_target(shim: Path) -> Path | None:
    """The codex.exe a `codex.cmd` shim runs (a batch file would re-parse the JSON-ish arguments
    through cmd.exe), or None when the shim names none that exists."""
    try:
        text = shim.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    for match in re.finditer(r'[A-Za-z]:[\\/][^"\r\n%]*?codex\.exe', text, re.I):
        candidate = Path(match.group(0))
        if candidate.is_file():
            return candidate.resolve()
    return None


def resolve_codex_executable(
    configured: Path | None,
    *,
    home: Path | None = None,
    which: Callable[[str], str | None] = shutil.which,
) -> Path:
    """The `codex` to run: the configured path; else the newest codex.exe of the ChatGPT VS Code
    extension; else `codex.exe` / `codex` on PATH (a `.cmd` shim is resolved to its exe)."""
    hint = "đặt đường dẫn vào VIAN_CODEX_CLI_PATH"
    if configured is not None:
        if not configured.is_file():
            raise CodexCliMissingError(
                f"Không tìm thấy Codex ở {configured.name!r}; sửa VIAN_CODEX_CLI_PATH."
            )
        return configured.resolve()
    extensions = (home or Path.home()) / ".vscode" / "extensions"
    found = [path for path in extensions.glob(_EXTENSION_GLOB) if path.is_file()]
    if found:
        return max(found, key=lambda path: path.stat().st_mtime).resolve()
    for name in ("codex.exe", "codex"):
        on_path = which(name)
        if not on_path:
            continue
        path = Path(on_path)
        if path.suffix.lower() in {".cmd", ".bat"}:
            target = _shim_target(path)
            if target is not None:
                return target
            continue
        if path.is_file():
            return path.resolve()
    raise CodexCliMissingError(f"Không tìm thấy Codex trên máy này. Cài Codex, hoặc {hint}.")


# ---------------------------------------------------------------------- reading the output

_NOT_LOGGED_IN = re.compile(
    r"not logged in|log ?in required|oauth login required|please (?:log ?in|sign in)"
    r"|(?:log|sign) out and (?:sign|log) in again|access token could not be refreshed"
    r"|refresh token (?:was |is |has )?(?:expired|revoked|reused|invalid)|token_expired"
    r"|\b401\b[^\n]{0,40}unauthori[sz]ed|invalid_api_key|incorrect api key",
    re.I,
)
# Texts of an ERROR (an error event, stderr): there a limit phrase is trustworthy. The model's
# own answer is never searched.
_LIMITED = re.compile(
    r"usage[ _]limit|rate[ _]limit|too many requests|\b429\b|quota (?:exceeded|exhausted)"
    r"|exceeded (?:your )?(?:current )?quota|at capacity|overloaded|\b(?:502|503|529)\b",
    re.I,
)
_MODEL_REFUSED = re.compile(
    r"model is not supported|model_not_found|unknown model|model [\w.\-']+ does not exist", re.I
)
_MODEL_NAME = re.compile(r"The '([^']{1,80})' model")
_RETRY_IN = re.compile(r"(?:try|retry) again in ([^.\n]+)", re.I)
_RETRY_AT = re.compile(
    r"(?:try|retry) again at\s+"
    r"(?:(?P<month>[A-Z][a-z]{2})[a-z]*\.?\s+(?P<day>\d{1,2})(?:st|nd|rd|th)?,?\s+"
    r"(?:(?P<year>\d{4}),?\s+)?)?"
    r"(?P<hour>\d{1,2}):(?P<minute>[0-5]\d)\s*(?P<ampm>[AP])\.?M",
    re.I,
)
_MONTHS = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")


def parse_limit_reset(text: str, *, now: datetime, local_tz: tzinfo) -> datetime | None:
    """When the usage limit stated in Codex's `text` resets (UTC), or None when it does not say:
    "try again in 3 days 4 hours 5 minutes", "try again at 3:42 PM" (this PC's zone, the next
    such time) or "try again at Dec 14th, 2026 3:42 PM"."""
    relative = _RETRY_IN.search(text)
    if relative:
        span = parse_duration(relative.group(1))
        if span is not None:
            return now + span
    clock = _RETRY_AT.search(text)
    if clock is None:
        return None
    hour = int(clock["hour"]) % 12 + (12 if clock["ampm"].lower() == "p" else 0)
    minute = int(clock["minute"])
    local_now = now.astimezone(local_tz)
    if clock["month"]:
        month_name = clock["month"].lower()
        if month_name not in _MONTHS:
            return None
        try:
            reset = datetime(
                int(clock["year"] or local_now.year),
                _MONTHS.index(month_name) + 1,
                int(clock["day"]),
                hour,
                minute,
                tzinfo=local_tz,
            )
        except ValueError:
            return None
    else:
        reset = local_now.replace(hour=hour, minute=minute, second=0, microsecond=0)
        if reset <= now:
            reset += timedelta(days=1)
    return reset.astimezone(UTC)


def usage_limit_retry_at(text: str, *, now: datetime, local_tz: tzinfo) -> datetime:
    """When to try again after a usage limit (see `cli_common.limit_retry_at`)."""
    return limit_retry_at(parse_limit_reset(text, now=now, local_tz=local_tz), now=now)


def _events(stdout: str) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    for line in stdout.splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if isinstance(event, dict):
            events.append(event)
    return events


def _event_error_texts(events: list[dict[str, Any]]) -> list[str]:
    texts: list[str] = []
    for event in events:
        kind = event.get("type")
        if kind == "error":
            error = event.get("error")
            message = error.get("message") if isinstance(error, dict) else event.get("message")
            texts.append(str(message or ""))
        elif kind == "turn.failed":
            error = event.get("error")
            texts.append(str(error.get("message") if isinstance(error, dict) else error or ""))
    return [text for text in texts if text]


def _agent_message(events: list[dict[str, Any]]) -> str:
    message = ""
    for event in events:
        item = event.get("item")
        if (
            event.get("type") == "item.completed"
            and isinstance(item, dict)
            and item.get("type") == "agent_message"
        ):
            message = str(item.get("text") or "")
    return message


def _usage(events: list[dict[str, Any]]) -> dict[str, Any]:
    renamed = {
        "input_tokens": "input_tokens",
        "output_tokens": "output_tokens",
        "cached_input_tokens": "cache_read_input_tokens",
        "reasoning_output_tokens": "reasoning_tokens",
    }
    usage: dict[str, Any] = {}
    for event in events:
        raw = event.get("usage")
        if event.get("type") == "turn.completed" and isinstance(raw, dict):
            usage = {new: raw[old] for old, new in renamed.items() if isinstance(raw.get(old), int)}
    return usage


def parse_exec_output(
    stdout: str,
    stderr: str,
    returncode: int,
    *,
    last_message: str | None,
    latency_ms: int = 0,
    fallback_model: str = "",
    now: datetime | None = None,
    local_tz: tzinfo | None = None,
) -> AiResult:
    """Map what `codex exec --json -o <file>` printed to a result or a typed error."""
    events = _events(stdout)
    errors = _event_error_texts(events)
    failed = returncode != 0 or any(event.get("type") == "turn.failed" for event in events)
    if failed:
        raw = (
            "\n".join(errors)
            or stderr
            or "\n".join(line for line in stdout.splitlines() if not line.lstrip().startswith("{"))
        )
        _raise_for_error(raw, returncode, now=now, local_tz=local_tz)
    text = (last_message or "").strip() or _agent_message(events).strip()
    if not text:
        raise CodexProcessError("Codex chạy xong nhưng không trả lời; thử lại sau.")
    return AiResult(
        data=parse_json_text(text),
        text=text,
        model=fallback_model or _FALLBACK_MODEL,
        provider=PROVIDER_CLI,
        usage=_usage(events),
        cost_usd=None,
        latency_ms=latency_ms,
    )


def _raise_for_error(
    raw: str, returncode: int, *, now: datetime | None, local_tz: tzinfo | None
) -> None:
    if _NOT_LOGGED_IN.search(raw):
        raise CodexNotLoggedInError(
            "Codex chưa đăng nhập (hoặc phiên đăng nhập đã hết hạn); đăng nhập lại rồi thử lại."
        )
    if _LIMITED.search(raw):
        retry_at = usage_limit_retry_at(
            raw, now=now or datetime.now(UTC), local_tz=local_tz or machine_zone()
        )
        raise CodexUsageLimitError(
            f"Codex hết lượt dùng hoặc đang quá tải; thử lại sau ({tail_of(raw)})",
            retry_at=retry_at,
        )
    if _MODEL_REFUSED.search(raw):
        named = _MODEL_NAME.search(raw)
        which = f" '{tail_of(named.group(1))}'" if named else ""
        raise CodexModelError(
            f"Codex không nhận model{which}. Sửa VIAN_CODEX_MODEL "
            "(để trống nếu muốn dùng model mặc định của Codex)."
        )
    raise CodexProcessError(
        f"Codex báo lỗi (mã thoát {returncode}): {tail_of(raw) or 'không có nội dung lỗi'}"
    )


# ---------------------------------------------------------------------- adapter


class CodexCliClient:
    provider = PROVIDER_CLI
    # Schema enforced by `--output-schema`, keyframes attached with `-i`, the system prompt through
    # `model_instructions_file`, the prompt through stdin (no known size ceiling).
    caps = ProviderCaps(
        native_schema=True,
        supports_images=True,
        supports_system_prompt=True,
        max_prompt_bytes=None,
    )

    def __init__(self, settings: Settings, role: Role = "planner") -> None:
        self._settings = settings
        self._role = role

    @property
    def model(self) -> str:
        settings = self._settings
        if self._role == "qc" and settings.codex_qc_model:
            return settings.codex_qc_model
        return settings.codex_model or _FALLBACK_MODEL

    def _configured_model(self) -> str:
        return "" if self.model == _FALLBACK_MODEL else self.model

    def build_argv(
        self,
        executable: Path,
        request: AiRequest,
        workdir: Path,
        images: list[Path],
        *,
        instructions_file: Path | None,
    ) -> list[str]:
        settings = self._settings
        argv = [str(executable), *settings.codex_cli_prefix_args]
        argv += [
            "exec",
            "--ephemeral",
            "--skip-git-repo-check",
            "-s",
            "read-only",
            "-C",
            str(workdir),
        ]
        if settings.codex_disable_plugins:
            plugins = ",".join(
                f"'{name}'={{enabled=false}}" for name in settings.codex_disable_plugins
            )
            argv += ["-c", f"plugins={{{plugins}}}"]
        argv += ["-c", "service_tier='default'"]
        argv += ["-c", f"model_reasoning_effort='{settings.codex_reasoning_effort}'"]
        if instructions_file is not None:
            argv += ["-c", f"model_instructions_file={toml_string(str(instructions_file))}"]
        model = request.model or self._configured_model()
        if model:
            argv += ["-m", model]
        for image in images:  # one `-i` each, and a flag follows: `-i` takes many values
            argv += ["-i", str(image)]
        argv += [
            "--json",
            "--output-schema",
            str(workdir / "schema.json"),
            "-o",
            str(workdir / "last.txt"),
            "-",  # the prompt comes from stdin
        ]
        return argv

    def healthcheck(self) -> HealthResult:
        """Is Codex there, which version, is it logged in? Runs `codex --version` and `codex login
        status` (no prompt, no model call, nothing of the plan is spent)."""
        try:
            executable = resolve_codex_executable(self._settings.codex_cli_path)
        except CodexCliMissingError:
            return HealthResult(
                ok=False,
                detail=(
                    "Không tìm thấy Codex trên máy này. Cài Codex, đăng nhập một lần, "
                    "hoặc đặt đường dẫn vào VIAN_CODEX_CLI_PATH."
                ),
            )
        base_argv = [str(executable), *self._settings.codex_cli_prefix_args]
        env = build_env(os.environ, _EXTRA_ENV)
        try:
            version_run = quick_run([*base_argv, "--version"], env, HEALTHCHECK_TIMEOUT_S)
            version_lines = version_run.stdout.strip().splitlines()
            if version_run.returncode != 0 or not version_lines:
                return HealthResult(
                    ok=False,
                    detail=f"Codex báo lỗi khi chạy thử (mã thoát {version_run.returncode}).",
                )
            version = version_lines[0].strip().removeprefix("codex-cli").strip()
            login_run = quick_run([*base_argv, "login", "status"], env, HEALTHCHECK_TIMEOUT_S)
        except CliTimeoutError:
            return HealthResult(
                ok=False, detail=f"Codex không trả lời quá {HEALTHCHECK_TIMEOUT_S:g} giây."
            )
        except OSError:
            return HealthResult(
                ok=False,
                detail="Không chạy được Codex. Kiểm tra lại VIAN_CODEX_CLI_PATH.",
            )
        if login_run.returncode != 0:
            return HealthResult(
                ok=False,
                detail=(
                    f"Codex chạy được (phiên bản {version}) nhưng chưa đăng nhập. "
                    "Mở Codex và đăng nhập tài khoản ChatGPT."
                ),
                version=version,
            )
        detail = f"Codex chạy được (phiên bản {version}), đã đăng nhập."
        if not version.startswith(TESTED_VERSION_PREFIX):
            detail += (
                f" Phiên bản này khác bản đã thử ({TESTED_VERSION_PREFIX}x); "
                "nếu thấy lỗi lạ, hãy báo."
            )
        return HealthResult(ok=True, detail=detail, version=version)

    def complete_json(self, request: AiRequest) -> AiResult:
        settings = self._settings
        executable = resolve_codex_executable(settings.codex_cli_path)
        with tempfile.TemporaryDirectory(prefix="vian-codex-") as tmp:
            workdir = Path(tmp).resolve()
            images = prepare_images(request.images, workdir, settings.claude_image_max_px)
            prompt = request.prompt
            if images:
                listing = image_listing(images, request.image_scenes)
                prompt += "\n\nẢnh keyframe đã đính kèm, theo số thứ tự:\n" + listing
            (workdir / "schema.json").write_text(
                json.dumps(strict_schema(request.schema), ensure_ascii=False), encoding="utf-8"
            )
            instructions_file: Path | None = None
            if request.system.strip():
                instructions_file = workdir / "instructions.txt"
                instructions_file.write_text(request.system, encoding="utf-8")
            argv = self.build_argv(
                executable, request, workdir, images, instructions_file=instructions_file
            )
            try:
                run = run_cli(
                    argv,
                    prompt.encode("utf-8"),
                    workdir,
                    build_env(os.environ, _EXTRA_ENV),
                    settings.codex_timeout_s,
                )
            except CliTimeoutError:
                raise CodexTimeoutError(
                    f"Codex không trả lời trong {settings.codex_timeout_s:g} giây; đã dừng nó."
                ) from None
            except OSError as exc:
                raise CodexCliMissingError(
                    f"Không chạy được Codex ({type(exc).__name__}); kiểm tra VIAN_CODEX_CLI_PATH."
                ) from exc
            last = workdir / "last.txt"
            last_message = (
                last.read_text(encoding="utf-8", errors="replace") if last.is_file() else None
            )
            result = parse_exec_output(
                run.stdout,
                run.stderr,
                run.returncode,
                last_message=last_message,
                latency_ms=run.latency_ms,
                fallback_model=request.model or self._configured_model(),
            )
        signal_available(WAIT_GROUP)  # Codex answers again: wake the jobs waiting for it
        return replace(
            result,
            data=prune_nulls(result.data, request.schema),
            usage={**result.usage, "image_count": len(images)},
        )
