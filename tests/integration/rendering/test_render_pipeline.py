"""Real FFmpeg renders of tiny synthetic sources: rotation, VFR, no audio, voice-over, reruns."""

import json
import uuid
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import select
from tests.fakes.tts import ScriptedTranscriber, make_wav
from tests.helpers.render_env import PLAN, Env, build_env
from tests.helpers.render_seed import Library
from tests.helpers.scenes import make_settings

from vian_studio.config import Settings
from vian_studio.domain.enums import (
    RenderStatus,
    TimelineValidationStatus,
)
from vian_studio.jobs.schemas import JobError, RetryableJobError
from vian_studio.media.ffmpeg import MediaToolTimeoutError
from vian_studio.media.probe import MediaProbe
from vian_studio.models import RenderJob, Scene, SceneUsage, Timeline, TtsAsset
from vian_studio.qc.technical import VoiceoverExpectation
from vian_studio.rendering.filtergraph import SCENE_EDGE_GUARD_MS, RenderQuality
from vian_studio.rendering.service import (
    RenderStateError,
    TimelineInvalidError,
)
from vian_studio.speech.audio import FfmpegAudioProcessor
from vian_studio.speech.protocols import TtsRequest
from vian_studio.speech.qc import PronunciationQc
from vian_studio.speech.service import TtsService, build_tts_service
from vian_studio.speech.voices import VoiceCatalog

DISH = "Cá kho tộ"


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return make_settings(tmp_path, render_preset="ultrafast", render_fps=30, tts_provider="manual")


@pytest.fixture
def env(settings: Settings, media_sources: list[Path]) -> Env:
    return build_env(settings, media_sources)


# ---------------------------------------------------------------------- review render


def test_review_render_is_h264_aac_1080x1920_at_the_configured_fps(env: Env) -> None:
    artifact = env.service.render(env.timeline_id, RenderQuality.REVIEW)
    info = MediaProbe(env.tools).probe(artifact.path)  # playable ffprobe result

    assert (info.video_codec, info.audio_codec) == ("h264", "aac")
    assert (info.display_width, info.display_height) == (1080, 1920)
    assert info.rotation == 0
    assert abs(info.fps - 30) < 0.1 and not info.is_vfr
    assert 15_000 <= info.duration_ms <= 35_000
    assert abs(info.duration_ms - env.draft.timeline.duration_ms) < 300
    assert artifact.width == 1080 and artifact.height == 1920
    assert artifact.relative_path == f"renders/{artifact.render_id}/final.mp4"
    assert artifact.sha256 and artifact.size_bytes == artifact.path.stat().st_size

    # all five clips: 3 sources (one with audio, two without; one rotated, one VFR)
    qc = env.qc.check(
        artifact.path,
        env.draft.timeline,
        expected_duration_ms=artifact.expected_duration_ms,
    )
    assert qc.passed, qc.summary()


def test_preview_render_is_low_resolution_and_named_draft(env: Env) -> None:
    artifact = env.service.render(env.timeline_id, RenderQuality.PREVIEW)
    info = MediaProbe(env.tools).probe(artifact.path)
    assert (info.display_width, info.display_height) == (540, 960)
    assert artifact.relative_path == f"renders/{artifact.render_id}/draft.mp4"
    qc = env.qc.check(
        artifact.path,
        env.draft.timeline,
        quality=RenderQuality.PREVIEW,
        expected_duration_ms=artifact.expected_duration_ms,
    )
    assert qc.passed, qc.summary()
    with env.factory() as session:  # only the review file is an export candidate
        assert session.query(SceneUsage).count() == 0


def test_files_stay_under_the_data_root_and_no_scratch_files_remain(
    env: Env, tmp_path: Path
) -> None:
    before = {p.name for p in tmp_path.iterdir()}
    artifact = env.service.render(env.timeline_id, RenderQuality.REVIEW)
    root = env.settings.data_root.resolve()
    assert artifact.path.resolve().is_relative_to(root)
    assert {p.name for p in tmp_path.iterdir()} == before  # nothing created beside the data root
    render_dir = root / "renders" / str(artifact.render_id)
    names = sorted(p.name for p in render_dir.iterdir())
    assert names == ["final.mp4", "timeline.json"]  # no .work dirs, no temp mp4
    saved = json.loads((render_dir / "timeline.json").read_text(encoding="utf-8"))
    assert saved["timeline"]["hook"] == env.draft.timeline.hook
    assert saved["render"]["relative_path"] == artifact.relative_path


