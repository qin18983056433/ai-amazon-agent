"""
评论分析 RAG 知识库 ORM 模型。

设计要点：
- 使用独立的 RagBase（不挂在 app.db.base.Base 上），因此现有 init_db 的
  Base.metadata.create_all() 不会触碰这些表，RAG 表完全由 SQL 脚本
  apps/api/sql/2026-09-add-review-rag.sql 创建，避免 pgvector 未就绪时
  拖垮主流程。
- embedding 列（halfvec(4000)）不在此 ORM 映射，统一用原生 SQL 读写，
  因此不需要 pgvector 的 Python 依赖包。
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import Date, Integer, Numeric, String, Text, Boolean, DateTime, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class RagBase(DeclarativeBase):
    pass


class ReviewDocument(RagBase):
    """评论原始事实表（唯一事实来源，只追加不覆盖）。"""

    __tablename__ = "review_documents"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    source_review_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    source_name: Mapped[str] = mapped_column(String(64), nullable=False)
    parent_asin: Mapped[str | None] = mapped_column(String(16), nullable=True)
    asin: Mapped[str] = mapped_column(String(16), nullable=False)
    review_title: Mapped[str | None] = mapped_column(Text, nullable=True)
    review_body: Mapped[str] = mapped_column(Text, nullable=False)
    review_rating: Mapped[Decimal | None] = mapped_column(Numeric(2, 1), nullable=True)
    review_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    verified_purchase: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    raw_payload: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    market: Mapped[str | None] = mapped_column(String(128), nullable=True)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    first_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    source_version: Mapped[str | None] = mapped_column(String(128), nullable=True)
    is_deleted_source: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    workspace_id: Mapped[str | None] = mapped_column(String(64), nullable=True)


class ReviewChunk(RagBase):
    """检索片段。主策略 = 一条评论一个 chunk（review_id 唯一）。

    注意：embedding 列不在此映射（vector 类型走原生 SQL），字段包括
    text_original / text_normalized / embedding_status 等常规列。
    """

    __tablename__ = "review_chunks"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    review_id: Mapped[int] = mapped_column(Integer, nullable=False)  # FK 由 SQL 脚本维护
    chunk_no: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    text_original: Mapped[str] = mapped_column(Text, nullable=False)
    text_normalized: Mapped[str] = mapped_column(Text, nullable=False)
    embedding_model: Mapped[str | None] = mapped_column(String(64), nullable=True)
    embedding_dim: Mapped[int | None] = mapped_column(Integer, nullable=True)
    embedding_status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class AsinVariant(RagBase):
    """变体属性表（来源 + 置信度）。"""

    __tablename__ = "asin_variants"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    parent_asin: Mapped[str | None] = mapped_column(String(16), nullable=True)
    asin: Mapped[str] = mapped_column(String(16), nullable=False)
    shape: Mapped[str | None] = mapped_column(String(64), nullable=True)
    length: Mapped[str | None] = mapped_column(String(64), nullable=True)
    thickness: Mapped[str | None] = mapped_column(String(64), nullable=True)
    pack_count: Mapped[str | None] = mapped_column(String(64), nullable=True)
    color: Mapped[str | None] = mapped_column(String(64), nullable=True)
    raw_size_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    attribute_source: Mapped[str | None] = mapped_column(String(64), nullable=True)
    attribute_confidence: Mapped[str | None] = mapped_column(String(16), nullable=True)
    source_payload: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    dynamic_attributes: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)


class ReviewFetchBatch(RagBase):
    """下载批次表（缓存过期判断）。"""

    __tablename__ = "review_fetch_batches"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    batch_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    job_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    asin_scope: Mapped[str | None] = mapped_column(Text, nullable=True)
    requested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    source_name: Mapped[str] = mapped_column(String(64), nullable=False)
    raw_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    inserted_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    duplicate_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    updated_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    error_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="completed")
