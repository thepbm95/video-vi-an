import unicodedata
import uuid
from pathlib import Path

import httpx
import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session, sessionmaker
from tests.fakes.tts import FakeAudioProcessor, FakeTtsProvider, fake_audio
from tests.helpers.brand import seed_snapshot
from tests.helpers.scenes import make_factory, make_settings

from vian_studio.brand.evidence import EvidenceResolver
from vian_studio.config import Settings
from vian_studio.domain.enums import BrandSnapshotStatus, QcStatus
from vian_studio.jobs.schemas import JobError, RetryableJobError
from vian_studio.models import BrandSnapshot, TtsAsset, VoiceProfile
from vian_studio.speech.grounding import DishGuard
from vian_studio.speech.protocols import (
    BrandMenuMissingError,
    InvalidAudioError,
    TtsProviderError,
    TtsProviderUnavailableError,
    TtsQueuedError,
    TtsRequest,
    TtsTransientError,
    TtsValidationError,
    UnverifiedDishNameError,
    VoiceoverDisabledError,
    VoiceProfileError,
)
from vian_studio.speech.service import TtsService, tts_cache_key

MENU = [("Cá kho tộ", ["cá kho làng Vũ Đại"]), ("Thịt kho tàu", [])]


def seed_voice(
    factory: sessionmaker[Session],
    *,
    provider: str = "fake",
    voice: str = "voice-a",
    active: bool = True,
) -> uuid.UUID:
    with factory() as session:
        profile = VoiceProfile(
            provider=provider, provider_voice_id=voice, display_name=voice, active=active
        )
        session.add(profile)
        session.commit()
        return profile.id


def request(**overrides: object) -> TtsRequest:
    values: dict[str, object] = {
        "text": "Bữa cơm nào cũng có người chờ bạn về.",
        "provider": "fake",
        "voice": "voice-a",
        "video_duration_ms": 30_000,
    }
    values.update(overrides)
    return TtsRequest(**values)  # type: ignore[arg-type]


class Env:
    def __init__(self, tmp_path: Path, **settings_overrides: object) -> None:
        overrides: dict[str, object] = {"tts_provider": "manual", **settings_overrides}
        self.settings: Settings = make_settings(tmp_path, **overrides)
        self.factory = make_factory(self.settings)
        self.provider = FakeTtsProvider()
        self.audio = FakeAudioProcessor()
        seed_voice(self.factory)
        seed_snapshot(self.factory, MENU)
        self.service = self.build({"fake": self.provider})

    def build(self, providers: dict[str, FakeTtsProvider]) -> TtsService:
        guard = DishGuard(EvidenceResolver(self.settings, self.factory), self.factory)
        return TtsService(self.settings, self.factory, providers, self.audio, guard)

    def count(self) -> int:
        with self.factory() as session:
            return session.scalar(select(func.count()).select_from(TtsAsset)) or 0

    def files(self) -> list[Path]:
        root = self.settings.data_root / "tts"
        return sorted(p for p in root.rglob("*") if p.is_file()) if root.exists() else []


@pytest.fixture
def env(tmp_path: Path) -> Env:
    return Env(tmp_path)


# ---- disabled voice-over ----------------------------------------------------------------------


def test_disabled_voiceover_makes_no_provider_call(env: Env) -> None:
    with pytest.raises(VoiceoverDisabledError):
        env.service.get_or_create(request(enabled=False))
    assert env.provider.calls == 0
    assert env.count() == 0


def test_provider_none_in_settings_disables_every_call(tmp_path: Path) -> None:
    env = Env(tmp_path, tts_provider="none")
    with pytest.raises(VoiceoverDisabledError):
        env.service.get_or_create(request())
    assert env.provider.calls == 0


def test_unregistered_provider_is_terminal_and_makes_no_call(env: Env) -> None:
    with pytest.raises(TtsProviderUnavailableError) as raised:
        env.service.get_or_create(request(provider="gemini", voice="Kore"))
    assert isinstance(raised.value, JobError)
    assert env.provider.calls == 0


# ---- restraint rules --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "text",
    ["Câu một. Câu hai. Câu ba.", "Dòng một\nDòng hai\nDòng ba", "   ", ""],
)
def test_more_than_two_lines_or_blank_text_is_rejected_before_provider(env: Env, text: str) -> None:
    with pytest.raises(TtsValidationError):
        env.service.get_or_create(request(text=text))
    assert env.provider.calls == 0


