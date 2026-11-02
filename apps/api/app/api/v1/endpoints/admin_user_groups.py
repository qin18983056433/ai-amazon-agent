from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.deps import get_current_admin, get_db
from app.models.user import User
from app.models.user_group import UserGroup, UserGroupMember, UserGroupPermission
from app.schemas.admin_user_groups import (
    AdminUserGroupCreate,
    AdminUserGroupItem,
    AdminUserGroupMembersUpdate,
    AdminUserGroupPermissionsUpdate,
    AdminUserGroupUpdate,
    FeaturePermissionItem,
)
from app.services.permissions import FEATURE_PERMISSION_CODES, FEATURE_PERMISSIONS

router = APIRouter(prefix="/admin/user-groups", tags=["admin-user-groups"])


def _group_or_404(db: Session, group_id: int) -> UserGroup:
    group = db.query(UserGroup).filter(UserGroup.id == group_id).first()
    if group is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="用户组不存在")
    return group


def _serialize_group(db: Session, group: UserGroup) -> AdminUserGroupItem:
    member_ids = sorted(
        row[0] for row in db.query(UserGroupMember.user_id).filter(UserGroupMember.group_id == group.id).all()
    )
    permission_codes = sorted(
        row[0]
        for row in db.query(UserGroupPermission.permission_code)
        .filter(UserGroupPermission.group_id == group.id)
        .all()
    )
    return AdminUserGroupItem(
        id=group.id,
        name=group.name,
        member_ids=member_ids,
        permission_codes=permission_codes,
        created_at=group.created_at.isoformat() if group.created_at else "",
        updated_at=group.updated_at.isoformat() if group.updated_at else "",
    )


def _normalized_name(name: str) -> str:
    value = name.strip()
    if not value:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="用户组名称不能为空")
    return value


def _ensure_unique_name(db: Session, name: str, exclude_id: int | None = None) -> None:
    query = db.query(UserGroup).filter(func.lower(UserGroup.name) == name.lower())
    if exclude_id is not None:
        query = query.filter(UserGroup.id != exclude_id)
    if query.first() is not None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="用户组名称已存在")


@router.get("/permissions", response_model=list[FeaturePermissionItem])
def list_feature_permissions(
    _: Annotated[User, Depends(get_current_admin)],
) -> list[FeaturePermissionItem]:
    return [FeaturePermissionItem(**item) for item in FEATURE_PERMISSIONS]


@router.get("", response_model=list[AdminUserGroupItem])
def list_user_groups(
    _: Annotated[User, Depends(get_current_admin)],
    db: Session = Depends(get_db),
) -> list[AdminUserGroupItem]:
    groups = db.query(UserGroup).order_by(UserGroup.created_at.asc(), UserGroup.id.asc()).all()
    return [_serialize_group(db, group) for group in groups]


@router.post("", response_model=AdminUserGroupItem, status_code=status.HTTP_201_CREATED)
def create_user_group(
    payload: AdminUserGroupCreate,
    _: Annotated[User, Depends(get_current_admin)],
    db: Session = Depends(get_db),
) -> AdminUserGroupItem:
    name = _normalized_name(payload.name)
    _ensure_unique_name(db, name)
    group = UserGroup(name=name)
    db.add(group)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="用户组名称已存在")
    db.refresh(group)
    return _serialize_group(db, group)


@router.patch("/{group_id}", response_model=AdminUserGroupItem)
def update_user_group(
    group_id: int,
    payload: AdminUserGroupUpdate,
    _: Annotated[User, Depends(get_current_admin)],
    db: Session = Depends(get_db),
) -> AdminUserGroupItem:
    group = _group_or_404(db, group_id)
    name = _normalized_name(payload.name)
    _ensure_unique_name(db, name, exclude_id=group.id)
    group.name = name
    db.add(group)
    db.commit()
    db.refresh(group)
    return _serialize_group(db, group)


@router.put("/{group_id}/members", response_model=AdminUserGroupItem)
def replace_group_members(
    group_id: int,
    payload: AdminUserGroupMembersUpdate,
    _: Annotated[User, Depends(get_current_admin)],
    db: Session = Depends(get_db),
) -> AdminUserGroupItem:
    group = _group_or_404(db, group_id)
    user_ids = set(payload.user_ids)
    if len(user_ids) != len(payload.user_ids):
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="用户列表中存在重复项")
    existing_ids = {
        row[0] for row in db.query(User.id).filter(User.id.in_(user_ids), User.is_active.is_(True)).all()
    } if user_ids else set()
    missing_ids = sorted(user_ids - existing_ids)
    if missing_ids:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"用户不存在或已禁用: {missing_ids}",
        )

    if user_ids:
        db.query(User).filter(User.id.in_(user_ids)).update(
            {User.permissions_managed: True}, synchronize_session=False
        )

    db.query(UserGroupMember).filter(UserGroupMember.group_id == group.id).delete(synchronize_session=False)
    db.add_all(UserGroupMember(group_id=group.id, user_id=user_id) for user_id in sorted(user_ids))
    db.commit()
    db.refresh(group)
    return _serialize_group(db, group)


@router.put("/{group_id}/permissions", response_model=AdminUserGroupItem)
def replace_group_permissions(
    group_id: int,
    payload: AdminUserGroupPermissionsUpdate,
    _: Annotated[User, Depends(get_current_admin)],
    db: Session = Depends(get_db),
) -> AdminUserGroupItem:
    group = _group_or_404(db, group_id)
    codes = set(payload.permission_codes)
    if len(codes) != len(payload.permission_codes):
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="权限列表中存在重复项")
    unknown = sorted(codes - FEATURE_PERMISSION_CODES)
    if unknown:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=f"未知功能权限: {unknown}")

    db.query(UserGroupPermission).filter(UserGroupPermission.group_id == group.id).delete(synchronize_session=False)
    db.add_all(UserGroupPermission(group_id=group.id, permission_code=code) for code in sorted(codes))
    db.commit()
    db.refresh(group)
    return _serialize_group(db, group)


@router.delete("/{group_id}")
def delete_user_group(
    group_id: int,
    _: Annotated[User, Depends(get_current_admin)],
    db: Session = Depends(get_db),
) -> dict:
    group = _group_or_404(db, group_id)
    db.query(UserGroupMember).filter(UserGroupMember.group_id == group.id).delete(synchronize_session=False)
    db.query(UserGroupPermission).filter(UserGroupPermission.group_id == group.id).delete(synchronize_session=False)
    db.delete(group)
    db.commit()
    return {"ok": True}
