from __future__ import annotations

import asyncio
import json
from typing import Annotated
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, RedirectResponse, StreamingResponse

from app.api.deps import get_current_user
from app.integrations import review_cos as review_cos_store
from app.models.user import User
from app.services.review_intelligence_jobs import (
    abandon_job, alex_qa_auto_status, alex_qa_summary, analyze_alex_qa_and_refresh_report,
    cancel_queued_job, chat_about_job, chat_about_job_stream, claim_agent_job, create_job, create_jobs,
    delete_alex_qa, delete_job, get_job, get_market_segments, get_segment_asins, list_jobs,
    list_market_research_jobs,
    parse_alex_qa_bytes, parse_alex_qa_text, pause_running_job, preview_alex_qa_scope,
    register_agent_execution, resolve_alex_qa_export, resolve_download, resume_alex_qa_auto,
    retry_codex_dispatch, save_manual_variant_override, start_alex_qa_auto, store_alex_qa,
    generate_alex_question_set, load_alex_question_set, refresh_single_asin_cache,
)
from app.schemas.review_intelligence import AlexQaAnalysisResponse, AlexQaAnalyzeRequest, AlexQaAutoRequest, AlexQaAutoStatus, AlexQaScopePreviewResponse, AlexQaSummary, AlexQaTextImportRequest, ReviewChatRequest, ReviewChatResponse, ReviewExecutionStartedRequest, ReviewJobOptions, ReviewJobStatus, ReviewRetryRequest, VariantOverrideConfirmRequest, VariantOverridePreviewRequest


router = APIRouter(prefix='/review-intelligence', tags=['review-intelligence'])

_STANDARD_MODEL_CHOICES = {'local_qwen', 'deepseek_v4_1_flash'}
_ADMIN_MODEL_CHOICES = {
    *_STANDARD_MODEL_CHOICES,
    'deepseek_v4_flash',
    'deepseek_v4_pro',
    'gpt_5_6_sol',
    'gpt_6_1_sol',
}


def _ensure_model_access(current_user: User, model_choice: str) -> None:
    allowed = _ADMIN_MODEL_CHOICES if current_user.is_superuser else _STANDARD_MODEL_CHOICES
    if model_choice not in allowed:
        if model_choice in {'gpt_5_6_sol', 'gpt_6_1_sol'}:
            raise HTTPException(status_code=403, detail='仅管理员可使用 GPT 模型')
        raise HTTPException(status_code=403, detail='当前账号无权使用该分析模型')


def _request_web_base_url(request: Request) -> str:
    for value in (request.headers.get('origin'), request.headers.get('referer')):
        if not value:
            continue
        parsed = urlsplit(value)
        if parsed.scheme in {'http', 'https'} and parsed.netloc:
            return f'{parsed.scheme}://{parsed.netloc}'
    return ''


@router.post('/jobs/{job_id}/variant-overrides')
def save_variant_override(job_id: str, request: VariantOverrideConfirmRequest, current_user: User = Depends(get_current_user)) -> dict:
    _existing_job(job_id, current_user)
    try:
        return save_manual_variant_override(job_id, request.asin, request.attributes, request.source_text)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post('/jobs/{job_id}/variant-overrides/preview')
def preview_variant_override(job_id: str, request: VariantOverridePreviewRequest, current_user: User = Depends(get_current_user)) -> dict:
    _existing_job(job_id, current_user)
    try:
        from pathlib import Path
        import sys
        # endpoints -> v1 -> api -> app -> api -> apps -> repository root
        skill_src = Path(__file__).resolve().parents[6] / 'skills' / 'review-intelligence' / 'src'
        if str(skill_src) not in sys.path:
            sys.path.insert(0, str(skill_src))
        from review_intelligence.variant_override import parse_manual_input
        entries = parse_manual_input(request.text)
        if not entries:
            raise ValueError('未识别到子ASIN，请按“子ASIN：属性1，属性2”输入')
        return {'entries': entries, 'requires_confirmation': True, 'message': '请核对结构化字段，回复“开始分析”后保存'}
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post('/jobs', response_model=ReviewJobStatus)
async def start_review_job(
    request: Request,
    options_json: Annotated[str, Form()],
    files: Annotated[list[UploadFile], File()] = [],
    current_user: User = Depends(get_current_user),
) -> ReviewJobStatus:
    try:
        options = ReviewJobOptions.model_validate(json.loads(options_json))
    except Exception as exc:
        raise HTTPException(status_code=422, detail=f'分析参数无效: {exc}') from exc
    _ensure_model_access(current_user, options.model_choice)
    try:
        return ReviewJobStatus.model_validate(await create_job(
            options,
            files,
            owner_id=current_user.id,
            web_base_url=_request_web_base_url(request),
        ))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post('/jobs/batch')
