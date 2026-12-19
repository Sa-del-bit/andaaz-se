"""FastAPI routes for Phase 5C recipe synthesis, versioning, clarifications, and finalization."""

from __future__ import annotations

import logging
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, status
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session as ORMSession

from app.agents.recipe_agent import RecipeAgentConfigurationError, build_bedrock_model
from app.agents.tools import load_session_evidence_bundle
from app.core.config import Settings, get_settings
from app.core.database import SessionLocal, get_db, utc_now
from app.models import ClarificationItem, Recipe, RecipeSynthesisJob
from app.pipeline.recipe_coordinator import run_synthesis_job
from app.repositories import recipe_repository as recipe_repo
from app.repositories import session_repository as session_repo
from app.repositories.recipe_repository import InvalidClarificationTransitionError
from app.repositories.session_repository import RepositoryError
from app.schemas.session import ClarificationItemResponse
from app.schemas.synthesis import (
    ClarificationRespondRequest,
    RecipeDetailResponse,
    RecipeFinalizeResponse,
    RecipeSynthesisJobResponse,
    RecipeVersionSummaryResponse,
    StartRecipeSynthesisRequest,
)

logger = logging.getLogger(__name__)

router = APIRouter(tags=["recipe-synthesis"])


def get_synthesis_session_factory():
    """Injectable session factory for background workers (overridden cleanly in tests)."""
    return SessionLocal


def get_synthesis_agent_factory():
    """Injectable agent factory for background workers (None uses real create_recipe_agent)."""
    return None


def _is_strands_available() -> bool:
    try:
        from strands import Agent, tool  # noqa: F401

        return True
    except ImportError:
        return False


def _ensure_session_exists(db: ORMSession, session_id: UUID):
    try:
        session = session_repo.get_session(db, str(session_id))
    except RepositoryError as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to retrieve session.",
        ) from exc
    if session is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Session '{session_id}' not found",
        )
    return session


def _preflight_synthesis_readiness(settings: Settings) -> None:
    """Verify Strands SDK, BEDROCK_MODEL_ID, and AWS credentials without live AWS calls."""
    if not _is_strands_available():
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Strands Agents SDK is not installed in this backend environment.",
        )
    try:
        build_bedrock_model(settings)
    except RecipeAgentConfigurationError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
        ) from exc


def _count_retained_approximations(recipe: Recipe, clarifications: list[ClarificationItem]) -> int:
    approx_ingredients = sum(
        1
        for ing in (recipe.ingredients or [])
        if isinstance(ing, dict)
        and ing.get("precision") in {"approximate", "estimated", "unknown"}
    )
    kept_approx_clars = sum(1 for c in clarifications if c.status == "kept_approx")
    return max(approx_ingredients, kept_approx_clars)


