import re
from pathlib import Path
from typing import Any

from tests.fakes.claude import FakeClaudeClient
from tests.helpers.planning import concept
from tests.helpers.scenes import make_settings

from vian_studio.planning.formats import FORMATS
from vian_studio.planning.prompts import (
    CONCEPT_PROMPT_VERSION,
    EDITORIAL_RULES,
    FORMULA_TEXT,
    OWNER_FEEDBACK_RULE,
    OWNER_NOTES_RULE,
    QC_PROMPT_VERSION,
    SYSTEM_PROMPT,
    TIMELINE_PROMPT_VERSION,
    VERIFIED_DISHES_RULE,
    AudioPolicyNote,
    ConceptRequest,
    EditorialQcRequest,
    ShortlistScene,
    TimelineRequest,
    audio_policy_text,
    format_rules_text,
    read_data_block,
    render_concept_prompt,
    render_qc_prompt,
    render_timeline_prompt,
)
from vian_studio.planning.schemas import MAX_HOOK_WORDS, ConceptDraft
from vian_studio.planning.service import ClaudePlanner


def test_prompt_versions_were_bumped_with_the_rule_changes() -> None:
    assert TIMELINE_PROMPT_VERSION != "timeline-v1"


def test_editorial_rules_forbid_hash_in_hashtags() -> None:
    assert "hashtags" in EDITORIAL_RULES
    line = next(line for line in EDITORIAL_RULES.splitlines() if "hashtags" in line)
    assert "#" in line and "MỘT từ" in line


def test_editorial_rules_say_scene_text_evidence_must_be_a_clip_of_the_timeline() -> None:
    line = next(
        line
        for line in EDITORIAL_RULES.splitlines()
        if "scene_text" in line and "tracks.video" in line
    )
    assert "dish_name" in line


# ---- audio policy -----------------------------------------------------------------------------


def _concept_request(**kwargs: Any) -> ConceptRequest:
    return ConceptRequest(
        pillar="food_craving", pillar_mix={"food_craving": 1.0}, brand_brief="b", **kwargs
    )


def _timeline_request(**kwargs: Any) -> TimelineRequest:
    scene = ShortlistScene("s1", "v1", 0, 5000, 0.5)
    draft = ConceptDraft.model_validate(concept("food_craving"))
    return TimelineRequest(
        concept_id="c1", concept=draft, shortlist=(scene,), voiceover_allowed=False, **kwargs
    )


def test_muted_source_audio_is_told_to_both_planner_calls() -> None:
    note = AudioPolicyNote(source_audio_kept=False, music_bed=True)
    for prompt in (
        render_concept_prompt(_concept_request(audio_policy=note)),
        render_timeline_prompt(_timeline_request(audio_policy=note)),
    ):
        assert "BỊ TẮT" in prompt
        assert "keep_source_audio=false" in prompt
        assert "tiếng sôi" in prompt  # the example of what not to build a story on
        assert "nhạc nền chung" in prompt


def test_kept_source_audio_is_told_to_both_planner_calls() -> None:
    note = AudioPolicyNote(source_audio_kept=True)
    for prompt in (
        render_concept_prompt(_concept_request(audio_policy=note)),
        render_timeline_prompt(_timeline_request(audio_policy=note)),
    ):
        assert "BỊ TẮT" not in prompt
        assert "được giữ khi keep_source_audio=true" in prompt


def test_muted_policy_without_music_bed_says_so() -> None:
    text = audio_policy_text(AudioPolicyNote(source_audio_kept=False, music_bed=False))
    assert "không có nhạc nền" in text and "nhạc nền chung" not in text


# ---- video formats ----------------------------------------------------------------------------


def test_prompt_versions_were_bumped_for_video_formats() -> None:
    # Bumped again for video effects (2026-11-07); the concept prompt once more for the reason.
    assert CONCEPT_PROMPT_VERSION == "concept-v8"
    assert TIMELINE_PROMPT_VERSION == "timeline-v19"
    assert QC_PROMPT_VERSION == "editorial-qc-v2"


