"""Local authentication: name-only login, signed session cookie, CSRF token.

Scheme (documented here because the frontend depends on it):

- `POST /api/auth/login {display_name}` answers with a session cookie `vian_session`
  (HttpOnly, SameSite=Strict, Path=/, `Secure` on https or `cookie_secure=always`).
  The cookie is `v1.<base64url json>.<base64url HMAC-SHA256>` signed with the per-process
  secret; it carries the session id, the reviewer id, the display name and the expiry. Logout
  revokes the session id in memory for the life of the process (it would expire anyway).
- The reviewer id is `uuid5(namespace, casefolded display name)`: one stable `str(uuid)` per
  person, stored in `approved_by` / `reviewer` / audit rows.
- CSRF: every request with an unsafe method (anything but GET/HEAD/OPTIONS) must send the header
  `X-CSRF-Token` with the token returned by login / `GET /api/session`. The token is
  `HMAC(secret, "csrf:" + session id)` (a synchronizer token bound to the session, nothing extra
  stored). The `Origin` header of unsafe requests, when present, must be this host or an allowed
  CORS origin.
- Default deny: `AuthMiddleware` answers 401 to every `/api` path except `PUBLIC_PATHS` without a
  valid session, including paths that do not exist.
- The app only answers this computer: it refuses to start unless `VIAN_HOST` is a loopback
  address, and `SecurityMiddleware` refuses every other peer. The secret is random per process
  and never configured, so every session ends when the server restarts. Nothing is written to
  disk.
"""

import base64
import binascii
import hashlib
import hmac
import json
import secrets
import threading
import time
import unicodedata
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Annotated, Literal
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, Field
from starlette.requests import Request as StarletteRequest
from starlette.types import ASGIApp, Receive, Scope, Send

from vian_studio.api.audit import AuditService
from vian_studio.api.errors import ApiError, error_response
from vian_studio.api.hosts import build_allowed_hosts, normalize_host
from vian_studio.api.net import is_loopback_host
from vian_studio.config import Settings
from vian_studio.domain.errors import VianError

COOKIE_NAME = "vian_session"
CSRF_HEADER = "X-CSRF-Token"
MAX_NAME_CHARS = 80
USER_NAMESPACE = uuid.UUID("5d1c0c0e-6f7a-4c53-9f0e-7a8a7c0b7a11")
SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
PUBLIC_PATHS = frozenset({"/api/health", "/api/session", "/api/auth/login"})
_COOKIE_VERSION = "v1"


class ConfigurationError(VianError):
    """The settings are unsafe; the app refuses to start."""


@dataclass(frozen=True)
class Principal:
    """The signed-in person. `user_id` is the reviewer identity (`str(user_id)` in the DB)."""

    session_id: uuid.UUID
    user_id: uuid.UUID
    display_name: str
    expires_at: int


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def normalize_display_name(raw: str) -> str:
    """NFC, control characters dropped, whitespace collapsed; may be empty."""
    text = unicodedata.normalize("NFC", raw)
    text = "".join(ch if ch.isprintable() or ch.isspace() else " " for ch in text)
    return " ".join(text.split())


def user_id_for(display_name: str) -> uuid.UUID:
    return uuid.uuid5(USER_NAMESPACE, display_name.casefold())


