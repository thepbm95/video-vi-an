"""The whole studio, end to end, with every external provider faked.

import -> analyze -> index -> approved menu -> Claude plan (fake) -> voice-over (manual TTS) ->
review render -> technical QC -> editorial QC (fake) -> human approval over HTTP -> export ->
lineage.

Real: SQLite, the job runner and every job handler, FFmpeg/ffprobe, PySceneDetect, the render
and QC services, the HTTP API (loopback, local mode). Fake: Claude, the embedder / transcriber /
OCR, and the voice-over recording. Skips when FFmpeg or a Vietnamese system font is missing.
"""

import hashlib
import json
import random
import shutil
import uuid
from dataclasses import dataclass, field
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker
from tests.fakes.claude import FakeClaudeClient, block
from tests.fakes.intelligence import FakeEmbedder, FakeOcr, FakeTranscriber
from tests.fakes.tts import ScriptedTranscriber, make_wav
from tests.helpers.media_factory import _AAC, _X264, _run, ffmpeg_binary
from tests.helpers.planning import build_draft, concept_batch
from tests.helpers.render_env import PLAN
from tests.helpers.scenes import keyframe, make_factory, make_settings

from vian_studio.brand.evidence import EvidenceResolver
from vian_studio.brand.service import BrandSyncService
from vian_studio.config import Settings
from vian_studio.domain.enums import (
    AiRunStatus,
    BrandSnapshotStatus,
    ConceptStatus,
    EvidenceStatus,
    JobKind,
    JobStatus,
    RenderStatus,
    ReviewDecision,
    SourcePlatform,
    SourceStatus,
    TimelineValidationStatus,
)
from vian_studio.intelligence.indexing import IntelligenceAdapters
from vian_studio.intelligence.scene_search import SceneFilters, SceneSearchService
from vian_studio.jobs.runner import JobRunner
from vian_studio.jobs.service import JobService
from vian_studio.main import create_app
from vian_studio.media.ffmpeg import resolve_tools
from vian_studio.media.probe import MediaProbe
from vian_studio.models import (
    AiRun,
    AuditEvent,
    Concept,
    Embedding,
    Job,
    MenuItem,
    RenderJob,
    Review,
    Scene,
    SceneUsage,
    Script,
    SourceVideo,
    Timeline,
    TtsAsset,
)
from vian_studio.planning.claude_client import ClaudeRequest
from vian_studio.planning.prompts import (
    CONCEPT_PROMPT_VERSION,
    TIMELINE_PROMPT_VERSION,
)
from vian_studio.planning.schemas import SceneBounds
from vian_studio.planning.service import (
    ClaudePlanner,
    PlanningService,
    make_concept_generate_handler,
)
from vian_studio.qc.editorial import EditorialQcService
from vian_studio.qc.technical import TechnicalQcService
from vian_studio.rendering.jobs import (
    RenderServices,
    make_editorial_qc_handler,
    make_render_preview_handler,
    make_render_review_handler,
)
from vian_studio.rendering.service import RenderService
from vian_studio.rendering.subtitles import find_font
from vian_studio.rendering.validator import TimelineValidator
from vian_studio.repositories import BrandSnapshotRepository
from vian_studio.reviews.jobs import EXPORT_DIR, make_export_handler
from vian_studio.sources.import_service import SourceImportService
from vian_studio.sources.schemas import ManualImport
from vian_studio.sources.yt_dlp_client import YtDlpClient
from vian_studio.speech.audio import FfmpegAudioProcessor
from vian_studio.speech.qc import PronunciationQc
from vian_studio.speech.service import build_tts_service
from vian_studio.speech.voices import VoiceCatalog
from vian_studio.worker import register_pipeline_handlers