def test_two_lines_are_allowed(env: Env) -> None:
    asset = env.service.get_or_create(request(text="Cơm nóng canh ngọt.\nVề nhà thôi."))
    assert asset.duration_ms == 3_000


def test_text_over_the_8000_ms_budget_is_rejected_before_provider(env: Env) -> None:
    long_text = " ".join(["từ"] * 33)  # ~8250 ms at 4 words/s
    with pytest.raises(TtsValidationError, match="8000"):
        env.service.get_or_create(request(text=long_text, video_duration_ms=60_000))
    assert env.provider.calls == 0


def test_text_over_30_percent_of_the_video_is_rejected_before_provider(env: Env) -> None:
    text = " ".join(["từ"] * 20)  # ~5000 ms; 30% of 15 s is 4500 ms
    with pytest.raises(TtsValidationError, match="30%"):
        env.service.get_or_create(request(text=text, video_duration_ms=15_000))
    assert env.provider.calls == 0


def test_slower_speed_lengthens_the_estimate(env: Env) -> None:
    text = " ".join(["từ"] * 17)  # 4250 ms at 1.0, 5667 ms at 0.75
    env.service.get_or_create(request(text=text, video_duration_ms=15_000))
    with pytest.raises(TtsValidationError):
        env.service.get_or_create(request(text=text, video_duration_ms=15_000, speed=0.75))


def test_request_cap_lower_than_default_is_honoured(env: Env) -> None:
    with pytest.raises(TtsValidationError):
        env.service.get_or_create(request(max_duration_ms=500))
    assert env.provider.calls == 0


@pytest.mark.parametrize("speed", [0.0, 0.4, 2.5, -1.0])
def test_unreasonable_speed_is_rejected(env: Env, speed: float) -> None:
    with pytest.raises(TtsValidationError):
        env.service.get_or_create(request(speed=speed))
    assert env.provider.calls == 0


def test_generated_audio_longer_than_the_budget_is_rejected_and_not_stored(env: Env) -> None:
    env.provider.duration_ms = 9_000
    with pytest.raises(TtsValidationError, match="8000"):
        env.service.get_or_create(request())
    assert env.provider.calls == 1
    assert env.count() == 0
    assert env.files() == []


def test_generated_audio_longer_than_30_percent_is_rejected(env: Env) -> None:
    env.provider.duration_ms = 5_000
    with pytest.raises(TtsValidationError, match="30%"):
        env.service.get_or_create(request(video_duration_ms=15_000))
    assert env.count() == 0


# ---- dish names -------------------------------------------------------------------------------


def test_unverified_menu_dish_is_blocked_before_provider(env: Env) -> None:
    # "Cá kho tộ" is on the menu, but no clip shows or says it.
    with pytest.raises(UnverifiedDishNameError) as raised:
        env.service.get_or_create(request(text="Cá kho tộ đang sôi trên bếp."))
    assert "Cá kho tộ" in raised.value.names
    assert env.provider.calls == 0


def test_dish_named_in_the_clip_text_is_allowed(env: Env) -> None:
    asset = env.service.get_or_create(
        request(text="Cá kho tộ đang sôi trên bếp.", clip_texts=("Cá kho tộ 89k",))
    )
    assert asset.duration_ms == 3_000
    assert env.provider.calls == 1


def test_dish_not_on_the_menu_is_blocked_before_provider(env: Env) -> None:
    with pytest.raises(UnverifiedDishNameError):
        env.service.get_or_create(
            request(
                text="Bò Wagyu áp chảo thơm lừng.",
                dish_names=("Bò Wagyu áp chảo",),
                clip_texts=("Bò Wagyu áp chảo",),
            )
        )
    assert env.provider.calls == 0


def test_dish_written_without_diacritics_is_not_verified(env: Env) -> None:
    with pytest.raises(UnverifiedDishNameError):
        env.service.get_or_create(request(text="Ca kho to thơm lừng.", clip_texts=("Cá kho tộ",)))
    assert env.provider.calls == 0


def test_another_dish_in_the_clip_is_a_conflict(env: Env) -> None:
    with pytest.raises(UnverifiedDishNameError):
        env.service.get_or_create(request(text="Thịt kho tàu đậm vị.", clip_texts=("Cá kho tộ",)))
    assert env.provider.calls == 0


