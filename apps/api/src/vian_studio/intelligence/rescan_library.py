"""Lệnh bảo trì `quet-lai-kho`: quét lại OCR dày hơn + dò vùng (regions) cho cả kho cảnh.

Chạy bằng module (như các lệnh bảo trì khác của studio; repo không dùng `[project.scripts]`):
```powershell
uv run python -m vian_studio.intelligence.rescan_library `
  [--only ocr|regions|edge-dark|cut-profile] [--source ID] [--limit N] [--dry-run]
```

1. **OCR dày (`--only ocr`)**:
   - Chọn các cảnh hợp lệ (`eligible_scene_clause`) thuộc clip thật (`SourceVideo.origin IS NULL`;
     không đụng `animated` / `flow`).
   - Đọc nhiều khung mỗi cảnh (mặc định 1 khung/0,5 s, tối thiểu 3, tối đa 12) bằng ffmpeg từ file
     nguồn gốc (`source_videos.file_path`, fallback proxy `analysis.mp4`, rồi fallback keyframes).
     Đọc từ nguồn gốc giữ nguyên độ phân giải (vd 576x1024 thay vì proxy 270x480), giúp EasyOCR
     đọc được chữ tiếng Việt có dấu bị mờ/rớt trên keyframe nhỏ (như cảnh `ec69aefc`).
   - Ngưỡng tin cậy mặc định `0.2` (tham số `--ocr-min-confidence`, thấp hơn `ocr_min_confidence`
     0.3 của lúc nhập): EasyOCR tiếng Việt thường chấm 0.20-0.29 cho chữ phụ đề mảnh hoặc chữ có
     dấu trên nền món ăn, trong khi nhiễu kết cấu phần lớn dưới 0.20 và các bộ đọc phía sau
     (`heavy_text` đòi >= 3 từ hoặc >= 1,5% diện tích khung; `EvidenceResolver` khớp tên món) tự
     lọc chữ rác đơn lẻ.
   - Kết quả GỘP vào `Scene.ocr` theo định dạng span hiện có (`text`, `confidence`, `keyframe`,
     `box`, `model`, kèm `frame_size: [w, h]` và `frame_ms`). Không xoá span cũ trừ khi trùng
     (`normalize_text(text).casefold()`), khi trùng giữ span có `confidence` cao hơn (và không
     bao giờ ghi đè span đã được người duyệt `reviewed_by`). Lưu `frame_size` kèm span để
     `heavy_text` và `frame_boxes` (`span_frame_size`) biết đúng kích thước khung mà không cần
     ghi file ảnh thừa vào `data_root`.
   - Đánh dấu đã quét trong `Scene.quality_scores["ocr_rescan"]` (kèm `version`) và commit theo lô
     nhỏ (`--batch-size`, mặc định 5): dừng giữa chừng hay chạy lại không quét lại cảnh đã xong.

2. **Dò vùng (`--only regions`)**:
   - Gọi lại đúng `vian_studio.intelligence.regions_backfill.run_backfill`, hỗ trợ `--source`,
     `--limit`, `--dry-run`, `--only-missing` / `--no-only-missing`.

3. **Nhịp cảnh (`--only cut-profile`)**: đo `scenes.cut_profile` (chuyển động, đoạn yên/động
   tác/lia máy, mốc nên cắt; `intelligence/cut_profile.py`) từ proxy phân tích cho các cảnh chưa
   có, có phiên bản cũ, hoặc đo trước khi cảnh có vùng. Không cần ML, chỉ cần ffmpeg. Chạy sau
   bước vùng để `shot_size` có dữ liệu.

   `--only edge-dark` (đo mép tối của nguồn, `edge_dark_backfill.py`) chỉ chạy riêng, không nằm
   trong lần chạy mặc định (ocr, regions, cut-profile).

4. **Tiến trình & log**:
   - In `n/N`, `cảnh/giây`, `còn khoảng ...` ra stdout và ghi đồng thời vào file log trong
     `<data_root>/logs/` (hoặc `--log-file`).
"""

from __future__ import annotations

import argparse
import copy
import logging
import math
import tempfile
import time
import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Literal

from PIL import Image
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, sessionmaker

