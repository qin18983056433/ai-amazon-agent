"""
评论分析 → RAG 知识库 桥接服务（低侵入、fail-soft）。

设计原则：
- 只负责"把评论沉淀进 RAG 知识库"，绝不修改/阻断现有评论分析流程。
- 所有入口函数都 try/except 包裹，失败只记录日志，向上抛异常由调用方决定。
- 数据来源统一归一为 ingest_reviews 接受的字典格式。

两种触发方式：
  1. 自动：评论分析任务产物生成后调用 ingest_from_raw_payload(job_id, raw_payload_path)
  2. 手动：上传 xlsx/csv 后调用 ingest_from_review_file(db, filename, data)
"""

from __future__ import annotations

import csv
import io
import json
import logging
import re
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session

from app.services.review_rag.ingest import ingest_reviews

logger = logging.getLogger(__name__)


# ---- 字段归一：现有评论分析产物/文件的字段名 → ingest_reviews 标准字段 ----
def _pick(row: dict[str, Any], *keys: str) -> Any:
    for key in keys:
        if key in row and row[key] not in (None, ""):
            return row[key]
    return None


def _normalize_row(row: dict[str, Any], *, source_name: str, asin_fallback: str = "") -> dict[str, Any] | None:
    """把一条评论行归一为 ingest_reviews 需要的字典。"""
    body = _pick(row, "review_content", "评论内容", "内容", "content", "review_body", "body")
    if not body:
        return None
    asin = _pick(row, "asin", "ASIN") or asin_fallback
    if not asin:
        return None
    return {
        "source_review_id": _pick(row, "source_review_id", "review_id", "评论ID", "id"),
        "source_name": source_name,
        "asin": str(asin).strip(),
        "parent_asin": _pick(row, "parent_asin", "parent") and str(_pick(row, "parent_asin", "parent")).strip(),
        "review_title": _pick(row, "review_title", "标题", "title"),
        "review_body": str(body),
        "review_rating": _pick(row, "rating", "review_rating", "星级"),
        "review_date": _pick(row, "review_date", "评论时间", "评论日期", "date"),
        "verified_purchase": _pick(row, "verified_purchase"),
        "raw_payload": row if any(k in row for k in ("source_file", "source_row", "content_hash")) else None,
    }


_ASIN_IN_NAME = re.compile(r"([A-Z0-9]{10})")
# 真实父体 ASIN 形态（B0 开头 10 位）：用于挡掉任务号/其它标识被误写成父体 ASIN
_PARENT_ASIN_RE = re.compile(r"B0[A-Z0-9]{8}")


def _asin_from_source_file(source_file: Any) -> str:
    """从输入文件名里解析 ASIN（rag-B0CWLRQKX9.csv → B0CWLRQKX9）；解析不到返回空串。"""
    match = _ASIN_IN_NAME.search(str(source_file or "").upper())
    return match.group(1) if match else ""


def ingest_from_raw_payload(
    db: Session,
    raw_payload_path: Path,
    *,
    job_id: str,
    source_name: str = "review-intelligence",
    embed: bool = True,
    asin_fallback: str = "",
    workspace_id: str | None = None,
) -> dict[str, Any]:
    """从评论分析产物 评论原始数据源.json 入库。"""
    if not raw_payload_path.is_file():
        logger.info("RAG 入库跳过：%s 不存在", raw_payload_path)
        return {"skipped": True, "reason": "raw_payload_missing"}
    payload = json.loads(raw_payload_path.read_text(encoding="utf-8"))
    rows = payload.get("原始评论", []) or []
    normalized: list[dict[str, Any]] = []
    skipped_borrowed = 0
    for row in rows:
        item = _normalize_row(row, source_name=source_name, asin_fallback=asin_fallback)
        if not item:
            continue
        origin = _asin_from_source_file(row.get("source_file"))
        if origin and item.get("asin") and origin != str(item["asin"]).upper():
            # 分析层会把"同一型号/变体"的评论跨 ASIN 借用（竞品间共享规格、父体池路由到子体），
            # 这些行已有自己的归属 ASIN。这里不再重复入库，否则同一条评论会挂到多个 ASIN 下，
            # 让全库统计与检索重复计数。
            skipped_borrowed += 1
            continue
        normalized.append(item)
    if skipped_borrowed:
        logger.info("RAG 入库：跳过跨ASIN借用的评论 %d 条 job=%s", skipped_borrowed, job_id)
    if not normalized:
        return {
            "skipped": True,
            "reason": "only_borrowed_reviews" if skipped_borrowed else "no_parsable_reviews",
            "raw": len(rows),
            "skipped_borrowed_count": skipped_borrowed,
        }
    result = ingest_reviews(
        db,
        normalized,
        source_name=source_name,
        source_version=f"job-{job_id}",
        batch_id=job_id,
        job_id=job_id,
        workspace_id=workspace_id,
        embed=embed,
    )
    db.commit()
    logger.info("RAG 自动入库完成 job=%s raw=%d inserted=%d dup=%d embedded=%d",
                job_id, result.raw_count, result.inserted_count, result.duplicate_count, result.embedded_count)
    return {
        "ingested": True,
        "job_id": job_id,
        "raw_count": result.raw_count,
        "inserted_count": result.inserted_count,
        "duplicate_count": result.duplicate_count,
        "embedded_count": result.embedded_count,
        "skipped_borrowed_count": skipped_borrowed,
    }


