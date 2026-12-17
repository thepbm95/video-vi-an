"""Typed repositories for every persisted aggregate."""

import builtins
import re
import uuid
from typing import Any

from sqlalchemy import func, literal_column, select

from vian_studio.domain.enums import (
    ACTIVE_JOB_STATUSES,
    BrandSnapshotStatus,
    ConceptStatus,
    EmbeddingEntityType,
    EvidenceStatus,
    JobKind,
    JobStatus,
    MusicAssetStatus,
    QcStatus,
    RenderStatus,
    ScriptStatus,
    SourcePlatform,
    SourceStatus,
    TimelineValidationStatus,
)
from vian_studio.domain.errors import MusicRightsError, SecretSettingError
from vian_studio.domain.schemas import ReviewCreate
from vian_studio.models import (
    AiRun,
    BrandSnapshot,
    Concept,
    Embedding,
    FeedbackEvent,
    Job,
    MenuItem,
    MusicAsset,
    RenderJob,
    Review,
    Scene,
    SceneTag,
    SceneUsage,
    Script,
    Setting,
    SourceVideo,
    Timeline,
    TtsAsset,
    VoiceProfile,
)
from vian_studio.models.base import utcnow
from vian_studio.repositories.base import Repository, StatusRepository


class SourceVideoRepository(StatusRepository[SourceVideo, SourceStatus]):
    model = SourceVideo
    status_attr = "import_status"

    def get_by_platform_id(
        self, platform: SourcePlatform, platform_video_id: str
    ) -> SourceVideo | None:
        stmt = select(SourceVideo).where(
            SourceVideo.platform == platform,
            SourceVideo.platform_video_id == platform_video_id,
        )
        return self.session.scalars(stmt).one_or_none()

    def get_by_hash(self, digest: str) -> SourceVideo | None:
        stmt = select(SourceVideo).where(SourceVideo.hash == digest)
        return self.session.scalars(stmt).one_or_none()


class SceneRepository(Repository[Scene]):
    model = Scene

    def list_for_source(self, source_video_id: uuid.UUID) -> builtins.list[Scene]:
        stmt = (
            select(Scene).where(Scene.source_video_id == source_video_id).order_by(Scene.start_ms)
        )
        return builtins.list(self.session.scalars(stmt))

    def list_without_regions(self, source_video_id: uuid.UUID) -> builtins.list[Scene]:
        """Scenes of a source no detector has written `regions` for yet, in time order."""
        stmt = (
            select(Scene)
            .where(Scene.source_video_id == source_video_id, Scene.regions.is_(None))
            .order_by(Scene.start_ms)
        )
        return builtins.list(self.session.scalars(stmt))

    def set_regions(self, scene_id: uuid.UUID, regions: dict[str, Any] | None) -> Scene:
        """Replace the whole JSON value (a fresh dict, so the change is always seen)."""
        scene = self.require(scene_id)
        scene.regions = None if regions is None else dict(regions)
        self.session.flush()
        return scene

    def set_cut_profile(self, scene_id: uuid.UUID, profile: dict[str, Any] | None) -> Scene:
        """Replace the whole JSON value (a fresh dict, so the change is always seen)."""
        scene = self.require(scene_id)
        scene.cut_profile = None if profile is None else dict(profile)
        self.session.flush()
        return scene


class SceneTagRepository(Repository[SceneTag]):
    model = SceneTag


class EmbeddingRepository(Repository[Embedding]):
    model = Embedding

    def get_for(
        self, entity_type: EmbeddingEntityType, entity_id: uuid.UUID, model: str, version: str
    ) -> Embedding | None:
        stmt = select(Embedding).where(
            Embedding.entity_type == entity_type,
            Embedding.entity_id == entity_id,
            Embedding.model == model,
            Embedding.version == version,
        )
        return self.session.scalars(stmt).one_or_none()

    def upsert(
        self,
        entity_type: EmbeddingEntityType,
        entity_id: uuid.UUID,
        model: str,
        version: str,
        vector_ref: str,
    ) -> Embedding:
        """Get-or-create on the natural key; re-running with the same version adds no rows.

        An existing row always gets a fresh `updated_at`: the vector file behind `vector_ref`
        was rewritten, and index fingerprints rely on that timestamp to notice it."""
        row = self.get_for(entity_type, entity_id, model, version)
        if row is None:
            return self.add(
                Embedding(
                    entity_type=entity_type,
                    entity_id=entity_id,
                    model=model,
                    version=version,
                    vector_ref=vector_ref,
                )
            )
        row.vector_ref = vector_ref
        row.updated_at = utcnow()
        self.session.flush()
        return row


