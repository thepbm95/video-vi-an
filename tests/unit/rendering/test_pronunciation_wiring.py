from pathlib import Path

from tests.helpers.scenes import make_settings

from vian_studio.rendering import jobs


def test_a_switched_off_transcriber_is_none(tmp_path: Path) -> None:
    assert jobs._optional_transcriber(make_settings(tmp_path, transcriber_provider="none")) is None
