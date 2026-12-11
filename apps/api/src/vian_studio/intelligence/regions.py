"""Dish, pot, fire and lid regions of a scene (stage B, R1 + R1b + R1c).

What it writes: `scenes.regions` (JSON, see `SceneRegions.to_json`): labelled boxes in fractions of
the frame (x0, y0, x1, y1 with 0,0 top-left) with a confidence, plus the values the 3D effects
need: `dish_center`, the fire (`fire_center`, `fire_strength`, `fire_span_ms`) and the lid
(`lid_open_ms`, `lid_dir`), each with its source. A field with no value is left out of the JSON,
and a scene nobody has analysed keeps SQL NULL.

How (hybrid, R1b):
- an open-vocabulary detector (OWLv2, zero-shot) looks for bowl, plate, pot and wok on the middle
  keyframe. The model is the optional `ml` extra and is only built when
  `Settings.import_regions` is on. It is NOT asked for flame or lid: on real keyframes those boxes
  were wrong almost every time;
- fire comes from colour + flicker on the analysis proxy (scene_motion.detect_fire), no model and
  no box needed: where, how strong and when (first and last flickering frame, ms from scene start);
- the lid comes from the luminance of the pot's mouth, the band along the top of the best pot (or
  wok) box, jumping and staying changed for 3 frames (scene_motion.detect_lid_change).
Whatever cannot be found is left out (None); nothing is guessed.

R1c (after the visual check R2, neon-R2.md):
- boxes under a per-label score floor are dropped (pot 0.30, bowl 0.35, plate 0.35, see
  LABEL_MIN_SCORES for the numbers behind them), up to PER_LABEL boxes per label;
- `dish_center` is the box with the biggest score x sqrt(area), no hard preference for bowls;
- `avoid_boxes` (also `SceneRegions.avoid`): where text must not go = the boxes scoring 0.35 or
  more, without a plate lying on a better bowl or pot;
- steam rule (LID RULE): steam may be suggested on a pot or wok only when its lid was seen coming
  off with enough confidence (`lid_confidence`); otherwise the box is marked `steam_ok: false`. A
  bowl or plate has no lid: `steam_ok: true`. Re-measure when the library has scenes with a lid
  coming off: R1b found none the detector caught, so today almost every pot is `false`.

R1d (people, same pass, the same keyframe):
- two more prompts, "a photo of a face" and "a photo of a person" (PEOPLE_LABELS), kept out of
  `boxes`: faces go to `faces`, persons to `people`, each with its own score floor
  (PEOPLE_MIN_SCORES), and neither can become the `dish_center`;
- `avoid_boxes` (also `SceneRegions.avoid`) now returns the dishes and then the faces;
  `faces_covered_by` says whether a text box covers a face. A person box alone is not avoided: it is
  often an arm or a torso, so nothing says where the head is;

R3 (readers, behind `render_region_focus` / `render_text_looks`; see `rendering/region_avoid.py`):
the renderer keeps text off the dishes and faces (padded 8%), uses the dish as the default
`focus` of a zoom and `steam_anchor` as the place steam rises; the overlay editor warns "Có thể che
mặt người" when a text covers a face.

The stage runs after `source_index` inside the same job (indexing.make_source_index_handler), only
when the flag is on, and never fails that job. Scenes are skipped once they hold regions of the
current `regions_version`, so a rerun is cheap. Accuracy is measured on real keyframes
(STATUS-R1b.md) before anyone turns the flag on; nothing here is evidence of it.
"""

import logging
import math
import threading
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from importlib import import_module
from pathlib import Path
from typing import Any, NamedTuple, Protocol

from PIL import Image
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, sessionmaker

from vian_studio.config import Settings, resolve_under_data_root
from vian_studio.intelligence.eligibility import eligible_scene_clause
from vian_studio.intelligence.protocols import require_package
from vian_studio.intelligence.scene_motion import (
    SOURCE_FIRE,
    SOURCE_LID,
    LidChange,
    MotionAnalysis,
    analyse,
    decode_window,
    mouth_strip,
)
from vian_studio.models import Scene, SourceVideo