class ConceptRepository(StatusRepository[Concept, ConceptStatus]):
    model = Concept


class ScriptRepository(StatusRepository[Script, ScriptStatus]):
    model = Script


class TimelineRepository(StatusRepository[Timeline, TimelineValidationStatus]):
    model = Timeline
    status_attr = "validation_status"


class RenderJobRepository(StatusRepository[RenderJob, RenderStatus]):
    model = RenderJob


class ReviewRepository(Repository[Review]):
    """Reviews are append-only decisions; there is no status update."""

    model = Review

    def add_review(self, render_id: uuid.UUID, data: ReviewCreate) -> Review:
        return self.add(
            Review(
                render_id=render_id,
                reviewer=data.reviewer,
                decision=data.decision,
                notes=data.notes,
            )
        )

    def list_for_render(self, render_id: uuid.UUID) -> builtins.list[Review]:
        stmt = select(Review).where(Review.render_id == render_id).order_by(Review.created_at)
        return builtins.list(self.session.scalars(stmt))


class SceneUsageRepository(Repository[SceneUsage]):
    model = SceneUsage

    def previous_export_scene_ids(
        self, *, exclude_timeline_id: uuid.UUID | None = None
    ) -> frozenset[uuid.UUID]:
        """Scenes of the most recent APPROVED export (Spec §9.3 "hai bản xuất liên tiếp").

        `scene_usage` is written at every review render, but only a render a person approved is
        an export: drafts awaiting review, rejected or failed ones never count. There is no time
        window: the previous export is the newest approved one, however old. The renders of
        `exclude_timeline_id` (the draft being checked) are ignored."""
        approved_at = func.coalesce(RenderJob.status_changed_at, RenderJob.updated_at)
        stmt = (
            select(RenderJob.id)
            .join(SceneUsage, SceneUsage.render_id == RenderJob.id)
            .where(RenderJob.status == RenderStatus.APPROVED)
            .order_by(approved_at.desc(), RenderJob.id)
            .limit(1)
        )
        if exclude_timeline_id is not None:
            stmt = stmt.where(RenderJob.timeline_id != exclude_timeline_id)
        render_id = self.session.scalars(stmt).first()
        if render_id is None:
            return frozenset()
        return frozenset(
            self.session.scalars(
                select(SceneUsage.scene_id).where(SceneUsage.render_id == render_id)
            )
        )


class AiRunRepository(Repository[AiRun]):
    model = AiRun


class BrandSnapshotRepository(StatusRepository[BrandSnapshot, BrandSnapshotStatus]):
    model = BrandSnapshot

    def find_by_content(self, source_url: str, content_hash: str) -> BrandSnapshot | None:
        """The snapshot for this exact capture (the natural key), whatever its status."""
        stmt = select(BrandSnapshot).where(
            BrandSnapshot.source_url == source_url, BrandSnapshot.content_hash == content_hash
        )
        return self.session.scalars(stmt).one_or_none()

    def list_approved(self) -> builtins.list[BrandSnapshot]:
        """Snapshots supplying active menu data. Normally zero or one (approval supersedes)."""
        stmt = (
            select(BrandSnapshot)
            .where(BrandSnapshot.status == BrandSnapshotStatus.APPROVED)
            .order_by(BrandSnapshot.approved_at, BrandSnapshot.id)
        )
        return builtins.list(self.session.scalars(stmt))

    def approved_menu_items(self) -> builtins.list[MenuItem]:
        """Every item (any status) of the single approved snapshot, by name then id.

        Empty when no snapshot is approved, and also when more than one is: the menu is then
        ambiguous, so nothing counts as approved."""
        approved = self.list_approved()
        if len(approved) != 1:
            return []
        return MenuItemRepository(self.session).list_for_snapshot(approved[0].id)


