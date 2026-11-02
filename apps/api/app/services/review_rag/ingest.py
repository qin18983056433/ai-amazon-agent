"""
入库服务：把一次性下载的评论沉淀为可复用的长期评论库。

- 原文只追加不覆盖，review_body 原样保存。
- 去重（方案第 4 节）：
    优先 source_name + source_review_id + asin（来源有评论 ID 时）；
    无评论 ID 时用 asin + review_date + review_rating + sha256(title+body)。
- 每条评论写入 review_documents 后，生成一个 chunk（一条评论一个向量，
  chunk_no 恒为 1）到 review_chunks。
- embedding 失败/不可用时，chunk 仍落库（embedding_status=failed），
  分析走关键词检索，不阻断。
"""

from __future__ import annotations

import hashlib
import logging
import unicodedata
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Any, Iterable

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.models.review_rag import AsinVariant, ReviewChunk, ReviewDocument, ReviewFetchBatch
from app.services.review_rag import embedder

logger = logging.getLogger(__name__)


@dataclass
class IngestResult:
    raw_count: int = 0
    inserted_count: int = 0
    duplicate_count: int = 0
    updated_count: int = 0
    error_count: int = 0
    embedded_count: int = 0
    embed_failed_count: int = 0
    errors: list[str] = field(default_factory=list)


_SKILL_HASH_FUNCS: Any = None


def _skill_normalize(body: str) -> str:
    """复用 skill 的正文归一化（NFC + 逐行裁剪），不可用时用等价本地实现。"""
    global _SKILL_HASH_FUNCS
    if _SKILL_HASH_FUNCS is None:
        try:
            import sys as _sys
            from pathlib import Path as _Path
            from app.core.config import get_settings as _get_settings
            root = str(_get_settings().review_intelligence_skill_root or "").strip()
            if root:
                src = str(_Path(root) / "src")
                if src not in _sys.path:
                    _sys.path.insert(0, src)
            from review_intelligence.preprocessing import content_hash as _skill_hash, normalize_text as _skill_norm
            _SKILL_HASH_FUNCS = (_skill_hash, _skill_norm)
        except Exception as exc:  # noqa: BLE001  skill 不在本进程可达 → 本地等价实现
            logger.warning("skill 归一化不可用，改用本地等价实现: %s", exc)
            _SKILL_HASH_FUNCS = False
    if _SKILL_HASH_FUNCS:
        skill_hash, skill_norm = _SKILL_HASH_FUNCS
        return skill_norm(body)
    return _local_normalize(body)


def _local_normalize(value: Any) -> str:
    text = unicodedata.normalize("NFC", str(value or ""))
    text = text.replace(chr(13) + chr(10), chr(10)).replace(chr(13), chr(10))
    return "\n".join(line.strip() for line in text.strip().split("\n"))


def _content_hash(title: str | None, body: str) -> str:
    """评论指纹：与 skill 的 preprocessing.content_hash 完全一致（只取正文，标题不参与）。

    以前这里算的是 sha256(标题 + 正文)，与 skill 的口径不同，导致同一条评论从
    MCP 入库和分析产物入库时会得到两个不同指纹、互相认不出对方。现在统一为
    skill 的口径：sha256(normalize_text(正文))。
    """
    del title  # 保留参数以兼容既有调用点；指纹只由正文决定
    normalized = _skill_normalize(body)
    digest = hashlib.sha256(normalized.encode("utf-8", errors="replace")).hexdigest()
    return digest


def _normalize_text(title: str | None, body: str) -> str:
    """检索用规范化文本：标题+正文，小写、压空白，不删除原文。"""
    joined = "\n".join(x for x in (title or "", body) if x)
    return " ".join(joined.split()).lower()


