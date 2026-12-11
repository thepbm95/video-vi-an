"""`fill_derived`: the planner writes choices and words, code computes the bookkeeping."""

import copy
from typing import Any

import pytest
from pydantic import ValidationError
from tests.helpers.planning import FORMAT_PLANS, PLANS, build_draft, dish_claims, make_bounds
from tests.helpers.timelines import NEUTRAL_MENU_TERMS, verified_checker

from vian_studio.planning.derive import DERIVED_FIELDS, fill_derived
from vian_studio.planning.formats import FORMATS
from vian_studio.planning.schemas import PlanningContext, TimelineDraft, validate_output

SCENES = make_bounds(24, length_ms=6000)
DISHES = ("Cá kho tộ", "Thịt kho tàu", "Canh chua")


def ctx(video_format: str | None, pillar: str = "food_craving") -> PlanningContext:
    return PlanningContext(
        pillar=pillar,
        concept_id="concept-1",
        scenes=SCENES,
        evidence_refs=frozenset(f"scene_text:{scene_id}" for scene_id in SCENES),
        dish_checker=verified_checker,
        menu_terms=NEUTRAL_MENU_TERMS,
        video_format=video_format,
    )


def full_answer(key: str | None, pillar: str | None = None, **kwargs: Any) -> dict[str, Any]:
    """A valid answer in today's full form (a format key, or None for a pillar's legacy plan)."""
    chosen = pillar if pillar is not None else FORMATS[key].pillars[0] if key else "food_craving"
    data = build_draft(chosen, SCENES, video_format=key, **kwargs)
    if key == "top3":
        items = [beat for beat in data["beats"] if beat["role"] == "item"]
        data["timeline"]["claims"] = dish_claims(
            [(beat["scene_ids"][0], dish) for beat, dish in zip(items, DISHES, strict=True)]
        )
    return data


def compact(full: dict[str, Any]) -> dict[str, Any]:
    """The same answer as the planner writes it now: no bookkeeping."""
    data = copy.deepcopy(full)
    timeline = data["timeline"]
    for key in ("schema_version", "concept_id", "pillar", "target_duration_ms"):
        del timeline[key]
    for clip in timeline["tracks"]["video"]:
        del clip["timeline_in_ms"], clip["crop_mode"]
    data["beats"] = [
        {"role": b["role"], "clips": len(b["scene_ids"]), "description": b["description"]}
        for b in full["beats"]
    ]
    return data


def validate(data: Any, video_format: str | None, pillar: str = "food_craving") -> TimelineDraft:
    return validate_output(TimelineDraft, data, ctx(video_format, pillar))


def errors_of(excinfo: pytest.ExceptionInfo[ValidationError]) -> str:
    return " | ".join(str(error["msg"]) for error in excinfo.value.errors())


def story(**kwargs: Any) -> dict[str, Any]:
    return full_answer("story", **kwargs)  # hook, preparation, food x3, experience, interaction


def fill(data: Any, video_format: str | None = "story") -> tuple[Any, list[str]]:
    return fill_derived(data, ctx(video_format, "food_craving"))


# ---- 1, 2, 3: compact equals full, full passes through, idempotent ---------------------------

CASES = [(key, FORMATS[key].pillars[0]) for key in FORMAT_PLANS]


@pytest.mark.parametrize(("key", "pillar"), CASES)
def test_a_compact_answer_equals_the_full_answer_for_every_format(key: str, pillar: str) -> None:
    full = full_answer(key, pillar)
    filled, notes = fill_derived(compact(full), ctx(key, pillar))
    assert notes == []
    assert filled == full
    assert validate(filled, key, pillar).model_dump(mode="json") == validate(
        full, key, pillar
    ).model_dump(mode="json")


@pytest.mark.parametrize("pillar", sorted(PLANS))
def test_a_compact_answer_equals_the_full_answer_without_a_format(pillar: str) -> None:
    full = build_draft(pillar, SCENES)
    filled, notes = fill_derived(compact(full), ctx(None, pillar))
    assert (filled, notes) == (full, [])
    assert validate(filled, None, pillar).model_dump(mode="json") == validate(
        full, None, pillar
    ).model_dump(mode="json")


