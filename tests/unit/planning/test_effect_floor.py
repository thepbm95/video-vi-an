"""Effects are visible in every draft (owner 2026-11-07: "chưa thấy ốp hiệu ứng"): what Claude
leaves plain gets the format's own gentle effect; what Claude chose is kept."""

from dataclasses import replace
from typing import Any

import pytest
from tests.helpers.planning import build_draft, dish_claims, make_bounds
from tests.helpers.timelines import NEUTRAL_MENU_TERMS, verified_checker

from vian_studio.planning.effects import (
    MIN_MOTION_MS,
    MIN_MOVING_CLIPS,
    MOVING_SHARE,
    apply_effect_floor,
)
from vian_studio.planning.formats import FORMATS, VideoFormat
from vian_studio.planning.schemas import (
    PlanningContext,
    Timeline,
    TimelineDraft,
    validate_output,
)

SCENES = make_bounds(24, length_ms=6000)


def ctx(video_format: str, pillar: str) -> PlanningContext:
    return PlanningContext(
        pillar=pillar,
        concept_id="concept-1",
        scenes=SCENES,
        evidence_refs=frozenset(f"scene_text:{scene_id}" for scene_id in SCENES),
        dish_checker=verified_checker,
        menu_terms=NEUTRAL_MENU_TERMS,
        video_format=video_format,
    )


def draft(key: str, **kwargs: Any) -> TimelineDraft:
    pillar = FORMATS[key].pillars[0]
    data = build_draft(pillar, SCENES, video_format=key, **kwargs)
    if key == "top3":  # every item beat names a dish (as in test_format_rules)
        items = [beat for beat in data["beats"] if beat["role"] == "item"]
        dishes = ("Cá kho tộ", "Thịt kho tàu", "Canh chua")
        data["timeline"]["claims"] = dish_claims(
            [(beat["scene_ids"][0], dish) for beat, dish in zip(items, dishes, strict=True)]
        )
    return validate_output(TimelineDraft, data, ctx(key, pillar))


def floored(key: str) -> tuple[TimelineDraft, TimelineDraft]:
    before = draft(key)
    after = before.model_copy(
        update={"timeline": apply_effect_floor(before.timeline, FORMATS[key])}
    )
    return before, after


@pytest.mark.parametrize("key", sorted(FORMATS))
def test_every_text_gets_an_animation_the_format_allows(key: str) -> None:
    _, after = floored(key)
    fmt = FORMATS[key]
    for overlay in after.timeline.tracks.text:
        assert overlay.animation != "none", overlay.text
        assert overlay.animation in fmt.text_animations
        assert overlay.animation != "highlight"  # needs a phrase only Claude can pick


def test_the_hook_punches_and_body_text_starts_with_fade_in_a_story() -> None:
    # Renamed with task R3: body text now rotates fade, pop (it used to be fade on every one).
    # This draft has a single body overlay, so it is the first of the rotation: fade.
    _, after = floored("story")
    by_style = {o.style: o.animation for o in after.timeline.tracks.text}
    assert by_style["hook_primary"] == "punch"
    assert all(a == "fade" for s, a in by_style.items() if s != "hook_primary")


# ------------------------------------------------------------------ rotation (task R3)
def _legacy_floor(timeline: Timeline, fmt: VideoFormat) -> Timeline:
    """The floor as it was before task R3 (first allowed value everywhere), kept verbatim as
    the oracle: a format with one allowed motion and one text animation must not change."""
    hook = ("pop", "typewriter", "fade")
    body = ("fade", "pop", "typewriter")
    motions = ("zoom_in", "push_in", "zoom_out")
    texts = []
    for overlay in timeline.tracks.text:
        if overlay.animation == "none":
            preference = hook if overlay.style == "hook_primary" else body
            chosen = next((v for v in preference if v in fmt.text_animations), None)
            if chosen is not None:
                overlay = overlay.model_copy(update={"animation": chosen})
        texts.append(overlay)
    clips = list(timeline.tracks.video)
    motion = next((v for v in motions if v in fmt.motions), None)
    if motion is not None:
        single = [c for c in clips if c.layout == "single"]
        target = max(MIN_MOVING_CLIPS, round(len(single) * MOVING_SHARE))
        moving = sum(1 for c in single if c.motion != "none")
        candidates = sorted(
            (
                i
                for i, c in enumerate(clips)
                if c.layout == "single" and c.motion == "none" and c.duration_ms >= MIN_MOTION_MS
            ),
            key=lambda i: (-clips[i].duration_ms, i),
        )
        for i in candidates[: max(0, target - moving)]:
            clips[i] = clips[i].model_copy(update={"motion": motion})
    tracks = timeline.tracks.model_copy(update={"text": texts, "video": clips})
    return timeline.model_copy(update={"tracks": tracks})