async def start_review_jobs_batch(
    request: Request,
    options_json: Annotated[str, Form()],
    models_json: Annotated[str, Form()],
    files: Annotated[list[UploadFile], File()] = [],
    current_user: User = Depends(get_current_user),
) -> dict:
    if not current_user.is_superuser:
        raise HTTPException(status_code=403, detail='仅管理员可一次提交多个分析模型')
    try:
        options = ReviewJobOptions.model_validate(json.loads(options_json))
        model_choices = json.loads(models_json)
    except Exception as exc:
        raise HTTPException(status_code=422, detail=f'批量分析参数无效: {exc}') from exc
    if not isinstance(model_choices, list) or not all(isinstance(item, str) for item in model_choices):
        raise HTTPException(status_code=422, detail='分析模型必须是字符串列表')
    model_choices = list(dict.fromkeys(model_choices))
    if not model_choices:
        raise HTTPException(status_code=422, detail='至少选择一个分析模型')
    if len(model_choices) > 3:
        raise HTTPException(status_code=422, detail='一次最多选择 3 个分析模型')
    for model_choice in model_choices:
        _ensure_model_access(current_user, model_choice)
    try:
        jobs = await create_jobs(
            options,
            files,
            model_choices,
            owner_id=current_user.id,
            web_base_url=_request_web_base_url(request),
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {
        'batch_id': str((jobs[0].get('metrics') or {}).get('batch_id') or ''),
        'jobs': [ReviewJobStatus.model_validate(job).model_dump() for job in jobs],
    }


@router.post('/wecom/test')
def test_wecom_notification(current_user: User = Depends(get_current_user)) -> dict:
    if not current_user.is_superuser:
        raise HTTPException(status_code=403, detail='仅管理员可测试企业微信推送')
    from app.services.wecom_notifier import send_test_notification
    try:
        send_test_notification(current_user.username, str(getattr(current_user, 'wecom_user_id', '') or ''))
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f'企业微信测试推送失败：{exc}') from exc
    return {'sent': True}


@router.post('/email/test')
def test_email_notification(current_user: User = Depends(get_current_user)) -> dict:
    from app.services.email_notifier import send_test_email
    email = str(getattr(current_user, 'email', '') or '').strip()
    if not email:
        raise HTTPException(status_code=422, detail='当前账号尚未绑定邮箱')
    try:
        send_test_email(email, current_user.username)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f'邮件测试推送失败：{exc}') from exc
    return {'sent': True, 'to': email}


def _existing_job(job_id: str, current_user: User) -> dict:
    job = get_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail='任务不存在')
    return job


@router.get('/jobs')
def list_review_jobs(limit: int = 100, mine: bool = False, current_user: User = Depends(get_current_user)) -> dict:
    jobs = list_jobs(owner_id=current_user.id if mine else None, limit=limit)
    for job in jobs:
        owner_id = job.get('owner_id')
        job['can_delete'] = bool(job.get('can_delete')) and (
            current_user.is_superuser or owner_id is None or int(owner_id) == int(current_user.id)
        )
    return {'jobs': jobs}


@router.delete('/jobs/{job_id}')
def delete_review_job(job_id: str, current_user: User = Depends(get_current_user)) -> dict:
    job = get_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail='任务不存在')
    owner_id = job.get('owner_id')
    if not current_user.is_superuser and owner_id is not None and int(owner_id) != int(current_user.id):
        raise HTTPException(status_code=403, detail='只能删除自己的任务')
    try:
        return delete_job(job_id)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get('/jobs/{job_id}', response_model=ReviewJobStatus)
def read_review_job(job_id: str, current_user: User = Depends(get_current_user)) -> ReviewJobStatus:
    job = _existing_job(job_id, current_user)
    return ReviewJobStatus.model_validate(job)


