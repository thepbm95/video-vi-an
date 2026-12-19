"""Text times against the scene changes (K2fix-textedge): a text does not come up inside a change
and does not run over the cut into an animated scene."""

from functools import partial
from typing import Any

import pytest
from tests.helpers.planning import make_bounds
from tests.helpers.timelines import make_effect_draft

from vian_studio.planning.display_text import is_display_safe
from vian_studio.planning.effects import apply_house_rules, reading_ms
from vian_studio.planning.formats import FORMATS
from vian_studio.planning.revise_batch import BatchKeep, feedback_overridden
from vian_studio.planning.schemas import TextOverlay, VideoClip
from vian_studio.planning.text_timing import (
    CUT_MARGIN_MS,
    TEXT_AFTER_MARGIN_MS,
    apply_text_timing,
    retime_texts,
    scene_joins,
)
from vian_studio.planning.timeline_edit import fix_message

DISSOLVE = 300
# These tests pin the mechanics of a 300 ms overlap (what a dissolve was): the long dissolve has
# its own tests (tests/unit/rendering/test_long_dissolve.py).
retime_texts = partial(retime_texts, long_dissolve_ms=DISSOLVE)
scene_joins = partial(scene_joins, long_dissolve_ms=DISSOLVE)
apply_house_rules = partial(apply_house_rules, long_dissolve_ms=DISSOLVE)
TEN_WORDS = "một hai ba bốn năm sáu bảy tám chín mười"
FOUR_WORDS = "Bạn chọn món nào"


def clip(
    scene: str,
    length: int,
    transition: str = "cut",
    *,
    t3d: str | None = None,
    layout: str = "single",
) -> VideoClip:
    """A clip with only the fields the timing reads (no planning context is needed)."""
    return VideoClip.model_construct(
        scene_id=scene,
        source_in_ms=0,
        source_out_ms=length,
        transition_out=transition,
        transition_3d=t3d,
        layout=layout,
    )


def text(
    words: str, start: int, end: int, *, origin: str | None = None, style: str = "body"
) -> TextOverlay:
    return TextOverlay(text=words, start_ms=start, end_ms=end, style=style, origin=origin)  # type: ignore[arg-type]


def times(texts: list[TextOverlay]) -> list[tuple[int, int]]:
    return [(t.start_ms, t.end_ms) for t in texts]


def run(
    clips: list[VideoClip], texts: list[TextOverlay], **kwargs: Any
) -> tuple[list[TextOverlay], list[str]]:
    return retime_texts(clips, texts, FORMATS["story"], dissolve_ms=DISSOLVE, **kwargs)


FOUR = [clip(f"s{i}", 3000, "dissolve") for i in range(3)] + [clip("s3", 3000)]


# ------------------------------------------------------------------ a text inside a change
def test_a_text_that_starts_inside_an_xfade_comes_up_after_it() -> None:
    # clip 1 starts at 3000; the dissolve into it overlaps 300 ms (the renderer's own join)
    joins = scene_joins(FOUR, DISSOLVE)
    assert [(j.at, j.lo, j.hi, j.overlap) for j in joins[:1]] == [(3000, 3000, 3300, 300)]
    texts, fixes = run(FOUR, [text(FOUR_WORDS, 3000, 6000)])
    assert times(texts) == [(3000 + 300 + TEXT_AFTER_MARGIN_MS, 6000)]
    assert fixes == ["text_after_transition:overlay_0"]


def test_a_hard_cut_has_no_change_and_the_texts_stay_the_same_objects() -> None:
    clips = [clip("a", 3000), clip("b", 3000), clip("c", 3000)]
    texts = [text(FOUR_WORDS, 3000, 6000)]
    found, fixes = run(clips, texts)
    assert fixes == []
    assert found == texts