logger = logging.getLogger(__name__)

Box = tuple[float, float, float, float]
Point = tuple[float, float]


@dataclass(frozen=True)
class LabelSpec:
    key: str  # stored in the JSON
    vi: str  # shown to people
    prompt: str  # what the model is asked to find


LABELS: tuple[LabelSpec, ...] = (
    LabelSpec("pot", "nồi", "a photo of a pot"),
    LabelSpec("wok", "chảo", "a photo of a wok"),
    LabelSpec("bowl", "bát", "a photo of a bowl"),
    LabelSpec("plate", "đĩa", "a photo of a plate"),
)
# R1d: people, asked in the same pass but kept apart from the dish labels. A face box is where text
# must not cover a person; a person box only says someone is in the frame (no dish comes from it).
PEOPLE_LABELS: tuple[LabelSpec, ...] = (
    LabelSpec("face", "mặt người", "a photo of a face"),
    LabelSpec("person", "người", "a photo of a person"),
)
LABEL_VI = {spec.key: spec.vi for spec in LABELS + PEOPLE_LABELS}
PROMPT_KEYS = {spec.prompt: spec.key for spec in LABELS + PEOPLE_LABELS}
DETECT_PROMPTS = tuple(spec.prompt for spec in LABELS + PEOPLE_LABELS)
# Where the food is: a served dish first, then the vessel it is being cooked in.
SERVED_LABELS = ("bowl", "plate")
COOKING_LABELS = ("wok", "pot")

# People floors, measured on 222 keyframes (39-scene set + 183 random, crops by eye, STATUS-R1d.md):
# faces from 0.12 were right 46 of 49 times (34 of 34 from 0.15), 0.10-0.12 only 7 of 12, under 0.10
# 2 of 5; the wrong ones are slivers of a hat, a plant or a crowd. Faces score lower than dishes,
# so they have their own floor under the global one. Persons from 0.25 were real people (arms,
# torsos and far-away guests included, nearly always with no face in the frame) about 9 of 10.
FACE_MIN_SCORE = 0.12
PERSON_MIN_SCORE = 0.25
PEOPLE_MIN_SCORES: dict[str, float] = {"face": FACE_MIN_SCORE, "person": PERSON_MIN_SCORE}
FACE_COVER_SHARE = 0.15  # a text box over this share of a face box "may cover a face"

PER_LABEL = 6  # boxes kept per label (2 lost side dishes on crowded tables, R2)
OVERLAP_IOU = 0.5  # same label above this overlap = the same object
# Score floors per label, on top of Settings.regions_min_score (the higher one wins). A label that
# is not listed only has the global floor.
# Measured on the 40-frame set (anh/R1c, crops by eye): pot >= 0.30 was right 19 of 20 times and
# bowl >= 0.35 nearly always; plate >= 0.35 was right 22 of 34 times (65%), 0.15-0.35 only 22 of 56
# (39%), so plate gets 0.35 as well. Wok has 3 boxes, all under 0.30, 2 of them right and none to
# prove a higher floor: it keeps the global floor (a pot box already covers a wok in most scenes).
LABEL_MIN_SCORES: dict[str, float] = {"pot": 0.30, "bowl": 0.35, "plate": 0.35}
AVOID_MIN_SCORE = 0.35  # a box needs this score to keep text off it
# wok boxes were mostly wrong (R2) and flame / lid are not boxes any more
AVOID_LABELS = ("bowl", "pot", "plate")
PLATE_ON_BETTER_BOX = 0.5  # share of a plate box lying inside a better bowl/pot box = a false plate
# lid_confidence (scene_motion) from which steam on a pot is suggested. Measured on the 1256-scene
# library (STATUS-R1c.md): 13 lid changes found on 294 scenes with a pot or wok box, all 13 wrong by
# eye (hands, trays, people walking through the mouth strip, a camera cut), 8 of them at 0.6 or more
# and only 1 at 0.9 or more; the one real lid lifting known (a382202f) is missed. The confidence
# is therefore not yet evidence: the floor is high on purpose. Re-measure when the library has
# more scenes where a lid comes off.
STEAM_LID_CONFIDENCE = 0.9
LID_LABELS = ("pot", "wok")  # vessels that can have a lid on


