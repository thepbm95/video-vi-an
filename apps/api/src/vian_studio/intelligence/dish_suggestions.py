"""Which menu dish a clip probably shows: suggestions for the owner's "Xác nhận món" screen.

A suggestion is NEVER evidence: it only saves the owner typing. Nothing here decides whether a
scene may name a dish (that is `planning.claims`, with the owner's label); the owner still looks
at the pictures and confirms.

Sources, strongest first (the rank is the order of the screen):

1. `text`            the dish is VERIFIED by the clip's own text (the very check a claim gets);
2. `staff`           staff said "là món Y" in a Báo sai report (a deliberate human act);
3. `catalog_strong`  a catalog description tag (`source_model == "catalog"`) with confidence
                     >= 0.9 that mentions the dish, or a catalog tag that IS a menu name;
4. `text_loose`      the clip text mentions the dish loosely (no diacritics, near spelling);
5. `catalog`         any other catalog tag that mentions the dish;
6. `filename`        the source file name ("ca-kho-to-01.mp4").

A dish staff removed from a scene (Báo sai) is never suggested from that scene. Per clip the
suggestions are ranked by (best rank, scenes supporting, best confidence).

`DishSuggester` is pure; `load_dish_suggestions` is the only database read and works on the
sources of one page only.
"""

import uuid
from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.orm import Session

from vian_studio.intelligence.corrections import SceneCorrection, load_corrections, verified_menu
from vian_studio.intelligence.dish_labels import MenuIndex
from vian_studio.intelligence.eligibility import eligible_scene_clause
from vian_studio.models import Scene, SceneTag, SourceVideo
from vian_studio.planning.claims import (
    DishResolver,
    MenuNames,
    find_dish_mentions,
    scene_clip_text,
    verified_dishes,
)

CATALOG_MODEL = "catalog"
STRONG_CATALOG_CONFIDENCE = 0.9
SNIPPET_CHARS = 120

SOURCES: tuple[str, ...] = (
    "text",
    "staff",
    "catalog_strong",
    "text_loose",
    "catalog",
    "filename",
)
_RANK = {name: rank for rank, name in enumerate(SOURCES, start=1)}
# What each source says about its own certainty when the source has no number of its own.
_CONFIDENCE = {"text": 1.0, "staff": 1.0, "text_loose": 0.5, "filename": 0.3}


@dataclass(frozen=True)
class SceneEvidence:
    """What one scene tells about its dish. `tags` are (tag, confidence, source_model)."""

    scene_id: uuid.UUID
    text: str = ""  # the scene's clip text (`scene_clip_text`)
    tags: tuple[tuple[str, float, str], ...] = ()
    correction: SceneCorrection | None = None


@dataclass(frozen=True)
class Suggestion:
    dish: str  # canonical menu name
    sources: tuple[str, ...]  # strongest first, each of `SOURCES`
    scenes: int  # scenes of the clip supporting it
    of: int  # scenes of the clip considered
    snippet: str | None  # the words that point at the dish, from the strongest source with words
    confidence: float  # best of its sources, 0..1

    @property
    def rank(self) -> int:
        return _RANK[self.sources[0]]

    def to_json(self) -> dict[str, object]:
        return {
            "dish": self.dish,
            "sources": list(self.sources),
            "scenes": self.scenes,
            "of": self.of,
            "snippet": self.snippet,
            "confidence": self.confidence,
        }


@dataclass
class _Found:
    sources: dict[str, str | None] = field(default_factory=dict)  # source -> snippet
    scenes: set[uuid.UUID] = field(default_factory=set)
    confidence: float = 0.0
    filename: bool = False

    def add(self, source: str, snippet: str | None, confidence: float) -> None:
        if source not in self.sources or (snippet and not self.sources[source]):
            self.sources[source] = snippet
        self.confidence = max(self.confidence, confidence)


def _line_with(text: str, dish: str, names: MenuNames) -> str | None:
    """The first line of `text` that mentions `dish`, shortened."""
    for line in text.splitlines():
        if dish in find_dish_mentions(line, names.terms):
            return line.strip()[:SNIPPET_CHARS]
    return None