@router.post('/jobs/{job_id}/cancel', response_model=ReviewJobStatus)
def cancel_review_job(job_id: str, current_user: User = Depends(get_current_user)) -> ReviewJobStatus:
    _existing_job(job_id, current_user)
    try:
        return ReviewJobStatus.model_validate(cancel_queued_job(job_id))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post('/jobs/{job_id}/pause', response_model=ReviewJobStatus)
def pause_review_job(job_id: str, current_user: User = Depends(get_current_user)) -> ReviewJobStatus:
    _existing_job(job_id, current_user)
    try:
        return ReviewJobStatus.model_validate(pause_running_job(job_id))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post('/jobs/{job_id}/abandon', response_model=ReviewJobStatus)
def abandon_review_job(job_id: str, current_user: User = Depends(get_current_user)) -> ReviewJobStatus:
    _existing_job(job_id, current_user)
    try:
        return ReviewJobStatus.model_validate(abandon_job(job_id))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post('/jobs/{job_id}/retry-codex', response_model=ReviewJobStatus)
def retry_review_job_codex(job_id: str, request: ReviewRetryRequest = ReviewRetryRequest(), current_user: User = Depends(get_current_user)) -> ReviewJobStatus:
    _existing_job(job_id, current_user)
    if request.model_choice is not None:
        _ensure_model_access(current_user, request.model_choice)
    try:
        return ReviewJobStatus.model_validate(retry_codex_dispatch(
            job_id, model_choice=request.model_choice,
            execution_owner=request.execution_owner,
            hermes_rescue=request.hermes_rescue,
        ))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post('/jobs/{job_id}/claim', response_model=ReviewJobStatus)
def claim_review_job(job_id: str, request: Request, executor: str = 'local_skill_worker', dispatch_generation: str | None = None, launch_worker: bool = True) -> ReviewJobStatus:
    if request.client is None or request.client.host not in {'127.0.0.1', '::1'}:
        raise HTTPException(status_code=403, detail='接管接口仅允许本机智能体调用')
    try:
        return ReviewJobStatus.model_validate(claim_agent_job(job_id, executor, dispatch_generation, launch_worker=launch_worker))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post('/jobs/{job_id}/execution-started', response_model=ReviewJobStatus)
def review_job_execution_started(job_id: str, body: ReviewExecutionStartedRequest, request: Request) -> ReviewJobStatus:
    if request.client is None or request.client.host not in {'127.0.0.1', '::1'}:
        raise HTTPException(status_code=403, detail='执行登记接口仅允许本机智能体调用')
    try:
        return ReviewJobStatus.model_validate(register_agent_execution(
            job_id, executor=body.executor, execution_id=body.execution_id,
            worker_pid=body.worker_pid, dispatch_generation=body.dispatch_generation,
        ))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get('/jobs/{job_id}/downloads/{kind}')
def download_review_result(job_id: str, kind: str):
    path, filename, media_type = resolve_download(job_id, kind)
    if path is not None:
        return FileResponse(
            path,
            filename=filename,
            media_type=media_type,
            headers={"Cache-Control": "no-store, no-cache, must-revalidate", "Pragma": "no-cache"},
        )
    job = get_job(job_id) or {}
    registered = job.get("downloads") if isinstance(job.get("downloads"), dict) else {}
    if job.get("artifacts_expired") or (registered and kind not in registered):
        # 产物已过期清理或该类型从未生成，直接 404，避免跳到 COS 的空链接
        raise HTTPException(status_code=404, detail='文件尚未生成')
    # 本地文件已被清理时回退到 COS 签名链接，不改变前端下载地址
    try:
        url = review_cos_store.signed_download_url(job_id, kind, filename)
    except Exception:  # noqa: BLE001 - COS 不可用时仍然返回 404
        url = None
    if url:
        return RedirectResponse(url=url, status_code=307)
    raise HTTPException(status_code=404, detail='文件尚未生成')


@router.post('/jobs/{job_id}/chat', response_model=ReviewChatResponse)
async def chat_review_job(job_id: str, request: ReviewChatRequest, current_user: User = Depends(get_current_user)) -> ReviewChatResponse:
    _existing_job(job_id, current_user)
    try:
        answer = await asyncio.to_thread(chat_about_job, job_id, request.question, request.reasoning, request.model_choice)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail='问答失败：%s' % exc) from exc
    return ReviewChatResponse(answer=answer)