@dataclass(frozen=True)
class RegionBox:
    label: str
    box: Box
    score: float
    # May steam be suggested on this box (3D effect)? None = nobody decided (older documents).
    steam_ok: bool | None = None

    @property
    def label_vi(self) -> str:
        return LABEL_VI.get(self.label, self.label)

    def to_json(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "label": self.label,
            "label_vi": self.label_vi,
            "box": [round(v, 4) for v in self.box],
            "score": round(self.score, 4),
        }
        if self.steam_ok is not None:
            data["steam_ok"] = self.steam_ok
        return data


@dataclass(frozen=True)
class SceneRegions:
    version: str
    keyframe: str
    boxes: tuple[RegionBox, ...] = ()
    dish_center: Point | None = None
    fire_center: Point | None = None
    fire_strength: float | None = None
    fire_span_ms: tuple[int, int] | None = None
    fire_source: str | None = None
    lid_open_ms: int | None = None
    lid_dir: str | None = None
    lid_source: str | None = None
    lid_confidence: float | None = None  # 0..1 (scene_motion.LidChange.confidence)
    # R1d: faces (where text must not go) and persons (someone is in the frame; where the head is
    # is NOT known, a person box is often only an arm or a torso), both kept out of `boxes`.
    faces: tuple[RegionBox, ...] = ()
    people: tuple[RegionBox, ...] = ()

    @property
    def avoid_dish(self) -> list[Box]:
        """Dish boxes text must stay off (see `avoid_boxes`)."""
        return _dish_avoid(self.boxes)

    @property
    def avoid_faces(self) -> list[Box]:
        """Face boxes text must stay off."""
        return _face_avoid(self.faces)

    @property
    def avoid(self) -> list[Box]:
        """Everything text must stay off: the dishes, then the faces."""
        return self.avoid_dish + self.avoid_faces

    def to_json(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "version": self.version,
            "keyframe": self.keyframe,
            "boxes": [box.to_json() for box in self.boxes],
        }
        if self.dish_center is not None:
            data["dish_center"] = [round(v, 4) for v in self.dish_center]
        if self.fire_center is not None:
            data["fire_center"] = [round(v, 4) for v in self.fire_center]
            data["fire_strength"] = self.fire_strength
            data["fire_span_ms"] = list(self.fire_span_ms) if self.fire_span_ms else None
            data["fire_source"] = self.fire_source
        if self.lid_open_ms is not None:
            data["lid_open_ms"] = self.lid_open_ms
            data["lid_dir"] = self.lid_dir
            data["lid_source"] = self.lid_source
            if self.lid_confidence is not None:
                data["lid_confidence"] = self.lid_confidence
        if self.faces:
            data["faces"] = [box.to_json() for box in self.faces]
        if self.people:
            data["people"] = [box.to_json() for box in self.people]
        return data

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> "SceneRegions":
        def point(key: str) -> Point | None:
            value = data.get(key)
            return None if value is None else (float(value[0]), float(value[1]))

        def region_boxes(key: str) -> tuple[RegionBox, ...]:
            return tuple(
                RegionBox(
                    label=str(item["label"]),
                    box=(
                        float(item["box"][0]),
                        float(item["box"][1]),
                        float(item["box"][2]),
                        float(item["box"][3]),
                    ),
                    score=float(item["score"]),
                    steam_ok=item.get("steam_ok"),
                )
                for item in data.get(key, [])
            )

        boxes = region_boxes("boxes")
        open_ms = data.get("lid_open_ms")
        span = data.get("fire_span_ms")
        strength = data.get("fire_strength")
        confidence = data.get("lid_confidence")
        return cls(
            version=str(data["version"]),
            keyframe=str(data["keyframe"]),
            boxes=boxes,
            dish_center=point("dish_center"),
            fire_center=point("fire_center"),
            fire_strength=None if strength is None else float(strength),
            fire_span_ms=None if span is None else (int(span[0]), int(span[1])),
            fire_source=data.get("fire_source"),
            lid_open_ms=None if open_ms is None else int(open_ms),
            lid_dir=data.get("lid_dir"),
            lid_source=data.get("lid_source"),
            lid_confidence=None if confidence is None else float(confidence),
            faces=region_boxes("faces"),
            people=region_boxes("people"),
        )


