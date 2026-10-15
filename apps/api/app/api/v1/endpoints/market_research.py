from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile, status
from fastapi.responses import FileResponse, RedirectResponse
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, get_db
from app.models.market_research import MarketResearchJob
from app.models.user import User
from app.schemas.market_research import (
    MarketResearchJobListResponse,
    MarketResearchJobResponse,
    MarketResearchUploadResponse,
    OperationsResearchContinue,
    OperationsResearchCreate,
    ProductSelectionResearchContinue,
    ProductSelectionResearchCreate,
)
from app.services.market_research_service import continue_operations_job, continue_product_selection_job, create_job, job_to_dict
from app.integrations.market_research_cos import MarketResearchCosError, create_cos_download_url
from app.services.market_research_artifacts import ArtifactUnavailableError, cos_artifact, ensure_artifact
from app.services.market_research_uploads import MAX_FILE_SIZE, public_upload_metadata, resolve_job_uploads, save_upload


router = APIRouter(prefix='/market-research', tags=['market-research'])


def _prepare_payload(payload: OperationsResearchCreate | ProductSelectionResearchCreate, user_id: int) -> dict:
    data = payload.model_dump()
    references = data.get('input_files') or []
    try:
        data['input_files'] = resolve_job_uploads(user_id, references)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    if not data.get('input_mode'):
        data['input_mode'] = 'hybrid' if data['input_files'] else 'mcp_only'
    return data


@router.post('/uploads', response_model=MarketResearchUploadResponse, status_code=status.HTTP_201_CREATED)
async def upload_market_research_file(
    file: UploadFile = File(...),
    role: Literal['market_dataset', 'keyword_dataset', 'competitor_dataset', 'product_definition', 'reviewed_cleaned', 'reviewed_data_summary'] = Form('market_dataset'),
    current_user: User = Depends(get_current_user),
) -> MarketResearchUploadResponse:
    content = await file.read(MAX_FILE_SIZE + 1)
    try:
        metadata = save_upload(current_user.id, file.filename or 'market-data.xlsx', file.content_type or '', content, role)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    return MarketResearchUploadResponse(**public_upload_metadata(metadata))


