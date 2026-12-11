"""Scene regions (R1): box clean-up, region maths, the stage with a fake detector, the flag.

No model, no network and no ffmpeg: the detector and the motion pass are injected fakes. The real
detector (OWLv2) is measured on real keyframes in Code Mode, not here.
"""

import uuid
from collections.abc import Sequence
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker
from tests.fakes.intelligence import FakeEmbedder
from tests.helpers.scenes import add_scene, add_source, make_factory, make_settings

from vian_studio.config import Settings
from vian_studio.domain.enums import JobKind, JobStatus
from vian_studio.domain.errors import IntelligenceDependencyError
from vian_studio.intelligence.indexing import IntelligenceAdapters, make_source_index_handler
from vian_studio.intelligence.regions import (
    DETECT_PROMPTS,
    FACE_MIN_SCORE,
    LABEL_MIN_SCORES,
    LABELS,
    PEOPLE_LABELS,
    PEOPLE_MIN_SCORES,
    PER_LABEL,
    RegionBox,
    RegionsStage,
    SceneRegions,
    avoid_boxes,
    box_center,
    derive_regions,
    faces_covered_by,
    iou,
    mouth_of,
    steam_anchor,
    suppress_overlaps,
)
from vian_studio.intelligence.scene_motion import FireTrack, LidChange, MotionAnalysis
from vian_studio.jobs.runner import JobRunner
from vian_studio.jobs.service import JobService
from vian_studio.models import Job, Scene


def _box(label: str, score: float, box: tuple[float, float, float, float]) -> RegionBox:
    return RegionBox(label=label, box=box, score=score)


# ------------------------------------------------------------------ pure helpers


def test_labels_carry_english_prompt_and_vietnamese_name() -> None:
    by_key = {item.key: item for item in LABELS}
    # flame and lid are NOT asked of the model any more: colour + flicker decide them (R1b)
    assert set(by_key) == {"pot", "wok", "bowl", "plate"}
    assert [by_key[k].vi for k in ("pot", "wok", "bowl", "plate")] == ["nồi", "chảo", "bát", "đĩa"]
    assert by_key["pot"].prompt == "a photo of a pot"


def test_region_box_vietnamese_name_follows_its_label() -> None:
    assert _box("wok", 0.5, (0, 0, 1, 1)).label_vi == "chảo"


def test_iou_and_center() -> None:
    assert iou((0, 0, 0.5, 0.5), (0, 0, 0.5, 0.5)) == pytest.approx(1.0)
    assert iou((0, 0, 0.5, 0.5), (0.5, 0.5, 1, 1)) == 0.0
    assert iou((0, 0, 0.5, 1), (0.25, 0, 0.75, 1)) == pytest.approx(1 / 3)
    assert box_center((0.2, 0.4, 0.6, 0.8)) == pytest.approx((0.4, 0.6))


def test_suppress_overlaps_keeps_the_best_per_label_and_caps_the_count() -> None:
    boxes = [
        _box("pot", 0.30, (0.10, 0.10, 0.60, 0.60)),
        _box("pot", 0.40, (0.12, 0.12, 0.62, 0.62)),  # same pot, better score
        _box("pot", 0.20, (0.70, 0.70, 0.90, 0.90)),  # a second pot elsewhere
        _box("bowl", 0.25, (0.10, 0.10, 0.60, 0.60)),  # other label: never suppressed by the pot
    ]
    kept = suppress_overlaps(boxes, min_score=0.15, per_label=2)
    assert [(b.label, b.score) for b in kept] == [("pot", 0.40), ("bowl", 0.25), ("pot", 0.20)]
    assert suppress_overlaps(boxes, min_score=0.35, per_label=2) == [boxes[1]]
    assert len(suppress_overlaps(boxes, min_score=0.0, per_label=1)) == 2  # one pot, one bowl


def test_boxes_are_clamped_to_the_frame_and_degenerate_ones_dropped() -> None:
    kept = suppress_overlaps(
        [_box("pot", 0.5, (-0.1, 0.2, 1.2, 0.9)), _box("lid", 0.5, (0.5, 0.5, 0.5, 0.9))],
        min_score=0.1,
        per_label=2,
    )
    assert [(b.label, b.box) for b in kept] == [("pot", (0.0, 0.2, 1.0, 0.9))]