def _with_text(timeline: Timeline, count: int) -> Timeline:
    """`timeline` with its hook plus `count` plain body overlays (copies of its last overlay)."""
    texts = list(timeline.tracks.text)
    extra = [
        texts[-1].model_copy(update={"text": f"Chữ {n}", "style": "cta"}) for n in range(count)
    ]
    tracks = timeline.tracks.model_copy(update={"text": [texts[0], *extra]})
    return timeline.model_copy(update={"tracks": tracks})


def test_a_story_rotates_zoom_in_zoom_out_pan_right_on_the_same_clips_as_before() -> None:
    before = draft("story").timeline
    after = apply_effect_floor(before, FORMATS["story"])
    old = _legacy_floor(before, FORMATS["story"])
    moved = [i for i, c in enumerate(after.tracks.video) if c.motion != "none"]
    assert moved == [i for i, c in enumerate(old.tracks.video) if c.motion != "none"]
    assert len(moved) == 3
    # Task X6: the floor's rotation gained the pans, so the third clip now pans (was zoom_in).
    assert [after.tracks.video[i].motion for i in moved] == ["zoom_in", "zoom_out", "pan_right"]


@pytest.mark.parametrize("key", ["story", "top3", "guest_pov"])
def test_the_widened_formats_allow_zoom_out_and_still_zoom_in(key: str) -> None:
    assert {"zoom_in", "zoom_out"} <= FORMATS[key].motions
    after = apply_effect_floor(draft(key).timeline, FORMATS[key])
    motions = [c.motion for c in after.tracks.video if c.motion != "none"]
    assert motions[:2] == ["zoom_in", "zoom_out"]


def test_a_motion_claude_chose_is_kept_and_does_not_advance_the_rotation() -> None:
    before = draft("story").timeline
    clips = list(before.tracks.video)
    clips[0] = clips[0].model_copy(update={"motion": "zoom_in"})
    timeline = before.model_copy(
        update={"tracks": before.tracks.model_copy(update={"video": clips})}
    )
    after = apply_effect_floor(timeline, FORMATS["story"])
    assert after.tracks.video[0].motion == "zoom_in"
    # 7 single clips -> 3 should move, one already does: two more get zoom_in then zoom_out.
    added = [c.motion for c in after.tracks.video[1:] if c.motion != "none"]
    assert added == ["zoom_in", "zoom_out"]
    old = _legacy_floor(timeline, FORMATS["story"])
    assert [c.motion != "none" for c in after.tracks.video] == [
        c.motion != "none" for c in old.tracks.video
    ]


def test_plain_body_text_rotates_through_the_formats_animations() -> None:
    # story allows pop, fade, wave, slide_in...; the floor rotates fade, pop, slide_in, wave (the
    # others need a phrase, a short line or a reason only Claude has). Task X6: it used to stop
    # after fade, pop, so the third and fourth body texts were fade, pop again.
    timeline = _with_text(draft("story").timeline, 4)
    after = apply_effect_floor(timeline, FORMATS["story"])
    assert [o.animation for o in after.tracks.text] == ["punch", "fade", "pop", "slide_in", "wave"]


def test_text_claude_animated_is_kept_and_does_not_advance_the_rotation() -> None:
    timeline = _with_text(draft("story").timeline, 3)
    texts = list(timeline.tracks.text)
    texts[2] = texts[2].model_copy(update={"animation": "highlight"})
    timeline = timeline.model_copy(
        update={"tracks": timeline.tracks.model_copy(update={"text": texts})}
    )
    after = apply_effect_floor(timeline, FORMATS["story"])
    assert [o.animation for o in after.tracks.text] == ["punch", "fade", "highlight", "pop"]


def test_the_hook_keeps_its_own_preference_and_does_not_advance_the_rotation() -> None:
    timeline = _with_text(draft("story").timeline, 2)
    assert timeline.tracks.text[0].style == "hook_primary"
    after = apply_effect_floor(timeline, FORMATS["story"])
    assert after.tracks.text[0].animation == "punch"  # hook preference
    assert after.tracks.text[1].animation == "fade"  # first of the body rotation, not "pop"


# (floor text animation, floor motion): one value each, as every format had before task X6.
SINGLE_VALUE_FLOORS = [("pop", "zoom_in"), ("fade", "push_in"), ("typewriter", "zoom_out")]


