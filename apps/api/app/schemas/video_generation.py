from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

WorkflowType = Literal['text_to_video', 'image_to_video', 'start_end_frame_video', 'image_audio_video']


class VideoGenerationRequest(BaseModel):
    workflow_type: WorkflowType
    prompt: str = Field(..., min_length=1, max_length=8000)
    negative_prompt: str | None = Field(default=None, max_length=8000)
    duration: float = Field(default=5, ge=1, le=120)
    frame_rate: int = Field(default=24, ge=1, le=120)
    width: int | None = Field(default=None, ge=64, le=4096)
    height: int | None = Field(default=None, ge=64, le=4096)
    seed: int | None = None
    style_template_id: int | None = None
    reference_image_url: str | None = Field(default=None, max_length=2048)
    start_frame_url: str | None = Field(default=None, max_length=2048)
    end_frame_url: str | None = Field(default=None, max_length=2048)
    audio_url: str | None = Field(default=None, max_length=2048)


class VideoGenerationResponse(BaseModel):
    workflow_type: WorkflowType
    prompt_id: int | None = None
    job_id: str
    status: str
    output_path: str | None = None
    result_url: str | None = None
    download_url: str | None = None
    raw_response: dict[str, Any] | None = None


class PromptTemplateBase(BaseModel):
    name: str = Field(..., min_length=1, max_length=128)
    workflow_type: WorkflowType
    template_type: Literal['image', 'video'] = 'video'
    content: str = Field(..., min_length=1, max_length=12000)
    description: str | None = Field(default=None, max_length=4000)
    tags: list[str] | None = None


class PromptTemplateCreate(PromptTemplateBase):
    pass


class PromptTemplateResponse(PromptTemplateBase):
    id: int
    created_by: int | None = None
    created_at: datetime
    updated_at: datetime

    model_config = {'from_attributes': True}


class VideoGenerationHistoryResponse(BaseModel):
    id: int
    workflow_type: WorkflowType
    prompt: str
    status: str
    input_params: dict[str, Any]
    raw_response: dict[str, Any] | None = None
    output_path: str | None = None
    result_url: str | None = None
    created_at: datetime
    finished_at: datetime | None = None

    model_config = {'from_attributes': True}


class VideoHistoryDeleteResponse(BaseModel):
    success: bool = True
    id: int
