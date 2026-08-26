from __future__ import annotations

import json
import time
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen

from app.core.config import get_settings


MODEL_NAME = 'MiniMax-H3'
TRANSIENT_STATUS_CODES = {408, 425, 429, 500, 502, 503, 504}


class MiniMaxH3Error(RuntimeError):
    pass


class MiniMaxH3TransientError(MiniMaxH3Error):
    pass


class MiniMaxH3SubmissionError(MiniMaxH3Error):
    pass


def _request_json(url: str, method: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
    settings = get_settings()
    if not settings.image_agent_api_key:
        raise MiniMaxH3Error('未配置 IMAGE_AGENT_API_KEY')

    request = Request(
        url,
        data=None if payload is None else json.dumps(payload, ensure_ascii=False).encode('utf-8'),
        headers={
            'Authorization': f'Bearer {settings.image_agent_api_key}',
            'Content-Type': 'application/json',
        },
        method=method,
    )
    try:
        with urlopen(request, timeout=settings.minimax_h3_timeout_seconds) as response:
            raw = response.read().decode('utf-8', errors='ignore')
    except HTTPError as exc:
        detail = exc.read().decode('utf-8', errors='ignore')
        message = f'MiniMax-H3 {method} 请求失败（HTTP {exc.code}）：{detail}'
        if exc.code in TRANSIENT_STATUS_CODES:
            raise MiniMaxH3TransientError(message) from exc
        raise MiniMaxH3Error(message) from exc
    except (URLError, TimeoutError, ConnectionResetError) as exc:
        reason = getattr(exc, 'reason', exc)
        raise MiniMaxH3TransientError(f'MiniMax-H3 {method} 连接失败：{reason}') from exc

    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise MiniMaxH3Error(f'MiniMax-H3 返回了无法解析的响应：{raw[:300]}') from exc
    if not isinstance(data, dict):
        raise MiniMaxH3Error('MiniMax-H3 返回格式不正确')
    return data


def submit_task(input_payload: dict[str, Any]) -> str:
    settings = get_settings()
    url = f"{settings.image_agent_base_url.rstrip('/')}/task/submit"
    try:
        data = _request_json(url, 'POST', {'model': MODEL_NAME, 'input': input_payload})
    except MiniMaxH3TransientError as exc:
        raise MiniMaxH3SubmissionError(
            f'MiniMax-H3 提交连接中断，任务是否创建无法确认，请勿立即重复提交：{exc}'
        ) from exc
    task_id = str(data.get('id') or data.get('task_id') or '').strip()
    if not task_id:
        raise MiniMaxH3Error(f'MiniMax-H3 提交响应缺少任务 ID：{json.dumps(data, ensure_ascii=False)}')
    return task_id


def get_task(task_id: str, max_attempts: int = 3) -> dict[str, Any]:
    settings = get_settings()
    safe_task_id = quote(task_id, safe='')
    url = f"{settings.image_agent_base_url.rstrip('/')}/task/{safe_task_id}"
    last_error: MiniMaxH3TransientError | None = None
    for attempt in range(max_attempts):
        try:
            return _request_json(url, 'GET')
        except MiniMaxH3TransientError as exc:
            last_error = exc
            if attempt + 1 < max_attempts:
                time.sleep(0.5 * (attempt + 1))
    raise last_error or MiniMaxH3Error('MiniMax-H3 状态查询失败')


def extract_result_url(data: dict[str, Any]) -> str | None:
    def walk(value: Any) -> str | None:
        if isinstance(value, str):
            normalized = value.strip()
            return normalized if normalized.startswith(('http://', 'https://')) else None
        if isinstance(value, list):
            for item in value:
                found = walk(item)
                if found:
                    return found
        if isinstance(value, dict):
            for key in ('url', 'video_url', 'video', 'src', 'output', 'outputs', 'data'):
                if key in value:
                    found = walk(value[key])
                    if found:
                        return found
            for item in value.values():
                found = walk(item)
                if found:
                    return found
        return None

    return walk(data.get('outputs'))
