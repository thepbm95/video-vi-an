from pathlib import Path

import pytest
from tests.helpers.render_env import make_media_sources


@pytest.fixture(scope="session")
def media_sources(tmp_path_factory: pytest.TempPathFactory) -> list[Path]:
    return make_media_sources(tmp_path_factory.mktemp("sources"))