def test_no_approved_menu_means_no_voice_over_at_all(tmp_path: Path) -> None:
    env = Env(tmp_path)
    with env.factory() as session:
        for snapshot in session.scalars(select(BrandSnapshot)):
            snapshot.status = BrandSnapshotStatus.STAGED
            snapshot.approved_by = None
            snapshot.approved_at = None
        session.commit()
    with pytest.raises(BrandMenuMissingError):
        env.service.get_or_create(
            request(
                text="Cá kho tộ đang sôi.", dish_names=("Cá kho tộ",), clip_texts=("Cá kho tộ",)
            )
        )
    assert env.provider.calls == 0


def test_text_without_dish_names_needs_no_clip_evidence(env: Env) -> None:
    env.service.get_or_create(request(text="Bữa cơm nào cũng có người chờ bạn."))
    assert env.provider.calls == 1


# ---- cache ------------------------------------------------------------------------------------


def test_identical_requests_call_the_provider_once(env: Env) -> None:
    first = env.service.get_or_create(request())
    second = env.service.get_or_create(request())
    assert env.provider.calls == 1
    assert first.id == second.id
    assert env.count() == 1


def test_changed_text_makes_a_new_asset(env: Env) -> None:
    first = env.service.get_or_create(request(text="Cơm nóng canh ngọt."))
    second = env.service.get_or_create(request(text="Cơm nóng canh ngọt nhé."))
    assert first.id != second.id
    assert first.text_hash != second.text_hash
    assert env.provider.calls == 2


def test_whitespace_and_unicode_form_do_not_split_the_cache(env: Env) -> None:
    first = env.service.get_or_create(request(text="Cơm nóng canh ngọt."))
    spaced = unicodedata.normalize("NFD", "  Cơm  nóng canh ngọt. ")
    second = env.service.get_or_create(request(text=spaced))
    assert first.id == second.id
    assert env.provider.calls == 1


def test_changed_speed_makes_a_new_asset(env: Env) -> None:
    first = env.service.get_or_create(request(speed=1.0))
    second = env.service.get_or_create(request(speed=0.9))
    assert first.id != second.id
    assert env.provider.calls == 2


def test_changed_voice_or_provider_makes_a_new_asset(env: Env) -> None:
    seed_voice(env.factory, voice="voice-b")
    seed_voice(env.factory, provider="other", voice="voice-a")
    other = FakeTtsProvider("other")
    service = env.build({"fake": env.provider, "other": other})
    a = service.get_or_create(request())
    b = service.get_or_create(request(voice="voice-b"))
    c = service.get_or_create(request(provider="other"))
    assert len({a.id, b.id, c.id}) == 3
    assert env.provider.calls == 2
    assert other.calls == 1


def test_cache_key_covers_text_voice_speed_and_provider() -> None:
    base = tts_cache_key(request())
    assert base == tts_cache_key(request())
    assert len(base) == 64
    for change in (
        {"text": "Khác."},
        {"voice": "voice-b"},
        {"speed": 0.9},
        {"provider": "other"},
    ):
        assert tts_cache_key(request(**change)) != base
    # Constraints and grounding inputs do not change the audio, so they are not in the key.
    assert tts_cache_key(request(video_duration_ms=60_000, clip_texts=("x",))) == base


def test_distinct_uploads_for_the_same_text_make_distinct_keys() -> None:
    first = tts_cache_key(request(source_audio_sha256="a" * 64))
    second = tts_cache_key(request(source_audio_sha256="b" * 64))
    assert len({first, second, tts_cache_key(request())}) == 3


def test_cache_hit_still_enforces_the_rules(env: Env) -> None:
    env.service.get_or_create(request(video_duration_ms=30_000))
    with pytest.raises(TtsValidationError):  # same audio, but the video is now too short
        env.service.get_or_create(request(video_duration_ms=5_000))


def test_cache_survives_a_new_service_instance(env: Env) -> None:
    env.service.get_or_create(request())
    env.build({"fake": env.provider}).get_or_create(request())
    assert env.provider.calls == 1


