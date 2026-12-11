"""Shared environment for the real-FFmpeg render tests: sources, scenes, a stored timeline."""

import shutil
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker
from tests.helpers import media_factory
from tests.helpers.brand import seed_snapshot
from tests.helpers.media_factory import ffmpeg_binary
from tests.helpers.render_seed import Library, seed_library, seed_timeline
from tests.helpers.scenes import make_factory
from tests.helpers.timelines import make_draft, make_effect_draft

from vian_studio.brand.evidence import EvidenceResolver
from vian_studio.config import Settings
from vian_studio.media.ffmpeg import FfmpegTools, resolve_tools
from vian_studio.models import RenderJob
from vian_studio.planning.schemas import TimelineDraft
from vian_studio.qc.technical import TechnicalQcService
from vian_studio.rendering.service import ACTIVE_RENDER_STATUSES, RenderService
from vian_studio.rendering.subtitles import find_font
from vian_studio.rendering.validator import TimelineValidator
from vian_studio.speech.service import build_tts_service

SOURCE_SECONDS = 21
NEUTRAL_DISH = "Món không xuất hiện trong video"
# 15 s: the shortest allowed target keeps the real renders fast
PLAN = (
    ("hook", 2000),
    ("preparation", 3000),
    ("food", 3000),
    ("experience", 4000),
    ("interaction", 3000),
)


@dataclass
class Env:
    settings: Settings
    factory: sessionmaker[Session]
    library: Library
    draft: TimelineDraft
    timeline_id: uuid.UUID
    tools: FfmpegTools
    service: RenderService
    qc: TechnicalQcService

    def rows(self) -> list[RenderJob]:
        with self.factory() as session:
            rows = list(session.scalars(select(RenderJob).order_by(RenderJob.created_at)))
            session.expunge_all()
            return rows

    def active(self) -> list[RenderJob]:
        return [row for row in self.rows() if row.status in ACTIVE_RENDER_STATUSES]


def build_env(
    settings: Settings,
    sources: list[Path],
    *,
    voiceover: dict[str, object] | None = None,
    transcripts: dict[int, str] | None = None,
    claims: Callable[[Library], list[dict[str, object]]] | None = None,
    menu: list[tuple[str, list[str]]] | None = None,
    tts: bool = False,
    extra_scenes: int = 0,
    edit: Callable[[dict[str, Any], Library], None] | None = None,
) -> Env:
    if find_font(settings) is None:
        pytest.skip("no system font with Vietnamese support for on-screen text")
    factory = make_factory(settings)
    # The dish guard fails closed without an approved menu, so every environment has one.
    seed_snapshot(factory, menu or [(NEUTRAL_DISH, [])])
    files = []
    for source in sources:
        target = settings.data_root / "raw" / source.stem / "source.mp4"
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
        files.append(target)
    library = seed_library(
        settings,
        factory,
        source_files=files,
        scenes=len(PLAN) + extra_scenes,
        scene_start_ms=1_000,
        source_duration_ms=SOURCE_SECONDS * 1000,
        transcripts=transcripts,
    )
    extra: dict[str, object] = {}
    if voiceover is not None:
        extra["voiceover"] = voiceover
    if claims is not None:
        extra["claims"] = claims(library)
    if edit is None:
        draft = make_draft(library.bounds, plan=PLAN, **extra)
    else:
        change = edit
        draft = make_effect_draft(
            library.bounds, lambda raw: change(raw, library), plan=PLAN, **extra
        )
    timeline_id = seed_timeline(factory, draft)
    tools = resolve_tools(settings)
    resolver = EvidenceResolver(settings, factory)
    service = RenderService(
        settings,
        factory,
        TimelineValidator(settings, factory, resolver),
        tools,
        tts=build_tts_service(settings, factory) if tts else None,
    )
    return Env(
        settings, factory, library, draft, timeline_id, tools, service,
        TechnicalQcService(settings, tools),
    )  # fmt: skip


def make_media_sources(root: Path) -> list[Path]:
    """Audio+landscape, VFR+no audio, rotated 90 degrees+no audio: 21 s each."""
    ffmpeg_binary()
    return [
        media_factory.two_scenes_with_audio(root / "audio.mp4", seconds_each=SOURCE_SECONDS / 2),
        media_factory.vfr_like(root / "vfr.mp4", seconds=SOURCE_SECONDS),
        media_factory.rotated(root / "rot.mp4", rotation=90, seconds=SOURCE_SECONDS),
    ]