@router.post('/operations/jobs', response_model=MarketResearchJobResponse, status_code=status.HTTP_202_ACCEPTED)
def create_operations_job(
    payload: OperationsResearchCreate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> MarketResearchJobResponse:
    try:
        job = create_job(db, current_user.id, 'operations', _prepare_payload(payload, current_user.id))
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    return MarketResearchJobResponse(**job_to_dict(job))


@router.post('/operations/jobs/{job_id}/continue', response_model=MarketResearchJobResponse, status_code=status.HTTP_202_ACCEPTED)
def continue_operations_research_job(
    job_id: str,
    payload: OperationsResearchContinue,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> MarketResearchJobResponse:
    job = db.query(MarketResearchJob).filter(
        MarketResearchJob.id == job_id,
        MarketResearchJob.created_by == current_user.id,
    ).populate_existing().with_for_update().first()
    if job is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='调研任务不存在')
    data = payload.model_dump()
    try:
        data['input_files'] = resolve_job_uploads(current_user.id, data.get('input_files') or [])
        job = continue_operations_job(db, job, data)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    return MarketResearchJobResponse(**job_to_dict(job))


@router.post('/product-selection/jobs', response_model=MarketResearchJobResponse, status_code=status.HTTP_202_ACCEPTED)
def create_product_selection_job(
    payload: ProductSelectionResearchCreate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> MarketResearchJobResponse:
    try:
        job = create_job(db, current_user.id, 'product_selection', _prepare_payload(payload, current_user.id))
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    return MarketResearchJobResponse(**job_to_dict(job))


@router.post('/product-selection/jobs/{job_id}/continue', response_model=MarketResearchJobResponse, status_code=status.HTTP_202_ACCEPTED)
def continue_product_selection_research_job(
    job_id: str,
    payload: ProductSelectionResearchContinue,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> MarketResearchJobResponse:
    job = db.query(MarketResearchJob).filter(
        MarketResearchJob.id == job_id,
        MarketResearchJob.created_by == current_user.id,
    ).populate_existing().with_for_update().first()
    if job is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='调研任务不存在')
    data = payload.model_dump()
    try:
        data['input_files'] = resolve_job_uploads(current_user.id, data.get('input_files') or [])
        job = continue_product_selection_job(db, job, data)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    return MarketResearchJobResponse(**job_to_dict(job))


@router.get('/jobs/{job_id}', response_model=MarketResearchJobResponse)
def read_job(
    job_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> MarketResearchJobResponse:
    job = db.query(MarketResearchJob).filter(
        MarketResearchJob.id == job_id,
        MarketResearchJob.created_by == current_user.id,
    ).first()
    if job is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='调研任务不存在')
    return MarketResearchJobResponse(**job_to_dict(job))


@router.get('/jobs/{job_id}/download/{format_name}')
def download_job_report(
    job_id: str,
    format_name: Literal['xlsx', 'md', 'report_zip', 'raw_xlsx', 'cleaned_xlsx', 'review_xlsx'],
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    job = db.query(MarketResearchJob).filter(
        MarketResearchJob.id == job_id,
        MarketResearchJob.created_by == current_user.id,
    ).first()
    if job is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='调研任务不存在')
    review_format = 'review_xlsx' if job.stage == 'data_review' else 'cleaned_xlsx'
    allowed = job.status in {'completed', 'partial'} or (job.status == 'awaiting_review' and format_name == review_format) or (
        job.status == 'needs_input' and job.stage == 'raw_data_ready' and format_name == 'raw_xlsx'
    )
    if not allowed or not job.result_json:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail='调研结果尚未完成，暂时无法导出')
    cos_item = cos_artifact(job, format_name)
    if cos_item is not None:
        try:
            return RedirectResponse(url=create_cos_download_url(cos_item), status_code=status.HTTP_307_TEMPORARY_REDIRECT)
        except MarketResearchCosError as exc:
            raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)) from exc
    try:
        path = ensure_artifact(job, format_name)
    except ArtifactUnavailableError as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=f'报告生成失败：{exc}') from exc
    media_type = ('application/zip' if format_name == 'report_zip' else 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet' if format_name in {'xlsx', 'raw_xlsx', 'cleaned_xlsx', 'review_xlsx'} else 'text/markdown; charset=utf-8')
    return FileResponse(path=path, filename=path.name, media_type=media_type)


@router.get('/jobs/{job_id}/download-link/{format_name}')
def create_job_report_download_link(
    job_id: str,
    format_name: Literal['xlsx', 'md', 'report_zip', 'raw_xlsx', 'cleaned_xlsx', 'review_xlsx'],
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, str]:
    job = db.query(MarketResearchJob).filter(
        MarketResearchJob.id == job_id,
        MarketResearchJob.created_by == current_user.id,
    ).first()
    if job is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='调研任务不存在')
    review_format = 'review_xlsx' if job.stage == 'data_review' else 'cleaned_xlsx'
    allowed = job.status in {'completed', 'partial'} or (job.status == 'awaiting_review' and format_name == review_format) or (
        job.status == 'needs_input' and job.stage == 'raw_data_ready' and format_name == 'raw_xlsx'
    )
    if not allowed or not job.result_json:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail='调研结果尚未完成，暂时无法导出')
    item = cos_artifact(job, format_name)
    if item is None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail='该历史任务不是 COS 产物，请使用原下载接口')
    try:
        return {
            'url': create_cos_download_url(item),
            'filename': str(item.get('filename') or f'{job.product_name}.{format_name}'),
        }
    except MarketResearchCosError as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)) from exc


@router.get('/jobs', response_model=MarketResearchJobListResponse)
def list_jobs(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    research_type: str | None = Query(default=None, pattern='^(operations|product_selection)$'),
    limit: int = Query(default=20, ge=1, le=100),
) -> MarketResearchJobListResponse:
    query = db.query(MarketResearchJob).filter(MarketResearchJob.created_by == current_user.id)
    if research_type:
        query = query.filter(MarketResearchJob.research_type == research_type)
    total = query.count()
    jobs = query.order_by(MarketResearchJob.created_at.desc()).limit(limit).all()
    return MarketResearchJobListResponse(
        items=[MarketResearchJobResponse(**job_to_dict(job)) for job in jobs],
        total=total,
    )
