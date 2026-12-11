"""Brand/menu snapshots, AI run audit, voice/TTS, licensed music and settings (Spec §11)."""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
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
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from vian_studio.domain.enums import (
    AiRunStatus,
    BrandSnapshotStatus,
    EvidenceStatus,
    MusicAssetStatus,
    QcStatus,
)
from vian_studio.models.base import Base, TimestampMixin, UtcDateTime, UuidPkMixin, str_enum


class BrandSnapshot(UuidPkMixin, TimestampMixin, Base):
    __tablename__ = "brand_snapshots"
    __table_args__ = (
        UniqueConstraint("source_url", "content_hash"),
        Index("ix_brand_snapshots_status", "status"),
        CheckConstraint(
            "status != 'approved' OR (approved_by IS NOT NULL AND trim(approved_by) != '')",
            name="ck_brand_snapshots_approval",
        ),
    )

    source_url: Mapped[str] = mapped_column(String(2048))
    fetched_at: Mapped[datetime] = mapped_column(UtcDateTime())
    content_hash: Mapped[str] = mapped_column(String(64))
    # Relative path to the raw capture, e.g. brand/snapshots/<id>/page.html (Spec §12).
    raw_ref: Mapped[str | None] = mapped_column(String(1024))
    extracted_data: Mapped[dict[str, Any]] = mapped_column(JSON(), default=dict)
    status: Mapped[BrandSnapshotStatus] = mapped_column(
        str_enum(BrandSnapshotStatus, "ck_brand_snapshots_status"),
        default=BrandSnapshotStatus.STAGED,
        server_default=BrandSnapshotStatus.STAGED.value,
    )
    approved_by: Mapped[str | None] = mapped_column(String(120))
    approved_at: Mapped[datetime | None] = mapped_column(UtcDateTime())

    menu_items: Mapped[list["MenuItem"]] = relationship(
        back_populates="snapshot", cascade="all, delete-orphan"
    )


class MenuItem(UuidPkMixin, TimestampMixin, Base):
    __tablename__ = "menu_items"
    __table_args__ = (UniqueConstraint("snapshot_id", "canonical_name"),)

    snapshot_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(), ForeignKey("brand_snapshots.id", ondelete="CASCADE")
    )
    canonical_name: Mapped[str] = mapped_column(String(255))
    aliases: Mapped[list[str]] = mapped_column(JSON(), default=list)
    evidence_ref: Mapped[str | None] = mapped_column(String(1024))
    status: Mapped[EvidenceStatus] = mapped_column(
        str_enum(EvidenceStatus, "ck_menu_items_status"),
        default=EvidenceStatus.UNKNOWN,
        server_default=EvidenceStatus.UNKNOWN.value,
    )

    snapshot: Mapped[BrandSnapshot] = relationship(back_populates="menu_items")


class AiRun(UuidPkMixin, TimestampMixin, Base):
    """Audit row per AI call. Stores hashes/usage only, never prompts with secrets."""

    __tablename__ = "ai_runs"
    __table_args__ = (
        Index("ix_ai_runs_created_at", "created_at"),
        Index("ix_ai_runs_purpose_input_hash", "purpose", "input_hash"),
    )

    provider: Mapped[str] = mapped_column(String(64))
    model: Mapped[str] = mapped_column(String(128))
    purpose: Mapped[str] = mapped_column(String(64))
    prompt_version: Mapped[str] = mapped_column(String(64))
    input_hash: Mapped[str] = mapped_column(String(64))
    usage: Mapped[dict[str, Any]] = mapped_column(JSON(), default=dict)
    estimated_cost: Mapped[float] = mapped_column(Float(), default=0.0, server_default="0")
    result_status: Mapped[AiRunStatus] = mapped_column(
        str_enum(AiRunStatus, "ck_ai_runs_result_status")
    )
    output_ref: Mapped[str | None] = mapped_column(String(1024))
    error: Mapped[str | None] = mapped_column(Text())


class VoiceProfile(UuidPkMixin, TimestampMixin, Base):
    __tablename__ = "voice_profiles"
    __table_args__ = (UniqueConstraint("provider", "provider_voice_id"),)

    provider: Mapped[str] = mapped_column(String(64))
    provider_voice_id: Mapped[str] = mapped_column(String(128))
    display_name: Mapped[str] = mapped_column(String(120))
    language: Mapped[str] = mapped_column(String(16), default="vi", server_default="vi")
    approved_sample_path: Mapped[str | None] = mapped_column(String(1024))
    active: Mapped[bool] = mapped_column(Boolean(), default=False, server_default="0")


class TtsAsset(UuidPkMixin, TimestampMixin, Base):
    __tablename__ = "tts_assets"
    __table_args__ = (UniqueConstraint("voice_profile_id", "text_hash"),)

    text_hash: Mapped[str] = mapped_column(String(64))
    voice_profile_id: Mapped[uuid.UUID] = mapped_column(Uuid(), ForeignKey("voice_profiles.id"))
    # Relative path, e.g. tts/<tts_asset_id>/voiceover.mp3 (Spec §12).
    audio_path: Mapped[str] = mapped_column(String(1024))
    duration_ms: Mapped[int] = mapped_column(Integer())
    provider_meta: Mapped[dict[str, Any]] = mapped_column(JSON(), default=dict)
    qc_status: Mapped[QcStatus] = mapped_column(
        str_enum(QcStatus, "ck_tts_assets_qc_status"),
        default=QcStatus.PENDING,
        server_default=QcStatus.PENDING.value,
    )


MUSIC_ACTIVE_RIGHTS_CHECK = (
    "status != 'active' OR ("
    "rights_note IS NOT NULL AND trim(rights_note) != '' "
    "AND approved_by IS NOT NULL AND trim(approved_by) != '')"
)


class MusicAsset(UuidPkMixin, TimestampMixin, Base):
    """Licensed music; cannot be `active` without a rights note and an approver."""

    __tablename__ = "music_assets"
    __table_args__ = (
        Index("ix_music_assets_status", "status"),
        CheckConstraint(MUSIC_ACTIVE_RIGHTS_CHECK, name="ck_music_assets_active_rights"),
    )

    title: Mapped[str] = mapped_column(String(255))
    file_path: Mapped[str] = mapped_column(String(1024), unique=True)
    hash: Mapped[str] = mapped_column(String(64), unique=True)
    duration_ms: Mapped[int] = mapped_column(Integer())
    rights_note: Mapped[str | None] = mapped_column(Text())
    approved_by: Mapped[str | None] = mapped_column(String(120))
    approved_at: Mapped[datetime | None] = mapped_column(UtcDateTime())
    status: Mapped[MusicAssetStatus] = mapped_column(
        str_enum(MusicAssetStatus, "ck_music_assets_status"),
        default=MusicAssetStatus.PENDING,
        server_default=MusicAssetStatus.PENDING.value,
    )


class Setting(TimestampMixin, Base):
    """Non-secret key/value settings. Secrets live only in `.env` (enforced by repository)."""

    __tablename__ = "settings"

    key: Mapped[str] = mapped_column(String(128), primary_key=True)
    value: Mapped[Any] = mapped_column(JSON())
