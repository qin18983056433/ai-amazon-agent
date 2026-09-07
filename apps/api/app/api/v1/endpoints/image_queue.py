from __future__ import annotations

import json
from datetime import datetime, timezone
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, get_db
from app.models.image_queue import ImageTaskBatch, ImageTaskBatchItem
from app.models.image_workspace import ImageJob
from app.models.user import User
from app.schemas.image_queue import ImageTaskBatchControl, ImageTaskBatchCreate, ImageTaskBatchItemResponse, ImageTaskBatchResponse, ImageTaskBatchUpdate
from app.schemas.image_workspace import ImageJobCreate
from app.services.image_generation import generate_image_job
from app.services.image_quota import get_gpt_image_2_quota
from app.services.image_size import inspect_image_size

router = APIRouter(prefix='/image-queue', tags=['image-queue'])


BATCH_EDITABLE_STATUSES = {'draft', 'paused', 'failed', 'completed', 'cancelled'}
RUNNABLE_BATCH_STATUSES = {'queued', 'running'}
ITEM_TERMINAL_STATUSES = {'completed', 'failed', 'cancelled'}


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _serialize_item(db: Session, item: ImageTaskBatchItem) -> ImageTaskBatchItemResponse:
    result_preview_images: list[str] = []
    gallery_url: str | None = None
    if item.result_job_id:
        job = db.query(ImageJob).filter(ImageJob.id == item.result_job_id).first()
        if job is not None:
            result_preview_images = json.loads(job.output_images_json or '[]')
            gallery_url = '/workspace/text-to-image/gallery'
    return ImageTaskBatchItemResponse(
        id=item.id,
        sort_order=item.sort_order,
        prompt=item.prompt,
        images=json.loads(item.images_json or '[]'),
        quality=item.quality,
        size=item.size,
        model=item.model,
        n=item.n,
        status=item.status,
        error_message=item.error_message,
        result_job_id=item.result_job_id,
        result_preview_images=result_preview_images,
        gallery_url=gallery_url,
        flux_job_id=item.flux_job_id,
        started_at=item.started_at.isoformat() if item.started_at else None,
        finished_at=item.finished_at.isoformat() if item.finished_at else None,
        created_at=item.created_at.isoformat() if item.created_at else '',
        updated_at=item.updated_at.isoformat() if item.updated_at else '',
    )


def _sync_batch_state(db: Session, batch: ImageTaskBatch, items: list[ImageTaskBatchItem]) -> None:
    _recount_batch(batch, items)
    db.add(batch)
    db.commit()
    db.refresh(batch)


def _serialize_batch(db: Session, batch: ImageTaskBatch, items: list[ImageTaskBatchItem]) -> ImageTaskBatchResponse:
    return ImageTaskBatchResponse(
        id=batch.id,
        name=batch.name,
        status=batch.status,
        model=batch.model,
        default_quality=batch.default_quality,
        default_size=batch.default_size,
        total_count=batch.total_count,
        success_count=batch.success_count,
        failed_count=batch.failed_count,
        running_count=batch.running_count,
        created_at=batch.created_at.isoformat() if batch.created_at else '',
        updated_at=batch.updated_at.isoformat() if batch.updated_at else '',
        started_at=batch.started_at.isoformat() if batch.started_at else None,
        finished_at=batch.finished_at.isoformat() if batch.finished_at else None,
        items=[_serialize_item(db, item) for item in items],
    )


def _load_items(db: Session, batch_id: int) -> list[ImageTaskBatchItem]:
    return db.query(ImageTaskBatchItem).filter(ImageTaskBatchItem.batch_id == batch_id).order_by(ImageTaskBatchItem.sort_order.asc(), ImageTaskBatchItem.id.asc()).all()


def _recount_batch(batch: ImageTaskBatch, items: list[ImageTaskBatchItem]) -> None:
    batch.total_count = len(items)
    batch.success_count = sum(1 for item in items if item.status == 'completed')
    batch.failed_count = sum(1 for item in items if item.status == 'failed')
    batch.running_count = sum(1 for item in items if item.status == 'running')
    if items and all(item.status in ITEM_TERMINAL_STATUSES for item in items):
        if batch.failed_count > 0:
            batch.status = 'completed'
        elif all(item.status == 'cancelled' for item in items):
            batch.status = 'cancelled'
        else:
            batch.status = 'completed'
        batch.finished_at = batch.finished_at or _utcnow()
    elif any(item.status == 'running' for item in items):
        batch.status = 'running'
        batch.started_at = batch.started_at or _utcnow()
        batch.finished_at = None
    elif any(item.status == 'pending' for item in items):
        if batch.status in RUNNABLE_BATCH_STATUSES:
            batch.status = 'queued'
        elif batch.status == 'paused':
            batch.status = 'paused'
        elif batch.status == 'cancelled':
            batch.status = 'cancelled'
        else:
            batch.status = 'draft'
        batch.finished_at = None


