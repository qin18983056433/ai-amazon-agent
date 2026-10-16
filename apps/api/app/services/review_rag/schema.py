"""
RAG 表结构初始化：执行 apps/api/sql/2026-09-add-review-rag.sql。

- RAG 表挂在独立 RagBase 上，不参与 init_db 的 Base.metadata.create_all，
  避免 pgvector 未就绪时拖垮主流程。
- 此函数在应用启动时调用；pgvector 未装 / 执行失败仅告警，不阻断启动
  （系统仍可用关键词检索）。
"""

from __future__ import annotations

import logging
from pathlib import Path

from sqlalchemy import text
from sqlalchemy.engine import Engine

from app.core.config import get_settings
from app.db.rag_session import engine as rag_engine

logger = logging.getLogger(__name__)

_SQL_FILE = Path(__file__).resolve().parents[3] / "sql" / "2026-09-add-review-rag.sql"
# SQL 脚本中的维度占位，建表时替换为 config.review_rag_embedding_dim
_DIM_PLACEHOLDER = "vector(4096)"


def ensure_review_rag_schema(engine: Engine | None = None) -> bool:
    """执行建表脚本（幂等）。返回是否成功。默认使用 RAG 专用连接。"""
    engine = engine or rag_engine
    if not _SQL_FILE.exists():
        logger.error("找不到 RAG 建表脚本: %s", _SQL_FILE)
        return False
    try:
        dim = get_settings().review_rag_embedding_dim
        sql = _SQL_FILE.read_text(encoding="utf-8")
        # 用实际 embedding 维度替换占位，保证与模型输出维度一致
        sql = sql.replace(_DIM_PLACEHOLDER, f"vector({dim})")
        with engine.begin() as conn:
            conn.execute(text(sql))
        logger.info("RAG 知识库表结构已就绪（vector 维度 %d）", dim)
        return True
    except Exception as exc:  # noqa: BLE001  pgvector 未装等原因
        logger.warning("RAG 表结构初始化失败（将降级为关键词检索）: %s", exc)
        return False