def test_label_floors_are_higher_for_pot_bowl_and_plate_and_never_below_the_global_one() -> None:
    boxes = [
        _box("pot", 0.29, (0.0, 0.0, 0.3, 0.3)),  # under the pot floor
        _box("pot", 0.31, (0.4, 0.0, 0.7, 0.3)),
        _box("bowl", 0.34, (0.0, 0.4, 0.3, 0.7)),  # under the bowl floor
        _box("bowl", 0.36, (0.4, 0.4, 0.7, 0.7)),
        _box("plate", 0.2, (0.0, 0.8, 0.3, 1.0)),  # under the plate floor
        _box("wok", 0.16, (0.4, 0.8, 0.7, 1.0)),  # no wok floor: the global one decides
    ]
    floors = {"pot": 0.30, "bowl": 0.35, "plate": 0.35}
    kept = suppress_overlaps(boxes, min_score=0.15, label_min_scores=floors)
    assert [(b.label, b.score) for b in kept] == [("bowl", 0.36), ("pot", 0.31), ("wok", 0.16)]
    assert LABEL_MIN_SCORES == floors
    # a global floor above a label floor still wins
    high = suppress_overlaps(boxes, min_score=0.33, label_min_scores=floors)
    assert [(b.label, b.score) for b in high] == [("bowl", 0.36)]


def test_up_to_per_label_default_boxes_are_kept_per_label() -> None:
    assert PER_LABEL == 6
    many = [_box("bowl", 0.9 - 0.01 * k, (0.12 * k, 0.0, 0.12 * k + 0.1, 0.1)) for k in range(8)]
    kept = suppress_overlaps(many, min_score=0.15)
    assert len(kept) == 6 and [b.score for b in kept] == [b.score for b in many[:6]]


def test_dish_center_is_the_box_with_the_biggest_score_times_root_area() -> None:
    small_bowl = _box("bowl", 0.6, (0.1, 0.5, 0.3, 0.7))  # 0.6 * 0.2   = 0.12
    big_pot = _box("pot", 0.4, (0.0, 0.0, 0.5, 0.5))  # 0.4 * 0.5   = 0.20
    plate = _box("plate", 0.3, (0.5, 0.5, 0.9, 0.9))  # 0.3 * 0.4   = 0.12
    regions = derive_regions([small_bowl, big_pot, plate], version="v", keyframe="k", motion=None)
    assert regions.dish_center == pytest.approx((0.25, 0.25))  # no hard preference for bowls
    bowl_wins = derive_regions(
        [_box("bowl", 0.6, (0.0, 0.0, 0.5, 0.5)), _box("pot", 0.3, (0.5, 0.5, 0.7, 0.7))],
        version="v",
        keyframe="k",
        motion=None,
    )
    assert bowl_wins.dish_center == pytest.approx((0.25, 0.25))
    wok_only = [_box("wok", 0.5, (0.2, 0.2, 0.6, 0.8))]
    alone = derive_regions(wok_only, version="v", keyframe="k", motion=None)
    assert alone.dish_center == pytest.approx((0.4, 0.5))
    none = derive_regions(
        [_box("flame", 0.5, (0, 0, 1, 1))], version="v", keyframe="k", motion=None
    )
    assert none.dish_center is None


def test_avoid_boxes_are_the_boxes_from_035_without_a_plate_lying_on_a_better_bowl_or_pot() -> None:
    bowl = _box("bowl", 0.60, (0.1, 0.5, 0.5, 0.9))
    plate_on_bowl = _box("plate", 0.40, (0.12, 0.55, 0.48, 0.85))  # all of it inside the bowl box
    plate_beside = _box("plate", 0.40, (0.6, 0.5, 0.9, 0.8))
    weak_pot = _box("pot", 0.34, (0.1, 0.0, 0.4, 0.3))  # under 0.35
    wok = _box("wok", 0.9, (0.0, 0.0, 1.0, 0.2))  # wok and flame are not used
    kept = avoid_boxes([bowl, plate_on_bowl, plate_beside, weak_pot, wok])
    assert kept == [bowl.box, plate_beside.box]
    # a plate that outscores the bowl it overlaps is kept: it is the better box
    better_plate = _box("plate", 0.7, plate_on_bowl.box)
    assert avoid_boxes([bowl, better_plate]) == [bowl.box, better_plate.box]
    assert avoid_boxes([]) == []


def test_scene_regions_exposes_its_avoid_boxes() -> None:
    regions = derive_regions(
        [_box("bowl", 0.5, (0.1, 0.2, 0.4, 0.6)), _box("pot", 0.31, (0.5, 0.2, 0.9, 0.6))],
        version="v",
        keyframe="k",
        motion=None,
    )
    assert regions.avoid == [(0.1, 0.2, 0.4, 0.6)]  # the pot is under 0.35


# ------------------------------------------------------------------ people (R1d)


def test_people_labels_ask_for_a_face_and_a_person_in_english() -> None:
    assert [(x.key, x.vi, x.prompt) for x in PEOPLE_LABELS] == [
        ("face", "mặt người", "a photo of a face"),
        ("person", "người", "a photo of a person"),
    ]
    assert DETECT_PROMPTS == tuple(x.prompt for x in LABELS + PEOPLE_LABELS)
    assert len(set(DETECT_PROMPTS)) == len(DETECT_PROMPTS) == 6
    assert _box("face", 0.5, (0, 0, 1, 1)).label_vi == "mặt người"
    # the people floors are measured on the 222-scene set (STATUS-R1d.md): faces from 0.12 are
    # right 46 of 49 times, under 0.12 about half; persons from 0.25 are real people
    assert PEOPLE_MIN_SCORES == {"face": 0.12, "person": 0.25} and FACE_MIN_SCORE == 0.12
    assert FACE_MIN_SCORE < 0.15  # lower than the global floor: faces score lower than dishes


