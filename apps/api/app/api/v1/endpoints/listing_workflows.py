from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.db.session import get_db
from app.models.user import User
from app.schemas.listing_workflow import (
    ListingWorkflowCreateRequest,
    ListingWorkflowDetailResponse,
    ListingWorkflowSchema,
    ListingWorkflowStepSchema,
    RegenerateResponse,
    WorkflowHistoryItem,
    WorkflowHistoryResponse,
)
from app.services.listing_workflow_service import (
    create_workflow,
    delete_workflow,
    get_workflow,
    list_steps,
    list_user_workflows,
    reset_workflow,
    upsert_step,
)

router = APIRouter(prefix='/listing/workflows', tags=['listing-workflows'])


@router.post('', response_model=ListingWorkflowSchema)
def create_listing_workflow(
    body: ListingWorkflowCreateRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> ListingWorkflowSchema:
    workflow = create_workflow(db, current_user.id, body.model_dump())
    return ListingWorkflowSchema.model_validate(workflow)


@router.get('/{workflow_id}', response_model=ListingWorkflowDetailResponse)
def read_listing_workflow(
    workflow_id: int,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> ListingWorkflowDetailResponse:
    workflow = get_workflow(db, workflow_id, current_user.id)
    if workflow is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='Workflow not found')
    steps = list_steps(db, workflow_id)
    return ListingWorkflowDetailResponse(
        **ListingWorkflowSchema.model_validate(workflow).model_dump(),
        steps=[ListingWorkflowStepSchema.model_validate(step) for step in steps],
    )


@router.post('/{workflow_id}/steps/{step_name}', response_model=ListingWorkflowStepSchema)
def upsert_listing_workflow_step(
    workflow_id: int,
    step_name: str,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
    body: dict,
) -> ListingWorkflowStepSchema:
    workflow = get_workflow(db, workflow_id, current_user.id)
    if workflow is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='Workflow not found')
    step = upsert_step(
        db,
        workflow_id,
        step_name,
        status=body.get('status'),
        input_json=body.get('input_json'),
        output_json=body.get('output_json'),
        error_message=body.get('error_message'),
    )
    return ListingWorkflowStepSchema.model_validate(step)




@router.delete('/{workflow_id}')
def delete_listing_workflow(
    workflow_id: int,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> dict:
    ok = delete_workflow(db, workflow_id, current_user.id)
    if not ok:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='Workflow not found')
    return {'ok': True}


@router.post('/{workflow_id}/regenerate', response_model=RegenerateResponse)
def regenerate_workflow(
    workflow_id: int,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> RegenerateResponse:
    new_workflow = reset_workflow(db, workflow_id, current_user.id)
    return RegenerateResponse(new_workflow_id=new_workflow.id)


@router.get('', response_model=WorkflowHistoryResponse)
def list_workflow_history(
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
    page: int = Query(1, ge=1, description='页码'),
    page_size: int = Query(20, ge=1, le=100, description='每页条数'),
) -> WorkflowHistoryResponse:
    items, total = list_user_workflows(db, current_user.id, page, page_size)
    return WorkflowHistoryResponse(
        total=total,
        page=page,
        page_size=page_size,
        items=[WorkflowHistoryItem(**item) for item in items],
    )
