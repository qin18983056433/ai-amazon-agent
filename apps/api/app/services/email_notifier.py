"""评论分析任务邮件推送：复用 SMTP 配置，发给任务发起人的邮箱。

和 wecom_notifier 平行：状态白名单、收件人解析、失败不阻断任务。
收件人取当前登录用户（job.owner_id）绑定的邮箱；没绑邮箱直接跳过。
"""

from __future__ import annotations

import logging
import smtplib
from email.message import EmailMessage
from typing import Any

from app.core.config import get_settings
from app.services.wecom_notifier import (
    _MODEL_LABELS,
    _STATUS_LABELS,
    _duration_text,
    _format_rate,
)


logger = logging.getLogger(__name__)

_FILE_LABELS = {
    "report_xlsx": "中文分析报表（xlsx）",
    "raw_xlsx": "评论原始数据（xlsx）",
    "markdown": "分析摘要（md）",
    "qa_xlsx": "问答集（xlsx）",
    "json": "结构化数据（json）",
}

_BLOCKS = (
    ("消费者画像", "top_personas"),
    ("使用场景", "top_scenes"),
    ("未满足需求", "top_unmet"),
    ("好评", "top_selling"),
    ("差评", "top_pains"),
    ("购买动机", "purchase_motives"),
)


def _configured() -> bool:
    settings = get_settings()
    return bool(settings.smtp_host.strip() and (settings.smtp_from_email.strip() or settings.smtp_username.strip()))


def _enabled_statuses() -> set[str]:
    raw = str(get_settings().email_notify_statuses or "")
    return {item.strip() for item in raw.split(",") if item.strip()}


def _safe_error(error: object, *, limit: int = 500) -> str:
    text = str(error or "")
    secret = str(get_settings().smtp_password or "")
    if secret:
        text = text.replace(secret, "[REDACTED]")
    return text[:limit]


def _owner_email(job: dict[str, Any]) -> str:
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
            return str(user.email or "").strip() if user else ""
    except Exception as exc:  # noqa: BLE001 查询失败不能影响任务
        logger.warning("email owner lookup failed job=%s owner=%s error=%s",
                       job.get("job_id"), owner, _safe_error(exc))
        return ""


def _base_url(job: dict[str, Any]) -> str:
    scope = job.get("analysis_scope") if isinstance(job.get("analysis_scope"), dict) else {}
    return str(scope.get("web_base_url") or get_settings().wecom_web_base_url or "").strip().rstrip("/")


def _top_names(items: object, limit: int = 5) -> str:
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


def _download_rows(job: dict[str, Any]) -> list[tuple[str, str]]:
    base = _base_url(job)
    downloads = job.get("downloads") if isinstance(job.get("downloads"), dict) else {}
    rows: list[tuple[str, str]] = []
    for kind, label in _FILE_LABELS.items():
        path = str(downloads.get(kind) or "").strip()
        if not path:
            continue
        rows.append((label, f"{base}{path}" if base else path))
    return rows