def test_people_floors_are_applied_on_their_own_not_under_the_global_floor() -> None:
    raw = [
        _box("face", 0.11, (0.1, 0.1, 0.2, 0.2)),  # under the face floor
        _box("face", 0.13, (0.5, 0.1, 0.6, 0.2)),  # under the global 0.15, still a face
        _box("person", 0.2, (0.0, 0.0, 0.5, 1.0)),  # under the person floor
        _box("person", 0.3, (0.5, 0.0, 1.0, 1.0)),
    ]
    kept = suppress_overlaps(raw, min_score=0.0, label_min_scores=PEOPLE_MIN_SCORES)
    assert [(b.label, b.score) for b in kept] == [("person", 0.3), ("face", 0.13)]


def test_faces_are_stored_apart_from_the_dish_boxes_and_never_make_a_dish_center() -> None:
    face = _box("face", 0.2, (0.4, 0.1, 0.6, 0.3))
    person = _box("person", 0.3, (0.1, 0.0, 0.9, 1.0))
    regions = derive_regions(
        [_box("bowl", 0.5, (0.1, 0.5, 0.5, 0.9))],
        version="v",
        keyframe="k",
        motion=None,
        faces=[face],
        people=[person],
    )
    assert regions.faces == (face,) and regions.people == (person,)
    assert [b.label for b in regions.boxes] == ["bowl"]
    assert regions.dish_center == pytest.approx((0.3, 0.7))  # not pulled to the person
    only_people = derive_regions(
        [], version="v", keyframe="k", motion=None, faces=[face], people=[person]
    )
    assert only_people.dish_center is None


def test_faces_and_people_leave_the_json_when_empty_and_round_trip_when_not() -> None:
    bare = derive_regions([], version="v", keyframe="k", motion=None)
    assert "faces" not in bare.to_json() and "people" not in bare.to_json()
    assert bare.faces == () and bare.people == ()
    full = derive_regions(
        [],
        version="owlv2-base-v4",
        keyframe="k",
        motion=None,
        faces=[_box("face", 0.2, (0.4, 0.1, 0.6, 0.3))],
        people=[_box("person", 0.3, (0.1, 0.0, 0.9, 1.0))],
    )
    data = full.to_json()
    assert data["faces"] == [
        {"label": "face", "label_vi": "mặt người", "box": [0.4, 0.1, 0.6, 0.3], "score": 0.2}
    ]
    assert data["people"][0]["label"] == "person" and data["people"][0]["label_vi"] == "người"
    assert SceneRegions.from_json(data) == full
    # a document from before R1d reads without faces or people
    old = SceneRegions.from_json({"version": "owlv2-base-v3", "keyframe": "k", "boxes": []})
    assert old.faces == () and old.people == () and old.avoid == []


def test_the_avoid_region_adds_the_faces_to_the_dishes_and_ignores_weak_faces() -> None:
    bowl = _box("bowl", 0.6, (0.1, 0.5, 0.5, 0.9))
    face = _box("face", 0.2, (0.4, 0.1, 0.6, 0.3))
    weak_face = _box("face", 0.1, (0.7, 0.1, 0.8, 0.2))  # under the face floor
    person = _box("person", 0.9, (0.0, 0.0, 1.0, 1.0))  # a whole person is not a place to avoid
    regions = derive_regions(
        [bowl], version="v", keyframe="k", motion=None,
        faces=[face, weak_face], people=[person],
    )  # fmt: skip
    assert regions.avoid_dish == [bowl.box]
    assert regions.avoid_faces == [face.box]
    assert regions.avoid == [bowl.box, face.box]
    assert avoid_boxes(regions) == [bowl.box, face.box]
    # the same from the stored JSON (what a scene row holds), a plain list of boxes, nothing
    assert avoid_boxes(regions.to_json()) == [bowl.box, face.box]
    assert avoid_boxes([bowl, face, person]) == [bowl.box, face.box]
    assert avoid_boxes(None) == [] and avoid_boxes({}) == []