@router.post('/jobs/{job_id}/chat/stream')
async def stream_review_job_chat(job_id: str, request: ReviewChatRequest, current_user: User = Depends(get_current_user)) -> StreamingResponse:
    _existing_job(job_id, current_user)

    def events():
        try:
            for delta in chat_about_job_stream(job_id, request.question, request.reasoning, request.model_choice):
                yield json.dumps({'delta': delta}, ensure_ascii=False) + '\n'
            yield json.dumps({'done': True}, ensure_ascii=False) + '\n'
        except Exception as exc:
            yield json.dumps({'error': f'问答失败：{exc}'}, ensure_ascii=False) + '\n'

    return StreamingResponse(events(), media_type='application/x-ndjson', headers={'Cache-Control': 'no-cache', 'X-Accel-Buffering': 'no'})


@router.post('/jobs/{job_id}/alex-qa/file', response_model=AlexQaSummary)
async def upload_alex_qa_file(job_id: str, file: UploadFile = File(...), current_user: User = Depends(get_current_user)) -> AlexQaSummary:
    _existing_job(job_id, current_user)
    filename = (file.filename or '').strip()
    data = await file.read()
    if not data:
        raise HTTPException(status_code=422, detail='文件为空')
    try:
        records = parse_alex_qa_bytes(filename, data)
        summary = await asyncio.to_thread(store_alex_qa, job_id, records, '文件导入')
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return AlexQaSummary(**summary)


@router.post('/jobs/{job_id}/alex-qa/text', response_model=AlexQaSummary)
async def import_alex_qa_text(job_id: str, request: AlexQaTextImportRequest, current_user: User = Depends(get_current_user)) -> AlexQaSummary:
    _existing_job(job_id, current_user)
    try:
        records = parse_alex_qa_text(request.text)
        summary = await asyncio.to_thread(store_alex_qa, job_id, records, request.source)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return AlexQaSummary(**summary)


@router.get('/jobs/{job_id}/alex-qa', response_model=AlexQaSummary)
def read_alex_qa(job_id: str, current_user: User = Depends(get_current_user)) -> AlexQaSummary:
    _existing_job(job_id, current_user)
    return AlexQaSummary(**alex_qa_summary(job_id))


@router.get('/jobs/{job_id}/alex-qa/questions')
def read_alex_questions(job_id: str, current_user: User = Depends(get_current_user)) -> dict:
    """读取当前任务的问答集（序号 / 问题 / 类型 / 主题 / 来源）。"""
    from app.services.review_intelligence_jobs import load_alex_question_set
    _existing_job(job_id, current_user)
    return load_alex_question_set(job_id)


@router.post('/jobs/{job_id}/alex-qa/questions')
async def create_alex_questions(job_id: str, current_user: User = Depends(get_current_user)) -> dict:
    """手动生成问答集：两个模型各出候选→去重，落盘并写入总报表「问答集」表。"""
    from app.services.review_intelligence_jobs import generate_alex_question_set
    _existing_job(job_id, current_user)
    try:
        return await asyncio.to_thread(generate_alex_question_set, job_id)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail='问答集生成失败：%s' % exc) from exc


@router.post('/jobs/{job_id}/alex-qa/analyze', response_model=AlexQaAnalysisResponse)
async def analyze_alex_qa(job_id: str, request: AlexQaAnalyzeRequest, current_user: User = Depends(get_current_user)) -> AlexQaAnalysisResponse:
    _existing_job(job_id, current_user)
    try:
        result = await asyncio.to_thread(
            analyze_alex_qa_and_refresh_report,
            job_id,
            request.scope_mode,
            request.filter_query,
            request.model_choice,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail='Alex问答分析失败：%s' % exc) from exc
    return AlexQaAnalysisResponse(**result)


@router.post('/jobs/{job_id}/alex-qa/scope-preview', response_model=AlexQaScopePreviewResponse)
def preview_alex_scope(job_id: str, request: AlexQaAnalyzeRequest, current_user: User = Depends(get_current_user)) -> AlexQaScopePreviewResponse:
    _existing_job(job_id, current_user)
    try:
        return AlexQaScopePreviewResponse(**preview_alex_qa_scope(job_id, request.scope_mode, request.filter_query))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get('/jobs/{job_id}/alex-qa/exports/{export_id}')
