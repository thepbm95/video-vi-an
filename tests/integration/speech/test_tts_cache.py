"""End to end with the real SQLite schema and the real FFmpeg toolkit (manual upload provider)."""

import shutil
from pathlib import Path

import pytest
from sqlalchemy import func, select
from tests.fakes.tts import ScriptedTranscriber, make_wav
from tests.helpers.brand import seed_snapshot
from tests.helpers.media_factory import ffmpeg_binary
from tests.helpers.scenes import make_factory, make_settings

from vian_studio.brand.evidence import EvidenceResolver
from vian_studio.config import Settings
from vian_studio.domain.enums import QcStatus
from vian_studio.jobs.schemas import JobError
from vian_studio.media.ffmpeg import FfmpegTools
from vian_studio.models import TtsAsset
from vian_studio.speech.audio import FfmpegAudioProcessor
from vian_studio.speech.grounding import DishGuard
from vian_studio.speech.manual import ManualUploadProvider
from vian_studio.speech.protocols import (
    InvalidAudioError,
    TtsRequest,
    TtsResult,
    TtsValidationError,
    UnverifiedDishNameError,
)
from vian_studio.speech.qc import PronunciationQc
from vian_studio.speech.service import TtsService
from vian_studio.speech.voices import VoiceCatalog


class CountingManual(ManualUploadProvider):
    def __init__(self, *args: object, **kwargs: object) -> None:
        super().__init__(*args, **kwargs)  # type: ignore[arg-type]
        self.calls = 0

    def synthesize(self, request: TtsRequest) -> TtsResult:
        self.calls += 1
        return super().synthesize(request)


class Env:
    def __init__(self, tmp_path: Path) -> None:
        ffmpeg = ffmpeg_binary()
        ffprobe = shutil.which("ffprobe")
        assert ffprobe is not None
        self.settings: Settings = make_settings(tmp_path, tts_provider="manual")
        self.factory = make_factory(self.settings)
        seed_snapshot(self.factory, [("Cá kho tộ", [])])
        self.audio = FfmpegAudioProcessor(FfmpegTools(ffmpeg=ffmpeg, ffprobe=ffprobe))
        self.provider = CountingManual(self.settings, self.audio)
        self.guard = DishGuard(EvidenceResolver(self.settings, self.factory), self.factory)
        self.service = self.service_()
        catalog = VoiceCatalog(self.settings, self.factory, self.audio)
        profile = catalog.register("manual", "gemini-studio", "Upload từ AI Studio")
        catalog.attach_sample(profile.id, self.upload("sample.wav", 2_000))
        catalog.activate(profile.id, approved_by="staff-1")

    def service_(self) -> TtsService:
        return TtsService(
            self.settings, self.factory, {"manual": self.provider}, self.audio, self.guard
        )

    def upload(self, name: str, ms: int) -> Path:
        return make_wav(self.settings.data_root / "tts" / "uploads" / name, ms)

    def request(self, source: Path, **overrides: object) -> TtsRequest:
        values: dict[str, object] = {
            "text": "Bữa cơm nào cũng có người chờ bạn về.",
            "provider": "manual",
            "voice": "gemini-studio",
            "video_duration_ms": 30_000,
            "source_audio": source,
        }
        values.update(overrides)
        return TtsRequest(**values)  # type: ignore[arg-type]

    def asset_count(self) -> int:
        with self.factory() as session:
            return session.scalar(select(func.count()).select_from(TtsAsset)) or 0

    def stray_files(self) -> list[Path]:
        root = self.settings.data_root / "tts"
        keep = {"voiceover.mp3", "sample.mp3"}
        return [
            p
            for p in root.rglob("*")
            if p.is_file() and "uploads" not in p.parts and p.name not in keep
        ]


@pytest.fixture
def env(tmp_path: Path) -> Env:
    return Env(tmp_path)


def test_one_provider_call_for_repeated_identical_requests(env: Env) -> None:
    source = env.upload("take1.wav", 2_400)
    first = env.service.get_or_create(env.request(source))
    second = env.service.get_or_create(env.request(source))
    third = env.service_().get_or_create(env.request(source))  # a restarted process
    assert env.provider.calls == 1
    assert first.id == second.id == third.id
    assert env.asset_count() == 1


