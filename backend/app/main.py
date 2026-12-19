from contextlib import asynccontextmanager
import logging

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.routes.health import router as health_router
from app.api.routes.media import router as media_router
from app.api.routes.notes import router as notes_router
from app.api.routes.recipe_synthesis import router as recipe_synthesis_router
from app.api.routes.sessions import router as sessions_router
from app.api.routes.transcriptions import router as transcriptions_router
from app.api.routes.video_analysis import router as video_analysis_router
from app.core.config import get_settings
from app.core.database import SessionLocal, init_db
from app.pipeline.recipe_coordinator import recover_stale_synthesis_jobs
from app.pipeline.video_coordinator import recover_stale_active_jobs

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(_: FastAPI):
    settings = get_settings()
    settings.ensure_local_dirs()
    init_db()
    try:
        recover_stale_active_jobs(SessionLocal)
    except Exception:
        logger.exception("Failed to recover stale video analysis jobs on startup")
    try:
        recover_stale_synthesis_jobs(SessionLocal)
    except Exception:
        logger.exception("Failed to recover stale recipe synthesis jobs on startup")
    yield


def create_app() -> FastAPI:
    settings = get_settings()

    app = FastAPI(
        title=settings.app_name,
        version="0.1.0",
        description=(
            "Backend API for Andaaz Se — traditional recipe preservation using "
            "Amazon S3, Amazon Transcribe, Amazon Bedrock, and Strands Agents."
        ),
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    app.include_router(health_router, prefix="/api")
    app.include_router(sessions_router, prefix="/api")
    app.include_router(media_router, prefix="/api")
    app.include_router(transcriptions_router, prefix="/api")
    app.include_router(notes_router, prefix="/api")
    app.include_router(video_analysis_router, prefix="/api")
    app.include_router(recipe_synthesis_router, prefix="/api")

    return app


app = create_app()
