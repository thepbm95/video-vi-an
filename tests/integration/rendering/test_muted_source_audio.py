"""Owner policy: the source clips' audio is discarded and only our own music / voice-over plays.

Real FFmpeg. The only source with sound carries a 440 Hz tone, our "music" is an 880 Hz tone and
the voice-over a 300 Hz tone, so the spectrum of the render says which of them is in it.
"""

import subprocess
import uuid
from pathlib import Path

import numpy as np
import pytest
from tests.fakes.tts import make_wav
from tests.helpers.media_factory import _run, ffmpeg_binary
from tests.helpers.render_env import Env, build_env
from tests.helpers.render_seed import seed_timeline
from tests.helpers.scenes import make_factory, make_settings

from vian_studio.config import Settings
from vian_studio.media.ffmpeg import resolve_tools
from vian_studio.qc.technical import TechnicalQcReport, TechnicalQcService, VoiceoverExpectation
from vian_studio.rendering.filtergraph import RenderQuality
from vian_studio.rendering.music import MusicLibrary
from vian_studio.rendering.service import TimelineInvalidError
from vian_studio.speech.audio import FfmpegAudioProcessor
from vian_studio.speech.voices import VoiceCatalog

RATE = 48_000
SOURCE_HZ, MUSIC_HZ, VOICE_HZ = 440, 880, 300
DISH = "Cá kho tộ"
VOICE = {
    "enabled": True,
    "script": "Cơm nóng, canh ngọt.",
    "voice_profile_id": None,
    "start_ms": 1000,
    "max_duration_ms": 4000,
}


@pytest.fixture(autouse=True)
def _need_ffmpeg() -> None:
    ffmpeg_binary()


def tone_level(path: Path, hz: int, start_s: float = 0.0, end_s: float | None = None) -> float:
    """Amplitude of the `hz` component (+-25 Hz) of the render's audio between two times."""
    raw = subprocess.run(
        [ffmpeg_binary(), "-nostdin", "-v", "error", "-i", str(path), "-vn", "-ac", "1",
         "-ar", str(RATE), "-f", "f32le", "-"],
        check=True, capture_output=True, timeout=120,
    ).stdout  # fmt: skip
    samples = np.frombuffer(raw, dtype=np.float32)
    window = samples[int(start_s * RATE) : int(end_s * RATE) if end_s else None]
    spectrum = np.abs(np.fft.rfft(window * np.hanning(len(window)))) / len(window)
    freqs = np.fft.rfftfreq(len(window), 1 / RATE)
    return float(spectrum[(freqs > hz - 25) & (freqs < hz + 25)].max())


def import_music(tmp_path: Path) -> str:
    """Import an 880 Hz mp3 through the real MusicLibrary into the data root of `tmp_path`."""
    settings = make_settings(tmp_path, render_preset="ultrafast")
    track = tmp_path / "bed.mp3"
    _run(["-f", "lavfi", "-t", "20", "-i", f"sine=frequency={MUSIC_HZ}:sample_rate=44100",
          "-c:a", "libmp3lame", str(track)])  # fmt: skip
    library = MusicLibrary(settings, make_factory(settings), resolve_tools(settings))
    asset = library.import_asset(track, "test tone generated in the test", uuid.uuid4())
    return str(asset.id)


def policy_settings(tmp_path: Path, **extra: object) -> Settings:
    return make_settings(
        tmp_path, render_preset="ultrafast", render_fps=30, render_source_audio="mute", **extra
    )


def codes(report: TechnicalQcReport) -> set[str]:
    return {finding.code for finding in report.errors}


def voice_env(settings: Settings, sources: list[Path]) -> Env:
    env = build_env(
        settings,
        sources,
        voiceover=VOICE,
        transcripts={0: "cá kho tộ nóng hổi"},
        menu=[(DISH, [])],
        claims=lambda library: [
            {
                "text": DISH,
                "kind": "dish_name",
                "dish_name": DISH,
                "evidence": [{"kind": "scene_text", "ref": library.scene_ids[0]}],
                "human_review": False,
            }
        ],
        tts=True,
    )
    catalog = VoiceCatalog(settings, env.factory, FfmpegAudioProcessor(env.tools))
    profile = catalog.register("manual", "gemini-studio", "Gemini Studio")
    catalog.attach_sample(
        profile.id, make_wav(settings.data_root / "tts" / "in" / "sample.wav", 1500)
    )
    catalog.activate(profile.id, approved_by="staff-1")
    return env


def test_a_baseline_render_keeps_the_source_tone(tmp_path: Path, media_sources: list[Path]) -> None:
    settings = make_settings(tmp_path, render_preset="ultrafast", render_fps=30)
    env = build_env(settings, media_sources)
    artifact = env.service.render(env.timeline_id, RenderQuality.PREVIEW)
    assert tone_level(artifact.path, SOURCE_HZ) > 0.002  # control: the probe does hear it


