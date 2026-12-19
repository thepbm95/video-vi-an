"""`TimelineValidator`: the render gate (Spec §10 "Validator không cho render nếu...").

The planner's schema already checks a timeline when Claude answers. Rendering happens later and
the database may have moved on (a scene was blocked or superseded by a re-analysis, the menu
changed, a source file is gone, an earlier draft was exported), so this validator re-checks the
draft against the CURRENT state, each finding carrying a stable code:

- `missing_scene`, `scene_blocked`, `source_unavailable`, `source_bounds` (the clip runs past
  the end of its source file);
- `repeated_recent_scene` (a scene of the previous APPROVED export inside the reuse window,
  Spec §9.3; renders of this very timeline and drafts that were never approved do not count);
- `unverified_dish` (every dish claim is re-resolved by the deterministic `EvidenceResolver`
  against the clip text of the scenes it cites, and a claim flagged `human_review` blocks too,
  unless a person approved exactly that claim: `planning/claim_review.py`),
  `unverified_claim`, `undeclared_dish`;
- `music_not_approved`, `music_unavailable` (music only by the id of an active, licensed asset);
- `text_safe_zone` (with `render_text_looks`, a look the renderer draws is judged by its
  picture's box: `look_layout.text_box`); with it, error `look_label_unverified` (a label look
  16b/16c over a clip with no verified dish: `look_layout.unverified_labels`) and warning
  `look_cost_capped` (a look over the per-video cap of costly looks is drawn with a fade:
  `look_motion.capped_overlays`); warning `panel_label_dropped` (a panel label
  with no place clear of the clip's on-screen text is left out of the picture: the renderer's
  own `filtergraph.place_panel_labels` decides, so both name the same labels. The validator does
  not probe the sources, so it judges with the PLANNED transition overlaps; the renderer may
  shorten one to the footage left (never longer), so the validator never misses a label the
  render leaves out, and at worst warns about one the render can still draw);
  warning `pip_over_text` (a `pip` inset that meets on-screen text in every corner:
  `filtergraph.place_pips` decides, judged the same way);
  warning `polaroid_over_text` (no layout of a `polaroid` clip's cards keeps them clear of the
  on-screen text: `filtergraph.place_polaroids`, judged the same way);
- warnings `annotation_not_drawn` (a ring or arrow while `render_text_looks` is off) and
  `annotation_skipped` (one the renderer leaves out: `annotations.place_annotations`);
- `voiceover_limit` (at most 2 lines, 8 s, 30% of the video, inside the timeline);
- panel scenes get every scene check (path `tracks.video[i].panels[k]`); a dish in a panel label
  needs a claim citing that panel (`undeclared_dish`); warning `end_card_skipped` when the end
  card is on but no restaurant info is saved (Cài đặt > Thông tin nhà hàng).

The purely structural rules (contiguous clips, no scene twice, timecodes inside the scene, total
within tolerance of the target, the hook overlay at 0 ms, overlays inside the timeline) are not
repeated here: `RenderService.timeline_draft` applies the planning schema (`planning/schemas.py`)
to the stored timeline right before `validate`, and that is their only gate.

Errors block the render; warnings (soft rules of §9.3, the smart-crop fallback) never do.
"""

