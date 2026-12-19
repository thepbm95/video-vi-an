"""`RenderService.render(timeline_id, quality)`: validated timeline -> one MP4 under the data root.

Order of work (nothing is spent before the cheap checks pass):
1. load the stored timeline as a `TimelineDraft` under the CURRENT database (scene bounds, menu,
   licensed music); a stored timeline the schema no longer accepts is `invalid`, not a crash;
2. `TimelineValidator` (blocked/superseded scenes, source files, previous export, unverified
   claims and dish names, unlicensed music, text safe zone, voice-over limits); errors mark the
   timeline `invalid` and raise `TimelineInvalidError` (terminal) before any row or file exists;
3. one active `render_jobs` row per timeline: a rerun reuses it (a failed or in-progress row, or
   one waiting for review), a decided row (rejected / revision requested) stays as history and a
   new row starts, an approved row is never replaced, and any stray extra active rows are
   superseded; `new_attempt=True` (the first job of the render pipeline) starts a new attempt
   (old review file, usage and reports go);
4. assets by id only: source files from `scenes -> source_videos` (clips AND panels), music
   through its approved asset id, the voice-over through `TtsService` with a `TtsRequest`
   built from the approved timeline (script, dish claims, the clip texts actually shown) -
   never from caller free text;
   the end card from the saved restaurant info (Cài đặt > Thông tin nhà hàng) only - none saved:
   no card and an `end_card_skipped` warning (info too long for the card: the filter-graph
   builder drops the invitation, then the card, with the same warning code);
5. the FFmpeg plan (`FilterGraphBuilder`) runs as an argument list with the staging directory as
   its working directory; output goes to a temp file in `renders/<render_id>/` and is moved to
   `draft.mp4` (preview) or `final.mp4` (review) atomically; scratch files never survive;
6. the review render writes `scene_usage` (delete-then-insert for every render of the timeline,
   so a rerun never doubles it) and `timeline.json` (Spec §12).

A failure marks the row `failed` with a sanitized `last_error` (terminal errors) or leaves it for
the job retry (transient ones: timeouts, busy files). `output_path`, `qc_report["artifacts"]`
describe the files; technical/editorial QC add their own keys to the same `qc_report`.
"""

import json
import logging
import os
import shutil
import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from datetime import datetime
from pathlib import Path
from typing import Any

from pydantic import ValidationError
from sqlalchemy import delete, select
from sqlalchemy.orm import Session, sessionmaker

from vian_studio.brand.restaurant import load_restaurant_info, map_file
from vian_studio.config import Settings, resolve_under_data_root
from vian_studio.domain.enums import RenderStatus, SourceOrigin, TimelineValidationStatus
from vian_studio.domain.errors import InvalidMediaError, NotFoundError, UnsafePathError
from vian_studio.domain.fingerprint import timeline_fingerprint
from vian_studio.intelligence.corrections import removed_by_scene, strip_dishes
from vian_studio.intelligence.dish_labels import owner_dishes_by_ref
from vian_studio.intelligence.regions import needs_lid_time
from vian_studio.intelligence.scene_motion import window_camera_motion
from vian_studio.jobs.runner import sanitize_error
from vian_studio.jobs.schemas import JobError, RetryableJobError
from vian_studio.media.ffmpeg import (
    FfmpegTools,
    MediaCommandError,
    MediaToolTimeoutError,
    run_tool,
)
from vian_studio.media.probe import MediaInfo, MediaProbe
from vian_studio.media.quality import keyframe_luma
from vian_studio.models import RenderJob, Scene, SceneUsage, Timeline, TtsAsset, VoiceProfile
from vian_studio.models.base import utcnow
from vian_studio.planning.claims import ClaimChecker, scene_clip_text
from vian_studio.planning.effects import stored_scene_ids
from vian_studio.planning.formats import format_of
from vian_studio.planning.schemas import (
    PlanningContext,
    SceneBounds,
    TimelineDraft,
    animated_scene_min_ms,
    validate_output,
)
from vian_studio.planning.schemas import Timeline as SchemaTimeline
from vian_studio.rendering.audio_policy import music_asset_id
from vian_studio.rendering.edge_black import (
    EdgeReading,
    edge_use_warnings,
    read_head,
    read_tail,
)
from vian_studio.rendering.end_card import EndCardContent, content_from_info
from vian_studio.rendering.filtergraph import (
    SCENE_EDGE_GUARD_MS,
    ClipAsset,
    FfmpegPlan,
    FilterGraphBuilder,
    FilterGraphError,
    MusicInput,
    RenderAssets,
    RenderQuality,
    VoiceoverAsset,
    scene_read_bounds,
)
from vian_studio.rendering.music import MusicLibrary
from vian_studio.rendering.region_avoid import FrameRegions, scene_region_assets
from vian_studio.rendering.source_text import SourceBox, keyframe_size, scene_source_boxes
from vian_studio.rendering.subtitles import find_font
from vian_studio.rendering.text_snapshot import render_text_snapshot
from vian_studio.rendering.threejs.graph import SceneCues, color_issue, heavy_text, scene_cues
from vian_studio.rendering.threejs.layers import has_3d, render_layers
from vian_studio.rendering.validator import (
    SceneRow,
    TimelineValidator,
    ValidationIssue,
    ValidationReport,
    approved_menu,
    load_scene_rows,
)
from vian_studio.sources.storage import sha256_file
from vian_studio.speech.protocols import TtsRequest, VoiceoverDisabledError
from vian_studio.speech.qc import PronunciationQc
from vian_studio.speech.service import TtsService, audio_file

