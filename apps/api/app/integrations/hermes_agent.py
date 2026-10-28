from __future__ import annotations

import json
import hashlib
import os
import re
import sqlite3
import time
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import ProxyHandler, Request, build_opener, urlopen

from app.core.config import get_settings

WHITE_LIST_ACTIONS = {
    'create_listing_draft',
    'generate_daily_report',
    'summarize_reviews',
    'generate_image_prompt',
    'optimize_ads',
}


def _is_connection_refused(exc: BaseException) -> bool:
    """Return True only for an explicit connection-refused error."""
    pending: list[BaseException] = [exc]
    visited: set[int] = set()
    while pending:
        current = pending.pop()
        if id(current) in visited:
            continue
        visited.add(id(current))
        if isinstance(current, ConnectionRefusedError):
            return True
        if getattr(current, 'winerror', None) == 10061 or getattr(current, 'errno', None) in {111, 10061}:
            return True
        for nested in (getattr(current, 'reason', None), current.__cause__, current.__context__):
            if isinstance(nested, BaseException):
                pending.append(nested)
    return False


def _build_headers(
    *,
    session_id: str | None = None,
    session_key: str | None = None,
    idempotency_key: str | None = None,
) -> dict[str, str]:
    settings = get_settings()
    headers = {'Content-Type': 'application/json'}
    if settings.hermes_agent_api_key:
        headers['Authorization'] = f'Bearer {settings.hermes_agent_api_key}'
    if session_id:
        headers['X-Hermes-Session-Id'] = session_id
    if session_key:
        headers['X-Hermes-Session-Key'] = session_key
    if idempotency_key:
        headers['Idempotency-Key'] = idempotency_key
    return headers


