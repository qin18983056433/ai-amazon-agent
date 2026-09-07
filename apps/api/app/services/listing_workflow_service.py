from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from sqlalchemy.orm import Session

from fastapi import HTTPException, status

from app.models.listing_workflow import ListingWorkflow, ListingWorkflowStep

STEP_ORDER = ['basic', 'review', 'rufus', 'keywords', 'market', 'listing']


def _now() -> datetime:
    return datetime.now(timezone.utc)


def create_workflow(db: Session, user_id: int, payload: dict[str, Any]) -> ListingWorkflow:
    workflow = ListingWorkflow(
        user_id=user_id,
        created_by=user_id,
        status='draft',
        current_step=payload.get('active_panel') or 'basic',
        product_name=payload.get('product_name'),
        asin=payload.get('asin'),
        market=payload.get('market') or 'US',
        brand=payload.get('brand'),
        category=payload.get('category'),
        material=payload.get('material'),
        dimensions=payload.get('dimensions'),
        features_text=payload.get('features_text'),
        scenes_text=payload.get('scenes_text'),
        competitor_asins=payload.get('competitor_asins') or [],
        review_file_meta=payload.get('review_file_meta'),
        keyword_file_meta=payload.get('keyword_file_meta'),
        active_panel=payload.get('active_panel'),
    )
    db.add(workflow)
    db.commit()
    db.refresh(workflow)
    return workflow


def get_workflow(db: Session, workflow_id: int, user_id: int) -> ListingWorkflow | None:
    return db.query(ListingWorkflow).filter(ListingWorkflow.id == workflow_id, ListingWorkflow.user_id == user_id).first()


def get_or_create_step(db: Session, workflow_id: int, step_name: str) -> ListingWorkflowStep:
    step = db.query(ListingWorkflowStep).filter(ListingWorkflowStep.workflow_id == workflow_id, ListingWorkflowStep.step_name == step_name).first()
    if step:
        return step
    step = ListingWorkflowStep(workflow_id=workflow_id, step_name=step_name, status='pending')
    db.add(step)
    db.commit()
    db.refresh(step)
    return step


def upsert_step(
    db: Session,
    workflow_id: int,
    step_name: str,
    *,
    status: str | None = None,
    input_json: dict[str, Any] | None = None,
    output_json: dict[str, Any] | None = None,
    error_message: str | None = None,
) -> ListingWorkflowStep:
    step = get_or_create_step(db, workflow_id, step_name)
    if status is not None:
        step.status = status
    if input_json is not None:
        step.input_json = input_json
    if output_json is not None:
        step.output_json = output_json
    step.error_message = error_message
    if status == 'running' and step.started_at is None:
        step.started_at = _now()
    if status in {'success', 'failed'}:
        step.finished_at = _now()
    db.add(step)
    workflow = db.query(ListingWorkflow).filter(ListingWorkflow.id == workflow_id).first()
    if workflow is not None:
        workflow.current_step = step_name
        workflow.active_panel = step_name
        if status == 'success' and step_name == 'listing':
            workflow.status = 'completed'
        elif status in {'running', 'success'}:
            workflow.status = 'in_progress'
        elif status == 'failed':
            workflow.status = 'failed'
        db.add(workflow)
    db.commit()
    db.refresh(step)
    return step


def list_steps(db: Session, workflow_id: int) -> list[ListingWorkflowStep]:
    return db.query(ListingWorkflowStep).filter(ListingWorkflowStep.workflow_id == workflow_id).order_by(ListingWorkflowStep.id.asc()).all()


def delete_workflow(db: Session, workflow_id: int, user_id: int) -> bool:
    workflow = get_workflow(db, workflow_id, user_id)
    if workflow is None:
        return False
    db.query(ListingWorkflowStep).filter(ListingWorkflowStep.workflow_id == workflow_id).delete()
    db.delete(workflow)
    db.commit()
    return True


def reset_workflow(db: Session, workflow_id: int, user_id: int) -> ListingWorkflow:
    """从已有 workflow 复制基础信息，创建全新的 workflow（所有步骤重置）"""
    old = get_workflow(db, workflow_id, user_id)
    if old is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='Workflow not found')

    payload = {
        'product_name': old.product_name,
        'asin': old.asin,
        'market': old.market or 'US',
        'brand': old.brand,
        'category': old.category,
        'material': old.material,
        'dimensions': old.dimensions,
        'features_text': old.features_text,
        'scenes_text': old.scenes_text,
        'competitor_asins': old.competitor_asins or [],
    }
    return create_workflow(db, user_id, payload)


def list_user_workflows(
    db: Session,
    user_id: int,
    page: int = 1,
    page_size: int = 20,
) -> tuple[list[dict], int]:
    """获取用户的所有 workflow 列表（分页，按创建时间倒序）

    返回 (items, total_count)"""
    query = db.query(ListingWorkflow).filter(ListingWorkflow.user_id == user_id)
    total = query.count()

    workflows = (
        query
        .order_by(ListingWorkflow.created_at.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
        .all()
    )

    items = []
    for wf in workflows:
        steps = list_steps(db, wf.id)
        completed = sum(1 for s in steps if s.status == 'success')
        step_names = {s.step_name for s in steps}
        legacy_completed = 'listing' in step_names and 'market' not in step_names
        items.append({
            'id': wf.id,
            'product_name': wf.product_name,
            'asin': wf.asin,
            'market': wf.market,
            'brand': wf.brand,
            'category': wf.category,
            'status': wf.status,
            'current_step': wf.current_step,
            'steps_completed': completed,
            'steps_total': 5 if legacy_completed else 6,
            'created_at': wf.created_at,
            'updated_at': wf.updated_at,
        })

    return items, total


