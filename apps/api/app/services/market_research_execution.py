"""Durable run identity + short polling; no automatic resubmission on uncertainty."""
from __future__ import annotations

import logging
import threading
from datetime import datetime, timezone
from uuid import uuid4

from app.db.session import SessionLocal
from app.integrations.hermes_runs import HermesRunError, parse_run_result, read_run, submit_run
from app.models.market_research import MarketResearchJob

logger = logging.getLogger(__name__)
_lock = threading.Lock()
_pending: set[str] = set()
_stop = threading.Event()
_thread: threading.Thread | None = None


def execution(job) -> dict:
    request = getattr(job, 'request_json', None) or {}
    value = request.get('hermes_execution')
    return dict(value) if isinstance(value, dict) else {}


def save_execution(db, job, value: dict) -> None:
    job.request_json = {**(job.request_json or {}), 'hermes_execution': value}
    db.add(job)
    db.commit()


def submit_market_run(db, job, prompt: str, action: str, cos_phase: str) -> None:
    # Persist BEFORE submitting. A crash/lost acknowledgement is ambiguous, not
    # permission to replay a potentially paid tool invocation.
    attempt = uuid4().hex
    marker = {
        'transport': 'runs', 'attempt_id': attempt, 'action': action,
        'session_id': f'{job.id}-{attempt}', 'cos_phase': cos_phase,
        'state': 'submitting', 'submitted_at': datetime.now(timezone.utc).isoformat(),
    }
    save_execution(db, job, marker)
    try:
        marker['run_id'] = submit_run(prompt, marker['session_id'])
    except HermesRunError as exc:
        marker.update(state='unknown' if exc.uncertain else 'rejected', note=str(exc))
        save_execution(db, job, marker)
        raise
    marker.update(state='running', note='Hermes 已接收任务，正在查询原任务进度；请勿重复提交。')
    save_execution(db, job, marker)
    start_polling()


def poll_market_run(job_id: str) -> None:
    from app.services.market_research_service import _apply_hermes_result, _utcnow

    db = SessionLocal()
    result = None
    marker = {}
    try:
        job = db.query(MarketResearchJob).filter(MarketResearchJob.id == job_id).with_for_update(skip_locked=True).first()
        if job is None or job.status != 'running':
            return
        marker = execution(job)
        if marker.get('transport') != 'runs' or not marker.get('run_id'):
            return
        try:
            state = read_run(marker['run_id'])
        except HermesRunError as exc:
            marker.update(last_checked_at=_utcnow().isoformat())
            if exc.missing:
                marker.update(state='unknown', note='Hermes 原任务记录不可查询，可能网关已重启或记录过期；请管理员核对，禁止直接重试。')
                job.status, job.error_message = 'failed', marker['note']
                job.finished_at = _utcnow()
            else:
                marker['note'] = '暂时无法连接 Hermes；仍保留原任务 ID 并继续查询，不会重新提交。'
            save_execution(db, job, marker)
            return
        if state.get('session_id') != marker.get('session_id'):
            raise RuntimeError('Hermes 会话身份不匹配，拒绝接收其他任务结果')
        remote_status = state.get('status')
        marker.update(state=remote_status, last_checked_at=_utcnow().isoformat())
        if remote_status in {'queued', 'running', 'waiting_for_approval', 'stopping'}:
            marker['note'] = ('Hermes 正在等待工具审批；请管理员处理，不要重复提交或放宽审批规则。'
                              if remote_status == 'waiting_for_approval'
                              else 'Hermes 原任务仍在执行，系统持续查询结果；请勿重复提交。')
            save_execution(db, job, marker)
            return
        if remote_status == 'completed':
            marker['note'] = 'Hermes 已返回，正在校验原任务结果及 COS 文件。'
            # Keep the row lock until the result consumer persists the response.
            job.request_json = {**job.request_json, 'hermes_execution': marker}
            result = parse_run_result(state)
            if result.get('request_id') != job.id:
                raise RuntimeError('Hermes 响应 request_id 不匹配，拒绝接收结果')
            _apply_hermes_result(db, job, result, marker['action'], marker['cos_phase'], hold_lock=True)
            return
        # A cancelled asyncio wrapper does not prove subprocesses have stopped.
        marker['state'] = 'failed' if remote_status == 'failed' else 'unknown'
        marker['note'] = ('Hermes 已报告执行失败，缓存保留；请检查 Hermes 日志后重试当前阶段。'
                          if remote_status == 'failed' else 'Hermes 任务状态不明确，需管理员确认原执行已停止。')
        job.status, job.error_message, job.finished_at = 'failed', marker['note'], _utcnow()
        save_execution(db, job, marker)
    except Exception:
        db.rollback()
        logger.exception('Failed to reconcile Hermes run for %s', job_id)
        job = db.query(MarketResearchJob).filter(MarketResearchJob.id == job_id).with_for_update().first()
        if job is not None and job.status == 'running' and execution(job).get('attempt_id') == marker.get('attempt_id'):
            # Keep the stored response for audit/revalidation; never generate again.
            job.status = 'failed'
            job.error_message = 'Hermes 结果接回或校验失败，请管理员核对原任务结果；禁止重新生成。'
            job.finished_at = _utcnow()
            if result is not None:
                job.result_json = result
            marker = execution(job)
            marker.update(state='result_invalid', note=job.error_message)
            save_execution(db, job, marker)
    finally:
        db.close()


def _poll_and_release(job_id: str) -> None:
    try:
        poll_market_run(job_id)
    finally:
        with _lock:
            _pending.discard(job_id)


def _loop() -> None:
    from app.services.market_research_service import _executor
    while not _stop.wait(5):
        try:
            with SessionLocal() as db:
                jobs = db.query(MarketResearchJob).filter(MarketResearchJob.status == 'running').order_by(MarketResearchJob.updated_at).all()
                ids = [job.id for job in jobs if execution(job).get('run_id')]
            for job_id in ids:
                with _lock:
                    if job_id in _pending or len(_pending) >= 2:
                        continue
                    _pending.add(job_id)
                try:
                    _executor.submit(_poll_and_release, job_id)
                except Exception:
                    with _lock:
                        _pending.discard(job_id)
                    raise
        except Exception:
            logger.exception('Hermes status polling failed; no tasks were resubmitted')


def start_polling() -> None:
    global _thread
    with _lock:
        if _thread is not None and _thread.is_alive():
            return
        _stop.clear()
        _thread = threading.Thread(target=_loop, name='hermes-status-poller', daemon=True)
        _thread.start()


def stop_polling() -> None:
    _stop.set()
    if _thread is not None and _thread is not threading.current_thread():
        _thread.join(timeout=1)
