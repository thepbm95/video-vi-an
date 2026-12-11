import json
import uuid
from pathlib import Path

import pytest
from sqlalchemy.orm import Session, sessionmaker
from tests.fakes.tts import ScriptedTranscriber, fake_audio
from tests.helpers.brand import seed_snapshot
from tests.helpers.scenes import make_factory, make_settings

from vian_studio.brand.evidence import EvidenceResolver
from vian_studio.config import Settings
from vian_studio.domain.enums import QcStatus
from vian_studio.domain.errors import IntelligenceDependencyError
from vian_studio.jobs.schemas import RetryableJobError
from vian_studio.models import TtsAsset, VoiceProfile
from vian_studio.speech.grounding import DishGuard
from vian_studio.speech.protocols import InvalidAudioError
from vian_studio.speech.qc import PronunciationQc

MENU = [("Cá kho tộ", []), ("Thịt kho tàu", [])]


class Env:
    def __init__(self, tmp_path: Path) -> None:
        self.settings: Settings = make_settings(tmp_path)
        self.factory: sessionmaker[Session] = make_factory(self.settings)
        seed_snapshot(self.factory, MENU)
        self.guard = DishGuard(EvidenceResolver(self.settings, self.factory), self.factory)
        self.asset_id = self._asset()

    def _asset(self) -> uuid.UUID:
        with self.factory() as session:
            profile = VoiceProfile(provider="fake", provider_voice_id="v", display_name="v")
            session.add(profile)
            session.flush()
            asset = TtsAsset(
                text_hash="h" * 64,
                voice_profile_id=profile.id,
                audio_path="",
                duration_ms=2_000,
                provider_meta={"provider": "fake"},
            )
            session.add(asset)
            session.flush()
            asset.audio_path = f"tts/{asset.id}/voiceover.mp3"
            path = self.settings.data_root / asset.audio_path
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(fake_audio(2_000))
            session.commit()
            return asset.id

    def asset(self) -> TtsAsset:
        with self.factory() as session:
            asset = session.get(TtsAsset, self.asset_id)
            assert asset is not None
            session.expunge(asset)
            return asset

    def qc(self, words: list[tuple[str, float]] | None) -> PronunciationQc:
        transcriber = None if words is None else ScriptedTranscriber(words)
        return PronunciationQc(self.settings, self.factory, transcriber, self.guard)


def words(text: str, probability: float = 0.9) -> list[tuple[str, float]]:
    return [(word, probability) for word in text.split()]


@pytest.fixture
def env(tmp_path: Path) -> Env:
    return Env(tmp_path)


def test_clean_read_passes_without_review(env: Env) -> None:
    text = "Cá kho tộ thơm lừng cả bếp"
    report = env.qc(words(text)).check(env.asset(), text)
    assert report.human_review is False
    assert report.reasons == ()
    assert report.confidence == pytest.approx(0.9)
    assert report.coverage == pytest.approx(1.0)
    assert [(t.name, t.found) for t in report.menu_terms] == [("Cá kho tộ", True)]
    assert report.asset_id == env.asset_id
    assert env.asset().qc_status is QcStatus.PASSED


def test_low_confidence_flags_human_review_but_does_not_reject(env: Env) -> None:
    text = "Bữa cơm nào cũng có người chờ bạn về"
    report = env.qc(words(text, 0.3)).check(env.asset(), text)
    assert report.human_review is True
    assert "low_confidence" in report.reasons
    assert env.asset().qc_status is QcStatus.PENDING  # never FAILED: a person decides


def test_menu_term_mismatch_flags_human_review(env: Env) -> None:
    expected = "Cá kho tộ thơm lừng cả bếp"
    heard = "cá kho tô thơm lừng cả bếp"  # tộ heard as tô
    report = env.qc(words(heard)).check(env.asset(), expected)
    assert report.human_review is True
    assert "menu_term_mismatch" in report.reasons
    assert [(t.name, t.found) for t in report.menu_terms] == [("Cá kho tộ", False)]
    assert report.menu_terms[0].heard is not None


