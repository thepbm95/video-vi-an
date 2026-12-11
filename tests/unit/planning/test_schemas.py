import copy
from typing import Any

import pytest
from pydantic import ValidationError
from tests.helpers.planning import build_draft, concept, concept_batch, make_bounds
from tests.helpers.timelines import NEUTRAL_MENU_TERMS

from vian_studio.planning.schemas import (
    ConceptBatch,
    EditorialQcResult,
    PlanningContext,
    TimelineDraft,
    salvage_concepts,
    validate_output,
    voiceover_lines,
)

SCENES = make_bounds(8, length_ms=30000)


def ctx(pillar: str = "food_craving", **overrides: Any) -> PlanningContext:
    values: dict[str, Any] = {
        "pillar": pillar,
        "concept_id": "concept-1",
        "scenes": SCENES,
        "evidence_refs": frozenset({"scene_text:scene-2", "menu_item:menu-1"}),
        "menu_terms": NEUTRAL_MENU_TERMS,
    }
    values.update(overrides)
    return PlanningContext(**values)


def check(data: dict[str, Any], context: PlanningContext | None = None) -> TimelineDraft:
    return validate_output(TimelineDraft, data, context or ctx(data["timeline"]["pillar"]))


def errors_of(excinfo: pytest.ExceptionInfo[ValidationError]) -> str:
    return " | ".join(str(error["msg"]) for error in excinfo.value.errors())


# ---- valid drafts ---------------------------------------------------------------------------


@pytest.mark.parametrize("pillar", ["food_craving", "brand_story"])
def test_valid_pillar_drafts_pass(pillar: str) -> None:
    draft = check(build_draft(pillar, SCENES))
    assert draft.timeline.pillar == pillar
    assert draft.timeline.schema_version == "1.0"
    assert sum(c.source_out_ms - c.source_in_ms for c in draft.timeline.tracks.video) == 28000


def test_timeline_dump_matches_section_10_contract() -> None:
    draft = check(build_draft("food_craving", SCENES))
    dumped = draft.timeline.model_dump(mode="json")
    assert set(dumped) == {
        "schema_version",
        "concept_id",
        "title",
        "pillar",
        "target_duration_ms",
        "hook",
        "tracks",
        "caption",
        "hashtags",
        "claims",
        "editor_notes",
    }
    assert set(dumped["tracks"]) == {"video", "text", "audio"}
    assert set(dumped["tracks"]["video"][0]) == {
        "scene_id",
        "source_in_ms",
        "source_out_ms",
        "timeline_in_ms",
        "crop_mode",
        "transition_out",
    }
    assert set(dumped["tracks"]["audio"]) == {
        "music_asset_id",
        "keep_source_audio",
        "ducking",
        "voiceover",
    }
    assert set(dumped["tracks"]["audio"]["voiceover"]) == {
        "enabled",
        "script",
        "voice_profile_id",
        "start_ms",
        "max_duration_ms",
    }


def test_unknown_fields_are_forbidden() -> None:
    data = build_draft("food_craving", SCENES)
    data["timeline"]["tracks"]["video"][0]["speed"] = 2.0
    with pytest.raises(ValidationError, match="Extra inputs are not permitted"):
        check(data)


def test_timeline_validation_requires_the_locked_shortlist() -> None:
    with pytest.raises(ValidationError, match="planning context"):
        TimelineDraft.model_validate(build_draft("food_craving", SCENES))


# ---- scenes and timecodes -------------------------------------------------------------------


def test_rejects_unknown_scene_id() -> None:
    data = build_draft("food_craving", SCENES)
    data["timeline"]["tracks"]["video"][3]["scene_id"] = "scene-invented"
    data["beats"][2]["scene_ids"][1] = "scene-invented"
    with pytest.raises(ValidationError) as excinfo:
        check(data)
    assert "unknown scene_id 'scene-invented'" in errors_of(excinfo)


def test_rejects_source_out_past_scene_end() -> None:
    data = build_draft("food_craving", SCENES)
    clip = data["timeline"]["tracks"]["video"][0]
    clip["source_out_ms"] = SCENES["scene-1"].end_ms + 1
    with pytest.raises(ValidationError, match="outside scene"):
        check(data)


