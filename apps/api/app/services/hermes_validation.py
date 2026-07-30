from __future__ import annotations

from typing import Any


def ensure_dict(value: Any, module_name: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise RuntimeError(f'{module_name} 返回格式错误：必须是 JSON 对象')
    return value


def require_keys(value: dict[str, Any], keys: list[str], module_name: str) -> dict[str, Any]:
    missing = [key for key in keys if key not in value]
    if missing:
        raise RuntimeError(f"{module_name} 返回缺少字段：{', '.join(missing)}")
    return value


def ensure_list(value: Any, module_name: str, field_name: str) -> list[Any]:
    if not isinstance(value, list):
        raise RuntimeError(f'{module_name} 返回字段 {field_name} 必须是数组')
    return value
