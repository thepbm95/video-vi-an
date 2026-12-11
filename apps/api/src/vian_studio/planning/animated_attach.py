"""An animated scene made for ONE shot is attached to that shot (phase B, K4-animcover).

A card the owner makes for a missing shot of an idea (a price card, the address card) has no tags
or words a search by meaning could match, so the library check never found it again and the shot
stayed missing. The shot is therefore named when the scene is asked for (`POST /animated/scenes`
with `shot_index`, or `board_shot_index` for a pending shot of the storyboard), kept on the clip
(`extracted_meta["animated"]`) and read back here:

- an IDEA shot with an attached scene is covered by it, without searching
  (`planning/coverage.py`, `attached`);
- a PENDING shot of the storyboard becomes a library shot of that scene, so the approval is not
  blocked by it and the script is pinned to the scene (`attach_board_shots`).

Nothing is made up: a clip counts only once it has a scene (it is indexed), only for the idea it was
made for, and only when a shot was named. A clip made for no shot only joins the library, as before.
"""

import uuid
from collections.abc import Collection, Mapping
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from vian_studio.domain.enums import SourceOrigin
from vian_studio.models import Concept, Scene, SourceVideo
from vian_studio.planning.claims import scene_clip_text
from vian_studio.planning.schemas import MAX_STORYBOARD_SHOTS, animated_scene_min_ms

__all__ = [
    "AnimatedAttachment",
    "animated_attachments",
    "apply_to_board",
    "attach_board_shots",
    "attached_sources",
    "board_attachments",
    "idea_attachments",
    "mark_kept_scenes",
    "pin_idea_scenes",
    "named_shot",
    "named_shots",
]

ANIMATED_META_KEY = "animated"
MADE_AGAIN_KEY = "animated_for"  # later requests that got the same clip back (same bytes)
SHOT_KEY = "shot_index"  # an idea shot (the number the library check gives it)
BOARD_SHOT_KEY = "board_shot_index"  # a pending shot of the storyboard


@dataclass(frozen=True)
class AnimatedAttachment:
    source_id: uuid.UUID
    scene_id: uuid.UUID
    shot_index: int | None = None
    board_shot_index: int | None = None


def _index(value: object) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None


def _named(ref: object) -> tuple[uuid.UUID, int | None, int | None] | None:
    if not isinstance(ref, Mapping):
        return None
    try:
        concept_id = uuid.UUID(str(ref["concept_id"]))
    except (KeyError, ValueError):
        return None
    shot, board = _index(ref.get(SHOT_KEY)), _index(ref.get(BOARD_SHOT_KEY))
    if shot is None and board is None:
        return None
    return concept_id, shot, board


def named_shots(meta: Mapping[str, Any] | None) -> list[tuple[uuid.UUID, int | None, int | None]]:
    """Every (idea, idea shot, board shot) an animated clip was made for, from `extracted_meta`:
    the first request (`animated`) and the later ones that drew the very same clip again
    (`animated_for`, see `SourceImportService`). A request that named no idea or no shot is left
    out."""
    meta = meta or {}
    later = meta.get(MADE_AGAIN_KEY)
    refs = [meta.get(ANIMATED_META_KEY), *(later if isinstance(later, list) else [])]
    return [named for ref in refs if (named := _named(ref)) is not None]


def named_shot(meta: Mapping[str, Any] | None) -> tuple[uuid.UUID, int | None, int | None] | None:
    """The first of `named_shots`; None when the clip was made for no idea or named no shot."""
    found = named_shots(meta)
    return found[0] if found else None


def animated_attachments(session: Session, concept_id: uuid.UUID) -> list[AnimatedAttachment]:
    """The animated scenes made for a named shot of this idea, oldest clip first (a newer card for
    the same shot replaces an older one). A clip without a scene yet (not indexed) is left out."""
    rows = session.execute(
        select(SourceVideo.id, SourceVideo.extracted_meta)
        .where(SourceVideo.origin == SourceOrigin.ANIMATED.value)
        .order_by(SourceVideo.created_at, SourceVideo.id)
    ).all()
    found: list[AnimatedAttachment] = []
    for source_id, meta in rows:
        mine = [named for named in named_shots(meta) if named[0] == concept_id]
        if not mine:
            continue
        scene_id = session.scalar(
            select(Scene.id)
            .where(Scene.source_video_id == source_id)
            .order_by(Scene.start_ms, Scene.id)
            .limit(1)
        )
        if scene_id is not None:
            found += [
                AnimatedAttachment(source_id, scene_id, shot, board) for _, shot, board in mine
            ]
    return found


def idea_attachments(found: Collection[AnimatedAttachment]) -> dict[int, uuid.UUID]:
    """Idea shot -> the scene made for it (the newest when there are several)."""
    return {item.shot_index: item.scene_id for item in found if item.shot_index is not None}


def board_attachments(found: Collection[AnimatedAttachment]) -> dict[int, uuid.UUID]:
    """Storyboard shot -> the scene made for it (the newest when there are several)."""
    return {
        item.board_shot_index: item.scene_id for item in found if item.board_shot_index is not None
    }


def attached_sources(found: Collection[AnimatedAttachment]) -> list[uuid.UUID]:
    return list(dict.fromkeys(item.source_id for item in found))


