"""Picks the AI adapter named by `Settings.ai_provider`.

`build_provider(settings, role)` is the one place that turns configuration into a provider. A
role ("planner" for concepts/timelines, "qc" for editorial QC) lets an adapter pick a model per
job. Adapters register a builder in `_BUILDERS`; names without an adapter yet fail with
`ProviderMissing`, a terminal error with a plain Vietnamese message.
"""

from collections.abc import Callable
from typing import Literal

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from vian_studio.ai.base import AiProvider, ProviderMissing
from vian_studio.config import Settings
from vian_studio.models import Setting

Role = Literal["planner", "qc"]
ProviderBuilder = Callable[[Settings, Role], AiProvider]


def _build_claude(settings: Settings, role: Role) -> AiProvider:
    from vian_studio.ai.claude_cli import ClaudeCliClient

    return ClaudeCliClient(settings)


def _build_codex(settings: Settings, role: Role) -> AiProvider:
    from vian_studio.ai.codex_cli import CodexCliClient

    return CodexCliClient(settings, role)


def _build_agy(settings: Settings, role: Role) -> AiProvider:
    from vian_studio.ai.agy_cli import AgyCliClient

    return AgyCliClient(settings, role)


_BUILDERS: dict[str, ProviderBuilder] = {
    "claude": _build_claude,
    "codex": _build_codex,
    "agy": _build_agy,
}


def register_provider(name: str, builder: ProviderBuilder) -> None:
    """Make `name` (a value of `Settings.ai_provider`) build its adapter with `builder`."""
    _BUILDERS[name] = builder


def effective_ai_provider(factory: sessionmaker[Session], settings: Settings) -> str:
    """The provider in force: the owner's stored pick (`PUT /api/settings`, key `ai_provider`),
    else the environment's. A stored value that names no known provider is ignored."""
    with factory() as session:
        stored = session.scalar(select(Setting.value).where(Setting.key == "ai_provider"))
    if isinstance(stored, str) and stored in _BUILDERS:
        return stored
    return settings.ai_provider


def settings_with_ai_provider(settings: Settings, factory: sessionmaker[Session]) -> Settings:
    """`settings` as a job should see them: the stored provider pick applied. The same object when
    nothing changes; the original is never mutated."""
    provider = effective_ai_provider(factory, settings)
    if provider == settings.ai_provider:
        return settings
    return settings.model_copy(update={"ai_provider": provider})


def build_provider(settings: Settings, role: Role = "planner") -> AiProvider:
    builder = _BUILDERS.get(settings.ai_provider)
    if builder is None:
        raise ProviderMissing(
            f"Nhà cung cấp AI '{settings.ai_provider}' chưa được cài đặt. "
            "Đổi VIAN_AI_PROVIDER về claude hoặc chờ bản có hỗ trợ."
        )
    return builder(settings, role)
