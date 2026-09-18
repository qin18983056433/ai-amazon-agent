from __future__ import annotations

import json

from fastapi import APIRouter, Body, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, get_db
from app.integrations.image_agent import cancel_flux2_agent
from app.models.image_workspace import ImageFolder, ImageJob
from app.models.user import User
from app.schemas.image_workspace import ImageFolderCreate, ImageFolderResponse, ImageFolderUpdate, ImageJobCreate, ImageJobResponse, ImageJobUpdate
from app.schemas.image_quota import ImageQuotaResponse
from app.services.flux_image_jobs import create_pending_flux_job, submit_flux_image_job
from app.services.image_generation import build_image_job_response, generate_image_job
from app.services.image_quota import get_gpt_image_2_quota

router = APIRouter(prefix='/image-workspace', tags=['image-workspace'])


def _folder_response(folder: ImageFolder) -> ImageFolderResponse:
    return ImageFolderResponse(
        id=folder.id,
        name=folder.name,
        created_at=folder.created_at.isoformat() if folder.created_at else '',
        updated_at=folder.updated_at.isoformat() if folder.updated_at else '',
    )


def _job_response(job: ImageJob, folder_name: str | None = None) -> ImageJobResponse:
    return build_image_job_response(job, folder_name)


@router.get('/quota', response_model=ImageQuotaResponse)
def get_quota(current_user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> ImageQuotaResponse:
    return ImageQuotaResponse(**get_gpt_image_2_quota(db, current_user))


@router.post('/flux/cancel')
def cancel_flux(payload: dict = Body(...), current_user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> dict:
    job_id = str(payload.get('job_id') or '').strip()
    if not job_id:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='job_id is required')
    job = db.query(ImageJob).filter(
        ImageJob.task_id_primary == job_id,
        ImageJob.model_requested == 'FLUX2',
        ImageJob.created_by == current_user.id,
    ).order_by(ImageJob.created_at.desc()).first()
    if job is not None and job.status in {'queued', 'running'}:
        job.status = 'cancelling'
        db.commit()
    try:
        result = cancel_flux2_agent(job_id)
        if job is not None and result.get('status') == 'no_match':
            job.status = 'cancelled'
            job.error_message = '用户已取消生成'
            db.commit()
        return result
    except RuntimeError as exc:
        if job is not None and job.status == 'cancelling':
            job.status = 'running'
            db.commit()
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc


@router.get('/folders', response_model=list[ImageFolderResponse])
def list_folders(current_user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> list[ImageFolderResponse]:
    items = db.query(ImageFolder).filter(ImageFolder.created_by == current_user.id).order_by(ImageFolder.created_at.desc()).all()
    return [_folder_response(item) for item in items]


@router.post('/folders', response_model=ImageFolderResponse, status_code=status.HTTP_201_CREATED)
def create_folder(payload: ImageFolderCreate, current_user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> ImageFolderResponse:
    folder = ImageFolder(name=payload.name.strip(), created_by=current_user.id)
    db.add(folder)
    db.commit()
    db.refresh(folder)
    return _folder_response(folder)


@router.patch('/folders/{folder_id}', response_model=ImageFolderResponse)
def update_folder(folder_id: int, payload: ImageFolderUpdate, current_user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> ImageFolderResponse:
    folder = db.query(ImageFolder).filter(ImageFolder.id == folder_id, ImageFolder.created_by == current_user.id).first()
    if folder is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='Folder not found')
    folder.name = payload.name.strip()
    db.add(folder)
    db.commit()
    db.refresh(folder)
    return _folder_response(folder)


@router.delete('/folders/{folder_id}')
def delete_folder(folder_id: int, current_user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> dict:
    folder = db.query(ImageFolder).filter(ImageFolder.id == folder_id, ImageFolder.created_by == current_user.id).first()
    if folder is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='Folder not found')

    jobs_in_folder = db.query(ImageJob).filter(ImageJob.folder_id == folder.id, ImageJob.created_by == current_user.id).all()
    for job in jobs_in_folder:
        job.folder_id = None
        db.add(job)

    db.delete(folder)
    db.commit()
    return {'ok': True}


@router.get('/jobs', response_model=list[ImageJobResponse])
def list_jobs(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    folder_id: int | None = Query(default=None),
) -> list[ImageJobResponse]:
    query = db.query(ImageJob, ImageFolder.name).outerjoin(ImageFolder, ImageFolder.id == ImageJob.folder_id).filter(ImageJob.created_by == current_user.id)
    if folder_id is not None:
        query = query.filter(ImageJob.folder_id == folder_id)
    items = query.order_by(ImageJob.created_at.desc()).all()
    return [_job_response(job, folder_name) for job, folder_name in items]


@router.get('/jobs/{job_id}', response_model=ImageJobResponse)
def get_job(job_id: int, current_user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> ImageJobResponse:
    row = db.query(ImageJob, ImageFolder.name).outerjoin(ImageFolder, ImageFolder.id == ImageJob.folder_id).filter(ImageJob.id == job_id, ImageJob.created_by == current_user.id).first()
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='Job not found')
    job, folder_name = row
    return _job_response(job, folder_name)


@router.post('/jobs', response_model=ImageJobResponse, status_code=status.HTTP_201_CREATED)
def create_job(payload: ImageJobCreate, current_user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> ImageJobResponse:
    if (payload.model or '').strip().upper() == 'FLUX2':
        try:
            job = create_pending_flux_job(db, current_user, payload)
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc
        submit_flux_image_job(job.id)
    else:
        job = generate_image_job(db, current_user, payload)
    folder_name = None
    if job.folder_id:
        folder = db.query(ImageFolder).filter(ImageFolder.id == job.folder_id).first()
        folder_name = folder.name if folder else None
    return _job_response(job, folder_name)


@router.patch('/jobs/{job_id}', response_model=ImageJobResponse)
def update_job(job_id: int, payload: ImageJobUpdate, current_user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> ImageJobResponse:
    job = db.query(ImageJob).filter(ImageJob.id == job_id, ImageJob.created_by == current_user.id).first()
    if job is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='Job not found')
    job.folder_id = payload.folder_id
    db.add(job)
    db.commit()
    db.refresh(job)
    folder_name = None
    if job.folder_id:
        folder = db.query(ImageFolder).filter(ImageFolder.id == job.folder_id).first()
        folder_name = folder.name if folder else None
    return _job_response(job, folder_name)


@router.delete('/jobs/{job_id}')
def delete_job(job_id: int, current_user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> dict:
    job = db.query(ImageJob).filter(ImageJob.id == job_id, ImageJob.created_by == current_user.id).first()
    if job is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='Job not found')
    db.delete(job)
    db.commit()
    return {'ok': True}
