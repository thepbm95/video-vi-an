import uuid
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from tests.helpers.scenes import make_factory, make_settings

from vian_studio.domain.errors import IntelligenceDependencyError
from vian_studio.intelligence.protocols import Transcript, TranscriptSegment
from vian_studio.jobs.schemas import JobContext
from vian_studio.rendering import jobs


class _Spy:
    """Counts build_transcriber calls; the built transcriber answers with a fixed sentence."""

    def __init__(self) -> None:
        self.builds = 0

    def __call__(self, _settings: object) -> object:
        self.builds += 1
        return SimpleNamespace(
            model_id="fake",
            transcribe=lambda audio, language="vi": Transcript(
                language=language,
                model="fake",
                segments=(TranscriptSegment(0, 1000, "xin chào", ()),),
            ),
        )


@pytest.fixture(autouse=True)
def _no_remembered_failures(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(jobs, "_BUILD_FAILURES", {})


@pytest.fixture
def spy(monkeypatch: pytest.MonkeyPatch) -> _Spy:
    spy = _Spy()
    monkeypatch.setattr(jobs, "build_transcriber", spy)
    return spy


def _ctx(tmp_path: Path, **overrides: Any) -> JobContext:
    settings = make_settings(tmp_path, **overrides)
    return JobContext(
        job_id=uuid.uuid4(), attempt=1, settings=settings, session_factory=make_factory(settings)
    )


def test_building_render_services_does_not_build_the_transcriber(
    tmp_path: Path, spy: _Spy, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(jobs, "resolve_tools", lambda _settings: SimpleNamespace())
    monkeypatch.setattr(
        jobs, "build_tts_service", lambda _s, _f: SimpleNamespace(guard=SimpleNamespace())
    )
    services = jobs.build_render_services(_ctx(tmp_path))
    assert spy.builds == 0
    assert services.render.pronunciation is not None
    assert services.render.pronunciation.transcriber is not None


def test_the_lazy_transcriber_builds_once_on_first_use(tmp_path: Path, spy: _Spy) -> None:
    lazy = jobs._optional_transcriber(make_settings(tmp_path))
    assert lazy is not None and spy.builds == 0
    for _ in range(2):
        assert lazy.transcribe(tmp_path / "a.wav", "vi").segments[0].text == "xin chào"
    assert spy.builds == 1


def test_a_missing_ml_extra_surfaces_only_when_transcribing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def missing(_settings: object) -> object:
        raise IntelligenceDependencyError("faster-whisper is not installed")

    monkeypatch.setattr(jobs, "build_transcriber", missing)
    lazy = jobs._optional_transcriber(make_settings(tmp_path))
    assert lazy is not None
    with pytest.raises(IntelligenceDependencyError):
        lazy.transcribe(tmp_path / "a.wav", "vi")


def test_a_failed_build_is_remembered_and_not_retried(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    builds: list[int] = []

    def missing(_settings: object) -> object:
        builds.append(1)
        raise IntelligenceDependencyError("faster-whisper is not installed")

    monkeypatch.setattr(jobs, "build_transcriber", missing)
    settings = make_settings(tmp_path)
    first = jobs.LazyTranscriber(settings)
    assert first.available
    for _ in range(2):
        with pytest.raises(IntelligenceDependencyError):
            first.transcribe(tmp_path / "a.wav", "vi")
    assert builds == [1] and not first.available
    assert not jobs.LazyTranscriber(settings).available  # a later job knows too
    with pytest.raises(IntelligenceDependencyError):
        jobs.LazyTranscriber(settings).transcribe(tmp_path / "a.wav", "vi")
    assert builds == [1]


def test_an_unexpected_build_error_is_wrapped_and_remembered(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(_settings: object) -> object:
        raise RuntimeError("CUDA out of memory")

    monkeypatch.setattr(jobs, "build_transcriber", broken)
    lazy = jobs.LazyTranscriber(make_settings(tmp_path))
    with pytest.raises(IntelligenceDependencyError, match="RuntimeError"):
        lazy.transcribe(tmp_path / "a.wav", "vi")
    assert not lazy.available


def test_a_remembered_failure_is_raised_as_a_fresh_exception_each_time(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def missing(_settings: object) -> object:
        raise IntelligenceDependencyError("faster-whisper is not installed")

    monkeypatch.setattr(jobs, "build_transcriber", missing)
    lazy = jobs.LazyTranscriber(make_settings(tmp_path))
    raised: list[IntelligenceDependencyError] = []
    for _ in range(3):
        with pytest.raises(IntelligenceDependencyError) as excinfo:
            lazy.transcribe(tmp_path / "a.wav", "vi")
        raised.append(excinfo.value)
    assert len({id(exc) for exc in raised}) == 3  # one shared instance would grow its traceback
    assert all(str(exc) == "faster-whisper is not installed" for exc in raised)

    def depth(exc: BaseException) -> int:
        tb, count = exc.__traceback__, 0
        while tb is not None:
            tb, count = tb.tb_next, count + 1
        return count

    assert depth(raised[2]) == depth(raised[1])
