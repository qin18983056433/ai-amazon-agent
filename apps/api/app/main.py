from contextlib import asynccontextmanager
import asyncio

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.v1.router import api_router
from app.core.config import get_settings
from app.db.session import init_db
from app.services.market_research_service import recover_incomplete_jobs
from app.services.market_research_execution import stop_polling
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
    # Hermes Gateway 与 CUA 浏览器网关一律由开发人员手动启动（一次），后端不再自动拉起：
    # 1) 便于开发人员在自己的终端里直接看到网关日志；
    # 2) 避免后端启动/重启附带重启网关，打断进行中的 Rufus/Alex 采集会话。
    # 后端只做“断点恢复”：采集断掉后可从现有断点续跑，不重跑已完成题目。
    # 自动恢复未完成的Rufus自动采集任务
    async def _resume_alex_tasks():
        await asyncio.sleep(3)  # 等服务完全启动
        try:
            from app.services.review_intelligence_jobs import recover_alex_auto_jobs
            recovered = recover_alex_auto_jobs()
            if recovered > 0:
                print(f"✅ 已自动恢复 {recovered} 个未完成的Rufus自动采集任务")
        except Exception as e:
            print(f"⚠️ 自动恢复采集任务失败: {e}")
    asyncio.create_task(_resume_alex_tasks())

    async def _review_cos_maintenance():
        settings = get_settings()
        await asyncio.sleep(30)
        while True:
            try:
                from app.services.review_intelligence_jobs import (
                    cleanup_expired_review_artifacts,
                    retry_pending_cos_deletes,
                )
                cleared = await asyncio.to_thread(retry_pending_cos_deletes)
                expired = await asyncio.to_thread(cleanup_expired_review_artifacts)
                if cleared or expired.get("expired"):
                    print(f"COS maintenance: retried={cleared} expired={expired.get('expired')}")
            except Exception as exc:  # noqa: BLE001
                print(f"COS maintenance failed: {exc}")
            await asyncio.sleep(max(3600, int(settings.review_cos_cleanup_interval_seconds)))
    maintenance_task = asyncio.create_task(_review_cos_maintenance())
    from app.services.model_versions import scheduler_loop
    model_version_task = asyncio.create_task(scheduler_loop())
    try:
        yield
    finally:
        maintenance_task.cancel()
        model_version_task.cancel()
        await asyncio.gather(maintenance_task, model_version_task, return_exceptions=True)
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
