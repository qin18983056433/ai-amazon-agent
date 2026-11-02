"""Bounded, read-only telemetry. Unknown values stay null, not synthetic zeroes."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import copy
import json
import math
from pathlib import Path
import re
import threading
import time
from urllib.parse import urlsplit, urlunsplit
from urllib.request import Request, build_opener, ProxyHandler, HTTPRedirectHandler

from sqlalchemy import func

from app.core.config import get_settings
from app.models.image_workspace import ImageJob
from app.models.image_queue import ImageTaskBatchItem
from app.models.market_research import MarketResearchJob
from app.models.video_generation import VideoGenerationJob

_cache: dict = {}
_lock = threading.Lock()
MAX_BODY = 2 * 1024 * 1024


def number(value):
    if isinstance(value, bool):
        return None
    try:
        result = float(value)
        return result if math.isfinite(result) and result >= 0 else None
    except (ValueError, TypeError):
        return None


def safe_error(value, settings) -> str:
    text = str(value or "")
    token = metrics_token(settings)
    if token:
        text = text.replace(token, "[已脱敏]")
    for key, secret in settings.model_dump().items():
        if any(word in key.lower() for word in ("password", "token", "api_key", "secret")) and isinstance(secret, str) and secret:
            text = text.replace(secret, "[已脱敏]")
    text = re.sub(r"https?://[^\s<>\"']+", "[链接已隐藏]", text)
    text = re.sub(r"(?i)(bearer\s+|(?:api[_-]?key|password|token|secret)\s*[:=]\s*)[^\s,;]+", r"\1[已脱敏]", text)
    text = re.sub(r"[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}", "[邮箱已隐藏]", text)
    text = re.sub(r"\b(?:sk-[A-Za-z0-9_-]{12,}|AKID[A-Za-z0-9]{12,})\b", "[密钥已隐藏]", text)
    return text[:500]


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        # Do not forward the exporter credential to a redirect target.
        return None


def read_json(url: str, timeout: float, token: str = ""):
    parsed = urlsplit(url)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username or parsed.password or parsed.query:
        raise ValueError("Invalid telemetry endpoint")
    headers = {"Accept": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    # Explicitly bypass environment proxies for LAN hosts; never follow redirects.
    opener = build_opener(ProxyHandler({}), _NoRedirect())
    with opener.open(Request(url, headers=headers, method="GET"), timeout=timeout) as response:
        raw = response.read(MAX_BODY + 1)
    if len(raw) > MAX_BODY:
        raise ValueError("Telemetry response too large")
    data = json.loads(raw)
    if not isinstance(data, dict):
        raise ValueError("Telemetry response must be an object")
    return data


def ollama_root(endpoint: str) -> str:
    parsed = urlsplit(endpoint)
    return urlunsplit((parsed.scheme, parsed.netloc, "", "", ""))


def collect_host(root: str, settings) -> dict:
    host = {"name": urlsplit(root).hostname or "模型机", "online": False,
            "models_available": False, "inventory_available": False,
            "models": [], "installed_models": [], "warnings": []}
    timeout = max(0.2, min(settings.compute_monitor_timeout_seconds, 10))
    # Failure of /api/ps is not an empty model list; preserve availability separately.
    try:
        data = read_json(root + "/api/ps", timeout)
        if not isinstance(data.get("models"), list):
            raise ValueError("models missing")
        for model in data["models"]:
            if not isinstance(model, dict) or not isinstance(model.get("name"), str):
                raise ValueError("invalid model record")
            host["models"].append({"name": model["name"][:200], "size_bytes": number(model.get("size")),
                "vram_bytes": number(model.get("size_vram")), "context_length": number(model.get("context_length")),
                "expires_at": model.get("expires_at") if isinstance(model.get("expires_at"), str) else None,
                "gpu_assignment": None})
        host.update(online=True, models_available=True)
    except Exception:
        host["models"] = []
        host["warnings"].append("加载模型接口不可用或响应无效；不等于当前未加载模型")
    try:
        data = read_json(root + "/api/tags", timeout)
        if not isinstance(data.get("models"), list):
            raise ValueError("models missing")
        host["installed_models"] = [m["name"][:200] for m in data["models"] if isinstance(m, dict) and isinstance(m.get("name"), str)]
        host.update(online=True, inventory_available=True)
    except Exception:
        host["warnings"].append("已安装模型接口不可用或响应无效")
    return host


def metrics_token(settings) -> str:
    if settings.compute_metrics_token:
        return settings.compute_metrics_token
    if settings.compute_metrics_token_file:
        try:
            return Path(settings.compute_metrics_token_file).read_text(encoding="utf-8").strip()
        except (OSError, UnicodeError):
            pass
    return ""


def collect_gpu(settings) -> dict:
    result = {"available": False, "host": None, "observed_at": None, "gpus": [], "deployed_models": [], "deployments_available": False, "deployments_warning": "非 Ollama 模型状态未获取", "warning": "未配置只读 GPU 采集器（COMPUTE_METRICS_URL）"}
    if not settings.compute_metrics_url:
        return result
    token = metrics_token(settings)
    if not token:
        result["warning"] = "GPU 采集器缺少访问凭证"
        return result
    try:
        data = read_json(settings.compute_metrics_url, max(.2, min(settings.compute_monitor_timeout_seconds, 10)), token)
        if type(data.get("schema_version")) is not int or data["schema_version"] != 1 or not isinstance(data.get("gpus"), list):
            raise ValueError("invalid GPU schema")
        gpus = []
        for gpu in data["gpus"]:
            if not isinstance(gpu, dict) or not isinstance(gpu.get("name"), str) or gpu.get("index") is None:
                raise ValueError("invalid GPU record")
            gpus.append({"index": str(gpu["index"])[:20], "name": gpu["name"][:200],
                **{key: number(gpu.get(key)) for key in ("memory_total_mib", "memory_used_mib", "memory_free_mib", "utilization_percent", "temperature_c")}})
        result.update(available=True, host=urlsplit(settings.compute_metrics_url).hostname,
                      observed_at=data.get("observed_at") if isinstance(data.get("observed_at"), str) else None,
                      gpus=gpus, warning=None)
        if data.get('deployments_available') is True and isinstance(data.get('deployed_models'), list):
            models = []
            identities = set()
            for model in data['deployed_models']:
                if not isinstance(model, dict) or any(not isinstance(model.get(k), str) or not model[k].strip() for k in ('id', 'name', 'runtime')) or model['id'] in identities:
                    raise ValueError('Invalid deployed model record')
                identities.add(model['id'])
                models.append({**{k: model[k][:200] for k in ('id', 'name', 'runtime')},
                    **{k: model.get(k) if type(model.get(k)) is bool else None for k in ('installed', 'service_online', 'loaded')},
                    'active_model': str(model['active_model'])[:200] if isinstance(model.get('active_model'), str) else None,
                    'vram_bytes': None, 'context_length': None,
                    'warning': safe_error(model.get('warning'), settings) or None})
            result.update(deployed_models=models, deployments_available=True, deployments_warning=None)
        elif data.get('deployments_warning'):
            result['deployments_warning'] = safe_error(data['deployments_warning'], settings)
    except Exception:
        if result['available']:
            result['deployments_warning'] = '非 Ollama 模型记录无效，未采用；GPU 指标仍有效'
        else:
            result["warning"] = "GPU 采集器连接失败或响应无效；请检查采集器、令牌与网络"
    return result


def host_snapshot(settings) -> dict:
    roots = list(dict.fromkeys(ollama_root(url) for url in (settings.review_intelligence_model_endpoint, settings.review_rag_embedding_endpoint) if url))
    key = (tuple(roots), settings.compute_metrics_url, metrics_token(settings), settings.compute_monitor_timeout_seconds)
    with _lock:
        if _cache.get("key") == key and time.monotonic() - _cache.get("time", 0) < max(0, min(settings.compute_monitor_cache_seconds, 60)):
            return copy.deepcopy(_cache["value"])
        # Single-flight refresh; both the number of endpoints and response sizes are bounded.
        with ThreadPoolExecutor(max_workers=3) as pool:
            hosts = [pool.submit(collect_host, root, settings) for root in roots]
            gpu = pool.submit(collect_gpu, settings)
            value = {"observed_at": datetime.now(timezone.utc).isoformat(), "hosts": [h.result() for h in hosts], "gpu": gpu.result()}
        _cache.update(key=key, time=time.monotonic(), value=value)
        return copy.deepcopy(value)


def queue_snapshot(db, settings) -> tuple[list, list]:
    queues, errors = [], []
    # These are application job states, not the model runtime's internal scheduler.
    for label, model in (("图片批量队列", ImageTaskBatchItem), ("图片生成记录", ImageJob), ("市场调研", MarketResearchJob), ("视频任务", VideoGenerationJob)):
        try:
            counts = dict(db.query(model.status, func.count()).group_by(model.status).all())
            queues.append({"name": label, "available": True, "statuses": counts, "warning": None})
            timestamp = func.coalesce(getattr(model, "finished_at", model.created_at), getattr(model, "updated_at", model.created_at), model.created_at)
            columns = [model.id, timestamp.label("error_at")]
            if hasattr(model, "error_message"):
                columns.append(model.error_message)
            # Never materialize prompts, request payloads, or raw provider responses.
            for row in db.query(*columns).filter(model.status == "failed").order_by(timestamp.desc()).limit(10).all():
                errors.append({"source": label, "job_id": str(row.id), "time": row.error_at.isoformat() if row.error_at else None,
                    "message": safe_error(getattr(row, "error_message", None) or "任务失败（未存储错误详情）", settings)})
        except Exception:
            queues.append({"name": label, "available": False, "statuses": {}, "warning": "任务数据库读取失败"})
    root = Path(settings.review_intelligence_workspace) / "jobs"
    counts, failed, invalid = {}, [], 0
    try:
        # No use of job-service helpers: some create directories or recover workers.
        # Cap work on large histories, and disclose partial coverage.
        paths = []
        if root.is_dir():
            for directory in root.iterdir():
                if directory.is_symlink() or not directory.is_dir():
                    continue
                if len(paths) >= 2000:
                    break
                paths.append(directory / "status.json")
        for path in paths:
            try:
                if path.is_symlink() or path.stat().st_size > MAX_BODY:
                    raise ValueError("invalid status file")
                data = json.loads(path.read_text(encoding="utf-8"))
                state = data.get("status")
                if not isinstance(state, str) or not state or len(state) > 64:
                    raise ValueError("invalid status")
                counts[state] = counts.get(state, 0) + 1
                if state == "failed":
                    failed.append({"source": "评论分析", "job_id": path.parent.name,
                        "time": str(data.get("updated_at") or data.get("created_at") or "") or None,
                        "message": safe_error(data.get("error") or "任务失败", settings)})
            except (OSError, ValueError, TypeError, AttributeError):
                invalid += 1
        warning = "历史记录达到 2000 条上限，仅显示扫描范围" if len(paths) >= 2000 else None
        if invalid:
            warning = f"{invalid} 条状态记录无法读取，统计不完整"
        queues.append({"name": "评论分析", "available": root.is_dir() and not invalid, "statuses": counts,
            "warning": warning or (None if root.is_dir() else "任务目录不存在，未获取队列状态")})
        errors.extend(failed)
    except OSError:
        queues.append({"name": "评论分析", "available": False, "statuses": {}, "warning": "无法读取任务目录"})
    errors.sort(key=lambda error: error["time"] or "", reverse=True)
    return queues, errors[:20]


def get_overview(db) -> dict:
    settings = get_settings()
    snapshot = host_snapshot(settings)
    queues, errors = queue_snapshot(db, settings)
    return {**snapshot, "requested_at": datetime.now(timezone.utc).isoformat(), "queues": queues,
            "recent_errors": errors, "queue_note": "应用持久化任务状态（非 GPU / 云服务内部队列）；图片生成记录与批量项可能关联，不可相加。同步请求未落库阶段、MiniMax 云端队列未覆盖。最近错误限各数据库来源最新10条、合并最多20条。",
            "model_note": "模型显存是运行时报告的总值，不代表单卡分配；上下文为当前运行实例上限。"}
