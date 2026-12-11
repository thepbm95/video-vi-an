"""Scenes the owner took out of an animated template ("Bỏ cảnh này", phase B, J4).

The picture carousel shows real scenes of a dish; one of them may still carry something the
machine cannot see (a word on a shirt, a face), so the owner can drop a scene from the template and
bring it back. The list is kept per template as JSON in the `settings` table (key
`animated_exclusions`: {"dish_carousel": [scene ids]}): that table already holds the app's
small JSON values (the restaurant details), so no migration and no new table are needed for a
short list that is read whole and written whole. Only templates made of library scenes take one.
"""

import uuid
from collections.abc import Mapping

from sqlalchemy.orm import Session

from vian_studio.repositories import SettingRepository

__all__ = [
    "EXCLUSIONS_KEY",
    "SCENE_TEMPLATES",
    "exclude_scene",
    "load_exclusions",
    "restore_scene",
]

EXCLUSIONS_KEY = "animated_exclusions"
SCENE_TEMPLATES: tuple[str, ...] = ("dish_carousel",)  # the templates made of library scenes


def _stored(session: Session) -> dict[str, list[str]]:
    raw = SettingRepository(session).get_value(EXCLUSIONS_KEY)
    out: dict[str, list[str]] = {}
    if isinstance(raw, Mapping):
        for template, ids in raw.items():
            if isinstance(template, str) and isinstance(ids, list):
                out[template] = [str(i) for i in ids if isinstance(i, str)]
    return out


def load_exclusions(session: Session) -> dict[str, frozenset[str]]:
    """template -> the scene ids taken out of it."""
    return {template: frozenset(ids) for template, ids in _stored(session).items()}


def _save(session: Session, data: dict[str, list[str]]) -> None:
    SettingRepository(session).set(
        EXCLUSIONS_KEY, {template: sorted(set(ids)) for template, ids in data.items() if ids}
    )


def exclude_scene(session: Session, template: str, scene_id: uuid.UUID) -> bool:
    """Take `scene_id` out of `template`. False (nothing changed) when it already was."""
    data = _stored(session)
    ids = data.setdefault(template, [])
    if str(scene_id) in ids:
        return False
    ids.append(str(scene_id))
    _save(session, data)
    return True


def restore_scene(session: Session, template: str, scene_id: uuid.UUID) -> bool:
    """Bring `scene_id` back into `template`. False when it was not taken out."""
    data = _stored(session)
    ids = data.get(template, [])
    if str(scene_id) not in ids:
        return False
    data[template] = [i for i in ids if i != str(scene_id)]
    _save(session, data)
    return True
