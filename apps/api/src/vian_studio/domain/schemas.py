"""Pydantic input schemas validated before reaching the database."""

from pydantic import BaseModel, ConfigDict, Field

from vian_studio.domain.enums import ReviewDecision


class ReviewCreate(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    reviewer: str = Field(min_length=1, max_length=120)
    decision: ReviewDecision
    notes: str | None = None
