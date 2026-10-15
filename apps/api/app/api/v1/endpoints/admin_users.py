from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.api.deps import get_current_admin, get_db
from app.core.modules import serialize_module_permissions
from app.core.security import hash_password
from app.models.user import User
from app.schemas.admin_users import AdminUserCreate, AdminUserItem, AdminUserUpdate
from app.services.email_auth import normalize_email
from app.services.permissions import get_effective_module_permissions

router = APIRouter(prefix='/admin/users', tags=['admin-users'])


def _item(user: User, db: Session) -> AdminUserItem:
    module_permissions, permission_mode = get_effective_module_permissions(db, user)
    return AdminUserItem(
        id=user.id,
        username=user.username,
        email=user.email,
        is_active=user.is_active,
        is_superuser=user.is_superuser,
        module_permissions=module_permissions,
        permission_mode=permission_mode,
        gpt_image_2_monthly_limit=user.gpt_image_2_monthly_limit,
        report_person_name=user.report_person_name,
        created_at=user.created_at.isoformat() if user.created_at else '',
    )


def _normalize_optional_email(value: str | None) -> str | None:
    if value is None or not value.strip():
        return None
    try:
        return normalize_email(value)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc


@router.get('', response_model=list[AdminUserItem])
def list_users(
    _: Annotated[User, Depends(get_current_admin)],
    db: Session = Depends(get_db),
) -> list[AdminUserItem]:
    items = db.query(User).order_by(User.created_at.desc()).all()
    return [_item(item, db) for item in items]


@router.post('', response_model=AdminUserItem, status_code=status.HTTP_201_CREATED)
def create_user(
    payload: AdminUserCreate,
    _: Annotated[User, Depends(get_current_admin)],
    db: Session = Depends(get_db),
) -> AdminUserItem:
    username = payload.username.strip()
    email = _normalize_optional_email(payload.email)
    if db.query(User).filter(User.username == username).first() is not None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail='用户名已存在')
    if email and db.query(User).filter(User.email == email).first() is not None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail='邮箱已绑定其他账号')
    user = User(
        username=username,
        email=email,
        password_hash=hash_password(payload.password),
        is_active=payload.is_active,
        is_superuser=payload.is_superuser,
        module_permissions_json=serialize_module_permissions(payload.module_permissions),
        gpt_image_2_monthly_limit=payload.gpt_image_2_monthly_limit,
        report_person_name=(payload.report_person_name or '').strip() or None,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return _item(user, db)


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

    email = user.email
    if 'email' in payload.model_fields_set:
        email = _normalize_optional_email(payload.email)
        if email and db.query(User).filter(User.email == email, User.id != user_id).first() is not None:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail='邮箱已绑定其他账号')

    if user.id == current_user.id and not payload.is_superuser:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='不能取消当前管理员自己的管理员权限')

    user.username = username
    if 'email' in payload.model_fields_set:
        user.email = email
    user.is_active = payload.is_active
    user.is_superuser = payload.is_superuser
    if payload.module_permissions is not None:
        user.module_permissions_json = serialize_module_permissions(payload.module_permissions)
    if 'gpt_image_2_monthly_limit' in payload.model_fields_set:
        user.gpt_image_2_monthly_limit = payload.gpt_image_2_monthly_limit
    if 'report_person_name' in payload.model_fields_set:
        user.report_person_name = (payload.report_person_name or '').strip() or None
    if payload.password:
        user.password_hash = hash_password(payload.password)
        user.current_session_token = None

    db.add(user)
    db.commit()
    db.refresh(user)

    return _item(user, db)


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