def test_a_text_that_starts_after_the_change_or_in_the_first_clip_is_left_alone() -> None:
    texts = [text(FOUR_WORDS, 0, 2500), text(FOUR_WORDS, 3400, 6000), text(FOUR_WORDS, 3299, 3300)]
    found, fixes = run(FOUR, texts[:2])
    assert fixes == []
    assert times(found) == times(texts[:2])


def test_it_is_steady_a_second_run_changes_nothing() -> None:
    first, _ = run(FOUR, [text(FOUR_WORDS, 3000, 6000), text(FOUR_WORDS, 6000, 9000)])
    again, fixes = run(FOUR, first)
    assert fixes == []
    assert again == first


def test_a_text_cut_short_by_the_move_ends_later_to_keep_its_reading_time() -> None:
    # ten words need 3 s; it had 1.2 s only, so it keeps what it had (min of the two): 1.2 s
    short = text(TEN_WORDS, 3000, 4200)
    found, fixes = run(FOUR, [short])
    assert fixes == ["text_after_transition:overlay_0"]
    assert found[0].start_ms == 3400
    assert found[0].end_ms - found[0].start_ms >= 1200
    # one that had its reading time keeps it: the end moves out by what the start gave up
    full = text(TEN_WORDS, 3000, 6000)
    found, _ = run(FOUR, [full])
    assert found[0].end_ms == 6400 or found[0].end_ms - found[0].start_ms >= reading_ms(TEN_WORDS)


def test_a_text_that_cannot_keep_its_time_stays_and_says_so() -> None:
    # the next text in the same place starts at 4300: 3400-4300 is 900 ms, it needs 1200
    texts = [text(TEN_WORDS, 3000, 4200), text(FOUR_WORDS, 4300, 6000)]
    found, fixes = run(FOUR, texts)
    assert fixes == ["text_after_transition_kept:overlay_0"]
    assert found == texts


def test_a_text_a_person_made_is_never_moved_only_warned_about() -> None:
    mine = text(FOUR_WORDS, 3000, 6000, origin="user")
    found, fixes = run(FOUR, [mine])
    assert fixes == ["text_after_transition_kept:overlay_0"]
    assert found == [mine]


def test_the_move_stays_inside_the_clip_it_belongs_to() -> None:
    clips = [clip("a", 3000, "dissolve"), clip("b", 150, "dissolve"), clip("c", 3000)]
    # clip b is 150 ms long: its change ends at 3075 and the margin is past the clip's end
    found, fixes = run(clips, [text(FOUR_WORDS, 3000, 3300)])
    assert fixes == ["text_after_transition_kept:overlay_0"]
    assert times(found) == [(3000, 3300)]


# ------------------------------------------------------------------ 3D transitions
def test_a_3d_transition_is_the_renderers_own_window_not_a_new_constant() -> None:
    clips = [clip("a", 4000, "dissolve", t3d="ink-bleed"), clip("b", 4000), clip("c", 4000)]
    (join, _) = scene_joins(clips, DISSOLVE)
    assert join.overlap == 1200  # threejs TRANSITION_TIMING['ink-bleed'].overlap_ms
    assert join.lo < join.at  # the lead-in comes before B's first frame
    assert join.hi >= join.at + join.overlap
    found, fixes = run(clips, [text(FOUR_WORDS, 4000, 8000)])
    assert fixes == ["text_after_transition:overlay_0"]
    assert found[0].start_ms == join.hi + TEXT_AFTER_MARGIN_MS
    assert found[0].start_ms >= 4000 + 1200 + TEXT_AFTER_MARGIN_MS


def test_a_3d_transition_without_room_is_the_clips_own_join() -> None:
    # 1 s clips cannot overlap 700 ms (half of a clip is 500): the render draws the dissolve
    clips = [clip("a", 1000, "dissolve", t3d="ink-bleed"), clip("b", 1000), clip("c", 1000)]
    (join, _) = scene_joins(clips, DISSOLVE)
    assert (join.lo, join.hi, join.overlap) == (1000, 1300, 300)