@pytest.mark.parametrize(("key", "pillar"), CASES)
def test_a_full_answer_passes_through_unchanged_with_no_notes(key: str, pillar: str) -> None:
    full = full_answer(key, pillar)
    assert fill_derived(full, ctx(key, pillar)) == (full, [])


def test_filling_twice_changes_nothing_more() -> None:
    wrong = compact(story())
    wrong["timeline"]["target_duration_ms"] = 99999
    wrong["timeline"]["concept_id"] = "other"
    wrong["beats"][2]["clips"] = 1
    once, notes = fill(wrong)
    assert notes
    assert fill(once) == (once, [])


# ---- 4, 5: wrong derived values -------------------------------------------------------------


def test_wrong_derived_values_are_overwritten_with_one_note_each() -> None:
    full = story()
    wrong = copy.deepcopy(full)
    wrong["timeline"]["concept_id"] = "something-else"
    wrong["timeline"]["pillar"] = "brand_story"
    wrong["timeline"]["schema_version"] = "2.0"
    wrong["timeline"]["tracks"]["video"][2]["timeline_in_ms"] = 5
    wrong["timeline"]["tracks"]["video"][3]["crop_mode"] = "zoomed"
    wrong["timeline"]["target_duration_ms"] = 99999
    filled, notes = fill(wrong)
    assert filled == full
    assert len(notes) == 6
    joined = " | ".join(notes)
    for name in ("concept_id", "pillar", "schema_version", "timeline_in_ms of clip 2"):
        assert name in joined
    assert "crop_mode of clip 3" in joined and "target_duration_ms" in joined


def test_a_target_within_the_tolerance_is_kept() -> None:
    full = story()
    total = full["timeline"]["target_duration_ms"]
    full["timeline"]["target_duration_ms"] = total + 1000
    assert fill(full) == (full, [])
    full["timeline"]["target_duration_ms"] = total + 1501
    filled, notes = fill(full)
    assert filled["timeline"]["target_duration_ms"] == total
    assert len(notes) == 1


# ---- 6, 7, 8: beat counts that do not add up ------------------------------------------------


def with_counts(counts: list[int]) -> dict[str, Any]:
    data = compact(story())
    for beat, count in zip(data["beats"], counts, strict=True):
        beat["clips"] = count
    return data


def sizes(filled: Any) -> list[int]:
    return [len(beat["scene_ids"]) for beat in filled["beats"]]


def test_counts_that_sum_low_add_the_rest_to_the_largest_beat() -> None:
    filled, notes = fill(with_counts([1, 1, 2, 1, 1]))  # 6 of 7 clips
    assert sizes(filled) == [1, 1, 3, 1, 1]
    assert filled == story()
    assert len(notes) == 1 and "'food' (2) adjusted by +1" in notes[0]
    assert "added up to 6 but tracks.video has 7 clips" in notes[0]


def test_a_tie_for_the_largest_beat_goes_to_the_earliest() -> None:
    filled, notes = fill(with_counts([1, 1, 1, 1, 1]))  # 5 of 7 clips, all equal
    assert sizes(filled) == [3, 1, 1, 1, 1]
    assert "'hook' (0) adjusted by +2" in notes[0]


def test_counts_that_sum_high_take_from_the_largest_beat_down_to_one() -> None:
    filled, notes = fill(with_counts([1, 1, 5, 2, 2]))  # 11 of 7 clips
    assert sizes(filled) == [1, 1, 1, 2, 2]
    assert len(notes) == 1 and "'food' (2) adjusted by -4" in notes[0]


def test_counts_that_sum_high_cascade_to_the_next_largest_beat() -> None:
    filled, notes = fill(with_counts([1, 1, 3, 3, 3]))  # 11 of 7 clips
    assert sizes(filled) == [1, 1, 1, 1, 3]
    assert len(notes) == 2
    assert "'food' (2) adjusted by -2" in notes[0]
    assert "'experience' (3) adjusted by -2" in notes[1]


def test_more_beats_than_clips_drops_the_trailing_beats() -> None:
    data = compact(story())  # 7 clips
    data["beats"] = [
        {"role": "hook" if i == 0 else "food", "clips": 1, "description": f"beat {i}"}
        for i in range(9)
    ]
    filled, notes = fill(data)
    assert [beat["description"] for beat in filled["beats"]] == [f"beat {i}" for i in range(7)]
    assert sizes(filled) == [1] * 7
    assert notes == ["2 trailing beats dropped: more beats than clips"]


