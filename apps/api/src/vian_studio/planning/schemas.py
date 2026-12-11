"""Structured Claude outputs: concepts, the Timeline JSON contract and editorial QC.

Every Claude answer is parsed into these Pydantic v2 models (`extra="forbid"`) through
`validate_output(model, data, context)` before anything else may use it. The `PlanningContext`
carries what the system has verified: the locked shortlist (scene ids and their source
timecodes), the evidence ids Claude was given, the dish-name checker and per-draft limits.
`Timeline` cannot be validated without it, so an answer can never pick an unknown scene or a
timecode outside the scene (Spec §7.1: Claude only chooses verified scene ids and timecodes).

`Timeline` is exactly the Spec §10 contract (what the renderer consumes). `TimelineDraft` is the
planner's answer: the beats of the story (Spec §9 formulas) plus that timeline. Hard rules
(errors) are collected per model and raised as one message, so a single repair prompt can list
them all (Spec §15.3 "revise một lần"):

- schema: unknown fields, types, enums (`pillar` is `food_craving` or `brand_story` only);
- clips: known scene id, `source_in_ms < source_out_ms`, both inside the scene; clips
  contiguous from 0; no scene twice; total within `DURATION_TOLERANCE_MS` of the target;
- text overlays inside the timeline; a `hook_primary` overlay at 0 ms; hook <= 14 words;
- voice-over (Spec §9.3): at most 2 lines (newline- or sentence-separated), `max_duration_ms`
  <= 8000 and <= 30% of the duration, inside the timeline, the script must fit its slot at
  ~4 words/s, and only when this draft allows a voice-over;
- claims: at least one citation, each one of the evidence ids provided; `dish_name` claims
  must cite clip text of scenes used as clips and resolve `verified`, else be flagged
  `human_review` (Spec §15.4);
  a menu dish named in the hook/overlays/caption/voice-over needs a `dish_name` claim;
- beats: per video format (`planning/formats.py`); a draft without one follows the pillar
  formula; transitions, shot range, duration and text rules of the format; ordered, inside the
  timeline, referencing only clips of the timeline, every clip in a beat.
- effects (planning/effects.py): only the values the format declares; a panel is checked like a
  clip (known shortlist scene, timecode inside it, never a scene used elsewhere) and lasts as long
  as its clip; a dish named in a panel label needs a `dish_name` claim citing that panel's scene;
  default values are left out of dumps.
Soft rules (shot length, share per source video) are `timeline_warnings`, not errors.
"""

import copy
import re
from collections import Counter
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any, Literal, Self

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    SerializerFunctionWrapHandler,
    ValidationError,
    ValidationInfo,
    field_validator,
    model_serializer,
    model_validator,
)

from vian_studio.brand.evidence import EvidenceDecision
from vian_studio.domain.enums import EvidenceStatus
from vian_studio.domain.menu_messages import MENU_MISSING_MESSAGE
from vian_studio.intelligence.text import tokens
from vian_studio.planning.claims import find_dish_mentions
from vian_studio.planning.effects import (
    LABEL_LAYOUTS,
    MAX_HIGHLIGHT_CHARS,
    MAX_LABEL_CHARS,
    SPOTLIGHT_WINDOW_MS,
    Layout,
    Look,
    Motion,
    Sticker,
    TextAnimation,
    panel_range,
    reading_ms,
)
from vian_studio.planning.formats import (
    FORMAT_KEYS,
    FormatKey,
    TextPosition,
    Transition,
    VideoFormat,
    effective_position,
    match_steps,
    resolve_format,
    sequence_text,
)

SCHEMA_VERSION = "1.0"
Pillar = Literal["food_craving", "brand_story"]
PILLARS: tuple[str, ...] = ("food_craving", "brand_story")
MIN_TARGET_DURATION_MS = 15_000
MAX_TARGET_DURATION_MS = 60_000
DURATION_TOLERANCE_MS = 1_500
MAX_VIDEO_CLIPS = 40  # clips in the video track (and in one beat)
MAX_CAPTION_CHARS = 300  # TimelineDraft.caption; the text-edit route enforces the same limit
MAX_HOOK_WORDS = 14  # Spec §9.3 says "tối đa khoảng 12 từ" (about 12 words); the check allows 14
MAX_VOICEOVER_MS = 8_000
MAX_VOICEOVER_SHARE = 0.30
MAX_VOICEOVER_LINES = 2
VOICEOVER_MS_PER_WORD = 250  # ~4 Vietnamese syllables per second
SHOT_MIN_MS, SHOT_MAX_MS = 600, 2_500  # "thông thường": a warning only
LEGACY_SOFT_MAX_MS = 35_000  # the legacy formats' length guideline (a warning only)
MAX_SOURCE_SHARE = 0.30
MAX_MOVING_SHARE = 0.6  # guideline: at most 60% of the one-scene clips move (a warning)
MAX_SAME_TRANSITION_RUN = 2  # guideline: the same transition at most twice in a row (a warning)
CONTEXT_KEY = "planning"

BeatRole = Literal[
    "hook",
    "preparation",
    "food",
    "experience",
    "interaction",
    "cultural_hook",
    "table",
    "resolution",
    # video formats (planning/formats.py)
    "item",
    "detail",
    "process",
    "arrival",
    "ambience",
    "reaction",
    "cta",
]


@dataclass(frozen=True)
class PillarFormula:
    """Spec §9: opening beat, at least one middle beat, required beats, ending beat."""

    opening: str
    middle: tuple[str, ...]
    required: tuple[str, ...]
    ending: str

    @property
    def roles(self) -> frozenset[str]:
        return frozenset({self.opening, *self.middle, *self.required, self.ending})


FORMULAS: dict[str, PillarFormula] = {
    "food_craving": PillarFormula("hook", ("food", "preparation"), ("experience",), "interaction"),
    "brand_story": PillarFormula(
        "cultural_hook", ("preparation", "table", "ambience"), (), "resolution"
    ),
}
QUOTE_MARKS = ('"', "“", "”", "«", "»")


# ---------------------------------------------------------------------- validation context


@dataclass(frozen=True)
class SceneBounds:
    start_ms: int
    end_ms: int
    source_video_id: str


DishChecker = Callable[["Claim"], EvidenceDecision]


