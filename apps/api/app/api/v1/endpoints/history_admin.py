from __future__ import annotations

import json
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.api.deps import get_current_admin, get_db
from app.models.image_workspace import ImageJob
from app.models.user import User
from app.models.video_generation import VideoGenerationJob
from app.schemas.history_admin import AdminHistoryCardDetail, AdminHistoryCardItem, AdminHistoryGroup, AdminUserHistoryBundle

router = APIRouter(prefix='/history/admin', tags=['history-admin'])


def _video_item(item: VideoGenerationJob, username: str) -> AdminVideoHistoryItem:
    return AdminVideoHistoryItem(
        id=item.id,
        workflow_type=item.workflow_type,
        prompt=item.prompt,
        status=item.status,
        input_params=item.input_params,
        raw_response=item.raw_response,
        output_path=item.output_path,
        result_url=item.result_url,
        created_at=item.created_at.isoformat() if item.created_at else '',
        finished_at=item.finished_at.isoformat() if item.finished_at else None,
        created_by=item.created_by or 0,
        created_by_username=username,
    )


def _flux_card(item: ImageJob, username: str) -> AdminHistoryCardItem:
    params = {
        'size': item.size,
        'n': item.n,
        'quality': item.quality,
    }
    return AdminHistoryCardItem(
        id=f'flux:{item.id}',
        source_type='flux',
        model=str(item.model_used or item.model_requested or 'gpt-image-2'),
        prompt=item.prompt,
        params=params,
        preview_images=json.loads(item.output_images_json or '[]'),
        created_by=item.created_by,
        created_by_username=username,
        created_at=item.created_at.isoformat() if item.created_at else '',
    )


def _video_card(item: VideoGenerationJob, username: str) -> AdminHistoryCardItem:
    return AdminHistoryCardItem(
        id=f'video:{item.id}',
        source_type='video',
        model=item.workflow_type,
        prompt=item.prompt,
        params=item.input_params or {},
        preview_images=[item.result_url] if item.result_url else [],
        created_by=item.created_by or 0,
        created_by_username=username,
        created_at=item.created_at.isoformat() if item.created_at else '',
    )


def _card_sort_key(item: AdminHistoryCardItem) -> str:
    return item.created_at


def _split_card_id(card_id: str) -> tuple[str, int]:
    try:
        prefix, raw_id = card_id.split(':', 1)
        return prefix, int(raw_id)
    except Exception as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='Invalid card id') from exc


@router.get('/groups', response_model=list[AdminHistoryGroup])
def admin_groups(
    _: Annotated[User, Depends(get_current_admin)],
    db: Session = Depends(get_db),
) -> list[AdminHistoryGroup]:
    flux_rows = db.query(ImageJob.created_by, func.count(ImageJob.id), func.max(ImageJob.created_at)).group_by(ImageJob.created_by).all()
    video_rows = db.query(VideoGenerationJob.created_by, func.count(VideoGenerationJob.id), func.max(VideoGenerationJob.created_at)).group_by(VideoGenerationJob.created_by).all()

    flux_map = {created_by: {'count': int(count), 'latest': latest} for created_by, count, latest in flux_rows if created_by is not None}
    video_map = {created_by: {'count': int(count), 'latest': latest} for created_by, count, latest in video_rows if created_by is not None}

    user_ids = set(flux_map) | set(video_map)
    if not user_ids:
        return []

    users = db.query(User.id, User.username).filter(User.id.in_(user_ids)).order_by(User.username.asc()).all()
    items: list[AdminHistoryGroup] = []
    for user_id, username in users:
        image_count = 0
        flux_count = flux_map.get(user_id, {}).get('count', 0)
        video_count = video_map.get(user_id, {}).get('count', 0)
        latest_candidates = [
            flux_map.get(user_id, {}).get('latest'),
            video_map.get(user_id, {}).get('latest'),
        ]
        latest = max([value for value in latest_candidates if value is not None], default=None)
        items.append(
            AdminHistoryGroup(
                username=username,
                image_count=image_count,
                flux_count=flux_count,
                video_count=video_count,
                total_count=image_count + flux_count + video_count,
                latest_at=latest.isoformat() if latest else '',
            )
        )
    items.sort(key=lambda item: item.latest_at or '', reverse=True)
    return items


@router.get('/users/{username}', response_model=AdminUserHistoryBundle)
def user_history_cards(
    _: Annotated[User, Depends(get_current_admin)],
    username: str,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=12, ge=1, le=60),
    db: Session = Depends(get_db),
) -> AdminUserHistoryBundle:
    user = db.query(User).filter(User.username == username).first()
    if user is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='User not found')

    cards: list[AdminHistoryCardItem] = []
    cards.extend(_flux_card(item, user.username) for item in db.query(ImageJob).filter(ImageJob.created_by == user.id).all())
    cards.extend(_video_card(item, user.username) for item in db.query(VideoGenerationJob).filter(VideoGenerationJob.created_by == user.id).all())
    cards.sort(key=_card_sort_key, reverse=True)

    total = len(cards)
    total_pages = max(1, (total + page_size - 1) // page_size)
    start = (page - 1) * page_size
    items = cards[start:start + page_size]

    return AdminUserHistoryBundle(
        username=user.username,
        page=page,
        page_size=page_size,
        total=total,
        total_pages=total_pages,
        items=items,
    )


@router.get('/records/{card_id}', response_model=AdminHistoryCardDetail)
def history_card_detail(
    card_id: str,
    _: Annotated[User, Depends(get_current_admin)],
    db: Session = Depends(get_db),
) -> AdminHistoryCardDetail:
    source_type, record_id = _split_card_id(card_id)
    if source_type == 'flux':
        item = db.query(ImageJob, User.username).join(User, User.id == ImageJob.created_by).filter(ImageJob.id == record_id).first()
        if item is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='Record not found')
        job, username = item
        images = json.loads(job.output_images_json or '[]')
        return AdminHistoryCardDetail(
            id=f'flux:{job.id}',
            source_type='flux',
            model=str(job.model_used or job.model_requested or 'gpt-image-2'),
            prompt=job.prompt,
            params={'size': job.size, 'n': job.n, 'quality': job.quality},
            preview_images=images,
            created_by=job.created_by,
            created_by_username=username,
            created_at=job.created_at.isoformat() if job.created_at else '',
            detail_text=job.prompt,
            raw_data={
                'input_images': json.loads(job.input_images_json or '[]'),
                'output_images': images,
                'model_requested': job.model_requested,
                'model_used': job.model_used,
                'status': job.status,
                'error_message': job.error_message,
            },
        )
    if source_type == 'video':
        item = db.query(VideoGenerationJob, User.username).outerjoin(User, User.id == VideoGenerationJob.created_by).filter(VideoGenerationJob.id == record_id).first()
        if item is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='Record not found')
        video, username = item
        return AdminHistoryCardDetail(
            id=f'video:{video.id}',
            source_type='video',
            model=video.workflow_type,
            prompt=video.prompt,
            params=video.input_params or {},
            preview_images=[video.result_url] if video.result_url else [],
            created_by=video.created_by or 0,
            created_by_username=username or f'user-{video.created_by or 0}',
            created_at=video.created_at.isoformat() if video.created_at else '',
            detail_text=video.prompt,
            raw_data={
                'status': video.status,
                'result_url': video.result_url,
                'output_path': video.output_path,
                'raw_response': video.raw_response,
            },
        )
    raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='Unsupported record type')


