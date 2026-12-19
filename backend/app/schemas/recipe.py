from __future__ import annotations

import math
import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

SourceRefType = Literal[
    "transcript_segment",
    "audio_note_transcript",
    "audio_note",
    "typed_note",
    "visual_observation",
    "clarification",
]

EvidenceModality = Literal["spoken", "typed", "visual", "user_confirmed"]

QuantityPrecision = Literal["exact", "estimated", "approximate", "unknown"]

ClarificationCategory = Literal[
    "missing_quantity",
    "uncertain_estimate",
    "source_conflict",
    "missing_step",
    "timing",
    "other",
]

UncertaintyKind = Literal[
    "missing_quantity",
    "uncertain_estimate",
    "source_conflict",
    "missing_step",
    "timing",
    "sensory_spoken_only",
    "other",
]

NON_VISUAL_SENSORY_RE = re.compile(
    r"\b("
    r"smells?|smelling|aroma|aromatic|fragrant|fragrance|"
    r"tastes?|tasting|flavou?r(?:s|ful|ed|ing)?|"
    r"sweet(?:er|ness)?|salty|saltiness|spicy|spiciness|sour(?:ness)?|"
    r"bitter(?:ness)?|pungent|tangy|savou?ry|"
    r"sizzl(?:e|es|ing)|crackl(?:e|es|ing)|popping|sounds? like|"
    r"khushboo|swaad|awaaz|mahak|mehak|teekha|tikha|namkeen|meetha|khatta|kadwa|kadva"
    r")\b",
    re.IGNORECASE,
)


def _check_finite_range(value: float | None, name: str) -> float | None:
    if value is not None and not math.isfinite(value):
        raise ValueError(f"{name} must be a finite number")
    return value


