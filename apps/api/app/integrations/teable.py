"""Teable Open API 轻量封装，供后续表/记录读写复用。"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from typing import Any

from app.core.config import get_settings


class TeableError(RuntimeError):
    pass


def teable_request(
    method: str,
    path: str,
    payload: dict[str, Any] | None = None,
    *,
    base_url: str | None = None,
    api_key: str | None = None,
    timeout_sec: int = 30,
) -> Any:
    settings = get_settings()
    root = (base_url or settings.teable_base_url_stripped).rstrip("/")
    key = api_key if api_key is not None else settings.teable_api_key
    if not key:
        raise TeableError("TEABLE_API_KEY 未配置")

    if not path.startswith("/"):
        path = f"/{path}"

    data = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
    request = urllib.request.Request(
        f"{root}{path}",
        data=data,
        headers={
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json",
        },
        method=method,
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout_sec) as response:
            raw = response.read().decode("utf-8")
            return json.loads(raw) if raw else None
    except urllib.error.HTTPError as error:
        body = error.read().decode("utf-8", errors="replace")
        raise TeableError(f"Teable HTTP {error.code}: {body}") from error
    except urllib.error.URLError as error:
        raise TeableError(f"Teable 连接失败：{error.reason}") from error
