"""Turn the owner's hand-written clip catalog into searchable scene tags.

`python -m vian_studio.intelligence.import_catalog --file catalog/clips.json`

The catalog (`catalog/clips.json`) describes every scene of every source clip in Vietnamese
(what is on screen, the dish, the cooking method, the shot size). Scene search scores a lexical
overlap between the query and each scene's transcript, OCR text and tags
(`scene_search.lexical_overlap`), but the automatic analysis only produces speech and burned-in
text, so a query such as "thái rau" finds nothing that says so. This command copies the catalog's
words onto the matching scenes as tags (`source_model="catalog"`); it changes no scoring, no scene
and no embedding. Re-running it replaces the earlier catalog tags, so it is safe to repeat after
the catalog grows or a clip is analysed again.

Matching: a source is the one whose caption is the catalog file name without its extension (the
web import names a clip after its file); each analysed scene takes the catalog scenes that overlap
it in time. Runs against the database from `Settings` (or `--db-url` / `--data-root`).
"""

import argparse
import json
import sys
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.orm import Session, sessionmaker

from vian_studio.config import Settings, get_settings
from vian_studio.db import create_db_engine, session_factory
from vian_studio.models import Scene, SceneTag, SourceVideo

CATALOG_SOURCE_MODEL = "catalog"
MAX_TAG_CHARS = 100
MAX_TAGS_PER_SCENE = 12
MIN_OVERLAP_SHARE = 0.3  # of the shorter of the two scenes
_NOT_A_METHOD = {"", "n/a", "none", "không"}


@dataclass
class CatalogTagStats:
    clips_in_catalog: int = 0
    sources_matched: int = 0
    scenes_tagged: int = 0
    tags_written: int = 0
    unmatched_clips: list[str] = field(default_factory=list)
    ambiguous_clips: list[str] = field(default_factory=list)


def _clean(text: object) -> str:
    return " ".join(unicodedata.normalize("NFC", str(text or "")).split())


def _chunks(text: str) -> list[str]:
    """Split a sentence at commas/semicolons, then at word boundaries, into tags of at most
    `MAX_TAG_CHARS` characters."""
    out: list[str] = []
    for part in text.replace(";", ",").split(","):
        words = _clean(part).split()
        current = ""
        for word in words:
            candidate = f"{current} {word}".strip()
            if len(candidate) > MAX_TAG_CHARS and current:
                out.append(current)
                current = word
            else:
                current = candidate
        if current:
            out.append(current)
    return out


def scene_tags(catalog_scene: dict[str, Any]) -> list[tuple[str, float]]:
    """(tag, confidence) pairs for one catalog scene, most specific words first."""
    pairs: list[tuple[str, float]] = []
    dish = _clean(catalog_scene.get("dish"))
    if dish:
        confidence = {"high": 0.95, "medium": 0.8, "low": 0.6}.get(
            str(catalog_scene.get("dish_confidence") or "").lower(), 0.7
        )
        pairs.append((dish, confidence))
    method = _clean(catalog_scene.get("cooking_method"))
    if method.lower() not in _NOT_A_METHOD:
        pairs.append((method, 0.85))
    shot = _clean(catalog_scene.get("shot"))
    if shot:
        pairs.append((shot, 0.8))
    for chunk in _chunks(_clean(catalog_scene.get("visual_vi"))):
        pairs.append((chunk, 0.8))
    return pairs


def _overlap_ms(a_start: int, a_end: int, b_start: int, b_end: int) -> int:
    return max(0, min(a_end, b_end) - max(a_start, b_start))