def test_faces_covered_by_a_text_box_need_a_real_overlap() -> None:
    face = _box("face", 0.3, (0.4, 0.1, 0.6, 0.3))
    regions = derive_regions([], version="v", keyframe="k", motion=None, faces=[face])
    assert faces_covered_by((0.0, 0.0, 1.0, 0.2), regions) == [face.box]  # half of the face
    assert faces_covered_by((0.0, 0.28, 1.0, 0.5), regions) == []  # a sliver of the chin
    assert faces_covered_by((0.0, 0.6, 1.0, 0.9), regions) == []
    assert faces_covered_by((0.0, 0.0, 1.0, 0.2), None) == []
    assert faces_covered_by((0.0, 0.0, 1.0, 0.2), regions.to_json()) == [face.box]


def test_the_steam_anchor_is_the_pot_mouth_or_else_the_dish_centre() -> None:
    pot = _box("pot", 0.6, (0.2, 0.4, 0.8, 0.9))
    bowl = _box("bowl", 0.5, (0.3, 0.1, 0.5, 0.2))
    mouth = derive_regions([pot, bowl], version="v", keyframe="k", motion=None)
    assert steam_anchor(mouth) == pytest.approx((0.5, 0.4875))  # middle of the mouth strip
    assert steam_anchor(mouth.to_json()) == pytest.approx((0.5, 0.4875))
    served = derive_regions([bowl], version="v", keyframe="k", motion=None)
    assert steam_anchor(served) == served.dish_center
    both = derive_regions(
        [_box("pot", 0.4, (0.0, 0.0, 0.2, 0.2)), _box("bowl", 0.9, (0.3, 0.5, 0.9, 0.95))],
        version="v",
        keyframe="k",
        motion=None,
    )
    assert steam_anchor(both) == both.dish_center  # the main dish is the bowl: steam on the bowl


@pytest.mark.parametrize("bad", [None, {}, "x", 3, {"version": "v"}, {"boxes": "oops"}])
def test_the_steam_anchor_of_nothing_is_nothing(bad: object) -> None:
    assert steam_anchor(bad) is None
    faces_only = derive_regions(
        [], version="v", keyframe="k", motion=None, faces=[_box("face", 0.4, (0.1, 0.1, 0.3, 0.3))]
    )
    assert steam_anchor(faces_only) is None


FIRE = FireTrack(center=(0.4, 0.3), strength=0.5, start_ms=100, end_ms=1200)
LID = LidChange(ms=900, direction="bright_to_dark", confidence=0.95)
WEAK_LID = LidChange(ms=900, direction="bright_to_dark", confidence=0.85)  # just under the floor


def test_fire_needs_no_box_and_carries_its_source_strength_and_span() -> None:
    regions = derive_regions(
        [], version="v", keyframe="k", motion=MotionAnalysis(fire=FIRE, lid=None)
    )
    assert regions.fire_center == (0.4, 0.3) and regions.fire_strength == 0.5
    assert regions.fire_span_ms == (100, 1200) and regions.fire_source == "color+flicker"
    assert regions.lid_open_ms is None and regions.lid_source is None
    none = derive_regions([], version="v", keyframe="k", motion=MotionAnalysis(None, None))
    assert none.fire_center is None and none.fire_source is None and none.fire_span_ms is None


def test_a_flame_box_alone_is_not_a_fire_and_no_motion_means_no_fire_or_lid() -> None:
    boxes = [_box("flame", 0.9, (0.4, 0.8, 0.6, 0.9)), _box("pot", 0.5, (0.1, 0.4, 0.5, 0.9))]
    regions = derive_regions(boxes, version="v", keyframe="k", motion=None)
    assert regions.fire_center is None and regions.lid_open_ms is None


def test_the_lid_needs_a_pot_or_wok_whose_mouth_was_measured() -> None:
    motion = MotionAnalysis(fire=None, lid=LID)
    pot = [_box("pot", 0.4, (0.2, 0.3, 0.6, 0.9))]
    regions = derive_regions(pot, version="v", keyframe="k", motion=motion)
    assert regions.lid_open_ms == 900 and regions.lid_dir == "bright_to_dark"
    assert regions.lid_source == "pot_mouth_luma"
    wok = [_box("wok", 0.4, (0.2, 0.3, 0.6, 0.9))]
    assert derive_regions(wok, version="v", keyframe="k", motion=motion).lid_open_ms == 900
    bowl = [_box("bowl", 0.4, (0.2, 0.3, 0.6, 0.9))]
    assert derive_regions(bowl, version="v", keyframe="k", motion=motion).lid_open_ms is None
    assert derive_regions([], version="v", keyframe="k", motion=motion).lid_open_ms is None


def test_mouth_comes_from_the_best_pot_then_the_wok() -> None:
    pots = [_box("pot", 0.2, (0.0, 0.0, 0.5, 0.5)), _box("pot", 0.6, (0.4, 0.4, 0.8, 0.8))]
    assert mouth_of(pots) == pytest.approx((0.44, 0.4, 0.76, 0.54))
    assert mouth_of([_box("wok", 0.3, (0.0, 0.0, 1.0, 1.0))]) == pytest.approx(
        (0.1, 0.0, 0.9, 0.35)
    )
    assert mouth_of([_box("bowl", 0.9, (0, 0, 1, 1))]) is None


