"""Seed sources/scenes (and timelines) for validator and render tests."""

import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session, sessionmaker
from tests.helpers.scenes import quality

from vian_studio.config import Settings
from vian_studio.domain.enums import SourcePlatform, SourceStatus, TimelineValidationStatus
from vian_studio.models import Concept, Scene, Script, SourceVideo, Timeline
from vian_studio.planning.schemas import SceneBounds, TimelineDraft


@dataclass
class Library:
    """Scene ids (as strings, the form timelines use) with their bounds and source files."""

    bounds: dict[str, SceneBounds] = field(default_factory=dict)
    sources: list[uuid.UUID] = field(default_factory=list)
    files: list[Path] = field(default_factory=list)

    @property
    def scene_ids(self) -> list[str]:
        return list(self.bounds)


def seed_library(
    settings: Settings,
    factory: sessionmaker[Session],
    *,
    scenes: int = 7,
    source_files: Sequence[Path] | None = None,
    scene_start_ms: int = 10_000,
    scene_length_ms: int = 6_000,
    source_duration_ms: int = 40_000,
    transcripts: dict[int, str] | None = None,
    write_files: bool = True,
) -> Library:
    """`scenes` scenes spread round-robin over `max(1, len(source_files))` sources.

    Without `source_files` each source is a 1-byte placeholder (validator tests need only the
    file to exist). With real files, scene `i` lives in file `i % n` at a start that grows with
    `i // n`, so scenes of one source never overlap."""
    library = Library()
    files = list(source_files) if source_files else []
    count = len(files) or 3
    with factory() as session:
        for index in range(count):
            source = SourceVideo(
                platform=SourcePlatform.TIKTOK,
                platform_video_id=uuid.uuid4().hex[:16],
                import_status=SourceStatus.INDEXED,
                duration_ms=source_duration_ms,
            )
            session.add(source)
            session.flush()
            path = (
                files[index] if files else settings.data_root / "raw" / f"s{index}" / "source.mp4"
            )
            if write_files and not files:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(b"x")
            source.file_path = path.resolve().relative_to(settings.data_root.resolve()).as_posix()
            library.sources.append(source.id)
            library.files.append(path)
        for i in range(scenes):
            source_index = i % count
            start = scene_start_ms + scene_length_ms * (i // count) + (500 * (i // count))
            scene = Scene(
                source_video_id=library.sources[source_index],
                start_ms=start,
                end_ms=start + scene_length_ms,
                keyframes=[],
                transcript=(transcripts or {}).get(i),
                quality_scores=quality(),
                analysis_version="media-v1",
            )
            session.add(scene)
            session.flush()
            library.bounds[str(scene.id)] = SceneBounds(
                scene.start_ms, scene.end_ms, str(library.sources[source_index])
            )
        session.commit()
    return library


def seed_timeline(
    factory: sessionmaker[Session],
    draft: TimelineDraft,
    *,
    status: TimelineValidationStatus = TimelineValidationStatus.VALID,
    report: dict[str, Any] | None = None,
) -> uuid.UUID:
    """Store `draft` like `PlanningService._persist_timeline` does."""
    with factory() as session:
        concept = Concept(pillar=draft.timeline.pillar, prompt_version="concept-v1", summary="s")
        script = Script(
            concept=concept,
            version=1,
            hook=draft.timeline.hook,
            body="\n".join(b.description for b in draft.beats),
            caption=draft.timeline.caption,
        )
        row = Timeline(
            script=script,
            schema_version=draft.timeline.schema_version,
            data=draft.timeline.model_dump(mode="json"),
            validation_status=status,
            validation_report={
                "beats": [beat.model_dump(mode="json") for beat in draft.beats],
                "voiceover_allowed": True,
                **(report or {}),
            },
        )
        session.add(row)
        session.commit()
        return row.id
