"""The text a render was built from, recorded at render start and compared at approval time."""

from typing import Any


def render_text_snapshot(data: Any) -> dict[str, Any]:
    """Hook, caption and voice-over script of a stored timeline's data (all `None` when absent)."""
    tdata = data if isinstance(data, dict) else {}
    audio = (tdata.get("tracks") or {}).get("audio") or {}
    voiceover = audio.get("voiceover") or {}
    return {
        "hook": tdata.get("hook"),
        "caption": tdata.get("caption"),
        "voiceover": voiceover.get("script") if isinstance(voiceover, dict) else None,
    }