# The rule was 332 characters before owner-confirmed dishes (timeline-v15): it names the new source
# of a verified dish in the same space, and the prompt does not grow.
VERIFIED_DISHES_RULE_V15_LENGTH = 332


def test_the_verified_dishes_rule_names_the_owner_confirmation_and_is_no_longer() -> None:
    assert len(VERIFIED_DISHES_RULE) <= VERIFIED_DISHES_RULE_V15_LENGTH
    assert "chủ quán đã xác nhận" in VERIFIED_DISHES_RULE
    # what the older tests and the Top 3 repair rely on stays
    assert "verified_dishes của CHÍNH cảnh" in VERIFIED_DISHES_RULE
    assert "không gọi tên món cho cảnh đó" in VERIFIED_DISHES_RULE


def test_the_owner_dishes_field_never_reaches_the_prompt() -> None:
    scene = ShortlistScene(
        scene_id="s1",
        source_video_id="v1",
        start_ms=0,
        end_ms=3000,
        score=0.5,
        verified_dishes=("Cá kho tộ",),
        owner_dishes=("Cá kho tộ",),
    )
    assert "owner_dishes" not in scene.to_prompt()
    assert scene.to_prompt() == {**scene.to_prompt(), "verified_dishes": ["Cá kho tộ"]}
    bare = ShortlistScene(
        scene_id="s1", source_video_id="v1", start_ms=0, end_ms=3000, score=0.5, owner_dishes=()
    )
    assert "verified_dishes" not in bare.to_prompt() and "owner_dishes" not in bare.to_prompt()


def test_shot_length_and_transitions_now_come_from_the_format() -> None:
    assert "0,6–2,5" not in EDITORIAL_RULES
    story = format_rules_text(FORMATS["story"])
    assert FORMULA_TEXT["food_craving"] in story and "0,6–2,5 giây" in story
    montage = format_rules_text(FORMATS["fast_montage"])
    assert "0,4–1 giây" in montage and "15000–20000 ms" in montage
    assert "zoom" in montage and "dissolve" not in montage
    assert "position 'middle'" in montage


def test_every_format_tells_exactly_the_transitions_its_validator_allows() -> None:
    every = {
        "cut",
        "match_cut",
        "dissolve",
        "fade_black",
        "slide",
        "zoom",
        "slide_right",
        "slide_up",
        "slide_down",
        "wipe_left",
        "wipe_right",
        "circle_open",
        "circle_close",
        "fade_white",
        "blur",
        "radial",
        "pixelize",
        "whip",
        "zoom_through",
        "flash_hit",
        "spin",
        "cube_flip",
        "light_leak",
        "lens_warp",
        "split_curtain",
    }
    for fmt in FORMATS.values():
        text = format_rules_text(fmt)
        line = next(line for line in text.splitlines() if "transition_out chỉ dùng" in line)
        # A word boundary, so `cut (` is not found inside `match_cut (`.
        named = {name for name in every if re.search(rf"(?<![a-z_]){name} \(", line)}
        assert named == set(fmt.transitions), fmt.key
    assert "zoom" not in format_rules_text(FORMATS["story"])


def test_a_timeline_prompt_without_a_format_uses_the_pillar_formula() -> None:
    prompt = render_timeline_prompt(_timeline_request())
    assert FORMULA_TEXT["food_craving"] in prompt and "Kể chuyện món" in prompt


def test_a_timeline_prompt_carries_its_format_rules() -> None:
    prompt = render_timeline_prompt(_timeline_request(video_format="top3"))
    assert "Kiểu video: Top 3 món (format 'top3')" in prompt
    assert "Cần 3 món khác nhau" in prompt
    assert FORMULA_TEXT["food_craving"] not in prompt