# ---------------------------------------------------------------------- pure helpers


def box_center(box: Box) -> Point:
    return (round((box[0] + box[2]) / 2, 4), round((box[1] + box[3]) / 2, 4))


def iou(a: Box, b: Box) -> float:
    width = min(a[2], b[2]) - max(a[0], b[0])
    height = min(a[3], b[3]) - max(a[1], b[1])
    if width <= 0 or height <= 0:
        return 0.0
    inter = width * height
    union = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / union if union > 0 else 0.0


def _clamped(box: Box) -> Box | None:
    x0, y0, x1, y1 = (min(1.0, max(0.0, v)) for v in box)
    return (x0, y0, x1, y1) if x1 > x0 and y1 > y0 else None


def suppress_overlaps(
    boxes: Sequence[RegionBox],
    *,
    min_score: float,
    per_label: int = PER_LABEL,
    iou_threshold: float = OVERLAP_IOU,
    label_min_scores: Mapping[str, float] | None = None,
) -> list[RegionBox]:
    """Clamp boxes to the frame, drop weak or empty ones, and keep per label the best boxes that
    do not overlap an already kept box of the same label. Best score first. A box must reach
    `min_score` and the floor of its label in `label_min_scores`, if it has one."""
    floors = label_min_scores or {}
    kept: list[RegionBox] = []
    for candidate in sorted(boxes, key=lambda b: b.score, reverse=True):
        if candidate.score < max(min_score, floors.get(candidate.label, 0.0)):
            continue
        box = _clamped(candidate.box)
        if box is None:
            continue
        same = [k for k in kept if k.label == candidate.label]
        if len(same) >= per_label or any(iou(k.box, box) >= iou_threshold for k in same):
            continue
        kept.append(RegionBox(candidate.label, box, candidate.score))
    return kept


def _area(box: Box) -> float:
    return (box[2] - box[0]) * (box[3] - box[1])


def _inside_share(inner: Box, outer: Box) -> float:
    """The share of `inner`'s area that lies inside `outer`."""
    width = min(inner[2], outer[2]) - max(inner[0], outer[0])
    height = min(inner[3], outer[3]) - max(inner[1], outer[1])
    area = _area(inner)
    return 0.0 if width <= 0 or height <= 0 or area <= 0 else width * height / area


def _dish_avoid(boxes: Sequence[RegionBox], *, min_score: float = AVOID_MIN_SCORE) -> list[Box]:
    """The bowl, pot and plate boxes scoring `min_score` or more, except a plate box whose area
    lies mostly inside a bowl or pot box with a higher score (OWLv2 draws plates over the body of
    bowls and clay pots)."""
    strong = [b for b in boxes if b.label in AVOID_LABELS and b.score >= min_score]
    kept: list[Box] = []
    for candidate in strong:
        if candidate.label == "plate" and any(
            other.label in ("bowl", "pot")
            and other.score > candidate.score
            and _inside_share(candidate.box, other.box) >= PLATE_ON_BETTER_BOX
            for other in strong
        ):
            continue
        kept.append(candidate.box)
    return kept


def _face_avoid(faces: Sequence[RegionBox], *, min_score: float = FACE_MIN_SCORE) -> list[Box]:
    return [f.box for f in faces if f.label == "face" and f.score >= min_score]


