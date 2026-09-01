from __future__ import annotations

import json
import logging
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from typing import Any
from uuid import uuid4

from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.db.session import SessionLocal
from app.integrations.hermes_agent import call_hermes_agent_json
from app.integrations.market_research_cos import prepare_cos_transport, verify_cos_artifacts
from app.models.market_research import MarketResearchJob
from app.services.market_research_artifacts import download_urls
from app.services.market_research_contract import normalize_market_research_status, validate_market_research_result


logger = logging.getLogger(__name__)
_executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix='market-research')
FINAL_STATUSES = {'completed', 'partial', 'awaiting_review', 'needs_input', 'failed'}
RECOVERABLE_STATUSES = {'queued', 'running'}


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def recover_incomplete_jobs() -> int:
    """Fail interrupted jobs without issuing a duplicate Hermes/MCP request."""
    db = SessionLocal()
    interrupted_ids: list[str] = []
    try:
        jobs = db.query(MarketResearchJob).filter(
            MarketResearchJob.status.in_(RECOVERABLE_STATUSES)
        ).all()
        for job in jobs:
            job.status = 'failed'
            job.stage = 'interrupted'
            job.progress_percent = 100
            job.error_message = '服务重启，未完成的市场调研任务已停止且不会自动重新排队，请手动重试'
            job.finished_at = _utcnow()
            db.add(job)
            interrupted_ids.append(job.id)
        if interrupted_ids:
            db.commit()
    except Exception:
        db.rollback()
        logger.exception('Failed to recover incomplete market research jobs')
        return 0
    finally:
        db.close()

    if interrupted_ids:
        logger.warning(
            'Stopped %d interrupted market research job(s) without requeue: %s',
            len(interrupted_ids),
            ', '.join(interrupted_ids),
        )
    return len(interrupted_ids)


def _prompt_input_files(payload: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        {key: value for key, value in item.items() if key != 'source_path'}
        for item in (payload.get('input_files') or [])
        if isinstance(item, dict)
    ]


def build_operations_prompt(request_id: str, payload: dict[str, Any]) -> str:
    action = str(payload.get('workflow_action') or '').strip()
    if not action:
        action = 'clean' if payload.get('input_files') and not payload.get('review_approved') else 'research'
    skill_input = {
        'action': action,
        'skill_name': 'market-operations-research',
        'request_id': request_id,
        'product_name': payload['product_name'],
        'marketplaces': payload['marketplaces'],
        'period_end': payload.get('period_end') or 'latest',
        'keywords': payload.get('keywords') or {},
        'category_ids': payload.get('category_ids') or {},
        'competitor_asins': payload.get('competitor_asins') or {},
        'attribute_dimensions': payload.get('attribute_dimensions') or [],
        'exclusion_rules': payload.get('exclusion_rules') or [],
        'coverage_target': {
            'max_asins_per_market': payload.get('max_asins_per_market', 300),
            'trend_months': payload.get('trend_months', 24),
        },
        'cache_policy': 'reuse_first',
        'report_language': payload.get('report_language') or 'zh-CN',
        'output_formats': payload.get('output_formats') or ['xlsx', 'md'],
        'input_mode': payload.get('input_mode') or ('hybrid' if payload.get('input_files') else 'mcp_only'),
        'input_files': _prompt_input_files(payload),
        'artifact_upload_targets': payload.get('artifact_upload_targets') or [],
        'cleaning_keywords': payload.get('cleaning_keywords') or [],
        'user_message': payload.get('user_message') or '',
        'review_approved': bool(payload.get('review_approved')),
        'review_message': payload.get('review_message'),
        'cleaning_result': payload.get('cleaning_result') or {},
        'company_brands': ['MYSIT', 'AAGUT', 'OK5STAR', 'EUOKOK', 'VVOKGO'],
        'company_brand_rules': {'rebar_stakes_exclude': ['MYSIT']},
    }
    return (
        '你必须且只能执行 market-operations-research skill，禁止改用 market-analysis 或通用分析。\n\n'
        f'输入数据：\n{json.dumps(skill_input, ensure_ascii=False, indent=2)}\n\n'
        '严格遵守该 skill 的两阶段输入输出契约。上传文件时必须先清洗并停在人工审核；'
        '未收到 review_approved=true 不得执行后续分析。最终响应必须包含 status_cell_audit，'
        '当前任务预期数据单元格不得静默留空，summary.status_cell_counts 必须与四种缺失状态计数一致。'
        '只输出一个 JSON 对象，不要 Markdown，不要其他文字。'
    )