def test_the_render_row_and_scene_usage_follow_the_artifact(env: Env) -> None:
    artifact = env.service.render(env.timeline_id, RenderQuality.REVIEW)
    with env.factory() as session:
        row = session.get(RenderJob, artifact.render_id)
        assert row is not None
        assert row.output_path == artifact.relative_path
        assert row.status is RenderStatus.TECHNICAL_QC
        assert row.last_error is None
        assert row.qc_report is not None
        assert row.qc_report["artifacts"]["review"]["sha256"] == artifact.sha256
        usage = session.scalars(select(SceneUsage).where(SceneUsage.render_id == row.id)).all()
        assert sorted(str(u.scene_id) for u in usage) == sorted(env.library.scene_ids)
        assert sum(u.duration_ms for u in usage) == env.draft.timeline.duration_ms


def test_each_clip_may_read_on_to_its_scene_end_but_never_past_its_source(env: Env) -> None:
    """A soft transition lengthens the outgoing clip; the renderer learns how far it may read."""
    with env.factory() as session:
        scene_id = env.library.scene_ids[0]
        source = session.get(Scene, uuid.UUID(scene_id))
        assert source is not None
        source.end_ms = 30_000  # a (bad) scene end past the 21 s file
        session.commit()
    clips = env.service._resolve_assets(env.draft, None).assets.clips
    for scene, asset in clips.items():
        bounds = env.library.bounds[scene]
        if scene == scene_id:
            assert asset.readable_until_ms is not None
            assert 20_900 <= asset.readable_until_ms <= 21_000  # the file's real end
        else:
            # inside the file: the scene less the edge guard at both ends (it starts after 0)
            assert asset.readable_until_ms == bounds.end_ms - SCENE_EDGE_GUARD_MS
            assert asset.readable_from_ms == bounds.start_ms + SCENE_EDGE_GUARD_MS


def test_no_guard_where_a_scene_has_no_neighbour(env: Env) -> None:
    """A scene that starts at 0 has no start guard; one that ends with the file has no end guard
    (within one guard of the file's end); one that ends a little earlier has."""
    ids = [uuid.UUID(s) for s in env.library.scene_ids[:3]]
    at_zero, near_end, earlier = ids
    with env.factory() as session:  # first learn where each source file ends
        for scene_id in ids:
            row = session.get(Scene, scene_id)
            assert row is not None
            row.end_ms = 30_000
        session.commit()
    resolved = env.service._resolve_assets(env.draft, None).assets.clips
    ends = [resolved[str(scene_id)].readable_until_ms for scene_id in ids]
    assert all(end is not None for end in ends)
    end_b, end_c = ends[1] or 0, ends[2] or 0
    with env.factory() as session:
        for scene_id, start, stop in (
            (at_zero, 0, 3_000),
            (near_end, 5_000, end_b - 30),
            (earlier, 5_000, end_c - 500),
        ):
            row = session.get(Scene, scene_id)
            assert row is not None
            row.start_ms, row.end_ms = start, stop
        session.commit()
    clips = env.service._resolve_assets(env.draft, None).assets.clips
    assert (clips[str(at_zero)].readable_from_ms, clips[str(at_zero)].readable_until_ms) == (
        0,
        3_000 - SCENE_EDGE_GUARD_MS,
    )
    assert clips[str(near_end)].readable_until_ms == end_b - 30  # ends with the file: not guarded
    assert clips[str(near_end)].readable_from_ms == 5_000 + SCENE_EDGE_GUARD_MS
    assert clips[str(earlier)].readable_until_ms == end_c - 500 - SCENE_EDGE_GUARD_MS