DISH = "Cá kho tộ"
SCRIPT = "Cá kho tộ thơm lắm."
VOICE = {
    "enabled": True,
    "script": SCRIPT,
    "voice_profile_id": None,
    "start_ms": 1000,
    "max_duration_ms": 4000,
}
SEGMENT_SECONDS = 5
# Each source: four 5 s shots from different lavfi generators, hue-shifted per source.
GENERATORS = ["testsrc2", "smptehdbars", "rgbtestsrc", "testsrc"]
HUES = [0, 90, 200]
# Keyframe "content" the fake embedder sees, per scene in (source, start) order; only the
# third shot of the first source shows braised fish.
BRAISE = "niêu cá kho tộ sánh nước màu"
CAPTIONS = [
    "mâm cơm gia đình quây quần",
    "muôi múc canh chua nóng hổi",
    BRAISE,
    "thực khách cười vui vẻ",
    "không gian gỗ nhiều cây xanh",
    "thịt nướng than hoa khói thơm",
    "mâm cơm gia đình quây quần",
    "muôi múc canh chua nóng hổi",
    "thực khách cười vui vẻ",
    "không gian gỗ nhiều cây xanh",
    "thịt nướng than hoa khói thơm",
    "ly trà đá mát lạnh",
]
SPOKEN = [(200, 500, "cá"), (500, 900, "kho"), (900, 1300, "tộ"), (1300, 1800, "thơm")]
LEAKS = {
    "gemini_api_key": "AIzaFAKE-gemini-key-5b6d0e1f9a7c",
}
MENU_FILE: dict[str, Any] = {
    "restaurant": "Vị An",
    "source": "Ảnh menu",
    "currency_unit": "nghìn đồng",
    "vat_included": False,
    "notes": [],
    "needs_owner_review": False,
    "owner_approved_on": "2026-10-29",
    "aliases_to_confirm": [],
    "extras": [],
    "items": [
        {"category": "Món chính", "name": DISH, "price": 169, "page": 2, "aliases": []},
        {"category": "Canh", "name": "Canh cua mồng tơi", "price": 99, "page": 3, "aliases": []},
    ],
    "sets": [],
}


# ------------------------------------------------------------------------------------ world


@dataclass
class World:
    settings: Settings
    factory: sessionmaker[Session]
    runner: JobRunner
    http: TestClient
    csrf: dict[str, str]
    embedder: FakeEmbedder
    planning_client: FakeClaudeClient
    qc_client: FakeClaudeClient
    chosen: dict[str, Any] = field(default_factory=dict)  # scenes picked by the planner double


def build_world(tmp_path: Path) -> World:
    ffmpeg_binary()  # skips when FFmpeg is missing
    settings = make_settings(
        tmp_path,
        planning_seed=7,
        claude_max_images=12,
        render_preset="ultrafast",
        render_fps=30,
        tts_provider="manual",
        voiceover_draft_share=1.0,  # every draft may carry a voice-over
        # The second draft deliberately reuses every scene of the first (the approval-time
        # scene-reuse guard is under test), so the planner's overlap repair is turned off.
        planning_overlap_max=1.0,
        gemini_api_key=SecretStr(LEAKS["gemini_api_key"]),
    )
    if find_font(settings) is None:
        pytest.skip("no system font with Vietnamese support for on-screen text")
    factory = make_factory(settings)
    embedder = FakeEmbedder()
    ocr = FakeOcr()
    adapters = IntelligenceAdapters(embedder=embedder, transcriber=FakeTranscriber(SPOKEN), ocr=ocr)
    planning_client = FakeClaudeClient()
    qc_client = FakeClaudeClient()
    tools = resolve_tools(settings)

    # The voice-over service: the manual provider plays an uploaded recording.
    tts = build_tts_service(settings, factory)
    audio = FfmpegAudioProcessor(tools)
    catalog = VoiceCatalog(settings, factory, audio)
    profile = catalog.register("manual", "gemini-studio", "Gemini Studio")
    catalog.attach_sample(profile.id, make_wav(settings.data_root / "tts" / "in" / "s.wav", 1500))
    catalog.activate(profile.id, approved_by="staff-1")
    heard = ScriptedTranscriber([(w, 0.93) for w in SCRIPT.rstrip(".").lower().split()])

    resolver = EvidenceResolver(settings, factory)
    jobs = JobService(factory)
    services = RenderServices(
        render=RenderService(
            settings,
            factory,
            TimelineValidator(settings, factory, resolver),
            tools,
            tts=tts,
            pronunciation=PronunciationQc(settings, factory, heard, tts.guard),
        ),
        technical=TechnicalQcService(settings, tools),
        editorial=EditorialQcService(
            settings, factory, ClaudePlanner(qc_client, settings), tools, jobs
        ),
        jobs=jobs,
    )
    planning = PlanningService(
        settings,
        factory,
        ClaudePlanner(planning_client, settings),
        SceneSearchService(settings, factory, embedder),
        resolver,
        rng=random.Random(7),
    )

    runner = JobRunner(settings, factory, heartbeat_interval=60, retry_delay=timedelta(0))
    register_pipeline_handlers(
        runner, adapters=lambda _s: adapters, index_unavailable=lambda _s: None
    )
    runner.register(JobKind.CONCEPT_GENERATE, make_concept_generate_handler(lambda _ctx: planning))
    runner.register(JobKind.RENDER_PREVIEW, make_render_preview_handler(lambda _ctx: services))
    runner.register(JobKind.RENDER_REVIEW, make_render_review_handler(lambda _ctx: services))
    runner.register(JobKind.EDITORIAL_QC, make_editorial_qc_handler(lambda _ctx: services))
    runner.register(JobKind.EXPORT, make_export_handler())

    app = create_app(settings, session_factory=factory)
    http = TestClient(app, base_url="http://127.0.0.1:8000", client=("127.0.0.1", 50000))
    return World(settings, factory, runner, http, {}, embedder, planning_client, qc_client)


