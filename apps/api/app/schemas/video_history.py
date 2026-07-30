from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel


class VideoHistoryResponse(BaseModel):
    id: int
    workflow_type: str
    prompt: str
    status: str
    input_params: dict[str, Any]
    raw_response: dict[str, Any] | None = None
    output_path: str | None = None
    result_url: str | None = None
    created_by: int | None = None
    created_by_username: str | None = None
    created_at: datetime
    finished_at: datetime | None = None

    model_config = {'from_attributes': True}
