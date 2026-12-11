"""Which menu dishes a scene may be NAMED after, for the scene search (phase B, W3).

The same measure the planner and the claim check use (`planning.claims.verified_dishes`), and
nothing else: a dish is listed for a scene only when the owner confirmed it for that scene
("Xác nhận món", `intelligence.dish_labels`) or the clip's own text says it and the very check a
`dish_name` claim gets calls it `verified`. A dish staff reported wrong (Báo sai) is not listed. A
scene of a clip an AI or an animation made (`source_videos.origin` set) lists none, whatever it
says and whatever the owner confirmed. With no approved menu nothing is listed.

Showing a dish next to a search result never lets a scene claim it: `insert_scene` with a
`dish_name` still goes through the claim check.
"""

import uuid
from collections.abc import Iterable

from sqlalchemy import select
from sqlalchemy.orm import Session

from vian_studio.brand.evidence import EvidenceResolver
from vian_studio.domain.enums import EvidenceStatus
from vian_studio.intelligence.corrections import load_corrections
from vian_studio.intelligence.dish_labels import owner_dishes_by_ref
from vian_studio.models import Scene, SourceVideo
from vian_studio.planning.claims import MenuNames, scene_clip_text, verified_dishes
from vian_studio.repositories import BrandSnapshotRepository

__all__ = ["verified_dishes_by_scene"]


def verified_dishes_by_scene(
    session: Session, resolver: EvidenceResolver, scene_ids: Iterable[uuid.UUID]
) -> dict[uuid.UUID, list[str]]:
    """Scene id -> the menu dishes it may be named after (sorted; every asked scene is a key, a
    scene that is gone or names nothing has an empty list)."""
    wanted = list(dict.fromkeys(scene_ids))
    out: dict[uuid.UUID, list[str]] = {scene_id: [] for scene_id in wanted}
    if not wanted:
        return out
    items = BrandSnapshotRepository(session).approved_menu_items()
    names = MenuNames(
        (item.canonical_name, [a for a in item.aliases if isinstance(a, str)])
        for item in items
        if item.status is EvidenceStatus.VERIFIED
    )
    if not names.terms:
        return out
    rows = list(
        session.execute(
            select(Scene.id, Scene.source_video_id, Scene.transcript, Scene.ocr).where(
                Scene.id.in_(wanted)
            )
        )
    )
    made = set(
        session.scalars(
            select(SourceVideo.id).where(
                SourceVideo.id.in_({row[1] for row in rows}), SourceVideo.origin.is_not(None)
            )
        )
    )
    corrections = load_corrections(session, [row[0] for row in rows])
    owner = owner_dishes_by_ref(session, [str(row[0]) for row in rows])
    for scene_id, source_id, transcript, ocr in rows:
        if source_id in made:  # an AI or an animation made it: never a dish
            continue
        correction = corrections.get(scene_id)
        out[scene_id] = sorted(
            verified_dishes(
                resolver,
                scene_clip_text(transcript, ocr),
                names,
                correction.removed_terms if correction else (),
                owner=owner.get(str(scene_id)),
            )
        )
    return out