def test_a_3d_transition_into_a_collage_is_not_drawn_so_the_plain_join_counts() -> None:
    clips = [
        clip("a", 4000, "dissolve", t3d="swirl"),
        clip("b", 4000, layout="split2"),
        clip("c", 4000),
    ]
    (join, _) = scene_joins(clips, DISSOLVE)
    assert (join.lo, join.overlap) == (4000, 300)


# ------------------------------------------------------------------ the cut into an animated scene
CARD = [clip("a", 6000), clip("b", 6000), clip("card", 3000)]


def test_a_text_does_not_run_over_the_cut_into_an_animated_scene() -> None:
    found, fixes = run(CARD, [text(TEN_WORDS, 8000, 13_000)], animated_scenes={"card"})
    assert times(found) == [(8000, 12_000 - CUT_MARGIN_MS)]
    assert fixes == ["text_before_cut:overlay_0"]


def test_the_same_text_into_an_ordinary_scene_is_left_to_run() -> None:
    texts = [text(TEN_WORDS, 8000, 13_000)]
    found, fixes = run(CARD, texts)
    assert fixes == []
    assert found == texts


def test_a_text_that_would_be_too_short_before_the_cut_stays_and_says_so() -> None:
    texts = [text(TEN_WORDS, 11_000, 13_000)]  # 750 ms are left before the cut, it needs 2000
    found, fixes = run(CARD, texts, animated_scenes={"card"})
    assert fixes == ["text_before_cut_kept:overlay_0"]
    assert found == texts


def test_a_text_too_long_for_the_time_before_the_card_is_cut_at_the_card_and_says_so() -> None:
    # 1750 ms are left before the cut (11 750), the text needs 2000: still gone before the card
    texts = [text(TEN_WORDS, 10_000, 13_000)]
    found, fixes = run(CARD, texts, animated_scenes={"card"})
    assert times(found) == [(10_000, 12_000 - CUT_MARGIN_MS)]
    assert fixes == ["text_before_cut:overlay_0", "text_cut_short:overlay_0"]


def test_the_end_card_cuts_a_text_short_the_same_way() -> None:
    clips = [clip("a", 6000), clip("b", 6000)]
    found, fixes = run(clips, [text(TEN_WORDS, 10_000, 12_500)], end_card=True)
    assert times(found) == [(10_000, 12_000 - CUT_MARGIN_MS)]
    assert fixes == ["text_before_cut:overlay_0", "text_cut_short:overlay_0"]


def test_a_text_ending_inside_an_ordinary_join_is_never_cut_short_by_this() -> None:
    clips = [clip("a", 6000, "dissolve"), clip("b", 6000)]
    found, fixes = run(clips, [text(TEN_WORDS, 5900, 6250)])  # only 250 ms long to begin with
    assert "text_cut_short:overlay_0" not in fixes
    assert found[0].start_ms == 5900


def test_the_real_v3_hook_and_last_text_stay_off_the_cards() -> None:
    """K4 V3: the hook (0-3600) ran into the name card at 2167, the last text (20635-22735) over
    the address card at 21885. The texts are too long for the time before the card, yet neither
    is drawn on a card."""
    clips = [
        clip("open", 2167, "dissolve"),
        clip("name", 2900),
        clip("b", 2500),
        clip("c", 1917),
        clip("d", 1250),
        clip("address", 3000),
    ]
    sizes = [c.source_out_ms for c in clips]
    cut_to_address = sum(sizes[:5]) + 0
    hook = text(
        "Niêu thịt kho trứng cút, vị cơm nhà nhiều người vẫn nhớ", 0, 3600, style="hook_primary"
    )
    last = text(
        "Bát cơm nhà, thấy lòng an yên", cut_to_address - 1250, cut_to_address + 850, style="body"
    )
    found, fixes = run(clips, [hook, last], animated_scenes={"name", "address"}, end_card=True)
    assert found[0].end_ms <= 2167 - CUT_MARGIN_MS
    assert found[1].end_ms <= cut_to_address - CUT_MARGIN_MS
    assert found[1].start_ms == cut_to_address - 1250
    assert "text_before_cut_kept:overlay_0" not in fixes
    assert "text_before_cut_kept:overlay_1" not in fixes
    assert {"text_cut_short:overlay_0", "text_cut_short:overlay_1"} <= set(fixes)


