from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.v1.router import api_router
from app.core.config import get_settings
from app.db.session import engine, init_db
from app.services.market_research_service import recover_incomplete_jobs
from app.services.flux_image_jobs import recover_incomplete_flux_jobs
from app.services.review_rag.schema import ensure_review_rag_schema
from app.db.rag_session import engine as rag_engine
from app.middleware.usage_tracking import UsageTrackingMiddleware


@asynccontextmanager
async def lifespan(_: FastAPI):
    init_db()
    ensure_review_rag_schema(rag_engine)
    recover_incomplete_jobs()
    recover_incomplete_flux_jobs()
    yield


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(title="Ai-Amazon-Agent API", lifespan=lifespan)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.add_middleware(UsageTrackingMiddleware)
    app.include_router(api_router, prefix="/api/v1")
    return app


app = create_app()
