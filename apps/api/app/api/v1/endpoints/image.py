from typing import Annotated

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile, status
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, get_db
from app.integrations.image_agent import call_image_agent
from app.integrations.image_upload import upload_image_bytes, upload_image_from_url
from app.models.image_history import ImageHistory
from app.models.image_template import ImageTemplate
from app.models.user import User
from app.schemas.image_agent import (
    ImageBatchUploadResponse,
    ImageGenerateResponse,
    ImageUploadResponse,
    ImageTemplateCreate,
    ImageTemplateResponse,
)
from app.schemas.image_history import ImageHistoryCreate
from app.services.image_quota import consume_gpt_image_2_quota, ensure_gpt_image_2_quota

router = APIRouter(prefix='/image', tags=['image'])


@router.post('/generate', response_model=ImageGenerateResponse)
async def generate_image_prompt(
    current_user: Annotated[User, Depends(get_current_user)],
    prompt: str = Form(...),
    style_hint: str | None = Form(default=None),
    file: UploadFile | None = File(default=None),
    db: Session = Depends(get_db),
) -> ImageGenerateResponse:
    try:
        ensure_gpt_image_2_quota(db, current_user, 1)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    reference_image_url = None
    if file is not None:
        content = await file.read()
        if content:
            try:
                reference_image_url = upload_image_bytes(file.filename or 'reference.png', content, file.content_type or 'image/png')
            except RuntimeError as exc:
                raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc

    try:
        reply_text = call_image_agent(prompt, reference_image_url=reference_image_url, style_hint=style_hint)
    except RuntimeError as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc

    reply = reply_text
    provider = 'image-agent'
    image_urls: list[str] = []
    try:
        parsed = __import__('json').loads(reply_text)
        if isinstance(parsed, dict):
            provider = str(parsed.get('model') or parsed.get('provider') or provider)
            reply = str(parsed.get('answer') or reply_text)
            if isinstance(parsed.get('image_urls'), list):
                image_urls = [str(item) for item in parsed.get('image_urls') if str(item)]
    except Exception:
        pass

    persisted_reply = reply
    cos_image_url = None
    candidate = image_urls[0] if image_urls else None
    if not candidate and isinstance(reply, str):
        for marker in ('https://', 'http://'):
            idx = reply.find(marker)
            if idx != -1:
                candidate = reply[idx:].split()[0].strip('\"\'`,)')
                break
    if candidate and any(candidate.lower().endswith(ext) for ext in ('.png', '.jpg', '.jpeg', '.webp', '.gif')):
        try:
            cos_image_url = upload_image_from_url(candidate, f'image-result-{current_user.id}-{int(__import__("time").time())}.png')
            persisted_reply = reply.replace(candidate, cos_image_url)
        except RuntimeError:
            cos_image_url = None

    history_item = ImageHistory(
        title=prompt[:60],
        prompt=prompt,
        style_hint=style_hint,
        reply=persisted_reply,
        reference_image_url=cos_image_url or reference_image_url,
        summary=(prompt[:60] + ('…' if len(prompt) > 60 else '')),
        created_by=current_user.id,
    )
    db.add(history_item)
    generated_count = len(image_urls) if image_urls else (1 if candidate else 0)
    consume_gpt_image_2_quota(db, current_user, generated_count)
    db.commit()

    return ImageGenerateResponse(
        prompt=prompt,
        reply=persisted_reply,
        reference_image_url=cos_image_url or reference_image_url,
        provider=provider,
    )


@router.post('/upload', response_model=ImageBatchUploadResponse)
async def upload_reference_image(
    _: Annotated[User, Depends(get_current_user)],
    files: list[UploadFile] | None = File(default=None),
    file: UploadFile | None = File(default=None),
) -> ImageBatchUploadResponse:
    upload_files: list[UploadFile] = []
    if files:
        upload_files.extend(files)
    if file is not None:
        upload_files.append(file)

    if not upload_files:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='上传文件为空')
    if len(upload_files) > 5:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='最多只能上传 5 张图片')

    items: list[ImageUploadResponse] = []
    for upload_file in upload_files:
        content = await upload_file.read()
        if not content:
            continue
        try:
            url = upload_image_bytes(upload_file.filename or 'reference.png', content, upload_file.content_type or 'image/png')
        except RuntimeError as exc:
            raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc
        items.append(ImageUploadResponse(url=url, name=upload_file.filename))

    if not items:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='上传文件为空')

    return ImageBatchUploadResponse(items=items)


@router.post('/templates', response_model=ImageTemplateResponse)
def create_template(
    current_user: Annotated[User, Depends(get_current_user)],
    payload: ImageTemplateCreate,
    db: Session = Depends(get_db),
) -> ImageTemplateResponse:
    template = ImageTemplate(**payload.model_dump(), created_by=current_user.id)
    db.add(template)
    db.commit()
    db.refresh(template)
    return ImageTemplateResponse.model_validate(template)


@router.get('/templates', response_model=list[ImageTemplateResponse])
def list_templates(
    current_user: Annotated[User, Depends(get_current_user)],
    db: Session = Depends(get_db),
) -> list[ImageTemplateResponse]:
    query = db.query(ImageTemplate)
    if not current_user.is_superuser:
        query = query.filter(ImageTemplate.created_by == current_user.id)
    items = query.order_by(ImageTemplate.created_at.desc()).all()
    return [ImageTemplateResponse.model_validate(item) for item in items]