def test_a_text_that_ends_at_the_cut_is_not_touched() -> None:
    texts = [text(TEN_WORDS, 9000, 12_000)]
    found, fixes = run(CARD, texts, animated_scenes={"card"})
    assert (found, fixes) == (texts, [])


def test_a_text_a_person_made_that_runs_over_the_cut_is_only_warned_about() -> None:
    mine = text(TEN_WORDS, 8000, 13_000, origin="user")
    found, fixes = run(CARD, [mine], animated_scenes={"card"})
    assert (found, fixes) == ([mine], ["text_before_cut_kept:overlay_0"])


def test_a_text_ending_deep_in_the_join_into_an_ordinary_scene_stops_at_half_of_it() -> None:
    clips = [clip("a", 6000, "dissolve"), clip("b", 6000)]
    # the join overlaps 300 ms: a text may stay 150 ms past the cut
    found, fixes = run(clips, [text(TEN_WORDS, 3000, 6250)])
    assert times(found) == [(3000, 6150)]
    assert fixes == ["text_before_cut:overlay_0"]
    inside, none = run(clips, [text(TEN_WORDS, 3000, 6100)])
    assert none == [] and times(inside) == [(3000, 6100)]
    past, none = run(clips, [text(TEN_WORDS, 3000, 7000)])  # it spans the join: not this rule
    assert none == [] and times(past) == [(3000, 7000)]


def test_the_end_card_is_a_cut_too() -> None:
    clips = [clip("a", 6000), clip("b", 6000)]
    found, fixes = run(clips, [text(TEN_WORDS, 8000, 12_500)], end_card=True)
    assert times(found) == [(8000, 12_000 - CUT_MARGIN_MS)]
    assert fixes == ["text_before_cut:overlay_0"]


# ------------------------------------------------------------------ through the house rules
SCENES = make_bounds(40, length_ms=6000)


def draft(*transitions: str) -> Any:
    def edit(raw: dict[str, Any]) -> None:
        clips = raw["timeline"]["tracks"]["video"]
        for index, kind in enumerate(transitions):
            clips[index]["transition_out"] = kind
        clips[0]["motion"] = "zoom_in"

    return make_effect_draft(SCENES, edit, video_format="slow_closeup")


def starts(timeline: Any) -> list[int]:
    tin = [0]
    for item in timeline.tracks.video:
        tin.append(tin[-1] + item.duration_ms)
    return tin


def test_the_house_rules_move_the_text_that_starts_inside_a_dissolve() -> None:
    base = draft("cut", "cut", "cut", "cut", "cut", "cut")
    tin = starts(base.timeline)
    overlay = TextOverlay(text=FOUR_WORDS, start_ms=tin[2], end_ms=tin[2] + 2000, style="body")
    plain = base.timeline.model_copy(
        update={"tracks": base.timeline.tracks.model_copy(update={"text": [overlay]})}
    )
    changed = plain.model_copy(
        update={
            "tracks": plain.tracks.model_copy(
                update={
                    "video": [
                        c.model_copy(update={"transition_out": "dissolve" if i == 1 else "cut"})
                        for i, c in enumerate(plain.tracks.video)
                    ]
                }
            )
        }
    )
    fixed, fixes = apply_house_rules(changed, FORMATS["slow_closeup"])
    assert "text_after_transition:overlay_0" in fixes
    assert fixed.tracks.text[0].start_ms == tin[2] + DISSOLVE + TEXT_AFTER_MARGIN_MS
    # nothing to move: the timeline comes back as it was, byte for byte
    again, fixes_again = apply_house_rules(fixed, FORMATS["slow_closeup"])
    assert fixes_again == []
    assert again.model_dump_json() == fixed.model_dump_json()


