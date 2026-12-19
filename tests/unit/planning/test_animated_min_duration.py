"""Minimum duration for origin='animated' clips (K4c-1): card text reading floor is never
clamped below max(2000 ms, 300 ms * words) by fast_montage or any other format."""

from __future__ import annotations

import hashlib
import uuid
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError
from tests.fakes.claude import FakeClaudeClient, block
from tests.fakes.intelligence import FakeEmbedder
from tests.helpers.planning import build_draft, concept, make_bounds
from tests.helpers.scenes import add_scene, add_source, make_factory, make_settings
from tests.helpers.timelines import NEUTRAL_MENU_TERMS, verified_checker
from tests.integration.planning.test_planning_flow import World, timeline_for
from tests.unit.planning.test_prompt_budget import fixed_request
from tests.unit.planning.test_storyboard_timeline import DEFAULT_PROMPT_SHA

from vian_studio.domain.enums import (
    ConceptStatus,
    ContentPillar,
    SourceOrigin,
    TimelineValidationStatus,
)
from vian_studio.models import Concept, Scene, SourceVideo, Timeline
from vian_studio.planning.animated_attach import attach_board_shots, pin_idea_scenes
from vian_studio.planning.display_text import is_display_safe
from vian_studio.planning.formats import FORMATS
from vian_studio.planning.prompts import (
    ShortlistScene,
    StoryboardRequest,
    render_storyboard_prompt,
    render_timeline_prompt,
)
from vian_studio.planning.schemas import (
    ConceptDraft,
    PlanningContext,
    SceneBounds,
    StoryboardDraft,
    TimelineDraft,
    animated_min_duration_ms,
    animated_scene_min_ms,
    timeline_warnings,
    validate_output,
)
from vian_studio.planning.storyboard_follow import plan_deviations
from vian_studio.planning.timeline_edit import default_insert_ms, plain_problems


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def _fast_scenes(
    *, anim_id: str = "scene-1", anim_min: int = 2500, anim_real: int = 3000
) -> dict[str, SceneBounds]:
    scenes = dict(make_bounds(16, length_ms=6000))
    scenes[anim_id] = SceneBounds(0, anim_real, "video-anim", animated_min_ms=anim_min)
    return scenes


def _fast_ctx(scenes: dict[str, SceneBounds]) -> PlanningContext:
    return PlanningContext(
        pillar="food_craving",
        concept_id="concept-1",
        scenes=scenes,
        evidence_refs=frozenset(f"scene_text:{sid}" for sid in scenes),
        dish_checker=verified_checker,
        menu_terms=NEUTRAL_MENU_TERMS,
        video_format="fast_montage",
    )


def _fast_plan(
    *, anim_index: int = 10, anim_ms: int = 2500, other_ms: int = 1000
) -> tuple[tuple[str, int], ...]:
    lengths = [other_ms] * 16
    lengths[anim_index] = anim_ms
    roles = ["hook", *(["food"] * 14), "cta"]
    return tuple(zip(roles, lengths, strict=True))


# ---- card word floor ---------------------------------------------------------------------------


def test_animated_min_duration_uses_card_words_and_never_exceeds_real_length() -> None:
    # Unknown words -> 2000 ms floor, capped at real clip duration.
    assert animated_min_duration_ms(3000) == 2000
    assert animated_min_duration_ms(1500) == 1500

    # Place card with 16 words in extracted_meta["animated_lines"] -> 4800 ms.
    lines = ["Nhà hàng Vị An", "Cơ sở 1", "12 Ngõ Huyện, Hà Nội", "Hotline: 0901 234 567"]
    assert animated_min_duration_ms(6000, extracted_meta={"animated_lines": lines}) == 4800
    assert animated_min_duration_ms(4000, extracted_meta={"animated_lines": lines}) == 4000

    # Fallback to OCR text when animated_lines is absent.
    assert animated_min_duration_ms(5000, ocr_text="Một hai ba bốn năm sáu bảy tám") == 2400

    # Explicit empty animated_lines (logo3d / dish_carousel) stays at 2000 ms even with stray OCR.
    assert (
        animated_min_duration_ms(
            5000, extracted_meta={"animated_lines": []}, ocr_text="rất nhiều chữ thừa"
        )
        == 2000
    )

    # Normal footage returns None.
    assert animated_scene_min_ms(None, 0, 3000) is None
    assert animated_scene_min_ms(SourceOrigin.ANIMATED.value, 0, 3000) == 2000


# ---- validation and warnings -------------------------------------------------------------------