def test_the_timeline_prompt_lists_recent_drafts_to_avoid() -> None:
    recent = ({"format": "story", "hook": "Cũ", "beats": ["hook"], "scene_ids": ["s9"]},)
    prompt = render_timeline_prompt(_timeline_request(recent_timelines=recent))
    # s9 is not in this shortlist, so the draft keeps its format, hook and beats only
    assert read_data_block(prompt, "recent_timelines") == [{**recent[0], "scene_ids": []}]
    assert "khác bộ cảnh" in prompt
    assert read_data_block(render_timeline_prompt(_timeline_request()), "recent_timelines") == []


def test_recent_drafts_show_only_the_scene_ids_of_the_shortlist() -> None:
    recent = (
        {"format": "story", "hook": "A", "beats": ["hook"], "scene_ids": ["s1", "s9"]},
        {"format": "kitchen", "hook": "B", "beats": ["food"], "scene_ids": ["s8", "s7"]},
    )
    request = _timeline_request(recent_timelines=recent)
    shown = read_data_block(render_timeline_prompt(request), "recent_timelines")
    assert shown == [
        {"format": "story", "hook": "A", "beats": ["hook"], "scene_ids": ["s1"]},
        {"format": "kitchen", "hook": "B", "beats": ["food"], "scene_ids": []},
    ]
    # the overlap check reads the full drafts: the request itself is not changed
    assert request.recent_timelines == recent


def test_shortlist_scenes_show_planned_uses() -> None:
    planned = ShortlistScene("s1", "v1", 0, 5000, 0.5, planned_uses=2)
    assert planned.to_prompt()["planned_uses"] == 2
    prompt = render_timeline_prompt(_timeline_request())
    assert "planned_uses" in prompt.split("<<<DATA")[0]


def test_default_scene_fields_are_left_out_of_the_shortlist() -> None:
    data = ShortlistScene("s1", "v1", 0, 5000, 0.5, transcript="Canh chua").to_prompt()
    for key in ("duration_ms", "recent_uses", "planned_uses", "previously_rejected", "owner_notes"):
        assert key not in data, key
    assert (data["start_ms"], data["end_ms"], data["transcript"]) == (0, 5000, "Canh chua")


def test_non_default_scene_fields_are_shown() -> None:
    data = ShortlistScene(
        "s1",
        "v1",
        0,
        5000,
        0.5,
        recent_uses=2,
        planned_uses=1,
        previously_rejected=True,
        owner_notes=("không phải món X",),
    ).to_prompt()
    assert data["recent_uses"] == 2
    assert data["planned_uses"] == 1
    assert data["previously_rejected"] is True
    assert data["owner_notes"] == ["không phải món X"]


def test_the_rules_say_an_absent_shortlist_field_means_its_default() -> None:
    assert "Trường vắng mặt" in render_timeline_prompt(_timeline_request())


def test_the_concept_prompt_offers_formats_in_order() -> None:
    prompt = render_concept_prompt(_concept_request(format_options=("kitchen", "story")))
    options = read_data_block(prompt, "format_options")
    assert [o["key"] for o in options] == ["kitchen", "story"]
    assert options[0]["name"] == "Hậu trường bếp" and options[0]["description"]
    assert "trường format" in prompt
    assert "format_options" not in render_concept_prompt(_concept_request())


def test_editorial_qc_judges_the_video_by_its_format() -> None:
    request = EditorialQcRequest(
        timeline={}, beats=(), pillar="food_craving", video_format="kitchen"
    )
    assert "Hậu trường bếp" in render_qc_prompt(request)
    legacy = EditorialQcRequest(timeline={}, beats=(), pillar="brand_story")
    assert FORMULA_TEXT["brand_story"] in render_qc_prompt(legacy)


def test_no_format_text_depends_on_sound() -> None:
    for fmt in FORMATS.values():
        text = format_rules_text(fmt)
        assert "tiếng" not in text.replace("Chỉ kể bằng hình, không dựa vào âm thanh", "")


def test_the_transition_check_tells_cut_from_match_cut() -> None:
    line = "- transition_out chỉ dùng: match_cut (cắt khớp hình), zoom (phóng vào)."
    assert re.search(r"(?<![a-z_])cut \(", line) is None
    assert "cut (" in line  # what the old substring check wrongly took for `cut`


