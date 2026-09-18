from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import DateTime, ForeignKey, JSON, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class SkillRelease(Base):
    __tablename__ = 'skill_releases'

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    skill_name: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    action: Mapped[str] = mapped_column(String(16), nullable=False)
    source_version_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    target_version_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    created_by: Mapped[int] = mapped_column(ForeignKey('users.id'), nullable=False)
    created_by_name: Mapped[str] = mapped_column(String(128), nullable=False)
    change_note: Mapped[str] = mapped_column(String(240), nullable=False)
    from_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    to_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    manager_release_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    git_status: Mapped[str] = mapped_column(String(32), nullable=False, default='pending')
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    result_json: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class SkillRuntimeState(Base):
    __tablename__ = 'skill_runtime_states'

    skill_name: Mapped[str] = mapped_column(String(128), primary_key=True)
    version_id: Mapped[str] = mapped_column(String(128), nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    published_by: Mapped[int | None] = mapped_column(ForeignKey('users.id'), nullable=True)
    published_by_name: Mapped[str | None] = mapped_column(String(128), nullable=True)
    published_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