def test_rejects_source_in_before_scene_start() -> None:
    data = build_draft("food_craving", SCENES)
    data["timeline"]["tracks"]["video"][0]["source_in_ms"] = SCENES["scene-1"].start_ms - 500
    with pytest.raises(ValidationError, match="outside scene"):
        check(data)


def test_rejects_inverted_clip() -> None:
    data = build_draft("food_craving", SCENES)
    clip = data["timeline"]["tracks"]["video"][0]
    clip["source_out_ms"] = clip["source_in_ms"]
    with pytest.raises(ValidationError, match="source_out_ms must be greater"):
        check(data)


def test_rejects_gaps_or_overlaps_between_clips() -> None:
    data = build_draft("food_craving", SCENES)
    data["timeline"]["tracks"]["video"][2]["timeline_in_ms"] += 300
    with pytest.raises(ValidationError, match="contiguous"):
        check(data)


def test_rejects_duration_far_from_target() -> None:
    data = build_draft("food_craving", SCENES, target_duration_ms=34000)
    with pytest.raises(ValidationError, match="target_duration_ms"):
        check(data)


def test_rejects_text_overlay_past_the_end() -> None:
    data = build_draft("food_craving", SCENES)
    data["timeline"]["tracks"]["text"][1]["end_ms"] = 40000
    with pytest.raises(ValidationError, match="text overlay"):
        check(data)


def test_rejects_target_duration_outside_the_allowed_range() -> None:
    for target in (14_000, 61_000):
        data = build_draft("food_craving", SCENES)
        data["timeline"]["target_duration_ms"] = target
        with pytest.raises(ValidationError, match="target_duration_ms"):
            check(data)


def test_rejects_a_timeline_without_a_hook_overlay_at_zero() -> None:
    data = build_draft("food_craving", SCENES)
    for overlay in data["timeline"]["tracks"]["text"]:
        if overlay["style"] == "hook_primary":
            overlay["start_ms"] = 500
    with pytest.raises(ValidationError, match="hook_primary text overlay starting at 0 ms"):
        check(data)


def test_rejects_a_text_overlay_that_ends_before_it_starts() -> None:
    data = build_draft("food_craving", SCENES)
    overlay = data["timeline"]["tracks"]["text"][1]
    overlay["end_ms"] = overlay["start_ms"]
    with pytest.raises(ValidationError, match="end_ms must be greater than start_ms"):
        check(data)


def test_rejects_repeated_scene_in_one_timeline() -> None:
    data = build_draft("food_craving", SCENES)
    data["timeline"]["tracks"]["video"][4]["scene_id"] = "scene-3"
    data["beats"][2]["scene_ids"][2] = "scene-3"
    with pytest.raises(ValidationError, match="more than once"):
        check(data)


# ---- pillars --------------------------------------------------------------------------------


def test_rejects_unsupported_pillar() -> None:
    data = build_draft("food_craving", SCENES)
    data["timeline"]["pillar"] = "trend"
    with pytest.raises(ValidationError):
        check(data, ctx("food_craving"))


def test_rejects_pillar_other_than_requested() -> None:
    with pytest.raises(ValidationError, match="requested pillar"):
        check(build_draft("brand_story", SCENES), ctx("food_craving"))


def test_rejects_concept_id_other_than_requested() -> None:
    with pytest.raises(ValidationError, match="concept_id"):
        check(build_draft("food_craving", SCENES, concept_id="concept-other"))


@pytest.mark.parametrize(
    ("plan", "missing"),
    [
        ((("food", 4000), ("food", 10000), ("experience", 8000), ("interaction", 6000)), "hook"),
        ((("hook", 4000), ("experience", 18000), ("interaction", 6000)), "food or preparation"),
        ((("hook", 4000), ("food", 18000), ("interaction", 6000)), "experience"),
        ((("hook", 4000), ("food", 18000), ("experience", 6000)), "interaction"),
    ],
)
def test_food_craving_needs_hook_food_experience_and_interaction(
    plan: tuple[tuple[str, int], ...], missing: str
) -> None:
    data = build_draft("food_craving", SCENES, plan=plan)
    with pytest.raises(ValidationError) as excinfo:
        check(data)
    assert missing in errors_of(excinfo)


def test_food_craving_preparation_counts_as_the_food_beat() -> None:
    plan = (("hook", 4000), ("preparation", 10000), ("experience", 8000), ("interaction", 6000))
    check(build_draft("food_craving", SCENES, plan=plan))