import uuid
from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from vian_studio.brand.restaurant import RestaurantInfo, load_restaurant_info
from vian_studio.config import Settings, resolve_under_data_root
from vian_studio.domain.enums import MusicAssetStatus
from vian_studio.domain.errors import UnsafePathError
from vian_studio.domain.menu_messages import MENU_MISSING_MESSAGE
from vian_studio.intelligence.corrections import removed_by_scene
from vian_studio.intelligence.dish_labels import owner_dishes_by_ref
from vian_studio.intelligence.eligibility import EXCLUDED_SOURCE_STATUSES
from vian_studio.intelligence.regions import needs_lid_time
from vian_studio.models import MusicAsset, Scene, SourceVideo, Timeline
from vian_studio.planning.claim_recheck import current_approved_indices
from vian_studio.planning.claims import (
    ClaimChecker,
    DishResolver,
    find_dish_mentions,
    menu_terms,
    scene_clip_text,
)
from vian_studio.planning.effects import STEAM_NEEDS_LID_TIME
from vian_studio.planning.formats import format_of
from vian_studio.planning.schemas import (
    MAX_VOICEOVER_LINES,
    MAX_VOICEOVER_MS,
    MAX_VOICEOVER_SHARE,
    VOICEOVER_MS_PER_WORD,
    PlanningContext,
    SceneBounds,
    TimelineDraft,
    animated_scene_min_ms,
    label_problems,
    timeline_warnings,
    voiceover_lines,
)
from vian_studio.rendering.annotations import place_annotations
from vian_studio.rendering.audio_policy import music_asset_id
from vian_studio.rendering.filtergraph import (
    place_panel_labels,
    place_pips,
    place_polaroids,
)
from vian_studio.rendering.look_layout import DEFAULT_FONT_PACK, text_box, unverified_labels
from vian_studio.rendering.look_motion import capped_overlays, expensive_limit
from vian_studio.rendering.music import is_usable
from vian_studio.rendering.subtitles import (
    ApproxMeasure,
    PillowMeasure,
    TextLayouter,
    find_font,
)
from vian_studio.rendering.text_collide import (
    OVERLAP_WARNING,
    meeting_pairs,
    separate_texts,
)
from vian_studio.repositories import (
    BrandSnapshotRepository,
    SceneUsageRepository,
)

Severity = Literal["error", "warning"]


@dataclass(frozen=True)
class ValidationIssue:
    code: str
    severity: Severity
    message: str
    path: str | None = None

    def to_json(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "severity": self.severity,
            "message": self.message,
            "path": self.path,
        }


@dataclass(frozen=True)
class ValidationReport:
    issues: tuple[ValidationIssue, ...] = ()

    @property
    def errors(self) -> tuple[ValidationIssue, ...]:
        return tuple(issue for issue in self.issues if issue.severity == "error")

    @property
    def warnings(self) -> tuple[ValidationIssue, ...]:
        return tuple(issue for issue in self.issues if issue.severity == "warning")

    @property
    def ok(self) -> bool:
        return not self.errors

    def to_json(self) -> dict[str, Any]:
        return {"ok": self.ok, "issues": [issue.to_json() for issue in self.issues]}

    def summary(self) -> str:
        return "; ".join(f"{i.code}: {i.message}" for i in self.errors) or "valid"


@dataclass(frozen=True)
class SceneRow:
    scene: Scene
    source: SourceVideo


def load_scene_rows(session: Session, scene_ids: list[str]) -> dict[str, SceneRow]:
    """Scene + source rows for the ids that are valid UUIDs and exist, keyed by the given id."""
    keys: dict[uuid.UUID, str] = {}
    for raw in scene_ids:
        try:
            keys[uuid.UUID(raw)] = raw
        except ValueError:
            continue
    if not keys:
        return {}
    stmt = (
        select(Scene, SourceVideo)
        .join(SourceVideo, Scene.source_video_id == SourceVideo.id)
        .where(Scene.id.in_(list(keys)))
    )
    return {keys[scene.id]: SceneRow(scene, source) for scene, source in session.execute(stmt)}


def approved_menu(session: Session) -> tuple[dict[str, str], frozenset[str]]:
    """(undeclared-name detection terms, item ids) of every item of the single approved
    snapshot, from one read."""
    items = BrandSnapshotRepository(session).approved_menu_items()
    terms = menu_terms(
        (item.canonical_name, [a for a in item.aliases if isinstance(a, str)]) for item in items
    )
    return terms, frozenset(str(item.id) for item in items)


