from typing import Annotated, Optional

from fastapi import Depends, HTTPException, Query, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from app.core.security import decode_token
from app.core.modules import user_has_module_access
from app.db.session import get_db
from app.models.user import User
from app.services.permissions import get_effective_module_permissions

security = HTTPBearer(auto_error=False)


def get_current_user(
    db: Annotated[Session, Depends(get_db)],
    creds: Annotated[HTTPAuthorizationCredentials | None, Depends(security)],
    access_token: Optional[str] = Query(None, description="For download links opened directly in browser"),
) -> User:
    token = None
    if creds and creds.scheme.lower() == "bearer":
        token = creds.credentials
    elif access_token:
        token = access_token
    if not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Not authenticated",
            headers={"WWW-Authenticate": "Bearer"},
        )
    decoded = decode_token(token)
    if decoded is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired token",
            headers={"WWW-Authenticate": "Bearer"},
        )
    username, sid = decoded
    user = db.query(User).filter(User.username == username).first()
    if user is None or not user.is_active:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="User not found or inactive")
    if user.current_session_token and sid != user.current_session_token:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Session replaced by another login")
    return user


def get_current_admin(current: Annotated[User, Depends(get_current_user)]) -> User:
    if not current.is_superuser:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Admin privileges required")
    return current


def require_module_access(module_key: str):
    def dependency(
        current: Annotated[User, Depends(get_current_user)],
        db: Annotated[Session | None, Depends(get_db)] = None,
    ) -> User:
        allowed = user_has_module_access(current, module_key)
        if db is not None:
            permissions, _ = get_effective_module_permissions(db, current)
            allowed = permissions.get(module_key, False)
        if not allowed:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail='当前账号没有此模块的访问权限，请联系管理员',
            )
        return current

    return dependency
