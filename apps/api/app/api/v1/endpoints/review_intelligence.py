from __future__ import annotations

import asyncio
import json
from typing import Annotated

from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, StreamingResponse

from app.schemas.review_intelligence import AlexQaAnalysisResponse, AlexQaAnalyzeRequest, AlexQaAutoRequest, AlexQaAutoStatus, AlexQaScopePreviewResponse, AlexQaSummary, AlexQaTextImportRequest, ReviewChatRequest, ReviewChatResponse, ReviewExecutionStartedRequest, ReviewJobOptions, ReviewJobStatus, ReviewRetryRequest
from app.services.review_intelligence_jobs import abandon_job, alex_qa_auto_status, alex_qa_summary, analyze_alex_qa_and_refresh_report, cancel_queued_job, chat_about_job, chat_about_job_stream, claim_agent_job, create_job, delete_alex_qa, get_job, parse_alex_qa_bytes, parse_alex_qa_text, pause_running_job, preview_alex_qa_scope, register_agent_execution, resolve_alex_qa_export, resolve_download, resume_alex_qa_auto, retry_codex_dispatch, start_alex_qa_auto, store_alex_qa


router = APIRouter(prefix='/review-intelligence', tags=['review-intelligence'])


@router.post('/jobs', response_model=ReviewJobStatus)
async def start_review_job(
    options_json: Annotated[str, Form()],
    files: Annotated[list[UploadFile], File()] = [],
) -> ReviewJobStatus:
    try:
        options = ReviewJobOptions.model_validate(json.loads(options_json))
    except Exception as exc:
        raise HTTPException(status_code=422, detail=f'分析参数无效: {exc}') from exc
    try:
        return ReviewJobStatus.model_validate(await create_job(options, files))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


def _existing_job(job_id: str) -> dict:
    job = get_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail='任务不存在')
    return job


@router.get('/jobs/{job_id}', response_model=ReviewJobStatus)
def read_review_job(job_id: str) -> ReviewJobStatus:
    job = _existing_job(job_id)
    return ReviewJobStatus.model_validate(job)


@router.post('/jobs/{job_id}/cancel', response_model=ReviewJobStatus)
def cancel_review_job(job_id: str) -> ReviewJobStatus:
    _existing_job(job_id)
    try:
        return ReviewJobStatus.model_validate(cancel_queued_job(job_id))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post('/jobs/{job_id}/pause', response_model=ReviewJobStatus)
def pause_review_job(job_id: str) -> ReviewJobStatus:
    _existing_job(job_id)
    try:
        return ReviewJobStatus.model_validate(pause_running_job(job_id))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post('/jobs/{job_id}/abandon', response_model=ReviewJobStatus)
def abandon_review_job(job_id: str) -> ReviewJobStatus:
    _existing_job(job_id)
    try:
        return ReviewJobStatus.model_validate(abandon_job(job_id))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post('/jobs/{job_id}/retry-codex', response_model=ReviewJobStatus)
def retry_review_job_codex(job_id: str, request: ReviewRetryRequest = ReviewRetryRequest()) -> ReviewJobStatus:
    _existing_job(job_id)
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
def download_review_result(job_id: str, kind: str) -> FileResponse:
    _existing_job(job_id)
    path, filename, media_type = resolve_download(job_id, kind)
    if path is None:
        raise HTTPException(status_code=404, detail='文件尚未生成')
    return FileResponse(path, filename=filename, media_type=media_type)


@router.post('/jobs/{job_id}/chat', response_model=ReviewChatResponse)
async def chat_review_job(job_id: str, request: ReviewChatRequest) -> ReviewChatResponse:
    _existing_job(job_id)
    try:
        answer = await asyncio.to_thread(chat_about_job, job_id, request.question, request.reasoning, request.model_choice)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail='问答失败：%s' % exc) from exc
    return ReviewChatResponse(answer=answer)


