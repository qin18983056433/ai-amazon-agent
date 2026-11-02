from typing import Literal

from pydantic import BaseModel, Field, model_validator


ImageOperation = Literal['generate', 'outpaint', 'inpaint']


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
    operation: ImageOperation = 'generate'
    mask: str | None = Field(default=None, max_length=2048)
    quality: str = Field(default='auto', max_length=32)
    size: str = Field(default='auto', max_length=32)
    model: str = Field(default='gpt-image-2', max_length=64)
    flux_job_id: str | None = Field(default=None, max_length=128)
    n: int = Field(default=1, ge=1, le=3)
    folder_id: int | None = None

    @model_validator(mode='after')
    def validate_edit_contract(self) -> 'ImageJobCreate':
        model = (self.model or '').strip().lower()
        mask = (self.mask or '').strip()
        if self.operation == 'generate':
            if mask:
                raise ValueError('普通生图任务不能携带 mask，请选择扩图或局部修改模式')
            return self

        if model != 'gpt-image-2':
            raise ValueError('扩图和局部修改仅支持 gpt-image-2 模型')
        if len(self.images) != 1 or not str(self.images[0]).strip():
            raise ValueError('扩图和局部修改必须且只能提供 1 张源图')
        if not mask:
            raise ValueError('扩图和局部修改必须提供 mask')
        if self.flux_job_id:
            raise ValueError('扩图和局部修改不能使用 FLUX2 任务参数')
        self.mask = mask
        return self


class ImageJobUpdate(BaseModel):
    folder_id: int | None = None


class ImageJobResponse(BaseModel):
    id: int
    prompt: str
    quality: str
    size: str
    n: int
    input_images: list[str]
    operation: ImageOperation = 'generate'
    mask: str | None = None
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
