from pydantic import BaseModel, Field


class ImageGenerateRequest(BaseModel):
    prompt: str = Field(..., min_length=1, max_length=8000)
    reference_image_url: str | None = Field(default=None, max_length=2048)
    style_hint: str | None = Field(default=None, max_length=256)


class ImageGenerateResponse(BaseModel):
    prompt: str
    reply: str
    reference_image_url: str | None = None
    provider: str = 'image-agent'


class ImageUploadResponse(BaseModel):
    url: str
    name: str | None = None


class ImageBatchUploadResponse(BaseModel):
    items: list[ImageUploadResponse]


class ImageDirectUploadCreate(BaseModel):
    filename: str = Field(..., min_length=1, max_length=255)
    content_type: str = Field(..., min_length=1, max_length=255)
    size_bytes: int = Field(..., gt=0)


class ImageDirectUploadTicket(BaseModel):
    upload_url: str
    upload_token: str
    headers: dict[str, str]
    expires_at: str


class ImageDirectUploadComplete(BaseModel):
    upload_token: str = Field(..., min_length=20, max_length=4096)


class ImageTemplateBase(BaseModel):
    name: str = Field(..., min_length=1, max_length=128)
    template_type: str = Field(default='image', pattern='^(image|video)$')
    content: str = Field(..., min_length=1, max_length=12000)
    description: str | None = Field(default=None, max_length=4000)
    tags: list[str] | None = None
    workflow_type: str = Field(default='text_to_image', max_length=64)


class ImageTemplateCreate(ImageTemplateBase):
    pass


class ImageTemplateResponse(ImageTemplateBase):
    id: int
    created_by: int | None = None
    created_at: str
    updated_at: str

    model_config = {'from_attributes': True}