def test_fast_montage_allows_animated_clip_at_reading_floor_and_warns_cleanly() -> None:
    scenes = _fast_scenes(anim_id="scene-11", anim_min=2400, anim_real=3000)
    data = build_draft(
        "food_craving", scenes, video_format="fast_montage", plan=_fast_plan(anim_ms=2500)
    )
    draft = validate_output(TimelineDraft, data, _fast_ctx(scenes))
    assert draft.timeline.tracks.video[10].duration_ms == 2500
    warnings = timeline_warnings(draft.timeline, _fast_ctx(scenes))
    assert any("AI lưu ý: thẻ cần ít nhất 2,4 s để đọc kịp" in w for w in warnings)
    assert all(is_display_safe(w) for w in warnings)


def test_fast_montage_allows_total_duration_exceeding_max_when_animated_cards_require_it() -> None:
    # 16 * 1000 ms + 4800 ms = 20,800 ms > 20,000 ms fast_montage max.
    extra_scenes = dict(make_bounds(17, length_ms=6000))
    extra_scenes["scene-11"] = SceneBounds(0, 6000, "video-anim", animated_min_ms=4800)
    plan = (
        ("hook", 1000),
        *((("food", 1000),) * 9),
        ("food", 4800),
        *((("food", 1000),) * 5),
        ("cta", 1000),
    )
    data = build_draft("food_craving", extra_scenes, video_format="fast_montage", plan=plan)
    draft = validate_output(TimelineDraft, data, _fast_ctx(extra_scenes))
    assert draft.timeline.duration_ms == 20_800
    warnings = timeline_warnings(draft.timeline, _fast_ctx(extra_scenes))
    assert any("vượt khung 20 s" in w for w in warnings)
    assert all(is_display_safe(w) for w in warnings)


def test_animated_clip_shorter_than_minimum_is_rejected_in_fast_montage_and_legacy() -> None:
    scenes = _fast_scenes(anim_id="scene-11", anim_min=2000, anim_real=3000)
    short = build_draft(
        "food_craving", scenes, video_format="fast_montage", plan=_fast_plan(anim_ms=1000)
    )
    with pytest.raises(ValidationError, match="animated clip of scene 'scene-11'"):
        validate_output(TimelineDraft, short, _fast_ctx(scenes))

    # Legacy format (story) also enforces the animated floor.
    story_scenes = dict(make_bounds(7, length_ms=6000))
    story_scenes["scene-2"] = SceneBounds(0, 3000, "video-anim", animated_min_ms=2000)
    story_plan = (
        ("hook", 2000),
        ("preparation", 1000),
        ("food", 4000),
        ("food", 4000),
        ("food", 4000),
        ("experience", 4000),
        ("interaction", 3000),
    )
    story_data = build_draft("food_craving", story_scenes, video_format="story", plan=story_plan)
    with pytest.raises(ValidationError, match="animated clip of scene 'scene-2'"):
        validate_output(
            TimelineDraft,
            story_data,
            PlanningContext(
                pillar="food_craving",
                scenes=story_scenes,
                evidence_refs=frozenset(f"scene_text:{sid}" for sid in story_scenes),
                dish_checker=verified_checker,
                menu_terms=NEUTRAL_MENU_TERMS,
                video_format="story",
            ),
        )


# ---- storyboard follow & attach ----------------------------------------------------------------


def test_storyboard_follow_does_not_flag_animated_minimum_as_duration_changed() -> None:
    scenes = _fast_scenes(anim_id="scene-11", anim_min=2000, anim_real=3000)
    data = build_draft(
        "food_craving", scenes, video_format="fast_montage", plan=_fast_plan(anim_ms=2500)
    )
    timeline = validate_output(TimelineDraft, data, _fast_ctx(scenes)).timeline
    board = StoryboardDraft.model_validate(
        {
            "summary": "Nhanh dồn dập",
            "shots": [
                {
                    "role": "food" if 0 < i < 11 else ("hook" if i == 0 else "cta"),
                    "scene_id": f"scene-{i + 1}",
                    "content": f"Cảnh {i + 1}",
                    "duration_ms": 2500 if i == 10 else 1300,
                    "source": "library",
                }
                for i in range(12)
            ],
        }
    )
    # Kept at 2500 ms -> no duration_changed.
    assert [d for d in plan_deviations(board, timeline) if d.startswith("duration_changed")] == []

    # Even if board shot was drafted at 1000 ms, raising to anim_min=2500 ms is not a deviation.
    short_board_data = board.model_dump(mode="json")
    short_board_data["shots"][10]["duration_ms"] = 1000
    short_board = StoryboardDraft.model_validate(short_board_data)
    assert [
        d
        for d in plan_deviations(short_board, timeline, animated_mins={"scene-11": 2500})
        if d.startswith("duration_changed")
    ] == []


