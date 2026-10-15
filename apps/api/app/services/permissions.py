from sqlalchemy.orm import Session

from app.core.modules import DEFAULT_MODULE_PERMISSIONS, MODULE_DEFINITIONS, MODULE_KEYS, user_module_permissions
from app.models.user import User
from app.models.user_group import UserGroupMember, UserGroupPermission

FEATURE_PERMISSIONS = tuple(
    {"code": code, "label": label, "description": f"允许使用「{label}」模块"}
    for code, label in MODULE_DEFINITIONS
)
FEATURE_PERMISSION_CODES = frozenset(MODULE_KEYS)


def get_effective_module_permissions(db: Session, user: User) -> tuple[dict[str, bool], str]:
    if user.is_superuser:
        return dict(DEFAULT_MODULE_PERMISSIONS), "admin"

    group_ids = [
        row[0]
        for row in db.query(UserGroupMember.group_id).filter(UserGroupMember.user_id == user.id).all()
    ]
    if not group_ids and not user.permissions_managed:
        return user_module_permissions(user), "individual"

    if not group_ids:
        return {key: False for key in MODULE_KEYS}, "group"

    codes = {
        row[0]
        for row in db.query(UserGroupPermission.permission_code)
        .filter(UserGroupPermission.group_id.in_(group_ids))
        .all()
        if row[0] in FEATURE_PERMISSION_CODES
    }
    return {key: key in codes for key in MODULE_KEYS}, "group"