# ------------------------------------------------------------------------------------ helpers


def make_clip(path: Path, rotation: int, hue: int) -> Path:
    """20 s clip: four hard-cut shots from different generators, plus a sine tone."""
    kinds = GENERATORS[rotation:] + GENERATORS[:rotation]
    args: list[str] = []
    for kind in kinds:
        args += ["-f", "lavfi", "-i", f"{kind}=s=320x240:r=24:d={SEGMENT_SECONDS}"]
    count = len(kinds)
    total = SEGMENT_SECONDS * count
    args += ["-f", "lavfi", "-i", f"sine=frequency=440:sample_rate=44100:duration={total}"]
    joined = "".join(f"[{i}:v]" for i in range(count))
    args += [
        "-filter_complex", f"{joined}concat=n={count}:v=1:a=0,hue=h={hue}[v]",
        "-map", "[v]", "-map", f"{count}:a", *_X264, *_AAC, "-shortest", str(path),
    ]  # fmt: skip
    _run(args)
    return path


def run_jobs(w: World, count: int) -> None:
    """Run exactly `count` jobs, oldest first (the worker loop, one claim at a time)."""
    for _ in range(count):
        assert w.runner.run_once() is True


def jobs_of(w: World, kind: JobKind) -> list[Job]:
    with w.factory() as session:
        stmt = select(Job).where(Job.kind == kind).order_by(Job.created_at, Job.id)
        return list(session.scalars(stmt))


def statuses(w: World, kind: JobKind) -> list[JobStatus]:
    return [job.status for job in jobs_of(w, kind)]


def get_row(w: World, model: type[Any], row_id: uuid.UUID) -> Any:
    with w.factory() as session:
        row = session.get(model, row_id)
        assert row is not None
        session.expunge(row)
        return row


def render_of(w: World, timeline_id: uuid.UUID) -> RenderJob:
    with w.factory() as session:
        rows = list(session.scalars(select(RenderJob).where(RenderJob.timeline_id == timeline_id)))
    assert len(rows) == 1, "one render row per draft: a re-render reuses it"
    return rows[0]


def sign_in(w: World) -> None:
    response = w.http.post("/api/auth/login", json={"display_name": "Nguoi dung A"})
    assert response.status_code == 200, response.text
    w.csrf = {"X-CSRF-Token": response.json()["csrf_token"]}