def avoid_boxes(
    source: "Sequence[RegionBox] | SceneRegions | Mapping[str, Any] | None",
    *,
    min_score: float = AVOID_MIN_SCORE,
) -> list[Box]:
    """Where text must stay off: first the dish boxes (bowl, pot and plate scoring `min_score` or
    more, see `_dish_avoid`), then the face boxes (from `FACE_MIN_SCORE`). The union of the
    returned boxes is the region. `source` is a `SceneRegions`, the JSON a scene row holds
    (`Scene.regions`), a list of boxes (faces among them are taken too) or None (nothing known: no
    region). Persons are not avoided: a person box says nothing about where the head is.

    R3: `rendering/region_avoid.frame_regions` maps these boxes (padded) into the frame for the
    text placement of the renderer."""
    if source is None:
        return []
    if isinstance(source, SceneRegions):
        return _dish_avoid(source.boxes, min_score=min_score) + source.avoid_faces
    if isinstance(source, Mapping):
        return (
            avoid_boxes(SceneRegions.from_json(dict(source)), min_score=min_score) if source else []
        )
    return _dish_avoid(source, min_score=min_score) + _face_avoid(source)


def faces_covered_by(box: Box, source: "SceneRegions | Mapping[str, Any] | None") -> list[Box]:
    """The face boxes of a scene that the text box `box` covers by `FACE_COVER_SHARE` of their area
    or more. For the warning "Có thể che mặt người" next to a text on screen.

    R3: the overlay editor measures the same thing in frame pixels (`rendering/region_avoid.
    faces_under`, so the keyframe's crop is honoured) with the same `FACE_COVER_SHARE`."""
    if source is None:
        return []
    regions = (
        source
        if isinstance(source, SceneRegions)
        else (SceneRegions.from_json(dict(source)) if source else None)
    )
    if regions is None:
        return []
    return [face for face in regions.avoid_faces if _inside_share(face, box) >= FACE_COVER_SHARE]


def steam_anchor(source: "SceneRegions | Mapping[str, Any] | None") -> Point | None:
    """Where steam rises in a scene (R3): the middle of the pot's mouth strip when the main dish is
    a pot or wok, else the `dish_center`; None when the scene has no dish (or no usable regions)."""
    if source is None:
        return None
    try:
        regions = (
            source
            if isinstance(source, SceneRegions)
            else (SceneRegions.from_json(dict(source)) if isinstance(source, Mapping) else None)
        )
    except (KeyError, TypeError, ValueError, IndexError):
        return None
    if regions is None or regions.dish_center is None:
        return None
    dish = _dish(regions.boxes)
    vessel = _vessel(regions.boxes)
    if dish is not None and vessel is not None and dish is vessel:
        x0, y0, x1, y1 = mouth_strip(vessel.box)
        return (x0 + x1) / 2, (y0 + y1) / 2
    return regions.dish_center


def _best(boxes: Sequence[RegionBox], labels: Sequence[str]) -> RegionBox | None:
    found = [b for b in boxes if b.label in labels]
    return max(found, key=lambda b: b.score) if found else None


def _vessel(boxes: Sequence[RegionBox]) -> RegionBox | None:
    """The cooking vessel whose mouth is measured for the lid: the best pot, else the best wok."""
    return _best(boxes, ("pot",)) or _best(boxes, ("wok",))


def mouth_of(boxes: Sequence[RegionBox]) -> Box | None:
    """The band along the top of the best pot (or, failing that, wok): where the lid is seen."""
    vessel = _vessel(boxes)
    return None if vessel is None else mouth_strip(vessel.box)


def _dish_weight(box: RegionBox) -> float:
    return box.score * math.sqrt(_area(box.box))


def _dish(boxes: Sequence[RegionBox]) -> RegionBox | None:
    """The main dish: the box with the biggest score x sqrt(area). No label is preferred (R2: bowls
    of fish sauce and side rice beat the main pot when bowls came first)."""
    found = [b for b in boxes if b.label in SERVED_LABELS + COOKING_LABELS]
    return max(found, key=_dish_weight) if found else None


def _with_steam(boxes: Sequence[RegionBox], lid: LidChange | None) -> tuple[RegionBox, ...]:
    """Mark every box with `steam_ok` (LID RULE). A bowl or plate has no lid: true. A pot or wok:
    true only for the vessel whose mouth was measured and only when its lid was seen coming off
    with confidence STEAM_LID_CONFIDENCE; false otherwise (not sure = no steam). Other labels are
    left undecided."""
    vessel = _vessel(boxes)
    sure = lid is not None and lid.confidence is not None and lid.confidence >= STEAM_LID_CONFIDENCE
    marked: list[RegionBox] = []
    for box in boxes:
        if box.label in SERVED_LABELS:
            marked.append(replace(box, steam_ok=True))
        elif box.label in LID_LABELS:
            marked.append(replace(box, steam_ok=bool(sure and box is vessel)))
        else:
            marked.append(box)
    return tuple(marked)