def test_cached_asset_with_missing_file_is_regenerated_in_place(env: Env) -> None:
    first = env.service.get_or_create(request())
    (env.settings.data_root / first.audio_path).unlink()
    second = env.service.get_or_create(request())
    assert second.id == first.id
    assert env.provider.calls == 2
    assert (env.settings.data_root / second.audio_path).is_file()
    assert env.count() == 1


# ---- stored asset -----------------------------------------------------------------------------


def test_asset_is_stored_under_the_data_root_with_metadata_but_no_secret(env: Env) -> None:
    asset = env.service.get_or_create(request(speed=0.9))
    assert asset.audio_path == f"tts/{asset.id}/voiceover.mp3"
    assert (env.settings.data_root / asset.audio_path).is_file()
    assert asset.qc_status is QcStatus.PENDING
    meta = asset.provider_meta
    assert meta["provider"] == "fake" and meta["voice"] == "voice-a"
    assert meta["speed"] == 0.9 and meta["format"] == "mp3"
    assert meta["cache_key"] == tts_cache_key(request(speed=0.9))
    assert meta["adapter"] == {"fake": True}
    assert [p.name for p in env.files()] == ["voiceover.mp3"]


def test_speed_is_applied_by_the_normalizer_unless_the_provider_did(env: Env) -> None:
    asset = env.service.get_or_create(request(speed=1.5))
    assert env.audio.normalized[-1][2] == 1.5
    assert asset.duration_ms == 2_000

    seed_voice(env.factory, provider="done", voice="voice-a")
    done = FakeTtsProvider("done", speed_applied=True)
    env.build({"done": done}).get_or_create(request(provider="done", speed=1.5))
    assert env.audio.normalized[-1][2] == 1.0


def test_voice_profile_must_exist_and_be_active(env: Env) -> None:
    seed_voice(env.factory, voice="draft-voice", active=False)
    for voice in ("draft-voice", "nobody"):
        with pytest.raises(VoiceProfileError):
            env.service.get_or_create(request(voice=voice))
    assert env.provider.calls == 0


# ---- provider failures ------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("error", "retryable"),
    [
        (TtsTransientError("timeout"), True),
        (TtsQueuedError("queued"), True),
        (TtsProviderError("rejected"), False),
        (InvalidAudioError("bad"), False),
    ],
)
def test_error_classification_follows_the_job_error_types(
    env: Env, error: Exception, retryable: bool
) -> None:
    env.provider.error = error
    with pytest.raises(RetryableJobError if retryable else JobError) as raised:
        env.service.get_or_create(request())
    assert isinstance(raised.value, RetryableJobError) is retryable
    assert isinstance(raised.value, JobError) is (not retryable)
    assert env.count() == 0
    assert env.files() == []


def test_httpx_timeout_escaping_a_provider_is_retryable(env: Env) -> None:
    env.provider.error = httpx.ReadTimeout("slow")
    with pytest.raises(RetryableJobError):
        env.service.get_or_create(request())
    assert env.count() == 0


def test_os_error_while_storing_is_retryable_and_leaves_nothing(env: Env) -> None:
    env.audio.fail_normalize = OSError("disk busy")
    with pytest.raises(RetryableJobError):
        env.service.get_or_create(request())
    assert env.count() == 0
    assert env.files() == []


@pytest.mark.parametrize("audio", [b"", b"not audio at all", fake_audio(0)])
def test_invalid_or_empty_audio_is_terminal_and_never_becomes_an_asset(
    env: Env, audio: bytes
) -> None:
    env.provider.audio = audio
    with pytest.raises(InvalidAudioError) as raised:
        env.service.get_or_create(request())
    assert isinstance(raised.value, JobError)
    assert env.count() == 0
    assert env.files() == []


def test_failure_in_normalization_leaves_no_partial_file(env: Env) -> None:
    env.audio.fail_normalize = InvalidAudioError("encoder crashed")
    with pytest.raises(InvalidAudioError):
        env.service.get_or_create(request())
    assert env.count() == 0
    assert env.files() == []


def test_failed_attempt_can_be_retried_and_then_succeeds(env: Env) -> None:
    env.provider.error = TtsTransientError("timeout")
    with pytest.raises(RetryableJobError):
        env.service.get_or_create(request())
    env.provider.error = None
    asset = env.service.get_or_create(request())
    assert asset.duration_ms == 3_000
    assert env.count() == 1


# ---- exact boundaries -------------------------------------------------------------------------


