from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, get_db
from app.models.image_template import ImageTemplate
from app.models.user import User
from app.models.video_generation import PromptTemplate
from app.schemas.template_management import (
    ImageReferenceTemplateCreate,
    ImageReferenceTemplateResponse,
    ImageReferenceTemplateUpdate,
    PromptTemplateCreate,
    PromptTemplateResponse,
    PromptTemplateUpdate,
)

router = APIRouter(prefix='/template-management', tags=['template-management'])


def _prompt_template_response(item: PromptTemplate) -> PromptTemplateResponse:
    return PromptTemplateResponse(
        id=item.id,
        name=item.name,
        workflow_type=item.workflow_type,
        template_type=item.template_type,
        content=item.content,
        description=item.description,
        tags=item.tags,
        created_at=item.created_at.isoformat() if item.created_at else '',
        updated_at=item.updated_at.isoformat() if item.updated_at else '',
    )


def _image_template_response(item: ImageTemplate) -> ImageReferenceTemplateResponse:
    return ImageReferenceTemplateResponse(
        id=item.id,
        name=item.name,
        workflow_type=item.workflow_type,
        template_type=item.template_type,
        content=item.content,
        description=item.description,
        tags=item.tags,
        created_at=item.created_at.isoformat() if item.created_at else '',
        updated_at=item.updated_at.isoformat() if item.updated_at else '',
    )


@router.get('/prompt-templates', response_model=list[PromptTemplateResponse])
def list_prompt_templates(current_user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> list[PromptTemplateResponse]:
    items = (
        db.query(PromptTemplate)
        .filter(PromptTemplate.created_by == current_user.id, PromptTemplate.workflow_type == 'text_to_image')
        .order_by(PromptTemplate.updated_at.desc())
        .all()
    )
    return [_prompt_template_response(item) for item in items]


@router.post('/prompt-templates', response_model=PromptTemplateResponse, status_code=status.HTTP_201_CREATED)
def create_prompt_template(payload: PromptTemplateCreate, current_user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> PromptTemplateResponse:
    item = PromptTemplate(
        name=payload.name.strip(),
        workflow_type='text_to_image',
        template_type=payload.template_type,
        content=payload.content,
        description=payload.description,
        tags=payload.tags,
        created_by=current_user.id,
    )
    db.add(item)
    db.commit()
    db.refresh(item)
    return _prompt_template_response(item)


@router.patch('/prompt-templates/{template_id}', response_model=PromptTemplateResponse)
def update_prompt_template(template_id: int, payload: PromptTemplateUpdate, current_user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> PromptTemplateResponse:
    item = db.query(PromptTemplate).filter(PromptTemplate.id == template_id, PromptTemplate.created_by == current_user.id).first()
    if item is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='Prompt template not found')
    item.name = payload.name.strip()
    item.content = payload.content
    item.description = payload.description
    item.tags = payload.tags
    db.add(item)
    db.commit()
    db.refresh(item)
    return _prompt_template_response(item)


@router.delete('/prompt-templates/{template_id}', response_model=PromptTemplateResponse)
def delete_prompt_template(template_id: int, current_user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> PromptTemplateResponse:
    item = db.query(PromptTemplate).filter(PromptTemplate.id == template_id, PromptTemplate.created_by == current_user.id).first()
    if item is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='Prompt template not found')
    snapshot = _prompt_template_response(item)
    db.delete(item)
    db.commit()
    return snapshot


@router.get('/image-templates', response_model=list[ImageReferenceTemplateResponse])
def list_image_templates(current_user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> list[ImageReferenceTemplateResponse]:
    items = (
        db.query(ImageTemplate)
        .filter(ImageTemplate.created_by == current_user.id, ImageTemplate.workflow_type == 'text_to_image')
        .order_by(ImageTemplate.updated_at.desc())
        .all()
    )
    return [_image_template_response(item) for item in items]


@router.post('/image-templates', response_model=ImageReferenceTemplateResponse, status_code=status.HTTP_201_CREATED)
def create_image_template(payload: ImageReferenceTemplateCreate, current_user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> ImageReferenceTemplateResponse:
    item = ImageTemplate(
        name=payload.name.strip(),
        workflow_type='text_to_image',
        template_type=payload.template_type,
        content=payload.content,
        description=payload.description,
        tags=payload.tags,
        created_by=current_user.id,
    )
    db.add(item)
    db.commit()
    db.refresh(item)
    return _image_template_response(item)


@router.patch('/image-templates/{template_id}', response_model=ImageReferenceTemplateResponse)
def update_image_template(template_id: int, payload: ImageReferenceTemplateUpdate, current_user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> ImageReferenceTemplateResponse:
    item = db.query(ImageTemplate).filter(ImageTemplate.id == template_id, ImageTemplate.created_by == current_user.id).first()
    if item is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='Image template not found')
    item.name = payload.name.strip()
    item.content = payload.content
    item.description = payload.description
    item.tags = payload.tags
    db.add(item)
    db.commit()
    db.refresh(item)
    return _image_template_response(item)


@router.delete('/image-templates/{template_id}', response_model=ImageReferenceTemplateResponse)
def delete_image_template(template_id: int, current_user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> ImageReferenceTemplateResponse:
    item = db.query(ImageTemplate).filter(ImageTemplate.id == template_id, ImageTemplate.created_by == current_user.id).first()
    if item is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='Image template not found')
    snapshot = _image_template_response(item)
    db.delete(item)
    db.commit()
    return snapshot
