from __future__ import annotations

import json
import threading
from concurrent.futures import ThreadPoolExecutor

from fastapi import HTTPException

from app.db.session import SessionLocal
from app.models.image_workspace import ImageJob
from app.models.user import User
from app.schemas.image_workspace import ImageJobCreate
from app.services.image_generation import generate_image_job
from app.services.image_size import inspect_image_size


_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix='flux-image-job')
_active_job_ids: set[int] = set()
_active_job_ids_lock = threading.Lock()


def create_pending_flux_job(db, current_user: User, payload: ImageJobCreate) -> ImageJob:
    size_info = inspect_image_size(payload.size)
    flux_job_id = (payload.flux_job_id or '').strip()
    if not flux_job_id:
        raise ValueError('FLUX2 job_id is required')

    job = ImageJob(
        prompt=payload.prompt,
        quality='auto',
        size=size_info.normalized,
        n=payload.n,
        input_images_json=json.dumps(payload.images, ensure_ascii=False),
        output_images_json='[]',
        model_requested='FLUX2',
        model_used='FLUX2',
        fallback_used=False,
        storage_persisted=False,
        storage_retry_count=0,
        nas_archived=False,
        nas_archive_status='pending',
        nas_archive_retry_count=0,
        status='queued',
        task_id_primary=flux_job_id,
        error_message=None,
        folder_id=payload.folder_id,
        created_by=current_user.id,
    )
    db.add(job)
    db.commit()
    db.refresh(job)
    return job


def submit_flux_image_job(job_id: int) -> bool:
    with _active_job_ids_lock:
        if job_id in _active_job_ids:
            return False
        _active_job_ids.add(job_id)
    _executor.submit(_run_flux_image_job, job_id)
    return True


def _run_flux_image_job(job_id: int) -> None:
    db = SessionLocal()
    try:
        job = db.query(ImageJob).filter(ImageJob.id == job_id).first()
        if job is None or job.status == 'cancelled':
            return
        user = db.query(User).filter(User.id == job.created_by).first()
        if user is None:
            job.status = 'failed'
            job.error_message = '任务所属用户不存在'
            db.commit()
            return

        job.status = 'running'
        job.error_message = None
        db.commit()
        db.refresh(job)
        payload = ImageJobCreate(
            prompt=job.prompt,
            images=json.loads(job.input_images_json or '[]'),
            quality=job.quality,
            size=job.size,
            model='FLUX2',
            flux_job_id=job.task_id_primary,
            n=job.n,
            folder_id=job.folder_id,
        )
        generate_image_job(db, user, payload, existing_job=job)
    except HTTPException as exc:
        db.rollback()
        job = db.query(ImageJob).filter(ImageJob.id == job_id).first()
        if job is not None:
            job.status = 'cancelled' if exc.status_code == 499 else 'failed'
            job.error_message = str(exc.detail)
            db.commit()
    except Exception as exc:
        db.rollback()
        job = db.query(ImageJob).filter(ImageJob.id == job_id).first()
        if job is not None:
            job.status = 'failed'
            job.error_message = str(exc)
            db.commit()
    finally:
        db.close()
        with _active_job_ids_lock:
            _active_job_ids.discard(job_id)


def recover_incomplete_flux_jobs() -> int:
    db = SessionLocal()
    try:
        jobs = (
            db.query(ImageJob)
            .filter(
                ImageJob.model_requested == 'FLUX2',
                ImageJob.status.in_(['queued', 'running', 'cancelling']),
            )
            .all()
        )
        for job in jobs:
            job.status = 'cancelled'
            job.error_message = '服务重启，未完成任务已取消且不会自动重新排队'
        db.commit()
        cancelled_count = len(jobs)
    finally:
        db.close()
    return cancelled_count
