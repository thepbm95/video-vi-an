from pathlib import Path

import pytest
from tests.fakes.tts import FakeAudioProcessor, fake_audio
from tests.helpers.scenes import make_factory, make_settings

from vian_studio.config import Settings
from vian_studio.speech.protocols import InvalidAudioError, TtsValidationError, VoiceProfileError
from vian_studio.speech.voices import VoiceCatalog


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return make_settings(tmp_path)


@pytest.fixture
def catalog(settings: Settings) -> VoiceCatalog:
    return VoiceCatalog(settings, make_factory(settings), FakeAudioProcessor())


def sample(settings: Settings, name: str = "s.wav", ms: int = 3_000) -> Path:
    path = settings.data_root / "tts" / "samples-in" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(fake_audio(ms))
    return path


def test_register_is_get_or_create_and_starts_inactive(catalog: VoiceCatalog) -> None:
    first = catalog.register("gemini", "Kore", "Kore (nữ, ấm)")
    again = catalog.register("gemini", "Kore", "Another label")
    assert first.id == again.id
    assert first.active is False
    assert first.language == "vi"
    assert first.approved_sample_path is None


def test_a_voice_cannot_be_activated_without_a_listened_sample(catalog: VoiceCatalog) -> None:
    profile = catalog.register("gemini", "Kore", "Kore")
    with pytest.raises(VoiceProfileError, match="sample"):
        catalog.activate(profile.id, approved_by="staff-1")


def test_sample_is_normalized_stored_under_the_data_root_and_listed(
    catalog: VoiceCatalog, settings: Settings
) -> None:
    profile = catalog.register("gemini", "Kore", "Kore")
    updated = catalog.attach_sample(profile.id, sample(settings))
    assert updated.approved_sample_path == f"tts/samples/{profile.id}/sample.mp3"
    assert (settings.data_root / updated.approved_sample_path).is_file()
    assert catalog.list_samples() == []  # not approved yet

    catalog.activate(profile.id, approved_by="staff-1")
    (item,) = catalog.list_samples()
    assert item.voice_profile_id == profile.id
    assert item.provider == "gemini" and item.voice == "Kore"
    assert item.sample_path == updated.approved_sample_path


def test_replacing_a_sample_deactivates_the_voice_until_approved_again(
    catalog: VoiceCatalog, settings: Settings
) -> None:
    profile = catalog.register("gemini", "Kore", "Kore")
    catalog.attach_sample(profile.id, sample(settings))
    catalog.activate(profile.id, approved_by="staff-1")
    catalog.attach_sample(profile.id, sample(settings, "s2.wav"))
    assert catalog.list_samples() == []


def test_deactivate_removes_it_from_the_choices(catalog: VoiceCatalog, settings: Settings) -> None:
    profile = catalog.register("manual", "gemini-studio", "Upload từ AI Studio")
    catalog.attach_sample(profile.id, sample(settings))
    catalog.activate(profile.id, approved_by="staff-1")
    catalog.deactivate(profile.id)
    assert catalog.list_samples() == []


def test_activation_needs_an_approver(catalog: VoiceCatalog, settings: Settings) -> None:
    profile = catalog.register("gemini", "Kore", "Kore")
    catalog.attach_sample(profile.id, sample(settings))
    with pytest.raises(VoiceProfileError, match="approver"):
        catalog.activate(profile.id, approved_by="  ")


def test_sample_must_be_short_valid_audio(catalog: VoiceCatalog, settings: Settings) -> None:
    profile = catalog.register("gemini", "Kore", "Kore")
    junk = settings.data_root / "tts" / "samples-in" / "junk.wav"
    junk.parent.mkdir(parents=True, exist_ok=True)
    junk.write_bytes(b"nope")
    with pytest.raises(InvalidAudioError):
        catalog.attach_sample(profile.id, junk)
    with pytest.raises(TtsValidationError, match="long"):
        catalog.attach_sample(profile.id, sample(settings, "long.wav", ms=60_000))
    assert catalog.require(profile.id).approved_sample_path is None


def test_sample_path_must_stay_inside_the_data_root(
    catalog: VoiceCatalog, settings: Settings, tmp_path: Path
) -> None:
    profile = catalog.register("gemini", "Kore", "Kore")
    outside = tmp_path / "x.wav"
    outside.write_bytes(fake_audio(1_000))
    with pytest.raises(TtsValidationError):
        catalog.attach_sample(profile.id, outside)


def test_there_is_no_voice_cloning_entry_point(catalog: VoiceCatalog) -> None:
    public = {name for name in dir(catalog) if not name.startswith("_")}
    assert not {name for name in public if "clone" in name.lower() or "train" in name.lower()}
    # A voice is just a provider's own preset id plus a label; no reference audio creates one.
    with pytest.raises(TypeError):
        catalog.register("gemini", "Kore", "Kore", reference_audio=Path("x.wav"))  # type: ignore[call-arg]
