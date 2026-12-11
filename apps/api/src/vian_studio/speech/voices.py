"""Approved voice profiles and their listening samples (Spec §9.3, §15).

A voice is only a provider's own preset (`provider`, `provider_voice_id`) plus a label. Staff
listen to a sample, then activate the voice; only active voices can be used by `TtsService`.
Nothing here accepts reference audio to build a voice: there is no cloning, and the sample is
the provider's own output, never a recording of a real employee or customer.

Replacing a sample deactivates the voice until it is approved again.
"""

import os
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from vian_studio.config import Settings, resolve_under_data_root
from vian_studio.models import VoiceProfile
from vian_studio.repositories import VoiceProfileRepository
from vian_studio.speech.audio import AudioProcessor
from vian_studio.speech.manual import resolve_upload_path
from vian_studio.speech.protocols import (
    TtsTransientError,
    TtsValidationError,
    VoiceProfileError,
)

MAX_SAMPLE_MS = 15_000
# Runs inside the transaction of register / activate / deactivate, just before it commits (the
# API's audit row), so the change and its record succeed or fail together.
CommitHook = Callable[[Session, VoiceProfile], None]
SAMPLE_NAME = "sample.mp3"


@dataclass(frozen=True)
class VoiceSample:
    voice_profile_id: uuid.UUID
    provider: str
    voice: str
    display_name: str
    sample_path: str  # relative to the data root


class VoiceCatalog:
    def __init__(
        self, settings: Settings, factory: sessionmaker[Session], audio: AudioProcessor
    ) -> None:
        self.settings = settings
        self.factory = factory
        self.audio = audio

    # ------------------------------------------------------------------ profiles
    def register(
        self,
        provider: str,
        voice: str,
        display_name: str,
        language: str = "vi",
        *,
        on_commit: CommitHook | None = None,
    ) -> VoiceProfile:
        """Get or create the (inactive) profile of a provider preset."""
        stmt = select(VoiceProfile).where(
            VoiceProfile.provider == provider, VoiceProfile.provider_voice_id == voice
        )
        with self.factory() as session:
            profile = session.scalars(stmt).first()
            if profile is None:
                profile = VoiceProfileRepository(session).add(
                    VoiceProfile(
                        provider=provider,
                        provider_voice_id=voice,
                        display_name=display_name,
                        language=language,
                    )
                )
            if on_commit is not None:
                on_commit(session, profile)
            session.commit()
            session.refresh(profile)
            session.expunge(profile)
            return profile

    def require(self, profile_id: uuid.UUID) -> VoiceProfile:
        with self.factory() as session:
            profile = VoiceProfileRepository(session).require(profile_id)
            session.expunge(profile)
            return profile

    # ------------------------------------------------------------------ samples
    def attach_sample(self, profile_id: uuid.UUID, source: Path) -> VoiceProfile:
        """Normalize `source` (inside the data root) as the voice's sample; needs re-approval."""
        path = resolve_upload_path(self.settings, source)
        info = self.audio.inspect(path)
        if info.duration_ms > MAX_SAMPLE_MS:
            raise TtsValidationError(
                f"the voice sample is too long ({info.duration_ms} ms; at most {MAX_SAMPLE_MS} ms)"
            )
        relative = f"tts/samples/{profile_id}/{SAMPLE_NAME}"
        final = resolve_under_data_root(relative, settings=self.settings)
        staged = final.with_name(f".sample.{uuid.uuid4().hex}.tmp.mp3")
        try:
            try:
                final.parent.mkdir(parents=True, exist_ok=True)
                self.audio.normalize(path, staged)
                os.replace(staged, final)
            except OSError as exc:
                raise TtsTransientError(
                    f"cannot store the voice sample ({type(exc).__name__})"
                ) from exc
        finally:
            staged.unlink(missing_ok=True)
        with self.factory() as session:
            profile = VoiceProfileRepository(session).require(profile_id)
            profile.approved_sample_path = relative
            profile.active = False
            session.commit()
            session.refresh(profile)
            session.expunge(profile)
            return profile

    def activate(
        self, profile_id: uuid.UUID, *, approved_by: str, on_commit: CommitHook | None = None
    ) -> VoiceProfile:
        if not approved_by.strip():
            raise VoiceProfileError("an approver name is required to activate a voice")
        return self._set_active(profile_id, True, on_commit)

    def deactivate(
        self, profile_id: uuid.UUID, *, on_commit: CommitHook | None = None
    ) -> VoiceProfile:
        return self._set_active(profile_id, False, on_commit)

    def _set_active(
        self, profile_id: uuid.UUID, active: bool, on_commit: CommitHook | None = None
    ) -> VoiceProfile:
        with self.factory() as session:
            profile = VoiceProfileRepository(session).require(profile_id)
            if active and not profile.approved_sample_path:
                raise VoiceProfileError("a voice needs a listened sample before it is activated")
            profile.active = active
            if on_commit is not None:
                on_commit(session, profile)
            session.commit()
            session.refresh(profile)
            session.expunge(profile)
            return profile

    def list_samples(self) -> list[VoiceSample]:
        """Active voices with a sample, for staff to listen to and pick from."""
        stmt = (
            select(VoiceProfile)
            .where(VoiceProfile.active.is_(True), VoiceProfile.approved_sample_path.is_not(None))
            .order_by(VoiceProfile.display_name, VoiceProfile.id)
        )
        with self.factory() as session:
            return [
                VoiceSample(
                    p.id, p.provider, p.provider_voice_id, p.display_name, p.approved_sample_path
                )
                for p in session.scalars(stmt)
                if p.approved_sample_path
            ]
