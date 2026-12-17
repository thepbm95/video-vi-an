"""Seed sources/scenes/usage rows directly (no ffmpeg) for intelligence tests."""

import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session, sessionmaker

from vian_studio.config import Settings
from vian_studio.db import create_db_engine, session_factory
from vian_studio.domain.enums import RenderStatus, SourcePlatform, SourceStatus
from vian_studio.models import (
    Base,
    Concept,
    RenderJob,
    Scene,
    SceneTag,
    SceneUsage,
    Script,
    SourceVideo,
    Timeline,
)


def make_settings(tmp_path: Path, **overrides: Any) -> Settings:
    # No web UI by default: a local `pnpm build` (git-ignored apps/web/out) must never change
    # what unrelated API tests see. Tests of the static UI pass `web_root` explicitly.
    overrides.setdefault("web_root", tmp_path / "no-web-build")
    # The planner's 4-frame scene strip needs a real proxy video and ffmpeg: tests of it say so.
    overrides.setdefault("planning_scene_strip", False)
    return Settings(
        _env_file=None,
        data_root=tmp_path / "data",
        database_url=f"sqlite:///{(tmp_path / 'data' / 'vian.db').as_posix()}",
        **overrides,
    )


def make_factory(settings: Settings) -> sessionmaker[Session]:
    engine = create_db_engine(settings)
    Base.metadata.create_all(engine)
    return session_factory(settings, engine=engine)


def quality(
    *, sharpness: float = 0.8, brightness: float = 0.5, blocked: bool = False, **extra: Any
) -> dict[str, Any]:
    return {
        "sharpness": sharpness,
        "blur": round(1 - sharpness, 4),
        "brightness": brightness,
        "darkness": round(1 - brightness, 4),
        "blocked": blocked,
        "reasons": [],
        **extra,
    }


def add_source(
    settings: Settings,
    factory: sessionmaker[Session],
    *,
    status: SourceStatus = SourceStatus.INDEXED,
    published_at: datetime | None = None,
    proxy: bool = True,
) -> uuid.UUID:
    with factory() as session:
        source = SourceVideo(
            platform=SourcePlatform.TIKTOK,
            platform_video_id=uuid.uuid4().hex[:16],
            import_status=status,
            published_at=published_at,
        )
        session.add(source)
        session.commit()
        source_id = source.id
    if proxy:
        path = settings.data_root / "proxies" / str(source_id) / "analysis.mp4"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"fake proxy")
    return source_id


def add_scene(
    settings: Settings,
    factory: sessionmaker[Session],
    source_id: uuid.UUID,
    *,
    start_ms: int,
    end_ms: int | None = None,
    scores: dict[str, Any] | None = None,
    keyframes: int = 1,
    transcript: str | None = None,
    tags: tuple[str, ...] = (),
) -> uuid.UUID:
    scene_id = uuid.uuid4()
    relative = [f"scenes/{scene_id}/keyframe_0{i}.webp" for i in range(1, keyframes + 1)]
    for item in relative:
        path = settings.data_root / item
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"fake webp")
    with factory() as session:
        scene = Scene(
            id=scene_id,
            source_video_id=source_id,
            start_ms=start_ms,
            end_ms=end_ms if end_ms is not None else start_ms + 1000,
            keyframes=relative,
            transcript=transcript,
            quality_scores=scores if scores is not None else quality(),
            analysis_version="media-v1",
        )
        session.add(scene)
        for tag in tags:
            session.add(
                SceneTag(
                    scene=scene,
                    tag=tag,
                    confidence=0.9,
                    source_model="test",
                    analysis_version="tags-v1",
                )
            )
        session.commit()
    return scene_id


def add_usage(
    factory: sessionmaker[Session],
    scene_id: uuid.UUID,
    used_at: datetime,
    *,
    status: RenderStatus = RenderStatus.QUEUED,
    status_changed_at: datetime | None = None,
) -> None:
    with factory() as session:
        concept = Concept(pillar="food_craving", prompt_version="concept-v1", summary="test")
        script = Script(concept=concept, version=1, hook="h", body="b", caption="c")
        render = RenderJob(
            timeline=Timeline(script=script, schema_version="1.0", data={}),
            status=status,
            status_changed_at=status_changed_at,
        )
        session.add(render)
        session.flush()
        session.add(
            SceneUsage(scene_id=scene_id, render_id=render.id, used_at=used_at, duration_ms=1000)
        )
        session.commit()


def keyframe(settings: Settings, scene_id: uuid.UUID, index: int = 1) -> Path:
    return settings.data_root / "scenes" / str(scene_id) / f"keyframe_0{index}.webp"
