"""
RAG 知识库专用数据库连接。

- 默认用 REVIEW_RAG_DATABASE_URL（独立 pgvector 库）；未配置时回退主库 URL。
- RAG 表独立于主库 Base，因此用独立的 engine + Session，避免 create_all 冲突，
  也保证向量检索与现有业务完全隔离。
"""

from __future__ import annotations

from collections.abc import Generator

from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import get_settings


def _rag_url() -> str:
    settings = get_settings()
    return settings.review_rag_database_url or settings.database_url


engine = create_engine(_rag_url(), pool_pre_ping=True)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)


def get_rag_db() -> Generator[Session, None, None]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
