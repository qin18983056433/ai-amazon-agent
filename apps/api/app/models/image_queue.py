from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class ImageTaskBatch(Base):
    __tablename__ = 'image_task_batches'

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default='draft', index=True)
    model: Mapped[str] = mapped_column(String(64), nullable=False, default='gpt-image-2')
    default_quality: Mapped[str] = mapped_column(String(32), nullable=False, default='auto')
    default_size: Mapped[str] = mapped_column(String(32), nullable=False, default='1024x1024')
    total_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    success_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    failed_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    running_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_by: Mapped[int] = mapped_column(ForeignKey('users.id'), nullable=False, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class ImageTaskBatchItem(Base):
    __tablename__ = 'image_task_batch_items'

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    batch_id: Mapped[int] = mapped_column(ForeignKey('image_task_batches.id'), nullable=False, index=True)
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    prompt: Mapped[str] = mapped_column(Text, nullable=False)
    images_json: Mapped[str] = mapped_column(Text, nullable=False, default='[]')
    quality: Mapped[str] = mapped_column(String(32), nullable=False, default='auto')
    size: Mapped[str] = mapped_column(String(32), nullable=False, default='1024x1024')
    model: Mapped[str] = mapped_column(String(64), nullable=False, default='gpt-image-2')
    n: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default='pending', index=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    result_job_id: Mapped[int | None] = mapped_column(ForeignKey('image_jobs.id'), nullable=True, index=True)
    flux_job_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    auto_generated_flux_job_id: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)
