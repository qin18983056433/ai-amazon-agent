from __future__ import annotations

from datetime import datetime

from sqlalchemy.orm import Session

from app.models.image_quota import ImageQuotaUsage
from app.models.user import User

GPT_IMAGE_2_MONTHLY_LIMIT = 100
GPT_IMAGE_2_MODEL_NAME = 'gpt-image-2'


def _current_year_month() -> str:
    return datetime.now().strftime('%Y-%m')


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
        item = ImageQuotaUsage(user_id=user_id, year_month=target_month, model_name=model_name, used_count=0)
        db.add(item)
        db.flush()
    return item


def get_gpt_image_2_quota(db: Session, user: User) -> dict:
    if user.is_superuser:
        return {
            'model': GPT_IMAGE_2_MODEL_NAME,
            'monthly_limit': None,
            'used_count': 0,
            'remaining_count': None,
            'unlimited': True,
        }

    usage = get_or_create_usage(db, user.id, GPT_IMAGE_2_MODEL_NAME)
    remaining_count = max(0, GPT_IMAGE_2_MONTHLY_LIMIT - usage.used_count)
    return {
        'model': GPT_IMAGE_2_MODEL_NAME,
        'monthly_limit': GPT_IMAGE_2_MONTHLY_LIMIT,
        'used_count': usage.used_count,
        'remaining_count': remaining_count,
        'unlimited': False,
    }


def ensure_gpt_image_2_quota(db: Session, user: User) -> None:
    if user.is_superuser:
        return
    quota = get_gpt_image_2_quota(db, user)
    if (quota.get('remaining_count') or 0) <= 0:
        raise ValueError('本月 gpt-image-2 请求次数已用完，请下月再试')


def consume_gpt_image_2_quota(db: Session, user: User) -> None:
    if user.is_superuser:
        return
    usage = get_or_create_usage(db, user.id, GPT_IMAGE_2_MODEL_NAME)
    usage.used_count += 1
    db.add(usage)
    db.flush()