@pytest.mark.parametrize(
    ("plan", "missing"),
    [
        (
            (("hook", 4000), ("preparation", 10000), ("table", 8000), ("resolution", 6000)),
            "cultural_hook",
        ),
        ((("cultural_hook", 4000), ("resolution", 24000)), "preparation or table"),
        ((("cultural_hook", 4000), ("preparation", 10000), ("table", 14000)), "resolution"),
    ],
)
def test_brand_story_needs_cultural_hook_preparation_table_and_resolution(
    plan: tuple[tuple[str, int], ...], missing: str
) -> None:
    data = build_draft("brand_story", SCENES, plan=plan)
    with pytest.raises(ValidationError) as excinfo:
        check(data, ctx("brand_story"))
    assert missing in errors_of(excinfo)


def test_beats_reference_only_clips_in_the_timeline() -> None:
    data = build_draft("food_craving", SCENES)
    data["beats"][1]["scene_ids"].append("scene-8")
    with pytest.raises(ValidationError, match="beat"):
        check(data)


def test_role_of_other_pillar_is_rejected() -> None:
    plan = (("hook", 4000), ("table", 10000), ("experience", 8000), ("interaction", 6000))
    with pytest.raises(ValidationError, match="not a food_craving beat"):
        check(build_draft("food_craving", SCENES, plan=plan))


# ---- voice-over -----------------------------------------------------------------------------


def voiceover(script: str, *, max_ms: int = 6000, start_ms: int = 0) -> dict[str, Any]:
    return {
        "enabled": True,
        "script": script,
        "voice_profile_id": None,
        "start_ms": start_ms,
        "max_duration_ms": max_ms,
    }


def test_short_voiceover_is_allowed() -> None:
    draft = check(build_draft("food_craving", SCENES, voiceover=voiceover("Mâm cơm chiều nay.")))
    assert draft.timeline.tracks.audio.voiceover.enabled is True


def test_rejects_more_than_two_voiceover_lines() -> None:
    script = "Câu một ngắn.\nCâu hai ngắn.\nCâu ba ngắn."
    assert len(voiceover_lines(script)) == 3
    with pytest.raises(ValidationError, match="at most 2 lines"):
        check(build_draft("food_craving", SCENES, voiceover=voiceover(script)))


def test_three_sentences_on_one_line_are_three_lines() -> None:
    assert len(voiceover_lines("Một. Hai! Ba?")) == 3


def test_rejects_voiceover_over_8000_ms() -> None:
    data = build_draft("food_craving", SCENES, voiceover=voiceover("Mâm cơm.", max_ms=9000))
    with pytest.raises(ValidationError, match="8000"):
        check(data)


def test_rejects_voiceover_over_30_percent_of_duration() -> None:
    plan = (("hook", 2000), ("food", 8000), ("experience", 6000), ("interaction", 4000))
    data = build_draft(
        "food_craving", SCENES, plan=plan, voiceover=voiceover("Mâm cơm.", max_ms=7000)
    )
    with pytest.raises(ValidationError, match="30%"):
        check(data)


def test_rejects_voiceover_text_too_long_for_its_slot() -> None:
    script = " ".join(["chữ"] * 40) + "."
    data = build_draft("food_craving", SCENES, voiceover=voiceover(script, max_ms=6000))
    with pytest.raises(ValidationError, match="too long"):
        check(data)


def test_rejects_voiceover_running_past_the_end() -> None:
    data = build_draft("food_craving", SCENES, voiceover=voiceover("Mâm cơm.", start_ms=25000))
    with pytest.raises(ValidationError, match="past the end"):
        check(data)


def test_disabled_voiceover_must_not_carry_a_script() -> None:
    vo = voiceover("Mâm cơm.")
    vo["enabled"] = False
    with pytest.raises(ValidationError, match="disabled"):
        check(build_draft("food_craving", SCENES, voiceover=vo))


def test_voiceover_rejected_when_not_allowed_for_this_draft() -> None:
    data = build_draft("food_craving", SCENES, voiceover=voiceover("Mâm cơm."))
    with pytest.raises(ValidationError, match="not allowed"):
        check(data, ctx(voiceover_allowed=False))


# ---- claims ---------------------------------------------------------------------------------