@router.post('/jobs/{job_id}/chat/stream')
async def stream_review_job_chat(job_id: str, request: ReviewChatRequest) -> StreamingResponse:
    _existing_job(job_id)

    def events():
        try:
            for delta in chat_about_job_stream(job_id, request.question, request.reasoning, request.model_choice):
                yield json.dumps({'delta': delta}, ensure_ascii=False) + '\n'
            yield json.dumps({'done': True}, ensure_ascii=False) + '\n'
        except Exception as exc:
            yield json.dumps({'error': f'问答失败：{exc}'}, ensure_ascii=False) + '\n'

    return StreamingResponse(events(), media_type='application/x-ndjson', headers={'Cache-Control': 'no-cache', 'X-Accel-Buffering': 'no'})


@router.post('/jobs/{job_id}/alex-qa/file', response_model=AlexQaSummary)
async def upload_alex_qa_file(job_id: str, file: UploadFile = File(...)) -> AlexQaSummary:
    _existing_job(job_id)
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
async def import_alex_qa_text(job_id: str, request: AlexQaTextImportRequest) -> AlexQaSummary:
    _existing_job(job_id)
    try:
        records = parse_alex_qa_text(request.text)
        summary = await asyncio.to_thread(store_alex_qa, job_id, records, request.source)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return AlexQaSummary(**summary)


@router.get('/jobs/{job_id}/alex-qa', response_model=AlexQaSummary)
def read_alex_qa(job_id: str) -> AlexQaSummary:
    _existing_job(job_id)
    return AlexQaSummary(**alex_qa_summary(job_id))


@router.post('/jobs/{job_id}/alex-qa/analyze', response_model=AlexQaAnalysisResponse)
async def analyze_alex_qa(job_id: str, request: AlexQaAnalyzeRequest) -> AlexQaAnalysisResponse:
    _existing_job(job_id)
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
def preview_alex_scope(job_id: str, request: AlexQaAnalyzeRequest) -> AlexQaScopePreviewResponse:
    _existing_job(job_id)
    try:
        return AlexQaScopePreviewResponse(**preview_alex_qa_scope(job_id, request.scope_mode, request.filter_query))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get('/jobs/{job_id}/alex-qa/exports/{export_id}')
def download_alex_export(job_id: str, export_id: str) -> FileResponse:
    _existing_job(job_id)
    path, filename = resolve_alex_qa_export(job_id, export_id)
    if path is None:
        raise HTTPException(status_code=404, detail='筛选报告不存在')
    return FileResponse(path, filename=filename, media_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')


@router.delete('/jobs/{job_id}/alex-qa', response_model=AlexQaSummary)
def clear_alex_qa(job_id: str) -> AlexQaSummary:
    _existing_job(job_id)
    delete_alex_qa(job_id)
    return AlexQaSummary()


@router.post('/jobs/{job_id}/alex-qa/auto', response_model=AlexQaAutoStatus)
async def start_alex_auto(job_id: str, request: AlexQaAutoRequest) -> AlexQaAutoStatus:
    _existing_job(job_id)
    try:
        result = await asyncio.to_thread(start_alex_qa_auto, job_id, request)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail='Hermes生成Alex采集计划失败：%s' % exc) from exc
    return AlexQaAutoStatus(**result)


@router.get('/jobs/{job_id}/alex-qa/auto', response_model=AlexQaAutoStatus)
def read_alex_auto(job_id: str) -> AlexQaAutoStatus:
    _existing_job(job_id)
    return AlexQaAutoStatus(**alex_qa_auto_status(job_id))


@router.post('/jobs/{job_id}/alex-qa/auto/resume', response_model=AlexQaAutoStatus)
def resume_alex_auto(job_id: str) -> AlexQaAutoStatus:
    _existing_job(job_id)
    try:
        return AlexQaAutoStatus(**resume_alex_qa_auto(job_id))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail='Alex自动采集恢复失败：%s' % exc) from exc


@router.post('/jobs/{job_id}/alex-qa/auto/callback')
def alex_auto_callback(job_id: str, request: dict) -> dict:
    """Accept a question-id wake-up signal; the answer stays in the Hermes Run API."""
    _existing_job(job_id)
    from app.services.review_intelligence_jobs import handle_alex_auto_callback
    try:
        result = handle_alex_auto_callback(job_id, request)
        return {'ok': True, 'result': result}
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail='Alex自动采集回调失败：%s' % exc) from exc
