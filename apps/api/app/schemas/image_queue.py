from pydantic import BaseModel, Field


class ImageTaskBatchItemCreate(BaseModel):
    prompt: str = Field(..., min_length=1, max_length=8000)
    images: list[str] = Field(default_factory=list)
    quality: str = Field(default='auto', max_length=32)
    size: str = Field(default='1024x1024', max_length=32)
    model: str = Field(default='gpt-image-2', max_length=64)
    n: int = Field(default=1, ge=1, le=4)
    flux_job_id: str | None = Field(default=None, max_length=128)


class ImageTaskBatchCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=128)
    model: str = Field(default='gpt-image-2', max_length=64)
    default_quality: str = Field(default='auto', max_length=32)
    default_size: str = Field(default='1024x1024', max_length=32)
    items: list[ImageTaskBatchItemCreate] = Field(default_factory=list, min_length=1)


class ImageTaskBatchUpdate(BaseModel):
    name: str = Field(..., min_length=1, max_length=128)
    model: str = Field(default='gpt-image-2', max_length=64)
    default_quality: str = Field(default='auto', max_length=32)
    default_size: str = Field(default='1024x1024', max_length=32)
    items: list[ImageTaskBatchItemCreate] = Field(default_factory=list, min_length=1)


class ImageTaskBatchControl(BaseModel):
    action: str = Field(..., pattern='^(start|pause|resume|cancel|retry_failed)$')


class ImageTaskBatchItemResponse(BaseModel):
    id: int
    sort_order: int
    prompt: str
    images: list[str]
    quality: str
    size: str
    model: str
    n: int
    status: str
    error_message: str | None = None
    result_job_id: int | None = None
    result_preview_images: list[str] = Field(default_factory=list)
    gallery_url: str | None = None
    flux_job_id: str | None = None
    started_at: str | None = None
    finished_at: str | None = None
    created_at: str
    updated_at: str


class ImageTaskBatchResponse(BaseModel):
    id: int
    name: str
    status: str
    model: str
    default_quality: str
    default_size: str
    total_count: int
    success_count: int
    failed_count: int
    running_count: int
    created_at: str
    updated_at: str
    started_at: str | None = None
    finished_at: str | None = None
    items: list[ImageTaskBatchItemResponse] = Field(default_factory=list)
