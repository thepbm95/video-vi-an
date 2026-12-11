"""The provider-neutral contract of an AI backend (Claude, Codex, agy, ...).

`AiProvider.complete_json(request) -> AiResult` is all the planner needs. The result carries the
parsed JSON (`data`, or None when the answer is not JSON), the raw text, the model that
answered, usage/cost and latency. It is NOT trusted: the planner validates `data` first.

`ProviderCaps` says what an adapter can do, so callers degrade instead of guessing: no native
JSON schema (the schema goes into the prompt and `validate_output` plus one repair carry the
load), no image reading (a step that needs pictures says so or keeps another provider), no system
prompt flag, a ceiling on the prompt size. An adapter that declares nothing gets `DEFAULT_CAPS`.

Errors are neutral and map onto the job runner's classes, so a job handler lets them propagate:

- `ProviderMissing` (executable absent / unusable) and `ProviderOutput` (the tool ran but gave no
  answer) -> terminal `JobError`;
- `ProviderUsageLimit` (limit, rate limit, overload) and `ProviderNotLoggedIn` -> `ProviderWait`,
  a `WaitingJobError` carrying `retry_at`: the job is re-queued then without using up an attempt;
- `ProviderTimeout` and `ProviderProcess` (crash, unreadable output) -> `RetryableJobError`.

An adapter subclasses these (the Claude ones keep their own names) and sets `wait_reason` to
`wait_reason_for(<provider>, <why>)` and `provider_label` to the name its notices show: the part
of `wait_reason` before the first "_" is the wait group that `signal_available(<provider>)` wakes,
so one provider's success never wakes another's waits. Messages are sanitized by the adapter and
never contain the prompt.
"""

from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta, tzinfo
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

from vian_studio.jobs.schemas import JobError, RetryableJobError, WaitingJobError

# How long a job waits when an adapter does not state a time of its own.
ACCOUNT_WAIT = timedelta(minutes=3)  # login missing: the owner is probably switching accounts
LIMIT_FALLBACK_WAIT = timedelta(minutes=15)  # a limit without a readable reset time


# ---------------------------------------------------------------------- per-provider wording

PROVIDER_LABELS = {"claude": "Claude", "codex": "Codex", "agy": "Antigravity"}


# Providers the owner is told are still on trial ("thử nghiệm"): Claude is the proven default.
EXPERIMENTAL_PROVIDERS = frozenset({"codex", "agy"})


def provider_key(name: str) -> str:
    """The `Settings.ai_provider` value of an adapter's `provider` ("codex_cli" -> "codex")."""
    return name.removesuffix("_cli")


def provider_label(name: str) -> str:
    """The name the owner reads for provider `name` (a `Settings.ai_provider` value, or the
    `provider` of an adapter)."""
    key = provider_key(name)
    return PROVIDER_LABELS.get(key, key)


# The steps of the work that call the AI (`AiRequest.step`, else its `purpose`): a provider may
# pick its model per step (`Settings.agy_step_models`). The repair is the second call of a step.
STEP_REPAIR = "repair"  # the second call: the structure of an answer that did not validate
STEP_REPAIR_SEMANTIC = (
    "repair_semantic"  # the second call: a valid answer's dish/overlap/rule problem
)
AI_STEPS = (
    "concept_generate",  # 3-5 ideas, no pictures
    "idea_complete",  # the owner's typed idea completed, no pictures
    "storyboard",  # shots over the locked shortlist, keyframes
    "timeline_build",  # the script and timeline, keyframes
    STEP_REPAIR,  # no pictures with Codex/agy
    STEP_REPAIR_SEMANTIC,  # no pictures with Codex/agy
    "editorial_qc",  # the check of the rendered video, storyboard frames
    "suggest_3d",  # 3D transition proposals for an approved script, no pictures
)


def provider_is_experimental(name: str) -> bool:
    return name in EXPERIMENTAL_PROVIDERS


def wait_reason_for(provider: str, why: str = "") -> str:
    """The `wait_reason` of a wait on `provider`: "codex", "codex_usage_limit", ... The part
    before the first "_" is the wait group `signal_available(provider)` wakes."""
    return f"{provider}_{why}" if why else provider


def usage_limit_notice(label: str, run_at: datetime, tz: tzinfo) -> str:
    return (
        f"Tài khoản {label or 'AI'} đã hết lượt dùng. Hệ thống sẽ tự chạy lại lúc "
        f"{run_at.astimezone(tz):%H:%M}. Nếu đã đổi sang tài khoản khác, bấm Thử lại."
    )


def usage_limit_expired_notice(label: str, waited: timedelta) -> str:
    account = f"tài khoản {label or 'AI'}"
    return (
        f"Đã chờ {account} quá {waited.total_seconds() / 3600:g} giờ mà vẫn chưa "
        f"dùng được nên đã dừng. Đổi sang {account} còn lượt rồi bấm Thử lại."
    )


def login_notice(label: str) -> str:
    return (
        f"{label or 'Công cụ AI'} chưa đăng nhập (có thể đang đổi tài khoản). "
        "Hệ thống sẽ tự thử lại sau ít phút."
    )


def login_expired_notice(label: str, waited: timedelta) -> str:
    account = f"tài khoản {label}" if label else "tài khoản"
    return (
        f"{label or 'Công cụ AI'} vẫn chưa đăng nhập sau {waited.total_seconds() / 3600:g} "
        f"giờ chờ nên đã dừng. Đăng nhập lại {account} rồi bấm Thử lại."
    )


