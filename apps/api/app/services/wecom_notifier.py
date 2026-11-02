from __future__ import annotations

import logging
import threading
import time
from datetime import datetime
from typing import Any

import requests

from app.core.config import get_settings


logger = logging.getLogger(__name__)

_TOKEN_LOCK = threading.Lock()
_ACCESS_TOKEN = ""
_ACCESS_TOKEN_EXPIRES_AT = 0.0

_STATUS_LABELS = {
    "queued": "排队中",
    "running": "分析中",
    "completed": "已完成",
    "completed_partial": "部分完成",
    "failed": "失败",
    "paused": "已暂停",
    "cancelled": "已取消",
    "abandoned": "已放弃",
}

_MODEL_LABELS = {
    "local_qwen": "Qwen 3.8 27B（本地）",
    "deepseek_v4_1_flash": "DeepSeek V4.1 Flash",
    "deepseek_v4_flash": "DeepSeek V4 Flash",
    "deepseek_v4_pro": "DeepSeek V4 Pro",
    "gpt_5_6_sol": "GPT 5.6 Sol",
    "gpt_6_1_sol": "GPT 6.1 Sol",
}


def _safe_error(error: object, *, limit: int = 500) -> str:
    text = str(error or "")
    for secret in (str(get_settings().wecom_corp_secret or ""), _ACCESS_TOKEN):
        if secret:
            text = text.replace(secret, "[REDACTED]")
    return text[:limit]


def _configured() -> bool:
    settings = get_settings()
    return bool(
        settings.wecom_notify_enabled
        and settings.wecom_corp_id.strip()
        and settings.wecom_corp_secret.strip()
        and settings.wecom_agent_id.strip()
    )


def _enabled_statuses() -> set[str]:
    raw = str(get_settings().wecom_notify_statuses or "")
    return {item.strip() for item in raw.split(",") if item.strip()}


def _invalidate_token() -> None:
    global _ACCESS_TOKEN, _ACCESS_TOKEN_EXPIRES_AT
    with _TOKEN_LOCK:
        _ACCESS_TOKEN = ""
        _ACCESS_TOKEN_EXPIRES_AT = 0.0


def _truncate_utf8(text: str, limit: int = 3600) -> str:
    encoded = text.encode("utf-8")
    if len(encoded) <= limit:
        return text
    return encoded[:limit].decode("utf-8", errors="ignore") + "\n..."


def _get_access_token(*, force: bool = False) -> str:
    global _ACCESS_TOKEN, _ACCESS_TOKEN_EXPIRES_AT
    settings = get_settings()
    with _TOKEN_LOCK:
        if not force and _ACCESS_TOKEN and time.time() < _ACCESS_TOKEN_EXPIRES_AT - 120:
            return _ACCESS_TOKEN
        response = requests.get(
            "https://qyapi.weixin.qq.com/cgi-bin/gettoken",
            params={
                "corpid": settings.wecom_corp_id.strip(),
                "corpsecret": settings.wecom_corp_secret.strip(),
            },
            timeout=max(1, settings.wecom_timeout_seconds),
        )
        if response.status_code != 200:
            raise RuntimeError(f"企业微信 gettoken HTTP {response.status_code}")
        payload = response.json()
        if int(payload.get("errcode") or 0) != 0:
            raise RuntimeError(
                f"企业微信 gettoken 失败：{payload.get('errcode')} {payload.get('errmsg') or ''}".strip()
            )
        token = str(payload.get("access_token") or "").strip()
        if not token:
            raise RuntimeError("企业微信 gettoken 未返回 access_token")
        _ACCESS_TOKEN = token
        _ACCESS_TOKEN_EXPIRES_AT = time.time() + max(300, int(payload.get("expires_in") or 7200))
        return _ACCESS_TOKEN


def _send_markdown(content: str, touser: str) -> None:
    settings = get_settings()
    payload = {
        "touser": touser.strip(),
        "msgtype": "markdown",
        "agentid": int(settings.wecom_agent_id),
        "markdown": {"content": _truncate_utf8(content)},
        "duplicate_check_interval": 600,
    }
    last_error = ""
    for attempt in range(2):
        token = _get_access_token(force=attempt > 0)
        response = requests.post(
            "https://qyapi.weixin.qq.com/cgi-bin/message/send",
            params={"access_token": token},
            json=payload,
            timeout=max(1, settings.wecom_timeout_seconds),
        )
        if response.status_code != 200:
            raise RuntimeError(f"企业微信 message/send HTTP {response.status_code}")
        result = response.json()
        errcode = int(result.get("errcode") or 0)
        if errcode == 0:
            return
        last_error = f"{errcode} {result.get('errmsg') or ''}".strip()
        if errcode in {40014, 41001, 42001} and attempt == 0:
            _invalidate_token()
            continue
        break
    raise RuntimeError(f"企业微信 message/send 失败：{last_error}")


def _format_rate(value: object) -> str:
    try:
        rate = float(value)
    except (TypeError, ValueError):
        return ""
    if rate < 0:
        return ""
    if rate <= 1:
        rate *= 100
    return f"{rate:.1f}%"


def _top_items(items: object, limit: int = 5) -> str:
    if not isinstance(items, list):
        return "—"
    rendered: list[str] = []
    for item in items[:limit]:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or item.get("描述") or item.get("label") or "").strip()
        if not name:
            continue
        rate = _format_rate(item.get("rate") or item.get("占比") or item.get("mention_rate"))
        rendered.append(f"{name}（{rate}）" if rate else name)
    return "、".join(rendered) if rendered else "—"


