from typing import Annotated
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.core.security import create_access_token, hash_password, verify_password
from app.db.session import get_db
from app.models.user import User
from app.schemas.auth import (
    EmailBindCodeRequest,
    EmailBindRequest,
    EmailCodeRequest,
    EmailLoginRequest,
    LoginRequest,
    ResetPasswordRequest,
    TokenResponse,
    UserPublic,
)
from app.services.email_auth import EmailDeliveryError, normalize_email, send_verification_code, verify_email_code
from app.services.permissions import get_effective_module_permissions

router = APIRouter(prefix="/auth", tags=["auth"])


def _issue_token(db: Session, user: User) -> TokenResponse:
    session_token = uuid4().hex
    user.current_session_token = session_token
    db.add(user)
    db.commit()
    token = create_access_token(subject=user.username, session_token=session_token)
    return TokenResponse(access_token=token)


def _public_user(user: User, db: Session) -> UserPublic:
    module_permissions, permission_mode = get_effective_module_permissions(db, user)
    return UserPublic(
        id=user.id,
        username=user.username,
        email=user.email,
        is_superuser=user.is_superuser,
        module_permissions=module_permissions,
        permission_mode=permission_mode,
        gpt_image_2_monthly_limit=user.gpt_image_2_monthly_limit,
        report_person_name=user.report_person_name,
    )


def _normalized_email_or_422(value: str) -> str:
    try:
        return normalize_email(value)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc


def _send_code_or_error(db: Session, email: str, purpose: str) -> None:
    try:
        send_verification_code(db, email, purpose)
    except EmailDeliveryError as exc:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)) from exc
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail=str(exc)) from exc


@router.post("/login", response_model=TokenResponse)
def login(body: LoginRequest, db: Annotated[Session, Depends(get_db)]) -> TokenResponse:
    username = body.username.strip()
    user = db.query(User).filter(User.username == username).first()
    if user is None or not verify_password(body.password, user.password_hash):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="用户名或密码错误")
    if not user.is_active:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="账号已停用")
    return _issue_token(db, user)


@router.post('/email-code')
def request_email_code(body: EmailCodeRequest, db: Annotated[Session, Depends(get_db)]) -> dict:
    email = _normalized_email_or_422(body.email)
    user = db.query(User).filter(User.email == email, User.is_active.is_(True)).first()
    if user is not None:
        _send_code_or_error(db, email, body.purpose)
    return {'ok': True, 'message': '如果该邮箱已绑定有效账号，验证码将发送到邮箱'}


@router.post('/email-login', response_model=TokenResponse)
def email_login(body: EmailLoginRequest, db: Annotated[Session, Depends(get_db)]) -> TokenResponse:
    email = _normalized_email_or_422(body.email)
    user = db.query(User).filter(User.email == email).first()
    if user is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail='邮箱或验证码错误')
    if not user.is_active:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail='账号已停用')
    try:
        verify_email_code(db, email, 'login', body.code)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=str(exc)) from exc
    return _issue_token(db, user)


@router.post("/forgot-password")
def forgot_password(body: ResetPasswordRequest, db: Annotated[Session, Depends(get_db)]) -> dict:
    email = _normalized_email_or_422(body.email)
    user = db.query(User).filter(User.email == email, User.is_active.is_(True)).first()
    if user is None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='邮箱或验证码错误')
    try:
        verify_email_code(db, email, 'reset', body.code)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    user.password_hash = hash_password(body.new_password)
    user.current_session_token = None
    db.add(user)
    db.commit()
    return {"ok": True}


@router.post('/email/bind-code')
def request_bind_code(
    body: EmailBindCodeRequest,
    current: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> dict:
    email = _normalized_email_or_422(body.email)
    existing = db.query(User).filter(User.email == email, User.id != current.id).first()
    if existing is not None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail='该邮箱已绑定其他账号')
    _send_code_or_error(db, email, 'bind')
    return {'ok': True, 'message': '验证码已发送'}


@router.post('/email/bind', response_model=UserPublic)
def bind_email(
    body: EmailBindRequest,
    current: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> UserPublic:
    email = _normalized_email_or_422(body.email)
    existing = db.query(User).filter(User.email == email, User.id != current.id).first()
    if existing is not None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail='该邮箱已绑定其他账号')
    try:
        verify_email_code(db, email, 'bind', body.code)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    current.email = email
    db.add(current)
    db.commit()
    db.refresh(current)
    return _public_user(current, db)


@router.get("/me", response_model=UserPublic)
def me(
    current: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> UserPublic:
    return _public_user(current, db)