def _parse_csv_bytes(data: bytes) -> list[dict[str, Any]]:
    text = data.decode("utf-8-sig", errors="replace")
    reader = csv.DictReader(io.StringIO(text))
    return [dict(r) for r in reader]


def _parse_xlsx_bytes(data: bytes) -> list[dict[str, Any]]:
    from openpyxl import load_workbook
    wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    ws = wb.active
    rows = ws.iter_rows(values_only=True)
    header = [str(h).strip() if h is not None else "" for h in next(rows, [])]
    out: list[dict[str, Any]] = []
    for values in rows:
        out.append({header[i]: values[i] for i in range(len(header)) if i < len(values)})
    return out


# ---- MCP 原始评论行归一化（卖家精灵 MCP 返回的完整字段） ----
def _mcp_pick(row: dict[str, Any], *keys: Any) -> Any:
    for key in keys:
        if key in row and row[key] not in (None, ""):
            return row[key]
    return None


def normalize_mcp_row(row: dict[str, Any], *, asin: str, source_name: str) -> dict[str, Any] | None:
    """把卖家精灵 MCP 返回的一条原始评论行归一为 ingest_reviews 字典。

    原始行字段全量保留进 raw_payload（含图片/视频/国家/认证等 MCP 额外字段）。
    review_body 用内容正文；无正文则跳过。
    """
    body = _mcp_pick(row, "content", "reviewContent", "body", "review_body", "评论内容", "内容", "正文")
    if body is None:
        return None
    rating = _mcp_pick(row, "star", "rating", "score", "星级")
    if isinstance(rating, str):
        rating = rating.strip()
    return {
        "source_review_id": _mcp_pick(row, "reviewId", "review_id", "id", "评论ID"),
        "source_name": source_name,
        "asin": str(asin).upper().strip(),
        "parent_asin": _mcp_pick(row, "父体ASIN", "parentAsin", "parent_asin") or None,
        "review_title": _mcp_pick(row, "title", "reviewTitle", "标题"),
        "review_body": str(body),
        "review_rating": rating if rating not in (None, "") else None,
        "review_date": _mcp_pick(row, "date", "reviewDate", "review_date", "createTime", "评论时间"),
        "verified_purchase": _mcp_pick(row, "verified", "isVerified", "verifiedPurchase"),
        # 作者参与去重键（不同作者的相同文本是两条独立评论）
        "author": _mcp_pick(row, "author", "reviewer", "reviewerName", "作者"),
        # 完整保留 MCP 原始行（含所有额外字段）
        "raw_payload": dict(row),
    }


def ingest_from_mcp_rows(
    db: Session,
    rows: list[dict[str, Any]],
    *,
    asin: str,
    source_name: str = "sellersprite-mcp",
    source_version: str | None = None,
    batch_id: str | None = None,
    workspace_id: str | None = None,
    embed: bool = True,
) -> dict[str, Any]:
    """把卖家精灵 MCP 抓到的完整原始评论行入库 RAG 知识库。

    每一条原始行整体（含图片/视频/国家/认证等全部字段）存进 raw_payload，
    review_body 用评论正文做向量化与检索。去重由 ingest_reviews 保证。
    """
    normalized = [normalize_mcp_row(r, asin=asin, source_name=source_name) for r in rows]
    normalized = [n for n in normalized if n]
    if not normalized:
        return {"skipped": True, "reason": "no_parsable_reviews", "raw": len(rows)}
    result = ingest_reviews(
        db,
        normalized,
        source_name=source_name,
        source_version=source_version,
        batch_id=batch_id or asin,
        workspace_id=workspace_id,
        embed=embed,
    )
    db.commit()
    logger.info("RAG MCP 入库完成 asin=%s raw=%d inserted=%d dup=%d embedded=%d",
                asin, result.raw_count, result.inserted_count, result.duplicate_count, result.embedded_count)
    return {
        "ingested": True,
        "asin": asin,
        "raw_count": result.raw_count,
        "inserted_count": result.inserted_count,
        "duplicate_count": result.duplicate_count,
        "embedded_count": result.embedded_count,
        "error_count": result.error_count,
    }