from vian_studio.config import Settings, get_settings, resolve_under_data_root
from vian_studio.db import create_db_engine, session_factory
from vian_studio.domain.errors import IntelligenceDependencyError, UnsafePathError
from vian_studio.intelligence.cut_profile import CutProfileFactory, build_cut_profile_stage
from vian_studio.intelligence.cut_profile import run_backfill as run_cut_profile_backfill
from vian_studio.intelligence.edge_dark_backfill import run_edge_dark_backfill
from vian_studio.intelligence.eligibility import eligible_scene_clause
from vian_studio.intelligence.ocr import build_ocr_engine
from vian_studio.intelligence.protocols import OcrEngine
from vian_studio.intelligence.regions import RegionsFactory, build_regions_stage
from vian_studio.intelligence.regions_backfill import _format_seconds, _utf8_streams, run_backfill
from vian_studio.intelligence.text import normalize_text
from vian_studio.media.ffmpeg import (
    SAFE_INPUT_ARGS,
    FfmpegTools,
    extract_frame_png,
    resolve_tools,
    run_tool,
)
from vian_studio.models import Scene, SourceVideo
from vian_studio.models.base import utcnow

logger = logging.getLogger(__name__)

COMMAND_NAME = "quet-lai-kho"
OCR_RESCAN_VERSION = "ocr-dense-v1"
DEFAULT_OCR_MIN_CONFIDENCE = 0.2
DEFAULT_STEP_MS = 500
DEFAULT_MIN_FRAMES = 3
DEFAULT_MAX_FRAMES = 12
DEFAULT_BATCH_SIZE = 5
EXTRACT_TIMEOUT_S = 60.0
_EDGE_MARGIN_RATIO = 0.08
_EDGE_MARGIN_CAP_MS = 150
_MIN_END_MARGIN_MS = 40

OnlyStep = Literal["ocr", "regions", "edge_dark", "cut_profile"]
ONLY_CHOICES: dict[str, OnlyStep] = {  # the order of the steps
    "ocr": "ocr",
    "regions": "regions",
    "edge-dark": "edge_dark",
    "cut-profile": "cut_profile",
}

OcrFactory = Callable[[Settings], OcrEngine | None]
FrameExtractor = Callable[
    [Path, int, int, Sequence[int], Path],
    list[tuple[int, Path, tuple[int, int]]],
]


@dataclass(frozen=True)
class OcrTarget:
    """Một cảnh cần quét lại OCR dày."""

    scene_id: uuid.UUID
    source_id: uuid.UUID
    start_ms: int
    end_ms: int
    source_file_path: str | None
    keyframes: tuple[str, ...]


