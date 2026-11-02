"""
混合检索：先结构化过滤，再关键词 + 向量召回，合并去重，还原完整原文。

流程（对应方案第 5 节）：
    结构化过滤(asin/parent/市场/时间)
      → 关键词 Top N (pg_trgm 相似度)
      → 向量 Top N (余弦距离，向量不可用时跳过)
      → 按 review_id 合并去重
      → 排序 → 返回 review_documents 完整原文
- 只返回命中的原评论，向量字段只做召回，不直接当统计结论。
- 向量通道不可用 / pgvector 未装时自动退化为关键词检索，不报错。
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.models.review_rag import ReviewDocument
from app.services.review_rag import embedder

logger = logging.getLogger(__name__)


@dataclass
class SearchHit:
    review_id: int
    asin: str
    parent_asin: str | None
    review_title: str | None
    review_body: str
    review_rating: Any
    review_date: Any
    score: float
    matched_by: list[str] = field(default_factory=list)


@dataclass
class SearchRequest:
    query: str
    asin: str | None = None
    parent_asin: str | None = None
    market: str | None = None
    date_from: str | None = None
    date_to: str | None = None
    workspace_id: str | None = None
    keyword_top: int = 50
    vector_top: int = 50
    final_top: int = 100
    min_rating: float | None = None


def _vector_available(db: Session) -> bool:
    """检测 pgvector 扩展是否可用。"""
    try:
        row = db.execute(text("SELECT count(*) FROM pg_extension WHERE extname='vector'")).scalar_one()
        return int(row) > 0
    except Exception:  # noqa: BLE001
        return False


def _scope_sql(req: SearchRequest, alias: str = "d") -> tuple[str, dict[str, Any]]:
    """构造结构化过滤条件（只允许在自己授权的范围内查询）。"""
    conds = [f"{alias}.is_deleted_source = false"]
    params: dict[str, Any] = {}
    if req.asin:
        conds.append(f"{alias}.asin = :asin")
        params["asin"] = req.asin
    if req.parent_asin:
        conds.append(f"{alias}.parent_asin = :parent_asin")
        params["parent_asin"] = req.parent_asin
    if req.market:
        conds.append(f"COALESCE({alias}.market, '') = :market")
        params["market"] = req.market
    if req.date_from:
        conds.append(f"{alias}.review_date >= :date_from")
        params["date_from"] = req.date_from
    if req.date_to:
        conds.append(f"{alias}.review_date <= :date_to")
        params["date_to"] = req.date_to
    # RAG 是全用户共享的评论事实库。workspace_id 仅保留作来源审计，
    # 不参与评论召回隔离；任务/报告权限由上层接口负责。
    if req.min_rating is not None:
        conds.append(f"{alias}.review_rating >= :min_rating")
        params["min_rating"] = req.min_rating
    return (" AND ".join(conds), params) if conds else ("TRUE", {})


def _keyword_hits(db: Session, req: SearchRequest) -> list[tuple[int, float]]:
    """关键词召回：pg_trgm 相似度 + ILIKE 兜底。返回 (review_id, score)。"""
    scope_sql, params = _scope_sql(req)
    query = req.query.strip()
    if not query:
        return []
    like = f"%{query}%"
    sql = text(
        f"""
        SELECT c.review_id AS rid,
               GREATEST(
                   similarity(c.text_normalized, :q),
                   CASE WHEN c.text_normalized ILIKE :like THEN 0.5 ELSE 0 END
               ) AS score
        FROM review_chunks c
        JOIN review_documents d ON d.id = c.review_id
        WHERE {scope_sql}
          AND (c.text_normalized % :q OR c.text_normalized ILIKE :like)
        ORDER BY score DESC
        LIMIT :lim
        """
    )
    try:
        db.execute(text("SELECT set_config('pg_trgm.similarity_threshold', '0.1', true)"))
        rows = db.execute(sql, {**params, "q": query, "like": like, "lim": req.keyword_top}).all()
    except Exception as exc:  # similarity 不可用（pg_trgm 未启用）等
        logger.warning("关键词相似度检索失败，回退 ILIKE: %s", exc)
        db.rollback()  # 先恢复被终止的事务，再执行兜底
        sql = text(
            f"""
            SELECT c.review_id AS rid, 0.5 AS score
            FROM review_chunks c
            JOIN review_documents d ON d.id = c.review_id
            WHERE {scope_sql} AND c.text_normalized ILIKE :like
            LIMIT :lim
            """
        )
        try:
            rows = db.execute(sql, {**params, "like": like, "lim": req.keyword_top}).all()
        except Exception as exc2:  # noqa: BLE001
            logger.error("关键词检索整体失败: %s", exc2)
            db.rollback()
            return []
    return [(int(r.rid), float(r.score)) for r in rows]


def _vector_hits(db: Session, req: SearchRequest) -> list[tuple[int, float]]:
    """向量召回：余弦距离转相似度。返回 (review_id, score)。pgvector 不可用返回空。"""
    query = req.query.strip()
    if not query:
        return []
    try:
        query_vec = embedder.embed_one(query)
    except embedder.EmbeddingUnavailable:
        logger.info("向量检索跳过（embedding 不可用）")
        return []
    scope_sql, params = _scope_sql(req)
    dim = embedder.storage_dim()
    sql = text(
        f"""
        SELECT c.review_id AS rid, (1 - (c.embedding <=> CAST(:qvec AS halfvec({dim})))) AS score
        FROM review_chunks c
        JOIN review_documents d ON d.id = c.review_id
        WHERE {scope_sql}
          AND c.embedding IS NOT NULL
        ORDER BY c.embedding <=> CAST(:qvec AS halfvec({dim}))
        LIMIT :lim
        """
    )
    try:
        db.execute(
            text("SELECT set_config('hnsw.ef_search', :ef, true)"),
            {"ef": str(max(100, req.vector_top * 2))},
        )
        rows = db.execute(sql, {**params, "qvec": str(list(query_vec)), "lim": req.vector_top}).all()
    except Exception as exc:  # noqa: BLE001
        logger.warning("向量检索失败（可能未装 pgvector）: %s", exc)
        db.rollback()  # 恢复事务，避免污染后续查询
        return []
    return [(int(r.rid), float(r.score)) for r in rows]


def _rank(
    keyword: list[tuple[int, float]],
    vector: list[tuple[int, float]],
    final_top: int,
) -> list[tuple[int, float]]:
    """合并去重：按 review_id 合并，取各通道最高分求和。"""
    merged: dict[int, float] = {}
    channels: dict[int, list[str]] = {}
    for rid, score in keyword:
        merged[rid] = max(merged.get(rid, 0.0), score)
        channels.setdefault(rid, []).append("keyword")
    for rid, score in vector:
        merged[rid] = merged.get(rid, 0.0) + score  # 双通道命中加分
        channels.setdefault(rid, []).append("vector")
    ranked = sorted(merged.items(), key=lambda kv: kv[1], reverse=True)
    return ranked[:final_top]


def search_reviews(db: Session, req: SearchRequest) -> list[SearchHit]:
    """执行混合检索并还原完整原文。"""
    keyword = _keyword_hits(db, req)
    vector = _vector_hits(db, req) if _vector_available(db) else []
    ranked = _rank(keyword, vector, req.final_top)
    if not ranked:
        return []

    channels: dict[int, list[str]] = {}
    for rid, _ in keyword:
        channels.setdefault(rid, []).append("keyword")
    for rid, _ in vector:
        channels.setdefault(rid, []).append("vector")

    ids = [rid for rid, _ in ranked]
    scope_sql, params = _scope_sql(req)
    placeholders = ",".join(f":id{i}" for i in range(len(ids)))
    where = f"d.id IN ({placeholders})"
    if scope_sql.strip():
        # Re-apply the scope filter on the final原文 fetch: previously it was
        # computed and then dropped, so the restoration query ran unscoped.
        where = f"{where} AND {scope_sql}"
    sql = text(
        f"""
        SELECT d.id, d.asin, d.parent_asin, d.review_title, d.review_body, d.review_rating, d.review_date
        FROM review_documents d
        WHERE {where}
        """
    )
    rows = db.execute(sql, {**params, **{f"id{i}": rid for i, rid in enumerate(ids)}}).mappings().all()
    by_id = {int(r["id"]): r for r in rows}
    score_map = dict(ranked)

    hits = []
    for rid in ids:
        r = by_id.get(rid)
        if r is None:
            continue
        hits.append(
            SearchHit(
                review_id=int(r["id"]),
                asin=r["asin"],
                parent_asin=r["parent_asin"],
                review_title=r["review_title"],
                review_body=r["review_body"],
                review_rating=r["review_rating"],
                review_date=r["review_date"],
                score=score_map.get(rid, 0.0),
                matched_by=channels.get(rid, []),
            )
        )
    return hits


@dataclass
class ReviewRow:
    """按 ASIN 取出的完整评论行（含 MCP 原始字段）。"""
    review_id: int
    asin: str
    parent_asin: str | None
    source_review_id: str | None
    review_title: str | None
    review_body: str
    review_rating: Any
    review_date: Any
    source_name: str
    raw_payload: Any  # MCP 完整原始行（图片/视频/国家/认证等）


def list_reviews_by_asin(
    db: Session,
    *,
    asin: str,
    workspace_id: str | None = None,
) -> list[ReviewRow]:
    """按 ASIN 取出该 ASIN 在 RAG 库中的全部评论（不分页、不做 Top-K）。

    这是"分析整个 ASIN"的数据源：把该 ASIN 全部评论原样取回，供分批喂给大模型。
    只按 ASIN 精确匹配，不做任何语义/相似度召回，避免不同痛点被合并。
    返回的 review_body 与 raw_payload 均为入库时的原文，绝不改写。
    """
    conds = ["d.asin = :asin", "d.is_deleted_source = false"]
    params: dict[str, Any] = {"asin": str(asin).upper().strip()}
    # 共享 RAG 不按 workspace 过滤；参数保留以兼容既有调用方。
    scope_sql = " AND ".join(conds)
    sql = text(
        f"""
        SELECT d.id, d.asin, d.parent_asin, d.source_review_id, d.review_title,
               d.review_body, d.review_rating, d.review_date, d.source_name, d.raw_payload
        FROM review_documents d
        WHERE {scope_sql}
        ORDER BY d.id
        """
    )
    try:
        rows = db.execute(sql, params).mappings().all()
    except Exception as exc:  # noqa: BLE001  RAG 表未建 / 库不可用时返回空，由调用方走 CSV 兜底
        logger.warning("RAG 按 ASIN 读取失败（将走 CSV 兜底）: %s", exc)
        db.rollback()
        return []
    out: list[ReviewRow] = []
    for r in rows:
        out.append(
            ReviewRow(
                review_id=int(r["id"]),
                asin=r["asin"],
                parent_asin=r["parent_asin"],
                source_review_id=r["source_review_id"],
                review_title=r["review_title"],
                review_body=r["review_body"],
                review_rating=r["review_rating"],
                review_date=r["review_date"],
                source_name=r["source_name"],
                raw_payload=r["raw_payload"],
            )
        )
    return out