def build_product_selection_prompt(request_id: str, payload: dict[str, Any]) -> str:
    skill_input = {
        'action': 'market_access_analysis',
        'skill_name': 'market-analysis',
        'request_id': request_id,
        'product_name': payload['product_name'],
        'marketplace': payload['marketplace'],
        'asin': payload.get('asin'),
        'category': payload.get('category'),
        'keyword': payload.get('keyword'),
        'competitor_asins': payload.get('competitor_asins') or [],
        'new_product_definition_days': payload.get('new_product_days', 180),
        'cache_policy': 'reuse_first',
        'report_language': payload.get('report_language') or 'zh-CN',
        'output_formats': payload.get('output_formats') or ['xlsx', 'md'],
        'input_mode': payload.get('input_mode') or ('hybrid' if payload.get('input_files') else 'mcp_only'),
        'input_files': _prompt_input_files(payload),
        'artifact_upload_targets': payload.get('artifact_upload_targets') or [],
    }
    return (
        '你必须且只能执行 market-analysis skill，禁止改用 market-operations-research 或通用分析。'
        '如果 market-analysis 未安装，返回 status=failed 和 code=SKILL_NOT_INSTALLED，不得伪造结果。\n\n'
        f'输入数据：\n{json.dumps(skill_input, ensure_ascii=False, indent=2)}\n\n'
        '严格使用当前任务的 MCP 证据并返回结构化 JSON。'
        '必须包含 status、结论、指标、数据质量、证据索引、限制和产物清单。只输出 JSON，不要其他文字。'
    )


def create_job(db: Session, user_id: int, research_type: str, payload: dict[str, Any]) -> MarketResearchJob:
    request_id = f'mr-{uuid4().hex}'
    job = MarketResearchJob(
        id=request_id,
        created_by=user_id,
        research_type=research_type,
        product_name=str(payload['product_name']).strip(),
        request_json=payload,
        status='queued',
        stage='queued',
        progress_percent=0,
    )
    db.add(job)
    db.commit()
    db.refresh(job)
    _executor.submit(run_job, job.id)
    return job


def continue_operations_job(db: Session, job: MarketResearchJob, payload: dict[str, Any]) -> MarketResearchJob:
    if job.research_type != 'operations':
        raise ValueError('仅运营调研任务支持人工审核后继续执行')
    if job.status != 'awaiting_review':
        raise ValueError('当前任务不在等待人工审核状态')
    message = str(payload.get('message') or '').strip()
    if not any(keyword in message for keyword in ('继续执行', '审核通过', '已修改')):
        raise ValueError('请回复“继续执行”或“审核通过”；如上传修改文件请回复“已修改，继续执行”')
    request_payload = dict(job.request_json or {})
    revised_files = payload.get('input_files') or []
    if revised_files:
        request_payload['input_files'] = revised_files
    request_payload['review_approved'] = True
    request_payload['review_message'] = message
    request_payload['workflow_action'] = 'research_after_review'
    if isinstance(job.result_json, dict):
        request_payload['cleaning_result'] = {
            key: job.result_json.get(key)
            for key in ('cleaning_audit', 'assistant_message', 'artifacts')
            if job.result_json.get(key) is not None
        }
    job.request_json = request_payload
    job.status = 'queued'
    job.stage = 'approved_for_research'
    job.progress_percent = 55
    job.error_message = None
    job.finished_at = None
    db.add(job)
    db.commit()
    db.refresh(job)
    _executor.submit(run_job, job.id)
    return job