@dataclass(frozen=True)
class PlanningContext:
    """What the system verified; Claude's answer is checked against it."""

    pillar: str
    concept_id: str | None = None
    scenes: Mapping[str, SceneBounds] = field(default_factory=dict)
    # "<kind>:<ref>" ids that were shown to Claude, e.g. "scene_text:<scene id>".
    evidence_refs: frozenset[str] = frozenset()
    dish_checker: DishChecker | None = None
    # Folded menu term -> canonical name (claims.menu_terms) for undeclared-name detection;
    # built from EVERY item of the approved snapshot, whatever its evidence status.
    menu_terms: Mapping[str, str] = field(default_factory=dict)
    voiceover_allowed: bool = True
    music_asset_ids: frozenset[str] = frozenset()
    # The draft's video format (planning/formats.py); None = the legacy format of the pillar.
    video_format: str | None = None
    # Formats a concept may choose from ("Để AI chọn"); empty = any.
    format_candidates: tuple[str, ...] = ()


def _context(info: ValidationInfo) -> PlanningContext | None:
    context = info.context
    if isinstance(context, Mapping):
        value = context.get(CONTEXT_KEY)
        if isinstance(value, PlanningContext):
            return value
    return None


def validate_output[ModelT: BaseModel](
    model: type[ModelT], data: Any, context: PlanningContext
) -> ModelT:
    """The only way Claude output becomes a trusted object."""
    return model.model_validate(data, context={CONTEXT_KEY: context})


def _raise(problems: list[str]) -> None:
    if problems:
        raise ValueError("; ".join(problems))


def _words(text: str) -> int:
    return len(tokens(text))


_HASHTAG_PREFIX = re.compile(r"^[#\s]+")
_LINE_SPLIT = re.compile(r"\n+|(?<=[.!?…])\s+")


def voiceover_lines(script: str) -> list[str]:
    """Lines of a voice-over script: newline- or sentence-separated, blanks ignored."""
    return [part.strip() for part in _LINE_SPLIT.split(script) if part.strip()]


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


# ---------------------------------------------------------------------- claims


class EvidenceCitation(_Model):
    kind: Literal["menu_item", "scene_text", "brand_fact"]
    ref: str = Field(min_length=1, max_length=128)

    @property
    def key(self) -> str:
        return f"{self.kind}:{self.ref}"


class Claim(_Model):
    text: str = Field(min_length=1, max_length=300)
    kind: Literal["dish_name", "brand_fact"]
    dish_name: str | None = Field(max_length=120)
    evidence: list[EvidenceCitation] = Field(min_length=1, max_length=6)
    human_review: bool = False

    @model_validator(mode="after")
    def _grounded(self, info: ValidationInfo) -> Self:
        if self.kind == "dish_name" and not self.dish_name:
            raise ValueError("a dish_name claim needs a non-empty dish_name")
        if self.kind == "brand_fact" and self.dish_name:
            raise ValueError("a brand_fact claim carries no dish_name")
        ctx = _context(info)
        if ctx is None:
            return self
        unknown = [c.key for c in self.evidence if c.key not in ctx.evidence_refs]
        if unknown:
            raise ValueError(
                f"claim '{self.text}' cites {unknown}, which are not in the evidence provided; "
                "cite only provided ids or drop the claim"
            )
        if self.kind != "dish_name":
            return self
        if not any(c.kind == "scene_text" for c in self.evidence):
            raise ValueError(
                f"dish_name claim '{self.dish_name}' must cite the clip text (scene_text) "
                "that shows or says the name"
            )
        if ctx.dish_checker is None:
            status: EvidenceStatus = EvidenceStatus.UNKNOWN
            codes: tuple[str, ...] = ("no_checker",)
        else:
            decision = ctx.dish_checker(self)
            status, codes = decision.status, decision.codes
        if status is not EvidenceStatus.VERIFIED and not self.human_review:
            fmt = resolve_format(ctx.video_format, ctx.pillar)
            way_out = (
                "this format needs every item to name a dish: use a dish name listed in "
                "verified_dishes of a scene whose clip you cite (omitting the name or "
                "human_review does not satisfy the format)"
                if fmt is not None and fmt.min_dishes > 0
                else "omit the dish name or set human_review"
            )
            raise ValueError(
                f"dish name '{self.dish_name}' has {status.value} evidence ({', '.join(codes)}); "
                + way_out
            )
        return self


# ---------------------------------------------------------------------- timeline (Spec §10)


_CLIP_DEFAULTS: dict[str, Any] = {
    "motion": "none",
    "look": "none",
    "focus": None,
    "layout": "single",
    "panels": [],
    "label": None,
    "numeral": None,
    "sticker": "none",
    "steam": False,
    "glass_tag": False,
    "tick": None,
}
_PANEL_DEFAULTS: dict[str, Any] = {"label": None}
_OVERLAY_DEFAULTS: dict[str, Any] = {"animation": "none", "highlight_text": None}
_TIMELINE_DEFAULTS: dict[str, Any] = {"end_card": None}


def _compact(data: Any, defaults: Mapping[str, Any]) -> Any:
    """`data` without the effect keys that hold their default: a timeline without effects dumps
    (and is stored, and written to timeline.json) exactly as before effects existed."""
    if not isinstance(data, dict):
        return data
    return {
        key: value for key, value in data.items() if key not in defaults or value != defaults[key]
    }


def _check_inside_scene(
    what: str, scene_id: str, source_in_ms: int, source_out_ms: int, info: ValidationInfo
) -> None:
    """Clips and panels: a shortlist scene id and a timecode inside that scene."""
    if source_out_ms <= source_in_ms:
        raise ValueError("source_out_ms must be greater than source_in_ms")
    ctx = _context(info)
    if ctx is None:
        raise ValueError("timeline validation needs the planning context (locked shortlist)")
    bounds = ctx.scenes.get(scene_id)
    if bounds is None:
        raise ValueError(f"unknown scene_id '{scene_id}': use only scene ids from the shortlist")
    if source_in_ms < bounds.start_ms or source_out_ms > bounds.end_ms:
        raise ValueError(
            f"{what} {source_in_ms}-{source_out_ms} ms is outside scene "
            f"'{scene_id}' ({bounds.start_ms}-{bounds.end_ms} ms)"
        )


class Focus(_Model):
    """Where a spotlight keeps the light: 0-1 of the frame width/height."""

    x: float = Field(ge=0, le=1)
    y: float = Field(ge=0, le=1)


class Panel(_Model):
    """An extra scene shown beside the clip's own scene (layouts split2/split3/grid4/side2)."""

    scene_id: str = Field(min_length=1, max_length=64)
    source_in_ms: int = Field(ge=0)
    source_out_ms: int = Field(gt=0)
    # Short text drawn inside this panel (a dish name needs a claim citing THIS scene).
    label: str | None = Field(default=None, min_length=1, max_length=MAX_LABEL_CHARS)

    @property
    def duration_ms(self) -> int:
        return self.source_out_ms - self.source_in_ms

    @model_validator(mode="after")
    def _inside_scene(self, info: ValidationInfo) -> Self:
        _check_inside_scene("panel", self.scene_id, self.source_in_ms, self.source_out_ms, info)
        return self

    @model_serializer(mode="wrap")
    def _dump(self, handler: SerializerFunctionWrapHandler) -> Any:
        return _compact(handler(self), _PANEL_DEFAULTS)