# ---- 9: unusable counts ---------------------------------------------------------------------


@pytest.mark.parametrize("value", ["3", 3.0, " 3 "])
def test_a_clip_count_written_as_a_string_or_float_is_read(value: Any) -> None:
    data = with_counts([1, 1, 3, 1, 1])
    data["beats"][2]["clips"] = value
    assert fill(data) == (story(), [])


@pytest.mark.parametrize("value", [0, -1, True, None, "x", 2.5, [3], "٣"])
def test_an_unusable_clip_count_becomes_one_with_a_note(value: Any) -> None:
    data = with_counts([1, 1, 3, 1, 1])
    data["beats"][2]["clips"] = value
    filled, notes = fill(data)
    assert any("beat 2 (food) had no usable clips; counted as 1" in note for note in notes)
    assert sum(sizes(filled)) == 7


def test_a_missing_clip_count_becomes_one_with_a_note() -> None:
    data = with_counts([1, 1, 3, 1, 1])
    del data["beats"][2]["clips"]
    filled, notes = fill(data)
    assert any("beat 2 (food) had no usable clips; counted as 1" in note for note in notes)
    assert sum(sizes(filled)) == 7


# ---- 10: mixed forms ------------------------------------------------------------------------


def test_a_full_form_beat_among_compact_ones_is_counted_from_its_ids() -> None:
    full = story()
    data = compact(full)
    data["beats"][0] = full["beats"][0]  # the hook beat in the old form
    data["beats"][2] = {**full["beats"][2], "scene_ids": full["beats"][2]["scene_ids"]}
    filled, notes = fill(data)
    assert filled == full
    assert len(notes) == 2 and all("had no usable clips" in note for note in notes)
    assert "counted as 1" in notes[0] and "counted as 3" in notes[1]


# ---- 11, 12, 13: malformed input ------------------------------------------------------------


def broken_cases() -> list[tuple[str, Any]]:
    cases: list[tuple[str, Any]] = []
    zero = story()
    zero["timeline"]["tracks"]["video"] = []
    cases.append(("no clips", zero))
    empty = story()
    empty["beats"] = []
    cases.append(("no beats", empty))
    no_tracks = story()
    del no_tracks["timeline"]["tracks"]
    cases.append(("no tracks", no_tracks))
    cases.append(("a list", [1, 2]))
    cases.append(("a string", "text"))
    cases.append(("no timeline", {"beats": story()["beats"]}))
    cases.append(("video not a list", {"beats": [], "timeline": {"tracks": {"video": 3}}}))
    cases.append(("beat not a dict", {**story(), "beats": ["a", "b"]}))
    return cases


@pytest.mark.parametrize(("name", "data"), broken_cases(), ids=[n for n, _ in broken_cases()])
def test_malformed_answers_come_back_unchanged_with_todays_errors(name: str, data: Any) -> None:
    filled, notes = fill(data)
    assert (filled, notes) == (data, [])
    with pytest.raises(ValidationError) as before:
        validate(data, "story")
    with pytest.raises(ValidationError) as after:
        validate(filled, "story")
    assert errors_of(before) == errors_of(after)


def test_an_unreadable_clip_does_not_raise_and_keeps_its_own_error() -> None:
    data = compact(story())
    video = data["timeline"]["tracks"]["video"]
    video[1]["source_out_ms"] = "soon"
    video[2]["scene_id"] = 7
    video[3] = "not a clip"
    filled, _ = fill(data)
    with pytest.raises(ValidationError) as excinfo:
        validate(filled, "story")
    locations = {".".join(str(part) for part in e["loc"]) for e in excinfo.value.errors()}
    assert "timeline.tracks.video.1.source_out_ms" in locations
    assert "timeline.tracks.video.2.scene_id" in locations
    assert "timeline.tracks.video.3" in locations
    # nothing derived is reported missing
    assert not any(loc.endswith(("timeline_in_ms", "crop_mode", "scene_ids")) for loc in locations)


def test_the_input_is_not_mutated() -> None:
    data = compact(story())
    data["timeline"]["tracks"]["video"][1]["timeline_in_ms"] = 3
    data["beats"][2]["clips"] = 9
    before = copy.deepcopy(data)
    filled, _ = fill(data)
    assert data == before
    assert filled is not data