def test_attach_and_pin_respect_animated_minimum_duration() -> None:
    card = uuid.uuid4()
    board = {
        "summary": "x",
        "shots": [
            {
                "role": "hook",
                "source": "library",
                "scene_id": "a",
                "content": "c",
                "duration_ms": 1000,
            },
            {"role": "cta", "source": "pending", "content": "Địa chỉ", "duration_ms": 1000},
        ],
    }
    attached = attach_board_shots(board, {1: card}, min_durations={card: 4800})
    assert attached is not None and attached["shots"][1]["duration_ms"] == 4800

    pinned = pin_idea_scenes(board, {1: card}, {1: "Địa chỉ"}, total=2, min_durations={card: 4800})
    assert pinned is not None
    card_shot = next(s for s in pinned["shots"] if s.get("scene_id") == str(card))
    assert card_shot["duration_ms"] == 4800


# ---- prompts -----------------------------------------------------------------------------------


def test_prompts_stay_byte_identical_without_animated_and_add_rule_with_animated() -> None:
    plain_req = fixed_request()
    before_sha = _sha(render_timeline_prompt(plain_req))
    # fixed_request() has no animated scenes, so SHA matches DEFAULT_PROMPT_SHA.
    assert before_sha == DEFAULT_PROMPT_SHA

    anim_scene = ShortlistScene("anim-1", "v-anim", 0, 3000, 0.9, animated_min_ms=2400)
    anim_req = ShortlistScene
    with_anim = TimelineDraft  # type: ignore[unused-ignore]
    del anim_req, with_anim
    tl_req = fixed_request()
    tl_req = type(tl_req)(
        **{
            **tl_req.__dict__,
            "shortlist": (*tl_req.shortlist, anim_scene),
            "video_format": "fast_montage",
        }
    )
    tl_prompt = render_timeline_prompt(tl_req)
    assert '"animated_min_ms": 2400' in tl_prompt
    assert "cảnh hoạt hoạ" in tl_prompt.casefold() and "animated_min_ms" in tl_prompt

    sb_plain = StoryboardRequest(
        concept_id="c1",
        concept=ConceptDraft.model_validate({**concept("food_craving"), "format": "fast_montage"}),
        shortlist=(ShortlistScene("s1", "v1", 0, 5000, 0.5),),
        video_format="fast_montage",
    )
    sb_anim = StoryboardRequest(
        **{**sb_plain.__dict__, "shortlist": (*sb_plain.shortlist, anim_scene)}
    )
    assert "cảnh hoạt hoạ" not in render_storyboard_prompt(sb_plain).casefold()
    assert "animated_min_ms" in render_storyboard_prompt(sb_anim)


# ---- timeline_edit -----------------------------------------------------------------------------


def test_default_insert_ms_and_plain_problems_respect_animated_floor() -> None:
    fmt = FORMATS["fast_montage"]
    assert default_insert_ms(fmt, 3000) == 1000
    assert default_insert_ms(fmt, 3000, min_ms=2400) == 2400
    assert default_insert_ms(fmt, 1800, min_ms=1800) == 1800

    translated = plain_problems(
        ["animated clip of scene 's1' lasts 1000 ms (needs at least 2400 ms to read)"]
    )
    assert translated == ["Thẻ hoạt hoạ cần ít nhất 2,4 giây để người xem đọc kịp chữ."]
    assert is_display_safe(translated[0])


# ---- service integration -----------------------------------------------------------------------