def test_the_house_rules_read_the_dissolve_and_fps_they_are_given() -> None:
    base = draft("cut", "cut", "cut", "cut", "cut", "cut").timeline
    tin = starts(base)
    overlay = TextOverlay(text=FOUR_WORDS, start_ms=tin[2], end_ms=tin[2] + 2000, style="body")
    video = [
        c.model_copy(update={"transition_out": "dissolve" if i == 1 else "cut"})
        for i, c in enumerate(base.tracks.video)
    ]
    timeline = base.model_copy(
        update={"tracks": base.tracks.model_copy(update={"video": video, "text": [overlay]})}
    )
    fixed, _ = apply_house_rules(
        timeline, FORMATS["slow_closeup"], dissolve_ms=600, long_dissolve_ms=600, fps=25
    )
    assert fixed.tracks.text[0].start_ms == tin[2] + 600 + TEXT_AFTER_MARGIN_MS
    default, _ = apply_house_rules(timeline, FORMATS["slow_closeup"])
    assert default.tracks.text[0].start_ms == tin[2] + DISSOLVE + TEXT_AFTER_MARGIN_MS


def test_a_move_that_would_run_over_the_cut_is_undone_whole() -> None:
    # 3000-3900 moved to 3400 would end at 4300, past the cut into the animated card at 4000;
    # held to 3750 it would be 350 ms of the 900 it needs: the text stays exactly as it was
    clips = [clip("a", 3000, "dissolve"), clip("b", 1000), clip("card", 3000)]
    texts = [text(FOUR_WORDS, 3000, 3900)]
    found, fixes = run(clips, texts, animated_scenes={"card"})
    assert fixes == ["text_after_transition_kept:overlay_0"]
    assert found == texts


def test_a_move_the_cut_leaves_too_little_for_is_undone_whole() -> None:
    clips = [clip("a", 3000, "dissolve"), clip("b", 1500), clip("card", 3000)]
    found, fixes = run(clips, [text(FOUR_WORDS, 3000, 4400)], animated_scenes={"card"})
    # cut at 4500: it may last until 4250; 3400-4250 is 850 of the 1200 it needs -> undone
    assert fixes == ["text_after_transition_kept:overlay_0"]
    assert times(found) == [(3000, 4400)]
    found, fixes = run(clips, [text(FOUR_WORDS, 3000, 4800)], animated_scenes={"card"})
    # 3400-4250 is 850 < 1200: undone, and the old 3000-4800 still runs over the cut: warned
    assert fixes == ["text_after_transition_kept:overlay_0", "text_before_cut:overlay_0"]
    assert times(found) == [(3000, 4250)]


def test_a_timeline_with_no_change_inside_a_text_dumps_as_before() -> None:
    base = draft("cut", "cut", "cut", "cut", "cut", "cut").timeline
    same, fixes = apply_text_timing(base, FORMATS["slow_closeup"])
    assert fixes == [] and same is base


# ------------------------------------------------------------------ two texts in one place
SIX_WORDS = "Giữ nóng trên bếp ngay tại bàn"  # seven: 2.1 s to read
LONG_ASK = "Bạn chấm mắm tôm hay nước chấm chua ngọt"


def never_overlap(texts: list[TextOverlay]) -> bool:
    ordered = sorted(texts, key=lambda t: t.start_ms)
    return all(a.end_ms <= b.start_ms for a, b in zip(ordered, ordered[1:], strict=False))