logger = logging.getLogger(__name__)

# A timeline has at most one render in these states (rows decided by a person stay as history).
ACTIVE_RENDER_STATUSES: frozenset[RenderStatus] = frozenset(
    {
        RenderStatus.QUEUED,
        RenderStatus.RENDERING_PREVIEW,
        RenderStatus.TECHNICAL_QC,
        RenderStatus.RENDERING_REVIEW,
        RenderStatus.EDITORIAL_QC,
        RenderStatus.AWAITING_HUMAN_REVIEW,
        RenderStatus.APPROVED,
    }
)
_FILE_NAMES = {RenderQuality.PREVIEW: "draft.mp4", RenderQuality.REVIEW: "final.mp4"}
_PROGRESS = {RenderQuality.PREVIEW: 0.3, RenderQuality.REVIEW: 0.6}
_MAX_SCHEMA_ISSUES = 20
# `code: text` like every render warning; the web shows the code in plain words.
END_CARD_MISSING_WARNING = (
    "end_card_skipped: chưa nhập Thông tin nhà hàng (Cài đặt) nên video không có thẻ kết thúc"
)


END_CARD_PLACE_CARD_WARNING = (
    "end_card_place_card: cảnh cuối đã là thẻ địa chỉ quán nên không thêm thẻ kết thúc thường nữa"
)
PLACE_CARD_TEMPLATE = "place_card"  # animated template of the address card (rendering/threejs)


def _ends_with_place_card(timeline: SchemaTimeline, rows: Mapping[str, SceneRow]) -> bool:
    """The last clip is a scene of an animated address card (`extracted_meta["animated"]`)."""
    clips = timeline.tracks.video
    row = rows.get(clips[-1].scene_id) if clips else None
    if row is None or row.source.origin != SourceOrigin.ANIMATED.value:
        return False
    animated = (row.source.extracted_meta or {}).get("animated")
    return isinstance(animated, Mapping) and animated.get("template") == PLACE_CARD_TEMPLATE


class RenderError(JobError):
    """The render cannot be produced from what is stored (terminal)."""


class TimelineInvalidError(RenderError):
    """The timeline failed validation; nothing was rendered."""

    def __init__(self, report: ValidationReport) -> None:
        super().__init__(f"the timeline cannot be rendered: {report.summary()}"[:1500])
        self.report = report


class RenderStateError(RenderError):
    """The timeline's render is in a state that forbids this request (e.g. already approved)."""


class RenderTransientError(RetryableJobError):
    """Timeout or busy file while rendering; the same job may succeed later."""


@dataclass(frozen=True)
class VoiceoverUse:
    asset_id: str
    start_ms: int
    duration_ms: int
    max_duration_ms: int
    needs_pronunciation_review: bool


@dataclass(frozen=True)
class RenderArtifact:
    render_id: uuid.UUID
    timeline_id: uuid.UUID
    quality: RenderQuality
    path: Path
    relative_path: str
    duration_ms: int
    width: int
    height: int
    fps: float
    size_bytes: int
    sha256: str
    expected_duration_ms: int
    time_points: tuple[int, ...]
    warnings: tuple[str, ...] = ()
    voiceover: VoiceoverUse | None = None
    end_card_ms: int = 0

    def to_json(self) -> dict[str, Any]:
        return {
            "render_id": str(self.render_id),
            "timeline_id": str(self.timeline_id),
            "quality": self.quality.value,
            "relative_path": self.relative_path,
            "duration_ms": self.duration_ms,
            "width": self.width,
            "height": self.height,
            "fps": round(self.fps, 3),
            "size_bytes": self.size_bytes,
            "sha256": self.sha256,
            "expected_duration_ms": self.expected_duration_ms,
            "time_points": list(self.time_points),
            "warnings": list(self.warnings),
            "end_card_ms": self.end_card_ms,
            "voiceover": None
            if self.voiceover is None
            else {
                "asset_id": self.voiceover.asset_id,
                "start_ms": self.voiceover.start_ms,
                "duration_ms": self.voiceover.duration_ms,
                "max_duration_ms": self.voiceover.max_duration_ms,
                "needs_pronunciation_review": self.voiceover.needs_pronunciation_review,
            },
        }


@dataclass
class _Resolved:
    assets: RenderAssets
    warnings: list[str] = field(default_factory=list)
    voiceover: VoiceoverUse | None = None


def render_dir(settings: Settings, render_id: uuid.UUID) -> Path:
    return resolve_under_data_root(f"renders/{render_id}", settings=settings)