@dataclass
class AuthConfig:
    secret: str
    session_ttl_s: int
    cookie_secure: Literal["auto", "always", "never"]
    allowed_origins: frozenset[str]
    # Host names (no port) the app answers to; an Origin on any other host is refused.
    allowed_hosts: frozenset[str] = frozenset()
    wall_clock: Callable[[], float] = time.time
    # Logged-out session ids -> their expiry, for the life of this process.
    _revoked: dict[str, int] = field(default_factory=dict)
    _revoked_lock: threading.Lock = field(default_factory=threading.Lock)

    # ------------------------------------------------------------------ cookie
    def _sign(self, payload: str) -> str:
        key = hmac.new(self.secret.encode(), b"cookie:", hashlib.sha256).digest()
        mac = hmac.new(key, payload.encode("ascii"), hashlib.sha256).digest()
        return _b64(mac)

    def issue(self, display_name: str) -> tuple[Principal, str]:
        now = int(self.wall_clock())
        principal = Principal(
            session_id=uuid.uuid4(),
            user_id=user_id_for(display_name),
            display_name=display_name,
            expires_at=now + self.session_ttl_s,
        )
        body = json.dumps(
            {
                "sid": str(principal.session_id),
                "uid": str(principal.user_id),
                "name": principal.display_name,
                "exp": principal.expires_at,
            },
            separators=(",", ":"),
            ensure_ascii=False,
        )
        payload = _b64(body.encode("utf-8"))
        return principal, f"{_COOKIE_VERSION}.{payload}.{self._sign(payload)}"

    def authenticate(self, cookie: str | None) -> Principal | None:
        if not cookie or not cookie.isascii():
            return None  # our cookies are pure ASCII: anything else is not a session
        parts = cookie.split(".")
        if len(parts) != 3 or parts[0] != _COOKIE_VERSION:
            return None
        _, payload, signature = parts
        if not hmac.compare_digest(self._sign(payload).encode(), signature.encode()):
            return None
        try:
            data = json.loads(_unb64(payload).decode("utf-8"))
            principal = Principal(
                session_id=uuid.UUID(str(data["sid"])),
                user_id=uuid.UUID(str(data["uid"])),
                display_name=str(data["name"]),
                expires_at=int(data["exp"]),
            )
        except (ValueError, KeyError, TypeError, binascii.Error, json.JSONDecodeError):
            return None
        if principal.expires_at <= int(self.wall_clock()):
            return None
        with self._revoked_lock:
            if str(principal.session_id) in self._revoked:
                return None
        return principal

    def revoke(self, principal: Principal) -> None:
        """Log one session out; expired ids are dropped (their cookies fail on expiry anyway)."""
        now = int(self.wall_clock())
        with self._revoked_lock:
            self._revoked = {sid: exp for sid, exp in self._revoked.items() if exp > now}
            self._revoked[str(principal.session_id)] = principal.expires_at

    # ------------------------------------------------------------------ csrf
    def csrf_token(self, principal: Principal) -> str:
        mac = hmac.new(
            self.secret.encode(), b"csrf:" + str(principal.session_id).encode(), hashlib.sha256
        )
        return _b64(mac.digest())

    def csrf_ok(self, principal: Principal, supplied: str | None) -> bool:
        if not supplied:
            return False
        # bytes, not str: compare_digest raises TypeError on non-ASCII str
        return hmac.compare_digest(self.csrf_token(principal).encode(), supplied.encode("utf-8"))

    def cookie_is_secure(self, request: Request) -> bool:
        if self.cookie_secure == "always":
            return True
        if self.cookie_secure == "never":
            return False
        return request.url.scheme == "https"


def _origin(value: str) -> str:
    parts = urlsplit(value)
    return f"{parts.scheme}://{parts.netloc}".lower() if parts.scheme and parts.netloc else ""


def build_auth_config(settings: Settings) -> AuthConfig:
    """Validate the settings and build the auth state."""
    if not is_loopback_host(settings.host):
        raise ConfigurationError(
            f"VIAN_HOST={settings.host!r} is reachable from other computers. The studio only "
            "answers this computer and has no PIN: set VIAN_HOST=127.0.0.1."
        )
    origins = []
    for raw in settings.cors_allowed_origins:
        normalized = _origin(raw.strip())
        if raw.strip() == "*" or not normalized or "*" in raw:
            raise ConfigurationError(
                f"cors_allowed_origins must list explicit origins, not {raw!r}: a wildcard "
                "cannot be combined with credentials"
            )
        origins.append(normalized)
    config = AuthConfig(
        secret=secrets.token_urlsafe(48),  # per process: sessions end with the process
        session_ttl_s=settings.session_ttl_s,
        cookie_secure=settings.cookie_secure,
        allowed_origins=frozenset(origins),
        allowed_hosts=build_allowed_hosts(settings),
    )
    return config


# ---------------------------------------------------------------------- middleware