def test_rejects_claim_without_evidence() -> None:
    claim = {"text": "Quán mở từ năm 1990", "kind": "brand_fact", "dish_name": None, "evidence": []}
    with pytest.raises(ValidationError, match="at least 1"):
        check(build_draft("food_craving", SCENES, claims=[claim]))


def test_rejects_claim_citing_evidence_that_was_not_provided() -> None:
    claim = {
        "text": "Quán mở từ năm 1990",
        "kind": "brand_fact",
        "dish_name": None,
        "evidence": [{"kind": "brand_fact", "ref": "fact-invented"}],
    }
    with pytest.raises(ValidationError, match="not in the evidence provided"):
        check(build_draft("food_craving", SCENES, claims=[claim]))


def test_rejects_music_asset_outside_the_library() -> None:
    data = build_draft("food_craving", SCENES)
    data["timeline"]["tracks"]["audio"]["music_asset_id"] = "music-unknown"
    with pytest.raises(ValidationError, match="music"):
        check(data)


def test_rejects_hook_longer_than_the_limit() -> None:
    data = build_draft("food_craving", SCENES, hook=" ".join(["mâm"] * 20))
    with pytest.raises(ValidationError, match="hook"):
        check(data)


# ---- concepts and QC ------------------------------------------------------------------------


def test_concept_batch_needs_three_to_five_concepts() -> None:
    validate_output(ConceptBatch, concept_batch("food_craving", 3), ctx())
    validate_output(ConceptBatch, concept_batch("food_craving", 5), ctx())
    for count in (2, 6):
        with pytest.raises(ValidationError):
            validate_output(ConceptBatch, concept_batch("food_craving", count), ctx())


def test_concept_pillar_must_match_request() -> None:
    batch = concept_batch("food_craving")
    batch["concepts"][1] = concept("brand_story", 2)
    with pytest.raises(ValidationError, match="requested pillar"):
        validate_output(ConceptBatch, batch, ctx("food_craving"))


def test_concept_titles_must_be_distinct() -> None:
    batch = concept_batch("food_craving")
    batch["concepts"][2] = copy.deepcopy(batch["concepts"][0])
    with pytest.raises(ValidationError, match="distinct"):
        validate_output(ConceptBatch, batch, ctx())


LONG_HOOK = " ".join(["ngon"] * 15)


def test_salvage_drops_only_the_idea_over_the_hook_limit() -> None:
    batch = concept_batch("food_craving")
    batch["concepts"][1]["hook"] = LONG_HOOK
    with pytest.raises(ValidationError, match="hook has 15 words"):
        validate_output(ConceptBatch, batch, ctx())  # what Claude must return is unchanged
    salvaged = salvage_concepts(batch, ctx())
    assert salvaged is not None
    assert [c.title for c in salvaged.concepts] == ["Ý tưởng 1", "Ý tưởng 3"]
    assert salvaged.dropped == [
        {"index": 1, "title": "Ý tưởng 2", "reasons": ["hook has 15 words; at most 14"]}
    ]


def test_salvage_drops_field_errors_and_repeated_titles() -> None:
    batch = concept_batch("food_craving", 4)
    batch["concepts"][0]["hook"] = "a" * 161
    batch["concepts"][2]["scene_queries"] = []
    batch["concepts"][3]["title"] = batch["concepts"][1]["title"]
    salvaged = salvage_concepts(batch, ctx())
    assert salvaged is not None
    assert [c.title for c in salvaged.concepts] == ["Ý tưởng 2"]
    assert [item["index"] for item in salvaged.dropped] == [0, 2, 3]
    assert salvaged.dropped[0]["reasons"][0].startswith("hook:")
    assert salvaged.dropped[2]["reasons"] == ["title repeats an earlier idea"]


def test_salvage_needs_one_valid_idea() -> None:
    batch = concept_batch("food_craving")
    for item in batch["concepts"]:
        item["hook"] = LONG_HOOK
    assert salvage_concepts(batch, ctx()) is None


def test_salvage_never_relaxes_pillar_or_offered_format() -> None:
    wrong_pillar = concept_batch("food_craving")
    wrong_pillar["concepts"][1] = concept("brand_story", 2)
    assert salvage_concepts(wrong_pillar, ctx("food_craving")) is None
    wrong_format = concept_batch("food_craving")
    wrong_format["concepts"][2]["hook"] = LONG_HOOK
    offered = ctx(format_candidates=("story",))
    for bad in ("top3", "dish_hero"):  # not offered / not a format at all
        wrong_format["concepts"][1]["format"] = bad
        assert salvage_concepts(wrong_format, offered) is None


