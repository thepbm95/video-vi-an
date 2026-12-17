"""What the lessons of a project look like to the code that writes prompts and searches scenes.

Phase C will make lessons out of the feedback events. Until then the only lessons are the Báo sai
ones (`feedback_items`); `BaoSaiLessonSource` reads them through the same `LessonSource` shape, so
the callers do not change when the source does. Nothing here is wired into a prompt yet.
"""

import re
import uuid
from typing import Literal, Protocol, get_args

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import literal_column, select
from sqlalchemy.orm import Session, sessionmaker

from vian_studio.config import DEFAULT_PROJECT_ID
from vian_studio.models import FeedbackEvent, FeedbackItem

# Where a lesson can be used: the idea prompt, the storyboard prompt, the timeline prompt and the
# scene search.
LessonPurpose = Literal["idea", "storyboard", "timeline", "scene_search"]
LESSON_PURPOSES: tuple[str, ...] = get_args(LessonPurpose)
# "project": a rule about the videos in general; "scene": about particular scenes of the library.
LessonScope = Literal["project", "scene"]

MAX_LESSON_TEXT_CHARS = 200
DEFAULT_LESSON_LIMIT = 50  # the same as the prompts' `planning_feedback_limit`


class LessonRule(BaseModel):
    """One rule the AI is told about. `examples` are ids of the feedback events it came from;
    `hits` is how many times it has been applied (0 where the source does not count)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str = Field(min_length=1, max_length=64)
    text: str = Field(min_length=1, max_length=MAX_LESSON_TEXT_CHARS)
    examples: list[uuid.UUID] = Field(default_factory=list)
    hits: int = Field(default=0, ge=0)
    active: bool = True
    scope: LessonScope = "project"


class LessonSource(Protocol):
    """Where the active lessons of a project come from."""

    def active_lessons(self, project_id: str, purpose: LessonPurpose) -> list[LessonRule]:
        """The lessons in force for `purpose`, newest first."""
        ...


def _short(text: str) -> str:
    """One line of at most `MAX_LESSON_TEXT_CHARS` characters."""
    line = re.sub(r"\s+", " ", text).strip()
    if len(line) <= MAX_LESSON_TEXT_CHARS:
        return line
    return line[: MAX_LESSON_TEXT_CHARS - 1].rstrip() + "…"


class BaoSaiLessonSource:
    """The Báo sai lessons (`feedback_items`) as a `LessonSource`. They have no project column and
    belong to the one project there is today, so any other project has none. Every active lesson
    applies to the idea, storyboard and timeline prompts (as `_negative_feedback` gives them now);
    the scene search only has use for those that name scenes (their corrections)."""

    def __init__(
        self, factory: sessionmaker[Session], *, limit: int = DEFAULT_LESSON_LIMIT
    ) -> None:
        self._factory = factory
        self._limit = limit

    def active_lessons(self, project_id: str, purpose: LessonPurpose) -> list[LessonRule]:
        if purpose not in LESSON_PURPOSES:
            raise ValueError(f"unknown lesson purpose: {purpose!r}")
        if project_id != DEFAULT_PROJECT_ID:
            return []
        with self._factory() as session:
            items = list(
                session.scalars(
                    select(FeedbackItem)
                    .where(FeedbackItem.active.is_(True))
                    .order_by(
                        FeedbackItem.created_at.desc(),
                        literal_column("feedback_items.rowid").desc(),
                        FeedbackItem.id.desc(),
                    )
                )
            )
            if purpose == "scene_search":
                items = [item for item in items if item.scenes]
            items = items[: self._limit]
            examples = _examples(session, {str(item.id) for item in items})
            return [
                LessonRule(
                    id=str(item.id),
                    text=_short(item.reason),
                    examples=examples.get(str(item.id), []),
                    scope="scene" if item.scenes else "project",
                )
                for item in items
            ]


def _examples(session: Session, item_ids: set[str]) -> dict[str, list[uuid.UUID]]:
    """Báo sai item id -> the `report_wrong` events that copy it (oldest first); an old lesson,
    saved before the events existed, has none."""
    found: dict[str, list[uuid.UUID]] = {}
    if not item_ids:
        return found
    rows = session.execute(
        select(FeedbackEvent.id, FeedbackEvent.after)
        .where(FeedbackEvent.kind == "report_wrong")
        .order_by(
            FeedbackEvent.created_at,
            literal_column("feedback_events.rowid"),
            FeedbackEvent.id,
        )
    )
    for event_id, after in rows:
        item_id = after.get("feedback_item_id") if isinstance(after, dict) else None
        if item_id in item_ids:
            found.setdefault(item_id, []).append(event_id)
    return found