def sample_timestamps_ms(
    start_ms: int,
    end_ms: int,
    *,
    step_ms: int = DEFAULT_STEP_MS,
    min_frames: int = DEFAULT_MIN_FRAMES,
    max_frames: int = DEFAULT_MAX_FRAMES,
) -> list[int]:
    """Các mốc thời gian (ms trên timeline nguồn) lấy mẫu dày trong `[start_ms, end_ms)`."""
    duration_ms = end_ms - start_ms
    if duration_ms <= 0 or step_ms <= 0 or max_frames < 1:
        return []
    floor_frames = max(1, min_frames)
    count = max(floor_frames, min(max_frames, math.ceil(duration_ms / step_ms) + 1))
    margin = min(round(duration_ms * _EDGE_MARGIN_RATIO), _EDGE_MARGIN_CAP_MS)
    first = start_ms + margin
    last = max(first, end_ms - max(margin, _MIN_END_MARGIN_MS))
    if first >= end_ms:
        first = start_ms + duration_ms // 2
        last = first
    if count == 1 or last <= first:
        return [start_ms + duration_ms // 2]
    return [first + round(i * (last - first) / (count - 1)) for i in range(count)]


def _span_key(text: object) -> str:
    return normalize_text(str(text or "")).casefold()


def merge_ocr_spans(
    existing: Sequence[Any] | None,
    incoming: Sequence[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Gộp kết quả OCR mới vào `Scene.ocr` hiện có.

    Không xoá span cũ trừ khi trùng text chuẩn hoá (`casefold`); khi trùng giữ span có
    `confidence` cao hơn, nhưng không bao giờ ghi đè span đã được duyệt (`reviewed_by`).
    """
    merged: list[dict[str, Any]] = []
    index_by_key: dict[str, int] = {}

    for raw in existing or []:
        if not isinstance(raw, dict):
            continue
        item = copy.deepcopy(raw)
        key = _span_key(item.get("text"))
        if key:
            if key in index_by_key:
                idx = index_by_key[key]
                prev = merged[idx]
                if not prev.get("reviewed_by") and float(item.get("confidence") or 0.0) > float(
                    prev.get("confidence") or 0.0
                ):
                    merged[idx] = item
                continue
            index_by_key[key] = len(merged)
        merged.append(item)

    for raw in incoming:
        text = normalize_text(str(raw.get("text", "")))
        if not text:
            continue
        key = text.casefold()
        item = copy.deepcopy(raw)
        item["text"] = text
        if key not in index_by_key:
            index_by_key[key] = len(merged)
            merged.append(item)
            continue
        idx = index_by_key[key]
        current = merged[idx]
        if current.get("reviewed_by"):
            continue
        if float(item.get("confidence") or 0.0) > float(current.get("confidence") or 0.0):
            merged[idx] = item

    return merged


def select_ocr_targets(
    factory: sessionmaker[Session],
    version: str,
    *,
    source_id: uuid.UUID | None = None,
    only_missing: bool = True,
    limit: int | None = None,
) -> list[OcrTarget]:
    """Các cảnh hợp lệ thuộc clip thật (`origin IS NULL`) cần quét OCR dày."""
    conditions: list[Any] = [eligible_scene_clause(), SourceVideo.origin.is_(None)]
    if source_id is not None:
        conditions.append(Scene.source_video_id == source_id)
    if only_missing:
        conditions.append(
            or_(
                Scene.quality_scores.is_(None),
                func.coalesce(func.json_extract(Scene.quality_scores, "$.ocr_rescan.version"), "")
                != version,
            )
        )
    stmt = (
        select(
            Scene.id,
            Scene.source_video_id,
            Scene.start_ms,
            Scene.end_ms,
            SourceVideo.file_path,
            Scene.keyframes,
        )
        .join(SourceVideo, Scene.source_video_id == SourceVideo.id)
        .where(*conditions)
        .order_by(Scene.source_video_id, Scene.start_ms)
    )
    if limit is not None:
        stmt = stmt.limit(limit)
    with factory() as session:
        return [
            OcrTarget(
                scene_id=row_scene_id,
                source_id=row_source_id,
                start_ms=start_ms,
                end_ms=end_ms,
                source_file_path=file_path,
                keyframes=tuple(keyframes or ()),
            )
            for row_scene_id, row_source_id, start_ms, end_ms, file_path, keyframes in (
                session.execute(stmt)
            )
        ]


def resolve_video_for_ocr(settings: Settings, target: OcrTarget) -> Path | None:
    """Ưu tiên file nguồn gốc (độ phân giải đầy đủ), fallback sang proxy `analysis.mp4`."""
    candidates: list[str] = []
    if target.source_file_path:
        candidates.append(target.source_file_path)
    candidates.append(f"proxies/{target.source_id}/analysis.mp4")
    for relative in candidates:
        try:
            path = resolve_under_data_root(relative, settings=settings)
        except UnsafePathError:
            continue
        if path.is_file():
            return path
    return None


def extract_scene_frames(
    tools: FfmpegTools,
    video: Path,
    start_ms: int,
    end_ms: int,
    timestamps_ms: Sequence[int],
    work_dir: Path,
) -> list[tuple[int, Path, tuple[int, int]]]:
    """Cắt nhiều khung của một cảnh bằng một lần gọi ffmpeg vào `work_dir`."""
    if not timestamps_ms:
        return []
    first = timestamps_ms[0]
    last = timestamps_ms[-1]
    seconds = max((last - first) / 1000.0, 0.05)
    count = len(timestamps_ms)
    rate = min(30.0, max(count / seconds, 0.25))
    # Mở rộng nhẹ cửa sổ `-t` để bộ lọc fps không bị hụt khung cuối.
    window_s = max((end_ms - first) / 1000.0, seconds + 0.08)
    args = [
        tools.ffmpeg,
        "-nostdin",
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        *SAFE_INPUT_ARGS,
        "-ss",
        f"{max(0, first) / 1000:.3f}",
        "-t",
        f"{window_s:.3f}",
        "-i",
        str(video),
        "-an",
        "-vf",
        f"fps={rate:.4f}",
        "-frames:v",
        str(count),
        str(work_dir / "f%03d.png"),
    ]
    run_tool(args, timeout=EXTRACT_TIMEOUT_S, paths=(video, work_dir))
    files = sorted(work_dir.glob("f*.png"))
    if not files:
        mid = start_ms + max(0, (end_ms - start_ms) // 2)
        raw = extract_frame_png(tools, video, mid, timeout=EXTRACT_TIMEOUT_S)
        fallback = work_dir / "f001.png"
        fallback.write_bytes(raw)
        files = [fallback]

    frames: list[tuple[int, Path, tuple[int, int]]] = []
    for idx, path in enumerate(files):
        ts = timestamps_ms[min(idx, len(timestamps_ms) - 1)]
        with Image.open(path) as opened:
            size = opened.size
        frames.append((ts, path, size))
    return frames


def _default_frame_extractor(settings: Settings) -> FrameExtractor:
    tools = resolve_tools(settings)

    def _extract(
        video: Path,
        start_ms: int,
        end_ms: int,
        timestamps_ms: Sequence[int],
        work_dir: Path,
    ) -> list[tuple[int, Path, tuple[int, int]]]:
        return extract_scene_frames(tools, video, start_ms, end_ms, timestamps_ms, work_dir)

    return _extract


def _fallback_keyframe_paths(
    settings: Settings, target: OcrTarget
) -> list[tuple[str, int, Path, tuple[int, int]]]:
    items: list[tuple[str, int, Path, tuple[int, int]]] = []
    for idx, relative in enumerate(target.keyframes):
        try:
            path = resolve_under_data_root(relative, settings=settings)
        except UnsafePathError:
            continue
        if not path.is_file():
            continue
        with Image.open(path) as opened:
            size = opened.size
        items.append((relative, target.start_ms + idx, path, size))
    return items


def _read_dense_ocr_for_scene(
    settings: Settings,
    target: OcrTarget,
    ocr: OcrEngine,
    extractor: FrameExtractor,
    *,
    min_confidence: float,
    step_ms: int,
    min_frames: int,
    max_frames: int,
) -> tuple[list[dict[str, Any]], int] | None:
    """Đọc OCR dày cho một cảnh; trả về `(spans, frames_read)` hoặc `None` nếu thiếu media."""
    video = resolve_video_for_ocr(settings, target)
    candidates: dict[str, dict[str, Any]] = {}
    frames_read = 0

    if video is not None:
        timestamps = sample_timestamps_ms(
            target.start_ms,
            target.end_ms,
            step_ms=step_ms,
            min_frames=min_frames,
            max_frames=max_frames,
        )
        with tempfile.TemporaryDirectory(prefix="vian-ocr-") as raw_dir:
            frames = extractor(video, target.start_ms, target.end_ms, timestamps, Path(raw_dir))
            frames_read = len(frames)
            for at_ms, frame_path, size in frames:
                frame_label = f"scenes/{target.scene_id}/rescan_{at_ms:06d}ms"
                _collect_frame_spans(
                    ocr,
                    frame_path,
                    frame_label=frame_label,
                    frame_ms=at_ms,
                    frame_size=size,
                    min_confidence=min_confidence,
                    best=candidates,
                )
    else:
        kf_items = _fallback_keyframe_paths(settings, target)
        if not kf_items:
            return None
        frames_read = len(kf_items)
        for frame_label, at_ms, frame_path, size in kf_items:
            _collect_frame_spans(
                ocr,
                frame_path,
                frame_label=frame_label,
                frame_ms=at_ms,
                frame_size=size,
                min_confidence=min_confidence,
                best=candidates,
            )

    return list(candidates.values()), frames_read


def _collect_frame_spans(
    ocr: OcrEngine,
    frame_path: Path,
    *,
    frame_label: str,
    frame_ms: int,
    frame_size: tuple[int, int],
    min_confidence: float,
    best: dict[str, dict[str, Any]],
) -> None:
    for span in ocr.read(frame_path):
        text = normalize_text(span.text)
        if not text or span.confidence < min_confidence:
            continue
        key = text.casefold()
        current = best.get(key)
        if current is None or span.confidence > float(current["confidence"]):
            best[key] = {
                "text": text,
                "confidence": round(float(span.confidence), 4),
                "keyframe": frame_label,
                "frame_ms": frame_ms,
                "frame_size": [int(frame_size[0]), int(frame_size[1])],
                "box": [[round(float(x), 2), round(float(y), 2)] for x, y in span.box],
                "model": ocr.model_id,
            }


def _commit_ocr_batch(
    factory: sessionmaker[Session],
    batch: Sequence[tuple[uuid.UUID, list[dict[str, Any]], int]],
    *,
    version: str,
    min_confidence: float,
) -> int:
    if not batch:
        return 0
    stamp = utcnow().isoformat()
    written = 0
    with factory() as session:
        for scene_id, incoming_spans, frames_read in batch:
            scene = session.get(Scene, scene_id)
            if scene is None:
                continue
            scene.ocr = merge_ocr_spans(scene.ocr, incoming_spans)
            scores = dict(scene.quality_scores or {})
            scores["ocr_rescan"] = {
                "version": version,
                "min_confidence": round(min_confidence, 4),
                "frames": frames_read,
                "at": stamp,
            }
            scene.quality_scores = scores
            written += 1
        session.commit()
    return written


def run_ocr_rescan(
    settings: Settings,
    *,
    factory: sessionmaker[Session],
    source_id: uuid.UUID | None = None,
    only_missing: bool = True,
    limit: int | None = None,
    dry_run: bool = False,
    min_confidence: float = DEFAULT_OCR_MIN_CONFIDENCE,
    step_ms: int = DEFAULT_STEP_MS,
    min_frames: int = DEFAULT_MIN_FRAMES,
    max_frames: int = DEFAULT_MAX_FRAMES,
    batch_size: int = DEFAULT_BATCH_SIZE,
    ocr_version: str = OCR_RESCAN_VERSION,
    ocr_factory: OcrFactory | None = None,
    frame_extractor: FrameExtractor | None = None,
    report: Callable[[str], None] = print,
) -> int:
    """Chạy quét lại OCR dày trên các cảnh đã chọn. Trả về mã thoát (0, 1, 2)."""
    targets = select_ocr_targets(
        factory,
        ocr_version,
        source_id=source_id,
        only_missing=only_missing,
        limit=limit,
    )
    scope = (
        f"cảnh clip thật chưa quét phiên bản {ocr_version}"
        if only_missing
        else "mọi cảnh clip thật đủ điều kiện"
    )
    report(f"[OCR] Phiên bản: {ocr_version}, ngưỡng={min_confidence:.2f}. Chọn: {scope}.")
    if dry_run:
        report(f"[OCR] Chạy thử: {len(targets)} cảnh sẽ được quét. Không ghi gì.")
        return 0
    if not targets:
        report("[OCR] Không có cảnh nào cần quét.")
        return 0

    try:
        ocr = (ocr_factory or build_ocr_engine)(settings)
    except IntelligenceDependencyError as exc:
        report(f"[OCR] Không chạy được: {exc}")
        return 2
    if ocr is None:
        report("[OCR] Không chạy được: VIAN_OCR_PROVIDER=none.")
        return 2

    extractor = frame_extractor or _default_frame_extractor(settings)
    total = len(targets)
    report(f"[OCR] Bắt đầu quét {total} cảnh (lô {batch_size} cảnh/commit).")

    started = time.monotonic()
    batch: list[tuple[uuid.UUID, list[dict[str, Any]], int]] = []
    scanned = skipped = committed = 0

    try:
        for done, target in enumerate(targets, start=1):
            result = _read_dense_ocr_for_scene(
                settings,
                target,
                ocr,
                extractor,
                min_confidence=min_confidence,
                step_ms=step_ms,
                min_frames=min_frames,
                max_frames=max_frames,
            )
            if result is None:
                skipped += 1
            else:
                spans, frames_read = result
                batch.append((target.scene_id, spans, frames_read))
                scanned += 1
                if len(batch) >= batch_size:
                    committed += _commit_ocr_batch(
                        factory, batch, version=ocr_version, min_confidence=min_confidence
                    )
                    batch.clear()

            elapsed = time.monotonic() - started
            rate = done / elapsed if elapsed > 0 else 0.0
            left = elapsed / done * (total - done)
            report(
                f"[OCR {done}/{total}] {rate:.2f} cảnh/giây, đã chạy {elapsed:.0f} s, "
                f"còn khoảng {_format_seconds(left)}"
            )

        if batch:
            committed += _commit_ocr_batch(
                factory, batch, version=ocr_version, min_confidence=min_confidence
            )
            batch.clear()
    except Exception as exc:
        report(
            f"[OCR] Dừng giữa chừng: {type(exc).__name__}: {exc}. "
            f"Đã lưu {committed} cảnh hoàn tất; chạy lại lệnh để quét tiếp."
        )
        return 1

    elapsed = time.monotonic() - started
    rate = total / elapsed if elapsed > 0 else 0.0
    report(
        f"[OCR] Xong: quét {scanned} cảnh (đã lưu {committed}), bỏ qua {skipped} "
        f"(thiếu media), tốc độ trung bình {rate:.2f} cảnh/giây."
    )
    return 0


def _default_log_path(settings: Settings) -> Path:
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    return settings.data_root / "logs" / f"{COMMAND_NAME}-{stamp}.log"


def run_rescan(
    settings: Settings,
    *,
    factory: sessionmaker[Session],
    only: OnlyStep | None = None,
    source_id: uuid.UUID | None = None,
    only_missing: bool = True,
    limit: int | None = None,
    dry_run: bool = False,
    min_confidence: float = DEFAULT_OCR_MIN_CONFIDENCE,
    step_ms: int = DEFAULT_STEP_MS,
    min_frames: int = DEFAULT_MIN_FRAMES,
    max_frames: int = DEFAULT_MAX_FRAMES,
    batch_size: int = DEFAULT_BATCH_SIZE,
    ocr_version: str = OCR_RESCAN_VERSION,
    ocr_factory: OcrFactory | None = None,
    regions_factory: RegionsFactory | None = None,
    cut_profile_factory: CutProfileFactory | None = None,
    frame_extractor: FrameExtractor | None = None,
    log_file: Path | None = None,
    report: Callable[[str], None] | None = None,
) -> int:
    """Chạy `ocr`, `regions`, `cut_profile` theo thứ tự mặc định; `edge_dark` chỉ chạy riêng."""
    target_log = (
        log_file if log_file is not None else (None if dry_run else _default_log_path(settings))
    )
    handle = None
    if target_log is not None:
        target_log.parent.mkdir(parents=True, exist_ok=True)
        handle = target_log.open("a", encoding="utf-8")

    def _emit(line: str) -> None:
        if report is not None:
            report(line)
        else:
            print(line, flush=True)
        if handle is not None:
            handle.write(line + "\n")
            handle.flush()

    try:
        if target_log is not None:
            _emit(f"Ghi log tại: {target_log}")

        if only == "edge_dark":
            return run_edge_dark_backfill(
                settings,
                factory=factory,
                source_id=source_id,
                only_missing=only_missing,
                limit=limit,
                dry_run=dry_run,
                report=_emit,
            )

        if only in (None, "ocr"):
            code = run_ocr_rescan(
                settings,
                factory=factory,
                source_id=source_id,
                only_missing=only_missing,
                limit=limit,
                dry_run=dry_run,
                min_confidence=min_confidence,
                step_ms=step_ms,
                min_frames=min_frames,
                max_frames=max_frames,
                batch_size=batch_size,
                ocr_version=ocr_version,
                ocr_factory=ocr_factory,
                frame_extractor=frame_extractor,
                report=_emit,
            )
            if code != 0:
                return code

        if only in (None, "regions"):
            code = run_backfill(
                settings,
                factory=factory,
                source_id=source_id,
                only_missing=only_missing,
                limit=limit,
                dry_run=dry_run,
                stage_factory=regions_factory or build_regions_stage,
                report=_emit,
            )
            if code != 0:
                return code

        if only in (None, "cut_profile"):
            code = run_cut_profile_backfill(
                settings,
                factory=factory,
                source_id=source_id,
                only_missing=only_missing,
                limit=limit,
                dry_run=dry_run,
                stage_factory=cut_profile_factory or build_cut_profile_stage,
                report=_emit,
            )
            if code != 0:
                return code

        return 0
    finally:
        if handle is not None:
            handle.close()


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="vian_studio.intelligence.rescan_library",
        description=f"Lệnh bảo trì {COMMAND_NAME}: quét OCR dày + dò vùng (regions) + nhịp cảnh",
    )
    parser.add_argument(
        "--only",
        choices=tuple(ONLY_CHOICES),
        help="chỉ chạy một bước (`ocr`, `regions`, `edge-dark`: đo mép tối của nguồn, hoặc "
        "`cut-profile`); mặc định chạy `ocr`, `regions`, `cut-profile` (`edge-dark` chạy riêng)",
    )
    parser.add_argument("--source", help="chỉ quét các cảnh của source_video_id này")
    parser.add_argument("--limit", type=int, help="giới hạn N cảnh đầu cho mỗi bước")
    parser.add_argument(
        "--dry-run", action="store_true", help="chỉ đếm việc, không nạp model, không ghi DB"
    )
    parser.add_argument(
        "--only-missing",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="mặc định bỏ qua cảnh đã quét đúng phiên bản; --no-only-missing quét lại hết",
    )
    parser.add_argument(
        "--ocr-min-confidence",
        type=float,
        default=DEFAULT_OCR_MIN_CONFIDENCE,
        help=f"ngưỡng tin cậy OCR (mặc định {DEFAULT_OCR_MIN_CONFIDENCE})",
    )
    parser.add_argument(
        "--step-ms",
        type=int,
        default=DEFAULT_STEP_MS,
        help=f"khoảng cách lấy mẫu khung (ms, mặc định {DEFAULT_STEP_MS})",
    )
    parser.add_argument(
        "--min-frames",
        type=int,
        default=DEFAULT_MIN_FRAMES,
        help=f"số khung tối thiểu mỗi cảnh (mặc định {DEFAULT_MIN_FRAMES})",
    )
    parser.add_argument(
        "--max-frames",
        type=int,
        default=DEFAULT_MAX_FRAMES,
        help=f"số khung tối đa mỗi cảnh (mặc định {DEFAULT_MAX_FRAMES})",
    )
    parser.add_argument(
        "--batch-size",
        type=int,
        default=DEFAULT_BATCH_SIZE,
        help=f"số cảnh mỗi lần commit DB ở bước OCR (mặc định {DEFAULT_BATCH_SIZE})",
    )
    parser.add_argument(
        "--ocr-version",
        default=OCR_RESCAN_VERSION,
        help=f"phiên bản quét OCR (mặc định {OCR_RESCAN_VERSION})",
    )
    parser.add_argument(
        "--log-file", type=Path, help="đường dẫn file log (mặc định trong data_root)"
    )
    parser.add_argument("--db-url", help="ghi đè VIAN_DATABASE_URL")
    parser.add_argument("--data-root", type=Path, help="ghi đè VIAN_DATA_ROOT")
    _utf8_streams()
    args = parser.parse_args(argv)

    if args.limit is not None and args.limit < 1:
        parser.error("--limit phải lớn hơn 0")
    if not 0.0 <= args.ocr_min_confidence <= 1.0:
        parser.error("--ocr-min-confidence phải nằm trong [0, 1]")
    if args.step_ms < 1 or args.min_frames < 1 or args.max_frames < args.min_frames:
        parser.error("--step-ms / --min-frames / --max-frames không hợp lệ")
    if args.batch_size < 1:
        parser.error("--batch-size phải lớn hơn 0")

    source_id: uuid.UUID | None = None
    if args.source:
        try:
            source_id = uuid.UUID(str(args.source))
        except ValueError:
            parser.error(f"--source không phải UUID hợp lệ: {args.source!r}")

    settings: Settings = get_settings()
    overrides: dict[str, object] = {}
    if args.db_url:
        overrides["database_url"] = args.db_url
    if args.data_root:
        overrides["data_root"] = args.data_root
    if overrides:
        settings = settings.model_copy(update=overrides)

    engine = create_db_engine(settings)
    try:
        factory = session_factory(settings, engine=engine)
        return run_rescan(
            settings,
            factory=factory,
            only=None if args.only is None else ONLY_CHOICES[args.only],
            source_id=source_id,
            only_missing=args.only_missing,
            limit=args.limit,
            dry_run=args.dry_run,
            min_confidence=args.ocr_min_confidence,
            step_ms=args.step_ms,
            min_frames=args.min_frames,
            max_frames=args.max_frames,
            batch_size=args.batch_size,
            ocr_version=args.ocr_version,
            log_file=args.log_file,
        )
    finally:
        engine.dispose()


if __name__ == "__main__":
    raise SystemExit(main())