def test_to_json_drops_absent_fields_and_round_trips() -> None:
    bare = derive_regions([], version="owlv2-base-v2", keyframe="k.webp", motion=None)
    assert bare.to_json() == {"version": "owlv2-base-v2", "keyframe": "k.webp", "boxes": []}
    full = derive_regions(
        [_box("pot", 0.42, (0.1, 0.2, 0.7, 0.8))],
        version="owlv2-base-v2",
        keyframe="scenes/a/keyframe_02.webp",
        motion=MotionAnalysis(fire=FIRE, lid=LID),
    )
    data = full.to_json()
    assert data["boxes"][0] == {
        "label": "pot",
        "label_vi": "nồi",
        "box": [0.1, 0.2, 0.7, 0.8],
        "score": 0.42,
        "steam_ok": True,  # the lid was measured with confidence 0.95
    }
    assert data["fire_center"] == [0.4, 0.3] and data["fire_span_ms"] == [100, 1200]
    assert data["fire_strength"] == 0.5 and data["fire_source"] == "color+flicker"
    assert data["lid_open_ms"] == 900 and data["lid_dir"] == "bright_to_dark"
    assert data["lid_source"] == "pot_mouth_luma" and data["lid_confidence"] == 0.95
    assert SceneRegions.from_json(data) == full


def test_a_box_without_a_steam_verdict_leaves_the_key_out() -> None:
    assert "steam_ok" not in _box("pot", 0.5, (0, 0, 1, 1)).to_json()
    old = {"label": "pot", "box": [0, 0, 1, 1], "score": 0.5}
    parsed = SceneRegions.from_json({"version": "v", "keyframe": "k", "boxes": [old]})
    assert parsed.boxes[0].steam_ok is None and parsed.lid_confidence is None


def _steam(regions: SceneRegions) -> list[tuple[str, bool | None]]:
    return [(b.label, b.steam_ok) for b in regions.boxes]


def test_steam_on_a_pot_needs_a_confident_lid_opening() -> None:
    pot = [_box("pot", 0.5, (0.1, 0.3, 0.6, 0.9))]
    sure = derive_regions(pot, version="v", keyframe="k", motion=MotionAnalysis(None, LID))
    assert _steam(sure) == [("pot", True)] and sure.lid_confidence == 0.95
    weak = derive_regions(pot, version="v", keyframe="k", motion=MotionAnalysis(None, WEAK_LID))
    assert _steam(weak) == [("pot", False)]
    assert weak.lid_open_ms == 900 and weak.lid_confidence == 0.85  # kept, but not trusted
    legacy = LidChange(ms=900, direction="bright_to_dark")  # a lid without a confidence
    unsure = derive_regions(pot, version="v", keyframe="k", motion=MotionAnalysis(None, legacy))
    assert _steam(unsure) == [("pot", False)] and unsure.lid_confidence is None
    for motion in (MotionAnalysis(None, None), None):  # no opening seen, or no motion pass
        assert _steam(derive_regions(pot, version="v", keyframe="k", motion=motion)) == [
            ("pot", False)
        ]


def test_the_steam_floor_is_high_because_the_lid_confidence_is_not_yet_evidence() -> None:
    from vian_studio.intelligence.regions import STEAM_LID_CONFIDENCE

    pot = [_box("pot", 0.5, (0.1, 0.3, 0.6, 0.9))]
    at_floor = LidChange(ms=900, direction="bright_to_dark", confidence=STEAM_LID_CONFIDENCE)
    regions = derive_regions(pot, version="v", keyframe="k", motion=MotionAnalysis(None, at_floor))
    assert STEAM_LID_CONFIDENCE >= 0.9 and _steam(regions) == [("pot", True)]


def test_steam_on_a_bowl_or_plate_is_fine_without_any_lid() -> None:
    boxes = [_box("bowl", 0.5, (0, 0, 0.4, 0.4)), _box("plate", 0.4, (0.5, 0.5, 1, 1))]
    regions = derive_regions(boxes, version="v", keyframe="k", motion=None)
    assert _steam(regions) == [("bowl", True), ("plate", True)]


def test_only_the_vessel_whose_mouth_was_measured_can_take_steam() -> None:
    boxes = [_box("pot", 0.3, (0.0, 0.0, 0.3, 0.3)), _box("pot", 0.6, (0.4, 0.4, 0.9, 0.9))]
    regions = derive_regions(boxes, version="v", keyframe="k", motion=MotionAnalysis(None, LID))
    assert _steam(regions) == [("pot", False), ("pot", True)]  # the second one is the best pot
    wok_and_bowl = [_box("wok", 0.4, (0.1, 0.1, 0.6, 0.6)), _box("bowl", 0.5, (0.6, 0.6, 1, 1))]
    r = derive_regions(wok_and_bowl, version="v", keyframe="k", motion=MotionAnalysis(None, LID))
    assert _steam(r) == [("wok", True), ("bowl", True)]  # no pot: the wok's mouth was measured
    plain = derive_regions(wok_and_bowl, version="v", keyframe="k", motion=None)
    assert _steam(plain) == [("wok", False), ("bowl", True)]


