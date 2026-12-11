"""Read, validate and update the non-secret settings (Spec §13.6, §16). Secrets are never shown."""

from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict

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