def test_audio_of_exactly_8000_ms_is_accepted(env: Env) -> None:
    env.provider.duration_ms = 8_000
    asset = env.service.get_or_create(request(video_duration_ms=60_000))
    assert asset.duration_ms == 8_000


def test_audio_one_ms_over_8000_is_rejected(env: Env) -> None:
    env.provider.duration_ms = 8_001
    with pytest.raises(TtsValidationError, match="8000"):
        env.service.get_or_create(request(video_duration_ms=60_000))
    assert env.count() == 0


def test_audio_of_exactly_30_percent_is_accepted_and_one_ms_over_is_not(env: Env) -> None:
    env.provider.duration_ms = 3_000
    assert env.service.get_or_create(request(video_duration_ms=10_000)).duration_ms == 3_000
    env.provider.duration_ms = 3_001
    with pytest.raises(TtsValidationError, match="30%"):
        env.service.get_or_create(request(text="Một câu khác.", video_duration_ms=10_000))


def test_estimate_of_exactly_the_cap_is_accepted(env: Env) -> None:
    text = " ".join(["từ"] * 12)  # 3000 ms = 30% of 10 s
    assert env.service.get_or_create(request(text=text, video_duration_ms=10_000))
    with pytest.raises(TtsValidationError):
        env.service.get_or_create(request(text=text + " từ", video_duration_ms=10_000))


# ---- concurrency and persistence failures -----------------------------------------------------


def tts_tree(env: Env) -> list[Path]:
    root = env.settings.data_root / "tts"
    return sorted(root.rglob("*")) if root.exists() else []


def test_losing_a_concurrent_insert_returns_the_winner_and_drops_our_copy(env: Env) -> None:
    winner_service = env.build({"fake": FakeTtsProvider("fake")})
    winners: list[TtsAsset] = []

    class RacingProvider(FakeTtsProvider):
        def synthesize(self, req: TtsRequest):  # type: ignore[no-untyped-def]
            if not winners:  # another worker finishes the same request while we synthesize
                winners.append(winner_service.get_or_create(request()))
            return super().synthesize(req)

    loser = RacingProvider("fake")
    result = env.build({"fake": loser}).get_or_create(request())
    assert loser.calls == 1
    assert result.id == winners[0].id
    assert env.count() == 1
    assert [p.name for p in env.files()] == ["voiceover.mp3"]
    assert env.files()[0].parent.name == str(winners[0].id)
    assert (env.settings.data_root / result.audio_path).is_file()
    # no leftover directory of the loser, nor .incoming/.staged files
    assert [p for p in tts_tree(env) if p.is_dir()] == [env.files()[0].parent]


def test_persist_failure_after_the_rename_removes_the_file_and_leaves_no_row(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    def boom(*_args: object, **_kwargs: object) -> TtsAsset:
        raise RuntimeError("insert failed")

    monkeypatch.setattr(env.service, "_persist", boom)
    with pytest.raises(RuntimeError):
        env.service.get_or_create(request())
    assert env.count() == 0
    assert tts_tree(env) == []  # no voiceover.mp3, no .incoming/.staged, no empty directory


def test_a_real_insert_failure_leaves_no_row_or_file(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken_commit(self: Session) -> None:
        raise OperationalError("INSERT", {}, Exception("disk I/O error"))

    monkeypatch.setattr(Session, "commit", broken_commit)
    with pytest.raises(OperationalError):
        env.service.get_or_create(request())
    monkeypatch.undo()
    assert env.count() == 0
    assert tts_tree(env) == []


def test_database_locked_is_retryable_and_leaves_nothing(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    def locked(self: Session) -> None:
        raise OperationalError("INSERT", {}, Exception("database is locked"))

    monkeypatch.setattr(Session, "commit", locked)
    with pytest.raises(RetryableJobError):
        env.service.get_or_create(request())
    monkeypatch.undo()
    assert env.count() == 0
    assert tts_tree(env) == []
    assert env.service.get_or_create(request()).duration_ms == 3_000  # the retry succeeds


def test_default_registration_is_manual_only(tmp_path: Path) -> None:
    from vian_studio.speech.service import build_tts_providers

    settings = make_settings(tmp_path)
    assert sorted(build_tts_providers(settings, FakeAudioProcessor())) == ["manual"]