@pytest.mark.parametrize(
    "data", [concept_batch("food_craving", 2), concept_batch("food_craving", 6), [], None]
)
def test_salvage_keeps_the_batch_shape_rules(data: Any) -> None:
    assert salvage_concepts(data, ctx()) is None


def qc(decision: str, severity: str = "error") -> dict[str, Any]:
    return {
        "decision": decision,
        "summary": "Đánh giá",
        "issues": [{"code": "hook_mismatch", "severity": severity, "message": "Hook lệch hình"}],
    }


def test_editorial_qc_pass_cannot_carry_blocking_issues() -> None:
    with pytest.raises(ValidationError, match="pass"):
        EditorialQcResult.model_validate(qc("pass"))
    assert EditorialQcResult.model_validate(qc("pass", "warning")).decision == "pass"
    assert EditorialQcResult.model_validate(qc("revise")).decision == "revise"


def test_editorial_qc_revise_needs_an_issue() -> None:
    data = qc("revise")
    data["issues"] = []
    with pytest.raises(ValidationError, match="issue"):
        EditorialQcResult.model_validate(data)


# ---- hashtags -------------------------------------------------------------------------------


def test_stray_hash_and_whitespace_in_hashtags_are_normalized_not_rejected() -> None:
    data = build_draft("food_craving", SCENES)
    data["timeline"]["hashtags"] = ["#viecan", " ##comnha ", "# thitkho", "#", "   ", "vian"]
    draft = check(data)
    assert draft.timeline.hashtags == ["viecan", "comnha", "thitkho", "vian"]
    assert draft.timeline.model_dump(mode="json")["hashtags"] == draft.timeline.hashtags


@pytest.mark.parametrize("bad", ["bữa cơm", "a#b", "bữa\tcơm"])
def test_hashtag_with_inner_space_or_hash_is_still_rejected(bad: str) -> None:
    data = build_draft("food_craving", SCENES)
    data["timeline"]["hashtags"] = [bad]
    with pytest.raises(ValidationError, match="one word without '#'"):
        check(data)


def test_planner_fails_closed_without_menu_terms() -> None:
    data = build_draft("food_craving", SCENES)
    with pytest.raises(ValidationError) as excinfo:
        check(data, ctx(menu_terms={}))
    assert "chưa có thực đơn đã duyệt" in errors_of(excinfo).lower()
    assert "vian_studio.brand.import_menu" in errors_of(excinfo)


# ---- why the AI doubts an idea ----------------------------------------------------------------


def _batch_with(**first: Any) -> dict[str, Any]:
    batch = concept_batch("food_craving")
    batch["concepts"][0].update(first)
    return batch


def test_concept_review_reason_is_optional() -> None:
    batch = concept_batch("food_craving")
    for item in batch["concepts"]:
        del item["human_review_reason"]  # a model that leaves the field out
    parsed = validate_output(ConceptBatch, batch, ctx())
    assert parsed.concepts[0].human_review_reason is None


def test_concept_review_reason_is_accepted_and_trimmed() -> None:
    batch = _batch_with(human_review=True, human_review_reason="  Chưa rõ món có trong menu.  ")
    parsed = validate_output(ConceptBatch, batch, ctx())
    assert parsed.concepts[0].human_review_reason == "Chưa rõ món có trong menu."


def test_concept_review_reason_is_capped_at_200_characters() -> None:
    ok = _batch_with(human_review=True, human_review_reason="a" * 200)
    assert validate_output(ConceptBatch, ok, ctx()).concepts[0].human_review_reason == "a" * 200
    # a longer reason is cut to 200 characters, never a failed answer (and a repair call)
    long = _batch_with(human_review=True, human_review_reason="  " + "b" * 199 + " c" * 40)
    reason = validate_output(ConceptBatch, long, ctx()).concepts[0].human_review_reason
    assert reason == "b" * 199
    cut = validate_output(ConceptBatch, _batch_with(human_review_reason="a" * 201), ctx())
    assert cut.concepts[0].human_review_reason == "a" * 200