@pytest.mark.parametrize("name", ["plain", "hostile data root's (x) [a];b,c"])
def test_render_survives_a_hostile_data_root_path(
    tmp_path: Path, media_sources: list[Path], name: str
) -> None:
    root = tmp_path / name
    settings = Settings(
        _env_file=None,
        data_root=root / "data",
        database_url=f"sqlite:///{(root / 'data' / 'vian.db').as_posix()}",
        render_preset="ultrafast",
    )
    env = build_env(settings, media_sources)
    artifact = env.service.render(env.timeline_id, RenderQuality.PREVIEW)
    assert artifact.path.is_file() and artifact.duration_ms >= 14_900


# ---------------------------------------------------------------------- reruns


def test_a_rerun_supersedes_the_artifact_without_a_second_active_render(env: Env) -> None:
    first = env.service.render(env.timeline_id, RenderQuality.PREVIEW)
    review = env.service.render(env.timeline_id, RenderQuality.REVIEW)
    assert review.render_id == first.render_id

    env.service.render(env.timeline_id, RenderQuality.REVIEW)  # a review-only rerun (a retry)
    with env.factory() as session:
        assert session.query(SceneUsage).count() == len(PLAN)

    again_preview = env.service.render(env.timeline_id, RenderQuality.PREVIEW)
    again_review = env.service.render(env.timeline_id, RenderQuality.REVIEW)
    assert again_preview.render_id == again_review.render_id == first.render_id

    rows = env.rows()
    assert len(rows) == 1 and len(env.active()) == 1
    with env.factory() as session:
        assert session.query(SceneUsage).count() == len(PLAN)  # delete-then-insert, never doubled
    render_dir = env.settings.data_root / "renders" / str(first.render_id)
    assert sorted(p.name for p in render_dir.iterdir()) == [
        "draft.mp4",
        "final.mp4",
        "timeline.json",
    ]


def test_a_new_attempt_clears_the_old_review_artifact(env: Env) -> None:
    env.service.render(env.timeline_id, RenderQuality.REVIEW)
    artifact = env.service.render(env.timeline_id, RenderQuality.PREVIEW, new_attempt=True)
    render_dir = env.settings.data_root / "renders" / str(artifact.render_id)
    assert not (render_dir / "final.mp4").exists()
    with env.factory() as session:
        row = session.get(RenderJob, artifact.render_id)
        assert row is not None and row.qc_report is not None
        assert list(row.qc_report["artifacts"]) == ["preview"]
        assert session.query(SceneUsage).count() == 0


def test_a_decided_render_stays_and_a_rerun_makes_one_new_active_render(env: Env) -> None:
    first = env.service.render(env.timeline_id, RenderQuality.PREVIEW)
    with env.factory() as session:
        row = session.get(RenderJob, first.render_id)
        assert row is not None
        row.status = RenderStatus.REJECTED
        session.commit()
    second = env.service.render(env.timeline_id, RenderQuality.PREVIEW)
    assert second.render_id != first.render_id
    statuses = sorted(row.status.value for row in env.rows())
    assert statuses == ["rejected", "technical_qc"]
    assert len(env.active()) == 1


def test_stray_extra_active_renders_are_superseded(env: Env) -> None:
    first = env.service.render(env.timeline_id, RenderQuality.PREVIEW)
    with env.factory() as session:
        session.add(RenderJob(timeline_id=env.timeline_id, status=RenderStatus.QUEUED))
        session.commit()
    assert len(env.active()) == 2
    env.service.render(env.timeline_id, RenderQuality.PREVIEW)
    active = env.active()
    assert len(active) == 1
    superseded = [row for row in env.rows() if row.status is RenderStatus.FAILED]
    assert len(superseded) == 1
    assert superseded[0].qc_report == {"superseded_by": str(active[0].id)}
    assert active[0].id != superseded[0].id or active[0].id == first.render_id


def test_an_approved_render_is_never_replaced(env: Env) -> None:
    artifact = env.service.render(env.timeline_id, RenderQuality.REVIEW)
    with env.factory() as session:
        row = session.get(RenderJob, artifact.render_id)
        assert row is not None
        row.status = RenderStatus.APPROVED
        session.commit()
    with pytest.raises(RenderStateError):
        env.service.render(env.timeline_id, RenderQuality.PREVIEW)
    assert artifact.path.is_file() and len(env.rows()) == 1