def post(w: World, url: str, body: dict[str, Any], status: int) -> dict[str, Any]:
    response = w.http.post(url, json=body, headers=w.csrf)
    assert response.status_code == status, response.text
    data: dict[str, Any] = response.json()
    return data


# ------------------------------------------------------------------------ 1. import sources


def import_sources(w: World, tmp_path: Path) -> list[uuid.UUID]:
    service = SourceImportService(
        w.settings, w.factory, JobService(w.factory), YtDlpClient(command=("never-run",))
    )
    inbox = w.settings.data_root / "inbox"
    inbox.mkdir(parents=True)
    ids: list[uuid.UUID] = []
    for index, hue in enumerate(HUES):
        clip = make_clip(tmp_path / f"clip{index}.mp4", index, hue)
        target = inbox / clip.name
        shutil.copyfile(clip, target)
        source = service.import_local(target, ManualImport(caption=f"Clip {index}"))
        assert source.platform is SourcePlatform.MANUAL
        assert source.import_status is SourceStatus.DOWNLOADED
        assert source.hash == hashlib.sha256(clip.read_bytes()).hexdigest()
        ids.append(source.id)
    assert statuses(w, JobKind.SOURCE_ANALYZE) == [JobStatus.QUEUED] * 3
    return ids


# --------------------------------------------------------------- 2. analyze, index, search


def analyze_and_index(w: World, source_ids: list[uuid.UUID]) -> list[Scene]:
    run_jobs(w, 3)  # the three analyses; each one queues its source_index job
    assert statuses(w, JobKind.SOURCE_ANALYZE) == [JobStatus.SUCCEEDED] * 3
    with w.factory() as session:
        sources = [session.get_one(SourceVideo, sid) for sid in source_ids]
        scenes = list(
            session.scalars(select(Scene).order_by(Scene.source_video_id, Scene.start_ms))
        )
    assert [s.import_status for s in sources] == [SourceStatus.INDEXED] * 3
    assert all(s.duration_ms and abs(s.duration_ms - 20_000) <= 200 for s in sources)
    assert len(scenes) == 12
    for scene in scenes:
        assert scene.end_ms - scene.start_ms >= 4_900
        assert not (scene.quality_scores or {}).get("blocked")
        assert len(scene.keyframes or []) == 3
        for relative in scene.keyframes or []:
            assert (w.settings.data_root / relative).is_file()
    assert statuses(w, JobKind.SOURCE_INDEX) == [JobStatus.QUEUED] * 3

    # Scenes in (source, start) order, matching CAPTIONS; the fake embedder "sees" the caption.
    by_source = sorted(scenes, key=lambda s: (source_ids.index(s.source_video_id), s.start_ms))
    for scene, caption in zip(by_source, CAPTIONS, strict=True):
        for index in (1, 2, 3):
            w.embedder.caption(keyframe(w.settings, scene.id, index), caption)
    run_jobs(w, 3)
    assert statuses(w, JobKind.SOURCE_INDEX) == [JobStatus.SUCCEEDED] * 3
    with w.factory() as session:
        assert session.scalar(select(func.count()).select_from(Embedding)) == 12
        refreshed = list(session.scalars(select(Scene)))
        sources = [session.get_one(SourceVideo, sid) for sid in source_ids]
    spoken = [s for s in refreshed if s.transcript]
    assert len(spoken) == 3 and all(s.transcript == "cá kho tộ thơm" for s in spoken)
    assert all(s.start_ms == 0 for s in spoken)  # the words fall in each source's first shot
    assert [s.import_status for s in sources] == [SourceStatus.INDEXED] * 3

    search = SceneSearchService(w.settings, w.factory, w.embedder)
    hits = search.search("món cá kho tộ nước màu", 3, SceneFilters())
    assert hits[0].scene_id == by_source[2].id and hits[0].similarity > 0.9
    return by_source


# ---------------------------------------------------------------------------- 3. brand menu