def matching_catalog_scenes(
    start_ms: int, end_ms: int, catalog_scenes: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """Catalog scenes covering this analysed scene; the best-overlapping one if none is large."""
    overlapping: list[tuple[int, float, dict[str, Any]]] = []
    for cs in catalog_scenes:
        c_start, c_end = int(float(cs["start_s"]) * 1000), int(float(cs["end_s"]) * 1000)
        overlap = _overlap_ms(start_ms, end_ms, c_start, c_end)
        if overlap <= 0:
            continue
        shorter = max(1, min(end_ms - start_ms, c_end - c_start))
        overlapping.append((overlap, overlap / shorter, cs))
    if not overlapping:
        return []
    large = [cs for _, share, cs in overlapping if share >= MIN_OVERLAP_SHARE]
    if large:
        return large
    return [max(overlapping, key=lambda item: item[0])[2]]


def import_catalog_tags(
    factory: sessionmaker[Session], catalog: dict[str, Any], *, dry_run: bool = False
) -> CatalogTagStats:
    stats = CatalogTagStats()
    version = str(catalog.get("generated") or "catalog")
    clips = [c for c in catalog.get("clips", []) if isinstance(c, dict)]
    stats.clips_in_catalog = len(clips)
    with factory() as session:
        for clip in clips:
            name = str(clip.get("clip") or "")
            caption = name.rsplit(".", 1)[0]
            sources = session.scalars(select(SourceVideo).where(SourceVideo.caption == caption)).all()
            if not sources:
                stats.unmatched_clips.append(name)
                continue
            if len(sources) > 1:
                stats.ambiguous_clips.append(name)
                continue
            stats.sources_matched += 1
            catalog_scenes = [s for s in clip.get("scenes", []) if isinstance(s, dict)]
            scenes = session.scalars(
                select(Scene).where(Scene.source_video_id == sources[0].id)
            ).all()
            for scene in scenes:
                seen: set[str] = set()
                pairs: list[tuple[str, float]] = []
                for cs in matching_catalog_scenes(scene.start_ms, scene.end_ms, catalog_scenes):
                    for tag, confidence in scene_tags(cs):
                        key = tag.casefold()
                        if key not in seen and len(pairs) < MAX_TAGS_PER_SCENE:
                            seen.add(key)
                            pairs.append((tag, confidence))
                if not dry_run:
                    session.execute(
                        delete(SceneTag).where(
                            SceneTag.scene_id == scene.id,
                            SceneTag.source_model == CATALOG_SOURCE_MODEL,
                        )
                    )
                    for tag, confidence in pairs:
                        session.add(
                            SceneTag(
                                scene_id=scene.id,
                                tag=tag,
                                confidence=confidence,
                                source_model=CATALOG_SOURCE_MODEL,
                                analysis_version=version,
                            )
                        )
                if pairs:
                    stats.scenes_tagged += 1
                    stats.tags_written += len(pairs)
        if dry_run:
            session.rollback()
        else:
            session.commit()
    return stats


def _utf8_streams() -> None:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            reconfigure(encoding="utf-8")


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="vian_studio.intelligence.import_catalog",
        description="Gắn mô tả trong danh mục clip (catalog/clips.json) vào cảnh để tìm cảnh sát hơn",
    )
    parser.add_argument("--file", type=Path, required=True, help="đường dẫn catalog/clips.json")
    parser.add_argument("--dry-run", action="store_true", help="chỉ đếm, không ghi")
    parser.add_argument("--db-url", help="ghi đè VIAN_DATABASE_URL")
    parser.add_argument("--data-root", type=Path, help="ghi đè VIAN_DATA_ROOT")
    args = parser.parse_args(argv)
    _utf8_streams()

    try:
        catalog = json.loads(args.file.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        print(f"Không đọc được danh mục: {exc}", file=sys.stderr)
        return 2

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
        stats = import_catalog_tags(
            session_factory(settings, engine=engine), catalog, dry_run=args.dry_run
        )
    finally:
        engine.dispose()

    verb = "Sẽ gắn" if args.dry_run else "Đã gắn"
    print(
        f"{verb} {stats.tags_written} thẻ cho {stats.scenes_tagged} cảnh "
        f"({stats.sources_matched}/{stats.clips_in_catalog} clip khớp nguồn)."
    )
    if stats.unmatched_clips:
        print(f"Chưa có trong app: {', '.join(stats.unmatched_clips[:20])}")
    if stats.ambiguous_clips:
        print(f"Bỏ qua (trùng tên, không rõ nguồn nào): {', '.join(stats.ambiguous_clips)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