class RenderService:
    def __init__(
        self,
        settings: Settings,
        factory: sessionmaker[Session],
        validator: TimelineValidator,
        tools: FfmpegTools,
        *,
        tts: TtsService | None = None,
        pronunciation: PronunciationQc | None = None,
        builder: FilterGraphBuilder | None = None,
    ) -> None:
        self.settings = settings
        self.factory = factory
        self.validator = validator
        self.tools = tools
        self.tts = tts
        # Without one, every new voice-over is recorded as "pronunciation_qc: skipped".
        self.pronunciation = pronunciation
        self.builder = builder or FilterGraphBuilder(settings)
        self.music = MusicLibrary(settings, factory, tools)
        self.probe = MediaProbe(tools)

    # ------------------------------------------------------------------ public API
    def render(
        self,
        timeline_id: uuid.UUID,
        quality: RenderQuality,
        *,
        voiceover_audio: Path | None = None,
        final_attempt: bool = False,
        new_attempt: bool = False,
    ) -> RenderArtifact:
        """Render `quality` of the stored timeline. `voiceover_audio` is the uploaded recording
        for the manual voice-over provider (a path inside the data root). On the job's LAST
        attempt (`final_attempt`) a transient failure marks the row `failed` ("retries
        exhausted") instead of leaving it in a rendering state nobody will resume.
        `new_attempt` drops what the row's last attempt left (review file, scene usage, QC
        reports) before rendering; without it a re-render keeps them until it succeeds."""
        draft = self.timeline_draft(timeline_id)
        report = self.validator.validate(draft, timeline_id=timeline_id)
        if not report.ok:
            self._mark_invalid(timeline_id, report)
            raise TimelineInvalidError(report)
        render_id = self._begin(timeline_id, quality, new_attempt=new_attempt)
        try:
            artifact = self._produce(draft, timeline_id, render_id, quality, voiceover_audio)
            self._finish(draft, report, artifact)
        except RetryableJobError as exc:
            self._note_error(render_id, exc, failed=final_attempt, exhausted=final_attempt)
            raise
        except MediaToolTimeoutError as exc:
            self._note_error(render_id, exc, failed=final_attempt, exhausted=final_attempt)
            raise RenderTransientError(sanitize_error(str(exc))) from exc
        except OSError as exc:
            self._note_error(render_id, exc, failed=final_attempt, exhausted=final_attempt)
            raise RenderTransientError(
                sanitize_error(f"{type(exc).__name__} while rendering: {exc}")
            ) from exc
        except BaseException as exc:
            self._note_error(render_id, exc, failed=True)
            raise
        return artifact

    def timeline_draft(self, timeline_id: uuid.UUID) -> TimelineDraft:
        """The stored timeline as a validated draft under today's database."""
        with self.factory() as session:
            row = session.get(Timeline, timeline_id)
            if row is None:
                raise NotFoundError(f"timeline {timeline_id} not found")
            data: dict[str, Any] = json.loads(json.dumps(row.data))
            stored = dict(row.validation_report or {})
            ids = stored_scene_ids(data) if isinstance(data, dict) else []
            rows = load_scene_rows(session, ids)
            removed = removed_by_scene(session, ids)
            owner = owner_dishes_by_ref(session, ids)
            terms, menu_ids = approved_menu(session)
            refs = {f"menu_item:{item}" for item in menu_ids}
            music_ids = MusicLibrary(self.settings, self.factory, self.tools).active_ids()
        texts = {
            scene_id: scene_clip_text(row.scene.transcript, row.scene.ocr)
            for scene_id, row in rows.items()
        }
        refs |= {f"scene_text:{scene_id}" for scene_id, text in texts.items() if text}
        # A scene the owner confirmed for a dish is citable without any text (like at planning).
        refs |= {f"scene_text:{scene_id}" for scene_id, dishes in owner.items() if dishes}
        context = PlanningContext(
            pillar=str(data.get("pillar")),
            scenes={
                scene_id: SceneBounds(
                    row.scene.start_ms,
                    row.scene.end_ms,
                    str(row.scene.source_video_id),
                    animated_scene_min_ms(
                        row.source.origin,
                        row.scene.start_ms,
                        row.scene.end_ms,
                        source_duration_ms=row.source.duration_ms,
                        extracted_meta=row.source.extracted_meta,
                        ocr_text=scene_clip_text(None, row.scene.ocr) or None,
                    ),
                )
                for scene_id, row in rows.items()
            },
            evidence_refs=frozenset(refs),
            dish_checker=ClaimChecker(self.validator.resolver, texts, removed, owner),
            menu_terms=terms,
            voiceover_allowed=bool(stored.get("voiceover_allowed", True)),
            music_asset_ids=music_ids,
            video_format=format_of(stored, data.get("pillar")),
        )
        try:
            return validate_output(
                TimelineDraft, {"beats": stored.get("beats", []), "timeline": data}, context
            )
        except ValidationError as exc:
            issues = tuple(
                ValidationIssue(
                    "schema",
                    "error",
                    str(error["msg"]).removeprefix("Value error, "),
                    ".".join(str(part) for part in error["loc"]) or None,
                )
                for error in exc.errors(include_url=False)[:_MAX_SCHEMA_ISSUES]
            )
            report = ValidationReport(issues)
            self._mark_invalid(timeline_id, report)
            raise TimelineInvalidError(report) from exc

    # ------------------------------------------------------------------ row management
    def _mark_invalid(self, timeline_id: uuid.UUID, report: ValidationReport) -> None:
        with self.factory() as session:
            row = session.get(Timeline, timeline_id)
            if row is None:
                return
            row.validation_status = TimelineValidationStatus.INVALID
            row.validation_report = {
                **(row.validation_report or {}),
                "render_validation": report.to_json(),
            }
            session.commit()

    def _begin(
        self, timeline_id: uuid.UUID, quality: RenderQuality, *, new_attempt: bool
    ) -> uuid.UUID:
        """Find or create THE render row of the timeline and put it in its rendering state."""
        stale_final: Path | None = None
        with self.factory() as session:
            rows = list(
                session.scalars(
                    select(RenderJob)
                    .where(RenderJob.timeline_id == timeline_id)
                    .order_by(RenderJob.created_at, RenderJob.id)
                )
            )
            active = [row for row in rows if row.status in ACTIVE_RENDER_STATUSES]
            if any(row.status is RenderStatus.APPROVED for row in active):
                raise RenderStateError("this timeline already has an approved render")
            target = active[-1] if active else None
            for extra in active[:-1]:
                self._supersede(extra, target)
            if target is None:
                failed = [r for r in rows if r.status is RenderStatus.FAILED and not _superseded(r)]
                target = failed[-1] if failed else None
            if target is None:
                target = RenderJob(timeline_id=timeline_id)
                session.add(target)
                session.flush()
            timeline = session.get(Timeline, timeline_id)
            current_text = render_text_snapshot(timeline.data if timeline else None)
            current_data = timeline_fingerprint(timeline.data if timeline else None)
            if new_attempt:  # nothing of the last attempt stays
                target.qc_report = {"rendered_text": current_text, "rendered_data": current_data}
                target.output_path = None
                stale_final = (
                    render_dir(self.settings, target.id) / _FILE_NAMES[RenderQuality.REVIEW]
                )
                self._drop_usage(session, timeline_id)
            else:
                prev_qc = dict(target.qc_report or {})
                if "rendered_text" not in prev_qc:
                    prev_qc["rendered_text"] = current_text
                prev_qc["rendered_data"] = current_data  # this render is made of the data now
                target.qc_report = prev_qc
            target.status = (
                RenderStatus.RENDERING_PREVIEW
                if quality is RenderQuality.PREVIEW
                else RenderStatus.RENDERING_REVIEW
            )
            target.status_changed_at = utcnow()
            target.last_error = None
            target.progress = 0.0
            session.commit()
            render_id = target.id
        if stale_final is not None:
            stale_final.unlink(missing_ok=True)
        return render_id

    @staticmethod
    def _supersede(extra: RenderJob, target: RenderJob | None) -> None:
        extra.status = RenderStatus.FAILED
        extra.status_changed_at = utcnow()
        extra.last_error = "superseded by a newer render of the same timeline"
        extra.qc_report = {"superseded_by": str(target.id) if target is not None else None}

    @staticmethod
    def _drop_usage(session: Session, timeline_id: uuid.UUID) -> None:
        own = select(RenderJob.id).where(RenderJob.timeline_id == timeline_id)
        session.execute(delete(SceneUsage).where(SceneUsage.render_id.in_(own)))

    def _note_error(
        self, render_id: uuid.UUID, exc: BaseException, *, failed: bool, exhausted: bool = False
    ) -> None:
        prefix = "retries exhausted: " if exhausted else ""
        message = sanitize_error(f"{prefix}{type(exc).__name__}: {exc}")
        log_rel: str | None = None
        try:
            directory = render_dir(self.settings, render_id)
            directory.mkdir(parents=True, exist_ok=True)
            (directory / "render.log").write_text(message + "\n", encoding="utf-8")
            log_rel = f"renders/{render_id}/render.log"
        except OSError:
            pass
        with self.factory() as session:
            row = session.get(RenderJob, render_id)
            if row is None:
                return
            row.last_error = message
            if log_rel is not None:
                row.log_path = log_rel
            if failed:
                row.status = RenderStatus.FAILED
                row.status_changed_at = utcnow()
            session.commit()

    # ------------------------------------------------------------------ production
    def _produce(
        self,
        draft: TimelineDraft,
        timeline_id: uuid.UUID,
        render_id: uuid.UUID,
        quality: RenderQuality,
        voiceover_audio: Path | None,
    ) -> RenderArtifact:
        resolved = self._resolve_assets(draft, voiceover_audio)
        directory = render_dir(self.settings, render_id)
        directory.mkdir(parents=True, exist_ok=True)
        token = uuid.uuid4().hex
        work = directory / f".work-{token}"
        temp = directory / f".{_FILE_NAMES[quality]}.{token}.tmp.mp4"
        final = directory / _FILE_NAMES[quality]
        try:
            assets = resolved.assets
            if self.settings.render_threejs and has_3d(draft):  # 3D layers first (task J2)
                layers = render_layers(
                    self.settings,
                    self.builder,
                    draft,
                    assets,
                    work / "3d",
                    ffmpeg=self.tools.ffmpeg,
                )
                assets = replace(assets, threejs=layers.layers)
                resolved.warnings += layers.warnings
                for effect, clip, spent, software in layers.timings:
                    logger.info("3D %s clip %d: %d ms%s", effect, clip, spent, software * " (sw)")
                for effect, clip in layers.cached:
                    logger.info("3D %s clip %d: read back from the cache", effect, clip)
            plan = self.builder.build(
                draft,
                assets,
                quality=quality,
                ffmpeg=self.tools.ffmpeg,
                output=temp,
            )
            self._run(plan, work)
            info = self.probe.probe(temp)  # a bad render never replaces the previous good file
            os.replace(temp, final)
        except FilterGraphError as exc:
            raise RenderError(str(exc)) from exc
        except InvalidMediaError as exc:
            raise RenderError(f"the render is not a playable video: {exc}") from exc
        finally:
            temp.unlink(missing_ok=True)
            shutil.rmtree(work, ignore_errors=True)
        return RenderArtifact(
            render_id=render_id,
            timeline_id=timeline_id,
            quality=quality,
            path=final,
            relative_path=f"renders/{render_id}/{_FILE_NAMES[quality]}",
            duration_ms=info.duration_ms,
            width=info.display_width,
            height=info.display_height,
            fps=info.fps,
            size_bytes=final.stat().st_size,
            sha256=sha256_file(final),
            expected_duration_ms=plan.expected_duration_ms,
            time_points=plan.time_points,
            warnings=(*plan.warnings, *resolved.warnings),
            voiceover=resolved.voiceover,
            end_card_ms=plan.end_card_ms,
        )

    def _run(self, plan: FfmpegPlan, work: Path) -> None:
        work.mkdir(parents=True, exist_ok=True)
        for staged in plan.staged:
            target = work / staged.name
            if staged.text is not None:
                target.write_text(staged.text, encoding="utf-8", newline="\n")
            elif staged.data is not None:
                target.write_bytes(staged.data)
            elif staged.copy_from is not None:
                shutil.copyfile(staged.copy_from, target)
        sources = [Path(part) for part in plan.argv[1:] if part and Path(part).is_absolute()]
        try:
            run_tool(
                plan.argv,
                timeout=self.settings.render_timeout_s,
                paths=(*sources, plan.output, work),
                cwd=work,
            )
        except MediaCommandError as exc:
            raise RenderError(f"ffmpeg failed to render the timeline: {exc.output}") from exc

    # ------------------------------------------------------------------ assets
    def _resolve_assets(self, draft: TimelineDraft, voiceover_audio: Path | None) -> _Resolved:
        timeline = draft.timeline
        with self.factory() as session:
            rows = load_scene_rows(session, timeline.scene_ids)
        clips: dict[str, ClipAsset] = {}
        probed: dict[Path, MediaInfo] = {}
        # per source file: how it opens / ends (probed only for a scene at that edge)
        head_reads: dict[Path, EdgeReading] = {}
        tail_reads: dict[Path, EdgeReading] = {}
        edge_warnings: list[str] = []  # held black and dark runs at a clip's edge
        # per scene: where it is used (clips and the panels of collages) and the window each reads
        windows: dict[str, list[tuple[str, int, int]]] = {}
        for number, used in enumerate(timeline.tracks.video):
            windows.setdefault(used.scene_id, []).append(
                (f"clip {number}", used.source_in_ms, used.source_out_ms)
            )
            for panel in used.panels:
                windows.setdefault(panel.scene_id, []).append(
                    (f"clip {number} panel", panel.source_in_ms, panel.source_out_ms)
                )
        infos: dict[str, MediaInfo] = {}  # per scene: its source's picture size (3D cues)
        color_off: dict[str, str] = {}  # per scene: why its source is not BT.709 (3D)
        ocr_scenes: set[str] = set()  # scenes with text burned in: no swirl (3D)
        # only the scenes of a warm_bloom clip are measured for brightness (bloom_strength)
        bloom_scenes = {c.scene_id for c in timeline.tracks.video if c.look == "warm_bloom"}
        for scene_id in timeline.scene_ids:  # clips and panels
            row = rows.get(scene_id)
            if row is None or not row.source.file_path:
                raise RenderError(f"scene {scene_id!r} has no source file")
            path = resolve_under_data_root(row.source.file_path, settings=self.settings)
            if path not in probed:
                try:
                    probed[path] = self.probe.probe(path)
                except InvalidMediaError as exc:
                    raise RenderError(
                        f"the source of scene {scene_id!r} is unreadable: {exc}"
                    ) from exc
            info = probed[path]
            infos[scene_id] = info
            if self.settings.render_threejs and (colour := color_issue(info)) is not None:
                color_off[scene_id] = colour  # no 3D site is cut from it (J2-fix)
            if self.settings.render_threejs and heavy_text(row.scene.ocr, self._keyframe_size):
                ocr_scenes.add(scene_id)  # enough burned-in text that swirl smears it
            # What of the scene may be read: its bounds less the edge guard (the analysis proxy's
            # frame grid is not the file's, so a neighbouring shot may begin or end a fraction of
            # a frame inside the recorded boundary), never past the source (as recorded, and as
            # the file really is). A scene that ends with the file has no neighbour, so no end
            # guard: its end is within one guard of the shortest known length of the file.
            lengths = [info.video_duration_ms or info.duration_ms]
            if row.source.duration_ms is not None:
                lengths.append(row.source.duration_ms)
            file_end = min(lengths)
            at_start = row.scene.start_ms == 0  # no neighbouring shot before it
            at_end = row.scene.end_ms >= file_end - SCENE_EDGE_GUARD_MS  # ... nor after it
            if at_start and path not in head_reads:
                head_reads[path] = read_head(self.tools.ffmpeg, path)
            if at_end and path not in tail_reads:
                tail_reads[path] = read_tail(self.tools.ffmpeg, path, file_end)
            lead = head_reads[path].hold_ms if at_start else 0
            tail = tail_reads[path].hold_ms if at_end else 0
            readable_from, readable_until = scene_read_bounds(
                row.scene.start_ms,
                row.scene.end_ms,
                file_end,
                lead,
                tail,
            )
            # What each use of the scene reads of its file's edges (its REAL window, not the
            # scene's): the black held, and a fade or outro read as the source is, never held.
            uses = windows.get(scene_id) or [
                (f"scene {scene_id}", row.scene.start_ms, row.scene.end_ms)
            ]
            soft_head = head_reads[path].soft_ms if at_start else 0
            soft_tail = tail_reads[path].soft_ms if at_end else 0
            for where, use_in, use_out in uses:
                for message in edge_use_warnings(
                    scene_id,
                    where,
                    use_in,
                    use_out,
                    file_end=file_end,
                    lead=lead,
                    tail=tail,
                    soft_head=soft_head,
                    soft_tail=soft_tail,
                    readable_from=readable_from,
                    readable_until=readable_until,
                ):
                    if message not in edge_warnings:
                        logger.warning(message)
                        edge_warnings.append(message)
            mean_luma, clipped_share = (
                self._scene_luma(row.scene) if scene_id in bloom_scenes else (None, None)
            )
            clips[scene_id] = ClipAsset(
                path, info.has_audio, readable_until, readable_from, mean_luma, clipped_share
            )

        music: MusicInput | None = None
        music_id = music_asset_id(timeline.tracks.audio, self.settings)
        if music_id is not None:
            asset = self.music.approved(music_id)
            music = MusicInput(self.music.audio_file(asset), asset.duration_ms)
        source_text: dict[str, tuple[SourceBox, ...]] = {}
        dish_focus: dict[str, tuple[float, float]] = {}
        region_avoid: dict[str, FrameRegions] = {}
        steam_focus: dict[str, tuple[float, float]] = {}
        lid_time_scenes = frozenset(
            scene_id for scene_id, row in rows.items() if needs_lid_time(row.scene.regions)
        )
        sizes: dict[str, tuple[int, int] | None] = {}
        for scene_id in timeline.scene_ids:
            if (row := rows.get(scene_id)) is None:
                continue
            if self.settings.render_text_looks:  # text that keeps clear of the clip's own text
                found = scene_source_boxes(row.scene.ocr, self.settings, sizes)
                if found:
                    source_text[scene_id] = found
            known = scene_region_assets(row.scene.regions, self.settings, sizes)  # R3
            if known.dish is not None:
                dish_focus[scene_id] = known.dish  # text keeps off the dish; a zoom aims at it
            if known.avoid is not None:
                region_avoid[scene_id] = known.avoid  # ... and off the dishes and the faces
            if known.steam is not None:
                steam_focus[scene_id] = known.steam  # steam over the pot's mouth or the dish
        cues: dict[str, SceneCues] = {}
        if self.settings.render_threejs:  # what the 3D overlays may draw on (fire, steam)
            for clip in timeline.tracks.video:
                row = rows.get(clip.scene_id)
                if clip.overlay_3d is None or row is None or clip.scene_id in cues:
                    continue
                info = infos[clip.scene_id]
                lid_given = any(
                    c.scene_id == clip.scene_id
                    and c.overlay_3d == "steam3"
                    and c.steam_open_ms is not None
                    for c in timeline.tracks.video
                )
                cue = scene_cues(
                    row.scene.regions,
                    info.display_width,
                    info.display_height,
                    row.scene.start_ms,
                    lid_given=lid_given,
                )
                if clip.overlay_3d == "logo3d":  # the logo keeps off the clip's own text
                    found = source_text.get(clip.scene_id) or scene_source_boxes(
                        row.scene.ocr, self.settings, {}
                    )
                    rows_px = tuple((top, bottom) for _, top, _, bottom in found)
                    if rows_px:
                        cue = replace(cue or SceneCues(), text_rows=rows_px)
                if cue is not None:
                    cues[clip.scene_id] = cue
        resolved = _Resolved(
            RenderAssets(
                clips,
                None,
                music,
                find_font(self.settings),
                source_text=source_text,
                dish_focus=dish_focus,
                region_avoid=region_avoid,
                steam_focus=steam_focus,
                lid_time_scenes=lid_time_scenes,
                scene_cues=cues,
                color_off=color_off,
                ocr_scenes=frozenset(ocr_scenes),
                steam_motion=self._steam_motion(timeline, rows, clips),
            ),
            warnings=edge_warnings,
        )
        card = self._end_card(timeline, rows, resolved.warnings)
        resolved.assets = replace(resolved.assets, end_card=card)
        voice = self._voiceover(draft, rows, voiceover_audio, resolved.warnings)
        if voice is not None:
            asset_row, use = voice
            resolved.voiceover = use
            resolved.assets = replace(
                resolved.assets,
                voiceover=VoiceoverAsset(audio_file(self.settings, asset_row), use.duration_ms),
            )
        return resolved

    def _keyframe_size(self, relative: str) -> tuple[int, int] | None:
        return keyframe_size(relative, self.settings)

    def _steam_motion(
        self, timeline: SchemaTimeline, rows: Mapping[str, Any], clips: Mapping[str, ClipAsset]
    ) -> dict[int, float]:
        """How much the picture moves over the steam window of each clip with steam (2D, or steam3
        with `render_threejs` on) whose scene has regions: over STEAM_MAX_CAMERA_MOTION the
        builder draws no steam there (J2-fix round 3). Not measured (no regions, or the decode
        fails): left out, the steam is placed as before."""
        motions: dict[int, float] = {}
        for index, clip in enumerate(timeline.tracks.video):
            wants = self.settings.render_steam and (
                clip.steam or (self.settings.render_threejs and clip.overlay_3d == "steam3")
            )
            row = rows.get(clip.scene_id)
            if not wants or row is None or row.scene.regions is None:
                continue
            opened = clip.steam_open_ms or 0
            seconds = min(clip.duration_ms - opened, self.settings.regions_motion_max_s * 1000)
            if seconds <= 0:
                continue
            try:
                motions[index] = window_camera_motion(
                    run_tool,
                    self.tools.ffmpeg,
                    clips[clip.scene_id].source,
                    (clip.source_in_ms + opened) / 1000,
                    seconds / 1000,
                    self.settings.regions_motion_fps,
                )
            except (MediaCommandError, MediaToolTimeoutError, OSError, ValueError) as exc:
                logger.warning("steam: camera motion of clip %d not measured: %s", index, exc)
        return motions

    def _scene_luma(self, scene: Scene) -> tuple[float | None, float | None]:
        """(mean luma 0-255, share of clipped-white pixels) of the scene's keyframes. Without a
        readable keyframe the stored mean brightness (analysis) stands in; else unknown."""
        paths: list[Path] = []
        for keyframe in scene.keyframes or []:
            try:
                paths.append(resolve_under_data_root(keyframe, settings=self.settings))
            except (UnsafePathError, ValueError, OSError):  # outside the data root: not read
                continue
        measured = keyframe_luma(paths)
        if measured is not None:
            return measured
        stored = (scene.quality_scores or {}).get("brightness")
        if isinstance(stored, int | float) and not isinstance(stored, bool):
            return float(stored) * 255.0, None
        return None, None

    def _end_card(
        self, timeline: SchemaTimeline, rows: Mapping[str, SceneRow], warnings: list[str]
    ) -> EndCardContent | None:
        """The end card's content when the timeline asks for one: the saved restaurant info, the
        saved invitation else the script's CTA. No info: no card and a warning, never an error.
        (Info that does not fit the card is handled by `FilterGraphBuilder`: invitation first,
        then the card, with the same warning code.) A timeline whose last clip is already the
        animated address card gets no second card (a mild warning says why)."""
        if not timeline.end_card:
            return None
        if _ends_with_place_card(timeline, rows):
            warnings.append(END_CARD_PLACE_CARD_WARNING)
            return None
        with self.factory() as session:
            info = load_restaurant_info(session)
        if info is None:
            warnings.append(END_CARD_MISSING_WARNING)
            return None
        cta = next((o.text for o in reversed(timeline.tracks.text) if o.style == "cta"), None)
        return content_from_info(info, map_file(self.settings, info.map_upload_id), cta)

    def _voiceover(
        self,
        draft: TimelineDraft,
        rows: dict[str, SceneRow],
        recording: Path | None,
        warnings: list[str],
    ) -> tuple[TtsAsset, VoiceoverUse] | None:
        timeline = draft.timeline
        plan = timeline.tracks.audio.voiceover
        if not plan.enabled or not plan.script or plan.start_ms is None:
            return None  # `Voiceover.enabled` first: a disabled plan never reaches TTS
        if self.tts is None or self.settings.tts_provider == "none":
            warnings.append("voiceover_disabled: voice-over is turned off; rendered without it")
            return None
        profile = self._voice_profile(plan.voice_profile_id)
        if profile is None:
            warnings.append("voiceover_no_voice: no active voice profile; rendered without it")
            return None
        provider, voice = profile.provider, profile.provider_voice_id
        if provider == "manual" and recording is None:
            warnings.append(
                "voiceover_recording_missing: upload the recording for this draft and render again"
            )
            return None
        clip_ids = timeline.scene_ids  # panels are shown too
        with self.factory() as session:
            removed = removed_by_scene(session, clip_ids)  # Báo sai: not this scene's dish
        clip_texts = tuple(
            text
            for scene_id in clip_ids
            if (row := rows.get(scene_id)) is not None
            and (
                text := strip_dishes(
                    scene_clip_text(row.scene.transcript, row.scene.ocr),
                    removed.get(scene_id, ()),
                )
            )
        )
        request = TtsRequest(
            text=plan.script,
            provider=provider,
            voice=voice,
            video_duration_ms=timeline.duration_ms,
            enabled=True,
            max_duration_ms=plan.max_duration_ms,
            clip_texts=clip_texts,
            dish_names=tuple(
                claim.dish_name
                for claim in timeline.claims
                if claim.kind == "dish_name" and claim.dish_name
            ),
            source_audio=recording if provider == "manual" else None,
        )
        try:
            asset = self.tts.get_or_create(request)
        except VoiceoverDisabledError:
            warnings.append("voiceover_disabled: voice-over is turned off; rendered without it")
            return None
        review = self._pronunciation_review(asset, plan.script, warnings)
        if review and not any(w.startswith("pronunciation_qc: skipped") for w in warnings):
            warnings.append(
                "voiceover_pronunciation_review: a person must listen to the voice-over"
            )
        return asset, VoiceoverUse(
            asset_id=str(asset.id),
            start_ms=plan.start_ms,
            duration_ms=asset.duration_ms,
            max_duration_ms=plan.max_duration_ms,
            needs_pronunciation_review=review,
        )

    def _pronunciation_review(self, asset: TtsAsset, script: str, warnings: list[str]) -> bool:
        """Run (once per cached asset) the pronunciation check; True when a person must listen.

        Never blocks a render: a missing or failing transcriber records `skipped` on the asset
        and adds a warning, and a flagged read only raises the review flag."""
        assert self.tts is not None
        stored = (asset.provider_meta or {}).get("pronunciation_qc")
        transcriber = self.pronunciation.transcriber if self.pronunciation is not None else None
        can_compare = transcriber is not None and getattr(transcriber, "available", True)
        if not isinstance(stored, dict) or (stored.get("skipped") and can_compare):
            qc = self.pronunciation or PronunciationQc(
                self.settings, self.factory, None, self.tts.guard
            )
            try:
                report = qc.check(asset, script)
            except Exception as exc:  # a broken QC must never fail the render
                logger.warning("pronunciation QC failed: %s", type(exc).__name__)
                report = qc.skip(asset, "qc_error")
            stored = report.to_json()
        if stored.get("skipped"):
            warnings.append(
                "pronunciation_qc: skipped (no working transcriber; the ml extra provides one); "
                "the voice-over was not compared with its script, so a person must listen to it"
            )
        return bool(stored.get("human_review"))

    def _voice_profile(self, profile_id: str | None) -> VoiceProfile | None:
        with self.factory() as session:
            if profile_id:
                try:
                    profile = session.get(VoiceProfile, uuid.UUID(profile_id))
                except ValueError:
                    return None
            else:
                profile = session.scalars(
                    select(VoiceProfile)
                    .where(
                        VoiceProfile.provider == self.settings.tts_provider,
                        VoiceProfile.active.is_(True),
                    )
                    .order_by(VoiceProfile.created_at, VoiceProfile.id)
                ).first()
            if profile is not None:
                session.expunge(profile)
            return profile

    # ------------------------------------------------------------------ persistence
    def _finish(
        self, draft: TimelineDraft, report: ValidationReport, artifact: RenderArtifact
    ) -> None:
        timeline = draft.timeline
        now = utcnow()
        with self.factory() as session:
            row = session.get(RenderJob, artifact.render_id)
            if row is None:
                raise RenderError(f"render {artifact.render_id} disappeared")
            previous = dict(row.qc_report or {})
            artifacts = {
                **previous.get("artifacts", {}),
                artifact.quality.value: artifact.to_json(),
            }
            if artifact.quality is RenderQuality.REVIEW:  # final.mp4 was rebuilt: old verdicts go
                previous.pop("editorial", None)
                previous["technical"] = {
                    k: v for k, v in previous.get("technical", {}).items() if k != "review"
                }
            row.qc_report = {
                **previous,
                "artifacts": artifacts,
                "warnings": list(artifact.warnings),
                "validation": report.to_json(),
            }
            row.output_path = artifact.relative_path
            if row.status is not RenderStatus.REVISION_REQUESTED:
                row.status = RenderStatus.TECHNICAL_QC
                row.last_error = None
            row.status_changed_at = now
            row.progress = _PROGRESS[artifact.quality]
            stored = session.get(Timeline, artifact.timeline_id)
            if stored is not None:
                if stored.validation_status is TimelineValidationStatus.INVALID:
                    stored.validation_status = TimelineValidationStatus.VALID  # the cause is gone
                stored.validation_report = {
                    **(stored.validation_report or {}),
                    "render_validation": report.to_json(),
                }
            if artifact.quality is RenderQuality.REVIEW:
                self._drop_usage(session, artifact.timeline_id)
                session.add_all(
                    SceneUsage(
                        scene_id=uuid.UUID(scene_id),
                        render_id=artifact.render_id,
                        used_at=now,
                        duration_ms=clip.duration_ms,
                    )
                    for clip in timeline.tracks.video
                    for scene_id in (clip.scene_id, *(panel.scene_id for panel in clip.panels))
                )
            session.commit()
        self._write_timeline_json(draft, report, artifact, now)

    def _write_timeline_json(
        self,
        draft: TimelineDraft,
        report: ValidationReport,
        artifact: RenderArtifact,
        now: datetime,
    ) -> None:
        target = render_dir(self.settings, artifact.render_id) / "timeline.json"
        document = {
            "timeline": draft.timeline.model_dump(mode="json"),
            "beats": [beat.model_dump(mode="json") for beat in draft.beats],
            "validation": report.to_json(),
            "render": artifact.to_json(),
            "rendered_at": now.isoformat(),
        }
        text = json.dumps(document, ensure_ascii=False, indent=2)
        temp = target.with_name(f".timeline.{uuid.uuid4().hex}.tmp")
        try:
            temp.write_text(text, encoding="utf-8")
            os.replace(temp, target)
        finally:
            temp.unlink(missing_ok=True)


def _superseded(row: RenderJob) -> bool:
    return bool((row.qc_report or {}).get("superseded_by"))


__all__ = [
    "ACTIVE_RENDER_STATUSES",
    "RenderArtifact",
    "RenderError",
    "RenderService",
    "RenderStateError",
    "RenderTransientError",
    "TimelineInvalidError",
    "VoiceoverUse",
    "render_dir",
]