# ---- 14, 15: where the times come from ------------------------------------------------------


def test_beat_times_come_from_the_clip_durations_not_the_models_starts() -> None:
    full = story()
    data = compact(full)
    for clip in data["timeline"]["tracks"]["video"]:
        clip["timeline_in_ms"] = 777_777
    filled, _ = fill(data)
    assert [(b["start_ms"], b["end_ms"]) for b in filled["beats"]] == [
        (b["start_ms"], b["end_ms"]) for b in full["beats"]
    ]


def test_a_clip_with_panels_is_one_clip_and_its_panels_are_not_in_scene_ids() -> None:
    full = story()
    clip = full["timeline"]["tracks"]["video"][2]
    length = clip["source_out_ms"] - clip["source_in_ms"]
    start = SCENES["scene-20"].start_ms
    clip.update(
        layout="split2",
        panels=[{"scene_id": "scene-20", "source_in_ms": start, "source_out_ms": start + length}],
    )
    filled, notes = fill(compact(full))
    assert notes == []
    assert filled == full
    assert all("scene-20" not in beat["scene_ids"] for beat in filled["beats"])
    assert sum(sizes(filled)) == 7
    assert validate(filled, "story").model_dump(mode="json") == validate(full, "story").model_dump(
        mode="json"
    )


# ---- 17: the list of derived fields ---------------------------------------------------------


def test_the_derived_fields_are_the_nine_the_planner_no_longer_writes() -> None:
    assert DERIVED_FIELDS == {
        "Timeline.schema_version",
        "Timeline.concept_id",
        "Timeline.pillar",
        "Timeline.target_duration_ms",
        "VideoClip.timeline_in_ms",
        "VideoClip.crop_mode",
        "Beat.start_ms",
        "Beat.end_ms",
        "Beat.scene_ids",
    }


# ---- 18: product rules still fire -----------------------------------------------------------


def slow_closeup(details: int) -> dict[str, Any]:
    plan = (("hook", 2000), *((("detail", 3000),) * details), ("resolution", 3000))
    return build_draft("food_craving", SCENES, plan=plan, video_format=None)


def test_too_many_detail_clips_still_fail_the_role_range() -> None:
    filled, notes = fill_derived(compact(slow_closeup(7)), ctx("slow_closeup"))
    assert notes == []
    with pytest.raises(ValidationError) as excinfo:
        validate(filled, "slow_closeup")
    assert "needs 3-6 'detail' clips; got 7" in errors_of(excinfo)


def test_beats_out_of_order_still_fail_the_format_grammar() -> None:
    data = compact(slow_closeup(4))
    data["beats"][1], data["beats"][2] = data["beats"][2], data["beats"][1]
    filled, _ = fill_derived(data, ctx("slow_closeup"))
    with pytest.raises(ValidationError) as excinfo:
        validate(filled, "slow_closeup")
    assert "slow_closeup beats must follow" in errors_of(excinfo)


def test_a_single_beat_still_fails_the_beat_count() -> None:
    data = compact(slow_closeup(4))
    data["beats"] = [{"role": "hook", "clips": 6, "description": "all in one"}]
    filled, _ = fill_derived(data, ctx("slow_closeup"))
    with pytest.raises(ValidationError) as excinfo:
        validate(filled, "slow_closeup")
    assert "beats" in {str(part) for e in excinfo.value.errors() for part in e["loc"]}
    assert "at least 2" in errors_of(excinfo)


# ---- a beat that names a scene outside the clips: code removes the reference (K3) -------------


def test_a_beat_scene_outside_the_clips_is_removed_before_validation() -> None:
    full = story()
    index = next(i for i, b in enumerate(full["beats"]) if len(b["scene_ids"]) >= 2)
    full["beats"][index]["scene_ids"] = ["scene-outside", *full["beats"][index]["scene_ids"]]
    filled, notes = fill(full)
    assert "scene-outside" not in filled["beats"][index]["scene_ids"]
    assert len(notes) == 1 and "scene-outside" in notes[0] and "removed" in notes[0]
    validate(filled, "story")