@router.post(
    "/sessions/{session_id}/recipes/synthesize",
    response_model=RecipeSynthesisJobResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
def start_recipe_synthesis(
    session_id: UUID,
    background_tasks: BackgroundTasks,
    payload: StartRecipeSynthesisRequest | None = None,
    db: ORMSession = Depends(get_db),
    settings: Settings = Depends(get_settings),
    session_factory=Depends(get_synthesis_session_factory),
    agent_factory=Depends(get_synthesis_agent_factory),
) -> RecipeSynthesisJob:
    """Queue a background Strands recipe synthesis job for a cooking session."""
    _ensure_session_exists(db, session_id)
    sid = str(session_id)
    req = payload or StartRecipeSynthesisRequest()

    # Serialize job creation per session on row-locking dialects (PostgreSQL FOR UPDATE)
    session_row = recipe_repo.lock_session_for_versioning(db, sid)
    if session_row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Session '{session_id}' not found",
        )

    # 1. Active-job guard (even when force_resynthesize=true)
    active = recipe_repo.get_active_synthesis_job_for_session(db, sid)
    if active is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                f"Recipe synthesis job '{active.id}' is already active "
                f"(status: '{active.status}'). Wait for completion before starting another."
            ),
        )

    # 2. Prevent accidental redundant synthesis unless force_resynthesize=true
    if not req.force_resynthesize:
        latest = recipe_repo.get_latest_recipe_for_session(db, sid)
        if latest is not None and latest.status == "finalized":
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    f"Recipe '{latest.id}' (v{latest.version}) is already finalized. "
                    "Pass force_resynthesize=true to generate a new draft version."
                ),
            )

    # 3. Usable evidence check (no live AWS calls)
    try:
        bundle = load_session_evidence_bundle(db, sid)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Session '{session_id}' not found",
        ) from exc

    if not bundle.has_usable_evidence:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                "Session has no usable cooking evidence yet. Add transcripts, "
                "typed notes, audio notes, visual observations, or confirmed clarifications."
            ),
        )

    # 4. Strands & Bedrock preflight (zero live AWS calls)
    _preflight_synthesis_readiness(settings)

    try:
        job = recipe_repo.create_synthesis_job(
            db,
            session_id=sid,
            model_id=(settings.bedrock_model_id or "").strip() or None,
            input_snapshot_summary=bundle.summary.model_dump(),
        )
    except RepositoryError as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to create recipe synthesis job.",
        ) from exc

    background_tasks.add_task(
        run_synthesis_job,
        job.id,
        settings=settings,
        session_factory=session_factory,
        agent_factory=agent_factory,
    )
    return job


@router.get(
    "/sessions/{session_id}/synthesis-jobs",
    response_model=list[RecipeSynthesisJobResponse],
)
def list_synthesis_jobs(
    session_id: UUID,
    db: ORMSession = Depends(get_db),
) -> list[RecipeSynthesisJob]:
    """List recipe synthesis jobs for a session, newest first."""
    _ensure_session_exists(db, session_id)
    try:
        return recipe_repo.list_synthesis_jobs_by_session(db, str(session_id))
    except RepositoryError as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to list recipe synthesis jobs.",
        ) from exc


@router.get(
    "/synthesis-jobs/{job_id}",
    response_model=RecipeSynthesisJobResponse,
)
def get_synthesis_job(
    job_id: UUID,
    session_id: UUID | None = Query(default=None),
    db: ORMSession = Depends(get_db),
) -> RecipeSynthesisJob:
    """Retrieve a single recipe synthesis job, enforcing session match when provided."""
    try:
        job = (
            recipe_repo.get_session_synthesis_job(db, str(session_id), str(job_id))
            if session_id is not None
            else recipe_repo.get_synthesis_job(db, str(job_id))
        )
    except RepositoryError as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to retrieve recipe synthesis job.",
        ) from exc
    if job is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Recipe synthesis job '{job_id}' not found",
        )
    return job


@router.get(
    "/sessions/{session_id}/recipes",
    response_model=list[RecipeVersionSummaryResponse],
)
def list_recipes(
    session_id: UUID,
    db: ORMSession = Depends(get_db),
) -> list[Recipe]:
    """List all recipe versions for a session in deterministic newest-version-first order."""
    _ensure_session_exists(db, session_id)
    try:
        return recipe_repo.list_recipes_by_session(db, str(session_id))
    except RepositoryError as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to list recipes.",
        ) from exc


@router.get(
    "/sessions/{session_id}/recipes/latest",
    response_model=RecipeDetailResponse,
)
def get_latest_recipe(
    session_id: UUID,
    db: ORMSession = Depends(get_db),
) -> Recipe:
    """Return the latest recipe version for a session."""
    _ensure_session_exists(db, session_id)
    try:
        recipe = recipe_repo.get_latest_recipe_for_session(db, str(session_id))
    except RepositoryError as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to retrieve latest recipe.",
        ) from exc
    if recipe is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"No recipe found for session '{session_id}'",
        )
    return recipe