def _find_existing(db: Session, row: dict[str, Any]) -> ReviewDocument | None:
    """按去重键定位已存在的评论，命中即重复。"""
    source_review_id = (row.get("source_review_id") or "").strip() or None
    source_name = row.get("source_name") or ""
    asin = (row.get("asin") or "").strip()
    # 首选键：来源评论 ID
    if source_review_id:
        return (
            db.execute(
                select(ReviewDocument).where(
                    ReviewDocument.source_name == source_name,
                    ReviewDocument.source_review_id == source_review_id,
                    ReviewDocument.asin == asin,
                )
            )
            .scalars()
            .first()
        )
    # 兜底键：asin + 日期 + 星级 + 内容哈希（+ 作者；见下）
    content_hash = _content_hash(row.get("review_title"), row.get("review_body") or "")
    q = select(ReviewDocument).where(
        ReviewDocument.content_hash == content_hash,
        ReviewDocument.asin == asin,
    )
    if row.get("review_date"):
        parsed_date = _parse_date(row.get("review_date"))
        if parsed_date is not None:
            q = q.where(ReviewDocument.review_date == parsed_date)
    if row.get("review_rating") is not None:
        try:
            q = q.where(ReviewDocument.review_rating == Decimal(str(row["review_rating"])))
        except Exception:
            pass
    # 作者参与去重键：同一 ASIN 内不同作者写出完全相同的标题+正文+日期+星级，
    # 是两条彼此独立的评论，必须各存一条；只有作者相同（或历史行未记录作者）
    # 才按重复处理。原文始终只追加不覆盖。
    author = str(row.get("author") or "").strip()
    if author:
        q = q.where(text("COALESCE(review_documents.raw_payload->>'author','') IN ('', :dedupe_author)"))
        return db.execute(q, {"dedupe_author": author}).scalars().first()
    return db.execute(q).scalars().first()


def _parse_date(value: Any) -> date | None:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    # SellerSprite MCP returns the review date as a Unix timestamp (seconds or
    # milliseconds, usually as a string, e.g. "1740499200000"). Comparing that
    # raw value against the date column aborts the whole ingest transaction
    # ("operator does not exist: date = bigint"), so it must be converted here.
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return _date_from_epoch(float(value))
    s = str(value).strip()
    if s.isdigit() and len(s) in (10, 13):
        return _date_from_epoch(float(s))
    for fmt in ("%Y-%m-%d", "%Y/%m/%d", "%Y-%m-%d %H:%M:%S", "%Y/%m/%d %H:%M:%S"):
        try:
            return datetime.strptime(s[:19], fmt).date()
        except ValueError:
            continue
    try:  # ISO 8601, with or without timezone
        return datetime.fromisoformat(s.replace("Z", "+00:00")).date()
    except ValueError:
        return None


def _date_from_epoch(value: float) -> date | None:
    seconds = value / 1000 if value > 10_000_000_000 else value
    try:
        return datetime.fromtimestamp(seconds, tz=timezone.utc).date()
    except (OverflowError, OSError, ValueError):
        return None


def _upsert_document(db: Session, row: dict[str, Any], now: datetime) -> ReviewDocument:
    existing = _find_existing(db, row)
    if existing is not None:
        # 只更新时间戳与来源活跃标记，不覆盖原文
        existing.last_seen_at = now
        existing.is_deleted_source = False
        db.flush()
        return existing
    doc = ReviewDocument(
        source_review_id=(row.get("source_review_id") or "").strip() or None,
        source_name=row.get("source_name") or "",
        parent_asin=(row.get("parent_asin") or "").strip() or None,
        asin=(row.get("asin") or "").strip(),
        review_title=row.get("review_title"),
        review_body=row.get("review_body") or "",
        review_rating=Decimal(str(row["review_rating"])) if row.get("review_rating") is not None else None,
        review_date=_parse_date(row.get("review_date")),
        verified_purchase=row.get("verified_purchase"),
        raw_payload=row.get("raw_payload"),
        market=(row.get("market") or "").strip() or None,
        content_hash=_content_hash(row.get("review_title"), row.get("review_body") or ""),
        first_seen_at=now,
        last_seen_at=now,
        source_version=row.get("source_version"),
        workspace_id=row.get("workspace_id"),
    )
    db.add(doc)
    db.flush()
    return doc


def _upsert_variant_fact(db: Session, row: dict[str, Any], now: datetime) -> None:
    """Persist structured variant facts when the fetcher supplies them.

    This is deliberately schema-agnostic: known convenience columns are filled
    when present, while all other category-specific fields stay in
    ``dynamic_attributes``.  No category or attribute names are hard-coded.
    """
    asin = str(row.get("asin") or "").strip().upper()
    if not asin:
        return
    attrs = row.get("dynamic_attributes") or row.get("variant_attributes") or {}
    if not isinstance(attrs, dict):
        attrs = {}
    known = {name: row.get(name) for name in ("shape", "length", "thickness", "pack_count", "color", "raw_size_text")}
    known = {key: value for key, value in known.items() if value not in (None, "")}
    if not known and not attrs and not row.get("parent_asin"):
        return
    variant = db.execute(
        select(AsinVariant).where(AsinVariant.asin == asin).limit(1)
    ).scalars().first()
    if variant is None:
        variant = AsinVariant(asin=asin)
        db.add(variant)
    if row.get("parent_asin"):
        variant.parent_asin = str(row["parent_asin"]).strip().upper()
    for key, value in known.items():
        setattr(variant, key, str(value))
    if attrs:
        existing = variant.dynamic_attributes if isinstance(variant.dynamic_attributes, dict) else {}
        variant.dynamic_attributes = {**existing, **attrs}
    variant.attribute_source = row.get("attribute_source") or variant.attribute_source or "mcp"
    variant.attribute_confidence = row.get("attribute_confidence") or variant.attribute_confidence
    if row.get("raw_payload") is not None:
        variant.source_payload = row.get("raw_payload")
    variant.updated_at = now
    db.flush()


