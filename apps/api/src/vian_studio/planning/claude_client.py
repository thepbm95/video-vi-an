"""Old home of the Claude Code CLI adapter, kept so existing imports keep working.

The adapter itself (`ClaudeCliClient`, `parse_cli_envelope`, the `Claude*Error` classes, the
limit/login parsing) now lives in `vian_studio.ai.claude_cli`; the provider-neutral contract in
`vian_studio.ai.base`. Everything here is the same object as there, not a copy, so patching a
name in this module does NOT change what the adapter does: patch `vian_studio.ai.claude_cli`.
`ClaudeClient`, `ClaudeRequest` and `ClaudeResult` are the old names of the neutral contract.
"""

from vian_studio.ai.base import (
    ACCOUNT_WAIT,
    LIMIT_FALLBACK_WAIT,
    AiProvider,
    AiRequest,
    AiResult,
)
from vian_studio.ai.claude_cli import (
    HEALTHCHECK_TIMEOUT_S,
    LIMIT_CLOCK_PAST_TOLERANCE,
    LIMIT_POLL_WAIT,
    LIMIT_RESET_MARGIN,
    OVERLOAD_WAIT,
    PROVIDER_CLI,
    PROVIDER_NAME,
    WAIT_GROUP,
    WINDOWS_ARGV_LIMIT,
    ClaudeCliClient,
    ClaudeCliMissingError,
    ClaudeNotLoggedInError,
    ClaudeOutputError,
    ClaudeProcessError,
    ClaudeRetryableError,
    ClaudeTerminalError,
    ClaudeTimeoutError,
    ClaudeUsageLimitError,
    ClaudeWaitError,
    _machine_zone,
    _parse_json_text,
    _zone,
    build_cli_env,
    image_listing,
    parse_cli_envelope,
    parse_limit_reset,
    prepare_images,
    resolve_cli_executable,
    usage_limit_retry_at,
)

ClaudeRequest = AiRequest
ClaudeResult = AiResult
ClaudeClient = AiProvider

__all__ = [
    "ACCOUNT_WAIT",
    "LIMIT_FALLBACK_WAIT",
    "ClaudeClient",
    "ClaudeRequest",
    "ClaudeResult",
    "PROVIDER_NAME",
    "PROVIDER_CLI",
    "HEALTHCHECK_TIMEOUT_S",
    "WINDOWS_ARGV_LIMIT",
    "LIMIT_RESET_MARGIN",
    "LIMIT_POLL_WAIT",
    "OVERLOAD_WAIT",
    "LIMIT_CLOCK_PAST_TOLERANCE",
    "WAIT_GROUP",
    "ClaudeRetryableError",
    "ClaudeWaitError",
    "ClaudeUsageLimitError",
    "ClaudeTimeoutError",
    "ClaudeProcessError",
    "ClaudeTerminalError",
    "ClaudeCliMissingError",
    "ClaudeNotLoggedInError",
    "ClaudeOutputError",
    "build_cli_env",
    "resolve_cli_executable",
    "image_listing",
    "prepare_images",
    "parse_cli_envelope",
    "parse_limit_reset",
    "usage_limit_retry_at",
    "ClaudeCliClient",
    "_machine_zone",
    "_zone",
    "_parse_json_text",
]