def run_job(job_id: str) -> None:
    db = SessionLocal()
    try:
        job = db.query(MarketResearchJob).filter(MarketResearchJob.id == job_id).first()
        if job is None or job.status != 'queued':
            return
        job.status = 'running'
        runtime_request = dict(job.request_json or {})
        workflow_action = str(runtime_request.get('workflow_action') or '')
        if not workflow_action:
            workflow_action = 'clean' if job.research_type == 'operations' and runtime_request.get('input_files') else 'research'
        job.stage = 'cleaning' if workflow_action == 'clean' else 'hermes_research'
        job.progress_percent = 10 if workflow_action == 'clean' else max(job.progress_percent, 60)
        job.started_at = _utcnow()
        db.add(job)
        db.commit()

        settings = get_settings()
        runtime_payload = dict(job.request_json or {})
        runtime_payload['workflow_action'] = workflow_action
        if settings.market_research_cos_enabled:
            hermes_files, upload_targets = prepare_cos_transport(
                job.id,
                job.research_type,
                job.product_name,
                list(runtime_payload.get('input_files') or []),
                phase='clean' if workflow_action == 'clean' else 'final',
            )
            runtime_payload['input_files'] = hermes_files
            runtime_payload['artifact_upload_targets'] = upload_targets

        prompt = (
            build_operations_prompt(job.id, runtime_payload)
            if job.research_type == 'operations'
            else build_product_selection_prompt(job.id, runtime_payload)
        )
        result = call_hermes_agent_json(prompt, timeout_seconds=settings.market_research_timeout_seconds)
        if not result:
            raise RuntimeError('Hermes 返回为空或不是有效 JSON')

        raw_result_status = str(result.get('status') or 'completed').strip().lower()
        result_status = normalize_market_research_status(raw_result_status)
        if result_status != raw_result_status:
            result = dict(result)
            result['source_status'] = raw_result_status
            result['status'] = result_status
        # Preserve the exact Hermes response before contract/COS validation so a
        # rejected response remains auditable instead of silently retaining an
        # older successful stage result.
        job.result_json = result
        db.add(job)
        db.commit()
        validate_market_research_result(result, job.research_type, workflow_action)
        if settings.market_research_cos_enabled and result_status in {'completed', 'partial', 'awaiting_review'}:
            artifact_phase = 'clean' if result_status == 'awaiting_review' else 'final'
            verify_cos_artifacts(job.id, result, phase=artifact_phase)
        job.status = result_status if result_status in FINAL_STATUSES else 'completed'
        progress = result.get('progress')
        job.stage = str(progress.get('stage') or job.status) if isinstance(progress, dict) else job.status
        job.progress_percent = 50 if job.status == 'awaiting_review' else 100
        job.result_json = result
        if job.status == 'failed':
            errors = result.get('errors')
            if isinstance(errors, list) and errors:
                job.error_message = str(errors[0])[:4000]
        job.finished_at = None if job.status == 'awaiting_review' else _utcnow()
        db.add(job)
        db.commit()
    except Exception as exc:
        db.rollback()
        logger.exception('Market research job failed: %s', job_id)
        job = db.query(MarketResearchJob).filter(MarketResearchJob.id == job_id).first()
        if job is not None:
            job.status = 'failed'
            job.stage = 'failed'
            job.progress_percent = 100
            job.error_message = str(exc)[:4000]
            job.finished_at = _utcnow()
            db.add(job)
            db.commit()
    finally:
        db.close()


def job_to_dict(job: MarketResearchJob) -> dict[str, Any]:
    public_request = dict(job.request_json or {})
    public_files = []
    for item in public_request.get('input_files') or []:
        if isinstance(item, dict):
            public_files.append({key: item.get(key) for key in ('file_id', 'original_name', 'content_type', 'size_bytes', 'sha256', 'role')})
    if 'input_files' in public_request:
        public_request['input_files'] = public_files
    return {
        'id': job.id,
        'research_type': job.research_type,
        'product_name': job.product_name,
        'status': job.status,
        'stage': job.stage,
        'progress_percent': job.progress_percent,
        'request': public_request,
        'result': job.result_json,
        'error_message': job.error_message,
        'started_at': job.started_at,
        'finished_at': job.finished_at,
        'created_at': job.created_at,
        'updated_at': job.updated_at,
        'downloads': download_urls(job.id, include_cleaned=job.status == 'awaiting_review') if job.result_json else {},
    }