def _call_chat_completion(
    messages: list[dict[str, str]],
    extra: dict | None = None,
    *,
    session_id: str | None = None,
    session_key: str | None = None,
    idempotency_key: str | None = None,
    timeout_seconds: int | None = None,
    retries: int = 1,
    refused_retries: int = 0,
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

    retries = max(0, retries)
    refused_retries = max(0, refused_retries)
    last_exc: Exception | None = None
    regular_attempt = 0
    refused_attempt = 0
    opener = build_opener(ProxyHandler({})) if refused_retries else None
    while True:
        try:
            request = Request(
                url,
                data=json.dumps(payload, ensure_ascii=False).encode('utf-8'),
                headers=_build_headers(
                    session_id=session_id,
                    session_key=session_key,
                    idempotency_key=idempotency_key,
                ),
                method='POST',
            )
            opener_call = opener.open if opener is not None else urlopen
            with opener_call(request, timeout=timeout_seconds or settings.hermes_agent_timeout_seconds) as response:
                return json.loads(response.read().decode('utf-8'))
        except HTTPError as exc:
            detail = exc.read().decode('utf-8', errors='ignore')
            if exc.code in {429, 500, 502, 503, 504} and regular_attempt < retries:
                retry_after = 0.0
                try:
                    retry_after = float(exc.headers.get('Retry-After', '0'))
                except (TypeError, ValueError):
                    pass
                time.sleep(min(10.0, max(retry_after, float(2 ** regular_attempt))))
                regular_attempt += 1
                continue
            if exc.code in {401, 403}:
                raise RuntimeError(f'Hermes Gateway鉴权失败（HTTP {exc.code}），请检查Gateway密钥配置') from exc
            if exc.code in {402, 429}:
                raise RuntimeError(f'Hermes模型额度或限流不可用（HTTP {exc.code}），任务检查点已保留') from exc
            raise RuntimeError(f'Hermes-agent HTTP {exc.code}: {detail[:1000]}') from exc
        except (URLError, TimeoutError) as exc:
            last_exc = exc
            if _is_connection_refused(exc) and refused_attempt < refused_retries:
                time.sleep(2 ** refused_attempt)
                refused_attempt += 1
                continue
            if regular_attempt < retries:
                time.sleep(2 ** regular_attempt)
                regular_attempt += 1
                continue
            raise RuntimeError(f'Hermes-agent connection failed after {regular_attempt + refused_attempt + 1} attempts: {last_exc}') from last_exc


def _extract_message_content(data: dict[str, Any]) -> str:
    choices = data.get('choices') if isinstance(data, dict) else None
    if isinstance(choices, list) and choices:
        message_data = choices[0].get('message') if isinstance(choices[0], dict) else None
        content = message_data.get('content') if isinstance(message_data, dict) else None
        if isinstance(content, str):
            return content
        if isinstance(content, list):
            chunks: list[str] = []
            for item in content:
                if isinstance(item, str):
                    chunks.append(item)
                elif isinstance(item, dict):
                    value = item.get('text') or item.get('content')
                    if isinstance(value, str):
                        chunks.append(value)
            if chunks:
                return ''.join(chunks)

    if isinstance(data, dict):
        for key in ('reply', 'content', 'text', 'answer'):
            value = data.get(key)
            if isinstance(value, str):
                return value

    return json.dumps(data, ensure_ascii=False)


def _gateway_json(
    method: str,
    path: str,
    payload: dict[str, Any] | None = None,
    *,
    timeout: int = 15,
    idempotency_key: str | None = None,
) -> dict[str, Any]:
    """Call a short-lived Gateway control endpoint without waiting for an agent turn."""
    settings = get_settings()
    request = Request(
        f"{settings.hermes_agent_base_url_stripped}{path}",
        data=None if payload is None else json.dumps(payload, ensure_ascii=False).encode('utf-8'),
        headers=_build_headers(idempotency_key=idempotency_key),
        method=method,
    )
    try:
        with urlopen(request, timeout=timeout) as response:
            parsed = json.loads(response.read().decode('utf-8'))
    except HTTPError as exc:
        detail = exc.read().decode('utf-8', errors='ignore')
        raise RuntimeError(f'Hermes Runs API HTTP {exc.code}: {detail[:500]}') from exc
    except (URLError, TimeoutError) as exc:
        raise RuntimeError(f'Hermes Runs API连接失败：{exc}') from exc
    if not isinstance(parsed, dict):
        raise RuntimeError('Hermes Runs API返回结构无效')
    return parsed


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


def call_hermes_agent(message: str) -> str:
    data = _call_chat_completion(
        [
            {'role': 'system', 'content': '你是乐萍电商内部智能体，负责协助企业微信消息、运营任务和日常协作。'},
            {'role': 'user', 'content': message},
        ]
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


def _parse_json_object(text: str) -> dict[str, Any]:
    """Parse a JSON object from fenced or explanatory model output."""
    cleaned = _normalize_json_text(text)
    candidates = [cleaned, _repair_cjk_quotes(cleaned)]
    decoder = json.JSONDecoder()
    parsed_objects: list[dict[str, Any]] = []
    for candidate in candidates:
        if not candidate:
            continue
        try:
            value = json.loads(candidate)
            if isinstance(value, str):
                value = json.loads(value)
            if isinstance(value, dict):
                return value
        except (json.JSONDecodeError, TypeError):
            pass
        for index, character in enumerate(candidate):
            if character != '{':
                continue
            try:
                value, _ = decoder.raw_decode(candidate[index:])
            except json.JSONDecodeError:
                continue
            if isinstance(value, dict):
                parsed_objects.append(value)
    if parsed_objects:
        return max(parsed_objects, key=lambda item: (int('status' in item), int('artifacts' in item), len(item)))
    return {}


def call_hermes_agent_json(message: str, timeout_seconds: int | None = None) -> dict[str, Any]:
    data = _call_chat_completion(
        [
            {'role': 'system', 'content': '你是乐萍电商内部结构化任务执行器。严格执行请求，只返回一个完整JSON对象，不要代码围栏、思考过程或额外文字。'},
            {'role': 'user', 'content': message},
        ],
        extra={'temperature': 0, 'response_format': {'type': 'json_object'}},
        retries=0,
        refused_retries=2,
        timeout_seconds=timeout_seconds,
    )
    raw = _extract_message_content(data)
    parsed = _parse_json_object(raw)
    if not parsed:
        choices = data.get('choices') if isinstance(data, dict) else None
        finish_reason = choices[0].get('finish_reason') if isinstance(choices, list) and choices and isinstance(choices[0], dict) else None
        raise RuntimeError(f'Hermes返回内容不是完整JSON（finish_reason={finish_reason or "unknown"}，长度={len(raw)}）')
    return parsed


def request_review_execution_claim(context: dict[str, Any]) -> dict[str, str]:
    """Ask Hermes to launch the exact local Skill entry for one queued job."""
    data = _call_chat_completion(
        [
            {'role': 'system', 'content': (
                '你是评论分析 Skill 的受限任务执行器。输入只包含任务编号、分发代次、'
                'Skill入口、精确argv数组和工作目录，不包含评论正文或密钥。'
                '必须先读取指定SKILL.md，然后仅使用本机工具在指定工作目录按顺序执行argv数组。'
                'local_paths_verified=true表示后端已验证这些本机文件存在；'
                '不要再用search_files搜索精确脚本路径，不要把Windows盘符路径改写成/d/之类的路径。'
                '如果本机执行工具不能直接使用原始路径，返回stop并说明原因，禁止猜测替代路径。'
                '不得把argv拼成经过shell解释的字符串；禁止改写参数、运行其他命令、修改源码、'
                '读取密钥或复述文件内容。'
                '启动脚本返回成功且包含worker_pid后，只能返回严格 JSON：'
                '{"action":"skill_started","execution_id":"worker_pid","reason":"..."}'
                '或 {"action":"stop","reason":"..."}。不得要求密钥、修改源码或编造任务结果。'
            )},
            {'role': 'user', 'content': json.dumps(context, ensure_ascii=False, separators=(',', ':'))},
        ],
        extra={'temperature': 0, 'response_format': {'type': 'json_object'}},
        **_review_session_kwargs(context, 'claim'),
    )
    try:
        parsed = json.loads(repair_json(_extract_json_block(_extract_message_content(data))))
    except (json.JSONDecodeError, RuntimeError) as exc:
        raise RuntimeError('Hermes 未返回有效的任务接管 JSON') from exc
    if not isinstance(parsed, dict) or parsed.get('action') not in {'skill_started', 'stop'}:
        raise RuntimeError('Hermes 返回了非白名单任务接管动作')
    execution_id = str(parsed.get('execution_id') or '')[:120]
    if parsed.get('action') == 'skill_started' and not execution_id:
        raise RuntimeError('Hermes 声明已启动 Skill，但未返回 execution_id')
    return {
        'action': str(parsed['action']),
        'reason': str(parsed.get('reason') or '')[:500],
        'execution_id': execution_id,
    }


REVIEW_RESCUE_ACTIONS = {'retry_same_model', 'adjust_runtime', 'stop'}
REVIEW_STAGE_ACTIONS = {'continue', 'adjust_runtime', 'pause'}


def _review_session_kwargs(context: dict[str, Any], operation: str) -> dict[str, str]:
    job_id = re.sub(r'[^A-Za-z0-9_-]', '-', str(context.get('job_id') or 'unknown'))[:80]
    fingerprint = hashlib.sha256(
        json.dumps(context, ensure_ascii=False, sort_keys=True, default=str).encode('utf-8')
    ).hexdigest()[:12]
    return {
        'session_id': f'ri-review-{job_id}',
        'session_key': f'review-intelligence:review:{job_id}',
        'idempotency_key': f'review-{job_id}-{operation}-{fingerprint}',
    }


def _alex_session_kwargs(context: dict[str, Any], operation: str) -> dict[str, str]:
    job_id = re.sub(r'[^A-Za-z0-9_-]', '-', str(context.get('job_id') or 'unknown'))[:80]
    operation_id = re.sub(r'[^A-Za-z0-9_-]', '-', operation)[:60]
    return {
        # Keep Alex calls stateless at the transcript layer. Reusing a stable
        # X-Hermes-Session-Id reloads failed tool searches and stale browser
        # paths from state.db. The task-scoped key still isolates audit/memory.
        'session_key': f'review-intelligence:alex:{job_id}',
        'idempotency_key': f'alex-{job_id}-{operation_id}',
    }


def _normalize_alex_questions(values: Any) -> list[str]:
    if isinstance(values, str):
        values = re.split(r'(?:^|\n)\s*(?:\d+[.、)]|[-*])\s*', values)
    if not isinstance(values, list):
        return []
    questions: list[str] = []
    for value in values:
        if isinstance(value, dict):
            value = value.get('question') or value.get('query') or value.get('text') or ''
        question = re.sub(r'^\s*(?:\d+[.、)]|[-*])\s*', '', str(value or '')).strip()
        if question and len(question) <= 500 and question not in questions:
            questions.append(question)
    return questions[:8]


def request_alex_question_plan(context: dict[str, Any]) -> list[str]:
    """Ask Hermes for a bounded plan, repairing one non-conforming response."""
    system = (
        '你是亚马逊购买前问答调研规划器。输入仅包含产品标识、结构化属性、'
        '聚合后的需求标签和用户指定范围，不包含评论正文或密钥。'
        '不得调用工具或浏览器。请生成恰好8个互不重复、每个不超过500字符、'
        '可直接询问Amazon Rufus/Alex的问题。'
        '8个问题必须分别覆盖以下8个维度，每个维度一个问题：'
        '1.购买决策顾虑（价格区间、值不值、要不要买、和竞品比哪个好）；'
        '2.用户画像：要求Rufus返回分人群结构化结果，包含每个人群的占比、年龄区间、性别、职业身份、常见穿搭、购买规格偏好、核心购买诉求；'
        '3.适用场景：要求Rufus返回分场景结构化结果，包含每个场景的占比、视觉关键词、核心搜索词、ABA排名、适用人群，区分日常场景和节日场景；'
        '4.规格兼容（尺寸/直径/长度对不对、和其他配件能不能搭配）；'
        '5.好评点（用户最常夸什么、哪些方面满意度最高）；'
        '6.差评点（用户最常抱怨什么、哪些方面最容易踩坑）；'
        '7.质量风险（会不会弯/断/生锈、耐用性怎么样、长期使用会不会坏）；'
        '8.改进期待（希望厂家改进什么、有什么功能缺失）。'
        '不得编造产品事实，不得要求登录信息。'
        '只返回严格JSON：{"questions":["问题1","问题2","问题3","问题4",'
        '"问题5","问题6","问题7","问题8"]}。'
    )
    user_payload: dict[str, Any] = {'context': context}
    questions: list[str] = []
    parse_error = ''
    for attempt in range(2):
        data = _call_chat_completion(
            [
                {'role': 'system', 'content': system},
                {'role': 'user', 'content': json.dumps(user_payload, ensure_ascii=False, separators=(',', ':'))},
            ],
            extra={'temperature': 0.1 if attempt == 0 else 0, 'response_format': {'type': 'json_object'}},
            **_alex_session_kwargs(context, 'plan' if attempt == 0 else 'plan-repair'),
        )
        try:
            parsed = json.loads(repair_json(_extract_json_block(_extract_message_content(data))))
            values = parsed.get('questions') if isinstance(parsed, dict) else None
            questions = _normalize_alex_questions(values)
            parse_error = ''
        except (json.JSONDecodeError, RuntimeError) as exc:
            questions = []
            parse_error = str(exc)
        if 5 <= len(questions) <= 8:
            return questions
        user_payload = {
            'context': context,
            'invalid_questions': questions,
            'repair_requirement': '重新返回恰好8个有效且互不重复的问题，不要解释。',
        }
    detail = f'（解析错误：{parse_error[:120]}）' if parse_error else f'（仅识别到{len(questions)}题）'
    raise RuntimeError(f'Hermes 问题计划连续2次不符合5至8题要求{detail}')


# 图片类工具会把截图塞进模型上下文；当前模型收到图片会以 400 失败并让整题拿不到回答
# （实测：vision_analyze 573KB 图片 → deepseek 400 unsupported image）。
_ALEX_IMAGE_TOOLS_BAN = (
    '禁止使用任何会把图片送进模型的工具（vision_analyze、browser_vision、'
    'computer_use 截图或视觉捕获、截图转 base64 等）：当前模型不接受图片，'
    '一旦触发整题会以 400 失败且拿不到回答；'
    '页面内容一律用 DOM/文本方式读取（browser_cdp、browser_console、'
    'browser_snapshot、browser_navigate、browser_click、eval），不要靠截图判断页面状态。'
)


def _alex_acquisition_instructions() -> str:
    return (
        '你是Rufus/Alex购买前问答采集执行器。此任务已经用户确认。'
        '必须使用已安装的amazon-alexa-qa Skill并实际通过已授权浏览器读取Amazon页面；'
        '不得依据模型知识回答，不得读取密钥、评论正文或修改源码。'
        '禁止执行任何自我改进、技能整理、技能修改或skill_manage操作；'
        '禁止修改amazon-alexa-qa及其他Skill，只执行本次浏览器问答。'
        '如果browser-act或CDP浏览器能力不可用，必须立即返回失败；'
        '不得搜索或猜测本地runner路径，不得将Windows路径改写为/c/或/d/。'
        + _ALEX_IMAGE_TOOLS_BAN +
        '仅允许完成当前一个问题；登录失效、页面阻断或来源无法验证时必须明确报错。'
        '拿到完整回答后，如果input包含callback_url，必须向该地址POST一次完成通知；'
        '请求JSON只能包含input里的question_id，例如{"question_id":"AQ001"}。'
        '发送完成通知时直接检查HTTP状态码即可，不得把响应写入/tmp或依赖Unix临时路径；'
        '禁止在回调中发送回答正文、状态、密钥或其他字段；回调失败不影响最终JSON返回。'
        '成功只返回严格JSON：{"question":"...","response":"页面完整回答",'
        '"timestamp":"ISO时间","source":"Amazon Rufus/Alex"}；'
        '失败只返回严格JSON：{"error":true,"message":"..."}。'
    )


def _parse_alex_acquisition_output(text: str) -> dict[str, Any]:
    try:
        parsed = json.loads(repair_json(_extract_json_block(text)))
    except (json.JSONDecodeError, RuntimeError) as exc:
        raise RuntimeError('Hermes Gateway未返回有效的Alex采集JSON') from exc
    if not isinstance(parsed, dict):
        raise RuntimeError('Hermes Gateway返回的Alex采集结果结构无效')
    return parsed


def start_alex_acquisition_run(context: dict[str, Any]) -> dict[str, Any]:
    """Start a cancellable, pollable Hermes run for exactly one Amazon question."""
    settings = get_settings()
    question_id = re.sub(r'[^A-Za-z0-9_-]', '-', str(context.get('question_id') or 'question'))[:40]
    question = str(context.get('question') or '').strip()
    if not question:
        raise RuntimeError('Alex采集问题不能为空')
    job_id = re.sub(r'[^A-Za-z0-9_-]', '-', str(context.get('job_id') or 'unknown'))[:80]
    # A question id is only unique inside one plan.  When a plan is rebuilt it
    # may reuse AQ001 for different text, so include a stable content digest to
    # avoid Hermes returning a stale Run from an earlier plan.
    question_fingerprint = hashlib.sha256(question.encode('utf-8')).hexdigest()[:12]
    return _gateway_json(
        'POST',
        '/runs',
        {
            'model': settings.hermes_agent_model,
            'instructions': _alex_acquisition_instructions(),
            'input': json.dumps({
                'question': question,
                'job_id': job_id,
                'question_id': question_id,
                'callback_url': (
                    f'http://127.0.0.1:8000/api/v1/review-intelligence/jobs/'
                    f'{job_id}/alex-qa/auto/callback'
                ),
            }, ensure_ascii=False),
        },
        idempotency_key=f'alex-run-{job_id}-{question_id}-{question_fingerprint}',
    )


def get_alex_acquisition_run(run_id: str) -> dict[str, Any]:
    safe_id = re.sub(r'[^A-Za-z0-9_-]', '', str(run_id or ''))
    if not safe_id:
        raise RuntimeError('Hermes run_id为空')
    return _gateway_json('GET', f'/runs/{safe_id}')


def stop_alex_acquisition_run(run_id: str) -> dict[str, Any]:
    safe_id = re.sub(r'[^A-Za-z0-9_-]', '', str(run_id or ''))
    if not safe_id:
        return {'status': 'not_started'}
    return _gateway_json('POST', f'/runs/{safe_id}/stop', {})


def probe_alex_gateway() -> tuple[bool, str]:
    """探测本机 Hermes Gateway 是否在线。

    网关由开发人员手动启动（本项目不再自动拉起），所以采集前必须先探测：
    离线时直接返回可读原因，而不是等到单题采集中途才连接失败。
    """
    try:
        _gateway_json('GET', '/health', timeout=5)
    except Exception as exc:
        text = str(exc)
        # 旧版网关可能没有 /v1/health：只要服务端真的回了 HTTP 状态码，就说明进程在线。
        if 'HTTP 404' in text or 'HTTP 405' in text:
            return True, ''
        return False, text
    return True, ''


def hermes_state_db_path() -> Path:
    """本机 Hermes 会话库路径（默认 %LOCALAPPDATA%/hermes/state.db，可用配置覆盖）。"""
    configured = str(getattr(get_settings(), 'hermes_state_db_path', '') or '').strip()
    if configured:
        return Path(configured)
    home = str(os.environ.get('HERMES_HOME') or '').strip()
    base = Path(home) if home else Path(os.environ.get('LOCALAPPDATA') or Path.home()) / 'hermes'
    return base / 'state.db'


def _parse_strict_alex_payload(text: str) -> dict[str, Any] | None:
    """解析运行产出的严格 JSON 回答；不是回答就返回 None。"""
    cleaned = str(text or '').strip()
    if not cleaned.startswith('{'):
        return None
    try:
        parsed = json.loads(cleaned)
    except json.JSONDecodeError:
        return None
    if not isinstance(parsed, dict) or parsed.get('error'):
        return None
    if not str(parsed.get('response') or '').strip():
        return None
    return parsed


def recover_alex_acquisition_answer(run_id: str) -> dict[str, Any] | None:
    """从本机 Hermes 会话记录里找回某个 run 已经产出的问答。

    /v1/runs 的状态只存在于网关内存：网关重启后旧 run_id 永远 404，但该 run 的最终
    回答已经写进会话记录（state.db）。这里按 run_id 取回最后一个可解析的严格 JSON，
    取不到返回 None，由调用方决定是否重新采集（避免白跑一次 Amazon 采集）。
    """
    safe_id = str(run_id or '').strip()
    if not re.fullmatch(r'run_[A-Za-z0-9]+', safe_id):
        return None
    path = hermes_state_db_path()
    if not path.is_file():
        return None
    try:
        conn = sqlite3.connect(f'file:{path.as_posix()}?mode=ro', uri=True, timeout=5)
    except sqlite3.Error:
        return None
    try:
        rows = conn.execute(
            "SELECT content FROM messages WHERE session_id = ? AND role = 'assistant' "
            "ORDER BY id DESC LIMIT 5",
            (safe_id,),
        ).fetchall()
    except sqlite3.Error:
        return None
    finally:
        conn.close()
    for (content,) in rows:
        parsed = _parse_strict_alex_payload(str(content or ''))
        if parsed is not None:
            parsed['recovered_from_run'] = safe_id
            return parsed
    return None


def parse_alex_acquisition_run(result: dict[str, Any]) -> dict[str, Any]:
    return _parse_alex_acquisition_output(str(result.get('output') or ''))


def request_alex_acquisition(context: dict[str, Any]) -> dict[str, Any]:
    """Run one confirmed Amazon question through the local Hermes Gateway.

    The session identifiers isolate Alex acquisition from review supervision.
    Gateway tool availability remains controlled by its api_server allowlist;
    this request grants no additional tools or source-code authority.
    """
    question_id = re.sub(r'[^A-Za-z0-9_-]', '-', str(context.get('question_id') or 'question'))[:40]
    question = str(context.get('question') or '').strip()
    if not question:
        raise RuntimeError('Alex采集问题不能为空')
    data = _call_chat_completion(
        [
            {'role': 'system', 'content': _alex_acquisition_instructions()},
            {'role': 'user', 'content': json.dumps({'question': question}, ensure_ascii=False)},
        ],
        extra={'temperature': 0, 'response_format': {'type': 'json_object'}},
        **_alex_session_kwargs(context, question_id),
    )
    return _parse_alex_acquisition_output(_extract_message_content(data))


def request_alex_batch_acquisition(context: dict[str, Any], questions: list[str]) -> dict[str, Any]:
    """批量采集多题：一次 Hermes 会话连续问完所有问题，省 token。"""
    if not questions:
        raise RuntimeError('批量采集问题列表不能为空')
    session_id = re.sub(r'[^A-Za-z0-9_-]', '-', str(context.get('job_id') or 'batch'))[:40]
    data = _call_chat_completion(
        [
            {'role': 'system', 'content': (
                '你是Rufus/Alex购买前问答批量采集执行器。此任务已经用户确认。'
                '必须使用已安装的amazon-alexa-qa Skill并实际通过已授权浏览器读取Amazon页面；'
                '不得依据模型知识回答，不得读取密钥、评论正文或修改源码。'
                '如果browser-act或CDP浏览器能力不可用，必须立即返回失败；'
                '不得搜索或猜测本地runner路径，不得将Windows路径改写为/c/或/d/。'
                + _ALEX_IMAGE_TOOLS_BAN +
                '连续完成以下所有问题，每题都要实际访问Amazon页面获取真实回答；'
                '登录失效、页面阻断或来源无法验证时，该题标记失败，但继续做下一题。'
                '成功只返回严格JSON对象，results必须与输入问题一一对应且保持相同顺序：'
                '{"results":[{"question":"...","response":"页面完整回答","timestamp":"ISO时间","source":"Amazon Rufus/Alex"}]}；'
                '失败的题也返回对象，带 "error": true, "message": "原因"。'
            )},
            {'role': 'user', 'content': json.dumps({'questions': questions}, ensure_ascii=False)},
        ],
        extra={'temperature': 0, 'response_format': {'type': 'json_object'}},
        **_alex_session_kwargs(context, f'batch-{session_id}'),
    )
    try:
        parsed = json.loads(repair_json(_extract_json_block(_extract_message_content(data))))
    except (json.JSONDecodeError, RuntimeError) as exc:
        raise RuntimeError('Hermes Gateway未返回有效的Alex批量采集JSON') from exc
    if not isinstance(parsed, dict) or not isinstance(parsed.get('results'), list):
        raise RuntimeError('Hermes Gateway批量采集结果缺少results数组')
    return parsed


def _bounded_runtime_decision(parsed: dict[str, Any], allowed: set[str], error: str) -> dict[str, Any]:
    if not isinstance(parsed, dict) or parsed.get('action') not in allowed:
        raise RuntimeError(error)
    batch_size = parsed.get('batch_size')
    concurrency = parsed.get('concurrency')
    decision = {
        'action': str(parsed['action']),
        'reason': str(parsed.get('reason') or '')[:500],
        'batch_size': batch_size if isinstance(batch_size, int) and 1 <= batch_size <= 50 else None,
        'concurrency': concurrency if isinstance(concurrency, int) and 1 <= concurrency <= 4 else None,
    }
    # Diagnostic fields are advisory text only. They are persisted for audit,
    # never executed and never grant Hermes source-code write authority.
    if allowed == REVIEW_RESCUE_ACTIONS:
        for key, limit in (
            ('failure_class', 80), ('suspected_component', 160),
            ('patch_summary', 1200), ('reproduction_hint', 800),
            ('verification_plan', 1200),
        ):
            value = parsed.get(key)
            decision[key] = str(value or '')[:limit]
    return decision


def request_review_stage_supervision(context: dict[str, Any]) -> dict[str, Any]:
    """Review one stage using technical metadata only and a strict action list."""
    data = _call_chat_completion(
        [
            {'role': 'system', 'content': (
                '你是评论分析 Skill 的阶段监督器。输入只有计数、耗时、状态和错误类型，'
                '不包含评论正文或密钥。不得修改源码、切换模型、跳过评论或编造结果。'
                '只能返回严格JSON：{"action":"continue|adjust_runtime|pause","reason":"...",'
                '"batch_size":整数或null,"concurrency":整数或null}。'
                'adjust_runtime只能缩小批次或降低并发；硬错误和证据不足必须pause。'
            )},
            {'role': 'user', 'content': json.dumps(context, ensure_ascii=False, separators=(',', ':'))},
        ],
        extra={'temperature': 0, 'response_format': {'type': 'json_object'}},
        **_review_session_kwargs(context, f"stage-{context.get('stage') or 'unknown'}"),
    )
    try:
        parsed = json.loads(repair_json(_extract_json_block(_extract_message_content(data))))
    except (json.JSONDecodeError, RuntimeError) as exc:
        raise RuntimeError('Hermes 未返回有效的阶段监督 JSON') from exc
    return _bounded_runtime_decision(parsed, REVIEW_STAGE_ACTIONS, 'Hermes 返回了非白名单阶段监督动作')


def request_review_rescue(context: dict[str, Any]) -> dict[str, Any]:
    """Ask Hermes for a bounded runtime recovery decision.

    The caller supplies technical metadata only. Hermes never receives review
    text, credentials, or authority to edit/deploy source code.
    """
    data = _call_chat_completion(
        [
            {'role': 'system', 'content': (
                '你是评论分析 Skill 的运行恢复监督器。输入仅为技术状态，不包含评论正文。'
                '你只能选择白名单运行时动作，不能编造数据、修改源码、发布代码或要求密钥。'
                '不得切换用户选择的模型、跳过评论或接受不完整结果。'
                '若失败阶段是aggregation且错误为invalid JSON，应选择adjust_runtime，'
                'concurrency设为1；调用方会自动启用更小的taxonomy和assignment分块。'
                '同时给出只供开发排查、不可执行的诊断建议。返回严格 JSON：'
                '{"action":"...","reason":"...","batch_size":整数或null,"concurrency":整数或null,'
                '"failure_class":"...","suspected_component":"...","patch_summary":"...",'
                '"reproduction_hint":"...","verification_plan":"..."}。'
                '白名单动作：retry_same_model、adjust_runtime、stop。不得输出源码、密钥或评论正文。'
            )},
            {'role': 'user', 'content': json.dumps(context, ensure_ascii=False, separators=(',', ':'))},
        ],
        extra={'temperature': 0, 'response_format': {'type': 'json_object'}},
        **_review_session_kwargs(context, f"rescue-{context.get('attempt') or 0}"),
    )
    content = _extract_message_content(data)
    try:
        parsed = json.loads(repair_json(_extract_json_block(content)))
    except (json.JSONDecodeError, RuntimeError) as exc:
        raise RuntimeError('Hermes 未返回有效的恢复决策 JSON') from exc
    return _bounded_runtime_decision(parsed, REVIEW_RESCUE_ACTIONS, 'Hermes 返回了非白名单恢复动作')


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
