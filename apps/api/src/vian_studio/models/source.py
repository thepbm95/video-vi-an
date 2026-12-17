"""Source videos, scenes, scene tags and embedding references (Spec §11)."""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    DDL,
    JSON,
    Boolean,
    CheckConstraint,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    event,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship, validates

from vian_studio.domain.enums import (
    EmbeddingEntityType,
    SourceOrigin,
    SourcePlatform,
    SourceQuality,
    SourceStatus,
)
from vian_studio.domain.errors import ImmutableFieldError
from vian_studio.models.base import (
    Base,
    StatusTrackingMixin,
    TimestampMixin,
    UtcDateTime,
    UuidPkMixin,
    str_enum,
)

SOURCE_IMMUTABLE_TRIGGER = "trg_source_videos_immutable_media"
SOURCE_IMMUTABLE_TRIGGER_SQL = f"""
CREATE TRIGGER {SOURCE_IMMUTABLE_TRIGGER}
BEFORE UPDATE OF hash, file_path ON source_videos
FOR EACH ROW
WHEN (OLD.hash IS NOT NULL AND NEW.hash IS NOT OLD.hash)
  OR (OLD.file_path IS NOT NULL AND NEW.file_path IS NOT OLD.file_path)
BEGIN
  SELECT RAISE(ABORT, 'source_videos.hash and file_path are immutable once set');
END
"""


class SourceVideo(UuidPkMixin, TimestampMixin, StatusTrackingMixin, Base):
    """An imported source clip. `file_path`/`hash` are write-once (NULL -> value only)."""

    __tablename__ = "source_videos"
    __table_args__ = (
        UniqueConstraint("platform", "platform_video_id"),
        Index("ix_source_videos_import_status", "import_status"),
        # SQLite UNIQUE treats NULLs as distinct, so each platform must carry a non-NULL
        # identity key or reruns could insert duplicate sources.
        CheckConstraint(
            "platform != 'tiktok' OR platform_video_id IS NOT NULL",
            name="ck_source_videos_tiktok_identity",
        ),
        CheckConstraint(
            "platform != 'manual' OR (hash IS NOT NULL AND file_path IS NOT NULL)",
            name="ck_source_videos_manual_identity",
        ),
    )

    platform: Mapped[SourcePlatform] = mapped_column(
        str_enum(SourcePlatform, "ck_source_videos_platform")
    )
    platform_video_id: Mapped[str | None] = mapped_column(String(64))
    url: Mapped[str | None] = mapped_column(String(2048))
    caption: Mapped[str | None] = mapped_column(Text())
    published_at: Mapped[datetime | None] = mapped_column(UtcDateTime())
    duration_ms: Mapped[int | None] = mapped_column(Integer())
    # Relative to data_root, e.g. raw/tiktok/<video_id>/source.mp4 (Spec §12).
    file_path: Mapped[str | None] = mapped_column(String(1024), unique=True)
    # SHA-256 hex of the source file.
    hash: Mapped[str | None] = mapped_column(String(64), unique=True)
    source_quality: Mapped[SourceQuality] = mapped_column(
        str_enum(SourceQuality, "ck_source_videos_source_quality"),
        default=SourceQuality.UNKNOWN,
        server_default=SourceQuality.UNKNOWN.value,
    )
    import_status: Mapped[SourceStatus] = mapped_column(
        str_enum(SourceStatus, "ck_source_videos_import_status"),
        default=SourceStatus.DISCOVERED,
        server_default=SourceStatus.DISCOVERED.value,
    )
    # Platform metadata as extracted (e.g. yt-dlp info subset); never cookies/tokens.
    extracted_meta: Mapped[dict[str, Any] | None] = mapped_column(JSON())
    # An original file (platform=manual) may be linked to its TikTok counterpart (Spec §13.2).
    linked_source_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(), ForeignKey("source_videos.id")
    )

    # NULL = real footage. A `SourceOrigin` value (a plain string, so a later kind needs no
    # migration) = made by an AI or an animation: never evidence of a dish (W2).
    origin: Mapped[str | None] = mapped_column(String(16))

    scenes: Mapped[list["Scene"]] = relationship(back_populates="source_video")

    @validates("origin")
    def _known_origin(self, _key: str, value: str | None) -> str | None:
        return None if value is None else SourceOrigin(value).value

    @validates("hash", "file_path")
    def _write_once(self, key: str, value: str | None) -> str | None:
        current = getattr(self, key, None)
        if current is not None and value != current:
            raise ImmutableFieldError(f"source_videos.{key} is immutable once set")
        return value