# motions a focus aims
FOCUS_MOTIONS = frozenset({"spotlight", "zoom_in", "zoom_out", "push_in", "freeze_push"})


class VideoClip(_Model):
    scene_id: str = Field(min_length=1, max_length=64)
    source_in_ms: int = Field(ge=0)
    source_out_ms: int = Field(gt=0)
    # Derived by code (planning/derive.py): the planner is not asked for these two.
    timeline_in_ms: int = Field(ge=0, json_schema_extra={"derived": True})
    crop_mode: Literal["smart_9_16", "center_9_16"] = Field(json_schema_extra={"derived": True})
    transition_out: Transition
    # Effects (planning/effects.py); the defaults change nothing.
    motion: Motion = "none"
    look: Look = "none"
    focus: Focus | None = None  # aims a zoom/push or the spotlight; None = the frame centre
    layout: Layout = "single"
    panels: list[Panel] = Field(default_factory=list, max_length=3)
    label: str | None = Field(default=None, min_length=1, max_length=MAX_LABEL_CHARS)
    # A small emoji that pops up in a corner (planning/effects.py, rendering/stickers); a sticker
    # that may not stay is removed by the house rules, never rejected here.
    sticker: Sticker = "none"
    # Hot vapour above the dish (planning/effects.py, rendering/overlays.py); one that may not stay
    # is removed by the house rules, never rejected here.
    steam: bool = False
    # A frosted-glass tag with the name of the dish VERIFIED for this clip (planning/effects.py,
    # rendering/overlays.py); one that may not stay is removed by the house rules, never rejected.
    glass_tag: bool = False
    # Code only (planning/effects.py apply_numerals): the LLM is never asked for it.
    numeral: int | None = Field(default=None, json_schema_extra={"code_only": True})
    # Code only (planning/effects.py apply_checklist): the line of the video's dish checklist that
    # is ticked when this clip's dish comes on (1 = the first dish listed); the LLM is never asked.
    tick: int | None = Field(default=None, ge=1, le=9, json_schema_extra={"code_only": True})

    @property
    def duration_ms(self) -> int:
        return self.source_out_ms - self.source_in_ms

    @model_validator(mode="after")
    def _inside_scene(self, info: ValidationInfo) -> Self:
        _check_inside_scene("clip", self.scene_id, self.source_in_ms, self.source_out_ms, info)
        return self

    @model_validator(mode="after")
    def _effects(self) -> Self:
        problems: list[str] = []
        if self.focus is not None and self.motion not in FOCUS_MOTIONS:
            problems.append(
                "focus is only used with motion 'spotlight', 'zoom_in', 'zoom_out' or 'push_in' "
                f"(scene '{self.scene_id}' has motion '{self.motion}'); remove focus or use one "
                "of those motions"
            )
        fewest, most = panel_range(self.layout)
        if not fewest <= len(self.panels) <= most:
            needed = " or ".join(str(n) for n in range(fewest, most + 1))
            problems.append(
                f"layout '{self.layout}' of scene '{self.scene_id}' needs {needed} panel(s); "
                f"got {len(self.panels)}; give the clip exactly that many panels or use layout "
                "'single'"
            )
        problems += [
            f"panel scene '{panel.scene_id}' lasts {panel.duration_ms} ms; a panel lasts as long "
            f"as its clip ({self.duration_ms} ms)"
            for panel in self.panels
            if panel.duration_ms != self.duration_ms
        ]
        if self.layout == "single" and self.label is not None:
            problems.append(
                f"label of scene '{self.scene_id}' is only used with layout split2/split3; "
                "remove the label"
            )
        if self.layout not in LABEL_LAYOUTS and self.layout != "single" and (
            self.label is not None or any(panel.label is not None for panel in self.panels)
        ):
            problems.append(
                f"labels are only used with layout split2/split3 (scene '{self.scene_id}' "
                f"uses layout '{self.layout}'); remove the labels"
            )
        if self.layout != "single" and self.motion != "none":
            problems.append(
                f"motion is only used on one-panel clips (scene '{self.scene_id}' uses layout "
                f"'{self.layout}'); set motion to 'none'"
            )
        _raise(problems)
        return self

    @model_serializer(mode="wrap")
    def _dump(self, handler: SerializerFunctionWrapHandler) -> Any:
        return _compact(handler(self), _CLIP_DEFAULTS)


class TextOverlay(_Model):
    text: str = Field(min_length=1, max_length=120)
    start_ms: int = Field(ge=0)
    end_ms: int = Field(gt=0)
    style: Literal["hook_primary", "body", "cta"]
    # Where the text is drawn; None = the style default (or the format's body position).
    position: TextPosition | None = None
    animation: TextAnimation = "none"
    # The phrase a `highlight` colours: a part of `text`.
    highlight_text: str | None = Field(default=None, min_length=1, max_length=MAX_HIGHLIGHT_CHARS)

    @model_validator(mode="after")
    def _ordered(self) -> Self:
        if self.end_ms <= self.start_ms:
            raise ValueError("text overlay end_ms must be greater than start_ms")
        if self.animation == "highlight":
            if not self.highlight_text:
                raise ValueError(
                    f"animation 'highlight' of '{self.text}' needs highlight_text (a phrase of "
                    "the text)"
                )
            if self.highlight_text not in self.text:
                raise ValueError(
                    f"highlight_text '{self.highlight_text}' is not part of the text '{self.text}'"
                )
        elif self.animation != "marker" and self.highlight_text is not None:
            raise ValueError("highlight_text is only used with animation 'highlight'")
        return self

    @model_serializer(mode="wrap")
    def _dump(self, handler: SerializerFunctionWrapHandler) -> Any:
        return _compact(handler(self), _OVERLAY_DEFAULTS)


class Voiceover(_Model):
    enabled: bool
    script: str | None = Field(max_length=300)
    voice_profile_id: str | None = Field(max_length=64)
    start_ms: int | None = Field(ge=0)
    max_duration_ms: int = Field(gt=0, le=MAX_VOICEOVER_MS)

    @model_validator(mode="after")
    def _limits(self) -> Self:
        if not self.enabled:
            if self.script or self.start_ms is not None:
                raise ValueError("a disabled voice-over must have script and start_ms null")
            return self
        if not self.script or self.start_ms is None:
            raise ValueError("an enabled voice-over needs a script and start_ms")
        problems: list[str] = []
        lines = voiceover_lines(self.script)
        if len(lines) > MAX_VOICEOVER_LINES:
            problems.append(
                f"voice-over has {len(lines)} lines; at most {MAX_VOICEOVER_LINES} lines"
            )
        needed = _words(self.script) * VOICEOVER_MS_PER_WORD
        if needed > self.max_duration_ms:
            problems.append(
                f"voice-over script is too long: ~{needed} ms to read but max_duration_ms is "
                f"{self.max_duration_ms}"
            )
        _raise(problems)
        return self


