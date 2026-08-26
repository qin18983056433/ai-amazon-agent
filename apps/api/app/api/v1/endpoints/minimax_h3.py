from __future__ import annotations

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile, status

from app.api.deps import get_current_user
from app.integrations.image_upload import upload_image_bytes
from app.integrations.minimax_h3 import (
    MiniMaxH3Error,
    MiniMaxH3SubmissionError,
    MiniMaxH3TransientError,
    extract_result_url,
    get_task,
    submit_task,
)
from app.models.user import User
from app.schemas.minimax_h3 import (
    MiniMaxH3TaskCreate,
    MiniMaxH3TaskStatusResponse,
    MiniMaxH3TaskSubmitResponse,
    MiniMaxH3UploadResponse,
)


router = APIRouter(prefix='/video/minimax-h3', tags=['video', 'minimax-h3'])

MEDIA_RULES = {
    'image': ({'.jpg', '.jpeg', '.png', '.webp', '.heic', '.heif'}, 30 * 1024 * 1024),
    'video': ({'.mp4', '.mov'}, 50 * 1024 * 1024),
    'audio': ({'.wav', '.mp3'}, 15 * 1024 * 1024),
}


@router.post('/tasks', response_model=MiniMaxH3TaskSubmitResponse, status_code=status.HTTP_202_ACCEPTED)
def create_task(
    _: Annotated[User, Depends(get_current_user)],
    payload: MiniMaxH3TaskCreate,
) -> MiniMaxH3TaskSubmitResponse:
    try:
        task_id = submit_task(payload.to_upstream_input())
    except MiniMaxH3SubmissionError as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc
    except MiniMaxH3Error as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc
    return MiniMaxH3TaskSubmitResponse(task_id=task_id)


@router.get('/tasks/{task_id}', response_model=MiniMaxH3TaskStatusResponse)
def read_task(
    _: Annotated[User, Depends(get_current_user)],
    task_id: str,
) -> MiniMaxH3TaskStatusResponse:
    try:
        data = get_task(task_id)
    except MiniMaxH3TransientError as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)) from exc
    except MiniMaxH3Error as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc

    upstream_status = str(data.get('status') or '').strip().lower()
    normalized_status = upstream_status if upstream_status in {'completed', 'failed'} else 'processing'
    return MiniMaxH3TaskStatusResponse(
        task_id=task_id,
        status=normalized_status,
        outputs=data.get('outputs'),
        result_url=extract_result_url(data) if normalized_status == 'completed' else None,
        error=data.get('error') if normalized_status == 'failed' else None,
    )


@router.post('/upload', response_model=MiniMaxH3UploadResponse)
async def upload_media(
    _: Annotated[User, Depends(get_current_user)],
    media_type: Annotated[Literal['image', 'video', 'audio'], Form(...)],
    file: Annotated[UploadFile, File(...)],
) -> MiniMaxH3UploadResponse:
    filename = file.filename or f'reference-{media_type}'
    suffix = '.' + filename.rsplit('.', 1)[-1].lower() if '.' in filename else ''
    extensions, max_size = MEDIA_RULES[media_type]
    if suffix not in extensions:
        allowed = '、'.join(sorted(ext.lstrip('.') for ext in extensions))
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f'{media_type} 仅支持：{allowed}')

    content = await file.read(max_size + 1)
    if not content:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='上传文件为空')
    if len(content) > max_size:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail=f'{media_type} 文件超过大小限制',
        )
    try:
        url = upload_image_bytes(filename, content, file.content_type or 'application/octet-stream')
    except RuntimeError as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc
    return MiniMaxH3UploadResponse(url=url, name=filename, media_type=media_type)