def test_a_version_1_document_still_reads() -> None:
    old = {"version": "owlv2-base-v1", "keyframe": "k", "boxes": [], "fire_center": [0.5, 0.5],
           "fire_source": "detector", "lid_open_ms": 500}  # fmt: skip
    regions = SceneRegions.from_json(old)
    assert regions.fire_center == (0.5, 0.5) and regions.fire_source == "detector"
    assert regions.fire_strength is None and regions.lid_open_ms == 500


# ------------------------------------------------------------------ the stage


class FakeDetector:
    version = "owlv2-test"
    model_id = "fake/owlv2"

    def __init__(self, boxes: dict[str, list[RegionBox]] | None = None) -> None:
        self.boxes = boxes or {}
        self.calls: list[tuple[Path, tuple[str, ...]]] = []

    def detect(self, image: Path, prompts: Sequence[str]) -> list[RegionBox]:
        self.calls.append((image, tuple(prompts)))
        return list(self.boxes.get(image.parent.name, self.boxes.get("*", [])))


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return make_settings(tmp_path, import_regions=True)


@pytest.fixture
def factory(settings: Settings) -> sessionmaker[Session]:
    return make_factory(settings)


def _stage(
    settings: Settings,
    factory: sessionmaker[Session],
    detector: FakeDetector,
    motion: Any = None,
) -> RegionsStage:
    return RegionsStage(
        settings,
        factory,
        detector,
        motion=motion or (lambda *_a, **_k: None),
    )


def _regions(factory: sessionmaker[Session], scene_id: uuid.UUID) -> Any:
    with factory() as session:
        return session.get(Scene, scene_id).regions  # type: ignore[union-attr]


def test_stage_writes_regions_for_the_middle_keyframe(
    settings: Settings, factory: sessionmaker[Session]
) -> None:
    source_id = add_source(settings, factory)
    scene_id = add_scene(settings, factory, source_id, start_ms=0, keyframes=3)
    detector = FakeDetector({"*": [_box("bowl", 0.5, (0.2, 0.4, 0.8, 0.9))]})

    result = _stage(settings, factory, detector).run_source(source_id)

    assert (result.scenes, result.detected, result.skipped) == (1, 1, 0)
    (image, prompts) = detector.calls[0]
    assert image.name == "keyframe_02.webp"  # the middle of three
    assert prompts == DETECT_PROMPTS  # the dish labels first, then face and person (R1d)
    data = _regions(factory, scene_id)
    assert data["version"] == "owlv2-test"
    assert data["keyframe"] == f"scenes/{scene_id}/keyframe_02.webp"
    assert data["dish_center"] == pytest.approx([0.5, 0.65])
    assert [b["label"] for b in data["boxes"]] == ["bowl"]


def test_stage_applies_the_label_floors_and_marks_steam(
    settings: Settings, factory: sessionmaker[Session]
) -> None:
    source_id = add_source(settings, factory)
    scene_id = add_scene(settings, factory, source_id, start_ms=0)
    detector = FakeDetector(
        {
            "*": [
                _box("pot", 0.25, (0.0, 0.0, 0.2, 0.2)),  # under the pot floor: dropped
                _box("plate", 0.30, (0.0, 0.9, 0.2, 1.0)),  # under the plate floor: dropped
                _box("bowl", 0.40, (0.5, 0.5, 0.9, 0.9)),
                _box("pot", 0.45, (0.1, 0.3, 0.4, 0.8)),
            ]
        }
    )
    _stage(settings, factory, detector).run_source(source_id)
    data = _regions(factory, scene_id)
    assert [(b["label"], b["steam_ok"]) for b in data["boxes"]] == [("pot", False), ("bowl", True)]
    assert "lid_confidence" not in data
    assert data["version"] == "owlv2-test"


