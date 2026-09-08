from __future__ import annotations

import json
from typing import Any


MODULE_DEFINITIONS: tuple[tuple[str, str], ...] = (
    ('market_competitor', '市场调研与竞对分析'),
    ('review_demand', '评论与需求'),
    ('offsite_product', '站外与产品改进'),
    ('listing_draft', 'Listing 粗稿'),
    ('keyword_promotion', '关键词库与推广计划'),
    ('visual', '视觉'),
    ('listing_final', 'Listing 终稿'),
    ('advertising', '广告'),
    ('reports', '报告'),
    ('logistics_automation', '后勤流程自动化'),
)
MODULE_KEYS = tuple(item[0] for item in MODULE_DEFINITIONS)
DEFAULT_MODULE_PERMISSIONS = {key: True for key in MODULE_KEYS}


def normalize_module_permissions(value: Any, *, default_all: bool = True) -> dict[str, bool]:
    defaults = DEFAULT_MODULE_PERMISSIONS if default_all else {key: False for key in MODULE_KEYS}
    if value is None:
        return dict(defaults)
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except (TypeError, ValueError):
            return dict(defaults)
    if not isinstance(value, dict):
        return dict(defaults)
    return {key: bool(value.get(key, defaults[key])) for key in MODULE_KEYS}


def serialize_module_permissions(value: Any, *, default_all: bool = True) -> str:
    return json.dumps(
        normalize_module_permissions(value, default_all=default_all),
        ensure_ascii=False,
        separators=(',', ':'),
    )


def user_module_permissions(user: Any) -> dict[str, bool]:
    if bool(getattr(user, 'is_superuser', False)):
        return dict(DEFAULT_MODULE_PERMISSIONS)
    stored = getattr(user, 'module_permissions_json', None)
    if stored is None:
        return dict(DEFAULT_MODULE_PERMISSIONS)
    return normalize_module_permissions(stored, default_all=False)


def user_has_module_access(user: Any, module_key: str) -> bool:
    if module_key not in MODULE_KEYS:
        return False
    return bool(user_module_permissions(user).get(module_key))