class MenuItemRepository(StatusRepository[MenuItem, EvidenceStatus]):
    model = MenuItem

    def list_for_snapshot(self, snapshot_id: uuid.UUID) -> builtins.list[MenuItem]:
        stmt = (
            select(MenuItem)
            .where(MenuItem.snapshot_id == snapshot_id)
            .order_by(MenuItem.canonical_name, MenuItem.id)
        )
        return builtins.list(self.session.scalars(stmt))


class VoiceProfileRepository(Repository[VoiceProfile]):
    model = VoiceProfile


class TtsAssetRepository(StatusRepository[TtsAsset, QcStatus]):
    model = TtsAsset
    status_attr = "qc_status"


class MusicAssetRepository(StatusRepository[MusicAsset, MusicAssetStatus]):
    model = MusicAsset

    def _before_status_change(self, obj: MusicAsset, status: MusicAssetStatus) -> None:
        if status is not MusicAssetStatus.ACTIVE:
            return
        if not (obj.rights_note or "").strip() or not (obj.approved_by or "").strip():
            raise MusicRightsError("music asset needs rights_note and approved_by to be active")
        if obj.approved_at is None:
            obj.approved_at = utcnow()


class JobRepository(StatusRepository[Job, JobStatus]):
    model = Job

    def find_active(self, kind: JobKind, dedupe_key: str) -> Job | None:
        stmt = select(Job).where(
            Job.kind == kind,
            Job.dedupe_key == dedupe_key,
            Job.status.in_(ACTIVE_JOB_STATUSES),
        )
        return self.session.scalars(stmt).one_or_none()


_SECRET_KEY_TOKENS = frozenset(
    {
        "apikey",
        "secret",
        "password",
        "passwd",
        "token",
        "cookie",
        "cookies",
        "credential",
        "credentials",
        "pin",
    }
)


def _looks_secret(key: str) -> bool:
    lowered = key.lower()
    tokens = set(re.split(r"[^a-z0-9]+", lowered))
    return bool(tokens & _SECRET_KEY_TOKENS) or "api_key" in lowered or "apikey" in lowered


class FeedbackEventRepository(Repository[FeedbackEvent]):
    """Rows are written through `record_feedback_event` (same transaction as the change); these
    are the plain reads."""

    model = FeedbackEvent

    def list_for_timeline(self, timeline_id: uuid.UUID) -> builtins.list[FeedbackEvent]:
        stmt = (
            select(FeedbackEvent)
            .where(FeedbackEvent.timeline_id == timeline_id)
            .order_by(
                FeedbackEvent.created_at,
                literal_column("feedback_events.rowid"),
                FeedbackEvent.id,
            )
        )
        return builtins.list(self.session.scalars(stmt))

    def list_for_batch(self, batch_id: uuid.UUID) -> builtins.list[FeedbackEvent]:
        stmt = (
            select(FeedbackEvent)
            .where(FeedbackEvent.batch_id == batch_id)
            .order_by(
                FeedbackEvent.created_at,
                literal_column("feedback_events.rowid"),
                FeedbackEvent.id,
            )
        )
        return builtins.list(self.session.scalars(stmt))


class SettingRepository(Repository[Setting]):
    """Non-secret settings only; secret-looking keys are rejected (secrets stay in `.env`)."""

    model = Setting

    def get_value(self, key: str, default: Any = None) -> Any:
        setting = self.get(key)
        return default if setting is None else setting.value

    def set(self, key: str, value: Any) -> Setting:
        if _looks_secret(key):
            raise SecretSettingError(f"refusing to store secret-like setting {key!r} in DB")
        setting = self.get(key)
        if setting is None:
            return self.add(Setting(key=key, value=value))
        setting.value = value
        self.session.flush()
        return setting


__all__ = [
    "AiRunRepository",
    "BrandSnapshotRepository",
    "ConceptRepository",
    "EmbeddingRepository",
    "FeedbackEventRepository",
    "JobRepository",
    "MenuItemRepository",
    "MusicAssetRepository",
    "RenderJobRepository",
    "Repository",
    "ReviewRepository",
    "SceneRepository",
    "SceneTagRepository",
    "SceneUsageRepository",
    "ScriptRepository",
    "SettingRepository",
    "SourceVideoRepository",
    "StatusRepository",
    "TimelineRepository",
    "TtsAssetRepository",
    "VoiceProfileRepository",
]
