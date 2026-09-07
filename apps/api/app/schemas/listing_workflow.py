from __future__ import annotations

from datetime import datetime
from pydantic import BaseModel, ConfigDict, Field


class ListingWorkflowCreateRequest(BaseModel):
    product_name: str | None = None
    asin: str | None = None
    market: str = 'US'
    brand: str | None = None
    category: str | None = None
    material: str | None = None
    dimensions: str | None = None
    features_text: str | None = None
    scenes_text: str | None = None
    competitor_asins: list[str] = Field(default_factory=list)
    active_panel: str | None = None


class ListingWorkflowStepSchema(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    step_name: str
    status: str
    input_json: dict | None = None
    output_json: dict | None = None
    error_message: str | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None


class ListingWorkflowSchema(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    user_id: int
    status: str
    current_step: str
    product_name: str | None = None
    asin: str | None = None
    market: str
    brand: str | None = None
    category: str | None = None
    material: str | None = None
    dimensions: str | None = None
    features_text: str | None = None
    scenes_text: str | None = None
    competitor_asins: list[str] | None = None
    review_file_meta: dict | None = None
    keyword_file_meta: dict | None = None
    active_panel: str | None = None


class ListingWorkflowDetailResponse(ListingWorkflowSchema):
    steps: list[ListingWorkflowStepSchema] = Field(default_factory=list)


class RegenerateResponse(BaseModel):
    new_workflow_id: int


class WorkflowHistoryItem(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    product_name: str | None = None
    asin: str | None = None
    market: str
    brand: str | None = None
    category: str | None = None
    status: str
    current_step: str
    steps_completed: int = 0
    steps_total: int = 6
    created_at: datetime
    updated_at: datetime


class WorkflowHistoryResponse(BaseModel):
    total: int
    page: int
    page_size: int
    items: list[WorkflowHistoryItem]