def test_a_beat_whose_scenes_are_all_outside_the_clips_is_left_for_the_repair() -> None:
    full = story()
    full["beats"][2]["scene_ids"] = ["scene-outside"]
    filled, notes = fill(full)
    assert filled["beats"][2]["scene_ids"] == ["scene-outside"]
    assert len(notes) == 1 and "left for the repair" in notes[0]
    with pytest.raises(ValidationError) as excinfo:
        validate(filled, "story")
    assert "'scene-outside' that is not a clip" in errors_of(excinfo)


def test_the_refusal_of_a_beat_scene_outside_the_clips_lists_the_valid_scene_ids() -> None:
    full = story()
    clips = [clip["scene_id"] for clip in full["timeline"]["tracks"]["video"]]
    full["beats"][2]["scene_ids"] = [*full["beats"][2]["scene_ids"], "scene-outside"]
    with pytest.raises(ValidationError) as excinfo:
        validate(full, "story")
    message = errors_of(excinfo)
    assert "'scene-outside' that is not a clip" in message
    assert "valid scene_ids" in message and ", ".join(clips) in message


# ---- a beat that names a PANEL scene: mapped to the clip that shows it (P6-fix) ----------------


def with_polaroid(full: dict[str, Any]) -> tuple[dict[str, Any], int, str, str]:
    """The story answer with a polaroid on a clip: (answer, beat index, clip scene, panel scene)."""
    video = full["timeline"]["tracks"]["video"]
    used = {clip["scene_id"] for clip in video}
    spare = [scene_id for scene_id in SCENES if scene_id not in used][:2]
    clip = video[2]
    length = clip["source_out_ms"] - clip["source_in_ms"]
    clip["layout"] = "polaroid"
    clip["panels"] = [
        {
            "scene_id": scene_id,
            "source_in_ms": SCENES[scene_id].start_ms,
            "source_out_ms": SCENES[scene_id].start_ms + length,
        }
        for scene_id in spare
    ]
    index = next(i for i, b in enumerate(full["beats"]) if clip["scene_id"] in b["scene_ids"])
    return full, index, clip["scene_id"], spare[0]


def test_a_beat_that_names_a_panel_scene_is_mapped_to_the_clip_that_shows_it() -> None:
    full, index, parent, panel_scene = with_polaroid(story())
    beat = full["beats"][index]
    beat["scene_ids"] = [panel_scene, *beat["scene_ids"]]  # the panel first, then the clip itself
    filled, notes = fill(full)
    assert filled["beats"][index]["scene_ids"] == [
        parent,
        *[s for s in beat["scene_ids"] if s not in (panel_scene, parent)],
    ]
    assert len(notes) == 1 and panel_scene in notes[0] and parent in notes[0]
    assert "panel" in notes[0]
    validate(filled, "story")  # nothing left for the AI repair


def test_a_beat_with_only_a_panel_scene_becomes_its_clip_not_a_repair() -> None:
    full, index, parent, panel_scene = with_polaroid(story())
    beat = full["beats"][index]
    beat["scene_ids"] = [panel_scene if s == parent else s for s in beat["scene_ids"]]
    filled, notes = fill(full)
    assert filled["beats"][index]["scene_ids"] == [
        parent if s == panel_scene else s for s in beat["scene_ids"]
    ]
    assert len(notes) == 1 and "panel" in notes[0]
    validate(filled, "story")


def test_a_panel_scene_listed_twice_in_a_beat_is_counted_once() -> None:
    full, index, parent, panel_scene = with_polaroid(story())
    other = next(
        p for p in full["timeline"]["tracks"]["video"][2]["panels"] if p["scene_id"] != panel_scene
    )
    beat = full["beats"][index]
    beat["scene_ids"] = [
        x
        for s in beat["scene_ids"]
        for x in ([panel_scene, other["scene_id"]] if s == parent else [s])
    ]
    filled, notes = fill(full)
    assert filled["beats"][index]["scene_ids"] == [
        parent if s == panel_scene else s for s in beat["scene_ids"] if s != other["scene_id"]
    ]
    assert all("panel" in note for note in notes)
    validate(filled, "story")


# ---- a scene id copied with one wrong character (P6-idfix): fixed when exactly one shortlist
# scene is one edit away; two or none are left for the validator --------------------------------

SLIP_NOTE = "đã sửa mã cảnh chép sai"