def test_a_move_does_not_stretch_a_text_over_one_that_starts_before_the_new_start() -> None:
    # A starts inside the dissolve into clip 1 (12000) and moves to 12400; B (same place) starts
    # at 12350, between the old and the new start: A may not run on past it
    clips = [clip("a", 12_000, "dissolve"), clip("b", 6000)]
    texts = [text(SIX_WORDS, 12_000, 12_800), text(LONG_ASK, 12_350, 15_000)]
    found, _ = run(clips, texts)
    assert never_overlap(found)


def test_two_texts_in_one_place_never_share_a_second_the_earlier_is_cut_short() -> None:
    clips = [clip("a", 6000), clip("b", 6000)]
    found, fixes = run(clips, [text(FOUR_WORDS, 7000, 9000), text(FOUR_WORDS, 8300, 10_000)])
    assert times(found) == [(7000, 8200), (8300, 10_000)]
    assert fixes == ["text_overlap_trimmed:overlay_0"]


def test_when_the_earlier_would_be_too_short_the_later_starts_after_it() -> None:
    clips = [clip("a", 6000), clip("b", 6000)]
    texts = [text(SIX_WORDS, 7000, 9100), text(FOUR_WORDS, 7500, 10_500)]
    found, fixes = run(clips, texts)  # 500 ms left of 2100 it needs: the later one waits
    assert times(found) == [(7000, 9100), (9200, 10_500)]
    assert fixes == ["text_overlap_moved:overlay_1"]


def test_texts_in_one_place_that_cannot_both_keep_their_time_are_warned_about() -> None:
    clips = [clip("a", 6000), clip("b", 6000)]
    # a third text right after leaves the later one no room to start where the first ends
    texts = [
        text(SIX_WORDS, 7000, 9100),
        text(FOUR_WORDS, 7500, 9500),
        text(FOUR_WORDS, 9600, 11_000),
    ]
    found, fixes = run(clips, texts)
    assert fixes == ["text_overlap_kept:overlay_1"]
    assert found == texts


def test_a_users_text_is_not_cut_for_another_the_other_one_gives_way() -> None:
    clips = [clip("a", 6000), clip("b", 6000)]
    mine = text(SIX_WORDS, 7000, 9100, origin="user")
    found, fixes = run(clips, [mine, text(FOUR_WORDS, 7500, 10_000)])
    assert found[0] == mine
    assert found[1].start_ms == 9200 and found[1].end_ms - 9200 >= 1200
    assert fixes == ["text_overlap_moved:overlay_1"]


def test_texts_in_different_places_do_not_share_a_second() -> None:
    clips = [clip("a", 6000), clip("b", 6000)]
    top = TextOverlay(text=FOUR_WORDS, start_ms=8000, end_ms=10_000, style="body", position="top")
    texts = [text(FOUR_WORDS, 7000, 9000), top]
    found, fixes = run(clips, texts)
    assert times(found) == [(7000, 9000), (9100, 10_300)]
    assert fixes == ["text_overlap_moved:overlay_1"]


def test_hook_and_body_in_different_places_overlap_trims_the_hook() -> None:
    clips = [clip("a", 6000), clip("b", 6000)]
    hook = TextOverlay(
        text=FOUR_WORDS, start_ms=0, end_ms=3300, style="hook_primary", position="top"
    )
    body = TextOverlay(text=FOUR_WORDS, start_ms=2900, end_ms=4900, style="body", position="bottom")
    found, fixes = run(clips, [hook, body])
    assert times(found) == [(0, 2800), (2900, 4900)]
    assert fixes == ["text_overlap_trimmed:overlay_0"]


def test_body_and_cta_starting_together_are_separated_with_100ms_gap() -> None:
    clips = [clip("a", 6000), clip("b", 6000)]
    body = TextOverlay(text=FOUR_WORDS, start_ms=5000, end_ms=7000, style="body", position="middle")
    cta = TextOverlay(text=FOUR_WORDS, start_ms=5000, end_ms=7000, style="cta", position="bottom")
    found, fixes = run(clips, [body, cta])
    assert times(found) == [(5000, 7000), (7100, 8300)]
    assert fixes == ["text_overlap_moved:overlay_1"]