def _write_chunk(db: Session, doc: ReviewDocument, embeddings: list[list[float]] | None) -> None:
    """一条评论一个 chunk。embedding 由原生 SQL 写入（vector 列不入 ORM）。

    注意：用 exec_driver_sql + CAST(%(emb)s AS halfvec)，避开 SQLAlchemy 冒号参数
    （:param）与 PostgreSQL 类型转换（::halfvec）的语法冲突。
    """
    title = doc.review_title
    body = doc.review_body
    text_original = "\n".join(x for x in (title or "", body) if x)
    text_normalized = _normalize_text(title, body)
    status = "pending" if embeddings is None else "ready"
    chunk = ReviewChunk(
        review_id=doc.id,
        chunk_no=1,
        text_original=text_original,
        text_normalized=text_normalized,
        embedding_model=getattr(embedder, "_settings")().review_rag_embedding_model if embeddings else None,
        embedding_dim=len(embeddings[0]) if embeddings else None,
        embedding_status=status,
    )
    db.add(chunk)
    db.flush()
    if embeddings:
        # halfvec 列用原生 SQL 写入；CAST(:emb AS halfvec) 避开 :: 与冒号参数的粘连冲突
        dim = embedder.storage_dim()
        db.execute(
            text(
                f"UPDATE review_chunks SET embedding = CAST(:emb AS halfvec({dim})), "
                "embedding_status = 'ready' WHERE id = :cid"
            ),
            {"emb": str(list(embeddings[0])), "cid": chunk.id},
        )


def _mark_embed_failed(db: Session, chunk_id: int) -> None:
    db.execute(
        text("UPDATE review_chunks SET embedding_status = 'failed' WHERE id = :cid"),
        {"cid": chunk_id},
    )


def reembed_pending(db: Session, *, asin: str | None = None, limit: int = 200) -> dict[str, Any]:
    """给 embedding 未就绪（pending/failed）的 chunk 补向量。

    embedding 服务抖动时 chunk 仍会落库但只有文本；此入口在服务恢复后补齐向量，
    不需要重新入库原始评论。单条失败只标 failed，不连累其它。
    """
    if not embedder.is_embedding_enabled():
        return {"scanned": 0, "ready": 0, "failed": 0, "skipped": True, "reason": "embedding_disabled"}
    conditions = ["c.embedding_status <> 'ready'"]
    params: dict[str, Any] = {"limit": max(1, int(limit))}
    if asin:
        conditions.append("d.asin = :asin")
        params["asin"] = asin.upper()
    rows = db.execute(
        text(
            "select c.id, c.text_normalized from review_chunks c "
            "join review_documents d on d.id = c.review_id "
            f"where {' and '.join(conditions)} order by c.id limit :limit"
        ),
        params,
    ).all()
    model = embedder._settings().review_rag_embedding_model
    dim = embedder.storage_dim()
    ready = failed = 0
    batch_size = 32
    for start in range(0, len(rows), batch_size):
        batch = rows[start:start + batch_size]
        texts = [str(text_normalized or "") for _, text_normalized in batch]
        try:
            vectors = embedder.embed_texts(texts)
        except Exception as exc:  # noqa: BLE001  整批失败只标记该批，不连累其它批次
            logger.warning("补向量批次失败 rows=%d-%d: %s", start + 1, start + len(batch), exc)
            for chunk_id, _ in batch:
                db.execute(
                    text("UPDATE review_chunks SET embedding_status = 'failed' WHERE id = :cid"),
                    {"cid": chunk_id},
                )
            failed += len(batch)
            continue
        for (chunk_id, _), vector in zip(batch, vectors):
            db.execute(
                text(
                    f"UPDATE review_chunks SET embedding = CAST(:emb AS halfvec({dim})), embedding_status = 'ready', "
                    "embedding_model = :model, embedding_dim = :dim WHERE id = :cid"
                ),
                {"emb": str(list(vector)), "model": model, "dim": len(vector), "cid": chunk_id},
            )
            ready += 1
    db.commit()
    logger.info("补向量完成 asin=%s 扫描=%d 成功=%d 失败=%d", asin or "-", len(rows), ready, failed)
    return {"scanned": len(rows), "ready": ready, "failed": failed}


