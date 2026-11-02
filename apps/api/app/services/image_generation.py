from __future__ import annotations

import json
import os
import re
import shutil
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse

from fastapi import HTTPException, status
from sqlalchemy.orm import Session

import time
import requests

from app.core.config import get_settings
from app.integrations.image_agent import ImageAgentCompletedOutputError, ImageAgentPollingError, ImageAgentSubmissionError, call_flux2_agent, call_image_agent
from app.integrations.image_upload import upload_image_bytes, upload_image_from_url
from app.models.image_workspace import ImageJob
from app.models.user import User
from app.schemas.image_workspace import ImageJobCreate, ImageJobResponse
from app.services.image_quota import consume_gpt_image_2_quota, ensure_gpt_image_2_quota
from app.services.image_editing import (
    ImageEditOutputError,
    ImageEditValidationError,
    ValidatedImageEdit,
    composite_generated_output,
    download_generated_output,
    validate_generated_output_bytes,
    validate_image_edit_urls,
)
from app.services.image_size import inspect_image_size


def build_image_job_response(job: ImageJob, folder_name: str | None = None) -> ImageJobResponse:
    return ImageJobResponse(
        id=job.id,
        prompt=job.prompt,
        quality=job.quality,
        size=job.size,
        n=job.n,
        input_images=json.loads(job.input_images_json or '[]'),
        operation=job.operation,
        mask=job.mask_image_url,
        output_images=json.loads(job.output_images_json or '[]'),
        model_requested=job.model_requested,
        model_used=job.model_used,
        fallback_used=job.fallback_used,
        storage_persisted=job.storage_persisted,
        storage_retry_count=job.storage_retry_count,
        storage_error_message=job.storage_error_message,
        nas_archived=job.nas_archived,
        nas_archive_status=job.nas_archive_status,
        nas_archive_path=job.nas_archive_path,
        nas_archive_error=job.nas_archive_error,
        nas_archive_retry_count=job.nas_archive_retry_count,
        status=job.status,
        error_message=job.error_message,
        folder_id=job.folder_id,
        folder_name=folder_name,
        created_at=job.created_at.isoformat() if job.created_at else '',
        updated_at=job.updated_at.isoformat() if job.updated_at else '',
    )


MAX_STORAGE_RETRIES = 3


def _sanitize_path_part(value: str) -> str:
    sanitized = re.sub(r'[\\/:*?"<>|]+', '_', value.strip())
    return sanitized or 'unknown'


def _download_binary(url: str, timeout_seconds: int) -> bytes:
    response = requests.get(url, timeout=timeout_seconds)
    response.raise_for_status()
    return response.content


def _guess_suffix_from_url(url: str, default: str = '.png') -> str:
    parsed = urlparse(url)
    suffix = Path(parsed.path).suffix.lower()
    return suffix if suffix else default


def _archive_image_job_to_nas(job: ImageJob, user: User) -> tuple[bool, str, str | None, int]:
    settings = get_settings()
    if not settings.nas_archive_enabled:
        return False, 'disabled', None, 0

    root_path = Path(settings.nas_archive_root_path)
    username_dir = _sanitize_path_part(user.username)
    month_dir = (job.created_at or datetime.now()).strftime('%Y-%m')
    archive_dir = root_path / username_dir / month_dir / f"job-{job.id}"
    input_dir = archive_dir / 'input'
    output_dir = archive_dir / 'output'

    retry_count = 0
    try:
        input_dir.mkdir(parents=True, exist_ok=True)
        output_dir.mkdir(parents=True, exist_ok=True)

        input_images = json.loads(job.input_images_json or '[]')
        output_images = json.loads(job.output_images_json or '[]')

        metadata = {
            'job_id': job.id,
            'user_id': user.id,
            'username': user.username,
            'prompt': job.prompt,
            'quality': job.quality,
            'size': job.size,
            'n': job.n,
            'model_requested': job.model_requested,
            'model_used': job.model_used,
            'fallback_used': job.fallback_used,
            'storage_persisted': job.storage_persisted,
            'storage_retry_count': job.storage_retry_count,
            'storage_error_message': job.storage_error_message,
            'input_images': input_images,
            'operation': job.operation,
            'mask_image_url': job.mask_image_url,
            'output_images': output_images,
            'created_at': job.created_at.isoformat() if job.created_at else None,
            'updated_at': job.updated_at.isoformat() if job.updated_at else None,
        }
        (archive_dir / 'metadata.json').write_text(json.dumps(metadata, ensure_ascii=False, indent=2), encoding='utf-8')
        (archive_dir / 'prompt.txt').write_text(job.prompt, encoding='utf-8')

        for index, image_url in enumerate(input_images, start=1):
            try:
                payload = _download_binary(image_url, settings.nas_archive_timeout_seconds)
                retry_count += 0
                (input_dir / f'ref-{index}{_guess_suffix_from_url(image_url)}').write_bytes(payload)
            except Exception:
                continue

        if job.mask_image_url:
            try:
                mask_payload = _download_binary(job.mask_image_url, settings.nas_archive_timeout_seconds)
                (input_dir / f'mask{_guess_suffix_from_url(job.mask_image_url)}').write_bytes(mask_payload)
            except Exception:
                # Archiving is best-effort and must not turn an already completed
                # paid image edit into a failed generation job.
                pass

        for index, image_url in enumerate(output_images, start=1):
            payload = _download_binary(image_url, settings.nas_archive_timeout_seconds)
            (output_dir / f'image-{index}{_guess_suffix_from_url(image_url)}').write_bytes(payload)

        return True, 'success', str(archive_dir), retry_count
    except Exception as exc:
        return False, 'failed', str(exc), retry_count