def approved_menu_terms(session: Session) -> dict[str, str]:
    return approved_menu(session)[0]


class _Collector:
    def __init__(self) -> None:
        self.issues: list[ValidationIssue] = []

    def error(self, code: str, message: str, path: str | None = None) -> None:
        self.issues.append(ValidationIssue(code, "error", message, path))

    def warn(self, code: str, message: str, path: str | None = None) -> None:
        self.issues.append(ValidationIssue(code, "warning", message, path))


class TimelineValidator:
    def __init__(
        self,
        settings: Settings,
        factory: sessionmaker[Session],
        resolver: DishResolver,
        layouter: TextLayouter | None = None,
    ) -> None:
        self.settings = settings
        self.factory = factory
        self.resolver = resolver
        if layouter is None:
            font = find_font(settings)
            layouter = TextLayouter(
                PillowMeasure(font) if font is not None else ApproxMeasure(),
                balance=settings.render_text_looks,
            )
        self.layouter = layouter

    def validate(
        self, draft: TimelineDraft, *, timeline_id: uuid.UUID | None = None
    ) -> ValidationReport:
        """Check `draft` against the current database. `timeline_id` (the stored timeline, when
        known) keeps this timeline's own earlier renders out of the repetition rule."""
        found = _Collector()
        timeline = draft.timeline
        total = timeline.duration_ms
        with self.factory() as session:
            rows = load_scene_rows(session, timeline.scene_ids)
            removed = removed_by_scene(session, list(rows))
            owner = owner_dishes_by_ref(session, list(rows))
            previous = self._previous_export(session, timeline_id)
            terms, menu_ids = approved_menu(session)
            music_id = music_asset_id(timeline.tracks.audio, self.settings)
            music = self._load_music(session, music_id)
            music_known = music_id is not None
            approved = self._approved_claims(session, draft, timeline_id)
            video_format = self._stored_format(session, timeline_id, timeline.pillar)
            restaurant = load_restaurant_info(session) if timeline.end_card else None
        self._clips(found, draft, rows, previous)
        self._claims(found, draft, rows, menu_ids, approved, removed, owner)
        self._undeclared_dishes(found, draft, terms)
        self._music(found, music_id, music, music_known)
        self._text(found, draft)
        self._panel_labels(found, draft)
        self._annotations(found, draft)
        self._voiceover(found, draft, total)
        self._end_card(found, draft, restaurant)
        self._warnings(found, draft, rows, video_format)
        return ValidationReport(tuple(found.issues))

    # ------------------------------------------------------------------ database reads
    def _previous_export(self, session: Session, timeline_id: uuid.UUID | None) -> frozenset[str]:
        """Scenes of the most recent approved export (any age), ignoring renders of
        `timeline_id` itself (an unapproved review render is not an export)."""
        if self.settings.allow_consecutive_scene_reuse:
            return frozenset()
        scenes = SceneUsageRepository(session).previous_export_scene_ids(
            exclude_timeline_id=timeline_id
        )
        return frozenset(str(scene_id) for scene_id in scenes)

    @staticmethod
    def _approved_claims(
        session: Session, draft: TimelineDraft, timeline_id: uuid.UUID | None
    ) -> frozenset[int]:
        """Claims a person approved in the review flow (`planning/claim_review.py`); an approval
        only counts while the claim still has the content that was approved, and not when a
        later Báo sai report removed its dish from a scene it cites (newest person wins)."""
        if timeline_id is None:
            return frozenset()
        stored = session.get(Timeline, timeline_id)
        if stored is None:
            return frozenset()
        claims = [claim.model_dump(mode="json") for claim in draft.timeline.claims]
        return current_approved_indices(session, claims, stored.validation_report)

    @staticmethod
    def _stored_format(session: Session, timeline_id: uuid.UUID | None, pillar: str) -> str | None:
        """The format the stored draft was planned with (legacy formats for old drafts)."""
        if timeline_id is None:
            return None
        stored = session.get(Timeline, timeline_id)
        return format_of(stored.validation_report if stored is not None else None, pillar)

    @staticmethod
    def _load_music(session: Session, asset_id: str | None) -> MusicAsset | None:
        if asset_id is None:
            return None
        try:
            key = uuid.UUID(asset_id)
        except ValueError:
            return None
        asset = session.get(MusicAsset, key)
        if asset is not None:
            session.expunge(asset)
        return asset

    # ------------------------------------------------------------------ rules
    def _source_file(self, source: SourceVideo) -> Path | None:
        if not source.file_path:
            return None
        try:
            path = resolve_under_data_root(source.file_path, settings=self.settings)
        except UnsafePathError:
            return None
        return path if path.is_file() else None

    def _clips(
        self,
        found: _Collector,
        draft: TimelineDraft,
        rows: dict[str, SceneRow],
        previous: frozenset[str],
    ) -> None:
        for index, clip in enumerate(draft.timeline.tracks.video):
            path = f"tracks.video[{index}]"
            self._scene(
                found, clip.scene_id, clip.source_in_ms, clip.source_out_ms,
                rows.get(clip.scene_id), previous, path,
            )  # fmt: skip
            for number, panel in enumerate(clip.panels):
                self._scene(
                    found, panel.scene_id, panel.source_in_ms, panel.source_out_ms,
                    rows.get(panel.scene_id), previous, f"{path}.panels[{number}]",
                )  # fmt: skip

    def _scene(
        self,
        found: _Collector,
        scene_id: str,
        source_in_ms: int,
        source_out_ms: int,
        row: SceneRow | None,
        previous: frozenset[str],
        path: str,
    ) -> None:
        """A scene the viewer sees (a clip's or a panel's): it exists and is usable, its source
        file is there and long enough, and it was not in the previous export. (That the timecode
        lies inside the scene is the planning schema's rule.)"""
        if row is None:
            found.error("missing_scene", f"scene {scene_id!r} does not exist", path)
            return
        scene, source = row.scene, row.source
        scores = scene.quality_scores or {}
        if scores.get("blocked") or scores.get("superseded_by"):
            found.error("scene_blocked", f"scene {scene_id!r} is blocked or superseded", path)
        if source.import_status in EXCLUDED_SOURCE_STATUSES or self._source_file(source) is None:
            found.error(
                "source_unavailable",
                f"the source file of scene {scene_id!r} is blocked or missing",
                path,
            )
        if source.duration_ms is not None and source_out_ms > source.duration_ms:
            found.error(
                "source_bounds",
                f"clip ends at {source_out_ms} ms but its source lasts {source.duration_ms} ms",
                path,
            )
        if scene_id in previous:
            found.error(
                "repeated_recent_scene", f"scene {scene_id!r} was used in the previous export", path
            )

    def _claims(
        self,
        found: _Collector,
        draft: TimelineDraft,
        rows: dict[str, SceneRow],
        menu_ids: frozenset[str],
        approved: frozenset[int] = frozenset(),
        removed: Mapping[str, Iterable[str]] | None = None,
        owner: Mapping[str, Collection[str]] | None = None,
    ) -> None:
        clip_ids = set(draft.timeline.scene_ids)  # panels are seen too
        checker = ClaimChecker(
            self.resolver,
            {
                scene_id: scene_clip_text(row.scene.transcript, row.scene.ocr)
                for scene_id, row in rows.items()
            },
            removed,
            owner,
        )
        for index, claim in enumerate(draft.timeline.claims):
            path = f"claims[{index}]"
            if index in approved:
                continue  # a person vouched for exactly this claim (claim_review.py)
            if claim.human_review:
                code = "unverified_dish" if claim.kind == "dish_name" else "unverified_claim"
                found.error(code, f"claim {claim.text!r} is flagged for human review", path)
                continue
            cited_scenes = [c.ref for c in claim.evidence if c.kind == "scene_text"]
            if any(ref not in clip_ids for ref in cited_scenes):
                found.error(
                    "unverified_claim",
                    f"claim {claim.text!r} cites text of a scene that is not a clip",
                    path,
                )
            if claim.kind == "dish_name":
                if not cited_scenes:
                    found.error(
                        "unverified_dish",
                        f"dish name {claim.dish_name!r} cites no clip text",
                        path,
                    )
                    continue
                decision = checker(claim)
                if decision.status.value != "verified":
                    found.error(
                        "unverified_dish",
                        f"dish name {claim.dish_name!r} is {decision.status.value} "
                        f"({', '.join(decision.codes)})",
                        path,
                    )
                continue
            for citation in claim.evidence:
                verifiable = (citation.kind == "scene_text" and citation.ref in clip_ids) or (
                    citation.kind == "menu_item" and citation.ref in menu_ids
                )
                if not verifiable:
                    found.error(
                        "unverified_claim",
                        f"claim {claim.text!r} cites {citation.key!r}, which cannot be verified",
                        path,
                    )

    @staticmethod
    def _undeclared_dishes(found: _Collector, draft: TimelineDraft, terms: dict[str, str]) -> None:
        if not terms:
            # Fail closed: with no approved menu nothing can tell a dish from any other word,
            # so the claim gate would be silently off.
            found.error("brand_menu_missing", MENU_MISSING_MESSAGE)
            return
        timeline = draft.timeline
        shown = [timeline.title, timeline.hook, timeline.caption]
        shown += [overlay.text for overlay in timeline.tracks.text]
        shown += [label for _, label in timeline.labels()]
        if timeline.tracks.audio.voiceover.script:
            shown.append(timeline.tracks.audio.voiceover.script)
        mentioned: set[str] = set()
        for text in shown:
            mentioned |= find_dish_mentions(text, terms)
        declared: set[str] = set()
        for claim in timeline.claims:
            if claim.kind == "dish_name" and claim.dish_name:
                declared |= find_dish_mentions(claim.dish_name, terms)
        for name in sorted(mentioned - declared):
            found.error(
                "undeclared_dish",
                f"dish name {name!r} appears on screen or in the voice-over without a claim",
            )
        for message in label_problems(timeline, terms):
            found.error("undeclared_dish", message)

    def _music(
        self,
        found: _Collector,
        asset_id: str | None,
        asset: MusicAsset | None,
        requested: bool,
    ) -> None:
        if not requested:
            return
        path = "tracks.audio.music_asset_id"
        if asset is None or not is_usable(asset) or asset.status is not MusicAssetStatus.ACTIVE:
            found.error(
                "music_not_approved",
                f"music asset {asset_id!r} is not an active, licensed asset of the library",
                path,
            )
            return
        try:
            file = resolve_under_data_root(asset.file_path, settings=self.settings)
        except UnsafePathError:
            file = None
        if file is None or not file.is_file():
            found.error(
                "music_unavailable", f"the file of music asset {asset_id!r} is missing", path
            )

    def _text(self, found: _Collector, draft: TimelineDraft) -> None:
        # with text looks on, a look the renderer draws is judged by its picture's box
        looks = self.settings.render_text_looks
        pack = draft.timeline.font_pack
        for index, overlay in enumerate(draft.timeline.tracks.text):
            path = f"tracks.text[{index}]"
            layout = text_box(overlay, pack, looks, self.layouter)
            if not layout.fits:
                found.error(
                    "text_safe_zone",
                    f"overlay {index} does not fit the safe zone: {'; '.join(layout.problems)}",
                    path,
                )
        self._overlapping_texts(found, draft, looks)
        if not looks:
            return
        # a label look ("Món mới", "Đặc biệt") says something about a dish: the clip needs one
        for index in unverified_labels(draft.timeline):
            found.error(
                "look_label_unverified",
                f"overlay {index} is a label look ({draft.timeline.tracks.text[index].look}) "
                "but no dish is verified for the clip under it",
                f"tracks.text[{index}]",
            )
        texts = draft.timeline.tracks.text
        limit = self.settings.render_expensive_looks
        keeps = expensive_limit(texts, limit)
        for index in sorted(capped_overlays(texts, pack or DEFAULT_FONT_PACK, limit)):
            found.warn(
                "look_cost_capped",
                f"overlay {index} (look {texts[index].look}) is drawn with a fade: a video keeps "
                f"at most {keeps} of the looks that cost render time",
                f"tracks.text[{index}]",
            )

    def _overlapping_texts(self, found: _Collector, draft: TimelineDraft, looks: bool) -> None:
        """Warning `text_overlap` for two texts shown together whose boxes meet. With the looks on
        the renderer first moves the text it may move (`text_collide.separate_texts`; the validator
        knows no burned-in text and no dish, so it judges with the texts alone) and only the pairs
        it cannot part are warned; with them off nothing is moved, so every pair is."""
        timeline = draft.timeline
        if len(timeline.tracks.text) < 2:
            return
        pack = timeline.font_pack or DEFAULT_FONT_PACK
        pairs = (
            separate_texts(timeline, pack, True, self.layouter).left
            if looks
            else meeting_pairs(timeline, pack, False, self.layouter)
        )
        for first, second in pairs:
            found.warn(
                "text_overlap",
                f"{OVERLAP_WARNING}: chữ số {first + 1} và chữ số {second + 1} hiện cùng lúc và "
                "đè lên nhau, không còn chỗ trống để dời",
                f"tracks.text[{second}]",
            )

    def _annotations(self, found: _Collector, draft: TimelineDraft) -> None:
        """Rings and arrows (T11g): drawn only with `render_text_looks`; one the renderer leaves out
        (the text of its arrow is not a box, its strokes leave the safe zone, too brief) is a
        warning, as in the renderer (`annotations.place_annotations` decides for both)."""
        timeline = draft.timeline
        if not any(clip.annotations for clip in timeline.tracks.video):
            return
        if not self.settings.render_text_looks:
            found.warn(
                "annotation_not_drawn",
                "rings and arrows are drawn only with the hand-made text turned on",
            )
            return
        _, left_out = place_annotations(
            timeline, self.layouter, timeline.font_pack or DEFAULT_FONT_PACK
        )
        for problem in left_out:
            found.warn(
                problem.code,
                f"annotation {problem.index} of clip {problem.clip} is left out: {problem.message}",
                problem.path,
            )

    def _panel_labels(self, found: _Collector, draft: TimelineDraft) -> None:
        # planned overlaps: the widest window a clip can stay on screen (see the module doc)
        # with text looks on, a look is judged by its picture's box, as the renderer does
        looks = self.settings.render_text_looks
        dissolve = self.settings.render_dissolve_ms
        long = self.settings.render_long_dissolve_ms
        labels = place_panel_labels(
            draft.timeline, self.layouter, dissolve, looks=looks, long_dissolve_ms=long
        )
        for label in labels:
            if label.layout is None:
                found.warn("panel_label_dropped", label.warning, label.path)
        pips = place_pips(
            draft.timeline, self.layouter, dissolve, looks=looks, long_dissolve_ms=long
        )
        for pip in pips:
            if pip.over_text:
                found.warn("pip_over_text", pip.warning, f"tracks.video[{pip.clip}]")
        cards = place_polaroids(
            draft.timeline, self.layouter, dissolve, looks=looks, long_dissolve_ms=long
        )
        for polaroid in cards:
            if polaroid.over_text:
                found.warn("polaroid_over_text", polaroid.warning, f"tracks.video[{polaroid.clip}]")

    @staticmethod
    def _end_card(found: _Collector, draft: TimelineDraft, info: RestaurantInfo | None) -> None:
        if draft.timeline.end_card and info is None:
            found.warn(
                "end_card_skipped",
                "no restaurant information is saved (Cài đặt > Thông tin nhà hàng): the video "
                "is rendered without its end card",
            )

    @staticmethod
    def _voiceover(found: _Collector, draft: TimelineDraft, total: int) -> None:
        timeline = draft.timeline
        voice = timeline.tracks.audio.voiceover
        path = "tracks.audio.voiceover"
        if not voice.enabled:
            if voice.script or voice.start_ms is not None:
                found.error("voiceover_limit", "a disabled voice-over carries a script", path)
            return
        if not voice.script or not voice.script.strip():
            found.error("voiceover_limit", "an enabled voice-over needs a script", path)
            return
        lines = voiceover_lines(voice.script)
        if len(lines) > MAX_VOICEOVER_LINES:
            found.error(
                "voiceover_limit",
                f"voice-over has {len(lines)} lines; at most {MAX_VOICEOVER_LINES}",
                path,
            )
        share_limit = int(min(timeline.target_duration_ms, total) * MAX_VOICEOVER_SHARE)
        if voice.max_duration_ms > MAX_VOICEOVER_MS:
            found.error(
                "voiceover_limit",
                f"voice-over max_duration_ms {voice.max_duration_ms} is over {MAX_VOICEOVER_MS}",
                path,
            )
        if voice.max_duration_ms > share_limit:
            found.error(
                "voiceover_limit",
                f"voice-over max_duration_ms {voice.max_duration_ms} is over 30% of the video "
                f"({share_limit} ms)",
                path,
            )
        if voice.start_ms is None or voice.start_ms < 0:
            found.error("voiceover_limit", "an enabled voice-over needs a start time", path)
        elif voice.start_ms + voice.max_duration_ms > total:
            found.error(
                "voiceover_limit",
                f"voice-over ({voice.start_ms} ms + {voice.max_duration_ms} ms) runs past the "
                f"end of the {total} ms timeline",
                path,
            )
        words = len(voice.script.split())
        if words * VOICEOVER_MS_PER_WORD > voice.max_duration_ms:
            found.error(
                "voiceover_limit",
                f"voice-over script needs about {words * VOICEOVER_MS_PER_WORD} ms but "
                f"max_duration_ms is {voice.max_duration_ms}",
                path,
            )

    @staticmethod
    def _warnings(
        found: _Collector,
        draft: TimelineDraft,
        rows: dict[str, SceneRow],
        video_format: str | None = None,
    ) -> None:
        timeline = draft.timeline
        context = PlanningContext(
            pillar=timeline.pillar,
            scenes={
                scene_id: SceneBounds(
                    row.scene.start_ms,
                    row.scene.end_ms,
                    str(row.scene.source_video_id),
                    animated_scene_min_ms(
                        row.source.origin,
                        row.scene.start_ms,
                        row.scene.end_ms,
                        source_duration_ms=row.source.duration_ms,
                        extracted_meta=row.source.extracted_meta,
                        ocr_text=scene_clip_text(None, row.scene.ocr) or None,
                    ),
                )
                for scene_id, row in rows.items()
            },
            video_format=video_format,
        )
        for message in timeline_warnings(timeline, context):
            found.warn("guideline", message)
        for index, clip in enumerate(timeline.tracks.video):
            row = rows.get(clip.scene_id)
            if (
                clip.steam
                and clip.steam_open_ms is None
                and row is not None
                and needs_lid_time(row.scene.regions)
            ):  # the render leaves this steam out (rendering/filtergraph.py): say so, no error
                found.warn(
                    STEAM_NEEDS_LID_TIME,
                    f"Hơi nóng ở cảnh {index + 1} sẽ không hiện: cảnh có nồi mà chưa biết lúc "
                    "mở vung.",
                    f"tracks.video[{index}]",
                )