# ---------------------------------------------------------------------- errors


class ProviderRetryable(RetryableJobError):
    """Transient provider failure; the job may be retried later."""

    failure_code = "ai_other"


class ProviderWait(ProviderRetryable, WaitingJobError):
    """The provider cannot answer for a while, but will without anyone fixing the job: the job
    waits until `retry_at` (no attempt used) instead of failing. Without an explicit `retry_at`
    the class default applies (`_default_retry_at`).

    An adapter sets `wait_reason` (`wait_reason_for(name, why)`) and `provider_label` (the name
    its notices show: "Claude", "Codex"); left empty, the notices are neutral ("tài khoản AI")."""

    wait_reason = "ai"
    provider_label = ""

    def __init__(self, message: str, *, retry_at: datetime | None = None) -> None:
        super().__init__(message, retry_at=retry_at or self._default_retry_at(message))

    @staticmethod
    def _default_retry_at(message: str) -> datetime:
        return datetime.now(UTC) + ACCOUNT_WAIT


class ProviderUsageLimit(ProviderWait):
    """Subscription usage limit, rate limit or overload; waits until the stated reset."""

    wait_reason = "ai_usage_limit"
    failure_code = "ai_usage_limit"

    @staticmethod
    def _default_retry_at(message: str) -> datetime:
        return datetime.now(UTC) + LIMIT_FALLBACK_WAIT

    def notice(self, run_at: datetime, tz: tzinfo) -> str:
        return usage_limit_notice(self.provider_label, run_at, tz)

    def expired_notice(self, waited: timedelta) -> str:
        return usage_limit_expired_notice(self.provider_label, waited)


class ProviderNotLoggedIn(ProviderWait):
    """The provider has no valid login (missing, expired, rejected). Accounts are switched by
    logging out and in, so this is a short wait, not a failure."""

    wait_reason = "ai_login"
    failure_code = "ai_login"

    def notice(self, run_at: datetime, tz: tzinfo) -> str:
        return login_notice(self.provider_label)

    def expired_notice(self, waited: timedelta) -> str:
        return login_expired_notice(self.provider_label, waited)


class ProviderTimeout(ProviderRetryable):
    """The provider did not finish in time; its process tree was killed."""

    failure_code = "ai_timeout"


class ProviderProcess(ProviderRetryable):
    """The provider crashed, returned unreadable output or reported an API error."""


class ProviderTerminal(JobError):
    """A provider failure retrying will not fix."""

    failure_code = "ai_other"


class ProviderMissing(ProviderTerminal):
    """The provider's executable could not be found, is not usable, or has no adapter yet."""


class ProviderOutput(ProviderTerminal):
    """The provider ran but could not produce an answer (turn/structured-output limits)."""


# ---------------------------------------------------------------------- protocol


@dataclass(frozen=True)
class AiRequest:
    purpose: str
    prompt_version: str
    system: str
    prompt: str
    schema: dict[str, Any]
    images: tuple[Path, ...] = ()
    model: str | None = None  # None -> the provider's configured model
    # The scene id of each image, in the same order (the listing says "ảnh N = cảnh S").
    image_scenes: tuple[str, ...] = ()
    # The finer step ("repair" for the second call of any purpose); empty -> purpose.
    step: str = ""


@dataclass(frozen=True)
class AiResult:
    data: Any  # parsed JSON, None when the answer was not JSON; untrusted until validated
    text: str
    model: str
    provider: str
    usage: dict[str, Any] = field(default_factory=dict)
    cost_usd: float | None = None
    latency_ms: int = 0
    num_turns: int | None = None


@dataclass(frozen=True)
class ProviderCaps:
    """What an adapter can do (see the module docstring)."""

    native_schema: bool  # enforces the JSON schema itself
    supports_images: bool  # can read keyframe images
    supports_system_prompt: bool  # has a separate system prompt
    max_prompt_bytes: int | None  # ceiling on the prompt, None = no known ceiling


# What an adapter that declares nothing may be trusted with.
DEFAULT_CAPS = ProviderCaps(
    native_schema=False,
    supports_images=False,
    supports_system_prompt=False,
    max_prompt_bytes=None,
)


@runtime_checkable
class AiProvider(Protocol):
    provider: str

    @property
    def model(self) -> str: ...

    def complete_json(self, request: AiRequest) -> AiResult: ...


@dataclass(frozen=True)
class HealthResult:
    """What `healthcheck()` found: `ok`, a plain Vietnamese `detail` for the owner and the
    tool's `version` when it said one. A health check never spends a model call."""

    ok: bool
    detail: str
    version: str | None = None


def healthcheck_of(provider: AiProvider) -> HealthResult:
    """`provider.healthcheck()` when the adapter has one (it is not part of the protocol, so
    older fakes still satisfy it), else a "not supported" result."""
    check = getattr(provider, "healthcheck", None)
    if callable(check):
        result = check()
        if isinstance(result, HealthResult):
            return result
    return HealthResult(ok=False, detail="Nhà cung cấp này chưa hỗ trợ kiểm tra kết nối.")


def caps_of(provider: AiProvider) -> ProviderCaps:
    """The capabilities `provider` declares in a `caps` attribute, else `DEFAULT_CAPS`."""
    caps = getattr(provider, "caps", None)
    return caps if isinstance(caps, ProviderCaps) else DEFAULT_CAPS
