from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile, status
from jose import JWTError, jwt
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, get_db
from app.core.config import get_settings
from app.integrations.image_direct_upload import ImageDirectUploadError, create_direct_upload, verify_direct_upload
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
    ImageDirectUploadComplete,
    ImageDirectUploadCreate,
    ImageDirectUploadTicket,
)
from app.schemas.image_history import ImageHistoryCreate
from app.services.image_quota import consume_gpt_image_2_quota, ensure_gpt_image_2_quota

router = APIRouter(prefix='/image', tags=['image'])
DIRECT_UPLOAD_PURPOSE = 'cos-image-direct-upload'
DIRECT_UPLOAD_EXTENSIONS = {'.png', '.jpg', '.jpeg', '.webp', '.gif', '.bmp', '.svg'}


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


@router.post('/uploads/presign', response_model=ImageDirectUploadTicket)
def presign_reference_image(
    payload: ImageDirectUploadCreate,
    current_user: Annotated[User, Depends(get_current_user)],
) -> ImageDirectUploadTicket:
    settings = get_settings()
    if payload.size_bytes > settings.image_direct_upload_max_size_mb * 1024 * 1024:
        raise HTTPException(status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, detail=f'单张图片不能超过 {settings.image_direct_upload_max_size_mb}MB')
    suffix = Path(payload.filename).suffix.lower()
    if suffix not in DIRECT_UPLOAD_EXTENSIONS or not payload.content_type.startswith('image/'):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='仅支持 PNG、JPG、WEBP、GIF、BMP 或 SVG 图片')
    try:
        ticket = create_direct_upload(payload.filename, payload.content_type, payload.size_bytes)
    except ImageDirectUploadError as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)) from exc
    object_key = str(ticket.get('object_key') or '')
    upload_url = str(ticket.get('upload_url') or '')
    if not object_key or not upload_url:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail='图片存储服务未返回完整上传凭证')
    expires_at = datetime.now(timezone.utc) + timedelta(seconds=settings.image_direct_upload_ttl_seconds)
    token = jwt.encode({
        'sub': str(current_user.id),
        'purpose': DIRECT_UPLOAD_PURPOSE,
        'object_key': object_key,
        'filename': Path(payload.filename).name,
        'content_type': payload.content_type,
        'size_bytes': payload.size_bytes,
        'exp': expires_at,
    }, settings.secret_key, algorithm='HS256')
    return ImageDirectUploadTicket(
        upload_url=upload_url,
        upload_token=token,
        headers=ticket.get('headers') if isinstance(ticket.get('headers'), dict) else {'Content-Type': payload.content_type},
        expires_at=str(ticket.get('expires_at') or expires_at.isoformat()),
    )


@router.post('/uploads/complete', response_model=ImageUploadResponse)
def complete_reference_image(
    payload: ImageDirectUploadComplete,
    current_user: Annotated[User, Depends(get_current_user)],
) -> ImageUploadResponse:
    settings = get_settings()
    try:
        claims = jwt.decode(payload.upload_token, settings.secret_key, algorithms=['HS256'])
    except JWTError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='上传凭证无效或已过期') from exc
    if claims.get('purpose') != DIRECT_UPLOAD_PURPOSE or claims.get('sub') != str(current_user.id):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail='上传凭证不属于当前用户')
    try:
        verified = verify_direct_upload(
            str(claims['object_key']),
            str(claims['content_type']),
            int(claims['size_bytes']),
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='上传凭证内容无效') from exc
    except ImageDirectUploadError as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc
    public_url = str(verified.get('public_url') or '')
    if not public_url.startswith('http'):
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail='图片存储服务未返回公共地址')
    return ImageUploadResponse(url=public_url, name=str(claims.get('filename') or '') or None)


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
