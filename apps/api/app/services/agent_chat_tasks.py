"""Short HTTP requests around durable, owner-scoped Hermes Runs.

Never replay an ambiguous submission: the deployed Hermes Runs route does not
deduplicate Idempotency-Key. Local request deduplication is authoritative.
"""
from datetime import datetime, timedelta, timezone
import hashlib
import json
import re
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError

from app.core.config import get_settings
from app.db.session import SessionLocal
from app.integrations.hermes_agent import _gateway_json, _call_chat_completion, WHITE_LIST_ACTIONS
from app.models.agent_chat import AgentChatTask
from app.models.user import User

TERMINAL = {'completed', 'failed', 'unknown', 'cancelled'}


def now():
    return datetime.now(timezone.utc)


def utc(value):
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value


def pack(task, warning=None):
    return dict(id=task.id, client_request_id=task.client_request_id, message=task.message,
        status=task.status, reply=task.reply, action_result=task.action_result, error=task.error, poll_warning=warning)


def owned(db, user_id, task_id=None, client_request_id=None):
    query = select(AgentChatTask).where(AgentChatTask.owner_id == user_id)
    query = query.where(AgentChatTask.id == task_id) if task_id else query.where(AgentChatTask.client_request_id == client_request_id)
    task = db.scalar(query.execution_options(populate_existing=True))
    if task is None:
        raise HTTPException(404, '未找到当前账号的聊天任务')
    return task


def create(db, user_id, body, action):
    signature = hashlib.sha256(json.dumps([body.message, body.action], ensure_ascii=False).encode()).hexdigest()
    existing = db.scalar(select(AgentChatTask).where(AgentChatTask.owner_id == user_id, AgentChatTask.client_request_id == body.client_request_id))
    if existing:
        if existing.request_hash != signature:
            raise HTTPException(409, '请求编号已用于其他消息，不能复用')
        return existing
    count = db.query(AgentChatTask).filter(AgentChatTask.owner_id == user_id, AgentChatTask.status.notin_(TERMINAL)).count()
    if count >= 5:
        raise HTTPException(429, '当前账号已有多条未完成消息，请先查询已有任务')
    task = AgentChatTask(id=uuid4().hex, owner_id=user_id, client_request_id=body.client_request_id, request_hash=signature,
        message=body.message, action=action, status='queued', created_at=now(), updated_at=now())
    db.add(task)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        task = owned(db, user_id, client_request_id=body.client_request_id)
        if task.request_hash != signature:
            raise HTTPException(409, '请求编号已用于其他消息，不能复用')
    return task