class AuthMiddleware:
    """Pure ASGI default-deny gate: session, CSRF and Origin checks before any route runs."""

    def __init__(self, app: ASGIApp, config: AuthConfig) -> None:
        self.app = app
        self.config = config

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or not str(scope["path"]).startswith("/api"):
            await self.app(scope, receive, send)
            return
        request = StarletteRequest(scope)
        principal = self.config.authenticate(request.cookies.get(COOKIE_NAME))
        scope.setdefault("state", {})["principal"] = principal
        unsafe = scope["method"] not in SAFE_METHODS
        if unsafe and not self._origin_ok(request):
            await self._refuse(
                scope,
                receive,
                send,
                403,
                "origin_not_allowed",
                "Nguồn gửi yêu cầu không được phép.",
            )
            return
        if scope["path"] in PUBLIC_PATHS:
            await self.app(scope, receive, send)
            return
        if principal is None:
            await self._refuse(scope, receive, send, 401, "not_authenticated", "Cần đăng nhập.")
            return
        if unsafe and not self.config.csrf_ok(principal, request.headers.get(CSRF_HEADER)):
            await self._refuse(scope, receive, send, 403, "csrf_failed", "Thiếu hoặc sai mã CSRF.")
            return
        await self.app(scope, receive, send)

    def _origin_ok(self, request: StarletteRequest) -> bool:
        origin = request.headers.get("origin")
        if origin is None:
            return True
        normalized = _origin(origin)
        if not normalized:
            return False
        if normalized in self.config.allowed_origins:
            return True
        host = request.headers.get("host", "")
        if normalize_host(host) not in self.config.allowed_hosts:
            return False  # a Host outside the allow-list never counts as "our own" origin
        own = f"{request.url.scheme}://{host}".lower()
        return normalized == own

    @staticmethod
    async def _refuse(
        scope: Scope, receive: Receive, send: Send, status: int, code: str, message: str
    ) -> None:
        await error_response(status, code, message)(scope, receive, send)


# ---------------------------------------------------------------------- routes

router = APIRouter(tags=["auth"])


class LoginIn(BaseModel):
    display_name: str = Field(min_length=1, max_length=200)


class SessionOut(BaseModel):
    authenticated: bool
    user_id: str | None = None
    display_name: str | None = None
    csrf_token: str | None = None
    expires_at: datetime | None = None


class OkOut(BaseModel):
    ok: bool = True


def _config(request: Request) -> AuthConfig:
    config: AuthConfig = request.app.state.auth
    return config


def _audit(request: Request) -> AuditService:
    from vian_studio.api.dependencies import ensure_session_factory

    return AuditService(ensure_session_factory(request.app))


def session_out(config: AuthConfig, principal: Principal | None) -> SessionOut:
    base = SessionOut(
        authenticated=principal is not None,
    )
    if principal is not None:
        base.user_id = str(principal.user_id)
        base.display_name = principal.display_name
        base.csrf_token = config.csrf_token(principal)
        base.expires_at = datetime.fromtimestamp(principal.expires_at, tz=UTC)
    return base


ConfigDep = Annotated[AuthConfig, Depends(_config)]


@router.get("/session", response_model=SessionOut)
def get_session(request: Request, config: ConfigDep) -> SessionOut:
    return session_out(config, getattr(request.state, "principal", None))


@router.post("/auth/login", response_model=SessionOut)
def login(body: LoginIn, request: Request, response: Response, config: ConfigDep) -> SessionOut:
    name = normalize_display_name(body.display_name)
    if not name or len(name) > MAX_NAME_CHARS:
        raise ApiError(422, "invalid_name", f"Tên hiển thị cần từ 1 đến {MAX_NAME_CHARS} ký tự.")
    principal, cookie = config.issue(name)
    response.set_cookie(
        COOKIE_NAME,
        cookie,
        max_age=config.session_ttl_s,
        httponly=True,
        samesite="strict",
        secure=config.cookie_is_secure(request),
        path="/",
    )
    _audit(request).record(principal, "auth.login", "session", principal.session_id)
    return session_out(config, principal)


@router.post("/auth/logout", response_model=OkOut)
def logout(request: Request, response: Response, config: ConfigDep) -> OkOut:
    principal: Principal | None = getattr(request.state, "principal", None)
    if principal is not None:
        config.revoke(principal)
        _audit(request).record(principal, "auth.logout", "session", principal.session_id)
    response.delete_cookie(COOKIE_NAME, path="/", httponly=True, samesite="strict")
    return OkOut()