class AudioPlan(_Model):
    music_asset_id: str | None = Field(max_length=64)
    keep_source_audio: bool
    ducking: bool
    voiceover: Voiceover


class Tracks(_Model):
    video: list[VideoClip] = Field(min_length=1, max_length=MAX_VIDEO_CLIPS)
    text: list[TextOverlay] = Field(max_length=20)
    audio: AudioPlan


class Timeline(_Model):
    # schema_version, concept_id, pillar and target_duration_ms are derived by code
    # (planning/derive.py); the planner is not asked for them.
    schema_version: Literal["1.0"] = Field(json_schema_extra={"derived": True})
    concept_id: str = Field(min_length=1, max_length=64, json_schema_extra={"derived": True})
    title: str = Field(min_length=1, max_length=120)
    pillar: Pillar = Field(json_schema_extra={"derived": True})
    target_duration_ms: int = Field(
        ge=MIN_TARGET_DURATION_MS, le=MAX_TARGET_DURATION_MS, json_schema_extra={"derived": True}
    )
    hook: str = Field(min_length=1, max_length=160)
    tracks: Tracks
    caption: str = Field(min_length=1, max_length=MAX_CAPTION_CHARS)
    hashtags: list[str] = Field(max_length=10)
    claims: list[Claim] = Field(max_length=10)
    editor_notes: list[str] = Field(max_length=10)
    # True: a 2.5 s end card with the saved restaurant info follows the script; None: the
    # format's default (filled in when the draft is stored, planning/service.py).
    end_card: bool | None = None

    @property
    def scene_ids(self) -> list[str]:
        """Every scene the viewer sees: each clip's scene, then that clip's panels."""
        return [
            scene_id
            for clip in self.tracks.video
            for scene_id in (clip.scene_id, *(panel.scene_id for panel in clip.panels))
        ]

    def labels(self) -> list[tuple[str, str]]:
        """(scene id, label) of every panel label; a clip's own label first."""
        found: list[tuple[str, str]] = []
        for clip in self.tracks.video:
            if clip.label:
                found.append((clip.scene_id, clip.label))
            found += [(panel.scene_id, panel.label) for panel in clip.panels if panel.label]
        return found

    @model_serializer(mode="wrap")
    def _dump(self, handler: SerializerFunctionWrapHandler) -> Any:
        return _compact(handler(self), _TIMELINE_DEFAULTS)

    @property
    def duration_ms(self) -> int:
        return sum(clip.duration_ms for clip in self.tracks.video)

    @field_validator("hashtags", mode="before")
    @classmethod
    def _normalize_hashtags(cls, value: Any) -> Any:
        """A stray leading '#' or whitespace is cosmetic, never a failure (and a lone '#' is
        dropped); a '#' or space INSIDE a tag is still rejected by `_consistent`."""
        if not isinstance(value, list):
            return value
        cleaned = [
            _HASHTAG_PREFIX.sub("", tag).strip() if isinstance(tag, str) else tag for tag in value
        ]
        return [tag for tag in cleaned if tag != ""]

    @model_validator(mode="after")
    def _consistent(self, info: ValidationInfo) -> Self:
        ctx = _context(info)
        if ctx is None:
            raise ValueError("timeline validation needs the planning context (locked shortlist)")
        problems: list[str] = []
        if self.pillar != ctx.pillar:
            problems.append(f"pillar '{self.pillar}' is not the requested pillar '{ctx.pillar}'")
        if ctx.concept_id is not None and self.concept_id != ctx.concept_id:
            problems.append(f"concept_id must be '{ctx.concept_id}'")
        if _words(self.hook) > MAX_HOOK_WORDS:
            problems.append(f"hook has {_words(self.hook)} words; at most {MAX_HOOK_WORDS}")
        for tag in self.hashtags:
            if not tag or "#" in tag or any(ch.isspace() for ch in tag):
                problems.append(f"hashtag {tag!r} must be one word without '#'")
        problems += self._clip_problems()
        total = self.duration_ms
        if abs(total - self.target_duration_ms) > DURATION_TOLERANCE_MS:
            problems.append(
                f"timeline lasts {total} ms but target_duration_ms is {self.target_duration_ms}"
            )
        for overlay in self.tracks.text:
            if overlay.end_ms > total:
                problems.append(
                    f"text overlay '{overlay.text}' ends at {overlay.end_ms} ms, after the "
                    f"timeline end ({total} ms)"
                )
        if not any(o.style == "hook_primary" and o.start_ms == 0 for o in self.tracks.text):
            problems.append("the hook needs a hook_primary text overlay starting at 0 ms")
        problems += self._audio_problems(ctx, total)
        problems += self._undeclared_dishes(ctx)
        problems += self._uncut_dish_evidence()
        problems += label_problems(self, ctx.menu_terms)
        _raise(problems)
        return self

    def _clip_problems(self) -> list[str]:
        problems: list[str] = []
        expected = 0
        seen: set[str] = set()
        for index, clip in enumerate(self.tracks.video):
            if clip.timeline_in_ms != expected:
                problems.append(
                    f"video clips must be contiguous: clip {index} starts at "
                    f"{clip.timeline_in_ms} ms, expected {expected} ms"
                )
            expected = clip.timeline_in_ms + clip.duration_ms
            if clip.scene_id in seen:
                problems.append(f"scene '{clip.scene_id}' is used more than once")
            seen.add(clip.scene_id)
            for panel in clip.panels:
                if panel.scene_id in seen:
                    problems.append(f"scene '{panel.scene_id}' is used more than once")
                seen.add(panel.scene_id)
        return problems

    def _audio_problems(self, ctx: PlanningContext, total: int) -> list[str]:
        problems: list[str] = []
        audio = self.tracks.audio
        if audio.music_asset_id is not None and audio.music_asset_id not in ctx.music_asset_ids:
            problems.append(
                f"music_asset_id '{audio.music_asset_id}' is not in the licensed music library; "
                "use null"
            )
        vo = audio.voiceover
        if not vo.enabled:
            return problems
        if not ctx.voiceover_allowed:
            problems.append("a voice-over is not allowed for this draft; set enabled=false")
        limit = int(min(self.target_duration_ms, total) * MAX_VOICEOVER_SHARE)
        if vo.max_duration_ms > limit:
            problems.append(
                f"voice-over max_duration_ms {vo.max_duration_ms} exceeds 30% of the duration "
                f"({limit} ms)"
            )
        if vo.start_ms is not None and vo.start_ms + vo.max_duration_ms > total:
            problems.append(f"voice-over runs past the end of the timeline ({total} ms)")
        return problems

    def _uncut_dish_evidence(self) -> list[str]:
        """A dish name is grounded only by the clip text of a scene the viewer actually sees."""
        clips = set(self.scene_ids)  # panels are seen too
        return [
            f"dish_name claim '{claim.dish_name}' cites scene_text '{citation.ref}', which is "
            "not a clip of the timeline; cite a scene used in tracks.video or omit the name"
            for claim in self.claims
            if claim.kind == "dish_name"
            for citation in claim.evidence
            if citation.kind == "scene_text" and citation.ref not in clips
        ]

    def _undeclared_dishes(self, ctx: PlanningContext) -> list[str]:
        if not ctx.menu_terms:
            # Fail closed: without an approved menu a dish name cannot be told from any word.
            return [MENU_MISSING_MESSAGE]
        shown = [self.title, self.hook, self.caption, *(o.text for o in self.tracks.text)]
        shown += [label for _, label in self.labels()]
        if self.tracks.audio.voiceover.script:
            shown.append(self.tracks.audio.voiceover.script)
        mentioned: set[str] = set()
        for text in shown:
            mentioned |= find_dish_mentions(text, ctx.menu_terms)
        declared: set[str] = set()
        for claim in self.claims:
            if claim.kind == "dish_name" and claim.dish_name:
                declared |= find_dish_mentions(claim.dish_name, ctx.menu_terms)
        return [
            f"dish name '{name}' appears in the hook/overlays/caption/voice-over without a "
            "dish_name claim; add a claim with evidence or use a generic description"
            for name in sorted(mentioned - declared)
        ]


