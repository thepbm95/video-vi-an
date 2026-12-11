"""Serves the built web UI (a Next static export with `trailingSlash`) from the API at `/`.

Installed as the router's *default* app, so it only sees requests no API route matched: `/api/...`
keeps its JSON 404 (unknown API paths are handed straight back), and unsafe methods on unknown
paths are not answered with pages. The pages hold no data (they call `/api`, which keeps its own
authentication), so they are public. Only regular files below the web root are served; any path
that is not made of plain segments is a 404.

Dynamic routes (`/jobs/<id>/`, `/sources/<id>/`) are exported as one placeholder
page (`<section>/preview/index.html`); any id-shaped segment gets that page.
"""

import re
from pathlib import Path
from urllib.parse import quote

from fastapi import FastAPI
from starlette.responses import FileResponse, RedirectResponse, Response
from starlette.types import ASGIApp, Receive, Scope, Send

from vian_studio.api.errors import error_response

DYNAMIC_SECTIONS = frozenset({"jobs", "sources"})
PLACEHOLDER = "preview"
_SEGMENT = re.compile(r"[A-Za-z0-9._~+@%=,\[\]-]{1,200}")
_DYNAMIC_ID = re.compile(r"[A-Za-z0-9_-]{1,128}")

IMMUTABLE = "public, max-age=31536000, immutable"
REVALIDATE = "no-cache"
# The static export hydrates with inline scripts and styles; everything else stays same-origin
# (`/api` calls, media streamed from `/api/media`, blob: previews).
CONTENT_SECURITY_POLICY = (
    "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data: blob:; media-src 'self' blob:; font-src 'self' data:; "
    "connect-src 'self'; object-src 'none'; base-uri 'self'; form-action 'self'; "
    "frame-ancestors 'none'"
)
CONTENT_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".txt": "text/plain; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".mjs": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".json": "application/json",
    ".svg": "image/svg+xml",
    ".ico": "image/x-icon",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".gif": "image/gif",
    ".ttf": "font/ttf",
    ".woff": "font/woff",
    ".woff2": "font/woff2",
    ".webmanifest": "application/manifest+json",
}


def _segments(path: str) -> list[str] | None:
    """The plain segments of `path`, or None for anything unusual (`..`, backslash, drive, NUL,
    empty segment, ...)."""
    if not path.startswith("/"):
        return None
    parts = path[1:].split("/")
    if parts and parts[-1] == "":  # trailing slash
        parts.pop()
    for part in parts:
        # No dotfiles (`.env`, `.git`), and no trailing dot (Windows would map it to another name).
        if part.startswith(".") or part.endswith(".") or _SEGMENT.fullmatch(part) is None:
            return None
    return parts


class WebStatic:
    def __init__(self, root: Path, fallback: ASGIApp) -> None:
        self.root = root.resolve()
        self.fallback = fallback

    def _file(self, relative: str) -> Path | None:
        """A regular build file below the web root, else None. Only known file types are served,
        and only under the exact spelling on disk (a case-insensitive file system or an 8.3 alias
        must not reach a file by another name), after resolving links."""
        try:
            candidate = (self.root / relative).resolve()
            if (
                candidate.suffix.lower() in CONTENT_TYPES
                and candidate.is_relative_to(self.root)
                and candidate.relative_to(self.root).as_posix() == relative
                and candidate.is_file()
            ):
                return candidate
        except (OSError, ValueError):
            pass
        return None

    def _page_for(self, parts: list[str]) -> tuple[Path | None, bool]:
        """(file to serve, needs-trailing-slash-redirect-if-missing) for a request's segments."""
        relative = "/".join(parts)
        if not parts:
            return self._file("index.html"), False
        exact = self._file(relative)
        if exact is not None:
            return exact, False
        page = self._file(f"{relative}/index.html")
        if page is None and len(parts) == 2 and parts[0] in DYNAMIC_SECTIONS:
            if _DYNAMIC_ID.fullmatch(parts[1]):
                page = self._file(f"{parts[0]}/{PLACEHOLDER}/index.html")
        return page, page is not None

    def _respond(self, file: Path, status: int = 200) -> FileResponse:
        in_static = file.is_relative_to(self.root / "_next" / "static")
        return FileResponse(
            file,
            status_code=status,
            media_type=CONTENT_TYPES.get(file.suffix.lower(), "application/octet-stream"),
            headers={
                "Cache-Control": IMMUTABLE if in_static else REVALIDATE,
                "Content-Security-Policy": CONTENT_SECURITY_POLICY,
            },
        )

    def _not_found(self) -> Response:
        page = self._file("404.html")
        if page is None:
            return Response(b"Not found", status_code=404, media_type="text/plain")
        return self._respond(page, status=404)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        path = str(scope.get("path", ""))
        is_api = path == "/api" or path.startswith("/api/")
        if scope["type"] != "http" or is_api:
            await self.fallback(scope, receive, send)
            return
        if scope["method"] not in {"GET", "HEAD"}:
            parts = _segments(path)
            if parts is not None and self._page_for(parts)[0] is not None:
                refusal = error_response(
                    405,
                    "method_not_allowed",
                    "Trang này chỉ nhận GET.",
                    headers={"Allow": "GET, HEAD"},
                )
                await refusal(scope, receive, send)
                return
            await self.fallback(scope, receive, send)
            return
        response = self._answer(path, scope.get("query_string", b"").decode("latin-1"))
        await response(scope, receive, send)

    def _answer(self, path: str, query: str) -> Response:
        parts = _segments(path)
        if parts is None:
            return self._not_found()
        page, directory_like = self._page_for(parts)
        if page is None:
            return self._not_found()
        if directory_like and parts and not path.endswith("/"):
            target = "/" + quote("/".join(parts)) + "/"
            return RedirectResponse(f"{target}?{query}" if query else target, status_code=308)
        return self._respond(page)


def install_web_ui(app: FastAPI, web_root: Path) -> bool:
    """Serve `web_root` at `/` when it holds a build (an `index.html`); False when it does not."""
    if not (web_root / "index.html").is_file():
        return False
    app.router.default = WebStatic(web_root, app.router.default)
    return True