def needs_lid_time(regions: object) -> bool:
    """Must a person say when the lid comes off before steam is drawn in this scene (R1e)? True
    for a stored `Scene.regions` with a pot or wok box marked `steam_ok: false` (the LID RULE did
    not see the lid come off with enough confidence) and no pot or wok box marked true. False for
    a bowl or plate only, for regions made before the rule (`steam_ok` missing) and for scenes
    with no regions at all: those keep the old behaviour."""
    if not isinstance(regions, dict):
        return False
    boxes: Any = regions.get("boxes")
    if not isinstance(boxes, list | tuple):
        return False
    verdicts = [
        item.get("steam_ok")
        for item in boxes
        if isinstance(item, dict) and item.get("label") in LID_LABELS
    ]
    return False in verdicts and True not in verdicts


def derive_regions(
    boxes: Sequence[RegionBox],
    *,
    version: str,
    keyframe: str,
    motion: MotionAnalysis | None,
    faces: Sequence[RegionBox] = (),
    people: Sequence[RegionBox] = (),
) -> SceneRegions:
    """The stored value: the boxes plus dish_center, the fire, the lid and (R1d) the faces and
    persons, which never count for the dish.

    `motion` is None when the motion pass did not run (no proxy, or it failed); fire and lid are
    then left empty. The fire needs no box (colour + flicker decide it); the lid was measured on
    the mouth strip of the pot box, so without a pot or wok there is no lid either.
    """
    dish = _dish(boxes)
    fire = None if motion is None else motion.fire
    lid = None if motion is None or mouth_of(boxes) is None else motion.lid
    return SceneRegions(
        version=version,
        keyframe=keyframe,
        boxes=_with_steam(boxes, lid),
        dish_center=None if dish is None else box_center(dish.box),
        fire_center=None if fire is None else fire.center,
        fire_strength=None if fire is None else fire.strength,
        fire_span_ms=None if fire is None else (fire.start_ms, fire.end_ms),
        fire_source=None if fire is None else SOURCE_FIRE,
        lid_open_ms=None if lid is None else lid.ms,
        lid_dir=None if lid is None else lid.direction,
        lid_source=None if lid is None else SOURCE_LID,
        lid_confidence=None if lid is None else lid.confidence,
        faces=tuple(faces),
        people=tuple(people),
    )


# ---------------------------------------------------------------------- detector


class RegionDetector(Protocol):
    model_id: str
    version: str

    def detect(self, image: Path, prompts: Sequence[str]) -> list[RegionBox]:
        """Boxes (fractions of the frame, any score above a low floor) for each prompt."""
        ...


class Owlv2Detector:
    """OWLv2 (zero-shot, open vocabulary) through `transformers`; CPU or GPU."""

    def __init__(
        self, *, model: str, version: str, device: str = "auto", raw_threshold: float = 0.05
    ) -> None:
        transformers: Any = require_package("transformers", "transformers", import_module)
        torch: Any = require_package("torch", "torch", import_module)
        if device == "auto":
            device = "cuda" if torch.cuda.is_available() else "cpu"
        self._torch = torch
        self._device = device
        self._raw_threshold = raw_threshold
        self.model_id = model
        self.version = version
        self._processor = transformers.Owlv2Processor.from_pretrained(model)
        self._model = transformers.Owlv2ForObjectDetection.from_pretrained(model)
        self._model.to(device).eval()

    def detect(self, image: Path, prompts: Sequence[str]) -> list[RegionBox]:
        with Image.open(image) as opened:
            rgb = opened.convert("RGB")
        width, height = rgb.size
        side = max(width, height)  # OWLv2 pads to a square at the bottom/right
        inputs = self._processor(text=[list(prompts)], images=rgb, return_tensors="pt")
        inputs = inputs.to(self._device)
        with self._torch.no_grad():
            outputs = self._model(**inputs)
        result = self._processor.image_processor.post_process_object_detection(
            outputs=outputs,
            threshold=self._raw_threshold,
            target_sizes=self._torch.tensor([[side, side]]),
        )[0]
        found: list[RegionBox] = []
        for score, index, box in zip(
            result["scores"].tolist(),
            result["labels"].tolist(),
            result["boxes"].tolist(),
            strict=True,
        ):
            key = PROMPT_KEYS.get(prompts[int(index)])
            if key is None:
                continue
            x0, y0, x1, y1 = box
            found.append(
                RegionBox(key, (x0 / width, y0 / height, x1 / width, y1 / height), float(score))
            )
        return found