def _duration_text(job: dict[str, Any]) -> str:
    try:
        started = datetime.fromisoformat(str(job.get("created_at") or "").replace("Z", "+00:00"))
        finished = datetime.fromisoformat(str(job.get("updated_at") or "").replace("Z", "+00:00"))
        seconds = max(0, int((finished - started).total_seconds()))
    except (TypeError, ValueError):
        return ""
    if seconds < 60:
        return f"{seconds} 秒"
    minutes = seconds // 60
    if minutes < 60:
        return f"{minutes} 分钟"
    return f"{minutes // 60} 小时 {minutes % 60} 分钟"


def _owner_wecom_user_id(job: dict[str, Any]) -> str:
    owner_id = job.get("owner_id")
    if owner_id is None:
        return ""
    try:
        owner = int(owner_id)
    except (TypeError, ValueError):
        return ""
    try:
        from app.db.session import SessionLocal
        from app.models.user import User

        with SessionLocal() as db:
            user = db.query(User).filter(User.id == owner).first()
            return str(user.wecom_user_id or "").strip() if user else ""
    except Exception as exc:  # noqa: BLE001 通知查询失败不能影响任务
        logger.warning("WeCom owner lookup failed job=%s owner=%s error=%s", job.get("job_id"), owner, _safe_error(exc))
        return ""


def build_review_job_message(job: dict[str, Any]) -> str:
    settings = get_settings()
    status = str(job.get("status") or "")
    status_label = _STATUS_LABELS.get(status, status or "未知状态")
    summary = job.get("summary") if isinstance(job.get("summary"), dict) else {}
    kpis = summary.get("kpis") if isinstance(summary.get("kpis"), dict) else {}
    scope = job.get("analysis_scope") if isinstance(job.get("analysis_scope"), dict) else {}
    metrics = job.get("metrics") if isinstance(job.get("metrics"), dict) else {}
    model = _MODEL_LABELS.get(str(metrics.get("model_choice") or ""), str(metrics.get("model_choice") or "—"))
    product_asin = str(scope.get("product_asin") or "—")
    segment = str(scope.get("market_segment") or "").strip()
    asin_count = int(scope.get("total_asin_count") or 1)

    title = {
        "running": "评论分析已开始",
        "completed": "评论分析已完成",
        "completed_partial": "评论分析部分完成",
        "failed": "评论分析失败",
        "paused": "评论分析已暂停",
        "cancelled": "评论分析已取消",
        "abandoned": "评论分析已放弃",
    }.get(status, f"评论分析：{status_label}")

    lines = [
        f"## {title}",
        f"> 状态：{status_label}",
        f"> 产品 ASIN：{product_asin}",
        f"> 分析范围：{segment or '人工 ASIN'} · {asin_count} 个 ASIN",
        f"> 分析模型：{model}",
        f"> 任务编号：{job.get('job_id') or '—'}",
    ]
    duration = _duration_text(job)
    if duration:
        lines.append(f"> 用时：{duration}")

    if status in {"completed", "completed_partial"}:
        lines.extend([
            "",
            "**数据概览**",
            f"> 原始评论：{int(kpis.get('raw_reviews') or 0):,}",
            f"> 有效评论：{int(kpis.get('effective_reviews') or 0):,}",
            f"> 核心场景：{int(kpis.get('core_scenes') or 0)}",
            f"> 优先痛点：{int(kpis.get('priority_pains') or 0)}",
            "",
            f"**消费者画像 Top 5**：{_top_items(summary.get('top_personas'))}",
            f"**使用场景 Top 5**：{_top_items(summary.get('top_scenes'))}",
            f"**未满足需求 Top 5**：{_top_items(summary.get('top_unmet'))}",
            f"**好评 Top 5**：{_top_items(summary.get('top_selling'))}",
            f"**差评 Top 5**：{_top_items(summary.get('top_pains'))}",
            f"**购买动机 Top 5**：{_top_items(summary.get('purchase_motives'))}",
        ])
    elif status == "failed":
        lines.extend(["", f"**失败原因**：{_safe_error(job.get('error') or job.get('message') or '未知错误')}"])
    else:
        message = str(job.get("message") or "").strip()
        if message:
            lines.extend(["", f"> {message}"])

    base_url = str(scope.get("web_base_url") or settings.wecom_web_base_url or "").strip().rstrip("/")
    if base_url and job.get("job_id"):
        lines.extend([
            "",
            f"[查看完整报告]({base_url}/workspace/review-insights/operations?job={job.get('job_id')})",
        ])
    return "\n".join(lines)


def notify_review_job_status(job: dict[str, Any]) -> bool:
    status = str(job.get("status") or "")
    if status not in _enabled_statuses():
        return False
    if not _configured():
        logger.debug("WeCom notification skipped: not configured")
        return False
    recipient = _owner_wecom_user_id(job)
    if not recipient:
        logger.warning("WeCom notification skipped: owner has no wecom_user_id job=%s", job.get("job_id"))
        return False
    try:
        _send_markdown(build_review_job_message(job), recipient)
        return True
    except Exception as exc:  # noqa: BLE001 通知失败不能影响分析任务
        logger.warning(
            "WeCom notification failed job=%s status=%s error=%s",
            job.get("job_id"), status, _safe_error(exc),
        )
        return False


def send_test_notification(username: str = "", wecom_user_id: str = "") -> None:
    if not _configured():
        raise RuntimeError("企业微信通知尚未配置 WECOM_CORP_SECRET")
    if not wecom_user_id.strip():
        raise RuntimeError("当前账号尚未配置企业微信 UserID")
    operator = f"（{username}）" if username else ""
    content = "\n".join([
        "## 评论分析企业微信推送测试",
        f"> 配置已生效{operator}",
        f"> 应用：{get_settings().wecom_agent_id}",
        "> 后续任务开始、完成或失败时会发送同类通知。",
    ])
    try:
        _send_markdown(content, wecom_user_id)
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError(_safe_error(exc)) from exc
