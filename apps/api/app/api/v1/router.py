from fastapi import APIRouter

from app.api.v1.endpoints import admin_skills, admin_users, agent, auth, health, history_admin, image, image_history, image_queue, image_workspace, listing, listing_analysis, listing_workflows, market_research, minimax_h3, product_analytics, template_management, video

api_router = APIRouter()
api_router.include_router(health.router)
api_router.include_router(auth.router)
api_router.include_router(listing.router)
api_router.include_router(listing_workflows.router)
api_router.include_router(listing_analysis.router)
api_router.include_router(image.router)
api_router.include_router(image_history.router)
api_router.include_router(image_workspace.router)
api_router.include_router(image_queue.router)
api_router.include_router(template_management.router)
api_router.include_router(history_admin.router)
api_router.include_router(admin_users.router)
api_router.include_router(admin_skills.router)
api_router.include_router(video.router)
api_router.include_router(minimax_h3.router)
api_router.include_router(market_research.router)
api_router.include_router(agent.router)
api_router.include_router(product_analytics.router)
