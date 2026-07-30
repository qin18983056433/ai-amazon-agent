from pydantic import BaseModel, Field


class PromptTemplateCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=128)
    content: str = Field(..., min_length=1, max_length=20000)
    description: str | None = None
    tags: list[str] | None = None
    workflow_type: str = Field(default='text_to_image', max_length=64)
    template_type: str = Field(default='image_prompt', max_length=32)


class PromptTemplateResponse(BaseModel):
    id: int
    name: str
    workflow_type: str
    template_type: str
    content: str
    description: str | None = None
    tags: list[str] | None = None
    created_at: str
    updated_at: str


class PromptTemplateUpdate(BaseModel):
    name: str = Field(..., min_length=1, max_length=128)
    content: str = Field(..., min_length=1, max_length=20000)
    description: str | None = None
    tags: list[str] | None = None


class ImageReferenceTemplateCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=128)
    content: str = Field(..., min_length=1, max_length=2048)
    description: str | None = None
    tags: list[str] | None = None
    workflow_type: str = Field(default='text_to_image', max_length=64)
    template_type: str = Field(default='reference_image', max_length=32)


class ImageReferenceTemplateResponse(BaseModel):
    id: int
    name: str
    workflow_type: str
    template_type: str
    content: str
    description: str | None = None
    tags: list[str] | None = None
    created_at: str
    updated_at: str


class ImageReferenceTemplateUpdate(BaseModel):
    name: str = Field(..., min_length=1, max_length=128)
    content: str = Field(..., min_length=1, max_length=2048)
    description: str | None = None
    tags: list[str] | None = None