def _create_batch_items(db: Session, batch: ImageTaskBatch, payload_items) -> None:
    for index, item in enumerate(payload_items):
        flux_job_id = item.flux_job_id
        auto_generated = False
        if (item.model or batch.model).upper() == 'FLUX2' and not flux_job_id:
            flux_job_id = str(uuid4())
            auto_generated = True
        db.add(ImageTaskBatchItem(
            batch_id=batch.id,
            sort_order=index,
            prompt=item.prompt,
            images_json=json.dumps(item.images, ensure_ascii=False),
            quality=item.quality,
            size=item.size,
            model=item.model,
            n=item.n,
            status='pending',
            flux_job_id=flux_job_id,
            auto_generated_flux_job_id=auto_generated,
        ))


def _get_batch_or_404(db: Session, batch_id: int, user_id: int) -> ImageTaskBatch:
    batch = db.query(ImageTaskBatch).filter(ImageTaskBatch.id == batch_id, ImageTaskBatch.created_by == user_id).first()
    if batch is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='Batch not found')
    return batch


def _ensure_can_edit(db: Session, batch: ImageTaskBatch) -> None:
    items = _load_items(db, batch.id)
    _recount_batch(batch, items)
    db.add(batch)
    db.commit()
    db.refresh(batch)

    if any(item.status == 'running' for item in items):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail='当前队列仍有任务正在执行，请先暂停或取消后再修改')

    if batch.status not in BATCH_EDITABLE_STATUSES and batch.status != 'cancelled':
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=f'当前队列状态为 {batch.status}，不能直接编辑，请先暂停或取消后再修改')


def _run_next_items(db: Session, batch: ImageTaskBatch, current_user: User) -> None:
    while True:
        db.refresh(batch)
        if batch.status not in RUNNABLE_BATCH_STATUSES:
            break
        next_item = (
            db.query(ImageTaskBatchItem)
            .filter(ImageTaskBatchItem.batch_id == batch.id, ImageTaskBatchItem.status == 'pending')
            .order_by(ImageTaskBatchItem.sort_order.asc(), ImageTaskBatchItem.id.asc())
            .first()
        )
        if next_item is None:
            items = _load_items(db, batch.id)
            _recount_batch(batch, items)
            db.add(batch)
            db.commit()
            break

        try:
            size_info = inspect_image_size(next_item.size)
        except ValueError as exc:
            next_item.status = 'failed'
            next_item.error_message = str(exc)
            next_item.finished_at = _utcnow()
            db.add(next_item)
            db.commit()
            continue

        if next_item.model.lower() == 'gpt-image-2':
            quota = get_gpt_image_2_quota(db, current_user)
            remaining_count = int(quota['remaining_count'] or 0)
            if not quota['unlimited'] and remaining_count < next_item.n:
                next_item.status = 'failed'
                next_item.error_message = f'本月仅剩 {remaining_count} 张运营 AI 作图额度，请调整生成张数'
                next_item.finished_at = _utcnow()
                db.add(next_item)
                db.commit()
                continue

        batch.status = 'running'
        batch.started_at = batch.started_at or _utcnow()
        next_item.status = 'running'
        next_item.error_message = None
        next_item.started_at = _utcnow()
        next_item.finished_at = None
        db.add(batch)
        db.add(next_item)
        db.commit()

        try:
            job = generate_image_job(
                db,
                current_user,
                ImageJobCreate(
                    prompt=next_item.prompt,
                    images=json.loads(next_item.images_json or '[]'),
                    quality=next_item.quality,
                    size=next_item.size,
                    model=next_item.model,
                    flux_job_id=next_item.flux_job_id,
                    n=next_item.n,
                    folder_id=None,
                ),
            )
            next_item.status = 'completed'
            next_item.result_job_id = job.id
            next_item.finished_at = _utcnow()
        except HTTPException as exc:
            if exc.status_code == 499:
                next_item.status = 'cancelled'
                next_item.error_message = 'FLUX2 generation cancelled'
            else:
                next_item.status = 'failed'
                next_item.error_message = str(exc.detail)
            next_item.finished_at = _utcnow()
        except Exception as exc:
            next_item.status = 'failed'
            next_item.error_message = str(exc)
            next_item.finished_at = _utcnow()

        db.add(next_item)
        items = _load_items(db, batch.id)
        _recount_batch(batch, items)
        db.add(batch)
        db.commit()