def test_service_keeps_animated_card_duration_in_fast_montage_without_duration_changed(
    tmp_path: Path,
) -> None:
    settings = make_settings(tmp_path, planning_seed=7, claude_max_images=12)
    world = World(settings, make_factory(settings), FakeEmbedder())
    world.scenes(16)
    anim_src = add_source(settings, world.factory)
    with world.factory() as session:
        src = session.get(SourceVideo, anim_src)
        assert src is not None
        src.duration_ms = 3000
        src.origin = SourceOrigin.ANIMATED.value
        src.extracted_meta = {
            "animated_lines": ["Nhà hàng Vị An", "Cơ sở 1", "12 Ngõ Huyện, Hà Nội"]
        }  # 12 words -> 3600 ms, capped at 3000 ms real duration
        session.commit()
    anim_scene = str(add_scene(settings, world.factory, anim_src, start_ms=0, end_ms=3000))

    # Seed an idea with fast_montage and an approved storyboard containing the 3000 ms card.
    concept_id = uuid.uuid4()
    with world.factory() as session:
        scene_ids = [
            str(s.id)
            for s in session.query(Scene).filter(Scene.id != uuid.UUID(anim_scene)).limit(15)
        ]
        board_shots = [
            {
                "role": "hook" if i == 0 else ("cta" if i == 11 else "food"),
                "scene_id": anim_scene if i == 10 else scene_ids[i],
                "content": f"Cảnh {i + 1}",
                "duration_ms": 3000 if i == 10 else 1200,
                "source": "library",
            }
            for i in range(12)
        ]
        draft_data = {**concept("food_craving"), "format": "fast_montage"}
        session.add(
            Concept(
                id=concept_id,
                pillar=ContentPillar.FOOD_CRAVING,
                prompt_version="concept-v8",
                status=ConceptStatus.SHORTLISTED,
                summary=draft_data["summary"],
                data={
                    **draft_data,
                    "storyboard": {"summary": "Nhanh dồn dập", "shots": board_shots},
                    "storyboard_approved": {"by": "Nguoi dung A", "at": "2026-12-11"},
                },
            )
        )
        session.commit()

    seen: list[Any] = []

    def follow(request: Any) -> dict[str, Any]:
        seen.append(request)
        shortlist_items = block(request, "shortlist")
        by_id = {item["scene_id"]: item for item in shortlist_items}
        shortlist_ids = [item["scene_id"] for item in shortlist_items]
        if "name=storyboard" in request.prompt:
            ordered = [s["scene_id"] for s in block(request, "storyboard")]
            extras = [sid for sid in shortlist_ids if sid not in ordered][:4]
            all_ids = [*ordered[:11], *extras, ordered[11]]
        else:
            prev = block(request, "revision_request")["previous"]["clips"]
            all_ids = [c["scene_id"] for c in prev]
        ans = timeline_for(request, scene_ids=all_ids)
        clips = ans["timeline"]["tracks"]["video"]
        at = 0
        for clip in clips:
            sid = clip["scene_id"]
            start = int(by_id[sid]["start_ms"])
            dur = 3000 if sid == anim_scene else 900
            clip["source_in_ms"] = start
            clip["source_out_ms"] = start + dur
            clip["timeline_in_ms"] = at
            at += dur
        ans["timeline"]["target_duration_ms"] = at
        ans["beats"] = [
            {
                "role": "hook",
                "start_ms": 0,
                "end_ms": 900,
                "description": "Mở",
                "scene_ids": [all_ids[0]],
            },
            {
                "role": "food",
                "start_ms": 900,
                "end_ms": at - 900,
                "description": "Món",
                "scene_ids": all_ids[1:-1],
            },
            {
                "role": "cta",
                "start_ms": at - 900,
                "end_ms": at,
                "description": "Kết",
                "scene_ids": [all_ids[-1]],
            },
        ]
        # Keep only valid fast_montage text overlays and non-dish claims.
        ans["timeline"]["claims"] = []
        ans["timeline"]["hook"] = "Mâm cơm ngon"
        ans["timeline"]["caption"] = "Mâm cơm gia đình"
        ans["timeline"]["tracks"]["text"] = [
            {
                "text": "Mâm cơm ngon",
                "start_ms": 0,
                "end_ms": 900,
                "style": "hook_primary",
                "position": "top",
            }
        ]
        ans["timeline"]["tracks"]["audio"]["voiceover"] = {
            "enabled": False,
            "script": None,
            "voice_profile_id": None,
            "start_ms": None,
            "max_duration_ms": 1000,
        }
        return ans

    timeline = world.service(FakeClaudeClient(follow, follow)).script_existing_concept(concept_id)
    assert timeline.validation_status is TimelineValidationStatus.VALID
    with world.factory() as session:
        row = session.get(Timeline, timeline.id)
        assert row is not None
        report = row.validation_report or {}
    assert [d for d in report["plan_deviations"] if d.startswith("duration_changed")] == []
    assert any("AI lưu ý: thẻ cần ít nhất 3 s để đọc kịp" in w for w in report["warnings"])
    shortlist = block(seen[0], "shortlist")
    anim_entry = next(item for item in shortlist if item["scene_id"] == anim_scene)
    assert anim_entry["animated_min_ms"] == 3000

    # Revise keeps the same animated reading floor (cannot shrink to 1000 ms).
    revised = world.service(FakeClaudeClient(follow)).revise_script(
        timeline.id, notes="Đổi cảnh đầu"
    )
    assert revised.validation_status is TimelineValidationStatus.VALID
    revised_anim = next(c for c in revised.data["tracks"]["video"] if c["scene_id"] == anim_scene)
    assert revised_anim["source_out_ms"] - revised_anim["source_in_ms"] == 3000
