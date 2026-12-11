"""SQLAlchemy models. Importing this package registers every table on `Base.metadata`."""

from vian_studio.models.audit import AuditEvent
from vian_studio.models.base import Base
from vian_studio.models.brand import (
    AiRun,
    BrandSnapshot,
    MenuItem,
    MusicAsset,
    Setting,
    TtsAsset,
    VoiceProfile,
)
from vian_studio.models.content import (
    Concept,
    RenderJob,
    Review,
    SceneUsage,
    Script,
    Timeline,
)
from vian_studio.models.dish_label import DishLabel
from vian_studio.models.feedback import FeedbackItem, FeedbackScene
from vian_studio.models.feedback_event import FeedbackEvent
from vian_studio.models.job import Job, ScheduleSlot
from vian_studio.models.source import Embedding, Scene, SceneTag, SourceVideo

__all__ = [
    "AiRun",
    "AuditEvent",
    "Base",
    "BrandSnapshot",
    "Concept",
    "DishLabel",
    "Embedding",
    "FeedbackEvent",
    "FeedbackItem",
    "FeedbackScene",
    "Job",
    "MenuItem",
    "MusicAsset",
    "RenderJob",
    "Review",
    "Scene",
    "SceneTag",
    "SceneUsage",
    "ScheduleSlot",
    "Script",
    "Setting",
    "SourceVideo",
    "Timeline",
    "TtsAsset",
    "VoiceProfile",
]