@pytest.mark.parametrize(("animation", "motion"), SINGLE_VALUE_FLOORS)
def test_one_allowed_motion_and_text_animation_gives_the_old_output(
    animation: str, motion: str
) -> None:
    """Pinned against the verbatim pre-R3 function, with several body overlays on purpose.
    Task X6 widened the real formats' floor sets, so none of them has a single floor value any
    more (it used to be fast_montage, kitchen, slow_closeup and space): the property now runs on
    story's timeline with a format reduced to one floor value of each kind, which the oracle
    reads exactly as it read the old formats."""
    fmt = replace(
        FORMATS["story"], text_animations=frozenset({animation}), motions=frozenset({motion})
    )
    timeline = _with_text(draft("story").timeline, 4)
    assert apply_effect_floor(timeline, fmt) == _legacy_floor(timeline, fmt)


@pytest.mark.parametrize("key", ["kitchen", "fast_montage"])
def test_a_format_with_one_floor_motion_moves_the_same_clips_the_same_way_as_before(
    key: str,
) -> None:
    fmt = FORMATS[key]
    assert fmt.motions & {"zoom_in", "push_in", "zoom_out", "pan_left", "pan_right"} == {"push_in"}
    timeline = _with_text(draft(key).timeline, 4)
    assert apply_effect_floor(timeline, fmt).tracks.video == (
        _legacy_floor(timeline, fmt).tracks.video
    )


def test_the_floor_is_a_pure_function_of_its_inputs() -> None:
    timeline = _with_text(draft("story").timeline, 3)
    first = apply_effect_floor(timeline, FORMATS["story"])
    assert apply_effect_floor(timeline, FORMATS["story"]) == first
    assert apply_effect_floor(timeline, FORMATS["story"]) is not timeline


@pytest.mark.parametrize("key", sorted(FORMATS))
def test_several_clips_move_with_the_formats_motion(key: str) -> None:
    before, after = floored(key)
    fmt = FORMATS[key]
    moving = [c for c in after.timeline.tracks.video if c.motion != "none"]
    usable = sorted(fmt.motions - {"spotlight"})
    if not usable:
        assert moving == []
        return
    eligible = [
        c
        for c in before.timeline.tracks.video
        if c.layout == "single" and c.duration_ms >= MIN_MOTION_MS
    ]
    assert len(moving) >= min(3, len(eligible))
    for clip in moving:
        assert clip.motion in usable and clip.layout == "single"
        assert clip.duration_ms >= MIN_MOTION_MS


def test_claudes_own_choices_are_kept() -> None:
    before = draft("story")
    first_text = before.timeline.tracks.text[0].model_copy(update={"animation": "fade"})
    first_clip = before.timeline.tracks.video[0].model_copy(update={"motion": "zoom_in"})
    tracks = before.timeline.tracks.model_copy(
        update={
            "text": [first_text, *before.timeline.tracks.text[1:]],
            "video": [first_clip, *before.timeline.tracks.video[1:]],
        }
    )
    timeline = before.timeline.model_copy(update={"tracks": tracks})
    after = apply_effect_floor(timeline, FORMATS["story"])
    assert after.tracks.text[0].animation == "fade"  # not turned into the default pop
    assert after.tracks.video[0].motion == "zoom_in"


@pytest.mark.parametrize("key", sorted(FORMATS))
def test_the_floored_draft_still_passes_its_format_rules(key: str) -> None:
    before, after = floored(key)
    pillar = FORMATS[key].pillars[0]
    data = {
        "beats": [beat.model_dump(mode="json") for beat in before.beats],
        "timeline": after.timeline.model_dump(mode="json"),
    }
    validate_output(TimelineDraft, data, ctx(key, pillar))


# ------------------------------------------------------------------ the new palette (task X6)
FLOOR_TEXT = ("fade", "pop", "typewriter", "slide_in", "wave")
FLOOR_MOTION = ("zoom_in", "push_in", "zoom_out", "pan_right", "pan_left", "pan_up", "pan_down")
PLANNER_ONLY_TEXT = {"highlight", "karaoke", "color_shift", "shake_text", "bounce"}
PLANNER_ONLY_MOTION = {
    "swing",
    "shake",
    "spotlight",
    "speed_ramp",
    "boomerang",
    "rack_focus",
    "letterbox",
    "shutter",
}


def _crowded(key: str) -> Timeline:
    """The format's plain draft with five more plain texts, one after another at the bottom
    (valid for every format: no overlap, no body limit), so every rotation turns a few times."""
    timeline = draft(key).timeline
    hook, last = timeline.tracks.text[0], timeline.tracks.text[-1]
    extra = [
        last.model_copy(
            update={"text": f"Chữ {n}", "start_ms": 2500 + 2000 * n, "end_ms": 4000 + 2000 * n}
        )
        for n in range(5)
    ]
    tracks = timeline.tracks.model_copy(update={"text": [hook, *extra, last]})
    return timeline.model_copy(update={"tracks": tracks})


