"""Lệnh bảo trì `rescan_library --only edge-dark`: đo và ghi `extracted_meta["edge_dark"]`
cho các nguồn đã nhập trước khi lúc nhập có đo (xem `rendering/edge_black.py`).

Mỗi nguồn có file được đo lại từ file gốc (ffprobe lấy độ dài, rồi hai lần đọc độ sáng ở hai mép).
Lỗi đo của một nguồn chỉ được báo và bỏ qua, không dừng cả lệnh.
"""

from collections.abc import Callable

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from vian_studio.config import Settings, resolve_under_data_root
from vian_studio.domain.errors import VianError
from vian_studio.media.analysis_service import store_edge_dark
from vian_studio.media.ffmpeg import FfmpegTools, resolve_tools
from vian_studio.media.probe import MediaProbe
from vian_studio.models import SourceVideo
from vian_studio.rendering.edge_black import edge_dark_bounds, measure_edge_dark


def needs_edge_dark(source_video: SourceVideo, *, only_missing: bool) -> bool:
    """True when the source should be measured: every one, or only those without a record."""
    return not only_missing or edge_dark_bounds(source_video) is None


def run_edge_dark_backfill(
    settings: Settings,
    *,
    factory: sessionmaker[Session],
    source_id: object | None = None,
    only_missing: bool = True,
    limit: int | None = None,
    dry_run: bool = False,
    tools: FfmpegTools | None = None,
    report: Callable[[str], None] = print,
) -> int:
    """Measure the sources with a stored file and record their edge dark runs. Returns 0."""
    with factory() as session:
        stmt = select(SourceVideo).where(SourceVideo.file_path.is_not(None))
        if source_id is not None:
            stmt = stmt.where(SourceVideo.id == source_id)
        targets = [
            (row.id, row.file_path)
            for row in session.scalars(stmt.order_by(SourceVideo.id))
            if row.file_path is not None and needs_edge_dark(row, only_missing=only_missing)
        ]
    if limit is not None:
        targets = targets[:limit]
    report(f"edge-dark: {len(targets)} nguồn cần đo")
    if dry_run or not targets:
        return 0

    tools = tools or resolve_tools(settings)
    probe = MediaProbe(tools)
    for index, (sid, relative) in enumerate(targets, start=1):
        try:
            path = resolve_under_data_root(relative, settings=settings)
            info = probe.probe(path)
            dark = measure_edge_dark(tools.ffmpeg, path, info.video_duration_ms or info.duration_ms)
            if dark is None:
                report(f"{index}/{len(targets)} {sid}: không đo được mép, bỏ qua")
                continue
            store_edge_dark(factory, sid, dark)
            report(f"{index}/{len(targets)} {sid}: {dark}")
        except (VianError, OSError) as exc:
            report(f"{index}/{len(targets)} {sid}: bỏ qua ({type(exc).__name__})")
    return 0