def test_overlapping_texts_with_no_room_to_separate_are_warned_and_kept() -> None:
    clips = [clip("a", 6000), clip("b", 2500)]
    body = TextOverlay(text=SIX_WORDS, start_ms=6000, end_ms=8500, style="body", position="middle")
    cta = TextOverlay(text=SIX_WORDS, start_ms=6000, end_ms=8500, style="cta", position="bottom")
    found, fixes = run(clips, [body, cta])
    assert found == [body, cta]
    assert fixes == ["text_overlap_kept:overlay_1"]


def test_two_user_texts_in_different_places_that_overlap_are_only_warned_about() -> None:
    clips = [clip("a", 6000), clip("b", 6000)]
    hook = TextOverlay(
        text=FOUR_WORDS,
        start_ms=0,
        end_ms=3300,
        style="hook_primary",
        position="top",
        origin="user",
    )
    body = TextOverlay(
        text=FOUR_WORDS,
        start_ms=2900,
        end_ms=4900,
        style="body",
        position="bottom",
        origin="user",
    )
    found, fixes = run(clips, [hook, body])
    assert found == [hook, body]
    assert fixes == ["text_overlap_kept:overlay_1"]


# ------------------------------------------------------------------ the words staff read
@pytest.mark.parametrize(
    "code",
    [
        "text_after_transition:overlay_1",
        "text_before_cut:overlay_1",
        "text_after_transition_kept:overlay_1",
        "text_before_cut_kept:overlay_1",
        "text_overlap_moved:overlay_1",
        "text_overlap_kept:overlay_1",
    ],
)
def test_every_code_has_words_for_staff(code: str) -> None:
    message = fix_message(code)
    assert message.startswith("Chữ số 2")
    assert is_display_safe(message)


def test_a_warning_code_does_not_count_as_a_rule_that_changed_the_text() -> None:
    from types import SimpleNamespace

    def timeline(*words: str) -> Any:
        found = [SimpleNamespace(text=w, start_ms=0, end_ms=1000) for w in words]
        return SimpleNamespace(tracks=SimpleNamespace(text=found))

    previous = {"tracks": {"text": [{"text": "a", "start_ms": 0, "end_ms": 1000}]}}
    keep = BatchKeep(previous, frozenset(), marks=((500, "tắt sớm"),))
    answer = timeline("Chữ mới")
    moved = feedback_overridden(
        answer, timeline("Chữ mới"), ["text_after_transition:overlay_0"], keep, {0: 0}
    )
    kept = feedback_overridden(
        answer, timeline("Chữ mới"), ["text_after_transition_kept:overlay_0"], keep, {0: 0}
    )
    assert len(moved) == 1 and is_display_safe(moved[0].message)
    assert kept == []


def test_slow_closeup_with_end_card_keeps_ai_text_before_the_end_card() -> None:
    plan = (
        ("hook", 4000),
        *(("detail", 4000),) * 6,
        ("resolution", 3500),
        ("resolution", 3500),
    )
    base = make_effect_draft(
        SCENES,
        lambda raw: raw["timeline"].update(end_card=True),
        video_format="slow_closeup",
        plan=plan,
    ).timeline
    assert base.duration_ms == 35_000
    over = base.tracks.text[-1].model_copy(
        update={"start_ms": 33_000, "end_ms": 36_000, "origin": "ai"}
    )
    with_over = base.model_copy(
        update={"tracks": base.tracks.model_copy(update={"text": [*base.tracks.text[:-1], over]})}
    )
    fixed, fixes = apply_house_rules(with_over, FORMATS["slow_closeup"])
    assert fixed.tracks.text[-1].end_ms <= 35_000 - CUT_MARGIN_MS
    assert "text_before_cut:overlay_1" in fixes