def test_menu_term_matches_ignoring_case_and_punctuation(env: Env) -> None:
    report = env.qc(words("CÁ KHO TỘ, thơm lừng")).check(env.asset(), "Cá kho tộ thơm lừng")
    assert report.human_review is False


def test_diacritics_matter_for_menu_terms_but_not_for_coverage(env: Env) -> None:
    # Everything else is read right, only the dish loses its marks.
    report = env.qc(words("ca kho to thom lung")).check(env.asset(), "Cá kho tộ thơm lừng")
    assert report.coverage == pytest.approx(1.0)
    assert report.human_review is True
    assert report.reasons == ("menu_term_mismatch",)


def test_low_coverage_flags_human_review(env: Env) -> None:
    report = env.qc(words("hôm nay trời đẹp quá")).check(
        env.asset(), "Bữa cơm nào cũng có người chờ bạn về"
    )
    assert report.human_review is True
    assert "low_coverage" in report.reasons


def test_empty_transcript_flags_human_review(env: Env) -> None:
    report = env.qc([]).check(env.asset(), "Bữa cơm nào cũng có người chờ bạn về")
    assert report.human_review is True
    assert "empty_transcript" in report.reasons
    assert report.confidence is None


def test_no_transcriber_means_review_not_a_crash(env: Env) -> None:
    report = env.qc(None).check(env.asset(), "Cá kho tộ thơm lừng")
    assert report.human_review is True
    assert report.reasons == ("transcriber_unavailable",)
    assert env.asset().qc_status is QcStatus.PENDING


def test_text_without_menu_dishes_has_no_term_checks(env: Env) -> None:
    text = "Bữa cơm nào cũng có người chờ bạn về"
    report = env.qc(words(text)).check(env.asset(), text)
    assert report.menu_terms == ()
    assert report.human_review is False


def test_thresholds_come_from_settings(tmp_path: Path) -> None:
    env = Env(tmp_path)
    env.settings = make_settings(tmp_path, tts_qc_min_confidence=0.95)
    text = "Bữa cơm nào cũng có người chờ bạn về"
    report = env.qc(words(text, 0.9)).check(env.asset(), text)
    assert "low_confidence" in report.reasons


def test_the_report_is_stored_on_the_asset_and_is_json(env: Env) -> None:
    text = "Cá kho tộ thơm lừng cả bếp"
    report = env.qc(words(text)).check(env.asset(), text)
    stored = env.asset().provider_meta["pronunciation_qc"]
    assert stored == report.to_json()
    assert json.loads(json.dumps(stored)) == stored
    assert env.asset().provider_meta["provider"] == "fake"  # existing metadata is kept


def test_a_second_check_replaces_the_stored_verdict(env: Env) -> None:
    text = "Cá kho tộ thơm lừng cả bếp"
    env.qc(words("hôm nay trời đẹp quá")).check(env.asset(), text)
    assert env.asset().qc_status is QcStatus.PENDING
    env.qc(words(text)).check(env.asset(), text)
    assert env.asset().qc_status is QcStatus.PASSED


def test_missing_audio_file_is_terminal(env: Env) -> None:
    (env.settings.data_root / env.asset().audio_path).unlink()
    with pytest.raises(InvalidAudioError):
        env.qc(words("x")).check(env.asset(), "x")


def test_transcriber_oserror_is_retryable(env: Env) -> None:
    class Busy:
        model_id = "busy"

        def transcribe(self, audio: Path, language: str = "vi") -> object:
            raise OSError("model file locked")

    qc = PronunciationQc(env.settings, env.factory, Busy(), env.guard)  # type: ignore[arg-type]
    with pytest.raises(RetryableJobError):
        qc.check(env.asset(), "x")


def test_a_transcriber_that_cannot_be_built_records_skipped(env: Env) -> None:
    class Unbuildable:  # a lazy transcriber whose `ml` extra is missing
        model_id = "lazy"

        def transcribe(self, audio: Path, language: str = "vi") -> object:
            raise IntelligenceDependencyError("faster-whisper is not installed")

    qc = PronunciationQc(env.settings, env.factory, Unbuildable(), env.guard)  # type: ignore[arg-type]
    report = qc.check(env.asset(), "xin chào")
    assert report.skipped and report.reasons == ("transcriber_unavailable",)
