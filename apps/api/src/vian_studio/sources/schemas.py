"""Value objects exchanged between the extractor adapter and the import service."""

from datetime import datetime
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from vian_studio.domain.enums import SourceOrigin


class DiscoveredVideo(BaseModel):
    """One extractor listing entry. Fields the extractor omitted stay `None`.

    `platform_video_id` and `url` are required for ingestion, but the adapter still reports
    entries lacking them so the importer can count what it skipped.
    """

    model_config = ConfigDict(frozen=True)

    platform_video_id: str | None = None
    url: str | None = None
    caption: str | None = None
    published_at: datetime | None = None
    duration_ms: int | None = None
    # Small, non-sensitive subset of the extractor output (never cookies or tokens).
    extracted_meta: dict[str, Any] = Field(default_factory=dict)


class DownloadResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    path: Path
    extension: str
    size_bytes: int


class ManualImport(BaseModel):
    """Operator-supplied metadata for a local original."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    caption: str | None = Field(default=None, max_length=5000)
    published_at: datetime | None = None
    duration_ms: int | None = Field(default=None, ge=0)
    # A clip an AI or an animation made (not real footage): its audio is cut at import, it is
    # labelled so, and it is never evidence of a dish. `origin_ref` says what asked for it
    # (kept in `extracted_meta`), e.g. the idea and the Flow package.
    origin: SourceOrigin | None = None
    origin_ref: dict[str, Any] | None = None
    animated_lines: tuple[str, ...] | None = None


class SyncSummary(BaseModel):
    """Outcome of one `sync_channel` run. A failed discovery sets `error` and touches no rows."""

    discovered: int = 0
    created: int = 0
    existing: int = 0
    duplicates: int = 0  # the same video id listed more than once in one run
    skipped_missing_metadata: int = 0
    skipped: list[str] = Field(default_factory=list)  # one reason per skipped entry
    downloaded: int = 0
    duplicate_content: int = 0  # downloaded bytes identical to an already stored source
    failed: int = 0
    error: str | None = None
    retryable: bool = False
    errors: list[str] = Field(default_factory=list)