def test_format_rules_tell_the_default_places_of_hook_and_cta() -> None:
    for fmt in FORMATS.values():
        text = format_rules_text(fmt)
        assert "hook_primary ở top" in text and "cta ở bottom" in text, fmt.key
    kitchen = format_rules_text(FORMATS["kitchen"])  # body on top: it must wait for the hook
    assert "body ở top" in kitchen and "sau khi chữ hook_primary tắt" in kitchen


CLIP_RANGE = re.compile(r"cần khoảng (\d+)–(\d+) clip")


def test_every_format_states_a_clip_count_its_duration_and_shots_allow() -> None:
    for fmt in FORMATS.values():
        text = format_rules_text(fmt)
        match = CLIP_RANGE.search(text)
        assert match, fmt.key
        low, high = int(match.group(1)), int(match.group(2))
        first, last = (15_000, 35_000) if fmt.legacy else fmt.duration_ms
        shortest, longest = fmt.shot_ms
        assert low * longest >= first and (low - 1) * longest < first, fmt.key
        assert low * longest <= last, fmt.key
        assert high * shortest <= last and high <= 40, fmt.key
        assert high == 40 or (high + 1) * shortest > last, fmt.key
        assert low <= high, fmt.key
        for role, role_low, role_high in fmt.role_clips:
            stated = (
                f"{role} ít nhất {role_low} clip"
                if role_high >= 40
                else f"{role} {role_low}–{role_high} clip"
            )
            assert stated in text, (fmt.key, role)
    montage = format_rules_text(FORMATS["fast_montage"])
    assert "cần khoảng 15–40 clip" in montage and "food ít nhất 6 clip" in montage
    assert "food 1–4 clip" in format_rules_text(FORMATS["kitchen"])


def test_the_overlap_rule_states_the_configured_window_and_share() -> None:
    default = render_timeline_prompt(_timeline_request())
    assert "50% số cảnh" in default and "5 kịch bản gần nhất" in default
    prompt = render_timeline_prompt(_timeline_request(overlap_window=3, overlap_max=0.3))
    assert "30% số cảnh" in prompt and "3 kịch bản gần nhất" in prompt
    assert "một nửa" not in prompt and "5 kịch bản gần nhất" not in prompt


def test_offered_formats_replace_the_pillar_formula_in_the_concept_prompt() -> None:
    prompt = render_concept_prompt(_concept_request(format_options=("kitchen", "top3")))
    assert FORMULA_TEXT["food_craving"] not in prompt
    offered_story = render_concept_prompt(_concept_request(format_options=("story", "kitchen")))
    rules = offered_story.split("<<<DATA")[0]
    assert FORMULA_TEXT["food_craving"] not in rules  # only inside the format_options data
    assert FORMULA_TEXT["food_craving"] in render_concept_prompt(_concept_request())


def test_owner_notes_reach_the_shortlist_but_removed_names_are_not_listed() -> None:
    scene = ShortlistScene(
        "s1",
        "v1",
        0,
        5000,
        0.5,
        owner_notes=("không phải món Cá kho tộ",),
        not_dishes=("Cá kho tộ",),
    )
    data = scene.to_prompt()
    assert data["owner_notes"] == ["không phải món Cá kho tộ"]
    assert "not_dishes" not in data
    assert "owner_notes" not in ShortlistScene("s2", "v1", 0, 5000, 0.5).to_prompt()


def test_owner_feedback_rules_are_told_to_the_right_calls() -> None:
    assert OWNER_FEEDBACK_RULE in render_concept_prompt(_concept_request())
    timeline = render_timeline_prompt(_timeline_request())
    assert OWNER_FEEDBACK_RULE in timeline and OWNER_NOTES_RULE in timeline
    assert "KHÔNG phải bằng chứng" in OWNER_NOTES_RULE  # an added dish is never evidence


