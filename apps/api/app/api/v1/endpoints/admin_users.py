from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.api.deps import get_current_admin, get_db
from app.core.security import hash_password
from app.models.user import User
from app.schemas.admin_users import AdminUserItem, AdminUserUpdate

router = APIRouter(prefix='/admin/users', tags=['admin-users'])


@router.get('', response_model=list[AdminUserItem])
def list_users(
    _: Annotated[User, Depends(get_current_admin)],
    db: Session = Depends(get_db),
) -> list[AdminUserItem]:
    items = db.query(User).filter(User.is_active.is_(True)).order_by(User.created_at.desc()).all()
    return [
        AdminUserItem(
            id=item.id,
            username=item.username,
            is_active=item.is_active,
            is_superuser=item.is_superuser,
            created_at=item.created_at.isoformat() if item.created_at else '',
        )
        for item in items
    ]


@router.patch('/{user_id}', response_model=AdminUserItem)
def update_user(
    user_id: int,
    payload: AdminUserUpdate,
    current_user: Annotated[User, Depends(get_current_admin)],
    db: Session = Depends(get_db),
) -> AdminUserItem:
    user = db.query(User).filter(User.id == user_id).first()
    if user is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='User not found')

    username = payload.username.strip()
    if not username:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail='Username is required')

    exists = db.query(User).filter(User.username == username, User.id != user_id).first()
    if exists is not None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail='Username already exists')

    if user.id == current_user.id and not payload.is_superuser:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='不能取消当前管理员自己的管理员权限')

    user.username = username
    user.is_active = payload.is_active
    user.is_superuser = payload.is_superuser
    if payload.password:
        user.password_hash = hash_password(payload.password)
        user.current_session_token = None

    db.add(user)
    db.commit()
    db.refresh(user)

    return AdminUserItem(
        id=user.id,
        username=user.username,
        is_active=user.is_active,
        is_superuser=user.is_superuser,
        created_at=user.created_at.isoformat() if user.created_at else '',
    )


@router.delete('/{user_id}')
def delete_user(
    user_id: int,
    current_user: Annotated[User, Depends(get_current_admin)],
    db: Session = Depends(get_db),
) -> dict:
    user = db.query(User).filter(User.id == user_id).first()
    if user is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='User not found')
    if user.id == current_user.id:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='不能删除当前登录的管理员账号')

    user.is_active = False
    user.is_superuser = False
    user.current_session_token = None
    db.add(user)
    db.commit()
    return {'ok': True}