def label_problems(timeline: Timeline, terms: Mapping[str, str]) -> list[str]:
    """A dish named in a panel label needs a `dish_name` claim citing THAT panel's scene_text
    (the viewer reads the name over that scene). Without menu terms the undeclared-dish check
    already fails closed."""
    if not terms:
        return []
    cited: dict[str, set[str]] = {}
    for claim in timeline.claims:
        if claim.kind != "dish_name" or not claim.dish_name:
            continue
        names = find_dish_mentions(claim.dish_name, terms)
        for citation in claim.evidence:
            if citation.kind == "scene_text":
                cited.setdefault(citation.ref, set()).update(names)
    return [
        f"panel label '{label}' names '{name}' but no dish_name claim cites scene_text "
        f"'{scene_id}' (the scene in that panel); cite it or use a generic label"
        for scene_id, label in timeline.labels()
        for name in sorted(find_dish_mentions(label, terms))
        if name not in cited.get(scene_id, set())
    ]


# ---------------------------------------------------------------------- planner answer


class Beat(_Model):
    role: BeatRole
    # start_ms, end_ms and scene_ids are derived by code from the clips the beat covers
    # (planning/derive.py); the planner writes `clips` (a count) instead.
    start_ms: int = Field(ge=0, json_schema_extra={"derived": True})
    end_ms: int = Field(gt=0, json_schema_extra={"derived": True})
    description: str = Field(min_length=1, max_length=300)
    # Up to the 40-clip track limit: a fast_montage `food` beat holds many short clips.
    scene_ids: list[str] = Field(
        min_length=1, max_length=MAX_VIDEO_CLIPS, json_schema_extra={"derived": True}
    )


def _formula_problems(pillar: str, roles: list[str]) -> list[str]:
    """Spec §9: the two pillar formulas (formats `story` and `space`), unchanged messages."""
    formula = FORMULAS[pillar]
    problems = [f"'{role}' is not a {pillar} beat" for role in roles if role not in formula.roles]
    if roles[0] != formula.opening:
        problems.append(f"{pillar} must open with a '{formula.opening}' beat")
    if not set(formula.middle) & set(roles):
        problems.append(f"{pillar} needs at least one {' or '.join(formula.middle)} beat")
    for role in formula.required:
        if role not in roles:
            problems.append(f"{pillar} needs a '{role}' beat")
    if roles[-1] != formula.ending:
        problems.append(f"{pillar} must end with a '{formula.ending}' beat")
    return problems


def _text_problems(timeline: Timeline, fmt: VideoFormat) -> list[str]:
    overlays = timeline.tracks.text
    problems: list[str] = []
    if fmt.max_body_overlays is not None:
        count = sum(1 for overlay in overlays if overlay.style == "body")
        if count > fmt.max_body_overlays:
            problems.append(
                f"{fmt.key} keeps text short: at most {fmt.max_body_overlays} body overlays, "
                f"got {count}"
            )
    if fmt.no_quotes:
        problems += [
            f"overlay '{overlay.text}' quotes someone; {fmt.key} never puts words in a guest's "
            "mouth"
            for overlay in overlays
            if any(mark in overlay.text for mark in QUOTE_MARKS)
        ]
    placed = [(effective_position(o.style, o.position, fmt), o) for o in overlays]
    for index, (where, first) in enumerate(placed):
        for other_where, second in placed[index + 1 :]:
            together = first.start_ms < second.end_ms and second.start_ms < first.end_ms
            if where == other_where and together:
                problems.append(
                    f"overlays '{first.text}' and '{second.text}' overlap at the {where}; move "
                    "one (position) or show them one after the other"
                )
    return problems


def _effect_problems(timeline: Timeline, fmt: VideoFormat) -> list[str]:
    """Only the effects the format declares (planning/formats.py); defaults are always fine."""
    problems = [
        f"text animation '{overlay.animation}' of '{overlay.text}' is not used in {fmt.key}; use "
        f"one of {sorted(fmt.allowed_animations)}"
        for overlay in timeline.tracks.text
        if overlay.animation not in fmt.allowed_animations
    ]
    for clip in timeline.tracks.video:
        if clip.motion not in fmt.allowed_motions:
            problems.append(
                f"motion '{clip.motion}' of scene '{clip.scene_id}' is not used in {fmt.key}; "
                f"use one of {sorted(fmt.allowed_motions)}"
            )
        if clip.look not in fmt.allowed_looks:
            problems.append(
                f"look '{clip.look}' of scene '{clip.scene_id}' is not used in {fmt.key}; "
                f"use one of {sorted(fmt.allowed_looks)}"
            )
        if clip.layout not in fmt.allowed_layouts:
            problems.append(
                f"layout '{clip.layout}' of scene '{clip.scene_id}' is not used in {fmt.key}; "
                f"use one of {sorted(fmt.allowed_layouts)}"
            )
    collages = [clip.scene_id for clip in timeline.tracks.video if clip.layout != "single"]
    if len(collages) > fmt.max_panel_clips:
        problems.append(
            f"{fmt.key} shows at most {fmt.max_panel_clips} multi-panel clips; got {len(collages)} "
            f"(clips of scenes {collages}); keep at most {fmt.max_panel_clips} and give the rest "
            "layout 'single' with no panels"
        )
    return problems


