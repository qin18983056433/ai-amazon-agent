from __future__ import annotations

from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.api.deps import get_current_admin, get_current_user, get_db
from app.models.product_analytics import ModuleUsageDaily, UserFeedback
from app.models.user import User
from app.schemas.product_analytics import FeedbackCreate, FeedbackItem, FeedbackStatusUpdate, ModuleUsageItem, PageViewCreate, UsageSummaryResponse
from app.services.product_analytics import business_today, record_module_usage

router = APIRouter(prefix='/analytics', tags=['product-analytics'])


def _feedback_item(row: UserFeedback, username: str) -> FeedbackItem:
    return FeedbackItem(
        id=row.id,
        username=username,
        category=row.category,
        module_key=row.module_key,
        page_path=row.page_path,
        message=row.message,
        user_agent=row.user_agent,
        viewport=row.viewport,
        status=row.status,
        created_at=row.created_at.isoformat() if row.created_at else '',
        updated_at=row.updated_at.isoformat() if row.updated_at else '',
    )


@router.post('/usage/page-view', status_code=status.HTTP_204_NO_CONTENT, response_class=Response)
def record_page_view(
    body: PageViewCreate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Response:
    record_module_usage(db, user_id=current_user.id, module_key=body.module_key, page_views=1)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post('/feedback', response_model=FeedbackItem, status_code=status.HTTP_201_CREATED)
def create_feedback(
    body: FeedbackCreate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> FeedbackItem:
    row = UserFeedback(
        user_id=current_user.id,
        category=body.category,
        module_key=body.module_key,
        page_path=body.page_path,
        message=body.message.strip(),
        user_agent=body.user_agent,
        viewport=body.viewport,
        status='new',
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return _feedback_item(row, current_user.username)


@router.get('/admin/usage', response_model=UsageSummaryResponse)
def admin_usage(
    _: User = Depends(get_current_admin),
    db: Session = Depends(get_db),
    days: int = Query(default=30, ge=1, le=366),
) -> UsageSummaryResponse:
    start_date = business_today() - timedelta(days=days - 1)
    rows = (
        db.query(
            ModuleUsageDaily.user_id,
            User.username,
            ModuleUsageDaily.module_key,
            func.sum(ModuleUsageDaily.page_view_count),
            func.sum(ModuleUsageDaily.api_request_count),
            func.sum(ModuleUsageDaily.api_success_count),
            func.sum(ModuleUsageDaily.api_failure_count),
            func.max(ModuleUsageDaily.last_used_at),
        )
        .join(User, User.id == ModuleUsageDaily.user_id)
        .filter(ModuleUsageDaily.usage_date >= start_date)
        .group_by(ModuleUsageDaily.user_id, User.username, ModuleUsageDaily.module_key)
        .order_by(func.sum(ModuleUsageDaily.api_request_count).desc(), func.sum(ModuleUsageDaily.page_view_count).desc())
        .all()
    )
    items = [
        ModuleUsageItem(
            user_id=user_id,
            username=username,
            module_key=module_key,
            page_view_count=int(page_views or 0),
            api_request_count=int(api_requests or 0),
            api_success_count=int(api_successes or 0),
            api_failure_count=int(api_failures or 0),
            last_used_at=last_used_at.isoformat() if last_used_at else '',
        )
        for user_id, username, module_key, page_views, api_requests, api_successes, api_failures, last_used_at in rows
    ]
    return UsageSummaryResponse(
        days=days,
        total_page_views=sum(item.page_view_count for item in items),
        total_api_requests=sum(item.api_request_count for item in items),
        active_users=len({item.user_id for item in items}),
        items=items,
    )


@router.get('/admin/feedback', response_model=list[FeedbackItem])
def admin_feedback(
    _: User = Depends(get_current_admin),
    db: Session = Depends(get_db),
    feedback_status: str | None = Query(default=None, alias='status', pattern='^(new|reviewing|resolved|closed)$'),
    limit: int = Query(default=100, ge=1, le=500),
) -> list[FeedbackItem]:
    query = db.query(UserFeedback, User.username).join(User, User.id == UserFeedback.user_id)
    if feedback_status:
        query = query.filter(UserFeedback.status == feedback_status)
    rows = query.order_by(UserFeedback.created_at.desc()).limit(limit).all()
    return [_feedback_item(row, username) for row, username in rows]


@router.patch('/admin/feedback/{feedback_id}', response_model=FeedbackItem)
def update_feedback_status(
    feedback_id: int,
    body: FeedbackStatusUpdate,
    _: User = Depends(get_current_admin),
    db: Session = Depends(get_db),
) -> FeedbackItem:
    result = db.query(UserFeedback, User.username).join(User, User.id == UserFeedback.user_id).filter(UserFeedback.id == feedback_id).first()
    if result is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='Feedback not found')
    row, username = result
    row.status = body.status
    db.add(row)
    db.commit()
    db.refresh(row)
    return _feedback_item(row, username)