# ---------------------------------------------------------------------- refusals and failures


def test_an_invalid_timeline_renders_nothing_and_is_marked_invalid(env: Env) -> None:
    with env.factory() as session:
        scene = session.get(Scene, uuid.UUID(env.library.scene_ids[2]))
        assert scene is not None
        scene.quality_scores = {**(scene.quality_scores or {}), "blocked": True}
        session.commit()
    with pytest.raises(TimelineInvalidError) as caught:
        env.service.render(env.timeline_id, RenderQuality.REVIEW)
    assert "scene_blocked" in caught.value.report.summary()
    assert isinstance(caught.value, JobError)  # terminal: the job runner does not retry it
    assert env.rows() == []
    assert not (env.settings.data_root / "renders").exists()
    with env.factory() as session:
        row = session.get(Timeline, env.timeline_id)
        assert row is not None
        assert row.validation_status is TimelineValidationStatus.INVALID
        assert row.validation_report is not None
        assert row.validation_report["render_validation"]["ok"] is False

    # fixing the cause makes the same timeline renderable again (and valid again)
    with env.factory() as session:
        scene = session.get(Scene, uuid.UUID(env.library.scene_ids[2]))
        assert scene is not None
        scene.quality_scores = {**(scene.quality_scores or {}), "blocked": False}
        session.commit()
    env.service.render(env.timeline_id, RenderQuality.PREVIEW)
    with env.factory() as session:
        row = session.get(Timeline, env.timeline_id)
        assert row is not None and row.validation_status is TimelineValidationStatus.VALID


def test_a_timeline_the_schema_no_longer_accepts_is_invalid_not_a_crash(env: Env) -> None:
    with env.factory() as session:
        row = session.get(Timeline, env.timeline_id)
        assert row is not None
        data = json.loads(json.dumps(row.data))
        data["tracks"]["video"][0]["scene_id"] = str(uuid.uuid4())  # a scene that is gone
        row.data = data
        session.commit()
    with pytest.raises(TimelineInvalidError):
        env.service.render(env.timeline_id, RenderQuality.REVIEW)
    assert env.rows() == []


def test_an_unreadable_source_fails_the_render_and_leaves_no_partial_file(env: Env) -> None:
    env.library.files[1].write_bytes(b"this is not a video" * 50)
    with pytest.raises(JobError):
        env.service.render(env.timeline_id, RenderQuality.REVIEW)
    (row,) = env.rows()
    assert row.status is RenderStatus.FAILED
    assert row.last_error and "source" in row.last_error.lower()
    render_dir = env.settings.data_root / "renders" / str(row.id)
    assert not list(render_dir.glob("*.mp4")) and not list(render_dir.glob(".*"))
    with env.factory() as session:
        assert session.query(SceneUsage).count() == 0


def test_a_failed_render_is_retried_on_the_same_row(env: Env) -> None:
    original = env.library.files[1].read_bytes()
    env.library.files[1].write_bytes(b"broken" * 50)
    with pytest.raises(JobError):
        env.service.render(env.timeline_id, RenderQuality.REVIEW)
    env.library.files[1].write_bytes(original)
    artifact = env.service.render(env.timeline_id, RenderQuality.REVIEW)
    (row,) = env.rows()
    assert row.id == artifact.render_id and row.status is RenderStatus.TECHNICAL_QC
    assert row.last_error is None


# ---------------------------------------------------------------------- voice-over


class SpyTts(TtsService):
    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.requests: list[TtsRequest] = []

    def get_or_create(self, request: TtsRequest) -> TtsAsset:
        self.requests.append(request)
        return super().get_or_create(request)


VOICE = {
    "enabled": True,
    "script": "Cá kho tộ thơm lắm.",
    "voice_profile_id": None,
    "start_ms": 1000,
    "max_duration_ms": 4000,
}


def dish_claim(library: Library) -> list[dict[str, object]]:
    return [
        {
            "text": DISH,
            "kind": "dish_name",
            "dish_name": DISH,
            "evidence": [{"kind": "scene_text", "ref": library.scene_ids[0]}],
            "human_review": False,
        }
    ]