def _persist_images_with_retry(output_images: list[str], user_id: int) -> tuple[list[str], bool, int, str | None]:
    persisted_output_images: list[str] = []
    storage_persisted = True
    storage_retry_count = 0
    storage_error_message: str | None = None

    for index, url in enumerate(output_images, start=1):
        uploaded_url: str | None = None
        last_error: str | None = None
        for attempt in range(1, MAX_STORAGE_RETRIES + 1):
            try:
                uploaded_url = upload_image_from_url(url, f'image-workspace-{user_id}-{index}.png')
                storage_retry_count += attempt - 1
                break
            except RuntimeError as exc:
                last_error = str(exc)
                if attempt < MAX_STORAGE_RETRIES:
                    time.sleep(0.6 * attempt)
                continue

        if uploaded_url is not None:
            persisted_output_images.append(uploaded_url)
            continue

        storage_persisted = False
        storage_retry_count += MAX_STORAGE_RETRIES
        storage_error_message = last_error or 'COS 持久化失败'
        persisted_output_images.append(url)

    return persisted_output_images, storage_persisted, storage_retry_count, storage_error_message


def _persist_edited_images_with_retry(
    output_images: list[str],
    user_id: int,
    edit: ValidatedImageEdit,
    operation: str = 'inpaint',
) -> tuple[list[str], bool, int, str | None]:
    settings = get_settings()
    persisted_output_images: list[str] = []
    storage_retry_count = 0

    for index, url in enumerate(output_images, start=1):
        try:
            generated_bytes = download_generated_output(url, settings.image_upload_timeout_seconds)
            if operation == 'outpaint':
                extension, content_type = validate_generated_output_bytes(generated_bytes, edit)
                persisted_bytes = generated_bytes
            else:
                extension, content_type = 'png', 'image/png'
                persisted_bytes = composite_generated_output(generated_bytes, edit)
        except ImageEditOutputError as exc:
            return persisted_output_images, False, storage_retry_count, f'编辑结果校验失败：{exc}'

        uploaded_url: str | None = None
        last_error: str | None = None
        for attempt in range(1, MAX_STORAGE_RETRIES + 1):
            try:
                uploaded_url = upload_image_bytes(
                    f'image-edit-{user_id}-{index}.{extension}',
                    persisted_bytes,
                    content_type,
                )
                storage_retry_count += attempt - 1
                break
            except RuntimeError as exc:
                last_error = str(exc)
                if attempt < MAX_STORAGE_RETRIES:
                    time.sleep(0.6 * attempt)

        if uploaded_url is None:
            return (
                persisted_output_images,
                False,
                storage_retry_count + MAX_STORAGE_RETRIES,
                last_error or '编辑结果 COS 持久化失败',
            )
        persisted_output_images.append(uploaded_url)

    return persisted_output_images, True, storage_retry_count, None