@pytest.mark.parametrize("key", sorted(FORMATS))
def test_the_floor_of_every_format_validates_against_that_format(key: str) -> None:
    """Whatever the floor adds is allowed by the format: the floored draft passes the same
    validation Claude's answer goes through (format allow-lists included)."""
    pillar = FORMATS[key].pillars[0]
    before = draft(key)
    floored_timeline = apply_effect_floor(_crowded(key), FORMATS[key])
    data = {
        "beats": [beat.model_dump(mode="json") for beat in before.beats],
        "timeline": floored_timeline.model_dump(mode="json"),
    }
    validate_output(TimelineDraft, data, ctx(key, pillar))
    fmt = FORMATS[key]
    assert {o.animation for o in floored_timeline.tracks.text} <= fmt.allowed_animations
    assert {c.motion for c in floored_timeline.tracks.video} <= fmt.allowed_motions
    assert all(c.look == "none" and c.layout == "single" for c in floored_timeline.tracks.video)


@pytest.mark.parametrize("key", sorted(FORMATS))
def test_the_floor_only_picks_from_its_own_palette_and_never_the_planner_only_values(
    key: str,
) -> None:
    after = apply_effect_floor(_crowded(key), FORMATS[key])
    body = {o.animation for o in after.tracks.text if o.style != "hook_primary"}
    assert body <= set(FLOOR_TEXT)
    assert not body & PLANNER_ONLY_TEXT
    assert not {c.motion for c in after.tracks.video} & PLANNER_ONLY_MOTION
    assert {c.motion for c in after.tracks.video} - {"none"} <= set(FLOOR_MOTION)


def test_the_floor_rotates_through_the_new_values_in_a_fixed_order() -> None:
    after = apply_effect_floor(_crowded("story"), FORMATS["story"])
    assert [o.animation for o in after.tracks.text[1:]] == [
        "fade",
        "pop",
        "slide_in",
        "wave",
        "fade",
        "pop",
    ]


# one example per format: (hook, body rotation, first three motions)
FLOOR_EXAMPLES = {
    "story": ("punch", ["fade", "pop", "slide_in", "wave"], ["zoom_in", "zoom_out", "pan_right"]),
    "top3": ("punch", ["pop", "slide_in", "pop", "slide_in"], ["zoom_in", "zoom_out", "zoom_in"]),
    "slow_closeup": ("fade", ["fade", "wave", "fade", "wave"], ["zoom_in", "pan_up", "pan_down"]),
    "kitchen": (
        "punch",
        ["typewriter", "slide_in", "typewriter", "slide_in"],
        ["push_in", "push_in", "push_in"],
    ),
    "guest_pov": (
        "punch",
        ["fade", "slide_in", "wave", "fade"],
        ["zoom_in", "zoom_out", "pan_right"],
    ),
    "space": ("punch", ["fade", "wave", "fade", "wave"], ["zoom_out", "pan_right", "pan_left"]),
    "fast_montage": (
        "punch",
        ["pop", "slide_in", "pop", "slide_in"],
        ["push_in", "push_in", "push_in"],
    ),
}


PUNCH_FORMATS = {"story", "top3", "kitchen", "guest_pov", "space", "fast_montage"}


@pytest.mark.parametrize("key", sorted(FORMATS))
def test_a_hook_gets_punch_where_the_format_allows_it_and_never_in_slow_closeup(key: str) -> None:
    after = apply_effect_floor(_with_text(draft(key).timeline, 1), FORMATS[key])
    hook = after.tracks.text[0].animation
    assert ("punch" in FORMATS[key].text_animations) == (key in PUNCH_FORMATS), key
    if key in PUNCH_FORMATS:
        assert hook == "punch", key
    else:
        assert hook != "punch" and hook in FORMATS[key].text_animations, key


@pytest.mark.parametrize("key", sorted(FLOOR_EXAMPLES))
def test_what_the_floor_gives_each_format(key: str) -> None:
    hook, body, motions = FLOOR_EXAMPLES[key]
    after = apply_effect_floor(_with_text(draft(key).timeline, 4), FORMATS[key])
    assert after.tracks.text[0].animation == hook
    assert [o.animation for o in after.tracks.text[1:]] == body
    assert [c.motion for c in after.tracks.video if c.motion != "none"][:3] == motions
