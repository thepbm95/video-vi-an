"""Shapes of a feedback event. The allowed `source`, `kind`, `status` and `verdict` values live here
as Literals (the table has no CHECK on them), so a new kind is one line here and no migration."""

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from vian_studio.config import DEFAULT_PROJECT_ID

FeedbackSource = Literal["storyboard", "editor", "review", "bao_sai", "create", "library"]
FeedbackKind = Literal[
    "scene_verdict",
    "scene_note",  # a note on a scene the person has not judged (no verdict, no pin)
    "shot_verdict",
    "text_edit",
    "overlay_move",
    "overlay_style",
    "transition_change",
    "effect_change",
    "scene_insert",
    "scene_remove",
    "scene_exclude",  # a scene taken out of (or put back into) an animated template
    "scene_reorder",
    "timed_note",
    "whole_note",
    "storyboard_note",
    "storyboard_review",  # the owner approved a storyboard (the timeline is planned after it)
    "coverage_choice",
    "ai_suggestion",  # Dùng / Bỏ qua a 3D or Flow suggestion
    "report_wrong",  # the copy of a Báo sai
    "render_review",  # the owner's verdict on a finished render (Duyệt / Yêu cầu sửa / Từ chối)
    "claim_edit",  # a claim of a script edited or approved (reason_codes ["dish_name"]: the name)
    "undo",  # takes back an editor change (after.reverted_event_id names it)
    "dish_label",  # Xác nhận món: a clip's or a scene's dish confirmed, changed or cleared
    "concept_review",  # the owner cleared the planner's "idea needs a look" flag
    "animated_scene",  # an animated scene made for the library (a template, a dish, seconds)
    "timeline_delete",  # a video deleted from the library (written before it goes)
    "lesson_retire",  # a Báo sai lesson switched off (target_ref `lesson:<id>`)
]
# "failed": a batch sent to the AI whose rewrite could not be made (planning/revise_batch.py).
FeedbackStatus = Literal["applied", "pending", "sent", "resolved", "discarded", "failed"]
# hop / doi / bo: a shot, scene or suggestion. approve / revise / reject: a render or a claim.
FeedbackVerdict = Literal["hop", "doi", "bo", "approve", "revise", "reject"]

MAX_REASON_TEXT_CHARS = 1000  # the table's CHECK


class FeedbackEventIn(BaseModel):
    """What a route hands to `record_feedback_event`. The actor comes from the signed-in person,
    never from here."""

    model_config = ConfigDict(extra="forbid")

    source: FeedbackSource
    kind: FeedbackKind
    project_id: str = Field(default=DEFAULT_PROJECT_ID, min_length=1, max_length=64)
    concept_id: uuid.UUID | None = None
    timeline_id: uuid.UUID | None = None
    render_id: uuid.UUID | None = None
    clip_index: int | None = Field(default=None, ge=0)
    shot_index: int | None = Field(default=None, ge=0)
    at_ms: int | None = Field(default=None, ge=0)
    scene_ref: str | None = Field(default=None, max_length=64)
    target_ref: str | None = Field(default=None, max_length=64)  # e.g. "overlay:3", "hook"
    verdict: FeedbackVerdict | None = None
    reason_codes: list[str] = Field(default_factory=list, max_length=20)
    reason_text: str | None = Field(default=None, max_length=MAX_REASON_TEXT_CHARS)
    before: dict[str, Any] | None = None  # only the fields that changed
    after: dict[str, Any] | None = None
    batch_id: uuid.UUID | None = None
    status: FeedbackStatus = "applied"
    result_timeline_id: uuid.UUID | None = None
    lesson_id: uuid.UUID | None = None

    @field_validator("reason_text")
    @classmethod
    def _blank_is_none(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        return value or None

    @field_validator("reason_codes")
    @classmethod
    def _clean_codes(cls, value: list[str]) -> list[str]:
        codes = [code.strip() for code in value]
        if any(not code or len(code) > 64 for code in codes):
            raise ValueError("mã lý do phải có 1 đến 64 ký tự")
        return codes


class FeedbackEventOut(BaseModel):
    """A stored event. `source`, `kind` and `status` are plain strings here, so an old row with a
    value this version no longer lists is still readable."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    created_at: datetime
    project_id: str
    source: str
    kind: str
    concept_id: uuid.UUID | None = None
    timeline_id: uuid.UUID | None = None
    render_id: uuid.UUID | None = None
    clip_index: int | None = None
    shot_index: int | None = None
    at_ms: int | None = None
    scene_ref: str | None = None
    target_ref: str | None = None
    verdict: str | None = None
    reason_codes: list[str]
    reason_text: str | None = None
    before: dict[str, Any] | None = None
    after: dict[str, Any] | None = None
    actor_id: str
    actor_name: str
    batch_id: uuid.UUID | None = None
    status: str
    result_timeline_id: uuid.UUID | None = None
    lesson_id: uuid.UUID | None = None