def build_review_job_email(job: dict[str, Any]) -> tuple[str, str, str]:
    """返回 (subject, text, html)。"""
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
    job_id = str(job.get("job_id") or "—")

    subject = f"【评论分析】{status_label} · {product_asin} · {asin_count} 个 ASIN"
    headline = f"评论分析{status_label}"

    facts = [
        ("产品 ASIN", product_asin),
        ("分析范围", f"{segment or '人工 ASIN'} · {asin_count} 个 ASIN"),
        ("分析模型", model),
        ("任务编号", job_id),
    ]
    duration = _duration_text(job)
    if duration:
        facts.append(("用时", duration))

    lines = [headline, ""] + [f"{key}：{value}" for key, value in facts]
    html_parts = [
        '<div style="font-family:-apple-system,Segoe UI,Microsoft YaHei,sans-serif;'
        'font-size:14px;color:#1f2328;line-height:1.6;max-width:680px">',
        f'<h2 style="margin:0 0 4px">{headline}</h2>',
        f'<p style="margin:0 0 16px;color:#57606a">{product_asin} · {asin_count} 个 ASIN · {model}</p>',
        '<table cellpadding="4" cellspacing="0" style="border-collapse:collapse;font-size:13px">',
    ]
    for key, value in facts:
        html_parts.append(
            f'<tr><td style="color:#57606a;padding-right:16px">{key}</td><td>{value}</td></tr>'
        )
    html_parts.append("</table>")

    if status in {"completed", "completed_partial"}:
        lines.extend([
            "",
            f"原始评论：{int(kpis.get('raw_reviews') or 0):,}",
            f"有效评论：{int(kpis.get('effective_reviews') or 0):,}",
            f"核心场景：{int(kpis.get('core_scenes') or 0)}",
            f"优先痛点：{int(kpis.get('priority_pains') or 0)}",
            "",
            "六大板块 Top 5",
        ])
        html_parts.extend([
            '<h3 style="margin:20px 0 8px">数据概览</h3>',
            '<table cellpadding="4" cellspacing="0" style="border-collapse:collapse;font-size:13px">',
        ])
        for key, value in (
            ("原始评论", f"{int(kpis.get('raw_reviews') or 0):,}"),
            ("有效评论", f"{int(kpis.get('effective_reviews') or 0):,}"),
            ("核心场景", str(int(kpis.get("core_scenes") or 0))),
            ("优先痛点", str(int(kpis.get("priority_pains") or 0))),
        ):
            html_parts.append(f'<tr><td style="color:#57606a;padding-right:16px">{key}</td><td>{value}</td></tr>')
        html_parts.append("</table>")

        html_parts.append(
            '<h3 style="margin:20px 0 8px">六大板块 Top 5</h3>'
            '<table cellpadding="8" cellspacing="0" style="border-collapse:collapse;font-size:13px;width:100%">'
            '<tr style="background:#f6f8fa">'
            '<th align="left" style="border-bottom:1px solid #d0d7de">板块</th>'
            '<th align="left" style="border-bottom:1px solid #d0d7de">Top 5（占比）</th></tr>'
        )
        for title, key in _BLOCKS:
            rendered = _top_names(summary.get(key))
            lines.append(f"· {title}：{rendered}")
            html_parts.append(
                f'<tr><td valign="top" style="border-bottom:1px solid #eaeef2;color:#57606a;white-space:nowrap">{title}</td>'
                f'<td style="border-bottom:1px solid #eaeef2">{rendered}</td></tr>'
            )
        html_parts.append("</table>")
    elif status == "failed":
        reason = _safe_error(job.get("error") or job.get("message") or "未知错误")
        lines.extend(["", f"失败原因：{reason}"])
        html_parts.append(
            f'<p style="margin:16px 0;padding:12px;background:#fff1f0;border-left:3px solid #cf222e">'
            f"失败原因：{reason}</p>"
        )
    else:
        message = str(job.get("message") or "").strip()
        if message:
            lines.extend(["", message])
            html_parts.append(f'<p style="color:#57606a">{message}</p>')

    rows = _download_rows(job)
    if rows:
        lines.extend(["", "分析数据文件"])
        html_parts.append('<h3 style="margin:20px 0 8px">分析数据文件</h3><ul style="padding-left:20px;margin:0">')
        for label, url in rows:
            lines.append(f"· {label}：{url}")
            html_parts.append(f'<li><a href="{url}" style="color:#0969da">{label}</a></li>')
        html_parts.append("</ul>")

    base = _base_url(job)
    if base and job.get("job_id"):
        page = f"{base}/workspace/review-insights/operations?job={job_id}"
        lines.extend(["", f"查看完整报告：{page}"])
        html_parts.append(
            f'<p style="margin:20px 0 0"><a href="{page}" style="display:inline-block;padding:8px 16px;'
            f'background:#0969da;color:#fff;border-radius:6px;text-decoration:none">查看完整报告</a></p>'
        )

    html_parts.append(
        '<p style="margin:24px 0 0;color:#8b949e;font-size:12px">本邮件由乐萍电商工作台自动发送，请勿直接回复。</p>'
        "</div>"
    )
    return subject, "\n".join(lines), "".join(html_parts)


def send_email(to: str, subject: str, text: str, html: str = "") -> None:
    settings = get_settings()
    from_email = settings.smtp_from_email.strip() or settings.smtp_username.strip()
    if not settings.smtp_host.strip() or not from_email:
        raise RuntimeError("邮件服务尚未配置，请联系管理员")

    message = EmailMessage()
    message["Subject"] = subject
    message["From"] = from_email
    message["To"] = to
    message.set_content(text)
    if html:
        message.add_alternative(html, subtype="html")

    if settings.smtp_use_ssl:
        client: smtplib.SMTP = smtplib.SMTP_SSL(settings.smtp_host, settings.smtp_port, timeout=20)
    else:
        client = smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=20)
    with client:
        client.ehlo()
        if settings.smtp_use_starttls and not settings.smtp_use_ssl:
            client.starttls()
            client.ehlo()
        if settings.smtp_username:
            client.login(settings.smtp_username, settings.smtp_password)
        client.send_message(message)


def notify_review_job_email(job: dict[str, Any]) -> bool:
    status = str(job.get("status") or "")
    if status not in _enabled_statuses():
        return False
    if not get_settings().email_notify_enabled:
        return False
    if not _configured():
        logger.debug("email notification skipped: smtp not configured")
        return False
    recipient = _owner_email(job)
    if not recipient:
        logger.debug("email notification skipped: owner has no email job=%s", job.get("job_id"))
        return False
    subject, text, html = build_review_job_email(job)
    try:
        send_email(recipient, subject, text, html)
        return True
    except Exception as exc:  # noqa: BLE001 通知失败不能影响分析任务
        logger.warning("email notification failed job=%s status=%s error=%s",
                       job.get("job_id"), status, _safe_error(exc))
        return False


def send_test_email(to: str, username: str = "") -> None:
    if not _configured():
        raise RuntimeError("邮件服务尚未配置 SMTP_HOST")
    if not str(to or "").strip():
        raise RuntimeError("当前账号尚未绑定邮箱")
    operator = f"（{username}）" if username else ""
    text = "\n".join([
        "评论分析邮件推送测试",
        f"配置已生效{operator}",
        "后续任务完成或失败时会发送同类邮件。",
    ])
    html = (
        '<div style="font-family:-apple-system,Segoe UI,Microsoft YaHei,sans-serif;font-size:14px">'
        "<h2 style=\"margin:0 0 8px\">评论分析邮件推送测试</h2>"
        f"<p>配置已生效{operator}</p>"
        '<p style="color:#57606a">后续任务完成或失败时会发送同类邮件。</p></div>'
    )
    try:
        send_email(to, "【评论分析】邮件推送测试", text, html)
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError(_safe_error(exc)) from exc
