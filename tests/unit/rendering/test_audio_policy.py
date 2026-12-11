import pytest
from tests.helpers.planning import make_bounds
from tests.helpers.timelines import make_draft

from vian_studio.config import Settings
from vian_studio.planning.schemas import AudioPlan
from vian_studio.rendering.audio_policy import (
    keeps_source_audio,
    music_asset_id,
    silent_export_allowed,
)


def audio(**changes: object) -> AudioPlan:
    plan = make_draft(make_bounds(7)).timeline.tracks.audio
    return plan.model_copy(update=changes)


def settings(**kwargs: object) -> Settings:
    return Settings(_env_file=None, **kwargs)  # type: ignore[arg-type]


def test_source_audio_is_kept_by_default_and_follows_the_plan() -> None:
    assert keeps_source_audio(audio(keep_source_audio=True), settings())
    assert not keeps_source_audio(audio(keep_source_audio=False), settings())


def test_the_owner_policy_mutes_source_audio_whatever_the_plan_says() -> None:
    muted = settings(render_source_audio="mute")
    assert not keeps_source_audio(audio(keep_source_audio=True), muted)
    assert not keeps_source_audio(audio(keep_source_audio=False), muted)


def test_an_unknown_source_audio_policy_is_refused() -> None:
    with pytest.raises(ValueError):
        settings(render_source_audio="maybe")


def test_the_default_music_fills_in_only_when_the_plan_names_none() -> None:
    fallback = settings(render_music_asset_id="house-track")
    assert music_asset_id(audio(music_asset_id=None), fallback) == "house-track"
    assert music_asset_id(audio(music_asset_id="chosen"), fallback) == "chosen"
    assert music_asset_id(audio(music_asset_id=None), settings()) is None


def test_a_silent_export_needs_the_explicit_flag_and_no_sound_source() -> None:
    quiet = audio(keep_source_audio=False, music_asset_id=None)
    assert not silent_export_allowed(quiet, settings(), voiceover=False)
    allowed = settings(render_allow_silent=True)
    assert silent_export_allowed(quiet, allowed, voiceover=False)
    assert not silent_export_allowed(quiet, allowed, voiceover=True)
    assert not silent_export_allowed(audio(keep_source_audio=True), allowed, voiceover=False)
    assert not silent_export_allowed(audio(music_asset_id="m"), allowed, voiceover=False)
    default_music = settings(render_allow_silent=True, render_music_asset_id="m")
    assert not silent_export_allowed(quiet, default_music, voiceover=False)


@pytest.mark.parametrize("blank", ["", "  ", "	"])
def test_a_blank_default_music_id_means_none(blank: str, monkeypatch: pytest.MonkeyPatch) -> None:
    assert settings(render_music_asset_id=blank).render_music_asset_id is None
    monkeypatch.setenv("VIAN_RENDER_MUSIC_ASSET_ID", blank)  # as shipped in .env.example
    from_env = Settings(_env_file=None)
    assert from_env.render_music_asset_id is None
    assert music_asset_id(audio(music_asset_id=None), from_env) is None


@pytest.mark.parametrize("blank", ["", "  "])
def test_the_policy_ignores_a_blank_id_even_on_a_hand_built_settings(blank: str) -> None:
    odd = Settings.model_construct(render_music_asset_id=blank)  # skips validation
    assert music_asset_id(audio(music_asset_id=None), odd) is None
    assert music_asset_id(audio(music_asset_id=blank), odd) is None
    quiet = audio(keep_source_audio=False, music_asset_id=None)
    flagged = Settings.model_construct(render_music_asset_id=blank, render_allow_silent=True)
    assert silent_export_allowed(quiet, flagged, voiceover=False)  # a blank id is no music


def test_a_real_default_music_id_is_trimmed_and_kept(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("VIAN_RENDER_MUSIC_ASSET_ID", " abc-123 ")
    configured = Settings(_env_file=None)
    assert music_asset_id(audio(music_asset_id=None), configured) == "abc-123"
