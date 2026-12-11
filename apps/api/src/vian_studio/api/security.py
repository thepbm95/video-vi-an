"""Host check (DNS-rebinding guard) and security headers for every response."""

import logging

from starlette.datastructures import MutableHeaders
from starlette.requests import Request
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from vian_studio.api.errors import error_response
from vian_studio.api.hosts import normalize_host
from vian_studio.api.net import is_loopback_host

logger = logging.getLogger(__name__)

SECURITY_HEADERS: tuple[tuple[str, str], ...] = (
    ("X-Content-Type-Options", "nosniff"),
    ("X-Frame-Options", "DENY"),
    ("Referrer-Policy", "no-referrer"),
    ("Content-Security-Policy", "default-src 'none'; frame-ancestors 'none'"),
    ("Cross-Origin-Resource-Policy", "same-origin"),
    ("Cache-Control", "no-store"),
)


def host_name(header: str) -> str:
    """The host of a Host header without its port (`[::1]:8000` -> `[::1]`)."""
    return normalize_host(header)


class SecurityMiddleware:
    """Outermost layer: refuses every peer that is not this computer and every Host outside
    `allowed_hosts`, and adds the security headers to every response, including refusals and
    errors. Headers a route already set (media `Cache-Control`) are kept. Neither check can be
    switched off: the app has no PIN and trusts only this machine."""

    def __init__(self, app: ASGIApp, *, allowed_hosts: frozenset[str]) -> None:
        self.app = app
        self.allowed_hosts = allowed_hosts

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        started = False

        async def send_with_headers(message: Message) -> None:
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
                headers = MutableHeaders(scope=message)
                for name, value in SECURITY_HEADERS:
                    if name not in headers:
                        headers[name] = value
            await send(message)

        # The app has no PIN: it trusts only peers on this machine. The socket peer is used;
        # `X-Forwarded-For` is ignored on purpose. A reverse proxy or tunnel on this machine
        # would make every visitor look local, so never put one in front of the app.
        client = scope.get("client")
        if client is None or not is_loopback_host(str(client[0])):
            refusal = error_response(
                403, "local_only", "Chế độ cục bộ chỉ nhận kết nối từ chính máy này."
            )
            await refusal(scope, receive, send_with_headers)
            return
        host = host_name(Request(scope).headers.get("host", ""))
        if host not in self.allowed_hosts:
            refusal = error_response(400, "invalid_host", "Địa chỉ truy cập không hợp lệ.")
            await refusal(scope, receive, send_with_headers)
            return
        try:
            await self.app(scope, receive, send_with_headers)
        except Exception:
            # Starlette's own 500 handler sits outside this middleware and would answer without
            # the security headers; answer here instead (nothing of the error reaches the client).
            logger.exception("unhandled error on %s %s", scope.get("method"), scope.get("path"))
            if started:
                raise  # the response is already on the wire: cannot replace it
            failure = error_response(500, "internal_error", "Đã xảy ra lỗi phía máy chủ.")
            await failure(scope, receive, send_with_headers)
