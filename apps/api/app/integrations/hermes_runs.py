"""Short HTTP calls to Hermes' existing async runs API. Never replay a POST."""
from __future__ import annotations

import json
import re
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import ProxyHandler, Request, build_opener

from app.core.config import get_settings
from app.integrations.hermes_agent import _build_headers, _is_connection_refused, _parse_json_object


class HermesRunError(RuntimeError):
    def __init__(self, message: str, *, uncertain: bool = False, missing: bool = False):
        super().__init__(message)
        self.uncertain = uncertain
        self.missing = missing


def _request(method: str, path: str, payload: dict | None = None) -> dict[str, Any]:
    settings = get_settings()
    request = Request(
        f'{settings.hermes_agent_base_url_stripped}/{path}',
        data=json.dumps(payload, ensure_ascii=False).encode('utf-8') if payload is not None else None,
        headers=_build_headers(), method=method,
    )
    try:
        with build_opener(ProxyHandler({})).open(request, timeout=20) as response:
            value = json.loads(response.read().decode('utf-8'))
        if not isinstance(value, dict):
            raise ValueError('not an object')
        return value
    except HTTPError as exc:
        # Do not expose server bodies (may contain credentials or signed URLs).
        raise HermesRunError(
            f'Hermes 任务接口 HTTP {exc.code}',
            uncertain=method == 'POST' and exc.code >= 500,
            missing=exc.code == 404,
        ) from exc
    except (URLError, OSError, ValueError) as exc:
        raise HermesRunError(
            'Hermes 任务接口暂不可达或返回异常，未重新提交任务',
            uncertain=method == 'POST' and not _is_connection_refused(exc),
        ) from exc


def submit_run(prompt: str, session_id: str) -> str:
    value = _request('POST', 'runs', {
        'model': get_settings().hermes_agent_model,
        'input': prompt,
        'session_id': session_id,
        'instructions': '严格执行指定 Skill，只返回一个完整 JSON 对象，不要额外文字。',
    })
    run_id = value.get('run_id')
    if not isinstance(run_id, str) or not re.fullmatch(r'run_[0-9a-f]{32}', run_id):
        raise HermesRunError('Hermes 未返回有效任务 ID，需核对上游状态，禁止重复提交', uncertain=True)
    return run_id


def read_run(run_id: str) -> dict[str, Any]:
    if not re.fullmatch(r'run_[0-9a-f]{32}', run_id):
        raise HermesRunError('Hermes 任务 ID 无效，需管理员核对', missing=True)
    value = _request('GET', f'runs/{run_id}')
    if value.get('run_id') != run_id:
        raise HermesRunError('Hermes 返回的任务 ID 不匹配', missing=True)
    return value


def parse_run_result(value: dict[str, Any]) -> dict[str, Any]:
    output = value.get('output')
    parsed = output if isinstance(output, dict) else _parse_json_object(output if isinstance(output, str) else '')
    if not parsed:
        raise RuntimeError('Hermes 原任务已结束，但返回内容不是完整 JSON；请核对结果，不要重复生成')
    return parsed