_DETECTORS: dict[tuple[str, str, str], RegionDetector] = {}
_DETECTOR_LOCK = threading.Lock()


def build_detector(settings: Settings) -> RegionDetector:
    """The configured detector, built once per process (the model is heavy to load)."""
    key = (settings.regions_model, settings.regions_version, settings.regions_device)
    with _DETECTOR_LOCK:
        cached = _DETECTORS.get(key)
        if cached is None:
            cached = Owlv2Detector(
                model=settings.regions_model,
                version=settings.regions_version,
                device=settings.regions_device,
            )
            _DETECTORS[key] = cached
        return cached


# ---------------------------------------------------------------------- motion


MotionFn = Callable[[Path, float, float, float, Box | None], MotionAnalysis | None]


def make_motion_fn(settings: Settings) -> MotionFn:
    """Decode a window of the analysis proxy and look for fire and the lid (scene_motion)."""

    def run(
        video: Path, start_s: float, duration_s: float, fps: float, mouth: Box | None
    ) -> MotionAnalysis | None:
        from vian_studio.media.ffmpeg import resolve_tools, run_tool

        ffmpeg = resolve_tools(settings).ffmpeg
        frames = decode_window(run_tool, ffmpeg, video, start_s, duration_s, fps)
        return analyse(frames, fps, mouth)

    return run


# ---------------------------------------------------------------------- stage


@dataclass(frozen=True)
class RegionsResult:
    scenes: int
    detected: int
    skipped: int
    motion_failed: int

    def to_payload(self) -> dict[str, int]:
        return {
            "scenes": self.scenes,
            "detected": self.detected,
            "skipped": self.skipped,
            "motion_failed": self.motion_failed,
        }


class RegionTarget(NamedTuple):
    """A scene to detect: its middle keyframe (relative to the data root) and its source."""

    scene_id: uuid.UUID
    source_id: uuid.UUID
    start_ms: int
    end_ms: int
    keyframe: str


