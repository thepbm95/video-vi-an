from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.routing import APIRoute
from sqlalchemy.orm import Session, sessionmaker

from vian_studio.api import auth
from vian_studio.api.errors import install_error_handlers
from vian_studio.api.routes import install_routes
from vian_studio.api.security import SecurityMiddleware
from vian_studio.api.web_static import install_web_ui
from vian_studio.config import Settings, get_settings, resolve_web_root
from vian_studio.jobs.runner import register_settings_secrets


def operation_id(route: APIRoute) -> str:
    """Readable, unique operation ids for the generated frontend client (`sources_list_sources`)."""
    return f"{route.tags[0]}_{route.name}" if route.tags else route.name


def create_app(
    settings: Settings | None = None, *, session_factory: sessionmaker[Session] | None = None
) -> FastAPI:
    """The API. Refuses to start (`ConfigurationError`) when `VIAN_HOST` is not a loopback
    address. `session_factory` lets tests use their own database."""
    active = settings or get_settings()
    config = auth.build_auth_config(active)
    register_settings_secrets(active)  # literal secret values never reach errors or audit
    # No interactive docs and no public schema: the contract is the committed openapi.json.
    app = FastAPI(
        title="Vị An AI Video Studio",
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        generate_unique_id_function=operation_id,
    )
    app.state.settings = active
    app.state.auth = config
    app.state.session_factory = session_factory
    install_error_handlers(app)

    @app.get("/api/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    app.include_router(auth.router, prefix="/api")
    install_routes(app)
    # The built web UI at `/` (skipped silently when there is no build: API-only use).
    install_web_ui(app, resolve_web_root(active))

    # Innermost first: authentication, CORS (explicit origins only), then host/headers.
    app.add_middleware(auth.AuthMiddleware, config=config)
    if config.allowed_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=sorted(config.allowed_origins),
            allow_credentials=True,
            allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
            allow_headers=["Content-Type", auth.CSRF_HEADER, "Range"],
            expose_headers=["Content-Range", "Accept-Ranges", "Content-Length"],
        )
    # Always on: only this computer, only the allowed Host names.
    app.add_middleware(SecurityMiddleware, allowed_hosts=config.allowed_hosts)
    return app
