"""Packaging pins that protect the optional extras from known-bad releases."""

import tomllib
from pathlib import Path

from packaging.requirements import Requirement

ROOT = Path(__file__).resolve().parents[2]


def test_ml_extra_pins_av_below_16() -> None:
    """faster-whisper 1.2.1 calls av.open(metadata_errors=...), which av 19 rejects: every
    transcription crashes. The pin must stay until faster-whisper is fixed."""
    data = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    requirements = [Requirement(text) for text in data["project"]["optional-dependencies"]["ml"]]
    [pin] = [r for r in requirements if r.name == "av"]
    assert pin.specifier.contains("15.1.0")
    assert not pin.specifier.contains("16.0.0")
    assert not pin.specifier.contains("19.0.2")
