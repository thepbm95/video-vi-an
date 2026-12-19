"""The compact planner answer is a switch (settings.planning_compact_answer, off by default):
off, the model sees today's schema and prompt unchanged; on, it sees the compact ones."""

import dataclasses
from pathlib import Path

import pytest
from tests.helpers.scenes import make_settings
from tests.unit.planning.test_prompt_budget import fixed_request

from vian_studio.config import Settings
from vian_studio.planning import prompts
from vian_studio.planning.formats import FORMATS
from vian_studio.planning.prompts import (
    EDITORIAL_RULES,
    QC_PROMPT_VERSION,
    TIMELINE_PROMPT_VERSION,
    EditorialQcRequest,
    format_rules_text,
    render_qc_prompt,
    render_repair_prompt,
    render_timeline_prompt,
)

FORBIDDEN = ("timeline_in_ms", "crop_mode", "target_duration_ms", "schema_version")


def test_the_switch_is_off_by_default_and_follows_the_environment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert make_settings(tmp_path).planning_compact_answer is False
    monkeypatch.setenv("VIAN_PLANNING_COMPACT_ANSWER", "true")
    assert Settings(_env_file=None).planning_compact_answer is True


# ---- switch off: nothing the model reads changes --------------------------------------------


def test_off_the_prompt_is_the_normal_one_with_the_old_bookkeeping_lines() -> None:
    request = fixed_request()
    normal = render_timeline_prompt(request)
    assert render_timeline_prompt(request, compact=False) == normal
    assert normal.startswith(
        "Nhiệm vụ: viết kịch bản và timeline JSON cho concept đã chọn, chỉ từ shortlist đã khóa. "
        "Trả về beats (vai trò, thời gian, mô tả, scene_ids) và timeline đúng hợp đồng schema "
        f"1.0 với concept_id '{request.concept_id}' và pillar 'food_craving'."
    )
    assert EDITORIAL_RULES in normal
    assert "tổng thời lượng clip lệch target_duration_ms tối đa 1500 ms." in normal
    assert "(timeline_in_ms của clip sau = điểm kết thúc clip trước)" in normal
    assert prompts.COMPACT_EDITORIAL_RULES not in normal


def test_off_the_format_rules_and_the_qc_prompt_are_unchanged() -> None:
    for fmt in FORMATS.values():
        text = format_rules_text(fmt)
        assert text == format_rules_text(fmt, drafting=False)
        if not fmt.legacy:
            assert f"- target_duration_ms trong khoảng {fmt.duration_ms[0]}–" in text
        if fmt.role_clips:
            assert "- Số clip (scene_ids) theo beat: " in text
    qc = render_qc_prompt(
        EditorialQcRequest(timeline={}, beats=(), pillar="food_craving", video_format="kitchen")
    )
    assert format_rules_text(FORMATS["kitchen"]) in qc
    assert "Tổng thời lượng các clip" not in qc
    assert QC_PROMPT_VERSION == "editorial-qc-v2"  # unchanged: QC never sees the switch


def test_off_the_version_is_the_plain_one() -> None:
    assert TIMELINE_PROMPT_VERSION == "timeline-v20"
    assert "+" not in TIMELINE_PROMPT_VERSION


def test_off_the_repair_advice_is_the_old_one() -> None:
    old = render_repair_prompt("o", "a", ["e"], min_dishes=3)
    assert "hoặc đổi beat sang một cảnh có verified_dishes." in old
    assert old == render_repair_prompt("o", "a", ["e"], min_dishes=3, compact=False)
    assert "đổi tên món sang một tên có trong verified_dishes" in old


# ---- switch on ------------------------------------------------------------------------------


def test_on_the_prompt_asks_for_clips_and_never_names_the_derived_fields() -> None:
    compact = render_timeline_prompt(fixed_request(), compact=True)
    assert "Trả về beats (role, clips, description) và timeline đúng schema" in compact
    assert "hệ thống tự điền concept_id, pillar và mọi thời gian" in compact
    assert "tổng (source_out_ms − source_in_ms) của các clip" in compact
    assert "chữ và voice-over tính giờ từ tổng thời lượng các clip đứng trước" in compact
    for word in FORBIDDEN:
        assert word not in compact, word
    assert "scene_ids" not in compact.split("\n\n")[0]
    # the reader still finds the concept id in its data block
    assert fixed_request().concept_id in compact


@pytest.mark.parametrize("key", list(FORMATS))
def test_on_the_prompt_is_never_longer_and_has_no_derived_field_in_any_format(key: str) -> None:
    request = dataclasses.replace(fixed_request(), video_format=key)
    compact = render_timeline_prompt(request, compact=True)
    assert len(compact) <= len(render_timeline_prompt(request))
    for word in FORBIDDEN:
        assert word not in compact, (key, word)


def test_on_the_format_rules_speak_of_the_clips() -> None:
    for key in ("top3", "kitchen", "fast_montage"):
        text = format_rules_text(FORMATS[key], drafting=True)
        assert "- Tổng thời lượng các clip trong khoảng " in text
        assert "target_duration_ms" not in text
        assert "scene_ids" not in text
    kitchen = format_rules_text(FORMATS["kitchen"], drafting=True)
    assert "- Số clip (clips) theo beat: " in kitchen
    assert "food 1–4 clip" in kitchen


def test_on_the_repair_advice_speaks_of_the_clips_of_the_beat() -> None:
    new = render_repair_prompt("o", "a", ["e"], min_dishes=3, compact=True)
    assert "hoặc thay clip của beat đó bằng một cảnh có verified_dishes." in new
    assert "đổi beat sang" not in new
    assert "đổi tên món sang một tên có trong verified_dishes" in new
    plain = render_repair_prompt("o", "a", ["e"], compact=True)
    assert plain == render_repair_prompt("o", "a", ["e"])  # no dish rule: nothing to reword
