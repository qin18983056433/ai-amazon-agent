from datetime import datetime

from sqlalchemy import Boolean, DateTime, Integer, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    username: Mapped[str] = mapped_column(String(64), unique=True, index=True, nullable=False)
    email: Mapped[str | None] = mapped_column(String(254), unique=True, index=True, nullable=True)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    is_superuser: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    permissions_managed: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    current_session_token: Mapped[str | None] = mapped_column(String(512), nullable=True)
    session_updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    module_permissions_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    gpt_image_2_monthly_limit: Mapped[int | None] = mapped_column(Integer, nullable=True)
    report_person_name: Mapped[str | None] = mapped_column(String(128), nullable=True)
    wecom_user_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