class SourceRef(BaseModel):
    """Structured provenance link tying every recipe claim to a real session record."""

    model_config = ConfigDict(extra="forbid")

    source_type: SourceRefType
    source_id: str = Field(..., min_length=1, max_length=64)
    modality: EvidenceModality
    label: str | None = Field(default=None, max_length=200)

    @field_validator("source_id")
    @classmethod
    def strip_source_id(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("source_id must not be blank")
        return cleaned


class RecipeIngredient(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(..., min_length=1, max_length=150)
    quantity_text: str | None = Field(default=None, max_length=150)
    numeric_value: float | None = Field(default=None, gt=0.0)
    estimated_min: float | None = Field(default=None, gt=0.0)
    estimated_max: float | None = Field(default=None, gt=0.0)
    unit: str | None = Field(default=None, max_length=64)
    precision: QuantityPrecision
    is_uncertain: bool
    confidence: float | None = Field(default=None, ge=0.0, le=1.0)
    conflict_note: str | None = Field(default=None, max_length=500)
    source_refs: list[SourceRef] = Field(..., min_length=1)

    @model_validator(mode="after")
    def validate_quantity_consistency(self) -> RecipeIngredient:
        _check_finite_range(self.numeric_value, "numeric_value")
        _check_finite_range(self.estimated_min, "estimated_min")
        _check_finite_range(self.estimated_max, "estimated_max")
        _check_finite_range(self.confidence, "confidence")

        if (
            self.estimated_min is not None
            and self.estimated_max is not None
            and self.estimated_min > self.estimated_max
        ):
            raise ValueError("estimated_min must not exceed estimated_max")

        if self.precision == "unknown":
            if (
                self.numeric_value is not None
                or self.estimated_min is not None
                or self.estimated_max is not None
            ):
                raise ValueError(
                    "numeric_value/estimated_min/estimated_max must be null when precision='unknown'"
                )
            if not self.is_uncertain:
                raise ValueError("is_uncertain must be true when precision='unknown'")

        if self.precision == "exact":
            if self.estimated_min is not None or self.estimated_max is not None:
                raise ValueError(
                    "estimated_min/estimated_max must be null when precision='exact'"
                )
            if self.numeric_value is None and not (
                self.quantity_text and self.quantity_text.strip()
            ):
                raise ValueError(
                    "precision='exact' requires numeric_value or an explicit quantity_text"
                )

        if self.precision == "approximate":
            if self.numeric_value is not None:
                raise ValueError(
                    "numeric_value must be null when precision='approximate'; "
                    "use quantity_text (e.g. 'thoda sa') or estimated_min/estimated_max"
                )
            if not self.is_uncertain:
                raise ValueError("is_uncertain must be true when precision='approximate'")

        if self.precision == "estimated":
            if not self.is_uncertain:
                raise ValueError("is_uncertain must be true when precision='estimated'")
            if self.numeric_value is not None and (
                self.estimated_min is not None or self.estimated_max is not None
            ):
                raise ValueError(
                    "Do not combine numeric_value with estimated_min/estimated_max "
                    "when precision='estimated'"
                )
            if (
                self.numeric_value is None
                and self.estimated_min is None
                and self.estimated_max is None
                and not (self.quantity_text and self.quantity_text.strip())
            ):
                raise ValueError(
                    "precision='estimated' requires estimated bounds, numeric_value, "
                    "or quantity_text"
                )

        return self


class RecipeStep(BaseModel):
    model_config = ConfigDict(extra="forbid")

    step_number: int = Field(..., ge=1)
    instruction: str = Field(..., min_length=3, max_length=1000)
    duration_text: str | None = Field(default=None, max_length=100)
    temperature_text: str | None = Field(default=None, max_length=100)
    timestamp_start: float | None = Field(default=None, ge=0.0)
    timestamp_is_estimated: bool | None = None
    is_uncertain: bool = False
    confidence: float | None = Field(default=None, ge=0.0, le=1.0)
    source_refs: list[SourceRef] = Field(..., min_length=1)

    @model_validator(mode="after")
    def validate_numbers(self) -> RecipeStep:
        _check_finite_range(self.timestamp_start, "timestamp_start")
        _check_finite_range(self.confidence, "confidence")
        return self


class CookingCueItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    cue: str = Field(..., min_length=2, max_length=500)
    cue_type: Literal["visual", "sensory_spoken", "texture_stage", "other"]
    modality: EvidenceModality
    timestamp: float | None = Field(default=None, ge=0.0)
    timestamp_is_estimated: bool | None = None
    confidence: float | None = Field(default=None, ge=0.0, le=1.0)
    source_refs: list[SourceRef] = Field(..., min_length=1)

    @model_validator(mode="after")
    def validate_modality_rules(self) -> CookingCueItem:
        _check_finite_range(self.timestamp, "timestamp")
        _check_finite_range(self.confidence, "confidence")

        if self.cue_type == "visual" and self.modality != "visual":
            raise ValueError(
                "Contradictory cooking cue classification: cue_type='visual' requires "
                "modality='visual'"
            )
        if self.cue_type == "sensory_spoken" and self.modality == "visual":
            raise ValueError(
                "Contradictory cooking cue classification: cue_type='sensory_spoken' must "
                "not use modality='visual'"
            )
        if self.modality == "visual" or self.cue_type == "visual":
            if NON_VISUAL_SENSORY_RE.search(self.cue):
                raise ValueError(
                    "Spoken sensory cue (smell/taste/sound) must not be attributed to visual modality"
                )
            if not any(ref.source_type == "visual_observation" for ref in self.source_refs):
                raise ValueError(
                    "Visual cooking cues must reference at least one visual_observation source_ref"
                )
        return self


class UncertaintyItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    field_reference: str = Field(..., min_length=1, max_length=255)
    reason: str = Field(..., min_length=3, max_length=600)
    kind: UncertaintyKind
    conflicting_statements: list[str] = Field(default_factory=list)
    source_refs: list[SourceRef] = Field(..., min_length=1)


class ProposedClarification(BaseModel):
    model_config = ConfigDict(extra="forbid")

    category: ClarificationCategory
    field_reference: str = Field(..., min_length=1, max_length=255)
    question: str = Field(..., min_length=5, max_length=500)
    suggested_value: str | None = Field(default=None, max_length=255)
    source_refs: list[SourceRef] = Field(default_factory=list)


class RecipeSourceSummary(BaseModel):
    model_config = ConfigDict(extra="forbid")

    original_transcript_count: int = Field(..., ge=0)
    audio_note_transcript_count: int = Field(..., ge=0)
    audio_note_count: int = Field(..., ge=0)
    typed_note_count: int = Field(..., ge=0)
    visual_observation_count: int = Field(..., ge=0)
    confirmed_clarification_count: int = Field(..., ge=0)
    kept_approx_clarification_count: int = Field(..., ge=0)
    pending_clarification_count: int = Field(..., ge=0)
    dismissed_clarification_count: int = Field(..., ge=0)
    has_estimated_timestamps: bool
    partial_sources_used: bool


class RecipeSynthesisOutput(BaseModel):
    """Top-level strictly validated output produced by the Strands recipe agent."""

    model_config = ConfigDict(extra="forbid")

    title: str = Field(..., min_length=1, max_length=255)
    description: str | None = Field(default=None, max_length=1000)
    servings_text: str | None = Field(default=None, max_length=100)
    servings_source_refs: list[SourceRef] = Field(default_factory=list)
    status: Literal["draft", "needs_clarification"]
    ingredients: list[RecipeIngredient] = Field(default_factory=list)
    preparation_steps: list[RecipeStep] = Field(default_factory=list)
    cooking_steps: list[RecipeStep] = Field(default_factory=list)
    cooking_cues: list[CookingCueItem] = Field(default_factory=list)
    uncertainties: list[UncertaintyItem] = Field(default_factory=list)
    proposed_clarifications: list[ProposedClarification] = Field(default_factory=list)
    source_summary: RecipeSourceSummary

    @model_validator(mode="after")
    def validate_output_consistency(self) -> RecipeSynthesisOutput:
        if not self.ingredients and not self.preparation_steps and not self.cooking_steps:
            raise ValueError(
                "Recipe output must contain at least one ingredient, preparation step, "
                "or cooking step"
            )

        if self.servings_text is not None:
            if not self.servings_text.strip():
                raise ValueError("servings_text must be null rather than blank")
            if not self.servings_source_refs:
                raise ValueError(
                    "servings_source_refs must cite supporting evidence whenever servings_text "
                    "is provided"
                )
        elif self.servings_source_refs:
            raise ValueError("servings_source_refs must be empty when servings_text is null")

        has_uncertain_items = (
            bool(self.uncertainties)
            or bool(self.proposed_clarifications)
            or self.source_summary.pending_clarification_count > 0
            or any(
                ing.is_uncertain or ing.precision in {"unknown", "approximate", "estimated"}
                for ing in self.ingredients
            )
            or any(step.is_uncertain for step in self.preparation_steps)
            or any(step.is_uncertain for step in self.cooking_steps)
        )
        if has_uncertain_items and self.status == "draft":
            raise ValueError(
                "status must be 'needs_clarification' when uncertainties, proposed_clarifications, "
                "or uncertain ingredients/steps are present"
            )

        return self