def attach_board_shots(
    board: Mapping[str, Any],
    scenes: Mapping[int, uuid.UUID],
    *,
    min_durations: Mapping[uuid.UUID, int] | None = None,
) -> dict[str, Any] | None:
    """The stored storyboard with each pending shot that has a scene made for it turned into a
    library shot of that scene (its words, text and effects stay). None when nothing changes."""
    shots = board.get("shots")
    if not isinstance(shots, list):
        return None
    changed = False
    out: list[Any] = []
    for index, shot in enumerate(shots):
        scene = scenes.get(index)
        if scene is not None and isinstance(shot, Mapping) and shot.get("source") == "pending":
            updated = {
                **{k: v for k, v in shot.items() if k != "keyframe_n"},
                "source": "library",
                "scene_id": str(scene),
            }
            floor_ms = min_durations.get(scene) if min_durations else None
            if floor_ms is not None and int(updated.get("duration_ms") or 0) < floor_ms:
                updated["duration_ms"] = floor_ms
            shot = updated
            changed = True
        out.append(shot)
    return {**board, "shots": out} if changed else None


def scene_min_durations(session: Session, scene_ids: Collection[uuid.UUID]) -> dict[uuid.UUID, int]:
    """Minimum reading duration (ms) for each animated scene id in `scene_ids`."""
    if not scene_ids:
        return {}
    rows = session.execute(
        select(Scene, SourceVideo)
        .join(SourceVideo, Scene.source_video_id == SourceVideo.id)
        .where(Scene.id.in_(list(scene_ids)))
    ).all()
    found: dict[uuid.UUID, int] = {}
    for scene, source in rows:
        min_ms = animated_scene_min_ms(
            source.origin,
            scene.start_ms,
            scene.end_ms,
            source_duration_ms=source.duration_ms,
            extracted_meta=source.extracted_meta,
            ocr_text=scene_clip_text(None, scene.ocr) or None,
        )
        if min_ms is not None:
            found[scene.id] = min_ms
    return found


def pin_idea_scenes(
    board: Mapping[str, Any],
    scenes: Mapping[int, uuid.UUID],
    words: Mapping[int, str],
    total: int | None = None,
    limit: int = MAX_STORYBOARD_SHOTS,
    *,
    min_durations: Mapping[uuid.UUID, int] | None = None,
) -> dict[str, Any] | None:
    """The stored storyboard with every scene made for an idea shot that the AI left out put on
    the board, as a NEW shot at the relative place of its idea shot (shot k of `total` idea shots
    goes to place k/total of the board; the idea's own words, no text on screen, 3 s, the role of
    the shot before it). A board already at `limit` shots swaps the scene in for the shot at that
    place instead (role, text, effects and length stay; its keyframe number goes). None when
    nothing changes."""
    shots = board.get("shots")
    if not isinstance(shots, list) or not shots or not scenes:
        return None
    out: list[Any] = [dict(shot) if isinstance(shot, Mapping) else shot for shot in shots]
    mine = {str(scene) for scene in scenes.values()}
    # shot -> scene already on the board, and the places that hold one of the owner's scenes
    placed = {s.get("scene_id") for s in out if isinstance(s, dict) and s.get("scene_id") in mine}
    count = max(total or 0, max(scenes) + 1, 1)
    changed = False
    for wanted, scene in sorted(scenes.items()):
        if str(scene) in placed:
            continue
        place = min(len(out), wanted * (len(out) + 1) // count)
        text = words.get(wanted) or "Cảnh hoạt hoạ chủ đã tạo cho chỗ này"
        floor_ms = min_durations.get(scene) if min_durations else None
        if len(out) < limit:
            before = out[max(place - 1, 0)]
            role = before.get("role", "item") if isinstance(before, dict) else "item"
            out.insert(
                place,
                {
                    "role": role,
                    "source": "library",
                    "scene_id": str(scene),
                    "content": text,
                    "duration_ms": max(3000, floor_ms or 0),
                },
            )
        else:
            target = min(place, len(out) - 1)
            order = [target, *range(target - 1, -1, -1), *range(target + 1, len(out))]
            free = next(
                (
                    n
                    for n in order
                    if isinstance(out[n], dict) and out[n].get("scene_id") not in mine
                ),
                None,
            )
            if free is None:
                continue
            shot = {k: v for k, v in out[free].items() if k != "keyframe_n"}
            shot.update(source="library", scene_id=str(scene), content=text)
            if floor_ms is not None and int(shot.get("duration_ms") or 0) < floor_ms:
                shot["duration_ms"] = floor_ms
            out[free] = shot
        placed.add(str(scene))
        changed = True
    return {**board, "shots": out} if changed else None


def mark_kept_scenes(board: Mapping[str, Any], scenes: Collection[uuid.UUID]) -> dict[str, Any]:
    """The board data for the script prompt: a shot whose scene the owner made for it (an animated
    scene) carries `keep: true`, so the script must not drop it. Nothing is marked, and the data
    is the same, when there are no such scenes."""
    wanted = {str(scene) for scene in scenes}
    shots = board.get("shots")
    if not wanted or not isinstance(shots, list):
        return dict(board)
    return {
        **board,
        "shots": [
            {**shot, "keep": True}
            if isinstance(shot, Mapping) and shot.get("scene_id") in wanted
            else shot
            for shot in shots
        ],
    }


def apply_to_board(session: Session, concept: Concept) -> bool:
    """Write the scenes made for pending shots into the stored storyboard of `concept` (no
    commit). True when the board changed."""
    board = (concept.data or {}).get("storyboard")
    if not isinstance(board, Mapping):
        return False
    wanted = board_attachments(animated_attachments(session, concept.id))
    if not wanted:
        return False
    changed = attach_board_shots(
        board, wanted, min_durations=scene_min_durations(session, wanted.values())
    )
    if changed is None:
        return False
    concept.data = {**(concept.data or {}), "storyboard": changed}
    return True
