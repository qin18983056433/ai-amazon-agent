from __future__ import annotations

from typing import Any

import requests

from app.core.config import get_settings


class ImageDirectUploadError(RuntimeError):
    pass


def _call(path: str, payload: dict[str, Any]) -> dict[str, Any]:
    settings = get_settings()
    if not settings.image_direct_upload_enabled:
        raise ImageDirectUploadError('图片直传功能未启用')
    if not settings.market_research_cos_internal_token:
        raise ImageDirectUploadError('图片直传内部凭证未配置')
    try:
        response = requests.post(
            f'{settings.image_upload_base_url.rstrip("/")}{path}',
            json=payload,
            headers={'Authorization': f'Bearer {settings.market_research_cos_internal_token}'},
            timeout=min(settings.image_upload_timeout_seconds, 30),
        )
    except requests.RequestException as exc:
        raise ImageDirectUploadError(f'图片存储服务连接失败：{exc}') from exc
    if not response.ok:
        try:
            detail = response.json().get('detail')
        except ValueError:
            detail = response.text[:500]
        raise ImageDirectUploadError(f'图片存储服务返回 HTTP {response.status_code}：{detail or "未知错误"}')
    try:
        value = response.json()
    except ValueError as exc:
        raise ImageDirectUploadError('图片存储服务返回了无效 JSON') from exc
    if not isinstance(value, dict):
        raise ImageDirectUploadError('图片存储服务返回结构无效')
    return value


def create_direct_upload(filename: str, content_type: str, size_bytes: int) -> dict[str, Any]:
    settings = get_settings()
    return _call('/internal/images/presign', {
        'filename': filename,
        'content_type': content_type,
        'size_bytes': size_bytes,
        'expires_seconds': settings.image_direct_upload_ttl_seconds,
    })


def verify_direct_upload(object_key: str, content_type: str, size_bytes: int) -> dict[str, Any]:
    return _call('/internal/images/verify', {
        'object_key': object_key,
        'content_type': content_type,
        'size_bytes': size_bytes,
    })
