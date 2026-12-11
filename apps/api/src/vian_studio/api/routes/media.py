"""`GET /api/media/{asset_id}`: stream registered media with byte-range support."""

from collections.abc import Iterator
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Header, Request
from fastapi.responses import Response, StreamingResponse

from vian_studio.api.dependencies import FactoryDep, SettingsDep
from vian_studio.api.errors import not_found
from vian_studio.api.media import MediaFile, RangeNotSatisfiable, parse_range, resolve_asset

router = APIRouter(tags=["media"])

CHUNK_BYTES = 64 * 1024
_CACHE = "private, max-age=0, must-revalidate"


def _iter_range(path: Path, start: int, length: int) -> Iterator[bytes]:
    remaining = length
    with path.open("rb") as handle:
        handle.seek(start)
        while remaining > 0:
            chunk = handle.read(min(CHUNK_BYTES, remaining))
            if not chunk:
                break
            remaining -= len(chunk)
            yield chunk


def _headers(media: MediaFile, length: int) -> dict[str, str]:
    return {
        "Accept-Ranges": "bytes",
        "Content-Length": str(length),
        "ETag": media.etag,
        "Cache-Control": _CACHE,
        "Content-Disposition": "inline",
        # the dev frontend (another port of the same site) embeds the video in <video>
        "Cross-Origin-Resource-Policy": "same-site",
    }


@router.head("/media/{asset_id}", include_in_schema=False, response_class=Response)
@router.get(
    "/media/{asset_id}",
    response_class=Response,
    responses={
        200: {"content": {"application/octet-stream": {}}, "description": "The whole file"},
        206: {"content": {"application/octet-stream": {}}, "description": "One byte range"},
        416: {"description": "Range not satisfiable"},
    },
    summary="Stream a registered media file",
)
def get_media(
    asset_id: str,
    request: Request,
    factory: FactoryDep,
    settings: SettingsDep,
    range_header: Annotated[str | None, Header(alias="Range")] = None,
    if_range: Annotated[str | None, Header(alias="If-Range")] = None,
) -> Response:
    media = resolve_asset(factory, settings, asset_id)
    if media is None:
        raise not_found("tệp")
    if if_range is not None and if_range.strip() != media.etag:
        range_header = None  # the validator no longer matches: send the whole file
    try:
        byte_range = parse_range(range_header, media.size)
    except (RangeNotSatisfiable, ValueError):  # ValueError: a digit `int()` refuses
        return Response(
            status_code=416,
            headers={"Content-Range": f"bytes */{media.size}", "Accept-Ranges": "bytes"},
        )
    start, end = byte_range if byte_range is not None else (0, media.size - 1)
    length = end - start + 1 if media.size else 0
    headers = _headers(media, length)
    status = 200
    if byte_range is not None:
        status = 206
        headers["Content-Range"] = f"bytes {start}-{end}/{media.size}"
    if request.method == "HEAD":
        return Response(status_code=status, media_type=media.content_type, headers=headers)
    return StreamingResponse(
        _iter_range(media.path, start, length),
        status_code=status,
        media_type=media.content_type,
        headers=headers,
    )