def approve_menu(w: World, tmp_path: Path) -> None:
    menu = tmp_path / "vian-menu.json"
    menu.write_text(json.dumps(MENU_FILE, ensure_ascii=False, indent=2), encoding="utf-8")
    brand = BrandSyncService(w.settings, w.factory)
    snapshot = brand.import_menu_file(menu, reviewer="chủ nhà hàng")
    assert snapshot.status is BrandSnapshotStatus.APPROVED
    with w.factory() as session:
        items = list(session.scalars(select(MenuItem).where(MenuItem.snapshot_id == snapshot.id)))
    assert {i.canonical_name for i in items} == {DISH, "Canh cua mồng tơi"}
    assert {i.status for i in items} == {EvidenceStatus.VERIFIED}
    with w.factory() as session:
        active = BrandSnapshotRepository(session).approved_menu_items()
    verified = [i.canonical_name for i in active if i.status is EvidenceStatus.VERIFIED]
    assert verified.count(DISH) == 1


# ------------------------------------------------------------------------- 4. Claude planning


def concepts_for(request: ClaudeRequest) -> dict[str, Any]:
    assert request.purpose == "concept_generate"
    return concept_batch(str(block(request, "request")["pillar"]))


# "Để AI chọn" rotates video formats: the first draft is planned as `story`, the second as the
# least recently used format, `slow_closeup`. Both cut the same five scenes over the same 15 s.
CLOSEUP_PLAN = (("hook", 3000), *((("detail", 3000),) * 3), ("resolution", 3000))
PLAN_BY_FORMAT = {"story": PLAN, "slow_closeup": CLOSEUP_PLAN}
assert sum(d for _role, d in CLOSEUP_PLAN) == sum(d for _role, d in PLAN)


def timeline_for(w: World, *, voiceover: dict[str, Any] | None) -> Any:
    """The fake Claude answer: the first draft cuts the dish-bearing shot plus four others from
    the shortlist; the second reuses exactly those scenes (in the plan of the concept's video
    format)."""

    def respond(request: ClaudeRequest) -> dict[str, Any]:
        assert request.purpose == "timeline_build"
        shortlist = block(request, "shortlist")
        concept = block(request, "concept")
        bounds = {
            s["scene_id"]: SceneBounds(s["start_ms"], s["end_ms"], s["source_video_id"])
            for s in shortlist
        }
        if "scene_ids" not in w.chosen:
            dish = next(s["scene_id"] for s in shortlist if "kho" in (s["transcript"] or ""))
            others = [s["scene_id"] for s in shortlist if s["scene_id"] != dish]
            w.chosen["scene_ids"] = [dish, *others[: len(PLAN) - 1]]
        ids = w.chosen["scene_ids"]
        claim = {
            "text": DISH,
            "kind": "dish_name",
            "dish_name": DISH,
            "evidence": [{"kind": "scene_text", "ref": ids[0]}],
            "human_review": False,
        }
        return build_draft(
            concept["pillar"],
            bounds,
            scene_ids=ids,
            plan=PLAN_BY_FORMAT[concept["format"]],
            concept_id=concept["concept_id"],
            claims=[claim],
            voiceover=voiceover,
        )

    return respond


def plan_draft(w: World, *, voiceover: dict[str, Any] | None) -> Timeline:
    w.planning_client.queue(concepts_for, timeline_for(w, voiceover=voiceover))
    known = {job.id for job in jobs_of(w, JobKind.CONCEPT_GENERATE)}
    queued = post(w, "/api/concepts/generate", {"pillar": "food_craving"}, 202)
    assert queued["status"] == "queued" and uuid.UUID(queued["id"]) not in known
    run_jobs(w, 1)
    job = get_row(w, Job, uuid.UUID(queued["id"]))
    assert job.status is JobStatus.SUCCEEDED, job.last_error
    assert w.planning_client.remaining == 0
    timeline = get_row(w, Timeline, uuid.UUID(job.result["timeline_id"]))

    assert timeline.validation_status is TimelineValidationStatus.VALID
    verdicts = timeline.validation_report["claims"]
    assert [(v["dish_name"], v["status"], v["needs_review"]) for v in verdicts] == [
        (DISH, "verified", False)
    ]
    script = get_row(w, Script, timeline.script_id)
    concept = get_row(w, Concept, script.concept_id)
    assert concept.status is ConceptStatus.VALIDATED
    assert concept.prompt_version == CONCEPT_PROMPT_VERSION
    return timeline


