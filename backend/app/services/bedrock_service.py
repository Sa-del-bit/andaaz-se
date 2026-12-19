from __future__ import annotations

import json
import math
import re
import time
from typing import Any, Literal

import boto3
from botocore.exceptions import (
    BotoCoreError,
    ClientError,
    NoCredentialsError,
    PartialCredentialsError,
)
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from app.core.config import Settings

ObservationCategory = Literal[
    "gesture_measurement",
    "ingredient_softening",
    "milk_reduction",
    "thickening",
    "color_texture",
    "stage_transition",
]

EstimationMethod = Literal[
    "visual_utensil_count",
    "visual_pour_duration",
    "insufficient_evidence",
    "unknown",
]

_NON_VISUAL_CLAIM_RE = re.compile(
    r"\b(smells?|aroma|fragrant|fragrance|tastes?|tasting|savory flavor|"
    r"sizzling sound|sounds? like|crackle sound|khushboo|swaad|awaaz)\b",
    re.IGNORECASE,
)


class BedrockError(Exception):
    """Base error raised by Amazon Bedrock multimodal integration."""


class BedrockConfigurationError(BedrockError):
    """Raised when Bedrock model ID or AWS credentials/permissions are unavailable."""


class BedrockValidationError(BedrockError):
    """Raised when Bedrock output fails strict schema or evidence validation."""


class BedrockObservationItem(BaseModel):
    """Strict, zero-trust schema for a single visual observation returned by Bedrock.

    - Out-of-range confidence values are REJECTED (never silently clamped).
    - Non-visual modalities are structurally REJECTED by `evidence_modality`.
    - Extra/unexpected keys are FORBIDDEN.
    """

    model_config = ConfigDict(extra="forbid")

    category: ObservationCategory
    observation_type: str = Field(..., min_length=1, max_length=100)
    description: str = Field(..., min_length=3, max_length=1000)
    evidence_modality: Literal["visual"]
    confidence: float | None = Field(default=None, ge=0.0, le=1.0)
    primary_frame_id: str = Field(..., min_length=1, max_length=64)
    supporting_frame_ids: list[str] = Field(..., min_length=1)
    transcript_segment_id: str | None = Field(default=None, max_length=64)
    is_uncertain: bool
    observed_utensil: str | None = Field(default=None, max_length=100)
    observed_action: str | None = Field(default=None, max_length=100)
    estimation_method: EstimationMethod = "unknown"
    estimated_min: float | None = Field(default=None, gt=0.0)
    estimated_max: float | None = Field(default=None, gt=0.0)
    unit: str | None = Field(default=None, max_length=50)
    conflicts_with_transcript: bool = False
    conflict_note: str | None = Field(default=None, max_length=500)

    @model_validator(mode="after")
    def validate_ranges_and_modality(self) -> BedrockObservationItem:
        if self.confidence is not None and not math.isfinite(self.confidence):
            raise ValueError("confidence must be a finite float between 0.0 and 1.0")
        if self.estimated_min is not None and not math.isfinite(self.estimated_min):
            raise ValueError("estimated_min must be finite")
        if self.estimated_max is not None and not math.isfinite(self.estimated_max):
            raise ValueError("estimated_max must be finite")
        if (
            self.estimated_min is not None
            and self.estimated_max is not None
            and self.estimated_min > self.estimated_max
        ):
            raise ValueError("estimated_min must not exceed estimated_max")
        if self.estimation_method in {"unknown", "insufficient_evidence"}:
            if self.estimated_min is not None or self.estimated_max is not None:
                raise ValueError(
                    "estimated_min/estimated_max must be null when estimation_method is "
                    "'unknown' or 'insufficient_evidence'"
                )
        if _NON_VISUAL_CLAIM_RE.search(self.description):
            raise ValueError(
                "Observation description contains non-visual sensory claim (taste/smell/sound)"
            )
        return self


class BedrockBatchResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    observations: list[BedrockObservationItem] = Field(default_factory=list)