class VoiceEnv:
    def __init__(self, env: Env, spy: SpyTts, upload: Path) -> None:
        self.env, self.spy, self.upload = env, spy, upload


def voice_env(settings: Settings, sources: list[Path], *, seconds: float = 2.5) -> VoiceEnv:
    env = build_env(
        settings,
        sources,
        voiceover=VOICE,
        transcripts={0: "cá kho tộ nóng hổi"},
        claims=dish_claim,
        menu=[(DISH, [])],
    )
    audio = FfmpegAudioProcessor(env.tools)
    catalog = VoiceCatalog(settings, env.factory, audio)
    profile = catalog.register("manual", "gemini-studio", "Gemini Studio")
    sample = make_wav(settings.data_root / "tts" / "in" / "sample.wav", 1500)
    catalog.attach_sample(profile.id, sample)
    catalog.activate(profile.id, approved_by="staff-1")
    base = build_tts_service(settings, env.factory)
    spy = SpyTts(settings, env.factory, base.providers, audio, base.guard)
    env.service.tts = spy
    upload = make_wav(
        settings.data_root / "tts" / "uploads" / "take1.wav", int(seconds * 1000), frequency=300
    )
    return VoiceEnv(env, spy, upload)


def test_a_voiceover_is_requested_from_the_approved_timeline_and_mixed_in(
    settings: Settings, media_sources: list[Path]
) -> None:
    ve = voice_env(settings, media_sources)
    env = ve.env
    artifact = env.service.render(env.timeline_id, RenderQuality.REVIEW, voiceover_audio=ve.upload)

    (request,) = ve.spy.requests
    assert request.text == VOICE["script"]  # from the timeline, never free-form
    assert request.dish_names == (DISH,)
    assert request.clip_texts == ("cá kho tộ nóng hổi",)  # text of the clips actually shown
    assert request.video_duration_ms == env.draft.timeline.duration_ms
    assert request.max_duration_ms == 4000
    assert (request.provider, request.voice) == ("manual", "gemini-studio")
    assert request.source_audio == ve.upload

    used = artifact.voiceover
    assert used is not None and used.start_ms == 1000 and 2_000 <= used.duration_ms <= 3_000
    with env.factory() as session:
        assert session.query(TtsAsset).count() == 1
    qc = env.qc.check(
        artifact.path,
        env.draft.timeline,
        voiceover=VoiceoverExpectation(used.start_ms, used.duration_ms, used.max_duration_ms),
        expected_duration_ms=artifact.expected_duration_ms,
    )
    assert qc.passed, qc.summary()


def pronunciation_meta(env: Env) -> dict[str, Any]:
    with env.factory() as session:
        asset = session.query(TtsAsset).one()
        return dict(asset.provider_meta["pronunciation_qc"])


def test_the_voiceover_is_pronunciation_checked_by_the_render(
    settings: Settings, media_sources: list[Path]
) -> None:
    ve = voice_env(settings, media_sources)
    heard = ScriptedTranscriber([(w, 0.93) for w in VOICE["script"].rstrip(".").lower().split()])
    ve.env.service.pronunciation = PronunciationQc(settings, ve.env.factory, heard, ve.spy.guard)
    artifact = ve.env.service.render(
        ve.env.timeline_id, RenderQuality.PREVIEW, voiceover_audio=ve.upload
    )
    assert len(heard.calls) == 1
    meta = pronunciation_meta(ve.env)
    assert meta["human_review"] is False and meta["skipped"] is False
    assert artifact.voiceover is not None
    assert artifact.voiceover.needs_pronunciation_review is False
    assert not any("pronunciation" in w for w in artifact.warnings)


def test_a_mispronounced_voiceover_is_flagged_but_still_rendered(
    settings: Settings, media_sources: list[Path]
) -> None:
    ve = voice_env(settings, media_sources)
    heard = ScriptedTranscriber([("xin", 0.9), ("chào", 0.9), ("các", 0.9), ("bạn", 0.9)])
    ve.env.service.pronunciation = PronunciationQc(settings, ve.env.factory, heard, ve.spy.guard)
    artifact = ve.env.service.render(
        ve.env.timeline_id, RenderQuality.PREVIEW, voiceover_audio=ve.upload
    )
    assert artifact.path.is_file()  # never blocks the render
    assert artifact.voiceover is not None and artifact.voiceover.needs_pronunciation_review
    assert any("voiceover_pronunciation_review" in w for w in artifact.warnings)
    assert pronunciation_meta(ve.env)["human_review"] is True


