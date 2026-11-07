from __future__ import annotations

import contextlib
import difflib
import html
import json
import logging
import csv
import hashlib
import io
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterator

try:  # Windows: cross-process lock on checkpoint files shared with the skill executor.
    import msvcrt
except ImportError:  # pragma: no cover - non-Windows
    msvcrt = None  # type: ignore[assignment]

from fastapi import UploadFile

# 模块级 logger：下面两处 except 分支原本直接调 logger.warning，但本模块从未定义 logger，
# 一旦触发就会抛 NameError 把原始异常盖掉（工作簿自检转储清理、Rufus原始问答读取失败）。
logger = logging.getLogger(__name__)


# ============================================================
# 市场调研只读适配层（P0-1）
# 只读取市场调研结果，不修改市场调研模块任何代码
# ============================================================

def list_market_research_jobs(owner_id: int | None = None) -> list[dict[str, Any]]:
    """列出已完成的市场调研任务，供评论分析选择。"""
    try:
        from app.models.market_research import MarketResearchJob
        from app.db.session import SessionLocal
        with SessionLocal() as db:
            query = db.query(MarketResearchJob).filter(
                MarketResearchJob.status == 'completed'
            )
            if owner_id is not None:
                query = query.filter(MarketResearchJob.created_by == owner_id)
            query = query.order_by(MarketResearchJob.created_at.desc()).limit(20)
            jobs = query.all()
            return [{
                'job_id': job.id,
                'product_name': job.product_name,
                'research_type': job.research_type,
                'created_at': job.created_at.isoformat() if job.created_at else None,
                'stage': job.stage,
            } for job in jobs]
    except Exception as exc:
        raise RuntimeError(f'读取市场调研任务失败: {exc}') from exc


def _extract_market_mapping_from_artifact(job: Any) -> tuple[list[str], dict[str, Any]]:
    """从市场调研 XLSX 中提取细分市场与 ASIN 归属。

    市场调研在不同阶段使用不同的产物名：最终报告为 ``xlsx``，
    原始/审核流程分别可能是 ``raw_xlsx``、``cleaned_xlsx`` 或
    ``review_xlsx``。按优先级回退，避免把合法的审核阶段误报为 500。
    """
    from app.services.market_research_artifacts import ensure_artifact

    path = None
    artifact_errors: list[str] = []
    for format_name in ('xlsx', 'cleaned_xlsx', 'review_xlsx', 'raw_xlsx'):
        try:
            path = ensure_artifact(job, format_name)
            break
        except Exception as exc:
            artifact_errors.append(f'{format_name}: {exc}')
    if path is None:
        mirror = _mirror_market_mapping(str(getattr(job, 'id', '') or ''))
        if mirror is not None:
            return mirror
        raise ValueError('市场调研任务没有可读取的 XLSX 产物；' + '；'.join(artifact_errors))
    return _parse_mapping_from_xlsx(path)


def _normalize_segments(segments: Any) -> list[str]:
    """细分下拉只接受字符串列表；兼容历史/上游写入的对象数组格式。"""
    names: list[str] = []
    for item in segments or []:
        if isinstance(item, dict):
            name = str(item.get('segment_name') or item.get('name') or '').strip()
        else:
            name = str(item).strip()
        if name and name not in names:
            names.append(name)
    return names


def _mirror_market_mapping(job_id: str) -> tuple[list[str], dict[str, Any]] | None:
    """本机镜像兜底：从 MARKET_RESEARCH_ARTIFACT_MIRROR_DIR 读取 <job_id>.json 或 <job_id>.xlsx。

    仅当任务记录里没有细分归属、且后端读不到市场调研产物时使用；只读镜像目录，
    不修改市场调研任务记录，也不需要市场调研模块配合输出新字段。
    """
    configured = str(getattr(get_settings(), 'market_research_artifact_mirror_dir', '') or '').strip()
    if not configured or not job_id:
        return None
    root = Path(configured).expanduser()
    if not root.is_dir():
        return None
    json_path = root / f'{job_id}.json'
    if json_path.is_file():
        payload = json.loads(json_path.read_text(encoding='utf-8'))
        mapping = payload.get('asin_segments') or payload.get('ASIN细分归属') or {}
        if isinstance(mapping, dict) and mapping:
            names = _normalize_segments(payload.get('segment_order') or payload.get('segments'))
            if not names:
                names = _normalize_segments([
                    value.get('细分市场') or value.get('segment')
                    for value in mapping.values() if isinstance(value, dict)
                ])
            return [name for name in names if name], mapping
    xlsx_path = root / f'{job_id}.xlsx'
    if xlsx_path.is_file():
        return _parse_mapping_from_xlsx(xlsx_path)
    return None


def _parse_mapping_from_xlsx(path: Path) -> tuple[list[str], dict[str, Any]]:
    try:
        from openpyxl import load_workbook
    except ImportError as exc:
        raise RuntimeError('缺少 openpyxl，无法读取市场调研 XLSX') from exc
    workbook = load_workbook(path, read_only=True, data_only=True)
    mapping: dict[str, Any] = {}
    segments: list[str] = []
    asin_keys = {'asin', '父asin', '父体asin', '子asin', '父体 as in', '父体as in'}
    segment_keys = {'细分市场', '市场细分', 'segment', 'market segment', '市场', '细分市场名称'}
    for sheet in workbook.worksheets:
        rows = list(sheet.iter_rows(values_only=True))
        for header_index, values in enumerate(rows):
            cells = [str(value).strip() if value is not None else '' for value in values]
            lower = [cell.lower() for cell in cells]
            asin_indexes = [i for i, cell in enumerate(lower) if cell.replace(' ', '') in asin_keys]
            segment_indexes = [i for i, cell in enumerate(lower) if cell in {key.lower() for key in segment_keys}]
            if not asin_indexes or not segment_indexes:
                continue
            ai, si = asin_indexes[0], segment_indexes[0]
            for row in rows[header_index + 1:]:
                asin = str(row[ai] or '').strip().upper() if ai < len(row) else ''
                segment = str(row[si] or '').strip() if si < len(row) else ''
                if not re.fullmatch(r'B[0-9A-Z]{9}', asin) or not segment:
                    continue
                mapping[asin] = {'segment': segment, '细分市场': segment}
                if segment not in segments:
                    segments.append(segment)
            break
    if not mapping:
        raise ValueError('市场调研报告中未找到同时包含 ASIN 与细分市场的明细表')
    return segments, mapping


def get_market_segments(market_job_id: str, owner_id: int | None = None) -> dict[str, Any]:
    """读取市场调研任务的细分市场和 ASIN 列表。"""
    try:
        from app.models.market_research import MarketResearchJob
        from app.db.session import SessionLocal
        with SessionLocal() as db:
            query = db.query(MarketResearchJob).filter(
                MarketResearchJob.id == market_job_id,
                MarketResearchJob.status == 'completed'
            )
            if owner_id is not None:
                query = query.filter(MarketResearchJob.created_by == owner_id)
            job = query.first()
            if not job:
                raise ValueError('市场调研任务不存在或未完成')
            result = job.result_json or {}
            # 从结果里提取细分市场和 ASIN 列表
            segments = result.get('segments') or result.get('细分市场') or []
            asin_mapping = result.get('asin_segments') or result.get('ASIN细分归属') or {}
            if not segments or not asin_mapping:
                segments, asin_mapping = _extract_market_mapping_from_artifact(job)
            return {
                'job_id': job.id,
                'product_name': job.product_name,
                'segments': _normalize_segments(segments),
                'asin_mapping': asin_mapping,
                'report_version': job.skill_version or 'v1',
            }
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError(f'读取市场调研结果失败: {exc}') from exc


def get_segment_asins(market_job_id: str, segment_name: str, owner_id: int | None = None, top_n: int | None = None) -> list[dict[str, Any]]:
    """读取某个细分市场的 ASIN 列表。top_n 不为空时按窗口销售额降序取前 N 个。"""
    market = get_market_segments(market_job_id, owner_id=owner_id)
    asin_mapping = market.get('asin_mapping') or {}
    asins = []
    for asin, info in asin_mapping.items():
        if isinstance(info, dict):
            seg = info.get('细分市场') or info.get('segment') or ''
        else:
            seg = str(info)
        if segment_name in seg or seg in segment_name:
            role = 'product' if isinstance(info, dict) and info.get('is_product') else 'normal'
            # 提取销售额用于排序
            sales = 0
            if isinstance(info, dict):
                sales_str = str(info.get('窗口销售额(USD)') or info.get('近12个月销售额(USD)') or '').replace('$', '').replace(',', '')
                try:
                    sales = float(sales_str)
                except:
                    sales = 0
            asins.append({
                'asin': asin,
                'role': role,
                'attributes': info if isinstance(info, dict) else {},
                'single_asin': bool(isinstance(info, dict) and (info.get('single_asin') or info.get('is_single_asin'))),
                '_sales': sales,
            })
    # 按销售额降序
    asins.sort(key=lambda x: x['_sales'], reverse=True)
    if top_n and top_n > 0:
        asins = asins[:top_n]
    # 删除内部排序字段
    for item in asins:
        del item['_sales']
    return asins


def _confidence_number(value: Any) -> float:
    """将数值或业务置信度文案统一为排序分，避免报告阶段转换异常。"""
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value or '').strip().lower()
    if not text:
        return 0.0
    for token, score in (("高", 0.95), ("high", 0.95), ("中", 0.8), ("medium", 0.8), ("低", 0.5), ("low", 0.5)):
        if token in text:
            return score
    try:
        return float(text.rstrip('%')) / (100 if text.endswith('%') else 1)
    except ValueError:
        return 0.0


def refresh_single_asin_cache(job_id: str, asin: str) -> dict[str, Any]:
    """P2-1: 刷新单个 ASIN 的评论缓存（不全量清空）。"""
    directory = _job_dir(job_id)
    cache_dir = directory / "cache"
    if not cache_dir.is_dir():
        raise ValueError("缓存目录不存在")
    # 找到该 ASIN 的缓存文件并删除
    removed = []
    for file in cache_dir.glob(f"*{asin.upper()}*"):
        file.unlink()
        removed.append(file.name)
    return {"removed_count": len(removed), "files": removed}


from app.core.config import get_settings
from app.integrations import review_cos as review_cos_store
from app.integrations.hermes_agent import get_alex_acquisition_run, parse_alex_acquisition_run, probe_alex_gateway, recover_alex_acquisition_answer, request_alex_question_plan, request_review_rescue, request_review_stage_supervision, start_alex_acquisition_run, stop_alex_acquisition_run
from app.integrations.sellersprite_mcp import REVIEW_PAGE_SIZE, SellerSpriteMCP, extract_rows, extract_total, normalize_review_date, normalize_variant, normalize_sales_trend
from app.integrations.xydc_mcp import XydcMCP, extract_category_context, extract_child_asins, extract_keyword_terms, provider_error_message, wrap_keyword_payload, wrap_product_payload
from app.schemas.review_intelligence import ReviewJobOptions
from app.services.review_intelligence.alex_auto_state import plan_state as _build_alex_plan_state
from app.services.review_intelligence.alex_auto_state import prepare_restart as _prepare_alex_restart
from app.services.review_intelligence.alex_auto_state import prepare_resume as _prepare_alex_resume
from app.services.review_intelligence.alex_auto_state import public_state as _alex_state_public
from app.services.review_intelligence.runtime_policy import queue_lane as _queue_lane
from app.services.review_intelligence.runtime_policy import runtime_scheduling as _runtime_scheduling
from app.services.review_agent_dispatcher import AgentTaskRequest, DispatchHandle, create_agent_dispatcher


_DOWNLOADS = {
    "report_xlsx": ("评论分析业务报告.xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
    "raw_xlsx": ("评论原始数据.xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
    "markdown": ("评论分析总结.md", "text/markdown; charset=utf-8"),
    "json": ("评论分析结构化结果.json", "application/json"),  # 后端内部生成用，前端不显示下载
    "qa_xlsx": ("Rufus与Alex需求洞察.xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
    "hermes_diagnostic": ("Hermes故障诊断.json", "application/json"),
    "hermes_patch_advice": ("Hermes补丁建议.md", "text/markdown; charset=utf-8"),
}

# 前端不显示的下载项（后端内部生成用）
_HIDDEN_DOWNLOADS = {"json"}

_QUEUE_THREAD: threading.Thread | None = None
_QUEUE_START_LOCK = threading.Lock()
_FILE_LOCKS: defaultdict[str, threading.RLock] = defaultdict(threading.RLock)
_ALEX_AUTO_THREADS: dict[str, threading.Thread] = {}
_ALEX_AUTO_LOCK = threading.Lock()
_ALEX_AUTO_GATE = threading.Semaphore(1)
# 单通道排队：本机同一时间只能跑一个 Rufus/Alex 采集（共用一个浏览器会话）。
# 等待者按先来后到排在这里，位置会写进状态消息，让第二个用户看到"排队中"而不是以为卡死。
_ALEX_AUTO_WAITING: list[str] = []
# 当前真正占着浏览器通道的任务（用于算"前面还有几个"）
_ALEX_AUTO_HOLDER: str | None = None


class JobPausedError(RuntimeError):
    """Control-flow signal for a user-requested checkpoint-safe pause."""


class JobAbandonedError(RuntimeError):
    """Control-flow signal for a user-requested permanent stop."""


_SECRET_QUERY_VALUE = re.compile(
    r"(?i)([?&](?:secret-key|mcp_token|access_token|api_key|token)=)[^&\s]+"
)


def _safe_error_message(error: object, limit: int = 3000) -> str:
    """Keep operational errors useful without persisting URL credentials.

    异常会附上最后一个栈帧（文件:行号 in 函数），失败时能直接定位代码位置而不只是一句话。
    """
    text = _SECRET_QUERY_VALUE.sub(r"\1[REDACTED]", str(error))
    if isinstance(error, BaseException) and error.__traceback__ is not None:
        import traceback as _traceback
        frames = _traceback.extract_tb(error.__traceback__)
        if frames:
            last = frames[-1]
            text = f"{text}（{last.filename}:{last.lineno} in {last.name}）"
    return text[:limit]


def _write_hermes_incident(
    job_id: str,
    *,
    status: dict[str, Any],
    options: ReviewJobOptions,
    issues: list[str],
    decision: dict[str, Any] | None,
    reason: str,
) -> None:
    """Persist a redacted, non-executable defect record for developers."""
    directory = _job_dir(job_id)
    metrics = dict(status.get("metrics", {}))
    safe_error = _safe_error_message(status.get("error") or reason, 1200)
    diagnostic = {
        "contract": "review-intelligence-hermes-incident-v1",
        "job_id": job_id,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "status": str(status.get("status") or "failed"),
        "failure_stage": str(metrics.get("failure_stage") or status.get("stage") or "unknown"),
        "failure_class": str((decision or {}).get("failure_class") or "unclassified")[:80],
        "suspected_component": str((decision or {}).get("suspected_component") or "待开发人员确认")[:160],
        "error_summary": safe_error,
        "issues": [_safe_error_message(item, 300) for item in issues[:20]],
        "model_choice": options.model_choice,
        "runtime": {
            "batch_size": options.max_reviews_per_batch,
            "concurrency": options.concurrency,
            "rescue_attempts": int(metrics.get("hermes_rescue_attempts") or 0),
            "safe_mode": bool(metrics.get("consolidation_safe_mode")),
        },
        "checkpoint_available": (directory / "skill-workspace" / "runs").is_dir(),
        "review_cache_available": (directory / "mcp-stream").is_dir() or options.source_mode == "xlsx",
        "hermes_decision": decision or {"action": "stop", "reason": reason},
        "source_modified": False,
    }
    _write_json(directory / "Hermes故障诊断.json", diagnostic)
    patch_summary = str((decision or {}).get("patch_summary") or "根据错误摘要检查对应组件的输入输出契约；不得直接在生产任务中热修改源码。")
    reproduction = str((decision or {}).get("reproduction_hint") or "使用该任务保留的缓存与检查点，在隔离环境复现失败阶段。")
    verification = str((decision or {}).get("verification_plan") or "增加针对该错误结构的回归测试；运行核心测试；使用缓存从断点验证，不重新调用 MCP。")
    markdown = "\n".join([
        "# Hermes 补丁建议（未执行）", "",
        "> 本文件仅用于开发排查。Hermes 未修改源码、未切换模型、未跳过评论。", "",
        f"- 任务编号：`{job_id}`",
        f"- 失败阶段：`{diagnostic['failure_stage']}`",
        f"- 错误分类：{diagnostic['failure_class']}",
        f"- 疑似组件：{diagnostic['suspected_component']}",
        f"- 脱敏错误摘要：{safe_error}", "",
        "## 建议修改", "", patch_summary, "",
        "## 复现线索", "", reproduction, "",
        "## 验证清单", "", verification, "",
        "## 权限边界", "",
        "该建议不会自动应用。请由开发人员审查后在隔离分支修改，并在测试通过后人工发布。", "",
    ])
    (directory / "Hermes补丁建议.md").write_text(markdown, encoding="utf-8")
    current = get_job(job_id) or status
    downloads = dict(current.get("downloads", {}))
    for kind in ("hermes_diagnostic", "hermes_patch_advice"):
        downloads[kind] = f"/api/v1/review-intelligence/jobs/{job_id}/downloads/{kind}"
    updated_metrics = dict(current.get("metrics", {}))
    updated_metrics.update({
        "hermes_incident_recorded": True,
        "hermes_incident_files": ["Hermes故障诊断.json", "Hermes补丁建议.md"],
    })
    _update(job_id, downloads=downloads, metrics=updated_metrics)


def _root() -> Path:
    path = Path(get_settings().review_intelligence_workspace).resolve()
    path.mkdir(parents=True, exist_ok=True)
    return path


def _job_dir(job_id: str) -> Path:
    if not job_id or any(char not in "0123456789abcdef-" for char in job_id.lower()):
        raise ValueError("非法任务编号")
    return _root() / "jobs" / job_id


def _mcp_cache_dir(options: ReviewJobOptions, asin: str) -> Path:
    identity = {
        "source": "sellersprite-review-v2",
        "marketplace": options.marketplace,
        "asin": asin.upper(),
        "max_reviews": options.max_reviews_per_asin,
    }
    digest = hashlib.sha256(
        json.dumps(identity, ensure_ascii=False, sort_keys=True).encode("utf-8")
    ).hexdigest()
    return _root() / "mcp-cache" / digest


def _reusable_mcp_cache(options: ReviewJobOptions, asin: str) -> Path | None:
    """Find a complete raw-review cache independent of local time filtering."""
    canonical = _mcp_cache_dir(options, asin)
    candidates = [canonical]
    cache_root = _root() / "mcp-cache"
    if cache_root.is_dir():
        candidates.extend(
            path.parent for path in cache_root.glob("*/metadata.json")
            if path.parent != canonical
        )
    ranked: list[tuple[float, Path]] = []
    for cache in candidates:
        metadata_path = cache / "metadata.json"
        cached_csv = cache / "reviews.csv"
        if not metadata_path.is_file() or not cached_csv.is_file():
            continue
        try:
            metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
            created_at = datetime.fromisoformat(str(metadata["created_at"]).replace("Z", "+00:00"))
        except (OSError, KeyError, ValueError, TypeError, json.JSONDecodeError):
            continue
        if str(metadata.get("asin", "")).upper() != asin.upper():
            continue
        if str(metadata.get("marketplace", "")).upper() != options.marketplace.upper():
            continue
        age_hours = (datetime.now(timezone.utc) - created_at.astimezone(timezone.utc)).total_seconds() / 3600
        if age_hours > options.cache_ttl_hours:
            continue
        cached_rows = _csv_data_row_count(cached_csv)
        if cached_rows == 0:
            continue
        checkpoint_path = cache / "stream" / "checkpoint.json"
        checkpoint: dict[str, Any] = {}
        if checkpoint_path.is_file():
            try:
                checkpoint = _read_json(checkpoint_path)
            except (OSError, json.JSONDecodeError, TypeError):
                continue
            if checkpoint.get("completed") is not True or checkpoint.get("accepted_partial"):
                continue
        elif cached_rows < options.max_reviews_per_asin:
            # A short cache without a completion checkpoint may be a paused crawl.
            continue
        total_available = checkpoint.get("total_available")
        if isinstance(total_available, int) and _review_fetch_incomplete(
            row_count=cached_rows, total_available=total_available,
            limit=options.max_reviews_per_asin,
        ):
            continue
        captured_limit = int(metadata.get("max_reviews") or 0)
        if (
            cached_rows < options.max_reviews_per_asin
            and not isinstance(total_available, int)
            and captured_limit < options.max_reviews_per_asin
        ):
            continue
        ranked.append((created_at.timestamp(), cache))
    return max(ranked, default=(0.0, None), key=lambda item: item[0])[1]


def _sales_cache_dir(options: ReviewJobOptions, asin: str) -> Path:
    # 缓存键不含 months：缓存原始 payload 全量，取值时再截断，不同月份参数共享同一份缓存
    identity = {"source": "sales-trend-v1", "marketplace": options.marketplace, "asin": asin.upper()}
    digest = hashlib.sha256(json.dumps(identity, sort_keys=True).encode("utf-8")).hexdigest()
    return _root() / "sales-cache" / digest


def _xydc_cache_file(options: ReviewJobOptions, tool: str, identity: dict[str, Any]) -> Path:
    cache_identity = {
        "source": "xydc-v1", "tool": tool,
        "marketplace": options.marketplace.upper(), **identity,
    }
    digest = hashlib.sha256(
        json.dumps(cache_identity, ensure_ascii=False, sort_keys=True).encode("utf-8")
    ).hexdigest()
    return _root() / "xydc-cache" / tool / f"{digest}.json"


def _payload_has_meaningful_data(value: Any) -> bool:
    if isinstance(value, list):
        return any(_payload_has_meaningful_data(item) for item in value)
    if isinstance(value, dict):
        metadata = {"status", "code", "message", "cost_credits", "success"}
        return any(
            key not in metadata and _payload_has_meaningful_data(item)
            for key, item in value.items()
        )
    return value not in (None, "", False)


def _xydc_cached_call(
    options: ReviewJobOptions, tool: str, identity: dict[str, Any], fetch: Any,
) -> tuple[Any, bool]:
    cache = _xydc_cache_file(options, tool, identity)
    # 西柚数据为月度统计，缓存下限 30 天；refresh 模式才强制重调
    if options.cache_mode == "prefer" and _fresh_cache(cache, max(options.cache_ttl_hours, _SALES_TREND_TTL_HOURS)):
        stored = json.loads(cache.read_text(encoding="utf-8"))
        payload = stored.get("payload")
        if not provider_error_message(payload) and _payload_has_meaningful_data(payload):
            return payload, True
    payload = fetch()
    if not provider_error_message(payload) and _payload_has_meaningful_data(payload):
        _write_json(cache, {
            "source": "西柚 MCP", "tool": tool, "identity": identity,
            "created_at": datetime.now(timezone.utc).isoformat(), "payload": payload,
        })
    return payload, False


def _fresh_cache(path: Path, ttl_hours: int) -> bool:
    if not path.is_file():
        return False
    age_hours = (time.time() - path.stat().st_mtime) / 3600
    return age_hours <= ttl_hours


def _review_probe_fingerprint(row: dict[str, Any]) -> str:
    review_id = next((str(row.get(key)).strip() for key in ("reviewId", "review_id", "id") if row.get(key)), "")
    if review_id:
        return f"id:{review_id}"
    parts = [
        str(next((row.get(key) for key in ("content", "reviewContent", "body") if row.get(key)), "")).strip().lower(),
        str(next((row.get(key) for key in ("date", "reviewDate", "review_date", "createTime") if row.get(key)), "")).strip(),
        str(next((row.get(key) for key in ("star", "rating", "score") if row.get(key) not in (None, "")), "")).strip(),
    ]
    return "row:" + hashlib.sha256("\x1f".join(parts).encode("utf-8")).hexdigest()



def _normalize_attribute_value(k: str, v):
    """归一化属性值：把 12.0英寸 / 12" / 12inches 统一成 12英寸，避免同类属性拆成两个选项。"""
    if not v: return v
    s = str(v).strip()
    s = re.sub(r'(\d+(?:\.\d+)?)\s*(?:inches?|in\.?|"|英寸|寸)\b', lambda m: f"{float(m.group(1)):g}英寸", s, flags=re.I)
    s = re.sub(r'(\d+(?:\.\d+)?)\s*(?:centimeters?|cm|厘米)', lambda m: f"{float(m.group(1)):g}厘米", s, flags=re.I)
    s = re.sub(r'(\d+(?:\.\d+)?)\s*(?:millimeters?|mm|毫米)', lambda m: f"{float(m.group(1)):g}毫米", s, flags=re.I)
    s = re.sub(r'(\d+)\s*(?:pack|pcs?|pieces?|count|件装|件)', lambda m: f"{m.group(1)}件", s, flags=re.I)
    return s.strip()


def _merge_variant_attributes(
    xydc_variant: dict[str, Any],
    xydc_detail: dict[str, Any],
    title: str,
    manual: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], str, str]:
    """P0: 变体属性分层优先级：人工确认 > 西柚变体 > 西柚详情 > 标题解析。
    返回：(attributes, source, confidence)
    """
    attributes: dict[str, Any] = {}
    sources: list[str] = []
    confidences: list[str] = []

    # 1. 西柚变体接口（最高优先级，除人工外）
    if isinstance(xydc_variant, dict):
        for k, v in xydc_variant.items():
            if v and str(v).strip():
                attributes[k] = _normalize_attribute_value(k, v)
                sources.append("西柚变体字段")
                confidences.append("高")

    # 2. 西柚商品详情（补充变体里没有的）
    if isinstance(xydc_detail, dict):
        for k, v in xydc_detail.items():
            if v and str(v).strip() and k not in attributes:
                attributes[k] = _normalize_attribute_value(k, v)
                sources.append("西柚商品详情")
                confidences.append("高")

    # 3. 商品标题大模型提取（补充详情里没有的，跨品类通用）
    # 注意：这里不写死品类关键词，真正提取交给大模型在调用时处理，
    # 这里只标记如果后续需要大模型提取，来源是"商品标题大模型提取"
    # 实际提取逻辑在 job 流程中批量调用模型完成，这里只保留占位标记

    # 4. 人工确认（最高优先级，覆盖前面所有）
    if isinstance(manual, dict):
        for k, v in manual.items():
            if v and str(v).strip():
                attributes[k] = _normalize_attribute_value(k, v)
                sources.append("人工确认")
                confidences.append("高")

    if not attributes:
        return {}, "未识别", "低（风险提示）"

    # 确定主要来源和置信度
    if "人工确认" in sources:
        main_source = "人工确认"
        main_confidence = "高"
    elif "西柚变体字段" in sources:
        main_source = "西柚变体字段"
        main_confidence = "高"
    elif "西柚商品详情" in sources:
        main_source = "西柚商品详情"
        main_confidence = "高"
    elif "商品标题补充" in sources:
        main_source = "商品标题补充"
        main_confidence = "中（待确认）"
    else:
        main_source = "未识别"
        main_confidence = "低（风险提示）"

    return attributes, main_source, main_confidence


def _classify_variant_review_samples(samples: dict[str, list[dict[str, Any]]]) -> tuple[str, dict[str, Any]]:
    """Classify child endpoints conservatively as independent or parent-shared."""
    populated = {asin: {_review_probe_fingerprint(row) for row in rows} for asin, rows in samples.items() if rows}
    metrics: dict[str, Any] = {
        "sampled_children": len(samples),
        "populated_children": len(populated),
        "sample_rows": sum(len(rows) for rows in samples.values()),
    }
    if len(populated) < 2:
        return "parent_route", {**metrics, "reason": "insufficient_child_samples"}
    sets = list(populated.values())
    overlaps: list[float] = []
    for left_index, left in enumerate(sets):
        for right in sets[left_index + 1:]:
            union = left | right
            overlaps.append(len(left & right) / len(union) if union else 1.0)
    total_rows = sum(len(values) for values in sets)
    distinct_ratio = len(set().union(*sets)) / total_rows if total_rows else 0.0
    max_overlap = max(overlaps, default=0.0)
    metrics.update({"distinct_ratio": round(distinct_ratio, 4), "max_pair_overlap": round(max_overlap, 4)})
    if max_overlap >= 0.5 or distinct_ratio <= 0.65:
        return "parent_route", {**metrics, "reason": "shared_parent_review_pool"}
    if max_overlap <= 0.05 and distinct_ratio >= 0.9:
        return "child_direct", {**metrics, "reason": "independent_child_review_pools"}
    return "parent_route", {**metrics, "reason": "ambiguous_probe_fallback"}


def _variant_probe_cache_file(options: ReviewJobOptions, parent: str, children: list[str]) -> Path:
    identity = {
        "source": "sellersprite-variant-probe-v1", "marketplace": options.marketplace.upper(),
        "parent": parent.upper(), "children": sorted(child.upper() for child in children),
    }
    digest = hashlib.sha256(json.dumps(identity, sort_keys=True).encode("utf-8")).hexdigest()
    return _root() / "variant-probe-cache" / f"{digest}.json"


def _detect_variant_fetch_strategy(
    job_id: str, options: ReviewJobOptions, client: SellerSpriteMCP,
    parent: str, children: list[str],
) -> tuple[str, dict[str, Any]]:
    if len(children) <= 1:
        return "child_direct", {"reason": "single_child", "sampled_children": len(children), "mcp_requests": 0}
    cache = _variant_probe_cache_file(options, parent, children)
    if options.cache_mode == "prefer" and _fresh_cache(cache, options.cache_ttl_hours):
        stored = json.loads(cache.read_text(encoding="utf-8"))
        return str(stored.get("strategy") or "parent_route"), {**stored.get("metrics", {}), "cache_hit": True, "mcp_requests": 0}
    sampled_children = children[: min(3, len(children))]
    samples: dict[str, list[dict[str, Any]]] = {}
    request_start = client.request_count
    probe_dir = _job_dir(job_id) / "mcp-probe" / parent.upper()
    probe_dir.mkdir(parents=True, exist_ok=True)
    minimum_interval = 60.0 / options.mcp_requests_per_minute
    last_request_at = 0.0
    for child in sampled_children:
        wait_seconds = minimum_interval - (time.monotonic() - last_request_at)
        if wait_seconds > 0:
            time.sleep(wait_seconds)
        payload = client.call_tool("review", {
            "asin": child, "marketplace": options.marketplace,
            "page": 1, "size": REVIEW_PAGE_SIZE,
        })
        last_request_at = time.monotonic()
        samples[child.upper()] = extract_rows(payload)
        _write_json(probe_dir / f"{child.upper()}.json", {"page": 1, "payload": payload})
    strategy, metrics = _classify_variant_review_samples(samples)
    metrics.update({"cache_hit": False, "mcp_requests": client.request_count - request_start})
    _write_json(cache, {
        "parent": parent.upper(), "children": children, "strategy": strategy,
        "metrics": metrics, "created_at": datetime.now(timezone.utc).isoformat(),
    })
    if strategy == "child_direct":
        for child in sampled_children:
            probe_path = probe_dir / f"{child.upper()}.json"
            record = json.loads(probe_path.read_text(encoding="utf-8"))
            payload = record["payload"]
            rows = extract_rows(payload)
            stream_dir = _job_dir(job_id) / "mcp-stream" / child.upper()
            stream_dir.mkdir(parents=True, exist_ok=True)
            (stream_dir / "reviews.ndjson").write_text(
                json.dumps({"page": 1, "row_count": len(rows), "payload": payload}, ensure_ascii=False, separators=(",", ":")) + "\n",
                encoding="utf-8",
            )
            _write_json(stream_dir / "checkpoint.json", {
                "asin": child.upper(), "last_page": 1, "rows": len(rows),
                "total_available": extract_total(payload), "completed": False,
                "probe_seeded": True, "updated_at": datetime.now(timezone.utc).isoformat(),
            })
    return strategy, metrics


def _pick_field(row: dict[str, Any], *keys: str) -> Any:
    for key in keys:
        value = row.get(key)
        if value not in (None, ""):
            return value
    return None


def _media_text(value: Any, url_key: str) -> str:
    items = value if isinstance(value, list) else ([value] if value else [])
    urls: list[str] = []
    for item in items:
        url = (item.get(url_key) or item.get("url") or item.get("src")) if isinstance(item, dict) else item
        if url:
            urls.append(str(url))
    return " | ".join(urls)


def _media_count(value: Any) -> int:
    if isinstance(value, list):
        return len(value)
    return 1 if value else 0


def _vector_store_review_rows(asin: str) -> list[Any] | None:
    """按 ASIN 从向量库取该 ASIN 的全部评论；库不可用时返回 None（调用方走 MCP）。"""
    try:
        from app.db.rag_session import SessionLocal as _rag_sl
        from app.services.review_rag.search import list_reviews_by_asin as _rag_list
    except Exception:  # noqa: BLE001  RAG 代码不可用 → 完全走 MCP
        return None
    try:
        db = _rag_sl()
        try:
            return list(_rag_list(db, asin=asin.upper(), workspace_id=None))
        finally:
            db.close()
    except Exception as exc:  # noqa: BLE001  向量库不可用不阻断抓取
        import logging as _lg
        _lg.getLogger("review_rag").warning("向量库读取失败（改走 MCP）asin=%s: %s", asin, exc)
        return None


def _cached_crawl_unique_rows(options: ReviewJobOptions, asin: str) -> int | None:
    """上一次成功抓取该 ASIN 时、去重后可入库的条数（用于判断库里是否已经够）。"""
    cache = _reusable_mcp_cache(options, asin)
    if cache is None:
        return None
    csv_path = cache / "reviews.csv"
    if _csv_data_row_count(csv_path) == 0:
        return None
    seen: set[tuple[str, str, str, str]] = set()
    with csv_path.open("r", newline="", encoding="utf-8-sig") as stream:
        for row in csv.DictReader(stream):
            seen.add((
                str(row.get("标题") or "").strip(), str(row.get("内容") or "").strip(),
                str(row.get("评论时间") or "").strip(), str(row.get("星级") or "").strip(),
            ))
    return len(seen) or None


def _mcp_latest_review_date(client: Any, options: ReviewJobOptions, asin: str) -> Any:
    """Probe only the first MCP review page and return its newest review date."""
    if client is None:
        return None
    try:
        payload = client.call_tool(
            "review",
            {"asin": asin, "marketplace": options.marketplace, "page": 1, "size": REVIEW_PAGE_SIZE},
        )
    except Exception as exc:  # noqa: BLE001 探针失败时保守回退到 RAG
        logger.warning("MCP 最新评论探针失败 asin=%s: %s", asin, exc)
        return None
    dates = []
    for row in extract_rows(payload):
        raw_date = next(
            (row.get(key) for key in ("date", "reviewDate", "review_date", "createTime") if row.get(key)),
            None,
        )
        normalized = normalize_review_date(raw_date)
        if not normalized:
            continue
        try:
            dates.append(datetime.fromisoformat(normalized).date())
        except ValueError:
            continue
    return max(dates, default=None)


def _restore_vector_store_cache(
    job_id: str, options: ReviewJobOptions, asins: list[str] | None = None,
) -> list[dict[str, Any]]:
    """把向量库当作评论缓存：用 RAG 最新评论日期与 MCP 第一页最新评论日期比较。"""
    if options.cache_mode == "refresh":
        return []
    if not getattr(get_settings(), "review_rag_prefer_vector_store", False):
        return []
    directory = _job_dir(job_id)
    probe_client = None
    probe_attempted = False

    def get_probe_client():
        nonlocal probe_client, probe_attempted
        if probe_attempted:
            return probe_client
        probe_attempted = True
        if get_settings().sellersprite_mcp_url:
            try:
                probe_client = SellerSpriteMCP(
                    get_settings().sellersprite_mcp_url,
                    min(30, options.timeout_seconds),
                    1,
                    options.mcp_requests_per_minute,
                )
            except Exception as exc:  # noqa: BLE001 探测失败仍可使用 RAG
                logger.warning("RAG 最新评论探针初始化失败: %s", exc)
        return probe_client
    hits: list[dict[str, Any]] = []
    for asin in asins or [options.product_asin, *options.competitor_asins]:
        asin = asin.upper()
        target_csv = directory / "inputs" / f"mcp-{asin}.csv"
        if (
            _csv_data_row_count(target_csv) > 0
            and not _mcp_review_crawl_needs_repair(directory, [asin], options.max_reviews_per_asin)
        ):
            continue  # 文件缓存或本次已抓到的数据已就绪
        rows = _vector_store_review_rows(asin)
        if not rows:
            continue
        rag_latest = max(
            (row.review_date for row in rows if row.review_date is not None),
            default=None,
        )
        mcp_latest = _mcp_latest_review_date(get_probe_client(), options, asin)
        incremental_since = None
        if mcp_latest is not None and (rag_latest is None or mcp_latest > rag_latest):
            # MCP 有更新的评论：保留 RAG 全量，只补抓比 rag_latest 更新的部分
            incremental_since = rag_latest.isoformat() if rag_latest else None
        expected = _cached_crawl_unique_rows(options, asin)
        if expected is not None and len(rows) < expected:
            continue  # 库里比上次实抓的更少 → 仍走 MCP 补齐
        if expected is None:
            floor = int(getattr(get_settings(), "review_rag_cache_min_rows", 0) or 0)
            if len(rows) < floor:
                continue  # 没有历史抓取记录、库里只有零星几条 → 交给 MCP 补齐
        target_csv.parent.mkdir(parents=True, exist_ok=True)
        raw_rows: list[dict[str, Any]] = []
        with target_csv.open("w", newline="", encoding="utf-8-sig") as stream:
            writer = csv.DictWriter(stream, fieldnames=[
                "ASIN", "评论ID", "评论时间", "星级", "标题", "内容", "型号",
                "图片链接", "视频链接", "图片数量", "视频数量", "来源",
            ])
            writer.writeheader()
            for row in rows:
                payload = dict(row.raw_payload) if isinstance(row.raw_payload, dict) else {}
                raw_rows.append(payload or {"content": row.review_body})
                images = payload.get("images") or payload.get("image")
                videos = payload.get("videos") or payload.get("video")
                if hasattr(row.review_date, "isoformat"):
                    review_date = row.review_date.isoformat()
                else:
                    review_date = str(row.review_date) if row.review_date else ""
                writer.writerow({
                    "ASIN": asin,
                    "评论ID": row.source_review_id or "",
                    "评论时间": review_date or normalize_review_date(
                        payload.get("date") or payload.get("reviewDate") or payload.get("createTime")
                    ),
                    "星级": "" if row.review_rating is None else str(row.review_rating),
                    "标题": row.review_title or "",
                    "内容": row.review_body or "",
                    "型号": normalize_variant(_pick_field(payload, "variation", "variant", "style", "skus")),
                    "图片链接": _media_text(images, "url"),
                    "视频链接": _media_text(videos, "url"),
                    "图片数量": _media_count(images),
                    "视频数量": _media_count(videos),
                    "来源": "vector-store",
                })
        _write_json(directory / "mcp-raw" / f"{asin}.json", {"asin": asin, "source": "vector-store", "rows": raw_rows})
        stream_dir = directory / "mcp-stream" / asin
        stream_dir.mkdir(parents=True, exist_ok=True)
        (stream_dir / "reviews.ndjson").write_text(
            json.dumps(
                {"page": 1, "payload": {"data": {"page": 1, "total": len(raw_rows), "items": raw_rows}}},
                ensure_ascii=False,
            ) + "\n",
            encoding="utf-8",
        )
        _write_json(stream_dir / "checkpoint.json", {
            "asin": asin, "last_page": 1, "rows": len(raw_rows),
            "total_available": len(raw_rows), "completed": True, "source": "vector-store",
        })
        hits.append({
            "asin": asin, "source": "vector-store",
            "review_rows": len(rows), "expected_rows": expected,
            "incremental_since": incremental_since,
            "mcp_latest": mcp_latest.isoformat() if mcp_latest else None,
        })
    return hits


def _restore_mcp_cache(job_id: str, options: ReviewJobOptions, asins: list[str] | None = None) -> list[dict[str, Any]]:
    if options.cache_mode == "refresh":
        return []
    directory = _job_dir(job_id)
    hits: list[dict[str, Any]] = []
    for asin in asins or [options.product_asin, *options.competitor_asins]:
        cache = _reusable_mcp_cache(options, asin)
        if cache is None:
            continue
        metadata_path = cache / "metadata.json"
        cached_csv = cache / "reviews.csv"
        cached_rows = _csv_data_row_count(cached_csv)
        cached_stream = cache / "stream"
        cached_total: int | None = None
        cached_checkpoint = cached_stream / "checkpoint.json"
        if cached_checkpoint.is_file():
            checkpoint = json.loads(cached_checkpoint.read_text(encoding="utf-8"))
            if checkpoint.get("completed") is False:
                continue
            value = checkpoint.get("total_available")
            if isinstance(value, int):
                cached_total = value
        cached_ndjson = cached_stream / "reviews.ndjson"
        if cached_ndjson.is_file():
            for line in cached_ndjson.read_text(encoding="utf-8").splitlines():
                if not line.strip():
                    continue
                record = json.loads(line)
                payload = record.get("payload", record) if isinstance(record, dict) else record
                value = extract_total(payload)
                if value is not None:
                    cached_total = value
        if _review_fetch_incomplete(
            row_count=cached_rows, total_available=cached_total,
            limit=options.max_reviews_per_asin,
        ):
            continue
        metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
        created_at = datetime.fromisoformat(str(metadata["created_at"]).replace("Z", "+00:00"))
        age_hours = (datetime.now(timezone.utc) - created_at.astimezone(timezone.utc)).total_seconds() / 3600
        target_csv = directory / "inputs" / f"mcp-{asin.upper()}.csv"
        if _csv_data_row_count(target_csv) > cached_rows:
            continue
        target_csv.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(cached_csv, target_csv)
        raw_target = directory / "mcp-raw"
        for source in (cache / "raw").glob("*.json") if (cache / "raw").is_dir() else []:
            raw_target.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, raw_target / source.name)
        if cached_stream.is_dir():
            stream_target = directory / "mcp-stream" / asin.upper()
            stream_target.mkdir(parents=True, exist_ok=True)
            for source in cached_stream.iterdir():
                if source.is_file():
                    shutil.copy2(source, stream_target / source.name)
        hits.append({"asin": asin.upper(), "source_job_id": metadata.get("source_job_id"), "age_hours": round(age_hours, 2)})
    if hits:
        _write_json(directory / "cache-usage.json", {"cache_hits": hits, "new_mcp_requests": 0})
    return hits


def _publish_mcp_cache(job_id: str, options: ReviewJobOptions, asins: list[str] | None = None) -> None:
    directory = _job_dir(job_id)
    request_count_path = directory / "mcp-request-count.txt"
    request_count = int(request_count_path.read_text(encoding="utf-8")) if request_count_path.is_file() else 0
    for asin in asins or [options.product_asin, *options.competitor_asins]:
        source_csv = directory / "inputs" / f"mcp-{asin.upper()}.csv"
        checkpoint_path = directory / "mcp-stream" / asin.upper() / "checkpoint.json"
        if checkpoint_path.is_file():
            checkpoint = _read_json(checkpoint_path)
            if checkpoint.get("accepted_partial"):
                continue
        if not source_csv.is_file() or _csv_data_row_count(source_csv) == 0:
            continue
        if _mcp_review_crawl_needs_repair(directory, [asin], options.max_reviews_per_asin):
            continue
        cache = _mcp_cache_dir(options, asin)
        cache.mkdir(parents=True, exist_ok=True)
        _copy_atomic(source_csv, cache / "reviews.csv")
        raw_cache = cache / "raw"
        for source in (directory / "mcp-raw").glob(f"{asin.upper()}*.json") if (directory / "mcp-raw").is_dir() else []:
            raw_cache.mkdir(parents=True, exist_ok=True)
            _copy_atomic(source, raw_cache / source.name)
        stream_source = directory / "mcp-stream" / asin.upper()
        if stream_source.is_dir():
            stream_cache = cache / "stream"
            stream_cache.mkdir(parents=True, exist_ok=True)
            for source in stream_source.iterdir():
                if source.is_file():
                    _copy_atomic(source, stream_cache / source.name)
        _write_json(cache / "metadata.json", {
            "source": "SellerSprite MCP",
            "source_job_id": job_id,
            "asin": asin.upper(),
            "marketplace": options.marketplace,
            "time_window": options.time_window,
            "start_date": options.start_date,
            "end_date": options.end_date,
            "max_reviews": options.max_reviews_per_asin,
            "created_at": datetime.now(timezone.utc).isoformat(),
            "request_count_at_capture": request_count,
            "confidence": "高",
        })


@contextlib.contextmanager
def _file_lock(path: Path, timeout: float = 5.0) -> Iterator[None]:
    """Cross-process mutual exclusion, lock-file protocol shared with the
    skill executor (review-intelligence/src/review_intelligence/files.py).
    Windows os.replace fails while another process holds a read handle
    (no FILE_SHARE_DELETE), so readers and writers must take the same lock."""
    lock_path = path.parent / f".{path.name}.lock"
    if msvcrt is None:
        yield
        return
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with lock_path.open("a+") as lock:
        deadline = time.monotonic() + timeout
        while True:
            try:
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
                break
            except OSError:
                if time.monotonic() >= deadline:
                    raise
                time.sleep(0.02)
        try:
            yield
        finally:
            lock.seek(0)
            try:
                msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)
            except OSError:
                pass


def _read_json(path: Path) -> dict[str, Any]:
    """Locked read of a JSON file that may be concurrently replaced by the
    skill executor (checkpoint.json).  Retries JSONDecodeError/OSError."""
    last_error: Exception | None = None
    for attempt in range(6):
        try:
            with _file_lock(path):
                value = json.loads(path.read_text(encoding="utf-8"))
            return value if isinstance(value, dict) else {}
        except (json.JSONDecodeError, OSError) as exc:
            last_error = exc
            time.sleep(min(0.05 * (2 ** attempt), 0.4))
    raise last_error  # type: ignore[misc]


def _write_json(path: Path, value: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with _FILE_LOCKS[str(path.resolve())]:
        with _file_lock(path):
            temporary = path.parent / f".{uuid.uuid4().hex[:12]}.tmp"
            try:
                temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
                _replace_with_retry(temporary, path)
            finally:
                temporary.unlink(missing_ok=True)


def _append_audit_event(job_id: str, event: str, details: dict[str, Any] | None = None) -> None:
    """Append redacted scheduler activity without reviews or credentials."""
    path = _job_dir(job_id) / "audit-events.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    record = {
        "at": datetime.now(timezone.utc).isoformat(),
        "actor": "review-intelligence-scheduler",
        "event": event,
        "details": details or {},
    }
    with _FILE_LOCKS[str(path.resolve())]:
        with _file_lock(path):
            with path.open("a", encoding="utf-8") as stream:
                stream.write(json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n")


def _copy_atomic(source: Path, target: Path) -> bool:
    """Publish a shared-cache file without exposing a half-written target."""
    target.parent.mkdir(parents=True, exist_ok=True)
    with _FILE_LOCKS[str(target.resolve())]:
        temporary = target.parent / f".{uuid.uuid4().hex[:12]}.tmp"
        try:
            shutil.copy2(source, temporary)
            _replace_with_retry(temporary, target)
            return True
        finally:
            temporary.unlink(missing_ok=True)


def _replace_with_retry(source: Path, target: Path, attempts: int = 6) -> None:
    """Windows: os.replace fails with PermissionError while another process
    (e.g. the skill executor) momentarily holds the target handle, so retry
    with backoff instead of surfacing a spurious failure."""
    last_error: OSError | None = None
    for attempt in range(attempts):
        try:
            source.replace(target)
            return
        except OSError as exc:
            last_error = exc
            time.sleep(min(0.05 * (2 ** attempt), 0.4))
    raise last_error  # type: ignore[misc]


def _schedule_email_notification(job: dict[str, Any]) -> None:
    try:
        from app.services.email_notifier import notify_review_job_email
    except Exception:
        return
    threading.Thread(
        target=notify_review_job_email,
        args=(dict(job),),
        name=f"email-notify-{job.get('job_id') or ''}",
        daemon=True,
    ).start()


def _schedule_wecom_notification(job: dict[str, Any]) -> None:
    try:
        from app.services.wecom_notifier import notify_review_job_status
    except Exception:
        return
    threading.Thread(
        target=notify_review_job_status,
        args=(dict(job),),
        name=f"wecom-notify-{job.get('job_id') or ''}",
        daemon=True,
    ).start()


def _cos_pending_path() -> Path:
    return _root() / "cos-delete-pending.json"


def _read_cos_pending() -> list[dict[str, Any]]:
    path = _cos_pending_path()
    if not path.is_file():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return []
    return [item for item in data if isinstance(item, dict)] if isinstance(data, list) else []


def _write_cos_pending(items: list[dict[str, Any]]) -> None:
    path = _cos_pending_path()
    temporary = path.parent / f".{uuid.uuid4().hex[:12]}.tmp"
    try:
        temporary.write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")
        _replace_with_retry(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def _delete_cos_artifacts(job_id: str) -> bool:
    """删除该任务在 COS 的产物；失败时写入待重试清单，不影响本地删除。"""
    if not review_cos_store.is_enabled():
        return True
    try:
        review_cos_store.delete_artifacts(job_id)
        return True
    except Exception as exc:  # noqa: BLE001 - COS 失败不能阻塞本地删除
        logger.warning("review cos delete failed job=%s error=%s", job_id, exc)
        pending = _read_cos_pending()
        prior = next((item for item in pending if str(item.get("job_id")) == job_id), {})
        pending = [item for item in pending if str(item.get("job_id")) != job_id]
        pending.append({
            "job_id": job_id,
            "attempts": int(prior.get("attempts") or 0) + 1,
            "last_error": str(exc)[:300],
            "updated_at": datetime.now(timezone.utc).isoformat(),
        })
        try:
            _write_cos_pending(pending)
        except Exception:  # noqa: BLE001
            pass
        return False


def retry_pending_cos_deletes() -> int:
    pending = _read_cos_pending()
    if not pending or not review_cos_store.is_enabled():
        return 0
    remaining: list[dict[str, Any]] = []
    cleared = 0
    for item in pending:
        job_id = str(item.get("job_id") or "")
        if not job_id:
            continue
        try:
            review_cos_store.delete_artifacts(job_id)
            cleared += 1
        except Exception as exc:  # noqa: BLE001
            item["attempts"] = int(item.get("attempts") or 0) + 1
            item["last_error"] = str(exc)[:300]
            item["updated_at"] = datetime.now(timezone.utc).isoformat()
            remaining.append(item)
    if remaining != pending:
        try:
            _write_cos_pending(remaining)
        except Exception:  # noqa: BLE001
            pass
    return cleared


def _archive_job_to_cos(job_id: str, directory: Path) -> None:
    files = {kind: directory / name for kind, (name, _) in _DOWNLOADS.items()}
    if not get_settings().review_cos_include_structured_json:
        # 结构化 JSON 只给报表脚本用，前端不读也不提供下载，默认不占 COS 空间
        files.pop("json", None)
    previous: dict[str, Any] | None = None
    manifest_path = directory / "manifest.json"
    if manifest_path.is_file():
        try:
            previous = json.loads(manifest_path.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            previous = None
    try:
        manifest = review_cos_store.upload_artifacts(job_id, files, previous=previous)
        manifest_path.write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        current = get_job(job_id) or {}
        metrics = dict(current.get("metrics") or {})
        metrics["cos_archive"] = {
            "status": "uploaded",
            "synced_at": manifest.get("generated_at"),
            "uploaded_count": int(manifest.get("uploaded_count") or 0),
            "object_count": len(manifest.get("artifacts") or []),
            "total_bytes": int(manifest.get("total_bytes") or 0),
        }
        _update(job_id, metrics=metrics)
    except Exception as exc:  # noqa: BLE001 - 归档失败不影响本地结果
        logger.warning("review cos archive failed job=%s error=%s", job_id, exc)
        current = get_job(job_id) or {}
        metrics = dict(current.get("metrics") or {})
        metrics["cos_archive"] = {
            "status": "failed",
            "error": str(exc)[:300],
            "attempted_at": datetime.now(timezone.utc).isoformat(),
        }
        try:
            _update(job_id, metrics=metrics)
        except Exception:  # noqa: BLE001
            pass


_COS_SYNC_LOCK = threading.Lock()
_COS_SYNC_TIMERS: dict[str, threading.Timer] = {}


def _run_cos_sync(job_id: str, directory: Path) -> None:
    with _COS_SYNC_LOCK:
        _COS_SYNC_TIMERS.pop(job_id, None)
    _archive_job_to_cos(job_id, directory)


def _archive_job_now(job_id: str, directory: Path) -> None:
    """任务进程是短生命周期的，归档必须同步执行，避免守护线程随进程退出被丢弃。"""
    if not review_cos_store.is_enabled():
        return
    try:
        _archive_job_to_cos(job_id, directory)
    except Exception as exc:  # noqa: BLE001 - 归档失败不影响任务结果
        logger.warning("review cos archive failed job=%s error=%s", job_id, exc)


def _schedule_cos_sync(job_id: str, directory: Path, delay: float = 4.0) -> None:
    """产物变化后合并触发一次 COS 同步（只上传变化的文件）。"""
    if not review_cos_store.is_enabled():
        return
    with _COS_SYNC_LOCK:
        existing = _COS_SYNC_TIMERS.pop(job_id, None)
        if existing is not None:
            existing.cancel()
        timer = threading.Timer(delay, _run_cos_sync, args=(job_id, directory))
        timer.daemon = True
        _COS_SYNC_TIMERS[job_id] = timer
        timer.start()


def cleanup_expired_review_artifacts(retention_days: int | None = None) -> dict[str, int]:
    """清理超过保留期的历史任务：COS 产物和本地目录一起删除，不留空壳记录。"""
    settings = get_settings()
    days = int(retention_days if retention_days is not None else settings.review_cos_retention_days)
    if days <= 0:
        return {"expired": 0, "failed": 0}
    cutoff = datetime.now(timezone.utc) - timedelta(days=max(1, days))
    jobs_root = _root() / "jobs"
    removed = 0
    failed = 0
    if not jobs_root.is_dir():
        return {"expired": 0, "failed": 0}
    for directory in jobs_root.iterdir():
        if not directory.is_dir():
            continue
        status_path = directory / "status.json"
        if not status_path.is_file():
            continue
        try:
            status = json.loads(status_path.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            continue
        if str(status.get("status") or "") in _HISTORY_ACTIVE_STATUSES:
            continue
        stamp = str(status.get("updated_at") or status.get("created_at") or "")
        try:
            updated = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
        except Exception:  # noqa: BLE001
            continue
        if updated.tzinfo is None:
            updated = updated.replace(tzinfo=timezone.utc)
        if updated > cutoff:
            continue
        job_id = str(status.get("job_id") or directory.name)
        # COS 删除失败会写入待重试清单（按 job_id 推导 key），不影响本地清理
        _delete_cos_artifacts(job_id)
        try:
            shutil.rmtree(directory)
            removed += 1
        except OSError:
            failed += 1
    return {"expired": removed, "failed": failed}


def _update(job_id: str, **changes: Any) -> dict[str, Any]:
    path = _job_dir(job_id) / "status.json"
    with _FILE_LOCKS[str(path.resolve())]:
        with _file_lock(path):
            current = json.loads(path.read_text(encoding="utf-8"))
            previous_status = str(current.get("status") or "")
            current.update(changes)
            current["updated_at"] = datetime.now(timezone.utc).isoformat()
            temporary = path.parent / f".{uuid.uuid4().hex[:12]}.tmp"
            try:
                temporary.write_text(json.dumps(current, ensure_ascii=False, indent=2), encoding="utf-8")
                _replace_with_retry(temporary, path)
            finally:
                temporary.unlink(missing_ok=True)
    if "downloads" in changes:
        # 产物列表变化 = 报表/问答文件被重写，合并后再同步一次 COS
        try:
            _schedule_cos_sync(job_id, path.parent)
        except Exception:  # noqa: BLE001
            pass
    if str(current.get("status") or "") != previous_status:
        _schedule_wecom_notification(current)
        _schedule_email_notification(current)
    return current


def _seconds_since(value: object) -> float:
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return max(0.0, (datetime.now(timezone.utc) - parsed).total_seconds())
    except (TypeError, ValueError):
        return 0.0


def _process_is_alive(pid: object) -> bool:
    try:
        process_id = int(pid)
    except (TypeError, ValueError):
        return False
    if process_id <= 0:
        return False
    if process_id == os.getpid():
        return True
    if os.name == "nt":
        # Windows 上 os.kill(pid, 0) 不是探活：CPython 对任何 sig 都走
        # TerminateProcess（sig=0 时退出码为 0），会把被探测的进程直接杀掉。
        # 这曾导致 hermes lane 的 worker 刚登记就被本函数杀死
        # （stale_failure=worker_process_exited）。改用句柄查询存活。
        import ctypes
        from ctypes import wintypes

        process_query_limited_information = 0x1000
        still_active = 259
        error_access_denied = 5
        kernel32 = ctypes.windll.kernel32
        handle = kernel32.OpenProcess(process_query_limited_information, False, process_id)
        if not handle:
            # 打不开句柄：没有权限时按“存活”处理，避免误判把正常 worker 挤掉队列
            return kernel32.GetLastError() == error_access_denied
        try:
            exit_code = wintypes.DWORD()
            if not kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
                return False
            return exit_code.value == still_active
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(process_id, 0)
        return True
    except PermissionError:
        return True
    except OSError:
        return False


def _reconcile_stale_record(job_dir: Path, status: dict[str, Any], options: ReviewJobOptions) -> bool:
    """Release a queue slot when the dispatcher or worker has disappeared."""
    settings = get_settings()
    state = str(status.get("status") or "")
    # 已放弃的任务是终态：任何"自动恢复"都不许把它重新入队。
    if state == "abandoned" or (job_dir / "abandonment.json").is_file():
        return False
    stage = str(status.get("stage") or "")
    age = _seconds_since(status.get("updated_at") or status.get("created_at"))
    metrics = dict(status.get("metrics", {}))
    reason = ""
    if state == "queued" and stage == "dispatching_agent" and age > max(60, settings.review_intelligence_dispatch_stale_seconds):
        reason = "agent_claim_timeout"
    elif state in {"running", "pause_requested"}:
        pid = metrics.get("worker_execution_pid")
        if pid and not _process_is_alive(pid):
            reason = "worker_process_exited"
        elif age > max(600, settings.review_intelligence_worker_stale_seconds):
            reason = "worker_heartbeat_timeout"
    if not reason:
        return False

    restarts = int(metrics.get("automatic_restarts") or 0)
    max_restarts = max(0, int(settings.review_intelligence_hermes_rescue_max_attempts))
    can_requeue = bool(options.hermes_rescue and restarts < max_restarts and state != "pause_requested")
    metrics.update({
        "stale_failure": reason,
        "automatic_restarts": restarts + (1 if can_requeue else 0),
        "running_batches": 0,
    })
    try:
        (job_dir / "queue-claim.lock").unlink(missing_ok=True)
    except OSError:
        pass
    job_id = str(status["job_id"])
    if state == "pause_requested":
        _update(
            job_id, status="paused", stage="paused", metrics=metrics, error=None,
            message="任务已暂停，执行进程已停止，缓存与检查点已保留",
        )
        _append_audit_event(job_id, "pause_completed_after_worker_exit", {"reason": reason})
    elif can_requeue:
        _update(
            job_id, status="queued", stage="queued", executor=None, execution_id=None,
            metrics=metrics, error=None,
            message="检测到执行器失联，已保留缓存与检查点并重新进入队列",
        )
        _append_audit_event(job_id, "automatic_requeue", {
            "reason": reason, "attempt": restarts + 1, "model_choice": options.model_choice,
        })
    else:
        _update(
            job_id, status="failed", stage=reason, metrics=metrics,
            message="执行器失联，自动恢复次数已用尽", error=reason,
        )
        _append_audit_event(job_id, "automatic_recovery_exhausted", {
            "reason": reason, "attempts": restarts,
        })
    return True


def _watch_agent_dispatch(job_id: str, handle: DispatchHandle) -> None:
    return_code = handle.wait()
    status = get_job(job_id)
    if not status or status.get("status") in {"completed", "failed", "paused", "pause_requested", "abandoned"}:
        return
    metrics = status.get("metrics", {}) if isinstance(status.get("metrics"), dict) else {}
    worker_started = bool(metrics.get("worker_execution_pid"))
    if status.get("status") == "running" and worker_started:
        return
    if return_code != 0:
        _update(job_id, status="failed", stage="agent_dispatch_failed", message=f"{handle.executor} 自动接管失败", error=f"{handle.executor}执行器退出码：{return_code}；详见任务目录 agent-dispatch.log")
    elif status.get("status") == "running":
        _update(job_id, status="failed", stage="agent_no_worker", message=f"{handle.executor} 已认领但未启动 Skill", error=f"{handle.executor}未登记工作进程；详见 agent-dispatch.log")
    else:
        _update(job_id, status="failed", stage="agent_no_claim", message=f"{handle.executor} 未接管任务", error=f"{handle.executor}执行器已结束，但任务没有进入处理流程；详见 agent-dispatch.log")


def _dispatch_to_agent(job_id: str, executor_override: str | None = None) -> None:
    settings = get_settings()
    api_root = Path(__file__).resolve().parents[2]
    job_root = _job_dir(job_id)
    options = _job_options(job_root)
    requested_executor = executor_override or (options.execution_owner if options else None) or settings.review_intelligence_executor
    dispatcher = create_agent_dispatcher(requested_executor, settings)
    dispatch_generation = str(uuid.uuid4())
    request = AgentTaskRequest(
        job_id=job_id,
        dispatch_generation=dispatch_generation,
        dispatch_python=Path(sys.executable),
        worker_script=api_root / "scripts" / "process_review_job.py",
        api_root=api_root,
        skill_root=Path(settings.review_intelligence_skill_root).resolve(),
        workspace_root=Path(settings.review_intelligence_workspace).resolve(),
        log_path=job_root / "agent-dispatch.log",
    )
    current_metrics = (get_job(job_id) or {}).get("metrics", {})
    _update(job_id, status="queued", stage="dispatching_agent", progress=1, executor=dispatcher.name, execution_id=dispatch_generation, metrics={**current_metrics, "dispatch_generation": dispatch_generation}, message=f"任务已自动投递给 {dispatcher.name}，等待接管", error=None)
    try:
        handle = dispatcher.dispatch(request)
    except Exception as exc:
        _update(
            job_id, status="failed", stage="agent_dispatch_failed",
            message=f"{dispatcher.name} 接管前校验失败", error=_safe_error_message(exc, 500),
        )
        raise
    current_metrics = (get_job(job_id) or {}).get("metrics", {})
    _update(job_id, metrics={**current_metrics, "agent_executor": handle.executor, "agent_execution_id": handle.execution_id})
    threading.Thread(target=_watch_agent_dispatch, args=(job_id, handle), daemon=True).start()


def _job_options(job_dir: Path) -> ReviewJobOptions | None:
    try:
        return ReviewJobOptions.model_validate_json((job_dir / "options.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _next_review_page(*, checkpoint_page: int, last_stream_page: int, row_count: int, total_available: int | None, limit: int) -> int:
    """Resume an incomplete crawl from the last page that was actually persisted."""
    if total_available is not None and row_count < min(total_available, limit):
        return last_stream_page + 1
    return max(checkpoint_page, last_stream_page) + 1


def _review_fetch_incomplete(*, row_count: int, total_available: int | None, limit: int) -> bool:
    return total_available is not None and row_count < min(total_available, limit)


def _csv_data_row_count(path: Path) -> int:
    if not path.is_file():
        return 0
    with path.open("r", newline="", encoding="utf-8-sig") as stream:
        reader = csv.reader(stream)
        next(reader, None)
        return sum(1 for row in reader if any(str(value).strip() for value in row))


def _csv_row_from_mcp(asin: str, row: dict[str, Any]) -> dict[str, Any]:
    """把 MCP 原始行转成 inputs/mcp-*.csv 的统一字段。"""
    pick = lambda *keys: next((row.get(key) for key in keys if row.get(key) not in (None, "")), "")
    images = pick("images", "imageUrls", "reviewImages")
    videos = pick("videos", "videoUrls", "reviewVideos")
    media_text = lambda value: json.dumps(value, ensure_ascii=False, separators=(",", ":")) if isinstance(value, (list, dict)) else str(value or "")
    media_count = lambda value: len(value) if isinstance(value, list) else (1 if value else 0)
    return {
        "ASIN": asin, "评论ID": pick("reviewId", "review_id", "id"),
        "评论时间": normalize_review_date(pick("date", "reviewDate", "review_date", "createTime")),
        "星级": pick("star", "rating", "score"), "标题": pick("title", "reviewTitle"),
        "内容": pick("content", "reviewContent", "body"),
        "型号": normalize_variant(pick("variation", "variant", "style", "skus")),
        "图片链接": media_text(images), "视频链接": media_text(videos),
        "图片数量": media_count(images), "视频数量": media_count(videos),
        "来源": "sellersprite-mcp",
    }


def _fetch_incremental_into_csv(
    job_id: str, client: Any, options: ReviewJobOptions, asin: str, csv_path: Path,
    since_iso: str, minimum_interval: float, last_request_at: float,
) -> tuple[int, float]:
    """保留已有历史评论，只追加比 since_iso 更新的评论，去重后写回同一个 CSV。"""
    existing: list[dict[str, str]] = []
    if csv_path.is_file():
        with csv_path.open(encoding="utf-8-sig", newline="") as handle:
            existing = list(csv.DictReader(handle))
    seen = {
        (str(row.get("评论ID") or "").strip() or str(row.get("内容") or "").strip())
        for row in existing
    }
    added: list[dict[str, Any]] = []
    page = 1
    while page <= 50:
        wait = minimum_interval - (time.monotonic() - last_request_at)
        if wait > 0:
            time.sleep(wait)
        _raise_if_pause_requested(job_id)
        payload = client.call_tool(
            "review",
            {"asin": asin, "marketplace": options.marketplace, "page": page, "size": REVIEW_PAGE_SIZE},
        )
        last_request_at = time.monotonic()
        batch = extract_rows(payload)
        if not batch:
            break
        fresh = []
        for row in batch:
            raw_date = next((row.get(key) for key in ("date", "reviewDate", "review_date", "createTime") if row.get(key)), "")
            date_text = str(normalize_review_date(raw_date) or "")
            if date_text and date_text > since_iso:
                fresh.append(row)
        if not fresh:
            break
        for row in fresh:
            key = str(row.get("reviewId") or row.get("review_id") or row.get("id") or "").strip() or str(row.get("content") or "").strip()
            if key in seen:
                continue
            seen.add(key)
            added.append(row)
        if len(batch) < REVIEW_PAGE_SIZE:
            break
        page += 1
    if added:
        merged = existing + [_csv_row_from_mcp(asin, row) for row in added]
        csv_path.parent.mkdir(parents=True, exist_ok=True)
        with csv_path.open("w", newline="", encoding="utf-8-sig") as handle:
            writer = csv.DictWriter(handle, fieldnames=[
                "ASIN", "评论ID", "评论时间", "星级", "标题", "内容", "型号",
                "图片链接", "视频链接", "图片数量", "视频数量", "来源",
            ])
            writer.writeheader()
            writer.writerows(merged[: options.max_reviews_per_asin])
    return len(added), last_request_at

def _write_review_input_csv(path: Path, asin: str, rows: list[dict[str, Any]], limit: int) -> None:
    """把抓取到的评论落成 inputs/mcp-<asin>.csv。

    抓取阶段与“人工变体重跑归属”共用这一份字段口径：重跑需要从原始缓存还原父体评论池，
    必须和首跑写出完全一样的输入文件，否则归属结果不可比。
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8-sig") as stream:
        writer = csv.DictWriter(stream, fieldnames=[
            "ASIN", "评论ID", "评论时间", "星级", "标题", "内容", "型号",
            "图片链接", "视频链接", "图片数量", "视频数量", "来源",
        ])
        writer.writeheader()
        for row in rows[:limit]:
            writer.writerow(_csv_row_from_mcp(asin, row))

def _mcp_review_crawl_needs_repair(directory: Path, asins: list[str], limit: int) -> bool:
    for asin in asins:
        asin = asin.upper()
        csv_rows = _csv_data_row_count(directory / "inputs" / f"mcp-{asin}.csv")
        stream_path = directory / "mcp-stream" / asin / "reviews.ndjson"
        checkpoint_path = directory / "mcp-stream" / asin / "checkpoint.json"
        total_available: int | None = None
        if stream_path.is_file():
            for line in stream_path.read_text(encoding="utf-8").splitlines():
                if not line.strip():
                    continue
                record = json.loads(line)
                payload = record.get("payload", record) if isinstance(record, dict) else record
                page_total = extract_total(payload)
                if page_total is not None:
                    total_available = page_total
        checkpoint = _read_json(checkpoint_path) if checkpoint_path.is_file() else {}
        if checkpoint.get("accepted_partial"):
            continue
        if csv_rows == 0 or checkpoint.get("completed") is False:
            return True
        # 完整性判定：原始抓取完整（checkpoint.rows 已达平台总数）或落地 inputs 数据足够，二者满足其一即可。
        # 用 checkpoint.rows 兼容"变体路由去重叠后父体 csv 行数合法少于平台总数"的场景：
        # 若只用去重叠后的 csv 行数比对，每次断点续跑都会被误判为缓存不完整，
        # 触发全量补抓与重建输入，导致已分析结果全量作废。
        checkpoint_rows = checkpoint.get("rows")
        raw_complete = (
            checkpoint_rows is not None
            and total_available is not None
            and checkpoint_rows >= min(total_available, limit)
        )
        if raw_complete or not _review_fetch_incomplete(row_count=csv_rows, total_available=total_available, limit=limit):
            continue
        return True
    return False


def _load_persisted_queue_records(jobs_root: Path) -> list[tuple[Path, dict[str, Any], ReviewJobOptions]]:
    records: list[tuple[Path, dict[str, Any], ReviewJobOptions]] = []
    for job_dir in jobs_root.iterdir() if jobs_root.is_dir() else []:
        status_path = job_dir / "status.json"
        options = _job_options(job_dir)
        if not status_path.is_file() or options is None:
            continue
        try:
            status = json.loads(status_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        records.append((job_dir, status, options))
    return records


def _claim_persisted_job(job_dir: Path, *, stale_seconds: int = 60) -> bool:
    claim_path = job_dir / "queue-claim.lock"
    if claim_path.is_file() and time.time() - claim_path.stat().st_mtime > stale_seconds:
        try:
            claim_path.unlink()
        except OSError:
            return False
    try:
        descriptor = os.open(str(claim_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError:
        return False
    with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
        stream.write(json.dumps({"pid": os.getpid(), "claimed_at": datetime.now(timezone.utc).isoformat()}))
    return True


def _queue_loop() -> None:
    while True:
        try:
            settings = get_settings()
            jobs_root = _root() / "jobs"
            # 采集看守：断点说在跑、线程却没了的任务在这里自愈（内部 60 秒节流）。
            _reconcile_alex_auto_threads()
            records = _load_persisted_queue_records(jobs_root)
            reconciled = False
            for record in records:
                reconciled = _reconcile_stale_record(*record) or reconciled
            if reconciled:
                records = _load_persisted_queue_records(jobs_root)

            active = [record for record in records if record[1].get("status") in {"running", "pause_requested"} or (record[1].get("status") == "queued" and record[1].get("stage") == "dispatching_agent")]
            active_by_lane = {"local": 0, "deepseek": 0, "cloud": 0}
            for _, _, options in active:
                active_by_lane[_queue_lane(options)] += 1
            pending = sorted(
                (record for record in records if record[1].get("status") == "queued" and record[1].get("stage") == "queued"),
                key=lambda record: str(record[1].get("created_at") or record[1].get("updated_at") or ""),
            )
            lane_positions = {"local": 0, "deepseek": 0, "cloud": 0}
            for job_dir, status, options in pending:
                lane = _queue_lane(options)
                lane_positions[lane] += 1
                metrics = dict(status.get("metrics", {}))
                desired = {
                    **metrics,
                    "queue_position": lane_positions[lane],
                    "queue_lane": lane,
                    "queue_lane_limit": settings.review_intelligence_cloud_job_limit if lane == "cloud" else settings.review_intelligence_deepseek_job_limit if lane == "deepseek" else settings.review_intelligence_local_job_limit,
                    "estimated_wait_minutes": round(max(0, lane_positions[lane] - 1) * settings.review_intelligence_average_job_minutes / max(1, settings.review_intelligence_cloud_job_limit if lane == "cloud" else settings.review_intelligence_deepseek_job_limit if lane == "deepseek" else settings.review_intelligence_local_job_limit)),
                }
                message = f"任务排队中：当前通道前方 {lane_positions[lane] - 1} 个任务"
                if metrics.get("queue_position") != lane_positions[lane] or status.get("message") != message:
                    _update(status["job_id"], metrics=desired, message=message)

            total_limit = max(1, settings.review_intelligence_total_job_limit)
            lane_limits = {
                "local": max(1, settings.review_intelligence_local_job_limit),
                "deepseek": max(1, settings.review_intelligence_deepseek_job_limit),
                "cloud": max(1, settings.review_intelligence_cloud_job_limit),
            }
            for job_dir, status, options in pending:
                lane = _queue_lane(options)
                if len(active) >= total_limit or active_by_lane[lane] >= lane_limits[lane]:
                    continue
                if not _claim_persisted_job(job_dir):
                    continue
                job_id = str(status["job_id"])
                try:
                    executor = options.execution_owner or settings.review_intelligence_executor
                    if executor == "direct":
                        _update(job_id, status="running", stage="queue_started", progress=1, message="已离开队列，正在启动分析")
                        directory = _job_dir(job_id)
                        saved = [str(path) for path in sorted((directory / "inputs").glob("*")) if path.suffix.lower() in {".xlsx", ".csv"}]
                        threading.Thread(target=_run_job, args=(job_id, options, saved), daemon=True).start()
                    elif executor in {"local_skill_worker", "codex", "codex_cli", "hermes", "hermes_http"}:
                        _dispatch_to_agent(job_id, executor)
                    else:
                        continue
                    active.append((Path(), {"job_id": job_id}, options))
                    active_by_lane[lane] += 1
                    _append_audit_event(job_id, "queue_started", {
                        "lane": lane, "executor": executor, "model_choice": options.model_choice,
                    })
                except Exception as exc:
                    try:
                        (job_dir / "queue-claim.lock").unlink(missing_ok=True)
                    except OSError:
                        pass
                    _update(job_id, status="failed", stage="queue_dispatch_failed", message="任务队列启动失败", error=_safe_error_message(exc, 1000))
        except Exception:
            # A queue scan must never terminate the scheduler thread. Per-job
            # failures are surfaced through status.json by the dispatch branch.
            pass
        # 测试/精简运行时的 settings 可能没有该可选字段，仍应保持队列循环存活。
        poll_seconds = getattr(get_settings(), "review_intelligence_queue_poll_seconds", 1.0)
        time.sleep(max(0.2, float(poll_seconds or 1.0)))


def ensure_review_queue() -> None:
    global _QUEUE_THREAD
    with _QUEUE_START_LOCK:
        if _QUEUE_THREAD and _QUEUE_THREAD.is_alive():
            return
        _QUEUE_THREAD = threading.Thread(target=_queue_loop, name="review-intelligence-queue", daemon=True)
        _QUEUE_THREAD.start()


def get_job(job_id: str) -> dict[str, Any] | None:
    ensure_review_queue()
    try:
        path = _job_dir(job_id) / "status.json"
    except ValueError:
        return None
    if not path.is_file():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


_HISTORY_ACTIVE_STATUSES = {"queued", "running", "dispatching_agent", "waiting_codex"}



def _owner_name_map() -> dict[int, str]:
    try:
        from app.db.session import SessionLocal
        from app.models.user import User

        db = SessionLocal()
        try:
            return {int(user.id): str(user.username) for user in db.query(User).all()}
        finally:
            db.close()
    except Exception:  # noqa: BLE001 - 取不到用户名时回退
        return {}


def list_jobs(owner_id: int | None = None, limit: int = 100) -> list[dict[str, Any]]:
    """列出评论分析历史任务，按更新时间倒序。"""
    jobs_root = _root() / "jobs"
    if not jobs_root.is_dir():
        return []
    rows: list[dict[str, Any]] = []
    owner_names = _owner_name_map()
    for directory in jobs_root.iterdir():
        if not directory.is_dir():
            continue
        status_path = directory / "status.json"
        if not status_path.is_file():
            continue
        try:
            status = json.loads(status_path.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001 - 坏文件跳过，不影响整个列表
            continue
        job_owner = status.get("owner_id")
        if owner_id is not None and job_owner is not None and int(job_owner) != int(owner_id):
            continue
        scope = status.get("analysis_scope") if isinstance(status.get("analysis_scope"), dict) else {}
        summary = status.get("summary") if isinstance(status.get("summary"), dict) else {}
        kpis = summary.get("kpis") if isinstance(summary.get("kpis"), dict) else {}
        options: dict[str, Any] = {}
        options_path = directory / "options.json"
        if options_path.is_file():
            try:
                options = json.loads(options_path.read_text(encoding="utf-8"))
            except Exception:  # noqa: BLE001
                options = {}
        downloads = status.get("downloads") if isinstance(status.get("downloads"), dict) else {}
        state = str(status.get("status") or "")
        rows.append({
            "job_id": str(status.get("job_id") or directory.name),
            "status": state,
            "stage": str(status.get("stage") or ""),
            "progress": int(status.get("progress") or 0),
            "message": str(status.get("message") or ""),
            "created_at": status.get("created_at"),
            "updated_at": status.get("updated_at"),
            "product_asin": str(scope.get("product_asin") or options.get("product_asin") or ""),
            "source_mode": str(scope.get("source_mode") or options.get("source_mode") or ""),
            "market_analysis_mode": str(options.get("market_analysis_mode") or "manual"),
            "total_asin_count": int(scope.get("total_asin_count") or 0),
            "review_count": int(kpis.get("raw_reviews") or 0),
            "effective_reviews": int(kpis.get("effective_reviews") or 0),
            "model_choice": str((status.get("metrics") or {}).get("model_choice") or options.get("model_choice") or ""),
            "downloads": {key: value for key, value in downloads.items() if isinstance(value, str) and value},
            "batch_id": str((status.get("metrics") or {}).get("batch_id") or ""),
            "owner_name": owner_names.get(int(job_owner), "") if job_owner is not None else "",
            "owner_id": int(job_owner) if job_owner is not None else None,
            "can_delete": state not in _HISTORY_ACTIVE_STATUSES,
        })
    rows.sort(key=lambda row: str(row.get("updated_at") or row.get("created_at") or ""), reverse=True)
    return rows[: max(1, limit)]


def delete_job(job_id: str, owner_id: int | None = None) -> dict[str, Any]:
    """删除一个历史任务目录（运行中的任务必须先取消/放弃）。"""
    status = get_job(job_id)
    if status is None:
        raise ValueError("任务不存在")
    job_owner = status.get("owner_id")
    if owner_id is not None and job_owner is not None and int(job_owner) != int(owner_id):
        raise ValueError("任务不存在")
    if str(status.get("status") or "") in _HISTORY_ACTIVE_STATUSES:
        raise ValueError("任务仍在运行，请先取消或放弃后再删除")
    directory = _job_dir(job_id)
    _delete_cos_artifacts(job_id)
    if directory.is_dir():
        shutil.rmtree(directory)
    return {"job_id": job_id, "deleted": True}


def cancel_queued_job(job_id: str) -> dict[str, Any]:
    status = get_job(job_id)
    if not status:
        raise ValueError("任务不存在")
    if status.get("status") != "queued" or status.get("stage") != "queued":
        raise ValueError("仅能取消尚未开始执行的排队任务")
    metrics = dict(status.get("metrics", {}))
    metrics.pop("queue_position", None)
    return _update(job_id, status="cancelled", stage="cancelled", progress=0, metrics=metrics, message="任务已取消排队", error=None)


def _terminate_worker_process(status: dict[str, Any]) -> bool:
    """Best-effort stop of the dedicated job worker and its child processes."""
    try:
        pid = int(status.get("metrics", {}).get("worker_execution_pid", 0))
    except (TypeError, ValueError):
        return False
    if pid <= 0 or pid == os.getpid():
        return False
    try:
        if os.name == "nt":
            completed = subprocess.run(
                ["taskkill", "/PID", str(pid), "/T", "/F"],
                capture_output=True, text=True, encoding="utf-8", errors="replace",
                timeout=10, check=False,
            )
            return completed.returncode == 0
        os.kill(pid, 15)
        return True
    except (OSError, subprocess.SubprocessError):
        return False


def abandon_job(job_id: str) -> dict[str, Any]:
    """Permanently stop a job while retaining its files for audit/cache reuse."""
    status = get_job(job_id)
    if not status:
        raise ValueError("任务不存在")
    if status.get("status") in {"completed", "cancelled", "abandoned"}:
        raise ValueError("当前任务已经结束，无需放弃")
    metrics = dict(status.get("metrics", {}))
    metrics.pop("queue_position", None)
    metrics["abandoned_from_status"] = status.get("status", "")
    metrics["abandoned_from_stage"] = status.get("stage", "")
    metrics["running_batches"] = 0
    active_process = status.get("status") in {"running", "pause_requested"}
    _update(
        job_id, status="abandoned", stage="abandoned", metrics=metrics,
        message="任务已放弃，不再调度或执行；缓存与日志保留，但任务不可续跑", error=None,
    )
    # 先落"已放弃"标记，再终止工作进程：否则并发的"自动恢复"会把正在被终止的
    # worker 当成失联，把任务重新入队，出现"放弃后又被重新拉起"。
    abandonment_path = _job_dir(job_id) / "abandonment.json"
    abandonment_payload = {
        "job_id": job_id,
        "abandoned_at": datetime.now(timezone.utc).isoformat(),
        "previous_status": metrics["abandoned_from_status"],
        "previous_stage": metrics["abandoned_from_stage"],
        "worker_stop_requested": active_process,
        "worker_process_stopped": False,
    }
    _write_json(abandonment_path, abandonment_payload)
    process_stopped = _terminate_worker_process(status) if active_process else False
    _write_json(abandonment_path, {**abandonment_payload, "worker_process_stopped": process_stopped})
    _stop_alex_auto(job_id, "abandoned", "主任务已放弃，Rufus/Alex自动采集不会继续")
    return _update(job_id, metrics={**metrics, "worker_process_stopped": process_stopped})


def pause_running_job(job_id: str) -> dict[str, Any]:
    status = get_job(job_id)
    if not status:
        raise ValueError("任务不存在")
    if status.get("status") != "running":
        raise ValueError("仅能暂停正在执行的任务")
    _stop_alex_auto(job_id, "paused", "主任务已暂停；Hermes当前问答将停止，断点已保留")
    return _update(
        job_id, status="pause_requested", stage="pause_requested",
        message="正在安全暂停当前批次并保存断点", error=None,
    )


def _raise_if_pause_requested(job_id: str) -> None:
    control_status = (get_job(job_id) or {}).get("status")
    if control_status == "abandoned":
        raise JobAbandonedError("任务已由用户放弃")
    if control_status == "pause_requested":
        raise JobPausedError("任务已由用户暂停")



def _read_review_file_rows(path: Path) -> tuple[list[str], list[list[str]]]:
    """读取上传的 csv/xlsx，返回 (表头, 数据行)。"""
    suffix = path.suffix.lower()
    rows: list[list[str]] = []
    if suffix == ".csv":
        with path.open("r", encoding="utf-8-sig", newline="") as handle:
            reader = csv.reader(handle)
            for row in reader:
                rows.append([str(cell or "").strip() for cell in row])
    else:
        from openpyxl import load_workbook

        workbook = load_workbook(path, read_only=True, data_only=True)
        sheet = workbook[workbook.sheetnames[0]]
        for row in sheet.iter_rows(values_only=True):
            rows.append(["" if cell is None else str(cell).strip() for cell in row])
        workbook.close()
    if not rows:
        return [], []
    return rows[0], rows[1:]


def _asin_column_index(header: list[str]) -> int | None:
    """兼容常见表头：ASIN / 子ASIN / 商品ASIN / ASIN码 等。优先精确匹配。"""
    normalized = [str(name or "").strip().lower() for name in header]
    for index, name in enumerate(normalized):
        if name == "asin":
            return index
    for index, name in enumerate(normalized):
        if "子asin" in name or "child asin" in name:
            return index
    for index, name in enumerate(normalized):
        if "asin" in name:
            return index
    return None


def _split_inputs_by_asin(paths: list[str], inputs_dir: Path) -> tuple[list[str], list[str]]:
    """按 ASIN 拆分上传文件；没有 ASIN 列时回退文件名里的 B0XXXXXXXX。"""
    outputs: list[str] = []
    detected: list[str] = []
    for raw in paths:
        path = Path(raw)
        header, rows = _read_review_file_rows(path)
        column = _asin_column_index(header)
        groups: dict[str, list[list[str]]] = {}
        if column is not None:
            for row in rows:
                value = row[column].strip().upper() if column < len(row) else ""
                if len(value) == 10 and value.isalnum():
                    groups.setdefault(value, []).append(row)
        if groups:
            for asin, group_rows in groups.items():
                target = inputs_dir / f"mcp-{asin}.csv"
                append = target.exists()
                mode = "a" if append else "w"
                encoding = "utf-8" if append else "utf-8-sig"
                with target.open(mode, encoding=encoding, newline="") as handle:
                    writer = csv.writer(handle)
                    if not append:
                        writer.writerow(header)
                    writer.writerows(group_rows)
                if str(target) not in outputs:
                    outputs.append(str(target))
                if asin not in detected:
                    detected.append(asin)
            path.unlink(missing_ok=True)
            continue
        # ASIN 列为空或没有 ASIN 列：退回文件名
        match = re.search(r"(B0[A-Z0-9]{8})", path.stem.upper())
        if not match:
            continue
        asin = match.group(1)
        if not header:
            continue
        # 统一落成 CSV：RAG 入库、原始数据表、skill plan 都按 mcp-*.csv 读
        target = inputs_dir / f"mcp-{asin}.csv"
        append = target.exists()
        mode = "a" if append else "w"
        encoding = "utf-8" if append else "utf-8-sig"
        with target.open(mode, encoding=encoding, newline="") as handle:
            writer = csv.writer(handle)
            if not append:
                writer.writerow(header)
            writer.writerows(rows)
        path.unlink(missing_ok=True)
        if str(target) not in outputs:
            outputs.append(str(target))
        if asin not in detected:
            detected.append(asin)
    return outputs, detected

async def create_job(
    options: ReviewJobOptions,
    files: list[UploadFile],
    owner_id: int | None = None,
    *,
    seed_inputs: list[Path] | None = None,
    batch_id: str | None = None,
    web_base_url: str | None = None,
) -> dict[str, Any]:
    # 人工输入任务不能继承浏览器残留的市场任务/条件。
    if options.market_analysis_mode == "manual":
        options = options.model_copy(update={"market_job_id": None, "market_segment": None})
    if options.execution_owner == "hermes" and not options.hermes_rescue:
        options = options.model_copy(update={"hermes_rescue": True})
    if options.cache_ttl_hours < 720:
        options = options.model_copy(update={"cache_ttl_hours": 720})
    if options.source_mode == "xlsx" and not files and not seed_inputs:
        raise ValueError("XLSX模式至少需要上传一个文件")
    if options.source_mode in {"mcp", "mixed"} and not get_settings().sellersprite_mcp_url and get_settings().review_intelligence_executor != "manual_codex":
        raise ValueError("后端尚未配置SELLERSPRITE_MCP_URL")
    if options.fetch_sales_trend and not get_settings().sellersprite_mcp_url:
        raise ValueError("已勾选销量趋势，但后端尚未配置SELLERSPRITE_MCP_URL")
    if options.model_choice.startswith("deepseek_") and not get_settings().deepseek_api_key:
        raise ValueError("后端尚未配置DEEPSEEK_API_KEY")
    if options.model_choice in {"gpt_5_6_sol", "gpt_6_1_sol"} and not get_settings().ephone_api_key:
        raise ValueError("后端尚未配置EPHONE_API_KEY")
    # Market-import jobs keep the market JSON as the authoritative attribute
    # source, but still need Xiyou relation/detail calls to discover parent /
    # child membership and fill missing structural metadata.
    market_mode = options.market_analysis_mode in {"market", "mixed"}
    needs_xydc = market_mode or options.fetch_product_detail or options.fetch_keyword_overview or options.fetch_keyword_detail or options.fetch_sales_trend or options.variant_mode == "separate_children"
    if needs_xydc and not get_settings().xydc_mcp_url:
        raise ValueError("后端尚未配置XYDC_MCP_URL")

    # P0: 市场调研模式下，真正从市场调研读取 ASIN 列表
    market_asins: list[str] = []
    market_version = "v1"
    if options.market_analysis_mode in {"market", "mixed"}:
        if not options.market_job_id or not options.market_segment:
            raise ValueError("市场分析模式必须选择市场调研任务和细分市场")
        try:
            segment_data = get_segment_asins(options.market_job_id, options.market_segment, owner_id=owner_id)
            market_asins = [item["asin"] for item in segment_data if item.get("asin")]
            # 合并到 manual_asins，去重
            existing = {options.product_asin.upper(), *(a.upper() for a in options.competitor_asins), *(a.upper() for a in options.manual_asins)}
            for asin in market_asins:
                if asin.upper() not in existing:
                    options.manual_asins.append(asin)
                    existing.add(asin.upper())
            # 获取市场版本
            market_info = get_market_segments(options.market_job_id, owner_id=owner_id)
            market_version = market_info.get("report_version", "v1")
        except Exception as exc:
            raise ValueError(f"读取市场细分失败，已停止任务：{exc}") from exc

    job_id = str(uuid.uuid4())
    directory = _job_dir(job_id)
    inputs = directory / "inputs"
    inputs.mkdir(parents=True, exist_ok=False)
    saved: list[str] = []
    if seed_inputs:
        for source in seed_inputs:
            suffix = source.suffix.lower()
            if suffix not in {".xlsx", ".csv"}:
                continue
            target = inputs / source.name
            shutil.copy2(source, target)
            saved.append(str(target))
    else:
        for index, upload in enumerate(files):
            suffix = Path(upload.filename or "").suffix.lower()
            if suffix not in {".xlsx", ".csv"}:
                raise ValueError("仅支持.xlsx或.csv评论文件")
            # 保留原文件名：文件名里常带 ASIN，重命名成 01.xlsx 会把它彻底丢掉
            raw_stem = Path(upload.filename or "").stem
            safe_stem = re.sub(r"[^0-9A-Za-z\u4e00-\u9fff._-]+", "_", raw_stem).strip("._-")[:60]
            target = inputs / (f"{index + 1:02d}-{safe_stem}{suffix}" if safe_stem else f"{index + 1:02d}{suffix}")
            with target.open("wb") as stream:
                while chunk := await upload.read(1024 * 1024):
                    stream.write(chunk)
            saved.append(str(target))

    if saved:
        # 不管有没有手填 ASIN，都先按 ASIN 拆分：避免按位置把文件挂到别的 ASIN 上，
        # 也让 RAG 入库 / 家族去重 / plan 统一按 mcp-*.csv 读。
        split_paths, detected = _split_inputs_by_asin(saved, inputs)
        if detected:
            saved = split_paths or saved
            _merged_file_asins = list(dict.fromkeys([*options.file_asins, *detected]))
            options = options.model_copy(update={
                "file_asins": _merged_file_asins,
                **({"product_asin": detected[0]} if not options.product_asin else {}),
            })
        elif not options.product_asin:
            raise ValueError("上传文件里没有找到 ASIN 列，请补充产品 ASIN，或让文件名带上 B0XXXXXXXX")
    (directory / "options.json").write_text(options.model_dump_json(indent=2), encoding="utf-8")
    status = {
        "job_id": job_id, "status": "queued", "stage": "queued", "progress": 0,
        "owner_id": owner_id,
        "processed": 0, "total": 0, "message": "任务已进入文件队列", "error": None,
        "summary": None, "downloads": {},
        "metrics": {
            "model_choice": options.model_choice,
            **({"batch_id": batch_id} if batch_id else {}),
        },
        "executor": None, "execution_id": None,
        "created_at": datetime.now(timezone.utc).isoformat(),
        # P0-3: 分析范围元数据
        "analysis_scope": {
            "source_mode": options.market_analysis_mode or "manual",
            "market_job_id": options.market_job_id,
            "market_segment": options.market_segment,
            "market_version": market_version,
            "product_asin": options.product_asin,
            "competitor_count": len(options.competitor_asins),
            "manual_asin_count": len(options.manual_asins or []),
            "total_asin_count": 1 + len(options.competitor_asins) + len(options.manual_asins or []),
            "web_base_url": str(web_base_url or "").strip(),
        },
    }
    _write_json(directory / "status.json", status)
    _append_audit_event(job_id, "job_queued", {
        "model_choice": options.model_choice,
        "execution_owner": options.execution_owner,
        "source_mode": options.source_mode,
    })
    executor = options.execution_owner or get_settings().review_intelligence_executor
    if executor not in {"direct", "local_skill_worker", "codex", "codex_cli", "hermes", "hermes_http"}:
        status.update(stage="waiting_codex", message="数据已入箱，等待 Codex 接管并调用 Skill")
        _write_json(directory / "status.json", status)
    else:
        ensure_review_queue()
    return status


async def create_jobs(
    options: ReviewJobOptions,
    files: list[UploadFile],
    model_choices: list[str],
    owner_id: int | None = None,
    web_base_url: str | None = None,
) -> list[dict[str, Any]]:
    """Create one independent job per selected model, sharing the same uploaded inputs."""
    normalized: list[str] = []
    for model in model_choices:
        if model not in normalized:
            normalized.append(model)
    if not normalized:
        raise ValueError("至少选择一个分析模型")

    batch_id = str(uuid.uuid4())
    first_options = options.model_copy(deep=True, update={"model_choice": normalized[0]})
    jobs = [
        await create_job(
            first_options,
            files,
            owner_id=owner_id,
            batch_id=batch_id,
            web_base_url=web_base_url,
        )
    ]
    seed_inputs = sorted(
        path for path in (_job_dir(jobs[0]["job_id"]) / "inputs").glob("*")
        if path.suffix.lower() in {".xlsx", ".csv"}
    )
    for model in normalized[1:]:
        next_options = options.model_copy(
            deep=True,
            update={
                "model_choice": model,
                "manual_asins": list(options.manual_asins or []),
            },
        )
        jobs.append(await create_job(
            next_options,
            [],
            owner_id=owner_id,
            seed_inputs=seed_inputs,
            batch_id=batch_id,
            web_base_url=web_base_url,
        ))
    return jobs


def process_queued_job(job_id: str) -> None:
    """Run one claimed job through the local Skill; the claim records its executor."""
    directory = _job_dir(job_id)
    status = get_job(job_id)
    if not status:
        raise ValueError("任务不存在")
    if status["status"] not in {"queued", "failed"}:
        raise ValueError(f"任务状态不可接管: {status['status']}")
    options = ReviewJobOptions.model_validate_json((directory / "options.json").read_text(encoding="utf-8"))
    _uploaded_inputs = list((directory / "inputs").glob("mcp-*.csv"))
    if options.source_mode in {"mcp", "mixed"} and not _uploaded_inputs:
        requested = [options.product_asin, *options.competitor_asins]
        missing = [asin for asin in requested if not (directory / "inputs" / f"mcp-{asin.upper()}.csv").is_file()]
        cache_hits = _restore_mcp_cache(job_id, options) if missing else []
        if cache_hits:
            _update(job_id, metrics={"cache_hit": True, "cache_asins": len(cache_hits), "new_mcp_requests": 0})
    saved = [str(path) for path in sorted((directory / "inputs").glob("*")) if path.suffix.lower() in {".xlsx", ".csv"}]
    executor = str(status.get("executor") or "agent")
    _update(job_id, status="running", stage="agent_claimed", progress=3, message=f"{executor} 已接管任务，正在调用 Review Intelligence Skill", error=None)
    _run_job(job_id, options, saved)
    _attempt_hermes_rescue(job_id, options, saved)
    final_status = get_job(job_id)
    if final_status and final_status.get("status") == "failed":
        raise RuntimeError(final_status.get("error") or "评论分析任务失败")


def claim_agent_job(
    job_id: str, executor: str, dispatch_generation: str | None = None,
    *, launch_worker: bool = True,
) -> dict[str, Any]:
    directory = _job_dir(job_id)
    status = get_job(job_id)
    if not status:
        raise ValueError("任务不存在")
    expected_generation = status.get("metrics", {}).get("dispatch_generation")
    if expected_generation and dispatch_generation != expected_generation:
        raise ValueError("该接管请求属于旧分发代次，已拒绝")
    if status.get("status") not in {"queued", "failed"}:
        raise ValueError(f"任务状态不可接管：{status.get('status')}")
    claimed = _update(job_id, status="running", stage="agent_claimed", progress=max(3, int(status.get("progress", 0))), executor=executor, message=f"{executor} 已接管任务，正在调用 Review Intelligence Skill", error=None)
    api_root = Path(__file__).resolve().parents[2]
    if not launch_worker:
        metrics = {**claimed.get("metrics", {}), "hermes_claimed": True, "worker_execution_pid": None}
        _append_audit_event(job_id, "hermes_skill_claimed", {
            "dispatch_generation": dispatch_generation,
        })
        return _update(
            job_id, metrics=metrics,
            message="Hermes 已认领任务，正在通过 Review Intelligence Skill 启动执行进程",
        )
    command = [sys.executable, str(api_root / "scripts" / "run_review_job_worker.py"), job_id]
    creation_flags = 0
    if os.name == "nt":
        creation_flags = subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP
    process = subprocess.Popen(
        command,
        cwd=api_root,
        stdin=subprocess.DEVNULL,
        stdout=(directory / "job-worker.log").open("a", encoding="utf-8"),
        stderr=subprocess.STDOUT,
        creationflags=creation_flags,
        close_fds=True,
    )
    metrics = {**claimed.get("metrics", {}), "worker_execution_pid": process.pid}
    return _update(job_id, metrics=metrics, message=f"{executor} 已接管任务，独立工作进程 {process.pid} 正在运行")


def register_agent_execution(
    job_id: str, *, executor: str, execution_id: str, worker_pid: int,
    dispatch_generation: str,
) -> dict[str, Any]:
    status = get_job(job_id)
    if not status:
        raise ValueError("任务不存在")
    expected_generation = status.get("metrics", {}).get("dispatch_generation")
    if not expected_generation or dispatch_generation != expected_generation:
        raise ValueError("该执行登记属于旧分发代次，已拒绝")
    if status.get("status") != "running":
        raise ValueError(f"任务状态不可登记执行器：{status.get('status')}/{status.get('stage')}")
    if status.get("executor") != executor:
        raise ValueError("执行器与任务认领记录不一致")
    existing_pid = status.get("metrics", {}).get("worker_execution_pid")
    if existing_pid not in {None, worker_pid}:
        raise ValueError("任务已登记其他工作进程，拒绝重复执行")
    metrics = {
        **status.get("metrics", {}),
        "worker_execution_pid": worker_pid,
        "hermes_execution_id": execution_id,
        "hermes_skill_started": True,
    }
    _append_audit_event(job_id, "hermes_skill_started", {
        "execution_id": execution_id, "worker_pid": worker_pid,
        "dispatch_generation": dispatch_generation,
    })
    return _update(
        job_id, execution_id=execution_id, metrics=metrics,
        message=f"Hermes 已启动 Review Intelligence Skill，独立工作进程 {worker_pid} 正在运行",
    )


def register_worker_runtime_pid(
    job_id: str, *, executor: str, worker_pid: int, dispatch_generation: str,
) -> dict[str, Any]:
    """Replace the launcher PID with the interpreter PID reported by the worker itself."""
    status = get_job(job_id)
    if not status:
        raise ValueError("任务不存在")
    expected_generation = status.get("metrics", {}).get("dispatch_generation")
    if not expected_generation or dispatch_generation != expected_generation:
        raise ValueError("Worker运行登记属于旧分发代次，已拒绝")
    if status.get("status") != "running" or status.get("executor") != executor:
        raise ValueError("Worker运行登记与当前任务状态不一致")
    metrics = dict(status.get("metrics", {}))
    launcher_pid = metrics.get("worker_execution_pid")
    metrics.update({
        "worker_launcher_pid": launcher_pid,
        "worker_execution_pid": worker_pid,
        "worker_runtime_pid": worker_pid,
    })
    _append_audit_event(job_id, "worker_runtime_started", {
        "executor": executor,
        "launcher_pid": launcher_pid,
        "worker_pid": worker_pid,
        "dispatch_generation": dispatch_generation,
    })
    return _update(
        job_id, execution_id=str(worker_pid), metrics=metrics,
        message=f"{executor} 已接管任务，Skill 工作进程 {worker_pid} 正在运行",
    )


def run_claimed_job(job_id: str) -> None:
    """Run an already claimed job in a process independent of API hot reload."""
    directory = _job_dir(job_id)
    status = get_job(job_id)
    if not status or status.get("status") != "running":
        raise ValueError("任务尚未被智能体认领")
    options = ReviewJobOptions.model_validate_json((directory / "options.json").read_text(encoding="utf-8"))
    saved = [str(path) for path in sorted((directory / "inputs").glob("*")) if path.suffix.lower() in {".xlsx", ".csv"}]
    _run_job(job_id, options, saved)
    _attempt_hermes_rescue(job_id, options, saved)
    final_status = get_job(job_id)
    if final_status and final_status.get("status") == "failed":
        raise RuntimeError(final_status.get("error") or "评论分析任务失败")


def _hermes_quality_issues(status: dict[str, Any], options: ReviewJobOptions, directory: Path) -> list[str]:
    issues: list[str] = []
    if status.get("status") == "failed":
        issues.append(f"task_failed:{status.get('stage') or 'unknown'}")
    metrics = status.get("metrics", {}) if isinstance(status.get("metrics"), dict) else {}
    total_batches = int(metrics.get("total_batches") or 0)
    incomplete_batches = int(metrics.get("failed_batches") or 0) + int(metrics.get("skipped_batches") or 0)
    threshold = float(getattr(get_settings(), "review_intelligence_hermes_partial_threshold", 0.3))
    if total_batches and incomplete_batches / total_batches > threshold:
        issues.append(f"batch_incomplete_ratio:{incomplete_batches / total_batches:.3f}")
    effective = int((status.get("summary") or {}).get("kpis", {}).get("effective_reviews") or 0)
    if effective >= 20:
        summary = status.get("summary") or {}
        if not summary.get("top_pains"):
            issues.append("empty_top_pains")
        if not summary.get("top_scenes"):
            issues.append("empty_top_scenes")
    enrichment = directory / "enrichment"
    if options.fetch_product_detail and not (enrichment / "商品数据.json").is_file():
        issues.append("missing_product_enrichment")
    if (options.fetch_keyword_overview or options.fetch_keyword_detail) and not (enrichment / "关键词数据.json").is_file():
        issues.append("missing_keyword_enrichment")
    if options.fetch_sales_trend and not (enrichment / "销量数据.json").is_file():
        issues.append("missing_sales_enrichment")
    return issues


def _supervise_hermes_stage(
    job_id: str, options: ReviewJobOptions, stage: str, facts: dict[str, Any],
) -> dict[str, Any]:
    """Run deterministic gates; optionally ask Hermes to review healthy stages."""
    if options.execution_owner != "hermes":
        return {"action": "continue", "reason": "local worker", "batch_size": None, "concurrency": None}
    status = get_job(job_id) or {}
    metrics = dict(status.get("metrics", {}))
    history = list(metrics.get("hermes_stage_reviews") or [])
    blockers: list[str] = []
    if stage == "data_acquisition":
        if int(facts.get("input_files") or 0) <= 0:
            blockers.append("no_input_files")
        if int(facts.get("degraded_asins") or 0) > 0:
            blockers.append("degraded_asins")
    elif stage == "cleaning_and_planning" and int(facts.get("selected_reviews") or 0) <= 0:
        blockers.append("no_selected_reviews")
    elif stage == "model_analysis":
        if float(facts.get("coverage") or 0) < 1:
            blockers.append("incomplete_coverage")
        if int(facts.get("failed_batches") or 0) or int(facts.get("skipped_batches") or 0):
            blockers.append("incomplete_batches")
    elif stage == "aggregation" and not facts.get("label_mapping_present"):
        blockers.append("missing_label_mapping")
    elif stage == "report_generation":
        for artifact in ("report_xlsx", "raw_xlsx", "markdown", "structured_json"):
            if not facts.get(artifact):
                blockers.append(f"missing_{artifact}")
    elif stage == "final_quality_gate":
        if float(facts.get("coverage") or 0) < 1:
            blockers.append("incomplete_coverage")
        if int(facts.get("incomplete_batches") or 0):
            blockers.append("incomplete_batches")
        if int(facts.get("download_count") or 0) < 3:
            blockers.append("missing_downloads")
        if not facts.get("has_summary"):
            blockers.append("missing_summary")

    supervision_enabled = bool(getattr(
        get_settings(), "review_intelligence_hermes_stage_supervision_enabled", False,
    ))
    if not supervision_enabled:
        decision = {
            "action": "pause" if blockers else "continue",
            "reason": "; ".join(blockers) if blockers else "deterministic quality gate passed",
            "batch_size": None, "concurrency": None,
        }
        if blockers:
            _update(
                job_id, metrics={**metrics, "deterministic_stage_blockers": blockers},
                message=f"{stage} 阶段确定性质量门禁未通过，任务已保留断点并暂停",
            )
            raise JobPausedError(f"确定性质量门禁暂停任务：{decision['reason']}")
        return decision
    try:
        decision = request_review_stage_supervision({
            "contract": "review-intelligence-hermes-stage-v1",
            "job_id": job_id,
            "stage": stage,
            "model_choice": options.model_choice,
            "runtime_limits": {
                "batch_size": options.max_reviews_per_batch,
                "concurrency": options.concurrency,
            },
            "technical_facts": facts,
            "constraints": {
                "no_review_text": True,
                "no_credentials": True,
                "no_source_changes": True,
                "no_model_switch": True,
                "no_skipping_reviews": True,
            },
        })
    except Exception as exc:
        history.append({"stage": stage, "action": "pause", "reason": _safe_error_message(exc, 300)})
        _update(
            job_id, metrics={**metrics, "hermes_stage_reviews": history[-30:]},
            message=f"Hermes 在 {stage} 阶段不可用，任务已保留断点并暂停",
        )
        raise JobPausedError(f"Hermes 阶段监督失败：{_safe_error_message(exc, 300)}") from exc
    requested_action = decision["action"]
    if blockers:
        decision["action"] = "pause"
        decision["reason"] = "; ".join(blockers)
    elif decision["action"] == "pause":
        decision["action"] = "continue"
        decision["reason"] = "确定性质量门禁确认阶段完整；忽略无指标依据的暂停建议"
    entry = {
        "stage": stage, "action": decision["action"], "reason": decision["reason"],
        "requested_action": requested_action, "deterministic_blockers": blockers,
        "batch_size": decision.get("batch_size"), "concurrency": decision.get("concurrency"),
        "checked_at": datetime.now(timezone.utc).isoformat(),
    }
    history.append(entry)
    _write_json(_job_dir(job_id) / "hermes-supervision" / f"{len(history):02d}-{stage}.json", entry)
    _update(
        job_id, metrics={**metrics, "hermes_stage_reviews": history[-30:], "hermes_last_stage": stage,
                         "hermes_last_action": decision["action"]},
        message=f"Hermes 已完成 {stage} 阶段检查：{decision['action']}",
    )
    if decision["action"] == "pause":
        raise JobPausedError(f"Hermes 暂停任务：{decision['reason']}")
    return decision


def _attempt_hermes_rescue(job_id: str, options: ReviewJobOptions, saved_files: list[str]) -> bool:
    settings = get_settings()
    if not options.hermes_rescue or not getattr(settings, "review_intelligence_hermes_rescue_enabled", False):
        return False
    status = get_job(job_id)
    if not status:
        return False
    directory = _job_dir(job_id)
    issues = _hermes_quality_issues(status, options, directory)
    if not issues:
        return False
    metrics = dict(status.get("metrics", {}))
    attempts = int(metrics.get("hermes_rescue_attempts") or 0)
    max_attempts = max(0, int(getattr(settings, "review_intelligence_hermes_rescue_max_attempts", 1)))
    if attempts >= max_attempts:
        _write_hermes_incident(
            job_id, status=status, options=options, issues=issues, decision=None,
            reason="Hermes 自动恢复次数已用尽，需要开发人员检查程序缺陷",
        )
        return False

    previous_status = str(status.get("status") or "failed")
    previous_stage = str(status.get("stage") or "failed")
    _update(
        job_id, status="running", stage="hermes_diagnosing", executor="hermes_supervisor",
        metrics={**metrics, "hermes_rescue_attempts": attempts + 1, "hermes_quality_issues": issues},
        message="质量门禁未通过，Hermes 正在诊断可恢复的运行问题", error=None,
    )
    try:
        decision = request_review_rescue({
            "contract": "review-intelligence-hermes-rescue-v1",
            "task_status": previous_status,
            "stage": previous_stage,
            "issues": issues,
            "error": str(status.get("error") or "")[:800],
            "model_choice": options.model_choice,
            "source_mode": options.source_mode,
            "batch_size": options.max_reviews_per_batch,
            "concurrency": options.concurrency,
            "metrics": {
                key: metrics.get(key) for key in (
                    "total_batches", "completed_batches", "failed_batches", "skipped_batches",
                    "completed_reviews", "failed_reviews", "skipped_reviews", "xydc_requests", "mcp_requests",
                ) if key in metrics
            },
            "available_artifacts": {
                "review_cache": (directory / "mcp-stream").is_dir() or options.source_mode == "xlsx",
                "skill_checkpoint": (directory / "skill-workspace" / "runs").is_dir(),
                "product_enrichment": (directory / "enrichment" / "商品数据.json").is_file(),
                "keyword_enrichment": (directory / "enrichment" / "关键词数据.json").is_file(),
                "sales_enrichment": (directory / "enrichment" / "销量数据.json").is_file(),
            },
        })
    except Exception as exc:
        rescue_metrics = dict((get_job(job_id) or {}).get("metrics", {}))
        _update(
            job_id, status=previous_status, stage=previous_stage,
            metrics={**rescue_metrics, "hermes_rescue_error": _safe_error_message(exc, 500)},
            message="Hermes 诊断失败，已保留原任务状态和缓存",
            error=status.get("error"),
        )
        _write_hermes_incident(
            job_id, status=get_job(job_id) or status, options=options, issues=issues,
            decision=None, reason=f"Hermes 诊断调用失败：{_safe_error_message(exc, 500)}",
        )
        return False

    _write_json(directory / "hermes-rescue.json", {
        "contract": "review-intelligence-hermes-rescue-v1",
        "issues": issues, "decision": decision,
        "created_at": datetime.now(timezone.utc).isoformat(),
    })
    rescue_metrics = dict((get_job(job_id) or {}).get("metrics", {}))
    rescue_metrics.update({"hermes_action": decision["action"], "hermes_reason": decision["reason"]})
    if decision["action"] == "stop":
        _update(
            job_id, status=previous_status, stage=previous_stage, metrics=rescue_metrics,
            message="Hermes 判定需要人工处理，未自动重跑",
            error=status.get("error"),
        )
        _write_hermes_incident(
            job_id, status=get_job(job_id) or status, options=options,
            issues=issues, decision=decision, reason=decision["reason"],
        )
        return False
    aggregation_error = str(status.get("error") or "").lower()
    aggregation_format_failure = (
        str(metrics.get("failure_stage") or previous_stage) == "aggregation"
        and any(token in aggregation_error for token in (
            "invalid json", "parents must", "parent labels cannot", "mappings must",
            "taxonomy contains generic", "mapping must", "non-empty array",
        ))
    )
    if aggregation_format_failure:
        rescue_metrics.update({
            "consolidation_safe_mode": True,
            "consolidation_concurrency": 1,
            "consolidation_taxonomy_chunk": 30,
            "consolidation_assignment_chunk": 10,
        })
    updated = options.model_copy(update={
        "max_reviews_per_batch": max(1, min(options.max_reviews_per_batch, decision.get("batch_size") or options.max_reviews_per_batch)),
        "concurrency": max(1, min(options.concurrency, decision.get("concurrency") or options.concurrency)),
        "hermes_rescue": False,
    })
    (directory / "options.json").write_text(updated.model_dump_json(indent=2), encoding="utf-8")
    try:
        run_dir = _find_run_dir(directory / "skill-workspace")
        rescue_metrics["resume_run_dir"] = str(run_dir)
    except RuntimeError:
        pass
    _update(
        job_id, status="running", stage="hermes_resuming", executor="hermes_supervisor",
        metrics=rescue_metrics,
        message=(
            "Hermes 已启用归并安全模式（单并发、小分块），正在从分类断点继续"
            if aggregation_format_failure else
            f"Hermes 已选择 {decision['action']}，正在复用缓存与断点重新执行"
        ),
        error=None,
    )
    _append_audit_event(job_id, "hermes_recovery_started", {
        "attempt": attempts + 1,
        "action": decision["action"],
        "model_choice": options.model_choice,
        "batch_size": updated.max_reviews_per_batch,
        "concurrency": updated.concurrency,
        "aggregation_safe_mode": aggregation_format_failure,
    })
    _run_job(job_id, updated, saved_files)
    final = get_job(job_id) or {}
    final_metrics = dict(final.get("metrics", {}))
    _update(job_id, metrics={**final_metrics, "hermes_rescue_completed": final.get("status") == "completed"})
    if final.get("status") != "completed" and attempts + 1 < max_attempts:
        retry_options = updated.model_copy(update={"hermes_rescue": True})
        (directory / "options.json").write_text(retry_options.model_dump_json(indent=2), encoding="utf-8")
        _append_audit_event(job_id, "hermes_recovery_retry", {
            "next_attempt": attempts + 2, "model_choice": retry_options.model_choice,
        })
        return _attempt_hermes_rescue(job_id, retry_options, saved_files)
    if final.get("status") != "completed":
        _write_hermes_incident(
            job_id, status=get_job(job_id) or final, options=updated,
            issues=_hermes_quality_issues(final, updated, directory) or issues,
            decision=decision, reason="Hermes 运行时恢复后任务仍未完成",
        )
    else:
        _append_audit_event(job_id, "hermes_recovery_completed", {
            "attempt": attempts + 1, "model_choice": updated.model_choice,
        })
    return final.get("status") == "completed"


def retry_codex_dispatch(
    job_id: str, model_choice: str | None = None,
    execution_owner: str | None = None, hermes_rescue: bool | None = None,
) -> dict[str, Any]:
    status = get_job(job_id)
    if not status:
        raise ValueError("任务不存在")
    if status.get("status") == "abandoned":
        raise ValueError("任务已放弃，不可断点续跑")
    failure_artifact = _job_dir(job_id) / "enrichment" / "标签归一映射.json.failure.json"
    if (
        str(status.get("metrics", {}).get("failure_stage") or status.get("stage") or "") == "aggregation"
        and ("invalid JSON" in str(status.get("error") or "") or failure_artifact.is_file())
    ):
        metrics = dict(status.get("metrics", {}))
        metrics.update({
            "consolidation_safe_mode": True,
            "consolidation_concurrency": 1,
            "consolidation_taxonomy_chunk": 30,
            "consolidation_assignment_chunk": 10,
        })
        status = _update(
            job_id, metrics=metrics,
            message="已为归并结构错误启用安全模式，准备从分类断点继续",
        )
    original_stage = str(status.get("stage", ""))
    resume_stage = str(status.get("metrics", {}).get("failure_stage") or status.get("metrics", {}).get("pause_from_stage") or original_stage)
    stage = str(status.get("stage", ""))
    stale_dispatch = False
    if stage in {"dispatching_codex", "dispatching_agent", "agent_claimed", "planning", "model", "aggregation", "reporting"}:
        metrics = status.get("metrics", {}) or {}
        worker_pid = metrics.get("worker_execution_pid")
        if worker_pid:
            stale_dispatch = not _process_is_alive(worker_pid)
        elif status.get("status") == "queued" and stage in {"dispatching_codex", "dispatching_agent"}:
            stale_dispatch = _seconds_since(status.get("updated_at")) > max(60, get_settings().review_intelligence_dispatch_stale_seconds)
        elif status.get("status") == "running":
            stale_dispatch = _seconds_since(status.get("updated_at")) > max(600, get_settings().review_intelligence_worker_stale_seconds)
    failed_dispatch = status.get("status") == "failed" and (stage.startswith("codex_") or stage.startswith("agent_"))
    resume_value = status.get("metrics", {}).get("resume_run_dir")
    if status.get("status") in {"failed", "paused"} and not resume_value:
        workspace = _job_dir(job_id) / "skill-workspace"
        candidates = sorted((workspace / "runs").glob("*/checkpoint.json"), key=lambda item: item.stat().st_mtime, reverse=True)
        if candidates:
            candidate = candidates[0].parent
            required = (candidate / "manifest.json", candidate / "batch-plan.jsonl", candidate / "raw-reviews.jsonl", candidate / "checkpoint.json")
            if all(path.is_file() for path in required):
                resume_value = str(candidate)
                metrics = dict(status.get("metrics", {}))
                metrics["resume_run_dir"] = resume_value
                status = _update(job_id, metrics=metrics, message="已自动发现有效断点，可继续未完成阶段")
    paused_analysis = status.get("status") == "paused" and isinstance(resume_value, str) and Path(resume_value).is_dir()
    failed_analysis = status.get("status") == "failed" and isinstance(resume_value, str) and Path(resume_value).is_dir()
    source_checkpoint = any((_job_dir(job_id) / "mcp-stream").glob("*/reviews.ndjson"))
    resumable_source = status.get("status") in {"failed", "paused"} and source_checkpoint
    enrichment_error = str(status.get("error") or "")
    resumable_xydc = (
        status.get("status") in {"failed", "paused"}
        and resume_stage == "fetching_xydc"
        and any(marker in enrichment_error for marker in (
            "MCP返回空响应", "MCP返回的响应不是有效JSON", "MCP服务暂时不可用",
            "MCP网络请求失败", "HTTP 429", "Expecting value",
        ))
    )
    stalled_running = status.get("status") == "running" and stale_dispatch
    if not failed_dispatch and not failed_analysis and not paused_analysis and not resumable_source and not resumable_xydc and not stale_dispatch and not stalled_running:
        raise ValueError("当前任务没有可恢复的MCP或模型断点")
    if status.get("status") == "paused" and _process_is_alive(status.get("metrics", {}).get("worker_execution_pid")):
        raise ValueError("旧工作进程仍在运行，暂停完成前不可重复接管")
    if model_choice is not None or execution_owner is not None or hermes_rescue is not None:
        options_path = _job_dir(job_id) / "options.json"
        options = ReviewJobOptions.model_validate_json(options_path.read_text(encoding="utf-8"))
        changes: dict[str, Any] = {}
        if model_choice is not None:
            changes["model_choice"] = model_choice
        if execution_owner is not None:
            changes["execution_owner"] = execution_owner
            changes["hermes_rescue"] = execution_owner == "hermes"
        if hermes_rescue is not None:
            changes["hermes_rescue"] = hermes_rescue
        updated = options.model_copy(update=changes)
        _write_json(options_path, updated.model_dump(mode="json"))
        metrics = dict(status.get("metrics", {}))
        if model_choice is not None:
            metrics["resume_model_choice"] = model_choice
            metrics["resume_model_changed"] = model_choice != options.model_choice
        if execution_owner is not None:
            metrics["resume_execution_owner"] = execution_owner
        if hermes_rescue is not None:
            metrics["resume_recovery_owner"] = "hermes" if hermes_rescue else "local_skill_worker"
        owner = "Hermes" if updated.execution_owner == "hermes" else "本地 Skill Worker"
        status = _update(job_id, metrics=metrics, message=f"断点续跑已选择 {owner} 接管")
    if stalled_running:
        metrics = dict(status.get("metrics", {}))
        workspace = _job_dir(job_id) / "skill-workspace"
        candidates = sorted((workspace / "runs").glob("*/checkpoint.json"), key=lambda item: item.stat().st_mtime, reverse=True)
        if candidates:
            run_dir = candidates[0].parent
            required = (run_dir / "manifest.json", run_dir / "batch-plan.jsonl", run_dir / "raw-reviews.jsonl")
            if all(path.is_file() for path in required):
                metrics["resume_run_dir"] = str(run_dir)
        _update(job_id, status="failed", stage="agent_stalled", metrics=metrics, message="检测到旧执行进程已退出，正在从断点安全恢复任务", error=None)
    if failed_analysis and resume_stage == "model":
        options = ReviewJobOptions.model_validate_json((_job_dir(job_id) / "options.json").read_text(encoding="utf-8"))
        split_count = _split_failed_batches(Path(resume_value), options.max_reviews_per_batch)
        if split_count:
            metrics = dict((get_job(job_id) or {}).get("metrics", {}))
            metrics["split_failed_batches"] = split_count
            _update(job_id, metrics=metrics, message=f"已将 {split_count} 个失败批次按每批 {options.max_reviews_per_batch} 条拆分，准备断点续跑", error=None)
    options = ReviewJobOptions.model_validate_json((_job_dir(job_id) / "options.json").read_text(encoding="utf-8"))
    # The selected owner is persisted above; let dispatch read the durable job
    # configuration so restarts and tests follow the same source of truth.
    _dispatch_to_agent(job_id)
    return get_job(job_id) or status


def _run(command: list[str], *, cwd: Path | None = None, env_overrides: dict[str, str] | None = None) -> str:
    environment = {**os.environ, **(env_overrides or {})}
    completed = subprocess.run(command, cwd=cwd, env=environment, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if completed.returncode != 0:
        detail = (completed.stderr or completed.stdout or "").strip()
        if not detail:
            # 子进程静默失败（实测 node 构建会这样）时，至少把"跑的是谁、退出码、在哪跑的"写进错误，
            # 别再只报一句"命令执行失败"，否则线上无法定位。
            who = " ".join(Path(part).name for part in command[:2] if part)
            detail = f"{who} 无输出即失败（退出码 {completed.returncode}，cwd={cwd or Path.cwd()}）"
        raise RuntimeError(detail[-3000:])
    return completed.stdout


def _drop_inspect_dump(output: Path) -> None:
    """node 工作簿库不看开关也会在产物旁写 <output>.inspect.ndjson（实测 31MB/次），生成后清掉，避免任务目录膨胀。"""
    dump = Path(f"{output}.inspect.ndjson")
    try:
        if dump.is_file():
            dump.unlink()
    except OSError as exc:  # noqa: BLE001  清理失败不影响报告生成
        logger.warning("清理工作簿自检转储失败 %s: %s", dump.name, exc)


# 归并的每类请求都要喂入该类型的全部细标签，单类耗时远高于批次分析；
# 这里给归并一个独立的固定超时，不跟随「单批超时」设置（两者口径不同）。
_CONSOLIDATION_TIMEOUT_SECONDS = 600


def _run_label_consolidation_with_progress(
    command: list[str], job_id: str, partial_path: Path, *, env_overrides: dict[str, str] | None = None,
) -> None:
    environment = {**os.environ, **(env_overrides or {})}
    # 不要把长时间运行的归并进程 stdout/stderr 接到 PIPE 后再等结束时
    # 一次性 communicate：模型输出较多时管道会写满，子进程阻塞，进度就
    # 会永久停在 0/5。改为写任务旁路日志，既保留诊断又不会阻塞工作流。
    log_path = partial_path.with_suffix(".log")
    log_handle = log_path.open("a", encoding="utf-8", errors="replace")
    process = subprocess.Popen(
        command, env=environment, stdout=log_handle, stderr=subprocess.STDOUT,
        text=True, encoding="utf-8", errors="replace",
    )
    last_completed = -1
    while process.poll() is None:
        control_status = (get_job(job_id) or {}).get("status")
        if control_status in {"pause_requested", "abandoned"}:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)
            log_handle.close()
            if control_status == "abandoned":
                raise JobAbandonedError("任务已由用户放弃")
            raise JobPausedError("任务已由用户暂停")
        completed = 0
        total_groups = 5
        if partial_path.is_file():
            try:
                partial = json.loads(partial_path.read_text(encoding="utf-8"))
                completed = len(partial.get("completed_types", []))
                # 归并按 (类型, 场景编码) 分桶后桶数不再固定为 5，用进度文件里的实际桶数
                total_groups = int(partial.get("total_types") or total_groups)
            except (OSError, json.JSONDecodeError, TypeError):
                completed = 0
        total_groups = max(total_groups, completed, 1)
        if completed != last_completed:
            _update(
                job_id, stage="aggregation",
                progress=min(87, 82 + round(completed / total_groups * 5)),
                message=f"模型正在全局归并细标签并校验完整性：已完成 {completed} / {total_groups} 组",
            )
            last_completed = completed
        time.sleep(1)
    process.wait()
    log_handle.close()
    if process.returncode != 0:
        try:
            detail = log_path.read_text(encoding="utf-8", errors="replace")[-3000:]
        except OSError:
            detail = ""
        raise RuntimeError((detail or "标签归并执行失败").strip())


def _run_model_with_progress(command: list[str], job_id: str, run_dir: Path, total_reviews: int, *, env_overrides: dict[str, str] | None = None) -> None:
    batch_sizes = {
        row["batch_id"]: int(row.get("review_count", 0))
        for row in (
            json.loads(line) for line in (run_dir / "batch-plan.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()
        )
    }
    environment = {**os.environ, **(env_overrides or {})}
    log_dir = run_dir / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    stdout_log = log_dir / "execute-local.stdout.log"
    stderr_log = log_dir / "execute-local.stderr.log"
    # Redirect child stdout/stderr to files instead of PIPE. Reading a PIPE only
    # after the child exits deadlocks once the OS pipe buffer fills (e.g. a long
    # traceback from a failed batch), which froze workers indefinitely.
    with open(stdout_log, "w", encoding="utf-8", errors="replace") as stdout_file, \
         open(stderr_log, "w", encoding="utf-8", errors="replace") as stderr_file:
        process = subprocess.Popen(command, env=environment, stdout=stdout_file, stderr=stderr_file)
        last_state: tuple[int, int, int] | None = None
        while process.poll() is None:
            current_status = get_job(job_id) or {}
            if current_status.get("status") in {"pause_requested", "abandoned"}:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=5)
                checkpoint_path = run_dir / "checkpoint.json"
                if checkpoint_path.is_file():
                    checkpoint = _read_json(checkpoint_path)
                    for state in checkpoint.get("batches", {}).values():
                        if isinstance(state, dict) and state.get("status") == "running":
                            state.update({"status": "pending", "attempts": 0, "error": None})
                    checkpoint["status"] = "abandoned" if current_status.get("status") == "abandoned" else "paused"
                    _write_json(checkpoint_path, checkpoint)
                if current_status.get("status") == "abandoned":
                    raise JobAbandonedError("任务已由用户放弃")
                raise JobPausedError("任务已由用户暂停")
            checkpoint_path = run_dir / "checkpoint.json"
            if checkpoint_path.is_file():
                checkpoint = _read_json(checkpoint_path)
                completed_ids = [
                    batch_id for batch_id, state in checkpoint.get("batches", {}).items()
                    if isinstance(state, dict) and state.get("status") == "completed"
                ]
                failed_ids = [batch_id for batch_id, state in checkpoint.get("batches", {}).items() if isinstance(state, dict) and state.get("status") == "failed"]
                running_ids = [batch_id for batch_id, state in checkpoint.get("batches", {}).items() if isinstance(state, dict) and state.get("status") == "running"]
                processed = sum(batch_sizes.get(batch_id, 0) for batch_id in completed_ids)
                state_signature = (processed, len(running_ids), len(failed_ids))
                if state_signature != last_state:
                    progress = 38 + round(40 * processed / total_reviews) if total_reviews else 38
                    current_metrics = (get_job(job_id) or {}).get("metrics", {})
                    _update(job_id, processed=processed, total=total_reviews, progress=min(77, progress), metrics={**current_metrics, "completed_batches": len(completed_ids), "running_batches": len(running_ids), "failed_batches": len(failed_ids), "total_batches": len(batch_sizes)}, message=f"大模型评论分析中：已处理 {processed} / {total_reviews} 条评论（完成批次 {len(completed_ids)}，运行中 {len(running_ids)}，待处理 {len(failed_ids)}，共 {len(batch_sizes)} 批）")
                    last_state = state_signature
            time.sleep(1)
        process.wait()
    if process.returncode != 0:
        stderr_text = stderr_log.read_text(encoding="utf-8", errors="replace") if stderr_log.is_file() else ""
        stdout_text = stdout_log.read_text(encoding="utf-8", errors="replace") if stdout_log.is_file() else ""
        raise RuntimeError((stderr_text or stdout_text or "本地模型执行失败").strip()[-3000:])


def _is_model_circuit_breaker_error(error: Exception | str) -> bool:
    text = str(error).lower().replace(" ", "")
    return '"circuit_breaker_triggered":true' in text or "consecutive_batch_failures" in text


def _has_model_protocol_failure(run_dir: Path) -> bool:
    """Return true when shrinking a batch cannot fix the recorded failure."""
    checkpoint_path = run_dir / "checkpoint.json"
    if not checkpoint_path.is_file():
        return False
    try:
        checkpoint = _read_json(checkpoint_path)
    except (OSError, json.JSONDecodeError):
        return False
    return any(
        isinstance(state, dict)
        and state.get("status") == "failed"
        and "ProviderProtocolError" in str(state.get("error") or "")
        for state in checkpoint.get("batches", {}).values()
    )


def _find_run_dir(workspace: Path) -> Path:
    candidates = sorted((workspace / "runs").glob("*/manifest.json"), key=lambda item: item.stat().st_mtime, reverse=True)
    if not candidates:
        raise RuntimeError("Skill未生成运行清单")
    return candidates[0].parent


def _completed_reviews(run_dir: Path) -> int:
    checkpoint_path = run_dir / "checkpoint.json"
    plan_path = run_dir / "batch-plan.jsonl"
    if not checkpoint_path.is_file() or not plan_path.is_file():
        return 0
    checkpoint = _read_json(checkpoint_path)
    sizes = {row["batch_id"]: int(row.get("review_count", 0)) for row in (json.loads(line) for line in plan_path.read_text(encoding="utf-8").splitlines() if line.strip())}
    return sum(sizes.get(batch_id, 0) for batch_id, state in checkpoint.get("batches", {}).items() if isinstance(state, dict) and state.get("status") == "completed")


def _completed_batch_model_counts(run_dir: Path) -> dict[str, int]:
    """Count reviews by the model that actually produced each accepted batch."""
    checkpoint_path = run_dir / "checkpoint.json"
    plan_path = run_dir / "batch-plan.jsonl"
    if not checkpoint_path.is_file() or not plan_path.is_file():
        return {}
    checkpoint = _read_json(checkpoint_path)
    sizes = {
        row["batch_id"]: int(row.get("review_count", 0))
        for row in (
            json.loads(line) for line in plan_path.read_text(encoding="utf-8").splitlines()
            if line.strip()
        )
    }
    counts: dict[str, int] = defaultdict(int)
    for batch_id, state in checkpoint.get("batches", {}).items():
        if not isinstance(state, dict) or state.get("status") != "completed":
            continue
        output_path = Path(str(state.get("output_file") or run_dir / "batches" / f"{batch_id}.json"))
        if not output_path.is_file():
            continue
        try:
            output = json.loads(output_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        provider = str(output.get("provider") or "未记录")
        counts[provider] += sizes.get(batch_id, len(output.get("reviews", [])))
    return dict(sorted(counts.items()))


def _batch_execution_summary(run_dir: Path) -> dict[str, int]:
    checkpoint_path = run_dir / "checkpoint.json"
    plan_path = run_dir / "batch-plan.jsonl"
    if not checkpoint_path.is_file() or not plan_path.is_file():
        return {"total_batches": 0, "completed_batches": 0, "failed_batches": 0, "pending_batches": 0, "skipped_batches": 0, "completed_reviews": 0, "failed_reviews": 0, "pending_reviews": 0, "skipped_reviews": 0}
    checkpoint = _read_json(checkpoint_path)
    sizes = {row["batch_id"]: int(row.get("review_count", 0)) for row in (json.loads(line) for line in plan_path.read_text(encoding="utf-8").splitlines() if line.strip())}
    states = checkpoint.get("batches", {})
    counts = {"completed": 0, "failed": 0, "pending": 0, "skipped": 0}
    reviews = {"completed": 0, "failed": 0, "pending": 0, "skipped": 0}
    for batch_id, size in sizes.items():
        state = states.get(batch_id, {}) if isinstance(states, dict) else {}
        status = str(state.get("status") or "pending") if isinstance(state, dict) else "pending"
        bucket = status if status in counts else "pending"
        counts[bucket] += 1
        reviews[bucket] += size
    return {
        "total_batches": len(sizes), "completed_batches": counts["completed"],
        "failed_batches": counts["failed"], "pending_batches": counts["pending"],
        "skipped_batches": counts["skipped"], "completed_reviews": reviews["completed"],
        "failed_reviews": reviews["failed"], "pending_reviews": reviews["pending"],
        "skipped_reviews": reviews["skipped"],
    }


def _failure_diagnostics(run_dir: Path, execution_summary: dict[str, Any]) -> dict[str, Any]:
    """把失败/待跑的批次整理成"哪几批、哪些 ASIN、各多少条、什么错"。

    失败信息不再只有一句总数：调用方把它写进任务错误信息、metrics 与 失败明细.json。
    """
    plan_path = run_dir / "batch-plan.jsonl"
    checkpoint_path = run_dir / "checkpoint.json"
    size_map: dict[str, int] = {}
    asin_map: dict[str, str] = {}
    if plan_path.is_file():
        for line in plan_path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            try:
                record = json.loads(line)
            except json.JSONDecodeError:
                continue
            batch_id = str(record.get("batch_id") or "")
            if not batch_id:
                continue
            size_map[batch_id] = int(record.get("review_count") or len(record.get("review_hashes") or []))
            asin_map[batch_id] = str(record.get("asin") or "")
    states = (_read_json(checkpoint_path).get("batches") or {}) if checkpoint_path.is_file() else {}
    open_batches: list[dict[str, Any]] = []
    per_asin: dict[str, int] = {}
    for batch_id, size in size_map.items():
        state = states.get(batch_id) if isinstance(states.get(batch_id), dict) else {}
        status = str((state or {}).get("status") or "pending")
        if status == "completed":
            continue
        asin = asin_map.get(batch_id) or "未知ASIN"
        open_batches.append({
            "batch_id": batch_id, "asin": asin, "review_count": size, "status": status,
            "attempts": (state or {}).get("attempts"),
            "error": str((state or {}).get("error") or "")[:200] or None,
        })
        per_asin[asin] = per_asin.get(asin, 0) + size
    error_kinds: dict[str, int] = {}
    error_dir = run_dir / "model-errors"
    for path in sorted(error_dir.glob("*.json")) if error_dir.is_dir() else []:
        info = _read_json(path) or {}
        raw = str(info.get("error") or info.get("error_type") or info.get("reason") or path.stem)
        kind = raw.splitlines()[0][:120] if raw.strip() else path.stem
        error_kinds[kind] = error_kinds.get(kind, 0) + 1
    return {
        "summary": execution_summary,
        "open_batch_count": len(open_batches),
        "open_batches": open_batches[:50],
        "open_reviews_by_asin": per_asin,
        "model_error_kinds": error_kinds,
    }


def _failure_message(detail: dict[str, Any], headline: str, *, tail: str) -> str:
    """把失败明细拼成一句话：哪几批、哪些 ASIN 各多少条、主要错误类型。"""
    asins = detail.get("open_reviews_by_asin") or {}
    asin_txt = "、".join(f"{asin}({count}条)" for asin, count in sorted(asins.items(), key=lambda kv: -kv[1])[:5])
    kinds = detail.get("model_error_kinds") or {}
    kind_txt = "、".join(f"{kind}×{count}" for kind, count in list(kinds.items())[:3])
    parts = [headline]
    batch_count = detail.get("open_batch_count") or 0
    if batch_count:
        parts.append(f"涉及 {batch_count} 个批次" + (f"：{asin_txt}" if asin_txt else ""))
    if kind_txt:
        parts.append(f"主要错误：{kind_txt}")
    parts.append(tail)
    return "；".join(parts)


def _record_failure_detail(job_id: str, detail: dict[str, Any]) -> None:
    """失败明细落盘（任务目录 失败明细.json）+ 挂到 metrics，前端与排障可直接看。"""
    _write_json(_job_dir(job_id) / "失败明细.json", detail)
    metrics = dict((get_job(job_id) or {}).get("metrics", {}))
    metrics["failure_detail"] = {
        "open_batch_count": detail.get("open_batch_count"),
        "open_reviews_by_asin": detail.get("open_reviews_by_asin"),
        "model_error_kinds": detail.get("model_error_kinds"),
        "detail_file": "失败明细.json",
    }
    _update(job_id, metrics=metrics)


def _model_output_token_limits(run_dir: Path, model_choice: str) -> tuple[int, int]:
    plan_path = run_dir / "batch-plan.jsonl"
    if not plan_path.is_file():
        if model_choice.startswith("deepseek_"):
            return 32000, 64000
        if model_choice == "local_qwen":
            return 32000, 48000
        return 20000, 32000
    largest = max((int(json.loads(line).get("review_count", 0)) for line in plan_path.read_text(encoding="utf-8").splitlines() if line.strip()), default=25)
    # Extraction uses non-thinking mode. Start with a bounded budget and only
    # increase it after a genuine truncation; never expose this tuning to users.
    if model_choice.startswith("deepseek_"):
        return max(32000, min(48000, 8000 + largest * 600)), 64000
    if model_choice == "local_qwen":
        return max(32000, min(40000, 12000 + largest * 800)), 48000
    return max(20000, min(24000, 8000 + largest * 800)), 32000


def _reset_run_for_model_switch(run_dir: Path, model_id: str, model_version: str, prompt_version: str) -> bool:
    manifest_path = run_dir / "manifest.json"
    checkpoint_path = run_dir / "checkpoint.json"
    if not manifest_path.is_file() or not checkpoint_path.is_file():
        return False
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    identity = manifest.get("analysis_identity", {})
    if (
        identity.get("model_id") == model_id
        and identity.get("model_version") == model_version
        and identity.get("prompt_version") == prompt_version
    ):
        return False
    checkpoint = _read_json(checkpoint_path)
    if (
        identity.get("model_id") == model_id
        and identity.get("model_version") == model_version
        and identity.get("prompt_version") == "extract-v4"
        and prompt_version == "extract-v5"
    ):
        # extract-v5 changes only the model-facing review identifier. Accepted
        # v4 outputs already contain the same internal semantic contract, so
        # preserve them and use short refs for any remaining batches.
        identity["prompt_version"] = prompt_version
        manifest["analysis_identity"] = identity
        checkpoint["execution_version_key"] = ":".join([
            str(manifest.get("schema_version") or "unconfigured"),
            str(manifest.get("planner_version") or "unconfigured"),
            model_id, model_version, prompt_version,
        ])
        checkpoint["provider"] = {"model_id": model_id, "model_version": model_version}
        _write_json(checkpoint_path, checkpoint)
        _write_json(manifest_path, manifest)
        return False
    batches_root = (run_dir / "batches").resolve()
    for state in checkpoint.get("batches", {}).values():
        if not isinstance(state, dict):
            continue
        output_value = state.get("output_file")
        if output_value:
            output = Path(str(output_value)).resolve()
            if output.is_file() and batches_root in output.parents:
                output.unlink()
        state.clear()
        state.update({"status": "planned", "attempts": 0})
    checkpoint.pop("execution_version_key", None)
    checkpoint.pop("provider", None)
    checkpoint.pop("finished_at", None)
    checkpoint["status"] = "planned"
    identity.update({"model_id": model_id, "model_version": model_version, "prompt_version": prompt_version})
    manifest["analysis_identity"] = identity
    manifest["status"] = "planned"
    _write_json(checkpoint_path, checkpoint)
    _write_json(manifest_path, manifest)
    return True


def _split_failed_batches(run_dir: Path, target_size: int) -> int:
    """Split only failed batches while preserving completed batch outputs."""
    plan_path = run_dir / "batch-plan.jsonl"
    checkpoint_path = run_dir / "checkpoint.json"
    if target_size < 1 or not plan_path.is_file() or not checkpoint_path.is_file():
        return 0
    rows = [json.loads(line) for line in plan_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    checkpoint = _read_json(checkpoint_path)
    states = checkpoint.setdefault("batches", {})
    changed = 0
    replacement: list[dict[str, Any]] = []
    for row in rows:
        batch_id = str(row.get("batch_id", ""))
        state = states.get(batch_id, {})
        hashes = list(row.get("review_hashes", []))
        if (
            not isinstance(state, dict)
            or state.get("status") != "failed"
            or len(hashes) <= 1
            or len(batch_id) > 100
        ):
            # Deeply nested part-NN splits produce batch ids that exceed the
            # Windows path limit when written to batches/ or model-errors/.
            # Keep such batches unsplit: protocol violations are handled by the
            # provider repair retry instead of endless bisection.
            replacement.append(row)
            continue
        # A split must always shrink the review set: if the child parts cover the
        # same reviews as the parent, the identical violation is retried with an
        # ever longer batch id until the >100 char guard stops it, and the whole
        # slot stays unanalysed (observed as ten nested "-part-01" retries).
        base_chunk = target_size if len(hashes) > target_size else max(1, (len(hashes) + 1) // 2)
        chunk_size = max(1, min(base_chunk, len(hashes) - 1))
        states.pop(batch_id, None)
        estimated = int(row.get("estimated_input_tokens", 0))
        for index, offset in enumerate(range(0, len(hashes), chunk_size), start=1):
            chunk = hashes[offset:offset + chunk_size]
            child = dict(row)
            child["batch_id"] = f"{batch_id}-part-{index:02d}"
            child["review_hashes"] = chunk
            child["review_count"] = len(chunk)
            child["estimated_input_tokens"] = round(estimated * len(chunk) / len(hashes)) if hashes else 0
            child["status"] = "planned"
            replacement.append(child)
        changed += 1
    if not changed:
        return 0
    temporary = plan_path.with_suffix(".jsonl.tmp")
    temporary.write_text("".join(json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n" for row in replacement), encoding="utf-8")
    temporary.replace(plan_path)
    checkpoint["status"] = "running"
    _write_json(checkpoint_path, checkpoint)
    manifest_path = run_dir / "manifest.json"
    if manifest_path.is_file():
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        manifest["batch_count"] = len(replacement)
        manifest["max_reviews_per_batch"] = target_size
        _write_json(manifest_path, manifest)
    return changed


def _rechunk_unfinished_batches(run_dir: Path, target_size: int) -> int:
    """Rechunk pending/failed batches while preserving every completed output."""
    plan_path = run_dir / "batch-plan.jsonl"
    checkpoint_path = run_dir / "checkpoint.json"
    if target_size < 1 or not plan_path.is_file() or not checkpoint_path.is_file():
        return 0
    rows = [json.loads(line) for line in plan_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    checkpoint = _read_json(checkpoint_path)
    states = checkpoint.setdefault("batches", {})
    replacement: list[dict[str, Any]] = []
    changed = 0
    for row in rows:
        batch_id = str(row.get("batch_id", ""))
        state = states.get(batch_id, {}) if isinstance(states, dict) else {}
        hashes = list(row.get("review_hashes", []))
        if isinstance(state, dict) and state.get("status") == "completed":
            replacement.append(row)
            continue
        if len(hashes) <= target_size:
            replacement.append(row)
            if isinstance(state, dict):
                state.update({"status": "pending", "attempts": 0, "error": None})
            continue
        states.pop(batch_id, None)
        estimated = int(row.get("estimated_input_tokens", 0) or 0)
        for index, offset in enumerate(range(0, len(hashes), target_size), start=1):
            chunk = hashes[offset:offset + target_size]
            child_id = f"{batch_id}-resume-{index:02d}"
            replacement.append({
                **row,
                "batch_id": child_id,
                "review_hashes": chunk,
                "review_count": len(chunk),
                "estimated_input_tokens": max(1, round(estimated * len(chunk) / len(hashes))),
            })
            states[child_id] = {"status": "planned", "attempts": 0}
        changed += 1
    if not changed:
        return 0
    temporary = plan_path.with_suffix(".jsonl.tmp")
    temporary.write_text("".join(json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n" for row in replacement), encoding="utf-8")
    temporary.replace(plan_path)
    checkpoint["status"] = "planned"
    checkpoint.pop("finished_at", None)
    _write_json(checkpoint_path, checkpoint)
    manifest_path = run_dir / "manifest.json"
    if manifest_path.is_file():
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        manifest["batch_count"] = len(replacement)
        manifest["max_reviews_per_batch"] = target_size
        manifest["status"] = "planned"
        _write_json(manifest_path, manifest)
    return changed


def _sort_key_by_type(kind: str, row: dict[str, Any]) -> tuple:
    """P1-2: 五维不同排序规则。"""
    mention_count = int(row.get("mention_count") or 0)
    mention_rate = float(row.get("mention_rate") or 0)
    asin_count = int(row.get("asin_coverage") or row.get("product_mentions") or 0)
    confidence = _confidence_number(row.get("confidence"))
    if kind == "pain_point":
        # 痛点：风险分 → 提及数 → 提及率 → 置信度
        risk_score = float(row.get("risk_score") or mention_rate * mention_count)
        return (risk_score, mention_count, mention_rate, confidence)
    elif kind == "selling_point":
        # 卖点：提及数 → 覆盖 ASIN 数 → 提及率
        return (mention_count, asin_count, mention_rate)
    elif kind == "unmet_need":
        # 未满足需求：需求频率 → 评论支持数 → 覆盖 ASIN 数
        support_count = int(row.get("support_count") or row.get("negative_review_count") or 0)
        return (mention_count, support_count, asin_count)
    elif kind == "scenario":
        # 场景：出现频率 → 覆盖 ASIN 数
        return (mention_count, asin_count)
    elif kind == "persona":
        # 人群：覆盖 ASIN 数 → 出现频率
        return (asin_count, mention_count)
    else:
        return (mention_count, mention_rate, confidence)


def _build_summary(payload: dict[str, Any]) -> dict[str, Any]:
    aggregates = payload.get("aggregates", [])
    # 证据只挂"细标签自己"的证据：按 (类型, 细标签) 建索引。旧实现挂的是整条母标签
    # 的证据(evidence_review_keys)，会把大量无关评论挂进来，也会让证据索引显示成别的维度。
    _dimension_source_type = {
        "人物特征": "persona", "使用时刻": "scenario", "使用地点": "scenario", "行为": "scenario",
        "购买动机": "selling_point,unmet_need",
    }
    _evidence_by_label: dict[tuple[str, str], set[str]] = {}
    for _ev in payload.get("evidence") or []:
        if not isinstance(_ev, dict):
            continue
        _fid = str(_ev.get("display_evidence_id") or "").strip()
        if not _fid:
            continue
        _t = str(_ev.get("type") or "")
        for _key in (str(_ev.get("fine_label_zh") or "").strip(), str(_ev.get("fine_label_en") or "").strip()):
            if _key:
                _evidence_by_label.setdefault((_t, _key), set()).add(_fid)

    def _evidence_for(type_group: str, label: str) -> set[str]:
        """取该细标签自己的证据；购买动机跨卖点/痛点/未满足三类。"""
        out: set[str] = set()
        for _t in str(type_group).split(","):
            out |= _evidence_by_label.get((_t.strip(), label), set())
        return out
    raw = payload.get("原始评论", [])
    model_state = payload.get("模型执行状态") or {}
    effective = int(model_state.get("completed_reviews") or sum(1 for row in raw if row.get("selected_for_analysis")))
    grouped: dict[tuple[str, str], dict[str, Any]] = {}
    for row in aggregates:
        item_type = str(row.get("type") or "")
        canonical_en = str(row.get("canonical_en") or "").strip()
        canonical_zh = str(row.get("canonical_zh") or "").strip()
        key = (item_type, canonical_en.casefold() if canonical_en else f"zh:{canonical_zh.casefold()}")
        current = grouped.setdefault(key, {
            "type": item_type, "canonical_en": canonical_en,
            "canonical_zh": canonical_zh, "mention_count": 0, "zh_votes": {},
            "asins": set(), "reasons": [], "fine_labels": {},
        })
        mentions = int(row.get("mention_count") or 0)
        current["mention_count"] += mentions
        for fine in (row.get("fine_labels") or row.get("细标签") or []):
            if isinstance(fine, dict):
                fine_name = str(fine.get("fine_label_zh") or fine.get("label") or fine.get("名称") or "").strip()
                fine_count = int(fine.get("mention_count") or fine.get("count") or 1)
            else:
                fine_name, fine_count = str(fine).strip(), 1
            if fine_name:
                current["fine_labels"][fine_name] = current["fine_labels"].get(fine_name, 0) + fine_count
        reason = row.get("overall_reason") or row.get("reason") or row.get("evidence_summary") or row.get("summary") or row.get("description")
        if reason and str(reason).strip() not in current["reasons"]:
            current["reasons"].append(str(reason).strip())
        asin = str(row.get("asin") or row.get("leaf_asin") or "").strip().upper()
        if asin:
            current["asins"].add(asin)
        if canonical_zh:
            current["zh_votes"][canonical_zh] = current["zh_votes"].get(canonical_zh, 0) + mentions
    for row in grouped.values():
        if row["zh_votes"]:
            row["canonical_zh"] = sorted(row["zh_votes"], key=lambda name: (-row["zh_votes"][name], name))[0]
        del row["zh_votes"]
        row["asin_coverage"] = len(row["asins"])
        row["overall_reason"] = "；".join(row["reasons"][:3])
        row["fine_labels"] = [
            {"name": name, "count": count}
            for name, count in sorted(row["fine_labels"].items(), key=lambda pair: (-pair[1], pair[0]))[:5]
        ]
        del row["reasons"]
        del row["asins"]
        row["mention_rate"] = row["mention_count"] / effective if effective else 0
    # 分类型按业务规则排序
    pains = sorted(
        (x for x in grouped.values() if x.get("type") == "pain_point"),
        key=lambda x: (-(x.get("mention_rate") or 0), -(x.get("mention_count") or 0), x.get("canonical_zh",""))
    )
    selling = sorted(
        (x for x in grouped.values() if x.get("type") == "selling_point"),
        key=lambda x: (-(x.get("mention_count") or 0), -(x.get("asin_coverage") or 0), x.get("canonical_zh",""))
    )
    unmet = sorted(
        (x for x in grouped.values() if x.get("type") == "unmet_need"),
        key=lambda x: (-(x.get("mention_count") or 0), -(x.get("asin_coverage") or 0), x.get("canonical_zh",""))
    )
    scenes = sorted(
        (x for x in grouped.values() if x.get("type") == "scenario"),
        key=lambda x: (-(x.get("mention_count") or 0), -(x.get("asin_coverage") or 0), x.get("canonical_zh",""))
    )
    personas = sorted(
        (x for x in grouped.values() if x.get("type") == "persona"),
        # 结果一览统一按所属板块提及占比降序；覆盖 ASIN 数只作为同
        # 频次时的次级排序，避免低占比人群排在高占比人群前面。
        key=lambda x: (-(x.get("mention_count") or 0), -(x.get("asin_coverage") or 0), x.get("canonical_zh",""))
    )
    comparisons = sorted(
        (x for x in payload.get("comparison", []) if x.get("comparison_eligible") is True),
        key=lambda x: (float(x.get("comparison_score") or 0), abs(float(x.get("difference") or 0))),
        reverse=True,
    )
    # 结果一览的百分比按“所属板块内部”计算，而不是除以全部有效评论。
    # 例如差评中的某标签占全部差评标签提及次数的比例。
    for bucket in (pains, selling, unmet, scenes, personas):
        bucket_total = sum(int(row.get("mention_count") or 0) for row in bucket)
        for row in bucket:
            row["category_rate"] = (
                (int(row.get("mention_count") or 0) / bucket_total) if bucket_total else 0
            )
    def item(x: dict[str, Any]) -> dict[str, Any]:
        # Keep an actionable explanation with each card.  The previous
        # summary dropped these fields, forcing the frontend to show the same
        # generic sentence for every row.
        fine_text = "、".join(
            f"{entry.get('name')}（{entry.get('count', 0)}次）"
            for entry in (x.get("fine_labels") or [])
            if entry.get("name")
        )
        reason = (
            x.get("overall_reason") or x.get("reason") or x.get("evidence_summary")
            or x.get("summary") or x.get("description") or (f"涉及细标签：{fine_text}" if fine_text else "")
        )
        return {
            "name": x.get("canonical_zh") or x.get("canonical_en") or "未命名",
            "count": x.get("mention_count", 0),
            "rate": x.get("category_rate", x.get("mention_rate", 0)),
            "reason": str(reason).strip(),
            "type": x.get("type") or "",
            "fine_labels": x.get("fine_labels") or [],
        }
    # 结构化画像/购买动机只透传分析引擎明确产出的字段；旧任务没有这些
    # 字段时使用已有聚合行中的显式字段作为兼容回退，不从普通标签臆造。
    profile_rows = payload.get("consumer_profile") or payload.get("消费者画像")
    if isinstance(profile_rows, list):
        # 严格隔离画像来源：场景/行为聚合行即使被错误写入 consumer_profile，
        # 也不得进入四维消费者画像；使用场景单独由 top_scenes 展示。
        profile_rows = [row for row in profile_rows if isinstance(row, dict) and str(row.get("source") or row.get("data_source") or row.get("来源") or "").lower() not in {"scenario", "top_scenes", "scene", "使用场景", "场景"} and str(row.get("type") or "").lower() not in {"scenario", "scene"}]
    if not isinstance(profile_rows, list) or not profile_rows:
        # 分析引擎还没有单独产出 consumer_profile。当前唯一语义干净的来源是
        # persona（人群）聚合，它对应"人物特征"；其余三维（时刻/地点/行为）
        # 没有独立抽取来源——15 维里的 S01~S03 实际存的是场景标签，不能拿来
        # 顶替（那就成了"行为与使用场景串表"）。所以只填有来源的一维，
        # 其余留空态并在原因里写明，不推测、不编造。
        profile_rows = []
        merged_personas: dict[str, dict[str, Any]] = {}
        for row in aggregates:
            if str(row.get("type") or "") != "persona":
                continue
            mention = int(row.get("mention_count") or 0)
            if mention <= 0:
                continue
            label = str(row.get("canonical_zh") or row.get("canonical_en") or "").strip()
            if not label:
                continue
            record = merged_personas.setdefault(label, {
                "name": label, "count": 0, "dimension": "人物特征",
                "dimension_15": row.get("dimension_name") or "", "reason": "",
                "fine_labels": [], "evidence_ids": [], "asins": set(),
            })
            record["count"] += mention
            record["asins"].add(str(row.get("asin") or ""))
            known_fine = {str(x.get("fine_label_zh") or x.get("fine_label_en") or "") for x in record["fine_labels"] if isinstance(x, dict)}
            for fine in row.get("fine_labels") or []:
                if isinstance(fine, dict) and str(fine.get("fine_label_zh") or fine.get("fine_label_en") or "") not in known_fine:
                    record["fine_labels"].append(fine)
            record["evidence_ids"].extend(row.get("evidence_review_keys") or [])
        persona_total = sum(int(record["count"]) for record in merged_personas.values())
        for record in sorted(merged_personas.values(), key=lambda item: -int(item["count"]))[:8]:
            record["rate"] = round(int(record["count"]) / persona_total, 4) if persona_total else 0
            record["asins"] = "、".join(sorted(x for x in record["asins"] if x))
            record["evidence_ids"] = sorted({str(x) for x in record["evidence_ids"] if x})
            record["reason"] = ""
            profile_rows.append(record)
    # 四块画像：由模型按类型从细标签里提炼（只归类，不改统计；人物特征走人群类标签）。
    # 16 维分类名（编码 -> 名称）：展示列优先用纠错后的编码，避免"分区与标签列互相矛盾"
    _code_name: dict[str, str] = {}
    for _row in aggregates:
        _c = str(_row.get("dimension_code") or "").strip()
        _n = str(_row.get("dimension_name") or "").strip()
        if _c and _n:
            _code_name.setdefault(_c, _n)
    dimension_map = payload.get("画像维度_提炼") or {}
    dimension_groups = dimension_map.get("维度") if isinstance(dimension_map, dict) else None
    if isinstance(dimension_groups, dict) and (dimension_groups.get("人物特征") or []):
        # 提炼已经给出「人物特征」时，不要再叠加 15 维的「人群母标签」行：
        # 两套组名讲的是同一批人（例如「园艺与农业」+「园丁及园艺爱好者」），
        # 并存就会在报表里表现为"近义重复"。人物特征以提炼结果为准。
        profile_rows = [row for row in profile_rows if str(row.get("dimension") or "") != "人物特征"]
    if isinstance(dimension_groups, dict):
        for dimension in ("人物特征", "使用时刻", "使用地点", "行为"):
            groups = dimension_groups.get(dimension) or []
            if not isinstance(groups, list):
                continue
            built: list[dict[str, Any]] = []
            for group in groups:
                meaning = ""
                if isinstance(group, dict):
                    meaning = str(group.get("含义") or "").strip()
                    raw_members = group.get("成员") or []
                else:
                    raw_members = group if isinstance(group, list) else [group]
                members = [str(x).strip() for x in raw_members if str(x).strip()]
                if not members:
                    continue
                group_codes = group.get("编码") if isinstance(group, dict) else None
                stats: dict[str, dict[str, Any]] = {}
                for row in aggregates:
                    for fine in row.get("fine_labels") or []:
                        if not isinstance(fine, dict):
                            continue
                        label = str(fine.get("fine_label_zh") or fine.get("fine_label_en") or "").strip()
                        if label not in members:
                            continue
                        record = stats.setdefault(label, {"count": 0, "evidence": set(), "asins": set()})
                        record["count"] += int(fine.get("mention_count") or 0)
                        record["evidence"].update(_evidence_for(_dimension_source_type.get(dimension, ""), label))
                        if not record.get("dimension"):
                            _shown = str(row.get("dimension_name") or "")
                            if _dimension_source_type.get(dimension, "") == "scenario":
                                _fixed = (group_codes or {}).get(label) or _SCENARIO_LABEL_AXIS.get(label)
                                if _fixed:
                                    _shown = _code_name.get(_fixed, _shown)
                            record["dimension"] = _shown
                        asin = str(row.get("asin") or "").strip()
                        if asin:
                            record["asins"].add(asin)
                if not stats:
                    continue
                # 展示名优先用模型给出的含义概括；缺失时退回组内最高频标签原文
                top_label = meaning or max(stats.items(), key=lambda entry: int(entry[1]["count"]))[0]
                evidence: set[str] = set()
                asins: set[str] = set()
                group_total = 0
                for record in stats.values():
                    group_total += int(record["count"])
                    evidence.update(record["evidence"])
                    asins.update(record["asins"])
                dimension_names = [str(record.get("dimension") or "") for record in stats.values() if record.get("dimension")]
                built.append({
                    "name": top_label,
                    "count": group_total,
                    "evidence": evidence,
                    "asins": asins,
                    "merged": len(stats),
                    "dimension_15": max(set(dimension_names), key=dimension_names.count) if dimension_names else "",
                    "fine_labels": [
                        {"name": label, "count": int(record["count"])}
                        for label, record in sorted(stats.items(), key=lambda entry: -int(entry[1]["count"]))
                    ][:24],
                })
            dimension_total = sum(int(item["count"]) for item in built)
            # 不设条数上限：完整输出该维度的全部组（上层只负责排序）
            for item_row in sorted(built, key=lambda entry: -int(entry["count"])):
                profile_rows.append({
                    "name": item_row["name"],
                    "count": int(item_row["count"]),
                    "rate": round(int(item_row["count"]) / dimension_total, 4) if dimension_total else 0,
                    "reason": "",
                    "dimension": dimension,
                    "dimension_15": item_row["dimension_15"],
                    "fine_labels": item_row["fine_labels"],
                    "evidence_ids": sorted(item_row["evidence"]),
                    "asins": "、".join(sorted(item_row["asins"])),
                    "merged_label_count": int(item_row["merged"]),
                })
    # 结果一览固定展示四个画像维度；没有证据的维度只显示空态，
    # 不伪造比例或结论，便于前端保持稳定布局。
    existing_dimensions = {str(row.get("dimension") or row.get("画像维度") or "").replace("使用", "") for row in profile_rows if isinstance(row, dict)}
    for dimension in ("人物特征", "时刻", "地点", "行为"):
        if dimension not in existing_dimensions:
            profile_rows.append({
                "name": "暂无可用数据",
                "count": 0,
                "rate": 0,
                "reason": "该维度需要独立的画像抽取来源，当前分析结果里没有，故不展示推测值",
                "dimension": dimension,
                "dimension_15": "",
                "fine_labels": [],
                "evidence_ids": [],
                "asins": "",
            })
    # 购买动机使用评论侧卖点和未满足需求作为可追溯来源；每行仍保留
    # 原五维类型、16维分类和证据，不调用 Alexa，也不伪造购买前结论。
    # 购买动机：优先用模型从细标签提炼的"为什么买"条目；没有提炼结果时才退回
    # 卖点/未满足聚合（旧口径，容易和好评重复）。
    motive_groups = dimension_groups.get("购买动机") if isinstance(dimension_groups, dict) else None
    motive_rows = payload.get("purchase_motives") or payload.get("购买动机")
    # 新口径：只统计评论里明确说了「为什么买/为什么换」的条目，
    # 并且用模型写出的「买家意图短语」当组名，而不是痛点标签名。
    _flagged = [item for item in (payload.get("evidence") or [])
                if item.get("purchase_reason") and str(item.get("purchase_reason_zh") or "").strip()]
    if (not isinstance(motive_rows, list) or not motive_rows) and _flagged:
        _phrases: dict[str, list[str]] = {}
        _asin_by_eid: dict[str, str] = {}
        _row_by_eid: dict[str, dict[str, Any]] = {}
        for _row in _flagged:
            _phrase = str(_row.get("purchase_reason_zh") or "").strip()
            _eid = str(_row.get("display_evidence_id") or _row.get("stable_evidence_id") or "")
            if not _phrase or not _eid:
                continue
            _bucket = _phrases.setdefault(_phrase, [])
            if _eid not in _bucket:
                _bucket.append(_eid)
            _asin_by_eid[_eid] = str(_row.get("asin") or "").strip()
            _row_by_eid[_eid] = _row
        if _phrases:
            # 只做轻量归一（去掉「想要/希望」这类前缀），不做向量合并：
            # 「想要更长的地钉」和「想要更粗的地钉」相似度 0.921，合并会丢掉需求差异。
            _norm = {}
            for _phrase, _eids in _phrases.items():
                _key = str(_phrase).strip().strip("，。 、")
                for _prefix in ("想要", "希望", "需要", "想", "要"):
                    if _key.startswith(_prefix) and len(_key) > len(_prefix) + 2:
                        _key = _key[len(_prefix):]
                        break
                _bucket = _norm.setdefault(_key, {"eids": set(), "votes": {}})
                _bucket["eids"].update(_eids)
                _bucket["votes"][_phrase] = _bucket["votes"].get(_phrase, 0) + len(_eids)
            # 近义短语归一：只合同一个买家目标（更长/更粗这类不同需求不合并）
            _counts = {_key: len(_bucket["eids"]) for _key, _bucket in _norm.items()}
            if len(_counts) >= 4:
                _mapping = _canonicalise_motive_phrases(_counts)
                if _mapping:
                    _merged_norm: dict[str, dict[str, Any]] = {}
                    for _key, _bucket in _norm.items():
                        _rep = _mapping.get(_key) or _key
                        _target = _merged_norm.setdefault(_rep, {"eids": set(), "votes": {}})
                        _target["eids"].update(_bucket["eids"])
                        for _p, _c in _bucket["votes"].items():
                            _target["votes"][_p] = _target["votes"].get(_p, 0) + _c
                    _norm = _merged_norm
            motive_rows = []
            _total = sum(len(_bucket["eids"]) for _bucket in _norm.values()) or 1
            for _key, _bucket in sorted(_norm.items(), key=lambda kv: -len(kv[1]["eids"])):
                _eids = sorted(_bucket["eids"])
                _name = max(_bucket["votes"].items(), key=lambda kv: kv[1])[0]
                _count = len(_eids)
                # 细标签 / 关联母标签 / 原因引用都来自支撑这条动机的证据评论本身
                _fines: Counter[str] = Counter()
                _parents: Counter[str] = Counter()
                _quotes: list[str] = []
                for _eid in _eids:
                    _ev = _row_by_eid.get(_eid) or {}
                    _fine = str(_ev.get("fine_label_zh") or _ev.get("fine_label_en") or "").strip()
                    if _fine:
                        _fines[_fine] += 1
                    _parent = str(_ev.get("canonical_zh") or "").strip()
                    if _parent:
                        _parents[_parent] += 1
                    _quote = str(_ev.get("evidence_quote") or "").strip()
                    if _quote and len(_quotes) < 3:
                        _quotes.append(_quote)
                motive_rows.append({
                    "name": _name,
                    "type": "购买动机",
                    "type_zh": "购买动机",
                    "count": _count,
                    "rate": round(_count / _total, 4),
                    "dimension_15": "",
                    "fine_labels": [
                        {"name": _label, "count": _n}
                        for _label, _n in _fines.most_common(10)
                    ],
                    "related_labels": "、".join(name for name, _ in _parents.most_common(5)),
                    "asins": "、".join(sorted({_asin_by_eid.get(eid, "") for eid in _eids} - {""})),
                    "evidence_ids": sorted(_eids),
                    "reason": _quotes[0] if _quotes else "评论里明确说出的购买/替换意图",
                })
    if (not isinstance(motive_rows, list) or not motive_rows) and isinstance(motive_groups, list) and motive_groups:
        motive_rows = []
        built_motives: list[dict[str, Any]] = []
        for group in motive_groups:
            meaning = str(group.get("含义") or "").strip() if isinstance(group, dict) else ""
            raw_members = (group.get("成员") if isinstance(group, dict) else group) or []
            members = [str(x).strip() for x in raw_members if str(x).strip()]
            if not members:
                continue
            stats: dict[str, dict[str, Any]] = {}
            for row in aggregates:
                for fine in row.get("fine_labels") or []:
                    if not isinstance(fine, dict):
                        continue
                    label = str(fine.get("fine_label_zh") or fine.get("fine_label_en") or "").strip()
                    if label not in members:
                        continue
                    record = stats.setdefault(label, {"count": 0, "evidence": set(), "asins": set(), "dimension": ""})
                    record["count"] += int(fine.get("mention_count") or 0)
                    record["evidence"].update(_evidence_for(_dimension_source_type.get("购买动机", ""), label))
                    if not record["dimension"]:
                        record["dimension"] = str(row.get("dimension_name") or "")
                    asin = str(row.get("asin") or "").strip()
                    if asin:
                        record["asins"].add(asin)
            if not stats:
                continue
            evidence: set[str] = set()
            asins: set[str] = set()
            group_total = 0
            for record in stats.values():
                group_total += int(record["count"])
                evidence.update(record["evidence"])
                asins.update(record["asins"])
            dimension_names = [str(record["dimension"]) for record in stats.values() if record["dimension"]]
            built_motives.append({
                "name": meaning or max(stats.items(), key=lambda entry: int(entry[1]["count"]))[0],
                "count": group_total,
                "evidence": evidence,
                "asins": asins,
                "dimension_15": max(set(dimension_names), key=dimension_names.count) if dimension_names else "",
                "fine_labels": [
                    {"name": label, "count": int(record["count"])}
                    for label, record in sorted(stats.items(), key=lambda entry: -int(entry[1]["count"]))
                ][:24],
            })
        motive_total = sum(int(motive["count"]) for motive in built_motives)
        for motive in sorted(built_motives, key=lambda entry: -int(entry["count"])):
            motive_rows.append({
                "name": motive["name"],
                "type": "购买动机",
                "type_zh": "购买动机",
                "count": int(motive["count"]),
                "rate": round(int(motive["count"]) / motive_total, 4) if motive_total else 0,
                "dimension_15": motive["dimension_15"],
                "fine_labels": motive["fine_labels"],
                "related_labels": "、".join(str(x.get("name")) for x in motive["fine_labels"]),
                "asins": "、".join(sorted(motive["asins"])),
                "evidence_ids": sorted(motive["evidence"]),
                "reason": "",
            })
    if not isinstance(motive_rows, list) or not motive_rows:
        motive_rows = []
        for row in aggregates:
            if str(row.get("type") or "") not in {"selling_point", "unmet_need"}:
                continue
            record = item(row)
            record.update({
                "type": "卖点动机" if row.get("type") == "selling_point" else "未满足需求动机",
                "dimension_15": row.get("dimension_name") or "",
                "evidence_ids": sorted({
                    _eid
                    for _f in (row.get("fine_labels") or [])
                    if isinstance(_f, dict)
                    for _eid in _evidence_for(
                        _dimension_source_type.get("购买动机", ""),
                        str(_f.get("fine_label_zh") or _f.get("fine_label_en") or "").strip(),
                    )
                }),
                "related_labels": "、".join(x.get("fine_label_zh") or x.get("fine_label_en") or "" for x in (row.get("fine_labels") or []) if isinstance(x, dict)),
                "asins": row.get("asin") or "",
            })
            motive_rows.append(record)
    return {
        "kpis": {"raw_reviews": len(raw), "effective_reviews": effective, "core_scenes": len(scenes), "priority_pains": len([x for x in pains if (x.get("mention_rate") or 0) >= 0.05])},
        "top_pains": [item(x) for x in pains[:10]],
        "top_selling": [item(x) for x in selling[:10]],
        "top_unmet": [item(x) for x in unmet[:10]],
        "top_scenes": [item(x) for x in scenes[:10]],
        "top_personas": [item(x) for x in personas[:10]],
        # 新增报表数据源：仅透传分析引擎明确产出的结构化结果，不从
        # 现有五维/16维标签臆造消费者画像或购买动机。
        "consumer_profile": profile_rows,
        "purchase_motives": motive_rows,
        "core_differences": [{
            "name": x.get("canonical_zh") or x.get("canonical_en") or "未命名",
            "type_zh": x.get("type_zh") or "",
            "difference": x.get("difference", 0), "direction": x.get("direction", ""),
            "product_rate": x.get("product_rate", 0), "competitor_rate": x.get("competitor_average_rate", 0),
            "product_mentions": x.get("product_mentions", 0), "product_review_total": x.get("product_review_total", 0),
            "competitor_mentions": x.get("competitor_mentions", 0), "competitor_review_total": x.get("competitor_review_total", 0),
        } for x in comparisons[:5]],
        "conclusions": [f"高频痛点：{x.get('canonical_zh') or x.get('canonical_en')}（{x.get('mention_count', 0)}次）" for x in pains[:3]],
    }


def _write_markdown(path: Path, summary: dict[str, Any], options: ReviewJobOptions, payload: dict[str, Any]) -> None:
    kpis = summary["kpis"]
    funnel = payload.get("评论漏斗", {})
    aggregates = payload.get("aggregates", [])
    by_type = lambda kind: sorted(
        (x for x in aggregates if x.get("type") == kind),
        key=lambda x: _sort_key_by_type(kind, x),
        reverse=True
    )
    type_names = {"pain_point": "核心痛点", "selling_point": "核心卖点", "unmet_need": "未满足需求", "scenario": "使用场景", "persona": "人群线索"}
    lines = [
        "# 亚马逊评论分析经营汇报", "",
        "## 一、执行摘要", "",
        f"- 产品 ASIN：{options.product_asin}",
        f"- 竞品 ASIN：{'、'.join(options.competitor_asins) or '无'}",
        f"- 原始评论：{kpis['raw_reviews']} 条；去重后：{funnel.get('deduplicated_reviews', kpis['effective_reviews'])} 条；实际分析：{funnel.get('analyzed_reviews', kpis['effective_reviews'])} 条。",
        f"- 标签方法：评论级本地模型提取细标签，再由本地模型进行全局母标签归并；全部结论保留原评论证据索引。",
        f"- 外部数据：西柚关键词 {len(payload.get('关键词', []))} 条，商品详情 {len(payload.get('商品', []))} 个。", "",
        "## 二、评论处理漏斗", "",
        "| 阶段 | 数量 |", "|---|---:|",
        f"| 原始输入 | {funnel.get('source_rows', kpis['raw_reviews'])} |",
        f"| 有效评论 | {funnel.get('valid_reviews', 0)} |",
        f"| 时间范围内 | {funnel.get('in_time_window', 0)} |",
        f"| 去重后 | {funnel.get('deduplicated_reviews', 0)} |",
        f"| 实际分析 | {funnel.get('analyzed_reviews', kpis['effective_reviews'])} |", "",
    ]
    for kind, title in type_names.items():
        rows = by_type(kind)[:10]
        lines += [f"## 三、{title}" if kind == "pain_point" else f"## {title}", ""]
        if not rows:
            lines += ["本次评论中没有形成可靠结论。", ""]
            continue
        lines += ["| 母标签 | 唯一提及数 | 提及率 | 置信度 | 主要细标签表达 |", "|---|---:|---:|---|---|"]
        for row in rows:
            fine = "、".join(x.get("fine_label_zh", "") for x in row.get("fine_labels", [])[:6] if x.get("fine_label_zh"))
            lines.append(f"| {row.get('canonical_zh') or row.get('canonical_en')} | {row.get('mention_count', 0)} | {float(row.get('mention_rate', 0)):.1%} | {row.get('confidence', '')} | {fine} |")
        lines.append("")
    lines += ["## 四、产品与竞品关键差异", "", "| 标签 | 产品提及率 | 竞品提及率 | 差异 | 方向 |", "|---|---:|---:|---:|---|"]
    for row in sorted(payload.get("comparison", []), key=lambda x: abs(x.get("difference", 0) or 0), reverse=True)[:12]:
        lines.append(f"| {row.get('canonical_zh') or row.get('canonical_en')} | {float(row.get('product_rate', 0)):.1%} | {float(row.get('competitor_average_rate', 0)):.1%} | {float(row.get('difference', 0)):+.1%} | {row.get('direction', '')} |")
    lines += ["", "## 五、搜索与商品数据", ""]
    for product in payload.get("商品", []):
        lines.append(f"- {product.get('ASIN')}：{product.get('标题', '')}；价格 {product.get('价格', '')} {product.get('货币', '')}；评分 {product.get('评分', '')}；评论数 {product.get('评论数', '')}。")
    top_keywords = sorted(payload.get("关键词", []), key=lambda x: x.get("周搜索量") or 0, reverse=True)[:15]
    if top_keywords:
        lines += ["", "高流量关键词：" + "、".join(f"{x.get('核心搜索词')}（{x.get('周搜索量') or 0}）" for x in top_keywords) + "。"]
    lines += [
        "", "## 六、运营建议", "",
        "- 优先处理高频痛点母标签，并回到工作簿的“证据索引”核对原文，再决定产品或页面修改。",
        "- 将高频卖点与真实商品参数交叉验证后，用于主图、五点描述和 A+ 内容；评论证据不能替代产品参数证明。",
        "- 场景与人群只使用评论明确表达；空白表示评论没有证据，不进行常识推断。",
        "- 关键词数据用于搜索机会判断，评论数据用于用户需求判断，两类数据不互相替代。", "",
        "## 七、置信度与文件说明", "",
        "- 高：至少 3 条不同评论支持；中（待确认）：2 条；低（风险提示）：1 条，禁止直接作为自动决策依据。",
        "- 《评论分析业务报告.xlsx》：完整统计、图表、产品/竞品对比、单 ASIN 分析和证据索引。",
        "- 《评论原始数据.xlsx》：全部原始评论、去重及是否进入分析的状态。",
        "- 《评论分析结构化结果.json》：机器可读的完整分析结果。", "",
    ]
    path.write_text("\n".join(lines), encoding="utf-8")


def _write_raw_review_payload(path: Path, result_payload: dict[str, Any], saved_files: list[str]) -> None:
    selected_rows = result_payload.get("原始评论", [])
    selected_by_source = {
        (str(row.get("source_file") or ""), int(row.get("source_row") or 0)): row
        for row in selected_rows
    }
    all_rows: list[dict[str, Any]] = []
    status_index = result_payload.get("处理状态索引", {})
    csv_files = [Path(filename) for filename in saved_files if Path(filename).suffix.lower() == ".csv"]
    for filename in csv_files:
        with filename.open("r", newline="", encoding="utf-8-sig") as stream:
            for source_row, row in enumerate(csv.DictReader(stream), start=2):
                selected = selected_by_source.get((filename.name, source_row))
                if selected:
                    selected["processing_status"] = "已进入语义分析"
                    selected["stable_evidence_id"] = selected.get("source_review_id") or f"{selected.get('asin')}:{selected.get('content_hash')}"
                    all_rows.append(selected)
                    continue
                pick = lambda *keys: next((row.get(key) for key in keys if row.get(key) not in (None, "")), "")
                content = str(pick("内容", "评论内容", "content"))
                content_digest = hashlib.sha256(content.strip().encode("utf-8")).hexdigest() if content.strip() else ""
                status = status_index.get(f"{filename.name}:{source_row}", {})
                asin = pick("ASIN", "asin")
                all_rows.append({
                    "asin": asin,
                    "source": pick("来源", "source") or "file",
                    "source_review_id": pick("评论ID", "review_id", "id"),
                    "variant_label": pick("型号", "变体", "variant"),
                    "rating": pick("星级", "rating", "star"),
                    "review_title": pick("标题", "title"),
                    "review_content": content,
                    "review_date": pick("评论时间", "评论日期", "date"),
                    "content_hash": status.get("content_hash") or content_digest,
                    "stable_evidence_id": status.get("stable_evidence_id") or (f"{asin}:{content_digest}" if content_digest else ""),
                    "source_file": filename.name,
                    "source_row": source_row,
                    "selected_for_analysis": False,
                    "selection_reason": status.get("status_code") or "not_selected",
                    "processing_status": status.get("status_zh") or "未进入语义分析：原因待核验",
                    "original_occurrence_count": 1,
                })
    if not csv_files:
        all_rows = selected_rows
    _write_json(path, {
        "原始评论": all_rows,
        "评论子体归属": result_payload.get("评论子体归属", []),
    })


def _model_variant_field_judgement(
    job_id: str,
    directory: Path,
    parents: list[str],
) -> Path | None:
    """让本地大模型读"供应商变体关系原文"，判断哪些字段可用于区分各子体。

    输出写入 ``enrichment/变体字段_模型.json``（含每个父体的输入哈希，同家族重跑直接复用）。
    模型不可用/返回不可解析 → 返回 None，调用方退回规则解析（不阻断任务）。
    字段名与取值完全来自模型输出，代码里不写任何品类/属性词表。
    """
    if os.environ.get("REVIEW_INTELLIGENCE_VARIANT_FIELDS_MODEL", "1") == "0":
        return None
    settings = get_settings()
    import requests  # 与本模块其它模型调用一致，函数内导入

    cache_path = directory / "enrichment" / "变体字段_模型.json"
    cache: dict[str, Any] = {}
    if cache_path.is_file():
        try:
            cache = json.loads(cache_path.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001 - 缓存坏了就重算
            cache = {}
    cached_parents = cache.get("父体") if isinstance(cache.get("父体"), dict) else {}
    fields: list[dict[str, Any]] = []
    per_parent: dict[str, Any] = {}
    model_id = str(getattr(settings, "review_intelligence_model_id", "") or "")
    # 商品标题是跨品类的补充事实来源：只把当前父体及其子体的原始标题传给模型，
    # 不在代码中预设“尺寸/颜色/形状”等字段名。
    title_source = directory / "enrichment" / "商品数据.json"
    title_by_asin: dict[str, str] = {}
    if title_source.is_file():
        try:
            title_doc = json.loads(title_source.read_text(encoding="utf-8"))
            def collect_titles(value: Any) -> None:
                if isinstance(value, dict):
                    asin = str(value.get("asin") or value.get("ASIN") or "").strip().upper()
                    title = str(value.get("title") or value.get("标题") or value.get("商品标题") or "").strip()
                    if asin and title:
                        title_by_asin[asin] = title[:300]
                    for child in value.values():
                        collect_titles(child)
                elif isinstance(value, list):
                    for child in value:
                        collect_titles(child)
            collect_titles(title_doc)
        except Exception:  # noqa: BLE001 - 标题读取失败仍可使用关系原文
            title_by_asin = {}

    for parent in parents:
        source = directory / "xydc-raw" / f"{parent.upper()}-变体关系.json"
        if not source.is_file():
            continue
        try:
            document = json.loads(source.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            continue
        payload = document.get("payload") if isinstance(document, dict) else None
        payload = payload if payload is not None else document
        title_context = {
            asin: title_by_asin[asin]
            for asin in sorted(title_by_asin)
            if asin == parent.upper() or asin in {str(x).upper() for x in re.findall(r"[A-Z0-9]{10}", json.dumps(payload))}
        }
        model_input = {"变体关系原文": payload, "商品标题原文": title_context}
        digest = hashlib.sha256(json.dumps(model_input, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()
        cached = cached_parents.get(parent.upper())
        if isinstance(cached, dict) and cached.get("输入哈希") == digest and cached.get("字段") is not None:
            per_parent[parent.upper()] = cached
            fields.extend(cached.get("字段") or [])
            continue
        prompt = (
            "下面是亚马逊一个父体商品及其子体的【供应商原始变体关系】和【商品标题原文】。\n"
            "请判断：其中哪些字段可以用来区分不同子体（即各子体取值不完全相同），并给出每个子体在该字段上的取值。\n"
            "只输出 JSON，不要任何解释。格式：\n"
            '{"字段": [{"名称": "字段名", "可区分": true, "取值": {"子ASIN": "取值"}}]}\n'
            "要求：字段名与取值都用原文；不可区分的字段也要列出并把可区分写成 false；取不到的子体不要编造。\n\n"
            + json.dumps(model_input, ensure_ascii=False)
        )
        try:
            response = requests.post(
                settings.review_intelligence_model_endpoint,
                json={
                    "model": model_id,
                    "messages": [{"role": "user", "content": prompt}],
                    "stream": False,
                    "think": False,
                    "options": {"temperature": 0, "num_predict": 2000},
                },
                timeout=180,
            )
            envelope = response.json()
        except Exception as exc:  # noqa: BLE001 - 模型不可用则退回规则层
            _append_audit_event(job_id, "variant_fields_model_failed", {"parent": parent, "error": f"{type(exc).__name__}: {exc}"[:200]})
            continue
        content = ""
        if isinstance(envelope, dict):
            message = envelope.get("message") if isinstance(envelope.get("message"), dict) else {}
            content = str(message.get("content") or envelope.get("response") or "")
        cleaned = content.strip().removeprefix("```json").removeprefix("```").removesuffix("```").strip()
        try:
            parsed = json.loads(cleaned)
        except Exception:  # noqa: BLE001 - 解析不了同样退回规则层
            _append_audit_event(job_id, "variant_fields_model_unparsed", {"parent": parent, "preview": cleaned[:160]})
            continue
        family_fields = parsed.get("字段") if isinstance(parsed, dict) else None
        if not isinstance(family_fields, list) or not family_fields:
            family_fields = _raw_variant_family_fields(payload)
            if family_fields:
                _append_audit_event(job_id, "variant_fields_model_fallback_raw", {
                    "parent": parent, "fields": [str(item.get("名称") or "") for item in family_fields],
                })
            else:
                _append_audit_event(job_id, "variant_fields_model_empty", {"parent": parent})
                continue
        per_parent[parent.upper()] = {"输入哈希": digest, "字段": family_fields}
        fields.extend(family_fields)
    if not per_parent:
        return None
    merged: dict[str, Any] = {"父体": per_parent, "字段": fields, "模型": model_id}
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    cache_path.write_text(json.dumps(merged, ensure_ascii=False, indent=2), encoding="utf-8")
    return cache_path


_VARIANT_DISPLAY_PROMPT_VERSION = "display-v3"


def _normalized_value_grounded(value: Any, source_text: str) -> bool:
    """报表用规范值必须在原始资料里找得到依据，防止模型编造。

    值里出现数字或字母时，逐个片段都要能在原文里找到；纯中文翻译
    （如 inch 译成"英寸"后只剩汉字）无法逐字验证，交由人工核对。
    """
    text = str(value or "").strip().lower()
    if not text:
        return False
    tokens = re.findall(r"\d+/\d+|\d+|[a-z]+", text)
    if not tokens:
        return True
    return all(token in source_text for token in tokens)


def _flatten_variant_relation(
    payload: Any,
    parent: str,
    title_by_asin: dict[str, str],
    review_model_samples: dict[str, list[str]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """把西柚的嵌套变体关系整理成 ASIN × 属性明细。

    模型不应该自己从 variationDimensions / variationDistribution 的嵌套结构里
    猜每个子体的值。先由确定性代码展平，模型只负责把原始值拆成单条业务属性。
    """
    data = payload.get("data") if isinstance(payload, dict) and isinstance(payload.get("data"), dict) else payload
    if not isinstance(data, dict):
        return [], []

    def asin_of(value: Any) -> str:
        if isinstance(value, dict):
            return str(value.get("asin") or value.get("ASIN") or value.get("childAsin") or "").strip().upper()
        return str(value or "").strip().upper()

    parent_asin = str(data.get("parentAsin") or data.get("parent_asin") or parent).strip().upper()
    raw_children = data.get("childAsins") or data.get("child_asins") or data.get("children") or data.get("variations") or []
    if isinstance(raw_children, dict):
        raw_children = list(raw_children.values())
    child_asins = [asin for asin in (asin_of(item) for item in raw_children) if asin]

    raw_dimensions = data.get("variationDimensions") or data.get("variation_dimensions") or []
    if isinstance(raw_dimensions, dict):
        raw_dimensions = [{"dimension": key, "options": value} for key, value in raw_dimensions.items()]
    dimensions: list[dict[str, Any]] = []
    for item in raw_dimensions if isinstance(raw_dimensions, list) else []:
        if not isinstance(item, dict):
            continue
        name = str(item.get("dimension") or item.get("name") or item.get("field") or "").strip()
        options = item.get("options") or item.get("values") or []
        if not name:
            continue
        dimensions.append({
            "维度": name,
            "可选值": [str(value).strip() for value in options if str(value).strip()],
        })

    raw_distribution = data.get("variationDistribution") or data.get("variation_distribution") or []
    if isinstance(raw_distribution, dict):
        raw_distribution = [{"asin": key, "attributes": value} for key, value in raw_distribution.items()]
    by_asin: dict[str, list[dict[str, str]]] = {}
    for item in raw_distribution if isinstance(raw_distribution, list) else []:
        if not isinstance(item, dict):
            continue
        asin = asin_of(item)
        if not asin:
            continue
        raw_attributes = item.get("attributes") or item.get("variants") or item.get("values") or []
        if isinstance(raw_attributes, dict):
            raw_attributes = [{"dimension": key, "value": value} for key, value in raw_attributes.items()]
        attributes: list[dict[str, str]] = []
        for attribute in raw_attributes if isinstance(raw_attributes, list) else []:
            if not isinstance(attribute, dict):
                continue
            name = str(
                attribute.get("dimension")
                or attribute.get("name")
                or attribute.get("field")
                or attribute.get("attribute")
                or attribute.get("key")
                or ""
            ).strip()
            value = str(
                attribute.get("value")
                or attribute.get("option")
                or attribute.get("text")
                or attribute.get("val")
                or ""
            ).strip()
            if name and value:
                attributes.append({"维度": name, "原始值": value})
        by_asin[asin] = attributes

    ordered = list(dict.fromkeys([parent_asin, *child_asins, *by_asin.keys()]))
    rows = [{
        "父体ASIN": parent_asin,
        "子ASIN": asin,
        "商品标题": title_by_asin.get(asin, ""),
        "变体属性": by_asin.get(asin, []),
        "评论型号样例": review_model_samples.get(asin, [])[:6],
    } for asin in ordered if asin]
    return rows, dimensions


def _normalize_display_field_rows(fields: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """用共享的变体解析器把模型输出再拆一次，并统一可识别的跨父体字段别名。"""
    skill_root = Path(str(getattr(get_settings(), "review_intelligence_skill_root", "") or ""))
    source = skill_root / "src"
    if source.is_dir() and str(source) not in sys.path:
        sys.path.insert(0, str(source))
    try:
        from review_intelligence.variant_routing import normalize_filter_attributes
    except ImportError:
        return fields

    normalized_items: list[tuple[str, str, str]] = []
    for field in fields:
        if not isinstance(field, dict):
            continue
        name = str(field.get("名称") or "").strip()
        values = field.get("取值") if isinstance(field.get("取值"), dict) else {}
        if not name:
            continue
        for asin, value in values.items():
            raw_value = str(value or "").strip()
            if not raw_value:
                continue
            normalized = normalize_filter_attributes([{
                "字段": name, "值": raw_value, "来源": "模型规范化", "置信度": "高",
            }])
            for item in normalized or [{"字段": name, "值": raw_value}]:
                normalized_name = str(item.get("字段") or name).strip()
                normalized_value = str(item.get("值") or raw_value).strip()
                if normalized_name and normalized_value:
                    normalized_items.append((normalized_name, str(asin).upper(), normalized_value))

    names = {name for name, _, _ in normalized_items}
    # 同一父体里只有“长度”没有“尺寸”时，统一归到尺寸；同时存在时保留两者。
    if "长度" in names and "尺寸" not in names:
        normalized_items = [
            ("尺寸" if name == "长度" else name, asin, value)
            for name, asin, value in normalized_items
        ]

    count_fields = {"包装数量", "件数", "数量"}
    merged: dict[str, dict[str, str]] = {}
    for name, asin, value in normalized_items:
        if name in count_fields and not re.search(r"\d", value):
            continue
        merged.setdefault(name, {}).setdefault(asin, value)
    return [{"名称": name, "取值": values} for name, values in merged.items() if values]


def _merge_display_field_rows(fields: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """跨父体按统一字段名合并，避免同一任务出现多组重复列。"""
    merged: dict[str, dict[str, str]] = {}
    for field in fields:
        if not isinstance(field, dict):
            continue
        name = str(field.get("名称") or "").strip()
        values = field.get("取值") if isinstance(field.get("取值"), dict) else {}
        if not name:
            continue
        for asin, value in values.items():
            asin_key, value_text = str(asin).upper(), str(value or "").strip()
            if asin_key and value_text:
                merged.setdefault(name, {}).setdefault(asin_key, value_text)
    return [{"名称": name, "取值": values} for name, values in merged.items() if values]


def _raw_variant_family_fields(payload: Any) -> list[dict[str, Any]]:
    """模型字段判定为空时，直接把西柚 variationDistribution 转成字段结构。"""
    data = payload.get("data") if isinstance(payload, dict) and isinstance(payload.get("data"), dict) else payload
    if not isinstance(data, dict):
        return []
    fields: dict[str, dict[str, str]] = {}
    for item in data.get("variationDistribution") or data.get("variation_distribution") or []:
        if not isinstance(item, dict):
            continue
        asin = str(item.get("asin") or item.get("ASIN") or "").strip().upper()
        if not asin:
            continue
        for attribute in item.get("attributes") or item.get("variants") or []:
            if not isinstance(attribute, dict):
                continue
            name = str(
                attribute.get("dimension")
                or attribute.get("name")
                or attribute.get("field")
                or attribute.get("attribute")
                or ""
            ).strip()
            value = str(
                attribute.get("value")
                or attribute.get("option")
                or attribute.get("text")
                or attribute.get("val")
                or ""
            ).strip()
            if name and value:
                fields.setdefault(name, {})[asin] = value
    return [
        {"名称": name, "可区分": len(set(values.values())) > 1, "取值": values}
        for name, values in fields.items()
        if values
    ]


def _title_variant_display_fields(titles: dict[str, str]) -> list[dict[str, Any]]:
    """把标题里的尺寸/件数等作为展示兜底，不覆盖 distribution 原值。"""
    try:
        from review_intelligence.variant_routing import dynamic_filter_attributes
    except ImportError:
        skill_root = Path(str(getattr(get_settings(), "review_intelligence_skill_root", "") or ""))
        source = skill_root / "src"
        if source.is_dir() and str(source) not in sys.path:
            sys.path.insert(0, str(source))
        try:
            from review_intelligence.variant_routing import dynamic_filter_attributes
        except ImportError:
            return []
    fields: dict[str, dict[str, str]] = {}
    for asin, title in titles.items():
        for attr in dynamic_filter_attributes(title, source="商品标题补充"):
            name = str(attr.get("字段") or "").strip()
            value = str(attr.get("值") or "").strip()
            if name and value:
                fields.setdefault(name, {})[str(asin).upper()] = value
    return [{"名称": name, "取值": values} for name, values in fields.items() if values]


def _raw_variant_display_fields(
    payload: Any,
    titles: dict[str, str] | None = None,
) -> list[dict[str, Any]]:
    """模型展示字段为空时，用原始分布 + 标题做确定性兜底。"""
    raw = _normalize_display_field_rows(_raw_variant_family_fields(payload))
    supplement = _title_variant_display_fields(titles or {})
    return _merge_display_field_rows([*raw, *supplement])


def _model_variant_display_fields(
    job_id: str,
    directory: Path,
    parents: list[str],
) -> Path | None:
    """单独产出"给人看"的规范属性，与归属匹配用的那份完全隔离。

    输入：西柚变体关系原文 + 商品标题原文 + 卖家精灵评论型号原文。
    输出：``enrichment/变体属性_规范.json``（仅报表/展示读取）。
    规则只给通用原则，属性名与写法由模型按本次数据决定，代码不写品类词表；
    取值必须能在原始资料中找到依据，否则丢弃该属性并写审计事件。
    """
    if os.environ.get("REVIEW_INTELLIGENCE_VARIANT_DISPLAY", "1") == "0":
        return None
    settings = get_settings()
    import requests  # 与本模块其它模型调用一致，函数内导入

    cache_path = directory / "enrichment" / "变体属性_规范.json"
    cache: dict[str, Any] = {}
    if cache_path.is_file():
        try:
            cache = json.loads(cache_path.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001 - 缓存损坏就重算
            cache = {}
    cached_parents = cache.get("父体") if isinstance(cache.get("父体"), dict) else {}
    display_fields: list[dict[str, Any]] = []
    per_parent: dict[str, Any] = {}
    model_id = str(getattr(settings, "review_intelligence_model_id", "") or "")
    title_by_asin: dict[str, str] = {}
    title_source = directory / "enrichment" / "商品数据.json"
    if title_source.is_file():
        try:
            title_doc = json.loads(title_source.read_text(encoding="utf-8"))

            def collect_titles(value: Any) -> None:
                if isinstance(value, dict):
                    asin = str(value.get("asin") or value.get("ASIN") or "").strip().upper()
                    title = str(value.get("title") or value.get("标题") or value.get("商品标题") or "").strip()
                    if asin and title:
                        title_by_asin[asin] = title[:300]
                    for child in value.values():
                        collect_titles(child)
                elif isinstance(value, list):
                    for child in value:
                        collect_titles(child)

            collect_titles(title_doc)
        except Exception:  # noqa: BLE001
            title_by_asin = {}
    review_model_samples: dict[str, list[str]] = {}
    inputs_dir = directory / "inputs"
    if inputs_dir.is_dir():
        for sample_path in sorted(inputs_dir.glob("mcp-*.csv")):
            sample_asin = sample_path.stem.replace("mcp-", "").upper()
            collected: list[str] = []
            try:
                with sample_path.open("r", newline="", encoding="utf-8-sig") as stream:
                    for row in csv.DictReader(stream):
                        text = str(row.get("型号") or "").strip()
                        if text and text not in collected:
                            collected.append(text)
                        if len(collected) >= 6:
                            break
            except Exception:  # noqa: BLE001
                continue
            if collected:
                review_model_samples[sample_asin] = collected

    for parent in parents:
        source = directory / "xydc-raw" / f"{parent.upper()}-变体关系.json"
        if not source.is_file():
            continue
        try:
            document = json.loads(source.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            continue
        payload = document.get("payload") if isinstance(document, dict) else None
        payload = payload if payload is not None else document
        family_asins = {str(x).upper() for x in re.findall(r"[A-Z0-9]{10}", json.dumps(payload))}
        family_asins.add(parent.upper())
        title_context = {asin: title_by_asin[asin] for asin in sorted(title_by_asin) if asin in family_asins}
        model_samples = {asin: values for asin, values in review_model_samples.items() if asin in family_asins}
        variant_rows, dimension_definitions = _flatten_variant_relation(
            payload, parent, title_by_asin, review_model_samples,
        )
        model_input = {
            "父体ASIN": parent.upper(),
            "属性定义": dimension_definitions,
            "子体属性明细": variant_rows,
            "变体关系原文": payload,
            "商品标题原文": title_context,
            "评论型号原文": model_samples,
        }
        digest = hashlib.sha256(
            (_VARIANT_DISPLAY_PROMPT_VERSION + json.dumps(model_input, ensure_ascii=False, sort_keys=True)).encode("utf-8")
        ).hexdigest()
        cached = cached_parents.get(parent.upper())
        if isinstance(cached, dict) and cached.get("输入哈希") == digest and cached.get("字段") is not None:
            per_parent[parent.upper()] = cached
            display_fields.extend(cached.get("字段") or [])
            continue
        prompt = (
            "下面是同一父体下已经整理好的【子体属性明细】（每个子ASIN一行，含原始维度、原始值和评论型号样例），以及用于核对的原始资料。\n"
            "请以【子体属性明细】为主，输出每个子体的规范化属性，供人阅读。规则：\n"
            "1. 一个属性只放一条信息；原始写法里混了多条信息的，必须拆成多个属性分别输出。例如颜色值里同时有颜色、件数、尺寸时，必须拆开。\n"
            "2. 同一属性在所有子体上用同一种写法；属性名称与写法由你根据本次数据决定，不要臆造数据里没有的属性。\n"
            "3. 每个取值都必须能在上述原始资料里找到依据；找不到依据就保留原文写法，不要猜测、不要补全。\n"
            "4. 不要把多个原始属性合并成一个字段，也不要把整串原始值直接抄到颜色、款式等字段。\n"
            "只输出 JSON，不要任何解释。格式：\n"
            '{"字段": [{"名称": "属性名", "取值": {"子ASIN": "规范化取值"}}]}\n\n'
            + json.dumps(model_input, ensure_ascii=False)
        )
        try:
            response = requests.post(
                settings.review_intelligence_model_endpoint,
                json={
                    "model": model_id,
                    "messages": [{"role": "user", "content": prompt}],
                    "stream": False,
                    "think": False,
                    "options": {"temperature": 0, "num_predict": 2000},
                },
                timeout=240,
            )
            envelope = response.json()
        except Exception as exc:  # noqa: BLE001 - 展示层失败不影响主流程
            _append_audit_event(job_id, "variant_display_model_failed", {"parent": parent, "error": f"{type(exc).__name__}: {exc}"[:200]})
            continue
        content = ""
        if isinstance(envelope, dict):
            message = envelope.get("message") if isinstance(envelope.get("message"), dict) else {}
            content = str(message.get("content") or envelope.get("response") or "")
        cleaned = content.strip().removeprefix("```json").removeprefix("```").removesuffix("```").strip()
        try:
            parsed = json.loads(cleaned)
        except Exception:  # noqa: BLE001
            _append_audit_event(job_id, "variant_display_model_unparsed", {"parent": parent, "preview": cleaned[:160]})
            continue
        family_fields = parsed.get("字段") if isinstance(parsed, dict) else None
        if not isinstance(family_fields, list) or not family_fields:
            _append_audit_event(job_id, "variant_display_model_empty", {"parent": parent})
            continue
        source_text = re.sub(r"[^0-9a-z\u4e00-\u9fff/]+", "", json.dumps(model_input, ensure_ascii=False).lower())
        kept_fields: list[dict[str, Any]] = []
        dropped: list[str] = []
        for field in family_fields:
            if not isinstance(field, dict) or not str(field.get("名称") or "").strip():
                continue
            values = field.get("取值") if isinstance(field.get("取值"), dict) else {}
            kept_values = {asin: value for asin, value in values.items() if _normalized_value_grounded(value, source_text)}
            if not kept_values:
                dropped.append(str(field.get("名称")))
                continue
            kept_fields.append({"名称": str(field.get("名称")).strip(), "取值": kept_values})
        if not kept_fields:
            _append_audit_event(job_id, "variant_display_model_ungrounded", {"parent": parent, "dropped": dropped[:8]})
            continue
        kept_fields = _normalize_display_field_rows(kept_fields)
        if not kept_fields:
            kept_fields = _raw_variant_display_fields(payload, title_context)
            if kept_fields:
                _append_audit_event(job_id, "variant_display_model_fallback_raw", {
                    "parent": parent, "fields": [str(item.get("名称") or "") for item in kept_fields],
                })
            else:
                _append_audit_event(job_id, "variant_display_model_empty_after_normalization", {"parent": parent})
                continue
        if dropped:
            _append_audit_event(job_id, "variant_display_model_partial_dropped", {"parent": parent, "dropped": dropped[:8]})
        per_parent[parent.upper()] = {"输入哈希": digest, "字段": kept_fields, "prompt版本": _VARIANT_DISPLAY_PROMPT_VERSION}
        display_fields.extend(kept_fields)
    if not per_parent:
        return None
    display_fields = _merge_display_field_rows(display_fields)
    merged: dict[str, Any] = {"父体": per_parent, "字段": display_fields, "模型": model_id, "用途": "报表展示专用，不参与归属匹配"}
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    cache_path.write_text(json.dumps(merged, ensure_ascii=False, indent=2), encoding="utf-8")
    return cache_path


_PROFILE_DIMENSION_HINTS = {
    "人物特征": "使用者身份或人群线索",
    "使用时刻": "时间性线索：具体时刻、时机、季节、节日、天气、事件时点等；地形、场所、区域、地面条件一律不算时刻（那些属于使用地点）",
    "使用地点": "地点、场所、区域、地形线索（如沙漠、软土、硬土岩石、农田、坡地、车道、泳池、墓地、海滩、露台等，各自独立成组，不要合并）",
    "行为": "用户实际操作或动作线索",
    "购买动机": (
        "用户为什么选择或购买它（价值驱动）。必须按买家在意的【具体维度】分开成组；"
        "具体是哪些维度由【本品类的评论证据】决定，不同品类差别很大，不要硬套举例："
        "例如质量与做工、耐用寿命、外观设计、尺寸规格、安装或使用难易、"
        "价格与性价比、与描述一致、包装物流、售后体验等；"
        "不要把其中任何两项合并成一组；"
        "组名必须是买家视角的正向理由（例如「避免地钉弯曲」「省时省力」），"
        "不能直接把故障或差评现象当组名；痛点类标签不参与购买动机"
    ),
}

# 「通用/其他」这类笼统组名对下游没有意义：模型偶尔会把不属于本维度的标签
# 塞进这种组（例如把「在各种户外条件下可靠表现」同时放进时刻/地点/行为）。
# 解析后统一剔除整组并留审计，不硬塞进别的具体组，避免污染那个组的统计。
_PROFILE_GENERIC_GROUP_WORDS = ("通用", "其他", "各类", "综合", "笼统", "未分类")


_PROFILE_DIMENSION_PROMPT_VERSION = "profile-v54-groups60k-jsonformat-ctx64k-nogeneric-specific-shared-neutral-bite-noumbrella-splitdims-stricttime-placekeengroups-batched-synonym4"

# 提炼时的分批上限与断连退避重试间隔（秒）。单批标签数过大（900+）会把本地
# 模型压垮/断连，因此分批喂；合并用"拼接"（同义组后并），不做二次压缩。
_PROFILE_DIMENSION_CHUNK = 200
_PROFILE_RETRY_BACKOFF = (5, 15, 30)
# 组数达到这个量才做"同义合并"（少的时候没必要调模型）
_PROFILE_SYNONYM_MERGE_MIN_GROUPS = 6
# 单个代表组名最多收纳的组名数（含自己），防止出现「一网打尽」的兜底组
_PROFILE_SYNONYM_MERGE_MAX_MEMBERS = 5
# 不许把别的组并进这些兜底组名（会把信息压没）
_PROFILE_MERGE_SINK_WORDS = ("物体", "各类", "其他", "综合", "笼统", "未分类", "杂项")
# 只由一个笼统词构成、不能当集合点的组名（精确匹配）：
# 例如使用地点里出现「户外」「地面」，会把具体场所全吸进去，必须挡住。
_PROFILE_MERGE_SINK_EXACT = (
    "户外", "地面", "场所", "场地", "地方", "环境", "区域", "位置", "地带",
    "物品", "东西", "物件", "设备", "工具", "材料", "用途", "情况",
)



# 碎组回收：成员数不超过这个值的组，会被归入语义最近的大组
_PROFILE_TAIL_FOLD_MAX_MEMBERS = 2
# 碎组少于这个数量就不折腾了
_PROFILE_TAIL_FOLD_MIN_TAIL = 5


def _fold_tail_groups(
    invoke, dimension: str, groups: dict[str, list[str]],
    tail_max: int = _PROFILE_TAIL_FOLD_MAX_MEMBERS,
    min_tail: int = _PROFILE_TAIL_FOLD_MIN_TAIL,
) -> dict[str, list[str]]:
    """把「碎组」（成员很少的小组）归入语义最接近的已有大组，减少报告里的碎片。

    只回收碎组，大组之间不做任何合并；成员是"换归属"而不是删除，信息不丢。
    归入目标必须是已有大组，且不能是笼统名；模型说"无关"就保持原样。
    """
    tail = {name: members for name, members in groups.items() if len(members) <= tail_max}
    main = {name: members for name, members in groups.items() if len(members) > tail_max}
    if len(tail) < min_tail or len(main) < 2:
        return groups

    def _line(name: str, members: list[str]) -> str:
        return f"- {name} | " + "、".join(str(item) for item in members[:6])

    prompt = (
        "严格只输出 JSON（不要解释文字、不要 Markdown 标题或列表）。\n"
        f"下面是「{dimension}」维度已经分好的【大组】和【碎组】。\n"
        "请把每个碎组归入**语义最接近**的那个大组（看的是同一类对象或同一个意思，不是字面像）。\n"
        "如果某个碎组确实和任何大组都不同类，就把它自己填进去（表示保持原样）。\n"
        "\n大组：\n"
        + "\n".join(_line(name, members) for name, members in main.items())
        + "\n\n碎组：\n"
        + "\n".join(_line(name, members) for name, members in tail.items())
        + "\n\n格式：\n"
        + json.dumps({"归入": {next(iter(tail)): next(iter(main))}}, ensure_ascii=False)
        + "\n\n再次强调：只输出上面的 JSON，不要任何解释文字。"
    )
    try:
        text = (invoke(prompt) or "").strip()
        text = re.sub(r",(\s*[\]}])", r"\1", text)
        parsed = json.loads(text)
    except Exception:  # noqa: BLE001 - 回收失败就保持原样
        return groups
    if not isinstance(parsed, dict):
        return groups
    mapping = parsed.get("归入")
    if not isinstance(mapping, dict):
        return groups

    folded: dict[str, list[str]] = {name: list(members) for name, members in main.items()}
    for name, members in tail.items():
        target = str(mapping.get(name) or "").strip()
        if target not in main or any(word in target for word in _PROFILE_MERGE_SINK_EXACT):
            folded[name] = list(members)  # 没给出有效归属就保持原样
            continue
        bucket = folded[target]
        for member in members:
            if member not in bucket:
                bucket.append(member)
    return folded


def _redistribute_generic_group(
    invoke, dimension: str, members: list[str], existing_groups: list[dict[str, Any]],
) -> tuple[dict[str, list[str]], list[str]]:
    """把笼统组（模型没地方放就丢进来的那种）的成员重新分配掉。

    规则：优先归入**已有具体组**（组名原样照抄）；确实没有合适的，才新建一个具体组。
    返回 (目标组名 -> 成员列表, 没能分配的成员列表)。
    模型没按要求输出时返回 ({}, members)，由调用方按原逻辑丢弃——绝不硬塞。
    """
    members = [str(item).strip() for item in members if str(item).strip()]
    if not members:
        return {}, []
    lines: list[str] = []
    for group in existing_groups:
        name = str(group.get("含义") or "").strip()
        if not name:
            continue
        sample = "、".join(str(x) for x in (group.get("成员") or [])[:4])
        lines.append(f"- {name}" + (f"（示例：{sample}）" if sample else ""))
    prompt = (
        "严格只输出 JSON（不要解释文字、不要 Markdown 标题或列表）。\n"
        f"下面是「{dimension}」维度里一批**没分好**的细标签，请把每一条分配到最合适的组：\n"
        "1. 优先用【已有组】里的组名（必须原样照抄，一个字都不要改）；\n"
        "2. 确实没有合适的，才给它起一个**具体**的新组名（不超过 12 个字，写清「对什么做了什么」）；\n"
        "3. 新组名不许用「通用」「其他」「各类」「综合」「笼统」这类词，也不许只写一个笼统名词；\n"
        "4. 每条标签只归一个组，不要丢。\n"
        "\n【已有组】：\n" + ("\n".join(lines) if lines else "（暂无）") + "\n"
        "\n【待分配标签】：\n" + "\n".join(f"- {item}" for item in members[:60]) + "\n"
        "\n格式：\n" + json.dumps({"分配": {members[0]: "组名"}}, ensure_ascii=False)
        + "\n\n再次强调：只输出上面的 JSON，不要任何解释文字。"
    )
    try:
        text = (invoke(prompt) or "").strip()
        text = re.sub(r",(\s*[\]}])", r"\1", text)
        parsed = json.loads(text)
    except Exception:  # noqa: BLE001 - 分配失败就交给调用方按原逻辑丢弃
        return {}, members
    mapping = parsed.get("分配") if isinstance(parsed, dict) else None
    if not isinstance(mapping, dict):
        return {}, members
    known = set(members)
    buckets: dict[str, list[str]] = {}
    for label, target in mapping.items():
        label = str(label).strip()
        if label not in known:
            continue
        target = str(target or "").strip()[:20]
        if not target or any(word in target for word in _PROFILE_GENERIC_GROUP_WORDS):
            continue
        bucket = buckets.setdefault(target, [])
        if label not in bucket:
            bucket.append(label)
    assigned = {item for items in buckets.values() for item in items}
    return buckets, [item for item in members if item not in assigned]


def _char_overlap(left: str, right: str) -> float:
    """两个组名的字符重合度（确定性，用于超限时挑选最接近代表名的成员）。"""
    a, b = set(left), set(right)
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def _canonicalise_profile_groups(
    invoke, dimension: str, groups: dict[str, list[str]], floor: int | None = None,
    extra_rules: str = "",
) -> dict[str, list[str]]:
    """分批提炼之后的兜底归并：把「表达同一个意思」的组名并到代表组名上。

    设计要点：
    - 只合近义/同义，指向不同对象或目的的一律保留，避免变粗；
    - 单次调用会抖（同一份输入有时并、有时返回恒等映射），所以每轮跑两次取并集；
    - 代表组名必须原样来自清单；不许把别的组并进「物体/各类/其他…」这类兜底名；
    - 单个组最多收纳 _PROFILE_SYNONYM_MERGE_MAX_MEMBERS 个，超限的把字符重合度低的
      成员还原成自己，防止出现「一网打尽」的粗组；
    - 合并后组数低于 floor 视为压过头，放弃合并、保持原样（绝不因为合并丢组）。
    """
    names = list(groups.keys())
    if len(names) < _PROFILE_SYNONYM_MERGE_MIN_GROUPS:
        return groups
    name_set = set(names)
    if floor is None:
        floor = max(3, (len(names) * 2 + 9) // 10)

    target = {name: name for name in names}

    def _members(rep: str) -> list[str]:
        collected: list[str] = []
        for name in names:
            if target[name] != rep:
                continue
            for member in groups[name]:
                if member not in collected:
                    collected.append(member)
        return collected

    def _ask(current: list[str]) -> dict[str, str]:
        prompt = (
            "严格只输出 JSON（不要解释文字、不要 Markdown 标题或列表）。\n"
            f"下面是「{dimension}」维度已分好的全部组名。请把**意思相同或几乎相同**的组名合并到同一个代表组名上。\n"
            "判断标准：只要两个组名指向同一种东西、同一个动作或同一种好处，"
            "只是语序颠倒、详略不同、同义词替换或侧重不同，就合并；"
            "指向明显不同的对象或目的的不要合并。\n"
            + extra_rules
            + "下面的「示例标签」说明该组实际收纳了哪些细标签，判断时据此对齐语义。\n"
            "\n要求：\n"
            "1. 代表组名必须**从给出的组名里原样选一个**，不许自己新造名字；\n"
            f"2. 一个代表组名最多收纳 {_PROFILE_SYNONYM_MERGE_MAX_MEMBERS} 个组名（含它自己）；\n"
            "3. 不许把别的组并进「物体」「各类」「其他」「综合」这类笼统组名里；\n"
            "4. 每个组名都要出现，且只能归属一个代表（自己就是代表的就写自己）。\n"
            "\n格式：\n"
            + json.dumps({"组名": "代表组名"}, ensure_ascii=False)
            + "\n\n组名清单（组名 | 成员数 | 示例标签）：\n"
            + "\n".join(
                f"{rep} | {len(_members(rep))} | " + "、".join(_members(rep)[:6])
                for rep in current
            )
            + "\n\n再次强调：只输出上面的 JSON，不要任何解释文字。"
        )
        try:
            text = (invoke(prompt) or "").strip()
            text = re.sub(r",(\s*[\]}])", r"\1", text)
            parsed = json.loads(text)
        except Exception:  # noqa: BLE001 - 合并失败就保持原样，绝不丢组
            return {}
        if not isinstance(parsed, dict):
            return {}
        step: dict[str, str] = {}
        for name in current:
            rep = str(parsed.get(name) or name).strip() or name
            if rep == name or rep not in name_set:
                continue
            if rep in _PROFILE_MERGE_SINK_EXACT:
                continue
            if any(word in rep for word in _PROFILE_MERGE_SINK_WORDS):
                continue
            step[name] = rep
        return step

    def _resolve(name: str, step: dict[str, str]) -> str:
        for _ in range(10):
            nxt = step.get(name)
            if not nxt or nxt == name:
                break
            name = nxt
        return name

    for _round in range(2):
        current = sorted({target[name] for name in names})
        if len(current) < _PROFILE_SYNONYM_MERGE_MIN_GROUPS:
            break
        step: dict[str, str] = {}
        for _attempt in range(2):  # 单次判断会抖，跑两次取并集
            step.update(_ask(current))
        if not step:
            break
        changed = False
        for name in names:
            resolved = _resolve(target[name], step)
            if resolved != target[name]:
                changed = True
            target[name] = resolved
        if not changed:
            break

    buckets: dict[str, list[str]] = {}
    for name in names:
        buckets.setdefault(target[name], []).append(name)
    for rep, members in list(buckets.items()):
        if len(members) <= _PROFILE_SYNONYM_MERGE_MAX_MEMBERS:
            continue
        ranked = sorted(members, key=lambda item: (-_char_overlap(item, rep), item))
        for name in ranked[_PROFILE_SYNONYM_MERGE_MAX_MEMBERS:]:
            target[name] = name

    merged: dict[str, list[str]] = {}
    for name in names:
        bucket = merged.setdefault(target[name], [])
        for member in groups[name]:
            if member not in bucket:
                bucket.append(member)
    if len(merged) < floor:
        return groups
    return merged


def _normalise_profile_groups(raw: Any, chunk_labels: list[str]) -> dict[str, list[str]]:
    """把单批输出（编号->组名，或 [{含义,成员}]）统一成 {组名: [标签原文]}。"""
    out: dict[str, list[str]] = {}
    if isinstance(raw, dict):
        for key, value in raw.items():
            try:
                index = int(key)
            except (TypeError, ValueError):
                continue
            if index < 0 or index >= len(chunk_labels):
                continue
            name = str(value or "").strip()[:20]
            if not name:
                continue
            bucket = out.setdefault(name, [])
            if chunk_labels[index] not in bucket:
                bucket.append(chunk_labels[index])
    elif isinstance(raw, list):
        for entry in raw:
            row = entry if isinstance(entry, dict) else {"成员": entry}
            name = str(row.get("含义") or row.get("meaning") or "").strip()[:20]
            members = row.get("成员") if isinstance(row.get("成员"), list) else [row.get("成员")]
            for item in members:
                try:
                    index = int(item)
                except (TypeError, ValueError):
                    continue
                if index < 0 or index >= len(chunk_labels):
                    continue
                label = chunk_labels[index]
                bucket = out.setdefault(name or label, [])
                if label not in bucket:
                    bucket.append(label)
    return out




# 四块画像与打标签阶段 16 维编码的对应关系（确定性取数，不再让模型重复判断）
# 这两个块的细标签本身就少而具体（地点/时刻），直接用细标签当组名；
# 人物特征与行为标签量大，仍用归并母标签。
_PROFILE_DIM_FINE_LABEL_GROUPS = {"使用地点", "使用时刻"}
# 这些块做完组名后，再用向量相似度合并一次（正反说法/同义说法归一）
# 购买动机 / 行为不参与向量合并：组名都来自已归并的母标签，且同一动作或同一品类
# 前缀会让相似度虚高（「锚固围栏 / 锚固木材 / 锚固鸡舍」0.77~0.87），
# 低阈值会把整块并成一组（实测行为 14 组并成 1 组，「锚固围栏」占 93.9%）。
_PROFILE_DIM_EMBEDDING_MERGE = {"人物特征", "使用地点", "使用时刻"}
# 购买动机的标签来源（含 NON_PRODUCT 的包装/物流/客服）
_PROFILE_MOTIVE_TYPES = ("selling_point", "unmet_need")

# 场景轴纠错的最终结果（细标签 -> S01~S04）；由 _build_profile_dimensions_from_codes 写入，
# 下游"16维标签"列改用它取数，保证展示的编码与所在分区一致。
_SCENARIO_LABEL_AXIS: dict[str, str] = {}

_PROFILE_DIMENSION_CODES = {
    "人物特征": ("persona", ("P01", "P02", "P03")),
    "使用时刻": ("scenario", ("S04",)),
    "使用地点": ("scenario", ("S02",)),
    "行为": ("scenario", ("S03",)),
}


# 场景轴纠错词表（通用词，不依赖品类）
# 太宽泛、不适合当地点组名的词
_PROFILE_TOO_BROAD_NAMES = ("地面", "户外", "场所", "区域", "场地", "环境", "位置", "土地")

# 通用中文场所词归一：只处理「同一个地方的不同叫法」，不涉及任何品类。
# 实测 embedding 把「庭院」判得离「花园」更近（0.845），但它和「院子」是同一个地方。
_PLACE_LABEL_ALIASES = {
    "庭院": "院子",
    "院落": "院子",
    "天井": "院子",
    "前庭": "前院",
}

# 母标签名能否直接当组名：环境/地形/条件类概括名盖不住具体场所或时刻，
# 宁可保留细标签原文，也不要拿「地形与表面状况」这种名字糊上去。
_PROFILE_PARENT_NAME_REJECT_WORDS = (
    "环境", "地形", "表面", "状况", "条件", "背景", "季节", "天气", "场所",
    "区域", "户外", "地面", "位置", "土地", "各类", "综合", "其他", "通用",
)
# 跨度过大的笼统时段：说明不了"什么时候用"，不能当使用时刻
# 笼统时段（跨度大到说明不了"什么时候用"）+ 日历月份（多为"购买月份"被误读成使用时机）
_PROFILE_TOO_BROAD_TIME_WORDS = (
    "全年", "整年", "常年", "长期", "一整年",
    "一月", "二月", "三月", "四月", "五月", "六月", "七月", "八月", "九月", "十月", "十一月", "十二月",
    "1月", "2月", "3月", "4月", "5月", "6月", "7月", "8月", "9月", "10月", "11月", "12月",
)
# 用途/送礼/行程类：讲的是"用来干什么"，属于行为（使用任务），不是"什么时候用"
_PROFILE_USAGE_WORDS = ("礼物", "送礼", "赠礼", "葬礼", "度假")
# 物件/装饰名：被误标成"使用时刻"的东西（屏风、雨棚、骷髅装饰…），不是时机
_PROFILE_TIME_OBJECT_WORDS = (
    "屏风", "雨棚", "雨篷", "车棚", "系绳", "绳索", "拉绳", "桩", "支架", "架",
    "装饰", "雕像", "雕塑", "骷髅", "女巫", "充气", "灯饰", "花环", "围栏", "围挡",
)

_PROFILE_AXIS_ACTION_WORDS = (
    "固定", "锤入", "安装", "支撑", "加固", "标记", "施工", "打入", "插入",
    "校正", "锚固", "封堵", "建造", "搭建", "替换", "训练", "圈养", "控制",
)
_PROFILE_AXIS_TIME_WORDS = (
    "季节", "冬季", "秋天", "秋季", "春天", "夏季", "霜冻", "冻土", "圣诞节",
    "万圣节", "节日", "周末", "风暴", "大风", "强风", "雨后", "夜间",
)


# 环境/条件类标签的归属线索（比向量更干脆）
_PROFILE_AXIS_TIME_HINT_WORDS = ("季节", "节日", "天气", "风", "雨", "霜", "冻", "气候")
_PROFILE_AXIS_PLACE_HINT_WORDS = ("地形", "地面", "土壤", "场所", "地貌")


def _profile_parent_name_usable(name: str, axis_code: str) -> bool:
    """母标签名能否直接当组名：要是干净的具体说法，且不能指向别的轴。"""
    text = str(name or "").strip()
    if not text or text in _PROFILE_TOO_BROAD_NAMES:
        return False
    if any(word in text for word in _PROFILE_PARENT_NAME_REJECT_WORDS):
        return False
    return _correct_scenario_axis(text, axis_code) == axis_code


def _correct_scenario_axis(label: str, code: str) -> str:
    """逐细标签纠错：时间类词归 S04、地点类词归 S02、动作类词归 S03，其余保持原编码。"""
    if code not in {"S01", "S02", "S03", "S04"}:
        return code
    text = str(label or "")
    # 用途/送礼/行程（"圣诞节礼物""临时葬礼旅行""多日度假"）是使用任务，不是时刻
    if any(word in text for word in _PROFILE_USAGE_WORDS):
        return "S03"
    # 优先级：动作 > 时间 > 地点（否则「将桩打入地面」会被「地面」抢到地点去）
    if any(word in text for word in _PROFILE_AXIS_ACTION_WORDS):
        return "S03"
    if any(word in text for word in _PROFILE_AXIS_TIME_WORDS) or any(
        word in text for word in _PROFILE_AXIS_TIME_HINT_WORDS
    ):
        return "S04"
    if any(word in text for word in _PROFILE_AXIS_PLACE_HINT_WORDS):
        return "S02"
    return code


_PROFILE_AXIS_ANCHORS = {
    "S02": "位置、场所、地形、地面、院子、花园",
    "S03": "固定、安装、支撑、加固等动作",
    "S04": "季节、节日、天气、时期、时刻",
}
# 只对这些"可疑"标签做向量复核（环境/地形/条件这类最容易串轴）
_PROFILE_AXIS_SUSPICIOUS_WORDS = (
    "环境", "地形", "条件", "背景", "状况", "天气", "气候", "因素",
)


def _vector_axis_correction(labels: dict[str, str], margin: float = 0.05) -> dict[str, str]:
    """只对可疑标签做向量复核：谁最像就归谁，且要明显更贴合（margin）才改。"""
    suspects = [
        label for label in labels
        if any(word in label for word in _PROFILE_AXIS_SUSPICIOUS_WORDS)
    ]
    if not suspects:
        return labels
    try:
        import math  # noqa: PLC0415

        import requests  # noqa: PLC0415

        settings = get_settings()
        endpoint = str(getattr(settings, "review_rag_embedding_endpoint", "") or "").rstrip("/")
        model = str(getattr(settings, "review_rag_embedding_model", "") or "")
        if not endpoint or not model:
            return labels
        codes = list(_PROFILE_AXIS_ANCHORS)
        texts = list(_PROFILE_AXIS_ANCHORS.values()) + suspects
        vectors: list[list[float]] = []
        for start in range(0, len(texts), 32):
            resp = requests.post(
                f"{endpoint}/api/embed",
                json={"model": model, "input": texts[start:start + 32]},
                timeout=180,
            )
            resp.raise_for_status()
            vectors.extend(resp.json().get("embeddings") or [])
    except Exception:  # noqa: BLE001 - 向量不可用就保持规则结果
        return labels
    if len(vectors) != len(texts):
        return labels

    def _cos(a, b) -> float:
        dot = sum(x * y for x, y in zip(a, b))
        na = math.sqrt(sum(x * x for x in a))
        nb = math.sqrt(sum(y * y for y in b))
        return dot / (na * nb) if na and nb else 0.0

    anchor_vectors = vectors[:len(codes)]
    fixed = dict(labels)
    for index, label in enumerate(suspects):
        scores = {code: _cos(vectors[len(codes) + index], anchor_vectors[i]) for i, code in enumerate(codes)}
        best = max(scores, key=lambda code: scores[code])
        current = labels[label]
        if best != current and scores[best] - scores.get(current, 0.0) >= margin:
            fixed[label] = best
    return fixed


_FINE_LABEL_MERGE_TYPES = {"selling_point", "pain_point", "unmet_need"}


def _unify_dimension_codes(payload: dict[str, Any]) -> dict[str, Any]:
    """同一母标签被不同批次分到多个 16 维编码时，按提及次数取多数统一。

    打标是分批独立做的，同一概念可能被分到 S02/S03/S04 等不同编码；
    这里做一次全局仲裁，保证母标签只落在一个编码上（5 维随之稳定）。
    """
    from collections import Counter, defaultdict

    aggregates = payload.get("aggregates") or []
    weights: dict[tuple[str, str], Counter[str]] = defaultdict(Counter)
    code_names: dict[str, str] = {}
    for row in aggregates:
        code = str(row.get("dimension_code") or "")
        name = str(row.get("canonical_zh") or "")
        if not code or not name:
            continue
        weights[(str(row.get("type") or ""), name)][code] += int(row.get("mention_count") or 0)
        if row.get("dimension_name"):
            code_names.setdefault(code, str(row.get("dimension_name")))

    best_code = {
        key: counter.most_common(1)[0][0]
        for key, counter in weights.items()
        if len(counter) > 1
    }
    if not best_code:
        return {"status": "ok", "unified_labels": 0, "changed_rows": 0}

    changed_rows = 0
    for row in aggregates:
        key = (str(row.get("type") or ""), str(row.get("canonical_zh") or ""))
        target = best_code.get(key)
        if not target or str(row.get("dimension_code") or "") == target:
            continue
        row["dimension_code"] = target
        row["dimension_name"] = code_names.get(target, row.get("dimension_name") or "")
        changed_rows += 1

    return {"status": "ok", "unified_labels": len(best_code), "changed_rows": changed_rows}


def _merge_rows_by_label(aggregates: list[dict[str, Any]]) -> int:
    """合并 (ASIN, type, 母标签, 编码) 完全相同的聚合行，提及次数与证据累加。"""
    merged: dict[tuple[str, str, str, str], dict[str, Any]] = {}
    output: list[dict[str, Any]] = []
    changed = 0
    for row in aggregates:
        key = (
            str(row.get("asin") or ""), str(row.get("type") or ""),
            str(row.get("canonical_zh") or ""), str(row.get("dimension_code") or ""),
        )
        target = merged.get(key)
        if target is None:
            clone = dict(row)
            clone["fine_labels"] = [
                dict(item) for item in (row.get("fine_labels") or []) if isinstance(item, dict)
            ]
            clone["evidence_review_keys"] = list(row.get("evidence_review_keys") or [])
            clone["evidence_samples"] = [str(item) for item in (row.get("evidence_samples") or [])]
            merged[key] = clone
            output.append(clone)
            continue

        changed += 1
        target["mention_count"] = int(target.get("mention_count") or 0) + int(row.get("mention_count") or 0)
        target["original_mention_count"] = (
            int(target.get("original_mention_count") or 0) + int(row.get("original_mention_count") or 0)
        )
        index = {
            str(item.get("fine_label_zh") or item.get("fine_label_en") or ""): item
            for item in target["fine_labels"]
        }
        for item in row.get("fine_labels") or []:
            if not isinstance(item, dict):
                continue
            name = str(item.get("fine_label_zh") or item.get("fine_label_en") or "")
            hit = index.get(name)
            if hit is not None:
                hit["mention_count"] = int(hit.get("mention_count") or 0) + int(item.get("mention_count") or 0)
            else:
                copy_item = dict(item)
                target["fine_labels"].append(copy_item)
                index[name] = copy_item
        target["evidence_review_keys"] = list(
            dict.fromkeys(
                list(target.get("evidence_review_keys") or []) + list(row.get("evidence_review_keys") or [])
            )
        )
        target["evidence_samples"] = list(
            dict.fromkeys(
                list(target.get("evidence_samples") or [])
                + [str(item) for item in (row.get("evidence_samples") or [])]
            )
        )[:8]
        review_total = int(target.get("review_total") or 0)
        if review_total:
            target["mention_rate"] = round(int(target.get("mention_count") or 0) / review_total, 6)
        target["fine_labels"] = sorted(
            target["fine_labels"], key=lambda item: -int(item.get("mention_count") or 0)
        )

    aggregates[:] = output
    return changed


def _normalize_evidence_text(text: Any) -> str:
    """去掉 HTML 实体/标签/空白与标点，只留可比较的正文。"""
    value = html.unescape(str(text or ""))
    value = re.sub(r"<[^>]+>", " ", value)
    value = re.sub(r"[\s\u3000]+", " ", value)
    value = re.sub(r"[^0-9a-zA-Z\u4e00-\u9fff ]+", " ", value)
    return re.sub(r"[\s\u3000]+", " ", value).strip().lower()


def _run_quality_checks(payload: dict[str, Any]) -> dict[str, Any]:
    """产出后自动体检：跨编码率、母标签近义对、证据匹配率、标签密度。"""
    aggregates = payload.get("aggregates") or []
    reviews = payload.get("原始评论") or []
    evidence = payload.get("evidence") or []

    codes_by_label: dict[tuple[str, str], set[str]] = defaultdict(set)
    names_by_type: dict[str, list[str]] = defaultdict(list)
    for row in aggregates:
        name = str(row.get("canonical_zh") or "")
        if not name:
            continue
        codes_by_label[(str(row.get("type") or ""), name)].add(str(row.get("dimension_code") or ""))
        names_by_type[str(row.get("type") or "")].append(name)

    total_labels = len(codes_by_label)
    cross_code = sum(1 for codes in codes_by_label.values() if len(codes) > 1)
    cross_code_rate = round(cross_code / total_labels, 4) if total_labels else 0.0

    synonym_pairs = 0
    synonym_examples: list[str] = []
    for names in names_by_type.values():
        unique = list(dict.fromkeys(names))
        for left in range(len(unique)):
            for right in range(left + 1, len(unique)):
                if difflib.SequenceMatcher(a=unique[left], b=unique[right]).ratio() >= 0.85:
                    synonym_pairs += 1
                    if len(synonym_examples) < 5:
                        synonym_examples.append(f"{unique[left]} / {unique[right]}")

    joined = _normalize_evidence_text(" ".join(str(item.get("review_content") or "") for item in reviews))
    matched = 0
    for item in evidence:
        quote = _normalize_evidence_text(item.get("original_review") or item.get("evidence_quote") or "")
        if quote and quote in joined:
            matched += 1
    evidence_rate = round(matched / len(evidence), 4) if evidence else 0.0

    density = round(len(aggregates) / len(reviews) * 100, 1) if reviews else 0.0
    issues: list[str] = []
    if cross_code_rate > 0.05:
        issues.append(f"跨编码母标签 {cross_code_rate:.1%} 超过 5%")
    if synonym_pairs > 5:
        issues.append(f"母标签近义对 {synonym_pairs} 组超过 5")
    if evidence and evidence_rate < 0.95:
        issues.append(f"证据摘录命中原文 {evidence_rate:.1%} 低于 95%")

    return {
        "status": "warn" if issues else "ok",
        "labels": total_labels,
        "cross_code_labels": cross_code,
        "cross_code_rate": cross_code_rate,
        "synonym_pairs": synonym_pairs,
        "synonym_examples": synonym_examples,
        "evidence_items": len(evidence),
        "evidence_match_rate": evidence_rate,
        "labels_per_100_reviews": density,
        "issues": issues,
    }


def _merge_aggregate_fine_labels(payload: dict[str, Any]) -> dict[str, Any]:
    """用向量模型把同一母标签下近义的细标签并掉，减少'安装容易/简单/轻松'这类碎片。"""
    try:
        from app.services.review_rag.embedder import embed_texts
    except Exception as exc:  # noqa: BLE001
        return {"status": "skipped", "reason": f"embedder unavailable: {exc}"}

    # 0.82 是实测出来的分界：能并掉「坚固/坚固不变形(0.882)」「耐锈/不易生锈(0.891)」，
    # 又不会把「坚固/坚固且无锈(0.819)」这类不同属性的并到一起。
    _profile_threshold = 0.82
    try:
        threshold = float(os.getenv("REVIEW_FINE_LABEL_MERGE_THRESHOLD", str(_profile_threshold)))
    except ValueError:
        threshold = _profile_threshold

    rows_touched = 0
    before_total = 0
    after_total = 0
    for row in payload.get("aggregates") or []:
        if str(row.get("type") or "") not in _FINE_LABEL_MERGE_TYPES:
            continue
        fines = [item for item in (row.get("fine_labels") or []) if isinstance(item, dict)]
        if len(fines) < 2:
            continue
        labels = [str(item.get("fine_label_zh") or item.get("fine_label_en") or "").strip() for item in fines]
        if any(not label for label in labels):
            continue
        try:
            vectors = embed_texts(labels)
        except Exception:  # noqa: BLE001 - 向量服务不可用时保持现状
            continue
        if len(vectors) != len(labels):
            continue

        parent_index = list(range(len(fines)))

        def find(index: int) -> int:
            while parent_index[index] != index:
                parent_index[index] = parent_index[parent_index[index]]
                index = parent_index[index]
            return index

        def cosine(left_vector: list[float], right_vector: list[float]) -> float:
            dot = sum(a * b for a, b in zip(left_vector, right_vector))
            norm_left = sum(a * a for a in left_vector) ** 0.5
            norm_right = sum(b * b for b in right_vector) ** 0.5
            if not norm_left or not norm_right:
                return 0.0
            return dot / (norm_left * norm_right)

        for left in range(len(fines)):
            for right in range(left + 1, len(fines)):
                if cosine(vectors[left], vectors[right]) >= threshold:
                    root_left, root_right = find(left), find(right)
                    if root_left != root_right:
                        parent_index[root_right] = root_left

        clusters: dict[int, list[int]] = {}
        for index in range(len(fines)):
            clusters.setdefault(find(index), []).append(index)

        merged: list[dict[str, Any]] = []
        for members in clusters.values():
            if len(members) == 1:
                merged.append(fines[members[0]])
                continue
            best = max(
                members,
                key=lambda index: (int(fines[index].get("mention_count") or 0), -len(labels[index])),
            )
            record = dict(fines[best])
            record["mention_count"] = sum(int(fines[index].get("mention_count") or 0) for index in members)
            record["merged_from"] = [labels[index] for index in members if index != best][:8]
            merged.append(record)

        before_total += len(fines)
        after_total += len(merged)
        rows_touched += 1
        row["fine_labels"] = sorted(merged, key=lambda item: -int(item.get("mention_count") or 0))

    return {
        "status": "ok",
        "threshold": threshold,
        "rows_touched": rows_touched,
        "fine_labels_before": before_total,
        "fine_labels_after": after_total,
    }


def _merge_groups_by_embedding(
    groups: dict[str, list[str]], threshold: float = 0.78,
    weights: dict[str, int] | None = None,
) -> dict[str, list[str]]:
    """用本地向量模型把"意思相同"的组名并起来（确定性：同一输入永远同一结果）。

    余弦相似度 >= threshold 的组名归为一簇，代表名取最短的那个（更像核心名词）。
    向量模型不可用/调用失败时原样返回，绝不阻断主流程。
    """
    names = list(groups)
    if len(names) < 2:
        return groups
    import math  # noqa: PLC0415 - 与本模块其它模型调用一致，函数内导入

    import requests  # noqa: PLC0415

    try:
        settings = get_settings()
        endpoint = str(getattr(settings, "review_rag_embedding_endpoint", "") or "").rstrip("/")
        model = str(getattr(settings, "review_rag_embedding_model", "") or "")
        if not endpoint or not model:
            return groups
        # 市场级任务可能有上千条标签，单请求会超时/被截断，分批取向量
        vectors: list[list[float]] = []
        for start in range(0, len(names), 64):
            response = requests.post(
                f"{endpoint}/api/embed",
                json={"model": model, "input": names[start:start + 64]},
                timeout=180,
            )
            response.raise_for_status()
            vectors.extend(response.json().get("embeddings") or [])
    except Exception:  # noqa: BLE001 - 向量模型不可用就保持原样
        return groups
    if len(vectors) != len(names):
        return groups

    def _cosine(left: list[float], right: list[float]) -> float:
        dot = sum(a * b for a, b in zip(left, right))
        norm_left = math.sqrt(sum(a * a for a in left))
        norm_right = math.sqrt(sum(b * b for b in right))
        return dot / (norm_left * norm_right) if norm_left and norm_right else 0.0

    # 先把向量归一化，之后只算点积（省掉每条重复算模长）
    import operator  # noqa: PLC0415

    unit: list[list[float]] = []
    for vector in vectors:
        norm = math.sqrt(sum(value * value for value in vector)) or 1.0
        unit.append([value / norm for value in vector])

    # 领队合并：按提及次数从高到低，每条标签要么自己当簇心，要么并入
    # "跟簇心本人够像"的簇。不像并查集那样顺着 A~B~C 一路串起来——
    # 市场级任务几百条标签时，串联会把整块吞成一团（实测"大风天气"吞了
    # 圣诞节/万圣节/冬季，"院子"吞了粘土土壤/露台/草坪）。
    order = sorted(
        range(len(names)),
        key=lambda index: (
            -(weights.get(names[index], 0) if weights else 0),
            len(names[index]),
            names[index],
        ),
    )
    assigned = [False] * len(names)
    clusters: list[list[str]] = []
    for index in order:
        if assigned[index]:
            continue
        assigned[index] = True
        members = [index]
        rep_vector = unit[index]
        for other in order:
            if assigned[other]:
                continue
            if sum(map(operator.mul, rep_vector, unit[other])) >= threshold:
                assigned[other] = True
                members.append(other)
        clusters.append(members)
    # 第二轮：孤立的单标签组，若与某个已有簇里的"某个成员"近乎同义（>=0.9），
    # 允许并进去。例：`在庭院中使用` 与 `庭院使用` 相似度 0.902，但它跟
    # 簇心 `院子` 只有 0.754——只看簇心会把它拆开，看成员就并得回来。
    # 门槛放在 0.9（远高于常规阈值），所以不会把 0.75~0.8 的近似一路串联成巨团。
    near_dup = max(threshold, 0.9)
    singles = [cluster for cluster in clusters if len(cluster) == 1]
    clusters = [cluster for cluster in clusters if len(cluster) > 1]
    for single in singles:
        index = single[0]
        best_value, best_cluster = 0.0, None
        for cluster in clusters:
            for other in cluster:
                value = sum(map(operator.mul, unit[index], unit[other]))
                if value > best_value:
                    best_value, best_cluster = value, cluster
        if best_cluster is not None and best_value >= near_dup:
            best_cluster.append(index)
        else:
            clusters.append(single)
    # 名称还原（每个簇按提及次数选代表名，由下方统一处理）
    clusters = [[names[item] for item in cluster] for cluster in clusters]
    if len(clusters) == len(names):
        return groups
    merged: dict[str, list[str]] = {}
    for members in clusters:
        # 组名别用「户外/地面」这种纯宽泛词：优先在成员里挑最重的具体名字
        concrete = [name for name in members if str(name) not in _PROFILE_TOO_BROAD_NAMES]
        pool = concrete or members
        if weights:
            rep = max(pool, key=lambda name: (weights.get(name, 0), -len(name)))
        else:
            rep = min(pool, key=lambda name: (len(name), -len(groups[name]), name))
        bucket = merged.setdefault(rep, [])
        for name in members:
            for label in groups[name]:
                if label not in bucket:
                    bucket.append(label)
    return merged


_UNMET_DIRECTION_WORDS = (
    "更", "增加", "减少", "加大", "加长", "加厚", "缩小", "支持", "兼容", "改为",
    "添加", "加入", "去掉", "移除", "延长", "提升", "降低", "可选", "提供", "需要",
    "扩充", "扩展", "增配", "简化", "优化",
    "希望", "想要", "便于", "适配", "增强", "减轻", "替换", "补充",
)


def _fix_unmet_label_names(payload: dict[str, Any]) -> dict[str, Any]:
    """未满足需求的母标签必须带变化方向；纯名词（如「桩长」「形状偏好」）回退到细标签。"""
    renamed: dict[str, str] = {}
    new_name_by_row: dict[int, str] = {}
    for row in payload.get("aggregates") or []:
        if str(row.get("type") or "") != "unmet_need":
            continue
        name = str(row.get("canonical_zh") or "").strip()
        if not name or any(word in name for word in _UNMET_DIRECTION_WORDS):
            continue
        fines = [item for item in (row.get("fine_labels") or []) if isinstance(item, dict)]
        if not fines:
            continue
        _directional = [
            item for item in fines
            if any(word in str(item.get("fine_label_zh") or "") for word in _UNMET_DIRECTION_WORDS)
        ]
        best = max(_directional or fines, key=lambda item: int(item.get("mention_count") or 0))
        fine_name = str(best.get("fine_label_zh") or best.get("fine_label_en") or "").strip()
        if not fine_name or fine_name == name:
            continue
        for _prefix in ("偏好", "喜欢", "倾向于"):
            if fine_name.startswith(_prefix) and len(fine_name) > len(_prefix):
                fine_name = "需要" + fine_name[len(_prefix):]
                break
        row["canonical_zh"] = fine_name
        renamed[name] = fine_name
    if renamed:
        for item in payload.get("evidence") or []:
            if str(item.get("type") or "") != "unmet_need":
                continue
            old = str(item.get("canonical_zh") or "").strip()
            if old in renamed:
                item["canonical_zh"] = renamed[old]
    return renamed

def _build_profile_dimensions_from_codes(
    directory: Path, payload: dict[str, Any],
) -> dict[str, list[dict[str, Any]]] | None:
    """    按打标签阶段就定好的 16 维编码，直接统计出四块画像（纯计数，不调用模型）。

    编码 -> 画像块：P01~P03 人物特征；S02 使用地点；S03 行为；S04 使用时刻。
    组名优先用归并出来的母标签（标签归一映射），没有映射时退回细标签本身；
    成员 = 该组下的细标签原文（下游 summary 按标签原文取数）。
    返回 None 表示这批数据没有可用编码（旧数据），由调用方回退到模型提炼。
    """
    parent_by_label: dict[tuple[str, str], str] = {}
    label_map_path = directory / "enrichment" / "标签归一映射.json"
    if label_map_path.is_file():
        try:
            mapping_payload = json.loads(label_map_path.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001 - 映射坏了就退回细标签名
            mapping_payload = {}
        for key, value in (mapping_payload.get("mappings") or {}).items():
            parts = str(key).split("|")
            zh = parts[2].strip() if len(parts) >= 3 else ""
            parent = str((value or {}).get("parent_zh") or "").strip()
            if zh and parent:
                parent_by_label.setdefault((parts[0].strip(), zh), parent)

    # 逐细标签决定场景轴：取它自己那些证据行的编码多数，再按规则纠错
    label_axis: dict[str, str] = {}
    _votes: dict[str, dict[str, int]] = {}
    for _row in payload.get("evidence") or []:
        if str(_row.get("type") or "") != "scenario":
            continue
        _label = str(_row.get("fine_label_zh") or "").strip()
        _code = str(_row.get("dimension_code") or "").strip()
        if not _label or _code not in {"S01", "S02", "S03", "S04"}:
            continue
        _votes.setdefault(_label, {})
        _votes[_label][_code] = _votes[_label].get(_code, 0) + 1
    for _label, _counts in _votes.items():
        _top = max(_counts, key=lambda key: (_counts[key], key))
        label_axis[_label] = _correct_scenario_axis(_label, _top)
    # 可疑标签（环境/地形/条件类）用向量复核一次，明显更贴合才改
    label_axis = _vector_axis_correction(label_axis)
    _SCENARIO_LABEL_AXIS.clear()
    _SCENARIO_LABEL_AXIS.update(label_axis)
    # 每个细标签的提及次数（用于选代表名：取提及最多的那个）
    label_weight: dict[str, int] = {}
    for _row in payload.get("aggregates") or []:
        for _fine in _row.get("fine_labels") or []:
            if not isinstance(_fine, dict):
                continue
            _lbl = str(_fine.get("fine_label_zh") or _fine.get("fine_label_en") or "").strip()
            if _lbl:
                label_weight[_lbl] = label_weight.get(_lbl, 0) + int(_fine.get("mention_count") or 0)
    found: dict[str, dict[str, list[str]]] = {name: {} for name in _PROFILE_DIMENSION_CODES}
    # 每个场景母标签覆盖了哪些轴：画像子块只能复用「单一轴」的母标签名，
    # 否则「庭院与露台装饰」这种跨地点/时刻/任务的母标签会被当成使用地点组名。
    parent_axes: dict[str, set[str]] = {}
    for _row in payload.get("aggregates") or []:
        if str(_row.get("type") or "") != "scenario":
            continue
        _code = str(_row.get("dimension_code") or "").strip()
        for _fine in _row.get("fine_labels") or []:
            if not isinstance(_fine, dict):
                continue
            _label = str(_fine.get("fine_label_zh") or _fine.get("fine_label_en") or "").strip()
            if not _label:
                continue
            _eff = label_axis.get(_label) or _correct_scenario_axis(_label, _code)
            _parent = parent_by_label.get(("scenario", _label)) or ""
            if _parent:
                parent_axes.setdefault(_parent, set()).add(_eff)
    # 细标签 -> 纠错后的编码；随产物落盘，供报表"16维标签"列取数
    effective_by_label: dict[str, str] = {}
    for row in payload.get("aggregates") or []:
        row_type = str(row.get("type") or "")
        code = str(row.get("dimension_code") or "").strip()
        if not row_type or not code:
            continue
        for name, (want_type, codes) in _PROFILE_DIMENSION_CODES.items():
            if row_type != want_type:
                continue
            for fine in row.get("fine_labels") or []:
                if not isinstance(fine, dict):
                    continue
                label = str(fine.get("fine_label_zh") or fine.get("fine_label_en") or "").strip()
                if not label:
                    continue
                effective_code = code
                if row_type == "scenario":
                    effective_code = label_axis.get(label) or _correct_scenario_axis(label, code)
                    effective_by_label[label] = effective_code
                if effective_code not in codes:
                    continue
                # 跨度过大的笼统时段（学年/全年）在时刻里没有指导意义，不展示
                if name == "使用时刻" and (
                    any(word in label for word in _PROFILE_TOO_BROAD_TIME_WORDS)
                    or any(word in label for word in _PROFILE_TIME_OBJECT_WORDS)
                ):
                    continue
                if name in _PROFILE_DIM_FINE_LABEL_GROUPS:
                    # 地点细标签常是整句（"适合飞机行李架"），一条就占一行；
                    # 母标签名干净时用它当组名，把同类场所收成一组。
                    # 时刻不这么做：时刻的母标签多半是卖点/行为类名字
                    # （实测有「全天候耐用性」），拿来当时刻组名只会更乱。
                    _parent_name = parent_by_label.get((row_type, label)) or ""
                    _parent_pure = parent_axes.get(_parent_name) == {effective_code}
                    group = (
                        _parent_name
                        if name == "使用地点" and _parent_pure and _profile_parent_name_usable(_parent_name, effective_code)
                        else label
                    )
                    if name == "使用地点":
                        group = _PLACE_LABEL_ALIASES.get(group, group)
                else:
                    group = parent_by_label.get((row_type, label)) or label
                    # 母标签是在"原始编码"下归出来的。若这个组名本身指向另一个轴
                    # （例如行为块里的「季节与环境背景」「地形与表面状况」），
                    # 说明它不属于本块，退回用细标签自身当组名，避免块名与成员打架。
                    if row_type == "scenario" and group != label:
                        if _correct_scenario_axis(group, effective_code) != effective_code:
                            group = label
                members = found[name].setdefault(group, [])
                if label not in members:
                    members.append(label)
    # 购买动机：卖点 + 未满足（含 NON_PRODUCT 包装/物流/客服），痛点不进动机
    motive_groups = found.setdefault("购买动机", {})
    for row in payload.get("aggregates") or []:
        if str(row.get("type") or "") not in _PROFILE_MOTIVE_TYPES:
            continue
        for fine in row.get("fine_labels") or []:
            if not isinstance(fine, dict):
                continue
            label = str(fine.get("fine_label_zh") or fine.get("fine_label_en") or "").strip()
            if not label:
                continue
            group = parent_by_label.get((str(row.get("type") or ""), label)) or label
            members = motive_groups.setdefault(group, [])
            if label not in members:
                members.append(label)
    if not any(found.values()):
        return None
    try:
        _merge_threshold = float(
            getattr(get_settings(), "review_intelligence_profile_merge_threshold", 0.75) or 0.75
        )
    except Exception:  # noqa: BLE001
        _merge_threshold = 0.75
    try:
        _location_threshold = float(
            getattr(get_settings(), "review_intelligence_location_merge_threshold", 0.75) or 0.75
        )
    except Exception:  # noqa: BLE001
        _location_threshold = 0.75
    try:
        _motive_threshold = float(
            getattr(get_settings(), "review_intelligence_motive_merge_threshold", 0.73) or 0.73
        )
    except Exception:  # noqa: BLE001
        _motive_threshold = 0.73
    try:
        _persona_threshold = float(
            getattr(get_settings(), "review_intelligence_persona_merge_threshold", 0.82) or 0.82
        )
    except Exception:  # noqa: BLE001
        _persona_threshold = 0.82
    for _name in _PROFILE_DIM_EMBEDDING_MERGE:
        if not found.get(_name):
            continue
        if _name == "购买动机":
            _thr = _motive_threshold
        elif _name == "使用地点":
            _thr = _location_threshold
        elif _name == "人物特征":
            _thr = _persona_threshold
        else:
            _thr = _merge_threshold
        found[_name] = _merge_groups_by_embedding(found[_name], _thr, weights=label_weight)
    # 地点里的宽泛组名（户外/地面/场所/区域…）：不能覆盖「花园/院子/露营地」这类具体场所，
    # 一律解散，让每个具体标签各自成组。
    _loc = found.get("使用地点") or {}
    # 只丢掉「纯宽泛词」标签（户外/地面这种）；带具体场所的复合标签保留。
    # 注意：不再把宽泛组名拆成一条条——那样会把已经并好的场所重新打散
    # （实测市场任务地点从 60 组被拆成 83 行）。
    for _group in [k for k in _loc if str(k) in _PROFILE_TOO_BROAD_NAMES]:
        _loc.pop(_group, None)
    return {
        name: [
            {
                "含义": group,
                "成员": members,
                "编码": {member: effective_by_label[member] for member in members if member in effective_by_label},
            }
            for group, members in groups.items()
        ]
        for name, groups in found.items()
    }


_PROFILE_BUSINESS_VERSION = "profile-business-v1"
_PROFILE_BUSINESS_SOURCE = "\u753b\u50cf\u7ef4\u5ea6_\u7ec6\u5206.json"


def _canonicalise_motive_phrases(names: dict[str, int]) -> dict[str, str]:
    """把表达同一个买家目标的短语归到一个代表短语上；不同需求不合并。"""
    if len(names) < 2:
        return {}
    lines = "\n".join(f"- {name}（{count}）" for name, count in sorted(names.items(), key=lambda kv: -kv[1]))
    prompt = (
        "严格只输出 JSON，不要解释、不要 Markdown。\n"
        "下面是「购买动机」短语和出现次数。请把表达同一个买家目标的短语归到一个代表短语上。\n"
        "规则：\n"
        "1. 只有含义相同、只是换了说法时才合并（例如「防止狗跑出围栏」和「防止哈士奇钻围栏」）。\n"
        "2. 不同目标一律不合并：更长、更粗、抗弯、耐锈、带锤子 是不同的需求。\n"
        "3. 代表短语必须原样来自清单，不能新造。\n"
        "格式：{\"原短语\": \"代表短语\"}\n"
        f"清单：\n{lines}\n只输出 JSON。"
    )
    try:
        body = _profile_business_invoke(prompt)
    except Exception:  # noqa: BLE001 归一失败就保持原样
        return {}
    if not body:
        return {}
    body = re.sub(r",(\s*[\]}])|,$", r"\1", body.strip())
    body = body.removeprefix("```json").removeprefix("```").removesuffix("```").strip()
    try:
        parsed = json.loads(body)
    except Exception:  # noqa: BLE001
        return {}
    if not isinstance(parsed, dict):
        return {}
    known = set(names)
    mapping = {
        str(key).strip(): str(value).strip()
        for key, value in parsed.items()
        if str(key).strip() in known and str(value).strip() in known
    }
    return {key: value for key, value in mapping.items() if key != value}

def _profile_business_invoke(prompt_text: str) -> str:
    import requests  # noqa: PLC0415

    settings = get_settings()
    response = requests.post(
        settings.review_intelligence_model_endpoint,
        json={
            "model": str(getattr(settings, "review_intelligence_model_id", "") or ""),
            "messages": [{"role": "user", "content": prompt_text}],
            "stream": False,
            "think": False,
            "format": "json",
            "options": {"temperature": 0, "num_predict": 8000, "num_ctx": 32768},
        },
        timeout=300,
    )
    envelope = response.json()
    message = envelope.get("message") if isinstance(envelope.get("message"), dict) else {}
    body = str(message.get("content") or envelope.get("response") or "")
    return body.strip().removeprefix("```json").removeprefix("```").removesuffix("```").strip()


def _profile_business_groups(groups: list[dict], label_weight: dict[str, int]) -> list[dict] | None:
    """把一块画像的细组归成 3~6 个业务用途级类别（模型判断，不写死）。"""
    names = [str(g.get("\u542b\u4e49") or "").strip() for g in groups]
    names = [name for name in names if name]
    if len(names) < 3:
        return None
    members_by_name = {
        str(g.get("\u542b\u4e49") or "").strip(): [str(x) for x in (g.get("\u6210\u5458") or [])]
        for g in groups
        if str(g.get("\u542b\u4e49") or "").strip()
    }
    listing = "\n".join(
        "%d|%s|%d" % (index, name, sum(int(label_weight.get(x, 0)) for x in members_by_name.get(name, [])))
        for index, name in enumerate(names)
    )
    prompt = (
        "你是电商评论分析的业务归类助手。下面是候选组（编号|组名|提及次数）。\n"
        "请把它们归成 3~6 个\u201c业务用途级\u201d类别：\n"
        "1. 类别名要能直接指导业务动作，人群写成\u201cXX人群\u201d，时刻写成\u201c在XX时\u201d或\u201cXX期间\u201d，"
        "地点写成\u201cXX场所\u201d，行为写成\u201c用于XX\u201d或\u201cXX作业\u201d；\n"
        "2. 每个候选组必须且只能归入一个类别，不许漏、不许重复；\n"
        "3. 类别之间不许同义重复，禁止用\u201c其他/综合/各类/通用\u201d这类名字；\n"
        "4. 提及次数少的组要并进意思最接近的类别，最终类别数控制在 3~6 个。\n"
        "只输出 JSON：{\"类别\":[{\"含义\":\"...\",\"成员\":[编号...]}]}\n\n候选组：\n" + listing
    )
    for _ in range(2):
        try:
            parsed = json.loads(_profile_business_invoke(prompt))
        except Exception:  # noqa: BLE001
            continue
        categories = parsed.get("\u7c7b\u522b") if isinstance(parsed, dict) else parsed
        if not isinstance(categories, list) or not 3 <= len(categories) <= 7:
            continue
        built: list[dict] = []
        seen: set[int] = set()
        ok = True
        for category in categories:
            if not isinstance(category, dict):
                ok = False
                break
            meaning = str(category.get("\u542b\u4e49") or "").strip()
            raw_members = category.get("\u6210\u5458") or []
            if not meaning or any(word in meaning for word in ("\u5176\u4ed6", "\u7efc\u5408", "\u5404\u7c7b", "\u901a\u7528")):
                ok = False
                break
            picked = []
            for item in raw_members:
                try:
                    index = int(item)
                except (TypeError, ValueError):
                    ok = False
                    break
                if index < 0 or index >= len(names) or index in seen:
                    ok = False
                    break
                seen.add(index)
                picked.append(names[index])
            if not picked:
                ok = False
                break
            labels: list[str] = []
            for name in picked:
                for label in members_by_name.get(name, []):
                    if label not in labels:
                        labels.append(label)
            built.append({"\u542b\u4e49": meaning, "\u6210\u5458": labels, "\u6765\u6e90\u7ec4": picked})
        if not ok or len(seen) != len(names):
            continue
        return built
    return None


def _business_group_profile_dimensions(directory: Path, payload: dict[str, Any]) -> Path | None:
    """在细组之上再做一层业务用途级归类；失败就保留细组，不影响主流程。"""
    if os.environ.get("REVIEW_INTELLIGENCE_PROFILE_BUSINESS", "0") != "1":
        return None
    enrichment = directory / "enrichment"
    fine_path = enrichment / "\u753b\u50cf\u7ef4\u5ea6_\u63d0\u70bc.json"
    source_path = enrichment / _PROFILE_BUSINESS_SOURCE
    if not fine_path.is_file():
        return None
    if not source_path.is_file():
        shutil.copy2(fine_path, source_path)
    try:
        source = json.loads(source_path.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return None
    dims = source.get("\u7ef4\u5ea6") if isinstance(source, dict) else None
    if not isinstance(dims, dict) or not dims:
        return None
    label_weight: dict[str, int] = {}
    for row in payload.get("aggregates") or []:
        for fine in row.get("fine_labels") or []:
            if isinstance(fine, dict):
                label = str(fine.get("fine_label_zh") or fine.get("fine_label_en") or "").strip()
                if label:
                    label_weight[label] = label_weight.get(label, 0) + int(fine.get("mention_count") or 0)
    out_dims: dict[str, list[dict]] = {}
    changed = False
    for dim in ("\u4eba\u7269\u7279\u5f81", "\u4f7f\u7528\u65f6\u523b", "\u4f7f\u7528\u5730\u70b9", "\u884c\u4e3a", "\u8d2d\u4e70\u52a8\u673a"):
        groups = dims.get(dim) or []
        if not isinstance(groups, list) or not groups:
            continue
        business = None
        if dim != "\u8d2d\u4e70\u52a8\u673a":
            business = _profile_business_groups(groups, label_weight)
        if business:
            out_dims[dim] = business
            changed = True
        else:
            out_dims[dim] = groups
    if not changed:
        return None
    cache_path = enrichment / "\u753b\u50cf\u7ef4\u5ea6_\u63d0\u70bc.json"
    cache_path.write_text(json.dumps({
        "\u8f93\u5165\u54c8\u5e0c": "",
        "\u7ef4\u5ea6": out_dims,
        "\u6a21\u578b": str(getattr(get_settings(), "review_intelligence_model_id", "") or ""),
        "prompt\u7248\u672c": _PROFILE_BUSINESS_VERSION,
        "\u7c92\u5ea6": "business",
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    return cache_path


def _split_oversized_profile_group(
    invoke, dimension: str, name: str, members: list[str],
) -> dict[str, list[str]] | None:
    """某个组把该维度一半以上的标签都吞了，就只重拆这一组，保留其余组不动。"""
    prompt = (
        "严格只输出 JSON（不要解释文字、不要 Markdown 标题或列表）。\n"
        f"下面这些标签现在被归在同一个「{dimension}」组里，组名是「{name}」。\n"
        "但它们指向的要点明显不同，需要重新拆分。\n"
        "要求：\n"
        "1. 只按买家真正在意的东西分组，同一个意思才合并，不许再出现大而全的组。\n"
        "2. 组名用买家视角的正向理由，不要用故障/差评现象本身当组名"
        "（不要写「地钉断裂」，要写「避免地钉断裂」这类诉求）。\n"
        "3. 每个标签只能出现在一个组里，标签原文必须原样照抄。\n"
        "格式：{\"标签原文\": \"组名\"}\n"
        "标签清单：\n" + "\n".join(f"- {member}" for member in members)
        + "\n\n只输出上面的 JSON。"
    )
    try:
        body = invoke(prompt)
    except Exception:  # noqa: BLE001 拆分失败就保持原样
        return None
    if not body:
        return None
    body = re.sub(r",(\s*[\]}])", r"\1", body)
    try:
        parsed = json.loads(body)
    except Exception:  # noqa: BLE001
        return None
    if not isinstance(parsed, dict):
        return None
    known = set(members)
    groups: dict[str, list[str]] = {}
    for label, group_name in parsed.items():
        label = str(label or "").strip()
        group_name = str(group_name or "").strip()[:20]
        if label in known and group_name:
            groups.setdefault(group_name, []).append(label)
    return groups or None


def _model_profile_dimension_mapping(job_id: str, directory: Path, payload: dict[str, Any]) -> Path | None:
    """按维度从"对应类型"的细标签里提炼条目（只归类，不改统计与归属）。

    - 人物特征          <- persona 类标签
    - 使用时刻/地点/行为 <- scenario 类标签
    - 购买动机          <- selling_point + pain_point + unmet_need 类标签
    每类标签单独一次调用（输入小、输出稳定）；要求同义/近义必须归并；不设条数上限。
    """
    if os.environ.get("REVIEW_INTELLIGENCE_PROFILE_DIMENSIONS", "1") == "0":
        return None
    # 优先走确定性路径：四块画像由打标签阶段的编码直接统计，不调用模型。
    coded_dimensions = _build_profile_dimensions_from_codes(directory, payload)
    labels_by_type: dict[str, dict[str, int]] = {}
    for row in payload.get("aggregates") or []:
        row_type = str(row.get("type") or "")
        if not row_type:
            continue
        bucket = labels_by_type.setdefault(row_type, {})
        for fine in row.get("fine_labels") or []:
            if not isinstance(fine, dict):
                continue
            name = str(fine.get("fine_label_zh") or fine.get("fine_label_en") or "").strip()
            if name:
                bucket[name] = bucket.get(name, 0) + int(fine.get("mention_count") or 0)
    if not labels_by_type:
        return None
    settings = get_settings()
    import requests  # 与本模块其它模型调用一致，函数内导入
    model_id = str(getattr(settings, "review_intelligence_model_id", "") or "")
    cache_path = directory / "enrichment" / "画像维度_提炼.json"

    def _invoke(prompt_text: str) -> str:
        """单次调用本地模型；format=json 让服务端做 JSON 约束解码，杜绝括号不配对/尾逗号这类非法输出。"""
        response = requests.post(
            settings.review_intelligence_model_endpoint,
            json={
                "model": model_id,
                "messages": [{"role": "user", "content": prompt_text}],
                "stream": False,
                "think": False,
                # 每类标签一次调用，组数多、成员列表长；给足输出预算避免被截断。
                # 服务端默认窗口只有 32768；「购买动机」一次要喂 1491 条标签（实测输入
                # 15123 tokens），场景类还实测过 41677 tokens 的输出，49152 会被截断，
                # 因此给 65536（配合「每维度≤15组」约束，实际输出只有万字符量级）。
                "format": "json",
                "options": {"temperature": 0, "num_predict": 60000, "num_ctx": 65536},
            },
            timeout=600,
        )
        envelope = response.json()
        body = ""
        if isinstance(envelope, dict):
            message = envelope.get("message") if isinstance(envelope.get("message"), dict) else {}
            body = str(message.get("content") or envelope.get("response") or "")
        return body.strip().removeprefix("```json").removeprefix("```").removesuffix("```").strip()
    calls = (
        (("人物特征",), ("persona",), "人群身份类标签"),
        # 场景标签只传一次：一次调用同时产出 时刻/地点/行为 三块（不再一个维度一次）
        (("使用时刻", "使用地点", "行为"), ("scenario",), "使用场景类标签"),
        (("购买动机",), ("selling_point", "unmet_need"), "卖点与未满足需求类标签"),
    )
    if coded_dimensions:
        # 四块画像 + 购买动机都已由编码统计得出，不再让模型重复判断。
        _covered = [("人物特征",), ("使用时刻", "使用地点", "行为")]
        if coded_dimensions.get("购买动机"):
            _covered.append(("购买动机",))
        calls = tuple(item for item in calls if item[0] not in tuple(_covered))
    digest_input = {
        ",".join(dimensions): sorted({label for row_type in types for label in (labels_by_type.get(row_type) or {})})
        for dimensions, types, _ in calls
    }
    digest = hashlib.sha256(
        (_PROFILE_DIMENSION_PROMPT_VERSION + json.dumps(digest_input, ensure_ascii=False, sort_keys=True)).encode("utf-8")
    ).hexdigest()
    if cache_path.is_file() and not coded_dimensions:
        try:
            cached = json.loads(cache_path.read_text(encoding="utf-8"))
            if cached.get("输入哈希") == digest and isinstance(cached.get("维度"), dict):
                return cache_path
        except Exception:  # noqa: BLE001 - 缓存坏了就重算
            pass
    cleaned_dimensions: dict[str, list[dict[str, Any]]] = {}
    failed_scopes: list[str] = []
    for dimensions, types, description in calls:
        label_counts: dict[str, int] = {}
        for row_type in types:
            for label, count in (labels_by_type.get(row_type) or {}).items():
                label_counts[label] = label_counts.get(label, 0) + int(count)
        if not label_counts:
            continue
        label_list = sorted(label_counts)
        label_set = set(label_list)
        chunks = [label_list[i:i + _PROFILE_DIMENSION_CHUNK] for i in range(0, len(label_list), _PROFILE_DIMENSION_CHUNK)]
        merged_labels: dict[str, dict[str, list[str]]] = {}

        def _prior_names() -> str:
            """把前面批次已经产出的组名交给模型，能从源头减少跨批近义。"""
            block = ""
            for dim in dimensions:
                prior = [
                    name
                    for name in sorted(merged_labels.get(dim, {}))
                    if name not in _PROFILE_MERGE_SINK_EXACT
                ]
                if not prior:
                    continue
                block += (
                    f"\n「{dim}」前面批次已经产出的组名：\n"
                    + "、".join(prior)
                    + "\n凡能归入上面某个已有组名的条目，**必须原样复用该组名**（一个字都不要改），"
                    "只有确实是新的意思才另起组名。\n"
                )
            return block

        chunk_failed = False
        cleaned = ""
        for chunk in chunks:
            prompt = (
                "严格只输出 JSON（不要解释文字、不要 Markdown 标题或列表）。\n"
                f"下面是评论分析产出的【{description}】（格式：编号|标签原文）。\n"
                "请提炼出互不相同的条目，并给出每条包含的编号：\n"
                + "".join("- " + dim + "：" + _PROFILE_DIMENSION_HINTS.get(dim, "") + "\n" for dim in dimensions)
                + "规则：\n"
                "1. 同一个意思或相近意思的标签必须归并成同一条（同义/近义不许拆开、不许重复出现）。\n"
                "2. 「含义」用不超过 12 个字概括，不要照抄某一条标签原文；"
                "但若能归入上面列出的已有组名，就直接用那个已有组名，不要改写成近义说法。\n"
                "3. 「成员」只能写清单里真实存在的编号，同一个维度内同一个编号只能出现在一条里；不确定就不要写，宁可少写不凑数。\n"
                "4. 禁止用「通用」「其他」「各类」「综合」这类笼统组名；"
                "任何能被更具体说法替代的概括词都不许当组名"
                "（例如「节日」要写成具体是哪个节日，「各类活动」要写成具体活动，"
                "「多个场景」要写成具体场景）；"
                "成员指向明显不同要点的必须分到不同组（同义/近义仍要合并，两者不冲突）。\n"
                "5. 同一维度内组名不许意思重复：两个组名若表达同一个意思（例如「价格实惠」和「性价比高」），"
                "必须合并成同一个组名。\n"
                "6. 组数不限：只要指向不同的对象、场景或目的，就必须拆成不同的组；"
                "同一种动作作用在明显不同的对象上，也必须拆开，"
                "不许用一个「大类动作 + 大类对象」的组名把几十个不同对象一网打尽"
                "（判断标准：一个组名如果占该维度成员的一半以上，基本就是拆得不够）。"
                "每个组名都必须具体、能直接指导业务动作。\n"
                "7. 同一个维度内不要重复写同一个编号；本维度只看自己的视角，"
                "不要因为某条标签「看起来更像别的视角」就跳过它——只要本视角能从它读出对应线索，就要收进来。\n"
                "格式：\n"
                + json.dumps({dim: [{"含义": "简短概括", "成员": ["编号"]}] for dim in dimensions}, ensure_ascii=False) + "\n\n"
                + _prior_names()
                + "标签清单：\n" + "\n".join(f"{index}|{label}" for index, label in enumerate(chunk))
                + "\n\n再次强调：只输出上面的 JSON，不要任何解释文字。"
            )
            parsed_chunk: Any = None
            for attempt in range(len(_PROFILE_RETRY_BACKOFF) + 1):
                try:
                    cleaned = _invoke(prompt)
                except Exception as exc:  # noqa: BLE001 - 该类提炼失败不影响其它维度
                    cleaned = ""
                    _append_audit_event(job_id, "profile_dimension_model_failed", {"scope": description, "attempt": attempt + 1, "error": f"{type(exc).__name__}: {exc}"[:200]})
                if cleaned:
                    cleaned = re.sub(r",(\s*[\]}])", r"\1", cleaned)
                    try:
                        parsed_chunk = json.loads(cleaned)
                        break
                    except Exception:  # noqa: BLE001
                        parsed_chunk = None
                if attempt < len(_PROFILE_RETRY_BACKOFF):
                    _append_audit_event(job_id, "profile_dimension_model_retry", {"scope": description, "attempt": attempt + 1, "chars": len(cleaned)})
                    time.sleep(_PROFILE_RETRY_BACKOFF[attempt])
            if parsed_chunk is None:
                _append_audit_event(job_id, "profile_dimension_model_unparsed", {"scope": description, "preview": cleaned[:160]})
                chunk_failed = True
                continue
            if isinstance(parsed_chunk, dict) and isinstance(parsed_chunk.get("维度"), dict):
                parsed_chunk = parsed_chunk["维度"]
            if not isinstance(parsed_chunk, dict):
                chunk_failed = True
                continue
            for dimension in dimensions:
                groups_norm = _normalise_profile_groups(parsed_chunk.get(dimension), chunk)
                bucket = merged_labels.setdefault(dimension, {})
                for name, labels in groups_norm.items():
                    target = bucket.setdefault(name, [])
                    for label in labels:
                        if label not in target:
                            target.append(label)
        if chunk_failed:
            # 任一批失败就不写这一类的残次结果（宁缺毋滥），由上层显示"暂无可用数据"。
            _append_audit_event(job_id, "profile_dimension_batch_incomplete", {"scope": description, "chunks": len(chunks)})
            failed_scopes.append(description)
            continue
        for _dimension, _groups in list(merged_labels.items()):
            merged_labels[_dimension] = _canonicalise_profile_groups(_invoke, _dimension, _groups)
        # 兜底归并只合近义，某些批次会拆出大量 1~2 条的碎组；这里把碎组归入最近的大组。
        for _dimension, _groups in list(merged_labels.items()):
            merged_labels[_dimension] = _fold_tail_groups(_invoke, _dimension, _groups)
        # 过并兜底：某一组吞掉该维度一半以上的标签（实测「地钉断裂」收了 44 条卖点+痛点），
        # 只重拆这一组，其余组保持不动，避免动机被一个大杂烩组带偏。
        for _dimension, _groups in list(merged_labels.items()):
            _total = sum(len(_members) for _members in _groups.values()) or 1
            _big_name, _big_members = max(_groups.items(), key=lambda kv: len(kv[1]))
            if _total >= 20 and len(_big_members) / _total >= 0.5:
                _split = _split_oversized_profile_group(_invoke, _dimension, _big_name, _big_members)
                if _split and len(_split) > 1:
                    _rest = {_k: _v for _k, _v in _groups.items() if _k != _big_name}
                    for _new_name, _new_members in _split.items():
                        _rest.setdefault(_new_name, []).extend(_new_members)
                    merged_labels[_dimension] = _rest
                    _append_audit_event(job_id, "profile_group_oversize_split", {
                        "dimension": _dimension, "group": _big_name,
                        "members": len(_big_members), "after_groups": len(_rest),
                    })
        parsed = {
            dimension: [
                {"含义": name, "成员": [label_list.index(label) for label in labels if label in label_set]}
                for name, labels in groups.items()
            ]
            for dimension, groups in merged_labels.items()
        }
        if not parsed or not any(parsed.values()):
            failed_scopes.append(description)
            continue
        dropped: list[str] = []
        # 时刻/地点/行为是三个不同视角，允许同一条评论的编号同时出现在不同维度；
        # 去重只在一个维度内部做（同一个维度里同一个编号只算一次）。
        for dimension in dimensions:
            groups: list[dict[str, Any]] = []
            used: set[str] = set()
            raw_mapping = parsed.get(dimension)
            if isinstance(raw_mapping, dict):
                # 新格式：编号 -> 组名（输出更紧凑，避免超长被截断）
                buckets: dict[str, list[str]] = {}
                for raw_index, raw_name in raw_mapping.items():
                    try:
                        index = int(raw_index)
                    except (TypeError, ValueError):
                        dropped.append(str(raw_index)[:24])
                        continue
                    if index < 0 or index >= len(label_list):
                        dropped.append(str(index))
                        continue
                    name = str(raw_name or "").strip()[:20]
                    if not name:
                        continue
                    label = label_list[index]
                    if label in used:
                        continue
                    used.add(label)
                    buckets.setdefault(name, []).append(label)
                groups.extend({"含义": name, "成员": members} for name, members in buckets.items())
            else:
                # 兼容旧格式（每组含成员编号数组）
                for raw_group in raw_mapping or []:
                    raw_entry = raw_group if isinstance(raw_group, dict) else {"成员": raw_group}
                    meaning = str(raw_entry.get("含义") or raw_entry.get("meaning") or "").strip()[:20]
                    members = raw_entry.get("成员") if isinstance(raw_entry.get("成员"), list) else [raw_entry.get("成员")]
                    group: list[str] = []
                    for item in members:
                        try:
                            index = int(item)
                        except (TypeError, ValueError):
                            dropped.append(str(item)[:24])
                            continue
                        if index < 0 or index >= len(label_list):
                            dropped.append(str(index))
                            continue
                        label = label_list[index]
                        if label in used or label in group:
                            continue
                        group.append(label)
                    if group:
                        used.update(group)
                        groups.append({"含义": meaning or group[0], "成员": group})
            if groups:
                # 笼统组名（带「通用/其他/各类」这类词的）本质是"模型没地方放"的垃圾桶：
                # 直接进报告会污染统计，整组丢掉又白丢数据。
                # 做法：把它的成员**重新分配**到已有具体组，确实没有合适的才新建具体组；
                # 分配不掉的才按原逻辑丢弃并留痕——绝不硬塞进某个组。
                kept_groups: list[dict[str, Any]] = []
                generic_groups: list[dict[str, Any]] = []
                redistributed: list[dict[str, Any]] = []
                for group in groups:
                    meaning = str(group.get("含义") or "")
                    if not any(word in meaning for word in _PROFILE_GENERIC_GROUP_WORDS):
                        kept_groups.append(group)
                        continue
                    members = [str(item) for item in (group.get("成员") or [])]
                    buckets, unmapped = _redistribute_generic_group(
                        _invoke, dimension, members, kept_groups,
                    )
                    if buckets:
                        for target, labels in buckets.items():
                            existing = next(
                                (item for item in kept_groups if str(item.get("含义") or "") == target),
                                None,
                            )
                            if existing is None:
                                kept_groups.append({"含义": target, "成员": list(labels)})
                            else:
                                bucket = existing.setdefault("成员", [])
                                for label in labels:
                                    if label not in bucket:
                                        bucket.append(label)
                        redistributed.append({
                            "原组名": meaning, "成员数": len(members),
                            "归入": {key: len(value) for key, value in buckets.items()},
                            "未分配": len(unmapped),
                        })
                    if unmapped:
                        generic_groups.append({"含义": meaning, "成员数": len(unmapped)})
                if redistributed:
                    _append_audit_event(job_id, "profile_dimension_generic_groups_redistributed", {
                        "scope": description, "dimension": dimension, "redistributed": redistributed,
                    })
                if generic_groups:
                    _append_audit_event(job_id, "profile_dimension_generic_groups_dropped", {
                        "scope": description, "dimension": dimension, "dropped": generic_groups,
                    })
                groups = kept_groups
            if groups:
                cleaned_dimensions[dimension] = groups
        if dropped:
            _append_audit_event(job_id, "profile_dimension_invalid_indexes_dropped", {"scope": description, "dropped": dropped[:8]})
    if coded_dimensions:
        cleaned_dimensions.update(coded_dimensions)
    if not any(cleaned_dimensions.values()):
        return None
    if failed_scopes:
        # 有失败时先落盘但不写缓存键，下次重算会重新尝试失败的类别
        _append_audit_event(job_id, "profile_dimension_partial", {"failed": failed_scopes})
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        cache_path.write_text(json.dumps({
            "输入哈希": "", "维度": cleaned_dimensions, "模型": model_id,
            "prompt版本": _PROFILE_DIMENSION_PROMPT_VERSION, "未完成": failed_scopes,
        }, ensure_ascii=False, indent=2), encoding="utf-8")
        return cache_path
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    cache_path.write_text(json.dumps({
        "输入哈希": digest, "维度": cleaned_dimensions, "模型": model_id,
        "prompt版本": _PROFILE_DIMENSION_PROMPT_VERSION,
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    try:
        _business_group_profile_dimensions(directory, payload)
    except Exception as exc:  # noqa: BLE001 - 业务归类失败不影响主流程
        _append_audit_event(job_id, "profile_business_grouping_failed", {"error": f"{type(exc).__name__}: {exc}"[:200]})
    return cache_path

def _dedupe_family_review_inputs(
    saved_files: list[str], asin_groups: dict[str, list[str]],
) -> dict[str, Any]:
    """同一父体家族内按（正文, 日期, 星级, 标题）去重，子体优先保留。"""
    parent_of: dict[str, str] = {}
    for parent, members in (asin_groups or {}).items():
        parent_of[str(parent).upper()] = str(parent).upper()
        for member in members or []:
            parent_of[str(member).upper()] = str(parent).upper()

    by_asin: dict[str, list[Path]] = {}
    for raw in saved_files:
        path = Path(raw)
        name = path.name
        if path.suffix.lower() != ".csv" or not (name.startswith("mcp-") or name.startswith("rag-")):
            continue
        asin = name.split("-", 1)[1].rsplit(".", 1)[0].upper()
        by_asin.setdefault(asin, []).append(path)
    if not by_asin:
        return {"dropped": 0, "removed_files": 0}

    # 子体先处理：同一条评论优先留在具体子体上，父体只保留没被子体收走的那些
    ordered: list[str] = []
    for family in {parent_of.get(asin, asin) for asin in by_asin}:
        ordered.extend(sorted(a for a in by_asin if parent_of.get(a, a) == family and a != family))
        if family in by_asin:
            ordered.append(family)

    seen: dict[str, set[tuple[str, str, str, str]]] = {}
    dropped = 0
    removed: set[str] = set()
    for asin in ordered:
        family_seen = seen.setdefault(parent_of.get(asin, asin), set())
        for path in by_asin[asin]:
            with path.open(encoding="utf-8-sig", newline="") as handle:
                reader = csv.DictReader(handle)
                header = list(reader.fieldnames or [])
                rows = list(reader)
            kept: list[dict[str, str]] = []
            for row in rows:
                body = str(row.get("内容") or "").strip()
                if not body:
                    continue
                key = (body,)
                if key in family_seen:
                    dropped += 1
                    continue
                family_seen.add(key)
                kept.append(row)
            if not kept:
                path.unlink(missing_ok=True)
                removed.add(str(path))
                continue
            with path.open("w", encoding="utf-8-sig", newline="") as handle:
                writer = csv.DictWriter(handle, fieldnames=header)
                writer.writeheader()
                writer.writerows(kept)

    if removed:
        saved_files[:] = [item for item in saved_files if item not in removed]
    return {"dropped": dropped, "removed_files": len(removed)}


def _route_variant_review_inputs(
    job_id: str,
    skill: Path,
    python: str,
    parent_asins: list[str],
    saved_files: list[str],
    *,
    include_parent_shared: bool = False,
    build_display_fields: bool = True,
) -> list[str]:
    """Turn parent review files into mutually exclusive child-ASIN inputs."""
    directory = _job_dir(job_id)
    relation_path = directory / "enrichment" / "ASIN关系-分析归属.json"
    if not relation_path.is_file():
        relation_path = directory / "enrichment" / "ASIN关系-分析归属.json"
        if not relation_path.is_file():
            relation_path = directory / "enrichment" / "ASIN关系.json"
    product_path = directory / "enrichment" / "商品数据.json"
    if not relation_path.is_file() or not product_path.is_file():
        raise RuntimeError("子体分别分析缺少ASIN关系或商品详情，无法可靠分配评论")
    parent_inputs = {
        asin.upper(): directory / "inputs" / f"mcp-{asin.upper()}.csv"
        for asin in parent_asins
    }
    missing = [asin for asin, filename in parent_inputs.items() if not filename.is_file()]
    if missing:
        raise RuntimeError("子体分别分析缺少父体评论缓存：" + "、".join(missing))
    output = directory / "enrichment" / "子体归属数据.json"
    command = [
        python, str(skill / "scripts" / "route_variant_reviews.py"),
        "--relations", str(relation_path), "--products", str(product_path),
        "--output-dir", str(directory / "inputs"), "--output", str(output),
    ]
    for asin, filename in parent_inputs.items():
        command += ["--parent-input", f"{asin}={filename}"]
    # 人工确认层（若运营补充过变体）：只在读取时并入匹配能力与分组，不改 MCP 原始文件。
    manual_override = directory / "enrichment" / _VARIANT_OVERRIDE_FILE
    if manual_override.is_file():
        command += ["--manual-override", str(manual_override)]
    # 模型判定层：把供应商变体关系原文交给大模型判断可筛选字段（1 个父体 1 次调用，按输入哈希缓存）。
    model_fields_path = _model_variant_field_judgement(job_id, directory, list(parent_inputs))
    if model_fields_path is not None:
        command += ["--model-fields", str(model_fields_path)]
    _run(command)
    if build_display_fields:
        # 父体共享只影响评论归属口径，不应关闭展示属性规范化。
        # 细分市场的属性以市场调研 JSON 为准，才跳过这一步。
        try:
            _model_variant_display_fields(job_id, directory, list(parent_inputs))
        except Exception as exc:  # noqa: BLE001 - 展示层失败不影响归属与后续分析
            _append_audit_event(job_id, "variant_display_step_failed", {"error": f"{type(exc).__name__}: {exc}"[:200]})
    routed = json.loads(output.read_text(encoding="utf-8"))
    output_files = [str(Path(value)) for value in routed.get("输出文件", []) if Path(value).is_file()]
    # The router also writes a parent-only CSV for rows that cannot be
    # uniquely assigned to a child. In market-segment mode those rows are a
    # shared/ambiguous pool and must not be fed back through the parent target
    # condition, otherwise every unresolved row is counted as the parent ASIN
    # (and the child ASIN analysis collapses into one ASIN). Keep only routed
    # child files for the analysis input; the parent-only rows remain in the
    # audit/original-review artifacts for traceability.
    parent_input_names = {path.name.lower() for path in parent_inputs.values()}
    if not include_parent_shared:
        output_files = [value for value in output_files if Path(value).name.lower() not in parent_input_names]
    if not output_files:
        raise RuntimeError("父体评论中没有可唯一归属到子ASIN的评论；已保存归属审计数据")
    # 归属结果按子 ASIN 再记一份索引（父体那份保留、不改表结构）：下次按子 ASIN 查库即可命中，
    # 不会再为已入库的评论重复抓取。指纹/去重完全复用 ingest_reviews，重复的只计数不重写。
    try:
        from app.db.rag_session import SessionLocal as _rag_session_local
        from app.services.review_rag.bridge import ingest_attributed_child_rows as _rag_child_ingest
        attributed_rows: list[dict[str, Any]] = []
        for value in output_files:
            path = Path(value)
            if not path.is_file():
                continue
            with path.open("r", newline="", encoding="utf-8-sig") as stream:
                attributed_rows.extend(list(csv.DictReader(stream)))
        if attributed_rows:
            _rag_db = _rag_session_local()
            try:
                child_stats = _rag_child_ingest(
                    _rag_db, attributed_rows,
                    parent_asin=",".join(sorted(parent_inputs)),
                )
            finally:
                _rag_db.close()
            _append_audit_event(job_id, "child_asin_index_ingested", {
                "inserted": child_stats.get("inserted_count"),
                "duplicate": child_stats.get("duplicate_count"),
                "children": len(child_stats.get("children") or {}),
            })
    except Exception as exc:  # noqa: BLE001 - 索引写入失败不影响归属与后续分析
        _append_audit_event(job_id, "child_asin_index_failed", {"error": f"{type(exc).__name__}: {exc}"[:200]})
    parent_names = {filename.name.lower() for filename in parent_inputs.values()}
    preserved = [value for value in saved_files if Path(value).name.lower() not in parent_names]
    counts = {
        str(row.get("归属状态") or "unknown"): 0
        for row in routed.get("评论子体归属", [])
    }
    for row in routed.get("评论子体归属", []):
        status = str(row.get("归属状态") or "unknown")
        counts[status] = counts.get(status, 0) + 1
    metrics = dict((get_job(job_id) or {}).get("metrics", {}))
    # 子体拆分状态：拆不出来时在报表/状态里明确标注，避免看着像"已按子体分析"。
    sibling_rows = [
        row for row in routed.get("子体分类概览", [])
        if str(row.get("子ASIN") or "") not in {"", "未归属"}
        and str(row.get("子ASIN")) != str(row.get("父体ASIN"))
        and int(row.get("归属评论数") or 0) > 0
    ]
    ambiguous_count = int(counts.get("ambiguous") or 0)
    if sibling_rows:
        variant_split: dict[str, Any] = {"拆分状态": "已拆分", "可归属子体数": len(sibling_rows)}
    elif ambiguous_count:
        variant_split = {
            "拆分状态": "未拆分",
            "原因": "子体识别规格不可区分（评论型号只包含多个子体共有属性），已按父体整池分析",
            "未归属条数": ambiguous_count,
        }
    else:
        variant_split = {"拆分状态": "单变体或无子体"}
    _update(
        job_id,
        metrics={
            **metrics,
            "variant_routing": counts,
            "variant_child_inputs": len(output_files),
            "variant_split": variant_split,
            "variant_fields_source": "模型判定（大模型读供应商变体关系）" if model_fields_path is not None else "规则解析",
            **({"variant_field_warning": routed.get("变体字段告警")} if routed.get("变体字段告警") else {}),
        },
        message=(
            f"子体评论归属完成：生成 {len(output_files)} 个独立子ASIN评论集"
            if variant_split["拆分状态"] == "已拆分"
            else f"子体评论归属完成：{variant_split['拆分状态']}（{'未归属 ' + str(ambiguous_count) + ' 条，按父体整池分析' if ambiguous_count else '无需拆分'}）"
        ),
    )
    return list(dict.fromkeys([*preserved, *output_files]))


def _append_direct_variant_audit(job_id: str, direct_groups: dict[str, list[str]]) -> None:
    """Record directly fetched child reviews in the same auditable routing artifact."""
    if not direct_groups:
        return
    directory = _job_dir(job_id)
    output = directory / "enrichment" / "子体归属数据.json"
    payload = json.loads(output.read_text(encoding="utf-8")) if output.is_file() else {
        "子体分类概览": [], "评论子体归属": [], "输出文件": [],
    }
    overview = payload.setdefault("子体分类概览", [])
    assignments = payload.setdefault("评论子体归属", [])
    output_files = payload.setdefault("输出文件", [])
    for parent, children in direct_groups.items():
        for child in children:
            filename = directory / "inputs" / f"mcp-{child.upper()}.csv"
            if not filename.is_file():
                continue
            rows: list[dict[str, Any]] = []
            with filename.open("r", newline="", encoding="utf-8-sig") as stream:
                rows = list(csv.DictReader(stream))
            overview.append({
                "父体ASIN": parent.upper(), "子ASIN": child.upper(),
                "商品标题": "", "识别规格": {}, "归属评论数": len(rows),
                "获取策略": "子ASIN接口独立评论池",
                # P1-4: 属性来源标注
                "属性来源": "西柚变体字段",
                "属性置信度": "高",
            })
            for source_row, row in enumerate(rows, start=2):
                # 卖家精灵的评论记录本身没有 id 字段（实测 reviewId/review_id/id 全缺），
                # 直连池的评论ID 恒为空；这里按父体路由同一口径补正文哈希，保证审计行可溯源。
                content = str(row.get("内容") or row.get("评论内容") or "").strip()
                assignments.append({
                    "父体ASIN": parent.upper(), "原始行号": source_row,
                    "评论ID": row.get("评论ID", ""),
                    "内容哈希": hashlib.sha256(content.encode("utf-8")).hexdigest() if content else "",
                    "原始型号": row.get("型号", ""),
                    "归属子ASIN": child.upper(), "归属状态": "direct",
                    "归属原因": "探测确认该子ASIN接口返回独立评论池",
                })
            output_files.append(str(filename))
    payload["输出文件"] = list(dict.fromkeys(output_files))
    _write_json(output, payload)


def _normalize_variant_catalog_artifact(
    job_id: str, skill: Path, python: str, *, endpoint: str = "", model_id: str = "",
    transport: str = "ollama", api_key_env: str = "", env_overrides: dict[str, str] | None = None,
    timeout_seconds: float = 90,
) -> None:
    directory = _job_dir(job_id)
    routing = directory / "enrichment" / "子体归属数据.json"
    products = directory / "enrichment" / "商品数据.json"
    if not routing.is_file() or not products.is_file():
        return
    command = [
        python, str(skill / "scripts" / "normalize_variant_catalog.py"),
        "--routing", str(routing), "--products", str(products),
        # 直连子体没有变体关系可路由，属性只能靠商品标题；把 inputs 一并给它，
        # 让 skill 用评论自带的型号字段补成可筛选属性（与首跑同一套抽取函数）。
        "--inputs-dir", str(directory / "inputs"),
    ]
    options = _job_options(directory)
    segment = str(getattr(options, "market_segment", "") or "").strip()
    market_job = str(getattr(options, "market_job_id", "") or "").strip()
    category_key = f"market:{market_job}:{segment}" if market_job and segment else ""
    if not category_key:
        # Manual ASIN jobs must never be merged into an unknown category by guesswork.
        category_key = f"asin:{str(getattr(options, 'product_asin', '') or '').strip().upper()}"
    catalog_path = Path(get_settings().review_intelligence_workspace).resolve() / "knowledge" / "category-attribute-catalog.json"
    command += ["--category-key", category_key, "--attribute-catalog", str(catalog_path)]
    conditions_path = directory / "enrichment" / "细分目标条件.json"
    if conditions_path.is_file():
        command += ["--conditions", str(conditions_path)]
    if market_job and segment:
        # 市场调研字段是目标属性的唯一来源；评论分析侧不得再用评论型号、标题或模型补充。
        command += ["--market-mode"]
    if endpoint and model_id:
        command += [
            "--endpoint", endpoint, "--model", model_id, "--transport", transport,
            "--timeout-seconds", str(min(120, max(30, timeout_seconds))),
        ]
        if api_key_env:
            command += ["--api-key-env", api_key_env]
    _run(command, env_overrides=env_overrides)


def _write_segment_variant_conditions(job_id: str, options: ReviewJobOptions) -> tuple[Path | None, str]:
    """把「细分市场里每个 ASIN 自身的形状/尺寸」写成目标条件文件，交给 skill 做评论级分流。

    只有市场调研导入（market/mixed）才写；人工输入 ASIN 的任务不写条件文件，评论分析
    流程与统计口径保持原样。写入失败不阻断任务，只记录一条告警。
    """
    if options.market_analysis_mode not in {"market", "mixed"}:
        return None, ""
    if not options.market_job_id or not options.market_segment:
        return None, ""
    try:
        rows = get_segment_asins(options.market_job_id, options.market_segment, owner_id=(get_job(job_id) or {}).get("owner_id"))
    except Exception as exc:  # noqa: BLE001  读不到细分条件时按原流程继续
        return None, f"读取细分市场条件失败：{exc}"
    targets: dict[str, Any] = {}
    relation_groups: dict[str, list[str]] = {}
    relation_path = _job_dir(job_id) / "enrichment" / "ASIN关系.json"
    if relation_path.is_file():
        try:
            relation_groups = json.loads(relation_path.read_text(encoding="utf-8")).get("groups") or {}
        except (OSError, ValueError):
            relation_groups = {}
    for item in rows:
        asin = str(item.get("asin") or "").upper().strip()
        attributes = item.get("attributes") if isinstance(item.get("attributes"), dict) else {}
        # Keep every ASIN selected by the market segment even when its
        # attribute object is temporarily empty.  Dropping these rows here
        # made a 20-ASIN segment look like only the 6 ASINs with populated
        # attributes were selected.  Empty attributes mean "no condition for
        # this ASIN", not "remove the ASIN"; the report still records it and
        # later enrichment may fill the values.
        if len(asin) != 10:
            continue
        family = next((members for members in relation_groups.values() if asin in [str(value).upper() for value in members]), None)
        targets[asin] = {
            "asin": asin, "attributes": attributes,
            "single_asin": bool(
                item.get("single_asin") is True
                or attributes.get("single_asin") is True
                or (family is not None and len(set(family)) <= 1)
            ),
        }
    if not targets:
        return None, "细分市场未提供可用的形状/尺寸字段，本次未启用细分条件过滤"
    path = _job_dir(job_id) / "enrichment" / "细分目标条件.json"
    _write_json(path, {
        "segment": options.market_segment,
        "market_job_id": options.market_job_id,
        "source": "market-research:asin_segments",
        "targets": targets,
    })
    return path, ""


def _fetch_xydc(job_id: str, options: ReviewJobOptions) -> dict[str, list[str]]:
    settings = get_settings()
    parents = list(dict.fromkeys([
        options.product_asin,
        *options.competitor_asins,
        *(options.manual_asins or []),
    ]))
    members = {asin: [asin] for asin in parents}
    market_mode = options.market_analysis_mode in {"market", "mixed"}
    if not (market_mode or options.fetch_product_detail or options.fetch_keyword_overview or options.fetch_keyword_detail or options.fetch_sales_trend or options.variant_mode == "separate_children"):
        return members
    _update(job_id, status="running", stage="fetching_xydc", progress=5, message="正在从西柚 MCP 获取父子关系和补充商品数据")
    client = XydcMCP(
        settings.xydc_mcp_url, options.timeout_seconds, options.max_attempts,
        options.mcp_requests_per_minute,
    )
    tools = client.list_tools()
    directory = _job_dir(job_id)
    raw_dir = directory / "xydc-raw"
    enrichment_dir = directory / "enrichment"
    product_rows: dict[str, Any] = {}
    keyword_rows: dict[str, Any] = {}
    keyword_details: dict[tuple[str, str], Any] = {}
    keyword_aba_trends: dict[tuple[str, str], Any] = {}
    enrichment_errors: list[dict[str, str]] = []
    cache_hits = 0
    for asin in parents:
        _raise_if_pause_requested(job_id)
        # 子体关系是 ASIN 归属的基础，不应只对主产品查询。
        # 人工输入/竞品 ASIN 也可能是父体（例如 B07F2YJRN2），
        # 因此 separate_children 模式下所有输入 ASIN 都必须先走西柚变体关系；
        if options.variant_mode == "separate_children":
            payload, hit = _xydc_cached_call(
                options, "get_asin_variations", {"asin": asin.upper()},
                lambda asin=asin: client.call_asin_tool(tools, "get_asin_variations", asin, options.marketplace),
            )
            cache_hits += int(hit)
            children = extract_child_asins(payload, asin)
            if not children:
                members[asin] = [asin]
                enrichment_errors.append({
                    "工具": "get_asin_variations", "ASIN": asin, "关键词": "",
                    "原因": "未返回可识别子体关系，已按输入ASIN作为独立产品继续",
                })
            else:
                members[asin] = children
            _write_json(raw_dir / f"{asin}-变体关系.json", {"tool": "get_asin_variations", "asin": asin, "children": children, "payload": payload})
    data_asins = list(dict.fromkeys(member for parent in parents for member in members[parent]))
    # 关键词详情预算：产品父体拿一半，剩余按成员静态分配各补 1 个（并发安全，不依赖执行顺序）；
    # overview（get_asin_keywords）对所有成员独立抓取，子体关键词是独立数据不能合并
    keyword_budget = options.keyword_enrichment_limit
    product_upper = options.product_asin.upper()
    member_budget_map: dict[str, int] = {}
    product_budget = max(1, keyword_budget // 2)
    remaining_member_budget = keyword_budget - product_budget
    for member in data_asins:
        if member.upper() == product_upper:
            member_budget_map[member.upper()] = product_budget
        elif remaining_member_budget > 0:
            member_budget_map[member.upper()] = 1
            remaining_member_budget -= 1
        else:
            member_budget_map[member.upper()] = 0

    def _fetch_one_xydc(asin: str) -> dict[str, Any]:
        _raise_if_pause_requested(job_id)
        result: dict[str, Any] = {"asin": asin, "product": None, "keywords": None, "details": [], "errors": [], "hit": 0}
        if market_mode or options.fetch_product_detail or options.variant_mode == "separate_children" or (options.fetch_sales_trend and asin == options.product_asin):
            payload, hit = _xydc_cached_call(
                options, "get_asin_info", {"asin": asin.upper()},
                lambda asin=asin: client.call_asin_tool(tools, "get_asin_info", asin, options.marketplace),
            )
            result["hit"] += int(hit)
            result["product"] = payload
        if options.fetch_keyword_overview or options.fetch_keyword_detail:
            payload, hit = _xydc_cached_call(
                options, "get_asin_keywords", {"asin": asin.upper()},
                lambda asin=asin: client.call_asin_tool(tools, "get_asin_keywords", asin, options.marketplace),
            )
            result["hit"] += int(hit)
            result["keywords"] = payload
            asin_budget = member_budget_map.get(asin.upper(), 0)
            if options.fetch_keyword_detail and asin_budget > 0 and payload:
                selected_terms = extract_keyword_terms(payload, asin_budget)
                for keyword in selected_terms:
                    detail, detail_hit = _xydc_cached_call(
                        options, "get_keyword_info",
                        {"keyword": keyword, "period_end": datetime.now(timezone.utc).strftime("%Y-%m")},
                        lambda keyword=keyword: client.call_keyword_tool(tools, "get_keyword_info", keyword, options.marketplace),
                    )
                    trend, trend_hit = _xydc_cached_call(
                        options, "get_keyword_aba_trends",
                        {"keyword": keyword, "period_week": datetime.now(timezone.utc).date().isocalendar()[:2]},
                        lambda keyword=keyword: client.call_keyword_tool(tools, "get_keyword_aba_trends", keyword, options.marketplace),
                    )
                    result["hit"] += int(detail_hit) + int(trend_hit)
                    detail_error = provider_error_message(detail)
                    trend_error = provider_error_message(trend)
                    if detail_error:
                        result["errors"].append({"工具": "get_keyword_info", "ASIN": asin, "关键词": keyword, "原因": detail_error})
                    if trend_error:
                        result["errors"].append({"工具": "get_keyword_aba_trends", "ASIN": asin, "关键词": keyword, "原因": trend_error})
                    result["details"].append({
                        "asin": asin, "keyword": keyword, "detail": detail, "trend": trend,
                        "digest": hashlib.sha256(keyword.encode("utf-8")).hexdigest()[:12],
                        "detail_error": detail_error, "trend_error": trend_error,
                    })
        return result

    # 并发抓取：西柚同样受客户端全局限速约束；map 保序
    with ThreadPoolExecutor(max_workers=max(1, min(options.concurrency, 4))) as executor:
        for result in executor.map(_fetch_one_xydc, data_asins):
            asin = result["asin"]
            if result["product"] is not None:
                product_rows[asin] = result["product"]
                _write_json(raw_dir / f"{asin}-商品详情.json", {"tool": "get_asin_info", "asin": asin, "payload": result["product"]})
            if result["keywords"] is not None:
                keyword_rows[asin] = result["keywords"]
                _write_json(raw_dir / f"{asin}-关键词.json", {"tool": "get_asin_keywords", "asin": asin, "payload": result["keywords"]})
            for item in result["details"]:
                if not item["detail_error"]:
                    keyword_details[(item["asin"], item["keyword"])] = item["detail"]
                if not item["trend_error"]:
                    keyword_aba_trends[(item["asin"], item["keyword"])] = item["trend"]
                _write_json(raw_dir / f"{item['asin']}-关键词详情-{item['digest']}.json", {"tool": "get_keyword_info", "asin": item["asin"], "keyword": item["keyword"], "payload": item["detail"]})
                _write_json(raw_dir / f"{item['asin']}-ABA趋势-{item['digest']}.json", {"tool": "get_keyword_aba_trends", "asin": item["asin"], "keyword": item["keyword"], "payload": item["trend"]})
            enrichment_errors.extend(result["errors"])
            cache_hits += result["hit"]
    if product_rows:
        _write_json(enrichment_dir / "商品数据.json", wrap_product_payload(product_rows))
    if keyword_rows:
        keyword_payload = wrap_keyword_payload(keyword_rows, keyword_details, keyword_aba_trends)
        keyword_payload["缺失说明"] = enrichment_errors
        _write_json(enrichment_dir / "关键词数据.json", keyword_payload)
    _write_json(enrichment_dir / "ASIN关系.json", {"mode": options.variant_mode, "groups": members, "source": "西柚 MCP"})
    current_metrics = dict((get_job(job_id) or {}).get("metrics", {}))
    _update(job_id, metrics={
        **current_metrics, "xydc_requests": client.request_count,
        "xydc_cache_hits": cache_hits,
        "resolved_asins": sum(len(value) for value in members.values()),
    })
    return members


def _dedupe_asin_groups(
    parent_asins: list[str], groups: dict[str, list[str]],
) -> tuple[dict[str, list[str]], dict[str, str]]:
    """Give every discovered child ASIN one deterministic parent owner.

    A provider can return the same child under more than one input parent.
    Prefer the child itself when it is an input target; otherwise keep the
    first stable parent order.  The raw provider relation remains untouched;
    the returned map is only the analysis ownership map.
    """
    ordered_parents = [str(item).upper() for item in parent_asins]
    owners: dict[str, str] = {}
    for parent in ordered_parents:
        for child in groups.get(parent, []) or []:
            child_token = str(child).upper()
            if child_token == parent:
                owners[child_token] = parent
    for parent in ordered_parents:
        for child in groups.get(parent, []) or []:
            child_token = str(child).upper()
            owners.setdefault(child_token, parent)
    deduped: dict[str, list[str]] = {}
    for parent in ordered_parents:
        deduped[parent] = list(dict.fromkeys(
            child for child in (str(item).upper() for item in groups.get(parent, []) or [])
            if owners.get(child) == parent
        )) or [parent]
    return deduped, owners


_SALES_TREND_TTL_HOURS = 30 * 24  # 月度销量数据 30 天不变，缓存 30 天；refresh 模式才强制重调


def _fetch_sales_trends(job_id: str, options: ReviewJobOptions, asins: list[str], children_map: dict[str, list[str]] | None = None) -> None:
    if not options.fetch_sales_trend:
        return
    settings = get_settings()
    directory = _job_dir(job_id)
    raw_dir = directory / "sales-raw"
    enrichment_dir = directory / "enrichment"
    rows: list[dict[str, Any]] = []
    missing: list[dict[str, str]] = []
    seller_requests = 0
    cache_hits = 0
    _update(job_id, stage="fetching_sales", progress=7, message="正在获取 ASIN 销量与市场趋势")
    if not settings.sellersprite_mcp_url:
        raise RuntimeError("已勾选销量趋势，但后端尚未配置SELLERSPRITE_MCP_URL")
    seller: SellerSpriteMCP | None = None
    seller_lock = threading.Lock()

    def _ensure_seller() -> SellerSpriteMCP:
        nonlocal seller
        if seller is None:
            with seller_lock:
                if seller is None:
                    seller = SellerSpriteMCP(
                        settings.sellersprite_mcp_url,
                        min(options.timeout_seconds, 60),  # 趋势接口通常秒级返回，超时收紧避免长时间卡死
                        options.max_attempts,
                    )
        return seller

    def _fetch_one_sales(asin: str) -> tuple[str, Any, bool]:
        _raise_if_pause_requested(job_id)
        cache = _sales_cache_dir(options, asin) / "asin-sales-trend.json"
        if options.cache_mode == "prefer" and _fresh_cache(cache, _SALES_TREND_TTL_HOURS):
            cached = json.loads(cache.read_text(encoding="utf-8"))
            return asin.upper(), cached.get("payload", cached), True
        payload = _ensure_seller().call_tool("asin_sales_trend", {"asin": asin.upper(), "marketplace": options.marketplace})
        _raise_if_pause_requested(job_id)
        cache.parent.mkdir(parents=True, exist_ok=True)
        _write_json(cache, {"tool": "asin_sales_trend", "asin": asin.upper(), "payload": payload})
        return asin.upper(), payload, False

    # 并发抓取：请求频率仍受 minimum_interval 全局限速约束（不会被限/封），
    # 只是慢响应不再阻塞其他 ASIN；map 保序，行顺序与串行一致
    fetched: list[tuple[str, Any, bool]] = []
    with ThreadPoolExecutor(max_workers=max(1, min(options.concurrency, 4))) as executor:
        for asin_upper, payload, hit in executor.map(_fetch_one_sales, asins):
            fetched.append((asin_upper, payload, hit))
    cache_hits = sum(1 for _, _, hit in fetched if hit)
    if seller is not None:
        seller_requests = seller.request_count
    for asin_upper, payload, _hit in fetched:
        _write_json(raw_dir / f"{asin_upper}-ASIN销量趋势.json", {"tool": "asin_sales_trend", "asin": asin_upper, "payload": payload})
        normalized = normalize_sales_trend(payload, asin_upper, "卖家精灵 MCP")[-options.sales_trend_months:]
        rows.extend(normalized)
        if not normalized:
            missing.append({"范围": asin_upper, "原因": "MCP未返回可识别的带月份销量字段"})

    category_rows: list[dict[str, Any]] = []
    xydc_cache_hits = 0
    product_raw = raw_dir.parent / "xydc-raw" / f"{options.product_asin.upper()}-商品详情.json"
    category_context: dict[str, Any] = {}
    if product_raw.is_file():
        stored = json.loads(product_raw.read_text(encoding="utf-8"))
        category_context = extract_category_context(stored.get("payload", stored))
    if settings.xydc_mcp_url and {"resource_id", "category_id"}.issubset(category_context):
        category_context["months"] = options.sales_trend_months
        xydc = XydcMCP(
            settings.xydc_mcp_url, options.timeout_seconds, options.max_attempts,
            options.mcp_requests_per_minute,
        )
        _raise_if_pause_requested(job_id)
        tools = xydc.list_tools()
        payload, category_hit = _xydc_cached_call(
            options, "get_category_market_size_trends",
            {
                "resource_id": category_context["resource_id"],
                "category_id": category_context["category_id"],
                "months": options.sales_trend_months,
                "end_month": datetime.now(timezone.utc).strftime("%Y-%m"),
            },
            lambda: xydc.call_category_tool(tools, "get_category_market_size_trends", options.marketplace, category_context),
        )
        xydc_cache_hits += int(category_hit)
        _raise_if_pause_requested(job_id)
        _write_json(raw_dir / "类目市场趋势.json", {"tool": "get_category_market_size_trends", "payload": payload})
        category_rows = normalize_sales_trend(payload, "类目整体", "西柚 MCP")[-options.sales_trend_months:]
        if not category_rows:
            missing.append({"范围": "类目整体", "原因": "西柚未返回可识别的月度销量字段"})
    else:
        missing.append({"范围": "类目整体", "原因": "商品详情未提供resourceId/categoryId，未调用类目趋势接口"})

    _write_json(enrichment_dir / "销量数据.json", {
        "ASIN销量趋势": rows,
        "类目市场趋势": category_rows,
        "缺失说明": missing,
        "数据来源": ["卖家精灵 MCP", "西柚 MCP"],
    })
    metrics = dict((get_job(job_id) or {}).get("metrics", {}))
    _update(job_id, metrics={
        **metrics, "sales_rows": len(rows), "category_sales_rows": len(category_rows),
        "sales_mcp_requests": seller_requests, "sales_cache_hits": cache_hits,
        "xydc_cache_hits": int(metrics.get("xydc_cache_hits") or 0) + xydc_cache_hits,
    })



def _variant_label_from_payload(payload: Any) -> str:
    """从 RAG 里保存的卖家精灵原始行恢复「型号」（skus/型号/variant）。

    RAG 输入源以前把型号列写成空，导致按型号判定细分归属时全部落空。原始行完整存在
    raw_payload 里，这里原样取回（列表用「 | 」拼接，与 MCP CSV 的型号列格式一致）。
    """
    if isinstance(payload, str):
        try:
            payload = json.loads(payload)
        except (ValueError, TypeError):
            return ""
    if not isinstance(payload, dict):
        return ""
    raw = payload.get("skus") or payload.get("型号") or payload.get("variant") or payload.get("variant_label")
    if isinstance(raw, (list, tuple)):
        return " | ".join(str(item).strip() for item in raw if str(item).strip())
    return str(raw).strip() if raw else ""


def _ensure_rag_review_input(job_id: str, options: ReviewJobOptions, saved_files: list[str], directory: Path) -> list[str]:
    """分析前按 ASIN 从 RAG 知识库取全部评论生成 CSV；RAG 无数据时保留原 CSV。

    原则：RAG 是评论数据源优先项，MCP/文件 CSV 为兜底。
    - 对每个 MCP ASIN：RAG 有该 ASIN 评论 → 生成 inputs/rag-{ASIN}.csv 替换对应 mcp CSV
    - RAG 取不到 / 不可用 → 保留原 CSV，走原逻辑
    返回新的 saved_files（仅替换成功取到的 ASIN）。
    """
    try:
        from app.db.rag_session import SessionLocal as _rag_sl
        from app.services.review_rag.search import list_reviews_by_asin as _rag_list
    except Exception:  # noqa: BLE001  RAG 代码不可用则完全走 CSV 兜底
        return saved_files
    owner = (get_job(job_id) or {}).get("owner_id")
    workspace_id = str(owner) if owner is not None else None
    new_files = list(saved_files)
    changed = False
    rag_load_audit: dict[str, dict[str, Any]] = {}
    try:
        _rag_db = _rag_sl()
        try:
            for index, filename in enumerate(list(saved_files)):
                input_name = Path(filename).name
                if not input_name.startswith("mcp-"):
                    continue
                asin = Path(input_name.removeprefix("mcp-")).stem.upper()
                rows = _rag_list(_rag_db, asin=asin, workspace_id=workspace_id)
                if not rows:
                    # RAG 无该 ASIN 数据：走 CSV 兜底，并记录来源与计数（供审计）
                    rag_load_audit[asin] = {
                        "source": "csv_fallback",
                        "source_count": _csv_data_row_count(Path(filename)),
                        "db_loaded_count": 0,
                    }
                    continue
                rag_csv = directory / "inputs" / f"rag-{asin}.csv"
                import csv as _csv
                fallback_labels: dict[tuple[str, str], str] = {}
                mcp_rows: list[dict[str, Any]] = []
                try:
                    with Path(filename).open("r", newline="", encoding="utf-8-sig") as original_stream:
                        for original in _csv.DictReader(original_stream):
                            mcp_rows.append(original)
                            label = str(original.get("型号") or original.get("变体") or original.get("variant") or "").strip()
                            if label:
                                key = (str(original.get("评论ID") or original.get("review_id") or original.get("id") or "").strip(), str(original.get("内容") or original.get("评论内容") or original.get("body") or "").strip())
                                fallback_labels[key] = label
                except (OSError, UnicodeError):
                    fallback_labels = {}
                    mcp_rows = []
                rag_bodies = {str(row.review_body or "").strip() for row in rows}
                extra_mcp_rows = []
                for original in mcp_rows:
                    body = str(original.get("内容") or original.get("评论内容") or original.get("body") or "").strip()
                    if body and body not in rag_bodies:
                        extra_mcp_rows.append(original)
                        rag_bodies.add(body)
                _rag_csv_written = 0
                with rag_csv.open("w", newline="", encoding="utf-8-sig") as stream:
                    writer = _csv.DictWriter(stream, fieldnames=[
                        "ASIN", "评论ID", "评论时间", "星级", "标题", "内容", "型号", "父体ASIN",
                    ])
                    writer.writeheader()
                    for row in rows:
                        variant_label = _variant_label_from_payload(row.raw_payload)
                        if not variant_label:
                            variant_label = fallback_labels.get((str(row.source_review_id or "").strip(), str(row.review_body or "").strip()), "")
                        writer.writerow({
                            "ASIN": row.asin,
                            "评论ID": row.source_review_id or "",
                            "评论时间": str(row.review_date) if row.review_date else "",
                            "星级": str(row.review_rating) if row.review_rating is not None else "",
                            "标题": row.review_title or "",
                            "内容": row.review_body or "",
                            # 型号从库里保存的原始行恢复；细分市场归属判定要用它，缺了就整片判不了。
                            "型号": variant_label,
                            "父体ASIN": row.parent_asin or "",
                        })
                        _rag_csv_written += 1
                    for original in extra_mcp_rows:
                        writer.writerow({
                            "ASIN": original.get("ASIN") or original.get("asin") or asin,
                            "评论ID": original.get("评论ID") or original.get("review_id") or original.get("id") or "",
                            "评论时间": original.get("评论时间") or original.get("date") or original.get("review_date") or "",
                            "星级": original.get("星级") or original.get("rating") or original.get("star") or "",
                            "标题": original.get("标题") or original.get("title") or "",
                            "内容": original.get("内容") or original.get("评论内容") or original.get("body") or "",
                            "型号": original.get("型号") or original.get("变体") or original.get("variant") or "",
                            "父体ASIN": original.get("父体ASIN") or original.get("parent_asin") or "",
                        })
                        _rag_csv_written += 1
                rag_load_audit[asin] = {
                    "source": "rag+csv_merge" if extra_mcp_rows else "rag",
                    "db_loaded_count": len(rows),
                    "csv_written_count": _rag_csv_written,
                    "mcp_appended_count": len(extra_mcp_rows),
                }
                expected_csv_rows = len(rows) + len(extra_mcp_rows)
                if _rag_csv_written != expected_csv_rows:
                    import logging as _lg3
                    _lg3.getLogger("review_rag").warning(
                        "FULL 数量不一致 asin=%s job=%s: db_loaded_count=%d mcp_appended=%d 但 rag CSV 写入 %d（缺失阶段：rag_csv 生成）",
                        asin, job_id, len(rows), len(extra_mcp_rows), _rag_csv_written)
                if str(rag_csv) not in new_files:
                    new_files.append(str(rag_csv))
                # 把该 ASIN 的原 mcp CSV 从喂给 plan 的输入里移除，改用 RAG 数据
                if str(filename) in new_files:
                    new_files.remove(str(filename))
                changed = True
        finally:
            _rag_db.close()
    except Exception as _rag_exc:  # noqa: BLE001  RAG 读取失败整体回退 CSV
        import logging as _lg
        _lg.getLogger("review_rag").warning("RAG 优先读取失败，回退 CSV job=%s: %s", job_id, _rag_exc)
        return saved_files
    if changed:
        import logging as _lg2
        _lg2.getLogger("review_rag").info("RAG 优先评论输入已生成 job=%s (%d ASIN)", job_id, sum(1 for f in new_files if Path(f).name.startswith("rag-")))
        try:
            _existing_metrics = dict((get_job(job_id) or {}).get("metrics", {}))
            _update(job_id, metrics={**_existing_metrics, "rag_review_input": rag_load_audit})
        except Exception as _audit_exc:  # noqa: BLE001  审计写入失败不影响主流程
            import logging as _lg4
            _lg4.getLogger("review_rag").warning("RAG 审计写入失败 job=%s: %s", job_id, _audit_exc)
    return new_files



def _ingest_uploaded_reviews_to_rag(job_id: str, options: ReviewJobOptions, saved_files: list[str]) -> dict[str, Any]:
    """把上传文件里的评论写进 RAG 知识库（失败不影响主流程）。"""
    if options.source_mode == "mcp":
        return {"skipped": True, "reason": "not-file-mode"}
    settings = get_settings()
    if not getattr(settings, "review_rag_embedding_enabled", False):
        return {"skipped": True, "reason": "embedding-disabled"}
    stats: dict[str, Any] = {"ingested": 0, "inserted": 0, "duplicate": 0, "asins": []}
    try:
        from app.db.rag_session import SessionLocal as _rag_session
        from app.services.review_rag.bridge import ingest_from_mcp_rows
    except Exception as exc:  # noqa: BLE001
        return {"skipped": True, "reason": f"import-failed: {exc}"}

    workspace_id = str((get_job(job_id) or {}).get("owner_id") or "") or None
    db = _rag_session()
    try:
        for raw in saved_files:
            path = Path(raw)
            if not path.is_file() or not path.name.startswith("mcp-"):
                continue
            asin = path.stem[4:].upper()
            try:
                with path.open("r", encoding="utf-8-sig", newline="") as handle:
                    rows = list(csv.DictReader(handle))
                if not rows:
                    continue
                result = ingest_from_mcp_rows(
                    db, rows, asin=asin, source_name="upload",
                    source_version=options.marketplace, workspace_id=workspace_id, embed=True,
                )
                stats["asins"].append(asin)
                stats["ingested"] += len(rows)
                stats["inserted"] += int(result.get("inserted_count") or 0)
                stats["duplicate"] += int(result.get("duplicate_count") or 0)
            except Exception as exc:  # noqa: BLE001
                logger.warning("upload rag ingest failed job=%s asin=%s error=%s", job_id, asin, exc)
    finally:
        db.close()
    return stats


def _run_job(job_id: str, options: ReviewJobOptions, saved_files: list[str]) -> None:
    directory = _job_dir(job_id)
    try:
        settings = get_settings()
        # Keep the mode flag local to the job runner.  The routing stage uses
        # it to decide whether unresolved parent-shared reviews may remain in
        # the market audit pool; relying on a helper-local variable here caused
        # a NameError after Hermes completed the model stage.
        market_mode = options.market_analysis_mode in {"market", "mixed"}
        skill = Path(settings.review_intelligence_skill_root).resolve() if settings.review_intelligence_skill_root else None
        if not skill or not (skill / "scripts" / "run_review_intelligence.py").is_file():
            raise RuntimeError("后端尚未配置有效的REVIEW_INTELLIGENCE_SKILL_ROOT")
        python = settings.review_intelligence_python or sys.executable
        model_api_key_env = ""
        model_reasoning_effort = ""
        extraction_reasoning_effort = ""
        if options.model_choice in {"deepseek_v4_1_flash", "deepseek_v4_flash", "deepseek_v4_pro"}:
            model_endpoint = settings.deepseek_base_url
            model_id = settings.deepseek_flash_model_id if options.model_choice in {"deepseek_v4_1_flash", "deepseek_v4_flash"} else settings.deepseek_model_id
            model_version = "deepseek-api"
            model_transport = "openai-compatible"
            model_env = {"DEEPSEEK_API_KEY": settings.deepseek_api_key}
            model_api_key_env = "DEEPSEEK_API_KEY"
            if options.model_choice == "deepseek_v4_pro":
                model_reasoning_effort = settings.deepseek_pro_reasoning_effort
        elif options.model_choice in {"gpt_5_6_sol", "gpt_6_1_sol"}:
            model_endpoint = settings.ephone_base_url
            model_id = settings.ephone_model_id
            model_version = "ephone-api"
            model_transport = "openai-compatible"
            model_env = {"EPHONE_API_KEY": settings.ephone_api_key}
            model_api_key_env = "EPHONE_API_KEY"
            model_reasoning_effort = settings.ephone_reasoning_effort
            extraction_reasoning_effort = settings.ephone_extraction_reasoning_effort
        else:
            model_endpoint = settings.review_intelligence_model_endpoint
            model_id = settings.review_intelligence_model_id
            model_version = settings.review_intelligence_model_version
            model_transport = "ollama"
            model_env = {}
        effective_batch_size, effective_concurrency = _runtime_scheduling(options)
        scheduling_metrics = dict((get_job(job_id) or {}).get("metrics", {}))
        _update(job_id, metrics={
            **scheduling_metrics, "model_choice": options.model_choice, "model_id": model_id,
            "dynamic_scheduling": options.dynamic_scheduling,
            "requested_batch_size": options.max_reviews_per_batch, "effective_batch_size": effective_batch_size,
            "requested_concurrency": options.concurrency, "effective_concurrency": effective_concurrency,
        })
        workspace = directory / "skill-workspace"
        try:
            _upload_rag = _ingest_uploaded_reviews_to_rag(job_id, options, saved_files)
            if not _upload_rag.get("skipped"):
                _rag_metrics = dict((get_job(job_id) or {}).get("metrics") or {})
                _rag_metrics["rag_upload_ingest"] = _upload_rag
                _update(job_id, metrics=_rag_metrics)
        except Exception as _upload_exc:  # noqa: BLE001
            logger.warning("upload rag ingest skipped job=%s error=%s", job_id, _upload_exc)
        # 上传了文件：分析只用文件内评论，不从 RAG/MCP 补（上传内容仍会写进 RAG）
        file_only_mode = bool(saved_files) and options.source_mode != "mcp"
        if file_only_mode:
            _update(job_id, metrics={
                **dict((get_job(job_id) or {}).get("metrics", {})),
                "review_source": "file_only",
            })
        status_metrics = dict((get_job(job_id) or {}).get("metrics", {}))
        resume_value = status_metrics.get("resume_run_dir")
        resume_run = Path(resume_value) if isinstance(resume_value, str) and resume_value else None
        can_resume = bool(resume_run and resume_run.is_dir() and all((resume_run / name).is_file() for name in ("manifest.json", "batch-plan.jsonl", "raw-reviews.jsonl", "checkpoint.json")))
        parent_asins = [options.product_asin, *options.competitor_asins]
        asin_groups = {asin: [asin] for asin in parent_asins}
        relation_path = directory / "enrichment" / "ASIN关系.json"
        if can_resume and relation_path.is_file():
            relation_payload = json.loads(relation_path.read_text(encoding="utf-8"))
            cached_groups = relation_payload.get("groups", {}) if isinstance(relation_payload, dict) else {}
            if isinstance(cached_groups, dict):
                for asin in parent_asins:
                    members = cached_groups.get(asin)
                    if isinstance(members, list) and members:
                        asin_groups[asin] = [str(member).upper() for member in members if member]
        elif not can_resume:
            asin_groups = _fetch_xydc(job_id, options)
        raw_asin_groups = {parent: list(members) for parent, members in asin_groups.items()}
        asin_groups, asin_owners = _dedupe_asin_groups(parent_asins, asin_groups)
        _write_json(directory / "enrichment" / "ASIN关系-分析归属.json", {
            "mode": "separate_children",
            "groups": asin_groups,
            "owners": asin_owners,
            "source": "canonicalized from 西柚 MCP",
        })
        duplicate_children = {
            child: owner for child, owner in asin_owners.items()
            if sum(child in [str(item).upper() for item in raw_asin_groups.get(parent, [])] for parent in parent_asins) > 1
        }
        if duplicate_children:
            _update(
                job_id,
                metrics={
                    **dict((get_job(job_id) or {}).get("metrics", {})),
                    "duplicate_child_asins": duplicate_children,
                    "duplicate_child_asin_count": len(duplicate_children),
                },
                message=f"已消解 {len(duplicate_children)} 个跨父体重复子 ASIN，保留唯一归属",
            )
        requested_asins = list(dict.fromkeys(member for parent in parent_asins for member in asin_groups[parent]))
        client = None
        variant_fetch_strategies = {parent: "pending" for parent in parent_asins}
        variant_probe_metrics: dict[str, Any] = {}
        if file_only_mode:
            # 只听上传文件：不探测、不抓子体评论，多子体按父体评论池按型号路由
            for parent in parent_asins:
                members = asin_groups.get(parent) or [parent]
                variant_fetch_strategies[parent] = "child_direct" if len(members) <= 1 else "parent_route"
                variant_probe_metrics[parent] = {"reason": "file_only_mode", "mcp_requests": 0}
        if (
            options.variant_mode == "separate_children"
            and options.source_mode in {"mcp", "mixed"}
            and settings.sellersprite_mcp_url
            and not can_resume
            and not file_only_mode
        ):
            client = SellerSpriteMCP(settings.sellersprite_mcp_url, options.timeout_seconds, options.max_attempts)
            for parent in parent_asins:
                strategy, probe_metrics = _detect_variant_fetch_strategy(
                    job_id, options, client, parent, asin_groups[parent],
                )
                # 关系文件是西柚返回的权威家族事实。若缓存的探测结果仍把
                # 一个已知多子体家族判成 single_child，不能把整个评论池
                # 当成某一个 ASIN 的独立评论；降级到父体池路由，保留未归属审计。
                if len(asin_groups[parent]) > 1 and strategy == "child_direct" and probe_metrics.get("reason") == "single_child":
                    probe_metrics = {
                        **probe_metrics,
                        "reason": "relation_has_children_probe_stale",
                        "previous_strategy": strategy,
                    }
                    strategy = "parent_route"
                    _append_audit_event(job_id, "variant_probe_relation_conflict", {
                        "parent": parent,
                        "child_count": len(asin_groups[parent]),
                        "action": "parent_route",
                    })
                variant_fetch_strategies[parent] = strategy
                variant_probe_metrics[parent] = probe_metrics
            metrics = dict((get_job(job_id) or {}).get("metrics", {}))
            _update(
                job_id, metrics={**metrics, "variant_fetch_strategies": variant_fetch_strategies, "variant_probe": variant_probe_metrics},
                message="已完成子体评论池探测，正在按独立子体或父体共享策略获取评论",
            )
        review_fetch_asins = list(dict.fromkeys(
            member
            for parent in parent_asins
            for member in (
                asin_groups[parent]
                if variant_fetch_strategies.get(parent) == "child_direct"
                else [parent]
            )
        )) if options.variant_mode == "separate_children" else requested_asins
        product_members = asin_groups[options.product_asin]
        competitor_members = list(dict.fromkeys(member for parent in options.competitor_asins for member in asin_groups[parent]))
        # 仅当失败发生在 MCP 抓取相关阶段时才允许"补抓重建输入"；
        # 模型分析阶段失败属于模型侧问题，数据缓存本身完整，应直接断点续跑复用已成功批次，
        # 否则输入文件被重建（去重叠重写）后旧分析结果全量作废、从 0 重跑。
        mcp_stage_failed = str(status_metrics.get("failure_stage") or "") in {
            "fetching_mcp", "fetching_xydc", "data_acquisition",
        }
        if (
            can_resume
            and options.source_mode in {"mcp", "mixed"}
            and mcp_stage_failed
            and _mcp_review_crawl_needs_repair(
                directory, review_fetch_asins, options.max_reviews_per_asin,
            )
        ):
            can_resume = False
            repair_metrics = dict((get_job(job_id) or {}).get("metrics", {}))
            _update(
                job_id, metrics={**repair_metrics, "mcp_resume_repair": True},
                message="检测到MCP评论缓存不完整，正在从最后成功页面补抓并重新规划批次",
            )
        sales_data_path = directory / "enrichment" / "销量数据.json"
        if options.fetch_sales_trend and (not can_resume or not sales_data_path.is_file()):
            _fetch_sales_trends(job_id, options, parent_asins, asin_groups)
        incremental_since_map: dict[str, str] = {}
        if options.source_mode in {"mcp", "mixed"} and not can_resume and not file_only_mode:
            _restore_mcp_cache(job_id, options, review_fetch_asins)
            vector_hits = _restore_vector_store_cache(job_id, options, review_fetch_asins)
            incremental_since_map = {
                str(item.get("asin") or "").upper(): str(item.get("incremental_since"))
                for item in vector_hits if item.get("incremental_since")
            }
            if incremental_since_map:
                _write_json(directory / "enrichment" / "增量补抓起点.json", incremental_since_map)
            if vector_hits:
                metrics = dict((get_job(job_id) or {}).get("metrics", {}))
                metrics["vector_store_cache_hits"] = vector_hits
                _append_audit_event(job_id, "vector_store_cache_used", {"asins": vector_hits})
                _update(
                    job_id, metrics=metrics,
                    message=(
                        f"向量库命中 {len(vector_hits)} 个 ASIN 的评论"
                        + (f"，其中 {len(incremental_since_map)} 个只补抓新评论" if incremental_since_map else "，跳过 MCP 抓取")
                    ),
                )
            for asin in review_fetch_asins:
                cached_input = directory / "inputs" / f"mcp-{asin.upper()}.csv"
                if cached_input.is_file() and str(cached_input) not in saved_files:
                    saved_files.append(str(cached_input))
        if options.source_mode in {"mcp", "mixed"} and settings.sellersprite_mcp_url and not can_resume and not file_only_mode:
            _update(job_id, status="running", stage="fetching_mcp", progress=8, message="正在从卖家精灵 MCP 获取评论")
            client = client or SellerSpriteMCP(settings.sellersprite_mcp_url, options.timeout_seconds, options.max_attempts)
            minimum_interval = 60.0 / options.mcp_requests_per_minute
            last_request_at = 0.0
            mcp_degraded_asins: list[dict[str, Any]] = []
            deferred_attempts: dict[str, int] = defaultdict(int)
            pending_asins = list(review_fetch_asins)
            while pending_asins:
                asin = pending_asins.pop(0)
                _raise_if_pause_requested(job_id)
                csv_path = directory / "inputs" / f"mcp-{asin.upper()}.csv"
                if (
                    asin.upper() not in incremental_since_map
                    and csv_path.is_file()
                    and not _mcp_review_crawl_needs_repair(
                        directory, [asin], options.max_reviews_per_asin,
                    )
                ):
                    continue
                stream_dir = directory / "mcp-stream" / asin.upper()
                stream_dir.mkdir(parents=True, exist_ok=True)
                ndjson_path = stream_dir / "reviews.ndjson"
                checkpoint_path = stream_dir / "checkpoint.json"
                incremental_since = incremental_since_map.get(asin.upper())
                if incremental_since:
                    _added, last_request_at = _fetch_incremental_into_csv(
                        job_id, client, options, asin, csv_path, incremental_since,
                        minimum_interval, last_request_at,
                    )
                    _write_json(checkpoint_path, {
                        "asin": asin.upper(), "last_page": 1,
                        "rows": _csv_data_row_count(csv_path), "completed": True,
                        "source": "vector-store+incremental", "incremental_added": _added,
                    })
                    if str(csv_path) not in saved_files:
                        saved_files.append(str(csv_path))
                    _update(job_id, message=f"{asin.upper()} 复用向量库历史评论，补抓新评论 {_added} 条")
                    continue
                rows: list[dict[str, Any]] = []
                page = 1
                total_available: int | None = None
                asin_incomplete = False
                defer_retry = False
                if checkpoint_path.is_file() and ndjson_path.is_file():
                    checkpoint = _read_json(checkpoint_path)
                    last_stream_page = 0
                    for line in ndjson_path.read_text(encoding="utf-8").splitlines():
                        if line.strip():
                            cached_record = json.loads(line)
                            cached_payload = cached_record.get("payload", cached_record) if isinstance(cached_record, dict) else cached_record
                            rows.extend(extract_rows(cached_payload))
                            last_stream_page = max(last_stream_page, int(cached_record.get("page") or 0)) if isinstance(cached_record, dict) else last_stream_page
                            data = cached_payload.get("data", cached_payload) if isinstance(cached_payload, dict) else {}
                            if isinstance(data, dict):
                                last_stream_page = max(last_stream_page, int(data.get("page") or 0))
                            cached_total = extract_total(cached_payload)
                            if cached_total is not None:
                                total_available = cached_total
                    page = _next_review_page(
                        checkpoint_page=int(checkpoint.get("last_page", 0)),
                        last_stream_page=last_stream_page,
                        row_count=len(rows), total_available=total_available,
                        limit=options.max_reviews_per_asin,
                    )
                while len(rows) < options.max_reviews_per_asin:
                    page_size = min(REVIEW_PAGE_SIZE, options.max_reviews_per_asin - len(rows))
                    payload: Any = {}
                    batch: list[dict[str, Any]] = []
                    # 空页同页只重试 2 次；随后探测第 2、3 页，避免对同一空页重复消耗 MCP。
                    empty_page_attempts = 2
                    for empty_attempt in range(1, empty_page_attempts + 1):
                        _raise_if_pause_requested(job_id)
                        wait_seconds = minimum_interval - (time.monotonic() - last_request_at)
                        if wait_seconds > 0:
                            time.sleep(wait_seconds)
                        _raise_if_pause_requested(job_id)
                        payload = client.call_tool("review", {"asin": asin, "marketplace": options.marketplace, "page": page, "size": page_size})
                        last_request_at = time.monotonic()
                        _raise_if_pause_requested(job_id)
                        batch = extract_rows(payload)
                        page_total = extract_total(payload)
                        if page_total is not None:
                            total_available = page_total
                        if batch:
                            break
                        if empty_attempt < empty_page_attempts:
                            _update(
                                job_id, status="running", stage="fetching_mcp",
                                message=(
                                    f"{asin.upper()} 第 {page} 页暂时返回空数据，"
                                    f"正在重试 {empty_attempt + 1} / {empty_page_attempts}；"
                                    f"已缓存 {len(rows)} 条"
                                ),
                            )
                            time.sleep(min(2 ** (empty_attempt - 1), 15))
                    if not batch:
                        # 空页不一定表示没有评论：部分 MCP 响应会短暂丢失当前页。
                        # 同页重试耗尽后，有限探测后续两页；命中后从实际页码继续，
                        # 避免把“第一页空”误判成整个 ASIN 无数据。
                        for page_offset in (1, 2):
                            probe_page = page + page_offset
                            wait_seconds = minimum_interval - (time.monotonic() - last_request_at)
                            if wait_seconds > 0:
                                time.sleep(wait_seconds)
                            _raise_if_pause_requested(job_id)
                            probe_payload = client.call_tool(
                                "review", {"asin": asin, "marketplace": options.marketplace, "page": probe_page, "size": page_size}
                            )
                            last_request_at = time.monotonic()
                            probe_batch = extract_rows(probe_payload)
                            probe_total = extract_total(probe_payload)
                            if probe_total is not None:
                                total_available = probe_total
                            if probe_batch:
                                payload, batch, page = probe_payload, probe_batch, probe_page
                                _update(
                                    job_id, status="running", stage="fetching_mcp",
                                    message=f"{asin.upper()} 第 {page - page_offset} 页为空，已从第 {page} 页恢复，已缓存 {len(rows)} 条",
                                )
                                break
                        if batch:
                            pass
                        else:
                            asin_incomplete = _review_fetch_incomplete(
                                row_count=len(rows), total_available=total_available,
                                limit=options.max_reviews_per_asin,
                            ) or len(rows) == 0
                            if asin_incomplete:
                                expected = min(total_available, options.max_reviews_per_asin) if total_available is not None else None
                                if deferred_attempts[asin.upper()] < 2:
                                    deferred_attempts[asin.upper()] += 1
                                    defer_retry = True
                                    _update(
                                        job_id, status="running", stage="fetching_mcp",
                                        message=(
                                            f"{asin.upper()} 第 {page} 页及后续探测页均为空，已保存 {len(rows)} 条；"
                                            f"先处理其他ASIN，稍后自动回到该页重试（延迟轮次 "
                                            f"{deferred_attempts[asin.upper()]} / 2）"
                                        ),
                                    )
                                else:
                                    mcp_degraded_asins.append({
                                        "asin": asin.upper(), "fetched": len(rows),
                                        "expected": expected, "empty_page": page,
                                        "reason": "同页重试及后续页探测均为空",
                                    })
                                    _update(
                                        job_id, status="running", stage="fetching_mcp",
                                        message=(
                                            f"{asin.upper()} 重试及后续页探测仍为空，保留实际取得的 {len(rows)} 条；"
                                            "继续后续流程并在报告中标注数据不完整"
                                        ),
                                    )
                            break
                    with ndjson_path.open("a", encoding="utf-8") as stream:
                        stream.write(json.dumps({"page": page, "row_count": len(batch), "payload": payload}, ensure_ascii=False, separators=(",", ":")) + "\n")
                    rows.extend(batch)
                    if page % options.checkpoint_pages == 0:
                        _write_json(checkpoint_path, {
                            "asin": asin.upper(), "last_page": page, "rows": len(rows),
                            "total_available": total_available, "updated_at": datetime.now(timezone.utc).isoformat(),
                        })
                    _update(job_id, processed=len(rows), total=min(total_available or options.max_reviews_per_asin, options.max_reviews_per_asin), metrics={"fetch_asin": asin.upper(), "fetched_reviews": len(rows), "mcp_requests": client.request_count, "cache_hit": False, "new_mcp_requests": client.request_count}, message=f"正在抓取 {asin}：已获取 {len(rows)} 条，MCP请求 {client.request_count} 次")
                    if total_available is not None and len(rows) >= min(total_available, options.max_reviews_per_asin):
                        break
                    if len(batch) < page_size:
                        break
                    page += 1
                _write_json(checkpoint_path, {
                    "asin": asin.upper(), "last_page": max(0, page), "rows": len(rows),
                    "total_available": total_available, "completed": not asin_incomplete,
                    "accepted_partial": asin_incomplete and not defer_retry,
                    "deferred_retry": defer_retry,
                    "deferred_round": deferred_attempts.get(asin.upper(), 0),
                    "empty_page": page if asin_incomplete else None,
                    "updated_at": datetime.now(timezone.utc).isoformat(),
                })
                raw_path = directory / "mcp-raw" / f"{asin}.json"
                _write_json(raw_path, {"asin": asin, "source": "SellerSprite MCP", "rows": rows})
                # RAG 知识库入库（fail-soft：MCP 原始评论全量入库，失败不阻断抓取/分析）
                _mcp_ingest_res = None
                try:
                    import logging as _mcp_logging
                    from app.db.rag_session import SessionLocal as _rag_session_local2
                    from app.services.review_rag.bridge import ingest_from_mcp_rows as _rag_mcp
                    _rag_db2 = _rag_session_local2()
                    try:
                        _mcp_ingest_res = _rag_mcp(
                            _rag_db2, rows, asin=asin,
                            source_name="sellersprite-mcp",
                            source_version=options.marketplace,
                            workspace_id=str((get_job(job_id) or {}).get("owner_id") or "") or None,
                            embed=True,
                        )
                    finally:
                        _rag_db2.close()
                except Exception as _rag_mcp_exc:  # noqa: BLE001
                    _mcp_logging.getLogger("review_rag").warning(
                        "RAG MCP 入库失败 asin=%s job=%s: %s", asin, job_id, _rag_mcp_exc)
                if _mcp_ingest_res and not _mcp_ingest_res.get("skipped"):
                    try:
                        _result_json_doc = _read_json(raw_path)
                        _result_json_doc["rag_stats"] = {
                            "mcp_raw_count": len(rows),
                            "ingest_count": int(_mcp_ingest_res.get("inserted_count") or 0),
                            "duplicate_count": int(_mcp_ingest_res.get("duplicate_count") or 0),
                            "embedded_count": int(_mcp_ingest_res.get("embedded_count") or 0),
                            "error_count": int(_mcp_ingest_res.get("error_count") or 0),
                            "source": "rag",
                        }
                        _write_json(raw_path, _result_json_doc)
                    except Exception as _rag_stats_exc:  # noqa: BLE001  仅记录，不影响入库结果
                        _mcp_logging.getLogger("review_rag").warning(
                            "RAG 入库统计写入失败 asin=%s: %s", asin, _rag_stats_exc)
                _write_review_input_csv(csv_path, asin, rows, options.max_reviews_per_asin)
                if str(csv_path) not in saved_files:
                    saved_files.append(str(csv_path))
                if defer_retry:
                    pending_asins.append(asin)
            if mcp_degraded_asins:
                metrics = dict((get_job(job_id) or {}).get("metrics", {}))
                _update(
                    job_id, metrics={**metrics, "mcp_degraded_asins": mcp_degraded_asins},
                    message=f"评论抓取已完成；{len(mcp_degraded_asins)} 个ASIN因连续空页按实际缓存数据降级处理",
                )
        elif options.source_mode in {"mcp", "mixed"} and not can_resume and not file_only_mode:
            staged_asins = {Path(path).stem.removeprefix("mcp-").upper() for path in saved_files if Path(path).name.startswith("mcp-")}
            missing_asins = [asin.upper() for asin in review_fetch_asins if asin.upper() not in staged_asins]
            if missing_asins:
                raise RuntimeError(f"以下ASIN尚无卖家精灵评论缓存：{', '.join(missing_asins)}")
        if (
            options.source_mode in {"mcp", "mixed"}
            and options.variant_mode == "separate_children"
            and not can_resume
        ):
            shared_parents = [
                parent for parent in parent_asins
                if variant_fetch_strategies.get(parent) != "child_direct"
            ]
            if shared_parents:
                saved_files = _route_variant_review_inputs(
                    job_id, skill, python, shared_parents, saved_files,
                    # 父体文件里只保留"无法唯一归属到子体"的评论；把它纳入分析不会与
                    # 子体重复，反而能保住父体自己的评论（实测漏掉 637 条）。
                    include_parent_shared=True,
                    build_display_fields=not market_mode,
                )
            direct_groups = {
                parent: asin_groups[parent] for parent in parent_asins
                if variant_fetch_strategies.get(parent) == "child_direct"
            }
            _append_direct_variant_audit(job_id, direct_groups)
            _normalize_variant_catalog_artifact(
                job_id, skill, python, endpoint=model_endpoint, model_id=model_id,
                transport=model_transport, api_key_env=model_api_key_env,
                env_overrides=model_env, timeout_seconds=options.timeout_seconds,
            )
            product_with_reviews = [
                asin.upper() for asin in product_members
                if _csv_data_row_count(directory / "inputs" / f"mcp-{asin.upper()}.csv") > 0
            ]
            if not product_with_reviews:
                raise RuntimeError("产品父体评论中没有可唯一归属到任何子ASIN的评论")
        if options.source_mode in {"mcp", "mixed"} and not file_only_mode:
            _publish_mcp_cache(job_id, options, review_fetch_asins)
        if options.source_mode == "mcp":
            product_members = [
                asin for asin in product_members
                if _csv_data_row_count(directory / "inputs" / f"mcp-{asin.upper()}.csv") > 0
            ]
            competitor_members = [
                asin for asin in competitor_members
                if _csv_data_row_count(directory / "inputs" / f"mcp-{asin.upper()}.csv") > 0
            ]
        data_decision = _supervise_hermes_stage(job_id, options, "data_acquisition", {
            "source_mode": options.source_mode,
            "input_files": len(saved_files),
            "requested_asins": len(requested_asins),
            "review_fetch_asins": len(review_fetch_asins),
            "degraded_asins": len((get_job(job_id) or {}).get("metrics", {}).get("mcp_degraded_asins") or []),
            "cache_resume": can_resume,
        })
        if data_decision["action"] == "adjust_runtime":
            effective_batch_size = min(effective_batch_size, data_decision.get("batch_size") or effective_batch_size)
            effective_concurrency = min(effective_concurrency, data_decision.get("concurrency") or effective_concurrency)
        if can_resume:
            run_dir = resume_run
            _update(job_id, status="running", stage="planning", progress=12, message="已读取断点，正在复用已成功批次")
        else:
            _update(job_id, status="running", stage="planning", progress=12, message="正在解析文件并规划批次")
            command = [python, str(skill / "scripts" / "run_review_intelligence.py"), "plan"]
            if options.source_mode in {"mcp", "mixed"} and settings.review_rag_embedding_enabled and not file_only_mode:
                saved_files = _ensure_rag_review_input(job_id, options, saved_files, directory)
            # 父子体共享评论池：同一条评论会在父体和多个子体下各存一份，按家族去重一次
            _family_dedupe = _dedupe_family_review_inputs(saved_files, asin_groups)
            if _family_dedupe.get("dropped"):
                _update(job_id, metrics={
                    **dict((get_job(job_id) or {}).get("metrics", {})),
                    "family_dedupe": _family_dedupe,
                })
        file_asins = list(options.file_asins)
        if options.source_mode in {"mcp", "mixed"} and not can_resume:
            file_asins.extend(requested_asins)
        if not can_resume:
            for index, filename in enumerate(saved_files):
                command += ["--input", filename]
                input_name = Path(filename).name
                # mcp-/rag- 前缀文件都按文件名里的 ASIN 取（以前 rag-* 走位置索引，
                # 文件顺序与 file_asins 不一致时会把评论挂到别的 ASIN 上）
                stem = Path(input_name).stem.upper()
                if input_name.startswith("mcp-"):
                    asin = stem.removeprefix("MCP-")
                elif input_name.startswith("rag-"):
                    asin = stem.removeprefix("RAG-")
                else:
                    asin = file_asins[index] if index < len(file_asins) else options.product_asin
                command += ["--asin", asin]
            command += ["--workspace", str(workspace), "--max-batch-tokens", str(options.max_batch_tokens), "--max-reviews-per-batch", str(effective_batch_size), "--max-reviews-per-asin", str(options.max_reviews_per_asin), "--mode", options.analysis_mode, "--time-window", options.time_window, "--model-id", model_id, "--model-version", model_version, "--prompt-version", settings.review_intelligence_prompt_version, "--node", settings.review_intelligence_node]
            if settings.review_intelligence_node_modules:
                command += ["--node-modules", settings.review_intelligence_node_modules]
            # 市场调研导入：传入细分目标条件（该细分里每个 ASIN 自身的形状/尺寸），
            # 让不匹配型号的评论留在原始评论里但不进五维/16维统计。人工输入 ASIN 不传。
            segment_conditions_path, segment_conditions_warning = _write_segment_variant_conditions(job_id, options)
            if segment_conditions_path is not None:
                command += ["--variant-conditions", str(segment_conditions_path)]
            if segment_conditions_warning:
                warnings = list(((get_job(job_id) or {}).get("metrics") or {}).get("warnings") or [])
                warnings.append({"stage": "planning", "code": "segment_conditions", "message": segment_conditions_warning})
                _update(
                    job_id,
                    metrics={**((get_job(job_id) or {}).get("metrics") or {}), "warnings": warnings},
                )
            if options.start_date: command += ["--start-date", options.start_date]
            if options.end_date: command += ["--end-date", options.end_date]
            if not options.include_missing_dates: command += ["--exclude-missing-dates"]
            _run(command)
            run_dir = _find_run_dir(workspace)
        # Model changes on an existing task are stage-aware continuations. Keep
        # every completed batch and let the selected model process only pending
        # work; aggregation-only retries therefore make no review-model calls.
        explicit_model_switch = bool(status_metrics.get("resume_model_changed"))
        if can_resume and explicit_model_switch:
            switch_metrics = dict((get_job(job_id) or {}).get("metrics", {}))
            _update(
                job_id,
                metrics={
                    **switch_metrics,
                    "model_switched_on_resume": True,
                    "continuation_model": model_id,
                },
                message=f"已切换至 {model_id}，保留成功缓存并继续未完成阶段",
            )
        manifest = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
        total_reviews = int(manifest.get("selected_reviews", 0))
        existing_metrics = (get_job(job_id) or {}).get("metrics", {})
        funnel = manifest.get("review_funnel", {})
        time_filter = manifest.get("time_filter", {})
        completed_reviews = _completed_reviews(run_dir)
        cleaning_decision = _supervise_hermes_stage(job_id, options, "cleaning_and_planning", {
            "selected_reviews": total_reviews,
            "completed_checkpoint_reviews": completed_reviews,
            "raw_reviews": int(funnel.get("raw_reviews", 0) or 0),
            "valid_reviews": int(funnel.get("valid_reviews", 0) or 0),
            "deduplicated_reviews": int(funnel.get("deduplicated_reviews", 0) or 0),
            "out_of_range_reviews": int(time_filter.get("out_of_range_reviews", 0) or 0),
        })
        if cleaning_decision["action"] == "adjust_runtime":
            effective_batch_size = min(effective_batch_size, cleaning_decision.get("batch_size") or effective_batch_size)
            effective_concurrency = min(effective_concurrency, cleaning_decision.get("concurrency") or effective_concurrency)
        initial_progress = 38 + round(40 * completed_reviews / total_reviews) if total_reviews else 38
        _update(job_id, stage="model", progress=min(77, initial_progress), processed=completed_reviews, total=total_reviews, metrics={
            **existing_metrics,
            **funnel,
            **(
                {"segment_variant_conditions": manifest.get("segment_variant_conditions")}
                if manifest.get("segment_variant_conditions")
                else {}
            ),
            "time_window": time_filter.get("window", options.time_window),
            "time_start": time_filter.get("start_date"),
            "time_end": time_filter.get("end_date"),
            "missing_date_reviews": int(time_filter.get("missing_date_reviews", 0) or 0),
            "out_of_range_reviews": int(time_filter.get("out_of_range_reviews", 0) or 0),
            "resumed_reviews": completed_reviews,
        }, message=f"已复用 {completed_reviews} 条断点结果；{model_id} 正在分析剩余评论")
        if not settings.review_intelligence_enable_model:
            raise RuntimeError("本地模型执行已被后端配置关闭")
        output_tokens, output_tokens_cap = _model_output_token_limits(run_dir, options.model_choice)
        model_command = [python, str(skill / "scripts" / "run_review_intelligence.py"), "execute-local", "--run-dir", str(run_dir), "--endpoint", model_endpoint, "--model-id", model_id, "--model-version", model_version, "--prompt-version", settings.review_intelligence_prompt_version, "--concurrency", str(effective_concurrency), "--timeout-seconds", str(options.timeout_seconds), "--max-attempts", str(options.max_attempts), "--max-output-tokens", str(output_tokens), "--max-output-tokens-cap", str(output_tokens_cap), "--transport", model_transport]
        if can_resume and explicit_model_switch:
            model_command += ["--allow-mixed-model-resume"]
        if model_transport == "openai-compatible":
            model_command += ["--api-key-env", model_api_key_env]
        # The Skill CLI represents disabled reasoning by omitting the option.
        # Provider configs commonly spell that state as "none"/"off"; do not
        # forward those tokens because argparse intentionally accepts only
        # actual reasoning levels.
        if extraction_reasoning_effort.strip().lower() not in {"", "none", "off", "disabled"}:
            model_command += ["--reasoning-effort", extraction_reasoning_effort]
        model_error = ""
        circuit_breaker_triggered = False
        try:
            _run_model_with_progress(model_command, job_id, run_dir, total_reviews, env_overrides=model_env)
        except JobPausedError:
            raise
        except RuntimeError as first_error:
            model_error = str(first_error)
            circuit_breaker_triggered = _is_model_circuit_breaker_error(first_error)
            protocol_failure = _has_model_protocol_failure(run_dir)
            # Protocol failures such as an unknown/duplicate review are often
            # caused by a small local model losing alignment inside a batch.
            # Preserve the raw failed response for audit, split only that failed
            # batch, and retry it; never relax evidence coverage validation.
            # Protocol errors are alignment failures, not ordinary load
            # failures. Splitting only in half can leave the same duplicate
            # review/dimension mistake inside a large batch, so isolate each
            # failed review immediately. Completed batches remain untouched.
            split_target = 1 if protocol_failure else max(1, effective_batch_size // 2)
            if not circuit_breaker_triggered and options.dynamic_scheduling and _split_failed_batches(run_dir, split_target):
                retry_metrics = dict((get_job(job_id) or {}).get("metrics", {}))
                _update(job_id, metrics={
                    **retry_metrics,
                    "adaptive_retry": True,
                    "protocol_recovery": protocol_failure,
                    "effective_concurrency": 1,
                }, message=(
                    "模型输出出现未知或重复评论，已保留错误响应并拆分失败批次继续验证"
                    if protocol_failure else
                    "检测到失败批次，已自动缩小批次并降低并发后续跑"
                ))
                retry_command = list(model_command)
                retry_command[retry_command.index("--concurrency") + 1] = "1"
                try:
                    _run_model_with_progress(retry_command, job_id, run_dir, total_reviews, env_overrides=model_env)
                    model_error = ""
                except JobPausedError:
                    raise
                except RuntimeError as retry_error:
                    model_error = str(retry_error)
                    circuit_breaker_triggered = _is_model_circuit_breaker_error(retry_error)
        if circuit_breaker_triggered and not options.hermes_rescue:
            protocol_failure = _has_model_protocol_failure(run_dir)
            split_target = 1 if protocol_failure else max(1, effective_batch_size // 2)
            split_count = _split_failed_batches(run_dir, split_target) if options.dynamic_scheduling else 0
            local_metrics = dict((get_job(job_id) or {}).get("metrics", {}))
            _update(
                job_id,
                metrics={
                    **local_metrics, "model_circuit_breaker": True,
                    "local_checkpoint_recovery": True, "split_failed_batches": split_count,
                    "effective_concurrency": 1,
                },
                message=(
                    "模型输出结构不符合协议，已保存响应与断点并拆分失败批次继续验证"
                    if protocol_failure else
                    "模型连续两批失败，本地 Skill Worker 已保存断点并降为单并发续跑"
                ),
            )
            if split_count:
                retry_command = list(model_command)
                retry_command[retry_command.index("--concurrency") + 1] = "1"
                try:
                    _run_model_with_progress(retry_command, job_id, run_dir, total_reviews, env_overrides=model_env)
                    model_error = ""
                    circuit_breaker_triggered = False
                except JobPausedError:
                    raise
                except RuntimeError as local_retry_error:
                    model_error = str(local_retry_error)
                    circuit_breaker_triggered = _is_model_circuit_breaker_error(local_retry_error)
            if circuit_breaker_triggered:
                raise RuntimeError(
                    "模型连续失败，已熔断并保存断点；剩余评论保持待执行，请调整模型或批次后从断点续跑"
                )
        if circuit_breaker_triggered and options.hermes_rescue:
            breaker_metrics = dict((get_job(job_id) or {}).get("metrics", {}))
            _update(
                job_id, metrics={**breaker_metrics, "model_circuit_breaker": True},
                message="模型连续两批失败，已暂停剩余批次并保存断点，准备交由 Hermes 诊断",
            )
            raise RuntimeError("模型连续两批失败，已触发熔断并保存断点")
        execution_summary = _batch_execution_summary(run_dir)
        if execution_summary["completed_batches"] == 0:
            current_metrics = dict((get_job(job_id) or {}).get("metrics", {}))
            if int(current_metrics.get("selected_reviews") or 0) == 0 and int(current_metrics.get("segment_excluded") or 0) > 0:
                raise RuntimeError(
                    "细分市场变体筛选后没有可分析评论："
                    f"共排除 {current_metrics.get('segment_excluded')} 条。"
                    "请检查评论型号字段、RAG 回填和细分市场条件；未调用模型，也未生成部分报告。"
                )
            raise RuntimeError(model_error or "模型没有成功完成任何批次，无法生成可靠分析")
        coverage = execution_summary["completed_reviews"] / total_reviews if total_reviews else 0.0
        if execution_summary["pending_batches"]:
            detail = _failure_diagnostics(run_dir, execution_summary)
            _record_failure_detail(job_id, detail)
            raise RuntimeError(_failure_message(
                detail,
                f"仍有 {execution_summary['pending_reviews']} 条评论等待处理",
                tail="已保存断点，请从断点续跑",
            ))
        if coverage < 0.8:
            detail = _failure_diagnostics(run_dir, execution_summary)
            _record_failure_detail(job_id, detail)
            raise RuntimeError(_failure_message(
                detail,
                f"评论分析覆盖率仅 {coverage:.1%}（{execution_summary['completed_reviews']}/{total_reviews} 条），低于正式报告最低要求 80%",
                tail="已保存断点，请续跑失败批次",
            ))
        incomplete_batches = execution_summary["failed_batches"] + execution_summary["skipped_batches"]
        if incomplete_batches:
            detail = _failure_diagnostics(run_dir, execution_summary)
            _record_failure_detail(job_id, detail)
            raise RuntimeError(_failure_message(
                detail,
                f"仍有 {execution_summary['failed_reviews'] + execution_summary['skipped_reviews']} 条评论未成功分析",
                tail="断点已保留，不会用部分结果冒充完整报告，请调整模型后续跑",
            ))
        model_decision = _supervise_hermes_stage(job_id, options, "model_analysis", {
            "total_reviews": total_reviews,
            "completed_reviews": execution_summary["completed_reviews"],
            "total_batches": execution_summary["total_batches"],
            "completed_batches": execution_summary["completed_batches"],
            "failed_batches": execution_summary["failed_batches"],
            "skipped_batches": execution_summary["skipped_batches"],
            "coverage": round(coverage, 4),
        })
        if model_decision["action"] == "adjust_runtime":
            effective_concurrency = min(effective_concurrency, model_decision.get("concurrency") or effective_concurrency)
        partial_success = False
        current_metrics = dict((get_job(job_id) or {}).get("metrics", {}))
        _update(
            job_id, stage="aggregation", progress=78, processed=execution_summary["completed_reviews"], total=total_reviews,
            metrics={**current_metrics, **execution_summary, "partial_success": partial_success},
            message=(f"部分批次失败，已跳过 {execution_summary['failed_reviews'] + execution_summary['skipped_reviews']} 条评论并继续汇总" if partial_success else "正在归一化标签并汇总产品与竞品"),
        )
        result_json = directory / _DOWNLOADS["json"][0]
        summarize = [python, str(skill / "scripts" / "run_review_intelligence.py"), "summarize", "--run-dir", str(run_dir), "--product-asin", options.product_asin, "--output", str(result_json)]
        for asin in product_members: summarize += ["--product-member-asin", asin]
        for asin in competitor_members: summarize += ["--competitor-asin", asin]
        enrichment_dir = directory / "enrichment"
        keyword_data = enrichment_dir / "关键词数据.json"
        product_data = enrichment_dir / "商品数据.json"
        sales_data = enrichment_dir / "销量数据.json"
        if keyword_data.is_file():
            summarize += ["--keyword-data", str(keyword_data)]
        if product_data.is_file():
            summarize += ["--product-data", str(product_data)]
        if sales_data.is_file():
            summarize += ["--sales-data", str(sales_data)]
        _run(summarize)
        _update(job_id, stage="aggregation", progress=82,
                message="正在把细标签归并成五维母标签")
        label_map = enrichment_dir / "标签归一映射.json"
        consolidation_metrics = dict((get_job(job_id) or {}).get("metrics", {}))
        safe_consolidation = bool(consolidation_metrics.get("consolidation_safe_mode"))
        # 本地单卡同一时刻只能真跑一个请求：并发 >1 只会互相拖、更容易整类超时
        # （实测 5 类全灭就是这么来的）。因此本地模型固定单并发，只有远端兼容端点才允许并发。
        consolidation_concurrency = (
            1 if (safe_consolidation or model_transport != "openai-compatible") else min(3, effective_concurrency)
        )
        consolidation_timeout = _CONSOLIDATION_TIMEOUT_SECONDS
        consolidate = [python, str(skill / "scripts" / "consolidate_labels.py"), "--input", str(result_json), "--output", str(label_map), "--endpoint", model_endpoint, "--model", model_id, "--model-version", model_version, "--concurrency", str(consolidation_concurrency), "--timeout-seconds", str(consolidation_timeout), "--transport", model_transport]
        if safe_consolidation:
            consolidate += [
                "--taxonomy-chunk-size", str(int(consolidation_metrics.get("consolidation_taxonomy_chunk") or 30)),
                "--assignment-chunk-size", str(int(consolidation_metrics.get("consolidation_assignment_chunk") or 10)),
            ]
        if model_transport == "openai-compatible":
            consolidate += ["--api-key-env", model_api_key_env]
        if model_reasoning_effort:
            consolidate += ["--reasoning-effort", model_reasoning_effort]
        _raise_if_pause_requested(job_id)
        _run_label_consolidation_with_progress(
            consolidate, job_id, label_map.with_name(label_map.name + ".partial.json"), env_overrides=model_env,
        )
        _raise_if_pause_requested(job_id)
        _run([*summarize, "--label-map", str(label_map)])
        payload = json.loads(result_json.read_text(encoding="utf-8"))
        payload["编码统一"] = _unify_dimension_codes(payload)
        payload["未满足命名修正"] = _fix_unmet_label_names(payload)
        payload["母标签合并"] = {"merged_rows": _merge_rows_by_label(payload.get("aggregates") or [])}
        payload["细标签归并"] = _merge_aggregate_fine_labels(payload)
        payload["质量体检"] = _run_quality_checks(payload)
        _quality = payload["质量体检"]
        if _quality.get("issues"):
            logger.warning("评论分析质量体检 job=%s: %s", job_id, "；".join(_quality["issues"]))
        _update(
            job_id,
            metrics={**dict((get_job(job_id) or {}).get("metrics", {})), "quality_checks": _quality},
        )
        degraded_asins = list(((get_job(job_id) or {}).get("metrics", {}).get("mcp_degraded_asins") or []))
        if degraded_asins:
            payload["MCP抓取降级"] = degraded_asins
            payload.setdefault("来源", []).extend([
                [
                    "卖家精灵 MCP", "review", "",
                    f"{item.get('asin')}：{item.get('fetched', 0)} / {item.get('expected') or '未知'}条",
                    "部分数据" if item.get("fetched", 0) else "无数据",
                    f"第{item.get('empty_page')}页连续返回空数据；报表仅使用实际取得评论",
                ]
                for item in degraded_asins
            ])
        variant_data_path = directory / "enrichment" / "子体归属数据.json"
        if options.variant_mode == "separate_children" and variant_data_path.is_file():
            variant_data = json.loads(variant_data_path.read_text(encoding="utf-8"))
            # Enrich the finished report from the market-research ASIN map as
            # a post-analysis step. This keeps variant facts independent from
            # review text and guarantees every imported ASIN receives the
            # authoritative market attributes in the final report.
            market_conditions_path = enrichment_dir / "细分目标条件.json"
            if options.market_analysis_mode in {"market", "mixed"} and market_conditions_path.is_file():
                market_payload = json.loads(market_conditions_path.read_text(encoding="utf-8"))
                market_targets = market_payload.get("targets") or {}
                for row in variant_data.get("子体分类概览", []) or []:
                    asin_key = str(row.get("子ASIN") or "").upper()
                    target = market_targets.get(asin_key)
                    if not isinstance(target, dict):
                        continue
                    attrs = target.get("attributes") if isinstance(target.get("attributes"), dict) else target
                    row["市场调研变体属性"] = dict(attrs)
                    row["变体属性来源"] = "市场调研"
            payload["子体分类概览"] = variant_data.get("子体分类概览", [])
            payload["评论子体归属"] = variant_data.get("评论子体归属", [])
            payload["共同型号覆盖"] = variant_data.get("共同型号覆盖", [])
        analysis_model_counts = _completed_batch_model_counts(run_dir)
        label_map_payload = json.loads(label_map.read_text(encoding="utf-8"))
        consolidation_models = label_map_payload.get("model_by_type")
        if not isinstance(consolidation_models, dict):
            consolidation_models = {
                item_type: str(label_map_payload.get("model") or model_id)
                for item_type in ("pain_point", "persona", "scenario", "unmet_need", "selling_point")
            }
        payload["模型执行状态"] = {
            **execution_summary,
            "partial_success": partial_success,
            "error_summary": model_error[-500:] if partial_success else "",
            "评论分析模型": analysis_model_counts,
            "母标签归并模型": consolidation_models,
            "续跑是否切换模型": bool((get_job(job_id) or {}).get("metrics", {}).get("resume_model_changed")),
        }
        _update(job_id, stage="aggregation", progress=88,
                message="正在生成消费者画像与购买动机")
        # 消费者画像的时刻/地点/行为：把已有细标签归类提炼（只归类，不改统计）。
        # 人工 ASIN 与细分市场任务都需要，不再按市场模式跳过。
        try:
            _model_profile_dimension_mapping(job_id, directory, payload)
        except Exception as exc:  # noqa: BLE001 - 画像提炼失败不影响主流程
            _append_audit_event(job_id, "profile_dimension_step_failed", {"error": f"{type(exc).__name__}: {exc}"[:200]})
        profile_map_path = directory / "enrichment" / "画像维度_提炼.json"
        if profile_map_path.is_file():
            try:
                payload["画像维度_提炼"] = json.loads(profile_map_path.read_text(encoding="utf-8"))
            except Exception:  # noqa: BLE001 - 提炼数据坏了不影响主报告
                pass
        _update(job_id, stage="aggregation", progress=89,
                message="正在汇总所有数据表")
        summary = _build_summary(payload)
        _supervise_hermes_stage(job_id, options, "aggregation", {
            "scenario_count": len(payload.get("场景与人群") or []),
            "label_mapping_present": label_map.is_file(),
            "product_count": 1,
            "competitor_count": len(options.competitor_asins),
            "completed_reviews": execution_summary["completed_reviews"],
        })
        if options.source_mode in {"mcp", "mixed"}:
            if client is not None:
                request_count = client.request_count
            elif settings.sellersprite_mcp_url:
                request_count = int((directory / "mcp-request-count.txt").read_text(encoding="utf-8")) if (directory / "mcp-request-count.txt").is_file() else 0
            else:
                request_count = 0
            summary["mcp_usage"] = {"requests": request_count, "requests_per_minute": options.mcp_requests_per_minute, "page_size": REVIEW_PAGE_SIZE}
        # RAG 知识库自动入库（fail-soft：失败仅记日志，绝不阻断评论分析主流程）
        try:
            import logging as _logging
            from app.db.rag_session import SessionLocal as _rag_session_local
            from app.services.review_rag.bridge import ingest_from_raw_payload as _rag_ingest_payload
            _rag_db = _rag_session_local()
            try:
                _rag_ingest_payload(
                    _rag_db,
                    result_json,
                    job_id=job_id,
                    source_name="review-intelligence",
                    embed=True,
                    asin_fallback=options.product_asin or (options.competitor_asins[0] if options.competitor_asins else ""),
                    workspace_id=str((get_job(job_id) or {}).get("owner_id") or "") or None,
                )
            finally:
                _rag_db.close()
        except Exception as _rag_exc:  # noqa: BLE001
            _logging.getLogger("review_rag").warning(
                "RAG 知识库自动入库失败 job=%s: %s", job_id, _rag_exc)
        raw_review_count = len(json.loads(result_json.read_text(encoding="utf-8")).get("原始评论", []))
        payload["原始评论总数"] = raw_review_count
        payload["分析范围"] = dict((get_job(job_id) or {}).get("analysis_scope", {}))
        # 数据来源审计：汇总 RAG 入库统计 + 分析读取来源（供 FULL 全量性证明）
        try:
            _job_metrics = dict((get_job(job_id) or {}).get("metrics", {}))
            _rag_input_audit = _job_metrics.get("rag_review_input") or {}
            _rag_ingest_audit = {}
            _mcp_raw_dir = directory / "mcp-raw"
            if _mcp_raw_dir.is_dir():
                for _raw_f in _mcp_raw_dir.glob("*.json"):
                    try:
                        _raw_doc = json.loads(_raw_f.read_text(encoding="utf-8"))
                        _stats = _raw_doc.get("rag_stats") or {}
                        if _stats:
                            _rag_ingest_audit[str(_raw_doc.get("asin") or _raw_f.stem).upper()] = _stats
                    except Exception:  # noqa: BLE001
                        continue
            payload["数据来源审计"] = {
                "rag_ingest": _rag_ingest_audit,
                "analysis_input": _rag_input_audit,
                "source": "rag" if _rag_input_audit else "csv_fallback",
            }
        except Exception as _audit_exc:  # noqa: BLE001  审计失败不阻断
            import logging as _lg5
            _lg5.getLogger("review_rag").warning("数据来源审计组装失败 job=%s: %s", job_id, _audit_exc)
        payload["summary"] = summary
        display_fields_path = directory / "enrichment" / "变体属性_规范.json"
        if display_fields_path.is_file() and not market_mode:
            # 报表展示专用的规范属性（不参与归属匹配）；缺失时报告自动回退原口径。
            try:
                payload["变体属性_规范"] = json.loads(display_fields_path.read_text(encoding="utf-8"))
            except Exception:  # noqa: BLE001 - 展示数据坏了不影响主报告
                pass
        _write_json(result_json, payload)
        summary["kpis"]["raw_reviews"] = raw_review_count
        _update(job_id, stage="reporting", progress=92, message="正在生成中文工作簿和总结文档")
        _raise_if_pause_requested(job_id)
        report = directory / _DOWNLOADS["report_xlsx"][0]
        if settings.review_intelligence_node_modules:
            _run([settings.review_intelligence_node, str(skill / "scripts" / "build_chinese_report.mjs"), "--input", str(result_json), "--output", str(report), "--render-dir", str(directory / "previews"), "--node-modules", settings.review_intelligence_node_modules])
            _drop_inspect_dump(report)
            raw_report = directory / _DOWNLOADS["raw_xlsx"][0]
            _run([settings.review_intelligence_node, str(skill / "scripts" / "build_raw_reviews.mjs"), "--input", str(result_json), "--output", str(raw_report), "--preview", str(directory / "previews" / "评论原始数据.png"), "--node-modules", settings.review_intelligence_node_modules])
            _drop_inspect_dump(raw_report)
        markdown = directory / _DOWNLOADS["markdown"][0]
        _run([python, str(skill / "scripts" / "build_markdown.py"), "--input", str(result_json), "--output", str(markdown)])
        downloads = {kind: f"/api/v1/review-intelligence/jobs/{job_id}/downloads/{kind}" for kind, (name, _) in _DOWNLOADS.items() if (directory / name).is_file() and kind not in _HIDDEN_DOWNLOADS}
        _supervise_hermes_stage(job_id, options, "report_generation", {
            "report_xlsx": (directory / _DOWNLOADS["report_xlsx"][0]).is_file(),
            "raw_xlsx": (directory / _DOWNLOADS["raw_xlsx"][0]).is_file(),
            "markdown": markdown.is_file(),
            "structured_json": result_json.is_file(),
            "download_count": len(downloads),
        })
        _supervise_hermes_stage(job_id, options, "final_quality_gate", {
            "coverage": round(coverage, 4),
            "incomplete_batches": incomplete_batches,
            "completed_reviews": execution_summary["completed_reviews"],
            "expected_reviews": total_reviews,
            "download_count": len(downloads),
            "has_summary": bool(summary),
        })
        final_metrics = dict((get_job(job_id) or {}).get("metrics", {}))
        final_metrics.update({**execution_summary, "running_batches": 0, "analyzed_reviews": execution_summary["completed_reviews"], "partial_success": partial_success})
        # P0: 真实元数据填充
        current_job = get_job(job_id) or {}
        current_scope = dict(current_job.get("analysis_scope", {}))
        current_scope["cache_hit_count"] = int(final_metrics.get("xydc_cache_hits") or 0)
        current_scope["new_fetch_count"] = int(final_metrics.get("xydc_requests") or 0)
        current_scope["excluded_count"] = int(final_metrics.get("excluded_asins") or 0)
        current_scope["actual_asin_count"] = int(final_metrics.get("resolved_asins") or 0)
        final_message = f"部分成功：已分析 {execution_summary['completed_reviews']} / {total_reviews} 条，失败评论已跳过，可下载结果" if partial_success else "分析完成，可查看摘要并下载结果"
        _update(job_id, status="completed", stage="completed_partial" if partial_success else "completed", progress=100, processed=execution_summary["completed_reviews"], total=total_reviews, metrics=final_metrics, analysis_scope=current_scope, message=final_message, summary=summary, downloads=downloads)
        _archive_job_now(job_id, directory)
    except JobPausedError:
        current = get_job(job_id) or {}
        metrics = dict(current.get("metrics", {}))
        metrics["running_batches"] = 0
        metrics["pause_from_stage"] = current.get("stage", "")
        _update(
            job_id, status="paused", stage="paused", metrics=metrics,
            message="任务已暂停，缓存与断点已保留，可选择模型后继续", error=None,
        )
    except JobAbandonedError:
        current = get_job(job_id) or {}
        if current.get("status") != "abandoned":
            metrics = dict(current.get("metrics", {}))
            metrics["running_batches"] = 0
            _update(
                job_id, status="abandoned", stage="abandoned", metrics=metrics,
                message="任务已放弃，缓存与日志保留，但任务不可续跑", error=None,
            )
    except Exception as exc:
        current = get_job(job_id) or {}
        if current.get("status") == "abandoned":
            return
        metrics = dict(current.get("metrics", {}))
        metrics["failure_stage"] = current.get("stage", "")
        metrics["running_batches"] = 0
        _update(job_id, status="failed", stage="failed", metrics=metrics, message="分析失败", error=_safe_error_message(exc))


def resolve_download(job_id: str, kind: str) -> tuple[Path | None, str, str]:
    if kind not in _DOWNLOADS:
        return None, "", ""
    filename, media_type = _DOWNLOADS[kind]
    path = _job_dir(job_id) / filename
    return (path if path.is_file() else None), filename, media_type


def _question_requests_variant_context(question: str, catalog: list[dict[str, Any]]) -> bool:
    """依据问题和任务自身的属性名/属性值判断是否需要检索变体目录。"""
    normalized = str(question or "").strip().lower()
    if any(term in normalized for term in ("子体", "父体", "子asin", "父asin", "asin", "变体", "型号", "款式", "规格", "属性", "选项", "有哪些")):
        return True
    task_terms: set[str] = set()
    for row in catalog:
        for attr in row.get("动态筛选属性") or []:
            if not isinstance(attr, dict):
                continue
            for value in (attr.get("字段"), attr.get("值")):
                term = str(value or "").strip().lower()
                if len(term) >= 2:
                    task_terms.add(term)
    return any(term in normalized for term in task_terms)


def _normalize_variant_search_text(value: str) -> str:
    text = str(value or "").lower()
    generic_aliases = {
        "黑色": " black ", "白色": " white ", "红色": " red ", "蓝色": " blue ",
        "绿色": " green ", "黄色": " yellow ", "银色": " silver ", "金色": " gold ",
        "灰色": " gray ", "粉色": " pink ", "紫色": " purple ", "棕色": " brown ",
        "橙色": " orange ", "透明": " clear ",
    }
    for source, canonical in generic_aliases.items():
        text = text.replace(source, canonical)
    text = re.sub(r"([a-z0-9]+)型", r" \1 ", text)
    return re.sub(r"[^a-z0-9./\u4e00-\u9fff]+", " ", text).strip()


def _select_variant_rows(catalog: list[dict[str, Any]], question: str) -> tuple[list[dict[str, Any]], list[str]]:
    """用任务目录中真实出现的值确定性筛选变体，模型只解释筛选结果。"""
    searchable_rows: list[tuple[dict[str, Any], str]] = []
    for row in catalog:
        searchable = " ".join([
            str(row.get("型号显示名") or ""), str(row.get("标准型号键") or ""),
            " ".join(f"{value.get('字段', '')} {value.get('值', '')}" for value in (row.get("动态筛选属性") or []) if isinstance(value, dict)),
        ])
        searchable_rows.append((row, _normalize_variant_search_text(searchable)))
    normalized_question = _normalize_variant_search_text(question)
    raw_question = str(question).lower()
    dimension_ranges = [
        (float(left), float(right))
        for left, right in re.findall(r"(\d+(?:\.\d+)?)\s*(?:到|至|[-~～])\s*(\d+(?:\.\d+)?)\s*(?:寸|英寸|in\b|inch)", raw_question)
    ]
    range_numbers = {f"{number:g}" for pair in dimension_ranges for number in pair}
    dimension_numbers = set() if dimension_ranges else set(re.findall(r"(\d+(?:\.\d+)?)\s*(?:寸|英寸|in\b|inch)", raw_question))
    query_tokens = list(_chat_search_terms(normalized_question))
    query_tokens.extend(re.findall(r"(?<![a-z0-9])[a-z0-9]+(?:[./-][a-z0-9]+)*(?![a-z0-9])", normalized_question))
    query_tokens = [token for token in query_tokens if token not in {"asin", "vs"}]
    ordinary_criteria = list(dict.fromkeys(
        token for token in query_tokens
        if token not in dimension_numbers and token not in range_numbers
        and any(token in searchable.split() or token in searchable.replace(" ", "") for _, searchable in searchable_rows)
    ))
    excluded: set[str] = set()
    for marker in re.finditer(r"(?:排除|去掉|不要|不含)", normalized_question):
        tail = normalized_question[marker.end():marker.end() + 32]
        candidates = [(tail.find(token), token) for token in ordinary_criteria if tail.find(token) >= 0]
        if candidates:
            excluded.add(min(candidates)[1])
    alternatives: list[set[str]] = []
    for marker in re.finditer(r"(?:或者|或)", normalized_question):
        before, after = normalized_question[:marker.start()], normalized_question[marker.end():]
        left = [(before.rfind(token), token) for token in ordinary_criteria if before.rfind(token) >= 0]
        right = [(after.find(token), token) for token in ordinary_criteria if after.find(token) >= 0]
        if left and right:
            pair = {max(left)[1], min(right)[1]}
            if not pair & excluded:
                alternatives.append(pair)
    alternative_tokens = set().union(*alternatives) if alternatives else set()
    required = [token for token in ordinary_criteria if token not in excluded and token not in alternative_tokens]
    criteria = required + [f"({'|'.join(sorted(group))})" for group in alternatives]
    criteria.extend(f"排除={token}" for token in sorted(excluded))
    criteria.extend(f"尺寸={number}" for number in sorted(dimension_numbers))
    criteria.extend(f"尺寸={min(left, right):g}-{max(left, right):g}" for left, right in dimension_ranges)
    if not criteria:
        return catalog, []
    matched: list[dict[str, Any]] = []
    for row, searchable in searchable_rows:
        contains = lambda token: token in searchable.split() or token in searchable.replace(" ", "")
        ordinary_match = all(contains(token) for token in required) and all(any(contains(token) for token in group) for group in alternatives) and not any(contains(token) for token in excluded)
        attrs = [value for value in (row.get("动态筛选属性") or []) if isinstance(value, dict)]
        dimension_match = all(
            any(
                re.search(rf"(?<![0-9./]){re.escape(number)}(?![0-9.])", _normalize_variant_search_text(str(attr.get("值") or "")))
                and (
                    "尺寸" in str(attr.get("字段") or "")
                    or re.search(r"(?:寸|英寸|\bin\b|inch)", _normalize_variant_search_text(str(attr.get("值") or "")))
                )
                for attr in attrs
            )
            for number in dimension_numbers
        )
        range_match = all(
            any(
                min(left, right) <= number <= max(left, right)
                for attr in attrs
                if (
                    "尺寸" in str(attr.get("字段") or "")
                    or re.search(r"(?:寸|英寸|\bin\b|inch)", _normalize_variant_search_text(str(attr.get("值") or "")))
                )
                for number in [
                    float(match.group(1))
                    for match in [re.search(r"(?<![0-9./])(\d+(?:\.\d+)?)(?![0-9.])", _normalize_variant_search_text(str(attr.get("值") or "")))]
                    if match
                ]
            )
            for left, right in dimension_ranges
        )
        if ordinary_match and dimension_match and range_match:
            matched.append(row)
    return matched, criteria


def _variant_context_lines(catalog: list[dict[str, Any]], *, total_catalog: int | None = None, criteria: list[str] | None = None) -> list[str]:
    """把数据源返回的动态属性整理成紧凑目录，不预设具体品类字段。"""
    if not catalog:
        return []
    total = total_catalog if total_catalog is not None else len(catalog)
    if criteria:
        lines = [f"动态属性确定性筛选：已检查 {total}/{total} 个子体；条件={' + '.join(criteria)}；匹配 {len(catalog)} 个。以下为全部匹配结果："]
    else:
        lines = [f"父/子体与动态属性完整目录：已提供 {len(catalog)}/{total} 个子体；属性来自当前任务数据："]
    for row in catalog[:80]:
        parent = str(row.get("父体ASIN") or row.get("parent_asin") or "").strip()
        child = str(row.get("子ASIN") or row.get("asin") or "").strip()
        display = str(row.get("型号显示名") or row.get("标准型号键") or "").strip()
        attrs = []
        for attr in row.get("动态筛选属性") or []:
            if not isinstance(attr, dict):
                continue
            name = str(attr.get("字段") or "").strip()
            value = str(attr.get("值") or "").strip()
            if name and value:
                attrs.append(f"{name}={value}")
        identity = f"父体 {parent or '未提供'}；子体 {child or '未提供'}"
        details = "、".join(attrs) or display[:240]
        lines.append(f"  - {identity}" + (f"；{details}" if details else "；动态属性未提供"))
    if len(catalog) > 80:
        lines.append(f"  - 其余 {len(catalog) - 80} 个子体未注入；回答时须说明目录已截取，不得猜测。")
    return lines


def _chat_search_terms(question: str) -> set[str]:
    """生成适合中文细问检索的短语，避免把整句中文当成一个无法命中的词。"""
    text = str(question or "").lower()
    terms = {word for word in re.findall(r"[a-z0-9][a-z0-9./\-]{1,}", text)}
    stop = {"什么", "哪些", "怎么", "是否", "这个", "那个", "产品", "评论", "问题", "用户", "可以", "容易", "有没有", "怎么样"}
    for run in re.findall(r"[\u4e00-\u9fff]{2,}", text):
        if run not in stop and len(run) <= 8:
            terms.add(run)
        for size in (2, 3, 4):
            for index in range(max(0, len(run) - size + 1)):
                token = run[index:index + size]
                if token not in stop:
                    terms.add(token)
    return terms


def _aggregate_search_score(item: dict[str, Any], terms: set[str]) -> int:
    fine = " ".join(
        str(row.get("fine_label_zh") or row.get("fine_label_en") or "")
        for row in (item.get("fine_labels") or []) if isinstance(row, dict)
    )
    corpus = " ".join([
        str(item.get("canonical_zh") or ""), str(item.get("canonical_en") or ""), fine,
        " ".join(str(value) for value in (item.get("evidence_samples") or [])),
    ]).lower()
    return sum(min(4, len(term)) for term in terms if term and term in corpus)


def _chat_retrieval_limits(question: str, *, has_specific_matches: bool = False) -> tuple[int, int]:
    """根据问题粒度动态控制候选数量和上下文长度，不按产品品类写死。"""
    text = str(question or "")
    exhaustive = any(term in text for term in ("全部", "所有", "完整", "逐个", "分别", "清单", "列表"))
    comparative = any(term in text for term in ("对比", "比较", "差异", "竞品", "分别"))
    if exhaustive:
        return 20, 28000
    if comparative:
        return 10, 22000
    if has_specific_matches:
        return 6, 16000
    return 5, 14000


def _overall_aggregate_lines(data: dict[str, Any], *, top_per_type: int = 8) -> list[str]:
    """跨全部 ASIN 合并的「整体」口径摘要。

    本任务不区分产品与竞品。若只按单条记录的提及数排序，回答会集中在评论量最大的
    那一两个 ASIN（实测问“最常见的痛点”只答竞品），所以这里先把全部 ASIN 合并成
    整体口径，供模型优先引用。
    """
    rows = [row for row in (data.get("aggregates") or []) if isinstance(row, dict)]
    if not rows:
        return []
    review_total = data.get("评论总数")
    if not isinstance(review_total, (int, float)) or review_total <= 0:
        totals = [float(row.get("review_total") or 0) for row in rows]
        review_total = max(totals) if totals else 0
    if not review_total:
        return []
    groups: dict[tuple[str, str], dict[str, Any]] = {}
    asins_by_label: dict[tuple[str, str], set[str]] = {}
    for row in rows:
        label = str(row.get("canonical_zh") or row.get("canonical_en") or "").strip()
        typ = str(row.get("type_zh") or row.get("type") or "其他")
        if not label:
            continue
        key = (typ, label)
        bucket = groups.setdefault(key, {"count": 0.0, "fines": {}, "dim": row.get("dimension_name") or "", "type": str(row.get("type") or "")})
        bucket["count"] += float(row.get("mention_count") or 0)
        for fine in row.get("fine_labels") or []:
            if isinstance(fine, dict) and fine.get("fine_label_zh"):
                name = str(fine["fine_label_zh"])
                bucket["fines"][name] = bucket["fines"].get(name, 0) + float(fine.get("mention_count") or 0)
        if row.get("asin"):
            asins_by_label.setdefault(key, set()).add(str(row["asin"]).upper())
    if not groups:
        return []
    lines = [f"整体口径（全部 ASIN 合并，共 {int(review_total)} 条评论；本任务不区分产品与竞品）："]
    by_type: dict[str, list[tuple[str, dict[str, Any]]]] = {}
    for (typ, label), bucket in groups.items():
        by_type.setdefault(typ, []).append((label, bucket))
    order = ["痛点", "卖点", "未满足需求", "场景", "人群"]
    for typ in sorted(by_type, key=lambda item: (order.index(item) if item in order else 99, item)):
        lines.append(f"  【{typ}】")
        for label, bucket in sorted(by_type[typ], key=lambda item: item[1]["count"], reverse=True)[:top_per_type]:
            rate = bucket["count"] / review_total
            fines = "、".join(list(bucket["fines"])[:8])
            lines.append(
                f"    - {label}：提及 {int(bucket['count'])}/{int(review_total)}（率 {rate:.1%}）"
                f"；覆盖 ASIN {len(asins_by_label.get((typ, label), ()))} 个；细标签={fines or '未提供'}"
            )
    return lines


def _chat_context(job_dir: Path, question: str = "") -> str:
    """按用户问题检索结构化统计和证据；Markdown 仅在 JSON 缺失时降级使用。"""
    parts: list[str] = []
    result_path = job_dir / "评论分析结构化结果.json"
    structured_loaded = False
    if result_path.is_file():
        try:
            data = json.loads(result_path.read_text(encoding="utf-8"))
        except Exception:
            data = None
        if isinstance(data, dict):
            structured_loaded = True
            lines: list[str] = []
            lines.append(f"产品ASIN：{data.get('产品ASIN', '')}")
            members = data.get("产品成员ASIN") or []
            competitors = data.get("竞品ASIN") or []
            if members:
                lines.append(f"产品成员子体 {len(members)} 个：{', '.join(str(x) for x in members[:14])}")
            if competitors:
                lines.append(f"竞品 {len(competitors)} 个：{', '.join(str(x) for x in competitors[:16])}")
            if data.get("评论总数") is not None:
                lines.append(f"评论总数：{data['评论总数']}")
            funnel = data.get("评论漏斗") or {}
            if isinstance(funnel, dict) and funnel:
                lines.append("评论漏斗：" + " → ".join(f"{k}={v}" for k, v in funnel.items()))
            lines.extend(_overall_aggregate_lines(data))
            catalog = [row for row in (data.get("子体分类概览") or []) if isinstance(row, dict) and str(row.get("子ASIN") or "") not in {"", "未归属"}]
            variant_scope: dict[str, tuple[str, str]] = {}
            for row in catalog:
                child = str(row.get("子ASIN") or row.get("asin") or "").strip().upper()
                if child:
                    variant_scope[child] = (
                        str(row.get("父体ASIN") or row.get("parent_asin") or "").strip(),
                        str(row.get("型号显示名") or row.get("标准型号键") or "").strip(),
                    )
            deterministic_variant_asins: set[str] = set()
            if _question_requests_variant_context(question, catalog):
                scoped_catalog = catalog
                selected_variants, variant_criteria = _select_variant_rows(scoped_catalog, question)
                if variant_criteria:
                    deterministic_variant_asins = {str(row.get("子ASIN") or "").upper() for row in selected_variants if row.get("子ASIN")}
                lines.extend(_variant_context_lines(selected_variants, total_catalog=len(scoped_catalog), criteria=variant_criteria))
            search_terms = _chat_search_terms(question)
            variant_scores: dict[str, int] = {}
            question_lower = question.lower()
            for row in catalog:
                child = str(row.get("子ASIN") or row.get("asin") or "").upper().strip()
                searchable = " ".join([
                    str(row.get("型号显示名") or ""), str(row.get("标准型号键") or ""),
                    " ".join(f"{value.get('字段', '')} {value.get('值', '')}" for value in (row.get("动态筛选属性") or []) if isinstance(value, dict)),
                ]).lower()
                score = sum(min(5, len(term)) for term in search_terms if len(term) >= 2 and term in searchable)
                if child.lower() in question_lower:
                    score += 20
                if child and score:
                    variant_scores[child] = score
            best_variant_score = max(variant_scores.values(), default=0)
            matched_asins = deterministic_variant_asins or {asin for asin, score in variant_scores.items() if score == best_variant_score}
            wanted_types: set[str] = set()
            intent_rules = {
                "pain_point": ("痛点", "差评", "缺陷", "失败", "问题"),
                "selling_point": ("卖点", "爽点", "好评", "优势", "喜欢"),
                "unmet_need": ("痒点", "未满足", "需求", "改进", "希望"),
                "scenario": ("场景", "用途", "使用", "地点", "对象"),
                "persona": ("人群", "用户", "画像", "受众", "购买者"),
            }
            for item_type, terms in intent_rules.items():
                if any(term in question for term in terms):
                    wanted_types.add(item_type)
            by_type: dict[str, list[dict[str, Any]]] = defaultdict(list)
            for item in data.get("aggregates") or []:
                if not isinstance(item, dict):
                    continue
                if wanted_types and str(item.get("type") or "") not in wanted_types:
                    continue
                if matched_asins and str(item.get("asin") or "").upper() not in matched_asins:
                    continue
                label = item.get("canonical_zh") or item.get("canonical_en") or ""
                if label:
                    item = dict(item)
                    item["_query_score"] = _aggregate_search_score(item, search_terms)
                    by_type[str(item.get("type_zh") or item.get("type") or "其他")].append(item)
            has_specific_matches = any(
                int(row.get("_query_score") or 0) > 0
                for rows in by_type.values()
                for row in rows
            )
            row_limit, context_limit = _chat_retrieval_limits(question, has_specific_matches=has_specific_matches)
            for typ, rows in by_type.items():
                has_query_matches = any(int(row.get("_query_score") or 0) > 0 for row in rows)
                candidates = [row for row in rows if int(row.get("_query_score") or 0) > 0] if has_query_matches else rows
                top = sorted(candidates, key=lambda r: (int(r.get("_query_score") or 0), float(r.get("mention_count") or 0)), reverse=True)[:row_limit]
                lines.append(f"{typ} 相关结果（按问题动态取前{row_limit}项）：")
                for item in top:
                    label = item.get("canonical_zh") or item.get("canonical_en") or ""
                    count = item.get("mention_count") or 0
                    rate = item.get("mention_rate") or 0
                    asin = str(item.get("asin") or "未标注ASIN")
                    denominator = item.get("review_total")
                    parent, variant = variant_scope.get(asin.upper(), ("", ""))
                    dim = item.get("dimension_name") or ""
                    conf = item.get("confidence") or ""
                    evidence = item.get("evidence_review_keys") or []
                    ev = f"；证据 {len(evidence)} 条（如 {evidence[0]}）" if evidence else ""
                    base = f"{count}/{denominator}" if denominator not in (None, "") else f"{count}/分母未提供"
                    scope = f"父体={parent or '未提供'}；型号={variant or '未提供'}"
                    consistency = ""
                    if isinstance(denominator, (int, float)) and denominator > 0 and isinstance(rate, (int, float)):
                        calculated_rate = float(count) / float(denominator)
                        if abs(calculated_rate - float(rate)) > 0.001:
                            consistency = f"；口径校验异常（按分母应为 {calculated_rate:.1%}）"
                    direction = "负面问题，提及率越高通常表示风险越高" if item.get("type") in {"pain_point", "unmet_need"} else "正向卖点，提及率越高通常表示认可越多" if item.get("type") == "selling_point" else "频率指标，不代表好坏"
                    fine_labels = "、".join(str(row.get("fine_label_zh") or row.get("fine_label_en") or "") for row in (item.get("fine_labels") or [])[:6] if isinstance(row, dict))
                    fine_text = f"；细标签={fine_labels}" if fine_labels else ""
                    lines.append(f"  - [{asin}；{scope}] {label}：提及 {base}（率 {rate:.1%}）｜{direction}｜{dim}｜{conf}{fine_text}{ev}{consistency}")
            dims = data.get("dimension_summary") or []
            if dims and (not wanted_types or any(term in question for term in ("16维", "15维", "维度", "分类"))):
                lines.append("16维汇总：")
                for item in dims[:14]:
                    if not isinstance(item, dict):
                        continue
                    name = item.get("dimension_name") or item.get("dimension_code") or ""
                    count = item.get("unique_review_count") or item.get("unique_review") or ""
                    if name:
                        lines.append(f"  - {name}：{count} 条")
            comp = data.get("comparison") or []
            if comp and (not wanted_types or any(term in question for term in ("竞品", "对比", "差异"))):
                lines.append("产品/竞品对比：")
                for item in comp[:20]:
                    if not isinstance(item, dict):
                        continue
                    label = item.get("canonical_zh") or item.get("canonical_en") or ""
                    direction = item.get("direction") or ""
                    diff = item.get("difference")
                    if label:
                        diff_text = f"{diff:+.2%}" if isinstance(diff, (int, float)) else ""
                        lines.append(f"  - {label}：产品 {item.get('product_rate'):.2%} vs 竞品均 {item.get('competitor_average_rate'):.2%}（{direction}{diff_text}）")
            structured_context = "\n".join(lines)
            parts.append("【结构化摘要】\n" + structured_context[:context_limit])
    if not structured_loaded:
        summary_path = job_dir / "评论分析总结.md"
        if summary_path.is_file():
            text = summary_path.read_text(encoding="utf-8", errors="replace")
            parts.append("【降级文本摘要（结构化结果不可用，数值须标注待确认）】\n" + text[:5000])
    alex = _alex_qa_context(job_dir, question)
    if alex:
        parts.append("【Alex 问答（购买前消费者提问，来源独立于评论）】\n" + alex)
    return "\n\n".join(parts)


# ---------------------------------------------------------------------------
# Alex 问答数据：解析、存储、摘要、上下文融合
# ---------------------------------------------------------------------------

_ALEX_HEADER_ALIASES: dict[str, tuple[str, ...]] = {
    'qa_id': ('问题编号', '编号', 'qaid', '问题id', '问题序号'),
    'parent_asin': ('父asin', '父级asin', '父体asin', '父asin编号', 'parentasin'),
    'asin': ('子asin', 'asin', '子体asin', '产品asin', '成员asin'),
    'question': ('消费者问题', '客户问题', '问题', '问题内容', '用户问题', 'question', '消费者提问', '买家问题', '提问'),
    'answer': ('回答', '回答内容', 'answer', 'alex回答', 'ai回答', '卖家精灵回答', '回复内容'),
    'source': ('数据来源', '来源', 'source', '问答来源'),
    'fetched_at': ('获取时间', '时间', '日期', '采集时间', '提问时间'),
    'model': ('产品型号', '型号', 'model', '变体型号'),
    'evidence_status': ('证据状态', '验证状态', '状态', 'evidence', '交叉验证状态'),
}


def _normalize_header(value: Any) -> str:
    return re.sub(r'[\s_\-（）()]', '', str(value or '').strip().lower())


def _match_alex_column(header_raw: str) -> str | None:
    key = _normalize_header(header_raw)
    for field, aliases in _ALEX_HEADER_ALIASES.items():
        if key in {_normalize_header(a) for a in aliases}:
            return field
    return None


def _build_alex_mapping(headers: list[str]) -> dict[str, int] | None:
    mapping: dict[str, int] = {}
    for idx, header in enumerate(headers):
        field = _match_alex_column(header)
        if field and field not in mapping:
            mapping[field] = idx
    return mapping


def _coalesce_bilingual(rows: list[list[Any]]) -> list[list[Any]]:
    """合并「原文/翻译」两行一组的问题：翻译行优先，原文行内容作为兜底。"""
    if len(rows) < 2:
        return rows
    first_col = [str((r[0] if r else '')).strip() for r in rows[1:]]
    tags = ('原文', '翻译', 'original', 'translation', 'raw', '原text', '翻译text')
    if not any(v.lower() in tags for v in first_col):
        return rows
    mapping = _build_alex_mapping(rows[0])
    q_idx = mapping.get('question')
    if q_idx is None:
        return rows
    out: list[list[Any]] = [rows[0]]
    pending: list[Any] | None = None
    for row in rows[1:]:
        tag = str((row[0] if row else '')).strip().lower()
        if tag in ('原文', 'original', 'raw', '原text'):
            pending = list(row)
        elif tag in ('翻译', 'translation', '翻译text'):
            if pending is not None:
                merged = list(row)
                for idx in (q_idx, mapping.get('answer'), mapping.get('model')):
                    if idx is None or idx >= len(merged) or idx >= len(pending):
                        continue
                    if not str(merged[idx] or '').strip() and str(pending[idx] or '').strip():
                        merged[idx] = pending[idx]
                out.append(merged)
                pending = None
            else:
                out.append(list(row))
        else:
            if pending is not None:
                out.append(pending)
                pending = None
            out.append(list(row))
    if pending is not None:
        out.append(pending)
    return out


def parse_alex_qa_rows(rows: list[list[Any]], source: str) -> list[dict[str, Any]]:
    """按 Alex 问答标准字段解析二维行数据（首行为表头）。"""
    rows = _coalesce_bilingual(rows)
    if not rows or len(rows) < 2:
        raise ValueError('文件为空或只有表头，没有问答数据行')
    headers = [str(h) for h in rows[0]]
    mapping = _build_alex_mapping(headers)
    if not mapping or 'question' not in mapping:
        raise ValueError('未识别到必填列「问题」，请确保表头包含：消费者问题/问题/Question 等字段')
    records: list[dict[str, Any]] = []
    for line_no, row in enumerate(rows[1:], start=2):
        if not any(str(c).strip() for c in row):
            continue
        def cell(field: str) -> str:
            idx = mapping.get(field)
            if idx is None or idx >= len(row):
                return ''
            value = row[idx]
            return str(value).strip() if value is not None else ''
        question = cell('question')
        if not question:
            continue
        record: dict[str, Any] = {'question': question}
        for field in ('qa_id', 'parent_asin', 'asin', 'answer', 'source', 'fetched_at', 'model', 'evidence_status'):
            value = cell(field)
            if value:
                record[field] = value
        if record.get('asin') and record['asin'].upper() != record['asin']:
            record['asin'] = record['asin'].upper()
        if record.get('parent_asin') and record['parent_asin'].upper() != record['parent_asin']:
            record['parent_asin'] = record['parent_asin'].upper()
        record.setdefault('source', source)
        records.append(record)
    if not records:
        raise ValueError('未能从文件中解析出有效问答数据（问题列为空）')
    return records


def parse_alex_qa_bytes(filename: str, data: bytes) -> list[dict[str, Any]]:
    if len(data) > 50 * 1024 * 1024:
        raise ValueError('文件超过 50MB 上限，请拆分后上传')
    ext = filename.lower().rsplit('.', 1)[-1] if '.' in filename else ''
    if ext in ('xlsx', 'xls'):
        import openpyxl
        try:
            wb = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
            sheet = wb.active
            rows = [[c.value for c in row] for row in sheet.iter_rows()]
            wb.close()
        except Exception as exc:
            raise ValueError(f'Excel 文件解析失败：{exc}') from exc
        source = 'Rufus' if 'rufus' in filename.lower() else 'Alex' if 'alex' in filename.lower() else '问答文件'
        return parse_alex_qa_rows(rows, source)
    # csv / txt / 其他文本类：先按 UTF-8（带 BOM 兼容），失败再按 GB18030
    if ext in ('csv', 'txt') or ext not in ('xlsx', 'xls'):
        for encoding in ('utf-8-sig', 'gb18030'):
            try:
                text = data.decode(encoding)
                break
            except UnicodeDecodeError:
                text = None
        if text is None:
            raise ValueError('文件编码无法识别（支持 UTF-8 / GB18030）')
        lines = text.splitlines()
        if lines and '\t' in lines[0]:
            reader = csv.reader(lines, delimiter='\t')
        else:
            reader = csv.reader(lines)
        rows = [[c for c in row] for row in reader]
        try:
            source = 'Rufus' if 'rufus' in filename.lower() else 'Alex' if 'alex' in filename.lower() else '问答文件'
            return parse_alex_qa_rows(rows, source)
        except ValueError as exc:
            if ext not in ('csv', 'txt'):
                raise ValueError('文件不是可识别的表格文本（支持 .xlsx/.xls/.csv/.txt，表头需含「问题」列）') from exc
            raise
    raise ValueError('仅支持 .xlsx / .xls / .csv / .txt 文件')


_CHAT_Q_RE = re.compile(r'^\s*(?:Q|问|问题|买家|用户|消费者)\s*[:：]\s*(.+)$', re.IGNORECASE)
_CHAT_A_RE = re.compile(r'^\s*(?:A|答|回答|卖家|Alex)\s*[:：]\s*(.*)$', re.IGNORECASE)
_QA_BLOCK_RE = re.compile(r'^\s*(?:customer\s*question|question|买家问题|买家提问|消费者问题)\s*:?\s*$', re.IGNORECASE)
_MARKDOWN_HEADING_RE = re.compile(r'^\s*(#{1,6})\s+(.+?)\s*$')
_MARKDOWN_TABLE_SEPARATOR_RE = re.compile(r'^\s*\|?(?:\s*:?-{2,}:?\s*\|){2,}')


def _parse_chat_records(lines: list[str]) -> list[dict[str, Any]] | None:
    """解析聊天记录格式：Q:/A:、问:/答: 等前缀行。

    A 后的普通行属于同一回答，不能因为问题很短就丢弃长回答；空的 A:
    允许下一行继续补全，最终统一校验，避免写入空 answer。
    """
    records: list[dict[str, Any]] = []
    cur: dict[str, Any] | None = None
    for line in lines:
        mq = _CHAT_Q_RE.match(line)
        if mq:
            cur = {'question': mq.group(1).strip()}
            records.append(cur)
            continue
        ma = _CHAT_A_RE.match(line)
        if ma and cur is not None:
            value = ma.group(1).strip()
            cur['answer'] = value
            cur['_answer_started'] = True
            continue
        if cur is not None and cur.get('_answer_started'):
            value = line.strip()
            if value:
                cur['answer'] = f"{cur.get('answer', '').strip()}\n{value}".strip()
    for record in records:
        record.pop('_answer_started', None)
    records = [r for r in records if r.get('question')]
    return records or None


def _parse_mixed_text(lines: list[str]) -> list[dict[str, Any]] | None:
    """解析混合文本：`Customer question` 问答块 + 前置自然语言总结段落。"""
    block_idx = -1
    for i, line in enumerate(lines):
        if _QA_BLOCK_RE.match(line):
            block_idx = i
            break
    if block_idx < 0:
        return None
    records: list[dict[str, Any]] = []
    intro = [l.strip() for l in lines[:block_idx] if l.strip()]
    if intro:
        text = '\n'.join(intro)
        head = intro[0].strip()
        # 对重复问题去重，相同问题只保留一次
        existing_q = [r["question"] for r in records]
        if f'（购买前关注总结）{head}' not in existing_q:
            records.append({'question': f'（购买前关注总结）{head}', 'answer': text})
    cur: dict[str, Any] | None = None
    for line in lines[block_idx:]:
        if _QA_BLOCK_RE.match(line):
            if cur and cur.get('question'):
                records.append(cur)
            cur = {'question': '', 'answer': []}
            continue
        if cur is not None:
            if not cur.get('question'):
                cur['question'] = line.strip()
            else:
                cur['answer'].append(line.strip())
    if cur and cur.get('question'):
        records.append(cur)
    for rec in records:
        if isinstance(rec.get('answer'), list):
            rec['answer'] = ' '.join(str(x) for x in rec['answer'] if str(x).strip())
    return records


def _clean_research_heading(value: str) -> str:
    text = html.unescape(str(value or ""))
    text = re.sub(r'\*{1,3}|_{1,3}', '', text)
    return re.sub(r'\s+', ' ', text).strip(' #\\')


def _parse_research_material(lines: list[str]) -> list[dict[str, Any]] | None:
    """解析标题、Markdown 表格和结论组成的调研材料，不伪装成原始消费者问答。"""
    headings = [(idx, match) for idx, line in enumerate(lines) if (match := _MARKDOWN_HEADING_RE.match(line))]
    has_table = any(_MARKDOWN_TABLE_SEPARATOR_RE.match(line) for line in lines)
    if not headings or (not has_table and len(headings) < 2):
        return None
    root_title = _clean_research_heading(headings[0][1].group(2))
    records: list[dict[str, Any]] = []
    for pos, (start, match) in enumerate(headings):
        end = headings[pos + 1][0] if pos + 1 < len(headings) else len(lines)
        body = '\n'.join(line.rstrip() for line in lines[start + 1:end] if line.strip()).strip()
        if not body:
            continue
        title = _clean_research_heading(match.group(2))
        scoped_title = title if title == root_title or not root_title else f"{root_title}｜{title}"
        records.append({
            'question': f'（调研材料）{scoped_title}',
            'answer': body[:12000],
            'source': '人工粘贴-调研材料',
            'material_type': 'research_section',
            'evidence_status': '外部材料待评论交叉验证',
        })
    return records or None


def _parse_pain_sell_itch_table(lines: list[str]) -> list[dict[str, Any]] | None:
    """解析痛点/爽点/痒点三列表格：每行一条记录，列分隔为空格/制表符/竖线"""
    records = []
    seen_header = False
    for line in lines:
        stripped = line.strip()
        if not stripped:
            continue
        # 识别表头行：包含 痛点/爽点/痒点 + 描述 + 翻译/依据
        if not seen_header:
            if any(kw in stripped for kw in ["痛点描述", "爽点描述", "痒点描述", "痛点", "爽点", "痒点"]) and len(stripped.split()) >= 3:
                seen_header = True
                continue
            else:
                continue
        # 数据行：至少分成2列
        parts = re.split(r"\s{2,}|\t|\|", stripped)
        parts = [p.strip() for p in parts if p.strip()]
        if len(parts) < 2:
            continue
        # 判断是痛点/爽点/痒点
        block_type = "未分类"
        for t in ["痛点", "爽点", "痒点"]:
            if t in stripped[:20] or any(kw in stripped for kw in [f"{t}点", t]):
                block_type = t
                break
        desc_en = parts[0]
        desc_zh = parts[1] if len(parts)>=2 else ""
        reason = parts[2] if len(parts)>=3 else ""
        records.append({
            "question": f"{block_type}：{desc_en}",
            "answer": f"中文：{desc_zh}\n依据：{reason}",
            "demand_type": block_type,
            "source": "人工粘贴-交叉验证表格",
            "material_type": "pain_sell_itch_row",
            "evidence_status": "待评论交叉验证",
        })
    return records or None


def _parse_plain_material(text: str) -> list[dict[str, Any]]:
    """显式导入模式的兜底：完整保存无表头、无 Q/A 标记的聊天或调研文本。"""
    normalized = str(text or "").strip()
    if not normalized:
        raise ValueError("粘贴内容为空")
    chunk_size = 12000
    chunks = [normalized[index:index + chunk_size] for index in range(0, len(normalized), chunk_size)]
    first_line = next((line.strip() for line in normalized.splitlines() if line.strip()), "非结构化聊天材料")
    title = re.sub(r"\s+", " ", first_line)[:48]
    records: list[dict[str, Any]] = []
    for index, chunk in enumerate(chunks, start=1):
        suffix = f"（第{index}/{len(chunks)}段）" if len(chunks) > 1 else ""
        records.append({
            "question": f"（粘贴材料）{title}{suffix}",
            "answer": chunk,
            "source": "人工粘贴-非结构化材料",
            "material_type": "plain_material",
            "evidence_status": "外部材料待评论交叉验证",
        })
    return records


def parse_alex_qa_text(text: str) -> list[dict[str, Any]]:
    lines = [line for line in text.splitlines() if line.strip()]
    if not lines:
        raise ValueError('粘贴内容为空')
    chat = _parse_chat_records(lines)
    records = chat
    if not records:
        records = _parse_mixed_text(lines)
    if not records:
        records = _parse_research_material(lines)
    if not records:
        records = _parse_pain_sell_itch_table(lines)
    if not records:
        rows = [line.split('\t') if '\t' in lines[0] else re.split(r'\s*[,，;；|]\s*', line) for line in lines]
        try:
            records = parse_alex_qa_rows(rows, '人工粘贴')
        except ValueError:
            records = _parse_plain_material(text)
    for record in records:
        if not str(record.get('answer') or '').strip():
            raise ValueError(f"问题“{str(record.get('question') or '')[:40]}”缺少回答内容，未写入空回答")
        if record.get("asin"):
            continue
        matches = set(re.findall(r"\bB0[A-Z0-9]{8}\b", f"{record.get('question', '')} {record.get('answer', '')}".upper()))
        if len(matches) == 1:
            record["asin"] = next(iter(matches))
    return records


def _alex_qa_dir(job_dir: Path) -> Path:
    return job_dir / 'alex_qa'


def _alex_qa_file(job_dir: Path) -> Path:
    return _alex_qa_dir(job_dir) / 'qa.jsonl'


def _alex_qa_meta(job_dir: Path) -> Path:
    return _alex_qa_dir(job_dir) / 'meta.json'


def load_alex_qa(job_id: str) -> list[dict[str, Any]]:
    path = _alex_qa_file(_job_dir(job_id))
    if not path.is_file():
        return []
    records: list[dict[str, Any]] = []
    with path.open('r', encoding='utf-8') as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                records.append(json.loads(line))
            except Exception:
                continue
    return records


def store_alex_qa(job_id: str, records: list[dict[str, Any]], source: str) -> dict[str, Any]:
    job_dir = _job_dir(job_id)
    qa_dir = _alex_qa_dir(job_dir)
    qa_dir.mkdir(parents=True, exist_ok=True)
    qa_path = _alex_qa_file(job_dir)
    meta_path = _alex_qa_meta(job_dir)
    existing: list[dict[str, Any]] = []
    if qa_path.is_file():
        with qa_path.open('r', encoding='utf-8') as fh:
            for line in fh:
                line = line.strip()
                if line:
                    try:
                        existing.append(json.loads(line))
                    except Exception:
                        continue
    seen: set[tuple[str, str]] = set()
    for rec in existing:
        seen.add((str(rec.get('asin') or '').upper(), str(rec.get('question') or '').strip()))
    added = 0
    for rec in records:
        key = (str(rec.get('asin') or '').upper(), str(rec.get('question') or '').strip())
        if key in seen:
            continue
        seen.add(key)
        rec.setdefault('source', source or '文件导入')
        rec.setdefault('fetched_at', datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M'))
        rec.setdefault('qa_id', f"QA{len(existing) + 1:04d}")
        rec.setdefault('evidence_status', '未验证')
        existing.append(rec)
        added += 1
    with qa_path.open('w', encoding='utf-8') as fh:
        for rec in existing:
            fh.write(json.dumps(rec, ensure_ascii=False) + '\n')
    sources: dict[str, int] = {}
    for rec in existing:
        src = str(rec.get('source') or '未知')
        sources[src] = sources.get(src, 0) + 1
    meta = {
        'total': len(existing),
        'sources': sources,
        'updated_at': datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S'),
    }
    with meta_path.open('w', encoding='utf-8') as fh:
        json.dump(meta, fh, ensure_ascii=False, indent=2)
    summary = alex_qa_summary(job_id)
    summary['added'] = added
    return summary


def delete_alex_qa(job_id: str) -> dict[str, Any]:
    job_dir = _job_dir(job_id)
    qa_dir = _alex_qa_dir(job_dir)
    if qa_dir.is_dir():
        shutil.rmtree(qa_dir)
    return {'deleted': True}


def alex_qa_summary(job_id: str) -> dict[str, Any]:
    records = load_alex_qa(job_id)
    if not records:
        return {'total': 0, 'sources': {}, 'preview': [], 'top_questions': [], 'last_updated': None, 'exports': _alex_qa_exports(job_id)}
    sources: dict[str, int] = {}
    for rec in records:
        src = str(rec.get('source') or '未知')
        sources[src] = sources.get(src, 0) + 1
    freq: dict[str, dict[str, Any]] = {}
    for rec in records:
        q = str(rec.get('question') or '').strip()
        if not q:
            continue
        entry = freq.setdefault(q, {'question': q, 'count': 0, 'asins': set(), 'sample_answer': ''})
        entry['count'] += 1
        if rec.get('asin'):
            entry['asins'].add(str(rec['asin']))
        if not entry['sample_answer'] and rec.get('answer'):
            entry['sample_answer'] = str(rec['answer'])
    top = sorted(freq.values(), key=lambda x: x['count'], reverse=True)[:15]
    for entry in top:
        entry['asins'] = sorted(entry['asins'])[:5]
    meta_path = _alex_qa_meta(_job_dir(job_id))
    last_updated = None
    if meta_path.is_file():
        try:
            last_updated = json.loads(meta_path.read_text(encoding='utf-8')).get('updated_at')
        except Exception:
            last_updated = None
    return {
        'total': len(records),
        'sources': sources,
        'preview': records[-3:],
        'top_questions': top,
        'last_updated': last_updated,
        'exports': _alex_qa_exports(job_id),
    }


def _alex_qa_exports(job_id: str) -> list[dict[str, Any]]:
    export_dir = _alex_qa_dir(_job_dir(job_id)) / "exports"
    if not export_dir.is_dir():
        return []
    exports: list[dict[str, Any]] = []
    for manifest in export_dir.glob("*.json"):
        try:
            value = json.loads(manifest.read_text(encoding="utf-8"))
            if isinstance(value, dict) and value.get("export_id"):
                exports.append(value)
        except (OSError, json.JSONDecodeError):
            continue
    return sorted(exports, key=lambda item: str(item.get("created_at") or ""), reverse=True)[:20]


def resolve_alex_qa_export(job_id: str, export_id: str) -> tuple[Path | None, str]:
    if not re.fullmatch(r"[0-9A-Za-z_-]{8,80}", str(export_id or "")):
        return None, ""
    path = _alex_qa_dir(_job_dir(job_id)) / "exports" / f"{export_id}.xlsx"
    return (path if path.is_file() else None), f"Rufus与Alex需求洞察-{export_id}.xlsx"


def _alex_qa_context(job_dir: Path, question: str = "") -> str:
    qa_path = _alex_qa_file(job_dir)
    if not qa_path.is_file():
        return ''
    records: list[dict[str, Any]] = []
    with qa_path.open('r', encoding='utf-8') as fh:
        for line in fh:
            line = line.strip()
            if line:
                try:
                    records.append(json.loads(line))
                except Exception:
                    continue
    if not records:
        return ''
    query_terms = set(re.findall(r"[a-z0-9]+|[\u4e00-\u9fff]{2,}", question.lower()))
    freq: dict[str, dict[str, Any]] = {}
    for rec in records:
        q = str(rec.get('question') or '').strip()
        if not q:
            continue
        entry = freq.setdefault(q, {'question': q, 'count': 0, 'answer': '', 'asin': '', 'score': 0})
        entry['count'] += 1
        if not entry['answer'] and rec.get('answer'):
            entry['answer'] = str(rec['answer'])
        if not entry['asin'] and rec.get('asin'):
            entry['asin'] = str(rec['asin'])
        corpus = f"{q} {rec.get('answer') or ''}".lower()
        entry['score'] = max(entry['score'], sum(1 for term in query_terms if term in corpus))
    ranked = sorted(freq.values(), key=lambda x: (x['score'], x['count']), reverse=True)
    if query_terms and any(item['score'] for item in ranked):
        ranked = [item for item in ranked if item['score'] > 0][:20]
    else:
        ranked = ranked[:12]
    lines: list[str] = [f"共 {len(records)} 条（来源：{'、'.join(f'{k}={v}' for k, v in _source_counts(records).items())}）"]
    lines.append('与当前问题相关的问答：')
    for i, entry in enumerate(ranked, start=1):
        asin_tag = f"[{entry['asin']}]" if entry.get('asin') else ''
        lines.append(f"  {i}. {entry['question']} ×{entry['count']} {asin_tag}")
    lines.append('相关回答：')
    for i, entry in enumerate(ranked[:12], start=1):
        lines.append(f"  Q{i}: {entry['question']}")
        lines.append(f"     A: {entry['answer'] or '（无回答）'}")
    return '\n'.join(lines)


def _source_counts(records: list[dict[str, Any]]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for rec in records:
        src = str(rec.get('source') or '未知')
        counts[src] = counts.get(src, 0) + 1
    return counts


_ALEX_DEMAND_TYPES = {"痛点", "爽点", "痒点"}
_ALEX_VALIDATION_STATES = {"强验证", "评论支持", "问答需求", "冲突", "无法验证"}


def _model_json_object(text: str) -> dict[str, Any]:
    value = str(text or "").lstrip("\ufeff").strip()
    if value.startswith("```"):
        value = re.sub(r"^```(?:json)?\s*|\s*```$", "", value, flags=re.IGNORECASE | re.DOTALL).strip()
    decoder = json.JSONDecoder()
    candidates = [value]
    # A common model defect is a trailing comma before a closing bracket.
    # Repair only that unambiguous syntax error; never invent missing fields.
    repaired = re.sub(r",\s*([}\]])", r"\1", value)
    if repaired != value:
        candidates.append(repaired)
    last_error: Exception | None = None
    for candidate in candidates:
        try:
            parsed = json.loads(candidate)
            if not isinstance(parsed, dict):
                raise ValueError("模型JSON顶层必须是对象")
            return parsed
        except (json.JSONDecodeError, ValueError) as exc:
            last_error = exc
        # Decode the first complete JSON object and safely ignore explanatory
        # text before or after it. raw_decode avoids the old first-{}/last-{}
        # slicing bug when the suffix also contains braces.
        for match in re.finditer(r"\{", candidate):
            try:
                parsed, _end = decoder.raw_decode(candidate[match.start():])
            except json.JSONDecodeError as exc:
                last_error = exc
                continue
            if isinstance(parsed, dict):
                return parsed
            last_error = ValueError("模型JSON顶层必须是对象")
    if isinstance(last_error, ValueError) and "顶层" in str(last_error):
        raise last_error
    raise ValueError("模型未返回有效JSON对象") from last_error


def _model_message_text(envelope: dict[str, Any], *, is_deepseek: bool) -> str:
    """Extract OpenAI/Ollama text without exposing response contents in errors."""
    if is_deepseek:
        choices = envelope.get("choices") or []
        message = (choices[0].get("message") or {}) if choices and isinstance(choices[0], dict) else {}
        content = message.get("content")
        if isinstance(content, list):
            content = "".join(
                str(part.get("text") or part.get("content") or "")
                for part in content if isinstance(part, dict)
            )
        text = str(content or "").strip()
        reasoning = str(message.get("reasoning_content") or "").strip()
        # Some compatible gateways place the final JSON in reasoning_content
        # while returning an empty content field. Use it only as a fallback.
        if not text and reasoning:
            text = reasoning
        if not text:
            finish = str((choices[0] or {}).get("finish_reason") or "") if choices else ""
            raise ValueError(
                "模型返回空文本"
                f"（choices={len(choices)}，content长度=0，reasoning长度={len(reasoning)}，finish_reason={finish or '未知'}）"
            )
        return text
    content = ((envelope.get("message") or {}).get("content") or "")
    if not str(content).strip():
        raise ValueError("本地模型返回空文本")
    return str(content)


def _alex_classification_items(parsed: dict[str, Any]) -> list[dict[str, Any]]:
    """Normalize a small set of explicit provider wrappers without weakening validation."""
    candidates: Any = parsed.get("items")
    if candidates is None:
        for key in ("results", "classifications"):
            if isinstance(parsed.get(key), list):
                candidates = parsed[key]
                break
    if candidates is None and isinstance(parsed.get("data"), dict):
        candidates = parsed["data"].get("items")
    if candidates is None and parsed.get("qa_id"):
        candidates = [parsed]
    # 兼容 ollama 把 JSON 又包了一层的情况：{"content": "{...}", "format": "json"}
    if candidates is None and isinstance(parsed.get("content"), str):
        try:
            inner = json.loads(parsed["content"])
            if isinstance(inner, dict):
                candidates = inner.get("items") or inner.get("results") or inner.get("classifications")
        except (json.JSONDecodeError, TypeError):
            pass
    if not isinstance(candidates, list):
        safe_keys = sorted(str(key)[:40] for key in parsed.keys())[:12]
        raise ValueError(f"模型JSON缺少items数组（顶层字段：{','.join(safe_keys) or '空'}）")
    if not all(isinstance(item, dict) for item in candidates):
        raise ValueError("模型items包含非对象项")
    return candidates


def _alex_delimited_items(text: str) -> list[dict[str, Any]]:
    """解析定界符格式，兼容真正Tab、字面量<TAB>、竖线分隔三种形式。"""
    raw_text = str(text or "")
    # 去掉可能的 Markdown 代码块包裹
    cleaned = raw_text.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:\w+)?\s*|\s*```$", "", cleaned, flags=re.MULTILINE).strip()

    # 统一换行，找出所有 ITEM 开头的行
    lines = [line.strip() for line in cleaned.splitlines() if line.strip().startswith("ITEM")]
    if not lines:
        raise ValueError("定界符格式未找到任何 ITEM 开头的行")

    items: list[dict[str, Any]] = []
    tsv_errors: list[str] = []
    pipe_errors: list[str] = []

    for line in lines:
        parts = None
        # 尝试1：真正的制表符
        if "\t" in line:
            parts = line.split("\t")
        # 尝试2：字面量 <TAB>
        elif "<TAB>" in line:
            parts = line.split("<TAB>")
        # 尝试3：竖线分隔
        elif "|" in line:
            parts = line.split("|")

        if parts is None or len(parts) != 7:
            err = f"字段数量错误：期望7段，实际{len(parts) if parts else 0}段"
            if "|" in line:
                pipe_errors.append(err)
            else:
                tsv_errors.append(err)
            continue

        _prefix, qa_id, demand_type, demand_label, related_labels_str, validation_status, confidence_str = parts
        related = [label.strip() for label in str(related_labels_str).split("、") if label.strip()]
        try:
            confidence = float(confidence_str)
        except (TypeError, ValueError) as exc:
            raise ValueError("置信度必须是数字") from exc
        items.append({
            "qa_id": str(qa_id).strip(),
            "demand_type": str(demand_type).strip(),
            "demand_label": str(demand_label).strip(),
            "related_review_labels": related,
            "validation_status": str(validation_status).strip(),
            "confidence_score": confidence,
        })

    if not items:
        raise ValueError(
            f"定界符解析全部失败。"
            f"TSV错误: {tsv_errors[:2] or '无'}; "
            f"竖线错误: {pipe_errors[:2] or '无'}"
        )
    return items


def _alex_label_catalog(report: dict[str, Any], limit_per_type: int | None = None) -> tuple[list[dict[str, Any]], dict[str, list[dict[str, Any]]]]:
    by_type: defaultdict[str, list[dict[str, Any]]] = defaultdict(list)
    by_label: defaultdict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in report.get("aggregates") or []:
        if not isinstance(row, dict):
            continue
        label = str(row.get("canonical_zh") or row.get("canonical_en") or "").strip()
        if not label:
            continue
        by_type[str(row.get("type") or "其他")].append(row)
        by_label[label].append(row)
    compact: list[dict[str, Any]] = []
    # P0: 16维按五维→分类→细标签分组排序
    _type_order = {"pain_point": 0, "selling_point": 1, "unmet_need": 2, "scenario": 3, "persona": 4}
    for item_type, rows in sorted(by_type.items(), key=lambda x: _type_order.get(x[0], 99)):
        # 按业务排序规则
        ordered = sorted(rows, key=lambda item: _sort_key_by_type(item_type, item), reverse=True)
        if limit_per_type is not None:
            ordered = ordered[:limit_per_type]
        seen_labels: set[str] = set()
        for row in ordered:
            label = str(row.get("canonical_zh") or row.get("canonical_en"))
            if label in seen_labels:
                continue
            seen_labels.add(label)
            compact.append({
                "标签": label,
                "类型": item_type,
                "提及数": int(row.get("mention_count") or 0),
                "提及率": float(row.get("mention_rate") or 0),
                "置信度": _confidence_number(row.get("confidence")),
            })
    return compact, dict(by_label)


def _enrich_alex_scope(records: list[dict[str, Any]], report: dict[str, Any]) -> list[dict[str, Any]]:
    """Join imported Q&A to the task's provider-derived variant catalog without category-specific rules."""
    catalog = [row for row in (report.get("子体分类概览") or []) if isinstance(row, dict)]
    by_child: dict[str, dict[str, Any]] = {}
    by_parent: dict[str, dict[str, Any]] = {}
    parents: set[str] = set()
    children_by_parent: defaultdict[str, list[str]] = defaultdict(list)
    aggregate_asins = {str(row.get("asin") or "").upper() for row in (report.get("aggregates") or []) if isinstance(row, dict)}
    for row in catalog:
        child = str(row.get("子ASIN") or "").upper().strip()
        parent = str(row.get("父体ASIN") or row.get("父ASIN") or "").upper().strip()
        if parent:
            parents.add(parent)
            by_parent.setdefault(parent, row)
        if child and child != "未归属":
            by_child[child] = row
            if parent and child not in children_by_parent[parent]:
                children_by_parent[parent].append(child)

    enriched: list[dict[str, Any]] = []
    for record in records:
        item = dict(record)
        asin = str(item.get("asin") or "").upper().strip()
        row = by_child.get(asin)
        if row:
            parent = str(row.get("父体ASIN") or row.get("父ASIN") or "").upper().strip()
            # P0: 属性分层优先级：人工确认 > 西柚变体 > 西柚详情 > 动态筛选属性 > 标题解析
            xydc_variant = row.get("西柚变体字段") or {}
            xydc_detail = row.get("西柚商品详情字段") or {}
            # 兼容动态筛选属性数组格式（[{"字段":"颜色","值":"红色"}, ...]）
            dynamic_attrs_list = row.get("动态筛选属性") or []
            dynamic_attrs = {}
            if isinstance(dynamic_attrs_list, list):
                for item in dynamic_attrs_list:
                    if isinstance(item, dict) and item.get("字段") and item.get("值"):
                        dynamic_attrs[item["字段"]] = item["值"]
            # 把动态筛选属性合并到详情里，作为西柚详情的补充
            if isinstance(xydc_detail, dict):
                for k, v in dynamic_attrs.items():
                    if k not in xydc_detail:
                        xydc_detail[k] = v
            title = row.get("商品标题") or ""
            manual = row.get("人工确认属性") or {}
            merged_attrs, attr_source, attr_confidence = _merge_variant_attributes(
                xydc_variant, xydc_detail, title, manual
            )
            attributes = [
                f"{k}={v}" for k, v in merged_attrs.items() if v and str(v).strip()
            ]
            item["parent_asin"] = item.get("parent_asin") or parent
            item["leaf_asin"] = asin
            # 型号显示名：优先用分层后的属性拼接，没有再用老字段
            model_from_attrs = " ".join(str(v) for v in merged_attrs.values() if v and str(v).strip())
            item["model"] = item.get("model") or model_from_attrs or row.get("型号显示名") or row.get("标准型号键") or ""
            item["dynamic_attributes"] = "、".join(attributes)
            item["attribute_source"] = attr_source
            item["attribute_confidence"] = attr_confidence
            item["asin_path"] = str(row.get("层级路径") or " > ".join(value for value in (parent, asin) if value))
            item["scope_status"] = "子体明确"
        elif asin and asin in parents:
            parent_row = by_parent.get(asin) or {}
            item["parent_asin"] = item.get("parent_asin") or asin
            item["asin_path"] = asin
            item["scope_child_asins"] = "、".join(children_by_parent.get(asin, []))
            item["scope_status"] = "父体共享"
            # 父ASIN也做属性解析，不要跳过：用父ASIN自己的标题+子ASIN属性合并
            xydc_variant_parent = parent_row.get("西柚变体字段") or {}
            xydc_detail_parent = parent_row.get("西柚商品详情字段") or {}
            dynamic_attrs_list_parent = parent_row.get("动态筛选属性") or []
            dynamic_attrs_parent = {}
            if isinstance(dynamic_attrs_list_parent, list):
                for it in dynamic_attrs_list_parent:
                    if isinstance(it, dict) and it.get("字段") and it.get("值"):
                        dynamic_attrs_parent[it["字段"]] = it["值"]
            if isinstance(xydc_detail_parent, dict):
                for k, v in dynamic_attrs_parent.items():
                    if k not in xydc_detail_parent:
                        xydc_detail_parent[k] = v
            title_parent = parent_row.get("商品标题") or ""
            manual_parent = parent_row.get("人工确认属性") or {}
            merged_parent, src_parent, conf_parent = _merge_variant_attributes(
                xydc_variant_parent, xydc_detail_parent, title_parent, manual_parent
            )
            attrs_parent = [f"{k}={v}" for k, v in merged_parent.items() if v and str(v).strip()]
            item["model"] = item.get("model") or " ".join(str(v) for v in merged_parent.values() if v and str(v).strip())
            item["dynamic_attributes"] = "、".join(attrs_parent)
            item["attribute_source"] = src_parent
            item["attribute_confidence"] = conf_parent
        elif asin and asin in aggregate_asins:
            item["leaf_asin"] = asin
            item["asin_path"] = asin
            item["scope_status"] = "独立ASIN明确"
        else:
            item["leaf_asin"] = asin
            item["scope_status"] = "归属不明"
        enriched.append(item)
    return enriched


def _refresh_report_from_cached_run(job_id: str, directory: Path, payload: dict[str, Any]) -> dict[str, str]:
    """重新汇总并生成报告，只读取已有 run/checkpoint，不抓取 MCP 评论。"""
    settings = get_settings()
    options = _job_options(directory)
    if options is None:
        raise ValueError("任务配置不存在，无法刷新报告")
    runs_root = directory / "skill-workspace" / "runs"
    run_dirs = sorted((path for path in runs_root.iterdir() if path.is_dir()), key=lambda path: path.stat().st_mtime, reverse=True) if runs_root.is_dir() else []
    if not run_dirs:
        raise ValueError("任务没有可复用的 Skill 运行目录")
    run_dir = run_dirs[0]
    python = str(getattr(settings, "review_intelligence_python", "") or sys.executable)
    skill = Path(getattr(settings, "review_intelligence_skill_root"))
    result_json = directory / _DOWNLOADS["json"][0]
    summarize = [python, str(skill / "scripts" / "run_review_intelligence.py"), "summarize", "--run-dir", str(run_dir), "--product-asin", options.product_asin, "--output", str(result_json)]
    members = [str(row.get("子ASIN") or row.get("子asin") or "").upper() for row in payload.get("子体分类概览") or []]
    for asin_value in dict.fromkeys(value for value in members if value):
        summarize += ["--product-member-asin", asin_value]
    # 刷新人工变体时复用既有标签归一映射，避免同一批评论因本地模型再次
    # 归并而产生母标签漂移；只有没有历史映射时才允许重新归并。
    existing_label_map = directory / "enrichment" / "标签归一映射.json"
    if existing_label_map.is_file():
        summarize += ["--label-map", str(existing_label_map)]
    _run(summarize)
    refreshed = json.loads(result_json.read_text(encoding="utf-8-sig"))
    # summarize 只认识运行目录里的原始子体目录；人工补充可能针对父 ASIN，
    # 或者针对 MCP 未返回的子 ASIN，因此在汇总后再次合并人工覆盖层，避免
    # 报告生成时把刚确认的动态字段覆盖掉。
    override_path = directory / "enrichment" / "人工变体覆盖.json"
    overrides = json.loads(override_path.read_text(encoding="utf-8")) if override_path.is_file() else {}
    override_entries = overrides.get("覆盖", []) if isinstance(overrides, dict) else []
    catalog = refreshed.setdefault("子体分类概览", [])
    for override in override_entries:
        target = str(override.get("asin") or "").strip().upper()
        fields = [x for x in (override.get("fields") or []) if isinstance(x, dict) and x.get("字段") and x.get("值")]
        if not target or not fields:
            continue
        row = next((x for x in catalog if str(x.get("子ASIN") or "").upper() == target), None)
        if row is None:
            row = {"父体ASIN": str(override.get("parent_asin") or target).upper(), "子ASIN": target, "归属评论数": sum(1 for review in refreshed.get("原始评论", []) if str(review.get("asin") or "").upper() == target), "动态筛选属性": []}
            catalog.append(row)
        existing = [x for x in (row.get("动态筛选属性") or []) if isinstance(x, dict) and x.get("字段") not in {str(v.get("字段")) for v in fields}]
        row["动态筛选属性"] = [*existing, *fields]
        row["人工确认属性"] = {str(v.get("字段")): str(v.get("值")) for v in fields}
        row["属性来源"] = "人工确认"
        row["属性置信度"] = "高"
    refreshed["人工变体刷新时间"] = datetime.now(timezone.utc).isoformat()
    _write_json(result_json, refreshed)
    report = directory / _DOWNLOADS["report_xlsx"][0]
    report_backup = report.with_suffix(report.suffix + ".before-variant-refresh")
    if report.is_file():
        shutil.copy2(report, report_backup)
    _run([settings.review_intelligence_node, str(skill / "scripts" / "build_chinese_report.mjs"), "--input", str(result_json), "--output", str(report), "--render-dir", str(directory / "previews"), "--node-modules", settings.review_intelligence_node_modules])
    raw_report = directory / _DOWNLOADS["raw_xlsx"][0]
    _run([settings.review_intelligence_node, str(skill / "scripts" / "build_raw_reviews.mjs"), "--input", str(result_json), "--output", str(raw_report), "--preview", str(directory / "previews" / "评论原始数据.png"), "--node-modules", settings.review_intelligence_node_modules])
    return {"report": str(report), "raw_report": str(raw_report)}


def _rerender_reports_from_payload(job_id: str, directory: Path, payload: dict[str, Any]) -> dict[str, str]:
    """只用现有结构化结果重出报告，不重跑 summarize。

    变体属性补充是纯渲染变更；而 summarize 会从最新 run 目录重算评论，实测把
    aggregates 1387→258、Rufus_Alex交叉验证 41→4 行、证据索引 2853→1660，属于
    "越刷新越少"的数据损伤。这里只重出工作簿，保证刷新前后行数一致。
    """
    settings = get_settings()
    if not settings.review_intelligence_node_modules:
        raise ValueError("缺少工作簿生成依赖，无法刷新评论分析报告")
    skill = Path(settings.review_intelligence_skill_root).resolve()
    result_path = directory / _DOWNLOADS["json"][0]
    report = directory / _DOWNLOADS["report_xlsx"][0]
    raw_report = directory / _DOWNLOADS["raw_xlsx"][0]
    qa_report = directory / _DOWNLOADS["qa_xlsx"][0]
    for path in (report, raw_report, qa_report):
        if path.is_file():
            shutil.copy2(path, path.with_suffix(path.suffix + ".before-variant-refresh"))
    # 人工变体刷新只重出评论分析主报告，不把 Rufus/Alex 问答注入主报告。
    report = directory / _DOWNLOADS["report_xlsx"][0]
    _run([
        settings.review_intelligence_node,
        str(skill / "scripts" / "build_chinese_report.mjs"),
        "--input", str(result_path), "--output", str(report),
        "--render-dir", str(directory / "previews"),
        "--node-modules", settings.review_intelligence_node_modules,
    ])
    _drop_inspect_dump(report)
    _run([
        settings.review_intelligence_node,
        str(skill / "scripts" / "build_raw_reviews.mjs"),
        "--input", str(directory / _DOWNLOADS["json"][0]),
        "--output", str(raw_report),
        "--preview", str(directory / "previews" / "评论原始数据.png"),
        "--node-modules", settings.review_intelligence_node_modules,
    ])
    _schedule_cos_sync(job_id, directory)
    return {"report": str(report), "raw_report": str(raw_report), "qa_report": str(qa_report)}


_VARIANT_OVERRIDE_FILE = "人工变体覆盖.json"


def _variant_review_identity(row: dict[str, Any]) -> str:
    """评论身份，口径与 route_parent_csvs 一致：优先评论ID，其次正文哈希。"""
    review_id = str(row.get("评论ID") or "").strip()
    if review_id:
        return f"id:{review_id}"
    content = str(row.get("内容") or row.get("评论内容") or "").strip()
    return f"hash:{hashlib.sha256(content.encode('utf-8')).hexdigest()}" if content else ""


def _csv_review_identities(path: Path) -> set[str]:
    if not path.is_file():
        return set()
    with path.open("r", newline="", encoding="utf-8-sig") as stream:
        return {token for token in (_variant_review_identity(row) for row in csv.DictReader(stream)) if token}


def _variant_input_identities(directory: Path) -> dict[str, set[str]]:
    inputs = directory / "inputs"
    if not inputs.is_dir():
        return {}
    return {path.stem[4:].upper(): _csv_review_identities(path) for path in sorted(inputs.glob("mcp-*.csv"))}


def _variant_route_plan(job_id: str, directory: Path) -> tuple[list[str], dict[str, list[str]]]:
    """复刻首跑的变体分派口径：哪些父体按父体池路由、哪些是直连子体独立评论池。

    首跑由 _route_variant_review_inputs + _append_direct_variant_audit 这样分派；
    重跑归属必须沿用同一分派，否则会把直连子体的独立评论池当父体池重新匹配，
    实测会把 B0DB2GJN3J 的 192 条直连评论砍成 118 条。
    """
    strategies = dict(((get_job(job_id) or {}).get("metrics") or {}).get("variant_fetch_strategies") or {})
    relation_path = directory / "enrichment" / "ASIN关系.json"
    groups = json.loads(relation_path.read_text(encoding="utf-8")).get("groups") or {} if relation_path.is_file() else {}
    shared: list[str] = []
    direct: dict[str, list[str]] = {}
    for raw_parent, children in groups.items():
        parent = str(raw_parent).upper()
        if not (directory / "inputs" / f"mcp-{parent}.csv").is_file():
            continue
        if strategies.get(parent) == "child_direct":
            direct[parent] = [str(child).upper() for child in children]
        else:
            shared.append(parent)
    if not shared:  # 旧任务没有抓取策略记录：退回“多子体分组即父体池”
        for raw_parent, children in groups.items():
            parent = str(raw_parent).upper()
            if len({str(child).upper() for child in children}) > 1 and (directory / "inputs" / f"mcp-{parent}.csv").is_file():
                shared.append(parent)
    return shared, direct


def _parent_review_pool_csv(job_id: str, parent: str, staging: Path) -> Path:
    """从抓取阶段的原始流缓存还原父体评论池 CSV。

    inputs/mcp-<父体>.csv 在首跑路由后已被覆写成“未归属剩余池”，直接拿它重跑会把
    子体已分走的评论算漏（实测 14 个子体全变 0 条）。mcp-stream/<父体>/reviews.ndjson
    是抓取阶段的原样落盘缓存，用同一份 _write_review_input_csv 还原即等价首跑输入，
    不需要重新抓取，也不改动任何供应商原始缓存。
    """
    directory = _job_dir(job_id)
    stream = directory / "mcp-stream" / parent.upper() / "reviews.ndjson"
    if not stream.is_file():
        raise ValueError(f"{parent} 缺少原始抓取缓存（mcp-stream），无法重建父体评论池")
    options = _job_options(directory)
    limit = int(getattr(options, "max_reviews_per_asin", 0) or 0) or 300
    rows: list[dict[str, Any]] = []
    for line in stream.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        record = json.loads(line)
        payload = record.get("payload", record) if isinstance(record, dict) else record
        rows.extend(extract_rows(payload))
    if not rows:
        raise ValueError(f"{parent} 原始抓取缓存里没有评论")
    staging.mkdir(parents=True, exist_ok=True)
    target = staging / f"mcp-{parent.upper()}.csv"
    _write_review_input_csv(target, parent.upper(), rows, limit)
    return target


def _routed_child_losses(directory: Path, routed: dict[str, Any]) -> dict[str, set[str]]:
    """逐子体核对重跑后有没有丢已在分析中的评论。

    评论级标签只依赖评论正文，重跑归属复用既有批次；一旦某子体少了评论，
    批次标签就与归属对不上号，必须改用重新分析而不是静默出表。
    """
    losses: dict[str, set[str]] = {}
    for value in routed.get("输出文件") or []:
        staged_path = Path(value)
        existing = directory / "inputs" / staged_path.name
        if not existing.is_file():
            continue
        lost = _csv_review_identities(existing) - _csv_review_identities(staged_path)
        if lost:
            losses[staged_path.stem[4:].upper()] = lost
    return losses


def _latest_review_run_dir(directory: Path, payload: dict[str, Any]) -> Path:
    """重出报告要用的运行目录：优先结构化结果里记录的那一次，其次最新的有批次的运行。"""
    run_id = next(
        (str(item.get("运行ID")) for item in payload.get("运行参数") or []
         if isinstance(item, dict) and item.get("运行ID")),
        "",
    )
    runs_root = directory / "skill-workspace" / "runs"
    if run_id and (runs_root / run_id).is_dir():
        return runs_root / run_id
    candidates = sorted((path for path in runs_root.glob("*") if (path / "batches").is_dir()), key=lambda path: path.name)
    if not candidates:
        raise ValueError("找不到已完成评论分析的运行目录，无法重出报告")
    return candidates[-1]


def refresh_variant_attribution_and_reports(job_id: str) -> dict[str, Any]:
    """补充变体信息后，按评论分析流程重跑“归属 → 汇总 → 出表”。

    只重跑归属、归一化与汇总，不重跑评论级模型分析：每条评论的标签只依赖评论正文，
    重跑既费时又不会改变结果，所以复用运行目录里已完成的批次。为此先校验重跑归属
    没有改变任何子ASIN的评论集合；一旦集合变化（说明已有批次标签不能再复用），
    就明确回报需要重新分析，而不是静默出一份标签对不上号的工作簿。
    """
    settings = get_settings()
    directory = _job_dir(job_id)
    result_path = directory / _DOWNLOADS["json"][0]
    if not result_path.is_file():
        raise ValueError("任务尚未生成结构化结果，无法补充变体")
    if not settings.review_intelligence_node_modules:
        raise ValueError("缺少工作簿生成依赖，无法刷新评论分析报告")
    stdout = ""
    payload_old = json.loads(result_path.read_text(encoding="utf-8-sig"))
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S")
    python = str(getattr(settings, "review_intelligence_python", "") or sys.executable)
    skill = Path(settings.review_intelligence_skill_root).resolve()
    shared, direct = _variant_route_plan(job_id, directory)
    if not shared:
        raise ValueError("没有可重跑的父体变体路由")
    routing_final = directory / "enrichment" / "子体归属数据.json"
    inputs_dir = directory / "inputs"
    backup = directory / f"backup-varisupp-{stamp}"
    backup.mkdir(parents=True, exist_ok=True)
    for name in (_DOWNLOADS["report_xlsx"][0], _DOWNLOADS["raw_xlsx"][0], _DOWNLOADS["markdown"][0], _DOWNLOADS["json"][0]):
        source = directory / name
        if source.is_file():
            shutil.copy2(source, backup / name)
    if routing_final.is_file():
        shutil.copy2(routing_final, backup / "子体归属数据.json")
    inputs_backup = backup / "inputs"
    inputs_backup.mkdir(parents=True, exist_ok=True)
    for source in sorted(inputs_dir.glob("mcp-*.csv")):
        shutil.copy2(source, inputs_backup / source.name)

    staging = directory / "enrichment" / f".variant-rebuild-{stamp}"
    staging.mkdir(parents=True, exist_ok=True)
    try:
        # 归属与首跑同源：原始父体池 → 路由（带人工确认层）→ 直连子体审计 → 属性架构归一化。
        command = [
            python, str(skill / "scripts" / "route_variant_reviews.py"),
            "--relations", str(directory / "enrichment" / "ASIN关系.json"),
            "--products", str(directory / "enrichment" / "商品数据.json"),
            "--output-dir", str(staging), "--output", str(staging / "子体归属数据.json"),
        ]
        for parent in shared:
            command += ["--parent-input", f"{parent}={_parent_review_pool_csv(job_id, parent, staging)}"]
        override_path = directory / "enrichment" / _VARIANT_OVERRIDE_FILE
        if override_path.is_file():
            command += ["--manual-override", str(override_path)]
        # 与首跑同源：带上"大模型判定字段"，否则刷新会把注册色名（Black-p）退化成基础色名（Black）
        model_fields_path = _model_variant_field_judgement(job_id, directory, list(shared))
        if model_fields_path is not None:
            command += ["--model-fields", str(model_fields_path)]
        _run(command)
        routed = json.loads((staging / "子体归属数据.json").read_text(encoding="utf-8"))
        losses = _routed_child_losses(directory, routed)
        if losses:
            raise ValueError(
                "变体归属变化会让 " + "、".join(sorted(losses))
                + f" 共 {sum(len(rows) for rows in losses.values())} 条已分析评论不再归属子体，需要重新分析后才能出报告"
            )
        for value in routed.get("输出文件") or []:
            staged_path = Path(value)
            if staged_path.is_file():
                shutil.copy2(staged_path, inputs_dir / staged_path.name)
        routed["输出文件"] = [str(inputs_dir / Path(value).name) for value in routed.get("输出文件") or []]
        _write_json(routing_final, routed)
        # 直连子体的独立评论池不在父体路由里，按首跑口径补进同一份审计文件。
        _append_direct_variant_audit(job_id, direct)
        _normalize_variant_catalog_artifact(job_id, skill, python)
    except Exception:
        for source in sorted(inputs_backup.glob("mcp-*.csv")):
            shutil.copy2(source, inputs_dir / source.name)
        if (backup / "子体归属数据.json").is_file():
            shutil.copy2(backup / "子体归属数据.json", routing_final)
        shutil.rmtree(staging, ignore_errors=True)
        raise
    shutil.rmtree(staging, ignore_errors=True)

    run_dir = _latest_review_run_dir(directory, payload_old)
    temp_json = directory / f"structured-result.variant-refresh-{stamp}.json"
    # 产品成员/竞品清单以任务自身的关系与选项为准：旧结构化结果里这两个字段
    # 可能已被清空（实测 竞品=[]、产品成员=[父体]），沿用它会让竞品对比整表消失。
    options = _job_options(directory)
    relation_path = directory / "enrichment" / "ASIN关系.json"
    groups = json.loads(relation_path.read_text(encoding="utf-8")).get("groups") or {} if relation_path.is_file() else {}
    product_asin = str(payload_old.get("产品ASIN") or getattr(options, "product_asin", "") or "").upper()
    competitor_parents = [
        str(item).upper() for item in (getattr(options, "competitor_asins", None) or payload_old.get("竞品ASIN") or [])
    ]
    product_members = [
        str(item).upper() for item in (groups.get(product_asin) or payload_old.get("产品成员ASIN") or [])
    ]
    competitor_members = list(dict.fromkeys(
        str(member).upper()
        for parent in competitor_parents
        for member in (groups.get(parent) or [parent])
    ))
    summarize = [
        python, str(skill / "scripts" / "run_review_intelligence.py"), "summarize",
        "--run-dir", str(run_dir), "--product-asin", product_asin,
        "--output", str(temp_json),
    ]
    for asin in product_members:
        summarize += ["--product-member-asin", asin]
    for asin in competitor_members:
        summarize += ["--competitor-asin", asin]
    enrichment_dir = directory / "enrichment"
    for flag, name in (("--keyword-data", "关键词数据.json"), ("--product-data", "商品数据.json"), ("--sales-data", "销量数据.json")):
        path = enrichment_dir / name
        if path.is_file():
            summarize += [flag, str(path)]
    label_map = enrichment_dir / "标签归一映射.json"
    if label_map.is_file():
        summarize += ["--label-map", str(label_map)]
    try:
        stdout = _run(summarize)
        payload = json.loads(temp_json.read_text(encoding="utf-8"))
    finally:
        temp_json.unlink(missing_ok=True)
    variant_data = json.loads(routing_final.read_text(encoding="utf-8"))
    payload["子体分类概览"] = variant_data.get("子体分类概览", [])
    payload["评论子体归属"] = variant_data.get("评论子体归属", [])
    payload["共同型号覆盖"] = variant_data.get("共同型号覆盖", [])
    # 将人工覆盖层同步到最终 payload，保证报表读取到人工确认属性，而不是只写覆盖文件。
    override_path = directory / "enrichment" / _VARIANT_OVERRIDE_FILE
    overrides = json.loads(override_path.read_text(encoding="utf-8")) if override_path.is_file() else {}
    catalog = payload.setdefault("子体分类概览", [])
    for override in (overrides.get("覆盖", []) if isinstance(overrides, dict) else []):
        target = str(override.get("asin") or "").strip().upper()
        fields = [x for x in (override.get("fields") or []) if isinstance(x, dict) and x.get("字段") and x.get("值")]
        if not target or not fields:
            continue
        row = next((x for x in catalog if str(x.get("子ASIN") or "").upper() == target), None)
        if row is None:
            row = {"父体ASIN": str(override.get("parent_asin") or target).upper(), "子ASIN": target,
                   "归属评论数": sum(1 for review in payload.get("原始评论", []) if str(review.get("asin") or "").upper() == target),
                   "动态筛选属性": []}
            catalog.append(row)
        names = {str(v.get("字段")) for v in fields}
        existing = [x for x in (row.get("动态筛选属性") or []) if isinstance(x, dict) and str(x.get("字段")) not in names]
        row["动态筛选属性"] = [*existing, *[dict(x) for x in fields]]
        row["人工确认属性"] = {str(v.get("字段")): str(v.get("值")) for v in fields}
        row["属性来源"] = "人工确认"
        row["属性置信度"] = "高"
    for key, value in payload_old.items():
        if key.startswith("Alex"):
            payload.setdefault(key, value)
    if payload_old.get("模型执行状态"):
        payload["模型执行状态"] = payload_old["模型执行状态"]
    payload["人工变体刷新时间"] = datetime.now(timezone.utc).isoformat()
    # 关键：summarize 结果先写回结构化结果，再由同一份新 JSON 生成所有报告。
    # 之前只在内存中更新 payload，却继续用旧 result_path 出表，导致报告看起来完全没变化。
    _write_json(result_path, payload)

    # 人工变体刷新只重出评论分析主报告，不把 Rufus/Alex 问答注入主报告。
    report = directory / _DOWNLOADS["report_xlsx"][0]
    _run([
        settings.review_intelligence_node,
        str(skill / "scripts" / "build_chinese_report.mjs"),
        "--input", str(result_path), "--output", str(report),
        "--render-dir", str(directory / "previews"),
        "--node-modules", settings.review_intelligence_node_modules,
    ])
    _drop_inspect_dump(report)
    raw_report = directory / _DOWNLOADS["raw_xlsx"][0]
    _run([
        settings.review_intelligence_node, str(skill / "scripts" / "build_raw_reviews.mjs"),
        "--input", str(result_path), "--output", str(raw_report),
        "--preview", str(directory / "previews" / "评论原始数据.png"),
        "--node-modules", settings.review_intelligence_node_modules,
    ])
    _drop_inspect_dump(raw_report)
    markdown = directory / _DOWNLOADS["markdown"][0]
    _run([python, str(skill / "scripts" / "build_markdown.py"), "--input", str(result_path), "--output", str(markdown)])
    for leftover in directory.glob("*.inspect.ndjson"):
        _drop_inspect_dump(Path(str(leftover)[: -len(".inspect.ndjson")]))
    # 人工变体补充只属于评论分析链路：不要触发或重写 Rufus/Alex 独立问答文件。
    # 给文件链接加 mtime 版本，避免浏览器继续复用刷新前的同名 XLSX。
    status = get_job(job_id) or {}
    downloads = dict(status.get("downloads", {}))
    version = str(report.stat().st_mtime_ns if report.is_file() else int(datetime.now(timezone.utc).timestamp_ns()))
    for kind, filename in (("report_xlsx", _DOWNLOADS["report_xlsx"][0]), ("raw_xlsx", _DOWNLOADS["raw_xlsx"][0]), ("markdown", _DOWNLOADS["markdown"][0])):
        if (directory / filename).is_file():
            downloads[kind] = f"/api/v1/review-intelligence/jobs/{job_id}/downloads/{kind}?v={version}"
    # 本次补充不返回 Rufus/Alex 下载入口；文件本身不删除，但不再让评论分析页展示旧入口。
    downloads.pop("qa_xlsx", None)
    variant_downloads = {key: value for key, value in downloads.items() if key != "qa_xlsx"}
    payload_counts = {
        "评论总数": len(payload.get("原始评论") or []),
        "母标签聚合": len(payload.get("aggregates") or []),
        "证据": len(payload.get("evidence") or []),
        "子体目录": len(payload.get("子体分类概览") or []),
    }
    _update(
        job_id, downloads=downloads,
        metrics={**status.get("metrics", {}), "variant_override_report_stale": False, "variant_override_refreshed": True,
                 "variant_override_counts": payload_counts},
        message="人工变体已保存，已复用缓存重跑归属并重出评论分析报告；Rufus/Alex 文件未更新", error=None,
    )
    return {
        "job_id": job_id, "report_stale": False, "changed_asins": [], "downloads": variant_downloads,
        "backup": str(backup), "counts": payload_counts, "summarize_stdout": stdout[-500:],
        "message": "人工变体已保存，已复用缓存重跑归属并重出评论分析报告；Rufus/Alex 文件未更新",
    }


def save_manual_variant_override(job_id: str, asin: str, attributes: dict[str, str], source_text: str = "") -> dict[str, Any]:
    """保存运营确认的动态变体字段，并按评论分析流程重跑归属与报告。原始 MCP 字段不覆盖。"""
    token = str(asin or "").strip().upper()
    if len(token) != 10 or not token.isalnum() or not attributes:
        raise ValueError("子ASIN或变体字段无效")
    directory = _job_dir(job_id)
    result_path = directory / _DOWNLOADS["json"][0]
    if not result_path.is_file():
        raise ValueError("任务尚未生成结构化结果，无法补充变体")
    payload = json.loads(result_path.read_text(encoding="utf-8-sig"))
    overrides_path = directory / "enrichment" / "人工变体覆盖.json"
    existing = json.loads(overrides_path.read_text(encoding="utf-8")) if overrides_path.is_file() else {"版本": 1, "覆盖": []}
    entries = list(existing.get("覆盖") or []) if isinstance(existing, dict) else []
    clean_attributes = {str(k).strip(): str(v).strip() for k, v in attributes.items() if str(k).strip() and str(v).strip()}
    parent = next((str(row.get("父体ASIN") or row.get("父ASIN") or "").upper() for row in payload.get("子体分类概览") or [] if str(row.get("子ASIN") or "").upper() == token), "")
    entries.append({"asin": token, "parent_asin": parent, "fields": [{"字段": k, "值": v, "来源": "人工确认", "置信度": "高"} for k, v in clean_attributes.items()], "raw_input": source_text, "确认时间": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC"), "来源": "人工确认"})
    _write_json(overrides_path, {"版本": 1, "说明": "人工确认层：只追加，不覆盖西柚 MCP 原始数据；读取时优先级最高。", "更新时间": datetime.now(timezone.utc).isoformat(), "覆盖": entries})
    # 补充后的字段按评论分析流程重跑“归属 → 汇总 → 出表”：人工层只在读取时生效，
    # MCP 原始关系/商品数据一行不改；评论级模型分析不重跑（标签只依赖评论正文）。
    try:
        refreshed = refresh_variant_attribution_and_reports(job_id)
    except Exception as exc:
        _update(job_id, metrics={**(get_job(job_id) or {}).get("metrics", {}), "variant_override_report_stale": True}, message="人工变体已保存，但报告重出失败；请重试刷新", error=_safe_error_message(exc, 500))
        return {"job_id": job_id, "asin": token, "attributes": clean_attributes, "source": "人工确认", "cache_file": str(overrides_path), "report_stale": True, "message": "人工变体已保存；报告重出失败，旧报告不可作为最终结果"}
    return {
        "job_id": job_id, "asin": token, "attributes": clean_attributes, "source": "人工确认",
        "cache_file": str(overrides_path), "report_stale": bool(refreshed.get("report_stale")),
        "downloads": refreshed.get("downloads"), "counts": refreshed.get("counts"),
        "changed_asins": refreshed.get("changed_asins") or [], "message": refreshed.get("message"),
    }


def _apply_alex_scope_mode(records: list[dict[str, Any]], report: dict[str, Any], scope_mode: str) -> list[dict[str, Any]]:
    """为未携带 ASIN 的材料应用用户明确选择的任务范围。"""
    if scope_mode not in {"product", "product_and_competitors", "source_asin"}:
        raise ValueError("问答分析范围无效")
    unresolved = [item for item in records if item.get("scope_status") == "归属不明"]
    if scope_mode == "source_asin":
        if unresolved:
            raise ValueError(f"有 {len(unresolved)} 条材料没有可识别的 ASIN；请选择“仅产品”或“产品与竞品”，或补充 ASIN 后重试")
        return records
    aggregate_asins = {
        str(row.get("asin") or "").upper().strip()
        for row in (report.get("aggregates") or []) if isinstance(row, dict) and row.get("asin")
    }
    product = str(report.get("产品ASIN") or "").upper().strip()
    members = {str(value).upper().strip() for value in (report.get("产品成员ASIN") or []) if str(value).strip()}
    competitors = {str(value).upper().strip() for value in (report.get("竞品ASIN") or []) if str(value).strip()}
    allowed = aggregate_asins if scope_mode == "product_and_competitors" else ((members | {product}) & aggregate_asins)
    if not allowed:
        raise ValueError("当前任务结构化结果没有可用于该范围的 ASIN 评论标签")
    scope_name = "产品与竞品" if scope_mode == "product_and_competitors" else "仅产品"
    output: list[dict[str, Any]] = []
    for source in records:
        item = dict(source)
        if item.get("scope_status") == "归属不明":
            item["parent_asin"] = product if scope_mode == "product" else ""
            item["scope_child_asins"] = "、".join(sorted(allowed))
            item["scope_status"] = "任务全体" if scope_mode == "product_and_competitors" else "任务产品"
            item["asin_path"] = f"当前任务 > {scope_name}"
            item["scope_display"] = f"{scope_name}（{len(allowed)} 个有评论标签的 ASIN）"
        output.append(item)
    return output


def _alex_dynamic_scope(report: dict[str, Any], scope_mode: str, filter_query: str = "") -> dict[str, Any]:
    """Resolve a user phrase against provider-derived attributes; never guess or fall back to all rows."""
    if scope_mode not in {"product", "product_and_competitors"}:
        raise ValueError("问答分析范围无效")
    catalog = [
        row for row in (report.get("子体分类概览") or [])
        if isinstance(row, dict) and str(row.get("子ASIN") or "") not in {"", "未归属"}
    ]
    # 已取消产品/竞品区分，所有ASIN一视同仁，全部参与匹配
    if scope_mode not in {"product", "product_and_competitors"}:
        scope_mode = "product"
    query = str(filter_query or "").strip()
    if not query:
        selected, criteria = catalog, []
    else:
        selected, criteria = _select_variant_rows(catalog, query)
        if not criteria:
            raise ValueError("未从当前任务的动态属性中识别出筛选条件；请明确属性和值后重试")
        if not selected:
            raise ValueError(f"筛选条件没有匹配任何子体：{' + '.join(criteria)}；已停止生成，不会回退到全量")
    aggregate_asins = {
        str(row.get("asin") or "").upper().strip()
        for row in (report.get("aggregates") or []) if isinstance(row, dict) and row.get("asin")
    }
    selected_asins = sorted({str(row.get("子ASIN") or "").upper().strip() for row in selected} & aggregate_asins)
    if query and not selected_asins:
        raise ValueError("匹配到的子体没有可用评论分析数据；已停止生成，不会使用其他型号代替")
    matched_reviews = sum(int(row.get("归属评论数") or 0) for row in selected if str(row.get("子ASIN") or "").upper().strip() in selected_asins)
    return {
        "filter_query": query,
        "criteria": criteria,
        "matched_asins": selected_asins,
        "matched_variants": len(selected),
        "total_variants": len(catalog),
        "excluded_variants": max(0, len(catalog) - len(selected)),
        "matched_reviews": matched_reviews,
        "low_sample_warning": bool(query and matched_reviews < 30),
    }


def preview_alex_qa_scope(job_id: str, scope_mode: str = "product", filter_query: str = "") -> dict[str, Any]:
    result_path = _job_dir(job_id) / _DOWNLOADS["json"][0]
    if not result_path.is_file():
        raise ValueError("评论分析尚未完成，无法预览筛选范围")
    report = json.loads(result_path.read_text(encoding="utf-8"))
    if not isinstance(report, dict):
        raise ValueError("评论分析结构化结果无效")
    return _alex_dynamic_scope(report, scope_mode, filter_query)


def _restrict_alex_records_to_asins(records: list[dict[str, Any]], allowed_asins: set[str], scope_label: str) -> list[dict[str, Any]]:
    """Keep stored source material intact while restricting the generated artifact."""
    output: list[dict[str, Any]] = []
    for source in records:
        item = dict(source)
        leaf = str(item.get("leaf_asin") or item.get("asin") or "").upper().strip()
        if leaf and item.get("scope_status") in {"子体明确", "独立ASIN明确"}:
            if leaf not in allowed_asins:
                continue
        else:
            existing = {value for value in str(item.get("scope_child_asins") or "").upper().split("、") if value}
            narrowed = sorted((existing & allowed_asins) if existing else allowed_asins)
            if not narrowed:
                continue
            item["scope_child_asins"] = "、".join(narrowed)
            item["scope_status"] = "动态属性筛选"
            item["scope_display"] = f"{scope_label}（{len(narrowed)} 个有评论标签的子ASIN）"
            item["asin_path"] = f"当前任务 > {scope_label}"
        output.append(item)
    if not output:
        raise ValueError("筛选后没有可用于交叉验证的 Rufus/Alex 材料；原始材料未删除")
    return output


def _request_alex_classification(batch: list[dict[str, Any]], label_catalog: list[dict[str, Any]], model_choice: str = "") -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """逐条分类，单条失败不终止整个流程。返回(成功结果, 失败列表)。"""
    classified: list[dict[str, Any]] = []
    failed: list[dict[str, Any]] = []
    for record in batch:
        qa_id = str(record.get("qa_id") or "unknown")
        try:
            candidates = _alex_candidate_labels(record, label_catalog)
            result = _request_alex_classification_inner([record], candidates, model_choice)
            classified.extend(result)
        except Exception as exc:
            failed.append({
                "qa_id": qa_id,
                "question": str(record.get("question") or "")[:100],
                "error": str(exc)[:200],
                "status": "failed",
            })
    return classified, failed


def _alex_candidate_labels(
    record: dict[str, Any],
    label_catalog: list[dict[str, Any]],
    *,
    max_total: int = 24,
    fallback_per_type: int = 2,
) -> list[dict[str, Any]]:
    """按当前问答检索小型候选集；无明显词面匹配时保留各类型高频标签。"""
    text = " ".join(str(record.get(key) or "") for key in ("question", "answer", "model", "dynamic_attributes")).lower()
    compact_text = re.sub(r"\s+", "", text)
    scored: list[tuple[float, int, int, dict[str, Any]]] = []
    by_type: defaultdict[str, list[tuple[int, dict[str, Any]]]] = defaultdict(list)
    for index, item in enumerate(label_catalog):
        label = str(item.get("标签") or "").strip()
        if not label:
            continue
        mentions = int(item.get("提及数") or 0)
        label_lower = label.lower()
        compact_label = re.sub(r"\s+", "", label_lower)
        overlap = 1.0 if compact_label and compact_label in compact_text else difflib.SequenceMatcher(None, compact_label, compact_text).ratio()
        scored.append((overlap, mentions, -index, item))
        by_type[str(item.get("类型") or "其他")].append((mentions, item))

    chosen: list[dict[str, Any]] = []
    seen: set[str] = set()

    def add(item: dict[str, Any]) -> None:
        label = str(item.get("标签") or "")
        if label and label not in seen and len(chosen) < max_total:
            seen.add(label)
            chosen.append(item)

    # 先保留明显相关项，再用各评论类型的高频标签兜底，防止跨品类时候选集为空。
    for score, _mentions, _index, item in sorted(scored, reverse=True, key=lambda value: value[:3]):
        if score < 0.18:
            break
        add(item)
    for rows in by_type.values():
        for _mentions, item in sorted(rows, reverse=True, key=lambda value: value[0])[:fallback_per_type]:
            add(item)
    return chosen


def _request_alex_classification_inner(batch: list[dict[str, Any]], label_catalog: list[dict[str, Any]], model_choice: str = "") -> list[dict[str, Any]]:
    if len(batch) != 1:
        raise ValueError("Alex问答分类必须逐条执行")
    settings = get_settings()
    prompt = (
        "你负责把一条真实的 Rufus/Alex 购买前消费者问答拆分和分类。\n"
        "只能使用输入数据，不得补充产品常识。痛点=必须满足且失败会造成差评/退货/核心任务失败；"
        "爽点=超出基本预期并推动好评；痒点=锦上添花、缺失通常不造成核心失败。三类必须互斥。\n"
        "规格、价格、包装、容量等比较材料本身只表示购买决策信息需求，通常归为痒点；"
        "只有材料明确出现失败、损坏、退货、无法完成核心任务等负面事实时才归为痛点。\n"
        "重要：若问答被分类为痛点，related_review_labels 必须优先选择类型为 pain_point 或 unmet_need 的候选差评标签；"
        "候选存在差评类标签时必须至少选择一个，禁止只选 selling_point 好评类标签。\n"
        "不要输出 JSON、Markdown、解释或任何多余文字。每个主题只输出一行，严格按照以下格式：\n"
        "第一列必须是字面量三个字母：ITEM\n"
        "然后用真正的制表符分隔，共7列：\n"
        "ITEM <制表符> qa_id <制表符> 需求分类 <制表符> 需求母标签 <制表符> 评论标签 <制表符> 验证状态 <制表符> 置信度\n"
        "其中：需求分类只能是痛点/爽点/痒点；验证状态只能是评论支持/问答需求/冲突/无法验证；"
        "评论标签多个用中文顿号、分隔，没有标签时为空；置信度是0到1之间的小数。\n"
        "当一个回答或调研材料包含多个彼此独立的需求主题时，按主题拆成2至5行并复用同一qa_id，"
        "不得把价格、规格、包装、性能等不同主题压成一行；没有匹配评论时评论标签留空。\n\n"
        f"候选评论标签：{json.dumps(label_catalog, ensure_ascii=False, separators=(',', ':'))}\n"
        f"Rufus/Alex问答：{json.dumps(batch, ensure_ascii=False, separators=(',', ':'))}"
    )
    import requests
    last_error: Exception | None = None
    delim_errors: list[str] = []
    # 根据悬浮窗选择的模型，选不同的 endpoint 和 model_id
    is_deepseek = model_choice in {'deepseek_v4_1_flash', 'deepseek_v4_flash'}
    if is_deepseek:
        endpoint = settings.deepseek_base_url
        model_id = settings.deepseek_flash_model_id
        api_key = settings.deepseek_api_key
        if not api_key:
            raise ValueError('云端模型未配置：后端缺少 DEEPSEEK_API_KEY，请联系管理员')
        headers = {'Authorization': f'Bearer {api_key}'}
    else:
        endpoint = settings.review_intelligence_model_endpoint
        model_id = settings.review_intelligence_model_id
        headers = {}
    attempt_diagnostics: list[str] = []
    for attempt_index in range(3):
        try:
            # 第 3 次是严格重试：上一次解析失败时明确要求只输出定界符行，
            # 避免模型继续用 JSON/Markdown 表格/带解释的格式导致再次失败。
            attempt_prompt = prompt if attempt_index == 0 else (
                prompt + "\n注意：上一次输出无法解析。只输出制表符分隔的 ITEM 行，"
                "不要输出 JSON、Markdown 表格、编号、代码块或任何解释文字。"
            )
            payload = {
                "model": model_id,
                "messages": [{"role": "user", "content": attempt_prompt}],
                "stream": False,
            }
            if is_deepseek:
                payload.update({"temperature": 0.1, "max_tokens": 8000})
            else:
                # 本地 Qwen 模型，关闭 json 强制格式，让它按 ITEM 定界符输出
                payload.update({"options": {"temperature": 0.1, "num_predict": 5000}})
            response = requests.post(
                endpoint,
                json=payload,
                headers=headers,
                timeout=300,
            )
            http_status = response.status_code
            response.raise_for_status()
            envelope = response.json()
            content = _model_message_text(envelope, is_deepseek=is_deepseek)
            content_len = len(content)
            finish_reason = str((envelope.get("choices") or [{}])[0].get("finish_reason") or "unknown")
            delim_error: Exception | None = None
            try:
                items = _alex_delimited_items(content)
            except ValueError as exc:
                delim_error = exc
                delim_errors.append(str(exc)[:100])
                # 兼容旧模型仍返回 JSON 的情况
                parsed = _model_json_object(content)
                items = _alex_classification_items(parsed)
            candidate_labels = {str(value.get("标签") or "") for value in label_catalog}
            for item in items:
                if str(item.get("demand_type") or "") not in _ALEX_DEMAND_TYPES:
                    raise ValueError("模型返回了无效的需求类型")
                if str(item.get("validation_status") or "") not in _ALEX_VALIDATION_STATES:
                    raise ValueError("模型返回了无效的验证状态")
                if not isinstance(item.get("related_review_labels"), list):
                    raise ValueError("模型相关评论标签必须是数组")
                item["related_review_labels"] = [
                    str(value) for value in item["related_review_labels"] if str(value) in candidate_labels
                ]
                try:
                    score = float(item.get("confidence_score"))
                except (TypeError, ValueError) as exc:
                    raise ValueError("模型置信度必须是0到1之间的数字") from exc
                if not 0 <= score <= 1:
                    raise ValueError("模型置信度必须是0到1之间的数字")
                label = str(item.get("demand_label") or "").strip()
                if not label:
                    raise ValueError("模型需求母标签为空")
                demand_type = str(item.get("demand_type") or "")
                item.setdefault("topic_question", str(batch[0].get("question") or f"{label}相关问题").strip())
                item.setdefault("topic_answer_summary", str(batch[0].get("answer") or "").strip()[:500])
                # P1-1: 更具体的改进建议
                negative_count = int(item.get("negative_review_count") or 0)
                positive_count = int(item.get("positive_review_count") or 0)
                if demand_type == "痛点":
                    if negative_count > 0:
                        improvement = f"针对“{label}”问题，优先改进产品设计，消除差评来源（已有{negative_count}条差评提及）"
                    else:
                        improvement = f"关注“{label}”潜在问题，提前优化产品设计，预防差评（评论中未发现直接证据）"
                elif demand_type == "爽点":
                    if positive_count > 0:
                        improvement = f"保持并强化“{label}”优势，继续提升用户好评（已有{positive_count}条好评提及）"
                    else:
                        improvement = f"可将“{label}”作为卖点宣传，验证用户偏好（评论中未发现直接证据）"
                else:  # 痒点
                    improvement = f"评估“{label}”提升空间，可作为产品迭代方向（评论中未发现直接证据）"
                item.setdefault("improvement", improvement)
                item.setdefault("product_fact_status", "未提供事实")
                item.setdefault("product_fact_basis", "")
            expected = {str(item["qa_id"]) for item in batch}
            actual = {str(item.get("qa_id") or "") for item in items if isinstance(item, dict)}
            counts = Counter(str(item.get("qa_id") or "") for item in items if isinstance(item, dict))
            if actual != expected or any(counts[qa_id] < 1 or counts[qa_id] > 5 for qa_id in expected):
                raise ValueError("模型未完整返回本批全部问答")
            return items
        except Exception as exc:
            last_error = exc
            # 记录脱敏的响应状态信息（只有长度/结束原因/形状，不含模型正文）
            try:
                req_details = f"HTTP={http_status}, content_len={content_len}, finish={finish_reason}"
            except NameError:
                req_details = "请求未完成"
            shape = "无响应体"
            try:
                text = str(content or "")
                head = text.strip()[:1] or "空"
                shape = (
                    f"首字符={head}；行数={len(text.splitlines())}；"
                    f"含ITEM={('ITEM' in text)}；含{{={('{' in text)}"
                )
            except NameError:
                pass
            attempt_diagnostics.append(f"第{attempt_index + 1}次：{req_details}；{shape}")
    delim_summary = "; ".join(delim_errors[-2:]) or "无"
    attempt_summary = " | ".join(attempt_diagnostics[-3:]) or "无响应诊断"
    raise ValueError(
        f"Alex问答分类连续失败3次（第3次为严格重试）。{req_details}。"
        f"JSON错误={_safe_error_message(last_error)}；"
        f"定界符错误={delim_summary}；响应诊断={attempt_summary}"
    )


def _backfill_negative_labels_for_pain(item: dict[str, Any], label_rows: dict[str, list[dict[str, Any]]]) -> None:
    """痛点问答若未关联任何差评类标签，按语义相似度自动补选候选中的差评标签（模型漏选兜底）。"""
    if str(item.get("demand_type") or "") != "痛点":
        return
    related = [str(value) for value in (item.get("related_review_labels") or [])]
    has_negative = any(
        row.get("type") in {"pain_point", "unmet_need"}
        for label in related for row in label_rows.get(label, [])
    )
    if has_negative:
        return
    negative_candidates: list[tuple[str, int]] = []
    seen: set[str] = set()
    for label, rows in label_rows.items():
        if label in seen:
            continue
        if any(row.get("type") in {"pain_point", "unmet_need"} for row in rows):
            seen.add(label)
            total = sum(int(row.get("mention_count") or 0) for row in rows)
            negative_candidates.append((label, total))
    if not negative_candidates:
        return
    anchor = str(item.get("demand_label") or "")
    related_text = " ".join(related)
    def score(candidate: tuple[str, int]) -> tuple[float, int]:
        label = candidate[0]
        return max(
            difflib.SequenceMatcher(None, label, anchor).ratio(),
            difflib.SequenceMatcher(None, label, related_text).ratio(),
        ), candidate[1]
    negative_candidates.sort(key=score, reverse=True)
    best, _ = negative_candidates[0]
    if best not in related:
        item["related_review_labels"] = [*related, best]
        item.setdefault("_backfilled_labels", []).append(best)


def _aggregate_alex_insights(
    classified: list[dict[str, Any]],
    records_by_id: dict[str, dict[str, Any]],
    label_rows: dict[str, list[dict[str, Any]]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    enriched: list[dict[str, Any]] = []
    grouped: dict[tuple[str, str], dict[str, Any]] = {}
    topic_counts: Counter[str] = Counter()
    for item in classified:
        qa_id = str(item.get("qa_id") or "")
        original = dict(records_by_id[qa_id])
        demand_type = str(item.get("demand_type") or "")
        if demand_type not in _ALEX_DEMAND_TYPES:
            raise ValueError(f"{qa_id} 的需求分类无效")
        label = str(item.get("demand_label") or "").strip()
        if not label:
            raise ValueError(f"{qa_id} 的需求母标签为空")
        _backfill_negative_labels_for_pain(item, label_rows)
        related = [str(value) for value in (item.get("related_review_labels") or []) if str(value) in label_rows]
        scope_status = str(original.get("scope_status") or "归属不明")
        allowed_asins: set[str] = set()
        if scope_status in {"子体明确", "独立ASIN明确"}:
            allowed_asins.add(str(original.get("leaf_asin") or original.get("asin") or "").upper())
        elif scope_status in {"父体共享", "任务产品", "任务全体", "动态属性筛选"}:
            allowed_asins.update(str(original.get("scope_child_asins") or "").upper().split("、"))
        elif original.get("scope_child_asins"):
            # 新增的动态范围状态也必须按已解析的子 ASIN 约束证据，避免状态枚举扩展后再次漏证据。
            allowed_asins.update(str(original.get("scope_child_asins") or "").upper().split("、"))
        allowed_asins.discard("")
        evidence_ids: list[str] = []
        review_mentions = negative = positive = 0
        negative_labels: dict[str, int] = {}
        positive_labels: dict[str, int] = {}
        matched_row_keys: set[tuple[str, str]] = set()
        for related_label in related:
            for row in label_rows[related_label]:
                row_asin = str(row.get("asin") or "").upper()
                if not allowed_asins or row_asin not in allowed_asins:
                    continue
                matched_row_keys.add((related_label, row_asin))
                count = int(row.get("mention_count") or 0)
                review_mentions += count
                if row.get("type") in {"pain_point", "unmet_need"}:
                    negative += count
                    if count > 0:
                        negative_labels[related_label] = negative_labels.get(related_label, 0) + count
                elif row.get("type") == "selling_point":
                    positive += count
                    if count > 0:
                        positive_labels[related_label] = positive_labels.get(related_label, 0) + count
                # 只有当前 ASIN 匹配的行，才把它的证据 ID 加进来，避免混入其他 ASIN 的证据
                evidence_ids.extend(str(value) for value in (row.get("evidence_review_keys") or []))
        validation = str(item.get("validation_status") or "")
        if validation not in _ALEX_VALIDATION_STATES:
            validation = "评论支持" if related else "问答需求"
        if validation in {"强验证", "评论支持", "冲突"} and not matched_row_keys:
            validation = "问答需求"
        elif validation == "强验证":
            validation = "评论支持"
        elif matched_row_keys and validation in {"问答需求", "无法验证"}:
            validation = "评论支持"
        conflict_reason = ""
        if negative > 0 and positive > 0:
            validation = "冲突"
            conflict_reason = f"同一需求同时匹配差评证据{negative}条与好评证据{positive}条，需结合具体规格核对"
        elif demand_type == "痛点" and negative == 0:
            validation = "冲突" if positive > 0 else "问答需求"
            if positive > 0:
                conflict_reason = "问答被判为痛点，但当前范围只匹配到好评证据"
        elif demand_type == "爽点" and positive == 0:
            validation = "冲突" if negative > 0 else "问答需求"
            if negative > 0:
                conflict_reason = "问答被判为爽点，但当前范围只匹配到差评证据"
        fact_status = str(item.get("product_fact_status") or "未提供事实")
        if fact_status not in {"事实支持", "事实冲突", "未提供事实"}:
            fact_status = "未提供事实"
        fact_basis = str(item.get("product_fact_basis") or "").strip()
        if fact_status == "事实冲突":
            validation = "冲突"
            conflict_reason = "；".join(filter(None, [conflict_reason, f"商品属性冲突：{fact_basis or '模型未给出依据'}"]))
        score = max(0.0, min(1.0, float(item.get("confidence_score") or 0)))
        confidence = "高" if score >= 0.9 else "中（待确认）" if score >= 0.7 else "低（风险提示）"
        topic_counts[qa_id] += 1
        topic_question = str(item.get("topic_question") or "").strip() or f"{label}相关问题"
        topic_answer = str(item.get("topic_answer_summary") or "").strip()
        if not topic_answer:
            topic_answer = str(original.get("answer") or "").strip()[:500]
        original.update({
            "topic_id": f"{qa_id}-{topic_counts[qa_id]:02d}",
            "source_qa_id": qa_id,
            "topic_question": topic_question,
            "topic_answer_summary": topic_answer,
            "demand_type": demand_type, "demand_label": label,
            "related_review_labels": "、".join(related),
            "review_evidence_ids": "、".join(dict.fromkeys(evidence_ids)),
            "negative_review_count": negative,
            "positive_review_count": positive,
            "review_mention_count": review_mentions,
            "negative_review_summary": "；".join(f"{name}（{count}条）" for name, count in sorted(negative_labels.items(), key=lambda value: (-value[1], value[0]))) or "无匹配差评证据",
            "positive_review_summary": "；".join(f"{name}（{count}条）" for name, count in sorted(positive_labels.items(), key=lambda value: (-value[1], value[0]))) or "无匹配好评证据",
            "evidence_status": validation, "confidence": confidence,
            "product_fact_status": fact_status, "product_fact_basis": fact_basis,
            "conflict_reason": conflict_reason,
        })
        enriched.append(original)
        key = (demand_type, label)
        group = grouped.setdefault(key, {
            "demand_type": demand_type, "demand_label": label, "question_count": 0,
            "negative_review_count": 0, "positive_review_count": 0, "review_mention_count": 0,
            "parent_asins": set(), "asins": set(), "models": set(), "review_evidence_ids": set(),
            "review_labels": set(), "review_scope_rows": set(),
            "validation_states": [], "confidences": [], "representative_question": "",
            "representative_answer": "", "improvement": str(item.get("improvement") or "").strip(),
            "negative_review_summaries": set(), "positive_review_summaries": set(), "scope_displays": set(),
            "fact_states": [], "fact_bases": set(), "conflict_reasons": set(),
        })
        group["question_count"] += 1
        group["review_labels"].update(related)
        group["review_scope_rows"].update(matched_row_keys)
        for field, target in (("parent_asin", "parent_asins"), ("asin", "asins"), ("model", "models")):
            if original.get(field):
                group[target].add(str(original[field]))
        group["review_evidence_ids"].update(evidence_ids)
        group["validation_states"].append(validation)
        group["fact_states"].append(fact_status)
        if fact_basis:
            group["fact_bases"].add(fact_basis)
        if conflict_reason:
            group["conflict_reasons"].add(conflict_reason)
        if original.get("scope_display") or original.get("asin_path"):
            group["scope_displays"].add(str(original.get("scope_display") or original.get("asin_path")))
        group["confidences"].append(score)
        group["representative_question"] = group["representative_question"] or topic_question
        group["representative_answer"] = group["representative_answer"] or topic_answer
        if original.get("negative_review_summary") != "无匹配差评证据":
            group["negative_review_summaries"].add(str(original["negative_review_summary"]))
        if original.get("positive_review_summary") != "无匹配好评证据":
            group["positive_review_summaries"].add(str(original["positive_review_summary"]))
    insights: list[dict[str, Any]] = []
    base_score = {"痛点": 300, "爽点": 200, "痒点": 100}
    status_rank = {"冲突": 5, "强验证": 4, "评论支持": 3, "问答需求": 2, "无法验证": 1}
    for group in grouped.values():
        negative = positive = review_count = 0
        evidence_ids: set[str] = set(group["review_evidence_ids"])
        for related_label, row_asin in group["review_scope_rows"]:
            for row in label_rows.get(related_label, []):
                if str(row.get("asin") or "").upper() != row_asin:
                    continue
                count = int(row.get("mention_count") or 0)
                review_count += count
                if row.get("type") in {"pain_point", "unmet_need"}:
                    negative += count
                elif row.get("type") == "selling_point":
                    positive += count
                evidence_ids.update(str(value) for value in (row.get("evidence_review_keys") or []))
        group["negative_review_count"] = negative
        group["positive_review_count"] = positive
        group["review_mention_count"] = review_count
        q_count = int(group["question_count"])
        aligned_review_count = (
            negative if group["demand_type"] == "痛点"
            else positive if group["demand_type"] == "爽点"
            else review_count
        )
        importance = base_score[group["demand_type"]] + min(40, q_count * 5) + min(40, aligned_review_count)
        status = max(group["validation_states"], key=lambda value: status_rank.get(value, 0))
        avg_confidence = sum(group["confidences"]) / max(1, len(group["confidences"]))
        insights.append({
            **{key: value for key, value in group.items() if key not in {"parent_asins", "asins", "models", "review_evidence_ids", "review_labels", "review_scope_rows", "validation_states", "confidences", "negative_review_summaries", "positive_review_summaries", "scope_displays", "fact_states", "fact_bases", "conflict_reasons"}},
            "parent_asins": "、".join(sorted(group["parent_asins"])),
            "asins": "、".join(sorted(group["asins"])),
            "models": "、".join(sorted(group["models"])),
            "scope_display": "、".join(sorted(group["scope_displays"])),
            "review_evidence_ids": "、".join(sorted(evidence_ids)),
            "negative_review_summary": "；".join(sorted(group["negative_review_summaries"])) or "无匹配差评证据",
            "positive_review_summary": "；".join(sorted(group["positive_review_summaries"])) or "无匹配好评证据",
            "validation_status": status,
            "product_fact_status": "事实冲突" if "事实冲突" in group["fact_states"] else "事实支持" if "事实支持" in group["fact_states"] else "未提供事实",
            "product_fact_basis": "；".join(sorted(group["fact_bases"])),
            "conflict_reason": "；".join(sorted(group["conflict_reasons"])),
            "confidence": "高" if avg_confidence >= 0.9 else "中（待确认）" if avg_confidence >= 0.7 else "低（风险提示）",
            "priority": "P0" if group["demand_type"] == "痛点" else "P1" if group["demand_type"] == "爽点" else "P2",
            "importance_score": importance,
        })
    insights.sort(key=lambda item: (-int(item["importance_score"]), str(item["demand_label"])))
    return enriched, insights


def _write_rufus_alex_workbook(path: Path, report: dict[str, Any], job_id: str = "") -> None:
    """生成Rufus最终问答文件，干净正确，所有字段都有值。"""
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    workbook = Workbook()
    workbook.remove(workbook.active)
    header_fill = PatternFill("solid", fgColor="FF1F4E78")
    header_font = Font(color="FFFFFFFF", bold=True)
    pain_fill = PatternFill("solid", fgColor="FFFCE4D6")
    sell_fill = PatternFill("solid", fgColor="FFE2EFDA")
    itch_fill = PatternFill("solid", fgColor="FFFFF2CC")
    yellow_fill = PatternFill("solid", fgColor="FFFFF2CC")

    def clean(v):
        if v is None:
            return ""
        s = str(v)
        s = re.sub(r'[\x00-\x1f\x7f]', ' ', s)
        s = re.sub(r'\s+', ' ', s).strip()
        return s

    def add_sheet(name, purpose, headers, rows, widths, fills=None):
        sheet = workbook.create_sheet(name)
        sheet.append([name])
        sheet.append([purpose])
        sheet.append([])
        sheet.append([clean(h) for h in headers])
        for ri, row in enumerate(rows):
            sheet.append([clean(c) for c in row])
            if fills and ri in fills:
                for c in range(1, len(headers)+1):
                    sheet.cell(row=sheet.max_row, column=c).fill = fills[ri]
            sheet.row_dimensions[sheet.max_row].height = 32
        sheet.merge_cells(start_row=1, start_column=1, end_row=1, end_column=len(headers))
        sheet["A1"].font = Font(size=16, bold=True, color="FF1F4E78")
        sheet["A2"].font = Font(size=10, color="FF475569")
        sheet.row_dimensions[1].height = 28
        for cell in sheet[4]:
            cell.fill = header_fill
            cell.font = header_font
            cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        sheet.row_dimensions[4].height = 28
        for row in sheet.iter_rows(min_row=5):
            for cell in row:
                cell.alignment = Alignment(vertical="top", wrap_text=True, horizontal="left")
                cell.font = Font(name="微软雅黑", size=10)
                if cell.column <= 2:
                    cell.number_format = '@'
        for i, w in enumerate(widths, 1):
            sheet.column_dimensions[get_column_letter(i)].width = w + (10 if w > 40 else 0)
        sheet.freeze_panes = "A5"
        return sheet

    insights = list(report.get("Alex需求洞察") or [])
    aggregates = list(report.get("aggregates") or [])
    evidence = list(report.get("evidence") or [])
    qa_items = list(report.get("Alex问答") or [])

    # 交叉验证用的是 Alex 问答侧母标签，证据索引用的是评论聚合侧 canonical_zh——两套词表对不上，
    # 所以按"洞察自带的证据编号"建组（实测洞察侧编号 100% 能在 evidence 里命中）。
    def _ids_of(item: dict[str, Any]) -> list[str]:
        raw = item.get("review_evidence_ids") or item.get("evidence_ids") or []
        if isinstance(raw, str):
            raw = raw.replace("，", "、").split("、")
        return [str(x).strip() for x in raw if str(x).strip()]

    def _review_mother_label(item: dict[str, Any]) -> str:
        """优先使用证据对应的评论母标签，避免问答主题与评论母标签各自漂移。"""
        ids = _ids_of(item)
        labels = []
        for evidence_id in ids:
            evidence_row = ev_by_id.get(evidence_id) if 'ev_by_id' in locals() else None
            label = clean((evidence_row or {}).get("canonical_zh", "") or (evidence_row or {}).get("mother_label", ""))
            if label and label not in labels:
                labels.append(label)
        if len(labels) == 1:
            return labels[0]
        return clean(item.get("demand_label", "")) or clean(item.get("label", "")) or clean(item.get("topic_question", "") or item.get("representative_question", ""))[:20]

    ev_by_id: dict[str, dict[str, Any]] = {}
    for e in evidence:
        for key in ("stable_evidence_id", "display_evidence_id", "evidence_id"):
            v = clean(e.get(key, ""))
            if v and v not in ev_by_id:
                ev_by_id[v] = e
    insight_ids: dict[str, list[str]] = {}

    # 预加载母标签到细标签映射
    label_map = {}
    for a in aggregates:
        lab = clean(a.get("canonical_zh",""))
        if lab:
            fine = [clean(x.get("fine_label_zh","")) for x in (a.get("fine_labels") or []) if x.get("fine_label_zh")]
            label_map[lab] = "、".join(fine[:5])
    for e in evidence:
        lab = clean(e.get("canonical_zh","") or e.get("mother_label",""))
        fine = clean(e.get("fine_label_zh","") or e.get("fine_label",""))
        if lab and fine:
            existing = set(label_map.get(lab,"").split("、"))
            existing.add(fine)
            label_map[lab] = "、".join(list(existing)[:8])

    def get_fine(lab, block_type="", it=None):
        # 严格匹配母标签+分块类型对应的细标签，优先从insight自带的review_labels取
        if not lab:
            return "暂未匹配到细标签"
        # 优先从当前insight的review_labels/related_review_labels取，这是最准确的
        if it is not None:
            rl = it.get("review_labels") or it.get("related_review_labels") or ""
            if rl:
                if isinstance(rl, list):
                    fine_list = [clean(x) for x in rl if x]
                else:
                    fine_list = [clean(x) for x in str(rl).replace("，","、").split("、") if x.strip()]
                if fine_list:
                    return "、".join(fine_list[:5])
        # 再从aggregates里找对应类型和母标签的细标签
        type_map = {"痛点": "pain_point", "爽点": "selling_point", "痒点": "unmet_need", "场景": "scenario"}
        target_type = type_map.get(block_type, "")
        for a in aggregates:
            if clean(a.get("canonical_zh", "")) != lab:
                continue
            agg_type = clean(a.get("type", ""))
            # 指定了分块类型时，跳过类型不符的聚合项，避免细标签串类型
            if target_type and agg_type and agg_type != target_type:
                continue
            fine = [clean(x.get("fine_label_zh", "")) for x in (a.get("fine_labels") or []) if x.get("fine_label_zh")]
            if fine:
                return "、".join(fine[:5])
        # 最后从证据里找该母标签下的所有细标签，避免大量暂未匹配
        ev_fines = []
        for e in evidence:
            if clean(e.get("canonical_zh","") or e.get("mother_label","")) == lab:
                fl = clean(e.get("fine_label_zh","") or e.get("fine_label",""))
                if fl and fl not in ev_fines:
                    ev_fines.append(fl)
        if ev_fines:
            return "、".join(ev_fines[:5])
        return "暂无细分标签"

    def get_core(text, lab=""):
        if not text:
            return lab or "需求描述"
        t = str(text)
        # 彻底去掉所有购买前关注总结前缀，不管中文英文括号
        t = re.sub(r'[（(]购买前关注总结[）)]', '', t)
        t = re.sub(r'\s*购买前关注总结\s*', '', t)
        # 去掉末尾的省略号半截
        t = re.sub(r'[。？！\n].*$', '', t).strip()
        t = t.rstrip('…').rstrip('.').rstrip('。').strip()
        # 不截断，直接用完整清洗后的文本
        return t[:120] if t else lab or "需求描述"

    # 评论侧母标签 → 聚合项（拿英文对照 + 该标签的评论证据）
    agg_by_zh: dict[str, dict[str, Any]] = {}
    for a in aggregates:
        zh_lab = clean(a.get("canonical_zh", ""))
        if zh_lab and zh_lab not in agg_by_zh:
            agg_by_zh[zh_lab] = a

    def insight_fines(item: dict[str, Any], limit: int = 5) -> str:
        """该结论引用评论里的主要细标签：按出现频次排序取前 N 个。

        原来按证据编号出现顺序取前 5 个，不同的评论集合很容易显示出同一串细标签，
        看起来就像"细标签一样却分成多条母标签"；按频次取能把各自的侧重区分开。
        """
        counts: dict[str, int] = {}
        first_seen: dict[str, int] = {}
        for position, one in enumerate(_ids_of(item)):
            fine = clean((ev_by_id.get(one) or {}).get("fine_label_zh", ""))
            if not fine:
                continue
            counts[fine] = counts.get(fine, 0) + 1
            first_seen.setdefault(fine, position)
        ranked = sorted(counts, key=lambda name: (-counts[name], first_seen[name]))
        return "、".join(ranked[:limit])

    def label_pair(item: dict[str, Any]) -> tuple[str, str]:
        """(英文, 中文)：用该结论关联的"评论侧标签摘要"（negative/positive_review_summary 里写的就是
        评论侧母标签），映射聚合项拿英文对照；再退到英文原评论摘录。保证两边都是真数据、每行不同。"""
        dt = clean(item.get("demand_type", ""))
        summary = clean(item.get("positive_review_summary") if dt == "爽点" else item.get("negative_review_summary"))
        zh_labels: list[str] = []
        if summary and "无匹配" not in summary:
            for part in re.split(r"[；;]", summary):
                name = re.sub(r"（\d+条）$|\(\d+\)$", "", part).strip()
                if name and name not in zh_labels:
                    zh_labels.append(name)
        en_labels = [clean((agg_by_zh.get(z) or {}).get("canonical_en", "")) for z in zh_labels]
        en_labels = [e for e in en_labels if e]
        if not en_labels:  # 退路：同一处证据的"英文原评论 + 它的中文翻译"（真配对，不拿问题原文当翻译）
            for one in _ids_of(item)[:5]:
                row = ev_by_id.get(one) or {}
                text = clean(row.get("evidence_quote") or row.get("original_review") or "")
                if text and any(ch.isascii() and ch.isalpha() for ch in text[:30]):
                    en_labels.append(text[:80])
                    pair_zh = clean(row.get("review_translation_zh") or "")
                    if pair_zh:
                        zh_labels = [pair_zh[:80]]
                    break
        if not zh_labels:  # 退路：代表性问题 / 改进建议
            fallback = clean(item.get("representative_question") or "") or clean(item.get("improvement") or "")[:40]
            zh_labels = [fallback]
        return "、".join(en_labels[:3]), "、".join(zh_labels[:3])

    # ---- 跨问答归并（修复：同一批评论被不同问答应答出多个近义母标签）----
    # 问答侧模型对每个问题独立命名需求，同一簇评论会被追问出 5 个近义母标签，
    # 表里看起来就是"细标签一模一样、母标签好几行"。这里按"引用的评论集合"归并：
    # 同一五维类型、引用同一批评论的结论合成一行；母标签优先采用评论侧规范词表里
    # 已有的名字（评论侧做过全局归并，问答侧没有），否则沿用模型给的名字。
    canonical_labels: set[str] = {clean(a.get("canonical_zh", "")) for a in aggregates if clean(a.get("canonical_zh", ""))}
    canonical_labels |= {clean(e.get("canonical_zh", "")) for e in evidence if clean(e.get("canonical_zh", ""))}
    merged: list[dict[str, Any]] = []
    merged_index: dict[tuple[str, tuple[str, ...]], dict[str, Any]] = {}
    for one_insight in insights:
        identifier = tuple(sorted(set(_ids_of(one_insight))))
        if not identifier:  # 问答侧结论（无评论证据）不参与归并，各自保留
            merged.append(dict(one_insight))
            continue
        key = (clean(one_insight.get("demand_type", "")), identifier)
        slot = merged_index.get(key)
        if slot is None:
            slot = dict(one_insight)
            slot["_source_questions"] = [clean(one_insight.get("representative_question", ""))]
            merged_index[key] = slot
            merged.append(slot)
            continue
        question = clean(one_insight.get("representative_question", ""))
        if question and question not in slot["_source_questions"]:
            slot["_source_questions"].append(question)
        old_label = clean(slot.get("demand_label", ""))
        new_label = clean(one_insight.get("demand_label", ""))
        if old_label not in canonical_labels and new_label in canonical_labels:
            slot["demand_label"] = new_label
    raw_insight_count = len(insights)
    insights = merged

    # 表1：交叉验证，每个洞察（已按引用评论归并）单独一行，不合并
    s1 = []
    f1 = {}
    order = {"痛点":0,"爽点":1,"痒点":2}
    # 先按分块排序，同块按证据数降序
    sorted_insights = sorted(insights, key=lambda it: (order.get(clean(it.get("demand_type","其他")),3), -(len(it.get("review_evidence_ids",[]) or it.get("evidence_ids",[]) or []))))
    skipped_no_evidence = 0
    seen_cross_pairs: set[str] = set()   # 不同需求落到同一评论维度时，给中文列标来源需求，避免看起来整列重复
    for it in sorted_insights:
        dt = clean(it.get("demand_type","其他"))
        lab = _review_mother_label(it)
        if not lab: continue
        en, zh = label_pair(it)
        if zh in seen_cross_pairs:
            zh = f"{zh}（对应需求：{lab}）"
        seen_cross_pairs.add(zh)
        ids = it.get("review_evidence_ids","") or it.get("evidence_ids","") or ""
        cnt = len([x for x in str(ids).replace("，","、").split("、") if x.strip()])
        if cnt == 0:
            # 问答侧结论（Alex/Rufus 可信度高）：没有评论证据也保留整行，标注"问答"来源，不丢信息
            skipped_no_evidence += 1
            if lab:
                five_q = "痛点" if dt=="痛点" else ("卖点" if dt=="爽点" else "未满足需求")
                row_en = en or "(Q&A-only insight: no matching English review text)"
                s1.append([dt, row_en, zh, five_q, lab, insight_fines(it) or "（问答侧结论，评论里未出现对应细标签）",
                           0, "问答", clean(it.get("representative_question",""))[:60], "（问答侧结论，无评论证据）"])
                if dt=="痛点": f1[len(s1)-1] = pain_fill
                elif dt=="爽点": f1[len(s1)-1] = sell_fill
                else: f1[len(s1)-1] = itch_fill
            continue
        # 记录该结论的证据编号，供证据索引精确建组（不靠标签名匹配）
        if lab:
            bucket = insight_ids.setdefault(lab, [])
            for one in _ids_of(it):
                if one not in bucket:
                    bucket.append(one)
        five = "痛点" if dt=="痛点" else ("卖点" if dt=="爽点" else "未满足需求")
        fine = insight_fines(it) or get_fine(lab, dt, it)
        # 来源问题：同一批评论会被多个问题同时问到，归并后把来源问题都列出来，
        # 让人看得出这行是几条问答结论合成的，而不是重复 bug。
        questions = [q for q in (it.get("_source_questions") or [clean(it.get("representative_question", ""))]) if q]
        src_q = "、".join(q[:40] for q in questions[:2])
        if len(questions) > 2:
            src_q += f" 等 {len(questions)} 个来源问题"
        src_q = src_q[:160]
        row = [dt, en, zh, five, lab, fine, cnt, "评论", src_q, f"查看 {cnt} 条证据"]
        s1.append(row)
        if dt=="痛点": f1[len(s1)-1] = pain_fill
        elif dt=="爽点": f1[len(s1)-1] = sell_fill
        else: f1[len(s1)-1] = itch_fill

    if skipped_no_evidence:
        s1.append(["说明", f"其中 {skipped_no_evidence} 条为问答侧结论（Alex/Rufus 可信度高），评论里暂无对应证据，已标注「数据来源=问答」保留",
                   "", "", "", "", 0, "问答", "", ""])
    cross_sheet = add_sheet("Rufus_Alex交叉验证", "痛点/爽点/痒点交叉验证（「数据来源」区分评论证据与问答结论；同一来源问题可派生多个需求）",
        ["分块","描述（英文原文）","描述（中文翻译）","五维类型","母标签","涉及细标签（去重）","评论提及数","数据来源","来源问题","证据导航"],
        s1, [10,50,35,12,25,45,12,10,40,20], f1)
    evidence_covered_insights = sum(1 for item in insights if _ids_of(item))
    evidence_coverage = (evidence_covered_insights / max(1, len(insights))) if insights else 0
    cross_sheet["A3"] = f"原始材料 {len(qa_items)} 条｜问答拆分主题 {raw_insight_count} 个 → 按引用评论归并后 {len(insights)} 条｜证据覆盖率 {evidence_coverage:.1%}｜评论提及数=该条实际引用的独立评论数（与证据索引块一致）"
    cross_sheet["A3"].font = Font(name="微软雅黑", size=10, color="FF475569")

    # 表2：评论总结，每个条目单独一行，不合并
    s2 = []
    sorted_rev = sorted(insights, key=lambda it: -len(it.get("review_evidence_ids",[]) or it.get("evidence_ids",[]) or []))
    seen_summary_labels: set[str] = set()
    seen_summary_points: set[str] = set()
    for it in sorted_rev:
        lab = _review_mother_label(it)
        if not lab: continue
        en, zh = label_pair(it)
        ids = it.get("review_evidence_ids","") or it.get("evidence_ids","") or ""
        cnt = len([x for x in str(ids).replace("，","、").split("、") if x.strip()])
        if cnt == 0: continue
        cur_dt = clean(it.get("demand_type",""))
        it_type = clean(it.get("demand_type",""))
        if lab in seen_summary_labels:   # 同一母标签只留一条（已按证据数降序，先到的证据最多）
            continue
        seen_summary_labels.add(lab)
        if en in seen_summary_points:    # 不同需求落到同一评论维度：标注来源需求，保留整行而不是丢掉
            en = f"{en}（对应需求：{lab}）"
        seen_summary_points.add(en)
        fine = insight_fines(it) or get_fine(lab, cur_dt, it)
        five_type = "痛点" if it_type=="痛点" else ("卖点" if it_type=="爽点" else "未满足需求")
        # 分类只分好评/差评：痒点=期待没被满足，归到差评侧（改进项）
        category = "好评" if it_type == "爽点" else "差评"
        s2.append([category, en, zh, five_type, lab, fine, cnt, f"查看 {cnt} 条证据"])
    # 改进建议：按卖点类型汇总，列与主表对齐（五维/母标签/细标签/评论数量/证据导航都要有）
    if insights:
        s2.append([""] * 8)
        s2.append(["改进建议（按卖点类型汇总）"] + [""] * 7)
        s2.append(["卖点类型", "卖点简述", "卖点依据/改进建议", "五维类型", "母标签", "细标签", "评论数量", "证据导航"])
        for kind_zh, tag in (("痛点", "必须满足"), ("爽点", "超预期"), ("痒点", "锦上添花")):
            # 没有评论证据的洞察不进这张表（否则会出现"提及0条/暂无细分标签"的空行）
            cands = [it for it in insights if clean(it.get("demand_type", "")) == kind_zh and _ids_of(it)]
            for idx, it in enumerate(sorted(cands, key=lambda it: -len(_ids_of(it)))[:3], 1):
                lab = clean(it.get("demand_label", ""))
                cnt = len(_ids_of(it))
                fine = insight_fines(it) or get_fine(lab, kind_zh, it)
                five = {"痛点": "痛点", "爽点": "卖点", "痒点": "未满足需求"}[kind_zh]
                basis = {
                    "痛点": f"差评提及{cnt}条，高频问题：{fine}，需优先解决",
                    "爽点": f"好评提及{cnt}条，高频认可点：{fine}，可作为核心卖点",
                    "痒点": f"用户期望提及{cnt}条：{fine}，可作为差异化升级方向",
                }[kind_zh]
                s2.append([f"{kind_zh}{idx}（{tag}）", lab, basis, five, lab, fine, cnt, f"查看 {cnt} 条证据"])

    add_sheet("评论分析总结", "好评/差评对比（每行一个母标签）+ 按卖点类型的改进建议",
        ["分类","高频点","中文翻译","五维类型","母标签","细标签","评论数量","证据追溯"],
        s2, [18,40,35,12,25,40,10,20])

    # 表3：场景画像
    # 从所有问答和洞察里深度提取人群/场景交叉验证信息
    persona_info = {}
    all_ans_text = ""
    for item in insights:
        lab = clean(item.get("demand_label",""))
        persona_desc = item.get("persona_description") or item.get("audience") or ""
        if not persona_desc:
            continue
        # 同时按"关联的评论侧标签"建索引：场景表用的是评论聚合侧母标签，两边词表不同，
        # 只按 Alex 侧标签存会导致场景表人群画像全是"未提及"。
        names = [lab] + [x.strip() for x in str(item.get("related_review_labels") or "").replace("，","、").split("、") if x.strip()]
        for one in names:
            if one:
                persona_info.setdefault(one, persona_desc)
    for item in qa_items:
        ans = str(item.get("answer","") or "")
        q = str(item.get("question","") or "")
        all_ans_text += ans + " "
        if any(k in q for k in ["who", "人群", "用户", "年龄", "性别", "穿搭", "适合什么人", "人物形象", "画像"]):
            for agg in aggregates:
                lab = clean(agg.get("canonical_zh",""))
                if lab and lab in ans:
                    # 过滤掉重复的问题文本和前缀，只保留真正的人群描述
                    desc = ans
                    # 去掉问题本身重复内容
                    for skip in ["我有原始问答", "不同场景的人物画像", "人物形象都是哪些", q]:
                        desc = desc.replace(skip, "")
                    desc = re.sub(r'^[：:，,。\s]+', '', desc).strip()
                    persona_info[lab] = desc[:150]
    for s in aggregates:
        lab = clean(s.get("canonical_zh",""))
        if lab and lab in all_ans_text and lab not in persona_info:
            sentences = re.split(r'[。？！\n]', all_ans_text)
            for sent in sentences:
                if lab in sent and any(k in sent for k in ["用户", "适合", "人群", "年龄", "人", "主"]):
                    persona_info[lab] = sent.strip()[:150]
                    break

    # 人物画像：来源只认问答答案里带「占比」的画像块，不写死任何品类词/后缀词表（换品类也能用）。
    # 取不到就明确标注"问答未覆盖"，绝不用英文 profile_evidence 顶替（用户口径：那不是人物画像）。
    def _clean_persona_name(text: str) -> str:
        t = re.sub(r'^[^\u4e00-\u9fffA-Za-z]+', '', str(text or ''))
        t = re.sub(r'^(?:人物画像|用户画像|画像|人群|类型|分组|第[一二三四五六七八九十]+[类个种]?|[一二三四五六七八九十\d]+\s*[\.、)）:：]?)\s*[：:、\.]?\s*', '', t)
        t = re.sub(r'[\s:：、\.\-—]+$', '', t).strip()
        return t[:16] if 0 < len(t) <= 20 else ""

    # 画像块锚点：① 显式标记「人物画像 N：xxx」；② 任意「…画像名 占比 NN%」。
    # 块内必须出现人物维度词（年龄/性别/职业/身份/穿搭/诉求/预算…），否则不算画像块——
    # 这样场景型问答（QA 里"场景 N：xxx 占比"）不会被误当人物画像。
    _PERSONA_DIM = ("年龄", "性别", "职业", "身份", "穿搭", "诉求", "预算", "核心场景", "购买目的", "最在意")
    persona_blocks: list[tuple[str, str]] = []
    for item in qa_items:
        ans = str(item.get("answer") or "")
        if not ans:
            continue
        anchors: list[tuple[int, str]] = []
        for m in re.finditer(r'(?:人物画像|用户画像|人群|画像|类型|分组)\s*[0-9一二三四五六七八九十]*\s*[：:]\s*([^\n：:，,。；;占比]{2,18})', ans):
            name = _clean_persona_name(m.group(1))
            if name and (name, 0) not in [(n, 0) for n, _ in persona_blocks]:
                anchors.append((m.start(1), name))
        for m in re.finditer(r'占比\s*[≈约]?\s*[\d.]+', ans):
            head = ans[max(0, m.start() - 40):m.start()]
            mm = re.search(r'([\u4e00-\u9fff][\u4e00-\u9fffA-Za-z0-9/·]{1,15})\s*[（(]?[^（()）\n]{0,12}$', head)
            if mm:
                name = _clean_persona_name(mm.group(1))
                if name:
                    anchors.append((mm.start(1), name))
        anchors.sort()
        seen_names: set[str] = set()
        for pos, (start, name) in enumerate(anchors):
            if name in seen_names:
                continue
            end = next((anchors[k][0] for k in range(pos + 1, len(anchors)) if anchors[k][0] > start), len(ans))
            block = ans[start:end][:600]
            if any(dim in block for dim in _PERSONA_DIM):
                persona_blocks.append((name, block))
                seen_names.add(name)

    def _pfield(block: str, label: str) -> str:
        m = re.search(label + r'[^：:\n]{0,4}[：:]\s*([^\n。；;•]{1,40})', block)
        if m:
            return m.group(1).strip().strip("，,、;；")
        m = re.search(label + r'\s*([0-9][^\n。；;•]{0,30})', block)
        return m.group(1).strip().strip("，,、;；") if m else ""

    # 总表字段：问答行内不带换行，值一律在下一个字段标签处截断；标签兼容「偏好规格/购买规格」等写法
    _stop = r'(?=年龄|性别|职业|身份|穿搭|偏好|核心|购买|最在意|预算|价格|代表|典型|占比|维度|规格|满意度|$|；|;|。|\n)'

    def _tfield(block: str, *labels: str) -> str:
        for label in labels:
            m = re.search(label + r'[^：:\n\d]{0,4}[：:]?\s*[≈约]?\s*([^\n]{1,40}?)' + _stop, block)
            if m:
                value = m.group(1).strip().strip("，,、;；：: ")
                if value:
                    return value
        return ""

    persona_table: list[dict[str, str]] = []
    for name, block in persona_blocks:
        persona_table.append({
            "name": name,
            "share": _tfield(block, "占比"),
            "age": _tfield(block, "年龄"),
            "purpose": _tfield(block, "购买目的", "核心购买诉求", "核心诉求"),
            "spec": _tfield(block, "偏好购买规格", "购买规格"),
            "cares": _tfield(block, "最在意", "偏好购买规格"),
            "satisfaction": _tfield(block, "满意度指标"),
            "comments": "；".join(re.findall(r'"([^"]{4,60})"', block))[:130],
        })

    def _grams(text: str) -> set[str]:
        t = re.sub(r'[^\u4e00-\u9fff]', '', str(text or ''))
        return {t[i:i + 2] for i in range(len(t) - 1)}

    def _pfield2(block: str, *labels: str) -> str:
        """取画像块字段值；标签允许带后缀（年龄/年龄区间、购买规格/偏好规格），值在下一个字段标签处截断。"""
        stop = r'(?=年龄|性别|职业|身份|穿搭|偏好|核心|购买|最在意|预算|价格|代表|典型|占比|维度|规格|$|；|;|。)'
        for label in labels:
            for pattern in (label + r'[^：:\n\d]{0,4}[：:]\s*[≈约]?\s*([^\n]{1,40}?)' + stop,
                            label + r'[^：:\n\d]{0,4}\s*([^\n]{1,30}?)' + stop):
                m = re.search(pattern, block)
                if m:
                    value = m.group(1).strip().strip("，,、;；：: ")
                    if value:
                        return value
        return ""

    def persona_names(lab: str, v: dict[str, Any]) -> list[str]:
        """只返回原问答画像中经语义匹配确认的画像名。

        不能调用模型或模型返回不可解析时，宁可留空并标记未覆盖，也不使用评论侧
        词面重合兜底；后者会把相同的通用场景词错误映射到无关人群。
        """
        if lab in _semantic_map:
            known = {n for n, _ in persona_blocks}
            picked = [n for n in _semantic_map[lab] if n in known]
            if picked:
                return picked[:2]
        return []

    def persona_cell(lab: str, v: dict[str, Any], own: str | None = None) -> str:
        """人群画像：只取问答里的画像块（占比/年龄/偏好规格/核心诉求），逐字来自问答。

        明确不追加英文 profile_evidence —— 那是评论侧证据、不是人物画像（用户口径）。
        没命中就返回空串，由调用方标注"问答未覆盖该场景"。
        """
        cells: list[str] = []
        for name in persona_names(lab, v):
            block = next(b for n, b in persona_blocks if n == name)
            bits = [
                _pfield2(block, "占比"),
                _pfield2(block, "年龄"),
                _pfield2(block, "偏好购买规格", "购买规格"),
                _pfield2(block, "核心购买诉求", "核心诉求", "购买目的", "最在意"),
            ]
            bits = [b for b in bits if b]
            cells.append(f"{name}（{'，'.join(bits)[:120]}）" if bits else name)
        return "；".join(cells)

    def persona_fallback(v: dict[str, Any]) -> str:
        """问答没覆盖时使用评论分析已产出的画像/受众字段，并明确标注来源。"""
        persona_value = str(v.get("persona") or "").strip()
        if persona_value and not persona_value.startswith("该场景评论画像证据"):
            return f"（评论分析人群画像：{persona_value[:120]}）"
        if v.get("audience"):
            return f"（问答未覆盖该场景，评论侧人群受众：{v['audience'][:60]}）"
        return "（问答未覆盖该场景，评论侧未标人群）"

    s3 = []
    s3.append(["一、日常使用场景（按提及频次降序）"]+[""]*12)
    s3.append(["场景英文","视觉关键词","人群受众","人群画像","提及频次","核心搜索词","ABA排名","排序依据","五维类型","母标签","涉及细标签","评论数","证据导航"])
    scenes = {}
    for a in aggregates:
        if a.get("type")!="scenario": continue
        lab = clean(a.get("canonical_zh",""))
        if not lab: continue
        entry = scenes.setdefault(lab, {"en":clean(a.get("canonical_en","")), "cnt":0,
                                       "audience":clean(a.get("audience","通用用户")),
                                       "persona":clean(a.get("persona_description","")),
                                       "visual":clean(a.get("visual_keywords","")),
                                       "profile":clean(a.get("profile_evidence","")),
                                       "samples":[clean(x) for x in (a.get("evidence_samples") or []) if clean(x)],
                                       "keys":set(), "fine_detail":[],
                                       "fines":[], "fines_en":[], "aba":"", "reason":""})
        entry["cnt"] += int(a.get("mention_count",0) or 0)
        for f in (a.get("fine_labels") or []):
            fine_zh = clean(f.get("fine_label_zh",""))
            fine_en = clean(f.get("fine_label_en",""))
            if fine_zh and fine_zh not in entry["fines"]:
                entry["fines"].append(fine_zh)
            if fine_zh:
                entry["fine_detail"].append((fine_zh, int(f.get("mention_count", 0) or 0)))
            if fine_en and fine_en not in entry["fines_en"]:
                entry["fines_en"].append(fine_en)
        for key in (a.get("evidence_review_keys") or []):
            key = clean(key)
            if key:
                entry["keys"].add(key)
        if not entry["visual"]:
            entry["visual"] = clean(a.get("visual_keywords",""))
        if not entry["profile"]:
            entry["profile"] = clean(a.get("profile_evidence",""))
        if not entry["aba"]:
            entry["aba"] = clean(a.get("aba_rank",""))
        if not entry["reason"]:
            entry["reason"] = clean(a.get("ranking_reason",""))
    scenes = {k:v for k,v in scenes.items() if v["cnt"]>0}

    # 语义匹配（一次模型调用）：把评论侧场景对准问答画像，避免中文撞词误配（如花园场景配到"动物饲养者"）。
    # 结果缓存进报告（Alex语义画像映射）；模型不可用/解析失败就退回中文二元词重合度匹配，不阻断出表。
    _semantic_map: dict[str, list[str]] = {}
    _cached_map = report.get("Alex语义画像映射")
    if isinstance(_cached_map, dict) and _cached_map:
        _semantic_map = {str(k): [str(x) for x in (v or [])] for k, v in _cached_map.items()}
    elif persona_blocks and scenes:
        try:
            _semantic_map = _semantic_persona_match(
                [(lab, "、".join(list(v.get("fines") or [])[:6]) or str(v.get("en") or lab)) for lab, v in scenes.items()],
                persona_blocks,
                str((report.get("Alex筛选口径") or {}).get("model_choice") or "local_qwen"),
            )
        except Exception as exc:
            _semantic_map = {}
            report["Alex语义画像映射错误"] = f"{type(exc).__name__}: {exc}"[:220]
        if _semantic_map:
            report["Alex语义画像映射"] = _semantic_map
        elif "Alex语义画像映射错误" not in report:
            report["Alex语义画像映射错误"] = "模型返回无可解析的 场景序号<TAB>画像名 行"

    def scene_row(lab, v):
        """场景行：场景英文/视觉关键词/人群画像/核心搜索词各取该场景自己的字段。"""
        fine = "、".join(v["fines"][:5]) or get_fine(lab, "场景")
        # 人群画像：优先问答里提取的中文；否则用聚合项的人群证据（英文原文）；再否则用人群受众
        # 人群画像：优先用问答里的标准人物画像（占比/年龄/购买目的/最在意），再退到别处
        persona = persona_cell(lab, v) or persona_fallback(v)
        # 视觉关键词：聚合项的 visual_keywords（真数据），没有再退到细标签英文
        visual = v["visual"] or "、".join(v["fines_en"][:8]) or "、".join(v["fines"][:8])
        search_term = v["fines_en"][0] if v["fines_en"] else (v["en"] or lab)
        aud = (v["audience"] or "").strip()
        if not aud:   # 评论聚合项没给受众：用问答（Alex/Rufus）里的标准画像名补上
            qa_names = persona_names(lab, v)
            aud = ("（问答画像）" + "、".join(qa_names)) if qa_names else "（评论与问答都未标注该场景人群）"
        return [v["en"] or lab, visual[:140], aud[:60], persona[:260], v["cnt"], search_term,
                v["aba"] or "（聚合项未提供）", v["reason"] or "（聚合项未提供）", "场景", lab, fine, v["cnt"], f"查看 {v['cnt']} 条证据"]

    # 节日细分：把"户外装饰固定"这类节日场景按节点（万圣节/圣诞/复活节…）拆开，取节点的细标签与证据
    HOLIDAY_NODES: list[tuple[str, tuple[str, ...], str]] = [
        ("万圣节", ("万圣",), "Halloween decoration anchoring"),
        ("圣诞节", ("圣诞",), "Christmas light & decor anchoring"),
        ("复活节", ("复活",), "Easter yard decor anchoring"),
        ("独立日/国庆", ("独立日", "国庆"), "July 4th decor anchoring"),
        ("新年/元旦", ("新年", "元旦"), "New Year decor anchoring"),
        ("感恩节", ("感恩",), "Thanksgiving decor anchoring"),
        ("春节", ("春节",), "Chinese New Year decor anchoring"),
        ("黑五/年终", ("黑五", "年终"), "Black Friday & year-end setup"),
        ("通用节日装饰", ("节日", "装饰", "串灯", "彩灯", "灯串", "充气", "庭院装饰", "展示"), "Seasonal decor anchoring"),
    ]
    HOLIDAY_NODE_EN = {name: en for name, _keys, en in HOLIDAY_NODES}
    HOLIDAY_HINT = ("圣诞", "万圣", "节日", "装饰", "复活", "感恩", "新年", "春节", "黑五", "年终", "灯串", "彩灯")

    def holiday_node_of(text: str) -> str:
        for name, keys, _en in HOLIDAY_NODES:
            if any(k in text for k in keys):
                return name
        return "通用节日装饰"

    is_holiday_scene = lambda lab: any(k in lab for k in HOLIDAY_HINT)
    holiday_nodes: dict[str, dict[str, Any]] = {}
    for lab, v in scenes.items():
        if not is_holiday_scene(lab):
            continue
        for fine_zh, fine_cnt in v["fine_detail"]:
            node = holiday_node_of(fine_zh)
            h = holiday_nodes.setdefault(node, {"base": lab, "cnt": 0, "fines": [], "keys": set(),
                                                "visual": v["visual"], "en": HOLIDAY_NODE_EN.get(node, node)})
            h["cnt"] += fine_cnt
            if fine_zh not in h["fines"]:
                h["fines"].append(fine_zh)
    node_by_fine: dict[str, str] = {fl: node for node, h in holiday_nodes.items() for fl in h["fines"]}
    for e in evidence:  # 节点证据只收"该节日场景自己的细标签"命中的评论，不用泛关键词兜（否则全库都算节日）
        node = node_by_fine.get(clean(e.get("fine_label_zh", "")))
        if node:
            hid = clean(e.get("display_evidence_id") or e.get("stable_evidence_id") or e.get("evidence_id"))
            if hid:
                holiday_nodes[node]["keys"].add(hid)
    holiday_nodes = {k: v for k, v in holiday_nodes.items() if v["cnt"] > 0}

    def holiday_row(name: str, h: dict[str, Any]) -> list[Any]:
        base = scenes.get(h["base"], {})
        cnt = len(h["keys"]) or h["cnt"]
        # 节点自己那些评论的画像证据（各节点不同，避免三个节点共用基础场景导致画像一模一样）
        own = ""
        for key in sorted(h["keys"]):
            row_ev = ev_by_id.get(key) or {}
            own = clean(row_ev.get("profile_evidence") or row_ev.get("audience") or "")
            if own:
                break
        persona = persona_cell(h["base"], base) or persona_fallback(base)
        aud = (base.get("audience") or "").strip()
        if not aud:
            qa_names = persona_names(h["base"], base)
            aud = ("（问答画像）" + "、".join(qa_names)) if qa_names else "（评论与问答都未标注该场景人群）"
        return [h["en"], h["visual"][:140], aud[:60], persona[:260], h["cnt"], h["en"],
                "（聚合项未提供）", "（聚合项未提供）", "场景", name, "、".join(h["fines"][:6]), cnt, f"查看 {cnt} 条证据"]

    for lab, v in sorted(scenes.items(), key=lambda x: -x[1]["cnt"])[:10]:
        if is_holiday_scene(lab):
            continue
        s3.append(scene_row(lab, v))
    s3.append([""] * 13)
    s3.append(["二、节日使用场景（按节日节点细分）"] + [""] * 12)
    s3.append(["场景英文", "视觉关键词", "人群受众", "人群画像", "提及频次", "核心搜索词", "ABA排名", "排序依据",
               "五维类型", "节日节点", "涉及细标签", "评论数", "证据导航"])
    for name, h in sorted(holiday_nodes.items(), key=lambda x: -x[1]["cnt"])[:10]:
        s3.append(holiday_row(name, h))
    if not holiday_nodes:
        s3.append(["本次评论未出现节日相关场景"] + [""] * 12)
    # 人物画像：问答里给的完整画像数据（占比/年龄/购买目的/购买规格/最在意/满意度/典型评论）逐类铺开，
    # 之前只在场景行里塞 1-2 个摘要，问答里 10 类画像的其余字段全没用上，看起来"数据很少"。
    if persona_table:
        s3.append([""] * 13)
        s3.append([f"三、人物画像（问答原文，共 {len(persona_table)} 类）"] + [""] * 12)
        s3.append(["画像名称", "占比", "年龄", "购买目的", "购买规格", "最在意", "满意度指标", "典型评论"] + [""] * 5)
        def _share_num(row: dict[str, str]) -> float:
            """占比可能带注释（如「32%（最大群体）」），只取数字排序；取不到排最后。"""
            m = re.search(r'([\d.]+)', str(row.get("share") or ""))
            return -float(m.group(1)) if m else 0.0

        for p in sorted(persona_table, key=_share_num):
            s3.append([p["name"], p["share"], p["age"], p["purpose"], p["spec"], p["cares"], p["satisfaction"], p["comments"]] + [""] * 5)
    if len(scenes) == 0:
        s3.append(["暂无场景数据"] + [""] * 12)

    add_sheet("场景与人物画像", "日常+节日场景，按提及频次降序",
        ["场景英文","视觉关键词","人群受众","人群画像","提及频次","核心搜索词","ABA排名","排序依据","五维类型","母标签","涉及细标签","评论数","证据导航"],
        s3, [30,25,18,35,10,25,10,15,10,22,35,10,18])

    # 表4：原始问答（优先用报告里汇总的全部问答：人工粘贴 + Rufus 自动采集都要在，
    # 之前只读 qa.jsonl 会漏掉自动采集的那些）
    s4 = []
    qa_rows = list(qa_items)
    if not qa_rows and job_id:
        try:
            qa_rows = load_alex_qa(job_id)
        except Exception as exc:  # noqa: BLE001
            logger.warning("Rufus原始问答读取失败 job=%s: %s", job_id, exc)
            qa_rows = []
    seen_rows = set()
    for it in qa_rows:
        question = clean(it.get("question", ""))
        if not question:
            continue
        # 同一问题在不同筛选口径（scope）下会有多条，不能只按问题文本去重
        row_key = (clean(it.get("qa_id", "")), question, clean(it.get("scope_display", "") or it.get("leaf_asin", "")))
        if row_key in seen_rows:
            continue
        seen_rows.add(row_key)
        s4.append([
            clean(it.get("qa_id", "")), question, clean(it.get("question_translation", "")),
            clean(it.get("answer", "")), clean(it.get("answer_translation", "")),
            clean(it.get("source", "")), clean(it.get("fetched_at", "")),
        ])
    if not s4:
        s4.append(["无记录", "没有任何问答记录（人工粘贴与 Rufus 自动采集均为空）", "", "", "", "", ""])
    add_sheet("Rufus原始问答", "导入的原始问答完整留存（含 Rufus 自动采集）",
        ["问题编号","问题","问题翻译","回答","回答翻译","来源","采集时间"],
        s4, [12,50,35,70,40,14,18])

    # 表5：证据索引
    s5 = []
    groups = {}

    def _merge_evidence_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """同一母标签块内，同一条评论只占一行（细标签不同的合并进同一行）。

        实测同一条评论会在同一母标签下重复出现（最多 6 次，且细标签各不相同），
        直接铺开会让块内条数大于真实独立评论数（如 户外结构与设备锚固 395 vs 386），
        和场景表的评论数、表1的"查看 N 条证据"对不上。
        """
        kept_rows: list[dict[str, Any]] = []
        position_of: dict[str, int] = {}
        for row in rows:
            key = next((clean(row.get(k)) for k in ("stable_evidence_id", "display_evidence_id", "evidence_id") if clean(row.get(k))), "")
            if not key:
                kept_rows.append(row)
                continue
            position = position_of.get(key)
            if position is None:
                position_of[key] = len(kept_rows)
                kept_rows.append(dict(row))
                continue
            kept = kept_rows[position]
            fine = clean(row.get("fine_label_zh") or row.get("fine_label"))
            if fine:
                parts = [part for part in clean(kept.get("fine_label_zh") or kept.get("fine_label")).split("、") if part]
                if fine not in parts:
                    kept["fine_label_zh"] = "、".join([*parts, fine])
        return kept_rows

    # 结论实际引用的评论优先成组：跳转后必须就是这条结论引用的那批评论，
    # 与"评论提及数"同口径（否则会出现"提及 544 条、证据只有 185 条"这种对不上）。
    cited_labels: set[str] = set()
    for lab, ids in insight_ids.items():
        rows: list[dict[str, Any]] = []
        seen_ids: set[str] = set()
        for one in ids:
            row = ev_by_id.get(one)
            if row is None or one in seen_ids:
                continue
            seen_ids.add(one)
            rows.append(row)
        if rows:
            groups[lab] = rows
            cited_labels.add(lab)
    # 其余母标签（场景/人群等聚合项，没有结论引用编号）仍按标签名收全量证据
    for e in evidence:
        lab = clean(e.get("canonical_zh","") or e.get("mother_label","") or "其他")
        if lab in cited_labels:
            continue
        groups.setdefault(lab, []).append(e)
    # 确保所有有提及数的母标签都在证据索引里有组，不会有数字没跳转
    for it in insights:
        lab = clean(it.get("demand_label","") or it.get("label",""))
        if not lab: continue
        ids = it.get("review_evidence_ids",[]) or it.get("evidence_ids",[]) or []
        if len(ids) == 0: continue
        if lab not in groups:
            # 只建"真有证据"的组；空组会让跳转落到相邻组（跳到别的证据）
            matched = [e for e in evidence if clean(e.get("canonical_zh",""))==lab]
            if matched:
                groups[lab] = matched
    # 把场景类和所有有评论数的母标签都加入证据索引，确保跳转后有内容
    for agg in aggregates:
        lab = clean(agg.get("canonical_zh",""))
        if not lab: continue
        if int(agg.get("mention_count",0) or 0) <= 0: continue
        if lab not in groups or len(groups[lab]) == 0:
            # 只收真正属于该母标签的证据；找不到就不建组。
            # 宁可让跳转显示"暂未关联到原评论证据"，也不用同类型/前N条无关评论凑数，
            # 避免证据与结论张冠李戴（这是数据准确性问题，不是显示问题）。
            matched = [e for e in evidence if clean(e.get("canonical_zh","")) == lab]
            if matched:
                groups[lab] = matched
    # 按洞察自带证据编号补齐证据组（标签名匹配不到时用，保证每条结论都能跳到自己那些评论上）
    for lab, ids in insight_ids.items():
        if groups.get(lab):
            continue
        matched: list[dict[str, Any]] = []
        seen_ids: set[str] = set()
        for one in ids:
            row = ev_by_id.get(one)
            if row is None or one in seen_ids:
                continue
            seen_ids.add(one)
            matched.append(row)
        if matched:
            groups[lab] = matched
    # 节日节点细分行也要能跳：以节点名作组标签，证据只收该节日自己的评论，避免落到别的组
    for node, h in holiday_nodes.items():
        if not groups.get(node):
            node_rows = [ev_by_id[k] for k in sorted(h["keys"]) if k in ev_by_id]
            if node_rows:
                groups[node] = node_rows
    groups = {lab: _merge_evidence_rows(evs) for lab, evs in groups.items() if evs}  # 去掉空组并去重，避免跳转串组/块内重复占行
    group_header_rows = {}  # 组头行号，用来涂黄色
    group_jump_rows = {}    # 第一条证据行号，用来做跳转
    for lab, evs in groups.items():
        s5.append([f"【{lab}】共{len(evs)}条证据","","","","","","","",""])
        group_header_rows[lab] = len(s5)+4
        group_jump_rows[lab] = len(s5)+5  # 直接跳到第一条证据
        for e in evs:
            # 只放真实存在的字段：评论人/评论标题在数据里根本没有（原来两列全空），换成评论日期、原评文、中文翻译、引用摘录
            s5.append([
                clean(e.get("display_evidence_id","") or e.get("stable_evidence_id","") or e.get("evidence_id","")),
                clean(e.get("asin","")),
                clean(e.get("rating","") or e.get("stars","")),
                clean(e.get("review_date","")),
                clean(e.get("original_review","") or e.get("content","") or e.get("review_content","")),
                clean(e.get("review_translation_zh","")),
                clean(e.get("evidence_quote","")),
                lab,
                clean(e.get("fine_label_zh","") or e.get("fine_label",""))
            ])
    ev_sheet = add_sheet("证据索引", "结论引用的原评论，按结论母标签分块（块内每行仍保留该评论自己的母标签/细标签）",
        ["证据编号","ASIN","评分","评论日期","评论原文（英文）","评论中文翻译","引用摘录","母标签","细标签"],
        s5, [20,16,8,14,70,60,45,25,25])
    for lab,r in group_header_rows.items():
        for c in range(1,10):
            ev_sheet.cell(row=r,column=c).fill = yellow_fill
            ev_sheet.cell(row=r,column=c).font = Font(bold=True, color="FF7F6000", name="微软雅黑", size=10)

    # 统一加超链接
    for sh in workbook.worksheets:
        if sh.title in ["Rufus_Alex交叉验证","评论分析总结","场景与人物画像"]:
            lab_col = None
            for c in range(1, sh.max_column+1):
                if sh.cell(row=4,column=c).value == "母标签":
                    lab_col = c
                    break
            for r in range(5, sh.max_row+1):
                link_cell = None
                for c in range(1, sh.max_column+1):
                    v = sh.cell(row=r,column=c).value
                    if v and "查看" in str(v) and "条证据" in str(v):
                        link_cell = sh.cell(row=r,column=c)
                        break
                if not link_cell: continue
                lab = clean(sh.cell(row=r,column=lab_col).value if lab_col else "")
                if lab not in group_jump_rows:
                    link_cell.value = "暂未关联到原评论证据"
                    link_cell.font = Font(color="FF999999", name="微软雅黑", size=10)
                    continue
                tr = group_jump_rows[lab]
                actual_cnt = len(groups.get(lab, []))
                # 跳转前校验：目标上一行必须是本母标签的组头，且组内条数一致；
                # 不一致宁可显示"暂未关联"，也不能跳到别的母标签的证据上。
                header_text = str(ev_sheet.cell(row=tr - 1, column=1).value or "").strip()
                if actual_cnt <= 0 or header_text != f"【{lab}】共{actual_cnt}条证据":
                    link_cell.value = "暂未关联到原评论证据"
                    link_cell.font = Font(color="FF999999", name="微软雅黑", size=10)
                    continue
                # 替换链接文本里的数字为实际证据数
                link_text = re.sub(r'查看 \d+ 条证据', f'查看 {actual_cnt} 条证据', str(link_cell.value))
                # 不要用证据条数覆盖评论提及数。评论提及数与独立证据数
                # 是不同统计口径，前者用于频率，后者用于追溯导航。
                link_cell.value = "=HYPERLINK(\"#'证据索引'!A" + str(tr) + "\",\"" + link_text + "\")"
                link_cell.font = Font(color="FF0563C1", underline="single", name="微软雅黑", size=10)

    workbook.save(path)

def _refresh_alex_reports(job_id: str, report: dict[str, Any]) -> dict[str, str]:
    """保留独立 Rufus/Alex 文件，兼容旧下载入口。"""
    directory = _job_dir(job_id)
    output = directory / _DOWNLOADS["qa_xlsx"][0]
    temp = directory / (output.name + ".refreshing")
    _write_rufus_alex_workbook(temp, report, job_id=job_id)
    if not temp.is_file() or temp.stat().st_size <= 0:
        temp.unlink(missing_ok=True)
        raise ValueError("Rufus/Alex 最终文件生成失败，未覆盖旧文件")
    temp.replace(output)
    version = str(output.stat().st_mtime_ns)
    return {
        kind: f"/api/v1/review-intelligence/jobs/{job_id}/downloads/{kind}?v={version}"
        for kind, (filename, _) in _DOWNLOADS.items() if (directory / filename).is_file()
    }


def _refresh_main_report_with_alex(job_id: str, report: dict[str, Any]) -> None:
    """把真实问答与交叉验证结果原子写回当前任务主工作簿，不重新抓取或分析评论。"""
    directory = _job_dir(job_id)
    settings = get_settings()
    if not settings.review_intelligence_node_modules:
        raise ValueError("缺少工作簿生成依赖，无法把 Rufus/Alex 结果写回主评论报告")
    skill = Path(settings.review_intelligence_skill_root).resolve()
    result_path = directory / _DOWNLOADS["json"][0]
    report_path = directory / _DOWNLOADS["report_xlsx"][0]
    temp_json = directory / "structured-result.alex-refresh.json"
    temp_report = directory / "评论分析业务报告.alex-refresh.xlsx"
    _write_json(temp_json, report)
    try:
        _run([
            settings.review_intelligence_node,
            str(skill / "scripts" / "build_chinese_report.mjs"),
            "--input", str(temp_json),
            "--output", str(temp_report),
            "--render-dir", str(directory / "previews"),
            "--node-modules", settings.review_intelligence_node_modules,
        ])
        _drop_inspect_dump(temp_report)
        if not temp_report.is_file() or temp_report.stat().st_size <= 0:
            raise ValueError("主评论报告刷新后没有生成有效工作簿")
        temp_report.replace(report_path)
        temp_json.replace(result_path)
    finally:
        temp_json.unlink(missing_ok=True)
        temp_report.unlink(missing_ok=True)
    _schedule_cos_sync(job_id, directory)


def _semantic_persona_match(
    scene_items: list[tuple[str, str]],
    persona_blocks: list[tuple[str, str]],
    model_choice: str = "",
) -> dict[str, list[str]]:
    """一次模型调用：把评论侧场景语义匹配到问答画像名（每个场景最多 2 个，无匹配给空）。

    只在调用方把它接进来时才跑；任何异常由调用方捕获并退回中文二元词重合度匹配。
    返回 {"场景标签": ["画像名", ...]}。
    """
    if not scene_items or not persona_blocks:
        return {}
    settings = get_settings()
    import requests  # 与本模块其它模型调用一致，函数内导入
    is_deepseek = model_choice in {"deepseek_v4_1_flash", "deepseek_v4_flash"}
    if is_deepseek:
        endpoint = settings.deepseek_base_url
        model_id = settings.deepseek_flash_model_id
        api_key = settings.deepseek_api_key
        if not api_key:
            raise ValueError("云端模型未配置：后端缺少 DEEPSEEK_API_KEY")
        headers = {"Authorization": f"Bearer {api_key}"}
    else:
        endpoint = settings.review_intelligence_model_endpoint
        model_id = settings.review_intelligence_model_id
        headers = {}

    persona_lines = [
        f"{idx}. {name}：{' '.join(str(block).split())[:120]}"
        for idx, (name, block) in enumerate(persona_blocks, 1)
    ]
    scene_lines = [f"{idx}. {lab}｜场景词：{keys}" for idx, (lab, keys) in enumerate(scene_items, 1)]

    prompt = (
        "你在做电商评论分析的表口径校对。下面是【问答画像清单】和【评论场景清单】，"
        "请为每个场景挑选语义上最匹配的画像（最多 2 个；一个都不匹配写 NONE）。\n"
        "判断依据是画像的使用场景/购买动机与场景描述是否真的对应，不要因为共用一两个泛词就配。\n"
        "只输出 场景序号<TAB>画像名1|画像名2 的行，不要输出解释、JSON、编号前缀或代码块。\n\n"
        "【问答画像清单】\n" + "\n".join(persona_lines) + "\n\n【评论场景清单】\n" + "\n".join(scene_lines)
    )
    payload: dict[str, Any] = {
        "model": model_id,
        "messages": [{"role": "user", "content": prompt}],
        "stream": False,
    }
    if is_deepseek:
        payload.update({"temperature": 0.1, "max_tokens": 1500})
    else:
        # 本地 Qwen：给足输出预算，并要求关闭思考（思考会吃光预算导致内容为空）
        payload.update({"think": False, "options": {"temperature": 0.1, "num_predict": 2500}})

    response = requests.post(endpoint, json=payload, headers=headers, timeout=180)
    response.raise_for_status()
    content = _model_message_text(response.json(), is_deepseek=is_deepseek)

    known = {name for name, _ in persona_blocks}
    mapping: dict[str, list[str]] = {}
    for line in str(content or "").splitlines():
        line = line.strip().strip("|").strip()
        if not line or "\t" not in line:
            continue
        head, _, rest = line.partition("\t")
        idx_match = re.search(r'\d+', head)
        if not idx_match:
            continue
        position = int(idx_match.group(0))
        if not (1 <= position <= len(scene_items)):
            continue
        picked = [n.strip() for n in re.split(r'[|｜,，、]', rest) if n.strip()]
        picked = [n for n in picked if n in known]
        mapping[scene_items[position - 1][0]] = picked[:2]
    return mapping


def analyze_alex_qa_and_refresh_report(job_id: str, scope_mode: str = "product", filter_query: str = "", model_choice: str = "") -> dict[str, Any]:
    directory = _job_dir(job_id)
    result_path = directory / _DOWNLOADS["json"][0]
    if not result_path.is_file():
        raise ValueError("评论分析尚未完成，无法进行Alex交叉验证")
    records = load_alex_qa(job_id)
    records = [record for record in records if str(record.get("source") or "").lower() not in {"ai_simulated", "ai模拟"}]
    if not records:
        raise ValueError("没有可分析的真实 Rufus/Alex 问答")
    report = json.loads(result_path.read_text(encoding="utf-8"))
    if not isinstance(report, dict):
        raise ValueError("评论分析结构化结果无效")
    scope = _alex_dynamic_scope(report, scope_mode, filter_query)
    matched_asins = set(scope["matched_asins"])
    scoped_report = report
    if scope["criteria"]:
        scoped_report = dict(report)
        scoped_report["aggregates"] = [
            row for row in (report.get("aggregates") or [])
            if isinstance(row, dict) and str(row.get("asin") or "").upper().strip() in matched_asins
        ]
    catalog, label_rows = _alex_label_catalog(scoped_report)
    normalized: list[dict[str, Any]] = []
    scoped_records = _apply_alex_scope_mode(_enrich_alex_scope(records, report), report, scope_mode)
    if scope["criteria"]:
        scope_label = f"动态筛选：{' + '.join(scope['criteria'])}"
        scoped_records = _restrict_alex_records_to_asins(scoped_records, matched_asins, scope_label)
    scope["source_records_total"] = len(records)
    scope["source_records_included"] = len(scoped_records)
    scope["source_records_excluded"] = max(0, len(records) - len(scoped_records))
    for index, record in enumerate(scoped_records, start=1):
        item = dict(record)
        item["qa_id"] = str(item.get("qa_id") or f"QA{index:04d}")
        normalized.append(item)
    model_inputs = [
        {key: item.get(key, "") for key in ("qa_id", "parent_asin", "asin", "leaf_asin", "asin_path", "model", "dynamic_attributes", "scope_status", "question", "answer", "source")}
        for item in normalized
    ]
    input_fingerprint = hashlib.sha256(
        json.dumps(model_inputs, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    classified: list[dict[str, Any]] = []
    classification_failures: list[dict[str, Any]] = []
    partial_path = _alex_qa_dir(directory) / "classification-partial.json"
    if partial_path.is_file():
        try:
            partial = _read_json(partial_path)
            if partial.get("model_choice") == model_choice and partial.get("input_fingerprint") == input_fingerprint:
                classified = [item for item in (partial.get("items") or []) if isinstance(item, dict)]
        except (OSError, ValueError, json.JSONDecodeError):
            classified = []
    completed_qa_ids = {str(item.get("qa_id") or "") for item in classified}
    pending_inputs = [record for record in model_inputs if str(record.get("qa_id") or "") not in completed_qa_ids]
    for start in range(0, len(pending_inputs), 25):
        for record in pending_inputs[start:start + 25]:
            try:
                success_items, failed_items = _request_alex_classification([record], catalog, model_choice)
                classified.extend(success_items)
                classification_failures.extend(failed_items)
            except Exception as exc:
                # 一条模型响应失败不能阻断其他问答；保留脱敏错误摘要供断点重试。
                classification_failures.append({
                    "qa_id": str(record.get("qa_id") or ""),
                    "error": _safe_error_message(exc, 300),
                })
            _write_json(partial_path, {
                "updated_at": datetime.now(timezone.utc).isoformat(),
                "model_choice": model_choice,
                "input_fingerprint": input_fingerprint,
                "total": len(normalized),
                "classified": len(classified),
                "failed": classification_failures,
                "items": classified,
            })
    if not classified:
        details = "；".join(f"{item['qa_id']}：{item['error']}" for item in classification_failures[:3])
        raise ValueError(f"所有 Rufus/Alex 问答分类均失败，已保存检查点。{details}")
    enriched, insights = _aggregate_alex_insights(classified, {item["qa_id"]: item for item in normalized}, label_rows)
    # 同一问答在不同筛选口径 / 多次分析后会重复堆积（实测 17 条里只有 4 个不同问题）。
    # 这里按 编号+问题+口径 去重，保证报告与数据表都不重复堆叠。
    seen_qa: set[tuple[str, str, str]] = set()
    unique_qa: list[dict[str, Any]] = []
    for item in enriched:
        key = (
            str(item.get("qa_id") or ""),
            str(item.get("question") or "").strip(),
            str(item.get("scope_display") or item.get("leaf_asin") or ""),
        )
        if key in seen_qa:
            continue
        seen_qa.add(key)
        unique_qa.append(item)
    report["Alex问答"] = unique_qa
    report["Alex需求洞察"] = insights
    # Alex 段落必须落盘：变体刷新等路径会复用这份结构化结果重建 Rufus/Alex 工作簿，
    # 不落盘就会被后来的 summarize 覆盖成空表（实测交叉验证 41 行 → 4 行）。
    _write_json(result_path, report)
    report["Alex分类失败"] = classification_failures
    report["Alex筛选口径"] = scope
    # Rufus/Alex 已有独立工作簿和独立证据索引；不要把两套大表再次写回
    # 主评论报告，避免重复展示和两个证据口径互相覆盖。
    export_id = ""
    if scope["criteria"]:
        export_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid.uuid4().hex[:8]
        export_dir = _alex_qa_dir(directory) / "exports"
        export_dir.mkdir(parents=True, exist_ok=True)
        _write_json(export_dir / f"{export_id}-analysis.json", {"scope": scope, "records": enriched, "insights": insights, "classification_failures": classification_failures})
        export_path = export_dir / f"{export_id}.xlsx"
        _write_rufus_alex_workbook(export_path, report, job_id=job_id)
        manifest = {
            "export_id": export_id,
            "created_at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC"),
            "criteria": scope["criteria"],
            "matched_asins": scope["matched_asins"],
            "matched_reviews": scope["matched_reviews"],
            "download": f"/api/v1/review-intelligence/jobs/{job_id}/alex-qa/exports/{export_id}",
        }
        _write_json(export_dir / f"{export_id}.json", manifest)
        # 生成对应型号的总结md文档
        pain_top = [i for i in insights if i.get("demand_type") == "痛点"][:3]
        sell_top = [i for i in insights if i.get("demand_type") == "爽点"][:3]
        itch_top = [i for i in insights if i.get("demand_type") == "痒点"][:3]
        title = f"# Rufus问答交叉验证总结：{' + '.join(scope['criteria'])}"
        meta = [f"- 匹配ASIN数量：{len(scope['matched_asins'])} 个", f"- 覆盖评论数：{scope['matched_reviews']} 条", f"- 生成时间：{datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')}"]
        pain_part = ["", "## 核心痛点（最高优先级）", ""] + [f"{i}. **{it.get('demand_label','')}**：{it.get('representative_question','')}" for i, it in enumerate(pain_top, 1)]
        sell_part = ["", "## 核心爽点（重点宣传）", ""] + [f"{i}. **{it.get('demand_label','')}**：{it.get('representative_question','')}" for i, it in enumerate(sell_top, 1)]
        itch_part = ["", "## 未满足需求/痒点（产品升级方向）", ""] + [f"{i}. **{it.get('demand_label','')}**：{it.get('representative_question','')}" for i, it in enumerate(itch_top, 1)]
        md_content = chr(10).join([title, ""] + meta + pain_part + sell_part + itch_part)
        md_path = export_dir / f"{export_id}-总结.md"
        md_path.write_text(md_content, encoding="utf-8")
        manifest["summary_md"] = f"/api/v1/review-intelligence/jobs/{job_id}/alex-qa/exports/{export_id}/summary.md"
        downloads = {
            "report_xlsx": f"/api/v1/review-intelligence/jobs/{job_id}/downloads/report_xlsx",
            "qa_xlsx": manifest["download"],
            "summary_md": manifest["summary_md"],
        }
        current = get_job(job_id) or {}
        _update(job_id, downloads={**current.get("downloads", {}), "qa_xlsx": manifest["download"]}, message="Rufus/Alex筛选分析已生成独立问答文件，证据可在该文件内追溯")
    else:
        _write_json(_alex_qa_dir(directory) / "analysis.json", {"scope": scope, "records": enriched, "insights": insights, "classification_failures": classification_failures})
        downloads = _refresh_alex_reports(job_id, report)
        current = get_job(job_id) or {}
        suffix = f"，{len(classification_failures)} 条待重试" if classification_failures else ""
        _update(job_id, downloads=downloads, message=f"Rufus/Alex问答交叉验证完成{suffix}；原始问答、分析结果和评论证据已写入独立问答文件")
    return {"total": len(normalized), "classified": len(enriched), "failed": len(classification_failures), "insight_count": len(insights), "scope": scope, "export_id": export_id, "downloads": downloads}


def _alex_auto_state_path(job_id: str) -> Path:
    return _alex_qa_dir(_job_dir(job_id)) / "auto-run.json"


def _alex_auto_public(state: dict[str, Any]) -> dict[str, Any]:
    return _alex_state_public(state, _safe_error_message)


def alex_qa_auto_status(job_id: str) -> dict[str, Any]:
    path = _alex_auto_state_path(job_id)
    if not path.is_file():
        return _alex_auto_public({})
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return _alex_auto_public({"status": "failed", "message": "自动采集检查点损坏，请重新创建问题计划"})
    return _alex_auto_public(state if isinstance(state, dict) else {})


def _save_alex_auto_state(job_id: str, state: dict[str, Any]) -> None:
    """保存采集断点，且保证"保存失败"不会把采集线程带走。

    实测故障（2026-10-12 d031f078）：断点写入撞上文件锁抛异常，异常穿透到线程外层，
    线程直接结束、状态却留在 running，任务从此不再推进。因此这里最多重试 3 次，
    仍失败就退化成旁路标记文件 + 审计（绝不向外抛），交给看守线程去对账。
    """
    state["updated_at"] = datetime.now(timezone.utc).isoformat()
    path = _alex_auto_state_path(job_id)
    last_error: Exception | None = None
    for attempt in range(3):
        try:
            _write_json(path, state)
            return
        except Exception as exc:  # noqa: BLE001 - 保存失败不能让采集线程死掉
            last_error = exc
            time.sleep(0.2 * (attempt + 1))
    try:
        _write_json(path.with_name(path.name + ".recovery.json"), {
            "at": datetime.now(timezone.utc).isoformat(),
            "error": f"{type(last_error).__name__}: {last_error}"[:200],
            "state": state,
        })
    except Exception:  # noqa: BLE001 - 旁路也写不了就只能记审计
        pass
    try:
        _append_audit_event(job_id, "alex_auto_state_save_failed", {
            "error": f"{type(last_error).__name__}: {last_error}"[:200],
        })
    except Exception:  # noqa: BLE001
        pass


def _alex_auto_callback_path(job_id: str, question_id: str) -> Path:
    return _alex_qa_dir(_job_dir(job_id)) / "callbacks" / f"{question_id}.json"


def handle_alex_auto_callback(job_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    """Accept a completion hint; Runs API remains the only answer source."""
    qid = str(payload.get("question_id") or "").strip()
    if not re.fullmatch(r"AQ\d{3}", qid):
        raise ValueError("question_id格式无效")
    path = _alex_auto_state_path(job_id)
    if not path.is_file():
        raise ValueError("自动采集状态不存在")
    state = _read_json(path)
    questions = state.get("questions") or []
    item = next((entry for entry in questions if entry.get("id") == qid), None)
    if not isinstance(item, dict):
        raise ValueError(f"题目 {qid} 不存在")
    if item.get("status") == "completed":
        return {"accepted": False, "reason": "already_completed", "question_id": qid}
    run_id = str(item.get("hermes_run_id") or "").strip()
    if not run_id:
        raise ValueError("题目尚未登记Hermes run_id")
    # Never accept answer/status from the callback. The signal is idempotent
    # and only asks the polling worker to query the registered run immediately.
    signal_path = _alex_auto_callback_path(job_id, qid)
    _write_json(signal_path, {
        "question_id": qid,
        "run_id": run_id,
        "received_at": datetime.now(timezone.utc).isoformat(),
    })
    return {"accepted": True, "question_id": qid}


_ALEX_QUESTION_TOPICS = (
    "购买决策顾虑", "用户画像", "适用场景", "规格兼容",
    "好评点", "差评点", "质量风险", "改进期待",
)
def _alex_question_prompt(context: dict[str, Any], candidate_count: int) -> str:
    return (
        "你是亚马逊购买前问答调研规划器。下面是一次评论分析的范围与结构化属性（不含评论正文）。\n"
        f"请生成 {candidate_count} 个互不重复、每条不超过 500 字符、可直接询问 Amazon Rufus/Alex 的问题。\n"
        "每条问题必须带两个标签：\n"
        f"- scope：只能是「通用」或「产品特殊」（通用=任何同类产品都该问；产品特殊=必须结合本次的规格/尺寸/形状/材质等具体值才有意义）\n"
        f"- topic：只能是下列之一：{'、'.join(_ALEX_QUESTION_TOPICS)}\n"
        "要求：\n"
        "1. 8 个 topic 每个至少 2 条候选，不要全挤在质量或差评。\n"
        "2. 「购买决策顾虑」只问买之前的犹豫（价格值不值、要不要买、担心什么），不要写成本品与竞品对比两套题。\n"
        "3. 「产品特殊」的问题里要带上本次数据里的具体值（例如尺寸、形状、材质、包装数量）。\n"
        "4. 每条问题都必须自带品类方向：题面要点明「是什么品类的东西 + 关键规格特征」"
        "（写法示例：品类名 + 该品类最关键的一两个规格，具体用词必须按本次分析的真实产品写），"
        "让 Rufus 只看问题就知道在问哪一类产品；"
        "禁止出现「这个产品」「这款」「这类产品」等没有品类指向的模糊说法。\n"
        "5. 不得编造产品事实，不得要求登录信息，不得调用工具。\n"
        "只返回严格 JSON：{\"questions\":[{\"question\":\"...\",\"scope\":\"通用\",\"topic\":\"好评点\"}]}\n\n"
        + json.dumps(context, ensure_ascii=False, separators=(",", ":"))
    )


def _alex_parse_candidates(payload: Any, source: str) -> list[dict[str, str]]:
    if not isinstance(payload, dict):
        return []
    values = payload.get("questions")
    if not isinstance(values, list):
        return []
    items: list[dict[str, str]] = []
    for value in values:
        if isinstance(value, dict):
            question = str(value.get("question") or value.get("query") or "").strip()
            scope = str(value.get("scope") or "").strip()
            topic = str(value.get("topic") or "").strip()
        else:
            question, scope, topic = str(value or "").strip(), "", ""
        if not question or len(question) > 500:
            continue
        if scope not in {"通用", "产品特殊"}:
            scope = "通用"
        topic = _alex_topic_of(topic)
        items.append({"question": question, "scope": scope, "topic": topic, "source": source})
    return items


def _alex_topic_of(raw: str) -> str:
    """把模型写出的 topic 说法（可能有变体）归到 8 个标准 topic 上。"""
    text = str(raw or "").strip()
    if text in _ALEX_QUESTION_TOPICS:
        return text
    rules = (
        ("购买决策顾虑", ("决策", "购买", "值不值", "要不要买", "价格顾虑")),
        ("用户画像", ("画像", "人群", "受众", "使用者是谁")),
        ("适用场景", ("场景", "用途", "使用场合")),
        ("规格兼容", ("规格", "尺寸", "兼容", "适配", "型号")),
        ("差评点", ("差评", "痛点", "抱怨", "不满")),
        ("好评点", ("好评", "卖点", "满意", "称赞")),
        ("质量风险", ("质量", "风险", "耐用", "生锈", "断裂")),
        ("改进期待", ("改进", "期待", "建议", "缺什么", "功能缺失")),
    )
    for topic, keywords in rules:
        if any(keyword in text for keyword in keywords):
            return topic
    return "好评点"


def _alex_json_model_call(endpoint: str, model: str, prompt: str, *, api_key: str = "", transport: str = "ollama", timeout: float = 240) -> Any:
    import requests  # 与本模块其它模型调用一致，函数内导入
    if transport == "openai-compatible":
        headers = {"Content-Type": "application/json"}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        url = endpoint.rstrip("/")
        if not url.endswith("/chat/completions"):
            url = f"{url}/chat/completions"
        response = requests.post(
            url,
            headers=headers,
            json={"model": model, "messages": [{"role": "user", "content": prompt}], "temperature": 0.2,
                  "response_format": {"type": "json_object"}},
            timeout=timeout,
        )
        envelope = response.json()
        content = str(((envelope.get("choices") or [{}])[0].get("message") or {}).get("content") or "")
    else:
        response = requests.post(
            endpoint,
            json={"model": model, "messages": [{"role": "user", "content": prompt}], "stream": False,
                  "think": False, "options": {"temperature": 0.2, "num_predict": 3000}},
            timeout=timeout,
        )
        envelope = response.json()
        message = envelope.get("message") if isinstance(envelope.get("message"), dict) else {}
        content = str(message.get("content") or envelope.get("response") or "")
    cleaned = content.strip().removeprefix("```json").removeprefix("```").removesuffix("```").strip()
    return json.loads(cleaned)


def _alex_rule_dedupe(items: list[dict[str, str]]) -> tuple[list[dict[str, str]], list[dict[str, str]]]:
    kept: list[dict[str, str]] = []
    dropped: list[dict[str, str]] = []
    seen: set[str] = set()
    for item in items:
        key = re.sub(r"[^\w\u4e00-\u9fff]+", "", str(item.get("question") or "").lower())
        if not key or key in seen:
            dropped.append({**item, "reason": "规则去重"})
            continue
        seen.add(key)
        kept.append(item)
    return kept, dropped


def _alex_semantic_dedupe(items: list[dict[str, str]]) -> tuple[list[dict[str, str]], list[dict[str, str]]]:
    """让本地模型给出「与前面某题同义」的编号，同义题丢弃（保留先出现的）。"""
    if len(items) < 3:
        return items, []
    settings = get_settings()
    listing = {str(index): item["question"] for index, item in enumerate(items)}
    prompt = (
        "下面是候选调研问题清单（编号: 问题）。请找出「意思重复」的问题，只输出每个重复项对应的编号，"
        "以及它重复于哪个更靠前的编号。\n"
        "规则：意思相同或高度接近的都算重复；只输出重复项（每组保留编号最小的那条）；没有问题重复时返回空数组。\n"
        "只输出 JSON：{\"duplicates\":[{\"index\":3,\"same_as\":1}]}\n\n"
        + json.dumps(listing, ensure_ascii=False)
    )
    try:
        parsed = _alex_json_model_call(
            settings.review_intelligence_model_endpoint,
            str(getattr(settings, "review_intelligence_model_id", "") or ""),
            prompt,
            # 本地模型被占用时快速放弃，交给远程模型做语义去重
            timeout=45,
        )
    except Exception:  # noqa: BLE001 - 本地模型不可用时改用远程模型做语义去重
        deepseek_base = str(getattr(settings, "deepseek_base_url", "") or "")
        deepseek_key = str(getattr(settings, "deepseek_api_key", "") or "")
        if not (deepseek_base and deepseek_key):
            raise
        parsed = _alex_json_model_call(
            deepseek_base,
            str(getattr(settings, "deepseek_flash_model_id", "") or ""),
            prompt,
            api_key=deepseek_key,
            transport="openai-compatible",
            timeout=120,
        )
    duplicated: dict[int, int] = {}
    for entry in (parsed.get("duplicates") if isinstance(parsed, dict) else None) or []:
        try:
            index = int(entry.get("index"))
            same_as = int(entry.get("same_as"))
        except (TypeError, ValueError, AttributeError):
            continue
        if 0 <= index < len(items) and 0 <= same_as < index:
            duplicated[index] = same_as
    # 模型容易过度合并：最多丢弃 30%，其余保留（宁多勿少，配额阶段再收敛）
    max_drop = max(0, int(len(items) * 0.3))
    if len(duplicated) > max_drop:
        for index in sorted(duplicated)[max_drop:]:
            duplicated.pop(index, None)
    kept, dropped = [], []
    for index, item in enumerate(items):
        if index in duplicated:
            dropped.append({**item, "reason": f"语义去重(同于#{duplicated[index]})"})
        else:
            kept.append(item)
    return kept, dropped


def _alex_quota_select(items: list[dict[str, str]], *, per_topic_cap: int = 8) -> list[dict[str, str]]:
    """不设总条数上限：只做均衡——通用/产品特殊交替取，同一 topic 最多 per_topic_cap 条，避免扎堆。"""
    universal = [item for item in items if item.get("scope") == "通用"]
    special = [item for item in items if item.get("scope") == "产品特殊"]
    chosen: list[dict[str, str]] = []
    topic_count: dict[str, int] = {topic: 0 for topic in _ALEX_QUESTION_TOPICS}
    while universal or special:
        advanced = False
        for pool in (universal, special):
            while pool:
                item = pool.pop(0)
                if topic_count[item["topic"]] >= per_topic_cap:
                    continue
                topic_count[item["topic"]] += 1
                chosen.append(item)
                advanced = True
                break
        if not advanced:
            break
    return chosen


def build_alex_question_set(job_id: str, context: dict[str, Any]) -> dict[str, Any] | None:
    """两个模型各出候选 → 规则去重 → 语义去重 → 配额筛出 30 题（失败返回 None，调用方退回旧逻辑）。"""
    settings = get_settings()
    prompt = _alex_question_prompt(context, 20)
    candidates: list[dict[str, str]] = []
    deepseek_base = str(getattr(settings, "deepseek_base_url", "") or "")
    deepseek_key = str(getattr(settings, "deepseek_api_key", "") or "")
    if deepseek_base and deepseek_key:
        try:
            # 远程模型出更多候选，保证去重与配额之后仍能凑满 30 题
            prompt = _alex_question_prompt(context, 20)
            parsed = _alex_json_model_call(
                deepseek_base,
                str(getattr(settings, "deepseek_flash_model_id", "") or ""),
                prompt,
                api_key=deepseek_key,
                transport="openai-compatible",
                timeout=180,
            )
            candidates += _alex_parse_candidates(parsed, "deepseek")
        except Exception as exc:  # noqa: BLE001
            _append_audit_event(job_id, "alex_question_candidates_failed", {"model": "deepseek", "error": f"{type(exc).__name__}: {exc}"[:160]})
            prompt = _alex_question_prompt(context, 20)
    # 两个模型都要问满 20 条候选；本地模型不可用时只记审计事件，不拖住整条链路
    try:
        parsed = _alex_json_model_call(
            settings.review_intelligence_model_endpoint,
            str(getattr(settings, "review_intelligence_model_id", "") or ""),
            prompt,
            # 本地模型经常被其它任务占用：给它 45 秒，拿不到就直接用远程模型的候选
            timeout=45,
        )
        candidates += _alex_parse_candidates(parsed, "qwen")
    except Exception as exc:  # noqa: BLE001 - 单模型失败不影响另一路
        _append_audit_event(job_id, "alex_question_candidates_failed", {
            "model": "qwen", "hint": "本地模型可能被占用，已改用远程模型候选",
            "error": f"{type(exc).__name__}: {exc}"[:160],
        })
    if len(candidates) < 10:
        return None
    kept, dropped = _alex_rule_dedupe(candidates)
    try:
        kept, semantic_dropped = _alex_semantic_dedupe(kept)
    except Exception as exc:  # noqa: BLE001 - 语义去重失败就跳过，保留规则去重结果
        _append_audit_event(job_id, "alex_question_semantic_dedupe_skipped", {"error": f"{type(exc).__name__}: {exc}"[:160]})
        semantic_dropped = []
    chosen = _alex_quota_select(kept)
    if len(chosen) < 5:
        return None
    topic_cover = {topic: sum(1 for item in chosen if item["topic"] == topic) for topic in _ALEX_QUESTION_TOPICS}
    return {
        "生成时间": datetime.now(timezone.utc).isoformat(),
        "候选数": {"qwen": sum(1 for item in candidates if item["source"] == "qwen"),
                   "deepseek": sum(1 for item in candidates if item["source"] == "deepseek")},
        "去重": {"规则": dropped, "语义": semantic_dropped},
        "配额": {"通用": sum(1 for item in chosen if item["scope"] == "通用"),
                 "产品特殊": sum(1 for item in chosen if item["scope"] == "产品特殊"),
                 "topic覆盖": topic_cover,
                 "说明": "不设总条数上限；同一 topic 最多 8 条，通用/产品特殊交替排布"},
        "items": chosen,
    }


def _alex_questions_path(job_dir: Path) -> Path:
    return _alex_qa_dir(job_dir) / "questions.json"


def load_alex_question_set(job_id: str) -> dict[str, Any]:
    """读取已生成的问答集（题目 + 类型 + 主题 + 来源）。"""
    path = _alex_questions_path(_job_dir(job_id))
    if not path.is_file():
        return {"total": 0, "items": []}
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001 - 文件坏了按没有处理
        return {"total": 0, "items": []}
    if not isinstance(doc, dict):
        return {"total": 0, "items": []}
    items = doc.get("题目") if isinstance(doc.get("题目"), list) else None
    if not items:
        # 兼容历史写法：早期自动链路只写了 items（question/scope/topic/source），
        # 归一成「题目」结构，免得人工界面和总报表读到空。
        raw_items = doc.get("items") if isinstance(doc.get("items"), list) else []
        items = [
            {"序号": index, "问题": str(item.get("question") or ""), "类型": str(item.get("scope") or ""),
             "主题": str(item.get("topic") or ""), "来源": str(item.get("source") or "")}
            for index, item in enumerate(raw_items, start=1) if isinstance(item, dict)
        ]
    return {"total": len(items or []), "items": items or [], "quota": doc.get("配额")}


def generate_alex_question_set(
    job_id: str, *, scope_mode: str = "product", filter_query: str = "", refresh_report: bool = True,
) -> dict[str, Any]:
    """手动生成问答集：落盘 questions.json，并把「问答集」表写进当前任务的评论分析总报表。"""
    directory = _job_dir(job_id)
    context = _alex_auto_plan_context(job_id, scope_mode, filter_query)
    plan = build_alex_question_set(job_id, context)
    if not plan or not plan.get("items"):
        raise ValueError("问答集生成失败：两个模型都没有给出足够候选，请稍后重试")
    numbered = [
        {"序号": index, "问题": str(item["question"]), "类型": str(item["scope"]),
         "主题": str(item["topic"]), "来源": str(item["source"])}
        for index, item in enumerate(plan["items"], start=1)
    ]
    _write_json(_alex_questions_path(directory), {**plan, "题目": numbered})
    if refresh_report:
        result_path = directory / _DOWNLOADS["json"][0]
        if result_path.is_file():
            report = json.loads(result_path.read_text(encoding="utf-8"))
            report["问答集"] = numbered
            _write_json(result_path, report)
            try:
                _refresh_main_report_with_alex(job_id, report)
            except Exception as exc:  # noqa: BLE001 - 报表刷新失败不影响题库落盘
                _append_audit_event(job_id, "alex_question_report_refresh_failed", {"error": f"{type(exc).__name__}: {exc}"[:200]})
    _append_audit_event(job_id, "alex_question_set_generated", {"count": len(numbered), "配额": plan.get("配额")})
    return {"total": len(numbered), "items": numbered, "quota": plan.get("配额")}


def _alex_auto_plan_context(job_id: str, scope_mode: str, filter_query: str) -> dict[str, Any]:
    report_path = _job_dir(job_id) / _DOWNLOADS["json"][0]
    if not report_path.is_file():
        raise ValueError("评论分析尚未完成，无法规划 Rufus/Alex 自动调研")
    report = json.loads(report_path.read_text(encoding="utf-8"))
    if not isinstance(report, dict):
        raise ValueError("评论分析结构化结果无效")
    scope = _alex_dynamic_scope(report, scope_mode, filter_query)
    summary = report.get("summary") if isinstance(report.get("summary"), dict) else {}
    variants = []
    for item in (report.get("子体分类概览") or [])[:80]:
        if not isinstance(item, dict):
            continue
        variants.append({
            "parent_asin": item.get("父体ASIN") or item.get("父ASIN") or "",
            "asin": item.get("子ASIN") or "",
            "model": item.get("型号显示名") or item.get("标准型号键") or "",
            "dynamic_attributes": item.get("动态筛选属性") or [],
        })
    labels = []
    for row in (report.get("aggregates") or []):
        if not isinstance(row, dict):
            continue
        label = str(row.get("canonical_zh") or row.get("parent_label_zh") or row.get("normalized_label_zh") or "").strip()
        if label and label not in labels:
            labels.append(label)
        if len(labels) >= 30:
            break
    return {
        "job_id": job_id,
        "product_asin": summary.get("product_asin") or report.get("product_asin") or "",
        "competitor_asins": summary.get("competitor_asins") or report.get("competitor_asins") or [],
        "scope_mode": scope_mode,
        "scope_criteria": scope.get("criteria") or [],
        "matched_asins": scope.get("matched_asins") or [],
        "variants": variants,
        "aggregated_demand_labels": labels,
    }


def _alex_skill_root() -> Path:
    configured = Path(get_settings().review_intelligence_alex_skill_root)
    if not configured.is_absolute():
        configured = Path(__file__).resolve().parents[4] / configured
    return configured.resolve()


def _alex_gateway_preflight() -> tuple[bool, str]:
    settings = get_settings()
    if not settings.review_intelligence_alex_auto_enabled:
        return False, "Rufus/Alex自动采集未启用"
    if not settings.hermes_agent_base_url_stripped:
        return False, "未配置本机 Hermes Gateway 地址"
    if not settings.hermes_agent_api_key:
        return False, "未配置 Hermes Gateway API密钥，无法安全隔离和续接任务会话"
    if not (_alex_skill_root() / "SKILL.md").is_file():
        return False, "amazon-alexa-qa Skill未安装到项目"
    online, detail = probe_alex_gateway()
    if not online:
        return False, (
            "本机 Hermes Gateway 未启动或无法访问："
            f"{_safe_error_message(detail, 200)}；"
            "Gateway 由开发人员手动启动（本项目不再自动拉起），"
            "请先启动 hermes gateway 再续跑；已完成题目不受影响"
        )
    return True, "Hermes Gateway配置预检通过；额度、登录和页面状态将在首题校验"


def _stop_alex_auto(job_id: str, status: str, message: str) -> None:
    path = _alex_auto_state_path(job_id)
    if not path.is_file():
        return
    try:
        state = _read_json(path)
    except (OSError, json.JSONDecodeError):
        return
    if state.get("status") not in {"completed", "abandoned", "cancelled"}:
        state.update(status=status, message=message)
        _save_alex_auto_state(job_id, state)


def _alex_should_stop(job_id: str) -> str:
    auto = alex_qa_auto_status(job_id)
    if auto.get("status") in {"abandoned", "cancelled", "paused"}:
        return str(auto.get("status"))
    job = get_job(job_id) or {}
    if job.get("status") in {"abandoned", "cancelled", "paused", "pause_requested"}:
        return str(job.get("status"))
    return ""


@contextlib.contextmanager
def _alex_cross_process_gate(job_id: str) -> Iterator[None]:
    """Serialize browser ownership across API worker processes."""
    gate = _root() / "alex-auto-global"
    while True:
        stopped = _alex_should_stop(job_id)
        if stopped:
            raise JobPausedError(f"Alex自动采集已{stopped}")
        try:
            with _file_lock(gate, timeout=1.0):
                yield
                return
        except OSError:
            # 另一个后端进程正占着浏览器通道：把"排队中"写进状态（消息没变就不重复写，避免刷盘）
            try:
                queued_state = _read_json(_alex_auto_state_path(job_id))
                if str(queued_state.get("status") or "") in {"queued", "running"}:
                    queued_message = "排队中：浏览器通道被另一个采集任务占用，正在等待空闲后自动开始"
                    if queued_state.get("message") != queued_message:
                        queued_state.update(status="queued", message=queued_message)
                        _save_alex_auto_state(job_id, queued_state)
            except Exception:  # noqa: BLE001 - 写不进去也不影响排队等待
                pass
            continue


def _alex_run_gone(exc: Exception) -> bool:
    """异常是否表示网关注册表里已经查不到这个 run（网关重启/状态被清理）。"""
    text = str(exc).lower()
    return "run_not_found" in text or "run not found" in text


def _alex_stop_quietly(run_id: str) -> None:
    """停止远端 run；失败不影响本地断点记录。"""
    if not run_id:
        return
    try:
        stop_alex_acquisition_run(run_id)
    except Exception:
        pass


def _alex_wait_for_run(
    job_id: str,
    item: dict[str, Any],
    run_id: str,
    state: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """等单个 Hermes run 结束并取回回答。

    单次轮询失败（客户端超时、连接抖动）不放弃这次采集：run 可能仍在正常执行，
    回答只在 run 结束时才可取回——实测两次轮询失败就放弃，会把 10 秒后就能拿到的
    回答丢掉（AQ007：10:57:32 最后一次成功轮询，run 10:58:26 正常结束，回答被丢）。
    只有网关明确回报 run 不存在（run_not_found）才交给上层重建。
    """
    settings = get_settings()
    # 判定"卡死"看的是有没有进展，不是跑了多久：真实问答一道题 5~45 分钟很常见
    # （等 Rufus 流式回答），旧代码固定 600 秒上限会把还在正常工作的 run 掐掉、白丢
    # 回答；反过来真卡死时又不该干等。所以：空闲超时（默认 240s 无任何进展）+
    # 一个很宽的硬上限（30 分钟）兜底。判死前先做最后一次取回。
    idle_timeout = max(
        30, int(getattr(settings, "review_intelligence_alex_idle_timeout_seconds", 240) or 240)
    )
    hard_deadline = time.monotonic() + max(1800, int(settings.hermes_agent_timeout_seconds) * 6)
    next_fallback_poll = 0.0
    consecutive_poll_errors = 0
    max_poll_errors = 5
    last_progress = time.monotonic()
    last_fingerprint: tuple[Any, ...] | None = None

    def _abandon(reason: str) -> None:
        """停掉远端 run、标记状态后中止本题（断点保留，可续跑）。"""
        _alex_stop_quietly(run_id)
        item.update(hermes_status="stopping")
        if state is not None:
            _save_alex_auto_state(job_id, state)
        raise RuntimeError(reason)

    while True:
        stopped = _alex_should_stop(job_id)
        if stopped:
            _alex_stop_quietly(run_id)
            raise JobPausedError(f"Alex自动采集已{stopped}")
        now = time.monotonic()
        if now - last_progress >= idle_timeout:
            # 长时间无进展：先最后取回一次（可能刚好跑完），拿不到再停掉 run，
            # 由上层用会话记录抢救回答；都拿不到才判本题失败。
            latest = None
            try:
                latest = get_alex_acquisition_run(run_id)
            except Exception:
                latest = None
            if latest is not None and str(latest.get("status") or "").lower() == "completed":
                item["hermes_status"] = "completed"
                if state is not None:
                    _save_alex_auto_state(job_id, state)
                return parse_alex_acquisition_run(latest)
            _abandon(f"Hermes单题运行 {idle_timeout} 秒无任何进展，已请求停止；可从该题断点续跑")
        if now >= hard_deadline:
            _abandon("Hermes单题运行超出硬上限，已请求停止；可从该题断点续跑")

        signal_path = _alex_auto_callback_path(job_id, str(item.get("id") or ""))
        callback_received = False
        if signal_path.is_file():
            try:
                signal = _read_json(signal_path)
                callback_received = str(signal.get("run_id") or "") == run_id
                if callback_received:
                    signal_path.unlink(missing_ok=True)
            except (OSError, json.JSONDecodeError):
                pass
        now = time.monotonic()
        if not callback_received and now < next_fallback_poll:
            time.sleep(0.5)
            continue
        next_fallback_poll = now + 15.0
        try:
            result = get_alex_acquisition_run(run_id)
            consecutive_poll_errors = 0
        except Exception as exc:
            if _alex_run_gone(exc):
                raise
            consecutive_poll_errors += 1
            if consecutive_poll_errors < max_poll_errors:
                time.sleep(1.0)
                continue
            # 抖动持续到上限：最后核对一次，仍失败才停掉这个 run 并判定本题失败，
            # 避免留下一个还在跑、却永远没人取结果的孤儿 run。
            try:
                result = get_alex_acquisition_run(run_id)
            except Exception as final_exc:
                if _alex_run_gone(final_exc):
                    raise
                _alex_stop_quietly(run_id)
                raise
            consecutive_poll_errors = 0
        # 进展指纹：网关注册表里的 updated_at 随每次工具事件刷新；只要它在动，这题就还
        # 活着，不该被空闲超时判死。网关没给 updated_at 时退化成只看硬上限。
        fingerprint = (result.get("updated_at"), result.get("last_event"), str(result.get("status") or ""))
        if result.get("updated_at") is None or fingerprint != last_fingerprint:
            last_fingerprint = fingerprint
            last_progress = time.monotonic()
        run_status = str(result.get("status") or "unknown").lower()
        item["hermes_status"] = run_status
        if state is not None:
            _save_alex_auto_state(job_id, state)
        if run_status == "completed":
            return parse_alex_acquisition_run(result)
        if run_status in {"failed", "cancelled"}:
            raise RuntimeError(str(result.get("error") or f"Hermes run {run_status}"))
        if run_status == "waiting_for_approval":
            _alex_stop_quietly(run_id)
            raise RuntimeError("Hermes请求了非预期人工审批，运行已停止")
        time.sleep(1.0)


def _alex_collect_question(
    job_id: str,
    item: dict[str, Any],
    question: str,
    state: dict[str, Any] | None = None,
) -> dict[str, Any]:
    # Hermes 只在内存里保留 run 状态：网关重启后旧 run_id 永远查不到（HTTP 404
    # run_not_found）。处理顺序是：① 先从本机 Hermes 会话记录里把该 run 已经产出的
    # 回答取回（零成本，run 常常已经跑完）；② 取不到才丢断点、清空 hermes_run_id 并
    # 重建一次本题的采集（上限 1 次）。否则每次续跑都会死死卡在同一个死 run_id 上
    # （实测连报 13 次 404、13 次整题重跑，无法自行恢复）。
    def _recover_answer(lost_run_id: str) -> dict[str, Any] | None:
        recovered = recover_alex_acquisition_answer(lost_run_id)
        if recovered is None:
            return None
        item["hermes_status"] = "recovered"
        if state is not None:
            _save_alex_auto_state(job_id, state)
        return recovered

    def _drop_lost_run() -> None:
        # run 已经不在网关注册表里（不存在的东西没有可停的）：只清本地断点即可，
        # 否则每次续跑都会多打一次注定 404 的 stop 请求，把真正的故障掩盖在噪声里。
        item.update(hermes_status="lost")
        item.pop("hermes_run_id", None)
        if state is not None:
            _save_alex_auto_state(job_id, state)

    for rebuild in range(2):
        run_id = str(item.get("hermes_run_id") or "").strip()
        if run_id:
            # A backend restart can happen after Hermes accepted or even completed
            # the run. Re-attach to that exact run before creating another one.
            try:
                existing = get_alex_acquisition_run(run_id)
            except Exception as exc:
                if not _alex_run_gone(exc):
                    raise
                existing = None
            if existing is None:
                recovered = _recover_answer(run_id)
                if recovered is not None:
                    return recovered
                _drop_lost_run()
                run_id = ""
            else:
                existing_status = str(existing.get("status") or "unknown").lower()
                item["hermes_status"] = existing_status
                if existing_status == "completed":
                    parsed = parse_alex_acquisition_run(existing)
                    if str(parsed.get("response") or parsed.get("answer") or "").strip():
                        return parsed
                    # run 状态 completed 但没产出答案（上一次以失败报告收尾，例如
                    # Rufus 面板 403）：不能复用，否则每次续跑都在 0 秒内返回同一个
                    # 旧错误，attempts 被瞬间耗尽，永远无法真正重试。
                    item.pop("hermes_run_id", None)
                    run_id = ""
                elif existing_status in {"failed", "cancelled"}:
                    item.pop("hermes_run_id", None)
                    run_id = ""

        if not run_id:
            started = start_alex_acquisition_run({
                "job_id": job_id,
                "question_id": item.get("id"),
                "question": question,
            })
            run_id = str(started.get("run_id") or "").strip()
            if not run_id:
                raise RuntimeError("Hermes Runs API未返回run_id")
            item.update(hermes_run_id=run_id, hermes_status=str(started.get("status") or "started"))
            if state is not None:
                _save_alex_auto_state(job_id, state)

        try:
            return _alex_wait_for_run(job_id, item, run_id, state)
        except JobPausedError:
            raise
        except Exception as exc:
            if not _alex_run_gone(exc):
                # 运行被判卡死/超时并已停掉：先按 run_id 从 Hermes 会话记录抢救回答，
                # 抢救到就算这题成功（不浪费已经产出的内容），拿不到才认失败。
                recovered = _recover_answer(run_id)
                if recovered is not None:
                    return recovered
                raise
            recovered = _recover_answer(run_id)
            if recovered is not None:
                return recovered
            _drop_lost_run()
            if rebuild:
                raise RuntimeError(
                    "Hermes run 连续丢失（Gateway 可能反复重启），已清空本题断点；"
                    "Gateway 稳定后续跑会重新采集本题"
                ) from exc
            continue

    raise RuntimeError("Alex采集未能取回结果")


def _alex_gateway_connection_failed(exc: Exception) -> bool:
    """Return True when continuing would only repeat a dead Gateway request."""
    text = str(exc).lower()
    return any(marker in text for marker in (
        "hermes-agent connection failed",
        "connection refused",
        "远程主机强迫关闭",
        "目标计算机积极拒绝",
        "winerror 10054",
        "winerror 10061",
    ))


def _run_alex_auto(job_id: str) -> None:
    global _ALEX_AUTO_HOLDER
    path = _alex_auto_state_path(job_id)
    acquired = False
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
        state.update(status="queued", message="正在等待本机 Hermes/Amazon 单通道队列")
        _save_alex_auto_state(job_id, state)
        with _ALEX_AUTO_LOCK:
            if job_id not in _ALEX_AUTO_WAITING:
                _ALEX_AUTO_WAITING.append(job_id)
        waited_seconds = 0
        while not _ALEX_AUTO_GATE.acquire(timeout=3.0):
            with _ALEX_AUTO_LOCK:
                waiters_ahead = _ALEX_AUTO_WAITING.index(job_id) if job_id in _ALEX_AUTO_WAITING else 0
                holder = _ALEX_AUTO_HOLDER
            ahead = waiters_ahead + (1 if holder and holder != job_id else 0)
            state.update(
                status="queued",
                message=(
                    f"排队中：本机同一时间只能跑一个 Rufus/Alex 采集，前面还有 {ahead} 个任务；"
                    f"轮到你会自动开始（已排队 {waited_seconds} 秒）"
                    if ahead else "正在等待本机 Hermes/Amazon 单通道空闲，马上开始"
                ),
            )
            _save_alex_auto_state(job_id, state)
            waited_seconds += 3
        acquired = True
        with _ALEX_AUTO_LOCK:
            if job_id in _ALEX_AUTO_WAITING:
                _ALEX_AUTO_WAITING.remove(job_id)
            _ALEX_AUTO_HOLDER = job_id
        with _alex_cross_process_gate(job_id):
            state = json.loads(path.read_text(encoding="utf-8"))
            ready, reason = _alex_gateway_preflight()
            if not ready:
                state.update(status="blocked", message=reason)
                _save_alex_auto_state(job_id, state)
                return
            state.update(status="running", message="正在逐题采集 Rufus/Alex 问答；每题完成后立即保存")
            _save_alex_auto_state(job_id, state)
            questions = state.get("questions") or []
            total_count = len(questions)
            for item in questions:
                if item.get("status") == "completed":
                    continue
                question = str(item.get("question") or "").strip()
                max_attempts = 3  # 首次 + 最多 2 次重试，防止无限消耗模型额度
                while item.get("status") != "completed" and int(item.get("attempts") or 0) < max_attempts:
                    if _alex_should_stop(job_id):
                        raise JobPausedError("Alex自动采集已停止")
                    attempt = int(item.get("attempts") or 0) + 1
                    item.update(status="running", attempts=attempt, error="")
                    completed_before = sum(1 for entry in questions if entry.get("status") == "completed")
                    state.update(
                        status="running",
                        message=f"正在采集第 {completed_before + 1}/{total_count} 题（第 {attempt}/{max_attempts} 次尝试）；已完成内容已保存",
                    )
                    _save_alex_auto_state(job_id, state)
                    try:
                        single = _alex_collect_question(job_id, item, question, state)
                        response = str(single.get("response") or single.get("answer") or "").strip()
                        if not response:
                            raise RuntimeError(str(single.get("message") or "回答为空"))
                        store_alex_qa(job_id, [{"question": question, "answer": response, "source": "Amazon Rufus/Alex自动采集"}], "Amazon Rufus/Alex自动采集")
                        item.update(status="completed", answer_saved=True, error="")
                    except Exception as exc:
                        error_text = _safe_error_message(exc, 300)
                        item.update(status="failed", error=error_text)
                        if _alex_gateway_connection_failed(exc):
                            recovered = False
                            for probe in range(3):
                                state.update(status="reconnecting", message=f"Hermes Gateway短暂中断，正在恢复（{probe + 1}/3）；已完成题已保存")
                                _save_alex_auto_state(job_id, state)
                                time.sleep(2)
                                ready, _ = _alex_gateway_preflight()
                                if ready:
                                    recovered = True
                                    break
                            if not recovered:
                                state.update(status="blocked", message="Hermes Gateway连接中断；已完成题已保存，其余问题可从断点续跑")
                                _save_alex_auto_state(job_id, state)
                                return
                        if int(item.get("attempts") or 0) < max_attempts:
                            state.update(status="running", message=f"第 {completed_before + 1}/{total_count} 题失败，将自动重试（剩余 {max_attempts - int(item.get('attempts') or 0)} 次）")
                            _save_alex_auto_state(job_id, state)
                            time.sleep(1)
                            continue
                    _save_alex_auto_state(job_id, state)

            completed_count = sum(1 for item in state.get("questions") or [] if item.get("status") == "completed")
            failed_count = sum(1 for item in state.get("questions") or [] if item.get("status") == "failed")
            if completed_count == 0:
                state.update(status="failed", message="自动采集没有获得有效回答；检查Amazon登录、页面状态或Hermes浏览器权限")
                _save_alex_auto_state(job_id, state)
                return
            result = analyze_alex_qa_and_refresh_report(
                job_id,
                str(state.get("scope_mode") or "product"),
                str(state.get("filter_query") or ""),
                str(state.get("model_choice") or "local_qwen"),
            )
            final_status = "failed" if failed_count else "completed"
            final_message = (
                f"已保存并交叉验证 {completed_count} 题，另有 {failed_count} 题失败，可从断点续跑"
                if failed_count else "自动采集及交叉验证完成"
            )
            state.update(status=final_status, message=final_message, download=(result.get("downloads") or {}).get("qa_xlsx", ""))
            _save_alex_auto_state(job_id, state)
            _append_audit_event(job_id, "alex_auto_completed" if not failed_count else "alex_auto_partial", {
                "question_count": len(state.get("questions") or []),
                "completed": completed_count,
                "failed": failed_count,
                "model_choice": state.get("model_choice") or "local_qwen",
            })
    except JobPausedError:
        pass
    except Exception as exc:
        try:
            state = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
        except Exception:
            state = {}
        state.update(status="failed", message=_safe_error_message(exc, 1000))
        _save_alex_auto_state(job_id, state)
    finally:
        if acquired:
            _ALEX_AUTO_GATE.release()
        with _ALEX_AUTO_LOCK:
            _ALEX_AUTO_THREADS.pop(job_id, None)
            if job_id in _ALEX_AUTO_WAITING:
                _ALEX_AUTO_WAITING.remove(job_id)
            if _ALEX_AUTO_HOLDER == job_id:
                _ALEX_AUTO_HOLDER = None


_ALEX_AUTO_RECONCILE_AT = 0.0


def _reconcile_alex_auto_threads() -> int:
    """看守：断点说"在跑"、内存里却没有采集线程 → 抢救回答并改成可续跑。

    实测故障（2026-10-12 d031f078）：采集线程提前结束，状态却留在 running，回调信号
    摆在目录里都没人消费，任务永远停在第 12 题。这里每 60 秒对账一次：
    ① 先把已完成的远端 run 的回答存进问答库（不浪费已经产出的内容）；
    ② 拿不到回答的题重置为待办；③ 按开关决定是否自动续跑。
    """
    global _ALEX_AUTO_RECONCILE_AT
    now = time.monotonic()
    if now - _ALEX_AUTO_RECONCILE_AT < 60:
        return 0
    _ALEX_AUTO_RECONCILE_AT = now
    jobs_root = _root() / "jobs"
    if not jobs_root.is_dir():
        return 0
    try:
        auto_resume = bool(get_settings().review_intelligence_alex_resume_on_startup)
    except Exception:  # noqa: BLE001
        auto_resume = False
    rescued = 0
    for path in list(jobs_root.glob("*/alex_qa/auto-run.json")):
        job_id = path.parents[1].name
        try:
            with _ALEX_AUTO_LOCK:
                thread = _ALEX_AUTO_THREADS.get(job_id)
                if thread is not None and thread.is_alive():
                    continue
                _ALEX_AUTO_THREADS.pop(job_id, None)
            state = _read_json(path)
            if str(state.get("status") or "") not in {"running", "queued"}:
                continue
            questions = [item for item in (state.get("questions") or []) if isinstance(item, dict)]
            stuck = [item for item in questions if str(item.get("status")) == "running"]
            if not stuck:
                continue
            for item in stuck:
                run_id = str(item.get("hermes_run_id") or "")
                answer = None
                if run_id:
                    info = None
                    try:
                        info = get_alex_acquisition_run(run_id)
                    except Exception:  # noqa: BLE001 - 查不到就退回会话记录
                        info = None
                    if isinstance(info, dict) and str(info.get("status") or "").lower() == "completed":
                        parsed = parse_alex_acquisition_run(info)
                        if str(parsed.get("response") or parsed.get("answer") or "").strip():
                            answer = parsed
                    if answer is None:
                        try:
                            answer = recover_alex_acquisition_answer(run_id)
                        except Exception:  # noqa: BLE001
                            answer = None
                text = str((answer or {}).get("response") or (answer or {}).get("answer") or "").strip()
                item.pop("hermes_run_id", None)
                item.pop("hermes_status", None)
                if text:
                    store_alex_qa(job_id, [{
                        "question": str(item.get("question") or ""),
                        "answer": text,
                        "source": "Amazon Rufus/Alex自动采集",
                    }], "Amazon Rufus/Alex自动采集")
                    item.update(status="completed", error="")
                    rescued += 1
                else:
                    item.update(status="pending", attempts=0, error="")
            state.update(
                status="queued" if auto_resume else "blocked",
                message=("采集线程中断，已抢救的回答已保存；正在自动续跑" if auto_resume
                         else "采集线程中断，已抢救的回答已保存；可点续跑继续"),
            )
            _save_alex_auto_state(job_id, state)
            _append_audit_event(job_id, "alex_auto_reconciled", {
                "rescued": rescued, "auto_resume": auto_resume, "stuck": len(stuck),
            })
            if auto_resume:
                _launch_alex_auto(job_id)
        except Exception as exc:  # noqa: BLE001 - 单个任务对账失败不影响其它任务
            try:
                _append_audit_event(job_id, "alex_auto_reconcile_failed", {
                    "error": f"{type(exc).__name__}: {exc}"[:200],
                })
            except Exception:  # noqa: BLE001
                pass
    return rescued


def _launch_alex_auto(job_id: str) -> None:
    with _ALEX_AUTO_LOCK:
        running = _ALEX_AUTO_THREADS.get(job_id)
        if running and running.is_alive():
            raise ValueError("该任务的 Rufus/Alex 自动采集正在运行")
        thread = threading.Thread(target=_run_alex_auto, args=(job_id,), name=f"alex-auto-{job_id[:8]}", daemon=True)
        _ALEX_AUTO_THREADS[job_id] = thread
        thread.start()


def start_alex_qa_auto(job_id: str, request: Any) -> dict[str, Any]:
    questions = list(request.questions or [])
    if not questions:
        # 人工问答与自动问答共用同一份题：优先用已生成的问答集
        stored = load_alex_question_set(job_id)
        questions = [str(item.get("问题") or "") for item in (stored.get("items") or []) if str(item.get("问题") or "").strip()]
    if not questions:
        context = _alex_auto_plan_context(job_id, request.scope_mode, request.filter_query)
        question_set = None
        try:
            # 新版：两个模型各出候选 → 规则/语义去重 → 按配额筛选（不设总数上限）。
            # 必须走 generate_alex_question_set（手动按钮同一个函数），
            # 这样落盘格式与「题目：序号/问题/类型/主题/来源」完全一致：
            # 人工界面、总报表、以及下次自动问答复用，才都读得到同一份题。
            question_set = generate_alex_question_set(
                job_id, scope_mode=request.scope_mode, filter_query=request.filter_query,
            )
        except Exception as exc:  # noqa: BLE001 - 规划失败退回旧的 8 题逻辑，不阻断采集
            _append_audit_event(job_id, "alex_question_plan_failed", {"error": f"{type(exc).__name__}: {exc}"[:200]})
        if question_set and question_set.get("items"):
            questions = [
                str(item.get("问题") or "").strip()
                for item in question_set["items"]
                if str(item.get("问题") or "").strip()
            ]
            _append_audit_event(job_id, "alex_question_set_built", {
                "count": len(questions), "配额": question_set.get("配额"),
            })
        else:
            questions = request_alex_question_plan(context)
    state = _build_alex_plan_state(request, questions)
    _save_alex_auto_state(job_id, state)
    _append_audit_event(job_id, "alex_auto_planned", {"question_count": len(questions), "confirmed": bool(request.confirmed)})
    if request.confirmed:
        state.update(status="queued", message="已确认，等待本机Amazon浏览器采集")
        _save_alex_auto_state(job_id, state)
        _launch_alex_auto(job_id)
    return _alex_auto_public(state)


def resume_alex_qa_auto(job_id: str) -> dict[str, Any]:
    path = _alex_auto_state_path(job_id)
    if not path.is_file():
        raise ValueError("当前任务没有可恢复的 Rufus/Alex 自动采集断点")
    state = json.loads(path.read_text(encoding="utf-8"))
    state = _prepare_alex_resume(state)
    _save_alex_auto_state(job_id, state)
    _append_audit_event(job_id, "alex_auto_resumed", {"question_count": len(state.get("questions") or [])})
    _launch_alex_auto(job_id)
    return _alex_auto_public(state)


def recover_alex_auto_jobs() -> int:
    """Recover confirmed interrupted Alex tasks after an API restart."""
    recovered = 0
    jobs_root = _root() / "jobs"
    if not jobs_root.is_dir():
        return 0
    for path in jobs_root.glob("*/alex_qa/auto-run.json"):
        try:
            state = _read_json(path)
            job_id = path.parents[1].name
            auto_resume = bool(get_settings().review_intelligence_alex_resume_on_startup)
            # Reconcile an accepted run before re-queueing. Completed answers
            # are persisted; active runs are retained for exact-run adoption.
            for item in state.get("questions") or []:
                run_id = str(item.get("hermes_run_id") or "").strip()
                if item.get("status") == "running" and run_id:
                    try:
                        remote = get_alex_acquisition_run(run_id)
                        remote_status = str(remote.get("status") or "unknown").lower()
                        item["hermes_status"] = remote_status
                        if remote_status == "completed":
                            single = parse_alex_acquisition_run(remote)
                            response = str(single.get("response") or single.get("answer") or "").strip()
                            if not response:
                                raise RuntimeError("Hermes已完成Run未包含有效回答")
                            store_alex_qa(job_id, [{
                                "question": str(item.get("question") or ""),
                                "answer": response,
                                "source": "Amazon Rufus/Alex自动采集",
                            }], "Amazon Rufus/Alex自动采集")
                            item.update(status="completed", answer_saved=True, error="")
                        elif not auto_resume:
                            stop_alex_acquisition_run(run_id)
                    except Exception:
                        # Keep the run id. A later explicit resume will first
                        # query it again and cannot silently duplicate a question.
                        if not auto_resume:
                            try:
                                stop_alex_acquisition_run(run_id)
                            except Exception:
                                pass
            state = _prepare_alex_restart(state, auto_resume)
            if state is None:
                continue
            _save_alex_auto_state(job_id, state)
            if auto_resume:
                _launch_alex_auto(job_id)
            recovered += 1
        except (OSError, ValueError, json.JSONDecodeError):
            continue
    return recovered


def _model_stream_text(value: Any) -> str:
    """兼容模型供应方的字符串、文本对象及内容块数组，始终返回纯文本。"""
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        return "".join(_model_stream_text(item) for item in value)
    if isinstance(value, dict):
        for key in ("text", "content", "value", "output_text"):
            if key in value:
                text = _model_stream_text(value.get(key))
                if text:
                    return text
        return ""
    return str(value)


def chat_about_job_stream(job_id: str, question: str, reasoning: bool = False, model_choice: str = 'local_qwen'):
    """逐段返回基于任务报告生成的回答，兼容 Ollama NDJSON 流。"""
    job = get_job(job_id)
    if job is None:
        raise ValueError("任务不存在")
    job_dir = _job_dir(job_id)
    context = _chat_context(job_dir, question)
    if not context:
        raise ValueError("该任务还没有可用的分析产物（总结或结构化结果），请先完成评论分析")
    settings = get_settings()
    if not settings.review_intelligence_enable_model:
        raise ValueError("本地模型未启用（REVIEW_INTELLIGENCE_ENABLE_MODEL=false）")
    if reasoning:
        prompt = (
            "你是一名亚马逊评论洞察报告助手，正在为用户讲解一份中文业务报告。\n"
            "硬性要求：\n"
            "1. 只能依据下方【上下文】作答，禁止编造数据、标签或结论；\n"
            "2. 在内部完成交叉核对；回答只保留与问题直接相关且能影响判断的信息，不展示无关推理过程；\n"
            "3. 用简体中文简洁回答，先给结论，再用“依据”给出必要数据；默认最多给出5项，用户明确要求全部时才完整列举；\n"
            "4. 引用数据时带出具体数值和标签名；引用评论证据时给出证据编号（如 B0XXXX-R0004）；\n"
            "5. 用户询问具体问题时，优先使用命中的母标签、细标签和原始证据，不得用宽泛维度替代具体结论；\n"
            "6. 必须解释指标方向：痛点/未满足需求提及率越高通常越差，卖点越高通常越好，场景/人群频率不表示好坏；\n"
            "7. 不复述产品清单、任务背景或无关指标，不用低相关内容凑答案；若问题超出上下文范围，直接说明“报告中未包含该信息”；\n"
            "8. 本任务不区分产品与竞品：未点名具体 ASIN/产品/竞品时，一律先按【整体口径】（全部 ASIN 合并）回答，再按需要补充分布；禁止只答竞品或只答某一类 ASIN。\n\n"
            f"【上下文】\n{context[:30000]}\n\n"
            f"【用户问题】\n{question}\n\n"
            "【回答】"
        )
        temperature = 0.2
        num_predict = 10000
    else:
        prompt = (
            "你是一名亚马逊评论洞察报告助手，正在为用户讲解一份中文业务报告。\n"
            "硬性要求：\n"
            "1. 只能依据下方【上下文】作答，禁止编造数据、标签或结论；\n"
            "2. 用简体中文简洁回答，先给结论再给必要依据；默认最多给出5项，用户明确要求全部时才完整列举；\n"
            "3. 引用数据时带出具体数值和标签名；引用评论证据时给出证据编号（如 B0XXXX-R0004）；\n"
            "4. 用户询问具体问题时，优先使用命中的母标签、细标签和原始证据，不得用宽泛维度替代具体结论；\n"
            "5. 必须解释指标方向：痛点/未满足需求提及率越高通常越差，卖点越高通常越好，场景/人群频率不表示好坏；\n"
            "6. 不复述产品清单、任务背景或无关指标，不用低相关内容凑答案；若问题超出上下文范围，直接说明“报告中未包含该信息”；\n"
            "7. 本任务不区分产品与竞品：未点名具体 ASIN/产品/竞品时，一律先按【整体口径】（全部 ASIN 合并）回答，再按需要补充分布；禁止只答竞品或只答某一类 ASIN。\n\n"
            f"【上下文】\n{context[:30000]}\n\n"
            f"【用户问题】\n{question}\n\n"
            "【回答】"
        )
        temperature = 0.5
        num_predict = 6000
    import requests
    # 按用户选择路由到不同推理后端：本地 Ollama 走自有 NDJSON 协议；
    # deepseek / ephone(gpt) 走 OpenAI 兼容协议。
    if model_choice == 'local_qwen':
        endpoint = settings.review_intelligence_model_endpoint
        model_id = settings.review_intelligence_model_id
        extra_headers = {}
        is_ollama = True
    elif model_choice == 'deepseek_v4_1_flash':
        if not settings.deepseek_api_key:
            raise ValueError("云端模型未配置：后端缺少 DEEPSEEK_API_KEY，请联系管理员")
        endpoint = settings.deepseek_base_url
        model_id = settings.deepseek_flash_model_id
        extra_headers = {"Authorization": f"Bearer {settings.deepseek_api_key}"}
        is_ollama = False
    else:
        endpoint = settings.review_intelligence_model_endpoint
        model_id = settings.review_intelligence_model_id
        extra_headers = {}
        is_ollama = True

    def _post_stream(msgs):
        if is_ollama:
            body = {
                "model": model_id,
                "messages": msgs,
                "stream": True,
                "options": {"temperature": temperature, "num_predict": num_predict},
            }
        else:
            body = {
                "model": model_id,
                "messages": msgs,
                "stream": True,
                "temperature": temperature,
            }
        resp = requests.post(
            endpoint,
            json=body,
            headers={"Content-Type": "application/json", **extra_headers},
            timeout=(30, 300),
            stream=True,
        )
        resp.raise_for_status()
        return resp

    def _iter_stream_deltas(resp):
        """统一两种流式协议，yield 文本片段，返回是否被截断。"""
        truncated = False
        for raw in resp.iter_lines(decode_unicode=True):
            if not raw:
                continue
            if is_ollama:
                payload = json.loads(raw)
                message = payload.get("message") or {}
                content = _model_stream_text(message.get("content") if isinstance(message, dict) else message)
                if payload.get("error"):
                    raise ValueError(f"模型返回错误：{payload['error']}")
                if payload.get("done"):
                    truncated = str(payload.get("done_reason") or "").lower() in {"length", "max_tokens"}
            else:
                line = raw[5:].strip() if raw.startswith("data:") else raw.strip()
                if line == "[DONE]":
                    truncated = False
                    break
                if not line:
                    continue
                payload = json.loads(line)
                if payload.get("error"):
                    raise ValueError(f"模型返回错误：{payload['error']}")
                choices = payload.get("choices") or []
                content = ""
                if choices:
                    delta = choices[0].get("delta") or {}
                    chunk = delta.get("content")
                    if isinstance(chunk, str):
                        content = chunk
                    elif isinstance(chunk, list):
                        content = _model_stream_text(chunk)
            if content:
                yield str(content), truncated
        yield None

    emitted = False
    accumulated = ""
    messages = [{"role": "user", "content": prompt}]
    for segment in range(3):
        try:
            resp = _post_stream(messages)
        except requests.RequestException as exc:
            reason = str(exc)
            # 本地模型同一时间只处理一个推理请求：评论分析任务占满 GPU 时，聊天请求会排队直到读超时。
            # 这种情况不是故障，给运营一个可理解的提示，而不是一堆 HTTPConnectionPool 技术细节。
            if isinstance(exc, requests.exceptions.Timeout) or 'timed out' in reason.lower() or 'timeout' in reason.lower():
                raise ValueError(
                    "本地模型正在排队或忙碌：当前可能有评论分析任务正在占用模型服务器，"
                    "请稍等几分钟后再试。若急用，可在模型选项里切换到云端模型。"
                ) from exc
            raise ValueError(f"模型调用失败：{exc}") from exc
        truncated = False
        try:
            for item in _iter_stream_deltas(resp):
                if item is None:
                    break
                content, truncated = item
                if not isinstance(content, str):
                    content = ""
                if not content:
                    continue
                emitted = True
                accumulated += content
                yield content
        except Exception as exc:
            import traceback, os, tempfile
            tb = traceback.format_exc()
            try:
                logpath = os.path.join(tempfile.gettempdir(), "chat_error.log")
                with open(logpath, "w", encoding="utf-8") as f:
                    f.write("EXC TYPE: %r\nCONTENT TYPE: %r\nITEM: %r\n" % (type(exc).__name__, type(content).__name__ if 'content' in dir() else 'N/A', item if item is not None else None))
                    f.write(tb)
            except Exception:
                pass
            raise ValueError(f"模型流式响应无法解析：{exc}") from exc
        if not truncated:
            break
        if segment >= 2:
            yield "\n\n> 回答连续三次达到模型输出上限，以上内容可能仍不完整。请缩小问题范围后重试。"
            break
        messages = [
            {"role": "user", "content": prompt},
            {"role": "assistant", "content": accumulated},
            {"role": "user", "content": "请从刚才被截断的位置直接继续，不要重复已有内容；完成剩余部分并正常收尾。"},
        ]
    if not emitted:
        raise ValueError("模型返回为空，请检查模型服务或网络")


def chat_about_job(job_id: str, question: str, reasoning: bool = False, model_choice: str = 'local_qwen') -> str:
    """兼容旧调用：聚合流式分片并返回完整回答。"""
    return "".join(chat_about_job_stream(job_id, question, reasoning, model_choice)).strip()