def ingest_attributed_child_rows(
    db: Session,
    rows: list[dict[str, Any]],
    *,
    parent_asin: str,
    source_name: str = "sellersprite-mcp-attributed",
    source_version: str | None = None,
    workspace_id: str | None = None,
    embed: bool = False,
) -> dict[str, Any]:
    """把"已归属到子 ASIN"的评论按子 ASIN 再记一份索引（父体键那份保留，不改表结构）。

    输入是 route_variant_reviews 的归属输出行（中文列名：内容/标题/评论时间/星级/型号，
    以及 ASIN=子体、父体ASIN=父体）。这里只做列名映射与分组，指纹与去重完全复用
    ``ingest_reviews``，因此同一条评论不会重复写；按子 ASIN 查询也能直接命中，
    后续不会再为已入库的评论重复调用 MCP。
    """
    grouped: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        child = str(row.get("ASIN") or row.get("asin") or "").strip().upper()
        if not child:
            continue
        mapped = dict(row)
        if not _mcp_pick(mapped, "content", "reviewContent", "body", "review_body", "评论内容", "内容"):
            continue
        mapped.setdefault("评论内容", mapped.get("内容") or "")
        # 只在父体值确实是 ASIN 时才写（避免把任务号/其它标识写成父体 ASIN）
        existing_parent = str(mapped.get("父体ASIN") or "").strip().upper()
        if _PARENT_ASIN_RE.fullmatch(existing_parent):
            mapped["父体ASIN"] = existing_parent
        elif _PARENT_ASIN_RE.fullmatch(str(parent_asin or "").strip().upper()):
            mapped["父体ASIN"] = str(parent_asin).strip().upper()
        else:
            mapped.pop("父体ASIN", None)
        grouped.setdefault(child, []).append(mapped)
    result: dict[str, Any] = {"children": {}, "inserted_count": 0, "duplicate_count": 0}
    for child, child_rows in grouped.items():
        child_result = ingest_from_mcp_rows(
            db, child_rows, asin=child, source_name=source_name,
            source_version=source_version, workspace_id=workspace_id, embed=embed,
        )
        result["children"][child] = child_result
        result["inserted_count"] += int(child_result.get("inserted_count") or 0)
        result["duplicate_count"] += int(child_result.get("duplicate_count") or 0)
    return result


def parse_review_file(filename: str, data: bytes) -> list[dict[str, Any]]:
    """解析上传的评论文件（xlsx/csv）为评论行列表。"""
    ext = Path(filename).suffix.lower()
    if ext in (".csv", ".txt"):
        return _parse_csv_bytes(data)
    if ext in (".xlsx", ".xls"):
        return _parse_xlsx_bytes(data)
    raise ValueError("仅支持 .xlsx / .csv 评论文件")


def ingest_from_review_file(
    db: Session,
    *,
    filename: str,
    data: bytes,
    source_name: str,
    source_version: str | None = None,
    asin_fallback: str = "",
    embed: bool = True,
    workspace_id: str | None = None,
) -> dict[str, Any]:
    """从上传的评论文件入库（手动补录入口）。"""
    rows = parse_review_file(filename, data)
    normalized = [_normalize_row(r, source_name=source_name, asin_fallback=asin_fallback) for r in rows]
    normalized = [n for n in normalized if n]
    if not normalized:
        raise ValueError("文件未解析到有效评论（需含 ASIN 和评论内容列）")
    result = ingest_reviews(
        db,
        normalized,
        source_name=source_name,
        source_version=source_version,
        workspace_id=workspace_id,
        embed=embed,
    )
    db.commit()
    return {
        "parsed_rows": len(rows),
        "parsable_rows": len(normalized),
        "inserted_count": result.inserted_count,
        "duplicate_count": result.duplicate_count,
        "embedded_count": result.embedded_count,
        "error_count": result.error_count,
    }