@router.get(
    "/sessions/{session_id}/recipes/{recipe_id}",
    response_model=RecipeDetailResponse,
)
def get_recipe_detail(
    session_id: UUID,
    recipe_id: UUID,
    db: ORMSession = Depends(get_db),
) -> Recipe:
    """Return full details for a recipe belonging to the requested session."""
    _ensure_session_exists(db, session_id)
    try:
        recipe = recipe_repo.get_session_recipe(db, str(session_id), str(recipe_id))
    except RepositoryError as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to retrieve recipe.",
        ) from exc
    if recipe is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Recipe '{recipe_id}' not found in session '{session_id}'",
        )
    return recipe


@router.patch(
    "/sessions/{session_id}/clarifications/{clarification_id}",
    response_model=ClarificationItemResponse,
)
def respond_to_clarification(
    session_id: UUID,
    clarification_id: UUID,
    payload: ClarificationRespondRequest,
    db: ORMSession = Depends(get_db),
) -> ClarificationItem:
    """Record a user response to a clarification item while preserving full history."""
    _ensure_session_exists(db, session_id)
    try:
        item = recipe_repo.get_session_clarification(db, str(session_id), str(clarification_id))
    except RepositoryError as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to retrieve clarification item.",
        ) from exc
    if item is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Clarification '{clarification_id}' not found in session '{session_id}'",
        )

    try:
        return recipe_repo.update_clarification_response(
            db,
            item,
            new_status=payload.status,
            user_response=payload.user_response,
        )
    except InvalidClarificationTransitionError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc
    except RepositoryError as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to update clarification response.",
        ) from exc


@router.post(
    "/sessions/{session_id}/recipes/{recipe_id}/finalize",
    response_model=RecipeFinalizeResponse,
)
def finalize_recipe(
    session_id: UUID,
    recipe_id: UUID,
    db: ORMSession = Depends(get_db),
) -> RecipeFinalizeResponse:
    """Finalize a recipe once no synthesis job is active and no clarifications are pending.

    Accepted approximations (``kept_approx``) and documented uncertainties are
    intentionally preserved rather than silently converted into exact claims.
    """
    sid = str(session_id)
    session_row = recipe_repo.lock_session_for_versioning(db, sid)
    if session_row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Session '{session_id}' not found",
        )

    recipe = recipe_repo.get_session_recipe(db, sid, str(recipe_id))
    if recipe is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Recipe '{recipe_id}' not found in session '{session_id}'",
        )

    active_job = recipe_repo.get_active_synthesis_job_for_session(db, sid)
    if active_job is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "message": "Cannot finalize recipe while recipe synthesis is active.",
                "active_job_id": active_job.id,
                "active_job_status": active_job.status,
            },
        )

    all_clarifications = recipe_repo.list_clarifications_ordered(db, sid)
    pending = [c for c in all_clarifications if c.status == "pending"]
    if pending:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "message": (
                    f"Cannot finalize recipe while {len(pending)} clarification(s) are pending."
                ),
                "pending_count": len(pending),
                "pending_clarification_ids": [c.id for c in pending],
            },
        )

    retained_approx = _count_retained_approximations(recipe, all_clarifications)

    # Idempotent if already finalized
    if recipe.status == "finalized":
        return RecipeFinalizeResponse(
            recipe=RecipeDetailResponse.model_validate(recipe),
            session_status=session_row.status,
            retained_approximation_count=retained_approx,
        )

    try:
        now = utc_now()
        recipe.status = "finalized"
        recipe.updated_at = now
        session_row.status = "completed"
        session_row.updated_at = now
        db.add(recipe)
        db.add(session_row)
        db.commit()
        db.refresh(recipe)
        db.refresh(session_row)
    except SQLAlchemyError as exc:
        db.rollback()
        logger.exception("Failed to finalize recipe %s for session %s", recipe_id, sid)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to finalize recipe.",
        ) from exc

    return RecipeFinalizeResponse(
        recipe=RecipeDetailResponse.model_validate(recipe),
        session_status=session_row.status,
        retained_approximation_count=retained_approx,
    )