def clip_scene_ids(timeline: Timeline) -> list[str]:
    return [str(clip["scene_id"]) for clip in timeline.data["tracks"]["video"]]


# ------------------------------------------------------------------------------- 6. rendering


def enqueue_render(w: World, timeline: Timeline) -> None:
    body = post(w, f"/api/scripts/{timeline.script_id}/render", {}, 202)
    assert body["kind"] == "render_preview" and body["status"] == "queued"


def render_to_review(w: World, timeline: Timeline) -> RenderJob:
    """One review render -> technical QC -> editorial QC (fake Claude)."""
    enqueue_render(w, timeline)
    run_jobs(w, 1)
    assert statuses(w, JobKind.RENDER_PREVIEW)[-1] is JobStatus.SUCCEEDED
    assert statuses(w, JobKind.RENDER_REVIEW) == []  # the draft is rendered once
    review = render_of(w, timeline.id)
    assert review.status is RenderStatus.EDITORIAL_QC
    assert sorted(review.qc_report["technical"]) == ["review"]
    assert review.qc_report["technical"]["review"]["status"] == "passed"

    w.qc_client.queue({"decision": "pass", "summary": "Đạt yêu cầu.", "issues": []})
    run_jobs(w, 1)
    assert statuses(w, JobKind.EDITORIAL_QC)[-1] is JobStatus.SUCCEEDED
    final = render_of(w, timeline.id)
    assert final.status is RenderStatus.AWAITING_HUMAN_REVIEW
    assert w.qc_client.remaining == 0
    assert final.output_path == f"renders/{final.id}/final.mp4"
    return final


def assert_review_video(w: World, render: RenderJob, timeline: Timeline) -> None:
    path = w.settings.data_root / str(render.output_path)
    info = MediaProbe(resolve_tools(w.settings)).probe(path)
    assert (info.display_width, info.display_height) == (1080, 1920)
    assert (info.video_codec, info.audio_codec) == ("h264", "aac")
    assert abs(info.duration_ms - sum(d for _role, d in PLAN)) < 300
    with w.factory() as session:
        used = list(
            session.scalars(select(SceneUsage.scene_id).where(SceneUsage.render_id == render.id))
        )
    assert sorted(str(sid) for sid in used) == sorted(clip_scene_ids(timeline))


def put_voiceover_recording(w: World, timeline: Timeline) -> None:
    folder = w.settings.data_root / "inbox" / "voiceover" / str(timeline.id)
    make_wav(folder / "take1.wav", 2500, frequency=300)


# ---------------------------------------------------------------------------- 7. human review


def approve_over_http(w: World, render: RenderJob, status: int) -> dict[str, Any]:
    return post(w, f"/api/reviews/{render.id}/approve", {"notes": "Đẹp, đăng được."}, status)


# ------------------------------------------------------------------------------- the test


