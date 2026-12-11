"""FastAPI dependencies: settings, database sessions, the signed-in person, services.

Everything a route needs comes from `app.state`, so tests build an app with their own settings
and session factory (`create_app(settings, session_factory=...)`) or override a dependency in
`app.dependency_overrides`.
"""

from typing import Annotated

from fastapi import Depends, FastAPI, Request
from sqlalchemy.orm import Session, sessionmaker

from vian_studio.ai.base import AiProvider, ProviderMissing
from vian_studio.ai.factory import build_provider, settings_with_ai_provider
from vian_studio.api.audit import AuditService
from vian_studio.api.auth import Principal
from vian_studio.api.errors import ApiError
from vian_studio.brand.evidence import EvidenceResolver
from vian_studio.config import Settings
from vian_studio.db import create_db_engine, session_factory
from vian_studio.domain.errors import IntelligenceDependencyError
from vian_studio.intelligence.indexing import build_adapters
from vian_studio.intelligence.scene_search import SceneSearchService
from vian_studio.reviews.service import ReviewService


def ensure_session_factory(app: FastAPI) -> sessionmaker[Session]:
    """The app's session factory; the engine is created on first use (not at import time)."""
    factory: sessionmaker[Session] | None = getattr(app.state, "session_factory", None)
    if factory is None:
        settings: Settings = app.state.settings
        factory = session_factory(settings, engine=create_db_engine(settings))
        app.state.session_factory = factory
    return factory


def get_settings(request: Request) -> Settings:
    settings: Settings = request.app.state.settings
    return settings


def get_session_factory(request: Request) -> sessionmaker[Session]:
    return ensure_session_factory(request.app)


def get_principal(request: Request) -> Principal:
    """The authenticated person (the middleware already refused anonymous requests)."""
    principal: Principal | None = getattr(request.state, "principal", None)
    if principal is None:
        raise ApiError(401, "not_authenticated", "Cần đăng nhập.")
    return principal


SettingsDep = Annotated[Settings, Depends(get_settings)]
FactoryDep = Annotated[sessionmaker[Session], Depends(get_session_factory)]
PrincipalDep = Annotated[Principal, Depends(get_principal)]


def get_audit(factory: FactoryDep) -> AuditService:
    return AuditService(factory)


AuditDep = Annotated[AuditService, Depends(get_audit)]


def get_scene_search(settings: SettingsDep, factory: FactoryDep) -> SceneSearchService:
    """Scene search over the configured embedder. Embedding the query text is the one model call
    a request makes (a short text through an already loaded model); it needs the `ml` extra."""
    try:
        adapters = build_adapters(settings)
    except IntelligenceDependencyError as exc:
        raise ApiError(503, "search_unavailable", str(exc)) from exc
    if adapters is None:
        raise ApiError(
            503, "search_unavailable", "Tìm cảnh chưa bật: hãy cấu hình embedder_provider."
        )
    return SceneSearchService(settings, factory, adapters.embedder)


def get_resolver(settings: SettingsDep, factory: FactoryDep) -> EvidenceResolver:
    return EvidenceResolver(settings, factory)


ResolverDep = Annotated[EvidenceResolver, Depends(get_resolver)]


def get_review_service(
    factory: FactoryDep, audit: AuditDep, resolver: ResolverDep, settings: SettingsDep
) -> ReviewService:
    return ReviewService(
        factory, audit, resolver, allow_scene_reuse=settings.allow_consecutive_scene_reuse
    )


def get_ai_provider(settings: SettingsDep, factory: FactoryDep) -> AiProvider:
    """The AI adapter in force (the owner's stored pick, else the environment's), for a route that
    asks it something itself (3D suggestions, J3). Building it makes no call; tests override it."""
    try:
        return build_provider(settings_with_ai_provider(settings, factory), role="planner")
    except ProviderMissing as exc:
        raise ApiError(
            503, "ai_missing", "Chưa dùng được công cụ AI trên máy này. Hãy kiểm tra mục Cài đặt."
        ) from exc


SceneSearchDep = Annotated[SceneSearchService, Depends(get_scene_search)]
AiProviderDep = Annotated[AiProvider, Depends(get_ai_provider)]
ReviewsDep = Annotated[ReviewService, Depends(get_review_service)]