def test_without_a_transcriber_the_pronunciation_check_is_recorded_as_skipped(
    settings: Settings, media_sources: list[Path]
) -> None:
    ve = voice_env(settings, media_sources)
    artifact = ve.env.service.render(
        ve.env.timeline_id, RenderQuality.PREVIEW, voiceover_audio=ve.upload
    )
    assert artifact.path.is_file()
    meta = pronunciation_meta(ve.env)
    assert meta["skipped"] is True and meta["reasons"] == ["transcriber_unavailable"]
    assert any(w.startswith("pronunciation_qc: skipped") for w in artifact.warnings)
    # one cause, one warning: the skip warning already tells a person to listen
    assert [w for w in artifact.warnings if "pronunciation" in w] == [
        next(w for w in artifact.warnings if w.startswith("pronunciation_qc: skipped"))
    ]
    assert artifact.voiceover is not None and artifact.voiceover.needs_pronunciation_review


def test_a_crashing_transcriber_skips_the_check_instead_of_failing_the_render(
    settings: Settings, media_sources: list[Path]
) -> None:
    class Broken:
        model_id = "broken"

        def transcribe(self, audio: Path, language: str = "vi") -> Any:
            raise RuntimeError("CUDA out of memory")

    ve = voice_env(settings, media_sources)
    ve.env.service.pronunciation = PronunciationQc(settings, ve.env.factory, Broken(), ve.spy.guard)
    artifact = ve.env.service.render(
        ve.env.timeline_id, RenderQuality.PREVIEW, voiceover_audio=ve.upload
    )
    assert artifact.path.is_file()
    meta = pronunciation_meta(ve.env)
    assert meta["skipped"] is True and meta["reasons"] == ["qc_error"]
    assert any(w.startswith("pronunciation_qc: skipped") for w in artifact.warnings)


