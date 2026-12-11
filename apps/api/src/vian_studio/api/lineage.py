"""Source lineage of a draft: timeline -> clips -> scenes -> source videos (Spec §19.9)."""

import uuid
from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Any

from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from vian_studio.api.media import media_url
from vian_studio.intelligence.corrections import corrected_dishes, load_corrections, verified_menu
from vian_studio.intelligence.dish_labels import load_owner_labels
from vian_studio.models import Scene, SourceVideo, Timeline
from vian_studio.planning.claims import find_dish_mentions, menu_terms, scene_clip_text
from vian_studio.planning.effects import stored_scene_ids


class LineageScene(BaseModel):
    id: uuid.UUID
    start_ms: int
    end_ms: int
    transcript: str | None = None
    keyframe_urls: list[str]
    # Menu dishes the scene is taken for now: approved-menu names in its tags and clip text and
    # in the script's own dish claims citing it, after Báo sai corrections. Shown next to
    # "Món đúng" in the Báo sai dialog.
    dishes: list[str] = []
    # The owner confirmed the dishes of this scene ("Xác nhận món"): `dishes` then holds those
    # (plus the dishes the script's own claims name), not what the tags and text suggest.
    owner_confirmed: bool = False
    # The picture itself shows text (a sign, a price, a caption burned into the clip): the scene
    # has OCR spans with words in them. The transcript (what is said) does not count.
    has_source_text: bool = False


class LineagePanel(BaseModel):
    """An extra scene of a collage cut (layouts split2/split3/grid4/side2), in its panel order."""

    scene_id: str
    source_in_ms: int
    source_out_ms: int
    label: str | None = None
    # None when the panel points at a scene that no longer exists.
    scene: LineageScene | None = None


class LineageSource(BaseModel):
    id: uuid.UUID
    platform: str
    url: str | None = None
    caption: str | None = None
    published_at: datetime | None = None
    source_quality: str
    media_url: str | None = None


class LineageClip(BaseModel):
    index: int
    scene_id: str
    timeline_in_ms: int
    source_in_ms: int
    source_out_ms: int
    duration_ms: int
    crop_mode: str | None = None
    # "single" unless the clip is a collage cut; `panels` are its extra scenes, in order.
    layout: str = "single"
    panels: list[LineagePanel] = []
    scene: LineageScene | None = None
    source: LineageSource | None = None


class Lineage(BaseModel):
    timeline_id: uuid.UUID
    title: str | None = None
    hook: str | None = None
    clips: list[LineageClip]


def _uuid(value: object) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(value))
    except ValueError:
        return None


def timeline_clips(data: dict[str, Any]) -> list[dict[str, Any]]:
    tracks = data.get("tracks")
    video = tracks.get("video") if isinstance(tracks, dict) else None
    return [clip for clip in video or [] if isinstance(clip, dict)]


def clip_panels(clip: Mapping[str, Any]) -> list[dict[str, Any]]:
    panels = clip.get("panels")
    if not isinstance(panels, list):
        return []
    return [panel for panel in panels if isinstance(panel, dict)]


def claimed_dishes(data: Mapping[str, Any]) -> dict[str, list[str]]:
    """Scene id (as written in the timeline) -> the `dish_name` of each of the timeline's dish
    claims that cites the scene's clip text: the script itself says the scene shows that dish,
    even when (an approved claim) the scene's own text never names it."""
    out: dict[str, list[str]] = {}
    for claim in data.get("claims") or []:
        if not isinstance(claim, Mapping) or claim.get("kind") != "dish_name":
            continue
        name = claim.get("dish_name")
        if not isinstance(name, str) or not name.strip():
            continue
        for item in claim.get("evidence") or []:
            if isinstance(item, Mapping) and item.get("kind") == "scene_text":
                out.setdefault(str(item.get("ref")), []).append(name)
    return out


def scene_dishes(
    session: Session, scenes: Sequence[Scene], claimed: Mapping[str, Sequence[str]] | None = None
) -> dict[uuid.UUID, list[str]]:
    """What each scene is taken for: VERIFIED approved-menu dishes (the ones staff can pick as the
    right dish) named by its tags and clip text or by the script's claims citing it (`claimed`,
    from `claimed_dishes`), minus the ones staff reported wrong, plus the ones they named
    (intelligence/corrections.py). Where the owner's confirmation is in force its dishes replace
    the tags and the clip text; the script's claims stay, so staff can still remove a wrongly
    claimed dish."""
    return _scene_dishes(session, scenes, claimed)[0]


