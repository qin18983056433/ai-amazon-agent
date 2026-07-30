from typing import Annotated
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.core.security import create_access_token, hash_password, verify_password
from app.db.session import get_db
from app.models.user import User
from app.schemas.auth import LoginRequest, RegisterRequest, ResetPasswordRequest, TokenResponse, UserPublic

router = APIRouter(prefix="/auth", tags=["auth"])


@router.post("/register", response_model=TokenResponse, status_code=status.HTTP_201_CREATED)
def register(body: RegisterRequest, db: Annotated[Session, Depends(get_db)]) -> TokenResponse:
    username = body.username.strip()
    if not username:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Username is required")

    exists = db.query(User).filter(User.username == username).first()
    if exists is not None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Username already exists")

    session_token = uuid4().hex
    user = User(
        username=username,
        password_hash=hash_password(body.password),
        is_active=True,
        is_superuser=False,
        current_session_token=session_token,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    token = create_access_token(subject=user.username, session_token=session_token)
    return TokenResponse(access_token=token)


@router.post("/login", response_model=TokenResponse)
def login(body: LoginRequest, db: Annotated[Session, Depends(get_db)]) -> TokenResponse:
    print(f"[auth.login] start username={body.username}", flush=True)
    user = db.query(User).filter(User.username == body.username).first()
    print(f"[auth.login] user_found={user is not None}", flush=True)
    if user is None or not verify_password(body.password, user.password_hash):
        print("[auth.login] credential check failed", flush=True)
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Incorrect username or password")
    if not user.is_active:
        print("[auth.login] user inactive", flush=True)
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Inactive user")
    session_token = uuid4().hex
    user.current_session_token = session_token
    db.add(user)
    print("[auth.login] before commit", flush=True)
    db.commit()
    print("[auth.login] after commit", flush=True)
    token = create_access_token(subject=user.username, session_token=session_token)
    print("[auth.login] success", flush=True)
    return TokenResponse(access_token=token)


@router.post("/forgot-password")
def forgot_password(body: ResetPasswordRequest, db: Annotated[Session, Depends(get_db)]) -> dict:
    username = body.username.strip()
    if not username:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Username is required")
    user = db.query(User).filter(User.username == username).first()
    if user is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")
    user.password_hash = hash_password(body.new_password)
    session_token = uuid4().hex
    user.current_session_token = session_token
    db.add(user)
    db.commit()
    return {"ok": True}


@router.get("/me", response_model=UserPublic)
def me(current: Annotated[User, Depends(get_current_user)]) -> UserPublic:
    return current
