"""Render-level audio policy: what the owner decided, applied on top of the stored timeline.

The planner's `AudioPlan` says what Claude proposed (`keep_source_audio`, `music_asset_id`). The
owner's decisions live in `Settings` so they hold for every render without touching stored drafts
or the planner prompt:

- `render_source_audio = "mute"` discards the source clips' audio completely (their background
  music may not be ours to publish); `"keep"` (default) follows the plan.
- `render_music_asset_id` is the approved music bed used when a plan names none.
- `render_allow_silent` is the explicit request for an export without any sound; without it a
  render that ends up with no music, no voice-over and no source audio is a QC error.
"""

from vian_studio.config import Settings
from vian_studio.planning.schemas import AudioPlan


def keeps_source_audio(audio: AudioPlan, settings: Settings) -> bool:
    return audio.keep_source_audio and settings.render_source_audio == "keep"


def default_music_asset_id(settings: Settings) -> str | None:
    """The configured default music bed; a blank string is never an id."""
    return (settings.render_music_asset_id or "").strip() or None


def music_asset_id(audio: AudioPlan, settings: Settings) -> str | None:
    """The plan's music id, else the default; a blank string is never an id."""
    planned = (audio.music_asset_id or "").strip()
    return planned or default_music_asset_id(settings)


def silent_export_allowed(audio: AudioPlan, settings: Settings, *, voiceover: bool) -> bool:
    """True when the owner asked for a silent export AND nothing in the render makes sound."""
    if not settings.render_allow_silent:
        return False
    return not (voiceover or keeps_source_audio(audio, settings) or music_asset_id(audio, settings))