def test_stage_keeps_faces_and_people_apart_with_their_own_floors(
    settings: Settings, factory: sessionmaker[Session]
) -> None:
    source_id = add_source(settings, factory)
    scene_id = add_scene(settings, factory, source_id, start_ms=0)
    detector = FakeDetector(
        {
            "*": [
                _box("bowl", 0.5, (0.1, 0.5, 0.5, 0.9)),
                _box(
                    "face", 0.13, (0.4, 0.1, 0.6, 0.3)
                ),  # under the global floor, over the face one
                _box("face", 0.11, (0.7, 0.1, 0.8, 0.2)),  # dropped
                _box("person", 0.3, (0.1, 0.0, 0.9, 1.0)),
                _box("person", 0.22, (0.0, 0.0, 0.2, 1.0)),  # dropped
            ]
        }
    )
    _stage(settings, factory, detector).run_source(source_id)
    data = _regions(factory, scene_id)
    assert [b["label"] for b in data["boxes"]] == ["bowl"]
    assert [(b["label"], b["score"]) for b in data["faces"]] == [("face", 0.13)]
    assert [(b["label"], b["score"]) for b in data["people"]] == [("person", 0.3)]
    assert data["dish_center"] == pytest.approx([0.3, 0.7])
    assert SceneRegions.from_json(data).avoid == [(0.1, 0.5, 0.5, 0.9), (0.4, 0.1, 0.6, 0.3)]


def test_regions_version_moves_on_so_old_scenes_are_redone_for_the_faces() -> None:
    assert Settings.model_fields["regions_version"].default == "owlv2-base-v4"


def test_a_scene_with_nothing_found_is_still_marked_done(
    settings: Settings, factory: sessionmaker[Session]
) -> None:
    source_id = add_source(settings, factory)
    scene_id = add_scene(settings, factory, source_id, start_ms=0)
    detector = FakeDetector()
    stage = _stage(settings, factory, detector)

    stage.run_source(source_id)
    assert _regions(factory, scene_id)["boxes"] == []
    stage.run_source(source_id)
    assert len(detector.calls) == 1  # not detected again


def test_a_new_regions_version_redoes_scenes_but_the_same_version_does_not(
    settings: Settings, factory: sessionmaker[Session]
) -> None:
    source_id = add_source(settings, factory)
    scene_id = add_scene(settings, factory, source_id, start_ms=0)
    first = FakeDetector({"*": [_box("pot", 0.5, (0, 0, 1, 1))]})
    _stage(settings, factory, first).run_source(source_id)
    newer = FakeDetector({"*": [_box("wok", 0.5, (0, 0, 1, 1))]})
    newer.version = "owlv2-test-2"
    _stage(settings, factory, newer).run_source(source_id)
    assert [b["label"] for b in _regions(factory, scene_id)["boxes"]] == ["wok"]


def test_blocked_scenes_and_scenes_without_keyframes_are_left_alone(
    settings: Settings, factory: sessionmaker[Session]
) -> None:
    from tests.helpers.scenes import quality

    source_id = add_source(settings, factory)
    blocked = add_scene(
        settings, factory, source_id, start_ms=0, scores=quality(blocked=True), keyframes=1
    )
    empty = add_scene(settings, factory, source_id, start_ms=2000, keyframes=0)
    detector = FakeDetector()
    result = _stage(settings, factory, detector).run_source(source_id)
    assert detector.calls == [] and result.scenes == 0
    assert _regions(factory, blocked) is None and _regions(factory, empty) is None


def test_a_missing_keyframe_file_is_skipped_and_counted(
    settings: Settings, factory: sessionmaker[Session]
) -> None:
    source_id = add_source(settings, factory)
    scene_id = add_scene(settings, factory, source_id, start_ms=0)
    (settings.data_root / "scenes" / str(scene_id) / "keyframe_01.webp").unlink()
    result = _stage(settings, factory, FakeDetector()).run_source(source_id)
    assert (result.scenes, result.detected, result.skipped) == (1, 0, 1)
    assert _regions(factory, scene_id) is None


def test_motion_gets_the_scene_window_and_the_pot_mouth(
    settings: Settings, factory: sessionmaker[Session]
) -> None:
    source_id = add_source(settings, factory)
    scene_id = add_scene(settings, factory, source_id, start_ms=2000, end_ms=9000)
    seen: list[dict[str, Any]] = []

    def motion(video: Path, start_s: float, duration_s: float, fps: float, mouth: Any) -> Any:
        seen.append(
            {"video": video.name, "start": start_s, "dur": duration_s, "fps": fps, "mouth": mouth}
        )
        return MotionAnalysis(fire=FIRE, lid=LID)

    detector = FakeDetector({"*": [_box("pot", 0.4, (0.2, 0.3, 0.6, 0.9))]})
    _stage(settings, factory, detector, motion).run_source(source_id)

    assert seen == [
        {
            "video": "analysis.mp4",
            "start": 2.0,
            "dur": 4.0,  # capped by regions_motion_max_s
            "fps": 10,
            "mouth": pytest.approx((0.24, 0.3, 0.56, 0.51)),
        }
    ]
    data = _regions(factory, scene_id)
    assert data["lid_open_ms"] == 900 and data["fire_center"] == [0.4, 0.3]
    assert data["fire_source"] == "color+flicker"