def download_alex_export(job_id: str, export_id: str) -> FileResponse:
    path, filename = resolve_alex_qa_export(job_id, export_id)
    if path is None:
        raise HTTPException(status_code=404, detail='筛选报告不存在')
    return FileResponse(path, filename=filename, media_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')


@router.delete('/jobs/{job_id}/alex-qa', response_model=AlexQaSummary)
def clear_alex_qa(job_id: str, current_user: User = Depends(get_current_user)) -> AlexQaSummary:
    _existing_job(job_id, current_user)
    delete_alex_qa(job_id)
    return AlexQaSummary()


@router.post('/jobs/{job_id}/alex-qa/auto', response_model=AlexQaAutoStatus)
async def start_alex_auto(job_id: str, request: AlexQaAutoRequest, current_user: User = Depends(get_current_user)) -> AlexQaAutoStatus:
    _existing_job(job_id, current_user)
    try:
        result = await asyncio.to_thread(start_alex_qa_auto, job_id, request)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail='Hermes生成Alex采集计划失败：%s' % exc) from exc
    return AlexQaAutoStatus(**result)


@router.get('/jobs/{job_id}/alex-qa/auto', response_model=AlexQaAutoStatus)
def read_alex_auto(job_id: str, current_user: User = Depends(get_current_user)) -> AlexQaAutoStatus:
    _existing_job(job_id, current_user)
    return AlexQaAutoStatus(**alex_qa_auto_status(job_id))


@router.post('/jobs/{job_id}/alex-qa/auto/resume', response_model=AlexQaAutoStatus)
def resume_alex_auto(job_id: str, current_user: User = Depends(get_current_user)) -> AlexQaAutoStatus:
    _existing_job(job_id, current_user)
    try:
        return AlexQaAutoStatus(**resume_alex_qa_auto(job_id))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail='Alex自动采集恢复失败：%s' % exc) from exc


@router.post('/jobs/{job_id}/alex-qa/auto/callback')
def alex_auto_callback(job_id: str, request: dict) -> dict:
    """Accept a question-id wake-up signal; the answer stays in the Hermes Run API."""
    if get_job(job_id) is None:
        raise HTTPException(status_code=404, detail='任务不存在')
    from app.services.review_intelligence_jobs import handle_alex_auto_callback
    try:
        result = handle_alex_auto_callback(job_id, request)
        return {'ok': True, 'result': result}
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail='Alex自动采集回调失败：%s' % exc) from exc


# ============================================================
# 市场调研只读接入接口（P0-1）
# ============================================================

@router.get('/market-research/jobs')
@router.get('/market-research/list', include_in_schema=False)
def list_market_jobs(current_user: User = Depends(get_current_user)) -> dict:
    """列出已完成的市场调研任务。"""
    try:
        jobs = list_market_research_jobs(owner_id=current_user.id)
        return {'jobs': jobs}
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f'读取市场调研任务失败: {exc}') from exc


@router.get('/market-research/{market_job_id}/segments')
def read_market_segments(market_job_id: str, current_user: User = Depends(get_current_user)) -> dict:
    """读取某个市场调研任务的细分市场列表。"""
    try:
        return get_market_segments(market_job_id, owner_id=current_user.id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f'读取细分市场失败: {exc}') from exc


@router.get('/market-research/{market_job_id}/segments/{segment_name}/asins')
def read_segment_asins(market_job_id: str, segment_name: str, top_n: int = 0, current_user: User = Depends(get_current_user)) -> dict:
    """读取某个细分市场的 ASIN 列表，top_n>0 时只取销售额前N个。"""
    try:
        asins = get_segment_asins(market_job_id, segment_name, owner_id=current_user.id, top_n=top_n)
        return {'asins': asins, 'count': len(asins)}
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f'读取ASIN列表失败: {exc}') from exc


# ============================================================
# P2-1: 单个 ASIN 手动刷新缓存接口
# ============================================================

@router.post('/jobs/{job_id}/asins/{asin}/refresh')
@router.post('/jobs/{job_id}/refresh-asin/{asin}', include_in_schema=False)
def refresh_asin_cache(job_id: str, asin: str, current_user: User = Depends(get_current_user)) -> dict:
    """刷新单个 ASIN 的评论缓存（不全量清空）。"""
    job = _existing_job(job_id, current_user)
    from app.services.review_intelligence_jobs import refresh_single_asin_cache
    try:
        result = refresh_single_asin_cache(job_id, asin.upper())
        return {'ok': True, 'result': result}
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f'刷新缓存失败: {exc}') from exc