def test_muted_source_with_a_music_bed_has_only_the_music(
    tmp_path: Path, media_sources: list[Path]
) -> None:
    music_id = import_music(tmp_path)
    env = build_env(policy_settings(tmp_path, render_music_asset_id=music_id), media_sources)

    artifact = env.service.render(env.timeline_id, RenderQuality.REVIEW)
    music, source = tone_level(artifact.path, MUSIC_HZ), tone_level(artifact.path, SOURCE_HZ)
    assert music > 0.002
    assert source < music / 100  # the 440 Hz clip audio is gone, not just quieter
    qc = env.qc.check(
        artifact.path, env.draft.timeline, expected_duration_ms=artifact.expected_duration_ms
    )
    assert qc.passed, qc.summary()  # a music-only render is not "missing audio"


def test_muted_source_with_voiceover_and_music_ducks_the_music_under_the_voice(
    tmp_path: Path, media_sources: list[Path]
) -> None:
    music_id = import_music(tmp_path)
    settings = policy_settings(tmp_path, render_music_asset_id=music_id, tts_provider="manual")
    env = voice_env(settings, media_sources)
    take = settings.data_root / "tts" / "uploads" / "take1.wav"
    upload = make_wav(take, 2500, frequency=VOICE_HZ)

    artifact = env.service.render(env.timeline_id, RenderQuality.REVIEW, voiceover_audio=upload)
    used = artifact.voiceover
    assert used is not None
    assert tone_level(artifact.path, SOURCE_HZ) < 1e-4
    assert tone_level(artifact.path, VOICE_HZ, 1.2, 3.0) > 0.002
    # the voice-over starts at 1.0 s and lasts about 2.5 s: the bed is lower under it than after
    under = tone_level(artifact.path, MUSIC_HZ, 1.3, 3.2)
    after = tone_level(artifact.path, MUSIC_HZ, 6.0, 9.0)
    assert 0 < under < after * 0.6, (under, after)
    qc = env.qc.check(
        artifact.path,
        env.draft.timeline,
        voiceover=VoiceoverExpectation(used.start_ms, used.duration_ms, used.max_duration_ms),
        expected_duration_ms=artifact.expected_duration_ms,
    )
    assert qc.passed, qc.summary()


def test_muted_with_nothing_else_renders_silence_that_qc_rejects_unless_asked_for(
    tmp_path: Path, media_sources: list[Path]
) -> None:
    env = build_env(policy_settings(tmp_path), media_sources)
    artifact = env.service.render(env.timeline_id, RenderQuality.PREVIEW)  # still renders
    timeline, expected = env.draft.timeline, artifact.expected_duration_ms
    kwargs = {"quality": RenderQuality.PREVIEW, "expected_duration_ms": expected}
    assert "audio_silent" in codes(env.qc.check(artifact.path, timeline, **kwargs))  # type: ignore[arg-type]

    allowed = env.settings.model_copy(update={"render_allow_silent": True})
    qc = TechnicalQcService(allowed, env.tools).check(artifact.path, timeline, **kwargs)  # type: ignore[arg-type]
    assert qc.passed, qc.summary()


def test_a_plan_that_drops_source_audio_needs_no_setting(
    tmp_path: Path, media_sources: list[Path]
) -> None:
    env = build_env(
        make_settings(tmp_path, render_preset="ultrafast", render_fps=30), media_sources
    )
    quiet = env.draft.model_copy(deep=True)
    quiet.timeline.tracks.audio.keep_source_audio = False
    timeline_id = seed_timeline(env.factory, quiet)

    kept = env.service.render(env.timeline_id, RenderQuality.PREVIEW)
    dropped = env.service.render(timeline_id, RenderQuality.PREVIEW)
    assert tone_level(kept.path, SOURCE_HZ) > 0.002  # the same clips do carry the tone
    assert tone_level(dropped.path, SOURCE_HZ) < 1e-4  # and the plan alone removes it


@pytest.mark.parametrize("blank", ["", "   "])
def test_a_blank_default_music_id_changes_nothing(
    tmp_path: Path, media_sources: list[Path], blank: str
) -> None:
    env = build_env(policy_settings(tmp_path, render_music_asset_id=blank), media_sources)
    artifact = env.service.render(env.timeline_id, RenderQuality.PREVIEW)
    assert artifact.path.is_file()  # no music_not_approved


def refused(env: Env, asset_id: str) -> None:
    with pytest.raises(TimelineInvalidError) as caught:
        env.service.render(env.timeline_id, RenderQuality.PREVIEW)
    assert "music_not_approved" in caught.value.report.summary(), asset_id
    assert env.rows() == []  # no row, no silent fallback to a music-less render


@pytest.mark.parametrize("asset_id", [str(uuid.uuid4()), "not-a-uuid"])
def test_an_unknown_default_bed_is_refused_not_silently_dropped(
    tmp_path: Path, media_sources: list[Path], asset_id: str
) -> None:
    env = build_env(policy_settings(tmp_path, render_music_asset_id=asset_id), media_sources)
    refused(env, asset_id)


def test_a_retired_default_bed_is_refused_not_silently_dropped(
    tmp_path: Path, media_sources: list[Path]
) -> None:
    music_id = import_music(tmp_path)
    settings = policy_settings(tmp_path, render_music_asset_id=music_id)
    MusicLibrary(settings, make_factory(settings), resolve_tools(settings)).retire(
        uuid.UUID(music_id)
    )
    refused(build_env(settings, media_sources), music_id)
