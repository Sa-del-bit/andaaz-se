"""Single-coordinator Strands Agent for grounded recipe synthesis (Phase 5B).

Architecture:
- Uses ONE Strands ``Agent`` powered by ``BedrockModel`` (reusing ``BEDROCK_MODEL_ID``,
  ``AWS_REGION``, ``BEDROCK_MAX_RETRIES``, and ``SYNTHESIS_MAX_TOKENS`` — no
  ``STRANDS_MODEL_ID``).
- Evidence is loaded deterministically in Python via ``load_session_evidence_bundle``
  so no unrestricted database access or extra tool-loop round-trips are exposed.
- Executes 1 primary invocation + at most 1 controlled repair invocation using a
  fresh ``Agent`` instance on ``RecipeValidationError`` so evidence JSON is never
  duplicated in conversation history. Never returns an unvalidated recipe.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

import boto3
from botocore.config import Config as BotocoreConfig
from botocore.exceptions import (
    BotoCoreError,
    ClientError,
    NoCredentialsError,
    PartialCredentialsError,
)
from sqlalchemy.orm import Session as ORMSession

from strands import Agent
from strands.models.bedrock import BedrockModel

from app.agents.prompts import (
    RECIPE_SYNTHESIS_SYSTEM_PROMPT,
    build_repair_prompt,
    build_synthesis_user_prompt,
)
from app.agents.tools import (
    RecipeValidationError,
    SessionEvidenceBundle,
    load_session_evidence_bundle,
    validate_recipe_draft_strict,
)
from app.core.config import Settings
from app.schemas.recipe import RecipeSynthesisOutput

logger = logging.getLogger(__name__)

MAX_REPAIR_ATTEMPTS = 1
SYNTHESIS_TEMPERATURE = 0.0
BEDROCK_CONNECT_TIMEOUT_SEC = 10
BEDROCK_READ_TIMEOUT_SEC = 90


class RecipeAgentError(Exception):
    """Base exception for Phase 5B recipe synthesis agent failures."""


class RecipeAgentConfigurationError(RecipeAgentError):
    """Raised when BEDROCK_MODEL_ID or AWS credentials are missing or invalid."""


class NoUsableEvidenceError(RecipeAgentError):
    """Raised when a session has no usable transcripts, notes, observations, or clarifications."""


class RecipeAgentInvocationError(RecipeAgentError):
    """Raised when invoking the Strands Agent / BedrockModel fails."""


def build_boto_session(settings: Settings) -> boto3.Session:
    """Construct a boto3 Session from explicit Settings without exposing credentials."""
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
            raise RecipeAgentConfigurationError(
                "AWS credentials are not configured for recipe synthesis. "
                "Set AWS_PROFILE or backend AWS environment variables."
            )
        return boto_session
    except RecipeAgentConfigurationError:
        raise
    except (NoCredentialsError, PartialCredentialsError) as exc:
        raise RecipeAgentConfigurationError(
            "Incomplete or missing AWS credentials for recipe synthesis."
        ) from exc
    except BotoCoreError as exc:
        raise RecipeAgentConfigurationError(
            f"Failed to initialize AWS session for recipe synthesis ({type(exc).__name__})."
        ) from exc


def build_bedrock_model(
    settings: Settings,
    *,
    boto_session: boto3.Session | None = None,
    bedrock_model_cls: type[BedrockModel] = BedrockModel,
) -> BedrockModel:
    """Create a BedrockModel reusing BEDROCK_MODEL_ID, AWS_REGION, and SYNTHESIS_MAX_TOKENS.

    NOTE: strands-agents 1.70.0 raises ValueError if both ``boto_session`` and
    ``region_name`` are passed, so region is carried exclusively on ``boto_session``.
    """
    model_id = (settings.bedrock_model_id or "").strip()
    if not model_id:
        raise RecipeAgentConfigurationError(
            "BEDROCK_MODEL_ID is not configured. Set an enabled Amazon Bedrock model "
            "or cross-region inference profile ID in backend/.env."
        )

    session = boto_session if boto_session is not None else build_boto_session(settings)
    client_config = BotocoreConfig(
        connect_timeout=BEDROCK_CONNECT_TIMEOUT_SEC,
        read_timeout=BEDROCK_READ_TIMEOUT_SEC,
        retries={
            "max_attempts": max(1, settings.bedrock_max_retries + 1),
            "mode": "standard",
        },
    )
    return bedrock_model_cls(
        boto_session=session,
        boto_client_config=client_config,
        model_id=model_id,
        max_tokens=settings.synthesis_max_tokens,
        temperature=SYNTHESIS_TEMPERATURE,
        streaming=False,
    )


def create_recipe_agent(settings: Settings) -> Agent:
    """Build a fresh Strands coordinator Agent with zero unrestricted tools."""
    model = build_bedrock_model(settings)
    return Agent(
        model=model,
        system_prompt=RECIPE_SYNTHESIS_SYSTEM_PROMPT,
        tools=[],
        callback_handler=None,
    )


def _extract_result_text(result: Any) -> str:
    """Extract plain text from a Strands AgentResult or simple test mock result."""
    if isinstance(result, str):
        return result
    message = getattr(result, "message", None)
    if isinstance(message, dict):
        content = message.get("content")
        if isinstance(content, list):
            parts = [
                block["text"]
                for block in content
                if isinstance(block, dict) and isinstance(block.get("text"), str)
            ]
            if parts:
                return "".join(parts)
    return str(result)


def _invoke_agent_safely(agent: Any, prompt: str) -> str:
    try:
        raw_result = agent(prompt)
    except (NoCredentialsError, PartialCredentialsError) as exc:
        raise RecipeAgentConfigurationError(
            "AWS credentials failed during Bedrock recipe synthesis."
        ) from exc
    except ClientError as exc:
        err_code = exc.response.get("Error", {}).get("Code", "ClientError")
        logger.warning("Bedrock ClientError during recipe synthesis: %s", err_code)
        raise RecipeAgentInvocationError(
            f"Amazon Bedrock rejected recipe synthesis request ({err_code})."
        ) from exc
    except BotoCoreError as exc:
        logger.warning("Bedrock BotoCoreError during recipe synthesis: %s", type(exc).__name__)
        raise RecipeAgentInvocationError(
            f"Amazon Bedrock transport error during recipe synthesis ({type(exc).__name__})."
        ) from exc
    except RecipeAgentError:
        raise
    except Exception as exc:
        logger.exception("Unexpected error during Strands recipe agent execution")
        raise RecipeAgentInvocationError(
            f"Strands agent execution failed during recipe synthesis ({type(exc).__name__})."
        ) from exc
    return _extract_result_text(raw_result)


def synthesize_recipe(
    db: ORMSession,
    session_id: str,
    settings: Settings,
    *,
    agent_factory: Callable[[Settings], Any] | None = None,
) -> tuple[RecipeSynthesisOutput, SessionEvidenceBundle]:
    """Synthesize and deterministically validate a recipe for ``session_id``.

    Executes 1 primary model invocation and at most ``MAX_REPAIR_ATTEMPTS`` (1)
    repair invocation on a fresh Agent instance so evidence JSON is never
    duplicated in conversation history. Raises ``RecipeValidationError`` if
    the final draft still fails validation — never returns an unvalidated recipe.
    """
    bundle = load_session_evidence_bundle(db, session_id)
    if not bundle.has_usable_evidence:
        raise NoUsableEvidenceError(
            f"Session '{session_id}' has no usable cooking evidence to synthesize."
        )

    factory = agent_factory if agent_factory is not None else create_recipe_agent
    evidence_json = bundle.to_prompt_json()

    # 1. Primary invocation (fresh Agent instance)
    primary_agent = factory(settings)
    raw_output = _invoke_agent_safely(primary_agent, build_synthesis_user_prompt(evidence_json))
    try:
        validated = validate_recipe_draft_strict(raw_output, bundle)
        return validated, bundle
    except RecipeValidationError as first_error:
        last_error = first_error

    # 2. Controlled repair invocation(s) (MAX_REPAIR_ATTEMPTS = 1) using a FRESH Agent
    #    so the original evidence JSON and invalid response are never duplicated in history.
    for _ in range(MAX_REPAIR_ATTEMPTS):
        repair_agent = factory(settings)
        repair_prompt = build_repair_prompt(last_error.errors, evidence_json)
        raw_repair = _invoke_agent_safely(repair_agent, repair_prompt)
        try:
            validated = validate_recipe_draft_strict(raw_repair, bundle)
            return validated, bundle
        except RecipeValidationError as repair_error:
            last_error = repair_error

    raise last_error