def generate_image_job(
    db: Session,
    current_user: User,
    payload: ImageJobCreate,
    *,
    existing_job: ImageJob | None = None,
) -> ImageJob:
    reference_image_url = payload.images[0] if payload.images else None
    selected_model = (payload.model or 'gpt-image-2').strip() or 'gpt-image-2'
    try:
        size_info = inspect_image_size(payload.size)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc
    normalized_size = size_info.normalized
    validated_edit: ValidatedImageEdit | None = None
    if payload.operation != 'generate':
        if selected_model.lower() != 'gpt-image-2':
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail='扩图和局部修改仅支持 gpt-image-2 模型',
            )
        if not size_info.gpt_image_2_compatible:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f'gpt-image-2 不支持该尺寸：{size_info.incompatibility_reason}',
            )
        if size_info.width is None or size_info.height is None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail='扩图和局部修改必须提供明确的宽x高尺寸，不能使用 auto',
            )
        settings = get_settings()
        try:
            validated_edit = validate_image_edit_urls(
                payload.images[0],
                str(payload.mask),
                settings.image_upload_timeout_seconds,
            )
        except ImageEditValidationError as exc:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc
        if (validated_edit.width, validated_edit.height) != (size_info.width, size_info.height):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=(
                    f'编辑尺寸必须与源图和 Mask 一致；请求为 {size_info.width}x{size_info.height}，'
                    f'实际为 {validated_edit.width}x{validated_edit.height}'
                ),
            )
    if selected_model.lower() == 'gpt-image-2':
        try:
            ensure_gpt_image_2_quota(db, current_user, payload.n)
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    try:
        if selected_model.upper() == 'FLUX2':
            raw = call_flux2_agent(
                payload.prompt,
                n=payload.n,
                size=normalized_size,
                image_url=reference_image_url,
                job_id=payload.flux_job_id,
            )
        else:
            raw = call_image_agent(
                payload.prompt,
                reference_image_url=reference_image_url,
                style_hint=None,
                n=payload.n,
                quality=payload.quality,
                size=normalized_size,
                operation=payload.operation,
                mask_url=payload.mask,
            )
        parsed = json.loads(raw)
    except ImageAgentSubmissionError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail='图像任务提交时连接中断，无法确认上游是否已接收。为避免重复生成，系统没有自动重试，请稍后再试。',
        ) from exc
    except ImageAgentPollingError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f'图像任务已提交，但上游状态查询连续中断。系统没有重复提交兜底模型，请稍后再试。任务信息：{exc}',
        ) from exc
    except ImageAgentCompletedOutputError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=(
                '主模型任务已经成功完成，但系统未能解析返回图片地址。'
                '为避免重复计费，系统没有请求兜底模型。'
                f'任务信息：{exc}'
            ),
        ) from exc
    except Exception as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc

    if parsed.get('cancelled'):
        raise HTTPException(status_code=499, detail='FLUX2 generation cancelled')

    output_images = [str(item) for item in parsed.get('image_urls', []) if str(item)]
    generated_output_count = len(output_images)
    if validated_edit is not None:
        output_images, storage_persisted, storage_retry_count, storage_error_message = _persist_edited_images_with_retry(
            output_images,
            current_user.id,
            validated_edit,
            payload.operation,
        )
    else:
        output_images, storage_persisted, storage_retry_count, storage_error_message = _persist_images_with_retry(output_images, current_user.id)

    model_used = str(parsed.get('model') or selected_model)
    if payload.operation != 'generate' and model_used.lower() != 'gpt-image-2':
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f'图片编辑上游返回了非 gpt-image-2 模型：{model_used}',
        )
    fallback_used = model_used == 'gpt-image-2-dev'
    task_id_primary = str(parsed.get('task_id_primary') or parsed.get('flux_job_id') or '') or None
    task_id_fallback = str(parsed.get('task_id_fallback') or '') or None
    if generated_output_count and selected_model.lower() == 'gpt-image-2':
        # Quota follows the upstream images that were actually generated. A
        # later safety-composite/storage failure must not make a paid request
        # invisible to quota accounting.
        consume_gpt_image_2_quota(db, current_user, generated_output_count)

    job = existing_job or ImageJob(created_by=current_user.id)
    job.prompt = payload.prompt
    job.quality = payload.quality
    job.size = normalized_size
    job.n = payload.n
    job.input_images_json = json.dumps(payload.images, ensure_ascii=False)
    job.operation = payload.operation
    job.mask_image_url = payload.mask
    job.output_images_json = json.dumps(output_images, ensure_ascii=False)
    job.model_requested = selected_model
    job.model_used = model_used
    job.fallback_used = fallback_used
    job.storage_persisted = storage_persisted
    job.storage_retry_count = storage_retry_count
    job.storage_error_message = storage_error_message
    job.nas_archived = False
    job.nas_archive_status = 'pending'
    job.nas_archive_retry_count = 0
    job.status = 'completed' if output_images else 'failed'
    job.task_id_primary = task_id_primary or job.task_id_primary
    job.task_id_fallback = task_id_fallback
    job.error_message = '' if output_images else str(storage_error_message or parsed.get('error') or 'No images returned')
    job.folder_id = payload.folder_id
    db.add(job)
    db.commit()
    db.refresh(job)

    if output_images:
        archived, archive_status, archive_detail, archive_retry_count = _archive_image_job_to_nas(job, current_user)
        job.nas_archived = archived
        job.nas_archive_status = archive_status
        job.nas_archive_retry_count = archive_retry_count
        if archived:
            job.nas_archive_path = archive_detail
            job.nas_archive_error = None
        else:
            job.nas_archive_path = None
            job.nas_archive_error = archive_detail
        db.add(job)
        db.commit()
        db.refresh(job)

    return job
