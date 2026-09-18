from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json

from sqlalchemy.orm import Session

from app.models.image_quota import ImageQuotaUsage
from app.models.user import User

GPT_IMAGE_2_DEFAULT_MONTHLY_LIMIT = 50
GPT_IMAGE_2_PRIORITY_MONTHLY_LIMIT = 100
GPT_IMAGE_2_PRIORITY_USERS = {'hxx', 'ysy', 'lcrzxh'}
GPT_IMAGE_2_MODEL_NAME = 'gpt-image-2'
BUSINESS_TIMEZONE = timezone(timedelta(hours=8))


def _current_year_month() -> str:
    return datetime.now(BUSINESS_TIMEZONE).strftime('%Y-%m')


def get_or_create_usage(db: Session, user_id: int, model_name: str, year_month: str | None = None) -> ImageQuotaUsage:
    target_month = year_month or _current_year_month()
    item = (
        db.query(ImageQuotaUsage)
        .filter(
            ImageQuotaUsage.user_id == user_id,
            ImageQuotaUsage.year_month == target_month,
            ImageQuotaUsage.model_name == model_name,
        )
        .first()
    )
    if item is None:
        item = ImageQuotaUsage(user_id=user_id, year_month=target_month, model_name=model_name, used_count=0, counting_mode='images')
        db.add(item)
        db.flush()
    return item


def _reconcile_legacy_request_count(db: Session, usage: ImageQuotaUsage) -> None:
    if usage.counting_mode != 'requests':
        return
    from app.models.image_workspace import ImageJob

    year, month = (int(value) for value in usage.year_month.split('-', 1))
    start_local = datetime(year, month, 1, tzinfo=BUSINESS_TIMEZONE)
    end_local = datetime(year + 1, 1, 1, tzinfo=BUSINESS_TIMEZONE) if month == 12 else datetime(year, month + 1, 1, tzinfo=BUSINESS_TIMEZONE)
    start = start_local.astimezone(timezone.utc)
    end = end_local.astimezone(timezone.utc)
    jobs = (
        db.query(ImageJob.output_images_json)
        .filter(
            ImageJob.created_by == usage.user_id,
            ImageJob.model_requested == GPT_IMAGE_2_MODEL_NAME,
            ImageJob.status == 'completed',
            ImageJob.created_at >= start,
            ImageJob.created_at < end,
        )
        .all()
    )
    generated_count = 0
    for (output_images_json,) in jobs:
        try:
            generated_count += len(json.loads(output_images_json or '[]'))
        except (TypeError, ValueError):
            continue
    usage.used_count = generated_count
    usage.counting_mode = 'images'
    db.add(usage)
    db.flush()


def get_gpt_image_2_quota(db: Session, user: User) -> dict:
    if user.is_superuser:
        return {
            'model': GPT_IMAGE_2_MODEL_NAME,
            'monthly_limit': None,
            'used_count': 0,
            'remaining_count': None,
            'unlimited': True,
        }

    configured_limit = getattr(user, 'gpt_image_2_monthly_limit', None)
    monthly_limit = int(configured_limit) if configured_limit is not None else (
        GPT_IMAGE_2_PRIORITY_MONTHLY_LIMIT
        if user.username.strip().lower() in GPT_IMAGE_2_PRIORITY_USERS
        else GPT_IMAGE_2_DEFAULT_MONTHLY_LIMIT
    )
    usage = get_or_create_usage(db, user.id, GPT_IMAGE_2_MODEL_NAME)
    _reconcile_legacy_request_count(db, usage)
    remaining_count = max(0, monthly_limit - usage.used_count)
    return {
        'model': GPT_IMAGE_2_MODEL_NAME,
        'monthly_limit': monthly_limit,
        'used_count': usage.used_count,
        'remaining_count': remaining_count,
        'unlimited': False,
    }


def ensure_gpt_image_2_quota(db: Session, user: User, requested_count: int = 1) -> None:
    if user.is_superuser:
        return
    quota = get_gpt_image_2_quota(db, user)
    remaining_count = int(quota.get('remaining_count') or 0)
    if remaining_count <= 0:
        raise ValueError('本月运营 AI 作图额度已用完，请下月再试或联系领导审批增加额度')
    if requested_count > remaining_count:
        raise ValueError(f'本月仅剩 {remaining_count} 张图片额度，请将生成张数调整为不超过 {remaining_count} 张')


def consume_gpt_image_2_quota(db: Session, user: User, generated_count: int) -> None:
    if user.is_superuser or generated_count <= 0:
        return
    usage = get_or_create_usage(db, user.id, GPT_IMAGE_2_MODEL_NAME)
    usage.used_count += generated_count
    db.add(usage)
    db.flush()
