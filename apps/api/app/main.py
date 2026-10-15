from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.v1.router import api_router
from app.core.config import get_settings
from app.db.session import init_db
from app.services.market_research_service import recover_incomplete_jobs
from app.services.market_research_execution import stop_polling
from app.services.flux_image_jobs import recover_incomplete_flux_jobs
from app.middleware.usage_tracking import UsageTrackingMiddleware


@asynccontextmanager
async def lifespan(_: FastAPI):
    init_db()
    recover_incomplete_jobs()
    recover_incomplete_flux_jobs()
    try:
        yield
    finally:
        stop_polling()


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
