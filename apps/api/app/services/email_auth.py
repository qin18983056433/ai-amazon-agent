from __future__ import annotations

from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
import hashlib
import hmac
import re
import secrets
import smtplib

from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models.email_verification import EmailVerificationCode


EMAIL_PATTERN = re.compile(r'^[A-Za-z0-9.!#$%&\'*+/=?^_`{|}~-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+$')
PURPOSE_LABELS = {
    'login': '登录',
    'reset': '修改密码',
    'bind': '绑定邮箱',
}
MAX_VERIFY_ATTEMPTS = 5


class EmailDeliveryError(RuntimeError):
    pass


def normalize_email(value: str) -> str:
    email = value.strip().lower()
    if len(email) > 254 or not EMAIL_PATTERN.fullmatch(email):
        raise ValueError('请输入有效的邮箱地址')
    return email


def _code_hash(email: str, purpose: str, code: str) -> str:
    secret = get_settings().secret_key.encode('utf-8')
    payload = f'{email}:{purpose}:{code}'.encode('utf-8')
    return hmac.new(secret, payload, hashlib.sha256).hexdigest()


def _send_message(email: str, purpose: str, code: str) -> None:
    settings = get_settings()
    from_email = settings.smtp_from_email.strip() or settings.smtp_username.strip()
    if not settings.smtp_host.strip() or not from_email:
        raise EmailDeliveryError('邮件服务尚未配置，请联系管理员')

    purpose_label = PURPOSE_LABELS[purpose]
    message = EmailMessage()
    message['Subject'] = f'乐萍电商工作台{purpose_label}验证码'
    message['From'] = from_email
    message['To'] = email
    message.set_content(
        f'你正在进行{purpose_label}操作。\n\n验证码：{code}\n\n'
        f'验证码 {settings.email_code_expire_minutes} 分钟内有效，请勿转发给他人。'
    )

    try:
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
    except (OSError, smtplib.SMTPException) as exc:
        raise EmailDeliveryError('验证码邮件发送失败，请稍后重试或联系管理员') from exc


def send_verification_code(db: Session, email: str, purpose: str) -> None:
    if purpose not in PURPOSE_LABELS:
        raise ValueError('不支持的验证码用途')
    settings = get_settings()
    now = datetime.now(timezone.utc)
    cooldown_start = now - timedelta(seconds=max(1, settings.email_code_cooldown_seconds))
    recent = (
        db.query(EmailVerificationCode)
        .filter(
            EmailVerificationCode.email == email,
            EmailVerificationCode.purpose == purpose,
            EmailVerificationCode.created_at >= cooldown_start,
        )
        .first()
    )
    if recent is not None:
        raise ValueError(f'验证码发送过于频繁，请 {settings.email_code_cooldown_seconds} 秒后再试')

    day_start = now - timedelta(hours=24)
    sent_count = (
        db.query(EmailVerificationCode)
        .filter(EmailVerificationCode.email == email, EmailVerificationCode.created_at >= day_start)
        .count()
    )
    if sent_count >= max(1, settings.email_code_daily_limit):
        raise ValueError('该邮箱今日验证码发送次数已达上限，请明天再试')

    db.query(EmailVerificationCode).filter(
        EmailVerificationCode.email == email,
        EmailVerificationCode.purpose == purpose,
        EmailVerificationCode.consumed.is_(False),
    ).update({'consumed': True}, synchronize_session=False)

    code = f'{secrets.randbelow(1_000_000):06d}'
    row = EmailVerificationCode(
        email=email,
        purpose=purpose,
        code_hash=_code_hash(email, purpose, code),
        expires_at=now + timedelta(minutes=max(1, settings.email_code_expire_minutes)),
        consumed=False,
        attempt_count=0,
    )
    db.add(row)
    db.flush()
    _send_message(email, purpose, code)
    db.commit()


def verify_email_code(db: Session, email: str, purpose: str, code: str) -> EmailVerificationCode:
    now = datetime.now(timezone.utc)
    row = (
        db.query(EmailVerificationCode)
        .filter(
            EmailVerificationCode.email == email,
            EmailVerificationCode.purpose == purpose,
            EmailVerificationCode.consumed.is_(False),
        )
        .order_by(EmailVerificationCode.created_at.desc(), EmailVerificationCode.id.desc())
        .first()
    )
    if row is None:
        raise ValueError('验证码不存在或已使用，请重新获取')
    expires_at = row.expires_at
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    if expires_at <= now:
        row.consumed = True
        db.add(row)
        db.commit()
        raise ValueError('验证码已过期，请重新获取')

    clean_code = code.strip()
    if not re.fullmatch(r'\d{6}', clean_code) or not hmac.compare_digest(
        row.code_hash,
        _code_hash(email, purpose, clean_code),
    ):
        row.attempt_count += 1
        if row.attempt_count >= MAX_VERIFY_ATTEMPTS:
            row.consumed = True
        db.add(row)
        db.commit()
        raise ValueError('验证码错误')

    row.consumed = True
    db.add(row)
    db.flush()
    return row