def _dish_key(name: str, terms: Mapping[str, str]) -> str:
    found = sorted(find_dish_mentions(name, terms)) if terms else []
    return found[0] if found else " ".join(name.casefold().split())


class TimelineDraft(_Model):
    """Claude's timeline answer: story beats (Spec §9, per video format) + the §10 timeline."""

    beats: list[Beat] = Field(min_length=2, max_length=12)
    timeline: Timeline

    @model_validator(mode="after")
    def _story(self, info: ValidationInfo) -> Self:
        pillar = self.timeline.pillar
        ctx = _context(info)
        requested = ctx.video_format if ctx is not None else None
        fmt = resolve_format(requested, pillar)
        roles: list[str] = [beat.role for beat in self.beats]
        problems: list[str] = []
        if requested is not None and (fmt is None or fmt.key != requested):
            problems.append(f"unknown video format '{requested}'")
        elif fmt is not None and pillar not in fmt.pillars:
            problems.append(f"format '{fmt.key}' does not fit pillar '{pillar}'")
        if fmt is None or fmt.legacy:
            problems += _formula_problems(pillar, roles)
        else:
            problems += self._format_problems(fmt, ctx)
        if fmt is not None:
            problems += [
                f"transition '{clip.transition_out}' after scene '{clip.scene_id}' is not used "
                f"in {fmt.key}; use one of {sorted(fmt.transitions)}"
                for clip in self.timeline.tracks.video[:-1]
                if clip.transition_out not in fmt.transitions
            ]
            problems += _effect_problems(self.timeline, fmt)
        problems += self._timing_problems()
        _raise(problems)
        return self

    def _format_problems(self, fmt: VideoFormat, ctx: PlanningContext | None) -> list[str]:
        timeline = self.timeline
        roles = [beat.role for beat in self.beats]
        problems = [
            f"'{role}' is not a {fmt.key} beat"
            for role in dict.fromkeys(roles)
            if role not in fmt.roles
        ]
        if not problems and not match_steps(roles, fmt.steps):
            problems.append(
                f"{fmt.key} beats must follow {sequence_text(fmt)}; got {' -> '.join(roles)}"
            )
        clips: Counter[str] = Counter()
        for beat in self.beats:
            clips[beat.role] += len(beat.scene_ids)
        for role, low, high in fmt.role_clips:
            if not low <= clips[role] <= high:
                problems.append(f"{fmt.key} needs {low}-{high} '{role}' clips; got {clips[role]}")
        shortest, longest = fmt.shot_ms
        problems += [
            f"shot of scene '{clip.scene_id}' lasts {clip.duration_ms} ms; {fmt.key} shots last "
            f"{shortest}-{longest} ms"
            for clip in timeline.tracks.video
            if not shortest <= clip.duration_ms <= longest
        ]
        first, last = fmt.duration_ms
        if not first <= timeline.target_duration_ms <= last:
            problems.append(
                f"{fmt.key} lasts {first}-{last} ms; the clips last {timeline.duration_ms} ms"
            )
        problems += _text_problems(timeline, fmt)
        if fmt.min_dishes:
            problems += self._dish_items(fmt, ctx.menu_terms if ctx is not None else {})
        return problems

    def _dish_items(self, fmt: VideoFormat, terms: Mapping[str, str]) -> list[str]:
        """top3: every item beat shows a dish named by a (non-flagged) dish_name claim."""
        named: dict[str, str] = {}
        for claim in self.timeline.claims:
            if claim.kind != "dish_name" or not claim.dish_name or claim.human_review:
                continue
            for citation in claim.evidence:
                if citation.kind == "scene_text":
                    named.setdefault(citation.ref, _dish_key(claim.dish_name, terms))
        problems: list[str] = []
        dishes: list[str] = []
        items = [beat for beat in self.beats if beat.role == "item"]
        for number, beat in enumerate(items, 1):
            found = sorted({named[s] for s in beat.scene_ids if s in named})
            if found:
                dishes.append(found[0])
            else:
                problems.append(
                    f"item {number} names no dish: add a dish_name claim citing the scene_text "
                    "of one of its scenes"
                )
        if len(set(dishes)) < fmt.min_dishes:
            problems.append(
                f"{fmt.key} needs {fmt.min_dishes} different dishes, one per item; "
                f"got {len(set(dishes))}"
            )
        return problems

    def _timing_problems(self) -> list[str]:
        problems: list[str] = []
        total = self.timeline.duration_ms
        clip_ids = [clip.scene_id for clip in self.timeline.tracks.video]
        covered: set[str] = set()
        previous_end = 0
        for index, beat in enumerate(self.beats):
            if beat.end_ms <= beat.start_ms:
                problems.append(f"beat {index} ({beat.role}) must end after it starts")
            if index == 0 and beat.start_ms != 0:
                problems.append("the first beat must start at 0 ms")
            if beat.start_ms < previous_end:
                problems.append(f"beat {index} ({beat.role}) overlaps the previous beat")
            if beat.end_ms > total:
                problems.append(f"beat {index} ({beat.role}) ends after the timeline ({total} ms)")
            previous_end = beat.end_ms
            for scene_id in beat.scene_ids:
                if scene_id not in clip_ids:
                    problems.append(
                        f"beat {index} ({beat.role}) references scene '{scene_id}' that is not a "
                        "clip of the timeline"
                    )
                covered.add(scene_id)
        if self.beats and total - self.beats[-1].end_ms > DURATION_TOLERANCE_MS:
            problems.append("the last beat must reach the end of the timeline")
        for scene_id in clip_ids:
            if scene_id not in covered:
                problems.append(f"clip scene '{scene_id}' belongs to no beat")
        return problems