class DishSuggester:
    """Suggestions per clip from today's verified menu."""

    def __init__(self, resolver: DishResolver, menu: Iterable[tuple[str, Sequence[str]]]) -> None:
        items = [(canonical, tuple(aliases)) for canonical, aliases in menu]
        self._resolver = resolver
        self._names = MenuNames(items)
        self._index = MenuIndex(items)

    def for_clip(self, caption: str | None, scenes: Sequence[SceneEvidence]) -> list[Suggestion]:
        found: dict[str, _Found] = defaultdict(_Found)
        for scene in scenes:
            self._from_scene(scene, found)
        self._from_filename(caption, scenes, found)
        out = [
            Suggestion(
                dish=dish,
                sources=tuple(sorted(info.sources, key=_RANK.__getitem__)),
                scenes=len(info.scenes),
                of=len(scenes),
                snippet=next(
                    (
                        info.sources[source]
                        for source in sorted(info.sources, key=_RANK.__getitem__)
                        if info.sources[source]
                    ),
                    None,
                ),
                confidence=info.confidence,
            )
            for dish, info in found.items()
            if info.scenes or (info.filename and not scenes)
        ]
        out.sort(key=lambda s: (s.rank, -s.scenes, -s.confidence, s.dish))
        return out

    # ------------------------------------------------------------------ one scene
    def _from_scene(self, scene: SceneEvidence, found: dict[str, _Found]) -> None:
        fix = scene.correction

        def note(dish: str, source: str, snippet: str | None, confidence: float) -> None:
            if fix is not None and fix.removes(dish):
                return  # staff said this scene is NOT that dish: never suggest it from here
            info = found[dish]
            info.add(source, snippet, confidence)
            info.scenes.add(scene.scene_id)

        removed = fix.removed_terms if fix is not None else ()
        exact = verified_dishes(self._resolver, scene.text, self._names, removed)
        for dish in exact:
            note(dish, "text", _line_with(scene.text, dish, self._names), _CONFIDENCE["text"])
        for dish in find_dish_mentions(scene.text, self._names.terms) - exact:
            note(
                dish,
                "text_loose",
                _line_with(scene.text, dish, self._names),
                _CONFIDENCE["text_loose"],
            )
        for name in fix.added if fix is not None else ():
            canonical = self._index.canonical(name)
            if canonical is not None:
                note(canonical, "staff", None, _CONFIDENCE["staff"])
        for tag, confidence, model in scene.tags:
            if model != CATALOG_MODEL:
                continue
            named = self._index.canonical(tag)  # the tag IS a menu name
            if named is not None:
                note(named, "catalog_strong", tag[:SNIPPET_CHARS], max(confidence, 0.95))
                continue
            strong = confidence >= STRONG_CATALOG_CONFIDENCE
            for dish in find_dish_mentions(tag, self._names.terms):
                note(
                    dish, "catalog_strong" if strong else "catalog", tag[:SNIPPET_CHARS], confidence
                )

    # ------------------------------------------------------------------ the file name
    def _from_filename(
        self, caption: str | None, scenes: Sequence[SceneEvidence], found: dict[str, _Found]
    ) -> None:
        if not caption:
            return
        words = caption.replace("-", " ").replace("_", " ")
        for dish in find_dish_mentions(words, self._names.terms):
            supporters = {
                scene.scene_id
                for scene in scenes
                if scene.correction is None or not scene.correction.removes(dish)
            }
            if scenes and not supporters:
                continue  # removed from every scene of the clip
            info = found[dish]
            info.add("filename", None, _CONFIDENCE["filename"])
            info.scenes |= supporters
            info.filename = True


# ---------------------------------------------------------------------- database read


def _evidence_by_source(
    session: Session, wanted: Sequence[uuid.UUID]
) -> dict[uuid.UUID, list[SceneEvidence]]:
    """What each eligible scene of `wanted` clips tells about its dish, in clip order: its clip
    text, its catalog tags and its Báo sai correction (constant number of queries)."""
    rows = session.execute(
        select(Scene.id, Scene.source_video_id, Scene.transcript, Scene.ocr)
        .join(SourceVideo, SourceVideo.id == Scene.source_video_id)
        .where(Scene.source_video_id.in_(wanted), eligible_scene_clause())
        .order_by(Scene.source_video_id, Scene.start_ms)
    ).all()
    scene_ids = [row[0] for row in rows]
    tags: dict[uuid.UUID, list[tuple[str, float, str]]] = defaultdict(list)
    if scene_ids:
        for scene_id, tag, confidence, model in session.execute(
            select(SceneTag.scene_id, SceneTag.tag, SceneTag.confidence, SceneTag.source_model)
            .where(SceneTag.scene_id.in_(scene_ids), SceneTag.source_model == CATALOG_MODEL)
            .order_by(SceneTag.scene_id, SceneTag.tag)
        ):
            tags[scene_id].append((tag, confidence, model))
    corrections = load_corrections(session, scene_ids)
    by_source: dict[uuid.UUID, list[SceneEvidence]] = defaultdict(list)
    for scene_id, source_id, transcript, ocr in rows:
        by_source[source_id].append(
            SceneEvidence(
                scene_id,
                scene_clip_text(transcript, ocr),
                tuple(tags.get(scene_id, ())),
                corrections.get(scene_id),
            )
        )
    return by_source


def load_dish_suggestions(
    session: Session,
    resolver: DishResolver,
    source_ids: Iterable[uuid.UUID],
) -> dict[uuid.UUID, list[Suggestion]]:
    """Suggestions for each of `source_ids` (the clips of one page): from the clip's eligible
    scenes, their catalog tags and Báo sai corrections, and the file name. A clip without any
    suggestion maps to an empty list."""
    wanted = list(dict.fromkeys(source_ids))
    if not wanted:
        return {}
    captions = {
        source_id: caption
        for source_id, caption in session.execute(
            select(SourceVideo.id, SourceVideo.caption).where(SourceVideo.id.in_(wanted))
        )
    }
    by_source = _evidence_by_source(session, wanted)
    suggester = DishSuggester(resolver, verified_menu(session))
    return {
        source_id: suggester.for_clip(captions.get(source_id), by_source.get(source_id, []))
        for source_id in wanted
    }


def load_scene_suggestions(
    session: Session, resolver: DishResolver, source_id: uuid.UUID
) -> dict[uuid.UUID, list[Suggestion]]:
    """Suggestions for each eligible scene of one clip on its own (the detail view): the same
    sources as `load_dish_suggestions` except the file name, which belongs to the clip."""
    suggester = DishSuggester(resolver, verified_menu(session))
    return {
        scene.scene_id: suggester.for_clip(None, [scene])
        for scene in _evidence_by_source(session, [source_id]).get(source_id, [])
    }
