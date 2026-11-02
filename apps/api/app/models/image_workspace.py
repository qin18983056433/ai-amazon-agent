from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class ImageFolder(Base):
    __tablename__ = 'image_folders'

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    created_by: Mapped[int] = mapped_column(ForeignKey('users.id'), nullable=False, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)


class ImageJob(Base):
    __tablename__ = 'image_jobs'

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    prompt: Mapped[str] = mapped_column(Text, nullable=False)
    quality: Mapped[str] = mapped_column(String(32), nullable=False, default='auto')
    size: Mapped[str] = mapped_column(String(32), nullable=False, default='auto')
    n: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    input_images_json: Mapped[str] = mapped_column(Text, nullable=False, default='[]')
    operation: Mapped[str] = mapped_column(String(32), nullable=False, default='generate')
    mask_image_url: Mapped[str | None] = mapped_column(String(2048), nullable=True)
    output_images_json: Mapped[str] = mapped_column(Text, nullable=False, default='[]')
    model_requested: Mapped[str] = mapped_column(String(64), nullable=False, default='gpt-image-2-dev')
    model_used: Mapped[str] = mapped_column(String(64), nullable=False, default='gpt-image-2-dev')
    fallback_used: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    storage_persisted: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    storage_retry_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    storage_error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    nas_archived: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    nas_archive_status: Mapped[str] = mapped_column(String(32), nullable=False, default='pending')
    nas_archive_path: Mapped[str | None] = mapped_column(String(512), nullable=True)
    nas_archive_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    nas_archive_retry_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default='completed')
    task_id_primary: Mapped[str | None] = mapped_column(String(128), nullable=True)
    task_id_fallback: Mapped[str | None] = mapped_column(String(128), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    folder_id: Mapped[int | None] = mapped_column(ForeignKey('image_folders.id'), nullable=True, index=True)
    created_by: Mapped[int] = mapped_column(ForeignKey('users.id'), nullable=False, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)