def _scene_dishes(
    session: Session, scenes: Sequence[Scene], claimed: Mapping[str, Sequence[str]] | None
) -> tuple[dict[uuid.UUID, list[str]], set[uuid.UUID]]:
    """`scene_dishes` and the ids of the scenes whose dishes come from the owner's confirmation."""
    if not scenes:
        return {}, set()
    terms = menu_terms(verified_menu(session))
    ids = [scene.id for scene in scenes]
    corrections = load_corrections(session, ids)
    labels = load_owner_labels(session, corrections, scene_ids=ids)
    out: dict[uuid.UUID, list[str]] = {}
    confirmed: set[uuid.UUID] = set()
    for scene in scenes:
        found: set[str] = set()
        owner = labels.dishes_for(scene.id, scene.source_video_id) if labels else None
        if owner is not None:
            confirmed.add(scene.id)
            found |= owner
        if terms:
            texts: list[str] = []
            if owner is None:
                texts += [
                    scene_clip_text(scene.transcript, scene.ocr),
                    *(t.tag for t in scene.tags),
                ]
            texts += (claimed or {}).get(str(scene.id), [])
            for text in texts:
                found |= find_dish_mentions(text, terms)
        out[scene.id] = corrected_dishes(found, corrections.get(scene.id))
    return out, confirmed


def _scene_view(
    scene: Scene, dishes: Mapping[uuid.UUID, list[str]], confirmed: set[uuid.UUID]
) -> LineageScene:
    return LineageScene(
        owner_confirmed=scene.id in confirmed,
        has_source_text=any(
            isinstance(span, dict) and str(span.get("text", "")).strip() for span in scene.ocr or []
        ),
        id=scene.id,
        start_ms=scene.start_ms,
        end_ms=scene.end_ms,
        transcript=scene.transcript,
        dishes=dishes.get(scene.id, []),
        keyframe_urls=[
            media_url("keyframe", scene.id, n + 1) for n in range(len(scene.keyframes or []))
        ],
    )


def _panel_view(
    panel: Mapping[str, Any],
    scenes: Mapping[uuid.UUID, Scene],
    dishes: Mapping[uuid.UUID, list[str]],
    confirmed: set[uuid.UUID],
) -> LineagePanel:
    scene = scenes.get(_uuid(panel.get("scene_id")) or uuid.UUID(int=0))
    return LineagePanel(
        scene_id=str(panel.get("scene_id")),
        source_in_ms=int(panel.get("source_in_ms", 0)),
        source_out_ms=int(panel.get("source_out_ms", 0)),
        label=panel.get("label"),
        scene=None if scene is None else _scene_view(scene, dishes, confirmed),
    )


def build_lineage(session: Session, timeline: Timeline) -> Lineage:
    data = timeline.data if isinstance(timeline.data, dict) else {}
    clips = timeline_clips(data)
    # Each clip's scene and the scenes of its collage panels.
    scene_ids = {sid for raw in stored_scene_ids(data) if (sid := _uuid(raw)) is not None}
    scenes: dict[uuid.UUID, Scene] = {}
    sources: dict[uuid.UUID, SourceVideo] = {}
    if scene_ids:
        rows = session.execute(
            select(Scene, SourceVideo)
            .join(SourceVideo, Scene.source_video_id == SourceVideo.id)
            .where(Scene.id.in_(scene_ids))
            .options(selectinload(Scene.tags))
        )
        for found_scene, found_source in rows:
            scenes[found_scene.id] = found_scene
            sources[found_source.id] = found_source
    dishes, confirmed = _scene_dishes(session, list(scenes.values()), claimed_dishes(data))
    result: list[LineageClip] = []
    for index, clip in enumerate(clips):
        scene = scenes.get(_uuid(clip.get("scene_id")) or uuid.UUID(int=0))
        source = sources.get(scene.source_video_id) if scene is not None else None
        source_in = int(clip.get("source_in_ms", 0))
        source_out = int(clip.get("source_out_ms", 0))
        result.append(
            LineageClip(
                index=index,
                scene_id=str(clip.get("scene_id")),
                timeline_in_ms=int(clip.get("timeline_in_ms", 0)),
                source_in_ms=source_in,
                source_out_ms=source_out,
                duration_ms=max(0, source_out - source_in),
                crop_mode=clip.get("crop_mode"),
                layout=str(clip.get("layout") or "single"),
                panels=[
                    _panel_view(panel, scenes, dishes, confirmed) for panel in clip_panels(clip)
                ],
                scene=None if scene is None else _scene_view(scene, dishes, confirmed),
                source=None
                if source is None
                else LineageSource(
                    id=source.id,
                    platform=source.platform.value,
                    url=source.url,
                    caption=source.caption,
                    published_at=source.published_at,
                    source_quality=source.source_quality.value,
                    media_url=media_url("source", source.id) if source.file_path else None,
                ),
            )
        )
    return Lineage(
        timeline_id=timeline.id,
        title=data.get("title"),
        hook=data.get("hook"),
        clips=result,
    )