@router.get('/batches', response_model=list[ImageTaskBatchResponse])
def list_batches(current_user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> list[ImageTaskBatchResponse]:
    batches = db.query(ImageTaskBatch).filter(ImageTaskBatch.created_by == current_user.id).order_by(ImageTaskBatch.created_at.desc()).all()
    responses: list[ImageTaskBatchResponse] = []
    for batch in batches:
        items = _load_items(db, batch.id)
        _sync_batch_state(db, batch, items)
        responses.append(_serialize_batch(db, batch, items))
    return responses


@router.post('/batches', response_model=ImageTaskBatchResponse, status_code=status.HTTP_201_CREATED)
def create_batch(payload: ImageTaskBatchCreate, current_user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> ImageTaskBatchResponse:
    batch = ImageTaskBatch(
        name=payload.name.strip(),
        status='draft',
        model=payload.model,
        default_quality=payload.default_quality,
        default_size=payload.default_size,
        created_by=current_user.id,
    )
    db.add(batch)
    db.commit()
    db.refresh(batch)
    _create_batch_items(db, batch, payload.items)
    db.commit()
    items = _load_items(db, batch.id)
    _sync_batch_state(db, batch, items)
    return _serialize_batch(db, batch, items)


@router.get('/batches/{batch_id}', response_model=ImageTaskBatchResponse)
def get_batch(batch_id: int, current_user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> ImageTaskBatchResponse:
    batch = _get_batch_or_404(db, batch_id, current_user.id)
    items = _load_items(db, batch.id)
    return _serialize_batch(db, batch, items)


@router.patch('/batches/{batch_id}', response_model=ImageTaskBatchResponse)
def update_batch(batch_id: int, payload: ImageTaskBatchUpdate, current_user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> ImageTaskBatchResponse:
    batch = _get_batch_or_404(db, batch_id, current_user.id)
    _ensure_can_edit(db, batch)
    batch.name = payload.name.strip()
    batch.model = payload.model
    batch.default_quality = payload.default_quality
    batch.default_size = payload.default_size
    db.add(batch)
    db.commit()

    db.query(ImageTaskBatchItem).filter(ImageTaskBatchItem.batch_id == batch.id).delete()
    db.commit()
    _create_batch_items(db, batch, payload.items)
    db.commit()
    items = _load_items(db, batch.id)
    _recount_batch(batch, items)
    db.add(batch)
    db.commit()
    db.refresh(batch)
    return _serialize_batch(db, batch, items)


@router.post('/batches/{batch_id}/control', response_model=ImageTaskBatchResponse)
def control_batch(batch_id: int, payload: ImageTaskBatchControl, current_user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> ImageTaskBatchResponse:
    batch = _get_batch_or_404(db, batch_id, current_user.id)
    action = payload.action
    items = _load_items(db, batch.id)

    if action == 'start':
        items = _load_items(db, batch.id)
        _recount_batch(batch, items)
        db.add(batch)
        db.commit()
        db.refresh(batch)
        if batch.status == 'queued' and not any(item.status == 'running' for item in items):
            batch.status = 'draft'
            db.add(batch)
            db.commit()
            db.refresh(batch)

        if batch.status not in {'draft', 'paused', 'failed', 'completed', 'cancelled'}:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=f'当前队列状态为 {batch.status}，不能开始执行')
        for item in items:
            if item.status == 'completed':
                continue
            item.status = 'pending'
            item.error_message = None
            item.result_job_id = None
            item.started_at = None
            item.finished_at = None
            if item.model.upper() == 'FLUX2' and item.auto_generated_flux_job_id:
                item.flux_job_id = str(uuid4())
            db.add(item)
        batch.status = 'queued'
        batch.finished_at = None
        db.add(batch)
        db.commit()
        _run_next_items(db, batch, current_user)
    elif action == 'pause':
        if batch.status not in {'queued', 'running'}:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=f'当前队列状态为 {batch.status}，不能暂停')
        batch.status = 'paused'
        db.add(batch)
        db.commit()
    elif action == 'resume':
        if batch.status != 'paused':
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=f'当前队列状态为 {batch.status}，不能继续')
        batch.status = 'queued'
        db.add(batch)
        db.commit()
        _run_next_items(db, batch, current_user)
    elif action == 'cancel':
        if batch.status not in {'queued', 'running', 'paused'}:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=f'当前队列状态为 {batch.status}，不能取消')
        for item in items:
            if item.status in {'pending', 'running'}:
                item.status = 'cancelled'
                item.finished_at = _utcnow()
                db.add(item)
        batch.status = 'cancelled'
        batch.finished_at = _utcnow()
        db.add(batch)
        db.commit()
    elif action == 'retry_failed':
        failed_items = [item for item in items if item.status == 'failed']
        if not failed_items:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail='当前队列没有可重试的失败任务')
        for item in failed_items:
            item.status = 'pending'
            item.error_message = None
            item.result_job_id = None
            item.started_at = None
            item.finished_at = None
            if item.model.upper() == 'FLUX2' and item.auto_generated_flux_job_id:
                item.flux_job_id = str(uuid4())
            db.add(item)
        batch.status = 'queued'
        batch.finished_at = None
        db.add(batch)
        db.commit()
        _run_next_items(db, batch, current_user)
    else:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='Unsupported action')

    batch = _get_batch_or_404(db, batch.id, current_user.id)
    return _serialize_batch(db, batch, _load_items(db, batch.id))


@router.delete('/batches/{batch_id}')
def delete_batch(batch_id: int, current_user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> dict:
    batch = _get_batch_or_404(db, batch_id, current_user.id)
    if batch.status in {'running', 'queued'}:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail='请先暂停或取消运行中的队列')
    db.query(ImageTaskBatchItem).filter(ImageTaskBatchItem.batch_id == batch.id).delete()
    db.delete(batch)
    db.commit()
    return {'ok': True}
