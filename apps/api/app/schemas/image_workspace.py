from pydantic import BaseModel, Field


class ImageFolderCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=128)


class ImageFolderUpdate(BaseModel):
    name: str = Field(..., min_length=1, max_length=128)


class ImageFolderResponse(BaseModel):
    id: int
    name: str
    created_at: str
    updated_at: str

    model_config = {'from_attributes': True}


class ImageJobCreate(BaseModel):
    prompt: str = Field(..., min_length=1, max_length=8000)
    images: list[str] = Field(default_factory=list)
    quality: str = Field(default='auto', max_length=32)
    size: str = Field(default='auto', max_length=32)
    model: str = Field(default='gpt-image-2', max_length=64)
    flux_job_id: str | None = Field(default=None, max_length=128)
    n: int = Field(default=4, ge=1, le=4)
    folder_id: int | None = None


class ImageJobUpdate(BaseModel):
    folder_id: int | None = None


class ImageJobResponse(BaseModel):
    id: int
    prompt: str
    quality: str
    size: str
    n: int
    input_images: list[str]
    output_images: list[str]
    model_requested: str
    model_used: str
    fallback_used: bool
    storage_persisted: bool
    storage_retry_count: int
    storage_error_message: str | None = None
    nas_archived: bool = False
    nas_archive_status: str = 'pending'
    nas_archive_path: str | None = None
    nas_archive_error: str | None = None
    nas_archive_retry_count: int = 0
    status: str
    error_message: str | None = None
    folder_id: int | None = None
    folder_name: str | None = None
    created_at: str
    updated_at: str


class ImageGenerateMetaResponse(BaseModel):
    gpt_image_2_remaining_count: int | None = None
    gpt_image_2_monthly_limit: int | None = None
    gpt_image_2_unlimited: bool = False
