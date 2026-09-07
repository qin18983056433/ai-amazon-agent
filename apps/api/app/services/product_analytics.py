from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

from sqlalchemy.orm import Session

from app.models.product_analytics import ModuleUsageDaily


API_MODULE_PREFIXES = (
    ('/api/v1/image-workspace', 'text_to_image'),
    ('/api/v1/image-queue', 'text_to_image'),
    ('/api/v1/image-history', 'text_to_image'),
    ('/api/v1/template-management', 'text_to_image'),
    ('/api/v1/image', 'text_to_image'),
    ('/api/v1/listing', 'listing'),
    ('/api/v1/market-research', 'market_research'),
    ('/api/v1/minimax-h3', 'video_generation'),
    ('/api/v1/video', 'video_generation'),
    ('/api/v1/agent', 'agent'),
)
BUSINESS_TIMEZONE = timezone(timedelta(hours=8))


def business_today() -> date:
    return datetime.now(BUSINESS_TIMEZONE).date()


def module_for_api_path(path: str) -> str | None:
    if path.startswith('/api/v1/analytics'):
        return None
    for prefix, module_key in API_MODULE_PREFIXES:
        if path.startswith(prefix):
            return module_key
    return None


def record_module_usage(
    db: Session,
    *,
    user_id: int,
    module_key: str,
    page_views: int = 0,
    api_requests: int = 0,
    api_successes: int = 0,
    api_failures: int = 0,
) -> ModuleUsageDaily:
    today = business_today()
    row = (
        db.query(ModuleUsageDaily)
        .filter(
            ModuleUsageDaily.user_id == user_id,
            ModuleUsageDaily.usage_date == today,
            ModuleUsageDaily.module_key == module_key,
        )
        .first()
    )
    if row is None:
        row = ModuleUsageDaily(
            user_id=user_id,
            usage_date=today,
            module_key=module_key,
            page_view_count=0,
            api_request_count=0,
            api_success_count=0,
            api_failure_count=0,
        )
    row.page_view_count = int(row.page_view_count or 0) + page_views
    row.api_request_count = int(row.api_request_count or 0) + api_requests
    row.api_success_count = int(row.api_success_count or 0) + api_successes
    row.api_failure_count = int(row.api_failure_count or 0) + api_failures
    row.last_used_at = datetime.now(timezone.utc)
    db.add(row)
    db.flush()
    return row
