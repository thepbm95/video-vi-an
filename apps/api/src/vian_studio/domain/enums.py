"""String enums for every persisted state-machine value (Spec §11, §14, §15)."""

from enum import StrEnum


class SourcePlatform(StrEnum):
    TIKTOK = "tiktok"
    MANUAL = "manual"


class SourceOrigin(StrEnum):
    """What made a source clip when it is NOT real footage of the restaurant (phase B, W2).

    `source_videos.origin` is NULL for real footage; one of these for a clip an AI or an
    animation made. Such a clip may fill a missing shot but is never evidence of a dish."""

    FLOW = "flow"
    ANIMATED = "animated"


class SourceQuality(StrEnum):
    """Spec §15.2: original files win; platform copies only above threshold."""

    ORIGINAL = "original"
    PLATFORM_OK = "platform_ok"
    PLATFORM_LOW = "platform_low"
    UNKNOWN = "unknown"


class SourceStatus(StrEnum):
    """Source lifecycle: the ingest/analyze part of the Spec §14 pipeline."""

    DISCOVERED = "discovered"
    DOWNLOADING = "downloading"
    DOWNLOADED = "downloaded"
    ANALYZING = "analyzing"
    INDEXED = "indexed"
    ELIGIBLE = "eligible"
    BLOCKED = "blocked"
    FAILED = "failed"


class EmbeddingEntityType(StrEnum):
    SCENE = "scene"
    KEYFRAME = "keyframe"
    MENU_ITEM = "menu_item"


class ContentPillar(StrEnum):
    FOOD_CRAVING = "food_craving"
    BRAND_STORY = "brand_story"
    TREND = "trend"


class ConceptStatus(StrEnum):
    PROPOSED = "proposed"
    SHORTLISTED = "shortlisted"
    SCRIPTING = "scripting"
    VALIDATED = "validated"
    REJECTED = "rejected"
    ARCHIVED = "archived"


class ScriptStatus(StrEnum):
    DRAFT = "draft"
    VALIDATED = "validated"
    HUMAN_REVIEW = "human_review"
    REJECTED = "rejected"
    SUPERSEDED = "superseded"


class TimelineValidationStatus(StrEnum):
    PENDING = "pending"
    VALID = "valid"
    INVALID = "invalid"
    HUMAN_REVIEW = "human_review"


class RenderStatus(StrEnum):
    """Render lifecycle: the render/review part of the Spec §14 pipeline."""

    QUEUED = "queued"
    RENDERING_PREVIEW = "rendering_preview"
    TECHNICAL_QC = "technical_qc"
    RENDERING_REVIEW = "rendering_review"
    EDITORIAL_QC = "editorial_qc"
    AWAITING_HUMAN_REVIEW = "awaiting_human_review"
    APPROVED = "approved"
    REJECTED = "rejected"
    REVISION_REQUESTED = "revision_requested"
    FAILED = "failed"


class ReviewDecision(StrEnum):
    APPROVED = "approved"
    REJECTED = "rejected"
    REVISION_REQUESTED = "revision_requested"


class AiRunStatus(StrEnum):
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    INVALID_OUTPUT = "invalid_output"
    REFUSED = "refused"


class BrandSnapshotStatus(StrEnum):
    STAGED = "staged"
    APPROVED = "approved"
    REJECTED = "rejected"
    SUPERSEDED = "superseded"


class EvidenceStatus(StrEnum):
    """Menu/dish evidence (Spec §15.4)."""

    VERIFIED = "verified"
    PROVISIONAL = "provisional"
    CONFLICT = "conflict"
    UNKNOWN = "unknown"


class QcStatus(StrEnum):
    PENDING = "pending"
    PASSED = "passed"
    FAILED = "failed"


class JobKind(StrEnum):
    SOURCE_SYNC = "source_sync"
    # Reserved: no producer and no worker handler (downloads run inline inside `source_sync`).
    # Kept, not removed, because the value is part of the 0001 CHECK constraint, the OpenAPI
    # contract and the retry route; removing it would need a table-rebuilding migration for no
    # gain. Do not enqueue it; see RESERVED_JOB_KINDS.
    SOURCE_DOWNLOAD = "source_download"
    SOURCE_IMPORT = "source_import"
    SOURCE_ANALYZE = "source_analyze"
    SOURCE_INDEX = "source_index"
    # Reserved: the website menu sync and its handler were removed (the menu comes from the
    # owner's file). Kept because old rows may hold the value and removing it would need a
    # migration; see RESERVED_JOB_KINDS.
    BRAND_SYNC = "brand_sync"
    CONCEPT_GENERATE = "concept_generate"
    # Reserved: the voice-over preview endpoints and their handler were removed. Kept because old
    # rows may hold the value and removing it would need a migration; see RESERVED_JOB_KINDS.
    TTS_GENERATE = "tts_generate"
    MUSIC_IMPORT = "music_import"
    VOICE_SAMPLE = "voice_sample"
    RENDER_PREVIEW = "render_preview"
    RENDER_REVIEW = "render_review"
    EDITORIAL_QC = "editorial_qc"
    # Reserved: the scheduler that queued it and the job handler were removed; cleanup runs only
    # by hand (`python -m vian_studio.jobs.maintenance`). Kept because old rows may hold the
    # value and removing it would need a migration; see RESERVED_JOB_KINDS.
    CLEANUP = "cleanup"
    EXPORT = "export"


# Job kinds that exist in the schema but have no handler on purpose.
RESERVED_JOB_KINDS: frozenset[JobKind] = frozenset(
    {JobKind.SOURCE_DOWNLOAD, JobKind.TTS_GENERATE, JobKind.CLEANUP, JobKind.BRAND_SYNC}
)


class JobStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"


ACTIVE_JOB_STATUSES: frozenset[JobStatus] = frozenset({JobStatus.QUEUED, JobStatus.RUNNING})


class MusicAssetStatus(StrEnum):
    PENDING = "pending"
    ACTIVE = "active"
    RETIRED = "retired"


class FeedbackKind(StrEnum):
    """What a "Báo sai" report says is wrong with a script."""

    WRONG_DISH = "wrong_dish"  # Sai món
    BAD_CUT = "bad_cut"  # Cắt ghép sai
    BAD_IDEA = "bad_idea"  # Ý tưởng không hợp
    OTHER = "other"  # Khác


class FeedbackEffect(StrEnum):
    """What a report does to one scene (intelligence/corrections.py)."""

    RELABEL = "relabel"  # not `wrong_dish`, is `right_dish`
    DEMOTE = "demote"  # ranked lower by scene search