def test_an_install_without_a_transcriber_records_the_skip_only_once(
    settings: Settings, media_sources: list[Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    ve = voice_env(settings, media_sources)
    qc = PronunciationQc(settings, ve.env.factory, None, ve.spy.guard)
    ve.env.service.pronunciation = qc
    skips: list[str] = []
    original = qc.skip

    def counting(asset: TtsAsset, reason: str) -> Any:
        skips.append(reason)
        return original(asset, reason)

    monkeypatch.setattr(qc, "skip", counting)
    for _ in range(2):
        ve.env.service.render(ve.env.timeline_id, RenderQuality.PREVIEW, voiceover_audio=ve.upload)
    assert skips == ["transcriber_unavailable"]


def test_the_real_lazy_transcriber_that_cannot_be_built_is_tried_and_skipped_only_once(
    settings: Settings, media_sources: list[Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Production wiring: every install gets a LazyTranscriber, so a no-ml or offline install
    must not rebuild the model and rewrite the skip on every render."""
    from vian_studio.domain.errors import IntelligenceDependencyError
    from vian_studio.rendering import jobs

    builds: list[int] = []

    def failing_builder(_settings: object) -> object:
        builds.append(1)
        raise IntelligenceDependencyError("faster-whisper is not installed")

    monkeypatch.setattr(jobs, "build_transcriber", failing_builder)
    monkeypatch.setattr(jobs, "_BUILD_FAILURES", {})
    ve = voice_env(settings, media_sources)
    qc = PronunciationQc(
        settings, ve.env.factory, jobs._optional_transcriber(settings), ve.spy.guard
    )
    ve.env.service.pronunciation = qc
    skips: list[str] = []
    original = qc.skip

    def counting(asset: TtsAsset, reason: str) -> Any:
        skips.append(reason)
        return original(asset, reason)

    monkeypatch.setattr(qc, "skip", counting)
    for _ in range(2):
        ve.env.service.render(ve.env.timeline_id, RenderQuality.PREVIEW, voiceover_audio=ve.upload)
    assert builds == [1] and skips == ["transcriber_unavailable"]

    # a later job gets a fresh LazyTranscriber: it already knows the model cannot be built
    again = jobs._optional_transcriber(settings)
    assert again is not None and getattr(again, "available", True) is False
    assert builds == [1]


def test_a_cached_voiceover_is_not_checked_twice(
    settings: Settings, media_sources: list[Path]
) -> None:
    ve = voice_env(settings, media_sources)
    heard = ScriptedTranscriber([(w, 0.93) for w in VOICE["script"].rstrip(".").lower().split()])
    ve.env.service.pronunciation = PronunciationQc(settings, ve.env.factory, heard, ve.spy.guard)
    for _ in range(2):
        ve.env.service.render(ve.env.timeline_id, RenderQuality.PREVIEW, voiceover_audio=ve.upload)
    assert len(heard.calls) == 1


def test_without_a_recording_the_render_still_happens_and_says_so(
    settings: Settings, media_sources: list[Path]
) -> None:
    ve = voice_env(settings, media_sources)
    artifact = ve.env.service.render(ve.env.timeline_id, RenderQuality.PREVIEW)
    assert artifact.voiceover is None
    assert any("voiceover_recording_missing" in w for w in artifact.warnings)
    assert ve.spy.requests == []  # no provider call without a recording


def test_voiceover_is_skipped_when_the_provider_is_off(
    tmp_path: Path, media_sources: list[Path]
) -> None:
    off = make_settings(tmp_path, render_preset="ultrafast", tts_provider="none")
    ve = voice_env(off, media_sources)
    artifact = ve.env.service.render(
        ve.env.timeline_id, RenderQuality.PREVIEW, voiceover_audio=ve.upload
    )
    assert artifact.voiceover is None
    assert any("voiceover_disabled" in w for w in artifact.warnings)
    assert ve.spy.requests == []


def test_a_timeline_without_voiceover_never_reaches_the_tts_service(
    settings: Settings, media_sources: list[Path]
) -> None:
    env = build_env(settings, media_sources)
    service = build_tts_service(settings, env.factory)
    spy = SpyTts(settings, env.factory, service.providers, service.audio, service.guard)
    env.service.tts = spy
    artifact = env.service.render(env.timeline_id, RenderQuality.PREVIEW)
    assert artifact.voiceover is None and artifact.warnings == ()
    assert spy.requests == []


# ---------------------------------------------------------------------- failure handling


def test_a_bad_re_render_never_replaces_the_previous_good_file(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    from vian_studio.domain.errors import InvalidMediaError

    first = env.service.render(env.timeline_id, RenderQuality.REVIEW)
    good = first.path.read_bytes()

    def broken(path: Path) -> object:
        raise InvalidMediaError("not playable")

    monkeypatch.setattr(env.service.probe, "probe", broken)
    with pytest.raises(JobError):
        env.service.render(env.timeline_id, RenderQuality.REVIEW)
    assert first.path.read_bytes() == good  # the earlier final.mp4 is untouched
    render_dir = first.path.parent
    assert sorted(p.name for p in render_dir.iterdir()) == [
        "final.mp4",
        "render.log",
        "timeline.json",
    ]


def test_a_transient_failure_is_marked_failed_only_on_the_last_attempt(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    def timeout(*args: object, **kwargs: object) -> None:
        raise MediaToolTimeoutError("ffmpeg timed out after 900s")

    monkeypatch.setattr(env.service, "_run", timeout)
    with pytest.raises(RetryableJobError):
        env.service.render(env.timeline_id, RenderQuality.REVIEW)
    (row,) = env.rows()
    assert row.status is RenderStatus.RENDERING_REVIEW  # a retry will resume it
    assert row.last_error and "exhausted" not in row.last_error

    with pytest.raises(RetryableJobError):
        env.service.render(env.timeline_id, RenderQuality.REVIEW, final_attempt=True)
    (row,) = env.rows()
    assert row.status is RenderStatus.FAILED
    assert row.last_error and row.last_error.startswith("retries exhausted:")
