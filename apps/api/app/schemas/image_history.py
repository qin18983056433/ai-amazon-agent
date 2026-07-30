from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field


class ImageHistoryCreate(BaseModel):
    title: str = Field(..., min_length=1, max_length=128)
    prompt: str = Field(..., min_length=1, max_length=8000)
    style_hint: str | None = Field(default=None, max_length=256)
    reply: str = Field(..., min_length=1, max_length=12000)
    reference_image_url: str | None = Field(default=None, max_length=2048)
    summary: str | None = Field(default=None, max_length=512)


class ImageHistoryResponse(BaseModel):
    id: int
    title: str
    prompt: str
    style_hint: str | None = None
    reply: str
    reference_image_url: str | None = None
    summary: str | None = None
    created_by: int
    created_by_username: str
    created_at: datetime

    model_config = {'from_attributes': True}


class AdminHistoryGroup(BaseModel):
    username: str
    items: list[ImageHistoryResponse]