def test_a_scene_without_a_pot_still_gets_its_fire_but_the_mouth_is_none(
    settings: Settings, factory: sessionmaker[Session]
) -> None:
    source_id = add_source(settings, factory)
    scene_id = add_scene(settings, factory, source_id, start_ms=0)
    mouths: list[Any] = []

    def motion(*args: Any) -> Any:
        mouths.append(args[4])
        return MotionAnalysis(fire=FIRE, lid=LID)

    _stage(settings, factory, FakeDetector(), motion).run_source(source_id)
    data = _regions(factory, scene_id)
    assert mouths == [None]
    assert data["fire_center"] == [0.4, 0.3] and "lid_open_ms" not in data


def test_motion_failure_keeps_the_boxes(settings: Settings, factory: sessionmaker[Session]) -> None:
    source_id = add_source(settings, factory)
    scene_id = add_scene(settings, factory, source_id, start_ms=0)

    def broken(*_a: Any, **_k: Any) -> Any:
        raise OSError("ffmpeg missing")

    detector = FakeDetector({"*": [_box("pot", 0.4, (0.4, 0.5, 0.6, 0.9))]})
    result = _stage(settings, factory, detector, broken).run_source(source_id)
    assert result.motion_failed == 1
    data = _regions(factory, scene_id)
    assert [b["label"] for b in data["boxes"]] == ["pot"]
    assert "fire_center" not in data and "lid_open_ms" not in data


# ------------------------------------------------------------------ the index job and the flag


def _runner(
    settings: Settings,
    factory: sessionmaker[Session],
    stage: Any,
) -> JobRunner:
    runner = JobRunner(settings, factory, heartbeat_interval=60, retry_delay=timedelta(0))
    adapters = IntelligenceAdapters(embedder=FakeEmbedder(), transcriber=None, ocr=None)
    runner.register(
        JobKind.SOURCE_INDEX, make_source_index_handler(lambda _s: adapters, regions=stage)
    )
    return runner


def _index_job(factory: sessionmaker[Session], source_id: uuid.UUID) -> Job:
    JobService(factory).enqueue(
        JobKind.SOURCE_INDEX, {"source_id": str(source_id)}, f"source_index:{source_id}"
    )
    with factory() as session:
        return session.scalars(select(Job).where(Job.kind == JobKind.SOURCE_INDEX)).one()


def _result(factory: sessionmaker[Session]) -> tuple[JobStatus, dict[str, Any]]:
    with factory() as session:
        job = session.scalars(select(Job).where(Job.kind == JobKind.SOURCE_INDEX)).one()
        return job.status, dict(job.result or {})


def _seed_for_index(settings: Settings, factory: sessionmaker[Session]) -> uuid.UUID:
    source_id = add_source(settings, factory)
    scene_id = add_scene(settings, factory, source_id, start_ms=0)
    # FakeEmbedder has no image captions: register one so the index pass can embed it.
    del scene_id
    return source_id


@pytest.fixture
def embedder_patch(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        FakeEmbedder,
        "embed_images",
        lambda self, paths: [  # noqa: ARG005
            FakeEmbedder().embed_text("kho") for _ in paths
        ],
    )


def test_flag_off_never_builds_the_detector(tmp_path: Path, embedder_patch: None) -> None:
    settings = make_settings(tmp_path)  # import_regions defaults to false
    assert settings.import_regions is False
    factory = make_factory(settings)
    source_id = _seed_for_index(settings, factory)
    built: list[Any] = []
    runner = _runner(settings, factory, lambda *_a: built.append(1))
    _index_job(factory, source_id)
    assert runner.run_once() is True
    status, result = _result(factory)
    assert status is JobStatus.SUCCEEDED and built == [] and "regions" not in result


def test_flag_on_runs_regions_after_the_index_pass(
    settings: Settings, factory: sessionmaker[Session], embedder_patch: None
) -> None:
    source_id = _seed_for_index(settings, factory)
    detector = FakeDetector({"*": [_box("pot", 0.5, (0.1, 0.1, 0.9, 0.9))]})
    runner = _runner(settings, factory, lambda s, f: _stage(s, f, detector))
    _index_job(factory, source_id)
    assert runner.run_once() is True
    status, result = _result(factory)
    assert status is JobStatus.SUCCEEDED
    assert result["regions"] == {"scenes": 1, "detected": 1, "skipped": 0, "motion_failed": 0}


def test_a_regions_failure_does_not_fail_the_index_job(
    settings: Settings, factory: sessionmaker[Session], embedder_patch: None
) -> None:
    source_id = _seed_for_index(settings, factory)

    def broken(*_a: Any) -> Any:
        raise IntelligenceDependencyError("Thiếu gói transformers")

    runner = _runner(settings, factory, broken)
    _index_job(factory, source_id)
    assert runner.run_once() is True
    status, result = _result(factory)
    assert status is JobStatus.SUCCEEDED
    assert "transformers" in result["regions_skipped"]
    assert "regions" not in result
