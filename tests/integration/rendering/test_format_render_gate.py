"""The render gate re-validates a stored draft under the format it was planned with."""

from pathlib import Path
from typing import Any

import pytest
from tests.helpers.brand import seed_snapshot
from tests.helpers.render_seed import Library, seed_library, seed_timeline
from tests.helpers.scenes import make_factory, make_settings
from tests.helpers.timelines import NEUTRAL_MENU_TERMS, make_draft

from vian_studio.brand.evidence import EvidenceResolver
from vian_studio.media.ffmpeg import FfmpegTools
from vian_studio.rendering.service import RenderService, TimelineInvalidError
from vian_studio.rendering.validator import TimelineValidator

NEUTRAL_DISH = next(iter(NEUTRAL_MENU_TERMS.values()))
# Half-second hook and end shots: fine for a montage, "short" for the old guideline (600 ms).
FAST = (("hook", 500), *((("food", 1000),) * 15), ("cta", 500))


def service(tmp_path: Path, scenes: int) -> tuple[RenderService, Any, Library]:
    settings = make_settings(tmp_path)
    factory = make_factory(settings)
    seed_snapshot(factory, [(NEUTRAL_DISH, [])])
    library = seed_library(settings, factory, scenes=scenes)
    validator = TimelineValidator(settings, factory, EvidenceResolver(settings, factory))
    tools = FfmpegTools("ffmpeg", "ffprobe")  # never run: only the music library needs it
    return RenderService(settings, factory, validator, tools), factory, library


def test_a_stored_format_is_used_when_the_draft_is_rendered(tmp_path: Path) -> None:
    render, factory, library = service(tmp_path, 8)
    draft = make_draft(library.bounds, video_format="slow_closeup")
    with_format = seed_timeline(factory, draft, report={"format": "slow_closeup"})
    assert render.timeline_draft(with_format).timeline.duration_ms == 17_000
    # Without the stored format the same beats are read with the old food formula: refused.
    without = seed_timeline(factory, draft)
    with pytest.raises(TimelineInvalidError):
        render.timeline_draft(without)


def test_the_render_validator_reads_the_stored_format_for_its_guidelines(tmp_path: Path) -> None:
    render, factory, library = service(tmp_path, 17)
    draft = make_draft(library.bounds, video_format="fast_montage", plan=FAST)

    def shot_warnings(timeline_id: object) -> list[str]:
        report = render.validator.validate(draft, timeline_id=timeline_id)  # type: ignore[arg-type]
        return [i.message for i in report.warnings if i.code == "guideline" and "shot" in i.message]

    assert shot_warnings(seed_timeline(factory, draft, report={"format": "fast_montage"})) == []
    assert shot_warnings(seed_timeline(factory, draft))  # read as the old formula: 500 ms is short