def select_targets(
    factory: sessionmaker[Session],
    version: str,
    *,
    source_id: uuid.UUID | None = None,
    only_missing: bool = True,
    limit: int | None = None,
) -> list[RegionTarget]:
    """The eligible scenes with a keyframe that need detection with `version`, by source and then
    by start. `only_missing` (the default): no regions yet, or regions of another version; off:
    every eligible scene, the current version too (a rerun after a tuning)."""
    conditions = [eligible_scene_clause(), func.json_array_length(Scene.keyframes) > 0]
    if source_id is not None:
        conditions.append(Scene.source_video_id == source_id)
    if only_missing:
        conditions.append(
            or_(
                Scene.regions.is_(None),
                func.json_extract(Scene.regions, "$.version") != version,
            )
        )
    stmt = (
        select(Scene.id, Scene.source_video_id, Scene.start_ms, Scene.end_ms, Scene.keyframes)
        .join(SourceVideo, Scene.source_video_id == SourceVideo.id)
        .where(*conditions)
        .order_by(Scene.source_video_id, Scene.start_ms)
    )
    if limit is not None:
        stmt = stmt.limit(limit)
    with factory() as session:
        return [
            RegionTarget(scene_id, source, start_ms, end_ms, keyframes[len(keyframes) // 2])
            for scene_id, source, start_ms, end_ms, keyframes in session.execute(stmt)
        ]


class RegionsStage:
    def __init__(
        self,
        settings: Settings,
        factory: sessionmaker[Session],
        detector: RegionDetector,
        *,
        motion: MotionFn | None = None,
    ) -> None:
        self.settings = settings
        self.factory = factory
        self.detector = detector
        self.motion = motion or make_motion_fn(settings)

    def run_source(self, source_id: uuid.UUID) -> RegionsResult:
        """Detect regions for every eligible scene of the source that has none of the current
        version. One commit per scene, so an interrupted run keeps what it finished."""
        return self.run_targets(
            select_targets(self.factory, self.detector.version, source_id=source_id)
        )

    def run_targets(
        self,
        targets: Sequence[RegionTarget],
        *,
        on_scene: Callable[[int, int], None] | None = None,
    ) -> RegionsResult:
        """Detect regions for the given scenes, one commit per scene. `on_scene(done, total)` is
        called after each one (the backfill command prints its progress with it)."""
        detected = skipped = motion_failed = 0
        for done, target in enumerate(targets, start=1):
            image = resolve_under_data_root(target.keyframe, settings=self.settings)
            if not image.is_file():
                logger.warning("regions: keyframe of scene %s is missing; skipped", target.scene_id)
                skipped += 1
            else:
                motion_failed += self._detect_scene(target, image)
                detected += 1
            if on_scene is not None:
                on_scene(done, len(targets))
        return RegionsResult(len(targets), detected, skipped, motion_failed)

    def _detect_scene(self, target: RegionTarget, image: Path) -> int:
        """Boxes, motion and the derived regions of one scene; saved. Returns 1 if the motion pass
        failed."""
        raw = self.detector.detect(image, DETECT_PROMPTS)
        people_keys = {spec.key for spec in PEOPLE_LABELS}
        boxes = suppress_overlaps(
            [b for b in raw if b.label not in people_keys],
            min_score=self.settings.regions_min_score,
            label_min_scores=LABEL_MIN_SCORES,
        )
        # faces score lower than dishes: their own floors, not the global one
        people = suppress_overlaps(
            [b for b in raw if b.label in people_keys],
            min_score=0.0,
            label_min_scores=PEOPLE_MIN_SCORES,
        )
        proxy = resolve_under_data_root(
            f"proxies/{target.source_id}/analysis.mp4", settings=self.settings
        )
        motion, failed = self._motion(proxy, target.start_ms, target.end_ms, boxes)
        regions = derive_regions(
            boxes,
            version=self.detector.version,
            keyframe=target.keyframe,
            motion=motion,
            faces=[b for b in people if b.label == "face"],
            people=[b for b in people if b.label == "person"],
        )
        self._save(target.scene_id, regions)
        return failed

    def _motion(
        self, proxy: Path, start_ms: int, end_ms: int, boxes: Sequence[RegionBox]
    ) -> tuple[MotionAnalysis | None, int]:
        """(analysis or None when it did not run, 1 when it failed)."""
        if not proxy.is_file():
            return None, 0
        duration = min((end_ms - start_ms) / 1000, self.settings.regions_motion_max_s)
        try:
            summary = self.motion(
                proxy,
                start_ms / 1000,
                duration,
                self.settings.regions_motion_fps,
                mouth_of(boxes),
            )
        except Exception as exc:  # a failed motion pass must not lose the boxes
            logger.warning("regions: motion pass failed for %s: %s", proxy.parent.name, exc)
            return None, 1
        return summary, 0

    def _save(self, scene_id: uuid.UUID, regions: SceneRegions) -> None:
        from vian_studio.repositories import SceneRepository

        with self.factory() as session:
            SceneRepository(session).set_regions(scene_id, regions.to_json())
            session.commit()


RegionsFactory = Callable[[Settings, sessionmaker[Session]], RegionsStage]


def build_regions_stage(settings: Settings, factory: sessionmaker[Session]) -> RegionsStage:
    """The stage with the configured detector; raises `IntelligenceDependencyError` when the
    `ml` extra is missing."""
    return RegionsStage(settings, factory, build_detector(settings))
