"""Strict Pydantic schemas for Phase 5C recipe synthesis jobs, recipes, and clarifications."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

SynthesisJobStatus = Literal["queued", "running", "completed", "failed"]
ClarificationStatus = Literal["pending", "confirmed", "kept_approx", "dismissed"]
ClarificationRespondStatus = Literal["confirmed", "kept_approx", "dismissed"]
RecipeStatus = Literal["draft", "needs_clarification", "finalized"]


class StartRecipeSynthesisRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    force_resynthesize: bool = False


class RecipeSynthesisJobResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    session_id: UUID
    status: SynthesisJobStatus
    model_id: str | None = None
    input_snapshot_summary: dict[str, Any] | None = None
    error_message: str | None = None
    created_at: datetime
    updated_at: datetime
    completed_at: datetime | None = None


class ClarificationRespondRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: ClarificationRespondStatus
    user_response: str | None = Field(default=None, max_length=2000)

    @field_validator("user_response")
    @classmethod
    def normalize_response(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned if cleaned else None

    @model_validator(mode="after")
    def require_response_when_confirmed(self) -> ClarificationRespondRequest:
        if self.status == "confirmed" and not self.user_response:
            raise ValueError("user_response is required when status='confirmed'")
        return self


class RecipeVersionSummaryResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    session_id: UUID
    synthesis_job_id: UUID | None = None
    title: str
    status: RecipeStatus
    version: int = Field(..., ge=1)
    model_id: str | None = None
    servings_text: str | None = None
    created_at: datetime
    updated_at: datetime


class RecipeDetailResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    session_id: UUID
    synthesis_job_id: UUID | None = None
    title: str
    description: str | None = None
    servings_text: str | None = None
    servings_source_refs: list[dict[str, Any]] | None = None
    status: RecipeStatus
    version: int = Field(..., ge=1)
    model_id: str | None = None
    source_summary: dict[str, Any] | None = None
    ingredients: list[dict[str, Any]] = Field(default_factory=list)
    preparation_steps: list[dict[str, Any]] = Field(default_factory=list)
    cooking_steps: list[dict[str, Any]] = Field(default_factory=list)
    cooking_cues: list[dict[str, Any]] = Field(default_factory=list)
    uncertainties: list[dict[str, Any]] = Field(default_factory=list)
    created_at: datetime
    updated_at: datetime


class RecipeFinalizeResponse(BaseModel):
    recipe: RecipeDetailResponse
    session_status: str
    retained_approximation_count: int = Field(..., ge=0)
