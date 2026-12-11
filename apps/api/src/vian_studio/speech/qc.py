"""Pronunciation QC: transcribe the clip and compare it with the script (Spec §9.3, §15.4).

The generated voice-over is run back through the project's `Transcriber`. The check flags
`human_review` (a person must listen) when:
- the transcript is empty                              (`empty_transcript`)
- mean word confidence is below `tts_qc_min_confidence` (`low_confidence`)
- less of the script is heard than `tts_qc_min_coverage` (`low_coverage`; compared without
  diacritics, so a recogniser dropping marks does not flag ordinary words)
- a menu dish in the script is not heard spelled exactly as written (`menu_term_mismatch`;
  diacritics matter here: "tộ" and "tô" are different dishes)
- there is no transcriber configured                    (`transcriber_unavailable`, `skipped`)

A flagged clip is never rejected and never fails the project: the asset stays `pending` for a
person to approve; a clean clip becomes `passed`. The report is stored on the asset
(`provider_meta["pronunciation_qc"]`).
"""

import uuid
from dataclasses import dataclass
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session, sessionmaker

from vian_studio.config import Settings, resolve_under_data_root
from vian_studio.domain.enums import QcStatus
from vian_studio.domain.errors import IntelligenceDependencyError
from vian_studio.intelligence.protocols import Transcriber
from vian_studio.intelligence.text import fold_diacritics, tokens
from vian_studio.models import TtsAsset
from vian_studio.repositories import TtsAssetRepository
from vian_studio.speech.grounding import DishGuard
from vian_studio.speech.protocols import InvalidAudioError, TtsTransientError

Tokens = tuple[str, ...]


@dataclass(frozen=True)
class TermCheck:
    name: str  # canonical menu name
    expected: str  # as written in the script
    found: bool  # heard, spelled the same (diacritics included)
    heard: str | None  # the closest heard words (same letters ignoring marks), if any


@dataclass(frozen=True)
class PronunciationReport:
    asset_id: uuid.UUID
    transcript: str
    confidence: float | None
    coverage: float
    menu_terms: tuple[TermCheck, ...]
    reasons: tuple[str, ...]
    # True when the voice-over was NOT actually compared with its script (no transcriber, or
    # the transcriber failed): recorded explicitly so "unchecked" is never read as "clean".
    skipped: bool = False

    @property
    def human_review(self) -> bool:
        return bool(self.reasons)

    def to_json(self) -> dict[str, Any]:
        return {
            "asset_id": str(self.asset_id),
            "transcript": self.transcript,
            "confidence": None if self.confidence is None else round(self.confidence, 4),
            "coverage": round(self.coverage, 4),
            "menu_terms": [
                {"name": t.name, "expected": t.expected, "found": t.found, "heard": t.heard}
                for t in self.menu_terms
            ],
            "reasons": list(self.reasons),
            "skipped": self.skipped,
            "human_review": self.human_review,
        }


def _find(words: Tokens, wanted: Tokens) -> int | None:
    size = len(wanted)
    for index in range(len(words) - size + 1):
        if words[index : index + size] == wanted:
            return index
    return None


class PronunciationQc:
    def __init__(
        self,
        settings: Settings,
        factory: sessionmaker[Session],
        transcriber: Transcriber | None,
        guard: DishGuard,
    ) -> None:
        self.settings = settings
        self.factory = factory
        self.transcriber = transcriber
        self.guard = guard

    def check(self, asset: TtsAsset, expected_text: str) -> PronunciationReport:
        path = resolve_under_data_root(asset.audio_path, settings=self.settings)
        if not path.is_file():
            raise InvalidAudioError(f"{path.name}: stored voice-over file is missing")
        if self.transcriber is None:
            return self.skip(asset, "transcriber_unavailable")
        try:
            report = self._compare(asset, path, expected_text)
        except IntelligenceDependencyError:  # a lazy transcriber that cannot be built
            return self.skip(asset, "transcriber_unavailable")
        self._store(asset, report)
        return report

    def skip(self, asset: TtsAsset, reason: str) -> PronunciationReport:
        """Record that the check did not run (`reason`): a person must listen, nothing fails."""
        report = PronunciationReport(asset.id, "", None, 0.0, (), (reason,), skipped=True)
        self._store(asset, report)
        return report

    # ------------------------------------------------------------------ comparison
    def _compare(self, asset: TtsAsset, path: Path, expected_text: str) -> PronunciationReport:
        assert self.transcriber is not None
        try:
            transcript = self.transcriber.transcribe(path, self.settings.transcript_language)
        except OSError as exc:
            raise TtsTransientError(
                f"cannot transcribe the voice-over ({type(exc).__name__})"
            ) from exc
        heard_text = " ".join(s.text for s in transcript.segments if s.text.strip())
        heard = tuple(tokens(heard_text))
        heard_folded = tuple(fold_diacritics(word) for word in heard)
        probabilities = [w.probability for w in transcript.words if w.probability is not None]
        confidence = sum(probabilities) / len(probabilities) if probabilities else None

        expected = tuple(fold_diacritics(word) for word in tokens(expected_text))
        coverage = self._coverage(expected, heard_folded)
        terms = tuple(
            self._term(m.canonical, m.spoken, heard, heard_folded)
            for m in self.guard.mentions(expected_text)
        )

        reasons: list[str] = []
        if not heard:
            reasons.append("empty_transcript")
        else:
            if confidence is not None and confidence < self.settings.tts_qc_min_confidence:
                reasons.append("low_confidence")
            if coverage < self.settings.tts_qc_min_coverage:
                reasons.append("low_coverage")
        if any(not term.found for term in terms):
            reasons.append("menu_term_mismatch")
        return PronunciationReport(
            asset.id, heard_text, confidence, coverage, terms, tuple(reasons)
        )

    @staticmethod
    def _coverage(expected: Tokens, heard: Tokens) -> float:
        if not expected:
            return 1.0
        if not heard:
            return 0.0
        matcher = SequenceMatcher(None, expected, heard, autojunk=False)
        matched = sum(block.size for block in matcher.get_matching_blocks())
        return matched / len(expected)

    @staticmethod
    def _term(canonical: str, spoken: Tokens, heard: Tokens, heard_folded: Tokens) -> TermCheck:
        expected = " ".join(spoken)
        if _find(heard, spoken) is not None:
            return TermCheck(canonical, expected, True, expected)
        folded = tuple(fold_diacritics(word) for word in spoken)
        index = _find(heard_folded, folded)
        close = " ".join(heard[index : index + len(spoken)]) if index is not None else None
        return TermCheck(canonical, expected, False, close)

    # ------------------------------------------------------------------ persistence
    def _store(self, asset: TtsAsset, report: PronunciationReport) -> None:
        with self.factory() as session:
            repository = TtsAssetRepository(session)
            row = repository.require(asset.id)
            meta = dict(row.provider_meta)
            meta["pronunciation_qc"] = report.to_json()
            row.provider_meta = meta
            row.qc_status = QcStatus.PENDING if report.human_review else QcStatus.PASSED
            session.commit()