def timeline_warnings(timeline: Timeline, ctx: PlanningContext) -> list[str]:
    """Soft editorial rules (Spec §9.3) worth showing to the reviewer; never blocking. The shot
    range is a guideline only for the legacy formats (the others enforce it as an error)."""
    warnings: list[str] = []
    fmt = resolve_format(ctx.video_format, timeline.pillar)
    if fmt is None or fmt.legacy:
        low, high = fmt.shot_ms if fmt is not None else (SHOT_MIN_MS, SHOT_MAX_MS)
        for clip in timeline.tracks.video:
            if not low <= clip.duration_ms <= high:
                warnings.append(
                    f"shot of scene '{clip.scene_id}' lasts {clip.duration_ms} ms (usual "
                    f"{low}-{high} ms)"
                )
    available = {bounds.source_video_id for bounds in ctx.scenes.values()}
    total = timeline.duration_ms
    if fmt is not None and fmt.legacy and total > LEGACY_SOFT_MAX_MS:
        warnings.append(f"video lasts {total} ms (guideline for {fmt.key}: at most 35 s)")
    if len(available) > 1 and total > 0:
        per_source: dict[str, int] = {}
        for clip in timeline.tracks.video:
            bounds = ctx.scenes.get(clip.scene_id)
            if bounds is not None:
                per_source[bounds.source_video_id] = (
                    per_source.get(bounds.source_video_id, 0) + clip.duration_ms
                )
        for source, used in sorted(per_source.items()):
            if used / total > MAX_SOURCE_SHARE:
                warnings.append(
                    f"source video {source} fills {used * 100 // total}% of the duration "
                    "(guideline 30%)"
                )
    spots = [clip.timeline_in_ms for clip in timeline.tracks.video if clip.motion == "spotlight"]
    for earlier, later in zip(spots, spots[1:], strict=False):
        if later - earlier < SPOTLIGHT_WINDOW_MS:
            warnings.append(
                f"spotlight at {earlier} ms and again at {later} ms (guideline: at most one per "
                f"{SPOTLIGHT_WINDOW_MS // 1000} s)"
            )
    warnings += _panel_text_warnings(timeline)
    warnings += _read_time_warnings(timeline)
    warnings += _repeated_transition_warnings(timeline)
    warnings += _motion_share_warnings(timeline)
    return warnings


def _read_time_warnings(timeline: Timeline) -> list[str]:
    """A text still too short to read after the house rules lengthened it (planning/effects.py):
    the warning says how long it is shown and how long its words need. Never blocking."""
    found: list[str] = []
    for index, overlay in enumerate(timeline.tracks.text):
        shown = overlay.end_ms - overlay.start_ms
        needed = reading_ms(overlay.text)
        if shown < needed:
            found.append(
                f"text overlay {index} '{overlay.text}' lasts {shown} ms; "
                f"{len(tokens(overlay.text))} words need about {needed} ms to read"
            )
    return found


def _repeated_transition_warnings(timeline: Timeline) -> list[str]:
    """The same transition (not a cut) more than MAX_SAME_TRANSITION_RUN times in a row. The last
    clip has no transition after it, so it does not count. One warning per run."""
    found: list[str] = []
    run = 0
    previous: str | None = None
    for index, clip in enumerate(timeline.tracks.video[:-1]):
        kind = clip.transition_out
        if kind == "cut":
            run = 0
        elif kind == previous:
            run += 1
        else:
            run = 1
        previous = kind
        if run == MAX_SAME_TRANSITION_RUN + 1:
            found.append(
                f"transition '{kind}' is used more than {MAX_SAME_TRANSITION_RUN} times in a row "
                f"(up to the clip of scene '{clip.scene_id}', clip {index}); guideline: vary them"
            )
    return found


def _motion_share_warnings(timeline: Timeline) -> list[str]:
    """More than MAX_MOVING_SHARE of the one-scene clips carry a motion: the video stops feeling
    still anywhere. A warning only."""
    single = [clip for clip in timeline.tracks.video if clip.layout == "single"]
    moving = sum(1 for clip in single if clip.motion != "none")
    if single and moving > MAX_MOVING_SHARE * len(single):
        return [
            f"{moving} of {len(single)} one-scene clips have a motion "
            f"({moving * 100 // len(single)}%; guideline: at most {round(MAX_MOVING_SHARE * 100)}%)"
        ]
    return []


def _panel_text_warnings(timeline: Timeline) -> list[str]:
    """A hook/CTA overlay on screen during a multi-panel clip crowds the collage: on a layout with
    labels (split2/split3) the renderer may leave a panel label out for lack of a free place, on
    the others (grid4, side2, pip, polaroid; no labels) the text covers part of the panels. The
    timeline prompt asks Claude to avoid it."""
    found: list[str] = []
    for clip in timeline.tracks.video:
        if clip.layout == "single":
            continue
        end = clip.timeline_in_ms + clip.duration_ms
        for overlay in timeline.tracks.text:
            if (
                overlay.style != "body"
                and overlay.start_ms < end
                and overlay.end_ms > clip.timeline_in_ms
            ):
                effect = (
                    "so its panel labels may be left out"
                    if clip.layout in LABEL_LAYOUTS
                    else "so it covers part of the clip's panels"
                )
                found.append(
                    f"{overlay.style} text '{overlay.text}' ({overlay.start_ms}-{overlay.end_ms} "
                    f"ms) is on screen during the {clip.layout} clip of scene "
                    f"'{clip.scene_id}', {effect}; put the CTA on the next clip or the end card"
                )
    return found


# ---------------------------------------------------------------------- concepts


REVIEW_REASON_CHARS = 200


class ConceptDraft(_Model):
    title: str = Field(min_length=1, max_length=120)
    pillar: Pillar
    hook: str = Field(min_length=1, max_length=160)
    summary: str = Field(min_length=1, max_length=800)
    angle: str = Field(min_length=1, max_length=300)
    # Natural-language scene searches (Vietnamese) used to build the shortlist.
    scene_queries: list[str] = Field(min_length=1, max_length=8)
    # A dish to look for: a retrieval hint, never a claim.
    dish_focus: str | None = Field(max_length=120)
    novelty_note: str = Field(min_length=1, max_length=300)
    human_review: bool
    # Why the AI doubts the idea, in one short Vietnamese sentence; shown to staff as plain text.
    # Optional: a flag without a reason (older ideas, a model that left it out) is still valid.
    human_review_reason: str | None = Field(default=None, max_length=REVIEW_REASON_CHARS)
    # The video format the concept is written for: one of the offered formats; None = the first.
    format: FormatKey | None = None

    @field_validator("human_review_reason", mode="before")
    @classmethod
    def _cut_long_reason(cls, value: Any) -> Any:
        """A reason over 200 characters is cut, not refused: it is only shown to staff, and a
        refusal would cost the whole batch a repair call."""
        if isinstance(value, str):
            return value.strip()[:REVIEW_REASON_CHARS].rstrip()
        return value

    @field_validator("human_review_reason")
    @classmethod
    def _blank_reason_is_none(cls, value: str | None) -> str | None:
        return value or None

    @model_validator(mode="after")
    def _requested(self, info: ValidationInfo) -> Self:
        problems: list[str] = []
        if _words(self.hook) > MAX_HOOK_WORDS:
            problems.append(f"hook has {_words(self.hook)} words; at most {MAX_HOOK_WORDS}")
        if any(not query.strip() or len(query) > 120 for query in self.scene_queries):
            problems.append("scene_queries must be non-empty and at most 120 characters")
        ctx = _context(info)
        if ctx is not None and self.pillar != ctx.pillar:
            problems.append(f"pillar '{self.pillar}' is not the requested pillar '{ctx.pillar}'")
        if (
            ctx is not None
            and self.format is not None
            and ctx.format_candidates
            and self.format not in ctx.format_candidates
        ):
            problems.append(
                f"format '{self.format}' is not one of the offered formats "
                f"{list(ctx.format_candidates)}"
            )
        _raise(problems)
        return self