def test_full_pipeline_from_import_to_lineage(tmp_path: Path) -> None:
    w = build_world(tmp_path)
    sign_in(w)

    source_ids = import_sources(w, tmp_path)
    scenes = analyze_and_index(w, source_ids)
    approve_menu(w, tmp_path)
    assert len(scenes) == 12

    # 4. two drafts of the same footage: the first with a voice-over, the second without.
    first = plan_draft(w, voiceover=VOICE)
    second = plan_draft(w, voiceover=None)
    assert clip_scene_ids(first) == clip_scene_ids(second)
    assert first.data["tracks"]["audio"]["voiceover"]["enabled"] is True
    assert second.data["tracks"]["audio"]["voiceover"]["enabled"] is False
    assert {job.status for job in jobs_of(w, JobKind.CONCEPT_GENERATE)} == {JobStatus.SUCCEEDED}
    with w.factory() as session:
        runs = list(session.scalars(select(AiRun)))
    assert {(r.purpose, r.prompt_version) for r in runs} == {
        ("concept_generate", CONCEPT_PROMPT_VERSION),
        ("timeline_build", TIMELINE_PROMPT_VERSION),
    }
    assert {r.result_status for r in runs} == {AiRunStatus.SUCCEEDED}

    # 5 + 6. the first draft: manual voice-over, review render, QC, waiting for a person.
    put_voiceover_recording(w, first)
    first_render = render_to_review(w, first)
    assert_review_video(w, first_render, first)
    voice = first_render.qc_report["artifacts"]["review"]["voiceover"]
    with w.factory() as session:
        asset = session.scalars(select(TtsAsset)).one()
    assert voice["asset_id"] == str(asset.id)
    assert asset.provider_meta["pronunciation_qc"]["human_review"] is False
    assert asset.provider_meta["pronunciation_qc"]["skipped"] is False

    # 5b + 6. the second draft: no voice-over, never touches the TTS service.
    second_render = render_to_review(w, second)
    assert_review_video(w, second_render, second)
    assert second_render.qc_report["artifacts"]["review"].get("voiceover") is None
    with w.factory() as session:
        assert session.scalar(select(func.count()).select_from(TtsAsset)) == 1

    # 7. the person approves the first draft over HTTP; the export job copies the MP4.
    approved = approve_over_http(w, first_render, 200)
    assert approved["status"] == "approved" and approved["job_id"]
    assert get_row(w, RenderJob, first_render.id).status is RenderStatus.APPROVED
    run_jobs(w, 1)
    assert statuses(w, JobKind.EXPORT) == [JobStatus.SUCCEEDED]
    exported = w.settings.data_root / EXPORT_DIR / f"{first_render.id}.mp4"
    source_mp4 = w.settings.data_root / str(first_render.output_path)
    assert exported.read_bytes() == source_mp4.read_bytes()
    with w.factory() as session:
        reviews = list(session.scalars(select(Review).where(Review.render_id == first_render.id)))
        audit = list(
            session.scalars(select(AuditEvent).where(AuditEvent.action == "review.approve"))
        )
    assert [(r.decision, r.notes) for r in reviews] == [
        (ReviewDecision.APPROVED, "Đẹp, đăng được.")
    ]
    assert [(a.subject_type, a.subject_id, a.actor_name) for a in audit] == [
        ("render", str(first_render.id), "Nguoi dung A")
    ]
    assert audit[0].details["timeline_id"] == str(first.id)

    # ... and the scene-reuse guard blocks the second draft, which shares every scene.
    refused = approve_over_http(w, second_render, 409)
    assert refused["error"]["code"] == "scene_reuse_conflict"
    assert get_row(w, RenderJob, second_render.id).status is RenderStatus.AWAITING_HUMAN_REVIEW
    assert statuses(w, JobKind.EXPORT) == [JobStatus.SUCCEEDED]  # no second export queued
    assert not (w.settings.data_root / EXPORT_DIR / f"{second_render.id}.mp4").exists()

    # 8. lineage of the approved draft covers every source and scene it was cut from.
    lineage = w.http.get(f"/api/timelines/{first.id}/lineage")
    assert lineage.status_code == 200, lineage.text
    body = lineage.json()
    assert body["timeline_id"] == str(first.id) and len(body["clips"]) == len(PLAN)
    scene_rows = {str(s.id): s for s in scenes}
    for clip, scene_id in zip(body["clips"], clip_scene_ids(first), strict=True):
        scene = scene_rows[scene_id]
        assert clip["scene_id"] == scene_id and clip["scene"]["id"] == scene_id
        assert clip["source"]["id"] == str(scene.source_video_id)
        assert clip["source"]["platform"] == "manual"
        assert clip["scene"]["keyframe_urls"]
    used_sources = {str(scene_rows[s].source_video_id) for s in clip_scene_ids(first)}
    assert {c["source"]["id"] for c in body["clips"]} == used_sources
    assert used_sources <= {str(sid) for sid in source_ids}
    detail = w.http.get(f"/api/reviews/{first_render.id}").json()
    assert detail["lineage"] == body