def _strip_json_fences(raw_text: str) -> str:
    text = raw_text.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.IGNORECASE)
        text = re.sub(r"\s*```$", "", text)
    return text.strip()


def validate_bedrock_observations(
    raw_text: str,
    *,
    allowed_frame_ids: set[str],
    allowed_segment_ids: set[str],
) -> tuple[list[BedrockObservationItem], list[str]]:
    """Strictly parse and validate model JSON against schema AND session/job allow-lists.

    Returns `(accepted_items, rejection_reasons)`. Model output stays untrusted
    until every check passes.
    """
    cleaned = _strip_json_fences(raw_text)
    try:
        parsed = json.loads(cleaned)
    except json.JSONDecodeError as exc:
        raise BedrockValidationError(f"Bedrock response is not valid JSON: {exc}") from exc

    if not isinstance(parsed, dict) or "observations" not in parsed:
        raise BedrockValidationError("Bedrock JSON must be an object with an 'observations' list.")

    raw_items = parsed["observations"]
    if not isinstance(raw_items, list):
        raise BedrockValidationError("'observations' must be a JSON array.")

    accepted: list[BedrockObservationItem] = []
    rejected: list[str] = []

    for idx, raw_item in enumerate(raw_items):
        try:
            item = BedrockObservationItem.model_validate(raw_item)
        except ValidationError as exc:
            rejected.append(f"Item {idx} failed schema validation: {exc.errors()[0]['msg']}")
            continue

        # Zero-trust frame ID check
        if item.primary_frame_id not in allowed_frame_ids:
            rejected.append(
                f"Item {idx} rejected: primary_frame_id '{item.primary_frame_id}' not in current job."
            )
            continue

        invalid_support = [fid for fid in item.supporting_frame_ids if fid not in allowed_frame_ids]
        if invalid_support:
            rejected.append(
                f"Item {idx} rejected: invalid supporting_frame_ids {invalid_support}."
            )
            continue

        deduped_support = list(dict.fromkeys([item.primary_frame_id, *item.supporting_frame_ids]))
        if not deduped_support:
            rejected.append(f"Item {idx} rejected: no valid supporting frames.")
            continue

        # Zero-trust transcript segment ID check
        if item.transcript_segment_id and item.transcript_segment_id not in allowed_segment_ids:
            rejected.append(
                f"Item {idx} rejected: transcript_segment_id '{item.transcript_segment_id}' "
                "does not belong to this session."
            )
            continue

        accepted.append(item.model_copy(update={"supporting_frame_ids": deduped_support}))

    return accepted, rejected


