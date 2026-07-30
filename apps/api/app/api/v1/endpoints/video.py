from __future__ import annotations

from datetime import datetime, timezone
import time
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Response, status
from fastapi.responses import RedirectResponse
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, get_db
from app.integrations.comfyui import ComfyUIError, build_workflow, fetch_history, submit_workflow
from app.models.video_generation import PromptTemplate, VideoGenerationJob
from app.models.user import User
from app.schemas.video_generation import (
    PromptTemplateCreate,
    PromptTemplateResponse,
    VideoGenerationHistoryResponse,
    VideoGenerationRequest,
    VideoGenerationResponse,
    VideoHistoryDeleteResponse,
)

router = APIRouter(prefix='/video', tags=['video'])

VIDEO_WORKFLOW_TYPES = (
    'text_to_video',
    'image_to_video',
    'start_end_frame_video',
    'image_audio_video',
)
VIDEO_TEMPLATE_TYPES = ('video',)


def _extract_result_url(history_payload: dict) -> str | None:
    def walk(value: object) -> str | None:
        if isinstance(value, str) and value:
            if value.startswith('http://') or value.startswith('https://'):
                return value
            return None
        if isinstance(value, list):
            for item in value:
                found = walk(item)
                if found:
                    return found
        if isinstance(value, dict):
            if 'filename' in value:
                filename = str(value.get('filename') or '').strip()
                subfolder = str(value.get('subfolder') or '').strip()
                type_name = str(value.get('type') or 'output').strip() or 'output'
                if filename:
                    from urllib.parse import urlencode
                    from app.core.config import get_settings
                    query = urlencode({'filename': filename, 'type': type_name, 'subfolder': subfolder})
                    return f"{get_settings().comfyui_base_url.rstrip('/')}/view?{query}"
            for nested_key in ('outputs', 'images', 'videos', 'image', 'video', 'files'):
                if nested_key in value:
                    found = walk(value.get(nested_key))
                    if found:
                        return found
            for key in ('result_url', 'url', 'output_path', 'fullpath'):
                if key in value:
                    found = walk(value.get(key))
                    if found:
                        return found
            for nested_value in value.values():
                found = walk(nested_value)
                if found:
                    return found
        return None

    return walk(history_payload)


def _poll_video_result(prompt_id: str) -> tuple[str | None, dict | None]:
    deadline = time.monotonic() + 180
    while time.monotonic() < deadline:
        history_payload = fetch_history(prompt_id)
        result_url = _extract_result_url(history_payload)
        if result_url:
            return result_url, history_payload
        time.sleep(3)
    return None, None


@router.post('/generate', response_model=VideoGenerationResponse)
def generate_video(
    current_user: Annotated[User, Depends(get_current_user)],
    payload: VideoGenerationRequest,
    db: Session = Depends(get_db),
) -> VideoGenerationResponse:
    job = VideoGenerationJob(
        workflow_type=payload.workflow_type,
        prompt=payload.prompt,
        status='pending',
        input_params=payload.model_dump(),
        created_by=current_user.id,
    )
    db.add(job)
    db.commit()
    db.refresh(job)

    prompt_id: str | None = None
    try:
        workflow = build_workflow(payload.workflow_type, payload.model_dump())
        response = submit_workflow(workflow)
        job.status = 'running'
        job.raw_response = response
        if isinstance(response, dict):
            prompt_id = str(response.get('prompt_id') or response.get('id') or response.get('number') or job.id)
            job.output_path = response.get('output_path') if isinstance(response.get('output_path'), str) else None
            job.result_url = response.get('result_url') if isinstance(response.get('result_url'), str) else None
        db.add(job)
        db.commit()
        db.refresh(job)

        if not job.result_url and prompt_id:
            result_url, history_payload = _poll_video_result(prompt_id)
            if result_url:
                job.result_url = result_url
                job.status = 'success'
                job.finished_at = datetime.now(timezone.utc)
                job.raw_response = history_payload
                db.add(job)
                db.commit()
                db.refresh(job)
            else:
                raise HTTPException(status_code=status.HTTP_504_GATEWAY_TIMEOUT, detail='??????????????')
    except ComfyUIError as exc:
        job.status = 'failed'
        job.raw_response = {'error': str(exc)}
        job.finished_at = datetime.now(timezone.utc)
        db.add(job)
        db.commit()
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc

    return VideoGenerationResponse(
        workflow_type=payload.workflow_type,
        prompt_id=job.id,
        job_id=str(job.id),
        status=job.status,  # type: ignore[arg-type]
        output_path=job.output_path,
        result_url=job.result_url,
        download_url=f'/api/v1/video/download/{job.id}',
        raw_response=job.raw_response,
    )


