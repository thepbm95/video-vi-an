"""Which scenes of a script need a person to say when the lid comes off before steam is drawn
(phase B, task R1e).

The lid detector is not reliable yet (STATUS-R1c: no real lid lifting found), so a scene with a pot
or wok (`Scene.regions` marks its boxes `steam_ok: false`, see
`intelligence.regions.needs_lid_time`) gets steam only when the clip carries `steam_open_ms`, the
moment in the clip where a person saw the lid come off. A bowl or plate has no lid, and a scene
without regions behaves as before.
"""

import uuid
from collections.abc import Iterable

from sqlalchemy import select
from sqlalchemy.orm import Session

from vian_studio.intelligence.regions import needs_lid_time
from vian_studio.models import Scene
from vian_studio.planning.effects import STEAM_NEEDS_LID_TIME

__all__ = ["STEAM_NEEDS_LID_TIME", "lid_time_scenes"]


def lid_time_scenes(session: Session, scene_ids: Iterable[str]) -> frozenset[str]:
    """The ids (as given) among `scene_ids` of scenes that need the lid time. An id that is not a
    scene of the library (or whose regions say nothing) is left out."""
    keys: dict[uuid.UUID, str] = {}
    for raw in scene_ids:
        try:
            keys[uuid.UUID(str(raw))] = str(raw)
        except ValueError:
            continue
    if not keys:
        return frozenset()
    rows = session.execute(select(Scene.id, Scene.regions).where(Scene.id.in_(list(keys))))
    return frozenset(keys[scene_id] for scene_id, regions in rows if needs_lid_time(regions))
