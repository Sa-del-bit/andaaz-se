"""Strands Agents orchestration package (Phase 5B).

Modules:
- recipe_agent.py  (Single Strands Coordinator Agent powered by Amazon Bedrock)
- tools.py         (Deterministic evidence loader, @tool wrappers, zero-trust validator)
- prompts.py       (Grounded system instructions preventing invented quantities)
"""

from app.agents.recipe_agent import (
    NoUsableEvidenceError,
    RecipeAgentConfigurationError,
    RecipeAgentError,
    RecipeAgentInvocationError,
    build_bedrock_model,
    create_recipe_agent,
    synthesize_recipe,
)
from app.agents.tools import (
    RecipeValidationError,
    SessionEvidenceBundle,
    SourceRecord,
    load_session_evidence,
    load_session_evidence_bundle,
    validate_recipe_draft,
    validate_recipe_draft_strict,
)

__all__ = [
    "NoUsableEvidenceError",
    "RecipeAgentConfigurationError",
    "RecipeAgentError",
    "RecipeAgentInvocationError",
    "RecipeValidationError",
    "SessionEvidenceBundle",
    "SourceRecord",
    "build_bedrock_model",
    "create_recipe_agent",
    "load_session_evidence",
    "load_session_evidence_bundle",
    "synthesize_recipe",
    "validate_recipe_draft",
    "validate_recipe_draft_strict",
]