def ingest_reviews(
    db: Session,
    reviews: Iterable[dict[str, Any]],
    *,
    source_name: str,
    source_version: str | None = None,
    batch_id: str | None = None,
    job_id: str | None = None,
    asin_scope: str | None = None,
    workspace_id: str | None = None,
    embed: bool = True,
) -> IngestResult:
    """批量入库。embed=True 时对新增评论做向量化（单条失败不阻断整批）。"""
    result = IngestResult()
    now = datetime.now()
    rows = list(reviews)
    result.raw_count = len(rows)

    for idx, row in enumerate(rows):
        try:
            row = dict(row)
            row.setdefault("source_name", source_name)
            row.setdefault("source_version", source_version)
            if workspace_id:
                row.setdefault("workspace_id", workspace_id)
            if not row.get("asin") or not row.get("review_body"):
                result.error_count += 1
                result.errors.append(f"第{idx + 1}条缺少 asin 或 review_body")
                continue

            # 每条评论写入独立 SAVEPOINT：单条脏数据（日期类型不匹配、超长值等）
            # 以前会让整个事务 abort，之后所有语句都报 InFailedSqlTransaction，
            # 整个 ASIN 的评论会静默一条都入不了库。
            with db.begin_nested():
                existed = _find_existing(db, row)
                _upsert_variant_fact(db, row, now)
                doc = _upsert_document(db, row, now)
                if existed is not None:
                    result.updated_count += 1
                    result.duplicate_count += 1
                    continue  # 已有评论不再重复向量化
                result.inserted_count += 1

                if not embed or not embedder.is_embedding_enabled():
                    _write_chunk(db, doc, embeddings=None)
                    continue

                try:
                    text_original = "\n".join(x for x in (row.get("review_title") or "", row.get("review_body") or "") if x)
                    vectors = embedder.embed_texts([text_original])
                    _write_chunk(db, doc, embeddings=vectors)
                    result.embedded_count += 1
                except embedder.EmbeddingUnavailable as exc:
                    # 向量服务整体不可用：chunk 落库为 pending，整批不再逐条重试
                    _write_chunk(db, doc, embeddings=None)
                    result.embed_failed_count += 1
                    if not embedder.is_embedding_enabled():
                        logger.info("embedding 已禁用，第 %d 条降级为无向量", idx + 1)
                    else:
                        logger.warning("embedding 不可用，第 %d 条降级: %s", idx + 1, exc)
                except Exception as exc:  # noqa: BLE001 单条向量失败只记状态
                    logger.warning("第 %d 条向量化失败: %s", idx + 1, exc)
                    try:
                        _mark_embed_failed(db, chunk_id=_latest_chunk_id(db, doc.id))
                    except Exception:
                        pass
                    result.embed_failed_count += 1
        except Exception as exc:  # noqa: BLE001
            logger.warning("第 %d 条入库失败（已回滚该条，继续后续条目）: %s", idx + 1, exc)
            result.error_count += 1
            result.errors.append(f"第{idx + 1}条: {exc}")

    _record_batch(
        db,
        result=result,
        source_name=source_name,
        source_version=source_version,
        batch_id=batch_id,
        job_id=job_id,
        asin_scope=asin_scope,
        now=now,
    )
    return result


def _latest_chunk_id(db: Session, review_id: int) -> int | None:
    row = db.execute(
        select(ReviewChunk.id)
        .where(ReviewChunk.review_id == review_id)
        .order_by(ReviewChunk.id.desc())
        .limit(1)
    ).scalar_one_or_none()
    return row


def _record_batch(
    db: Session,
    *,
    result: IngestResult,
    source_name: str,
    source_version: str | None,
    batch_id: str | None,
    job_id: str | None,
    asin_scope: str | None,
    now: datetime,
) -> None:
    batch = ReviewFetchBatch(
        batch_id=batch_id,
        job_id=job_id,
        asin_scope=asin_scope,
        requested_at=None,
        completed_at=now,
        source_name=source_name,
        raw_count=result.raw_count,
        inserted_count=result.inserted_count,
        duplicate_count=result.duplicate_count,
        updated_count=result.updated_count,
        error_count=result.error_count,
        status="completed",
    )
    db.add(batch)
    db.flush()
