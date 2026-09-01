from __future__ import annotations

import json
import re
import time
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from app.core.config import get_settings

WHITE_LIST_ACTIONS = {
    'create_listing_draft',
    'generate_daily_report',
    'summarize_reviews',
    'generate_image_prompt',
    'optimize_ads',
}


def _build_headers() -> dict[str, str]:
    settings = get_settings()
    headers = {'Content-Type': 'application/json'}
    if settings.hermes_agent_api_key:
        headers['Authorization'] = f'Bearer {settings.hermes_agent_api_key}'
    return headers


def _call_chat_completion(
    messages: list[dict[str, str]],
    extra: dict | None = None,
    timeout_seconds: int | None = None,
) -> dict[str, Any]:
    settings = get_settings()
    url = f"{settings.hermes_agent_base_url_stripped}/chat/completions"
    payload: dict[str, Any] = {
        'model': settings.hermes_agent_model,
        'messages': messages,
        'stream': False,
    }
    if extra:
        payload.update(extra)

    retries = 2
    last_exc: Exception | None = None
    for attempt in range(retries + 1):
        try:
            request = Request(
                url,
                data=json.dumps(payload, ensure_ascii=False).encode('utf-8'),
                headers=_build_headers(),
                method='POST',
            )
            with urlopen(request, timeout=timeout_seconds or settings.hermes_agent_timeout_seconds) as response:
                return json.loads(response.read().decode('utf-8'))
        except HTTPError as exc:
            detail = exc.read().decode('utf-8', errors='ignore')
            raise RuntimeError(f'Hermes-agent HTTP {exc.code}: {detail}') from exc
        except (URLError, TimeoutError) as exc:
            last_exc = exc
            if attempt < retries:
                time.sleep(2 ** attempt)
                continue
            raise RuntimeError(f'Hermes-agent connection failed after {retries + 1} attempts: {last_exc}') from last_exc


def _extract_message_content(data: dict[str, Any]) -> str:
    choices = data.get('choices') if isinstance(data, dict) else None
    if isinstance(choices, list) and choices:
        message_data = choices[0].get('message') if isinstance(choices[0], dict) else None
        content = message_data.get('content') if isinstance(message_data, dict) else None
        if isinstance(content, str):
            return content

    if isinstance(data, dict):
        for key in ('reply', 'content', 'text', 'answer'):
            value = data.get(key)
            if isinstance(value, str):
                return value

    return json.dumps(data, ensure_ascii=False)


def _normalize_json_text(text: str) -> str:
    cleaned = text.strip()
    if not cleaned:
        return cleaned
    if cleaned.startswith('```'):
        cleaned = re.sub(r'^```(?:json)?\s*', '', cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(r'\s*```$', '', cleaned)
    return cleaned.strip()


def _repair_cjk_quotes(text: str) -> str:
    """Replace unescaped double quotes around CJK text with corner brackets."""
    cjk = '\u4e00-\u9fff\u3000-\u303f\uff00-\uffef\u2014\u2015\u2018-\u201f\u2026\u00b7'
    result = re.sub(rf'([{cjk}])"([{cjk}，。、；：！？])', r'\1「\2', text)
    result = re.sub(rf'([{cjk}，。、；：！？])"([{cjk}])', r'\1」\2', result)
    return result


def repair_json(text: str) -> str:
    cleaned = _normalize_json_text(text)
    if not cleaned:
        raise RuntimeError('Hermes returned empty response')
    cleaned = _repair_cjk_quotes(cleaned)
    start_candidates = [i for i in (cleaned.find('{'), cleaned.find('[')) if i != -1]
    if start_candidates:
        cleaned = cleaned[min(start_candidates):]
    if cleaned.startswith('{') or cleaned.startswith('['):
        return cleaned
    return cleaned


def call_hermes_agent(message: str, timeout_seconds: int | None = None) -> str:
    data = _call_chat_completion(
        [
            {'role': 'system', 'content': '你是乐萍电商内部智能体，负责协助企业微信消息、运营任务和日常协作。'},
            {'role': 'user', 'content': message},
        ],
        timeout_seconds=timeout_seconds,
    )
    return _extract_message_content(data)


def _extract_json_block(text: str) -> str:
    candidates = []
    for start_char, end_char in (('{', '}'), ('[', ']')):
        start = text.find(start_char)
        end = text.rfind(end_char)
        if start != -1 and end != -1 and end > start:
            candidates.append(text[start : end + 1])
    if candidates:
        return max(candidates, key=len)
    # fallback: 用正则提取被中文包围的 JSON 对象
    import re
    m = re.search(r'\{[\s\S]*\}', text)
    if m:
        return m.group()
    return text


def call_hermes_agent_json(message: str, timeout_seconds: int | None = None) -> dict[str, Any]:
    raw = call_hermes_agent(message, timeout_seconds=timeout_seconds)
    content = repair_json(_extract_json_block(raw))
    try:
        parsed = json.loads(content)
    except json.JSONDecodeError:
        return {}
    if not isinstance(parsed, dict):
        return {}
    return parsed


def suggest_whitelist_action(message: str) -> dict[str, str] | None:
    prompt = (
        '你是一个动作分类器，只能从以下白名单动作中选择一个，或者返回 NONE。\n'
        f"白名单动作: {', '.join(sorted(WHITE_LIST_ACTIONS))}\n"
        '返回严格 JSON，格式为 {"action":"...","reason":"..."} 或 {"action":"NONE","reason":"..."}。'
    )
    data = _call_chat_completion(
        [
            {'role': 'system', 'content': prompt},
            {'role': 'user', 'content': message},
        ],
        extra={'temperature': 0},
    )

    choices = data.get('choices') if isinstance(data, dict) else None
    content = None
    if isinstance(choices, list) and choices:
        message_data = choices[0].get('message') if isinstance(choices[0], dict) else None
        content = message_data.get('content') if isinstance(message_data, dict) else None

    if not isinstance(content, str):
        return None

    try:
        parsed = json.loads(content)
    except json.JSONDecodeError:
        return None

    action = parsed.get('action') if isinstance(parsed, dict) else None
    reason = parsed.get('reason') if isinstance(parsed, dict) else None
    if isinstance(action, str) and action in WHITE_LIST_ACTIONS:
        return {'action': action, 'reason': reason if isinstance(reason, str) else 'matched'}
    return None
