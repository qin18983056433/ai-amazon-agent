from __future__ import annotations

from collections import defaultdict
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from app.api.deps import get_current_admin, get_current_user, get_db
from app.models.image_history import ImageHistory
from app.models.user import User
from app.schemas.image_history import AdminHistoryGroup, ImageHistoryCreate, ImageHistoryResponse

router = APIRouter(prefix='/image-history', tags=['image-history'])


def _to_response(item: ImageHistory, username: str) -> ImageHistoryResponse:
    return ImageHistoryResponse(
        id=item.id,
        title=item.title,
        prompt=item.prompt,
        style_hint=item.style_hint,
        reply=item.reply,
        reference_image_url=item.reference_image_url,
        summary=item.summary,
        created_by=item.created_by,
        created_by_username=username,
        created_at=item.created_at.isoformat() if item.created_at else '',
    )


@router.post('', response_model=ImageHistoryResponse)
def create_history(
    current_user: Annotated[User, Depends(get_current_user)],
    payload: ImageHistoryCreate,
    db: Session = Depends(get_db),
) -> ImageHistoryResponse:
    item = ImageHistory(
        title=payload.title,
        prompt=payload.prompt,
        style_hint=payload.style_hint,
        reply=payload.reply,
        reference_image_url=payload.reference_image_url,
        summary=payload.summary,
        created_by=current_user.id,
    )
    db.add(item)
    db.commit()
    db.refresh(item)
    return _to_response(item, current_user.username)


@router.get('', response_model=list[ImageHistoryResponse])
def list_history(
    current_user: Annotated[User, Depends(get_current_user)],
    db: Session = Depends(get_db),
    username: str | None = Query(default=None),
) -> list[ImageHistoryResponse]:
    query = db.query(ImageHistory)
    if current_user.is_superuser:
        if username:
            user = db.query(User).filter(User.username == username).first()
            if user is None:
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='User not found')
            query = query.filter(ImageHistory.created_by == user.id)
        items = query.order_by(ImageHistory.created_at.desc()).all()
        users = {u.id: u.username for u in db.query(User).all()}
        return [_to_response(item, users.get(item.created_by, 'unknown')) for item in items]

    items = query.filter(ImageHistory.created_by == current_user.id).order_by(ImageHistory.created_at.desc()).all()
    return [_to_response(item, current_user.username) for item in items]


@router.get('/admin/groups', response_model=list[AdminHistoryGroup])
def admin_history_groups(
    _: Annotated[User, Depends(get_current_admin)],
    db: Session = Depends(get_db),
) -> list[AdminHistoryGroup]:
    items = db.query(ImageHistory, User.username).join(User, User.id == ImageHistory.created_by).order_by(User.username.asc(), ImageHistory.created_at.desc()).all()
    grouped: dict[str, list[ImageHistoryResponse]] = defaultdict(list)
    for item, username in items:
        grouped[username].append(_to_response(item, username))
    return [AdminHistoryGroup(username=username, items=records) for username, records in grouped.items()]
