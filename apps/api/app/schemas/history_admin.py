from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field


class AdminImageHistoryItem(BaseModel):
    id: int
    title: str
    prompt: str
    style_hint: str | None = None
    reply: str
    reference_image_url: str | None = None
    summary: str | None = None
    created_by: int
    created_by_username: str
    created_at: str


class AdminVideoHistoryItem(BaseModel):
    id: int
    workflow_type: Literal['text_to_video', 'image_to_video', 'start_end_frame_video', 'image_audio_video'] | str
    prompt: str
    status: str
    input_params: dict[str, Any]
    raw_response: dict[str, Any] | None = None
    output_path: str | None = None
    result_url: str | None = None
    created_at: str
    finished_at: str | None = None
    created_by: int
    created_by_username: str


class AdminHistoryGroup(BaseModel):
    username: str
    image_count: int = 0
    flux_count: int = 0
    video_count: int = 0
    total_count: int = 0
    latest_at: str = ''


class AdminHistoryCardItem(BaseModel):
    id: str
    source_type: Literal['flux', 'image', 'video']
    model: str
    prompt: str
    params: dict[str, Any] = Field(default_factory=dict)
    preview_images: list[str] = Field(default_factory=list)
    created_by: int
    created_by_username: str
    created_at: str


class AdminHistoryCardDetail(BaseModel):
    id: str
    source_type: Literal['flux', 'image', 'video']
    model: str
    prompt: str
    params: dict[str, Any] = Field(default_factory=dict)
    preview_images: list[str] = Field(default_factory=list)
    created_by: int
    created_by_username: str
    created_at: str
    detail_text: str = ''
    raw_data: dict[str, Any] = Field(default_factory=dict)


class AdminUserHistoryBundle(BaseModel):
    username: str
    page: int
    page_size: int
    total: int
    total_pages: int
    items: list[AdminHistoryCardItem] = Field(default_factory=list)


class UserHistoryBundle(BaseModel):
    username: str
    image_items: list[AdminImageHistoryItem] = Field(default_factory=list)
    video_items: list[AdminVideoHistoryItem] = Field(default_factory=list)
