"""Editorial QC of a review render by Claude, and what happens next (Spec §17.2, §14).

`EditorialQcService.check(render_id)` builds the Claude request from the rendered file and the
stored plan: a storyboard of frames taken at the rendered time points (the middle of each clip,
at most `claude_max_images`, saved under `renders/<id>/storyboard/`), the timeline and beats, a
text transcript of what the viewer sees and hears (clip speech, on-screen text, the voice-over
script; it is assembled from the plan, not recognised from the audio), the technical report and
the hooks of recent drafts. Claude is reached through the `ClaudePlanner` over the
`ClaudeClient` protocol (the logged-in Claude Code CLI; no API key, no network client here).

Outcomes (the `render_jobs` row and its `qc_report["editorial"]` record the verdict and the
disposition; a verdict is never re-asked, so a retried job does not spend quota twice):
- `pass`          -> `awaiting_human_review`;
- `human_review`  -> `awaiting_human_review` with a warning for the reviewer;
- `revise`        -> `revision_requested`, a `reviews` row by `editorial-qc` carrying the issues
  (the next planning call reads it as negative feedback) and ONE `concept_generate` job
  (`dedupe_key=revision:<timeline id>`, payload `revision_depth`). The loop guard: a timeline
  that already is an automatic revision (`validation_report["revision_depth"]`, stamped by the
  planning handler) or already asked for one (`revision_requested`) is not revised again; it goes
  to a person with the warning `revision_limit_reached`.
When Claude cannot answer at all (not installed, not logged in, invalid output twice) the draft
goes to a person with an "unavailable" warning; transient failures (usage limit, timeout) are
raised for the job retry and change nothing.
"""

import io
import shutil
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from PIL import Image
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from vian_studio.config import Settings, resolve_under_data_root
from vian_studio.domain.enums import JobKind, RenderStatus, ReviewDecision
from vian_studio.domain.errors import UnsafePathError
from vian_studio.domain.fingerprint import timeline_fingerprint
from vian_studio.jobs.runner import sanitize_error
from vian_studio.jobs.schemas import JobError, RetryableJobError, WaitingJobError
from vian_studio.jobs.service import JobService
from vian_studio.media.ffmpeg import FfmpegTools, MediaCommandError, extract_frame_png
from vian_studio.models import RenderJob, Review, Scene, Timeline
from vian_studio.models.base import utcnow
from vian_studio.planning.claims import scene_clip_text
from vian_studio.planning.effects import stored_scene_ids
from vian_studio.planning.formats import format_of
from vian_studio.planning.prompts import EditorialQcRequest
from vian_studio.planning.schemas import EditorialQcResult, QcIssue
from vian_studio.planning.service import ClaudePlanner, persist_ai_runs

MAX_AUTO_REVISIONS = 1
REVIEWER = "editorial-qc"
RECENT_HOOKS = 10
STORYBOARD_MAX_PX = 540
_NOTES_CHARS = 1500


class EditorialQcStateError(JobError):
    """The render is missing or not waiting for editorial QC (terminal)."""


@dataclass(frozen=True)
class _Disposition:
    action: str  # awaiting_human_review | revision_requested | revision_limit_reached
    warning: str | None

    def to_json(self) -> dict[str, Any]:
        return {"action": self.action, "warning": self.warning}


def _issue_line(issue: QcIssue) -> str:
    where = f" @{issue.at_ms} ms" if issue.at_ms is not None else ""
    return f"[{issue.severity}] {issue.code}{where}: {issue.message}"


def _edited_unrendered(render: RenderJob, timeline: Timeline) -> bool:
    """True when the draft's data differs from the data the render was made of (a person's edit
    after the render started). A render recorded before this check has no fingerprint: False."""
    rendered = (render.qc_report or {}).get("rendered_data")
    return isinstance(rendered, str) and rendered != timeline_fingerprint(timeline.data)


def pick_evenly[ItemT](items: list[ItemT], limit: int) -> list[ItemT]:
    """At most `limit` items, always the first and last, evenly spread in between."""
    if limit <= 0:
        return []
    if len(items) <= limit:
        return list(items)
    if limit == 1:
        return [items[0]]
    step = (len(items) - 1) / (limit - 1)
    return [items[round(i * step)] for i in range(limit)]


