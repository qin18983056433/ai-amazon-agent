from pydantic import BaseModel, Field


class AdminUserItem(BaseModel):
    id: int
    username: str
    is_active: bool
    is_superuser: bool
    created_at: str


class AdminUserUpdate(BaseModel):
    username: str = Field(..., min_length=1, max_length=64)
    password: str | None = Field(default=None, min_length=6, max_length=128)
    is_active: bool
    is_superuser: bool
