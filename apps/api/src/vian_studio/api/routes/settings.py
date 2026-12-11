"""Read, validate and update the non-secret settings (Spec §13.6, §16). Secrets are never shown."""

import logging
from typing import Any, Literal

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict

from vian_studio.ai.base import healthcheck_of, provider_is_experimental, provider_label
from vian_studio.ai.factory import build_provider, effective_ai_provider
from vian_studio.api.app_settings import (
    EDITABLE,
    effective_settings,
    secrets_configured,
    stored_overrides,
    validate_values,
)
from vian_studio.api.dependencies import AuditDep, FactoryDep, PrincipalDep, SettingsDep
from vian_studio.api.errors import ApiError
from vian_studio.repositories import SettingRepository

router = APIRouter(tags=["settings"])
log = logging.getLogger(__name__)

NO_IMAGES_NOTE = "Nhà cung cấp này không đọc được ảnh nên chất lượng có thể thấp hơn."


class SettingsOut(BaseModel):
    effective: dict[str, Any]
    overrides: dict[str, Any]
    editable: list[str]
    # Which secrets are configured in the environment; their values are never returned.
    secrets_configured: dict[str, bool]


class SettingsIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    values: dict[str, Any]


class SettingError(BaseModel):
    key: str
    message: str


class ValidationOut(BaseModel):
    valid: bool
    errors: list[SettingError]
    normalized: dict[str, Any]


class AiHealthOut(BaseModel):
    """What the "Kiểm tra kết nối" button shows. A health check never spends a model call."""

    provider: str
    label: str  # "Claude", "Codex", "Antigravity"
    experimental: bool  # the UI adds "thử nghiệm"
    ok: bool
    detail: str  # plain Vietnamese for the owner
    version: str | None = None
    supports_images: bool
    note: str | None = None  # e.g. quality may be lower when the provider cannot read images


def _view(settings: SettingsDep, factory: FactoryDep) -> SettingsOut:
    overrides = stored_overrides(factory)
    return SettingsOut(
        effective=effective_settings(settings, overrides),
        overrides=overrides,
        editable=sorted(EDITABLE),
        secrets_configured=secrets_configured(settings),
    )


@router.get("/settings", response_model=SettingsOut)
def get_settings_view(settings: SettingsDep, factory: FactoryDep) -> SettingsOut:
    return _view(settings, factory)


@router.get("/settings/ai/health", response_model=AiHealthOut)
def get_ai_health(
    settings: SettingsDep,
    factory: FactoryDep,
    provider: Literal["claude", "codex", "agy"] | None = None,
) -> AiHealthOut:
    """Is the AI tool there, which version, logged in? `provider` defaults to the one in force.
    Runs the adapter's `healthcheck()` (version / login only), in the request's worker thread."""
    name = provider or effective_ai_provider(factory, settings)
    label = provider_label(name)
    experimental = provider_is_experimental(name)
    supports_images = True
    note: str | None = None
    try:
        adapter = build_provider(settings.model_copy(update={"ai_provider": name}), role="planner")
        result = healthcheck_of(adapter)
        caps = getattr(adapter, "caps", None)
        supports_images = bool(getattr(caps, "supports_images", True))
    except Exception as exc:  # the owner gets a plain sentence; details stay in the log
        log.warning("ai health check of %s failed: %s", name, type(exc).__name__)
        return AiHealthOut(
            provider=name,
            label=label,
            experimental=experimental,
            ok=False,
            detail=f"Chưa kiểm tra được {label}. Hãy thử lại sau ít phút.",
            supports_images=supports_images,
        )
    if not supports_images:
        note = NO_IMAGES_NOTE
    return AiHealthOut(
        provider=name,
        label=label,
        experimental=experimental,
        ok=result.ok,
        detail=result.detail,
        version=result.version,
        supports_images=supports_images,
        note=note,
    )


@router.post("/settings/validate", response_model=ValidationOut)
def validate_settings(body: SettingsIn) -> ValidationOut:
    normalized, errors = validate_values(body.values)
    return ValidationOut(
        valid=not errors,
        errors=[SettingError(**e) for e in errors],
        normalized=normalized,
    )


@router.put("/settings", response_model=SettingsOut)
def update_settings(
    body: SettingsIn,
    settings: SettingsDep,
    factory: FactoryDep,
    audit: AuditDep,
    who: PrincipalDep,
) -> SettingsOut:
    normalized, errors = validate_values(body.values)
    if errors:
        raise ApiError(
            422, "invalid_settings", "Thiết lập không hợp lệ.", details=[dict(e) for e in errors]
        )
    with factory() as session:
        repo = SettingRepository(session)
        for key, value in normalized.items():
            repo.set(key, value)
        audit.record(
            who, "settings.update", "settings", None, {"values": normalized}, session=session
        )
        session.commit()
    return _view(settings, factory)