class EditorialQcService:
    def __init__(
        self,
        settings: Settings,
        factory: sessionmaker[Session],
        planner: ClaudePlanner,
        tools: FfmpegTools,
        jobs: JobService,
    ) -> None:
        self.settings = settings
        self.factory = factory
        self.planner = planner
        self.tools = tools
        self.jobs = jobs

    # ------------------------------------------------------------------ public API
    def check(
        self, render_id: uuid.UUID, *, final_attempt: bool = False, wait_expired: bool = False
    ) -> EditorialQcResult:
        """Claude's verdict for `render_id`. On the job's LAST attempt a transient Claude failure
        (timeout, crash) no longer raises: the draft goes to a person with an
        `editorial_qc_unavailable` warning instead of waiting in `editorial_qc` forever. A Claude
        wait (usage limit, account switch) uses no attempt, so it still raises until the job has
        waited as long as it may (`wait_expired`)."""
        with self.factory() as session:
            render = session.get(RenderJob, render_id)
            if render is None:
                raise EditorialQcStateError(f"render {render_id} not found")
            report = dict(render.qc_report or {})
            status = render.status
            timeline_id = render.timeline_id
        stored = report.get("editorial")
        if isinstance(stored, dict) and "result" in stored:
            self._complete_enqueue(
                render_id, timeline_id
            )  # finish a revision whose enqueue was lost
            return EditorialQcResult.model_validate(stored["result"])
        if status is not RenderStatus.EDITORIAL_QC:
            raise EditorialQcStateError(
                f"render {render_id} is {status.value}, not waiting for editorial QC"
            )

        request, storyboard = self._request(render_id, timeline_id, report)
        result, unavailable = self._ask(request, final_attempt, wait_expired)
        disposition = self._apply(render_id, timeline_id, result, storyboard, unavailable)
        if disposition.action == "revision_requested":
            self._complete_enqueue(render_id, timeline_id)
        return result

    # ------------------------------------------------------------------ Claude
    def _ask(
        self, request: EditorialQcRequest, final_attempt: bool, wait_expired: bool
    ) -> tuple[EditorialQcResult, str | None]:
        try:
            try:
                return self.planner.editorial_qc(request), None
            finally:
                persist_ai_runs(self.factory, self.planner.take_runs())
        except JobError as exc:  # terminal: Claude cannot help, a person must review
            return self._unavailable(type(exc).__name__)
        except WaitingJobError as exc:
            if not wait_expired:
                raise
            return self._unavailable(f"{type(exc).__name__}, maximum wait reached")
        except RetryableJobError as exc:
            if not final_attempt:
                raise
            return self._unavailable(f"{type(exc).__name__}, retries exhausted")

    @staticmethod
    def _unavailable(reason: str) -> tuple[EditorialQcResult, str]:
        reason = sanitize_error(reason)
        return (
            EditorialQcResult(
                decision="human_review",
                summary="Editorial QC could not run; a person must review this draft.",
                issues=[
                    QcIssue(
                        code="other",
                        severity="warning",
                        message=f"Editorial QC unavailable ({reason}).",
                    )
                ],
            ),
            reason,
        )

    # ------------------------------------------------------------------ request
    def _request(
        self, render_id: uuid.UUID, timeline_id: uuid.UUID, report: dict[str, Any]
    ) -> tuple[EditorialQcRequest, list[str]]:
        artifact = (report.get("artifacts") or {}).get("review")
        if not isinstance(artifact, dict) or not artifact.get("relative_path"):
            raise EditorialQcStateError(f"render {render_id} has no review file to check")
        try:
            video = resolve_under_data_root(str(artifact["relative_path"]), settings=self.settings)
        except UnsafePathError as exc:
            raise EditorialQcStateError("the review file is outside the data root") from exc
        if not video.is_file():
            raise EditorialQcStateError(f"the review file of render {render_id} is missing")
        points = [int(p) for p in artifact.get("time_points") or []]
        picked = pick_evenly(points, self.settings.claude_max_images)
        frames = self._storyboard(render_id, video, picked)
        if not frames:
            raise EditorialQcStateError("no storyboard frame could be taken from the render")

        with self.factory() as session:
            timeline = session.get(Timeline, timeline_id)
            if timeline is None:
                raise EditorialQcStateError(f"timeline {timeline_id} not found")
            data = dict(timeline.data)
            stored = dict(timeline.validation_report or {})
            clips = [c for c in data.get("tracks", {}).get("video", []) if isinstance(c, dict)]
            # every scene shown, panels included (a split clip shows two or three)
            scenes = self._scenes(session, stored_scene_ids(data))
            hooks = self._recent_hooks(session, timeline_id)
        technical = dict((report.get("technical") or {}).get("review") or {})
        technical["storyboard_time_ms"] = picked
        request = EditorialQcRequest(
            timeline=data,
            beats=tuple(b for b in stored.get("beats", []) if isinstance(b, dict)),
            pillar=str(data.get("pillar")),
            final_transcript=self._transcript(data, clips, scenes),
            technical_report=technical,
            recent_hooks=hooks,
            storyboard=tuple(frame[0] for frame in frames),
            video_format=format_of(stored, data.get("pillar")),
        )
        return request, [frame[1] for frame in frames]

    def _storyboard(
        self, render_id: uuid.UUID, video: Path, points: list[int]
    ) -> list[tuple[Path, str]]:
        directory = resolve_under_data_root(
            f"renders/{render_id}/storyboard", settings=self.settings
        )
        shutil.rmtree(directory, ignore_errors=True)
        directory.mkdir(parents=True, exist_ok=True)
        frames: list[tuple[Path, str]] = []
        for index, at_ms in enumerate(points, 1):
            try:
                png = extract_frame_png(self.tools, video, at_ms)
                with Image.open(io.BytesIO(png)) as image:
                    image.thumbnail((STORYBOARD_MAX_PX, STORYBOARD_MAX_PX))
                    target = directory / f"frame_{index:02d}.jpg"
                    image.convert("RGB").save(target, "JPEG", quality=82)
            except (MediaCommandError, OSError):
                continue
            frames.append((target, f"renders/{render_id}/storyboard/{target.name}"))
        return frames

    @staticmethod
    def _scenes(session: Session, scene_ids: list[str]) -> dict[str, Scene]:
        keys: dict[uuid.UUID, str] = {}
        for raw in scene_ids:
            try:
                keys[uuid.UUID(raw)] = raw
            except ValueError:
                continue
        if not keys:
            return {}
        rows = session.scalars(select(Scene).where(Scene.id.in_(list(keys))))
        return {keys[scene.id]: scene for scene in rows}

    @staticmethod
    def _recent_hooks(session: Session, timeline_id: uuid.UUID) -> tuple[str, ...]:
        rows = session.scalars(
            select(Timeline)
            .where(Timeline.id != timeline_id)
            .order_by(Timeline.created_at.desc(), Timeline.id)
            .limit(RECENT_HOOKS)
        )
        return tuple(str(t.data.get("hook")) for t in rows if t.data.get("hook"))

    @staticmethod
    def _transcript(
        data: dict[str, Any], clips: list[dict[str, Any]], scenes: dict[str, Scene]
    ) -> str:
        """What the viewer sees and hears, in time order (from the plan; not speech recognition)."""
        lines: list[tuple[int, str]] = []

        def heard(scene_id: object) -> str:
            scene = scenes.get(str(scene_id))
            text = scene_clip_text(scene.transcript, scene.ocr) if scene is not None else ""
            return text or "(no speech or text)"

        def labelled(text: str, label: object) -> str:
            return f"{text}; nhãn: {label}" if label else text

        for clip in clips:
            start = int(clip.get("timeline_in_ms", 0))
            panels = [p for p in clip.get("panels") or [] if isinstance(p, dict)]
            layout = f" ({clip.get('layout')}, panel 1 on top)" if panels else ""
            own = labelled(heard(clip.get("scene_id")), clip.get("label"))
            lines.append((start, f"[{start} ms] clip {clip.get('scene_id')}{layout}: {own}"))
            # panels are shown at the same time, top to bottom below the clip's own scene
            for number, panel in enumerate(panels, 2):
                shown = labelled(heard(panel.get("scene_id")), panel.get("label"))
                lines.append(
                    (start, f"[{start} ms] panel {number} ({panel.get('scene_id')}): {shown}")
                )
        for overlay in data.get("tracks", {}).get("text", []):
            start = int(overlay.get("start_ms", 0))
            lines.append(
                (
                    start,
                    f"[{start} ms] on-screen text ({overlay.get('style')}): {overlay.get('text')}",
                )
            )
        voice = (data.get("tracks", {}).get("audio") or {}).get("voiceover") or {}
        if voice.get("enabled") and voice.get("script"):
            start = int(voice.get("start_ms") or 0)
            lines.append((start, f"[{start} ms] voice-over: {voice['script']}"))
        lines.sort(key=lambda item: item[0])
        return "\n".join(text for _, text in lines)

    # ------------------------------------------------------------------ outcome
    def _apply(
        self,
        render_id: uuid.UUID,
        timeline_id: uuid.UUID,
        result: EditorialQcResult,
        storyboard: list[str],
        unavailable: str | None,
    ) -> _Disposition:
        with self.factory() as session:
            render = session.get(RenderJob, render_id)
            timeline = session.get(Timeline, timeline_id)
            if render is None or timeline is None:
                raise EditorialQcStateError("the render or its timeline disappeared")
            stored = dict(timeline.validation_report or {})
            depth = stored.get("revision_depth")
            depth = depth if isinstance(depth, int) else 0
            disposition = self._disposition(
                result,
                depth,
                "revision_requested" in stored,
                unavailable,
                edited_unrendered=_edited_unrendered(render, timeline),
            )
            now = utcnow()
            if render.status is not RenderStatus.REVISION_REQUESTED:
                render.status = (
                    RenderStatus.REVISION_REQUESTED
                    if disposition.action == "revision_requested"
                    else RenderStatus.AWAITING_HUMAN_REVIEW
                )
                render.status_changed_at = now
                render.last_error = None
            render.progress = 1.0
            previous = dict(render.qc_report or {})
            warnings = list(previous.get("warnings", []))
            if unavailable is not None:
                warnings.append(f"editorial_qc_unavailable: {unavailable}")
            render.qc_report = {
                **previous,
                "warnings": warnings,
                "editorial": {
                    "result": result.model_dump(mode="json"),
                    "disposition": disposition.to_json(),
                    "ai_unavailable": unavailable,
                    "storyboard": storyboard,
                    "checked_at": now.isoformat(),
                },
            }
            if disposition.action == "revision_requested":
                notes = "\n".join(_issue_line(issue) for issue in result.issues)
                session.add(
                    Review(
                        render_id=render_id,
                        reviewer=REVIEWER,
                        decision=ReviewDecision.REVISION_REQUESTED,
                        notes=f"{result.summary}\n{notes}"[:_NOTES_CHARS],
                    )
                )
                timeline.validation_report = {
                    **stored,
                    "revision_requested": {
                        "render_id": str(render_id),
                        "requested_at": now.isoformat(),
                        "enqueued": False,
                        "job_id": None,
                        "issues": [issue.model_dump(mode="json") for issue in result.issues],
                    },
                }
            session.commit()
        return disposition

    @staticmethod
    def _disposition(
        result: EditorialQcResult,
        depth: int,
        already_requested: bool,
        unavailable: str | None,
        *,
        edited_unrendered: bool = False,
    ) -> _Disposition:
        if unavailable is not None:
            return _Disposition(
                "awaiting_human_review",
                f"Editorial QC unavailable ({unavailable}); a person must review this draft.",
            )
        if result.decision == "pass":
            return _Disposition("awaiting_human_review", None)
        if result.decision == "human_review":
            return _Disposition(
                "awaiting_human_review", f"Editorial QC asks for human review: {result.summary}"
            )
        if edited_unrendered:
            # Claude judged the render, and a person changed the draft after it was made: the
            # verdict is about the older version, so no automatic revision starts.
            return _Disposition(
                "awaiting_human_review",
                "Bạn đã sửa sau khi dựng bản này, nên AI không tự sửa lại. "
                "Hãy dựng lại để kiểm tra.",
            )
        if depth >= MAX_AUTO_REVISIONS or already_requested:
            return _Disposition(
                "revision_limit_reached",
                "Editorial QC asks for a revision but the automatic revision limit "
                f"({MAX_AUTO_REVISIONS}) is reached; a person decides: {result.summary}",
            )
        return _Disposition("revision_requested", None)

    def _complete_enqueue(self, render_id: uuid.UUID, timeline_id: uuid.UUID) -> None:
        """Queue the revision job once; safe to call again (it only acts on `enqueued=False`)."""
        with self.factory() as session:
            timeline = session.get(Timeline, timeline_id)
            if timeline is None:
                return
            marker = (timeline.validation_report or {}).get("revision_requested")
            if not isinstance(marker, dict) or marker.get("enqueued"):
                return
            if marker.get("render_id") != str(render_id):
                return
            pillar = str(timeline.data.get("pillar"))
            issues = marker.get("issues") or []
            stored_depth = (timeline.validation_report or {}).get("revision_depth")
            depth = (stored_depth if isinstance(stored_depth, int) else 0) + 1
        job = self.jobs.enqueue(
            JobKind.CONCEPT_GENERATE,
            {
                "pillar": pillar,
                "revision_of_timeline_id": str(timeline_id),
                "revision_of_render_id": str(render_id),
                "revision_depth": depth,
                "qc_issues": issues,
            },
            f"revision:{timeline_id}",
        )
        with self.factory() as session:
            timeline = session.get(Timeline, timeline_id)
            if timeline is not None:
                report = dict(timeline.validation_report or {})
                report["revision_requested"] = {
                    **report["revision_requested"],
                    "enqueued": True,
                    "job_id": str(job.id),
                    "enqueued_at": utcnow().isoformat(),
                }
                timeline.validation_report = report
                session.commit()