class ConceptBatch(_Model):
    concepts: list[ConceptDraft] = Field(min_length=3, max_length=5)

    @model_validator(mode="after")
    def _distinct(self) -> Self:
        titles = [concept.title.casefold() for concept in self.concepts]
        if len(set(titles)) != len(titles):
            raise ValueError("concept titles must be distinct")
        return self


@dataclass(frozen=True)
class SalvagedConcepts:
    """The valid ideas of a rejected batch and, per dropped idea, its position, title and why."""

    concepts: list[ConceptDraft]
    dropped: list[dict[str, Any]]


def _breaks_the_request(item: Mapping[str, Any], ctx: PlanningContext) -> bool:
    """An idea for another pillar or a format that was not offered: Claude misread the request,
    so the batch is not trusted (these rules are never relaxed by dropping the idea)."""
    if item.get("pillar") != ctx.pillar:
        return True
    fmt = item.get("format")
    if fmt is None:
        return False
    offered = ctx.format_candidates
    return fmt not in FORMAT_KEYS or bool(offered and fmt not in offered)


def salvage_concepts(data: Any, ctx: PlanningContext) -> SalvagedConcepts | None:
    """Keep the valid ideas of a `ConceptBatch` answer that failed validation only on per-idea
    content (hook too long, a field over its limit, a repeated title): one bad idea must not throw
    away the others. None when the batch itself is wrong (not 3-5 ideas), an idea breaks the
    request (pillar, offered format), or no idea is valid."""
    items = data.get("concepts") if isinstance(data, dict) else None
    if not isinstance(items, list) or not 3 <= len(items) <= 5:
        return None
    kept: list[ConceptDraft] = []
    dropped: list[dict[str, Any]] = []
    for index, item in enumerate(items):
        if not isinstance(item, dict):
            dropped.append({"index": index, "title": None, "reasons": ["not an object"]})
            continue
        if _breaks_the_request(item, ctx):
            return None
        title = item.get("title") if isinstance(item.get("title"), str) else None
        try:
            draft = validate_output(ConceptDraft, item, ctx)
        except ValidationError as exc:
            reasons = []
            for error in exc.errors(include_url=False):
                where = ".".join(str(part) for part in error["loc"])
                message = str(error["msg"]).removeprefix("Value error, ")
                reasons.append(f"{where}: {message}" if where else message)
            dropped.append({"index": index, "title": title, "reasons": reasons})
            continue
        if any(draft.title.casefold() == other.title.casefold() for other in kept):
            dropped.append(
                {"index": index, "title": title, "reasons": ["title repeats an earlier idea"]}
            )
            continue
        kept.append(draft)
    return SalvagedConcepts(kept, dropped) if kept else None


# ---------------------------------------------------------------------- editorial QC (§17.2)

QcCode = Literal[
    "hook_mismatch",
    "unclear_without_sound",
    "unverified_claim",
    "repetitive",
    "over_promotional",
    "weak_ending",
    "voiceover_redundant",
    "voiceover_tone",
    "pacing",
    "other",
]


class QcIssue(_Model):
    code: QcCode
    severity: Literal["error", "warning"]
    message: str = Field(min_length=1, max_length=500)
    at_ms: int | None = Field(default=None, ge=0)


class EditorialQcResult(_Model):
    decision: Literal["pass", "revise", "human_review"]
    summary: str = Field(min_length=1, max_length=800)
    issues: list[QcIssue] = Field(max_length=20)

    @model_validator(mode="after")
    def _decision(self) -> Self:
        if self.decision == "pass" and any(i.severity == "error" for i in self.issues):
            raise ValueError("decision 'pass' cannot carry error issues")
        if self.decision != "pass" and not self.issues:
            raise ValueError(f"decision '{self.decision}' needs at least one issue")
        return self


# ---------------------------------------------------------------------- JSON schema


def json_schema_for(model: type[BaseModel], *, hide_derived: bool = False) -> dict[str, Any]:
    """The model's JSON schema with `$defs` inlined (structured-output friendly).

    Fields marked `code_only` are never shown. Fields marked `derived` (code computes them,
    planning/derive.py) are shown unless `hide_derived`, which also drops them from `required`;
    the marker itself never reaches the schema."""
    schema = model.model_json_schema()
    defs: dict[str, Any] = schema.pop("$defs", {})

    def hidden(prop: Any) -> bool:
        if not isinstance(prop, dict):
            return False
        return bool(prop.get("code_only")) or (hide_derived and bool(prop.get("derived")))

    def inline(node: Any) -> Any:
        if isinstance(node, dict):
            ref = node.get("$ref")
            if isinstance(ref, str) and ref.startswith("#/$defs/"):
                target = copy.deepcopy(defs[ref.removeprefix("#/$defs/")])
                extra = {k: v for k, v in node.items() if k != "$ref"}
                return inline({**target, **extra})
            out = {
                key: inline(value)
                for key, value in node.items()
                if not (key == "title" and isinstance(value, str))
            }
            if isinstance(out.get("properties"), dict):
                shown = {name: prop for name, prop in out["properties"].items() if not hidden(prop)}
                out["properties"] = {
                    name: (
                        {k: v for k, v in prop.items() if k != "derived"}
                        if isinstance(prop, dict)
                        else prop
                    )
                    for name, prop in shown.items()
                }
                if isinstance(out.get("required"), list):
                    out["required"] = [name for name in out["required"] if name in shown]
                    if not out["required"]:
                        del out["required"]
            return out
        if isinstance(node, list):
            return [inline(item) for item in node]
        return node

    result: dict[str, Any] = inline(schema)
    return result