def test_the_concept_prompt_states_the_hook_word_limit() -> None:
    """The validator rejects a hook over MAX_HOOK_WORDS; the idea prompt must say the number."""
    prompt = render_concept_prompt(_concept_request())
    assert f"{MAX_HOOK_WORDS} từ" in prompt


def test_the_concept_prompt_asks_for_a_reason_when_the_idea_is_flagged() -> None:
    prompt = render_concept_prompt(_concept_request())
    assert "human_review_reason" in prompt
    assert "một câu ngắn tiếng Việt" in prompt and "không lặp lại câu hỏi" in prompt


# ---- scene_text evidence: the prompt says which scenes have text, the code checks the same ----


def test_the_prompt_no_longer_lists_scene_text_refs_but_says_which_scenes_can_be_cited() -> None:
    with_text = ShortlistScene("s1", "v1", 0, 5000, 0.5, transcript="Canh chua nóng")
    no_text = ShortlistScene("s2", "v1", 0, 5000, 0.5)
    prompt = render_timeline_prompt(
        TimelineRequest(
            concept_id="c-1",
            concept=ConceptDraft.model_validate(concept("food_craving")),
            shortlist=(with_text, no_text),
            voiceover_allowed=False,
        )
    )
    assert "scene_text_refs" not in read_data_block(prompt, "evidence")
    assert "có transcript hoặc ocr_text" in EDITORIAL_RULES


def test_the_code_side_evidence_still_cites_only_scenes_with_text(tmp_path: Path) -> None:
    with_text = ShortlistScene("s1", "v1", 0, 5000, 0.5, ocr_text="Chữ trên màn hình")
    no_text = ShortlistScene("s2", "v1", 0, 5000, 0.5)
    planner = ClaudePlanner(FakeClaudeClient(), make_settings(tmp_path))
    ctx = planner.timeline_context(
        TimelineRequest(
            concept_id="c-1",
            concept=ConceptDraft.model_validate(concept("food_craving")),
            shortlist=(with_text, no_text),
            voiceover_allowed=False,
        )
    )
    assert "scene_text:s1" in ctx.evidence_refs
    assert "scene_text:s2" not in ctx.evidence_refs


# ---- negative feedback: a rejected or revised render keeps its words, not its ids ----


def test_render_feedback_shows_its_words_but_not_its_ids_in_both_prompts() -> None:
    render_item = {
        "kind": "rejected_render",
        "render_id": "r-1",
        "title": "Video cũ",
        "hook": "Hook cũ bị chê",
        "notes": "Lặp cảnh quá nhiều",
        "scene_ids": ["s-9", "s-10"],
    }
    revision_item = {
        "kind": "revision_requested",
        "render_id": "r-2",
        "title": "Video sửa",
        "hook": "Hook cần sửa",
        "notes": "khi quay sang bún thì có chữ",
        "scene_ids": ["s-11"],
    }
    concept_item = {"kind": "rejected_concept", "concept_id": "c-1", "pillar": "food_craving"}
    feedback = (render_item, revision_item, concept_item)
    expected = [
        {k: v for k, v in render_item.items() if k not in ("render_id", "scene_ids")},
        {k: v for k, v in revision_item.items() if k not in ("render_id", "scene_ids")},
        concept_item,
    ]
    concept_prompt = render_concept_prompt(_concept_request(negative_feedback=feedback))
    timeline_prompt = render_timeline_prompt(_timeline_request(negative_feedback=feedback))
    assert read_data_block(concept_prompt, "negative_feedback") == expected
    assert read_data_block(timeline_prompt, "negative_feedback") == expected


# ---- keyframes: named by the listing that complete_json appends, not by a data block -----------


def test_the_keyframes_are_not_a_data_block_and_each_listed_image_names_its_scene() -> None:
    request = _timeline_request(images=(("s1", Path("keyframe_01.webp")),))
    prompt = render_timeline_prompt(request)
    assert "<<<DATA name=keyframes>>>" not in prompt
    assert "ảnh N = cảnh S" in prompt
    assert "ảnh N = cảnh S" in SYSTEM_PROMPT
