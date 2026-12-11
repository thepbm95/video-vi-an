"""A `RenderService` wired to a fake TTS provider, to drive the render-time voice-over path.

The voice-over a render uses is made by `RenderService._voiceover` (dish guard, 1-2 lines, 8 s /
30% budget, cached `TtsAsset`); `Rig.make_voiceover` calls exactly that for a stored draft.
"""

import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy.orm import Session, sessionmaker
from tests.fakes.tts import FakeAudioProcessor, FakeTtsProvider
from tests.helpers.brand import seed_snapshot
from tests.integration.api.conftest import ApiEnv

from vian_studio.brand.evidence import EvidenceResolver
from vian_studio.jobs.runner import sanitize_error
from vian_studio.media.ffmpeg import FfmpegTools
from vian_studio.models import TtsAsset, VoiceProfile
from vian_studio.rendering.service import RenderService
from vian_studio.rendering.subtitles import ApproxMeasure, TextLayouter
from vian_studio.rendering.validator import TimelineValidator, load_scene_rows
from vian_studio.speech.grounding import DishGuard
from vian_studio.speech.service import TtsService

SCRIPT = "Cơm nóng, canh ngọt."


def voice(script: str = SCRIPT) -> dict[str, Any]:
    """A planned voice-over for `seed_draft(voiceover=...)`."""
    return {
        "enabled": True,
        "script": script,
        "voice_profile_id": None,
        "start_ms": 1000,
        "max_duration_ms": 6000,
    }


@dataclass(frozen=True)
class MadeVoiceover:
    """`asset` is set when the voice-over was made; otherwise `error` says why it was refused."""

    asset: TtsAsset | None
    error: str | None
    warnings: list[str]


class Rig:
    def __init__(
        self, env: ApiEnv, provider: FakeTtsProvider, *, menu: bool | None = False
    ) -> None:
        self.env = env
        self.provider = provider
        with env.factory() as session:
            session.add(
                VoiceProfile(
                    provider=provider.name,
                    provider_voice_id="voice-a",
                    display_name="A",
                    active=True,
                )
            )
            session.commit()
        if menu is not None:  # the dish guard fails closed: no approved menu, no voice-over
            seed_snapshot(env.factory, [("Cá kho tộ", [])] if menu else [("Món lạ", [])])
        self.audio = FakeAudioProcessor()
        guard = DishGuard(EvidenceResolver(env.settings, env.factory), env.factory)
        tts = TtsService(env.settings, env.factory, {provider.name: provider}, self.audio, guard)
        validator = TimelineValidator(
            env.settings,
            env.factory,
            EvidenceResolver(env.settings, env.factory),
            TextLayouter(ApproxMeasure()),
        )
        self.service = RenderService(
            env.settings,
            env.factory,
            validator,
            FfmpegTools("ffmpeg", "ffprobe"),
            tts=tts,
        )

    def make_voiceover(self, timeline_id: uuid.UUID) -> MadeVoiceover:
        """Make the voice-over of a stored draft exactly as its render would. A refusal (dish
        guard, missing menu, budget...) comes back as `error`, not as an exception."""
        draft = self.service.timeline_draft(timeline_id)
        factory: sessionmaker[Session] = self.env.factory
        with factory() as session:
            rows = load_scene_rows(session, draft.timeline.scene_ids)
        warnings: list[str] = []
        try:
            found = self.service._voiceover(draft, rows, None, warnings)
        except Exception as exc:  # the render path lets the guards' errors propagate
            return MadeVoiceover(None, sanitize_error(str(exc)), warnings)
        return MadeVoiceover(found[0] if found is not None else None, None, warnings)
