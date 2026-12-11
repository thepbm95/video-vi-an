"""One stable error body for the whole API: `{"error": {"code": ..., "message": ...}}`."""

from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from vian_studio.domain.errors import NotFoundError, UnsafePathError


class ApiError(Exception):
    """Raised by routes and dependencies; rendered with the stable error body."""

    def __init__(
        self,
        status_code: int,
        code: str,
        message: str,
        *,
        headers: dict[str, str] | None = None,
        details: list[dict[str, Any]] | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.headers = headers or {}
        self.details = details


def error_response(
    status_code: int,
    code: str,
    message: str,
    *,
    headers: dict[str, str] | None = None,
    details: list[dict[str, Any]] | None = None,
) -> JSONResponse:
    body: dict[str, Any] = {"error": {"code": code, "message": message}}
    if details:
        body["error"]["details"] = details
    return JSONResponse(body, status_code=status_code, headers=headers)


def not_found(what: str) -> ApiError:
    return ApiError(404, "not_found", f"Không tìm thấy {what}.")


def conflict(code: str, message: str) -> ApiError:
    return ApiError(409, code, message)


async def _api_error(_request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, ApiError)
    return error_response(
        exc.status_code, exc.code, exc.message, headers=exc.headers, details=exc.details
    )


async def _http_error(_request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, StarletteHTTPException)
    code = "not_found" if exc.status_code == 404 else f"http_{exc.status_code}"
    message = str(exc.detail) if isinstance(exc, HTTPException) else "Yêu cầu không hợp lệ."
    return error_response(exc.status_code, code, message, headers=dict(exc.headers or {}))


async def _validation_error(_request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, RequestValidationError)
    # Only the location and message: pydantic's `input` would echo submitted values (a PIN).
    details = [
        {
            "loc": [str(part) for part in err["loc"]],
            "message": str(err["msg"]).removeprefix("Value error, "),
        }
        for err in exc.errors()[:20]
    ]
    return error_response(422, "validation_error", "Dữ liệu gửi lên không hợp lệ.", details=details)


async def _not_found(_request: Request, exc: Exception) -> JSONResponse:
    return error_response(404, "not_found", "Không tìm thấy dữ liệu.")


async def _unsafe_path(_request: Request, exc: Exception) -> JSONResponse:
    return error_response(404, "not_found", "Không tìm thấy dữ liệu.")


def install_error_handlers(app: FastAPI) -> None:
    app.add_exception_handler(ApiError, _api_error)
    app.add_exception_handler(StarletteHTTPException, _http_error)
    app.add_exception_handler(RequestValidationError, _validation_error)
    app.add_exception_handler(NotFoundError, _not_found)
    app.add_exception_handler(UnsafePathError, _unsafe_path)