event.listen(
    SourceVideo.__table__,
    "after_create",
    DDL(SOURCE_IMMUTABLE_TRIGGER_SQL).execute_if(dialect="sqlite"),  # type: ignore[no-untyped-call]
)


class Scene(UuidPkMixin, TimestampMixin, Base):
    __tablename__ = "scenes"
    __table_args__ = (
        Index(
            "ix_scenes_source_video_id_start_ms",
            "source_video_id",
            "start_ms",
            "end_ms",
            unique=True,
        ),
        CheckConstraint("start_ms >= 0 AND end_ms > start_ms", name="ck_scenes_timecode"),
    )

    source_video_id: Mapped[uuid.UUID] = mapped_column(Uuid(), ForeignKey("source_videos.id"))
    start_ms: Mapped[int] = mapped_column(Integer())
    end_ms: Mapped[int] = mapped_column(Integer())
    # Relative keyframe paths, e.g. ["scenes/<id>/keyframe_01.webp"].
    keyframes: Mapped[list[str]] = mapped_column(JSON(), default=list)
    transcript: Mapped[str | None] = mapped_column(Text())
    ocr: Mapped[list[Any] | None] = mapped_column(JSON())
    quality_scores: Mapped[dict[str, Any] | None] = mapped_column(JSON())
    crop_safe: Mapped[bool | None] = mapped_column(Boolean())
    # Detector output on the middle keyframe (intelligence/regions.py `SceneRegions.to_json`):
    # labelled boxes + dish_center / fire_center / lid_open_ms. SQL NULL until a detector runs.
    regions: Mapped[dict[str, Any] | None] = mapped_column(JSON(none_as_null=True))
    # Rhythm of the scene (intelligence/cut_profile.py `compute_cut_profile`): motion, still /
    # action / camera segments, good cut points. SQL NULL until the profile is measured.
    cut_profile: Mapped[dict[str, Any] | None] = mapped_column(JSON(none_as_null=True))
    analysis_version: Mapped[str | None] = mapped_column(String(64))

    source_video: Mapped[SourceVideo] = relationship(back_populates="scenes")
    tags: Mapped[list["SceneTag"]] = relationship(
        back_populates="scene", cascade="all, delete-orphan"
    )


class SceneTag(UuidPkMixin, TimestampMixin, Base):
    __tablename__ = "scene_tags"
    __table_args__ = (
        UniqueConstraint("scene_id", "tag", "source_model", "analysis_version"),
        Index("ix_scene_tags_tag", "tag"),
        CheckConstraint("confidence >= 0 AND confidence <= 1", name="ck_scene_tags_confidence"),
    )

    scene_id: Mapped[uuid.UUID] = mapped_column(Uuid(), ForeignKey("scenes.id", ondelete="CASCADE"))
    tag: Mapped[str] = mapped_column(String(128))
    confidence: Mapped[float] = mapped_column(Float())
    source_model: Mapped[str] = mapped_column(String(128))
    analysis_version: Mapped[str] = mapped_column(String(64))

    scene: Mapped[Scene] = relationship(back_populates="tags")


class Embedding(UuidPkMixin, TimestampMixin, Base):
    """Reference to a vector stored on disk; the vector itself is never stored in SQLite."""

    __tablename__ = "embeddings"
    __table_args__ = (UniqueConstraint("entity_type", "entity_id", "model", "version"),)

    entity_type: Mapped[EmbeddingEntityType] = mapped_column(
        str_enum(EmbeddingEntityType, "ck_embeddings_entity_type")
    )
    entity_id: Mapped[uuid.UUID] = mapped_column(Uuid())
    model: Mapped[str] = mapped_column(String(128))
    vector_ref: Mapped[str] = mapped_column(String(1024))
    version: Mapped[str] = mapped_column(String(64))
