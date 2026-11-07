from fastapi import APIRouter, Depends

from app.api.deps import require_module_access
from app.api.v1.endpoints import admin_compute
from app.api.v1.endpoints import admin_model_versions
from app.api.v1.endpoints import admin_skills, admin_user_groups, admin_users, agent, auth, health, history_admin, image, image_history, image_queue, image_workspace, listing, listing_analysis, listing_workflows, market_research, minimax_h3, product_analytics, reports, review_intelligence, review_rag, template_management, video

api_router = APIRouter()
api_router.include_router(health.router)
api_router.include_router(auth.router)
api_router.include_router(listing.router, dependencies=[Depends(require_module_access('listing_draft'))])
api_router.include_router(listing_workflows.router, dependencies=[Depends(require_module_access('listing_draft'))])
api_router.include_router(listing_analysis.router, dependencies=[Depends(require_module_access('listing_draft'))])
api_router.include_router(image.router, dependencies=[Depends(require_module_access('visual'))])
api_router.include_router(image_history.router, dependencies=[Depends(require_module_access('visual'))])
api_router.include_router(image_workspace.router, dependencies=[Depends(require_module_access('visual'))])
api_router.include_router(image_queue.router, dependencies=[Depends(require_module_access('visual'))])
api_router.include_router(template_management.router, dependencies=[Depends(require_module_access('visual'))])
api_router.include_router(history_admin.router)
api_router.include_router(admin_users.router)
api_router.include_router(admin_compute.router)
api_router.include_router(admin_model_versions.router)
api_router.include_router(admin_user_groups.router)
api_router.include_router(admin_skills.router)
api_router.include_router(video.router, dependencies=[Depends(require_module_access('visual'))])
api_router.include_router(minimax_h3.router, dependencies=[Depends(require_module_access('visual'))])
api_router.include_router(market_research.router, dependencies=[Depends(require_module_access('market_competitor'))])
api_router.include_router(reports.router)
api_router.include_router(agent.router)
api_router.include_router(review_intelligence.router)
api_router.include_router(review_rag.router)
api_router.include_router(product_analytics.router)