@router.post('/templates', response_model=PromptTemplateResponse)
def create_template(
    current_user: Annotated[User, Depends(get_current_user)],
    payload: PromptTemplateCreate,
    db: Session = Depends(get_db),
) -> PromptTemplateResponse:
    template = PromptTemplate(**payload.model_dump(), created_by=current_user.id)
    db.add(template)
    db.commit()
    db.refresh(template)
    return PromptTemplateResponse.model_validate(template)


@router.get('/templates', response_model=list[PromptTemplateResponse])
def list_templates(
    current_user: Annotated[User, Depends(get_current_user)],
    db: Session = Depends(get_db),
) -> list[PromptTemplateResponse]:
    query = db.query(PromptTemplate).filter(
        PromptTemplate.workflow_type.in_(VIDEO_WORKFLOW_TYPES),
        PromptTemplate.template_type.in_(VIDEO_TEMPLATE_TYPES),
    )
    if not current_user.is_superuser:
        query = query.filter(PromptTemplate.created_by == current_user.id)
    items = query.order_by(PromptTemplate.created_at.desc()).all()
    return [PromptTemplateResponse.model_validate(item) for item in items]


@router.delete('/templates/{template_id}', response_model=PromptTemplateResponse)
def delete_template(
    current_user: Annotated[User, Depends(get_current_user)],
    template_id: int,
    db: Session = Depends(get_db),
) -> PromptTemplateResponse:
    item = db.get(PromptTemplate, template_id)
    if item is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='模板不存在')
    if not current_user.is_superuser and item.created_by != current_user.id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail='无权删除该模板')
    response = PromptTemplateResponse.model_validate(item)
    db.delete(item)
    db.commit()
    return response


@router.get('/history', response_model=list[VideoGenerationHistoryResponse])
def list_history(
    current_user: Annotated[User, Depends(get_current_user)],
    db: Session = Depends(get_db),
) -> list[VideoGenerationHistoryResponse]:
    query = db.query(VideoGenerationJob)
    if not current_user.is_superuser:
        query = query.filter(VideoGenerationJob.created_by == current_user.id)
    items = query.order_by(VideoGenerationJob.created_at.desc()).limit(50).all()
    return [VideoGenerationHistoryResponse.model_validate(item) for item in items]


@router.get('/download/{history_id}')
def download_video(
    current_user: Annotated[User, Depends(get_current_user)],
    history_id: int,
    db: Session = Depends(get_db),
) -> RedirectResponse:
    item = db.get(VideoGenerationJob, history_id)
    if item is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='?????')
    if not current_user.is_superuser and item.created_by != current_user.id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail='???????')
    if not item.result_url:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='???????')
    return RedirectResponse(url=item.result_url)


@router.delete('/history/{history_id}', response_model=VideoHistoryDeleteResponse)
def delete_history(
    current_user: Annotated[User, Depends(get_current_user)],
    history_id: int,
    db: Session = Depends(get_db),
) -> VideoHistoryDeleteResponse:
    item = db.get(VideoGenerationJob, history_id)
    if item is None:
        return VideoHistoryDeleteResponse(success=True, id=history_id)
    if not current_user.is_superuser and item.created_by != current_user.id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail='???????')
    db.delete(item)
    db.commit()
    return VideoHistoryDeleteResponse(success=True, id=history_id)