def prepare(task_id):
    # Only one worker may execute the whitelist action. A crash during action
    # execution remains uncertain; no recovery path repeats the action.
    with SessionLocal() as db:
        changed = db.execute(update(AgentChatTask).where(AgentChatTask.id == task_id, AgentChatTask.status == 'queued')
            .values(status='preparing', updated_at=now()))
        db.commit()
        if changed.rowcount != 1:
            return
    try:
        # Reuse the existing action implementation and permission authority.
        from app.api.v1.endpoints.agent import ensure_action_access, execute_whitelist_action
        with SessionLocal() as db:
            task = db.get(AgentChatTask, task_id)
            user = db.get(User, task.owner_id)
            if not user or not user.is_active:
                raise HTTPException(403, '账号不可用')
            action, message = task.action, task.message
            if action:
                ensure_action_access(user, action)
        if action is None:
            # Intent detection is itself an LLM call in the original endpoint.
            # It MUST run after the HTTP 202, never on the short request path.
            classified = _call_chat_completion([
                {'role':'system','content': '你是动作分类器。不要调用任何工具。只能返回严格 JSON：'
                    '{"action":"白名单动作或NONE","reason":"原因"}。白名单：' + ','.join(sorted(WHITE_LIST_ACTIONS))},
                {'role':'user','content':message},
            ], extra={'temperature':0}, timeout_seconds=90, retries=0)
            try:
                content = classified['choices'][0]['message']['content']
                choice = json.loads(content).get('action')
            except (KeyError,IndexError,TypeError,ValueError,AttributeError):
                choice = None
            if choice in WHITE_LIST_ACTIONS:
                with SessionLocal() as db:
                    user = db.get(User, db.get(AgentChatTask,task_id).owner_id)
                    if not user or not user.is_active:
                        raise HTTPException(403,'账号不可用')
                    ensure_action_access(user,choice)
                    task = db.get(AgentChatTask,task_id)
                    task.action = choice
                    db.commit()
                action = choice
        result = execute_whitelist_action(action, message).model_dump() if action else None
        with SessionLocal() as db:
            task = db.get(AgentChatTask, task_id)
            task.action_result = result
            task.status = 'submitting'
            task.updated_at = now()
            db.commit()
        prompt = message if result is None else (
            f'用户已选择或触发白名单动作 {action}，动作已执行，请勿重复执行。'
            f'请结合结果简洁回复。原始消息：{message}\n动作结果：{json.dumps(result, ensure_ascii=False)}')
        # The POST is performed once, not automatically retried on timeout.
        response = _gateway_json('POST', '/runs', {
            'model': get_settings().hermes_agent_model,
            'instructions': '你是乐萍电商内部智能体，负责协助企业微信消息、运营任务和日常协作。',
            'input': prompt,
            'session_id': f'workspace-chat-{task_id}',
        }, timeout=15)
        run_id = response.get('run_id')
        if not isinstance(run_id, str) or not re.fullmatch(r'run_[A-Za-z0-9_-]{1,100}', run_id):
            raise RuntimeError('invalid run acknowledgement')
        with SessionLocal() as db:
            task = db.get(AgentChatTask, task_id)
            task.gateway_run_id, task.status, task.updated_at = run_id, 'running', now()
            task.error = None
            db.commit()
    except HTTPException:
        with SessionLocal() as db:
            task = db.get(AgentChatTask, task_id)
            task.status, task.error, task.updated_at = 'failed', '账号状态或动作权限不允许执行。', now()
            db.commit()
    except Exception:
        with SessionLocal() as db:
            task = db.get(AgentChatTask, task_id)
            task.status, task.error, task.updated_at = 'unknown', '请求执行结果未能确认，未自动重发。请勿直接重复原操作，请联系管理员核查。', now()
            db.commit()


def poll(db, user_id, *, task_id=None, client_request_id=None):
    task = owned(db, user_id, task_id, client_request_id)
    task_id = task.id
    if task.status in {'preparing', 'submitting'} and now() - utc(task.updated_at) > timedelta(minutes=10):
        task.status, task.error, task.updated_at = 'unknown', '处理进程可能已中断，执行结果未知，未自动重发。请联系管理员核查。', now()
        db.commit()
    if task.status in TERMINAL or not task.gateway_run_id:
        return pack(task)
    run_id = task.gateway_run_id
    db.commit()  # Release the DB connection before contacting the gateway.
    try:
        response = _gateway_json('GET', f'/runs/{run_id}', timeout=10)
    except RuntimeError as exc:
        task = owned(db, user_id, task_id)
        if 'HTTP 404:' in str(exc) and task.status not in TERMINAL:
            task.status, task.error, task.updated_at = 'unknown', 'Hermes 运行记录已不可查询，结果未知；未重新执行。请联系管理员核查。', now()
            db.commit()
        return pack(task, '暂时无法查询 Hermes，已保留任务，请继续查询，不要重复发送。')
    task = owned(db, user_id, task_id)
    if task.status in TERMINAL:
        return pack(task)
    status = response.get('status')
    if status == 'completed':
        output = response.get('output')
        if isinstance(output, str) and output.strip():
            task.status, task.reply, task.error = 'completed', output, None
        else:
            task.status, task.error = 'failed', 'Hermes 已结束但未返回有效回答，请联系管理员核查。'
    elif status in {'failed', 'cancelled', 'canceled', 'stopped', 'interrupted'}:
        task.status, task.error = 'failed', 'Hermes 任务失败或已停止，请联系管理员查看网关日志。'
    elif status == 'waiting_for_approval':
        task.status = 'waiting_for_approval'
    elif status in {'queued', 'running', 'started'}:
        task.status = 'running'
    else:
        return pack(task, 'Hermes 返回未知任务状态，已保留记录，未重发。')
    task.updated_at = now()
    db.commit()
    return pack(task)