def story_on_two_digit_scenes() -> dict[str, Any]:
    """The story answer on the shortlist scenes scene-10 .. scene-16. Two digits on purpose: the
    slip 'scene-12q' then has exactly one shortlist scene one edit away ('scene-12')."""
    count = len(FORMAT_PLANS["story"])
    ids = [f"scene-{number}" for number in range(10, 10 + count)]
    return build_draft(FORMATS["story"].pillars[0], SCENES, scene_ids=ids, video_format="story")


def slip_in(
    data: dict[str, Any], right: str, wrong: str, *, clips: bool = True, beats: bool = True
) -> None:
    """The planner wrote `wrong` where it meant `right`: in the clips and/or the beats."""
    if clips:
        for clip in data["timeline"]["tracks"]["video"]:
            if clip["scene_id"] == right:
                clip["scene_id"] = wrong
    if beats:
        for beat in data["beats"]:
            beat["scene_ids"] = [wrong if scene == right else scene for scene in beat["scene_ids"]]


def test_correct_scene_ids_are_never_changed() -> None:
    full = story_on_two_digit_scenes()
    assert fill(full) == (full, [])
    validate(full, "story")


def test_a_slipped_clip_scene_id_is_fixed_when_one_shortlist_scene_is_one_edit_away() -> None:
    full = story_on_two_digit_scenes()
    slip_in(full, "scene-12", "scene-12q", beats=False)
    filled, notes = fill(full)
    assert filled["timeline"]["tracks"]["video"][2]["scene_id"] == "scene-12"
    assert len(notes) == 1 and "scene-12q" in notes[0] and "'scene-12'" in notes[0]
    assert SLIP_NOTE in notes[0]
    validate(filled, "story")


def test_a_slipped_beat_scene_id_is_fixed_too() -> None:
    full = story_on_two_digit_scenes()
    slip_in(full, "scene-12", "scene-12q", clips=False)
    filled, notes = fill(full)
    assert all("scene-12q" not in beat["scene_ids"] for beat in filled["beats"])
    assert len(notes) == 1 and SLIP_NOTE in notes[0]
    validate(filled, "story")


def test_a_slipped_panel_scene_id_is_fixed() -> None:
    full = story_on_two_digit_scenes()
    clip = full["timeline"]["tracks"]["video"][2]
    length = clip["source_out_ms"] - clip["source_in_ms"]
    start = SCENES["scene-21"].start_ms
    clip["layout"] = "polaroid"
    clip["panels"] = [
        {"scene_id": "scene-21q", "source_in_ms": start, "source_out_ms": start + length}
    ]
    filled, notes = fill(full)
    assert filled["timeline"]["tracks"]["video"][2]["panels"][0]["scene_id"] == "scene-21"
    assert len(notes) == 1 and SLIP_NOTE in notes[0]


def test_a_slipped_claim_citation_is_fixed() -> None:
    full = story_on_two_digit_scenes()
    full["timeline"]["claims"] = dish_claims([("scene-12", "Cá kho tộ")])
    citation = full["timeline"]["claims"][0]["evidence"][0]
    assert citation["kind"] == "scene_text"
    citation["ref"] = "scene-12q"
    filled, notes = fill(full)
    assert filled["timeline"]["claims"][0]["evidence"][0]["ref"] == "scene-12"
    assert len(notes) == 1 and SLIP_NOTE in notes[0]


def test_a_slip_with_two_shortlist_candidates_is_left_for_the_validator() -> None:
    full = story_on_two_digit_scenes()
    slip_in(full, "scene-12", "scene-1q")  # scene-10 .. scene-19 are all one edit away
    filled, notes = fill(full)
    assert filled["timeline"]["tracks"]["video"][2]["scene_id"] == "scene-1q"
    assert notes == []
    with pytest.raises(ValidationError) as excinfo:
        validate(filled, "story")
    assert "scene-1q" in errors_of(excinfo)


def test_a_slip_with_no_shortlist_candidate_is_left_for_the_validator() -> None:
    full = story_on_two_digit_scenes()
    slip_in(full, "scene-12", "scene-qq")
    filled, notes = fill(full)
    assert filled["timeline"]["tracks"]["video"][2]["scene_id"] == "scene-qq"
    assert notes == []