def test_the_stored_asset_is_a_normalized_mp3_under_the_data_root(env: Env) -> None:
    asset = env.service.get_or_create(env.request(env.upload("take1.wav", 2_400)))
    stored = env.settings.data_root / asset.audio_path
    assert asset.audio_path == f"tts/{asset.id}/voiceover.mp3"
    assert stored.is_file() and stored.stat().st_size > 0
    info = env.audio.inspect(stored)
    assert info.codec == "mp3" and info.channels == 1 and info.sample_rate == 44_100
    assert asset.duration_ms == info.duration_ms
    assert abs(asset.duration_ms - 2_400) <= 150
    assert asset.provider_meta["provider"] == "manual"
    assert asset.provider_meta["adapter"]["upload_name"] == "take1.wav"
    assert asset.qc_status is QcStatus.PENDING
    assert env.stray_files() == []


def test_changed_text_or_a_different_recording_makes_a_new_asset(env: Env) -> None:
    take1 = env.upload("take1.wav", 2_000)
    take2 = env.upload("take2.wav", 2_600)
    a = env.service.get_or_create(env.request(take1))
    b = env.service.get_or_create(env.request(take1, text="Cơm nóng canh ngọt."))
    c = env.service.get_or_create(env.request(take2))
    assert len({a.id, b.id, c.id}) == 3
    assert env.provider.calls == 3


def test_a_truncated_upload_never_becomes_an_active_asset(env: Env) -> None:
    good = env.upload("take1.wav", 3_000)
    cut = good.with_name("cut.wav")
    cut.write_bytes(good.read_bytes()[:20_000])
    with pytest.raises(InvalidAudioError) as raised:
        env.service.get_or_create(env.request(cut))
    assert isinstance(raised.value, JobError)
    assert env.asset_count() == 0
    assert env.stray_files() == []


def test_an_over_long_recording_is_rejected_and_leaves_nothing(env: Env) -> None:
    with pytest.raises(TtsValidationError, match="8000"):
        env.service.get_or_create(env.request(env.upload("long.wav", 9_000)))
    assert env.asset_count() == 0
    assert env.stray_files() == []


def test_a_recording_over_30_percent_of_a_short_video_is_rejected(env: Env) -> None:
    with pytest.raises(TtsValidationError, match="30%"):
        env.service.get_or_create(env.request(env.upload("t.wav", 6_000), video_duration_ms=15_000))
    assert env.asset_count() == 0


def test_unverified_dish_blocks_before_the_provider_is_called(env: Env) -> None:
    with pytest.raises(UnverifiedDishNameError):
        env.service.get_or_create(
            env.request(env.upload("t.wav", 2_000), text="Cá kho tộ thơm lừng cả bếp.")
        )
    assert env.provider.calls == 0
    assert env.asset_count() == 0


def test_verified_dish_then_pronunciation_check_round_trip(env: Env) -> None:
    text = "Cá kho tộ thơm lừng cả bếp."
    asset = env.service.get_or_create(
        env.request(env.upload("t.wav", 2_000), text=text, clip_texts=("Cá kho tộ 89k",))
    )
    heard = [(word, 0.92) for word in "cá kho tộ thơm lừng cả bếp".split()]
    qc = PronunciationQc(env.settings, env.factory, ScriptedTranscriber(heard), env.guard)
    report = qc.check(asset, text)
    assert report.human_review is False
    with env.factory() as session:
        stored = session.get(TtsAsset, asset.id)
        assert stored is not None and stored.qc_status is QcStatus.PASSED


def test_the_voice_sample_is_listed_for_staff_without_any_cloning(env: Env) -> None:
    catalog = VoiceCatalog(env.settings, env.factory, env.audio)
    (item,) = catalog.list_samples()
    assert (item.provider, item.voice) == ("manual", "gemini-studio")
    assert (env.settings.data_root / item.sample_path).is_file()