class BedrockMultimodalService:
    """Real boto3 bedrock-runtime Converse API wrapper.

    Never hardcodes a default model ID and never silently switches models/providers.
    """

    def __init__(
        self,
        *,
        client: Any,
        model_id: str,
        max_tokens: int = 1500,
        max_retries: int = 2,
    ) -> None:
        if not model_id or not model_id.strip():
            raise BedrockConfigurationError(
                "BEDROCK_MODEL_ID is not configured. Set an enabled multimodal model or "
                "cross-region inference profile ID in backend/.env."
            )
        self.client = client
        self.model_id = model_id.strip()
        self.max_tokens = max_tokens
        self.max_retries = max(0, max_retries)

    @classmethod
    def from_settings(cls, settings: Settings) -> BedrockMultimodalService:
        if not settings.bedrock_model_id:
            raise BedrockConfigurationError(
                "BEDROCK_MODEL_ID is not configured. Full video analysis requires an explicit "
                "Amazon Bedrock multimodal model ID in backend/.env (no fake observations)."
            )

        session_kwargs: dict[str, Any] = {"region_name": settings.aws_region}
        if settings.aws_profile:
            session_kwargs["profile_name"] = settings.aws_profile
        elif settings.aws_access_key_id and settings.aws_secret_access_key:
            session_kwargs["aws_access_key_id"] = settings.aws_access_key_id
            session_kwargs["aws_secret_access_key"] = settings.aws_secret_access_key
            if settings.aws_session_token:
                session_kwargs["aws_session_token"] = settings.aws_session_token

        try:
            boto_session = boto3.Session(**session_kwargs)
            if boto_session.get_credentials() is None:
                raise BedrockConfigurationError(
                    "AWS credentials are not configured for Amazon Bedrock. Set AWS_PROFILE, "
                    "AWS_ACCESS_KEY_ID/AWS_SECRET_ACCESS_KEY, or an IAM role in backend/.env."
                )
            client = boto_session.client("bedrock-runtime")
        except (NoCredentialsError, PartialCredentialsError) as exc:
            raise BedrockConfigurationError(
                "Incomplete or missing AWS credentials for Amazon Bedrock."
            ) from exc
        except BotoCoreError as exc:
            raise BedrockConfigurationError(
                f"Failed to initialize Amazon Bedrock client: {exc}"
            ) from exc

        return cls(
            client=client,
            model_id=settings.bedrock_model_id,
            max_tokens=settings.bedrock_max_tokens,
            max_retries=settings.bedrock_max_retries,
        )

    def analyze_frames_json(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        frame_images: list[tuple[str, bytes]],
    ) -> str:
        """Send resized JPEG frames + grounded prompt to Bedrock Converse API."""
        content_blocks: list[dict[str, Any]] = []
        for frame_label, jpeg_bytes in frame_images:
            content_blocks.append({"text": f"Frame ID: {frame_label}"})
            content_blocks.append(
                {
                    "image": {
                        "format": "jpeg",
                        "source": {"bytes": jpeg_bytes},
                    }
                }
            )
        content_blocks.append({"text": user_prompt})

        request_kwargs = {
            "modelId": self.model_id,
            "system": [{"text": system_prompt}],
            "messages": [{"role": "user", "content": content_blocks}],
            "inferenceConfig": {
                "maxTokens": self.max_tokens,
                "temperature": 0.0,
            },
        }

        last_exc: Exception | None = None
        for attempt in range(self.max_retries + 1):
            try:
                response = self.client.converse(**request_kwargs)
                output_blocks = (
                    response.get("output", {}).get("message", {}).get("content", [])
                )
                texts = [b["text"] for b in output_blocks if isinstance(b, dict) and "text" in b]
                if not texts:
                    raise BedrockValidationError(
                        "Amazon Bedrock returned no text content for visual analysis."
                    )
                return "\n".join(texts)
            except ClientError as exc:
                code = str(exc.response.get("Error", {}).get("Code", ""))
                message = str(exc.response.get("Error", {}).get("Message", exc))
                if code in {"ThrottlingException", "ServiceUnavailableException"} and attempt < self.max_retries:
                    last_exc = exc
                    time.sleep(0.5 * (2**attempt))
                    continue
                if code in {"AccessDeniedException", "UnauthorizedException", "AccessDenied"}:
                    raise BedrockConfigurationError(
                        f"Access denied calling Bedrock model '{self.model_id}'. Verify IAM "
                        "bedrock:InvokeModel permission and model access in this AWS region."
                    ) from exc
                if code in {"ResourceNotFoundException"}:
                    raise BedrockConfigurationError(
                        f"Bedrock model '{self.model_id}' is not available in this AWS region "
                        "or requires a cross-region inference profile ID."
                    ) from exc
                if code in {"ValidationException"}:
                    raise BedrockConfigurationError(
                        f"Bedrock rejected request for model '{self.model_id}' (verify Converse "
                        f"API and image-input support / inference profile): {message}"
                    ) from exc
                raise BedrockError(f"Amazon Bedrock error ({code}): {message}") from exc
            except (NoCredentialsError, PartialCredentialsError) as exc:
                raise BedrockConfigurationError(
                    "AWS credentials are missing or invalid for Amazon Bedrock."
                ) from exc
            except BotoCoreError as exc:
                raise BedrockError(f"Amazon Bedrock client error: {exc}") from exc

        raise BedrockError(f"Amazon Bedrock throttling persisted after retries: {last_exc}")
